import unittest
import math
import random

from md2gcode.ink_segmentation import segment


def _draw_stroke(img, x, base_y, kind, x_height, tan_skew, rng):
    page_h = len(img); page_w = len(img[0])
    y_base = int(round(base_y)) + int(tan_skew * x)
    color = (30, 30, 30)

    def put(xx, yy):
        if 0 <= yy < page_h and 0 <= xx < page_w:
            img[yy][xx] = color

    if kind == 'short':
        h = x_height + rng.randint(-2, 2); w = rng.randint(3, 5)
        for dy in range(h):
            for dx in range(w):
                put(x + dx, y_base - h + dy + 1)
    elif kind == 'tall':
        h = int(x_height * 1.7) + rng.randint(-2, 2); w = 4
        for dy in range(h):
            for dx in range(w):
                put(x + dx, y_base - h + dy + 1)
    elif kind == 'dot':
        yy = y_base - x_height - 4
        for dy in range(3):
            for dx in range(3):
                put(x + dx, yy + dy)
    elif kind == 'cross':
        h = x_height + 4
        for dy in range(h):
            put(x, y_base - h + dy + 1)
        for dx in range(-4, 5):
            put(x + dx, y_base - x_height + 2)
    elif kind == 'descender':
        h = x_height + 6
        for dy in range(h):
            put(x, y_base - x_height + dy + 1)


