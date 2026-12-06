"""Optimizador de orden y fusión de trazos cercanos. (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

from typing import List

from . import config
from .model import Point, Segment


def _d2(a: Point, b: Point) -> float:
    return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2


def optimize(segs: List[Segment]) -> List[Segment]:
    """Nearest-neighbour: reordena segmentos para minimizar viaje con pluma arriba."""
    if not segs:
        return []
    remaining = list(segs)
    ordered:   List[Segment] = []
    pos: Point = (config.CX0, config.CY1)

    while remaining:
        best_i = 0
        best_d = float("inf")
        best_r = False
        for i, s in enumerate(remaining):
            ds = _d2(pos, s.start)
            de = _d2(pos, s.end)
            d, r = (ds, False) if ds <= de else (de, True)
            if d < best_d:
                best_d, best_i, best_r = d, i, r
        seg = remaining.pop(best_i)
        if best_r:
            seg = seg.reversed()
        ordered.append(seg)
        pos = seg.end

    return ordered


def merge_segments(segs: List[Segment], gap: float) -> List[Segment]:
    """
    Fusiona segmentos consecutivos cuyo hueco (end → next_start) es < gap mm.

    Cada fusión elimina un ciclo pen-up/travel/pen-down, lo que suprime los
    puntos de rebote. Con gap=1.5mm se eliminan la mayoría de levantamientos
    dentro de una misma letra.
    """
    if not segs or gap <= 0:
        return segs

    gap2 = gap * gap          # comparar distancias al cuadrado (más rápido)
    merged: List[Segment] = []
    cur = Segment(list(segs[0].pts))

    for nxt in segs[1:]:
        if _d2(cur.end, nxt.start) <= gap2:
            # Unir: se concatenan directamente los puntos del siguiente
            # trazo; el hueco (≤ gap mm) se dibuja como un segmento recto
            # entre cur.end y nxt.start, sin punto de conexión suave
            # (el comentario anterior decía "punto de conexión suave"
            # pero el código solo hacía extend; P6).
            cur.pts.extend(nxt.pts)
        else:
            merged.append(cur)
            cur = Segment(list(nxt.pts))

    merged.append(cur)
    return merged


def process_segments(segs: List[Segment], merge_gap: float) -> List[Segment]:
    """Pipeline completo: optimizar orden → fusionar trazos cercanos."""
    ordered = optimize(segs)
    fused   = merge_segments(ordered, merge_gap)
    return fused
