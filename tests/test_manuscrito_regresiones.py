"""Regresiones M4/M5 y menores m1/m2/m3 de manuscrito.py (sinteticas)."""

import argparse
import contextlib
import importlib.util
import io
import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

try:
    import cv2
    import numpy as np
    import pymupdf
except ImportError as e:  # deps opcionales del humanizador
    raise unittest.SkipTest(f"faltan deps del humanizador: {e}")

_RUTA = Path(__file__).resolve().parents[1] / "md2gcode" / "humanizer" / "manuscrito.py"
_spec = importlib.util.spec_from_file_location("manuscrito", _RUTA)
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)

NS = "{http://www.w3.org/2000/svg}"


def variante(vid, w=100, h=50, baseline=40, x_height=40, color="#111111", tinta="negra", **extra):
    v = dict(id=vid, w=w, h=h, baseline=baseline, x_height=x_height, slant=0.0,
             tinta=tinta, color=color, aprobada=True, aprobacion="manual",
             contornos=[[[0, 0], [w, 0], [w, baseline], [0, baseline]]],
             bbox=[0, 0, w, h])
    v.update(extra)
    return v


def banco(palabras, dpi=300, stats=None):
    return dict(dpi=dpi, palabras=palabras,
                stats=stats or dict(gaps=[30], tilts=[0], resid=[0], pitches=[90]))


def args_componer(frase, banco_path, out, **kw):
    base = dict(frase=frase, banco=str(banco_path), out=str(out), ancho=2200, semilla=0,
                tinta="auto", fondo="#ffffff", parcial=False,
                dpi_salida=M.DPI_SALIDA, altura_x=None, aprobados=None, aprobar=[])
    base.update(kw)
    return argparse.Namespace(**base)


def componer_en(tmp, B, frase, **kw):
    bp = Path(tmp) / "banco.json"
    bp.write_text(json.dumps(B), encoding="utf-8")
    out = Path(tmp) / "frase.svg"
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        rc = M.componer(args_componer(frase, bp, out, **kw))
    return rc, out


def paths(svg_path):
    raiz = ET.parse(svg_path).getroot()
    return raiz.findall(f"{NS}path")


class TestM4EscalaRenglon(unittest.TestCase):
    """M4: un renglon normal no mueve la escala; solo un titulo conserva H."""

    def test_renglon_normal_usa_xh_hoja_no_H(self):
        v = variante("ll", xh_renglon=67, xh_hoja=49, xh_documento=50,
                     xh_normalizada=67 * 50 / 49)
        self.assertAlmostEqual(M.xh_efectiva(v), 50.0, places=4)

    def test_titulo_conserva_H(self):
        v = variante("tit", xh_renglon=80, xh_hoja=49, xh_documento=50)
        self.assertAlmostEqual(M.xh_efectiva(v), 80 * 50 / 49, places=4)

    def test_sin_xh_hoja_usa_documento_y_tope(self):
        v = variante("x", xh_renglon=67, xh_hoja=50, xh_documento=50, escala_hoja=1)
        self.assertAlmostEqual(M.xh_efectiva(v), 50.0)
        v2 = variante("y", xh_renglon=80, xh_hoja=50, xh_documento=50, escala_hoja=1)
        self.assertAlmostEqual(M.xh_efectiva(v2), 80.0)

    def test_componer_mano_ll_misma_escala(self):
        B = banco({
            "mano": [variante("mano", xh_renglon=49, xh_hoja=49, xh_documento=50,
                              xh_normalizada=49 * 50 / 49)],
            "ll": [variante("ll", xh_renglon=67, xh_hoja=49, xh_documento=50,
                            xh_normalizada=67 * 50 / 49)],
        })
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = componer_en(tmp, B, "mano ll")
            self.assertEqual(rc, 0)
            self.assertEqual([p.get("data-escala") for p in paths(out)], ["1", "1"])


