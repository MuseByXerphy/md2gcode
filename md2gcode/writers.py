"""Escritores de salida: GCodeWriter y PDFWriter. (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

import io
from typing import List, Optional

try:
    from reportlab.lib.units import mm as _PDF_MM
    from reportlab.pdfgen.canvas import Canvas as _PDFCanvas
    _HAS_REPORTLAB = True
except ImportError:
    _HAS_REPORTLAB = False
    _PDF_MM = None
    _PDFCanvas = None
    print("[!] reportlab no encontrado — exportación a PDF deshabilitada (pip install reportlab)")

from . import config
from .fonts import DEFAULT_FONT
from .model import Segment, Stroke


class GCodeWriter:
    def __init__(self, page: int = 1, font_name: str = DEFAULT_FONT):
        self._buf:     List[str] = []
        self._pen_dn:  bool      = False
        self._x:       Optional[float] = None
        self._y:       Optional[float] = None
        self._page     = page
        self._font     = font_name

    def header(self):
        self._buf += [
            "; ======================================================",
            f"; md2gcode  —  Pagina {self._page}  |  Fuente: {self._font}",
            f"; Area {config.AREA_W}x{config.AREA_H} mm  F_viaje={config.TRAVEL_F:.0f}  F_trazo={config.DRAW_F:.0f}",
            "; ======================================================",
            "G21        ; mm",
            "G90        ; coordenadas absolutas",
            "G92 X0 Y0 Z0 ; fijar origen",
            # "G0 X5 Y5 Z1; estacionar",
            # "G0 Z0; ajustar",
            f"G0 Z{config.PEN_UP_Z:.1f} F500",
            "G4 P0.3",
            f"G0 X{config.CX0:.2f} Y{config.CY1:.2f} F{config.TRAVEL_F:.0f}",
            "",
        ]

    def footer(self):
        if self._pen_dn:
            self._z_up()
        self._buf += [
            "",
            f"G0 Z{config.PEN_UP_Z:.1f}",
            f"G0 X0.00 Y0.00 F{config.TRAVEL_F:.0f}",
            "M2",
        ]

    def emit(self, segs: List[Segment]):
        for seg in segs:
            sx, sy = seg.pts[0]
            if self._pen_dn:
                self._z_up()
            if self._x != sx or self._y != sy:
                self._travel(sx, sy)
            self._z_down()
            for x, y in seg.pts[1:]:
                self._draw(x, y)
        if self._pen_dn:
            self._z_up()

    def _z_up(self):
        self._buf.append(f"G0 Z{config.PEN_UP_Z:.1f}")
        self._pen_dn = False

    def _z_down(self):
        # Bajada lenta + pausa para que el servo asiente antes de dibujar
        self._buf.append(f"G1 Z{config.PEN_DOWN_Z:.1f} F{config.PEN_DOWN_F:.0f}")
        if config.PEN_SETTLE > 0:
            self._buf.append(f"G4 P{config.PEN_SETTLE:.2f}")
        self._pen_dn = True

    def _travel(self, x: float, y: float):
        self._buf.append(f"G0 X{x:.3f} Y{y:.3f} F{config.TRAVEL_F:.0f}")
        self._x, self._y = x, y

    def _draw(self, x: float, y: float):
        self._buf.append(f"G1 X{x:.3f} Y{y:.3f} F{config.DRAW_F:.0f}")
        self._x, self._y = x, y

    def get(self) -> str:
        return "\n".join(self._buf)


# ═════════════════════════════════════════════════════════════════════════════
# 8b – ESCRITOR DE PDF (vectorial)
# ═════════════════════════════════════════════════════════════════════════════

class PDFWriter:
    """
    Escritor de PDF vectorial. Expone la misma interfaz que GCodeWriter
    (header() / emit(segs) / footer() / get()) para poder sustituirla sin
    duplicar nada de la lógica de Layout: ambas reciben exactamente los
    mismos Segment[] ya producidos por process_segments().

    Diferencia clave de diseño respecto a GCodeWriter: cada página de
    G-code es un archivo independiente, pero un documento PDF de varias
    páginas debe ser UN SOLO archivo. Por eso PDFWriter puede recibir un
    Canvas de reportlab ya creado (parámetro `canvas`) y compartirlo entre
    instancias — una por página — en vez de crear uno nuevo cada vez:
        - Si se construye SIN `canvas`: crea uno propio (modo independiente,
          equivalente a "una página = un PDF"); get() lo serializa.
        - Si se construye CON `canvas`: usa el canvas compartido y get()
          no hace nada (quien posea el canvas debe serializarlo una sola
          vez, al final, con canvas.getpdfdata()).

    1 mm del área de trabajo == 1 mm en el PDF (conversión vía _PDF_MM),
    así que el documento resultante es una representación fiel a escala
    real de lo que el plotter dibujaría.
    """

    def __init__(self, page: int = 1, font_name: str = DEFAULT_FONT,
                 canvas: Optional["_PDFCanvas"] = None):
        if not _HAS_REPORTLAB:
            raise RuntimeError(
                "reportlab no está instalado — instala con: pip install reportlab"
            )
        self._page         = page
        self._font         = font_name
        self._owns_canvas  = canvas is None
        self._buf          = io.BytesIO() if canvas is None else None
        self._c             = canvas if canvas is not None else _PDFCanvas(
            self._buf, pagesize=(config.AREA_W * _PDF_MM, config.AREA_H * _PDF_MM),
        )
        self._n_strokes     = 0   # nº de trazos dibujados (para diagnóstico)
        self._n_clamped     = 0   # nº de puntos que se tuvieron que recortar

    def header(self):
        # Fija el tamaño de ESTA página (relevante si el documento mezcla
        # orientaciones entre páginas — AREA_W/AREA_H reflejan la actual).
        self._c.setPageSize((config.AREA_W * _PDF_MM, config.AREA_H * _PDF_MM))
        self._c.setTitle(f"md2gcode — página {self._page}")
        self._c.setAuthor("md2gcode")
        self._c.setLineWidth(0.3 * _PDF_MM)
        self._c.setStrokeColorRGB(0, 0, 0)

    def footer(self):
        self._c.showPage()

    def emit(self, segs: List[Segment]):
        for seg in segs:
            pts = self._bounded(seg.pts)
            if len(pts) < 2:
                continue
            path = self._c.beginPath()
            x0, y0 = pts[0]
            path.moveTo(x0 * _PDF_MM, y0 * _PDF_MM)
            for x, y in pts[1:]:
                path.lineTo(x * _PDF_MM, y * _PDF_MM)
            self._c.drawPath(path, stroke=1, fill=0)
            self._n_strokes += 1

    def _bounded(self, pts: Stroke) -> Stroke:
        """
        Recorta cada punto al área de trabajo actual (0..AREA_W, 0..AREA_H),
        igual que hace _clamp() en el resto del pipeline para G-code. Esto
        evita que un trazo fuera de rango (por un cálculo previo erróneo)
        termine dibujándose fuera de la hoja en el PDF.
        """
        out: Stroke = []
        for x, y in pts:
            cx = config._clamp(x, 0.0, config.AREA_W)
            cy = config._clamp(y, 0.0, config.AREA_H)
            if cx != x or cy != y:
                self._n_clamped += 1
            out.append((cx, cy))
        return out

    def get(self) -> bytes:
        if not self._owns_canvas:
            # Este writer comparte canvas con otras páginas; solo quien
            # creó el canvas debe finalizar/serializar el documento.
            return b""
        return self._c.getpdfdata()
