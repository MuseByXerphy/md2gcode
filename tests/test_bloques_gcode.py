"""Tests de bloques del editor -> G-code real (md2gcode.bloques + CLI)."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from md2gcode.bloques import (
    bloques_a_campos, campos_a_gcode, cargar_layout,
    generar_gcode_bloques, render_bloques,
)


def _bloque(**kw):
    b = {"id": "b1", "tipo": "parrafo", "x": 80, "y": 60, "ancho": 600,
         "alto": 40, "rotacion": 0, "escala": 1, "contenido": "Hola mundo",
         "estilo": {"fuente": "sans", "tamano": 12,
                    "alineacion": "left", "sangria": 20}}
    b.update(kw)
    return b


def _layout(*bloques):
    return {"blocks": list(bloques),
            "perfil": {"pagina": {"ancho": 800, "alto": 1100},
                       "parrafo": {"espacio_renglones": 6}}}


class ConversionPuraTest(unittest.TestCase):
    def test_escala_uniforme_centrada_y_ancla(self):
        campos, seps = bloques_a_campos(_layout(_bloque()))
        self.assertEqual(seps, [])
        c = campos[0]
        s = 210 / 1100
        ox = (175 - 800 * s) / 2
        self.assertAlmostEqual(c["x"], ox + 80 * s, places=6)
        # y del campo = base primera línea: borde superior menos tamano.
        self.assertAlmostEqual(c["y"], (1100 - (60 + 12)) * s, places=6)
        self.assertAlmostEqual(c["size"], 12 * s, places=6)
        self.assertAlmostEqual(c["max_width"], 600 * s, places=6)
        self.assertAlmostEqual(c["line_height"], (12 * 1.2 + 6) * s, places=6)
        self.assertEqual(c["angle"], 0)

    def test_rotacion_signo_y_ancla_rotada(self):
        campos, _ = bloques_a_campos(_layout(_bloque(rotacion=10)))
        c = campos[0]
        self.assertEqual(c["angle"], -10)
        # Ancla local (0,12) rotada horaria visual sobre la esquina:
        # dx=-12*sin(10°), dy=12*cos(10°) en coords de pantalla.
        import math
        s = 210 / 1100
        ox = (175 - 800 * s) / 2
        dx = -12 * math.sin(math.radians(10))
        dy = 12 * math.cos(math.radians(10))
        self.assertAlmostEqual(c["x"], ox + (80 + dx) * s, places=6)
        self.assertAlmostEqual(c["y"], (1100 - (60 + dy)) * s, places=6)

    def test_escala_duplica_sin_mover_origen(self):
        base, _ = bloques_a_campos(_layout(_bloque(ancho=200)))
        doble, _ = bloques_a_campos(_layout(_bloque(ancho=200, escala=2)))
        self.assertAlmostEqual(doble[0]["size"], 2 * base[0]["size"])
        self.assertAlmostEqual(doble[0]["max_width"], 2 * base[0]["max_width"])
        # El ancla se aleja el doble del origen del bloque, no se queda.
        s = 210 / 1100
        ox = (175 - 800 * s) / 2
        self.assertAlmostEqual(doble[0]["x"], ox + 80 * s, places=6)

    def test_lista_y_separador(self):
        campos, seps = bloques_a_campos(_layout(
            _bloque(id="l", tipo="lista", contenido=["uno", "dos"]),
            _bloque(id="s", tipo="separador", y=200, alto=4, contenido=""),
        ))
        self.assertEqual(campos[0]["text"], "- uno\n- dos")
        self.assertEqual(len(seps), 1)
        (x1, y1), (x2, y2) = seps[0]
        s = 210 / 1100
        self.assertAlmostEqual(y1, y2)
        self.assertAlmostEqual(x2 - x1, 600 * s, places=6)
        self.assertAlmostEqual(y1, (1100 - 202) * s, places=6)

    def test_validacion(self):
        casos = [
            _bloque(tipo="invalido"),
            _bloque(escala=0),
            _bloque(escala=float("nan")),
            _bloque(x=True),
            _bloque(ancho=-1),
            _bloque(x=700, ancho=200),          # sale por la derecha
            _bloque(y=1080, alto=40),           # sale por abajo
            _bloque(rotacion=45, x=700, y=60),  # rotado fuera
        ]
        for b in casos:
            with self.subTest(b=b):
                with self.assertRaises(ValueError):
                    bloques_a_campos(_layout(b))
        with self.assertRaises(ValueError):
            cargar_layout('{"blocks": []}')
        with self.assertRaises(ValueError):
            cargar_layout('no json')

    def test_sin_perfil_y_estilo_parcial(self):
        datos = cargar_layout({"blocks": [_bloque(estilo={"tamano": 20})]})
        self.assertEqual(datos["perfil"]["pagina"]["ancho"], 800)
        self.assertEqual(datos["blocks"][0]["estilo"]["alineacion"], "left")
        campos, _ = bloques_a_campos(datos)
        self.assertAlmostEqual(campos[0]["size"], 20 * 210 / 1100, places=6)

    def test_sin_estilo_defecto_cinco_mm(self):
        bloque = _bloque()
        del bloque["estilo"]
        campos, _ = bloques_a_campos({"blocks": [bloque]})
        self.assertAlmostEqual(campos[0]["size"], 5.0, delta=0.1)


class RenderTest(unittest.TestCase):
    LAYOUT = _layout(
        _bloque(id="t", tipo="titulo", y=60, alto=28, contenido="Titulo",
                estilo={"tamano": 20, "alineacion": "left"}),
        _bloque(id="p", y=120, alto=60,
                contenido="Parrafo de prueba con varias palabras para envolver"),
        _bloque(id="l", tipo="lista", y=220, alto=60,
                contenido=["uno", "dos", "tres"]),
        _bloque(id="c", tipo="codigo", y=320, alto=40, contenido="x = 1\ny = 2",
                estilo={"tamano": 10, "alineacion": "left"}),
        _bloque(id="q", tipo="cita", y=400, alto=40, contenido="una cita"),
        _bloque(id="s", tipo="separador", y=480, alto=4, contenido=""),
    )

    def test_render_tipos_bbox_y_determinismo(self):
        from md2gcode.api import parse_gcode_strokes
        gcode, avisos = render_bloques(self.LAYOUT)
        gcode2, _ = render_bloques(self.LAYOUT)
        self.assertEqual(gcode, gcode2)
        for marca in ("G21", "G90", "G92 X0 Y0 Z0", "M2"):
            self.assertIn(marca, gcode)
        trazos = parse_gcode_strokes(gcode)
        self.assertTrue(trazos)
        pts = [p for t in trazos for p in t]
        self.assertTrue(all(0 <= x <= 175 and 0 <= y <= 210 for x, y in pts))
        # El título (arriba en el editor) queda arriba en mm, sin espejo.
        self.assertGreater(max(y for _, y in pts), 190)
        # Separador: trazo horizontal largo a su Y esperada.
        s = 210 / 1100
        y_sep = (1100 - 482) * s
        largos = [t for t in trazos
                  if abs(t[0][1] - y_sep) < 0.01 and abs(t[-1][1] - y_sep) < 0.01
                  and abs(t[-1][0] - t[0][0]) > 100]
        self.assertTrue(largos, "falta el separador horizontal")

    def test_codigo_mas_ancho_que_caja_error(self):
        layout = _layout(_bloque(
            tipo="codigo", ancho=60, contenido="una_linea_muy_larga_de_codigo",
            estilo={"tamano": 10, "alineacion": "left"}))
        with self.assertRaises(ValueError):
            render_bloques(layout)

    def test_faltantes_aborta_sin_archivo(self):
        fuente = {"units_per_em": 1000, "baseline": 250, "cap_height": 750,
                  "tracking": 140, "space_w": 420,
                  "glyphs": {"H": {"width": 600, "variants": [
                      [[0, 250], [0, 750]]]}}}
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            font = td / "letra.json"
            font.write_text(json.dumps(fuente), encoding="utf-8")
            layout = td / "layout.json"
            layout.write_text(json.dumps(_layout(
                _bloque(contenido="H="))), encoding="utf-8")
            salida = td / "salida.gcode"
            from md2gcode.api import FaltantesError
            with self.assertRaises(FaltantesError):
                generar_gcode_bloques(layout, salida, font_key="mi-letra",
                                      font_path=str(font))
            self.assertFalse(salida.exists())
            self.assertTrue((td / "plantilla_faltantes.json").exists())

    def test_cli_extremo_a_extremo(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            layout = td / "layout.json"
            layout.write_text(json.dumps(self.LAYOUT), encoding="utf-8")
            r = subprocess.run(
                [sys.executable, "-m", "md2gcode", "--blocks", str(layout),
                 "--output-dir", "salida", "--sin-aviso-actualizacion"],
                capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
            gcode = (td / "salida" / "layout.gcode").read_text(encoding="utf-8")
            self.assertIn("M2", gcode)
            # Excluyente con entrada .md.
            r2 = subprocess.run(
                [sys.executable, "-m", "md2gcode", "doc.md",
                 "--blocks", str(layout), "--sin-aviso-actualizacion"],
                capture_output=True, text=True)
            self.assertNotEqual(r2.returncode, 0)

    def test_rotacion_menos_90_no_comprime(self):
        # Línea larga en caja ancha girada -90: debe salir vertical con
        # su longitud real, no comprimida contra el borde antes de girar.
        from md2gcode.api import parse_gcode_strokes
        layout = _layout(_bloque(
            x=700, y=600, ancho=600, alto=40, rotacion=-90,
            contenido="una linea larga que llena la caja del bloque entero"))
        gcode, _ = render_bloques(layout)
        pts = [p for t in parse_gcode_strokes(gcode) for p in t]
        alto = max(y for _, y in pts) - min(y for _, y in pts)
        ancho = max(x for x, _ in pts) - min(x for x, _ in pts)
        self.assertGreater(alto, 60)
        self.assertLess(ancho, 10)

    def test_rotacion_370_normaliza_y_perfil_invalido(self):
        campos, _ = bloques_a_campos(_layout(_bloque(rotacion=370)))
        self.assertEqual(campos[0]["angle"], -10)
        for perfil in ({"pagina": "x"}, {"parrafo": "x"},
                       {"parrafo": {"espacio_renglones": -1}}):
            with self.subTest(perfil=perfil):
                with self.assertRaises(ValueError):
                    cargar_layout({"blocks": [_bloque()], "perfil": perfil})

    def test_fuente_custom_que_no_carga_aborta(self):
        with self.assertRaises(ValueError):
            render_bloques(_layout(_bloque()),
                           font_path="/no/existe/mi_letra.json")

    def test_campos_gcode_y_fuera_de_area(self):
        from md2gcode.api import parse_gcode_strokes
        gcode = campos_a_gcode(
            [{"x": 20, "y": 180, "text": "Hola", "size": 5}])
        pts = [p for t in parse_gcode_strokes(gcode) for p in t]
        self.assertTrue(all(0 <= x <= 175 and 0 <= y <= 210 for x, y in pts))
        self.assertGreater(min(x for x, _ in pts), 19)
        with self.assertRaises(ValueError):
            campos_a_gcode([{"x": 170, "y": 180, "text": "Hola mundo",
                             "size": 5}])
        with self.assertRaises(ValueError):
            campos_a_gcode([{"x": 20, "y": 208, "text": "Hola", "size": 5}])

    def test_import_editor_no_carga_bloques_ni_tkinter(self):
        code = ("import sys\nimport md2gcode.editor_vistas\n"
                "assert 'tkinter' not in sys.modules\n"
                "assert 'md2gcode.bloques' not in sys.modules\n"
                "print('OK')\n")
        r = subprocess.run([sys.executable, "-c", code],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
