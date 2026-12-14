"""Tests de ecuaciones.py (Ronda 2, Tarea A). Sin letra real."""
import unittest

from md2gcode import config, latex
from md2gcode.ecuaciones import componer, medir, caja_a_segmentos
from md2gcode.fonts import TextEngine
from md2gcode.jitter import HumanJitterConfig


class TestEcuaciones(unittest.TestCase):
    def setUp(self):
        config._configure_page("portrait")
        self.eng = TextEngine("sans", jitter=HumanJitterConfig(enabled=False))

    def test_letras_y_numeros(self):
        c = componer("x + 2 = 3", 5.0, self.eng)
        self.assertGreater(c.ancho, 0)
        self.assertGreater(len(c.segmentos), 0)

    def test_fraccion_simple(self):
        c = componer("\\frac{a}{b}", 5.0, self.eng)
        self.assertGreater(c.ascendentes, 0)
        self.assertGreater(c.descendentes, 0)

    def test_fraccion_anidada(self):
        c = componer("\\frac{\\frac{a}{b}}{c}", 5.0, self.eng)
        self.assertGreater(c.ascendentes + c.descendentes, 0)

    def test_superindice(self):
        c = componer("x^{2}", 5.0, self.eng)
        self.assertGreater(c.ascendentes, 0)

    def test_subindice(self):
        c = componer("x_{i}", 5.0, self.eng)
        self.assertGreater(c.descendentes, 0)

    def test_raiz(self):
        c = componer("\\sqrt{x}", 5.0, self.eng)
        self.assertGreater(c.ancho, 0)

    def test_raiz_con_indice(self):
        c = componer("\\sqrt[3]{x}", 5.0, self.eng)
        self.assertGreater(c.ancho, 0)

    def test_combinada(self):
        c = componer("\\frac{x^{2}+1}{\\sqrt{y}}", 5.0, self.eng)
        self.assertGreater(c.ancho, 0)
        self.assertGreater(c.ascendentes + c.descendentes, 0)

    def test_fallback(self):
        c = componer("\\unknownmacro", 5.0, self.eng)
        # No debe lanzar; con Hershey sin glifo para la macro, caja vacía.
        self.assertGreaterEqual(c.ancho, 0)

        # Contrato nuevo (regla v2):
        #  1) Con `eng`, el render usa glifos del motor y NO depende de matplotlib.
        #  2) Sin `eng`, no hay fuente del usuario para la letra → [].
        #  3) El fallback raster heredado (`latex_to_segments_legacy`) SÍ depende
        #     de matplotlib: con _HAS_MPL=False devuelve [].
        from unittest.mock import patch

        # (1) Con eng: _HAS_MPL=False NO impide el render con glifos.
        with patch.object(latex, "_HAS_MPL", False):
            segs = latex.latex_to_segments("$x$", 5.0, 10.0, 20.0, eng=self.eng)
            self.assertGreater(len(segs), 0,
                               "con eng debe renderizar con glifos aunque no haya matplotlib")
            self.assertGreater(latex.latex_width_mm("$x$", 5.0, eng=self.eng), 0.0)

        # (2) Sin eng: no hay fuente del usuario → no dibuja.
        self.assertEqual(latex.latex_to_segments("$x$", 5.0, 10.0, 20.0), [])

        # (3) Fallback raster heredado: sin matplotlib devuelve [].
        with patch.object(latex, "_HAS_MPL", False):
            self.assertEqual(
                latex.latex_to_segments_legacy("$x$", 5.0, 10.0, 20.0), [])

    def test_medidas_caja(self):
        w, asc, desc = medir("\\frac{a}{b}", 5.0, self.eng)
        self.assertGreater(w, 0)
        self.assertGreater(asc + desc, 0)

    def test_colocacion(self):
        c = componer("x", 5.0, self.eng)
        segs = caja_a_segmentos(c, 10.0, 20.0)
        self.assertGreater(len(segs), 0)


if __name__ == "__main__":
    unittest.main()