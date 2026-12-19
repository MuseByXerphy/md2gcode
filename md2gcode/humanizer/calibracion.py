"""Calibración desde escaneos limpios.

La rejilla de 1 cm y el margen rojo de 2 cm son referencias externas:
no se detectan en la imagen. La escala viene del DPI declarado.
"""
from pathlib import Path
import numpy as np
from PIL import Image

DEFAULTS = {
    "dpi": 300.0,
    "page_mm": [210.0, 297.0],
    "margin_mm": 20.0,
    "grid_mm": 10.0,
    "ink_threshold": 0.75,
}

def load_gray(path, dpi_override=None):
    """Devuelve (gray float32 0..1, dpi)."""
    with Image.open(path) as im:
        dpi = dpi_override
        if dpi is None:
            raw = im.info.get("dpi", DEFAULTS["dpi"])
            dpi = raw[0] if isinstance(raw, tuple) else raw
        gray = np.asarray(im.convert("L"), dtype=np.float32) / 255.0
    return gray, float(dpi or DEFAULTS["dpi"])

def ink_mask(gray, threshold=DEFAULTS["ink_threshold"]):
    return gray < threshold

def _downscale_gray(gray, max_w=500):
    h, w = gray.shape
    if w <= max_w:
        return gray, 1.0
    s = max_w / w
    im = Image.fromarray((np.clip(gray, 0, 1) * 255).astype(np.uint8))
    im = im.resize((max_w, max(1, round(h * s))), Image.BILINEAR)
    return np.asarray(im, dtype=np.float32) / 255.0, 1.0 / s

def _rotate_gray(gray, angle_deg):
    im = Image.fromarray((np.clip(gray, 0, 1) * 255).astype(np.uint8))
    im = im.rotate(angle_deg, resample=Image.BILINEAR, fillcolor=255)
    return np.asarray(im, dtype=np.float32) / 255.0

def deskew_angle(gray, max_deg=5.0):
    """Ángulo de corrección que maximiza la varianza de proyección horizontal."""
    small, _ = _downscale_gray(gray)
    def score(a):
        return float(np.var(ink_mask(_rotate_gray(small, a)).sum(axis=1)))
    coarse = np.arange(-max_deg, max_deg + 0.001, 0.5)
    best = float(max(coarse, key=score))
    fine = np.arange(best - 0.5, best + 0.501, 0.1)
    return float(max(fine, key=score))

def _runs(mask):
    out = []
    for row in mask:
        d = np.diff(np.concatenate(([0], row.astype(np.int8), [0])))
        starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
        out.extend((ends - starts).tolist())
    return np.asarray(out, dtype=float)

def baseline_rows(mask, min_gap_px):
    """Picos de proyección horizontal: aproximación a renglones/líneas base."""
    proj = mask.sum(axis=1).astype(float)
    smooth = np.convolve(proj, np.ones(5) / 5.0, mode="same")
    if smooth.max() <= 0:
        return np.array([], dtype=int), proj
    cand = [i for i in range(1, len(smooth) - 1)
            if smooth[i] >= smooth[i - 1] and smooth[i] >= smooth[i + 1]
            and smooth[i] > 0.20 * smooth.max()]
    chosen = []
    for i in sorted(cand, key=lambda j: smooth[j], reverse=True):
        if all(abs(i - j) >= min_gap_px for j in chosen):
            chosen.append(i)
    return np.array(sorted(chosen), dtype=int), proj

def _slant_correction_deg(mask):
    """Corrección de inclinación de trazos por búsqueda de cizalla."""
    small, _ = _downscale_gray(mask.astype(np.float32))
    y, x = np.nonzero(small > 0.5)
    if len(x) < 50:
        return 0.0
    if len(x) > 80000:
        idx = np.linspace(0, len(x) - 1, 80000).astype(int)
        y, x = y[idx], x[idx]
    yc = np.median(y)
    def score(a):
        xs = np.rint(x + np.tan(np.radians(a)) * (y - yc)).astype(int)
        xs -= xs.min()
        counts = np.bincount(xs).astype(float)
        return float(np.sum(counts * counts))
    coarse = np.arange(-20, 20.001, 2.0)
    best = float(max(coarse, key=score))
    fine = np.arange(best - 2, best + 2.001, 0.5)
    return float(max(fine, key=score))

