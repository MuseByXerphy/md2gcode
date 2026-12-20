"""md2gcode.skeleton_variants — esqueleto, polilíneas y variantes por carácter.

Importa de ink_segmentation. Núcleo stdlib. Sin datos personales: la
procedencia es genérica (línea, palabra, índice; etiqueta de hoja opcional).

Pipeline: Zhang-Suen -> trazado (extremos/bifurcaciones) -> RDP ->
normalización a baseline y x-height -> variantes por carácter según
transcripción -> dedup por chamfer -> ligaduras por bigrama -> JSON.
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import List, Tuple, Optional, Dict, Any
from collections import defaultdict
import json
import math
import random

from .ink_segmentation import (
    Component, WordBox, LineBox, SegmentedPage,
)

__all__ = [
    "CharVariant", "LigatureInfo", "VariantStore", "VariantSelector",
    "zhang_suen_thin", "trace_polylines", "classify_pixels", "rdp",
    "align_chars_to_components", "build_char_variant",
    "deduplicate_variants", "extract_variants",
    "save_store", "load_store",
]


# --------------------------------------------------------------------------
# Dataclasses
# --------------------------------------------------------------------------
@dataclass
class CharVariant:
    char: str
    provenance: Dict[str, Any]
    polylines: List[List[Tuple[float, float]]]
    width: float
    height: float
    inclination_deg: float
    thickness: float
    confidence: float


@dataclass
class LigatureInfo:
    bigram: str
    count: int
    accepted: bool
    confidence: float
    examples: List[CharVariant] = field(default_factory=list)


@dataclass
class VariantStore:
    version: str = "1.0"
    variants: Dict[str, List[CharVariant]] = field(default_factory=dict)
    ligatures: Dict[str, LigatureInfo] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------
# Zhang-Suen
# --------------------------------------------------------------------------
def zhang_suen_thin(mask: List[List[bool]]) -> List[List[bool]]:
    img = [row[:] for row in mask]
    h = len(img)
    w = len(img[0]) if h else 0
    if h < 3 or w < 3:
        return img
    changed = True
    while changed:
        changed = False
        for sub in (1, 2):
            to_remove: List[Tuple[int, int]] = []
            for y in range(1, h - 1):
                for x in range(1, w - 1):
                    if not img[y][x]:
                        continue
                    p2 = img[y - 1][x];     p3 = img[y - 1][x + 1]
                    p4 = img[y][x + 1];     p5 = img[y + 1][x + 1]
                    p6 = img[y + 1][x];     p7 = img[y + 1][x - 1]
                    p8 = img[y][x - 1];     p9 = img[y - 1][x - 1]
                    B = sum([p2, p3, p4, p5, p6, p7, p8, p9])
                    if B < 2 or B > 6:
                        continue
                    seq = [p2, p3, p4, p5, p6, p7, p8, p9, p2]
                    A = sum(1 for i in range(8) if not seq[i] and seq[i + 1])
                    if A != 1:
                        continue
                    if sub == 1:
                        if p2 and p4 and p6:
                            continue
                        if p4 and p6 and p8:
                            continue
                    else:
                        if p2 and p4 and p8:
                            continue
                        if p2 and p6 and p8:
                            continue
                    to_remove.append((x, y))
            for (x, y) in to_remove:
                img[y][x] = False
            if to_remove:
                changed = True
    return img


# --------------------------------------------------------------------------
# Trazado a polilíneas
# --------------------------------------------------------------------------
def _neighbors(x: int, y: int, skeleton: List[List[bool]]) -> List[Tuple[int, int]]:
    h = len(skeleton)
    w = len(skeleton[0]) if h else 0
    out: List[Tuple[int, int]] = []
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            if dx == 0 and dy == 0:
                continue
            nx, ny = x + dx, y + dy
            if 0 <= nx < w and 0 <= ny < h and skeleton[ny][nx]:
                out.append((nx, ny))
    return out


def classify_pixels(skeleton: List[List[bool]]
                    ) -> Tuple[List[Tuple[int, int]], List[Tuple[int, int]]]:
    h = len(skeleton)
    w = len(skeleton[0]) if h else 0
    endpoints: List[Tuple[int, int]] = []
    junctions: List[Tuple[int, int]] = []
    for y in range(h):
        for x in range(w):
            if skeleton[y][x]:
                n = len(_neighbors(x, y, skeleton))
                if n == 1:
                    endpoints.append((x, y))
                elif n >= 3:
                    junctions.append((x, y))
    return endpoints, junctions


def trace_polylines(skeleton: List[List[bool]]
                    ) -> List[List[Tuple[int, int]]]:
    h = len(skeleton)
    w = len(skeleton[0]) if h else 0
    if h == 0 or w == 0:
        return []
    endpoints_list, junctions_list = classify_pixels(skeleton)
    endpoints = set(endpoints_list)
    junctions = set(junctions_list)

    visited_edges: set = set()

    def edge_key(a: Tuple[int, int], b: Tuple[int, int]):
        return frozenset((a, b))

    def trace(start: Tuple[int, int], first_step: Tuple[int, int]
              ) -> List[Tuple[int, int]]:
        path = [start, first_step]
        visited_edges.add(edge_key(start, first_step))
        prev, current = start, first_step
        while True:
            if current in endpoints or current in junctions:
                break
            candidates = [n for n in _neighbors(current[0], current[1], skeleton)
                          if n != prev and edge_key(current, n) not in visited_edges]
            if not candidates:
                break
            nxt = candidates[0]
            visited_edges.add(edge_key(current, nxt))
            path.append(nxt)
            prev, current = current, nxt
        return path

    polylines: List[List[Tuple[int, int]]] = []

    for ep in endpoints_list:
        for nb in _neighbors(ep[0], ep[1], skeleton):
            if edge_key(ep, nb) not in visited_edges:
                pl = trace(ep, nb)
                if len(pl) >= 2:
                    polylines.append(pl)

    for j in junctions_list:
        for nb in _neighbors(j[0], j[1], skeleton):
            if edge_key(j, nb) not in visited_edges:
                pl = trace(j, nb)
                if len(pl) >= 2:
                    polylines.append(pl)

    # lazos puros y píxeles aislados
    for y in range(h):
        for x in range(w):
            if skeleton[y][x]:
                nbs = _neighbors(x, y, skeleton)
                if not nbs:
                    polylines.append([(x, y)])
                    continue
                for nb in nbs:
                    if edge_key((x, y), nb) not in visited_edges:
                        pl = trace((x, y), nb)
                        if len(pl) >= 2:
                            polylines.append(pl)

    return polylines


# --------------------------------------------------------------------------
# RDP
# --------------------------------------------------------------------------
def _point_line_distance(p, a, b):
    if a == b:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    denom = dx * dx + dy * dy
    if denom == 0:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / denom
    t = max(0.0, min(1.0, t))
    px = a[0] + t * dx
    py = a[1] + t * dy
    return math.hypot(p[0] - px, p[1] - py)


def rdp(points: List[Tuple[float, float]], epsilon: float
        ) -> List[Tuple[float, float]]:
    if len(points) <= 2:
        return list(points)
    start, end = points[0], points[-1]
    max_d = -1.0
    max_i = 0
    for i in range(1, len(points) - 1):
        d = _point_line_distance(points[i], start, end)
        if d > max_d:
            max_d = d
            max_i = i
    if max_d > epsilon:
        left = rdp(points[:max_i + 1], epsilon)
        right = rdp(points[max_i:], epsilon)
        return left[:-1] + right
    return [start, end]


# --------------------------------------------------------------------------
# Métricas y variante de carácter
# --------------------------------------------------------------------------
def _estimate_inclination(points: List[Tuple[float, float]]) -> float:
    if len(points) < 2:
        return 0.0
    n = len(points)
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    sxx = sum((p[0] - mx) ** 2 for p in points) / n
    syy = sum((p[1] - my) ** 2 for p in points) / n
    sxy = sum((p[0] - mx) * (p[1] - my) for p in points) / n
    tr = sxx + syy
    det = sxx * syy - sxy * sxy
    disc = math.sqrt(max(0.0, tr * tr / 4.0 - det))
    lam1 = tr / 2.0 + disc
    if abs(sxy) > 1e-12:
        vx, vy = sxy, lam1 - sxx
    else:
        if sxx >= syy:
            vx, vy = 1.0, 0.0
        else:
            vx, vy = 0.0, 1.0
    norm = math.hypot(vx, vy)
    if norm < 1e-12:
        return 0.0
    vx /= norm; vy /= norm
    if vy < 0:
        vx, vy = -vx, -vy
    return math.degrees(math.atan2(vx, vy))


def build_char_variant(char: str, comps: List[Component],
                       baseline_y: float, x_height: float,
                       provenance: Dict[str, Any],
                       confidence: float) -> Optional[CharVariant]:
    all_pixels: List[Tuple[int, int]] = []
    for c in comps:
        all_pixels.extend(c.pixels)
    if not all_pixels:
        return None
    xs = [p[0] for p in all_pixels]
    ys = [p[1] for p in all_pixels]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs) + 1, max(ys) + 1
    w = x1 - x0; h = y1 - y0
    mask = [[False] * w for _ in range(h)]
    for (px, py) in all_pixels:
        mask[py - y0][px - x0] = True
    skel = zhang_suen_thin(mask)
    polylines = trace_polylines(skel)
    if not polylines:
        return None
    simplified = [rdp(pl, 1.0) for pl in polylines]

    xh = x_height if x_height > 0 else max(1.0, float(h))
    normalized: List[List[Tuple[float, float]]] = []
    for pl in simplified:
        norm_pl: List[Tuple[float, float]] = []
        for (px, py) in pl:
            abs_x = px + x0
            abs_y = py + y0
            nx = (abs_x - x0) / xh
            ny = (baseline_y - abs_y) / xh
            norm_pl.append((nx, ny))
        normalized.append(norm_pl)

    skel_pts: List[Tuple[float, float]] = []
    for y in range(len(skel)):
        for x in range(len(skel[0])):
            if skel[y][x]:
                skel_pts.append((x + x0, y + y0))
    inclination = _estimate_inclination(skel_pts)

    skel_len = 0.0
    for pl in polylines:
        for i in range(1, len(pl)):
            skel_len += math.hypot(pl[i][0] - pl[i - 1][0],
                                   pl[i][1] - pl[i - 1][1])
    if skel_len < 1e-6:
        thickness = float(len(all_pixels))
    else:
        thickness = len(all_pixels) / skel_len
    thickness_norm = thickness / xh

    return CharVariant(
        char=char,
        provenance=dict(provenance),
        polylines=normalized,
        width=w / xh,
        height=h / xh,
        inclination_deg=inclination,
        thickness=thickness_norm,
        confidence=confidence,
    )


# --------------------------------------------------------------------------
# Alineación componentes <-> caracteres
# --------------------------------------------------------------------------
def _cut_component_to_slice(comp: Component, sx0: int, sx1: int
                            ) -> Optional[Component]:
    pixels = [p for p in comp.pixels if sx0 <= p[0] < sx1]
    if not pixels:
        return None
    xs = [p[0] for p in pixels]
    ys = [p[1] for p in pixels]
    return Component(
        label=comp.label,
        bbox=(min(xs), min(ys), max(xs) + 1, max(ys) + 1),
        area=len(pixels),
        pixels=pixels,
    )


def align_chars_to_components(word: WordBox,
                              components_list: List[Component],
                              mask: List[List[bool]],
                              baseline_y: float, x_height: float
                              ) -> List[Tuple[str, List[Component], float]]:
    """Alinea caracteres de la transcripción con componentes de la palabra.

    Casos: igual nº -> 1 a 1 (conf 1.0); más componentes -> fusionar por
    franjas (conf 0.7-1.0); menos componentes -> cortar por mínimos de
    proyección vertical (conf 0.5).
    """
    if not word.text:
        return []
    chars = list(word.text)
    comps = [components_list[ci] for ci in word.components
             if 0 <= ci < len(components_list)]
    if not comps:
        return []
    comps.sort(key=lambda c: ((c.bbox[0] + c.bbox[2]) / 2.0,
                              (c.bbox[1] + c.bbox[3]) / 2.0))
    N = len(chars)
    x0, x1 = word.bbox[0], word.bbox[2]
    W = x1 - x0
    if W <= 0:
        return []

    if len(comps) == N:
        return [(ch, [c], 1.0) for ch, c in zip(chars, comps)]

    if len(comps) > N:
        slices = [(x0 + k * W / N, x0 + (k + 1) * W / N) for k in range(N)]
        assigned: List[List[Component]] = [[] for _ in range(N)]
        for c in comps:
            cx = (c.bbox[0] + c.bbox[2]) / 2.0
            for k, (sx0, sx1) in enumerate(slices):
                if sx0 <= cx < sx1:
                    assigned[k].append(c)
                    break
            else:
                assigned[-1].append(c)
        result: List[Tuple[str, List[Component], float]] = []
        for k, ch in enumerate(chars):
            if assigned[k]:
                conf = 1.0 if len(assigned[k]) <= 2 else 0.7
                result.append((ch, assigned[k], conf))
            else:
                result.append((ch, [], 0.0))
        return result

    # len(comps) < N: letra conectada -> cortar por mínimos de proyección
    y0, y1 = word.bbox[1], word.bbox[3]
    proj = [sum(1 for y in range(y0, y1) if mask[y][x])
            for x in range(x0, x1)]
    boundaries: List[int] = []
    for k in range(1, N):
        expected = int(k * W / N)
        window = max(2, W // (2 * N))
        lo = max(0, expected - window)
        hi = min(len(proj), expected + window + 1)
        if lo < hi:
            min_idx = min(range(lo, hi), key=lambda i: proj[i])
            boundaries.append(x0 + min_idx)
    result = []
    for k, ch in enumerate(chars):
        sx0 = x0 if k == 0 else boundaries[k - 1]
        sx1 = x1 if k == N - 1 else boundaries[k]
        sub: List[Component] = []
        for c in comps:
            cut = _cut_component_to_slice(c, sx0, sx1)
            if cut is not None and cut.area > 0:
                sub.append(cut)
        result.append((ch, sub, 0.5))
    return result


# --------------------------------------------------------------------------
# Deduplicación por chamfer
# --------------------------------------------------------------------------
def _flatten(polylines: List[List[Tuple[float, float]]]
             ) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    for pl in polylines:
        out.extend(pl)
    return out


def _chamfer(a: List[Tuple[float, float]], b: List[Tuple[float, float]]) -> float:
    if not a or not b:
        return float("inf")
    total = 0.0
    for (ax, ay) in a:
        md = float("inf")
        for (bx, by) in b:
            d = math.hypot(ax - bx, ay - by)
            if d < md:
                md = d
        total += md
    return total / len(a)


def deduplicate_variants(variants: List[CharVariant],
                         threshold: float = 0.3,
                         max_per_char: int = 5) -> List[CharVariant]:
    by_char: Dict[str, List[CharVariant]] = defaultdict(list)
    for v in variants:
        if _flatten(v.polylines):
            by_char[v.char].append(v)
    result: List[CharVariant] = []
    for ch, vs in by_char.items():
        pts_list = [_flatten(v.polylines) for v in vs]
        groups: List[Tuple[int, List[int]]] = []
        for i, pts in enumerate(pts_list):
            matched = False
            for rep_idx, members in groups:
                if _chamfer(pts, pts_list[rep_idx]) < threshold:
                    members.append(i)
                    matched = True
                    break
            if not matched:
                groups.append((i, [i]))
        selected: List[CharVariant] = []
        for rep_idx, members in groups:
            best_idx = max(members, key=lambda idx: vs[idx].confidence)
            selected.append(vs[best_idx])
        selected = selected[:max_per_char]
        result.extend(selected)
    return result


# --------------------------------------------------------------------------
# Ligaduras por bigrama
# --------------------------------------------------------------------------
def _detect_ligatures_in_word(word: WordBox,
                              components_list: List[Component]
                              ) -> List[Tuple[str, int]]:
    """Devuelve [(bigram, component_label)] con evidencia de conexión."""
    if not word.text or len(word.text) < 2:
        return []
    chars = list(word.text)
    N = len(chars)
    x0, x1 = word.bbox[0], word.bbox[2]
    W = x1 - x0
    if W <= 0:
        return []
    comps = [components_list[ci] for ci in word.components
             if 0 <= ci < len(components_list)]
    results: List[Tuple[str, int]] = []
    for k in range(N - 1):
        boundary_x = x0 + (k + 1) * W / N
        bigram = word.text[k:k + 2]
        for c in comps:
            if c.bbox[0] < boundary_x < c.bbox[2]:
                results.append((bigram, c.label))
                break
    return results


# --------------------------------------------------------------------------
# Extracción completa
# --------------------------------------------------------------------------
def extract_variants(page: SegmentedPage,
                     min_ligature_evidence: int = 2,
                     max_per_char: int = 5,
                     dedup_threshold: float = 0.3
                     ) -> VariantStore:
    variants: List[CharVariant] = []
    ligature_evidence: Dict[str, List[CharVariant]] = defaultdict(list)

    for line in page.lines:
        for word in line.words:
            if not word.text:
                continue
            prov_base = {"line": line.index, "word": word.word_index}

            # ligaduras
            for (bigram, comp_label) in _detect_ligatures_in_word(word, page.components):
                comp = page.components[comp_label]
                v = build_char_variant(
                    bigram, [comp], line.baseline_y, line.x_height,
                    prov_base, 0.8,
                )
                if v is not None:
                    ligature_evidence[bigram].append(v)

            # variantes por carácter
            aligned = align_chars_to_components(
                word, page.components, page.mask,
                line.baseline_y, line.x_height,
            )
            for idx, (ch, comps, conf) in enumerate(aligned):
                if not comps:
                    continue
                prov = dict(prov_base)
                prov["index"] = idx
                v = build_char_variant(
                    ch, comps, line.baseline_y, line.x_height, prov, conf,
                )
                if v is not None:
                    variants.append(v)

    deduped = deduplicate_variants(variants, threshold=dedup_threshold,
                                   max_per_char=max_per_char)
    by_char: Dict[str, List[CharVariant]] = defaultdict(list)
    for v in deduped:
        by_char[v.char].append(v)

    ligatures: Dict[str, LigatureInfo] = {}
    for bigram, ev_list in ligature_evidence.items():
        count = len(ev_list)
        accepted = count >= min_ligature_evidence
        confidence = min(1.0, count / max(1, min_ligature_evidence * 2))
        ligatures[bigram] = LigatureInfo(
            bigram=bigram, count=count, accepted=accepted,
            confidence=confidence, examples=ev_list,
        )

    return VariantStore(
        version="1.0",
        variants=dict(by_char),
        ligatures=ligatures,
        metadata={"total_variants": len(deduped)},
    )


# --------------------------------------------------------------------------
# JSON versionado
# --------------------------------------------------------------------------
def save_store(store: VariantStore, path: str) -> None:
    data = {
        "version": store.version,
        "variants": {ch: [asdict(v) for v in vs]
                     for ch, vs in store.variants.items()},
        "ligatures": {bg: asdict(li) for bg, li in store.ligatures.items()},
        "metadata": store.metadata,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


def load_store(path: str) -> VariantStore:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    variants: Dict[str, List[CharVariant]] = {}
    for ch, vs in data.get("variants", {}).items():
        variants[ch] = [CharVariant(**v) for v in vs]
    ligatures: Dict[str, LigatureInfo] = {}
    for bg, li in data.get("ligatures", {}).items():
        li = dict(li)
        li["examples"] = [CharVariant(**ex) for ex in li.get("examples", [])]
        ligatures[bg] = LigatureInfo(**li)
    return VariantStore(
        version=data.get("version", "1.0"),
        variants=variants,
        ligatures=ligatures,
        metadata=data.get("metadata", {}),
    )


# --------------------------------------------------------------------------
# Selección para humanizador
# --------------------------------------------------------------------------
class VariantSelector:
    """Selecciona variantes con RNG con semilla, sin repetir la inmediata,
    prefiriendo ligadura aceptada si existe para el bigrama."""

    def __init__(self, store: VariantStore, seed: int = 0,
                 prefer_ligature: bool = True):
        self.store = store
        self.rng = random.Random(seed)
        self.prefer_ligature = prefer_ligature
        self.last_variant: Optional[CharVariant] = None
        self.last_char: Optional[str] = None

    def select(self, char: str) -> Optional[CharVariant]:
        if self.prefer_ligature and self.last_char is not None:
            bigram = self.last_char + char
            lig = self.store.ligatures.get(bigram)
            if lig and lig.accepted and lig.examples:
                choice = lig.examples[self.rng.randrange(len(lig.examples))]
                self.last_char = char
                self.last_variant = None
                return choice
        variants = self.store.variants.get(char, [])
        if not variants:
            self.last_char = char
            self.last_variant = None
            return None
        if (self.last_char == char and self.last_variant is not None
                and len(variants) > 1):
            candidates = [v for v in variants if v is not self.last_variant]
            if not candidates:
                candidates = variants
        else:
            candidates = variants
        choice = candidates[self.rng.randrange(len(candidates))]
        self.last_variant = choice
        self.last_char = char
        return choice