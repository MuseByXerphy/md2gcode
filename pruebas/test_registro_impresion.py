"""Tests de registro_impresion.py (Ronda 2, Tarea B). Sintéticos, sin impresora."""
import math
import unittest

from md2gcode import registro_impresion as reg


class TestRegistroImpresion(unittest.TestCase):
    def test_identidad(self):
        from md2gcode.model import Segment
        t = reg.TransformacionAfin()
        x, y = t.aplicar(10.0, 20.0)
        self.assertAlmostEqual(x, 10.0)
        self.assertAlmostEqual(y, 20.0)
        perfil = reg.PerfilRegistro(t, reg.AreaImprimible())
        seg = Segment([(10.0, 20.0), (11.0, 21.0)])
        salida = reg.transformar_segmentos([seg], perfil)
        self.assertIs(salida[0], seg)

    def test_escala_100mm(self):
        mm = [(0, 0), (100, 0), (0, 100), (100, 100), (50, 50), (25, 75)]
        pdf = [(0, 0), (100, 0), (0, 100), (100, 100), (50, 50), (25, 75)]
        p = reg.calibrar(mm, pdf)
        sx, sy = p.transformacion.escala_xy()
        self.assertAlmostEqual(sx, 1.0, places=3)
        self.assertAlmostEqual(sy, 1.0, places=3)

    def test_desplazamiento(self):
        mm = [(0, 0), (100, 0), (0, 100), (100, 100), (50, 50), (25, 75)]
        pdf = [(x + 2, y + 3) for x, y in mm]
        p = reg.calibrar(mm, pdf)
        x, y = p.transformar(10, 10)
        self.assertAlmostEqual(x, 12.0, places=2)
        self.assertAlmostEqual(y, 13.0, places=2)
        from md2gcode.model import Segment
        salida = reg.transformar_segmentos(
            [Segment([(10.0, 10.0), (20.0, 20.0)])], p
        )
        self.assertAlmostEqual(salida[0].pts[0][0], 12.0, places=2)
        self.assertAlmostEqual(salida[0].pts[0][1], 13.0, places=2)

    def test_rotacion(self):
        ang = math.radians(0.1)
        mm = [(0, 0), (100, 0), (0, 100), (100, 100), (50, 50), (25, 75)]
        pdf = [(x * math.cos(ang) - y * math.sin(ang),
                x * math.sin(ang) + y * math.cos(ang)) for x, y in mm]
        p = reg.calibrar(mm, pdf)
        self.assertAlmostEqual(p.transformacion.rotacion_deg(), 0.1, places=1)

    def test_uniformidad_centro_bordes(self):
        mm = [(0, 0), (100, 0), (0, 100), (100, 100), (50, 50), (25, 75)]
        pdf = [(x * 1.001, y * 1.001) for x, y in mm]
        p = reg.calibrar(mm, pdf)
        for (xm, ym), (xp, yp) in zip(mm, pdf):
            ex, ey = p.transformar(xm, ym)
            self.assertLess(math.hypot(ex - xp, ey - yp), 0.1)

    def test_guardar_cargar(self):
        import tempfile
        from pathlib import Path
        mm = [(0, 0), (100, 0), (0, 100), (100, 100), (50, 50), (25, 75)]
        p = reg.calibrar(mm, mm)
        with tempfile.TemporaryDirectory() as d:
            ruta = Path(d) / "reg.json"
            reg.guardar_perfil(p, ruta)
            p2 = reg.cargar_perfil(ruta)
            self.assertAlmostEqual(p2.transformacion.a, p.transformacion.a)

    def test_punto_fuera_area(self):
        p = reg.calibrar(
            [(0, 0), (100, 0), (0, 100), (100, 100), (50, 50), (25, 75)],
            [(0, 0), (100, 0), (0, 100), (100, 100), (50, 50), (25, 75)],
            area_imprimible=reg.AreaImprimible(0, 0, 50, 50),
        )
        ok, _ = p.validar(10, 10)
        self.assertTrue(ok)
        ok, _ = p.validar(80, 80)
        self.assertFalse(ok)


if __name__ == "__main__":
    unittest.main()