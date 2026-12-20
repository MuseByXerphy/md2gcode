"""Pruebas unitarias de md2gcode (el banco aquí definido es solo fixture)."""

import copy
import json
import math
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import md2gcode.handwriting_composer as md2gcode
from md2gcode.handwriting_composer import (
    Config,
    Composer,
    Document,
    GlyphBank,
    MissingGlyphError,
    convert,
    pdf_bytes,
    to_gcode,
    write_pdf,
)

MODULE_PATH = Path(md2gcode.__file__).resolve()


def make_variant(vid, width=0.5, entry_pt=(0.0, 0.0), exit_pt=(0.5, 0.0),
                 entry_dir=(1.0, 0.0), exit_dir=(1.0, 0.0), polylines=None,
                 confidence=0.9, source="fixture", sample_id=None, y_offset=0.0):
    if polylines is None:
        polylines = [[
            [0.0, 0.0 + y_offset],
            [width * 0.5, 0.45 + y_offset],
            [width, 0.05 + y_offset],
        ]]
    return {
        "id": vid,
        "width": width,
        "polylines": copy.deepcopy(polylines),
        "entry": {"point": list(entry_pt), "direction": list(entry_dir)},
        "exit": {"point": list(exit_pt), "direction": list(exit_dir)},
        "confidence": confidence,
        "provenance": {
            "source": source,
            "sample_id": sample_id or f"sample-{vid}",
            "captured_at": "2026-12-20T10:00:00Z",
        },
    }


def raw_bank(texts=None):
    if texts is None:
        texts = [chr(c) for c in range(ord("a"), ord("z") + 1)]
        texts += list("ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-+*._#?!,;()")
    return {
        "version": 1,
        "units": "normalized",
        "variants": {
            text: [make_variant(f"v-{i}", width=0.5,
                   entry_pt=(0.0, 0.0), exit_pt=(0.5, 0.0), confidence=0.9)]
            for i, text in enumerate(texts)
        },
        "ligatures": {},
    }


