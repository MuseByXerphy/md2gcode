"""Tests de md2gcode.editor y del CLI sin --gui. Sin display real (unittest)."""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from md2gcode.editor import Params, load_document, paginate, render_pdf, wrap_lines


class ParamsTest(unittest.TestCase):
    def test_params_default_valid(self):
        p = Params()
        self.assertEqual(p.page_width_mm, 210.0)
        self.assertEqual(p.line_height, 1.35)

    def test_params_invalid(self):
        cases = [
            {"font_size_pt": 5},
            {"font_size_pt": 100},
            {"line_height": 0.5},
            {"line_height": 5.0},
            {"margin_mm": -1},
            {"page_width_mm": 10},
            {"page_width_mm": 100, "margin_mm": 60},
            {"page_height_mm": 100, "margin_mm": 60},
        ]
        for kwargs in cases:
            with self.subTest(kwargs=kwargs):
                with self.assertRaises(ValueError):
                    Params(**kwargs)


class LoadDocumentTest(unittest.TestCase):
    def test_load_document_missing(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(FileNotFoundError):
                load_document(Path(td) / "no_existe.md")

    def test_load_document_bad_utf8(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "bad.md"
            p.write_bytes(b"\xff\xfe\x00\x80nope")
            with self.assertRaises(ValueError) as cm:
                load_document(p)
            self.assertIn("UTF-8", str(cm.exception))

    def test_load_document_ok(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "ok.md"
            p.write_text("Hola ñandú\nlínea 2\n", encoding="utf-8")
            self.assertEqual(load_document(p), "Hola ñandú\nlínea 2\n")


class WrapPaginateTest(unittest.TestCase):
    def test_wrap_lines_long(self):
        lines = wrap_lines("uno dos tres cuatro cinco seis", max_chars=10)
        self.assertTrue(all(len(l) <= 10 for l in lines))
        self.assertTrue(lines)

    def test_paginate(self):
        self.assertEqual(paginate([], 5), [[]])
        self.assertEqual(paginate(["a", "b", "c"], 2), [["a", "b"], ["c"]])


class RenderPdfTest(unittest.TestCase):
    def test_render_pdf_basic(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out.pdf"
            render_pdf("Hola mundo\n", Params(), out)
            data = out.read_bytes()
            self.assertTrue(data.startswith(b"%PDF-"))
            self.assertIn(b"%%EOF", data)
            self.assertIn(b"/WinAnsiEncoding", data)

    def test_render_pdf_accents(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out.pdf"
            render_pdf("acentos: áéíóú ñ\n", Params(), out)
            data = out.read_bytes()
            self.assertIn(b"\xe1", data)
            self.assertIn(b"\xf1", data)

    def test_render_pdf_escapes_parens(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out.pdf"
            render_pdf("a (b) \\ c", Params(), out)
            data = out.read_bytes()
            self.assertIn(b"\\(", data)
            self.assertIn(b"\\)", data)
            self.assertIn(b"\\\\", data)

    def test_render_pdf_paginated(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "out.pdf"
            text = "\n".join(f"línea {i}" for i in range(300))
            render_pdf(text, Params(), out)
            data = out.read_bytes()
            self.assertGreaterEqual(data.count(b"/Type /Page "), 2)


class CliEImportsTest(unittest.TestCase):
    def _run_cli(self, args):
        return subprocess.run(
            [sys.executable, "-m", "md2gcode.cli", *args],
            capture_output=True, text=True,
        )

    def test_cli_help_no_gui(self):
        r = self._run_cli(["--help"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("--gui", r.stdout)

    def test_cli_gui_rejected(self):
        r = self._run_cli(["--gui"])
        self.assertNotEqual(r.returncode, 0)
        err = (r.stderr or "").lower()
        self.assertTrue("gui" in err or "unrecognized" in err, err)

    def test_import_cli_no_tkinter_no_editor(self):
        code = (
            "import sys\n"
            "import md2gcode.cli\n"
            "assert 'tkinter' not in sys.modules, [k for k in sys.modules if 'tkinter' in k]\n"
            "assert 'md2gcode.editor' not in sys.modules\n"
            "print('OK')\n"
        )
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("OK", r.stdout)

    def test_import_editor_no_tkinter(self):
        code = (
            "import sys\n"
            "import md2gcode.editor\n"
            "assert 'tkinter' not in sys.modules, [k for k in sys.modules if 'tkinter' in k]\n"
            "print('OK')\n"
        )
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("OK", r.stdout)

    def test_import_motor_no_tkinter(self):
        # No se asume la ruta del módulo de motor: si no existe, se omite.
        code = (
            "import sys\n"
            "try:\n"
            "    import md2gcode.cli.motor\n"
            "except ImportError:\n"
            "    try:\n"
            "        from md2gcode.cli import motor\n"
            "    except ImportError:\n"
            "        raise SystemExit(42)\n"
            "assert 'tkinter' not in sys.modules, [k for k in sys.modules if 'tkinter' in k]\n"
            "print('OK')\n"
        )
        r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
        if r.returncode == 42:
            self.skipTest("módulo motor no disponible; no se asume md2gcode.cli.motor")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("OK", r.stdout)


if __name__ == "__main__":
    unittest.main()