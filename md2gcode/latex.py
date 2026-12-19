"""md2gcode/latex.py — LaTeX con glifos del usuario, faltantes y recortes.

Fusión (2026-12-14):
  - Regla v2: las fórmulas se dibujan SOLO con glifos del usuario
    (`ecuaciones.py`). La letra de matplotlib NO se usa.
  - Si faltan glifos (incluidos los estructurales '─' y '√'), se genera
    plantilla y se pide al usuario que los escanee antes de generar el
    documento (ver `faltantes.py`).
  - Se conserva el recorte/clamp heredado del render raster: `y_min`,
    `y_max` y `config._clamp` acotan los puntos a la mesa.
  - `_HAS_MPL` se sigue definiendo (api.py y otros lo importan), pero ya
    NO controla el render con glifos: con `eng` se renderiza aunque no
    haya matplotlib. matplotlib solo se usa como fallback heredado cuando
    NO se pasa `eng` (llamadores antiguos).

Flujo recomendado en el pipeline (ver api.py):
  1) `comprobar_faltantes(fragmentos, eng, ruta_plantilla)` → si devuelve
     lista no vacía, ABORTAR (plantilla ya generada).
  2) Si está vacía, renderizar con `latex_to_segments` / `_fit`.
"""

from __future__ import annotations

import re
import sys
from typing import List, Optional, Tuple

try:
    import numpy as np
except ImportError:
    raise ImportError("ERROR: instala numpy →  pip install numpy")

try:
    import matplotlib  # noqa: F401
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt  # noqa: F401
    _HAS_MPL = True
except ImportError:
    _HAS_MPL = False
    # Nota: sin matplotlib NO se deshabilita el render con glifos.
    # Solo se pierde el fallback heredado cuando no hay `eng`.

from . import config
from .model import Segment


# ── detección de faltantes (delegada a faltantes.py) ─────────────────────────

def faltantes_en_latex(expr: str, eng) -> List[str]:
    from . import faltantes as _fal
    fuente = getattr(eng, "_custom", None) if eng is not None else None
    return _fal.faltantes_en_latex(expr, fuente)


def faltantes_en_texto(texto: str, eng) -> List[str]:
    from . import faltantes as _fal
    fuente = getattr(eng, "_custom", None) if eng is not None else None
    return _fal.faltantes_en_texto(texto, fuente)


def comprobar_faltantes(fragmentos, eng, ruta_plantilla: str,
                        salida=sys.stderr) -> List[str]:
    """Comprueba faltantes de [(texto, es_latex), ...] y, si hay, genera
    plantilla y mensaje al usuario. Devuelve la lista de faltantes."""
    from . import faltantes as _fal
    fuente = getattr(eng, "_custom", None) if eng is not None else None
    return _fal.comprobar_documento(fragmentos, fuente, ruta_plantilla,
                                    fuente_ref=fuente, salida=salida)


# ── utilidades ───────────────────────────────────────────────────────────────

def _limpiar(expr: str) -> str:
    clean = expr.strip()
    while clean.startswith("$"):
        clean = clean[1:]
    while clean.endswith("$"):
        clean = clean[:-1]
    return clean.strip()


def _clamp_pt(pt: Tuple[float, float], x0: float, y0: float,
              y_min: float, y_max: Optional[float],
              px2mm: float, img_h: int, r: int, c: int) -> Tuple[float, float]:
    """Convierte píxel (r, c) a mm con recorte a la mesa (clamp 210mm)."""
    mx = config._clamp(x0 + c * px2mm, 0.0, config.AREA_W)
    my = config._clamp(y0 + (img_h - 1 - r) * px2mm, y_min,
                       config.AREA_H if y_max is None else y_max)
    return mx, my


# ── render con glifos del usuario ────────────────────────────────────────────

