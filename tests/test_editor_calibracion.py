"""Tests de handles/resize (JS puro), hoja guía calibrada y export 1:1.

La calibración vive en el JSON que exporta layout_editor/editor.html:
{blocks, perfil, calibracion}. Con calibración activa el mapeo
página->mm es 1:1 contra la hoja física (mm directos o px/dpi por
eje, origen y escala fina); sin ella, el ajuste uniforme de siempre.
G-code y PDF salen de los mismos segmentos: mismos lugares.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from md2gcode.bloques import (
    bloques_a_campos, cargar_layout, render_bloques, render_bloques_pdf,
    transformacion,
)

HTML = (Path(__file__).resolve().parents[1]
        / "layout_editor" / "editor.html")


def _bloque(**kw):
    b = {"id": "b1", "tipo": "parrafo", "x": 100, "y": 200, "ancho": 400,
         "alto": 60, "rotacion": 0, "escala": 1, "contenido": "Hola mundo",
         "estilo": {"fuente": "sans", "tamano": 26,
                    "alineacion": "left", "sangria": 0}}
    b.update(kw)
    return b


def _layout_calibrado(*bloques, **cal):
    base = {"activa": True, "hoja_ancho_mm": 200.0, "hoja_alto_mm": 275.0,
            "origen_x_mm": -12.5, "origen_y_mm": -32.5, "opacidad": 0.4}
    base.update(cal)
    return {"blocks": list(bloques) or [_bloque()],
            "perfil": {"pagina": {"ancho": 800, "alto": 1100},
                       "parrafo": {"espacio_renglones": 6}},
            "calibracion": base}


class CalibracionTest(unittest.TestCase):
    def test_transformacion_hoja_mm_exacta(self):
        tr = transformacion(_layout_calibrado())
        self.assertTrue(tr["calibrada"])
        self.assertAlmostEqual(tr["sx"], 0.25)   # 200/800
        self.assertAlmostEqual(tr["sy"], 0.25)   # 275/1100
        self.assertEqual((tr["ox"], tr["oy"]), (-12.5, -32.5))
        campos, seps = bloques_a_campos(_layout_calibrado(
            _bloque(),
            _bloque(id="s", tipo="separador", y=300, alto=4, contenido="")))
        # Esquina sup. izq. del bloque: (-12.5+100*.25, -32.5+900*.25).
        self.assertAlmostEqual(campos[0]["_origen_mm"][0], 12.5)
        self.assertAlmostEqual(campos[0]["_origen_mm"][1], 192.5)
        self.assertAlmostEqual(campos[0]["size"], 6.5)
        self.assertEqual(seps, [[(12.5, 167.0), (112.5, 167.0)]])

    def test_dpi_por_eje_deriva_hoja(self):
        layout = _layout_calibrado(
            hoja_ancho_mm=None, hoja_alto_mm=None,
            dpi_x=200, dpi_y=100,
            imagen_ancho_px=1600, imagen_alto_px=1000,
            origen_x_mm=0, origen_y_mm=0)
        cal = cargar_layout(layout)["calibracion"]
        self.assertAlmostEqual(cal["hoja_ancho_mm"], 203.2)   # 1600/200*25.4
        self.assertAlmostEqual(cal["hoja_alto_mm"], 254.0)    # 1000/100*25.4
        tr = transformacion(layout)
        self.assertAlmostEqual(tr["sx"], 203.2 / 800)
        self.assertAlmostEqual(tr["sy"], 254.0 / 1100)
        self.assertNotAlmostEqual(tr["sx"], tr["sy"])  # anisótropo real

    def test_mm_manda_sobre_dpi_y_escala_fina(self):
        layout = _layout_calibrado(dpi_x=72, imagen_ancho_px=9999,
                                   escala_x=1.02, escala_y=0.98)
        tr = transformacion(layout)
        self.assertAlmostEqual(tr["sx"], 200 * 1.02 / 800)
        self.assertAlmostEqual(tr["sy"], 275 * 0.98 / 1100)

    def test_inactiva_o_ausente_es_ajuste_uniforme(self):
        for layout in (_layout_calibrado(activa=False),
                       {"blocks": [_bloque()],
                        "perfil": {"pagina": {"ancho": 800, "alto": 1100}}}):
            tr = transformacion(layout)
            self.assertFalse(tr["calibrada"])
            self.assertAlmostEqual(tr["sx"], tr["sy"])
            self.assertAlmostEqual(tr["sx"], 210 / 1100)

    def test_calibracion_invalida_error(self):
        casos = [
            {"activa": True},                                  # sin tamaño
            {"activa": True, "hoja_ancho_mm": 200},            # falta alto
            {"activa": True, "hoja_ancho_mm": -1, "hoja_alto_mm": 275},
            {"activa": True, "hoja_ancho_mm": 200, "hoja_alto_mm": 275,
             "escala_x": 0},
            {"activa": True, "hoja_ancho_mm": 200, "hoja_alto_mm": 275,
             "opacidad": 2},
            {"activa": True, "dpi_x": 300, "imagen_ancho_px": 800,
             "hoja_alto_mm": 275, "origen_x_mm": "x"},
            "no-objeto",
        ]
        for cal in casos:
            with self.subTest(cal=cal):
                layout = _layout_calibrado()
                layout["calibracion"] = cal
                with self.assertRaises(ValueError):
                    cargar_layout(layout)

    def test_fuera_del_area_util_error_no_recorte(self):
        # Pegado al borde superior de la hoja carta: cae sobre 210 mm.
        with self.assertRaises(ValueError) as ctx:
            bloques_a_campos(_layout_calibrado(_bloque(y=20)))
        self.assertIn("b1", str(ctx.exception))
        with self.assertRaises(ValueError):
            render_bloques(_layout_calibrado(_bloque(x=700, ancho=200)))
        with self.assertRaises(ValueError):
            render_bloques_pdf(_layout_calibrado(_bloque(y=20)))

    def test_gcode_y_pdf_mismos_lugares(self):
        from md2gcode.api import parse_gcode_strokes
        layout = _layout_calibrado(
            _bloque(),
            _bloque(id="s", tipo="separador", y=300, alto=4, contenido=""))
        gcode, _ = render_bloques(layout)
        pdf, _ = render_bloques_pdf(layout)
        pts = [p for t in parse_gcode_strokes(gcode) for p in t]
        self.assertTrue(all(0 <= x <= 175 and 0 <= y <= 210 for x, y in pts))
        # Separador exacto en G-code.
        sep = [t for t in parse_gcode_strokes(gcode)
               if abs(t[0][1] - 167.0) < 0.01 and abs(t[-1][0] - 112.5) < 0.01]
        self.assertTrue(sep)
        # PDF: MediaBox 175x210 mm en pt y el separador en los mismos mm.
        m = re.search(rb"/MediaBox \[0 0 ([\d.]+) ([\d.]+)\]", pdf)
        self.assertIsNotNone(m)
        self.assertAlmostEqual(float(m.group(1)) * 25.4 / 72, 175.0, places=2)
        self.assertAlmostEqual(float(m.group(2)) * 25.4 / 72, 210.0, places=2)
        pt = 72 / 25.4
        self.assertIn(f"{12.5 * pt:.3f} {167.0 * pt:.3f} m".encode(), pdf)
        self.assertIn(f"{112.5 * pt:.3f} {167.0 * pt:.3f} l".encode(), pdf)

    def test_anisotropo_conserva_esquinas(self):
        # sx = 0.2, sy = 0.25: la caja física mide 80x15 mm exactos.
        layout = _layout_calibrado(hoja_ancho_mm=160.0, origen_x_mm=0.0)
        campos, _ = bloques_a_campos(layout)
        self.assertAlmostEqual(campos[0]["_ancho_fisico_mm"], 80.0)
        self.assertAlmostEqual(campos[0]["_alto_fisico_mm"], 15.0)
        gcode, _ = render_bloques(layout)
        from md2gcode.api import parse_gcode_strokes
        pts = [p for t in parse_gcode_strokes(gcode) for p in t]
        self.assertTrue(all(0 <= x <= 175 and 0 <= y <= 210 for x, y in pts))
        self.assertGreaterEqual(min(x for x, _ in pts), 20.0 - 0.01)

    def test_cli_pdf_y_gcode_calibrados(self):
        import sys
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            layout = td / "layout.json"
            layout.write_text(json.dumps(_layout_calibrado()),
                              encoding="utf-8")
            for formato in ("gcode", "pdf"):
                r = subprocess.run(
                    [sys.executable, "-m", "md2gcode", "--blocks", str(layout),
                     "--output-format", formato, "--output-dir", "salida",
                     "--sin-aviso-actualizacion"],
                    capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
                salida = td / "salida" / f"layout.{formato}"
                self.assertTrue(salida.exists())
                if formato == "pdf":
                    self.assertTrue(salida.read_bytes().startswith(b"%PDF"))


class EditorHtmlTest(unittest.TestCase):
    def test_html_handles_fondo_y_calibracion(self):
        html = HTML.read_text(encoding="utf-8")
        for marca in ("className = 'handle'", "data-h", "pointerdown",
                      "pointermove", 'id="bg"', 'id="bg-file"',
                      'id="cal-opacidad"', 'id="cal-dpi-x"',
                      'id="cal-dpi-y"', 'id="cal-hoja-ancho"',
                      'id="area-util"', "calibracion: calibracion",
                      "touch-action: none"):
            self.assertIn(marca, html)

    @unittest.skipUnless(shutil.which("node"), "sin node para el JS puro")
    def test_js_puro_resize_y_transformacion(self):
        html = HTML.read_text(encoding="utf-8")
        puro = html.split("/* PURE-BEGIN */")[1].split("/* PURE-END */")[0]
        chequeos = """
