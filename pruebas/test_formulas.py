import tempfile, unittest
from pathlib import Path
from md2gcode.api import convert


def _trazos(texto):
    with tempfile.TemporaryDirectory() as d:
        md = Path(d) / "f.md"
        md.write_text(texto, encoding="utf-8")
        return sum(p.read_text(encoding="utf-8").count("G1 ")
                   for p in convert(str(md), output_dir=d))


class TestFormulasSeDibujan(unittest.TestCase):
    def test_sans_por_defecto(self):
        self.assertGreater(_trazos("a $x^2$ b"), _trazos("a b"))
        self.assertGreater(_trazos("$$y=x+1$$"), 0)


if __name__ == "__main__":
    unittest.main()
