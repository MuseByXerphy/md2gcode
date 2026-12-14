import io
import os
import unittest
from unittest import mock

from md2gcode import actualizaciones as act


class TestCompararVersiones(unittest.TestCase):
    def test_nueva(self):
        self.assertEqual(act.comparar_versiones("2.0.0", "2.1.0"), 1)
        self.assertEqual(act.comparar_versiones("2.0.0", "3.0.0"), 1)
        self.assertEqual(act.comparar_versiones("2.0.0", "2.0.1"), 1)

    def test_igual(self):
        self.assertEqual(act.comparar_versiones("2.0.0", "2.0.0"), 0)
        self.assertEqual(act.comparar_versiones("2.0.0", "v2.0.0"), 0)
        self.assertEqual(act.comparar_versiones("2.0", "2.0.0"), 0)

    def test_vieja(self):
        self.assertEqual(act.comparar_versiones("2.1.0", "2.0.0"), -1)
        self.assertEqual(act.comparar_versiones("3.0.0", "2.9.9"), -1)

    def test_con_v(self):
        self.assertEqual(act.comparar_versiones("v2.0.0", "v2.1.0"), 1)
        self.assertEqual(act.comparar_versiones("v2.0.0", "V2.0.0"), 0)

    def test_malformada(self):
        self.assertIsNone(act.comparar_versiones("no", "2.0.0"))
        self.assertIsNone(act.comparar_versiones("2.0.0", ""))
        self.assertIsNone(act.comparar_versiones("2.0.0", None))  # type: ignore[arg-type]


def _descarga_ok(payload):
    def _f(url):
        return payload
    return _f


def _descarga_error(url):
    raise OSError("sin red")


class TestAvisar(unittest.TestCase):
    def setUp(self):
        self._env = mock.patch.dict(os.environ, {}, clear=False)
        self._env.start()
        os.environ.pop(act._ENV_DISABLE, None)

    def tearDown(self):
        self._env.stop()

    def test_aviso_impreso(self):
        payload = {
            "tag_name": "v2.1.0",
            "html_url": "https://example.com/release/2.1.0",
        }
        buf = io.StringIO()
        msg = act.avisar_si_hay_actualizacion(
            version_actual="2.0.0",
            descargar=_descarga_ok(payload),
            salida=buf,
        )
        self.assertIsNotNone(msg)
        out = buf.getvalue()
        self.assertIn("2.1.0", out)
        self.assertIn("https://example.com/release/2.1.0", out)

    def test_sin_aviso_si_igual(self):
        payload = {"tag_name": "v2.0.0", "html_url": "x"}
        buf = io.StringIO()
        msg = act.avisar_si_hay_actualizacion(
            version_actual="2.0.0",
            descargar=_descarga_ok(payload),
            salida=buf,
        )
        self.assertIsNone(msg)
        self.assertEqual(buf.getvalue(), "")

    def test_url_por_defecto_si_falta(self):
        payload = {"tag_name": "v9.9.9"}
        buf = io.StringIO()
        msg = act.avisar_si_hay_actualizacion(
            version_actual="2.0.0",
            descargar=_descarga_ok(payload),
            salida=buf,
        )
        self.assertIsNotNone(msg)
        self.assertIn(act._URL_RELEASES, buf.getvalue())

    def test_silencio_ante_error_red(self):
        buf = io.StringIO()
        msg = act.avisar_si_hay_actualizacion(
            version_actual="2.0.0",
            descargar=_descarga_error,
            salida=buf,
        )
        self.assertIsNone(msg)
        self.assertEqual(buf.getvalue(), "")

    def test_silencio_ante_json_invalido(self):
        def _bad(url):
            return ["no", "es", "dict"]
        buf = io.StringIO()
        msg = act.avisar_si_hay_actualizacion(
            version_actual="2.0.0",
            descargar=_bad,
            salida=buf,
        )
        self.assertIsNone(msg)

    def test_desactivacion_por_env(self):
        payload = {"tag_name": "v9.9.9", "html_url": "x"}
        buf = io.StringIO()
        os.environ[act._ENV_DISABLE] = "1"
        msg = act.avisar_si_hay_actualizacion(
            version_actual="2.0.0",
            descargar=_descarga_ok(payload),
            salida=buf,
        )
        self.assertIsNone(msg)
        self.assertEqual(buf.getvalue(), "")

    def test_version_actual_por_defecto(self):
        payload = {"tag_name": "v99.0.0", "html_url": "x"}
        buf = io.StringIO()
        msg = act.avisar_si_hay_actualizacion(
            descargar=_descarga_ok(payload),
            salida=buf,
        )
        self.assertIsNotNone(msg)
        self.assertIn("99.0.0", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
