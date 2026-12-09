"""pruebas/test_calibrar_reglado.py — Pruebas del detector con imágenes
SINTÉTICAS generadas en el propio test.

Cubre: cuadrícula, doble raya, raya simple y papel verde de contabilidad;
las columnas verticales NUNCA deben contar para el paso; rechazo por
confianza insuficiente; imagen en blanco debe rechazar.

Solo stdlib + PIL + numpy. No usa letra real ni correos. No toca la suite
de equivalencia (pruebas/probar_equivalencia.py debe seguir en PASA).
"""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from md2gcode import calibrar_reglado as C


# ── helpers de generación de imágenes sintéticas ───────────────────────────

def _imagen_blanca(w=800, h=1000, color=(255, 255, 255)):
    return Image.new("RGB", (w, h), color)


def _dibujar_raya_simple(paso_px=40, primer_px=100, ancho=800, alto=1000,
                         color=(0, 0, 0), grosor=2):
    im = _imagen_blanca(ancho, alto)
    d = ImageDraw.Draw(im)
    y = primer_px
    while y < alto - 10:
        d.line([(30, y), (ancho - 30, y)], fill=color, width=grosor)
        y += paso_px
    return im


def _dibujar_doble_raya(paso_px=40, sep_px=8, primer_px=100,
                        ancho=800, alto=1000, color=(0, 0, 0)):
    im = _imagen_blanca(ancho, alto)
    d = ImageDraw.Draw(im)
    y = primer_px
    while y + sep_px < alto - 10:
        d.line([(30, y), (ancho - 30, y)], fill=color, width=2)
        d.line([(30, y + sep_px), (ancho - 30, y + sep_px)], fill=color, width=2)
        y += paso_px
    return im


def _dibujar_cuadricula(paso_px=40, primer_px=100, ancho=800, alto=1000,
                        color=(0, 0, 0)):
    im = _imagen_blanca(ancho, alto)
    d = ImageDraw.Draw(im)
    # Horizontales
    y = primer_px
    while y < alto - 10:
        d.line([(30, y), (ancho - 30, y)], fill=color, width=1)
        y += paso_px
    # Verticales
    x = 30
    while x < ancho - 30:
        d.line([(x, primer_px), (x, alto - 30)], fill=color, width=1)
        x += paso_px
    return im


def _dibujar_verde_contabilidad(paso_px=40, primer_px=100, ancho=800,
                                alto=1000):
    """Papel verde pálido con líneas verde más oscuro y columnas verticales
    de MAYOR contraste que los renglones (para probar que las verticales
    no contaminan el paso)."""
    papel = (210, 235, 210)
    verde_linea = (60, 140, 60)
    verde_columna = (20, 60, 20)  # columnas más contrastadas
    im = Image.new("RGB", (ancho, alto), papel)
    d = ImageDraw.Draw(im)
    y = primer_px
    while y < alto - 10:
        d.line([(30, y), (ancho - 30, y)], fill=verde_linea, width=2)
        y += paso_px
    # Columnas verticales de mayor contraste, en posiciones arbitrarias.
    for x in (200, 400, 600):
        d.line([(x, 60), (x, alto - 60)], fill=verde_columna, width=3)
    return im


def _paso_y0_mm(res, dpi, alto_px, alto_mm=260.0):
    """Convierte los resultados del detector a mm para comparar con la
    verdad sintética (paso y primer renglón desde el borde inferior)."""
    mm_por_px = 25.4 / dpi
    paso_mm = res.paso_mm
    y0_mm = res.primer_renglon_mm
    return paso_mm, y0_mm


# ── pruebas ─────────────────────────────────────────────────────────────────

class TestRayaSimple(unittest.TestCase):
    def test_paso_y_primer_renglon(self):
        dpi = 300.0
        paso_px, primer_px = 40, 100
        im = _dibujar_raya_simple(paso_px=paso_px, primer_px=primer_px)
        res = C.detectar_desde_imagen(im, dpi=dpi)
        mm_por_px = 25.4 / dpi
        self.assertEqual(res.tipo_hoja, "raya_simple")
        self.assertAlmostEqual(res.paso_mm, paso_px * mm_por_px, delta=0.5)
        # primer renglón en mm desde el borde inferior (y de imagen crece
        # hacia abajo). Con dpi explícito, la MISMA escala que el paso.
        esperado = 260.0 - primer_px * mm_por_px
        self.assertAlmostEqual(res.primer_renglon_mm, esperado, delta=0.5)
        self.assertGreaterEqual(res.confianza, C.UMBRAL_CONFIANZA_ACEPTABLE)


