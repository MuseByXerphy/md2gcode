import unittest

from md2gcode.ink_segmentation import (
    ink_color_of, detect_ink_mask, to_ink_mask,
    connected_components, segment,
    BLUE_MIN_B, BLUE_MIN_B_MINUS_R, BLUE_MAX_LUMA,
)


# --------------------------------------------------------------------------
# Helpers de imagen sintética
# --------------------------------------------------------------------------
def make_bg(h, w):
    return [[(255, 255, 255) for _ in range(w)] for _ in range(h)]


def draw_line(img, x0, y0, x1, y1, color=(0, 0, 0), thickness=3):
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


class TestInkSegmentation(unittest.TestCase):

    # -------- 1. Píxel negro es "black" --------
    def test_black_pixel_is_black(self):
        self.assertEqual(ink_color_of(60, 60, 60), "black")
        self.assertEqual(ink_color_of(0, 0, 0), "black")
        self.assertEqual(ink_color_of(100, 100, 100), "black")

    # -------- 2. Azul oscuro de pluma es "blue" --------
    def test_dark_blue_ink_is_blue(self):
        self.assertEqual(ink_color_of(30, 40, 140), "blue")
        self.assertEqual(ink_color_of(20, 30, 75), "blue")

    # -------- 3. Azul medio de pluma es "blue" --------
    def test_medium_blue_ink_is_blue(self):
        self.assertEqual(ink_color_of(60, 80, 180), "blue")
        self.assertEqual(ink_color_of(50, 60, 160), "blue")

    # -------- 4. Cian claro de rejilla excluido --------
    def test_cyan_light_grid_excluded(self):
        self.assertIsNone(ink_color_of(0, 200, 200))
        self.assertIsNone(ink_color_of(100, 220, 220))
        self.assertIsNone(ink_color_of(50, 180, 190))

    # -------- 5. Margen rojo excluido --------
    def test_red_margin_excluded(self):
        self.assertIsNone(ink_color_of(200, 50, 50))
        self.assertIsNone(ink_color_of(150, 60, 60))

    # -------- 6. Magenta excluido --------
    def test_magenta_excluded(self):
        self.assertIsNone(ink_color_of(200, 50, 200))
        self.assertIsNone(ink_color_of(150, 60, 180))

    # -------- 7. Blanco/papel excluido --------
    def test_white_excluded(self):
        self.assertIsNone(ink_color_of(240, 240, 240))
        self.assertIsNone(ink_color_of(220, 215, 210))

    # -------- 8. Borde azul/cian discrimina correctamente --------
    def test_blue_cyan_border(self):
        # (80, 150, 200): B-G=50 -> azul (no cian)
        self.assertEqual(ink_color_of(80, 150, 200), "blue")
        # (50, 180, 190): G~B, R bajo, luma alta -> cian
        self.assertIsNone(ink_color_of(50, 180, 190))

    # -------- 9. Conteo por color --------
    def test_count_by_color(self):
        img = [
            [(255, 255, 255), (60, 60, 60), (40, 80, 180)],
            [(0, 200, 200), (200, 50, 50), (200, 50, 200)],
        ]
        _, counts = detect_ink_mask(img, return_counts=True)
        self.assertEqual(counts["black"], 1)
        self.assertEqual(counts["blue"], 1)
        self.assertEqual(counts["excluded"], 4)

    # -------- 10. Máscara unión incluye negra + azul --------
    def test_union_mask_black_blue(self):
        img = [
            [(60, 60, 60), (40, 80, 180), (255, 255, 255), (0, 200, 200)],
        ]
        mask = detect_ink_mask(img)
        self.assertTrue(mask[0][0])   # negro
        self.assertTrue(mask[0][1])   # azul
        self.assertFalse(mask[0][2])  # blanco
        self.assertFalse(mask[0][3])  # cian

    # -------- 11. Modo solo-negra (include_blue=False) --------
    def test_black_only_mode(self):
        img = [
            [(60, 60, 60), (40, 80, 180), (0, 200, 200), (255, 255, 255)],
        ]
        mask_blue = detect_ink_mask(img)
        self.assertTrue(mask_blue[0][0])   # negro incluido
        self.assertTrue(mask_blue[0][1])   # azul incluido por defecto
        self.assertFalse(mask_blue[0][2])  # cian excluido
        self.assertFalse(mask_blue[0][3])  # blanco excluido

        mask_black = detect_ink_mask(img, include_blue=False)
        self.assertTrue(mask_black[0][0])   # negro incluido
        self.assertFalse(mask_black[0][1])  # azul excluido
        self.assertFalse(mask_black[0][2])  # cian excluido
        self.assertFalse(mask_black[0][3])  # blanco excluido

    # -------- 12. segment() con azul + rejilla + margen rojo --------
    def test_segment_with_blue_and_grid(self):
        h, w = 140, 220
        img = make_bg(h, w)
        # rejilla cian
        for y in range(0, h, 30):
            for x in range(w):
                img[y][x] = (0, 200, 200)
        for x in range(0, w, 30):
            for y in range(h):
                img[y][x] = (0, 200, 200)
        # margen rojo
        for y in range(h):
            img[y][5] = (200, 50, 50)
        # línea 1: palabra azul (2 strokes)
        draw_line(img, 40, 15, 40, 35, color=(40, 80, 180), thickness=3)
        draw_line(img, 80, 15, 80, 35, color=(40, 80, 180), thickness=3)
        # línea 2: palabra negra (2 strokes)
        draw_line(img, 40, 65, 40, 85, color=(30, 30, 30), thickness=3)
        draw_line(img, 80, 65, 80, 85, color=(30, 30, 30), thickness=3)
        # línea 3: palabra azul (2 strokes)
        draw_line(img, 40, 115, 40, 135, color=(40, 80, 180), thickness=3)
        draw_line(img, 80, 115, 80, 135, color=(40, 80, 180), thickness=3)

        page = segment(img)
        self.assertEqual(len(page.lines), 3)
        for line in page.lines:
            self.assertEqual(len(line.words), 2)

        # verifica que la máscara incluye azul y negro, excluye cian y rojo
        mask = page.mask
        self.assertTrue(mask[20][40])   # azul línea 1
        self.assertTrue(mask[70][40])   # negro línea 2
        self.assertTrue(mask[120][40])  # azul línea 3
        self.assertFalse(mask[0][0])    # cian
        self.assertFalse(mask[0][5])    # rojo
        self.assertFalse(mask[0][100])  # blanco

    # -------- 13. Gris claro excluido --------
    def test_light_gray_excluded(self):
        self.assertIsNone(ink_color_of(190, 190, 190))
        self.assertIsNone(ink_color_of(170, 170, 170))

    # -------- 14. to_ink_mask con entrada binaria --------
    def test_to_ink_mask_binary_input(self):
        binary = [[True, False], [False, True]]
        mask = to_ink_mask(binary)
        self.assertEqual(mask, binary)

    # -------- 15. to_ink_mask con entrada RGB --------
    def test_to_ink_mask_rgb_input(self):
        img = [[(60, 60, 60), (40, 80, 180), (0, 200, 200)]]
        mask = to_ink_mask(img)
        self.assertTrue(mask[0][0])   # negro
        self.assertTrue(mask[0][1])   # azul
        self.assertFalse(mask[0][2])  # cian

    # -------- 16. Umbrales azules son configurables (via constantes) --------
    def test_blue_threshold_documented(self):
        # verifica coherencia: azul muy oscuro apenas supera el mínimo
        self.assertGreaterEqual(80, BLUE_MIN_B)
        # azul muy claro (luma alta) queda fuera
        self.assertIsNone(ink_color_of(150, 180, 230))
        # azul medio pasa
        self.assertEqual(ink_color_of(60, 80, 180), "blue")


if __name__ == "__main__":
    unittest.main()