def latex_to_segments(expr: str, cap_h: float, x0: float, y0: float,
                      eng=None, y_min: float = 0.0,
                      y_max: Optional[float] = None) -> List[Segment]:
    """Renderiza una expresión LaTeX como trazos vectoriales.

    Con `eng`: SOLO glifos del usuario. Si faltan glifos, devuelve [].
    Sin `eng`: [] (no hay fuente del usuario para la letra).

    Los parámetros `y_min`/`y_max` se conservan por compatibilidad con el
    render raster heredado; el clamp de puntos se aplica en
    `_skeleton_to_segments` (fallback) y en `_clamp_segmentos` (glifos).
    """
    clean = _limpiar(expr)
    if not clean or eng is None:
        return []
    from . import ecuaciones as _ec
    caja = _ec.componer(clean, cap_h, eng)
    if caja.faltantes:
        print(
            f"[!] LaTeX '{clean[:40]}': faltan glifos "
            f"{''.join(caja.faltantes)!r}; no se dibuja la fórmula.",
            file=sys.stderr,
        )
        return []
    segs = _ec.caja_a_segmentos(caja, x0, y0)
    return _clamp_segmentos(segs, y_min=y_min, y_max=y_max)


def _clamp_segmentos(segs: List[Segment], y_min: float = 0.0,
                     y_max: Optional[float] = None) -> List[Segment]:
    """Recorta los puntos a la mesa (0..AREA_W, y_min..y_max/AREA_H)."""
    y_top = config.AREA_H if y_max is None else y_max
    out: List[Segment] = []
    for s in segs:
        pts = [(config._clamp(x, 0.0, config.AREA_W),
                config._clamp(y, y_min, y_top)) for x, y in s.pts]
        out.append(Segment(pts))
    return out


def latex_bbox_mm(expr: str, cap_h: float, eng=None
                  ) -> Tuple[float, float, float]:
    clean = _limpiar(expr)
    if not clean or eng is None:
        return (0.0, 0.0, 0.0)
    from . import ecuaciones as _ec
    c = _ec.componer(clean, cap_h, eng)
    if c.faltantes:
        return (0.0, 0.0, 0.0)
    return (float(c.ancho), float(c.ascendentes), float(c.descendentes))


def _escala_para_casilla(w: float, alto: float,
                         caja_w: float, caja_h: float) -> float:
    margen = max(0.0, float(config.LATEX_FIT_MARGIN_MM))
    limites: List[float] = []
    if caja_w is not None and caja_w > 0 and w > 0:
        util_w = max(0.0, caja_w - margen)
        if util_w <= 0:
            return 0.0
        limites.append(util_w / w)
    if caja_h is not None and caja_h > 0 and alto > 0:
        util_h = max(0.0, caja_h - margen)
        if util_h <= 0:
            return 0.0
        limites.append(util_h / alto)
    if not limites:
        return 1.0
    return min(1.0, min(limites))


def _avisar_escala_pequena(escala: float, expr: str) -> None:
    if escala < config.LATEX_SCALE_MIN:
        print(
            f"[!] LaTeX '{expr[:40]}': escala {escala:.4f} < "
            f"{config.LATEX_SCALE_MIN:.3f}; la fórmula cabe en la casilla "
            f"pero queda por debajo del tamaño legible.",
            file=sys.stderr,
        )


def latex_medidas_fit(expr: str, cap_h: float, eng=None,
                      caja_w: float = 0.0, caja_h: float = 0.0,
                      avisar: bool = True
                      ) -> Tuple[float, float, float, float]:
    clean = _limpiar(expr)
    if not clean or eng is None:
        return (0.0, 0.0, 0.0, 1.0)
    from . import ecuaciones as _ec
    ce = _ec.componer_escalado(clean, cap_h, eng, caja_w, caja_h,
                               avisar=avisar)
    if ce.faltantes:
        return (0.0, 0.0, 0.0, 1.0)
    if ce.vacia and not ce.caja.segmentos:
        return (0.0, 0.0, 0.0, 1.0)
    return (float(ce.ancho), float(ce.ascendentes),
            float(ce.descendentes), float(ce.escala))


