"""Correcciones del editor: carrera de escaneo, hoja inválida,
acentos de la vista previa y escritura atómica de salidas.

- Cargar un escaneo es asíncrono (imagen + DPI): el resultado viejo
  no se aplica tras cargar otro, quitarlo, importar o tocar la
  calibración; mientras carga no se exporta ni se confirma.
- Hoja inválida (mm/DPI/escala/origen escritos mal, DPI <150 sin mm,
  sx/sy deformados) desmarca la confirmación, no se puede confirmar
  hasta corregirla y bloquea la exportación.
- La í de la vista previa lleva el agudo sobre el tallo (sin punto)
  y el texto descompuesto (NFD) se compone a NFC: ningún acento cae
  en la caja roja de no embebido.
- Las salidas del editor (G-code, PDF, JSON de coordenadas, PDF del
  editor, plantilla de faltantes) se escriben atómicamente: si el
  reemplazo falla, el archivo anterior queda intacto y sin temporal.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RAIZ = Path(__file__).resolve().parents[1]
HTML = RAIZ / "layout_editor" / "editor.html"


def _correr_node(script):
    with tempfile.TemporaryDirectory() as td:
        ruta = Path(td) / "script.js"
        ruta.write_text(script, encoding="utf-8")
        return subprocess.run(["node", str(ruta)],
                              capture_output=True, text=True)


def _puro():
    html = HTML.read_text(encoding="utf-8")
    return html.split("/* PURE-BEGIN */")[1].split("/* PURE-END */")[0]


class HojaInvalidaPuraTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "sin node para el JS puro")
    def test_error_hoja_calibracion(self):
        chequeos = """
function assert(cond, msg) { if (!cond) throw new Error(msg); }
var perfil = {pagina: {ancho: 800, alto: 1100}};
function cal(extra) {
  return Object.assign({activa: true, hoja_ancho_mm: 200,
    hoja_alto_mm: 275, origen_x_mm: -12.5, origen_y_mm: -32.5,
    escala_x: 1, escala_y: 1, opacidad: 0.45,
    origen_confirmado: true}, extra || {});
}
assert(errorHojaCalibracion(cal(), perfil) === null, 'valida');
assert(errorHojaCalibracion({activa: false, hoja_ancho_mm: -5},
       perfil) === null, 'inactiva no bloquea');
/* Valor escrito inválido: no se salta al DPI de archivo. */
var c = cal({hoja_ancho_mm: -5, imagen_ancho_px: 2480,
             dpi_archivo_x: 300});
assert(hojaMm(c) === null, 'mm negativo no cae al DPI');
assert(errorHojaCalibracion(c, perfil), 'mm negativo invalida');
assert(errorHojaCalibracion(cal({hoja_alto_mm: 0}), perfil), 'alto 0');
assert(errorHojaCalibracion(cal({dpi_x: -300}), perfil), 'dpi neg');
assert(errorHojaCalibracion(cal({escala_x: 0}), perfil), 'escala 0');
assert(errorHojaCalibracion(cal({escala_y: -1}), perfil), 'escala neg');
assert(errorHojaCalibracion(cal({escala_x: null}), perfil),
       'escala borrada');
assert(errorHojaCalibracion(cal({origen_x_mm: null}), perfil),
       'origen borrado');
assert(errorHojaCalibracion(cal({origen_y_mm: NaN}), perfil),
       'origen NaN');
assert(errorHojaCalibracion(cal({opacidad: 2}), perfil), 'opacidad');
/* DPI efectivo <150 sin mm en ese eje; con mm en ambos, no manda. */
c = cal({hoja_ancho_mm: null, imagen_ancho_px: 800, dpi_x: 72,
         dpi_archivo_x: 300});
assert(errorHojaCalibracion(c, perfil), 'dpi manual bajo manda');
c = cal({dpi_x: 72, dpi_y: 72});
assert(errorHojaCalibracion(c, perfil) === null, 'mm manda sobre dpi');
c = cal({hoja_ancho_mm: null, hoja_alto_mm: null,
         imagen_ancho_px: 2480, imagen_alto_px: 3508,
         dpi_archivo_x: 300, dpi_archivo_y: 300});
