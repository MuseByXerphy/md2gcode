import unittest

from md2gcode.humanizer_profile import (
    ScanSample,
    aggregate_profile,
)


class TestAggregateProfile(unittest.TestCase):

    # -------- 1. Sesgo por tope 14° --------
    def test_cap_14_bias_corrected(self):
        samples = [
            ScanSample(inclination_deg=3.0, line_spacing=10.0, n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=4.0, line_spacing=10.5, n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=5.0, line_spacing=11.0, n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=14.0, line_spacing=10.2, n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=14.0, line_spacing=10.8, n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=14.0, line_spacing=10.1, n_lines=20, ink_coverage=0.10),
        ]
        r = aggregate_profile(samples)
        self.assertAlmostEqual(r.main.inclination_deg, 4.0, places=6)
        self.assertEqual(r.main.n_en_tope, 3)
        for i in (3, 4, 5):
            self.assertTrue(r.marks[i].en_tope)
        for i in (0, 1, 2):
            self.assertFalse(r.marks[i].en_tope)

    # -------- 2. Todas en tope -> None --------
    def test_all_capped_yields_none(self):
        samples = [
            ScanSample(inclination_deg=14.0, line_spacing=10.0, n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=14.0, line_spacing=10.0, n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=14.0, line_spacing=10.0, n_lines=20, ink_coverage=0.10),
        ]
        r = aggregate_profile(samples)
        self.assertIsNone(r.main.inclination_deg)
        self.assertNotEqual(r.main.inclination_deg, 14.0)
        self.assertTrue(any("tope" in w for w in r.main.warnings))

    # -------- 3. Atípico recortado (mediana vs media) --------
    def test_outlier_trimmed_median_vs_mean(self):
        spacings = [1.5, 1.6, 1.4, 1.5, 8.0]
        samples = [
            ScanSample(line_spacing=v, n_lines=20, ink_coverage=0.10)
            for v in spacings
        ]
        r = aggregate_profile(samples)
        self.assertAlmostEqual(r.main.line_spacing, 1.5, places=6)
        naive_mean = sum(spacings) / len(spacings)
        self.assertGreater(naive_mean, 2.5)          # la media sí se sesga
        self.assertTrue(r.marks[4].atipico)

    # -------- 4. Hojas dispersas separadas --------
    def test_sparse_sheets_separated(self):
        samples = [
            ScanSample(inclination_deg=2.0, line_spacing=12.0, n_lines=20, ink_coverage=0.15),
            ScanSample(inclination_deg=2.1, line_spacing=12.1, n_lines=20, ink_coverage=0.15),
            ScanSample(inclination_deg=1.9, line_spacing=11.9, n_lines=20, ink_coverage=0.15),
            ScanSample(inclination_deg=13.0, line_spacing=25.0, n_lines=4, ink_coverage=0.01),
            ScanSample(inclination_deg=13.0, line_spacing=25.5, n_lines=3, ink_coverage=0.01),
        ]
        r = aggregate_profile(samples)
        # grupo principal
        self.assertAlmostEqual(r.main.line_spacing, 12.0, places=2)
        self.assertAlmostEqual(r.main.inclination_deg, 2.0, places=2)
        self.assertEqual(r.main.n_scans, 3)
        # grupo disperso aparte
        self.assertAlmostEqual(r.sparse.line_spacing, 25.25, places=2)
        self.assertAlmostEqual(r.sparse.inclination_deg, 13.0, places=2)
        self.assertEqual(r.sparse.n_scans, 2)
        # marcas
        for i in (3, 4):
            self.assertTrue(r.marks[i].dispersa)
        for i in (0, 1, 2):
            self.assertFalse(r.marks[i].dispersa)
        # el principal no se contamina
        self.assertLess(r.main.line_spacing, 20.0)

    # -------- 5. Carta 2528x3279 @300dpi --------
    def test_letter_2528x3279_300dpi(self):
        r = aggregate_profile([ScanSample(width_px=2528, height_px=3279, dpi=300.0)])
        self.assertEqual(r.page_format, "letter")
        self.assertAlmostEqual(r.page_width_mm, 215.9, places=1)
        self.assertAlmostEqual(r.page_height_mm, 279.4, places=1)

    # -------- 6. A4 2480x3508 @300dpi --------
    def test_a4_2480x3508_300dpi(self):
        r = aggregate_profile([ScanSample(width_px=2480, height_px=3508, dpi=300.0)])
        self.assertEqual(r.page_format, "a4")
        self.assertAlmostEqual(r.page_width_mm, 210.0, places=1)
        self.assertAlmostEqual(r.page_height_mm, 297.0, places=1)

    # -------- 7. Aspecto Carta sin dpi --------
    def test_letter_aspect_without_dpi(self):
        r = aggregate_profile([ScanSample(width_px=2528, height_px=3279)])
        self.assertEqual(r.page_format, "letter")

    # -------- 8. Aspecto A4 sin dpi --------
    def test_a4_aspect_without_dpi(self):
        r = aggregate_profile([ScanSample(width_px=2480, height_px=3508)])
        self.assertEqual(r.page_format, "a4")

    # -------- 9. Defecto Carta sin dimensiones --------
    def test_default_letter_no_dims(self):
        r = aggregate_profile([
            ScanSample(inclination_deg=3.0, line_spacing=10.0, n_lines=20, ink_coverage=0.10)
        ])
        self.assertEqual(r.page_format, "letter")
        self.assertAlmostEqual(r.page_width_mm, 215.9, places=1)
        self.assertAlmostEqual(r.page_height_mm, 279.4, places=1)

    # -------- 10. Defecto Carta con datos ambiguos --------
    def test_default_letter_ambiguous(self):
        r = aggregate_profile([ScanSample(width_px=1000, height_px=1000, dpi=300.0)])
        self.assertEqual(r.page_format, "letter")

    # -------- 11. Entrada vacía --------
    def test_empty_raises(self):
        with self.assertRaises(ValueError):
            aggregate_profile([])
        with self.assertRaises(ValueError):
            aggregate_profile(None)

    # -------- 12. Valores inválidos --------
    def test_invalid_line_spacing(self):
        with self.assertRaises(ValueError):
            aggregate_profile([ScanSample(line_spacing=-5.0)])

    # -------- 13. Tipo inválido --------
    def test_invalid_type(self):
        with self.assertRaises(TypeError):
            aggregate_profile([{"inclination_deg": 3.0}])

    # -------- 14. Etiquetas preservadas --------
    def test_label_preserved(self):
        samples = [
            ScanSample(label="pag1", inclination_deg=3.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(label="pag2", inclination_deg=4.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
        ]
        r = aggregate_profile(samples)
        self.assertEqual(r.marks[0].label, "pag1")
        self.assertEqual(r.marks[1].label, "pag2")

    # -------- 15. En tope aún sirve para separación --------
    def test_capped_still_used_for_spacing(self):
        samples = [
            ScanSample(inclination_deg=14.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
        ]
        r = aggregate_profile(samples)
        self.assertTrue(r.marks[0].en_tope)
        self.assertIsNone(r.main.inclination_deg)
        self.assertAlmostEqual(r.main.line_spacing, 10.0, places=6)
        self.assertEqual(r.main.n_used, 1)

    # -------- 16. Todas dispersas -> main vacío --------
    def test_sparse_all_yields_empty_main(self):
        samples = [
            ScanSample(inclination_deg=5.0, line_spacing=20.0,
                       n_lines=4, ink_coverage=0.01),
            ScanSample(inclination_deg=6.0, line_spacing=21.0,
                       n_lines=3, ink_coverage=0.01),
            ScanSample(inclination_deg=7.0, line_spacing=22.0,
                       n_lines=2, ink_coverage=0.01),
        ]
        r = aggregate_profile(samples)
        # main vacío
        self.assertEqual(r.main.n_scans, 0)
        self.assertEqual(r.main.n_used, 0)
        self.assertEqual(r.main.n_excluded, 0)
        self.assertIsNone(r.main.inclination_deg)
        self.assertIsNone(r.main.line_spacing)
        # disperso conserva los datos
        self.assertEqual(r.sparse.n_scans, 3)
        self.assertAlmostEqual(r.sparse.inclination_deg, 6.0, places=6)
        self.assertAlmostEqual(r.sparse.line_spacing, 21.0, places=6)
        # todas marcadas dispersas
        for i in range(3):
            self.assertTrue(r.marks[i].dispersa)

    # -------- 17. Inclinación negativa válida (con signo) --------
    def test_negative_inclination_valid(self):
        samples = [
            ScanSample(inclination_deg=-0.5, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=-1.0, line_spacing=10.2,
                       n_lines=20, ink_coverage=0.10),
        ]
        r = aggregate_profile(samples)
        self.assertAlmostEqual(r.main.inclination_deg, -0.75, places=6)
        self.assertLess(r.main.inclination_deg, 0.0)   # signo conservado
        self.assertFalse(r.marks[0].en_tope)
        self.assertFalse(r.marks[1].en_tope)
        self.assertEqual(r.main.n_en_tope, 0)

    # -------- 18. Tope negativo excluido del agregado --------
    def test_negative_cap_excluded(self):
        samples = [
            ScanSample(inclination_deg=-14.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=-0.5, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=-1.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
        ]
        r = aggregate_profile(samples)
        self.assertTrue(r.marks[0].en_tope)
        self.assertIn("neg", r.marks[0].motivo_exclusion)
        self.assertEqual(r.main.n_en_tope, 1)
        # -14.0 no contamina la mediana; quedan -0.5 y -1.0 -> -0.75
        self.assertAlmostEqual(r.main.inclination_deg, -0.75, places=6)

    # -------- 19. Ambos topes (+14 y -14) excluidos --------
    def test_both_caps_excluded(self):
        samples = [
            ScanSample(inclination_deg=14.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=-14.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=1.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=-1.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
        ]
        r = aggregate_profile(samples)
        self.assertTrue(r.marks[0].en_tope)
        self.assertTrue(r.marks[1].en_tope)
        self.assertIn("pos", r.marks[0].motivo_exclusion)
        self.assertIn("neg", r.marks[1].motivo_exclusion)
        self.assertEqual(r.main.n_en_tope, 2)
        # quedan +1.0 y -1.0 -> mediana 0.0
        self.assertAlmostEqual(r.main.inclination_deg, 0.0, places=6)

    # -------- 20. Todas en tope negativo -> None --------
    def test_all_negative_capped_yields_none(self):
        samples = [
            ScanSample(inclination_deg=-14.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=-14.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=-13.96, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
        ]
        r = aggregate_profile(samples)
        self.assertIsNone(r.main.inclination_deg)
        self.assertEqual(r.main.n_en_tope, 3)
        self.assertTrue(any("tope" in w for w in r.main.warnings))
        for i in range(3):
            self.assertTrue(r.marks[i].en_tope)

    # -------- 21. Mediana con signos mixtos conserva el signo --------
    def test_mixed_signs_median(self):
        samples = [
            ScanSample(inclination_deg=-3.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=-2.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=-1.0, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=0.5, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
            ScanSample(inclination_deg=1.5, line_spacing=10.0,
                       n_lines=20, ink_coverage=0.10),
        ]
        r = aggregate_profile(samples)
        # ordenados: [-3, -2, -1, 0.5, 1.5] -> mediana = -1.0
        self.assertAlmostEqual(r.main.inclination_deg, -1.0, places=6)
        self.assertLess(r.main.inclination_deg, 0.0)


if __name__ == "__main__":
    unittest.main()