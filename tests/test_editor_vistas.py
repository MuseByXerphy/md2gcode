"""Pruebas sin display para editor_vistas (funciones puras e import)."""

from __future__ import annotations

import ast
import unittest


class TestImportSinTkinter(unittest.TestCase):
    def test_editor_vistas_no_importa_tkinter_a_nivel_de_modulo(self) -> None:
        from md2gcode import editor_vistas as ev

        with open(ev.__file__, "r", encoding="utf-8") as archivo:
            codigo = archivo.read()
        arbol = ast.parse(codigo)

        for nodo in arbol.body:
            if isinstance(nodo, ast.Import):
                for alias in nodo.names:
                    self.assertNotIn(
                        "tkinter",
                        alias.name,
                        "tkinter importado a nivel de módulo",
                    )
            elif isinstance(nodo, ast.ImportFrom):
                modulo = nodo.module or ""
                self.assertNotIn(
                    "tkinter",
                    modulo,
                    "tkinter importado a nivel de módulo",
                )

    def test_importar_editor_vistas_funciona(self) -> None:
        from md2gcode import editor_vistas as ev

        self.assertTrue(hasattr(ev, "escala_hoja"))
        self.assertTrue(hasattr(ev, "clic_a_mm"))
        self.assertTrue(hasattr(ev, "mm_a_clic"))
        self.assertTrue(hasattr(ev, "construir_pestana_lienzo"))
        self.assertTrue(hasattr(ev, "construir_pestana_coordenadas"))


class TestEscalaHoja(unittest.TestCase):
    def test_escala_cuadrada_exacta(self) -> None:
        from md2gcode.editor_vistas import escala_hoja

        e = escala_hoja(210, 297, 420, 594, 0)
        self.assertAlmostEqual(e, 2.0, places=6)

    def test_escala_ancho_limita(self) -> None:
        from md2gcode.editor_vistas import escala_hoja

        # Área 420x10000 con margen 0: ancho 420/210 = 2, alto 10000/297 = 33
        e = escala_hoja(210, 297, 420, 10000, 0)
        self.assertAlmostEqual(e, 2.0, places=6)

    def test_escala_alto_limita(self) -> None:
        from md2gcode.editor_vistas import escala_hoja

        # Área 10000x594 con margen 0: alto 594/297 = 2
        e = escala_hoja(210, 297, 10000, 594, 0)
        self.assertAlmostEqual(e, 2.0, places=6)

    def test_escala_con_margen(self) -> None:
        from md2gcode.editor_vistas import escala_hoja

        # Área útil = 1000-2*20 = 960; 960/210=4.571..., 960/297=3.2323...
        e = escala_hoja(210, 297, 1000, 1000, 20)
        self.assertAlmostEqual(e, 960.0 / 297.0, places=6)

    def test_validacion_ancho_cero(self) -> None:
        from md2gcode.editor_vistas import escala_hoja

        with self.assertRaises(ValueError):
            escala_hoja(0, 297, 400, 400, 0)

    def test_validacion_negativo(self) -> None:
        from md2gcode.editor_vistas import escala_hoja

        with self.assertRaises(ValueError):
            escala_hoja(-210, 297, 400, 400, 0)
        with self.assertRaises(ValueError):
            escala_hoja(210, -297, 400, 400, 0)

    def test_validacion_infinito(self) -> None:
        from md2gcode.editor_vistas import escala_hoja

        with self.assertRaises(ValueError):
            escala_hoja(float("inf"), 297, 400, 400, 0)
        with self.assertRaises(ValueError):
            escala_hoja(210, float("nan"), 400, 400, 0)

    def test_validacion_booleano(self) -> None:
        from md2gcode.editor_vistas import escala_hoja

        with self.assertRaises(ValueError):
            escala_hoja(True, 297, 400, 400, 0)
        with self.assertRaises(ValueError):
            escala_hoja(210, 297, 400, 400, True)

    def test_validacion_margen_negativo(self) -> None:
        from md2gcode.editor_vistas import escala_hoja

        with self.assertRaises(ValueError):
            escala_hoja(210, 297, 400, 400, -5)

    def test_validacion_area_util_no_positiva(self) -> None:
        from md2gcode.editor_vistas import escala_hoja

        with self.assertRaises(ValueError):
            escala_hoja(210, 297, 100, 100, 60)
        with self.assertRaises(ValueError):
            escala_hoja(210, 297, 0, 400, 0)


class TestClicMM(unittest.TestCase):
    def test_ida_y_vuelta_esquinas_y_centro(self) -> None:
        from md2gcode.editor_vistas import clic_a_mm, mm_a_clic

        escala = 2.0
        alto_mm = 297.0
        margen = 20.0
        puntos = [
            (0.0, 0.0),
            (0.0, 297.0),
            (210.0, 0.0),
            (210.0, 297.0),
            (105.0, 148.5),
            (50.0, 200.0),
            (1.5, 250.25),
        ]
        for x_mm, y_mm in puntos:
            x_px, y_px = mm_a_clic(
                x_mm, y_mm, escala, alto_mm, margen
            )
            x2, y2 = clic_a_mm(x_px, y_px, escala, alto_mm, margen)
            self.assertAlmostEqual(x2, x_mm, places=6)
            self.assertAlmostEqual(y2, y_mm, places=6)

    def test_clic_esquina_superior_izquierda_da_x_pequena_y_cercana_al_alto(self) -> None:
        from md2gcode.editor_vistas import clic_a_mm

        escala = 2.0
        alto_mm = 297.0
        margen = 20.0
        # Clic justo en la esquina sup-izq del área de la hoja
        x_mm, y_mm = clic_a_mm(margen, margen, escala, alto_mm, margen)
        self.assertAlmostEqual(x_mm, 0.0, places=6)
        self.assertAlmostEqual(y_mm, alto_mm, places=6)

        # Clic ligeramente dentro
        x_mm2, y_mm2 = clic_a_mm(
            margen + 5, margen + 5, escala, alto_mm, margen
        )
        self.assertGreater(x_mm2, 0.0)
        self.assertLess(y_mm2, alto_mm)
        self.assertAlmostEqual(y_mm2, alto_mm - 2.5, places=6)

    def test_validacion_escala_invalida(self) -> None:
        from md2gcode.editor_vistas import clic_a_mm, mm_a_clic

        with self.assertRaises(ValueError):
            clic_a_mm(0, 0, 0, 297, 20)
        with self.assertRaises(ValueError):
            clic_a_mm(0, 0, -1, 297, 20)
        with self.assertRaises(ValueError):
            clic_a_mm(0, 0, float("inf"), 297, 20)
        with self.assertRaises(ValueError):
            mm_a_clic(0, 0, 0, 297, 20)
        with self.assertRaises(ValueError):
            mm_a_clic(0, 0, True, 297, 20)


if __name__ == "__main__":
    unittest.main()