/* 210x297 sobre pagina 800x1100 deforma: error de sx/sy. */
assert(errorHojaCalibracion(c, perfil), 'deformacion');
c = cal({hoja_ancho_mm: null, imagen_ancho_px: null});
assert(errorHojaCalibracion(c, perfil), 'falta tamano');
console.log('HOJA INVALIDA OK');
"""
        r = _correr_node(_puro() + chequeos)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("HOJA INVALIDA OK", r.stdout)


class AcentosPreviewTest(unittest.TestCase):
    def test_i_aguda_sobre_el_tallo_sin_punto(self):
        html = HTML.read_text(encoding="utf-8")
        m = re.search(r"var GLIFOS_FUTURAL = (\{.*?\});\n/\* GLIFOS-END",
                      html, re.S)
        self.assertIsNotNone(m)
        glifos = json.loads(m.group(1))
        for ch in "áéíóúüñ":
            ys = [t[i] for t in glifos[ch][1]
                  for i in range(1, len(t), 2)]
            self.assertLessEqual(max(ys), 1.08,
                                 f"{ch}: acento flotando a {max(ys)}")
        # La í: tallo (cima 0.75) + agudo encima, sin el punto de la i
        # (que llegaba a ~1.04 y empujaba el acento a 1.32).
        trazos_i = glifos["í"][1]
        self.assertEqual(len(trazos_i), 2)
        tallo, agudo = trazos_i
        self.assertAlmostEqual(
            max(tallo[i] for i in range(1, len(tallo), 2)), 0.75)
        ys_agudo = [agudo[i] for i in range(1, len(agudo), 2)]
        self.assertGreaterEqual(min(ys_agudo), 0.8)
        self.assertLessEqual(max(ys_agudo), 1.04)

    @unittest.skipUnless(shutil.which("node"), "sin node para el JS puro")
    def test_texto_descompuesto_se_compone(self):
        chequeos = """
function assert(cond, msg) { if (!cond) throw new Error(msg); }
var perfil = {parrafo: {espacio_renglones: 6}};
/* i + agudo combinante, a + agudo, n + tilde, u + dieresis,
   I + agudo: todo debe componer y no caer en no-embebido. */
var descompuesto = 'i\\u0301 a\\u0301 n\\u0303 u\\u0308 I\\u0301 ' +
                   'e\\u0301 o\\u0301 u\\u0301';
var b = {tipo: 'parrafo', ancho: 900, alto: 80,
         contenido: descompuesto,
         estilo: {tamano: 26, alineacion: 'left'}};
var prev = svgBloquePreview(b, perfil, 0.1);
assert(prev.faltantes.length === 0,
       'faltantes: ' + JSON.stringify(prev.faltantes));
assert(prev.svg.indexOf('no-embebido') < 0, 'sin caja roja');
['í', 'á', 'ñ', 'ü', 'Í', 'é', 'ó', 'ú'].forEach(function (ch) {
  assert(prev.compuestos.indexOf(ch) >= 0, 'compuesto ' + ch);
});
/* Mismo ancho y mismo SVG que el texto ya compuesto (NFC). */
var b2 = {tipo: 'parrafo', ancho: 900, alto: 80,
          contenido: descompuesto.normalize('NFC'),
          estilo: {tamano: 26, alineacion: 'left'}};
assert(svgBloquePreview(b2, perfil, 0.1).svg === prev.svg, 'svg NFC');
assert(anchoTextoPreview(descompuesto, 26) ===
       anchoTextoPreview(descompuesto.normalize('NFC'), 26), 'ancho NFC');
assert(textoBloquePreview(b) === descompuesto.normalize('NFC'),
       'texto NFC');
console.log('ACENTOS OK');
"""
        r = _correr_node(_puro() + chequeos)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("ACENTOS OK", r.stdout)


class CarreraEscaneoDomTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "sin node para el JS")
    def test_carrera_e_hoja_invalida_en_dom(self):
        html = HTML.read_text(encoding="utf-8")
        script = html.split("<script>")[1].split("</script>")[0]
        fake_dom = """