class BankSchemaTests(unittest.TestCase):
    def test_valid_and_normalizes_direction_and_loads_json(self):
        data = raw_bank(["a"])
        data["variants"]["a"][0]["entry"]["direction"] = [3.0, 4.0]
        data["variants"]["a"][0]["exit"]["direction"] = [0.0, -5.0]
        bank = GlyphBank.from_dict(data)
        self.assertAlmostEqual(bank.variants["a"][0]["entry"]["direction"][0], 0.6)
        self.assertAlmostEqual(bank.variants["a"][0]["entry"]["direction"][1], 0.8)
        self.assertEqual(bank.variants["a"][0]["exit"]["direction"], [0.0, -1.0])
        # from_dict no guarda alias mutables del dict recibido
        data["variants"]["a"][0]["polylines"][0][0][0] = 999
        self.assertEqual(bank.variants["a"][0]["polylines"][0][0][0], 0.0)

        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bank.json"
            path.write_text(json.dumps(raw_bank(["a"])), encoding="utf-8")
            loaded = GlyphBank.load(path)
            self.assertIn("a", loaded.variants)

    def test_invalid_schema_cases_report_paths(self):
        cases = []

        def add(name, mutate, fragment):
            d = raw_bank(["a", "b"])
            mutate(d)
            cases.append((name, d, fragment))

        add("version", lambda d: d.update(version=2), "version")
        add("version bool", lambda d: d.update(version=True), "version")
        add("units", lambda d: d.update(units="mm"), "units")
        add("variants type", lambda d: d.update(variants=[]), "variants")
        add("empty variant key", lambda d: d["variants"].update({"": d["variants"]["a"]}), "variants")
        add("variant list empty", lambda d: d["variants"].update(a=[]), "variants")
        add("width zero", lambda d: d["variants"]["a"][0].update(width=0), "width")
        add("width nan", lambda d: d["variants"]["a"][0].update(width=float("nan")), "width")
        add("width bool", lambda d: d["variants"]["a"][0].update(width=True), "width")
        add("polylines empty", lambda d: d["variants"]["a"][0].update(polylines=[]), "polylines")
        add("polyline short", lambda d: d["variants"]["a"][0].update(polylines=[[[0, 0]]]), "polylines")
        add("point inf", lambda d: d["variants"]["a"][0]["polylines"][0][0].__setitem__(0, float("inf")), "polylines")
        add("direction null", lambda d: d["variants"]["a"][0]["entry"].update(direction=[0, 0]), "entry")
        add("confidence range", lambda d: d["variants"]["a"][0].update(confidence=1.01), "confidence")
        add("provenance source", lambda d: d["variants"]["a"][0]["provenance"].update(source=" "), "source")
        add("provenance sample", lambda d: d["variants"]["a"][0]["provenance"].update(sample_id=""), "sample_id")

        def duplicate(d):
            d["ligatures"]["ab"] = {
                "accepted": False, "count": 0,
                "exemplars": [make_variant(d["variants"]["a"][0]["id"])],
            }
        add("duplicate id even rejected", duplicate, "id")

        add("ligature key len", lambda d: d["ligatures"].update({"abc": {
            "accepted": False, "count": 0, "exemplars": []}}), "ligatures")
        add("accepted not bool", lambda d: d["ligatures"].update({"ab": {
            "accepted": 1, "count": 1, "exemplars": [make_variant("lig-1")]}}), "accepted")
        add("count negative", lambda d: d["ligatures"].update({"ab": {
            "accepted": False, "count": -1, "exemplars": []}}), "count")
        add("accepted count zero", lambda d: d["ligatures"].update({"ab": {
            "accepted": True, "count": 0, "exemplars": [make_variant("lig-1")]}}), "count")
        add("accepted exemplars empty", lambda d: d["ligatures"].update({"ab": {
            "accepted": True, "count": 1, "exemplars": []}}), "exemplars")
        add("json malformed", lambda d: None, "")  # sustituido abajo

        for name, data, fragment in cases[:-1]:
            with self.subTest(name=name):
                with self.assertRaises(ValueError) as ctx:
                    GlyphBank.from_dict(data)
                self.assertIn(fragment, str(ctx.exception))

        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "bad.json"
            bad.write_text('{"version": 1,', encoding="utf-8")
            with self.assertRaisesRegex(ValueError, str(bad)):
                GlyphBank.load(bad)


