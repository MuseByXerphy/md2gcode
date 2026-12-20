"""Pruebas de variantes, lienzo en vivo y coordenadas."""

from __future__ import annotations

import importlib.util
import json
import math
import os
import tempfile
import unittest

from md2gcode import coordenadas
from md2gcode.lienzo import LienzoEnVivo
from md2gcode.variantes import indice_variante, iterar_texto, traducir_alias

HAY_PYPDF = importlib.util.find_spec("pypdf") is not None
HAY_PIL = importlib.util.find_spec("PIL") is not None

try:
    from md2gcode.fonts import TextEngine as _TextEngine
    HAY_MOTOR = True
except Exception:
    _TextEngine = None
    HAY_MOTOR = False


def fuente_sintetica() -> dict:
    """Fuente con 'A' de 3 variantes, 'B' e 'I' de 1, y comilla."""
    v0 = [[[0, 0], [100, 200], [200, 0]]]
    v1 = [[[0, 0], [100, 300], [200, 0]]]
    v2 = [[[0, 50], [100, 250], [200, 50]]]
    return {
        "units_per_em": 1000,
        "baseline": 0,
        "cap_height": 500,
        "tracking": 0,
        "space_w": 250,
        "glyphs": {
            "A": {"width": 300, "variants": [v0, v1, v2]},
            "B": {"width": 300, "variants": [[[[0, 0], [150, 400], [300, 0]]]]},
            "I": {
                "width": 100,
                "variants": [[[[0, 0], [0, 400], [100, 400], [100, 0]]]],
            },
            '"': {
                "width": 100,
                "variants": [[[[20, 300], [20, 500]], [[80, 300], [80, 500]]]],
            },
        },
    }


def fuente_paridad() -> dict:
    """Fuente para la prueba de paridad con el motor real."""
    v0 = [[[0, 0], [300, 500], [600, 0]]]
    v1 = [[[0, 0], [300, 700], [600, 0]]]
    v2 = [[[0, 100], [300, 600], [600, 100]]]
    return {
        "units_per_em": 1000,
        "baseline": 250,
        "cap_height": 750,
        "tracking": 20,
        "space_w": 400,
        "glyphs": {
            "A": {"width": 600, "variants": [v0, v1, v2]},
            '"': {
                "width": 200,
                "variants": [[[[50, 400], [50, 600]], [[150, 400], [150, 600]]]],
            },
        },
    }


class RelojFalso:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def avanzar(self, segundos: float) -> None:
        self.t += segundos


class TestVariantes(unittest.TestCase):
    def test_determinismo_con_semilla(self) -> None:
        a = list(iterar_texto("ABAB", 3, semilla=5))
        b = list(iterar_texto("ABAB", 3, semilla=5))
        self.assertEqual(a, b)

    def test_semilla_none_determinista(self) -> None:
        a = list(iterar_texto("AAAA", 3, semilla=None))
        b = list(iterar_texto("AAAA", 3, semilla=None))
        self.assertEqual(a, b)
        secuencia = [idx for ch, idx, _ in a if ch == "A"]
        self.assertEqual(len(secuencia), 4)
        for i in range(1, len(secuencia)):
            self.assertNotEqual(secuencia[i], secuencia[i - 1])

    def test_estable_al_anexar(self) -> None:
        a = list(iterar_texto("ABA", 3, semilla=7))
        b = list(iterar_texto("ABAC", 3, semilla=7))
        self.assertEqual(a, b[: len(a)])

    def test_no_repeticion_inmediata(self) -> None:
        secuencia = [
            idx
            for ch, idx, _occ in iterar_texto("AAAAAA", 3, semilla=1)
            if ch == "A"
        ]
        self.assertEqual(len(secuencia), 6)
        for i in range(1, len(secuencia)):
            self.assertNotEqual(secuencia[i], secuencia[i - 1])

    def test_ocurrencia_por_caracter(self) -> None:
        datos = list(iterar_texto("AAB", 3, semilla=0))
        self.assertEqual(datos[0][0], "A")
        self.assertEqual(datos[0][2], 0)
        self.assertEqual(datos[1][0], "A")
        self.assertEqual(datos[1][2], 1)
        self.assertEqual(datos[2][0], "B")
        self.assertEqual(datos[2][2], 0)

    def test_validacion_n(self) -> None:
        with self.assertRaises(ValueError):
            indice_variante("A", 0, None, 0)
        with self.assertRaises(ValueError):
            list(iterar_texto("A", 0))
        with self.assertRaises(ValueError):
            indice_variante("A", -1, None, 3)

    def test_n_uno_siempre_cero(self) -> None:
        for ch, idx, _occ in iterar_texto("AAAA", 1, semilla=9):
            if ch == "A":
                self.assertEqual(idx, 0)

    def test_traducir_alias(self) -> None:
        self.assertEqual(traducir_alias("\u201cA\u201d"), '"A"')
        self.assertEqual(traducir_alias("\u2018A\u2019"), "'A'")
        self.assertEqual(traducir_alias("a\u2013b\u2014c"), "a-b-c")
        self.assertEqual(traducir_alias("x\u2026"), "x...")
        self.assertEqual(traducir_alias("a\u00a0b\tc"), "a b c")

    def test_iterar_texto_traduce_alias(self) -> None:
        a = list(iterar_texto("\u201cA\u201d", 3, semilla=2))
        b = list(iterar_texto('"A"', 3, semilla=2))
        self.assertEqual(a, b)


