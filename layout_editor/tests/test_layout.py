import os, re, sys, unittest
from pathlib import Path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from layout_model.layout import (
    profile_default, block_default, validate_block,
    move_block, scale_block, rotate_block,
    blocks_to_json, blocks_from_json,
    parse_markdown, layout_default, layout_seeded,
    aplicar_errores_frecuentes,
)


class TestBlocks(unittest.TestCase):
    def test_serialization_roundtrip(self):
        b = block_default()
        b["contenido"] = "hola"; b["x"] = 10; b["y"] = 20
        b2 = blocks_from_json(blocks_to_json([b]))[0]
        for k in ("id", "tipo", "x", "y", "ancho", "alto",
                  "rotacion", "escala", "contenido"):
            self.assertEqual(b[k], b2[k])

    def test_transforms(self):
        b = block_default()
        move_block(b, 5, -3)
        self.assertEqual((b["x"], b["y"]), (5, -3))
        scale_block(b, 2, 2)
        # ancho/alto base no cambian: escalar dos veces contaba doble.
        self.assertAlmostEqual(b["ancho"], 640.0)
        self.assertAlmostEqual(b["escala"], 2.0)
        with self.assertRaises(ValueError):
            scale_block(b, 1, 2)
        rotate_block(b, 45)
        self.assertAlmostEqual(b["rotacion"], 45.0)

    def test_validation_rejects_bad(self):
        b = block_default(); b["tipo"] = "invalido"
        with self.assertRaises(AssertionError):
            validate_block(b)


class TestMarkdown(unittest.TestCase):
    def test_parse_basic(self):
        md = "# T\n\nHola mundo.\n\n- a\n- b\n\n> cita\n\n```\ncodigo\n```"
        tipos = [b["tipo"] for b in parse_markdown(md)]
        for t in ("titulo", "parrafo", "lista", "cita", "codigo"):
            self.assertIn(t, tipos)

    def test_parse_lista_contenido(self):
        md = "- uno\n- dos"
        bs = parse_markdown(md)
        self.assertEqual(bs[0]["tipo"], "lista")
        self.assertEqual(bs[0]["contenido"], ["uno", "dos"])


class TestLayout(unittest.TestCase):
    MD = "# T\n\nHola mundo con texto generico.\n\n- a\n- b\n\n> cita"

    def test_determinism(self):
        blocks = parse_markdown(self.MD); p = profile_default()
        a1 = layout_seeded(blocks, p, seed=42)
        a2 = layout_seeded(blocks, p, seed=42)
        self.assertEqual(blocks_to_json(a1), blocks_to_json(a2))

    def test_seed_changes_layout(self):
        blocks = parse_markdown(self.MD); p = profile_default()
        a1 = layout_seeded(blocks, p, seed=1)
        a2 = layout_seeded(blocks, p, seed=2)
        diff = any(
            abs(b1["x"] - b2["x"]) > .01 or abs(b1["y"] - b2["y"]) > .01 or
            abs(b1["rotacion"] - b2["rotacion"]) > .01 or
            abs(b1["ancho"] - b2["ancho"]) > .01
            for b1, b2 in zip(a1, a2))
        self.assertTrue(diff)

    def test_seeded_differs_from_default(self):
        blocks = parse_markdown(self.MD); p = profile_default()
        self.assertNotEqual(blocks_to_json(layout_default(blocks, p)),
                            blocks_to_json(layout_seeded(blocks, p, seed=7)))

    def test_margins_respected(self):
        blocks = parse_markdown(self.MD); p = profile_default()
        for lay in (layout_default(blocks, p), layout_seeded(blocks, p, seed=3)):
            m, pg = p["margenes"], p["pagina"]
            for b in lay:
                self.assertGreaterEqual(b["x"], m["izq"] - 0.5)
                self.assertLessEqual(b["x"] + b["ancho"], pg["ancho"] - m["der"] + 0.5)
                self.assertGreaterEqual(b["y"], m["sup"] - 0.5)

    def test_no_overlap_default(self):
        blocks = parse_markdown(self.MD); p = profile_default()
        lay = layout_default(blocks, p)
        for i in range(len(lay) - 1):
            self.assertLessEqual(lay[i]["y"] + lay[i]["alto"], lay[i+1]["y"] + 0.01)

    def test_indent_and_spacing(self):
        blocks = parse_markdown("Hola.\n\nOtro."); p = profile_default()
        lay = layout_default(blocks, p)
        self.assertAlmostEqual(lay[0]["x"],
                               p["margenes"]["izq"] + p["parrafo"]["sangria"], places=1)
        gap = lay[1]["y"] - (lay[0]["y"] + lay[0]["alto"])
        self.assertAlmostEqual(gap, p["parrafo"]["espacio_bloques"], places=1)

    def test_title_alignment_por_perfil(self):
        blocks = parse_markdown("# T\n\nHola."); p = profile_default()
        p["titulo"]["alineacion"] = "center"
        lay = layout_default(blocks, p)
        self.assertEqual(lay[0]["estilo"]["alineacion"], "center")


