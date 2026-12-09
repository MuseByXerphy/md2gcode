"""LaTeX: raster con mathtext, esqueleto Zhang-Suen y segmentos. (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

import re
from typing import List, Optional, Tuple

try:
    import numpy as np
except ImportError:
    raise ImportError("ERROR: instala numpy →  pip install numpy")

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    _HAS_MPL = True
except ImportError:
    _HAS_MPL = False
    print("[!] matplotlib no encontrado — LaTeX deshabilitado (pip install matplotlib)")

from . import config
from .model import Point, Segment, Stroke


def _zs_thin(binary: np.ndarray) -> np.ndarray:
    """Adelgazamiento Zhang-Suen vectorizado (numpy puro)."""
    s = binary.astype(bool).copy()

    def _nb(a: np.ndarray):
        p2 = np.roll(a,  1, axis=0)
        p3 = np.roll(np.roll(a,  1, axis=0), -1, axis=1)
        p4 = np.roll(a, -1, axis=1)
        p5 = np.roll(np.roll(a, -1, axis=0), -1, axis=1)
        p6 = np.roll(a, -1, axis=0)
        p7 = np.roll(np.roll(a, -1, axis=0),  1, axis=1)
        p8 = np.roll(a,  1, axis=1)
        p9 = np.roll(np.roll(a,  1, axis=0),  1, axis=1)
        return p2, p3, p4, p5, p6, p7, p8, p9

    def _trans(p2, p3, p4, p5, p6, p7, p8, p9) -> np.ndarray:
        ring = [p2, p3, p4, p5, p6, p7, p8, p9, p2]
        t = np.zeros(s.shape, dtype=np.int16)
        for i in range(8):
            t += (~ring[i] & ring[i + 1]).astype(np.int16)
        return t

    changed = True
    while changed:
        changed = False
        p2, p3, p4, p5, p6, p7, p8, p9 = _nb(s)
        nb = (p2.astype(np.int16) + p3 + p4 + p5 + p6 + p7 + p8 + p9)
        t  = _trans(p2, p3, p4, p5, p6, p7, p8, p9)
        c1 = (s
              & (nb >= 2) & (nb <= 6)
              & (t == 1)
              & ~(p2 & p4 & p6)
              & ~(p4 & p6 & p8))
        if c1.any():
            s &= ~c1
            changed = True
        p2, p3, p4, p5, p6, p7, p8, p9 = _nb(s)
        nb = (p2.astype(np.int16) + p3 + p4 + p5 + p6 + p7 + p8 + p9)
        t  = _trans(p2, p3, p4, p5, p6, p7, p8, p9)
        c2 = (s
              & (nb >= 2) & (nb <= 6)
              & (t == 1)
              & ~(p2 & p4 & p8)
              & ~(p2 & p6 & p8))
        if c2.any():
            s &= ~c2
            changed = True
    return s


def _skeleton_to_segments(skeleton: np.ndarray, px2mm: float,
                          x0_mm: float, y0_mm: float, img_h: int) -> List["Segment"]:
    DIRS8    = [(-1,-1),(-1,0),(-1,1),(0,-1),(0,1),(1,-1),(1,0),(1,1)]
    MAX_PTS  = 300
    rows, cols = np.where(skeleton)
    if len(rows) == 0:
        return []
    px_set = set(zip(rows.tolist(), cols.tolist()))

    def nb8(r: int, c: int) -> List[tuple]:
        return [(r + dr, c + dc) for dr, dc in DIRS8 if (r + dr, c + dc) in px_set]

    degree = {p: len(nb8(*p)) for p in px_set}
    visited: set = set()
    segs: List[Segment] = []
    ordered_starts: List[tuple] = (
        sorted([p for p, d in degree.items() if d == 1])
        + sorted([p for p, d in degree.items() if d >= 3])
        + sorted([p for p, d in degree.items() if d == 2])
        + sorted([p for p, d in degree.items() if d == 0])
    )

    def _walk(start: tuple) -> List[tuple]:
        path = [start]
        visited.add(start)
        cur = start
        while True:
            candidates = [n for n in nb8(*cur) if n not in visited]
            if not candidates:
                break
            if len(path) >= 2:
                dr_prev = cur[0] - path[-2][0]
                dc_prev = cur[1] - path[-2][1]
                aligned = [n for n in candidates
                           if (n[0] - cur[0], n[1] - cur[1]) == (dr_prev, dc_prev)]
                nxt = aligned[0] if aligned else candidates[0]
            else:
                nxt = candidates[0]
            visited.add(nxt)
            path.append(nxt)
            cur = nxt
        return path

    def _px_to_mm(r: int, c: int) -> Point:
        mx = config._clamp(x0_mm + c * px2mm, 0.0, config.AREA_W)
        my = config._clamp(y0_mm + (img_h - 1 - r) * px2mm, 0.0, config.AREA_H)
        return mx, my

    for start in ordered_starts:
        if start in visited:
            continue
        path = _walk(start)
        if len(path) < 2:
            continue
        step = max(1, len(path) // MAX_PTS)
        ds   = path[::step]
        if ds[-1] != path[-1]:
            ds.append(path[-1])
        pts: Stroke = [_px_to_mm(r, c) for r, c in ds]
        segs.append(Segment(pts))
    return segs


def latex_to_segments(expr: str, cap_h: float, x0: float, y0: float,
                      eng=None) -> List["Segment"]:
    """Renderiza una expresión LaTeX/mathtext como trazos vectoriales.

    Ronda 2 (Tarea A): si se pasa `eng` (TextEngine), se intenta primero el
    compositor de cajas de `ecuaciones.py` (glifos manuscritos + composición
    + símbolos geométricos + fallback). Si no hay `eng` o el compositor no
    produce trazos, se cae al mathtext actual (Zhang-Suen).
    """
    clean = expr.strip()
    while clean.startswith("$"):
        clean = clean[1:]
    while clean.endswith("$"):
        clean = clean[:-1]
    clean = clean.strip()
    if not clean:
        return []

    # Sin matplotlib, LaTeX queda deshabilitado incluso si el llamador
    # proporciona un TextEngine para el compositor manuscrito. Esto conserva
    # el contrato histórico de la función y evita que el fallback manuscrito
    # oculte una instalación incompleta de la dependencia opcional.
    if not _HAS_MPL:
        return []

    # El compositor solo se activa cuando el llamador opta explícitamente
    # por él pasando `eng` (Layout no lo hace por defecto).
    if eng is not None:
        try:
            from . import ecuaciones as _ec
            caja = _ec.componer(clean, cap_h, eng)
            if caja.segmentos:
                return _ec.caja_a_segmentos(caja, x0, y0)
        except Exception:
            pass

    try:
        DPI     = 200
        pt_size = max(8.0, cap_h * 72.0 / 25.4)
        px2mm   = 25.4 / DPI
        fig = plt.figure(dpi=DPI, facecolor="white")
        ax  = fig.add_axes([0, 0, 1, 1], facecolor="white")
        ax.axis("off")
        txt = ax.text(0.0, 0.5, f"${clean}$", fontsize=pt_size,
                      va="center", color="black", transform=ax.transAxes)
        fig.canvas.draw()
        renderer  = fig.canvas.get_renderer()
        bbox_px   = txt.get_window_extent(renderer=renderer)
        pad       = max(4, int(pt_size * 0.25))
        fig_w_in  = max(0.4, (bbox_px.width  + 2 * pad) / DPI)
        fig_h_in  = max(0.25, (bbox_px.height + 2 * pad) / DPI)
        fig.set_size_inches(fig_w_in, fig_h_in)
        fig.canvas.draw()
        buf      = fig.canvas.buffer_rgba()
        W, H     = fig.canvas.get_width_height()
        img_rgba = np.frombuffer(buf, dtype=np.uint8).reshape(H, W, 4)
        plt.close(fig)
        gray   = img_rgba[:, :, :3].astype(np.float32).mean(axis=2)
        binary = (gray < 200).astype(np.uint8)
        if binary.sum() < 4:
            return []
        skeleton = _zs_thin(binary)
        return _skeleton_to_segments(skeleton, px2mm, x0, y0, H)
    except Exception as exc:
        print(f"[!] LaTeX single-stroke: '{clean}': {exc}")
        return []


def latex_width_mm(expr: str, cap_h: float, eng=None) -> float:
    """Ancho en mm de una expresión LaTeX. Con `eng`, usa el compositor."""
    clean = expr.strip().lstrip("$").rstrip("$").strip()
    if not clean:
        return 0.0
    if not _HAS_MPL:
        return 0.0
    if eng is not None:
        try:
            from . import ecuaciones as _ec
            c = _ec.componer(clean, cap_h, eng)
            if c.ancho > 0:
                return float(c.ancho)
        except Exception:
            pass
    try:
        DPI     = 200
        pt_size = max(8.0, cap_h * 72.0 / 25.4)
        fig = plt.figure(dpi=DPI, facecolor="white")
        ax  = fig.add_axes([0, 0, 1, 1], facecolor="white")
        ax.axis("off")
        txt = ax.text(0.0, 0.5, f"${clean}$", fontsize=pt_size,
                      va="center", color="black", transform=ax.transAxes)
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()
        bbox_px  = txt.get_window_extent(renderer=renderer)
        plt.close(fig)
        return float(bbox_px.width) * 25.4 / DPI
    except Exception:
        return cap_h * len(clean) * 0.55


_LATEX_RE = re.compile(r"(\$\$[\s\S]+?\$\$|\$[^$\n]+?\$)")


def split_latex(text: str) -> List[Tuple[str, bool]]:
    """Divide un texto en fragmentos (texto, es_latex)."""
    parts: List[Tuple[str, bool]] = []
    last = 0
    for m in _LATEX_RE.finditer(text):
        if m.start() > last:
            parts.append((text[last:m.start()], False))
        parts.append((m.group(), True))
        last = m.end()
    if last < len(text):
        parts.append((text[last:], False))
    return parts or [(text, False)]