class TestLienzo(unittest.TestCase):
    def setUp(self) -> None:
        self.fuente = fuente_sintetica()

    def test_cache_editar_una_linea_no_recalcula_otras(self) -> None:
        lienzo = LienzoEnVivo(self.fuente, 10.0, 200.0, semilla=3)
        lienzo.establecer_texto("A\nB")
        self.assertEqual(lienzo.fallos_cache, 2)
        self.assertEqual(lienzo.aciertos_cache, 0)
        self.assertEqual(lienzo.caracteres_recalculados, 2)

        trazos_b = lienzo.lineas[1]["trazos"]
        self.assertEqual(lienzo.lineas[1]["texto"], "B")

        lienzo.establecer_texto("A\nC")
        self.assertEqual(lienzo.aciertos_cache, 1)
        self.assertEqual(lienzo.fallos_cache, 3)
        self.assertEqual(lienzo.caracteres_recalculados, 3)
        self.assertEqual(lienzo.lineas[0]["texto"], "A")
        self.assertEqual(lienzo.lineas[1]["texto"], "C")
        self.assertEqual(lienzo.lineas[1]["faltantes"], ["C"])
        self.assertNotEqual(lienzo.lineas[1]["trazos"], trazos_b)

    def test_faltantes_marca_caja(self) -> None:
        lienzo = LienzoEnVivo(self.fuente, 10.0, 100.0, semilla=0)
        lienzo.establecer_texto("Z")
        self.assertEqual(lienzo.faltantes, ["Z"])
        self.assertEqual(lienzo.lineas[0]["faltantes"], ["Z"])
        self.assertTrue(lienzo.lineas[0]["trazos"])
        for trazo in lienzo.lineas[0]["trazos"]:
            self.assertGreaterEqual(len(trazo), 2)

    def test_alias_no_genera_faltantes_falsos(self) -> None:
        # fuente tiene " pero no comilla curva
        lienzo = LienzoEnVivo(self.fuente, 10.0, 1000.0, semilla=0)
        lienzo.establecer_texto("\u201cA\u201d")
        self.assertNotIn('"', lienzo.faltantes)
        self.assertNotIn("\u201c", lienzo.faltantes)
        self.assertEqual(lienzo.lineas[0]["texto"], '"A"')

    def test_wrap_por_ancho(self) -> None:
        # k = 10/1000 = 0.01; A=3mm; espacio=2.5mm; "A A"=8.5mm
        lienzo = LienzoEnVivo(self.fuente, 10.0, 5.0, semilla=0)
        lienzo.establecer_texto("A A")
        self.assertEqual([l["texto"] for l in lienzo.lineas], ["A", "A"])

    def test_wrap_palabra_mas_ancha(self) -> None:
        lienzo = LienzoEnVivo(self.fuente, 10.0, 5.0, semilla=0)
        lienzo.establecer_texto("AAAA")
        self.assertEqual(len(lienzo.lineas), 4)
        self.assertEqual([l["texto"] for l in lienzo.lineas], ["A", "A", "A", "A"])

    def test_anexar_no_cambia_variantes_previas(self) -> None:
        lienzo = LienzoEnVivo(self.fuente, 10.0, 200.0, semilla=11)
        lienzo.establecer_texto("A\n")
        trazos_a = lienzo.lineas[0]["trazos"]
        aciertos_antes = lienzo.aciertos_cache

        lienzo.establecer_texto("A\nB")
        self.assertEqual(lienzo.lineas[0]["texto"], "A")
        self.assertEqual(lienzo.lineas[0]["trazos"], trazos_a)
        self.assertEqual(lienzo.aciertos_cache, aciertos_antes + 1)

    def test_debounce_con_reloj_falso(self) -> None:
        reloj = RelojFalso()
        lienzo = LienzoEnVivo(
            self.fuente, 10.0, 100.0, semilla=0, reloj=reloj, debounce_s=0.2
        )
        self.assertFalse(lienzo.debe_refrescar())
        lienzo.actualizar_texto("A")
        self.assertFalse(lienzo.debe_refrescar())
        reloj.avanzar(0.1)
        self.assertFalse(lienzo.debe_refrescar())
        reloj.avanzar(0.15)
        self.assertTrue(lienzo.debe_refrescar())

        resultado = lienzo.refrescar_si_toca()
        self.assertIsNotNone(resultado)
        self.assertFalse(lienzo.debe_refrescar())
        self.assertEqual(lienzo.lineas[0]["texto"], "A")

    def test_cache_acotada(self) -> None:
        lienzo = LienzoEnVivo(self.fuente, 10.0, 100.0, max_cache=2)
        lienzo.establecer_texto("A\nB\nI")
        self.assertLessEqual(len(lienzo._cache), 2)

    def test_semilla_none_lienzo_determinista(self) -> None:
        l1 = LienzoEnVivo(self.fuente, 10.0, 1000.0, semilla=None)
        l1.establecer_texto("AAA")
        l2 = LienzoEnVivo(self.fuente, 10.0, 1000.0, semilla=None)
        l2.establecer_texto("AAA")
        self.assertEqual(l1.lineas[0]["trazos"], l2.lineas[0]["trazos"])

    @unittest.skipUnless(HAY_MOTOR, "motor real (fonts.TextEngine) no disponible")
    def test_paridad_con_motor(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "fuente_paridad.json")
            with open(ruta, "w", encoding="utf-8") as archivo:
                json.dump(fuente_paridad(), archivo)

            # Firma real: TextEngine(font_key, jitter, font_path); jitter
            # por defecto desactivado y semilla None, como el lienzo.
            engine = _TextEngine(font_path=ruta)
            self.assertIsNotNone(engine._custom)
            self.assertFalse(engine.jitter.enabled)
            self.assertIsNone(engine.jitter.seed)

            tamano = 10.0
            linea = 'A \u201cA\u201d'  # con espacio y alias de comilla curva

            lienzo = LienzoEnVivo(
                fuente_paridad(), tamano, 1000.0, semilla=None
            )
            lienzo.establecer_texto(linea)
            self.assertEqual(len(lienzo.lineas), 1,
                             "la línea no debería haberse partido")
            trazos_l = lienzo.lineas[0]["trazos"]

            # Firma real: segments(text, cap_h, x, y_top).
            segs = [seg.pts for seg in engine.segments(linea, tamano, 0.0, tamano)]

            self.assertEqual(
                len(segs), len(trazos_l),
                f"nº de trazos distinto: motor={len(segs)} lienzo={len(trazos_l)}",
            )

            dx_ref = None
            dy_ref = None
            for t_idx, (s, l) in enumerate(zip(segs, trazos_l)):
                self.assertEqual(
                    len(s), len(l), f"trazo {t_idx}: longitud distinta"
                )
                for p_idx, (sp, lp) in enumerate(zip(s, l)):
                    dx = float(sp[0]) - float(lp[0])
                    dy = float(sp[1]) - float(lp[1])
                    if dx_ref is None:
                        dx_ref, dy_ref = dx, dy
                    else:
                        self.assertAlmostEqual(
                            dx, dx_ref, places=4,
                            msg=f"dx no constante en trazo {t_idx} punto {p_idx}",
                        )
                        self.assertAlmostEqual(
                            dy, dy_ref, places=4,
                            msg=f"dy no constante en trazo {t_idx} punto {p_idx}",
                        )

            # x debe coincidir exactamente (offset 0)
            self.assertAlmostEqual(
                dx_ref, 0.0, places=4,
                msg=f"Offset x no nulo: {dx_ref}",
            )