class TestErrores(unittest.TestCase):
    def test_errores_preservados_por_defecto(self):
        p = profile_default()
        txt = "Hola  mundo con  doble espacio."
        self.assertEqual(aplicar_errores_frecuentes(txt, p, corregir=False), txt)

    def test_errores_corregidos_si_pide(self):
        p = profile_default()
        out = aplicar_errores_frecuentes("Hola  mundo.", p, corregir=True)
        self.assertEqual(out, "Hola mundo.")


class TestTamanoDefecto(unittest.TestCase):
    def test_parrafo_defecto_cinco_mm_en_gcode(self):
        p = profile_default()
        # Pagina 800x1100 -> area 175x210: s = 210/1100 mm por unidad.
        mm = p["parrafo"]["tamano_fuente"] * 210 / 1100
        self.assertAlmostEqual(mm, 5.0, delta=0.1)
        self.assertEqual(p["parrafo"]["long_renglon"], 42)
        self.assertGreater(p["titulo"]["tamano_fuente"],
                           p["parrafo"]["tamano_fuente"])
        self.assertGreater(p["titulo"]["h2_tamano"],
                           p["parrafo"]["tamano_fuente"])
        self.assertGreaterEqual(p["codigo"]["tamano"] * 210 / 1100, 4.0)

    def test_editor_html_mismos_defectos(self):
        html = (Path(__file__).resolve().parents[1] / "editor.html").read_text(
            encoding="utf-8")
        for patron in (r"long_renglon: 42", r"tamano_fuente: 26",
                       r"tamano_fuente: 43", r"h2_tamano: 35",
                       r"codigo: \{fuente: 'mono', tamano: 22\}",
                       r"tamano: 26, alineacion"):
            self.assertRegex(html, patron)

    def test_cita_larga_reserva_sus_renglones(self):
        texto = " ".join(["palabra"] * 30)
        lay = layout_default(parse_markdown(f"> {texto}"))
        self.assertGreaterEqual(lay[0]["alto"], 6 * 26 * 1.2)


if __name__ == "__main__":
    unittest.main()
class TestLayoutExtra(unittest.TestCase):
    MD = "# Titulo\n\nParrafo uno de prueba.\n\n- item\n\n> cita\n"
    def test_seeded_no_overlap_vertical(self):
        blocks = parse_markdown(self.MD); p = profile_default()
        lay = layout_seeded(blocks, p, seed=5)
        for i in range(len(lay) - 1):
            gap = lay[i+1]["y"] - (lay[i]["y"] + lay[i]["alto"])
            self.assertGreater(gap, -0.01, f"solape en bloque {i}")
    def test_titulo_center_visible_en_x(self):
        blocks = parse_markdown("# T\n\nHola."); p = profile_default()
        p["titulo"]["alineacion"] = "center"
        lay = layout_default(blocks, p)
        util = p["pagina"]["ancho"] - p["margenes"]["izq"] - p["margenes"]["der"]
        self.assertLess(lay[0]["ancho"], util)
        self.assertAlmostEqual(lay[0]["x"] + lay[0]["ancho"] / 2, p["margenes"]["izq"] + util / 2, places=1)
