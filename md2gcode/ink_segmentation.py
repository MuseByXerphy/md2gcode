"""md2gcode.ink_segmentation — base anti-encadenamiento (17-18 líneas) +
palabras con umbral Otsu acotado + merge de fragmentos de 1 trazo.
API compatible; solo añade claves de diagnóstico."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple, Any, Union, Dict
from collections import Counter
import math

__all__ = [
    "Component", "WordBox", "LineBox", "SegmentedPage",
    "ink_color_of", "detect_ink_mask", "to_ink_mask",
    "connected_components", "segment_lines", "segment_words",
    "estimate_baseline", "estimate_x_height", "segment",
]

# Color
WHITE_MIN_CHANNEL = 200
BLACK_MAX_CHROMA = 45
BLUE_MIN_B = 70
BLUE_MIN_B_MINUS_R = 40
BLUE_MIN_B_MINUS_G = 12
BLUE_MIN_SATURATION = 0.20
BLUE_MAX_LUMA = 170.0
CYAN_MAX_GB_DIFF = 25
CYAN_MIN_LUMA = 100.0
RED_MIN_R = 130
RED_MIN_R_MINUS_MAX = 40
MAGENTA_MIN_RB = 110
MAGENTA_MAX_RB_DIFF = 50
MAGENTA_MAX_G = 110
MAGENTA_MIN_GAP = 20

# Cluster (base 17-18 líneas; sin cambios)
MAX_DY_FACTOR = 1.8
MAX_DX_FACTOR = 20.0
PITCH_MERGE_FACTOR = 0.5
MIN_BAND_COMPONENTS = 2
BASELINE_FACTOR = 0.45
SPLIT_FACTOR = 1.3
FRAGMENT_FACTOR = 0.6
FRAGMENT_MIN_COMPS = 8
PITCH_RATIO_MIN = 2.8
PITCH_RATIO_MAX = 4.2

# Word threshold (nuevo)
# Cotas Otsu escaladas con pitch, no x_height: x_height sale de
# fragmentos de trazo y queda bajo (14-22 px a media resolucion frente
# a pitch 59-92). Con [0.30, 0.70]*pitch pasan los dos renglones con
# transcripcion conocida (7=7 y 8=8); [0.35, 0.80] ya une de mas.
WORD_GAP_MIN_PITCH_RATIO = 0.30
WORD_GAP_MAX_PITCH_RATIO = 0.70
FRAGMENT_WORD_RATIO = 0.40      # hueco (× x_height) para merge de palabra 1-stroke
WIDE_LIGATURE_RATIO = 1.50      # componente width > esto·xh = ligadura probable
WORD_GAP_MIN_POSITIVE = 4       # huecos positivos mínimos para Otsu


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

    @property
    def components(self) -> List[int]:
        return [c for w in self.words for c in w.components]


@dataclass
class SegmentedPage:
    components: List[Component]
    lines: List[LineBox]
    mask: List[List[bool]]
    diagnostics: Optional[Dict[str, Any]] = None


# --------------------------------------------------------------------------
# Color / máscara (sin cambios)
# --------------------------------------------------------------------------
def _luma(r, g, b):
    return 0.299 * r + 0.587 * g + 0.114 * b


def _is_white(r, g, b):
    return min(r, g, b) >= WHITE_MIN_CHANNEL


def _is_cyan(r, g, b, cyan_min_gb, cyan_r_margin):
    if g < cyan_min_gb or b < cyan_min_gb:
        return False
    if abs(g - b) > CYAN_MAX_GB_DIFF:
        return False
    if r > min(g, b) - cyan_r_margin:
        return False
    if _luma(r, g, b) < CYAN_MIN_LUMA:
        return False
    return True


def _is_red(r, g, b):
    if r < RED_MIN_R:
        return False
    if r - max(g, b) < RED_MIN_R_MINUS_MAX:
        return False
    return True


def _is_magenta(r, g, b):
    if r < MAGENTA_MIN_RB or b < MAGENTA_MIN_RB:
        return False
    if abs(r - b) > MAGENTA_MAX_RB_DIFF:
        return False
    if g > MAGENTA_MAX_G:
        return False
    if r - g < MAGENTA_MIN_GAP or b - g < MAGENTA_MIN_GAP:
        return False
    return True


def _is_blue(r, g, b):
    if b < BLUE_MIN_B:
        return False
    if b - r < BLUE_MIN_B_MINUS_R:
        return False
    if b - g < BLUE_MIN_B_MINUS_G:
        return False
    if b <= 0:
        return False
    if (b - min(r, g)) / b < BLUE_MIN_SATURATION:
        return False
    if _luma(r, g, b) > BLUE_MAX_LUMA:
        return False
    return True


def _is_black(r, g, b, dark_threshold):
    mx = max(r, g, b)
    if mx >= dark_threshold:
        return False
    if mx - min(r, g, b) > BLACK_MAX_CHROMA:
        return False
    return True


def ink_color_of(r, g, b, dark_threshold=128, cyan_min_gb=100,
                 cyan_r_margin=40, include_blue=True):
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


def detect_ink_mask(pixels_rgb, dark_threshold=128, cyan_min_gb=100,
                    cyan_r_margin=40, include_blue=True, return_counts=False):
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


def to_ink_mask(data, dark_threshold=128, cyan_min_gb=100,
                cyan_r_margin=40, include_blue=True):
    if not data or not data[0]:
        raise ValueError("to_ink_mask: entrada vacía.")
    first = data[0][0]
    if isinstance(first, (tuple, list)) and len(first) == 3:
        return detect_ink_mask(data, dark_threshold, cyan_min_gb,
                               cyan_r_margin, include_blue=include_blue)
    return [[bool(v) for v in row] for row in data]


# --------------------------------------------------------------------------
# Componentes
# --------------------------------------------------------------------------
def connected_components(mask, min_area=1):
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
# Legacy API (sin cambios)
# --------------------------------------------------------------------------
def segment_lines(mask, min_line_height=5, line_gap_merge=8):
    h = len(mask); w = len(mask[0])
    proj = [sum(1 for x in range(w) if mask[y][x]) for y in range(h)]
    bands, in_band, start = [], False, 0
    for y in range(h):
        if proj[y] > 0 and not in_band:
            start = y; in_band = True
        elif proj[y] == 0 and in_band:
            bands.append((start, y)); in_band = False
    if in_band:
        bands.append((start, h))
    merged = []
    for b in bands:
        if merged and b[0] - merged[-1][1] <= line_gap_merge:
            merged[-1] = (merged[-1][0], b[1])
        else:
            merged.append(b)
    return [b for b in merged if b[1] - b[0] >= min_line_height]


def estimate_baseline(mask, band):
    y0, y1 = band; w = len(mask[0])
    bottoms = []
    for x in range(w):
        for y in range(y1 - 1, y0 - 1, -1):
            if mask[y][x]:
                bottoms.append(y); break
    if not bottoms:
        return y1 - 1
    return Counter(bottoms).most_common(1)[0][0]


def estimate_x_height(components_in_line):
    if not components_in_line:
        return 0.0
    heights = [c.bbox[3] - c.bbox[1] for c in components_in_line]
    max_h = max(heights)
    if max_h <= 0:
        return 0.0
    filtered = [h for h in heights if h >= 0.2 * max_h] or [float(max_h)]
    filtered.sort()
    return float(filtered[len(filtered) // 2])


def segment_words(mask, band, word_gap_ratio=0.7, min_word_gap=3):
    y0, y1 = band; w = len(mask[0])
    col_proj = [sum(1 for y in range(y0, y1) if mask[y][x]) for x in range(w)]
    runs, in_run, start = [], False, 0
    for x in range(w):
        if col_proj[x] > 0 and not in_run:
            start = x; in_run = True
        elif col_proj[x] == 0 and in_run:
            runs.append((start, x)); in_run = False
    if in_run:
        runs.append((start, w))
    if not runs:
        return []
    band_height = y1 - y0
    gap_threshold = max(min_word_gap, band_height * word_gap_ratio)
    words = []; current = runs[0]
    for r in runs[1:]:
        if r[0] - current[1] >= gap_threshold:
            words.append(current); current = r
        else:
            current = (current[0], r[1])
    words.append(current)
    return words


# --------------------------------------------------------------------------
# Helpers
# --------------------------------------------------------------------------
def _median(vals):
    if not vals:
        return 0.0
    s = sorted(vals); n = len(s); mid = n // 2
    return float(s[mid]) if n % 2 else (s[mid - 1] + s[mid]) / 2.0


def _moving_avg(arr, win):
    if win <= 1 or not arr:
        return list(arr)
    n = len(arr); out = [0.0] * n; half = win // 2
    for i in range(n):
        lo = max(0, i - half); hi = min(n, i + half + 1)
        out[i] = sum(arr[lo:hi]) / (hi - lo)
    return out


def _estimate_x_height_from_components(components, x_height_hint=None):
    if x_height_hint is not None:
        return float(x_height_hint)
    heights = [c.bbox[3] - c.bbox[1] for c in components
               if c.bbox[3] - c.bbox[1] > 0]
    if not heights:
        return 1.0
    if len(heights) < 5:
        return float(max(heights))
    h_med = _median(heights)
    if h_med <= 0:
        return 1.0
    filtered = [h for h in heights if 0.5 * h_med <= h <= 1.8 * h_med]
    if not filtered:
        return h_med
    return _median(filtered)


def _estimate_pitch_peaks(cy_values, x_height):
    if len(cy_values) < 10:
        return x_height * 3.0
    y_min, y_max = min(cy_values), max(cy_values)
    if y_max - y_min < x_height * 1.5:
        return x_height * 3.0
    bin_size = max(2.0, x_height / 4.0)
    nbins = max(10, int((y_max - y_min) / bin_size) + 1)
    hist = [0] * nbins
    for y in cy_values:
        idx = min(nbins - 1, max(0, int((y - y_min) / bin_size)))
        hist[idx] += 1
    sm = _moving_avg(hist, max(1, int(round(x_height / 2.0 / bin_size))))
    max_val = max(sm) if sm else 1.0
    peak_thresh = 0.5 * max_val
    peaks = []
    for i in range(len(sm)):
        left = sm[i - 1] if i > 0 else 0
        right = sm[i + 1] if i < len(sm) - 1 else 0
        if sm[i] > left and sm[i] >= right and sm[i] > peak_thresh:
            peaks.append(i)
    min_sep = max(1, int(round(1.5 * x_height / bin_size)))
    filtered = []
    for p in peaks:
        if not filtered or p - filtered[-1] >= min_sep:
            filtered.append(p)
        elif sm[p] > sm[filtered[-1]]:
            filtered[-1] = p
    if len(filtered) < 2:
        return x_height * 3.0
    spacings = [filtered[i + 1] - filtered[i] for i in range(len(filtered) - 1)]
    return _median(spacings) * bin_size


def _clamp_pitch(pitch, x_height, min_ratio=PITCH_RATIO_MIN,
                 max_ratio=PITCH_RATIO_MAX):
    if x_height <= 0:
        return pitch
    ratio = pitch / x_height
    if ratio < min_ratio:
        return min_ratio * x_height
    if ratio > max_ratio:
        return max_ratio * x_height
    return pitch


def _estimate_skew(components):
    if len(components) < 2:
        return 0.0
    centroids = [((c.bbox[0] + c.bbox[2]) / 2.0,
                  (c.bbox[1] + c.bbox[3]) / 2.0)
                 for c in components]
    best_theta, best_score = 0.0, -1.0
    for i in range(-16, 17):
        theta_deg = i * 0.5
        tan_t = math.tan(math.radians(theta_deg))
        ys = [cy - tan_t * cx for (cx, cy) in centroids]
        rng = max(ys) - min(ys)
        if rng < 1e-6:
            continue
        hist = [0] * 40
        y_min = min(ys)
        for y in ys:
            idx = min(39, max(0, int((y - y_min) / rng * 39)))
            hist[idx] += 1
        score = sum(h * h for h in hist)
        if score > best_score:
            best_score = score; best_theta = theta_deg
    return best_theta


def _cluster_lines(comp_data, x_height, pitch, page_height,
                   pitch_merge_factor=PITCH_MERGE_FACTOR,
                   min_band_comps=MIN_BAND_COMPONENTS,
                   baseline_factor=BASELINE_FACTOR,
                   split_factor=SPLIT_FACTOR,
                   fragment_factor=FRAGMENT_FACTOR,
                   fragment_min_comps=FRAGMENT_MIN_COMPS,
                   warnings=None):
    n = len(comp_data)
    if n == 0:
        return []

    ys = [d['cy_d'] for d in comp_data]
    if max(ys) - min(ys) < x_height * 1.5:
        baseline = _median([d['bottom_d'] for d in comp_data])
        return [{'indices': list(range(n)),
                 'cy_med': _median(ys), 'baseline': baseline}]

    order = sorted(range(n), key=lambda i: comp_data[i]['cy_d'])
    groups = []
    max_dist = baseline_factor * pitch

    for i in order:
        bottom = comp_data[i]['bottom_d']
        cy = comp_data[i]['cy_d']
        best_g, best_d = None, float('inf')
        for g in groups:
            d = abs(bottom - g['baseline'])
            if d < best_d:
                best_d, best_g = d, g
        if best_g is not None and best_d <= max_dist:
            best_g['indices'].append(i)
            best_g['baseline'] = _median(
                [comp_data[k]['bottom_d'] for k in best_g['indices']])
            best_g['cy_med'] = _median(
                [comp_data[k]['cy_d'] for k in best_g['indices']])
        else:
            groups.append({'indices': [i], 'baseline': bottom, 'cy_med': cy})

    def _split(idxs):
        if len(idxs) < 2:
            return [idxs]
        bs = sorted([(comp_data[k]['bottom_d'], k) for k in idxs])
        if bs[-1][0] - bs[0][0] <= split_factor * pitch:
            return [idxs]
        gaps = [(bs[k + 1][0] - bs[k][0], k) for k in range(len(bs) - 1)]
        max_gap, k_split = max(gaps)
        if max_gap < 0.4 * pitch:
            return [idxs]
        left = [b[1] for b in bs[:k_split + 1]]
        right = [b[1] for b in bs[k_split + 1:]]
        return _split(left) + _split(right)

    split_groups = []
    for g in groups:
        for sub in _split(g['indices']):
            if sub:
                split_groups.append({
                    'indices': sub,
                    'baseline': _median([comp_data[k]['bottom_d'] for k in sub]),
                    'cy_med': _median([comp_data[k]['cy_d'] for k in sub]),
                })

    split_groups.sort(key=lambda b: b['baseline'])
    merged = []
    for b in split_groups:
        if merged and (b['baseline'] - merged[-1]['baseline']) < pitch_merge_factor * pitch:
            merged[-1]['indices'].extend(b['indices'])
            idxs = merged[-1]['indices']
            merged[-1]['cy_med'] = _median([comp_data[k]['cy_d'] for k in idxs])
            merged[-1]['baseline'] = _median(
                [comp_data[k]['bottom_d'] for k in idxs])
        else:
            merged.append(b)

    kept = [b for b in merged if len(b['indices']) >= min_band_comps]
    tiny = [b for b in merged if len(b['indices']) < min_band_comps]
    if not kept:
        all_idx = [i for b in merged for i in b['indices']]
        return [{'indices': all_idx,
                 'cy_med': _median([comp_data[i]['cy_d'] for i in all_idx]),
                 'baseline': _median([comp_data[i]['bottom_d'] for i in all_idx])}]
    for tb in tiny:
        nearest = min(kept, key=lambda x: abs(x['cy_med'] - tb['cy_med']))
        nearest['indices'].extend(tb['indices'])
        idxs = nearest['indices']
        nearest['cy_med'] = _median([comp_data[k]['cy_d'] for k in idxs])
        nearest['baseline'] = _median([comp_data[k]['bottom_d'] for k in idxs])

    kept.sort(key=lambda b: b['baseline'])
    changed = True
    while changed and len(kept) > 1:
        changed = False
        for i in range(len(kept)):
            if len(kept[i]['indices']) < fragment_min_comps:
                nearest_j, nearest_d = None, float('inf')
                for j in range(len(kept)):
                    if j == i:
                        continue
                    d = abs(kept[i]['baseline'] - kept[j]['baseline'])
                    if d < nearest_d:
                        nearest_d, nearest_j = d, j
                if nearest_j is not None and nearest_d < fragment_factor * pitch:
                    kept[nearest_j]['indices'].extend(kept[i]['indices'])
                    idxs = kept[nearest_j]['indices']
                    kept[nearest_j]['cy_med'] = _median(
                        [comp_data[k]['cy_d'] for k in idxs])
                    kept[nearest_j]['baseline'] = _median(
                        [comp_data[k]['bottom_d'] for k in idxs])
                    del kept[i]
                    changed = True
                    break

    kept.sort(key=lambda b: b['baseline'])
    return kept


# --------------------------------------------------------------------------
# NUEVO: umbral Otsu acotado para huecos de palabra
# --------------------------------------------------------------------------
def _otsu_threshold_gaps(gaps, lo, hi):
    """Otsu sobre gaps positivos, acotado a [lo, hi]. None si <4 gaps."""
    positive = [g for g in gaps if g > 0]
    if len(positive) < WORD_GAP_MIN_POSITIVE:
        return None
    ps = sorted(positive)
    n = len(ps)
    best_t, best_var = None, -1.0
    for i in range(1, n):
        t = (ps[i - 1] + ps[i]) / 2.0
        left = ps[:i]
        right = ps[i:]
        w1 = i / n
        w2 = (n - i) / n
        mu1 = sum(left) / i
        mu2 = sum(right) / (n - i)
        var = w1 * w2 * (mu1 - mu2) ** 2
        if var > best_var:
            best_var = var
            best_t = t
    if best_t is None:
        return None
    return max(lo, min(hi, best_t))


def _segment_words_in_line(comp_data, band, x_height, pitch,
                           word_gap_ratio, min_word_gap):
    """Devuelve (words_list, thresh, gaps_positivos)."""
    idxs = band['indices']
    if not idxs:
        return [], 0.0, []
    sorted_comps = sorted(
        [(comp_data[i]['cx'], comp_data[i]['comp']) for i in idxs],
        key=lambda x: x[0])
    # Merge x-overlapping FIRST (protege "th" conectado y "i" punto+asta)
    merged = []
    for cx, c in sorted_comps:
        x0, x1 = c.bbox[0], c.bbox[2]
        if merged and x0 <= merged[-1]['x1']:
            merged[-1]['x1'] = max(merged[-1]['x1'], x1)
            merged[-1]['comps'].append(c.label)
        else:
            merged.append({'x0': x0, 'x1': x1, 'comps': [c.label]})
    if len(merged) <= 1:
        return merged, 0.0, []

    gaps = [merged[i + 1]['x0'] - merged[i]['x1']
            for i in range(len(merged) - 1)]
    positive_gaps = [g for g in gaps if g > 0]

    pitch_eff = pitch if pitch and pitch > 0 else max(1.0, x_height * 4.2)
    lo = WORD_GAP_MIN_PITCH_RATIO * pitch_eff
    hi = WORD_GAP_MAX_PITCH_RATIO * pitch_eff
    otsu = _otsu_threshold_gaps(gaps, lo, hi)
    if otsu is not None:
        thresh = otsu
    else:
        # Pocos huecos (titulo/formula o imagen minima): Otsu no aplica
        # y acotar por pitch uniria palabras; umbral clasico por x_height.
        thresh = max(min_word_gap, word_gap_ratio * x_height)

    words = []
    current = merged[0]
    for iv in merged[1:]:
        gap = iv['x0'] - current['x1']
        if gap >= thresh:
            words.append(current)
            current = {'x0': iv['x0'], 'x1': iv['x1'],
                       'comps': list(iv['comps'])}
        else:
            current['x1'] = max(current['x1'], iv['x1'])
            current['comps'] = list(current['comps']) + list(iv['comps'])
    words.append(current)

    # Fragment merge: 1-comp word with gap < 0.4*xh to neighbor -> merge
    merge_eps = FRAGMENT_WORD_RATIO * x_height
    max_iter = len(words) + 1
    for _ in range(max_iter):
        if len(words) <= 1:
            break
        changed = False
        for i in range(len(words)):
            if len(words[i]['comps']) != 1:
                continue
            merged_into = None
            if i > 0:
                gap_left = words[i]['x0'] - words[i - 1]['x1']
                if gap_left < merge_eps:
                    merged_into = i - 1
            if i < len(words) - 1 and merged_into is None:
                gap_right = words[i + 1]['x0'] - words[i]['x1']
                if gap_right < merge_eps:
                    merged_into = i + 1
            if merged_into is not None:
                target = words[merged_into]
                target['x0'] = min(target['x0'], words[i]['x0'])
                target['x1'] = max(target['x1'], words[i]['x1'])
                target['comps'] = (list(target['comps'])
                                   + list(words[i]['comps']))
                del words[i]
                changed = True
                break
        if not changed:
            break

    return words, thresh, positive_gaps


# --------------------------------------------------------------------------
# Pipeline
# --------------------------------------------------------------------------
def segment(data, transcripts=None, dark_threshold=128, cyan_min_gb=100,
            cyan_r_margin=40, min_component_area=3, min_line_height=5,
            line_gap_merge=8, word_gap_ratio=0.7, min_word_gap=3,
            include_blue=True, deskew_deg=None,
            max_dy_factor=MAX_DY_FACTOR,
            pitch_merge_factor=PITCH_MERGE_FACTOR,
            pitch_hint=None, x_height_hint=None):
    """Segmenta página en componentes, renglones y palabras.

    Líneas: base 17-18 (anti-encadenamiento por línea base de grupo,
    split/fragment merge). Palabras: Otsu acotado a [0.30, 0.70]·pitch.
    """
    mask = to_ink_mask(data, dark_threshold, cyan_min_gb, cyan_r_margin,
                       include_blue=include_blue)
    components = connected_components(mask, min_area=min_component_area)

    diagnostics = {
        'n_components': len(components),
        'x_height_px': 0.0,
        'pitch_px': 0.0,
        'pitch_px_raw': 0.0,
        'pitch_over_xh': 0.0,
        'deskew_deg': 0.0,
        'n_lines': 0,
        'components_per_line_median': 0.0,
        'palabras_por_linea': [],
        'componentes_por_linea': [],
        'word_gap_threshold_px': 0.0,
        'word_gap_bounds_px': (0.0, 0.0),
        'word_gap_basis': 'pitch',
        'word_gaps_median_px': 0.0,
        'word_gaps_p90_px': 0.0,
        'wide_components_per_word': [],
        'warnings': [],
    }

    if not components:
        return SegmentedPage(components=[], lines=[], mask=mask,
                             diagnostics=diagnostics)

    x_height = _estimate_x_height_from_components(components, x_height_hint)
    centroids_y = [(c.bbox[1] + c.bbox[3]) / 2.0 for c in components]

    if pitch_hint is not None:
        pitch_orig = float(pitch_hint)
        pitch = pitch_orig
    else:
        pitch_orig = _estimate_pitch_peaks(centroids_y, x_height)
        pitch = _clamp_pitch(pitch_orig, x_height)
        if abs(pitch - pitch_orig) > 1e-6:
            diagnostics['warnings'].append(
                f"pitch clamped: {pitch_orig:.1f} -> {pitch:.1f} "
                f"(ratio {pitch_orig / x_height:.2f} fuera de "
                f"[{PITCH_RATIO_MIN}, {PITCH_RATIO_MAX}])")

    if deskew_deg is None:
        deskew_deg = _estimate_skew(components)
    tan_t = math.tan(math.radians(deskew_deg))

    diagnostics['x_height_px'] = x_height
    diagnostics['pitch_px'] = pitch
    diagnostics['pitch_px_raw'] = pitch_orig
    diagnostics['pitch_over_xh'] = (pitch / x_height) if x_height > 0 else 0.0
    diagnostics['deskew_deg'] = deskew_deg

    comp_data = []
    for c in components:
        x0, y0, x1, y1 = c.bbox
        cx = (x0 + x1) / 2.0
        cy = (y0 + y1) / 2.0
        comp_data.append({
            'comp': c,
            'cx': cx,
            'cy_d': cy - tan_t * cx,
            'top_d': y0 - tan_t * cx,
            'bottom_d': y1 - tan_t * cx,
        })

    page_height = len(mask)
    bands = _cluster_lines(
        comp_data, x_height, pitch, page_height,
        pitch_merge_factor=pitch_merge_factor,
        warnings=diagnostics['warnings'])
    diagnostics['n_lines'] = len(bands)

    label_to_comp = {c.label: c for c in components}
    lines: List[LineBox] = []
    comps_per_line: List[int] = []
    words_per_line: List[int] = []
    all_thresholds: List[float] = []
    all_gaps: List[float] = []

    for i, band in enumerate(bands):
        words_data, thresh, line_gaps = _segment_words_in_line(
            comp_data, band, x_height, pitch, word_gap_ratio,
            min_word_gap)
        if thresh > 0:
            all_thresholds.append(thresh)
        all_gaps.extend(line_gaps)

        words: List[WordBox] = []
        for j, wd in enumerate(words_data):
            comps_in_word = [label_to_comp[lbl] for lbl in wd['comps']
                             if lbl in label_to_comp]
            if not comps_in_word:
                continue
            x0 = min(c.bbox[0] for c in comps_in_word)
            y0 = min(c.bbox[1] for c in comps_in_word)
            x1 = max(c.bbox[2] for c in comps_in_word)
            y1 = max(c.bbox[3] for c in comps_in_word)
            words.append(WordBox(
                line_index=i, word_index=j,
                bbox=(x0, y0, x1, y1),
                components=list(wd['comps']),
            ))

        line_comps = [comp_data[idx]['comp'] for idx in band['indices']]
        if line_comps:
            lx0 = min(c.bbox[0] for c in line_comps)
            ly0 = min(c.bbox[1] for c in line_comps)
            lx1 = max(c.bbox[2] for c in line_comps)
            ly1 = max(c.bbox[3] for c in line_comps)
            median_cx = _median([comp_data[idx]['cx'] for idx in band['indices']])
            baseline_orig = int(round(band['baseline'] + tan_t * median_cx))
        else:
            lx0 = ly0 = lx1 = ly1 = 0; baseline_orig = 0

        line_text = transcripts[i] if transcripts and i < len(transcripts) else None
        # Puerta de calidad: solo si detectadas == transcritas se etiqueta
        # palabra por palabra; si no, text queda None y el renglon no
        # entra al banco de palabra completa.
        if line_text is not None:
            tokens = line_text.split()
            if len(tokens) == len(words):
                for box, tok in zip(words, tokens):
                    box.text = tok
        lines.append(LineBox(
            index=i, bbox=(lx0, ly0, lx1, ly1),
            baseline_y=baseline_orig, x_height=x_height,
            words=words, text=line_text,
        ))
        comps_per_line.append(len(line_comps))
        words_per_line.append(len(words))

    diagnostics['components_per_line_median'] = (
        _median(comps_per_line) if comps_per_line else 0.0)
    diagnostics['palabras_por_linea'] = words_per_line
    diagnostics['componentes_por_linea'] = comps_per_line

    if all_thresholds:
        diagnostics['word_gap_threshold_px'] = _median(all_thresholds)
    pitch_eff = pitch if pitch and pitch > 0 else max(1.0, x_height * 4.2)
    diagnostics['word_gap_bounds_px'] = (
        WORD_GAP_MIN_PITCH_RATIO * pitch_eff,
        WORD_GAP_MAX_PITCH_RATIO * pitch_eff)
    if all_gaps:
        ps = sorted(all_gaps)
        diagnostics['word_gaps_median_px'] = _median(ps)
        idx90 = min(len(ps) - 1, int(len(ps) * 0.9))
        diagnostics['word_gaps_p90_px'] = float(ps[idx90])

    # Wide components per word (diagnóstico de ligadura): componente con
    # width > 1.5*x_height en una palabra
    wide_per_line: List[int] = []
    for line in lines:
        wide_count = 0
        for w in line.words:
            for ci in w.components:
                comp = label_to_comp.get(ci)
                if comp is None:
                    continue
                comp_w = comp.bbox[2] - comp.bbox[0]
                if comp_w > WIDE_LIGATURE_RATIO * x_height:
                    wide_count += 1
                    break
        wide_per_line.append(wide_count)
    diagnostics['wide_components_per_word'] = wide_per_line

    if pitch_orig > 0:
        all_ys = [d['top_d'] for d in comp_data] + [d['bottom_d'] for d in comp_data]
        content_height = max(all_ys) - min(all_ys) if all_ys else 0.0
        span_est = content_height / pitch_orig + 1
        if abs(len(lines) - span_est) > 2:
            diagnostics['warnings'].append(
                f"n_lines ({len(lines)}) se aleja de "
                f"content_height/pitch+1={span_est:.1f} en más de 2")

    cleaned = [[False] * len(mask[0]) for _ in range(len(mask))]
    for c in components:
        for (x, y) in c.pixels:
            cleaned[y][x] = True

    return SegmentedPage(components=components, lines=lines, mask=cleaned,
                         diagnostics=diagnostics)