class CompositionTests(unittest.TestCase):
    def test_accepted_ligature_used_and_rejected_never_used(self):
        data = raw_bank(["a", "b"])
        lig = make_variant("lig-good", width=0.8, polylines=[[[0, 0], [0.8, 0.8]]])
        rejected = make_variant("lig-bad", width=0.9)
        data["ligatures"]["ab"] = {"accepted": True, "count": 4, "exemplars": [lig]}
        doc = Composer(GlyphBank.from_dict(data), Config()).compose("ab ab")
        self.assertEqual([p.text for p in doc.placements], ["ab", "ab"])
        self.assertEqual({p.variant_id for p in doc.placements}, {"lig-good"})

        data["ligatures"]["ab"] = {"accepted": False, "count": 5, "exemplars": [rejected]}
        doc2 = Composer(GlyphBank.from_dict(data), Config()).compose("ab")
        self.assertEqual([p.text for p in doc2.placements], ["a", "b"])
        self.assertNotIn("lig-bad", [p.variant_id for p in doc2.placements])

    def test_longest_variant_key_and_tokenization_priority(self):
        data = raw_bank(["a", "b", "ab"])
        data["variants"]["ab"] = [make_variant("multi-ab", width=1.1)]
        data["ligatures"]["ab"] = {
            "accepted": True, "count": 2,
            "exemplars": [make_variant("lig-ab", width=0.7)],
        }
        bank = GlyphBank.from_dict(data)
        self.assertEqual(Composer(bank).compose("ab").placements[0].variant_id, "lig-ab")
        data["ligatures"]["ab"]["accepted"] = False
        doc = Composer(GlyphBank.from_dict(data)).compose("ab")
        self.assertEqual([p.variant_id for p in doc.placements], ["multi-ab"])

    def test_contextual_entry_exit_selection(self):
        data = raw_bank(["x", "a"])
        data["variants"]["x"] = [make_variant(
            "x-fixed", width=0.5, entry_pt=(0.0, 0.0), exit_pt=(0.5, 0.0),
            entry_dir=(1, 0), exit_dir=(1, 0), confidence=0.9)]
        data["variants"]["a"] = [
            make_variant("a-far", width=0.5, entry_pt=(0.35, 0.3), exit_pt=(0.8, 0.3),
                         entry_dir=(0, 1), confidence=0.95),
            make_variant("a-near", width=0.5, entry_pt=(0.0, 0.0), exit_pt=(0.5, 0.0),
                         entry_dir=(1, 0), confidence=0.9),
        ]
        cfg = Config(entry_distance_weight=3.0, entry_angle_weight=2.0,
                     lookahead_distance_weight=0.0, lookahead_angle_weight=0.0,
                     confidence_weight=0.5)
        doc = Composer(GlyphBank.from_dict(data), cfg).compose("xa")
        self.assertEqual([p.variant_id for p in doc.placements], ["x-fixed", "a-near"])
        last = doc.placements[-1]
        self.assertAlmostEqual(last.entry["point"][0], last.x_mm, places=7)

    def test_lookahead_compatibility(self):
        data = raw_bank(["a", "z"])
        # Dos candidatos para 'a': el primero termina lejos del siguiente, el segundo cerca.
        data["variants"]["a"] = [
            make_variant("a-exit-far", width=0.5, entry_pt=(0, 0), exit_pt=(0.5, 0.45),
                         exit_dir=(0, 1), confidence=1.0),
            make_variant("a-exit-near", width=0.5, entry_pt=(0, 0), exit_pt=(0.5, 0.0),
                         exit_dir=(1, 0), confidence=1.0),
        ]
        data["variants"]["z"] = [
            make_variant("z-fixed", width=0.5, entry_pt=(0, 0), entry_dir=(1, 0),
                         exit_pt=(0.5, 0), confidence=1.0),
        ]
        cfg = Config(entry_distance_weight=0, entry_angle_weight=0,
                     lookahead_distance_weight=4.0, lookahead_angle_weight=2.0,
                     confidence_weight=0)
        ids = [p.variant_id for p in Composer(GlyphBank.from_dict(data), cfg).compose("az").placements]
        self.assertEqual(ids, ["a-exit-near", "z-fixed"])

    def test_anti_repeat_immediate_window_and_single_candidate(self):
        data = raw_bank(["a", "b"])
        data["variants"]["a"] = [
            make_variant("a-1", confidence=1.0),
            make_variant("a-2", confidence=1.0),
            make_variant("a-3", confidence=1.0),
        ]
        cfg = Config(seed=11, anti_repeat_window=2, repeat_penalty=100.0)
        doc = Composer(GlyphBank.from_dict(data), cfg).compose("aaaaaaa")
        ids = [p.variant_id for p in doc.placements]
        self.assertTrue(all(a != b for a, b in zip(ids, ids[1:])))
        self.assertTrue(all(len(set(ids[i:i + 3])) == 3 for i in range(len(ids) - 2)))

        # Ventana 0 sigue prohibiendo repetir inmediatamente si hay alternativa.
        cfg0 = Config(seed=2, anti_repeat_window=0, repeat_penalty=0)
        ids0 = [p.variant_id for p in Composer(GlyphBank.from_dict(data), cfg0).compose("aaaa").placements]
        self.assertTrue(all(a != b for a, b in zip(ids0, ids0[1:])))

        # Una sola variante puede repetirse porque no hay alternativa.
        only = Composer(GlyphBank.from_dict(raw_bank(["a"])), Config()).compose("aaaa")
        self.assertEqual(len(only.placements), 4)
        self.assertEqual(len({p.variant_id for p in only.placements}), 1)

    def test_determinism_same_seed_reuses_composer_and_seed_changes_ties(self):
        data = raw_bank(["a"])
        data["variants"]["a"] = [make_variant(f"a-{i}", confidence=0.8) for i in range(12)]
        bank = GlyphBank.from_dict(data)
        composer = Composer(bank, Config(seed=12345, repeat_penalty=0.1))
        d1 = composer.compose("aaaaaaaaaaaaaaaaaaaa")
        d2 = composer.compose("aaaaaaaaaaaaaaaaaaaa")
        self.assertEqual(to_gcode(d1), to_gcode(d2))
        self.assertEqual([p.variant_id for p in d1.placements],
                         [p.variant_id for p in d2.placements])
        other = Composer(bank, Config(seed=99999, repeat_penalty=0.1)).compose("aaaaaaaaaaaaaaaaaaaa")
        self.assertNotEqual([p.variant_id for p in d1.placements],
                            [p.variant_id for p in other.placements])

    def test_missing_error_collects_all_and_writes_nothing_partial(self):
        bank = GlyphBank.from_dict(raw_bank(["a"]))
        with self.assertRaises(MissingGlyphError) as ctx:
            Composer(bank, Config(on_missing="error")).compose("a? ? b")
        self.assertEqual(ctx.exception.missing, ["?", "b"])
        self.assertIn("?", str(ctx.exception))

        with tempfile.TemporaryDirectory() as td:
            gpath = Path(td) / "out.gcode"
            ppath = Path(td) / "out.pdf"
            gpath.write_text("PREVIO", encoding="utf-8")
            with self.assertRaises(MissingGlyphError):
                convert("a?", bank, gpath, ppath, Config(on_missing="error"))
            self.assertEqual(gpath.read_text(encoding="utf-8"), "PREVIO")
            self.assertFalse(ppath.exists())

    def test_missing_skip_advances_warns_and_draws_no_invented_stroke(self):
        raw = raw_bank(["a", "b"])
        bank = GlyphBank.from_dict(raw)
        cfg = Config(on_missing="skip", missing_advance_mm=4.25, size_mm=5.0)
        doc = Composer(bank, cfg).compose("a?b ??")
        self.assertEqual([p.text for p in doc.placements], ["a", "b"])
        pa, pb = doc.placements
        self.assertAlmostEqual(pb.x_mm - pa.x_mm, pa.advance_mm + 4.25, places=7)
        self.assertTrue(doc.warnings)
        source_poly = raw["variants"]["a"][0]["polylines"][0]
        emitted_poly = pa.polylines[0]
        self.assertEqual(len(source_poly), len(emitted_poly))
        self.assertEqual(len(pa.polylines), len(raw["variants"]["a"][0]["polylines"]))
        self.assertNotIn("?", [p.text for p in doc.placements])

    def test_markdown_subset_and_escapes(self):
        data = raw_bank()
        bank = GlyphBank.from_dict(data)
        cfg = Config(heading_scales={1: 2.5}, on_missing="error")
        md = "\n".join([
            "# Titulo",
            "- alfa **beta** *gamma* [xyz](https://url-sin-gifos.invalid)",
            "1. otro __delta__ _epsilon_ ![alt](imagen.png)",
            "> cita",
            "`cod*igo`",
            r"\* \_",
        ])
        doc = Composer(bank, cfg).compose(md)
        texts = [p.text for p in doc.placements]
        self.assertIn("Titulo", "".join(texts))
        heading_ps = [p for p in doc.placements if abs(p.y_baseline_mm - doc.placements[0].y_baseline_mm) < 1e-6]
        self.assertTrue(heading_ps)
        self.assertTrue(all(p.scale == 2.5 for p in heading_ps))
        # Marcadores de lista se componen; marcadores de énfasis/cita/enlace no.
        self.assertIn("-", texts)
        self.assertIn("1", texts)
        self.assertIn(".", texts)
        self.assertNotIn(">", texts)
        self.assertNotIn(":", texts)  # ':' ni siquiera está en el banco: del enlace se omitió la URL
        self.assertEqual(texts.count("*"), 2)  # escape \* y '*' literal dentro de código en línea
        self.assertEqual(texts.count("_"), 1)  # solo el escape \_ produce '_'
        joined = "".join(texts)
        for expected in ("beta", "gamma", "xyz", "delta", "epsilon", "alt", "cita", "cod", "igo"):
            self.assertIn(expected, joined)

    def test_code_block_literal_no_wrap(self):
        data = raw_bank(["a", "*", "#"])
        bank = GlyphBank.from_dict(data)
        cfg = Config(size_mm=5.0, margin_mm=15.0)
        long_literal = "*" * 40 + "#"  # mucho más ancho que el renglón
        doc = Composer(bank, cfg).compose(f"```txt\n    {long_literal}\n\t{long_literal}\n```")
        self.assertEqual(len(doc.placements), 82)
        self.assertFalse(any("dividida por tokens" in w for w in doc.warnings))
        lines_y = sorted({p.y_baseline_mm for p in doc.placements})
        self.assertEqual(len(lines_y), 2)
        line1 = [p for p in doc.placements if p.y_baseline_mm == lines_y[0]]
        line2 = [p for p in doc.placements if p.y_baseline_mm == lines_y[1]]
        # Cuatro espacios iniciales en línea 1 y tabulador (4 espacios) en línea 2.
        self.assertAlmostEqual(line1[0].x_mm - cfg.margins()[0], line2[0].x_mm - cfg.margins()[0], places=7)
        self.assertAlmostEqual(line1[0].x_mm - cfg.margins()[0], 4 * cfg.space_width * cfg.size_mm, places=7)

    def test_word_wrap_long_word_split_and_pagination_inside_letter(self):
        bank = GlyphBank.from_dict(raw_bank(["a", "b", "-"]))
        cfg = Config(size_mm=5.0, margin_mm=15.0, line_spacing=1.2)
        md = ("ab ab ab ab ab ab ab ab ab\n\n") * 60 + "a" * 80
        doc = Composer(bank, cfg).compose(md)
        self.assertGreater(doc.pages, 1)
        self.assertTrue(any("dividida por tokens" in w for w in doc.warnings))
        self.assertTrue(any(p.page > 1 for p in doc.placements))
        ml, mr, mt, mb = cfg.margins()
        for p in doc.placements:
            self.assertGreaterEqual(p.page, 1)
            self.assertLessEqual(p.page, doc.pages)
            self.assertGreaterEqual(p.y_baseline_mm, mt - 1e-6)
            self.assertLessEqual(p.y_baseline_mm, md2gcode.PAGE_HEIGHT_MM - mb + 1e-6)
            for poly in p.polylines:
                for x, y in poly:
                    self.assertGreaterEqual(x, 0.0)
                    self.assertLessEqual(x, md2gcode.PAGE_WIDTH_MM)
                    self.assertGreaterEqual(y, mt - 1e-6)
                    self.assertLessEqual(y, md2gcode.PAGE_HEIGHT_MM - mb + 1e-6)

    def test_transform_and_absolute_entry_exit(self):
        raw = raw_bank(["a"])
        raw["variants"]["a"] = [make_variant("a-transform", width=0.5,
            polylines=[[[0.0, 0.0], [0.5, 1.0]]], entry_pt=(0.1, 0.2),
            exit_pt=(0.4, 0.6), entry_dir=(3, 4), exit_dir=(0, -2))]
        cfg = Config(size_mm=10.0, margin_mm=20.0)
        p = Composer(GlyphBank.from_dict(raw), cfg).compose("a").placements[0]
        self.assertEqual(p.scale, 1.0)
        self.assertEqual(p.escala, 1.0)
        self.assertAlmostEqual(p.polylines[0][1][0] - p.x_mm, 5.0)
        self.assertAlmostEqual(p.polylines[0][0][1] - p.polylines[0][1][1], 10.0)
        self.assertAlmostEqual(p.entry["point"][0], p.x_mm + 1.0)
        self.assertAlmostEqual(p.entry["point"][1], p.y_baseline_mm - 2.0)
        self.assertAlmostEqual(math.hypot(*p.entry["direction"]), 1.0)
        self.assertEqual(p.provenance["sample_id"], raw["variants"]["a"][0]["provenance"]["sample_id"])


