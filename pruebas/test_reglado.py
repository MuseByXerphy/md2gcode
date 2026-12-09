"""pruebas/test_reglado.py — Pruebas unitarias de md2gcode/reglado.py.

Cubre: Y del renglón n, avanzar, reiniciar, construcción desde reglado.json
(validación y errores claros), serialización y utilidades de conveniencia.

Solo stdlib (unittest, json, tempfile, pathlib). No usa PIL/numpy/matplotlib.
No toca la suite de equivalencia: pruebas/probar_equivalencia.py debe seguir
en PASA sin parámetros nuevos (salvo la línea H1 eliminada deliberadamente).
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from md2gcode import reglado as R


def _cfg_valida(**over):
    base = dict(
        paso_mm=7.0,
        primer_renglon_mm=30.0,
        tipo_hoja="raya_simple",
        tipo_papel="blanco",
        alto_hoja_mm=260.0,
        ancho_hoja_mm=200.0,
        separacion_par_mm=None,
        confianza=None,
        origen="manual",
    )
    base.update(over)
    return R.ConfigReglado(**base)


class TestConfigRegladoValidacion(unittest.TestCase):
    def test_config_valida(self):
        c = _cfg_valida()
        self.assertEqual(c.paso_mm, 7.0)
        self.assertEqual(c.primer_renglon_mm, 30.0)

    def test_paso_no_positivo(self):
        with self.assertRaises(R.RegladoError):
            _cfg_valida(paso_mm=0.0)
        with self.assertRaises(R.RegladoError):
            _cfg_valida(paso_mm=-1.0)

    def test_paso_fuera_de_rango(self):
        with self.assertRaises(R.RegladoError):
            _cfg_valida(paso_mm=R.PASO_MIN_MM - 0.1)
        with self.assertRaises(R.RegladoError):
            _cfg_valida(paso_mm=R.PASO_MAX_MM + 0.1)

    def test_primer_renglon_fuera_de_hoja(self):
        with self.assertRaises(R.RegladoError):
            _cfg_valida(primer_renglon_mm=-1.0)
        with self.assertRaises(R.RegladoError):
            _cfg_valida(primer_renglon_mm=260.1)

    def test_alto_y_ancho_positivos(self):
        with self.assertRaises(R.RegladoError):
            _cfg_valida(alto_hoja_mm=0.0)
        with self.assertRaises(R.RegladoError):
            _cfg_valida(ancho_hoja_mm=0.0)

    def test_tipo_hoja_invalido(self):
        with self.assertRaises(R.RegladoError):
            _cfg_valida(tipo_hoja="cuadricula")  # falta la 'd'

    def test_tipo_papel_invalido(self):
        with self.assertRaises(R.RegladoError):
            _cfg_valida(tipo_papel="verde")

    def test_origen_invalido(self):
        with self.assertRaises(R.RegladoError):
            _cfg_valida(origen="otro")

    def test_doble_raya_exige_separacion(self):
        with self.assertRaises(R.RegladoError):
            _cfg_valida(tipo_hoja="doble_raya", separacion_par_mm=None)

    def test_doble_raya_separacion_debe_ser_menor_que_paso(self):
        with self.assertRaises(R.RegladoError):
            _cfg_valida(tipo_hoja="doble_raya", separacion_par_mm=7.0)
        with self.assertRaises(R.RegladoError):
            _cfg_valida(tipo_hoja="doble_raya", separacion_par_mm=0.0)

    def test_doble_raya_separacion_valida(self):
        c = _cfg_valida(tipo_hoja="doble_raya", separacion_par_mm=2.0)
        self.assertEqual(c.separacion_par_mm, 2.0)

    def test_otros_tipos_no_admiten_separacion(self):
        with self.assertRaises(R.RegladoError):
            _cfg_valida(tipo_hoja="raya_simple", separacion_par_mm=2.0)

    def test_confianza_fuera_de_rango(self):
        with self.assertRaises(R.RegladoError):
            _cfg_valida(confianza=-0.1)
        with self.assertRaises(R.RegladoError):
            _cfg_valida(confianza=1.1)

    def test_valores_no_finitos(self):
        with self.assertRaises(R.RegladoError):
            _cfg_valida(paso_mm=float("nan"))
        with self.assertRaises(R.RegladoError):
            _cfg_valida(primer_renglon_mm=float("inf"))


class TestYDeRenglon(unittest.TestCase):
    def setUp(self):
        self.c = _cfg_valida(paso_mm=7.0, primer_renglon_mm=30.0)

    def test_y_renglon_0(self):
        self.assertAlmostEqual(self.c.y_renglon(0), 30.0)

    def test_y_renglon_n(self):
        # Se escribe de arriba abajo: cada renglón baja un paso.
        self.assertAlmostEqual(self.c.y_renglon(1), 23.0)
        self.assertAlmostEqual(self.c.y_renglon(4), 2.0)

    def test_y_renglon_negativo(self):
        with self.assertRaises(R.RegladoError):
            self.c.y_renglon(-1)

    def test_y_renglon_fuera_de_hoja(self):
        # 30 - n*7 >= 0 → n <= 4.28 → n=5 cae bajo el borde inferior
        self.assertAlmostEqual(self.c.y_renglon(4), 2.0)
        with self.assertRaises(R.RegladoError):
            self.c.y_renglon(5)

    def test_renglones_en_hoja(self):
        # 0..4 son 5 renglones
        self.assertEqual(self.c.renglones_en_hoja(), 5)

    def test_y_linea_base_doble_raya(self):
        c = _cfg_valida(tipo_hoja="doble_raya", separacion_par_mm=2.0)
        # La línea base es la inferior de la pareja: y_renglon(n)
        self.assertAlmostEqual(c.y_linea_base_doble_raya(3), c.y_renglon(3))


class TestCursorReglado(unittest.TestCase):
    def setUp(self):
        self.c = _cfg_valida(paso_mm=7.0, primer_renglon_mm=30.0)
        self.cur = R.CursorReglado(self.c)

    def test_inicio(self):
        self.assertEqual(self.cur.renglon_actual, 0)
        self.assertAlmostEqual(self.cur.y_actual(), 30.0)

    def test_avanzar(self):
        self.assertEqual(self.cur.avanzar(), 1)
        self.assertAlmostEqual(self.cur.y_actual(), 23.0)
        self.assertEqual(self.cur.avanzar(), 2)
        self.assertAlmostEqual(self.cur.y_actual(), 16.0)

    def test_reiniciar(self):
        self.cur.avanzar()
        self.cur.avanzar()
        self.cur.reiniciar()
        self.assertEqual(self.cur.renglon_actual, 0)
        self.assertAlmostEqual(self.cur.y_actual(), 30.0)

    def test_ir_a(self):
        self.assertEqual(self.cur.ir_a(3), 3)
        self.assertAlmostEqual(self.cur.y_actual(), 9.0)

    def test_ir_a_fuera_de_hoja(self):
        with self.assertRaises(R.RegladoError):
            self.cur.ir_a(1000)

    def test_avanzar_mas_alla_de_la_hoja_no_muta(self):
        # avanzar solo devuelve n+1; la validación de hoja la hace y_renglon
        n = self.cur.avanzar()
        self.assertEqual(n, 1)


class TestJSON(unittest.TestCase):
    def _dict_valido(self, **over):
        d = {
            "version": R.VERSION_SOPORTADA,
            "unidades": "mm",
            "tipo_hoja": "raya_simple",
            "tipo_papel": "blanco",
            "paso_mm": 7.0,
            "primer_renglon_mm": 30.0,
            "alto_hoja_mm": 260.0,
            "ancho_hoja_mm": 200.0,
            "separacion_par_mm": None,
            "confianza": None,
            "origen": "manual",
        }
        d.update(over)
        return d

    def test_desde_dict_valido(self):
        c = R.config_desde_dict(self._dict_valido())
        self.assertEqual(c.paso_mm, 7.0)
        self.assertEqual(c.tipo_hoja, "raya_simple")

    def test_version_no_soportada(self):
        with self.assertRaises(R.RegladoArchivoError):
            R.config_desde_dict(self._dict_valido(version=99))

    def test_unidades_no_soportadas(self):
        with self.assertRaises(R.RegladoArchivoError):
            R.config_desde_dict(self._dict_valido(unidades="in"))

    def test_faltan_claves(self):
        d = self._dict_valido()
        del d["paso_mm"]
        with self.assertRaises(R.RegladoArchivoError):
            R.config_desde_dict(d)

    def test_valor_no_numerico(self):
        with self.assertRaises(R.RegladoArchivoError):
            R.config_desde_dict(self._dict_valido(paso_mm="7"))

    def test_ida_y_vuelta(self):
        c = _cfg_valida()
        d = R.config_a_dict(c)
        c2 = R.config_desde_dict(d)
        self.assertEqual(c, c2)

    def test_cargar_y_guardar(self):
        c = _cfg_valida(tipo_hoja="doble_raya", separacion_par_mm=2.0,
                        confianza=0.87, origen="detector")
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "reglado.json"
            R.guardar_config(c, p)
            self.assertTrue(p.is_file())
            c2 = R.cargar_config(p)
            self.assertEqual(c, c2)

    def test_cargar_archivo_inexistente(self):
        with self.assertRaises(R.RegladoArchivoError):
            R.cargar_config("/ruta/que/no/existe/reglado.json")

    def test_cargar_json_invalido(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "mal.json"
            p.write_text("{no es json", encoding="utf-8")
            with self.assertRaises(R.RegladoArchivoError):
                R.cargar_config(p)

    def test_cargar_json_no_dict(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "lista.json"
            p.write_text("[1, 2, 3]", encoding="utf-8")
            with self.assertRaises(R.RegladoArchivoError):
                R.cargar_config(p)


class TestUtilidades(unittest.TestCase):
    def test_config_por_defecto(self):
        c = R.config_por_defecto()
        self.assertEqual(c.tipo_hoja, "raya_simple")
        self.assertEqual(c.tipo_papel, "blanco")
        self.assertGreater(c.paso_mm, 0)

    def test_con_tipo_hoja(self):
        c = _cfg_valida()
        c2 = R.con_tipo_hoja(c, "cuadriculada")
        self.assertEqual(c2.tipo_hoja, "cuadriculada")
        self.assertIsNone(c2.separacion_par_mm)

    def test_con_tipo_hoja_doble_raya_sin_separacion(self):
        c = _cfg_valida()
        with self.assertRaises(R.RegladoError):
            R.con_tipo_hoja(c, "doble_raya")

    def test_con_tipo_hoja_invalido(self):
        c = _cfg_valida()
        with self.assertRaises(R.RegladoError):
            R.con_tipo_hoja(c, "otra")


if __name__ == "__main__":
    unittest.main()
