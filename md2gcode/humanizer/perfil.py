import json
from pathlib import Path
import numpy as np

_NUM_KEYS = [
    "skew_deg", "slant_correction_deg", "baseline_mm", "baseline_std_mm",
    "line_spacing_mm", "thickness_mm", "ligature_ratio",
    "component_w_mm", "component_h_mm", "component_h_p75_mm",
    "letter_gap_mm", "word_gap_mm", "n_components", "n_baselines",
]

def summarize(records, meta):
    medias, desviaciones = {}, {}
    for k in _NUM_KEYS:
        vals = np.array([float(r.get(k, 0.0)) for r in records], dtype=float)
        medias[k] = float(vals.mean()) if vals.size else 0.0
        desviaciones[k] = float(vals.std()) if vals.size else 0.0
    margin_by_parity = {}
    for r in records:
        mm = r.get("margin_meta") or {}
        p = mm.get("page_parity")
        if p and p not in margin_by_parity:
            margin_by_parity[p] = {**mm, "detected_from_image": False}
    return {
        "version": 2,
        "metadatos": meta,
        "medias": medias,
        "desviaciones": desviaciones,
        "margin_by_parity": margin_by_parity,
        "n_scans": len(records),
        "records": records,
    }

def save(perfil, path):
    Path(path).write_text(json.dumps(perfil, indent=2, ensure_ascii=False),
                          encoding="utf-8")

def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))
