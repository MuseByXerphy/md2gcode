import os
import tempfile
import unittest

from md2gcode.ink_segmentation import (
    detect_ink_mask, connected_components, segment,
)
from md2gcode.skeleton_variants import (
    CharVariant, LigatureInfo, VariantStore, VariantSelector,
    zhang_suen_thin, trace_polylines, classify_pixels, rdp,
    deduplicate_variants, extract_variants,
    save_store, load_store,
)


# --------------------------------------------------------------------------
# Helpers de datos sintéticos
# --------------------------------------------------------------------------
def make_cyan_grid(h, w, spacing=15):
    grid = [[(255, 255, 255) for _ in range(w)] for _ in range(h)]
    for y in range(0, h, spacing):
        for x in range(w):
            grid[y][x] = (0, 200, 200)
    for x in range(0, w, spacing):
        for y in range(h):
            grid[y][x] = (0, 200, 200)
    return grid


def draw_line(img, x0, y0, x1, y1, color=(0, 0, 0), thickness=2):
    h = len(img)
    w = len(img[0])
    steps = max(abs(x1 - x0), abs(y1 - y0), 1)
    for i in range(steps + 1):
        t = i / steps
        x = int(round(x0 + t * (x1 - x0)))
        y = int(round(y0 + t * (y1 - y0)))
        for dy in range(-thickness // 2, (thickness + 1) // 2):
            for dx in range(-thickness // 2, (thickness + 1) // 2):
                nx, ny = x + dx, y + dy
                if 0 <= nx < w and 0 <= ny < h:
                    img[ny][nx] = color


class TestHandwritingVariants(unittest.TestCase):

    # -------- 1. Quitar rejilla cian, conservar tinta negra --------
    def test_remove_cyan_keep_ink(self):
        img = make_cyan_grid(40, 40, spacing=10)
        draw_line(img, 20, 10, 20, 30, thickness=3)
        mask = detect_ink_mask(img, dark_threshold=128,
                               cyan_min_gb=100, cyan_r_margin=40)
        ink_count = sum(1 for row in mask for v in row if v)
        self.assertGreater(ink_count, 0)
        self.assertFalse(mask[0][0])   # rejilla cian
        self.assertFalse(mask[10][0])
        self.assertTrue(mask[20][20])  # tinta negra

    # -------- 2. Componentes conexos (8-conectividad) --------
    def test_connected_components(self):
        mask = [[False] * 20 for _ in range(20)]
        mask[5][5] = True
        mask[5][6] = True
        mask[6][5] = True
        mask[10][10] = True
        comps = connected_components(mask, min_area=1)
        self.assertEqual(len(comps), 2)
        # diagonal -> 8-conectado
        mask2 = [[False] * 10 for _ in range(10)]
        mask2[2][2] = True
        mask2[3][3] = True
        comps2 = connected_components(mask2, min_area=1)
        self.assertEqual(len(comps2), 1)

    # -------- 3. Segmentación en renglones y palabras --------
    def test_line_and_word_segmentation(self):
        img = make_cyan_grid(120, 200, spacing=15)
        draw_line(img, 20, 30, 20, 50, thickness=3)
        draw_line(img, 26, 30, 26, 50, thickness=3)
        draw_line(img, 150, 30, 150, 50, thickness=3)
        draw_line(img, 20, 80, 20, 100, thickness=3)
        draw_line(img, 26, 80, 26, 100, thickness=3)
        page = segment(img)
        self.assertEqual(len(page.lines), 2)
        self.assertEqual(len(page.lines[0].words), 2)
        self.assertEqual(len(page.lines[1].words), 1)

    # -------- 4. Esqueleto de barra --------
    def test_skeleton_bar(self):
        mask = [[False] * 20 for _ in range(20)]
        for y in range(5, 16):
            for x in range(9, 12):
                mask[y][x] = True
        skel = zhang_suen_thin(mask)
        skel_count = sum(1 for row in skel for v in row if v)
        self.assertLess(skel_count, 15)
        self.assertGreater(skel_count, 0)
        endpoints, junctions = classify_pixels(skel)
        self.assertEqual(len(endpoints), 2)
        self.assertEqual(len(junctions), 0)
        polylines = trace_polylines(skel)
        self.assertGreaterEqual(len(polylines), 1)

    # -------- 5. Esqueleto de cruz --------
    def test_skeleton_cross(self):
        mask = [[False] * 20 for _ in range(20)]
        for x in range(3, 17):
            mask[10][x] = True
        for y in range(3, 17):
            mask[y][10] = True
        skel = zhang_suen_thin(mask)
        endpoints, junctions = classify_pixels(skel)
        self.assertGreaterEqual(len(endpoints), 3)
        self.assertGreaterEqual(len(junctions), 1)

    # -------- 6. Variante con transcripción conocida --------
    def test_char_variant_known_transcript(self):
        img = make_cyan_grid(80, 100, spacing=15)
        draw_line(img, 30, 20, 30, 50, thickness=3)
        page = segment(img, transcripts=["I"])
        store = extract_variants(page)
        self.assertIn("I", store.variants)
        self.assertEqual(len(store.variants["I"]), 1)
        self.assertGreater(store.variants["I"][0].confidence, 0.9)

    # -------- 7. Fusión de punto de i --------
    def test_fusion_i_dot(self):
        img = make_cyan_grid(80, 100, spacing=15)
        draw_line(img, 30, 40, 30, 60, thickness=3)
        draw_line(img, 30, 30, 30, 32, thickness=3)
        page = segment(img, transcripts=["i"], line_gap_merge=8)
        self.assertEqual(len(page.components), 2)
        store = extract_variants(page)
        self.assertIn("i", store.variants)
        self.assertEqual(len(store.variants["i"]), 1)

    # -------- 8. Ligadura con evidencia suficiente --------
    def test_ligature_accepted(self):
        img = make_cyan_grid(100, 200, spacing=20)
        # palabra 1: "th" conectada
        draw_line(img, 20, 30, 20, 60, thickness=2)
        draw_line(img, 40, 30, 40, 60, thickness=2)
        draw_line(img, 20, 50, 40, 50, thickness=2)
        # palabra 2: "th" conectada
        draw_line(img, 100, 30, 100, 60, thickness=2)
        draw_line(img, 120, 30, 120, 60, thickness=2)
        draw_line(img, 100, 50, 120, 50, thickness=2)
        page = segment(img, transcripts=["th th"])
        store = extract_variants(page, min_ligature_evidence=2)
        self.assertIn("th", store.ligatures)
        self.assertTrue(store.ligatures["th"].accepted)
        self.assertGreaterEqual(store.ligatures["th"].count, 2)

    # -------- 9. Ligadura con ocurrencia única = candidata --------
    def test_ligature_single_occurrence_candidate(self):
        img = make_cyan_grid(100, 200, spacing=20)
        draw_line(img, 20, 30, 20, 60, thickness=2)
        draw_line(img, 40, 30, 40, 60, thickness=2)
        draw_line(img, 20, 50, 40, 50, thickness=2)
        page = segment(img, transcripts=["th"])
        store = extract_variants(page, min_ligature_evidence=2)
        self.assertIn("th", store.ligatures)
        self.assertFalse(store.ligatures["th"].accepted)
        self.assertEqual(store.ligatures["th"].count, 1)

    # -------- 10. Deduplicación de variantes casi iguales --------
    def test_deduplication(self):
        v1 = CharVariant(char="a", provenance={},
                         polylines=[[(0, 0), (1, 1), (2, 2)]],
                         width=1.0, height=1.0, inclination_deg=0.0,
                         thickness=0.5, confidence=1.0)
        v2 = CharVariant(char="a", provenance={},
                         polylines=[[(0, 0), (1, 1), (2, 2)]],
                         width=1.0, height=1.0, inclination_deg=0.0,
                         thickness=0.5, confidence=0.9)
        v3 = CharVariant(char="a", provenance={},
                         polylines=[[(0, 0), (5, 5), (10, 10)]],
                         width=2.0, height=2.0, inclination_deg=0.0,
                         thickness=0.5, confidence=0.8)
        result = deduplicate_variants([v1, v2, v3], threshold=0.5)
        self.assertEqual(len(result), 2)

    # -------- 11. JSON ida y vuelta --------
    def test_json_round_trip(self):
        store = VariantStore(variants={
            "a": [
                CharVariant(char="a", provenance={"line": 0},
                            polylines=[[(0.0, 0.0), (1.0, 1.0)]],
                            width=1.0, height=1.0, inclination_deg=5.0,
                            thickness=0.5, confidence=1.0),
            ]
        })
        fd, path = tempfile.mkstemp(suffix=".json")
        os.close(fd)
        try:
            save_store(store, path)
            loaded = load_store(path)
            self.assertEqual(loaded.version, store.version)
            self.assertIn("a", loaded.variants)
            self.assertEqual(len(loaded.variants["a"]), 1)
            self.assertEqual(loaded.variants["a"][0].char, "a")
            self.assertAlmostEqual(
                loaded.variants["a"][0].inclination_deg, 5.0)
        finally:
            os.unlink(path)

    # -------- 12. Selección sin repetición inmediata --------
    def test_selection_no_immediate_repeat(self):
        v1 = CharVariant(char="a", provenance={},
                         polylines=[[(0, 0), (1, 1)]],
                         width=1.0, height=1.0, inclination_deg=0.0,
                         thickness=0.5, confidence=1.0)
        v2 = CharVariant(char="a", provenance={},
                         polylines=[[(0, 0), (2, 2)]],
                         width=1.0, height=1.0, inclination_deg=0.0,
                         thickness=0.5, confidence=1.0)
        store = VariantStore(variants={"a": [v1, v2]})
        selector = VariantSelector(store, seed=42)
        selections = [selector.select("a") for _ in range(10)]
        for i in range(1, len(selections)):
            self.assertIsNot(selections[i], selections[i - 1])

    # -------- 13. Letra conectada: menos componentes -> split --------
    def test_connected_letters_split(self):
        img = make_cyan_grid(100, 100, spacing=15)
        draw_line(img, 20, 30, 20, 60, thickness=2)
        draw_line(img, 50, 30, 50, 60, thickness=2)
        draw_line(img, 20, 55, 50, 55, thickness=2)
        page = segment(img, transcripts=["ab"])
        self.assertEqual(len(page.components), 1)
        store = extract_variants(page)
        self.assertIn("a", store.variants)
        self.assertIn("b", store.variants)
        self.assertLess(store.variants["a"][0].confidence, 0.9)

    # -------- 14. Orden de lectura --------
    def test_reading_order(self):
        img = make_cyan_grid(120, 200, spacing=15)
        draw_line(img, 20, 20, 20, 40, thickness=2)
        draw_line(img, 80, 20, 80, 40, thickness=2)
        draw_line(img, 20, 80, 20, 100, thickness=2)
        draw_line(img, 80, 80, 80, 100, thickness=2)
        page = segment(img)
        self.assertEqual(len(page.lines), 2)
        self.assertEqual(len(page.lines[0].words), 2)
        self.assertEqual(len(page.lines[1].words), 2)
        self.assertLess(page.lines[0].words[0].bbox[0],
                        page.lines[0].words[1].bbox[0])
        self.assertLess(page.lines[0].bbox[1], page.lines[1].bbox[1])

    # -------- 15. Simplificación RDP --------
    def test_rdp_simplification(self):
        points = [(0, 0), (1, 0), (2, 0), (3, 0), (4, 0), (5, 5)]
        simplified = rdp(points, 1.0)
        self.assertLess(len(simplified), len(points))
        self.assertEqual(simplified[0], (0, 0))
        self.assertEqual(simplified[-1], (5, 5))


if __name__ == "__main__":
    unittest.main()