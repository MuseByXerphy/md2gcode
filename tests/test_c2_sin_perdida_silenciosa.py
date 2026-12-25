"""C2: ningún carácter se pierde en silencio en la fuente sans.

Reproduce el fallo de revisión: con sans (futural) «año» generaba
menos trazos que «ano» (ñ omitida) y terminaba [OK]; «canción»
perdía la ó. _comprobar_faltantes retornaba temprano si la fuente no
era custom. Tras el fix:
 - los 16 compuestos españoles se trazan como la vista previa;
 - cualquier carácter fuera de ASCII imprimible + esos 16 da error
   claro nombrándolo, en bloques y en coordenadas, sin escribir salida.
"""
import json
import os
import tempfile
import unittest

from md2gcode import bloques


def _layout(texto, tipo="parrafo"):
    return {
        "blocks": [{
            "id": "b1", "tipo": tipo,
            "x": 100, "y": 100, "ancho": 600, "alto": 200,
            "rotacion": 0, "escala": 1,
            "contenido": texto,
            "estilo": {"fuente": "sans", "tamano": 26,
                       "alineacion": "left"},
        }],
        "perfil": {
            "pagina": {"ancho": 800, "alto": 1100},
            "parrafo": {"espacio_renglones": 6},
        },
    }


def _puntos(segs):
    return sum(len(s.pts) for s in segs)


class TestC2SinPerdidaSilenciosa(unittest.TestCase):
    def test_anio_no_pierde_trazos(self):
        seg_ano, _, _ = bloques._segmentos_bloques(
            _layout("ano"), font_key="sans")
        seg_anio, _, _ = bloques._segmentos_bloques(
            _layout("año"), font_key="sans")
        self.assertGreater(
            _puntos(seg_anio), _puntos(seg_ano),
            "año debe tener más trazos que ano (ñ compuesta)")

    def test_cancion_no_pierde_acento(self):
        seg_plana, _, _ = bloques._segmentos_bloques(
            _layout("cancion"), font_key="sans")
        seg_acento, _, _ = bloques._segmentos_bloques(
            _layout("canción"), font_key="sans")
        self.assertGreater(
            _puntos(seg_acento), _puntos(seg_plana),
            "canción debe tener más trazos que cancion (ó compuesta)")

    def test_compuestos_producen_trazos(self):
        for ch in "áéíóúüñÁÉÍÓÚÜÑ¡¿":
            with self.subTest(ch=ch):
                segs, _, _ = bloques._segmentos_bloques(
                    _layout(ch), font_key="sans")
                self.assertGreater(
                    _puntos(segs), 0,
                    "el compuesto %r no produce trazos" % ch)

    def test_nfd_compone_igual_que_nfc(self):
        import unicodedata
        nfd = unicodedata.normalize("NFD", "año canción")
        segs, _, _ = bloques._segmentos_bloques(
            _layout(nfd), font_key="sans")
        segs_nfc, _, _ = bloques._segmentos_bloques(
            _layout("año canción"), font_key="sans")
        self.assertEqual(_puntos(segs), _puntos(segs_nfc))

    def test_ascii_sigue_funcionando(self):
        segs, _, _ = bloques._segmentos_bloques(
            _layout("Hola mundo 123"), font_key="sans")
        self.assertGreater(_puntos(segs), 0)

    def test_caracter_sin_glifo_da_error_bloques(self):
        with self.assertRaisesRegex(ValueError, r"ç"):
            bloques._segmentos_bloques(
                _layout("ç"), font_key="sans")

    def test_caracter_sin_glifo_menciona_bloque(self):
        with self.assertRaisesRegex(ValueError, r"b1"):
            bloques._segmentos_bloques(
                _layout("ç"), font_key="sans")

    def test_render_bloques_falla_antes_de_escribir(self):
        with self.assertRaisesRegex(ValueError, r"ç"):
            bloques.render_bloques(_layout("ç"), font_key="sans")

    def test_generar_gcode_no_escribe_si_falta_glifo(self):
        with tempfile.TemporaryDirectory() as d:
            ruta_json = os.path.join(d, "layout.json")
            ruta_out = os.path.join(d, "out.gcode")
            with open(ruta_json, "w", encoding="utf-8") as f:
                json.dump(_layout("ç"), f)
            with self.assertRaisesRegex(ValueError, r"ç"):
                bloques.generar_gcode_bloques(ruta_json, ruta_out)
            self.assertFalse(
                os.path.exists(ruta_out),
                "no debe quedar G-code a medias")

    def test_campos_a_gcode_con_acento(self):
        campos = [{"x": 50, "y": 100, "text": "año canción",
                   "size": 10, "align": "left"}]
        gcode = bloques.campos_a_gcode(campos, font_key="sans")
        self.assertIn("G", gcode)

    def test_campos_a_gcode_caracter_sin_glifo(self):
        campos = [{"x": 50, "y": 100, "text": "ç",
                   "size": 10, "align": "left"}]
        with self.assertRaisesRegex(ValueError, r"ç"):
            bloques.campos_a_gcode(campos, font_key="sans")


if __name__ == "__main__":
    unittest.main()