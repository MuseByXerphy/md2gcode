"""md2gcode.ink_segmentation — máscara de tinta, componentes, renglones y palabras.

Núcleo solo stdlib. Acepta píxeles RGB (filas de tuplas (r,g,b)) o máscara
binaria (filas de bool/int). Adaptador opcional con PIL (fuera del núcleo):

    from PIL import Image
    img = Image.open(path).convert("RGB")
    rows = [[img.getpixel((x, y)) for x in range(img.width)]
            for y in range(img.height)]

Supuestos: rejilla cian (G y B altos, R bajo) se descarta; tinta = oscuro
y no cian dominante. Umbrales configurables.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Any
from collections import Counter

__all__ = [
    "Component", "WordBox", "LineBox", "SegmentedPage",
    "detect_ink_mask", "to_ink_mask", "connected_components",
    "segment_lines", "segment_words", "estimate_baseline",
    "estimate_x_height", "segment",
]


# --------------------------------------------------------------------------
# Dataclasses
# --------------------------------------------------------------------------
@dataclass
class Component:
    label: int
    bbox: Tuple[int, int, int, int]     # x0, y0, x1, y1 (exclusivo)
    area: int
    pixels: List[Tuple[int, int]]       # (x, y) absolutos


@dataclass
class WordBox:
    line_index: int
    word_index: int
    bbox: Tuple[int, int, int, int]
    components: List[int]               # labels de Component
    text: Optional[str] = None


@dataclass
class LineBox:
    index: int
    bbox: Tuple[int, int, int, int]
    baseline_y: int
    x_height: float
    words: List[WordBox] = field(default_factory=list)
    text: Optional[str] = None


@dataclass
class SegmentedPage:
    components: List[Component]
    lines: List[LineBox]
    mask: List[List[bool]]


# --------------------------------------------------------------------------
# Detección de tinta
# --------------------------------------------------------------------------
def _is_cyan(r: int, g: int, b: int, cyan_min_gb: int, cyan_r_margin: int) -> bool:
    return (g >= cyan_min_gb and b >= cyan_min_gb
            and (r + cyan_r_margin) <= min(g, b))


def _is_dark(r: int, g: int, b: int, dark_threshold: int) -> bool:
    return r < dark_threshold and g < dark_threshold and b < dark_threshold


def detect_ink_mask(pixels_rgb, dark_threshold: int = 128,
                    cyan_min_gb: int = 100, cyan_r_margin: int = 40
                    ) -> List[List[bool]]:
    """Máscara de tinta negra descartando rejilla cian."""
    if not pixels_rgb or not pixels_rgb[0]:
        raise ValueError("detect_ink_mask: entrada vacía.")
    h = len(pixels_rgb)
    w = len(pixels_rgb[0])
    mask = [[False] * w for _ in range(h)]
    for y in range(h):
        row = pixels_rgb[y]
        for x in range(w):
            r, g, b = row[x]
            if _is_dark(r, g, b, dark_threshold) and not _is_cyan(
                    r, g, b, cyan_min_gb, cyan_r_margin):
                mask[y][x] = True
    return mask


def to_ink_mask(data, dark_threshold: int = 128, cyan_min_gb: int = 100,
                cyan_r_margin: int = 40) -> List[List[bool]]:
    """Acepta RGB (tuplas de 3) o máscara binaria."""
    if not data or not data[0]:
        raise ValueError("to_ink_mask: entrada vacía.")
    first = data[0][0]
    if isinstance(first, (tuple, list)) and len(first) == 3:
        return detect_ink_mask(data, dark_threshold, cyan_min_gb, cyan_r_margin)
    return [[bool(v) for v in row] for row in data]


# --------------------------------------------------------------------------
# Componentes conexos (8-conectividad)
# --------------------------------------------------------------------------
def connected_components(mask: List[List[bool]],
                         min_area: int = 1) -> List[Component]:
    h = len(mask)
    w = len(mask[0])
    labels = [[-1] * w for _ in range(h)]
    components: List[Component] = []
    next_label = 0
    for y in range(h):
        for x in range(w):
            if mask[y][x] and labels[y][x] == -1:
                stack = [(x, y)]
                labels[y][x] = next_label
                pixels: List[Tuple[int, int]] = []
                while stack:
                    cx, cy = stack.pop()
                    pixels.append((cx, cy))
                    for dy in (-1, 0, 1):
                        for dx in (-1, 0, 1):
                            if dx == 0 and dy == 0:
                                continue
                            nx, ny = cx + dx, cy + dy
                            if 0 <= nx < w and 0 <= ny < h:
                                if mask[ny][nx] and labels[ny][nx] == -1:
                                    labels[ny][nx] = next_label
                                    stack.append((nx, ny))
                if len(pixels) >= min_area:
                    xs = [p[0] for p in pixels]
                    ys = [p[1] for p in pixels]
                    components.append(Component(
                        label=len(components),
                        bbox=(min(xs), min(ys), max(xs) + 1, max(ys) + 1),
                        area=len(pixels),
                        pixels=pixels,
                    ))
                next_label += 1
    return components


# --------------------------------------------------------------------------
# Renglones y palabras
# --------------------------------------------------------------------------
def segment_lines(mask: List[List[bool]], min_line_height: int = 5,
                  line_gap_merge: int = 8) -> List[Tuple[int, int]]:
    h = len(mask)
    w = len(mask[0])
    proj = [sum(1 for x in range(w) if mask[y][x]) for y in range(h)]
    bands: List[Tuple[int, int]] = []
    in_band = False
    start = 0
    for y in range(h):
        if proj[y] > 0 and not in_band:
            start = y
            in_band = True
        elif proj[y] == 0 and in_band:
            bands.append((start, y))
            in_band = False
    if in_band:
        bands.append((start, h))
    merged: List[Tuple[int, int]] = []
    for b in bands:
        if merged and b[0] - merged[-1][1] <= line_gap_merge:
            merged[-1] = (merged[-1][0], b[1])
        else:
            merged.append(b)
    return [b for b in merged if b[1] - b[0] >= min_line_height]


def estimate_baseline(mask: List[List[bool]], band: Tuple[int, int]) -> int:
    y0, y1 = band
    w = len(mask[0])
    bottoms: List[int] = []
    for x in range(w):
        for y in range(y1 - 1, y0 - 1, -1):
            if mask[y][x]:
                bottoms.append(y)
                break
    if not bottoms:
        return y1 - 1
    return Counter(bottoms).most_common(1)[0][0]


def estimate_x_height(components_in_line: List[Component]) -> float:
    """Mediana de alturas de componentes, ignorando motas/acentos (<20% max)."""
    if not components_in_line:
        return 0.0
    heights = [c.bbox[3] - c.bbox[1] for c in components_in_line]
    max_h = max(heights)
    if max_h <= 0:
        return 0.0
    filtered = [h for h in heights if h >= 0.2 * max_h]
    if not filtered:
        return float(max_h)
    filtered.sort()
    return float(filtered[len(filtered) // 2])


def segment_words(mask: List[List[bool]], band: Tuple[int, int],
                  word_gap_ratio: float = 0.7,
                  min_word_gap: int = 3) -> List[Tuple[int, int]]:
    y0, y1 = band
    w = len(mask[0])
    col_proj = [sum(1 for y in range(y0, y1) if mask[y][x]) for x in range(w)]
    runs: List[Tuple[int, int]] = []
    in_run = False
    start = 0
    for x in range(w):
        if col_proj[x] > 0 and not in_run:
            start = x
            in_run = True
        elif col_proj[x] == 0 and in_run:
            runs.append((start, x))
            in_run = False
    if in_run:
        runs.append((start, w))
    if not runs:
        return []
    band_height = y1 - y0
    gap_threshold = max(min_word_gap, band_height * word_gap_ratio)
    words: List[Tuple[int, int]] = []
    current = runs[0]
    for r in runs[1:]:
        if r[0] - current[1] >= gap_threshold:
            words.append(current)
            current = r
        else:
            current = (current[0], r[1])
    words.append(current)
    return words


# --------------------------------------------------------------------------
# Pipeline
# --------------------------------------------------------------------------
def segment(data, transcripts: Optional[List[Optional[str]]] = None,
            dark_threshold: int = 128, cyan_min_gb: int = 100,
            cyan_r_margin: int = 40, min_component_area: int = 3,
            min_line_height: int = 5, line_gap_merge: int = 8,
            word_gap_ratio: float = 0.7,
            min_word_gap: int = 3) -> SegmentedPage:
    """Segmenta página en componentes, renglones y palabras."""
    mask = to_ink_mask(data, dark_threshold, cyan_min_gb, cyan_r_margin)
    components = connected_components(mask, min_area=min_component_area)

    cleaned = [[False] * len(mask[0]) for _ in range(len(mask))]
    for c in components:
        for (x, y) in c.pixels:
            cleaned[y][x] = True

    bands = segment_lines(cleaned, min_line_height, line_gap_merge)
    lines: List[LineBox] = []
    for i, band in enumerate(bands):
        baseline = estimate_baseline(cleaned, band)
        band_comps = [c for c in components
                      if band[0] <= (c.bbox[1] + c.bbox[3]) / 2 < band[1]]
        x_height = estimate_x_height(band_comps)
        word_runs = segment_words(cleaned, band, word_gap_ratio, min_word_gap)

        line_text = transcripts[i] if transcripts and i < len(transcripts) else None
        parts = line_text.split() if line_text else []

        words: List[WordBox] = []
        for j, (x0, x1) in enumerate(word_runs):
            comp_ids: List[int] = []
            for c in band_comps:
                cx = (c.bbox[0] + c.bbox[2]) / 2
                if x0 <= cx < x1:
                    comp_ids.append(c.label)
            wtext = parts[j] if j < len(parts) else None
            words.append(WordBox(
                line_index=i, word_index=j,
                bbox=(x0, band[0], x1, band[1]),
                components=comp_ids, text=wtext,
            ))

        if words:
            line_bbox = (min(w.bbox[0] for w in words), band[0],
                         max(w.bbox[2] for w in words), band[1])
        else:
            line_bbox = (0, band[0], 0, band[1])
        lines.append(LineBox(
            index=i, bbox=line_bbox, baseline_y=baseline,
            x_height=x_height, words=words, text=line_text,
        ))

    return SegmentedPage(components=components, lines=lines, mask=cleaned)