var _els = {};
function _el() {
  return {style: {}, dataset: {}, children: [], value: '',
          checked: false, textContent: '', innerHTML: '', className: '',
          title: '', files: [], naturalWidth: 0, naturalHeight: 0,
          appendChild: function (c) { this.children.push(c); },
          remove: function () {},
          removeAttribute: function (k) { this[k] = ''; },
          querySelectorAll: function () { return []; },
          addEventListener: function () {},
          closest: function () { return null; }};
}
var document = {
  getElementById: function (id) {
    if (!_els[id]) _els[id] = _el();
    return _els[id];
  },
  createElement: function () { return _el(); },
  addEventListener: function () {}
};
var alertas = [];
function alert(m) { alertas.push(m); }
URL = {createObjectURL: function (f) { return 'blob:' + f.name; },
       revokeObjectURL: function () {}};
document.getElementById('cal-escala-x').value = '1';
document.getElementById('cal-escala-y').value = '1';
document.getElementById('cal-opacidad').value = '0.45';
"""
        chequeos = """
function assert(cond, msg) { if (!cond) throw new Error(msg); }
function cerca(a, b, msg) {
  if (Math.abs(a - b) > 1e-6) throw new Error(msg + ': ' + a + ' != ' + b);
}
var E = function (id) { return document.getElementById(id); };
function diferido() {
  var resolver;
  var promesa = new Promise(function (res) { resolver = res; });
  return {promesa: promesa, resolver: resolver};
}
function png300() {
  /* PNG minimo con pHYs a 11811 px/m = 300 dpi. */
  var b = new Uint8Array(8 + 12 + 9);
  b.set([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A], 0);
  b[11] = 9;
  b.set([0x70, 0x48, 0x59, 0x73], 12); /* pHYs */
  var ppu = 11811;
  [16, 20].forEach(function (o) {
    b[o] = (ppu >>> 24) & 255; b[o+1] = (ppu >>> 16) & 255;
    b[o+2] = (ppu >>> 8) & 255; b[o+3] = ppu & 255;
  });
  b[24] = 1;
  return b.buffer;
}
function archivo(nombre, diferidoBytes) {
  return {name: nombre,
          arrayBuffer: function () { return diferidoBytes.promesa; }};
}
function tick() { return new Promise(function (r) { setTimeout(r, 0); }); }