def make_synthetic_sheet(n_lines=15, strokes_per_line=54, x_height=12,
                         line_pitch=50, skew_deg=1.0, page_w=1600,
                         with_grid=False, with_red_margin=False, seed=0,
                         words_per_line=12, sparse_line_index=None,
                         sparse_strokes=5):
    rng = random.Random(seed)
    page_h = int(math.ceil(line_pitch * (n_lines + 2)))
    img = [[(255, 255, 255) for _ in range(page_w)] for _ in range(page_h)]
    if with_grid:
        for y in range(0, page_h, 25):
            for x in range(page_w):
                img[y][x] = (0, 200, 200)
        for x in range(0, page_w, 25):
            for y in range(page_h):
                img[y][x] = (0, 200, 200)
    if with_red_margin:
        for y in range(page_h):
            img[y][10] = (200, 50, 50)
    tan_skew = math.tan(math.radians(skew_deg))
    for li in range(n_lines):
        base_y = int(round(line_pitch * (li + 1))) + 15
        n_strokes = (sparse_strokes
                     if sparse_line_index == li else strokes_per_line)
        x = 60; strokes_drawn = 0; words_left = words_per_line
        while strokes_drawn < n_strokes and x < page_w - 80:
            if words_left > 0:
                word_size = max(1, (n_strokes - strokes_drawn)
                                // max(1, words_left) + rng.randint(-1, 1))
                words_left -= 1
            else:
                word_size = n_strokes - strokes_drawn
            word_size = min(max(1, word_size), n_strokes - strokes_drawn)
            for _ in range(word_size):
                kind = rng.choices(
                    ['short', 'tall', 'dot', 'cross', 'descender'],
                    weights=[20, 15, 5, 5, 5])[0]
                _draw_stroke(img, x, base_y, kind, x_height, tan_skew, rng)
                x += rng.randint(8, 12); strokes_drawn += 1
            x += rng.randint(20, 30)
    return img


class TestLineSegmentation(unittest.TestCase):

    def test_15_lines_810_components(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54)
        page = segment(img)
        self.assertGreaterEqual(len(page.lines), 14)
        self.assertLessEqual(len(page.lines), 17)

    def test_15_lines_720_components(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=48)
        page = segment(img)
        self.assertGreaterEqual(len(page.lines), 14)
        self.assertLessEqual(len(page.lines), 17)

    def test_real_pitch_65_xh_13(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   x_height=13, line_pitch=65)
        page = segment(img)
        self.assertGreaterEqual(len(page.lines), 13)
        self.assertLessEqual(len(page.lines), 17)
        for line in page.lines:
            wc = len(line.words)
            self.assertGreaterEqual(wc, 5,
                                    f"palabras por línea demasiado pocas: {wc}")
            self.assertLessEqual(wc, 18,
                                 f"palabras por línea demasiadas: {wc}")

    def test_real_pitch_66_5_xh_19(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=48,
                                   x_height=19, line_pitch=66.5)
        page = segment(img)
        self.assertGreaterEqual(len(page.lines), 13)
        self.assertLessEqual(len(page.lines), 18,
                             f"demasiadas líneas: {len(page.lines)}")
        for line in page.lines:
            wc = len(line.words)
            self.assertGreaterEqual(wc, 5, f"pocas palabras: {wc}")
            self.assertLessEqual(wc, 18, f"demasiadas palabras: {wc}")

    def test_skew_1_deg(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   skew_deg=1.0)
        page = segment(img)
        self.assertGreaterEqual(len(page.lines), 14)
        self.assertLessEqual(len(page.lines), 17)

    def test_skew_minus_1_deg(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   skew_deg=-1.0)
        page = segment(img)
        self.assertGreaterEqual(len(page.lines), 14)
        self.assertLessEqual(len(page.lines), 17)

    def test_with_cyan_grid(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   with_grid=True)
        page = segment(img)
        self.assertGreaterEqual(len(page.lines), 14)
        self.assertLessEqual(len(page.lines), 17)

    def test_with_red_margin(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   with_red_margin=True)
        page = segment(img)
        self.assertGreaterEqual(len(page.lines), 14)
        self.assertLessEqual(len(page.lines), 17)

    def test_sparse_line_not_merged(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   sparse_line_index=14, sparse_strokes=5)
        page = segment(img)
        self.assertGreaterEqual(len(page.lines), 14)
        self.assertLessEqual(len(page.lines), 17)
        sizes = sorted(len(c.components) for c in page.lines)
        self.assertLessEqual(sizes[0], 10)

    def test_two_close_lines_not_split(self):
        rng = random.Random(0)
        page_w, page_h = 400, 200
        img = [[(255, 255, 255) for _ in range(page_w)] for _ in range(page_h)]
        for base_y in (60, 95):
            x = 40
            for _ in range(30):
                _draw_stroke(img, x, base_y, 'short', 10, 0.0, rng)
                x += rng.randint(8, 12)
                if x > page_w - 40:
                    break
        page = segment(img)
        self.assertGreaterEqual(len(page.lines), 2)
        self.assertLessEqual(len(page.lines), 3)

    def test_words_per_line_reasonable(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   words_per_line=12)
        page = segment(img)
        self.assertGreater(len(page.lines), 0)
        for line in page.lines:
            self.assertGreaterEqual(len(line.words), 1)
            self.assertLessEqual(len(line.words), 30)

    def test_all_components_assigned(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54)
        page = segment(img)
        assigned = set()
        for line in page.lines:
            for w in line.words:
                assigned.update(w.components)
        self.assertEqual(len(assigned), len(page.components))

    def test_diagnostics_present(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54)
        page = segment(img)
        d = page.diagnostics
        for key in ('n_components', 'x_height_px', 'pitch_px',
                    'pitch_over_xh', 'deskew_deg', 'n_lines',
                    'components_per_line_median', 'palabras_por_linea',
                    'componentes_por_linea', 'warnings',
                    'word_gap_threshold_px', 'word_gaps_median_px',
                    'word_gaps_p90_px', 'wide_components_per_word'):
            self.assertIn(key, d)
        self.assertGreater(d['n_components'], 100)
        self.assertGreater(d['x_height_px'], 0)
        self.assertGreater(d['pitch_px'], 0)

    def test_empty_page(self):
        img = [[(255, 255, 255) for _ in range(100)] for _ in range(100)]
        page = segment(img)
        self.assertEqual(len(page.lines), 0)
        self.assertEqual(len(page.components), 0)

    def test_explicit_deskew(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   skew_deg=1.0)
        page = segment(img, deskew_deg=0.0)
        self.assertGreaterEqual(len(page.lines), 14)
        self.assertLessEqual(len(page.lines), 17)

    def test_components_per_line_median(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54)
        page = segment(img)
        d = page.diagnostics
        self.assertGreaterEqual(d['components_per_line_median'], 20)
        self.assertLessEqual(d['components_per_line_median'], 100)

    def test_no_fragment_words(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   words_per_line=12)
        page = segment(img)
        for line in page.lines:
            self.assertGreaterEqual(len(line.words), 5,
                                    f"línea fragmento: {len(line.words)} palabras")

    def test_no_merged_lines(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   words_per_line=12)
        page = segment(img)
        for line in page.lines:
            self.assertLessEqual(len(line.words), 18,
                                 f"línea con demasiadas palabras: {len(line.words)}")

    def test_no_19_24_word_lines(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   words_per_line=12)
        page = segment(img)
        for line in page.lines:
            wc = len(line.words)
            self.assertFalse(19 <= wc <= 24,
                             f"línea con {wc} palabras (rango 19-24 prohibido)")

    def test_th_ligature_component_intact(self):
        img = [[(255, 255, 255) for _ in range(300)] for _ in range(100)]
        for y in range(20, 55):
            for x in range(40, 44):
                img[y][x] = (0, 0, 0)
        for y in range(30, 55):
            for x in range(52, 56):
                img[y][x] = (0, 0, 0)
        for x in range(40, 56):
            for y in range(51, 55):
                img[y][x] = (0, 0, 0)
        for x in range(52, 62):
            img[30][x] = (0, 0, 0)
        for y in range(30, 55):
            for x in range(90, 94):
                img[y][x] = (0, 0, 0)
        for y in range(30, 55):
            for x in range(100, 104):
                img[y][x] = (0, 0, 0)
        for x in range(90, 104):
            img[50][x] = (0, 0, 0)

        page = segment(img, transcripts=["th a"])
        self.assertEqual(len(page.lines), 1)
        self.assertEqual(len(page.lines[0].words), 2)
        word0 = page.lines[0].words[0]
        word1 = page.lines[0].words[1]
        self.assertEqual(word0.text, "th")
        self.assertEqual(word1.text, "a")
        th_comps = [c for c in page.components if c.label in word0.components]
        self.assertEqual(len(th_comps), 1)
        x0, y0, x1, y1 = th_comps[0].bbox
        self.assertLessEqual(x0, 45)
        self.assertGreaterEqual(x1, 55)

    def test_i_dot_stem_same_word(self):
        img = [[(255, 255, 255) for _ in range(200)] for _ in range(100)]
        for y in range(40, 60):
            for x in range(28, 32):
                img[y][x] = (0, 0, 0)
        for y in range(28, 34):
            for x in range(28, 32):
                img[y][x] = (0, 0, 0)
        page = segment(img, transcripts=["i"])
        self.assertEqual(len(page.lines), 1)
        self.assertEqual(len(page.lines[0].words), 1)
        word0 = page.lines[0].words[0]
        self.assertEqual(word0.text, "i")
        self.assertEqual(len(word0.components), 2)

    def test_pitch_overestimate_no_collapse(self):
        for pitch in (40, 55):
            img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                       line_pitch=pitch)
            page = segment(img)
            self.assertGreaterEqual(len(page.lines), 13,
                                    f"pitch={pitch} dio {len(page.lines)} líneas")
            self.assertLessEqual(len(page.lines), 17,
                                 f"pitch={pitch} dio {len(page.lines)} líneas")

    def test_diagnostics_lists(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   words_per_line=12)
        page = segment(img)
        d = page.diagnostics
        self.assertIn('palabras_por_linea', d)
        self.assertIn('componentes_por_linea', d)
        self.assertEqual(len(d['palabras_por_linea']), len(page.lines))
        self.assertEqual(len(d['componentes_por_linea']), len(page.lines))
        for wc in d['palabras_por_linea']:
            self.assertGreaterEqual(wc, 3)
        for cc in d['componentes_por_linea']:
            self.assertGreaterEqual(cc, 3)

    def test_pitch_hint_xh_hint(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   x_height=13, line_pitch=65)
        page = segment(img, pitch_hint=65.0, x_height_hint=13.0)
        self.assertGreaterEqual(len(page.lines), 13)
        self.assertLessEqual(len(page.lines), 17)
        self.assertAlmostEqual(page.diagnostics['pitch_px'], 65.0, places=1)
        self.assertAlmostEqual(page.diagnostics['x_height_px'], 13.0, places=1)

    def test_word_gap_diagnostics(self):
        img = make_synthetic_sheet(n_lines=15, strokes_per_line=54,
                                   words_per_line=12, x_height=13,
                                   line_pitch=65)
        page = segment(img)
        d = page.diagnostics
        self.assertGreater(d['word_gap_threshold_px'], 0)
        self.assertGreater(d['word_gaps_median_px'], 0)
        self.assertGreaterEqual(d['word_gaps_p90_px'],
                                d['word_gaps_median_px'])
        # Threshold acotado por pitch: [0.30, 0.70]*pitch (pitch=65)
        lo, hi = d['word_gap_bounds_px']
        self.assertEqual(d['word_gap_basis'], 'pitch')
        self.assertGreaterEqual(d['word_gap_threshold_px'], lo - 1e-3)
        self.assertLessEqual(d['word_gap_threshold_px'], hi + 1e-3)


if __name__ == "__main__":
    unittest.main()