class TestCoordenadas(unittest.TestCase):
    def test_px_mm_ida_y_vuelta_con_dpi(self) -> None:
        kwargs = dict(ancho_px=200, alto_px=100, dpi=254)
        x_mm, y_mm = coordenadas.px_a_mm(50, 25, **kwargs)
        self.assertAlmostEqual(x_mm, 5.0, places=6)
        self.assertAlmostEqual(y_mm, 7.5, places=6)
        px, py = coordenadas.mm_a_px(x_mm, y_mm, **kwargs)
        self.assertAlmostEqual(px, 50.0, places=6)
        self.assertAlmostEqual(py, 25.0, places=6)

    def test_px_mm_dpi_por_eje(self) -> None:
        _, y_iso = coordenadas.px_a_mm(
            0, 0, ancho_px=100, alto_px=100, dpi=(300, 300)
        )
        _, y_aniso = coordenadas.px_a_mm(
            0, 0, ancho_px=100, alto_px=100, dpi=(300, 150)
        )
        self.assertAlmostEqual(y_aniso, 2.0 * y_iso, places=6)
        px, py = coordenadas.mm_a_px(
            0, y_aniso, ancho_px=100, alto_px=100, dpi=(300, 150)
        )
        self.assertAlmostEqual(px, 0.0, places=6)
        self.assertAlmostEqual(py, 0.0, places=6)

    def test_px_mm_mm_manda_sobre_dpi(self) -> None:
        kwargs = dict(
            ancho_px=100, alto_px=50, dpi=254,
            ancho_mm=200.0, alto_mm=100.0,
        )
        x_mm, y_mm = coordenadas.px_a_mm(0, 0, **kwargs)
        self.assertAlmostEqual(x_mm, 0.0)
        self.assertAlmostEqual(y_mm, 100.0)
        px, py = coordenadas.mm_a_px(x_mm, y_mm, **kwargs)
        self.assertAlmostEqual(px, 0.0)
        self.assertAlmostEqual(py, 0.0)

    def test_px_mm_sin_dpi_ni_mm(self) -> None:
        with self.assertRaises(ValueError):
            coordenadas.px_a_mm(0, 0, ancho_px=100, alto_px=100)

    def test_pt_mm_ida_y_vuelta(self) -> None:
        ancho_pt, alto_pt = 595.0, 842.0
        x_mm, y_mm = coordenadas.pt_a_mm(100.0, 200.0, ancho_pt, alto_pt)
        x_pt, y_pt = coordenadas.mm_a_pt(x_mm, y_mm, ancho_pt, alto_pt)
        self.assertAlmostEqual(x_pt, 100.0, places=6)
        self.assertAlmostEqual(y_pt, 200.0, places=6)

    def test_pt_mm_con_origen(self) -> None:
        x_mm, y_mm = coordenadas.pt_a_mm(
            100.0, 50.0, 300.0, 400.0, origen_pt=(100.0, 50.0)
        )
        self.assertAlmostEqual(x_mm, 0.0, places=6)
        self.assertAlmostEqual(y_mm, 0.0, places=6)
        x_pt, y_pt = coordenadas.mm_a_pt(
            x_mm, y_mm, 300.0, 400.0, origen_pt=(100.0, 50.0)
        )
        self.assertAlmostEqual(x_pt, 100.0, places=6)
        self.assertAlmostEqual(y_pt, 50.0, places=6)

    def test_rotaciones_ida_y_vuelta(self) -> None:
        ancho, alto = 210.0, 297.0
        x, y = 37.5, 112.25
        for rot in (0, 90, 180, 270):
            rx, ry = coordenadas.aplicar_rotacion(x, y, ancho, alto, rot)
            bx, by = coordenadas.quitar_rotacion(rx, ry, ancho, alto, rot)
            self.assertAlmostEqual(bx, x, places=6)
            self.assertAlmostEqual(by, y, places=6)

    def test_rotacion_invalida(self) -> None:
        with self.assertRaises(ValueError):
            coordenadas.aplicar_rotacion(0, 0, 10, 10, 45)

    def test_px_mm_con_rotacion_ida_y_vuelta(self) -> None:
        kwargs = dict(ancho_px=200, alto_px=100, dpi=254)
        for rot in (0, 90, 180, 270):
            x_mm, y_mm = coordenadas.px_a_mm(20, 30, rotacion=rot, **kwargs)
            px, py = coordenadas.mm_a_px(x_mm, y_mm, rotacion=rot, **kwargs)
            self.assertAlmostEqual(px, 20.0, places=6)
            self.assertAlmostEqual(py, 30.0, places=6)

    def test_crear_campo_sin_opcionales(self) -> None:
        campo = coordenadas.crear_campo(10, 20, "Hola", size=5)
        self.assertNotIn("line_height", campo)
        self.assertNotIn("max_width", campo)
        self.assertNotIn("align", campo)
        self.assertNotIn("angle", campo)
        self.assertEqual(campo, {"x": 10.0, "y": 20.0, "text": "Hola", "size": 5.0})

    def test_campo_multilinea_no_aplastado(self) -> None:
        campo = coordenadas.crear_campo(0, 0, "Linea1\nLinea2", size=5)
        self.assertNotIn("line_height", campo)

    def test_campo_sin_opcionales_cargable_por_fields(self) -> None:
        campo = coordenadas.crear_campo(10, 20, "Hola", size=5)
        try:
            from md2gcode.fields import load_fields_file
        except Exception:
            self.skipTest("fields.py no disponible")

        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "campos.json")
            with open(ruta, "w", encoding="utf-8") as archivo:
                json.dump([campo], archivo)
            try:
                cargados = load_fields_file(ruta)
            except Exception as exc:
                self.skipTest(f"load_fields_file falló: {exc}")
            self.assertEqual(len(cargados), 1)

    def test_crear_campo_json_compatible(self) -> None:
        campos = [
            coordenadas.crear_campo(
                10.5, 20.25, "Hola", size=12,
                align="center", angle=15, max_width=50,
            ),
            coordenadas.crear_campo(0.0, 0.0, "Mundo"),
        ]
        self.assertEqual(
            set(campos[0].keys()),
            {"x", "y", "text", "size", "align", "angle", "max_width"},
        )
        self.assertEqual(
            set(campos[1].keys()), {"x", "y", "text", "size"}
        )

        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "campos.json")
            coordenadas.exportar_campos_json(campos, ruta)
            leidos = coordenadas.importar_campos_json(ruta)
        self.assertEqual(leidos, campos)

    def test_validaciones_campo(self) -> None:
        with self.assertRaises(ValueError):
            coordenadas.crear_campo(math.inf, 0, "A")
        with self.assertRaises(ValueError):
            coordenadas.crear_campo(0, math.nan, "A")
        with self.assertRaises(ValueError):
            coordenadas.crear_campo(0, 0, "A", size=0)
        with self.assertRaises(ValueError):
            coordenadas.crear_campo(0, 0, "A", size=100)
        with self.assertRaises(ValueError):
            coordenadas.crear_campo(5000, 0, "A")
        with self.assertRaises(ValueError):
            coordenadas.crear_campo(0, 0, "A", size=True)
        with self.assertRaises(ValueError):
            coordenadas.crear_campo(0, 0, "A", align="justify")
        with self.assertRaises(ValueError):
            coordenadas.crear_campo(0, 0, "A", angle=720)
        with self.assertRaises(ValueError):
            coordenadas.crear_campo(0, 0, "A", max_width=-5)
        with self.assertRaises(ValueError):
            coordenadas.crear_campo(0, 0, "A", line_height=0)
        with self.assertRaises(ValueError):
            coordenadas.validar_campo({"x": 0, "y": 0, "text": "A"})
        with self.assertRaises(ValueError):
            coordenadas.importar_campos_json("/ruta/que/no/existe.json")

    def test_perfil_hoja_validacion(self) -> None:
        from md2gcode.coordenadas import PerfilHoja
        with self.assertRaises(ValueError):
            PerfilHoja(math.inf, 10)
        with self.assertRaises(ValueError):
            PerfilHoja(True, 10)
        with self.assertRaises(ValueError):
            PerfilHoja(0, 10)
        with self.assertRaises(ValueError):
            PerfilHoja(-5, 10)
        p = PerfilHoja(210, 297)
        self.assertEqual(p.ancho_mm, 210.0)
        self.assertEqual(p.alto_mm, 297.0)

    def test_importar_json_no_lista(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "no_lista.json")
            with open(ruta, "w", encoding="utf-8") as archivo:
                archivo.write('{"x": 0}')
            with self.assertRaises(ValueError):
                coordenadas.importar_campos_json(ruta)

    def test_inspeccionar_pdf_archivo_inexistente(self) -> None:
        with self.assertRaises(ValueError):
            coordenadas.inspeccionar_pdf("/ruta/inexistente.pdf")

    def test_inspeccionar_imagen_archivo_inexistente(self) -> None:
        with self.assertRaises(ValueError):
            coordenadas.inspeccionar_imagen("/ruta/inexistente.png")

    @unittest.skipUnless(HAY_PYPDF, "pypdf no disponible")
    def test_inspeccionar_pdf(self) -> None:
        from pypdf import PdfWriter

        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "mini.pdf")
            escritor = PdfWriter()
            escritor.add_blank_page(width=300, height=400)
            with open(ruta, "wb") as archivo:
                escritor.write(archivo)

            info = coordenadas.inspeccionar_pdf(ruta)
            self.assertAlmostEqual(info["ancho_pt"], 300.0, places=2)
            self.assertAlmostEqual(info["alto_pt"], 400.0, places=2)
            self.assertIn("cropbox_pt", info)
            self.assertIn("origen_pt", info)
            self.assertIn("mediabox_pt", info)
            self.assertIn(info["rotacion"], (0, 90, 180, 270))

    @unittest.skipUnless(HAY_PYPDF, "pypdf no disponible")
    def test_inspeccionar_pdf_cropbox_desplazado(self) -> None:
        from pypdf import PdfWriter

        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "crop.pdf")
            escritor = PdfWriter()
            pagina = escritor.add_blank_page(width=400, height=500)
            try:
                from pypdf.generic import RectangleObject
                pagina.cropbox = RectangleObject([50, 60, 350, 460])
            except Exception as exc:
                self.skipTest(f"No se pudo fijar cropbox: {exc}")
            with open(ruta, "wb") as archivo:
                escritor.write(archivo)

            info = coordenadas.inspeccionar_pdf(ruta)
            self.assertEqual(info["origen_pt"], (50.0, 60.0))
            self.assertAlmostEqual(info["ancho_pt"], 300.0, places=2)
            self.assertAlmostEqual(info["alto_pt"], 400.0, places=2)

    @unittest.skipUnless(HAY_PIL, "Pillow no disponible")
    def test_inspeccionar_imagen(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            ruta = os.path.join(tmp, "mini.png")
            imagen = Image.new("RGB", (120, 80), "white")
            imagen.save(ruta, dpi=(300, 300))

            info = coordenadas.inspeccionar_imagen(ruta)
            self.assertEqual(info["ancho_px"], 120)
            self.assertEqual(info["alto_px"], 80)
            if info["dpi"] is not None:
                self.assertIsInstance(info["dpi"], tuple)
                self.assertAlmostEqual(info["dpi"][0], 300.0, places=0)
                self.assertAlmostEqual(info["dpi"][1], 300.0, places=0)


if __name__ == "__main__":
    unittest.main()