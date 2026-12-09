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
    def __init__(self, page: int = 1, font_name: str = DEFAULT_FONT,
                 alto_pagina_mm: Optional[float] = None):
        # TAREA 1: alto_pagina_mm es el alto EFECTIVO de esta página (puede
        # ser mayor que config.AREA_H si el reglado hizo crecer la página).
        # Por defecto None -> config.AREA_H, comportamiento original intacto.
        self._buf:     List[str] = []
        self._pen_dn:  bool      = False
        self._x:       Optional[float] = None
        self._y:       Optional[float] = None
        self._page     = page
        self._font     = font_name
        self._alto     = (float(alto_pagina_mm)
                          if alto_pagina_mm is not None else float(config.AREA_H))

    def header(self):
        # DEFECTO 2 (v2.2): se conserva el formato original del área
        # (sin .3f). Con alto 210 sale '210.0'; con alto crecido sale el
        # str() del float (p. ej. '224.08066666666667').
        self._buf += [
            "; ======================================================",
            f"; md2gcode  —  Pagina {self._page}  |  Fuente: {self._font}",
            f"; Area {config.AREA_W}x{self._alto} mm  F_viaje={config.TRAVEL_F:.0f}  F_trazo={config.DRAW_F:.0f}",
            "; ======================================================",
            "G21        ; mm",
            "G90        ; coordenadas absolutas",
            "G92 X0 Y0 Z0 ; fijar origen",
            f"G0 Z{config.PEN_UP_Z:.1f} F500",
            "G4 P0.3",
            # TAREA 1: si la página creció, la posición inicial va al techo
            # crecido (self._alto), no a CY1 (=AREA_H). Sin crecimiento,
            # self._alto == AREA_H y esto es idéntico a antes.
            f"G0 X{config.CX0:.2f} Y{self._alto:.2f} F{config.TRAVEL_F:.0f}",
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
        # DEFECTO 5 (v2.2): restaurado PEN_DOWN_F (5000), no DRAW_F (2700).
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


class PDFWriter:
    def __init__(self, page: int = 1, font_name: str = DEFAULT_FONT,
                 canvas: Optional["_PDFCanvas"] = None,
                 alto_pagina_mm: Optional[float] = None):
        if not _HAS_REPORTLAB:
            raise RuntimeError(
                "reportlab no está instalado — instala con: pip install reportlab"
            )
        self._page         = page
        self._font         = font_name
        # TAREA 1: alto EFECTIVO de esta página. Por defecto AREA_H (210).
        # Si el reglado hizo crecer la página, layout.py pasa
        # alto_pagina_mm=224.08 (o lo que toque) y:
        #   - header() fija el pagesize a ese alto (no lo baja a 210),
        #   - _bounded() recorta contra ese alto (no contra AREA_H).
        self._alto         = (float(alto_pagina_mm)
                              if alto_pagina_mm is not None else float(config.AREA_H))
        self._owns_canvas  = canvas is None
        self._buf          = io.BytesIO() if canvas is None else None
        self._c             = canvas if canvas is not None else _PDFCanvas(
            self._buf, pagesize=(config.AREA_W * _PDF_MM, self._alto * _PDF_MM),
        )
        self._n_strokes     = 0
        self._n_clamped     = 0

    def header(self):
        # TAREA 1: NO se reimpone AREA_H. El pagesize se fija al alto
        # efectivo de la página (crecido o no). Con alto_pagina_mm=None
        # (por defecto), self._alto == AREA_H y esto es idéntico a antes.
        self._c.setPageSize((config.AREA_W * _PDF_MM, self._alto * _PDF_MM))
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
        # TAREA 1: el recorte vertical es contra el alto EFECTIVO de la
        # página (self._alto), no contra AREA_H. Sin crecimiento,
        # self._alto == AREA_H y el comportamiento es idéntico al original.
        out: Stroke = []
        for x, y in pts:
            cx = config._clamp(x, 0.0, config.AREA_W)
            cy = config._clamp(y, 0.0, self._alto)
            if cx != x or cy != y:
                self._n_clamped += 1
            out.append((cx, cy))
        return out

    def get(self) -> bytes:
        # DEFECTO 3 (v2.2): era '_owns_canvas' (NameError); es self._owns_canvas.
        if not self._owns_canvas:
            return b""
        return self._c.getpdfdata()