def _components(mask, dpi, max_w=500, min_area=3):
    """Componentes conectados 4-vecinos sobre máscara reducida."""
    h, w = mask.shape
    factor = 1.0
    small = mask
    if w > max_w:
        s = max_w / w
        im = Image.fromarray((mask.astype(np.uint8) * 255))
        im = im.resize((max_w, max(1, round(h * s))), Image.NEAREST)
        small = np.asarray(im) > 127
        factor = 1.0 / s
    px_mm = 25.4 / float(dpi) * factor
    hh, ww = small.shape
    visited = np.zeros_like(small, dtype=bool)
    boxes = []
    for y0 in range(hh):
        for x0 in range(ww):
            if not small[y0, x0] or visited[y0, x0]:
                continue
            stack, visited[y0, x0] = [(y0, x0)], True
            miny = maxy = y0; minx = maxx = x0; n = 0
            while stack:
                cy, cx = stack.pop(); n += 1
                miny, maxy = min(miny, cy), max(maxy, cy)
                minx, maxx = min(minx, cx), max(maxx, cx)
                for ny, nx in ((cy+1,cx),(cy-1,cx),(cy,cx+1),(cy,cx-1)):
                    if 0 <= ny < hh and 0 <= nx < ww and small[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        stack.append((ny, nx))
            if n >= min_area:
                boxes.append({
                    "x0": minx * px_mm, "x1": (maxx + 1) * px_mm,
                    "y0": miny * px_mm, "y1": (maxy + 1) * px_mm,
                    "w": (maxx - minx + 1) * px_mm,
                    "h": (maxy - miny + 1) * px_mm,
                    "area_px_small": n,
                })
    return boxes

def _component_metrics(mask, dpi, baselines_mm, spacing_mm):
    boxes = _components(mask, dpi)
    if not boxes:
        return {"n_components": 0, "component_w_mm": 0.0, "component_h_mm": 0.0,
                "component_h_p75_mm": 0.0, "letter_gap_mm": 0.0,
                "word_gap_mm": 0.0, "ligature_ratio": 0.0,
                "component_method": "cc_downscaled_approx"}
    ws = np.array([b["w"] for b in boxes]); hs = np.array([b["h"] for b in boxes])
    med_w = float(np.median(ws))
    gaps = []
    tol = max(3.0, spacing_mm * 0.45) if spacing_mm else 6.0
    for base in baselines_mm:
        row = sorted([b for b in boxes if abs(b["y1"] - base) <= tol],
                     key=lambda b: b["x0"])
        for a, b in zip(row, row[1:]):
            gap = b["x0"] - a["x1"]
            if 0 <= gap <= 15.0:
                gaps.append(gap)
    gaps = np.asarray(gaps, dtype=float)
    return {
        "n_components": int(len(boxes)),
        "component_w_mm": med_w,
        "component_h_mm": float(np.median(hs)),
        "component_h_p75_mm": float(np.percentile(hs, 75)),
        "letter_gap_mm": float(np.median(gaps)) if gaps.size else 0.0,
        "word_gap_mm": float(np.percentile(gaps, 75)) if gaps.size else 0.0,
        # Heurística inicial: componentes mucho más anchos que la mediana.
        "ligature_ratio": float(np.mean(ws > 2.0 * med_w)) if med_w else 0.0,
        "component_method": "cc_downscaled_approx",
    }

def measure_scan(gray, dpi, page_parity="odd",
                 margin_mm=20.0, grid_mm=10.0):
    if page_parity not in ("odd", "even"):
        raise ValueError("page_parity debe ser 'odd' o 'even'")
    px_mm = 25.4 / float(dpi)
    angle = deskew_angle(gray)
    mask = ink_mask(_rotate_gray(gray, angle))
    rows, cols = np.where(mask.any(axis=1))[0], np.where(mask.any(axis=0))[0]
    if not rows.size or not cols.size:
        raise ValueError("escaneo sin tinta detectable")
    ink_bbox_mm = [float((cols.max() - cols.min() + 1) * px_mm),
                   float((rows.max() - rows.min() + 1) * px_mm)]
    # Separación mínima heurística de renglón; no usa la rejilla como imagen.
    min_gap = max(8, int(6.0 * dpi / 25.4))
    peaks, _ = baseline_rows(mask, min_gap)
    baselines_mm = peaks.astype(float) * px_mm
    spacing = float(np.mean(np.diff(baselines_mm))) if len(baselines_mm) > 1 else 0.0
    h_runs, v_runs = _runs(mask), _runs(mask.T)
    thickness = min(np.median(h_runs), np.median(v_runs)) * px_mm if h_runs.size and v_runs.size else 0.0
    comp = _component_metrics(mask, dpi, baselines_mm, spacing)
    return {
        "size_mm": [comp["component_w_mm"], comp["component_h_mm"]],
        "ink_bbox_mm": ink_bbox_mm,
        "skew_deg": float(angle),
        "slant_correction_deg": _slant_correction_deg(mask),
        "n_baselines": int(len(baselines_mm)),
        "baselines_mm": [float(x) for x in baselines_mm],
        "baseline_mm": float(np.mean(baselines_mm)) if baselines_mm.size else 0.0,
        "baseline_std_mm": float(np.std(np.diff(baselines_mm))) if len(baselines_mm) > 2 else 0.0,
        "line_spacing_mm": spacing,
        "thickness_mm": float(thickness),  # métrica; no actuador de presión
        **comp,
        "margin_meta": {
            "page_parity": page_parity,
            "margin_mm": float(margin_mm),
            "margin_left_mm": float(margin_mm) if page_parity == "odd" else 0.0,
            "margin_right_mm": float(margin_mm) if page_parity == "even" else 0.0,
            "grid_mm": float(grid_mm),
            "detected_from_image": False,
        },
    }

import warnings as _warnings

def detectar_tinta_negra(src, fraccion_inferior=0.15, r_max=100, sat_max=60, gris_max=100):
    """DeepSeek 2026-12-19: mascara tinta negra excluyendo rejilla cian/margen rojo/cruces magenta."""
    if isinstance(src, (str, Path)):
        img = Image.open(src)
    elif isinstance(src, np.ndarray):
        img = Image.fromarray(src)
    else:
        img = src
    meta = {"modo": None, "aviso": None}
    if img.mode in {"L", "I", "LA", "1", "I;16", "F"}:
        _warnings.warn("Escaneo en grises: rejilla cian no excluida", UserWarning)
        meta.update(modo="gris_fallback", aviso="rejilla cian no excluida")
        mask = np.asarray(img.convert("L")) < gris_max
    else:
        rgb = np.asarray(img if img.mode == "RGB" else img.convert("RGB")).astype(np.int16)
        sat = rgb.max(axis=2) - rgb.min(axis=2)
        if np.mean(sat > 25) < 0.0005:
            _warnings.warn("Canales RGB casi iguales: rejilla cian no excluida", UserWarning)
            meta.update(modo="gris_fallback", aviso="rejilla cian no excluida")
            mask = rgb.mean(axis=2) < gris_max
        else:
            mask = (rgb[..., 0] < r_max) & (sat < sat_max)
            meta["modo"] = "rgb"
    if fraccion_inferior > 0:
        mask[int(mask.shape[0] * (1 - fraccion_inferior)):, :] = False
    return mask, meta