class TestDobleRaya(unittest.TestCase):
    def test_clasifica_doble_raya_y_paso_entre_parejas(self):
        dpi = 300.0
        paso_px, sep_px, primer_px = 40, 8, 100
        im = _dibujar_doble_raya(paso_px=paso_px, sep_px=sep_px,
                                 primer_px=primer_px)
        res = C.detectar_desde_imagen(im, dpi=dpi)
        mm_por_px = 25.4 / dpi
        self.assertEqual(res.tipo_hoja, "doble_raya")
        self.assertIsNotNone(res.separacion_par_mm)
        # El paso debe ser entre parejas (~40 px), no entre líneas (~8 px).
        self.assertAlmostEqual(res.paso_mm, paso_px * mm_por_px, delta=0.5)


class TestCuadricula(unittest.TestCase):
    def test_clasifica_cuadricula_y_paso_horizontal(self):
        dpi = 300.0
        paso_px, primer_px = 40, 100
        im = _dibujar_cuadricula(paso_px=paso_px, primer_px=primer_px)
        res = C.detectar_desde_imagen(im, dpi=dpi)
        mm_por_px = 25.4 / dpi
        self.assertEqual(res.tipo_hoja, "cuadriculada")
        self.assertAlmostEqual(res.paso_mm, paso_px * mm_por_px, delta=0.5)


class TestVerdeContabilidad(unittest.TestCase):
    def test_clasifica_papel_verde_y_columnas_no_contaminan_paso(self):
        dpi = 300.0
        paso_px, primer_px = 40, 100
        im = _dibujar_verde_contabilidad(paso_px=paso_px, primer_px=primer_px)
        res = C.detectar_desde_imagen(im, dpi=dpi)
        mm_por_px = 25.4 / dpi
        self.assertEqual(res.tipo_papel, "verde_contabilidad")
        # Las columnas verticales tienen MÁS contraste que los renglones;
        # el paso debe seguir siendo el de los renglones (~40 px), no el
        # de las columnas (que están a 200 px).
        self.assertAlmostEqual(res.paso_mm, paso_px * mm_por_px, delta=0.5)
        self.assertNotAlmostEqual(res.paso_mm, 200.0 * mm_por_px, delta=1.0)

    def test_paso_estable_al_mover_columnas(self):
        dpi = 300.0
        paso_px = 40
        im1 = _dibujar_verde_contabilidad(paso_px=paso_px)
        # Segunda imagen con columnas desplazadas: se reconstruye a mano.
        papel = (210, 235, 210)
        verde_linea = (60, 140, 60)
        verde_columna = (20, 60, 20)
        im2 = Image.new("RGB", (800, 1000), papel)
        d = ImageDraw.Draw(im2)
        y = 100
        while y < 990:
            d.line([(30, y), (770, y)], fill=verde_linea, width=2)
            y += paso_px
        for x in (150, 450, 700):
            d.line([(x, 60), (x, 940)], fill=verde_columna, width=3)
        r1 = C.detectar_desde_imagen(im1, dpi=dpi)
        r2 = C.detectar_desde_imagen(im2, dpi=dpi)
        self.assertAlmostEqual(r1.paso_mm, r2.paso_mm, delta=0.5)


class TestRechazos(unittest.TestCase):
    def test_imagen_en_blanco_rechaza(self):
        im = _imagen_blanca()
        with self.assertRaises(C.DeteccionRechazada):
            C.detectar_desde_imagen(im, dpi=300.0)

    def test_bajo_contraste_rechaza(self):
        # Líneas casi del color del papel: contraste insuficiente.
        im = _imagen_blanca(color=(250, 250, 250))
        d = ImageDraw.Draw(im)
        y = 100
        while y < 990:
            d.line([(30, y), (770, y)], fill=(245, 245, 245), width=1)
            y += 40
        with self.assertRaises(C.DeteccionRechazada):
            C.detectar_desde_imagen(im, dpi=300.0)

    def test_una_sola_linea_rechaza(self):
        im = _imagen_blanca()
        d = ImageDraw.Draw(im)
        d.line([(30, 500), (770, 500)], fill=(0, 0, 0), width=2)
        with self.assertRaises(C.DeteccionRechazada):
            C.detectar_desde_imagen(im, dpi=300.0)

    def test_forzar_doble_raya_sin_separacion_rechaza(self):
        im = _dibujar_raya_simple()
        with self.assertRaises(C.DeteccionRechazada):
            C.detectar_desde_imagen(im, dpi=300.0, forzar_hoja="doble_raya")