class TestM5Caja(unittest.TestCase):
    """M5: la clave del banco y la busqueda conservan mayusculas/minusculas."""

    def test_id_candidato_distingue_caja(self):
        a = M.id_candidato(1, 1, 1, "casa", [0, 0, 10, 10], 300)
        b = M.id_candidato(1, 1, 1, "CASA", [0, 0, 10, 10], 300)
        self.assertNotEqual(a, b)

    def test_compone_case_exacto_sin_mezclar(self):
        B = banco({"casa": [variante("min", color="#111111")],
                   "CASA": [variante("may", color="#222222")]})
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = componer_en(tmp, B, "casa CASA casa")
            self.assertEqual(rc, 0)
            self.assertEqual([p.get("data-id") for p in paths(out)], ["min", "may", "min"])

    def test_banco_viejo_minuscula_avisa_y_usa(self):
        B = banco({"casa": [variante("min")]})
        with tempfile.TemporaryDirectory() as tmp:
            bp = Path(tmp) / "banco.json"
            bp.write_text(json.dumps(B), encoding="utf-8")
            out = Path(tmp) / "frase.svg"
            err = io.StringIO()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(err):
                rc = M.componer(args_componer("CASA", bp, out))
            self.assertEqual(rc, 0)
            self.assertIn("sin coincidencia exacta de caja", err.getvalue())
            self.assertEqual([p.get("data-id") for p in paths(out)], ["min"])

    def test_ambiguedad_de_caja_no_elige(self):
        B = banco({"casa": [variante("min")], "CASA": [variante("may")]})
        with tempfile.TemporaryDirectory() as tmp:
            bp = Path(tmp) / "banco.json"
            bp.write_text(json.dumps(B), encoding="utf-8")
            out = Path(tmp) / "frase.svg"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = M.componer(args_componer("Casa", bp, out))
            self.assertEqual(rc, 2)
            self.assertFalse(out.exists())


class TestM3AprobacionPuerta(unittest.TestCase):
    """m3: solo aprobacion='manual' se usa; puerta y sin campo no."""

    def test_puerta_y_sin_campo_no_se_usan_y_avisan(self):
        sin_campo = variante("v")
        del sin_campo["aprobacion"]
        B = banco({
            "a": [variante("p", aprobada=True, aprobacion="puerta")],
            "b": [variante("m", aprobada=True, aprobacion="manual")],
            "c": [sin_campo],
            "d": [variante("r", aprobada=False, aprobacion="manual")],
        })
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            P = M.variantes_usables(B)
        self.assertNotIn("a", P)
        self.assertIn("b", P)
        self.assertNotIn("c", P)
        self.assertNotIn("d", P)
        self.assertIn("3 variante(s) sin aprobación manual", err.getvalue())
        self.assertIn("reconstruye el banco", err.getvalue())


class TestM2Plantilla(unittest.TestCase):
    """m2: la plantilla avisa que la lista reemplaza, no acumula."""

    def test_encabezado_avisa_reemplazo(self):
        texto = M._texto_plantilla([], set(), set(), [])
        self.assertIn("reemplaza", texto.lower())
        self.assertIn("no se acumula", texto.lower())