(async function () {
  /* Hoja valida confirmada: export libre. */
  E('cal-hoja-ancho').value = '200'; E('cal-hoja-alto').value = '275';
  E('cal-activa').checked = true; leerCalibracion('activa');
  E('cal-origen-confirmado').checked = true; leerCalibracion('confirmado');
  assert(!exportBloqueada(), 'export libre al inicio');

  /* Carga A pendiente: px viejos fuera, sin confirmar, sin exportar. */
  var dA = diferido();
  E('bg-file').files = [archivo('a.png', dA)];
  cargarFondo();
  assert(cargaFondoPendiente, 'A pendiente');
  assert(calibracion.imagen_ancho_px === null, 'px viejos fuera');
  assert(!calibracion.origen_confirmado, 'A desmarca');
  assert(exportBloqueada(), 'sin exportar cargando');
  E('cal-origen-confirmado').checked = true; leerCalibracion('confirmado');
  assert(!calibracion.origen_confirmado &&
         !E('cal-origen-confirmado').checked, 'no confirmar cargando');

  /* Cambiar la hoja mientras carga: el resultado de A no recentra
     el origen ni pisa lo tecleado; solo desmarca al aplicar. */
  E('cal-hoja-ancho').value = '190'; leerCalibracion('hoja');
  cerca(calibracion.origen_x_mm, -7.5, 'propuesta tras cambiar hoja');
  E('bg').naturalWidth = 1900; E('bg').naturalHeight = 2750;
  E('bg').onload();
  assert(cargaFondoPendiente, 'A espera al DPI');
  dA.resolver(png300());
  await tick(); await tick();
  assert(!cargaFondoPendiente, 'A termino');
  assert(calibracion.imagen_ancho_px === 1900, 'px de A aplicados');
  assert(Math.abs(calibracion.dpi_archivo_x - 300) < 0.01, 'dpi de A aplicado');
  cerca(calibracion.origen_x_mm, -7.5, 'A no piso el cambio');
  assert(!calibracion.origen_confirmado, 'A deja sin confirmar');
  assert(exportBloqueada(), 'bloqueado hasta reconfirmar');
  E('cal-origen-confirmado').checked = true; leerCalibracion('confirmado');
  assert(!exportBloqueada(), 'reconfirmado exporta');

  /* Cargar B y luego C: B (viejo) no se aplica ni por su promesa
     ni por su onload guardado. */
  var dB = diferido(), dC = diferido();
  E('bg-file').files = [archivo('b.png', dB)];
  cargarFondo();
  var onloadB = E('bg').onload;
  E('bg-file').files = [archivo('c.png', dC)];
  cargarFondo();
  E('bg').naturalWidth = 1900; E('bg').naturalHeight = 2750;
  E('bg').onload();
  dC.resolver(png300());
  await tick(); await tick();
  assert(calibracion.imagen_ancho_px === 1900, 'px de C');
  E('bg').naturalWidth = 111; E('bg').naturalHeight = 222;
  onloadB();
  dB.resolver(new ArrayBuffer(0));
  await tick(); await tick();
  assert(calibracion.imagen_ancho_px === 1900, 'B viejo no aplicado');
  assert(Math.abs(calibracion.dpi_archivo_x - 300) < 0.01, 'dpi de C intacto');
  assert(!cargaFondoPendiente, 'sin pendiente tras B viejo');
  assert(!calibracion.origen_confirmado, 'C sin confirmar');

  /* Quitar el fondo cancela la carga en curso. */
  var dD = diferido();
  E('bg-file').files = [archivo('d.png', dD)];
  cargarFondo();
  var onloadD = E('bg').onload;
  quitarFondo();
  E('bg').naturalWidth = 500; E('bg').naturalHeight = 500;
  onloadD();
  dD.resolver(png300());
  await tick(); await tick();
  assert(calibracion.imagen_ancho_px === null, 'D cancelado no aplica');
  assert(!cargaFondoPendiente, 'sin pendiente tras quitar');

  /* Hoja invalida: desmarca, no se confirma y bloquea exportar. */
  E('cal-origen-confirmado').checked = true; leerCalibracion('confirmado');
  assert(!exportBloqueada(), 'valida antes de invalidar');
  E('cal-hoja-ancho').value = '-5'; leerCalibracion('hoja');
  assert(!calibracion.origen_confirmado, 'invalida desmarca');
  E('cal-origen-confirmado').checked = true; leerCalibracion('confirmado');
  assert(!calibracion.origen_confirmado &&
         !E('cal-origen-confirmado').checked, 'no confirmar invalida');
  assert(exportBloqueada(), 'invalida bloquea export');
  /* DPI bajo sin mm en ese eje tambien invalida. */
  E('cal-hoja-ancho').value = ''; E('cal-dpi-x').value = '72';
  leerCalibracion('hoja');
  E('cal-origen-confirmado').checked = true; leerCalibracion('confirmado');
  assert(!calibracion.origen_confirmado, 'dpi bajo no confirma');
  assert(exportBloqueada(), 'dpi bajo bloquea');
  /* Corregir y reconfirmar origen y tamano: export libre. */
  E('cal-dpi-x').value = ''; E('cal-hoja-ancho').value = '190';
  leerCalibracion('hoja');
  assert(!calibracion.origen_confirmado, 'corregir no confirma solo');
  E('cal-origen-confirmado').checked = true; leerCalibracion('confirmado');
  assert(!exportBloqueada(), 'reconfirmada exporta');
  /* Escala borrada/0 invalida igual. */
  E('cal-escala-x').value = '0'; leerCalibracion('escala');
  assert(!calibracion.origen_confirmado, 'escala 0 desmarca');
  E('cal-origen-confirmado').checked = true; leerCalibracion('confirmado');
  assert(!calibracion.origen_confirmado, 'escala 0 no confirma');
  assert(exportBloqueada(), 'escala 0 bloquea');
  console.log('CARRERA DOM OK');
})().catch(function (e) {
  console.error(e && e.stack || e);
  process.exit(1);
});
"""
        r = _correr_node(fake_dom + script + chequeos)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("CARRERA DOM OK", r.stdout)


class EscrituraAtomicaTest(unittest.TestCase):
    def test_reemplaza_y_conserva_modo_y_enlace(self):
        from md2gcode.escritura_atomica import (
            escribir_bytes_atomico, escribir_texto_atomico)
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            destino = td / "salida.gcode"
            destino.write_text("viejo", encoding="utf-8")
            os.chmod(destino, 0o640)
            escribir_texto_atomico(destino, "nuevo")
            self.assertEqual(destino.read_text(encoding="utf-8"), "nuevo")
            self.assertEqual(os.stat(destino).st_mode & 0o777, 0o640)
            enlace = td / "enlace.gcode"
            enlace.symlink_to(destino)
            escribir_bytes_atomico(enlace, b"por enlace")
            self.assertTrue(enlace.is_symlink())
            self.assertEqual(destino.read_bytes(), b"por enlace")
            self.assertEqual(
                [p.name for p in td.iterdir() if p.name.endswith(".tmp")],
                [])

    def test_fallo_en_reemplazo_deja_el_anterior_intacto(self):
        from md2gcode.escritura_atomica import escribir_texto_atomico
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            destino = td / "salida.gcode"
            destino.write_text("anterior entero", encoding="utf-8")
            with mock.patch("md2gcode.escritura_atomica.os.replace",
                            side_effect=OSError("disco lleno")):
                with self.assertRaises(OSError):
                    escribir_texto_atomico(destino, "nuevo a medias")
            self.assertEqual(destino.read_text(encoding="utf-8"),
                             "anterior entero")
            self.assertEqual([p.name for p in td.iterdir()],
                             ["salida.gcode"])

    def test_salidas_del_editor_atomicas(self):
        from md2gcode.bloques import (
            generar_gcode_bloques, generar_pdf_bloques)
        from md2gcode.coordenadas import exportar_campos_json
        from md2gcode.editor import Params, render_pdf
        from md2gcode.faltantes import generar_plantilla
        layout = {"blocks": [{
            "id": "b1", "tipo": "parrafo", "x": 80, "y": 60,
            "ancho": 600, "alto": 40, "rotacion": 0, "escala": 1,
            "contenido": "Hola mundo",
            "estilo": {"fuente": "sans", "tamano": 12,
                       "alineacion": "left", "sangria": 20}}],
            "perfil": {"pagina": {"ancho": 800, "alto": 1100},
                       "parrafo": {"espacio_renglones": 6}}}
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            ruta_layout = td / "layout.json"
            ruta_layout.write_text(json.dumps(layout), encoding="utf-8")
            salidas = []
            gcode = td / "salida.gcode"
            gcode.write_text("anterior", encoding="utf-8")
            salidas.append((gcode, b"anterior",
                            lambda: generar_gcode_bloques(
                                ruta_layout, gcode)))
            pdf = td / "salida.pdf"
            pdf.write_bytes(b"anterior")
            salidas.append((pdf, b"anterior",
                            lambda: generar_pdf_bloques(ruta_layout, pdf)))
            campos = td / "campos.json"
            campos.write_text("anterior", encoding="utf-8")
            salidas.append((campos, b"anterior",
                            lambda: exportar_campos_json(
                                [{"x": 10, "y": 10, "text": "Hola",
                                  "size": 5}], campos)))
            pdf_editor = td / "editor.pdf"
            pdf_editor.write_bytes(b"anterior")
            salidas.append((pdf_editor, b"anterior",
                            lambda: render_pdf("Hola", Params(),
                                               pdf_editor)))
            plantilla = td / "plantilla.json"
            plantilla.write_text("anterior", encoding="utf-8")
            salidas.append((plantilla, b"anterior",
                            lambda: generar_plantilla(["="], plantilla)))
            for destino, anterior, generar in salidas:
                with self.subTest(destino=destino.name):
                    with mock.patch(
                            "md2gcode.escritura_atomica.os.replace",
                            side_effect=OSError("fallo")):
                        with self.assertRaises(OSError):
                            generar()
                    self.assertEqual(destino.read_bytes(), anterior)
                    # Y sin el fallo, genera de verdad.
                    generar()
                    self.assertNotEqual(destino.read_bytes(), anterior)
            self.assertEqual(
                [p.name for p in td.iterdir() if p.name.endswith(".tmp")],
                [])


if __name__ == "__main__":
    unittest.main()
