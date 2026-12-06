"""LaTeX: raster con mathtext, esqueleto Zhang-Suen y segmentos. (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

import re
from typing import List, Tuple

try:
    import numpy as np
except ImportError:
    # Una librería no debe terminar el proceso al importar (hallazgo
    # Claude §6, Bajo): quien importa decide qué hacer con el error.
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
    """
    Adelgazamiento Zhang-Suen vectorizado (numpy puro).

    Entrada : array 2D uint8/bool donde 1 (True) = píxel de tinta.
    Salida  : esqueleto booleano de 1 px de grosor.

    Convenciones de vecinos (horario desde el norte):
        P2=N, P3=NE, P4=E, P5=SE, P6=S, P7=SW, P8=W, P9=NW
    """
    s = binary.astype(bool).copy()

    def _nb(a: np.ndarray):
        # np.roll(a, +1, axis=0) desplaza hacia abajo → cada pos. recibe el valor
        # de la fila superior → equivale a "vecino Norte".
        p2 = np.roll(a,  1, axis=0)                          # N
        p3 = np.roll(np.roll(a,  1, axis=0), -1, axis=1)    # NE
        p4 = np.roll(a, -1, axis=1)                          # E
        p5 = np.roll(np.roll(a, -1, axis=0), -1, axis=1)    # SE
        p6 = np.roll(a, -1, axis=0)                          # S
        p7 = np.roll(np.roll(a, -1, axis=0),  1, axis=1)    # SW
        p8 = np.roll(a,  1, axis=1)                          # W
        p9 = np.roll(np.roll(a,  1, axis=0),  1, axis=1)    # NW
        return p2, p3, p4, p5, p6, p7, p8, p9

    def _trans(p2, p3, p4, p5, p6, p7, p8, p9) -> np.ndarray:
        """Cuenta transiciones 0→1 en el anillo P2…P9→P2."""
        ring = [p2, p3, p4, p5, p6, p7, p8, p9, p2]
        t = np.zeros(s.shape, dtype=np.int16)
        for i in range(8):
            t += (~ring[i] & ring[i + 1]).astype(np.int16)
        return t

    changed = True
    while changed:
        changed = False

        # ── Paso 1 ────────────────────────────────────────────────────────────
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

        # ── Paso 2 ────────────────────────────────────────────────────────────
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


def _skeleton_to_segments(
    skeleton: np.ndarray,
    px2mm:   float,
    x0_mm:   float,
    y0_mm:   float,
    img_h:   int,
) -> List["Segment"]:
    """
    Convierte un esqueleto booleano en una lista de Segment (polilíneas).

    Estrategia greedy con preferencia de dirección para trazos suaves:
      1. Clasifica cada píxel por grado (nº de vecinos 8-conexos).
      2. Comienza desde extremos (grado=1) → ramas (grado≥3) → interior.
      3. Recorre marcando visitados; en bifurcaciones elige la dirección
         más alineada con el tramo previo.
      4. Convierte coordenadas píxel → mm:
             x_mm = x0_mm + col * px2mm
             y_mm = y0_mm + (img_h - 1 - row) * px2mm   (Y hacia arriba)
      5. Reduce el nº de puntos por trazo (max MAX_PTS) para no inflar el G-code.
    """
    DIRS8    = [(-1,-1),(-1,0),(-1,1),(0,-1),(0,1),(1,-1),(1,0),(1,1)]
    MAX_PTS  = 300

    rows, cols = np.where(skeleton)
    if len(rows) == 0:
        return []

    px_set = set(zip(rows.tolist(), cols.tolist()))

    def nb8(r: int, c: int) -> List[tuple]:
        return [(r + dr, c + dc) for dr, dc in DIRS8 if (r + dr, c + dc) in px_set]

    # Grado de cada píxel
    degree = {p: len(nb8(*p)) for p in px_set}

    visited: set = set()
    segs: List[Segment] = []

    # Orden de inicio: extremos → ramas → curvas → aislados
    ordered_starts: List[tuple] = (
        sorted([p for p, d in degree.items() if d == 1])
        + sorted([p for p, d in degree.items() if d >= 3])
        + sorted([p for p, d in degree.items() if d == 2])
        + sorted([p for p, d in degree.items() if d == 0])
    )

    def _walk(start: tuple) -> List[tuple]:
        """Recorre greedy desde start marcando visitados."""
        path = [start]
        visited.add(start)
        cur = start
        while True:
            candidates = [n for n in nb8(*cur) if n not in visited]
            if not candidates:
                break
            # Preferir continuación en la misma dirección (trazos más rectos)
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
        # Reducir densidad de puntos manteniendo inicio y fin
        step = max(1, len(path) // MAX_PTS)
        ds   = path[::step]
        if ds[-1] != path[-1]:
            ds.append(path[-1])
        pts: Stroke = [_px_to_mm(r, c) for r, c in ds]
        segs.append(Segment(pts))

    return segs

def latex_to_segments(expr: str, cap_h: float, x0: float, y0: float) -> List["Segment"]:
    """
    Renderiza una expresión LaTeX/mathtext como TRAZO ÚNICO apto para plotter.

    En lugar de trazar el contorno (outline) de cada glifo — que dibuja el
    borde exterior de las letras — este método:

      1. Renderiza la expresión en una imagen binaria via matplotlib (DPI=200).
      2. Adelgaza la imagen con Zhang-Suen hasta obtener líneas de 1 px.
      3. Traza el esqueleto en polilíneas y convierte píxel → mm.

    Resultado: cada carácter se dibuja con una sola línea central, igual que
    las fuentes Hershey usadas para el texto normal.

    cap_h : altura de caja deseada en mm
    x0,y0 : esquina inferior-izquierda del bloque en mm (coordenadas absolutas)
    """
    if not _HAS_MPL:
        return []

    clean = expr.strip()
    while clean.startswith("$"):
        clean = clean[1:]
    while clean.endswith("$"):
        clean = clean[:-1]
    clean = clean.strip()
    if not clean:
        return []

    try:
        DPI     = 200
        pt_size = max(8.0, cap_h * 72.0 / 25.4)
        px2mm   = 25.4 / DPI

        # ── 1. Renderizar la expresión a imagen numpy ─────────────────────────
        fig = plt.figure(dpi=DPI, facecolor="white")
        ax  = fig.add_axes([0, 0, 1, 1], facecolor="white")
        ax.axis("off")
        txt = ax.text(
            0.0, 0.5, f"${clean}$",
            fontsize=pt_size, va="center", color="black",
            transform=ax.transAxes,
        )

        # Ajustar el tamaño del figure al bounding box real del texto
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

        # ── 2. Binarizar: píxeles oscuros = tinta ─────────────────────────────
        gray   = img_rgba[:, :, :3].astype(np.float32).mean(axis=2)
        binary = (gray < 200).astype(np.uint8)

        if binary.sum() < 4:
            return []

        # ── 3. Esqueleto Zhang-Suen ───────────────────────────────────────────
        skeleton = _zs_thin(binary)

        # ── 4. Trazar esqueleto → segmentos en mm ─────────────────────────────
        return _skeleton_to_segments(skeleton, px2mm, x0, y0, H)

    except Exception as exc:
        print(f"[!] LaTeX single-stroke: '{clean}': {exc}")
        return []


def latex_width_mm(expr: str, cap_h: float) -> float:
    """Estima el ancho en mm de una expresión LaTeX renderizada."""
    if not _HAS_MPL:
        return 0.0
    clean = expr.strip().lstrip("$").rstrip("$").strip()
    if not clean:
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
        return cap_h * len(clean) * 0.55  # fallback


# ─── Splitter: separa texto normal de fragmentos $LaTeX$ ─────────────────────

_LATEX_RE = re.compile(r"(\$\$[\s\S]+?\$\$|\$[^$\n]+?\$)")


def split_latex(text: str) -> List[Tuple[str, bool]]:
    """
    Divide un texto en fragmentos (texto, es_latex).
    Ejemplo: "Sea $x^2$ la solución" →
        [("Sea ", False), ("$x^2$", True), (" la solución", False)]
    """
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
