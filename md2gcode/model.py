"""Tipos base: Point, Stroke, Segment y Block. (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

from dataclasses import dataclass
from typing import List, Optional, Tuple


Point  = Tuple[float, float]
Stroke = List[Point]


@dataclass
class Segment:
    pts: Stroke

    @property
    def start(self) -> Point:
        return self.pts[0]

    @property
    def end(self) -> Point:
        return self.pts[-1]

    def reversed(self) -> "Segment":
        return Segment(list(reversed(self.pts)))


@dataclass
class Block:
    kind:     str
    text:     str                       = ""
    rows:     Optional[List[List[str]]] = None
    aligns:   Optional[List[str]]       = None
    plot_cfg: Optional[dict]            = None   # para kind="plot"
    fields:   Optional[List[dict]]      = None   # para kind="coords"
