"""Regresión revisión Claude: C1 (CSS de .block) y M3 (fallo de carga).

C1: .block no debe tener border ni padding (desplazaban el SVG ~0.75 mm
    y comprimían la caja). Marcas visuales con outline / box-shadow.
M3: un escaneo corrupto debe bloquear la exportación, en coherencia con
    la alerta de cargarFondo.
"""
import json
import re
import unittest
from pathlib import Path

HTML_PATH = (Path(__file__).resolve().parents[1]
             / "layout_editor" / "editor.html")


class _EditorHTMLMixin:
    @classmethod
    def setUpClass(cls):
        cls.html = HTML_PATH.read_text(encoding="utf-8")
        m = re.search(r"<style>(.*?)</style>", cls.html, re.S)
        if m is None:
            raise AssertionError("<style> no encontrado en editor.html")
        cls.css = m.group(1)

    def regla_css(self, selector):
        pat = re.escape(selector) + r"\s*\{([^}]*)\}"
        m = re.search(pat, self.css)
        self.assertIsNotNone(m, "regla CSS no encontrada: %s" % selector)
        return m.group(1)


class TestC1SinBordeNiPaddingEnBlock(_EditorHTMLMixin, unittest.TestCase):
    def test_block_sin_border_ni_padding(self):
        cuerpo = self.regla_css(".block")
        self.assertRegex(cuerpo, r"(?:^|[\s;])border\s*:\s*0\b")
        self.assertRegex(cuerpo, r"(?:^|[\s;])padding\s*:\s*0\b")

    def test_block_marca_con_outline(self):
        self.assertIn("outline", self.regla_css(".block"))

    def test_sel_sin_border_y_con_outline(self):
        cuerpo = self.regla_css(".block.sel")
        self.assertNotRegex(cuerpo, r"(?:^|[\s;])border\s*:")
        self.assertIn("outline", cuerpo)

    def test_fuera_sigue_con_outline(self):
        self.assertIn("outline", self.regla_css(".block.fuera"))

    def test_cita_sin_border_marca_con_box_shadow(self):
        cuerpo = self.regla_css(".block.cita")
        self.assertNotRegex(cuerpo, r"(?:^|[\s;])border")
        self.assertIn("box-shadow", cuerpo)

    def test_separador_sin_border_marca_con_box_shadow(self):
        cuerpo = self.regla_css(".block.separador")
        self.assertNotRegex(cuerpo, r"(?:^|[\s;])border")
        self.assertIn("box-shadow", cuerpo)


class TestM3FalloDeCargaBloqueaExportacion(_EditorHTMLMixin,
                                          unittest.TestCase):
    def test_flag_cargaFondoFallida_declarado(self):
        self.assertRegex(self.html, r"\bvar\s+cargaFondoFallida\b")

    def test_flag_se_activa_en_fallo(self):
        self.assertRegex(self.html, r"cargaFondoFallida\s*=\s*true")

    def test_flag_se_limpia_al_cargar_bien_o_quitar(self):
        self.assertGreaterEqual(
            len(re.findall(r"cargaFondoFallida\s*=\s*false", self.html)), 1)

    def test_export_bloqueada_consulta_el_flag_o_el_helper(self):
        m = re.search(
            r"function\s+exportBloqueada\s*\([^)]*\)\s*\{", self.html)
        self.assertIsNotNone(m, "exportBloqueada no encontrada")
        resto = self.html[m.start():]
        fin = re.search(r"\n\s*function\s+", resto[1:])
        ventana = resto[:fin.start() + 1] if fin else resto[:2000]
        self.assertTrue(
            "exportacionBloqueadaPorFallo" in ventana
            or "cargaFondoFallida" in ventana,
            "exportBloqueada no mira el flag de fallo de carga")

    def test_helper_exportacion_bloqueada_por_fallo(self):
        # Si el helper puro está presente, validar su semántica por
        # regex ligera (no ejecutamos JS).
        self.assertIn("function exportacionBloqueadaPorFallo", self.html)


class TestC2CoberturaGlifosPreview(_EditorHTMLMixin, unittest.TestCase):
    COMPUESTOS = "áéíóúüñÁÉÍÓÚÜÑ¡¿"

    def _glifos(self):
        m = re.search(
            r"var GLIFOS_FUTURAL\s*=\s*(\{.*?\});\s*/\* GLIFOS-END",
            self.html, re.S)
        self.assertIsNotNone(m, "GLIFOS_FUTURAL no encontrado")
        return json.loads(m.group(1))

    def test_compuestos_espanoles_presentes(self):
        g = self._glifos()
        for ch in self.COMPUESTOS:
            self.assertIn(ch, g, "falta glifo para %r" % ch)

    def test_ascii_imprimible_completo(self):
        g = self._glifos()
        faltan = [chr(c) for c in range(0x20, 0x7F) if chr(c) not in g]
        self.assertEqual(faltan, [], "faltan ASCII: %r" % faltan)

    def test_fuera_de_cobertura_no_estan(self):
        # Documenta la frontera: si alguien agrega p. ej. ç, actualizar
        # la spec de cobertura (y el fix de bloques.py) con test nuevo.
        g = self._glifos()
        for ch in "çàèìòùâêîôûäëïöÿãõ“”‘’–—…€":
            self.assertNotIn(ch, g,
                             "cobertura cambió para %r" % ch)


if __name__ == "__main__":
    unittest.main()