class TestEncabezadoFueraDeRejilla(unittest.TestCase):
    """Hoja con dos líneas de encabezado fuera de la rejilla del cuerpo (caso
    del escaneo real): el primer renglón es el primero del cuerpo, no una
    línea virtual extrapolada hacia arriba."""

    def _hoja(self, encabezado):
        im = Image.new("RGB", (1000, 1300), (255, 255, 255))
        d = ImageDraw.Draw(im)
        for y in encabezado:
            d.line([(40, y), (960, y)], fill=(0, 0, 0), width=3)
        for k in range(23):
            d.line([(40, 300 + 40 * k), (960, 300 + 40 * k)], fill=(0, 0, 0), width=3)
        return im

    def test_primer_renglon_es_el_del_cuerpo(self):
        res = C.detectar_desde_imagen(self._hoja([110, 207]))
        self.assertAlmostEqual(res.paso_mm, 40 * 260.0 / 1300, delta=0.1)
        # 1300 px = 260 mm -> 0.2 mm/px; primer renglón en y=300 px
        self.assertAlmostEqual(res.primer_renglon_mm, 260.0 - 300 * 0.2, delta=0.3)
        self.assertEqual(res.n_renglones, 23)

    def test_sin_encabezado_no_cambia(self):
        res = C.detectar_desde_imagen(self._hoja([]))
        self.assertAlmostEqual(res.primer_renglon_mm, 260.0 - 300 * 0.2, delta=0.3)

    def test_ajuste_ignora_lineas_fuera_de_rejilla(self):
        y0, T, _, rejilla = C._ajuste_renglones(
            [110, 207] + [300 + 40 * k for k in range(10)])
        self.assertAlmostEqual(y0, 300, delta=1.0)
        self.assertAlmostEqual(T, 40, delta=0.5)
        self.assertEqual(len(rejilla), 10)


class TestEscala(unittest.TestCase):
    def test_sin_dpi_la_imagen_es_la_hoja_completa(self):
        im = _dibujar_raya_simple(paso_px=40, primer_px=100)
        res = C.detectar_desde_imagen(im)
        self.assertAlmostEqual(res.paso_mm, 40 * 260.0 / 1000, delta=0.2)
        self.assertAlmostEqual(res.primer_renglon_mm, 260.0 - 26.0, delta=0.5)

    def test_linea_perdida_no_altera_el_paso(self):
        im = _dibujar_raya_simple()
        ImageDraw.Draw(im).rectangle([(0, 415), (799, 425)], fill=(255, 255, 255))
        res = C.detectar_desde_imagen(im, dpi=300.0)
        self.assertEqual(res.tipo_hoja, "raya_simple")
        self.assertAlmostEqual(res.paso_mm, 40 * 25.4 / 300, delta=0.1)


@unittest.skipUnless(importlib.util.find_spec("pypdfium2"), "sin pypdfium2")
class TestPDF(unittest.TestCase):
    def test_pdf_de_varias_paginas(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "hoja.pdf"
            _imagen_blanca().save(p, resolution=300.0, save_all=True,
                                  append_images=[_dibujar_raya_simple()])
            res = C.detectar(p)
        self.assertAlmostEqual(res.paso_mm, 40 * 25.4 / 300, delta=0.1)
        self.assertIn("página 2", res.origen_archivo)

    def test_pdf_corrupto(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "mal.pdf"
            p.write_bytes(b"no es un pdf")
            with self.assertRaises(C.PDFNoSoportado):
                C.detectar(p)


class TestAPICompatibleReglado(unittest.TestCase):
    def test_resultado_a_dict_es_compatible(self):
        im = _dibujar_raya_simple()
        res = C.detectar_desde_imagen(im, dpi=300.0)
        d = C.resultado_a_dict(res)
        # Claves obligatorias de reglado.json v1
        for k in ("version", "unidades", "tipo_hoja", "tipo_papel",
                  "paso_mm", "primer_renglon_mm", "alto_hoja_mm",
                  "ancho_hoja_mm"):
            self.assertIn(k, d)
        self.assertEqual(d["version"], 1)
        self.assertEqual(d["unidades"], "mm")
        # Y debe poder reconstruirse una ConfigReglado válida.
        cfg = C.resultado_a_config(res)
        self.assertAlmostEqual(cfg.paso_mm, res.paso_mm)


if __name__ == "__main__":
    unittest.main()
