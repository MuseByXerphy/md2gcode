"""Trazo realista tipo pluma para el PDF.

Antes vivía en run_realista.py, que parcheaba PDFWriter.header y
PDFWriter.emit en tiempo de ejecución. Ahora es una subclase normal,
RealisticPDFWriter(PDFWriter), que Layout usa cuando se le pide
(vía api.convert/render_pages con pdf_writer_cls). Sin ella, el trazo
es el del motor original: 0.3 mm fijo, negro, extremos rectos.
"""

from __future__ import annotations

import math
import random
from typing import List

from . import config
from .fonts import DEFAULT_FONT
from .model import Segment
from .writers import PDFWriter, _PDF_MM


def _suavizar(pts, paso=0.35):
    """Spline Catmull-Rom centrípeta: convierte los polígonos angulosos de la
    letra vectorizada en curvas suaves de pluma (pasa por los puntos originales)."""
    n = len(pts)
    if n < 3:
        return pts
    P = [pts[0]] + list(pts) + [pts[-1]]
    hyp = math.hypot
    out = [pts[0]]
    for i in range(1, n):
        p0, p1, p2, p3 = P[i - 1], P[i], P[i + 1], P[i + 2]
        seg = hyp(p2[0] - p1[0], p2[1] - p1[1])
        if seg < 1e-9:
            continue
        t0 = 0.0
        t1 = t0 + max(hyp(p1[0] - p0[0], p1[1] - p0[1]), 1e-9) ** 0.5
        t2 = t1 + seg ** 0.5
        t3 = t2 + max(hyp(p3[0] - p2[0], p3[1] - p2[1]), 1e-9) ** 0.5
        k = max(1, int(seg / paso))
        for s in range(1, k + 1):
            t = t1 + (t2 - t1) * s / k
            a1 = tuple(((t1 - t) * a + (t - t0) * b) / (t1 - t0) for a, b in zip(p0, p1))
            a2 = tuple(((t2 - t) * a + (t - t1) * b) / (t2 - t1) for a, b in zip(p1, p2))
            a3 = tuple(((t3 - t) * a + (t - t2) * b) / (t3 - t2) for a, b in zip(p2, p3))
            b1 = tuple(((t2 - t) * a + (t - t0) * b) / (t2 - t0) for a, b in zip(a1, a2))
            b2 = tuple(((t3 - t) * a + (t - t1) * b) / (t3 - t1) for a, b in zip(a2, a3))
            out.append(tuple(((t2 - t) * a + (t - t1) * b) / (t2 - t1) for a, b in zip(b1, b2)))
    return out


# Alias con nombre público; la lógica es la misma.
suavizar = _suavizar


class RealisticPDFWriter(PDFWriter):
    """PDFWriter con trazo tipo pluma: curvas suavizadas, grosor variable
    (presión), extremos y uniones redondeados, tono de gris medido y
    gotitas opcionales al bajar la pluma.

    Los defaults son los de run_realista.py: ancho 0.28 mm, tono 0.0
    (negro), sin gotas, semilla 11 (mismo resultado siempre).
    """

    def __init__(self, page: int = 1, font_name: str = DEFAULT_FONT, canvas=None,
                 stroke_width: float = 0.28, tone: float = 0.0,
                 seed: int = 11, droplets: float = 0.0,
                 smooth_step: float = 0.35):
        super().__init__(page=page, font_name=font_name, canvas=canvas)
        self._stroke_width = stroke_width
        self._tone = tone
        self._seed = seed
        self._droplets = droplets
        self._smooth_step = smooth_step

    def header(self):
        c = self._c
        c.setPageSize((config.AREA_W * _PDF_MM, config.AREA_H * _PDF_MM))
        c.setTitle(f"md2gcode — página {self._page}")
        c.setAuthor("md2gcode")
        c.setLineCap(1)    # extremos redondos (como bolígrafo)
        c.setLineJoin(1)   # uniones redondas (sin picos en las esquinas)

    def emit(self, segs: List[Segment]):
        c = self._c
        rng = random.Random(self._seed * 1000 + self._page)
        for seg in segs:
            # P5: clampa DESPUÉS de suavizar. Antes se hacía _bounded
            # antes de _suavizar y la spline Catmull-Rom podía sobrepasar
            # los extremos y sacar puntos del área en el PDF.
            pts = self._bounded(_suavizar(seg.pts, self._smooth_step))
            n = len(pts)
            if n < 2:
                continue
            gray = self._tone                     # tono medido en el escaneo
            c.setStrokeGray(gray)
            c.setFillGray(gray)
            w0 = self._stroke_width * rng.uniform(0.88, 1.14)
            ph1, ph2 = rng.uniform(0, 6.283), rng.uniform(0, 6.283)
            widths = []
            for i in range(n):
                t = i / (n - 1)
                v = 1.0 + 0.12 * math.sin(6.283 * 1.3 * t + ph1) \
                        + 0.06 * math.sin(6.283 * 3.1 * t + ph2)
                v *= (0.80 + 0.20 * min(1.0, t / 0.12)) \
                   * (0.72 + 0.28 * min(1.0, (1.0 - t) / 0.15))   # entrada/salida más finas
                widths.append(w0 * v)
            i = 0
            while i < n - 1:                        # tramos de ~7 segmentos, ancho propio
                j = min(i + 7, n - 1)
                c.setLineWidth(sum(widths[i:j + 1]) / (j - i + 1) * _PDF_MM)
                path = c.beginPath()
                path.moveTo(pts[i][0] * _PDF_MM, pts[i][1] * _PDF_MM)
                for k in range(i + 1, j + 1):
                    path.lineTo(pts[k][0] * _PDF_MM, pts[k][1] * _PDF_MM)
                c.drawPath(path, stroke=1, fill=0)
                i = j
            if self._droplets > 0 and rng.random() < self._droplets:   # gotita de tinta al bajar la pluma
                c.circle(pts[0][0] * _PDF_MM, pts[0][1] * _PDF_MM, w0 * 0.62 * _PDF_MM, stroke=0, fill=1)
            self._n_strokes += 1
