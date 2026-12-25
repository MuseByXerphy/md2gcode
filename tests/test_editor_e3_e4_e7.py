"""E3 (propuesta de origen), E4 (preview SVG futural) y E7 (Tk).

E3: el origen propuesto centra la hoja física conocida (mm o px/DPI,
con escala) en el área útil, no una carta fija; cambiar origen,
escala, tamaño de hoja, escaneo o importar un layout desmarca la
confirmación y exportar sigue bloqueado sin confirmar.

E4: la vista previa de bloques dibuja segmentos Hershey futural
embebidos (generados desde el paquete, ASCII + español compuesto),
con wrap/alineación/tamaño de bloques.py; carácter no embebido se
marca, no se finge con fuente del navegador.

E7: la pestaña Coordenadas no genera G-code con tamaño de guía sin
confirmar (DPI ausente/<150 sin mm confirmados) y desmarca
«Confirmo origen» al cambiar hoja/origen/escala/rotación/guía.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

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


class E3OrigenPropuestoTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "sin node para el JS puro")
    def test_propuesta_centrada_segun_hoja_y_escala(self):
        chequeos = """
function cerca(a, b, msg) {
  if (Math.abs(a - b) > 1e-6) throw new Error(msg + ': ' + a + ' != ' + b);
}
/* A4: centra la hoja física, no la carta fija de antes. */
var cal = {activa: true, hoja_ancho_mm: 210, hoja_alto_mm: 297,
           escala_x: 1, escala_y: 1, origen_confirmado: true};
var p = origenPropuesto(cal);
cerca(p.x, -17.5, 'A4 x'); cerca(p.y, -43.5, 'A4 y');
/* Carta con escala 0.5: la propuesta sigue a la escala. */
cal = {activa: true, hoja_ancho_mm: 215.9, hoja_alto_mm: 279.4,
       escala_x: 0.5, escala_y: 0.5};
p = origenPropuesto(cal);
cerca(p.x, (175 - 215.9 * 0.5) / 2, 'carta escala x');
cerca(p.y, (210 - 279.4 * 0.5) / 2, 'carta escala y');
/* Hoja derivada de px/DPI. */
cal = {activa: true, imagen_ancho_px: 2480, imagen_alto_px: 3508,
       dpi_archivo_x: 300, dpi_archivo_y: 300, escala_x: 1, escala_y: 1};
p = origenPropuesto(cal);
cerca(p.x, (175 - 2480 / 300 * 25.4) / 2, 'dpi x');
cerca(p.y, (210 - 3508 / 300 * 25.4) / 2, 'dpi y');
/* Sin tamaño conocido no hay propuesta; aplicar desmarca. */
if (origenPropuesto({activa: true}) !== null) throw new Error('sin hoja');
if (origenPropuesto({activa: false, hoja_ancho_mm: 210,
                     hoja_alto_mm: 297}) !== null) throw new Error('inactiva');
cal = {activa: true, hoja_ancho_mm: 200, hoja_alto_mm: 275,
       escala_x: 1, escala_y: 1, origen_confirmado: true};
if (!aplicarPropuestaOrigen(cal)) throw new Error('aplicar');
cerca(cal.origen_x_mm, -12.5, 'aplicado x');
cerca(cal.origen_y_mm, -32.5, 'aplicado y');
if (cal.origen_confirmado) throw new Error('aplicar debe desmarcar');
cal.origen_confirmado = true;
invalidarConfirmacionOrigen(cal);
if (cal.origen_confirmado) throw new Error('invalidar debe desmarcar');
console.log('E3 PURO OK');
"""
        r = _correr_node(_puro() + chequeos)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("E3 PURO OK", r.stdout)

    @unittest.skipUnless(shutil.which("node"), "sin node para el JS")
    def test_dom_desmarca_confirmacion(self):
        html = HTML.read_text(encoding="utf-8")
        script = html.split("<script>")[1].split("</script>")[0]
        fake_dom = """
