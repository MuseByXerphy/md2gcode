"""Estado página/renglón/letra con OU discreto = AR(1).

Sin control de presión: pressure siempre False en el plan.
double_pass es opcional y viene desactivado.
"""
import math
import random

class OU:
    def __init__(self, mean, sigma, tau, rng):
        self.mean, self.sigma = float(mean), abs(float(sigma))
        self.tau = max(1e-6, float(tau)); self.rng = rng; self.x = self.mean
        self.a = math.exp(-1.0 / self.tau)
        self.b = math.sqrt(max(0.0, 1.0 - self.a * self.a))
    def next(self):
        self.x = (self.mean + self.a * (self.x - self.mean)
                  + self.sigma * self.b * self.rng.gauss(0.0, 1.0))
        return self.x
    def reset(self, rng):
        self.rng, self.x = rng, self.mean

def _cap(value, default, cap):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    return min(abs(v), cap) if v else default

class HumanizerEngine:
    def __init__(self, perfil=None, glyphs=None, seed=0, double_pass=False):
        self.perfil = perfil or {}
        self.seed = int(seed)
        self.double_pass = bool(double_pass)
        raw = glyphs
        if raw is None:
            raw = self.perfil.get("glifos") or self.perfil.get("variantes") or {}
        if isinstance(raw, dict):
            raw = raw.get("glifos") or raw.get("variantes") or raw
        self.glyphs = raw if isinstance(raw, dict) else {}

        m = self.perfil.get("medias", {}) or {}
        d = self.perfil.get("desviaciones", {}) or {}
        spacing_mean = float(m.get("line_spacing_mm") or 10.0)
        spacing_sigma = _cap(d.get("line_spacing_mm"), 0.35, 1.0)
        tilt_sigma = _cap(d.get("skew_deg"), 0.25, 1.0)
        slant_sigma = _cap(d.get("slant_correction_deg"), 0.6, 2.0)
        baseline_sigma = _cap(d.get("baseline_std_mm"), 0.25, 0.8)
        rng = random.Random(self.seed)

        self.page_scale = OU(1.0, 0.015, 10, rng)
        self.page_tilt = OU(0.0, tilt_sigma, 8, rng)
        self.page_baseline = OU(0.0, baseline_sigma, 8, rng)
        self.page_spacing = OU(spacing_mean, spacing_sigma, 10, rng)

        self.line_scale = OU(1.0, 0.02, 5, rng)
        self.line_tilt = OU(0.0, tilt_sigma, 4, rng)
        self.line_baseline = OU(0.0, baseline_sigma, 4, rng)
        self.line_spacing = OU(spacing_mean, spacing_sigma, 5, rng)

        self.letter_scale = OU(1.0, 0.025, 3, rng)
        self.letter_tilt = OU(0.0, slant_sigma, 2, rng)
        self.letter_baseline = OU(0.0, 0.15, 2, rng)
        self.letter_advance = OU(1.0, 0.035, 3, rng)

        self._ous = [self.page_scale, self.page_tilt, self.page_baseline,
                     self.page_spacing, self.line_scale, self.line_tilt,
                     self.line_baseline, self.line_spacing, self.letter_scale,
                     self.letter_tilt, self.letter_baseline, self.letter_advance]
        self._last_variant_id = {}
        self._reset(self.seed)

    def _reset(self, seed):
        self.seed = int(seed)
        self.rng = random.Random(self.seed)
        for ou in self._ous:
            ou.reset(self.rng)
        self._last_variant_id = {}

    def _variants_for(self, ch):
        v = self.glyphs.get(ch)
        if isinstance(v, dict):
            v = v.get("variantes") or v.get("variants") or list(v.values())
        if not isinstance(v, list):
            return []
        out = []
        for i, item in enumerate(v):
            if isinstance(item, dict):
                item = dict(item)
                item.setdefault("id", i)
            else:
                item = {"id": i, "data": item}
            out.append(item)
        return out

    def pick_variant(self, ch, prev_ch=None, next_ch=None):
        variants = self._variants_for(ch)
        if not variants:
            return None
        last = self._last_variant_id.get(ch)
        cands = [v for v in variants if v.get("id") != last] or variants
        weights = []
        for v in cands:
            w = float(v.get("weight", v.get("peso", 1.0)) or 1.0)
            for key, ctx in (("prev", prev_ch), ("ctx_prev", prev_ch),
                             ("next", next_ch), ("ctx_next", next_ch)):
                if ctx is not None and v.get(key) is not None:
                    w *= 1.6 if v.get(key) == ctx else 0.7
            weights.append(max(1e-9, w))
        chosen = self.rng.choices(cands, weights=weights, k=1)[0]
        self._last_variant_id[ch] = chosen.get("id")
        return chosen

    def page_plan(self, text_or_lines, seed=None, page_number=1):
        if seed is not None:
            self._reset(seed)
        lines = (text_or_lines.splitlines()
                 if isinstance(text_or_lines, str) else list(text_or_lines))
        page = {
            "page_number": int(page_number),
            "parity": "odd" if int(page_number) % 2 else "even",
            "seed": self.seed,
            "scale": self.page_scale.next(),
            "tilt_deg": self.page_tilt.next(),
            "baseline_dy_mm": self.page_baseline.next(),
            "line_spacing_mm": self.page_spacing.next(),
            "pressure": False,
            "double_pass": self.double_pass,
        }
        out_lines = []
        for i, line in enumerate(lines):
            line_state = {
                "index": i, "text": line,
                "scale": self.line_scale.next(),
                "tilt_deg": self.line_tilt.next(),
                "baseline_dy_mm": self.line_baseline.next(),
                "line_spacing_mm": self.line_spacing.next(),
                "letters": [],
            }
            for j, ch in enumerate(line):
                prev_ch = line[j - 1] if j else None
                next_ch = line[j + 1] if j + 1 < len(line) else None
                variant = self.pick_variant(ch, prev_ch, next_ch)
                scale = self.letter_scale.next()
                tilt = self.letter_tilt.next()
                dy = self.letter_baseline.next()
                line_state["letters"].append({
                    "char": ch,
                    "variant": variant,
                    "variant_id": variant.get("id") if variant else None,
                    "scale": scale,
                    "effective_scale": page["scale"] * line_state["scale"] * scale,
                    "tilt_deg": tilt,
                    "effective_tilt_deg": page["tilt_deg"] + line_state["tilt_deg"] + tilt,
                    "baseline_dy_mm": dy,
                    "effective_baseline_dy_mm": (
                        page["baseline_dy_mm"] + line_state["baseline_dy_mm"] + dy),
                    "advance_factor": self.letter_advance.next(),
                    "pressure": False,
                    "double_pass": self.double_pass,
                })
            out_lines.append(line_state)
        return {"page": page, "lines": out_lines}
