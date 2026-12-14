import os, subprocess, sys, tempfile, unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent


class TestHumoCLI(unittest.TestCase):
    def test_la_cli_termina_sin_error(self):
        for formato in ("gcode", "pdf"):
            with self.subTest(formato=formato), tempfile.TemporaryDirectory() as d:
                md = Path(d) / "h.md"
                md.write_text("Hola mundo.\n", encoding="utf-8")
                p = subprocess.run(
                    [sys.executable, "-m", "md2gcode", str(md), "--output-format", formato,
                     "--output-dir", d, "--sin-aviso-actualizacion"],
                    cwd=RAIZ, capture_output=True,
                    env={**os.environ, "PYTHONIOENCODING": "utf-8"})
                self.assertEqual(p.returncode, 0, p.stderr.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
