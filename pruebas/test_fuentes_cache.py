import json
import tempfile
import unittest
from pathlib import Path

from md2gcode import fonts


class TestFuentesCache(unittest.TestCase):
    def setUp(self):
        fonts._CUSTOM_FONT_CACHE.clear()
        self._tmp = tempfile.TemporaryDirectory()
        self.ruta = Path(self._tmp.name) / "fuente.json"

    def tearDown(self):
        fonts._CUSTOM_FONT_CACHE.clear()
        self._tmp.cleanup()

    def test_fuente_invalida_corregida_misma_ruta(self):
        self.ruta.write_text("{ JSON inválido", encoding="utf-8")
        self.assertIsNone(fonts._load_custom_font(str(self.ruta)))

        esperada = {"glyphs": {"A": []}}
        self.ruta.write_text(json.dumps(esperada), encoding="utf-8")
        self.assertEqual(fonts._load_custom_font(str(self.ruta)), esperada)

    def test_fuente_valida_modificada_misma_ruta(self):
        primera = {"glyphs": {"A": []}}
        self.ruta.write_text(json.dumps(primera), encoding="utf-8")
        self.assertEqual(fonts._load_custom_font(str(self.ruta)), primera)

        segunda = {"glyphs": {"B": []}}
        self.ruta.write_text(json.dumps(segunda), encoding="utf-8")
        self.assertEqual(fonts._load_custom_font(str(self.ruta)), segunda)


if __name__ == "__main__":
    unittest.main()
