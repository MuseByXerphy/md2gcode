"""Regresión M1/M2 de la pestaña Tk de coordenadas."""

from __future__ import annotations

import unittest


class M1TamanoManualTest(unittest.TestCase):

    def test_imagen_72_dpi_exige_dimensiones(self):
        from md2gcode.editor_vistas import (
            guia_requiere_confirmar_mm,
            guia_mm_manual_valida,
        )

        info = {"tipo": "imagen", "dpi": (72, 72)}

        self.assertTrue(guia_requiere_confirmar_mm(info))
        self.assertFalse(guia_mm_manual_valida(info, "", ""))
        self.assertFalse(guia_mm_manual_valida(info, "210", ""))
        self.assertFalse(guia_mm_manual_valida(info, "", "297"))
        self.assertFalse(guia_mm_manual_valida(info, "0", "297"))
        self.assertFalse(guia_mm_manual_valida(info, "210", "-297"))
        self.assertTrue(guia_mm_manual_valida(info, "210", "297"))

    def test_pdf_y_dpi_suficiente_no_exigen_mm_manual(self):
        from md2gcode.editor_vistas import guia_mm_manual_valida

        self.assertTrue(guia_mm_manual_valida(
            {"tipo": "pdf"}, "", ""
        ))
        self.assertTrue(guia_mm_manual_valida(
            {"tipo": "imagen", "dpi": (300, 300)}, "", ""
        ))

    def test_confirmar_no_basta_si_no_se_escribieron_mm(self):
        from md2gcode.editor_vistas import bloqueo_gcode_coordenadas

        info = {"tipo": "imagen", "dpi": (72, 72)}

        self.assertIsNotNone(bloqueo_gcode_coordenadas(
            info, True, True,
            guia_mm_escrito=False,
        ))
        self.assertIsNone(bloqueo_gcode_coordenadas(
            info, True, True,
            guia_mm_escrito=True,
        ))


class M2OrigenPropuestoTest(unittest.TestCase):

    def test_carta_sin_escala(self):
        from md2gcode.editor_vistas import origen_propuesto

        x, y = origen_propuesto(215.9, 279.4)

        self.assertAlmostEqual(x, -20.45)
        self.assertAlmostEqual(y, -34.7)

    def test_a4_sin_escala(self):
        from md2gcode.editor_vistas import origen_propuesto

        x, y = origen_propuesto(210, 297)

        self.assertAlmostEqual(x, -17.5)
        self.assertAlmostEqual(y, -43.5)

    def test_carta_con_escala(self):
        from md2gcode.editor_vistas import origen_propuesto

        x, y = origen_propuesto(215.9, 279.4, 0.5, 0.5)

        self.assertAlmostEqual(x, (175 - 215.9 * 0.5) / 2)
        self.assertAlmostEqual(y, (210 - 279.4 * 0.5) / 2)

    def test_escalas_independientes(self):
        from md2gcode.editor_vistas import origen_propuesto

        x, y = origen_propuesto(200, 280, 0.5, 0.75)

        self.assertAlmostEqual(x, 37.5)
        self.assertAlmostEqual(y, 0.0)

    def test_dimensiones_invalidas(self):
        from md2gcode.editor_vistas import origen_propuesto

        for valores in (
            (0, 297),
            (-210, 297),
            (210, 0),
            (210, 297, 0, 1),
            (210, 297, 1, float("inf")),
        ):
            with self.subTest(valores=valores):
                with self.assertRaises(ValueError):
                    origen_propuesto(*valores)


if __name__ == "__main__":
    unittest.main()