class OutputTests(unittest.TestCase):
    def make_multipage_doc(self, config=None):
        bank = GlyphBank.from_dict(raw_bank(["a", "b"]))
        cfg = config or Config(size_mm=5.0, margin_mm=15.0)
        md = "\n\n".join(["ab ab ab ab"] * 80)
        return Composer(bank, cfg).compose(md)

    def test_gcode_commands_comments_pause_origin_and_precision(self):
        cfg = Config(size_mm=5.0, margin_mm=15.0, z_up=7.5, z_down=-1.25,
                     travel_feed=2800, draw_feed=900, page_pause=True)
        doc = self.make_multipage_doc(cfg)
        self.assertGreater(doc.pages, 1)
        g = to_gcode(doc)
        lines = g.splitlines()
        self.assertIn("G21", lines)
        self.assertIn("G90", lines)
        self.assertIn("G0 Z7.500", lines)
        self.assertIn("G0 Z-1.250", lines)
        self.assertEqual(sum(1 for line in lines if line == "M0"), doc.pages - 1)
        self.assertIn("M2", lines[-1])
        p0 = doc.placements[0]
        self.assertTrue(any(p0.variant_id in line and p0.provenance["sample_id"] in line for line in lines))
        expected_y = md2gcode.PAGE_HEIGHT_MM - p0.polylines[0][0][1]
        self.assertIn(f"G0 X{p0.polylines[0][0][0]:.3f} Y{expected_y:.3f}", g)

        # Cada G1 es segmento interior de una polyline; no hay conectores de viaje.
        n_segments = sum(max(0, len(poly) - 1) for pl in doc.placements for poly in pl.polylines)
        self.assertEqual(sum(1 for line in lines if line.startswith("G1 X")), n_segments)
        for line in lines:
            if line.startswith(("G0 X", "G1 X")):
                self.assertRegex(line, r"X-?\d+\.\d{3} Y-?\d+\.\d{3}")

        no_pause = to_gcode(doc, Config(page_pause=False))
        self.assertNotIn("\nM0\n", "\n" + no_pause)

    def test_pdf_handwritten_media_box_pages_and_xref(self):
        doc = self.make_multipage_doc(Config(size_mm=5.0, margin_mm=15.0, line_width_mm=0.5))
        data = pdf_bytes(doc)
        self.assertTrue(data.startswith(b"%PDF-1.4"))
        self.assertEqual(data.count(b"/MediaBox [0 0 612 792]"), doc.pages)
        self.assertEqual(len(re.findall(rb"/Type /Page(?!s)", data)), doc.pages)
        self.assertIn(f"/Count {doc.pages}".encode(), data)
        self.assertNotIn(b"/Font", data)
        self.assertNotIn(b"BT", data)

        m = re.search(rb"startxref\n(\d+)\n%%EOF", data)
        self.assertIsNotNone(m)
        xref_pos = int(m.group(1))
        self.assertEqual(data[xref_pos:xref_pos + 4], b"xref")
        # Comprueba cada offset declarado en el xref contra su cabecera "N 0 obj".
        # max_obj = 2 + 2*pages
        max_obj = 2 + 2 * doc.pages
        entries = data[xref_pos:].splitlines()[2:2 + max_obj + 1]
        self.assertEqual(len(entries), max_obj + 1)
        for obj_id, entry in enumerate(entries[1:], start=1):
            offset = int(entry.split()[0])
            self.assertEqual(data[offset:offset + 20].split(b" obj")[0], f"{obj_id} 0".encode())

        first = doc.placements[0].polylines[0][0]
        exp_x = first[0] * md2gcode.MM_TO_PT
        exp_y = 792 - first[1] * md2gcode.MM_TO_PT
        self.assertIn(f"{exp_x:.3f} {exp_y:.3f} m".encode(), data)

        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "sub.pdf"
            write_pdf(doc, target)
            self.assertEqual(target.read_bytes(), data)

    def test_public_convert_paths_and_dict_bank(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            bank_path = td / "banco.json"
            bank_path.write_text(json.dumps(raw_bank(["a"])), encoding="utf-8")
            md_path = td / "in.md"
            md_path.write_text("aaa", encoding="utf-8")
            gp, pp = td / "a.gcode", td / "a.pdf"
            doc = convert(md_path, bank_path, gp, pp, Config())
            self.assertEqual(len(doc.placements), 3)
            self.assertTrue(gp.read_text(encoding="utf-8").startswith("; md2gcode"))
            self.assertTrue(pp.read_bytes().startswith(b"%PDF"))


class CliTests(unittest.TestCase):
    def run_cli(self, args, hashseed="1"):
        import os
        env = dict(os.environ, PYTHONHASHSEED=hashseed)
        return subprocess.run(
            [sys.executable, str(MODULE_PATH), *map(str, args)],
            capture_output=True, text=True, env=env, timeout=60,
        )

    def test_cli_end_to_end_and_determinism_across_hashseed(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            bpath = td / "bank.json"
            bpath.write_text(json.dumps(raw_bank(["a", "b"])), encoding="utf-8")
            mpath = td / "entrada.md"
            mpath.write_text("# ab\n\n" + "\n\n".join(["ab"] * 70), encoding="utf-8")
            g1, p1 = td / "uno.gcode", td / "uno.pdf"
            g2, p2 = td / "dos.gcode", td / "dos.pdf"
            r1 = self.run_cli([mpath, "--bank", bpath, "--gcode", g1, "--pdf", p1,
                               "--seed", "42", "--size-mm", "5", "--margin-mm", "15"], "1")
            r2 = self.run_cli([mpath, "--bank", bpath, "--gcode", g2, "--pdf", p2,
                               "--seed", "42", "--size-mm", "5", "--margin-mm", "15",
                               "--no-page-pause"], "98765")
            # Primero compara con page_pause igual (segunda ejecución desactiva pausas).
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertTrue(g1.read_bytes() and p1.read_bytes().startswith(b"%PDF"))
            self.assertNotIn("\nM0\n", "\n" + g2.read_text(encoding="utf-8"))
            r3 = self.run_cli([mpath, "--bank", bpath, "--gcode", g2, "--pdf", p2,
                               "--seed", "42", "--size-mm", "5", "--margin-mm", "15"], "777")
            self.assertEqual(r3.returncode, 0, r3.stderr)
            self.assertEqual(g1.read_bytes(), g2.read_bytes())
            self.assertEqual(p1.read_bytes(), p2.read_bytes())

    def test_cli_missing_error_nonzero_no_outputs_and_skip_stderr(self):
        with tempfile.TemporaryDirectory() as td:
            td = Path(td)
            bpath = td / "bank.json"
            bpath.write_text(json.dumps(raw_bank(["a", "b"])), encoding="utf-8")
            mpath = td / "missing.md"
            mpath.write_text("a?b", encoding="utf-8")
            gp, pp = td / "out.gcode", td / "out.pdf"
            err = self.run_cli([mpath, "--bank", bpath, "--gcode", gp, "--pdf", pp])
            self.assertNotEqual(err.returncode, 0)
            self.assertIn("?", err.stderr)
            self.assertFalse(gp.exists())
            self.assertFalse(pp.exists())

            skip = self.run_cli([mpath, "--bank", bpath, "--gcode", gp, "--pdf", pp,
                                 "--on-missing", "skip"])
            self.assertEqual(skip.returncode, 0, skip.stderr)
            self.assertIn("?", skip.stderr)
            self.assertTrue(gp.exists() and pp.exists())
            gtext = gp.read_text(encoding="utf-8")
            self.assertIn("variant_id=", gtext)
            self.assertEqual(gtext.count("; token text="), 2)


if __name__ == "__main__":
    unittest.main()