class TestM1Manifiesto(unittest.TestCase):
    """m1: recuperar una publicacion interrumpida con manifiesto."""

    def _staging(self, out, comprometida=False):
        staging = Path(out) / ".tmp-publicacion-test"
        (staging / "backup").mkdir(parents=True)
        (staging / "backup" / "0").write_text("viejo", encoding="utf-8")
        (Path(out) / "banco.json").write_text("nuevo", encoding="utf-8")
        man = {
            "version": 1,
            "comprometida": comprometida,
            "entradas": [{
                "nombre": "banco.json",
                "tipo_anterior": "archivo",
                "enlace": None,
                "backup": "0",
            }],
        }
        (staging / "manifiesto.json").write_text(json.dumps(man), encoding="utf-8")
        return staging

    def test_recupera_archivo_y_borra_temporal(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = self._staging(tmp, False)
            M._recuperar_transacciones_pendientes(tmp)
            self.assertEqual((Path(tmp) / "banco.json").read_text(encoding="utf-8"), "viejo")
            self.assertFalse(staging.exists())

    def test_manifiesto_comprometido_no_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            staging = self._staging(tmp, True)
            M._recuperar_transacciones_pendientes(tmp)
            self.assertEqual((Path(tmp) / "banco.json").read_text(encoding="utf-8"), "nuevo")
            self.assertFalse(staging.exists())

    def test_segunda_recuperacion_completa_la_interrumpida(self):
        # m1: restaurar copia, no consume el backup; si la recuperacion
        # se interrumpe a mitad, la siguiente la completa.
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp) / ".tmp-publicacion-test"
            (staging / "backup").mkdir(parents=True)
            estados = []
            for i, (nombre, anterior, actual) in enumerate((
                    ("a.txt", "anterior A", "nuevo A"),
                    ("b.txt", "anterior B", "nuevo B"))):
                (staging / "backup" / str(i)).write_text(anterior, encoding="utf-8")
                (Path(tmp) / nombre).write_text(actual, encoding="utf-8")
                estados.append(dict(
                    nombre=nombre, dst=str(Path(tmp) / nombre),
                    backup=str(staging / "backup" / str(i)),
                    tipo_anterior="archivo", enlace=None, tocada=True))
            M._escribir_manifiesto(str(staging), estados)
            original = M._restaurar_entrada
            llamadas = []

            def interrumpir(estado):
                llamadas.append(estado["nombre"])
                if len(llamadas) == 2:
                    raise OSError("interrupcion simulada")
                return original(estado)

            with mock.patch.object(M, "_restaurar_entrada",
                                   side_effect=interrumpir):
                with self.assertRaises(RuntimeError):
                    M._recuperar_transacciones_pendientes(tmp)
            self.assertEqual((Path(tmp) / "a.txt").read_text(encoding="utf-8"),
                             "anterior A")
            self.assertEqual((Path(tmp) / "b.txt").read_text(encoding="utf-8"),
                             "nuevo B")
            self.assertTrue((staging / "backup" / "0").is_file())
            M._recuperar_transacciones_pendientes(tmp)
            self.assertEqual((Path(tmp) / "a.txt").read_text(encoding="utf-8"),
                             "anterior A")
            self.assertEqual((Path(tmp) / "b.txt").read_text(encoding="utf-8"),
                             "anterior B")
            self.assertFalse(staging.exists())

    def test_staging_a_medio_borrar_no_bloquea(self):
        # m6: corte durante el rmtree tras restaurar deja manifiesto sin
        # backups; ya va marcado comprometida y no bloquea lo siguiente.
        import shutil
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            staging = Path(tmp) / ".tmp-publicacion-test"
            (staging / "backup").mkdir(parents=True)
            (staging / "backup" / "0").write_text("anterior", encoding="utf-8")
            (Path(tmp) / "dato.txt").write_text("nuevo", encoding="utf-8")
            estados = [dict(nombre="dato.txt",
                            dst=str(Path(tmp) / "dato.txt"),
                            backup=str(staging / "backup" / "0"),
                            tipo_anterior="archivo", enlace=None, tocada=True)]
            M._escribir_manifiesto(str(staging), estados)
            rmtree_real = shutil.rmtree

            def rmtree_interrumpido(path, *a, **kw):
                if str(path) == str(staging):
                    rmtree_real(staging / "backup", ignore_errors=True)
                    return
                return rmtree_real(path, *a, **kw)

            with mock.patch.object(M.shutil, "rmtree",
                                   side_effect=rmtree_interrumpido):
                M._recuperar_transacciones_pendientes(tmp)
            self.assertEqual((Path(tmp) / "dato.txt").read_text(encoding="utf-8"),
                             "anterior")
            man = json.loads((staging / M._MANIFIESTO).read_text(encoding="utf-8"))
            self.assertTrue(man["comprometida"])
            M._publicar_transaccion(tmp, [("dato.txt", b"siguiente")])
            self.assertEqual((Path(tmp) / "dato.txt").read_bytes(), b"siguiente")
            self.assertFalse(staging.exists())


if __name__ == "__main__":
    unittest.main()
