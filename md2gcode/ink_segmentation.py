"""md2gcode.ink_segmentation — máscara de tinta (negra + azul), componentes,
renglones y palabras.

Núcleo solo stdlib. Acepta píxeles RGB (filas de tuplas (r,g,b)) o máscara
binaria (filas de bool/int).

Clasificación por píxel: `ink_color_of(r, g, b) -> "black" | "blue" | None`.
La máscara resultante es la unión negra+azul; `include_blue=False` restringe
a negra (para comparar con comportamiento anterior). Rejilla cian clara,
margen rojo, magenta, blanco/papel y grises claros quedan fuera.

Tabla de decisión (rangos RGB de ejemplo; el orden importa):

    categoría      ejemplo RGB       resultado    regla (aprox.)
    -----------    --------------    ---------    ------------------------------------------
    blanco/papel   (240, 240, 240)   None         min(r,g,b) >= WHITE_MIN_CHANNEL
    cian claro     (  0, 200, 200)   None         G,B >= cyan_min_gb  AND |G-B| <= 25
                                                   AND R <= min(G,B) - cyan_r_margin
                                                   AND luma >= 100
    margen rojo    (200,  50,  50)   None         R >= 130 AND R - max(G,B) >= 40
    magenta        (200,  50, 200)   None         R,B >= 110 AND |R-B| <= 50 AND G <= 110
                                                   AND R-G >= 20 AND B-G >= 20
    azul pluma     ( 30,  40, 140)   "blue"       B >= 70 AND B-R >= 40 AND B-G >= 12
    azul medio     ( 60,  80, 180)   "blue"       AND (B-min(R,G))/B >= 0.20
                                                   AND luma <= 170  (include_blue=True)
    tinta negra    ( 60,  60,  60)   "black"      max(R,G,B) < dark_threshold
                                                   AND max-min <= 45
    gris claro     (190, 190, 190)   None         no cumple ninguna anterior

Calibración sin escaneos: si en producción sobran/menguan píxeles azules,
ajusta las constantes BLUE_MIN_B_MINUS_R (azul más o menos exigente),
BLUE_MAX_LUMA (azul más claro admitido) y CYAN_MAX_GB_DIFF (separación
cian/azul). Los umbrales son módulo-level: edítalos o impórtalos y
sobrescríbelos antes de llamar a las funciones.

Adaptador opcional con PIL (fuera del núcleo):

    from PIL import Image
    img = Image.open(path).convert("RGB")
    rows = [[img.getpixel((x, y)) for x in range(img.width)]
            for y in range(img.height)]
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Any, Union
from collections import Counter

__all__ = [
    "Component", "WordBox", "LineBox", "SegmentedPage",
    "ink_color_of", "detect_ink_mask", "to_ink_mask",
    "connected_components", "segment_lines", "segment_words",
    "estimate_baseline", "estimate_x_height", "segment",
    "WHITE_MIN_CHANNEL", "BLACK_MAX_CHROMA",
    "BLUE_MIN_B", "BLUE_MIN_B_MINUS_R", "BLUE_MIN_B_MINUS_G",
    "BLUE_MIN_SATURATION", "BLUE_MAX_LUMA",
    "CYAN_MAX_GB_DIFF", "CYAN_MIN_LUMA",
    "RED_MIN_R", "RED_MIN_R_MINUS_MAX",
    "MAGENTA_MIN_RB", "MAGENTA_MAX_RB_DIFF", "MAGENTA_MAX_G", "MAGENTA_MIN_GAP",
]

# --------------------------------------------------------------------------
# Constantes configurables (ver tabla en el docstring)
# --------------------------------------------------------------------------
WHITE_MIN_CHANNEL = 200          # min(r,g,b) >= esto  -> blanco/papel
BLACK_MAX_CHROMA = 45            # max-min para considerarlo "negro sin color"

BLUE_MIN_B = 70                  # canal B mínimo para azul
BLUE_MIN_B_MINUS_R = 40          # B - R mínimo
BLUE_MIN_B_MINUS_G = 12          # B - G mínimo (G no pegado a B)
BLUE_MIN_SATURATION = 0.20       # (B - min(R,G)) / B
BLUE_MAX_LUMA = 170.0            # luminancia máxima del azul (más alto = papel)

CYAN_MAX_GB_DIFF = 25            # |G - B| máximo para cian (cerca uno de otro)
CYAN_MIN_LUMA = 100.0            # cian claro tiene luma alta

RED_MIN_R = 130                  # R mínimo para rojo
RED_MIN_R_MINUS_MAX = 40         # R - max(G,B) mínimo

MAGENTA_MIN_RB = 110             # R y B mínimos
MAGENTA_MAX_RB_DIFF = 50         # |R - B| máximo (cercanos)
MAGENTA_MAX_G = 110              # G máximo (bajo)
MAGENTA_MIN_GAP = 20             # min(R-G, B-G) mínimo


# --------------------------------------------------------------------------
# Dataclasses (API sin cambios)
# --------------------------------------------------------------------------
@dataclass
class Component:
    label: int
    bbox: Tuple[int, int, int, int]
    area: int
    pixels: List[Tuple[int, int]]


@dataclass
class WordBox:
    line_index: int
    word_index: int
    bbox: Tuple[int, int, int, int]
    components: List[int]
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
# Utilidades de color
# --------------------------------------------------------------------------
def _luma(r: int, g: int, b: int) -> float:
    return 0.299 * r + 0.587 * g + 0.114 * b


def _is_white(r: int, g: int, b: int) -> bool:
    return min(r, g, b) >= WHITE_MIN_CHANNEL


def _is_cyan(r: int, g: int, b: int, cyan_min_gb: int, cyan_r_margin: int) -> bool:
    if g < cyan_min_gb or b < cyan_min_gb:
        return False
    if abs(g - b) > CYAN_MAX_GB_DIFF:
        return False
    if r > min(g, b) - cyan_r_margin:
        return False
    if _luma(r, g, b) < CYAN_MIN_LUMA:
        return False
    return True


def _is_red(r: int, g: int, b: int) -> bool:
    if r < RED_MIN_R:
        return False
    if r - max(g, b) < RED_MIN_R_MINUS_MAX:
        return False
    return True


def _is_magenta(r: int, g: int, b: int) -> bool:
    if r < MAGENTA_MIN_RB or b < MAGENTA_MIN_RB:
        return False
    if abs(r - b) > MAGENTA_MAX_RB_DIFF:
        return False
    if g > MAGENTA_MAX_G:
        return False
    if r - g < MAGENTA_MIN_GAP or b - g < MAGENTA_MIN_GAP:
        return False
    return True


def _is_blue(r: int, g: int, b: int) -> bool:
    if b < BLUE_MIN_B:
        return False
    if b - r < BLUE_MIN_B_MINUS_R:
        return False
    if b - g < BLUE_MIN_B_MINUS_G:
        return False
    if b <= 0:
        return False
    sat = (b - min(r, g)) / b
    if sat < BLUE_MIN_SATURATION:
        return False
    if _luma(r, g, b) > BLUE_MAX_LUMA:
        return False
    return True


def _is_black(r: int, g: int, b: int, dark_threshold: int) -> bool:
    mx = max(r, g, b)
    if mx >= dark_threshold:
        return False
    if mx - min(r, g, b) > BLACK_MAX_CHROMA:
        return False
    return True


def ink_color_of(r: int, g: int, b: int,
                 dark_threshold: int = 128,
                 cyan_min_gb: int = 100,
                 cyan_r_margin: int = 40,
                 include_blue: bool = True) -> Optional[str]:
    """Clasifica un píxel RGB: "black" | "blue" | None."""
    if _is_white(r, g, b):
        return None
    if _is_cyan(r, g, b, cyan_min_gb, cyan_r_margin):
        return None
    if _is_red(r, g, b):
        return None
    if _is_magenta(r, g, b):
        return None
    if include_blue and _is_blue(r, g, b):
        return "blue"
    if _is_black(r, g, b, dark_threshold):
        return "black"
    return None


# --------------------------------------------------------------------------
# Máscaras
# --------------------------------------------------------------------------
def detect_ink_mask(pixels_rgb, dark_threshold: int = 128,
                    cyan_min_gb: int = 100, cyan_r_margin: int = 40,
                    include_blue: bool = True,
                    return_counts: bool = False
                    ) -> Union[List[List[bool]], Tuple[List[List[bool]], dict]]:
    """Máscara de tinta negra+azul descartando cian, rojo, magenta, blanco."""
    if not pixels_rgb or not pixels_rgb[0]:
        raise ValueError("detect_ink_mask: entrada vacía.")
    h = len(pixels_rgb)
    w = len(pixels_rgb[0])
    mask = [[False] * w for _ in range(h)]
    counts = {"black": 0, "blue": 0, "excluded": 0}
    for y in range(h):
        row = pixels_rgb[y]
        for x in range(w):
            r, g, b = row[x]
            color = ink_color_of(r, g, b, dark_threshold, cyan_min_gb,
                                 cyan_r_margin, include_blue=include_blue)
            if color is None:
                counts["excluded"] += 1
            else:
                mask[y][x] = True
                counts[color] += 1
    if return_counts:
        return mask, counts
    return mask


def to_ink_mask(data, dark_threshold: int = 128, cyan_min_gb: int = 100,
                cyan_r_margin: int = 40,
                include_blue: bool = True) -> List[List[bool]]:
    """Acepta RGB (tuplas de 3) o máscara binaria."""
    if not data or not data[0]:
        raise ValueError("to_ink_mask: entrada vacía.")
    first = data[0][0]
    if isinstance(first, (tuple, list)) and len(first) == 3:
        return detect_ink_mask(data, dark_threshold, cyan_min_gb,
                               cyan_r_margin, include_blue=include_blue)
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
            min_word_gap: int = 3,
            include_blue: bool = True) -> SegmentedPage:
    """Segmenta página en componentes, renglones y palabras.

    Por defecto incluye tinta azul de pluma (include_blue=True). Con
    include_blue=False se reproduce el comportamiento de solo negra.
    """
    mask = to_ink_mask(data, dark_threshold, cyan_min_gb, cyan_r_margin,
                       include_blue=include_blue)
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