function cerca(a, b, msg) {
  if (Math.abs(a - b) > 1e-6) throw new Error(msg + ': ' + a + ' != ' + b);
}
var perfil = {pagina: {ancho: 800, alto: 1100}};
var cal = {activa: true, hoja_ancho_mm: 200, hoja_alto_mm: 275,
           origen_x_mm: -12.5, origen_y_mm: -32.5, escala_x: 1, escala_y: 1};
var tr = transformacion(perfil, cal);
cerca(tr.sx, 0.25, 'sx'); cerca(tr.sy, 0.25, 'sy');
var p = puntoMm(tr, 100, 200);
cerca(p.x, 12.5, 'punto x'); cerca(p.y, 192.5, 'punto y');
/* DPI por eje: mismo número que Python. */
var calDpi = {activa: true, dpi_x: 200, dpi_y: 100,
              imagen_ancho_px: 1600, imagen_alto_px: 1100};
cerca(hojaMm(calDpi).ancho, 203.2, 'hoja dpi x');
cerca(hojaMm(calDpi).alto, 279.4, 'hoja dpi y');
/* Esquina se: arrastrar la diagonal al doble duplica escala, origen fijo. */
var b = {x: 100, y: 200, ancho: 400, alto: 60, rotacion: 0, escala: 1};
var r = redimensionar(b, 'se', 400, 60);
cerca(r.escala, 2, 'escala se'); cerca(r.x, 100, 'x se'); cerca(r.y, 200, 'y se');
cerca(r.ancho, 400, 'ancho se');
/* Esquina nw a la mitad: escala 0.5 y la esquina se queda fija. */
r = redimensionar(b, 'nw', 200, 30);
cerca(r.escala, 0.5, 'escala nw');
cerca(r.x + r.ancho * r.escala, 500, 'se fija x');
cerca(r.y + r.alto * r.escala, 260, 'se fija y');
/* Borde e: solo ancho. Borde w: ancho y origen, borde e fijo. */
r = redimensionar(b, 'e', 50, 999);
cerca(r.ancho, 450, 'ancho e'); cerca(r.alto, 60, 'alto e');
cerca(r.escala, 1, 'escala e');
r = redimensionar(b, 'w', 50, 0);
cerca(r.ancho, 350, 'ancho w'); cerca(r.x, 150, 'x w');
cerca(r.x + r.ancho, 500, 'borde e fijo');
/* Borde n con rotación 90: el delta del lienzo va al marco local. */
var br = {x: 100, y: 200, ancho: 400, alto: 60, rotacion: 90, escala: 1};
r = redimensionar(br, 's', -30, 0);
cerca(r.alto, 90, 'alto s rotado');
/* Mínimos y fuera de área. */
r = redimensionar(b, 'e', -10000, 0);
cerca(r.ancho, 20, 'ancho mínimo');
if (!bloqueFuera({x: 100, y: 20, ancho: 400, alto: 60, rotacion: 0,
                  escala: 1}, tr)) throw new Error('debía estar fuera');