var _els = {};
function _el() {
  return {style: {}, dataset: {}, children: [], value: '',
          checked: false, textContent: '', innerHTML: '', className: '',
          title: '',
          appendChild: function (c) { this.children.push(c); },
          remove: function () {},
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
/* Escribir el tamaño y activar propone el origen centrado de esa hoja. */
E('cal-hoja-ancho').value = '200'; E('cal-hoja-alto').value = '275';
leerCalibracion('hoja');
E('cal-activa').checked = true; leerCalibracion('activa');
cerca(calibracion.origen_x_mm, -12.5, 'propuesto x');
cerca(calibracion.origen_y_mm, -32.5, 'propuesto y');
assert(!calibracion.origen_confirmado, 'propuesta sin confirmar');
assert(E('cal-origen-x').value === -12.5, 'campo origen actualizado');
/* Confirmar: exportar ya no bloquea. */
E('cal-origen-confirmado').checked = true; leerCalibracion('confirmado');
assert(calibracion.origen_confirmado, 'confirmado');
assert(!exportBloqueada(), 'export libre confirmado');
/* Opacidad no desmarca; escala sí y recentra la propuesta. */
leerCalibracion('opacidad');
assert(calibracion.origen_confirmado, 'opacidad no desmarca');
E('cal-escala-x').value = '0.5'; leerCalibracion('escala');
assert(!calibracion.origen_confirmado, 'escala desmarca');
assert(!E('cal-origen-confirmado').checked, 'checkbox desmarcado');
cerca(calibracion.origen_x_mm, 37.5, 'recentrado con escala');
assert(exportBloqueada(), 'export bloqueado sin confirmar');
/* Origen tecleado a mano: hoja nueva desmarca pero no lo sobrescribe. */
E('cal-origen-x').value = '0'; E('cal-origen-y').value = '0';
leerCalibracion('origen');
E('cal-origen-confirmado').checked = true; leerCalibracion('confirmado');
E('cal-hoja-ancho').value = '190'; leerCalibracion('hoja');
assert(!calibracion.origen_confirmado, 'hoja desmarca');
cerca(calibracion.origen_x_mm, 0, 'origen manual intacto');
/* Botón de propuesta: recentra aunque hubiera origen manual. */
proponerOrigen();
cerca(calibracion.origen_x_mm, (175 - 190 * 0.5) / 2, 'boton propone');
assert(!calibracion.origen_confirmado, 'propuesta sin confirmar');
/* Layout importado: origen intacto, confirmación no válida. */
loadJSON(JSON.stringify({blocks: [], perfil: perfil, calibracion: {
  activa: true, hoja_ancho_mm: 210, hoja_alto_mm: 297,
  origen_x_mm: 1, origen_y_mm: 2, escala_x: 1, escala_y: 1,
  opacidad: 0.4, origen_confirmado: true}}));
cerca(calibracion.origen_x_mm, 1, 'importado intacto');
assert(!calibracion.origen_confirmado, 'importado desmarca');
assert(exportBloqueada(), 'importado bloqueado hasta reconfirmar');
console.log('E3 DOM OK');
"""
        r = _correr_node(fake_dom + script + chequeos)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("E3 DOM OK", r.stdout)

    def test_sin_origen_carta_fijo(self):
        html = HTML.read_text(encoding="utf-8")
        self.assertNotIn('value="-20.45"', html)
        self.assertNotIn('value="-34.7"', html)
        self.assertIn("proponerOrigen()", html)


class E4PreviewFuturalTest(unittest.TestCase):
    def _generador(self):
        ruta = RAIZ / "layout_editor" / "generar_glifos_preview.py"
        spec = importlib.util.spec_from_file_location("gen_glifos", ruta)
        modulo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(modulo)
        return modulo

    def test_glifos_embebidos_generados_desde_el_paquete(self):
        gen = self._generador()
        glifos = gen.generar_glifos()
        html = HTML.read_text(encoding="utf-8")
        self.assertIn(gen.seccion_js(glifos), html)
        # 95 ASCII imprimibles + 16 de español compuesto.
        self.assertEqual(len(glifos), 111)
        for ch in "áéíóúüñÁÉÍÓÚÜÑ¡¿":
            self.assertIn(ch, glifos)
        # ASCII tal cual del paquete a altura de caja 1.
        from HersheyFonts import HersheyFonts
        hf = HersheyFonts()
        hf.load_default_font("futural")
        hf.normalize_rendering(1.0)
        for ch in "Ag%":
            esperado = [[round(x, 4) for p in t for x in p]
                        for t in hf.strokes_for_text(ch) if len(t) >= 2]
            self.assertEqual(glifos[ch][1], esperado, ch)
        # Español: mismo avance que la base y trazo extra (diacrítico),
        # salvo ¡/¿ que son !/? girados (misma caja).
        self.assertEqual(glifos["ñ"][0], glifos["n"][0])
        self.assertGreater(len(glifos["ñ"][1]), len(glifos["n"][1]))
        self.assertEqual(len(glifos["¡"][1]), len(glifos["!"][1]))

    @unittest.skipUnless(shutil.which("node"), "sin node para el JS puro")
    def test_wrap_ancho_y_alineacion_como_el_motor(self):
        from md2gcode.fonts import TextEngine
        from md2gcode.jitter import HumanJitterConfig
        eng = TextEngine("sans", jitter=HumanJitterConfig(enabled=False))
        texto = "Hola mundo esto es una prueba de wrap con palabras"
        esperado_lineas = [" ".join(w) for w in eng.wrap(texto.split(), 200, 26)]
        esperado_ancho = eng.text_width("Hola mundo", 26)
        chequeos = f"""
function cerca(a, b, msg) {{
  if (Math.abs(a - b) > 0.01) throw new Error(msg + ': ' + a + ' != ' + b);
}}
cerca(anchoTextoPreview('Hola mundo', 26), {esperado_ancho}, 'ancho motor');
var perfil = {{parrafo: {{espacio_renglones: 6}}}};
var b = {{tipo: 'parrafo', ancho: 200, alto: 200,
          contenido: {json.dumps(texto)},
          estilo: {{tamano: 26, alineacion: 'left'}}}};
var lineas = lineasBloquePreview(b, perfil, 0.1);
var esperado = {json.dumps(esperado_lineas)};
if (JSON.stringify(lineas) !== JSON.stringify(esperado)) {{
  throw new Error('wrap: ' + JSON.stringify(lineas) +
                  ' != ' + JSON.stringify(esperado));
}}
/* Código sin envolver; lista con guion como bloques.py. */
b = {{tipo: 'codigo', ancho: 50, alto: 80,
      contenido: 'una linea muy larga de codigo\\notra',
      estilo: {{tamano: 22, alineacion: 'left'}}}};
if (lineasBloquePreview(b, perfil, 0.1).length !== 2) throw new Error('codigo');
b = {{tipo: 'lista', ancho: 400, alto: 80, contenido: ['uno', 'dos'],
      estilo: {{tamano: 26, alineacion: 'left'}}}};
if (textoBloquePreview(b) !== '- uno\\n- dos') throw new Error('lista');
/* Alineación centrada: dx = (ancho - ancho real) / 2 como segments(). */
b = {{tipo: 'titulo', ancho: 400, alto: 60, contenido: 'Hola',
      estilo: {{tamano: 43, alineacion: 'center'}}}};
var prev = svgBloquePreview(b, perfil, 0.1);
var m = prev.svg.match(/<path d="M([\\d.-]+) ([\\d.-]+)/);
if (!m) throw new Error('sin path');
var dx = (400 - anchoTextoPreview('Hola', 43)) / 2;
cerca(parseFloat(m[1]), dx + GLIFOS_FUTURAL['H'][1][0][0] * 43, 'centrado x');
/* Separador a media caja. */
b = {{tipo: 'separador', ancho: 300, alto: 4, contenido: '',
      estilo: {{tamano: 26, alineacion: 'left'}}}};
if (svgBloquePreview(b, perfil, 0.1).svg.indexOf('M0 2L300 2') < 0) {{
  throw new Error('separador');
}}
console.log('E4 WRAP OK');
"""
        r = _correr_node(_puro() + chequeos)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("E4 WRAP OK", r.stdout)

    @unittest.skipUnless(shutil.which("node"), "sin node para el JS puro")
    def test_no_embebido_marcado_y_espanol_compuesto(self):
        chequeos = """
var perfil = {parrafo: {espacio_renglones: 6}};
var b = {tipo: 'parrafo', ancho: 500, alto: 80,
         contenido: 'Niño á €',
         estilo: {tamano: 26, alineacion: 'left'}};
var prev = svgBloquePreview(b, perfil, 0.1);
if (JSON.stringify(prev.faltantes) !== '["€"]') {
  throw new Error('faltantes: ' + JSON.stringify(prev.faltantes));
}
if (prev.svg.indexOf('class="no-embebido"') < 0) throw new Error('sin marca');
if (prev.svg.indexOf('<text') >= 0) throw new Error('fuente navegador');
if (prev.compuestos.indexOf('ñ') < 0 || prev.compuestos.indexOf('á') < 0) {
  throw new Error('compuestos: ' + JSON.stringify(prev.compuestos));
}
console.log('E4 MARCA OK');
"""
        r = _correr_node(_puro() + chequeos)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("E4 MARCA OK", r.stdout)

    def test_html_sin_fuente_navegador_en_bloques(self):
        html = HTML.read_text(encoding="utf-8")
        self.assertIn("txt.innerHTML = preview.svg", html)
        self.assertNotIn("txt.textContent = display(b)", html)
        self.assertIn('id="preview-aviso"', html)


class E7BloqueoPuroTest(unittest.TestCase):
    def test_guia_requiere_confirmar_mm(self):
        from md2gcode.editor_vistas import guia_requiere_confirmar_mm
        self.assertFalse(guia_requiere_confirmar_mm(None))
        self.assertFalse(guia_requiere_confirmar_mm({"tipo": "pdf"}))
        self.assertFalse(guia_requiere_confirmar_mm(
            {"tipo": "imagen", "dpi": (300, 300)}))
        self.assertFalse(guia_requiere_confirmar_mm(
            {"tipo": "imagen", "dpi": 150}))
        self.assertTrue(guia_requiere_confirmar_mm(
            {"tipo": "imagen", "dpi": None}))
        self.assertTrue(guia_requiere_confirmar_mm(
            {"tipo": "imagen", "dpi": (72, 72)}))
        self.assertTrue(guia_requiere_confirmar_mm(
            {"tipo": "imagen", "dpi": (300, 72)}))
        self.assertTrue(guia_requiere_confirmar_mm({"tipo": "otro"}))

    def test_bloqueo_gcode(self):
        from md2gcode.editor_vistas import bloqueo_gcode_coordenadas
        baja = {"tipo": "imagen", "dpi": (72, 72)}
        # M1: sin mm escritos bloquea aunque se confirme.
        self.assertIn("escribe el ancho",
                      bloqueo_gcode_coordenadas(baja, True, True))
        self.assertIn("sin confirmar",
                      bloqueo_gcode_coordenadas(baja, False, True,
                                                guia_mm_escrito=True))
        self.assertIn("origen",
                      bloqueo_gcode_coordenadas(baja, True, False,
                                                guia_mm_escrito=True))
        self.assertIsNone(bloqueo_gcode_coordenadas(
            baja, True, True, guia_mm_escrito=True))
        self.assertIsNone(bloqueo_gcode_coordenadas(None, True, True))
        self.assertIn("origen",
                      bloqueo_gcode_coordenadas(None, True, False))
        # Hoja inválida bloquea aunque todo esté confirmado.
        self.assertIn("inválida",
                      bloqueo_gcode_coordenadas(None, True, True,
                                                hoja_valida=False))


@unittest.skipUnless(os.environ.get("DISPLAY"),
                     "sin display para Tk (correr con xvfb-run)")
class E7PestanaCoordenadasTkTest(unittest.TestCase):
    def setUp(self):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.root = tk.Tk()
        self.root.geometry("1000x750")
        self.errores, self.infos = [], []
        self.guardados = []
        self.abrir = [None]
        self.guardar = [None]

        class Mensajes:
            def showerror(_s, titulo, texto):
                self.errores.append((titulo, texto))

            def showinfo(_s, titulo, texto):
                self.infos.append((titulo, texto))

        class Dialogos:
            def askopenfilename(_s, **_kw):
                return self.abrir[0]

            def asksaveasfilename(_s, **_kw):
                self.guardados.append(self.guardar[0])
                return self.guardar[0]

        self.mensajes, self.dialogos = Mensajes(), Dialogos()
        self._nueva_pestana()

    def tearDown(self):
        self.root.destroy()

    def _nueva_pestana(self):
        from md2gcode.editor_vistas import construir_pestana_coordenadas
        if hasattr(self, "pestana"):
            self.pestana.destroy()
        self.pestana = construir_pestana_coordenadas(
            self.root, self.tk, self.ttk, self.dialogos, self.mensajes)
        self.pestana.pack(fill="both", expand=True)
        self.root.update_idletasks()
        self.root.update()

    def _widgets(self, clase=None, texto=None):
        salida = []

        def recorrer(w):
            for hijo in w.winfo_children():
                if clase is None or hijo.winfo_class() == clase:
                    if texto is None:
                        salida.append(hijo)
                    else:
                        try:
                            if hijo.cget("text") == texto:
                                salida.append(hijo)
                        except Exception:
                            pass
                recorrer(hijo)

        recorrer(self.pestana)
        return salida

    def _check(self, texto):
        return self._widgets("TCheckbutton", texto)[0]

    def _var_check(self, texto):
        return int(self.root.getvar(self._check(texto).cget("variable")))

    def _boton(self, texto):
        return self._widgets("TButton", texto)[0]

    def _entradas(self):
        # Orden de creación: ancho, alto, origen x/y, escala x/y,
        # texto, size, max width.
        return self._widgets("TEntry")

    def _poner(self, entrada, valor):
        self.root.setvar(entrada.cget("textvariable"), valor)
        self.root.update_idletasks()

    def test_cambios_desmarcan_confirmo_origen(self):
        entradas = self._entradas()
        ancho, alto = entradas[0], entradas[1]
        origen_x, escala_x = entradas[2], entradas[4]
        confirmar = self._check("Confirmo origen")
        guia = "Confirmo tamaño guía (mm)"
        self.assertEqual(self._var_check(guia), 1)

        confirmar.invoke()
        self.assertEqual(self._var_check("Confirmo origen"), 1)
        self._poner(escala_x, "0.99")
        self.assertEqual(self._var_check("Confirmo origen"), 0,
                         "escala desmarca")

        confirmar.invoke()
        self._poner(origen_x, "-5")
        self.assertEqual(self._var_check("Confirmo origen"), 0,
                         "origen desmarca")

        confirmar.invoke()
        rot = self._widgets("TCombobox")[0]
        self._poner(rot, "90")
        self.assertEqual(self._var_check("Confirmo origen"), 0,
                         "rotación desmarca")
        self.assertEqual(self._var_check(guia), 1,
                         "girar no invalida el tamaño físico")
        # La hoja se intercambió al girar.
        self.assertEqual(self.root.getvar(ancho.cget("textvariable")),
                         "297.00")
        self.assertEqual(self.root.getvar(alto.cget("textvariable")),
                         "210.00")

        confirmar.invoke()
        self._poner(ancho, "250")
        self.assertEqual(self._var_check("Confirmo origen"), 0,
                         "hoja desmarca origen")
        self.assertEqual(self._var_check(guia), 0,
                         "editar tamaño desmarca guía")

    def test_guia_dpi_bajo_bloquea_hasta_confirmar_mm(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            alta = td / "alta.png"
            Image.new("RGB", (248, 351), "white").save(
                alta, dpi=(300, 300))
            baja = td / "baja.png"
            Image.new("RGB", (100, 140), "white").save(baja)
            salida = td / "salida.gcode"
            self.guardar[0] = str(salida)

            # Guía con DPI bueno: tamaño confirmado, origen desmarcado.
            self._check("Confirmo origen").invoke()
            self.abrir[0] = str(alta)
            self._boton("Cargar guía...").invoke()
            self.root.update()
            self.assertEqual(self._var_check("Confirmo tamaño guía (mm)"), 1)
            self.assertEqual(self._var_check("Confirmo origen"), 0,
                             "guía nueva desmarca origen")

            # Guía sin DPI: tamaño sin confirmar.
            self._nueva_pestana()
            self.abrir[0] = str(baja)
            self._boton("Cargar guía...").invoke()
            self.root.update()
            self.assertEqual(self._var_check("Confirmo tamaño guía (mm)"), 0)
            self.assertEqual(self._var_check("Confirmo origen"), 0)

            # M1: sin mm escritos el clic no crea campos y confirmar
            # las casillas no basta para generar.
            entradas = self._entradas()
            self.assertEqual(
                self.root.getvar(entradas[0].cget("textvariable")), "")
            self.assertEqual(
                self.root.getvar(entradas[1].cget("textvariable")), "")
            canvas = self._widgets("Canvas")[0]
            canvas.event_generate(
                "<Button-1>", x=124, y=canvas.winfo_height() // 2)
            self.root.update()
            self.assertEqual(self._widgets("Listbox")[0].size(), 0)
            self._check("Confirmo tamaño guía (mm)").invoke()
            self.assertEqual(self._var_check("Confirmo tamaño guía (mm)"), 0)
            self._check("Confirmo origen").invoke()
            self._boton("Generar G-code...").invoke()
            self.assertEqual(self.guardados, [])
            self.assertFalse(salida.exists())

            # Escribir mm (desmarca ambas), clic al centro, confirmar
            # las dos: genera.
            self._poner(entradas[0], "210")
            self._poner(entradas[1], "297")
            self.assertEqual(self._var_check("Confirmo origen"), 0)
            canvas.event_generate(
                "<Button-1>", x=124, y=canvas.winfo_height() // 2)
            self.root.update()
            self.assertEqual(self._widgets("Listbox")[0].size(), 1)
            self._check("Confirmo tamaño guía (mm)").invoke()
            self._check("Confirmo origen").invoke()
            self._boton("Generar G-code...").invoke()
            self.root.update()
            self.assertTrue(salida.exists(), self.errores)
            self.assertIn("G1", salida.read_text(encoding="utf-8"))

    def test_origen_propuesto_y_preservacion_manual(self):
        entradas = self._entradas()
        origen_x, origen_y = entradas[2], entradas[3]
        escala_x = entradas[4]
        self._poner(entradas[0], "215.9")
        self._poner(entradas[1], "279.4")
        ox = float(self.root.getvar(origen_x.cget("textvariable")))
        oy = float(self.root.getvar(origen_y.cget("textvariable")))
        self.assertAlmostEqual(ox, -20.45, places=3)
        self.assertAlmostEqual(oy, -34.7, places=3)
        self.assertEqual(self._var_check("Confirmo origen"), 0)

        # Cambiar escala recalcula si el origen no es manual.
        self._poner(escala_x, "0.5")
        ox = float(self.root.getvar(origen_x.cget("textvariable")))
        self.assertAlmostEqual(ox, (175 - 215.9 * 0.5) / 2, places=3)

        # Edición manual: no debe sobrescribirse posteriormente.
        self._poner(origen_x, "12.5")
        self._poner(escala_x, "0.75")
        ox = float(self.root.getvar(origen_x.cget("textvariable")))
        self.assertAlmostEqual(ox, 12.5, places=3)
        self.assertEqual(self._var_check("Confirmo origen"), 0)

    def test_boton_proponer_origen_reemplaza_origen_manual(self):
        entradas = self._entradas()
        ancho, alto = entradas[0], entradas[1]
        origen_x, origen_y = entradas[2], entradas[3]
        self._poner(ancho, "215.9")
        self._poner(alto, "279.4")
        self._poner(origen_x, "12.5")
        self._poner(origen_y, "34.5")
        self.assertEqual(self._var_check("Confirmo origen"), 0)
        self._check("Confirmo origen").invoke()
        self.assertEqual(self._var_check("Confirmo origen"), 1)
        self._boton("Proponer origen centrado").invoke()
        self.root.update()
        ox = float(self.root.getvar(origen_x.cget("textvariable")))
        oy = float(self.root.getvar(origen_y.cget("textvariable")))
        self.assertAlmostEqual(ox, (175.0 - 215.9) / 2.0, places=3)
        self.assertAlmostEqual(oy, (210.0 - 279.4) / 2.0, places=3)
        self.assertEqual(self._var_check("Confirmo origen"), 0)

    def test_hoja_invalida_desmarca_y_bloquea(self):
        entradas = self._entradas()
        ancho = entradas[0]
        self._check("Confirmo origen").invoke()
        self.assertEqual(self._var_check("Confirmo origen"), 1)
        self.assertEqual(self._var_check("Confirmo tamaño guía (mm)"), 1)

        # Hoja inválida: desmarca origen y tamaño, no se puede
        # reconfirmar mientras siga inválida y no exporta/genera.
        self._poner(ancho, "-5")
        self.assertEqual(self._var_check("Confirmo origen"), 0)
        self.assertEqual(self._var_check("Confirmo tamaño guía (mm)"), 0)
        self._check("Confirmo tamaño guía (mm)").invoke()
        self._check("Confirmo origen").invoke()
        self.assertEqual(self._var_check("Confirmo tamaño guía (mm)"), 0,
                         "no confirmar tamaño con hoja inválida")
        self.assertEqual(self._var_check("Confirmo origen"), 0,
                         "no confirmar origen con hoja inválida")

        canvas = self._widgets("Canvas")[0]
        canvas.event_generate(
            "<Button-1>", x=124, y=canvas.winfo_height() // 2)
        self.root.update()
        self._boton("Exportar JSON...").invoke()
        self.assertTrue(self.errores)
        self.assertIn("inválida", self.errores[-1][1])
        self.assertEqual(self.guardados, [])
        self._boton("Generar G-code...").invoke()
        self.assertIn("inválida", self.errores[-1][1])
        self.assertEqual(self.guardados, [])

        # Corregir no confirma solo: hay que reconfirmar las dos.
        self._poner(ancho, "210")
        self.assertEqual(self._var_check("Confirmo origen"), 0)
        self.assertEqual(self._var_check("Confirmo tamaño guía (mm)"), 0)
        self._check("Confirmo tamaño guía (mm)").invoke()
        self._check("Confirmo origen").invoke()
        self.assertEqual(self._var_check("Confirmo tamaño guía (mm)"), 1)
        self.assertEqual(self._var_check("Confirmo origen"), 1)


if __name__ == "__main__":
    unittest.main()