def latex_to_segments_fit(expr: str, cap_h: float, x0: float, y_base: float,
                          caja_w: float = 0.0, caja_h: float = 0.0,
                          eng=None, align: str = "center",
                          avisar: bool = True,
                          y_centro: Optional[float] = None,
                          y_min: float = 0.0,
                          y_max: Optional[float] = None,
                          ) -> Tuple[List[Segment], float, float]:
    clean = _limpiar(expr)
    if not clean or eng is None:
        return ([], 0.0, 0.0)
    from . import ecuaciones as _ec
    ce = _ec.componer_escalado(clean, cap_h, eng, caja_w, caja_h,
                               avisar=avisar)
    if ce.faltantes:
        return ([], 0.0, 0.0)
    if ce.vacia and not ce.caja.segmentos:
        return ([], 0.0, 0.0)
    c = ce.caja
    if align == "center" and caja_w > 0:
        dx = x0 + (caja_w - ce.ancho) / 2.0
    else:
        dx = x0
    if y_centro is not None:
        segs = _ec.caja_a_segmentos_centrada_vertical(c, dx, y_centro, caja_h)
    else:
        segs = _ec.caja_a_segmentos(c, dx, y_base)
    segs = _clamp_segmentos(segs, y_min=y_min, y_max=y_max)
    return (segs, ce.ancho, ce.alto_total)


def latex_width_mm(expr: str, cap_h: float, eng=None,
                   caja_h: float = 0.0) -> float:
    clean = _limpiar(expr)
    if not clean or eng is None:
        return 0.0
    if caja_h is not None and caja_h > 0:
        w, _, _, _ = latex_medidas_fit(clean, cap_h, eng=eng,
                                       caja_w=0.0, caja_h=caja_h,
                                       avisar=False)
        return float(w)
    from . import ecuaciones as _ec
    c = _ec.componer(clean, cap_h, eng)
    if c.faltantes:
        return 0.0
    return float(c.ancho)


# ── fallback raster heredado (solo sin `eng`) ────────────────────────────────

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
                          x0_mm: float, y0_mm: float, img_h: int,
                          y_min: float = 0.0,
                          y_max: Optional[float] = None) -> List[Segment]:
    DIRS8    = [(-1, -1), (-1, 0), (-1, 1), (0, -1), (0, 1), (1, -1), (1, 0), (1, 1)]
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

    def _px_to_mm(r: int, c: int) -> Tuple[float, float]:
        return _clamp_pt((0.0, 0.0), x0_mm, y0_mm, y_min, y_max,
                         px2mm, img_h, r, c)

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
        pts = [_px_to_mm(r, c) for r, c in ds]
        segs.append(Segment(pts))
    return segs


def _fallback_mathtext(clean: str, cap_h: float, x0: float, y0: float,
                       y_min: float = 0.0,
                       y_max: Optional[float] = None) -> List[Segment]:
    """Fallback heredado SOLO cuando no se pasa `eng` (llamadores antiguos).

    Usa matplotlib mathtext + Zhang-Suen. No se usa para la letra cuando hay
    fuente del usuario.
    """
    if not _HAS_MPL:
        return []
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
        return _skeleton_to_segments(skeleton, px2mm, x0, y0, H,
                                     y_min=y_min, y_max=y_max)
    except Exception as exc:
        print(f"[!] LaTeX single-stroke: '{clean}': {exc}")
        return []


# ── split ────────────────────────────────────────────────────────────────────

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


# ── compatibilidad: render sin `eng` ─────────────────────────────────────────

def latex_to_segments_legacy(expr: str, cap_h: float, x0: float, y0: float,
                             y_min: float = 0.0,
                             y_max: Optional[float] = None) -> List[Segment]:
    """Render heredado (mathtext + Zhang-Suen) para llamadores sin `eng`.

    No usar en el pipeline nuevo: las fórmulas deben dibujarse con glifos
    del usuario (`latex_to_segments(..., eng=...)`).
    """
    clean = _limpiar(expr)
    if not clean:
        return []
    return _fallback_mathtext(clean, cap_h, x0, y0, y_min=y_min, y_max=y_max)

def latex_width_mm_legacy(expr: str, cap_h: float) -> float:
    """Ancho en mm del render mathtext (fuentes Hershey)."""
    clean = expr.strip().lstrip("$").rstrip("$").strip()
    if not clean:
        return 0.0
    if not _HAS_MPL:
        return 0.0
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