if (bloqueFuera(b, tr)) throw new Error('no debía estar fuera');
/* Página adopta la proporción de la imagen: sx == sy con carta. */
var perfil2 = {pagina: {ancho: 800, alto: 1100},
               margenes: {izq: 60, der: 60, sup: 60, inf: 60}};
var bloques2 = [{x: 100, y: 200, ancho: 400, alto: 60}];
var factor = ajustarPaginaAImagen(perfil2, bloques2, 2159, 2794);
cerca(perfil2.pagina.ancho, 1100 * 2159 / 2794, 'ancho pagina');
cerca(bloques2[0].x, 100 * factor, 'x reescalada');
cerca(bloques2[0].ancho, 400 * factor, 'ancho reescalado');
var tr2 = transformacion(perfil2, {activa: true, hoja_ancho_mm: 215.9,
  hoja_alto_mm: 279.4, origen_x_mm: -20.45, origen_y_mm: -34.7});
cerca(tr2.sx, tr2.sy, 'sx == sy con proporcion de hoja');
console.log('JS OK');
"""
        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "puro.js"
            script.write_text(puro + chequeos, encoding="utf-8")
            r = subprocess.run(["node", str(script)],
                               capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("JS OK", r.stdout)


if __name__ == "__main__":
    unittest.main()
