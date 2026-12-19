"""Catálogo de fuentes, carga del JSON manuscrito y TextEngine. (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

from pathlib import Path
import dataclasses
import hashlib
import json
import math
import unicodedata
import zlib
from typing import Dict, List, Optional, Tuple

try:
    from HersheyFonts import HersheyFonts as _HF
except ImportError:
    raise ImportError("ERROR: instala HersheyFonts →  pip install hershey-fonts")

from . import config
from .jitter import HUMAN_JITTER, HumanJitterConfig, humanize_glyph_points
from .model import Segment, Stroke


FONTS: Dict[str, Dict] = {
    "sans":          {"hershey": "futural",   "desc": "Sans-serif simple  (menos trazos, rápido)"},
    "sans-medium":   {"hershey": "futuram",   "desc": "Sans-serif trazo medio"},
    "script":        {"hershey": "scripts",   "desc": "Cursiva simple  (muy pocos levantamientos)"},
    "script-bold":   {"hershey": "scriptc",   "desc": "Cursiva con serif"},
    "serif":         {"hershey": "timesr",   "desc": "Romana con serif  (estilo Times)"},
    "serif-italic":  {"hershey": "timesi",   "desc": "Romana itálica"},
    "gothic":        {"hershey": "gothiceng", "desc": "Gótica inglesa"},
    "classic":       {"hershey": "rowmans",   "desc": "Romana sans clásica"},
    "classic-bold":  {"hershey": "rowmand",   "desc": "Romana sans trazo doble"},
    "mi-letra":      {"hershey": "futural", "custom": "mi_letra.json",
                      "desc": "Mi caligrafía (vectorizada desde mis hojas)"},
}

DEFAULT_FONT = "sans"

# Exceso sobre AREA_W que se sigue recortando como antes (temblor de la pluma,
# imperceptible). Por encima, la línea entera se ajusta sin aplanar trazos.
_TOL_DERECHA_MM = 0.2
_HOLGURA_DERECHA_MM = 0.5


def list_fonts():
    print("\nTipografías disponibles (usa el nombre con --font):\n")
    w = max(len(k) for k in FONTS)
    for name, info in FONTS.items():
        print(f"  {name:<{w}}   {info['desc']}")
    print()


_CUSTOM_FONT_CACHE: Dict[Tuple[str, str], dict] = {}
_CUSTOM_ALIASES = {ord(k): v for k, v in {
    "\u201c": '"', "\u201d": '"', "\u00ab": '"', "\u00bb": '"', "\u2018": "'",
    "\u2019": "'", "\u00b4": "'", "`": "'", "\u2013": "-", "\u2014": "-",
    "\u2212": "-", "\u2010": "-", "\u2026": "...", "\u00a0": " ", "\t": " ",
}.items()}


def _load_custom_font(fname: str) -> Optional[dict]:
    p0 = Path(fname)
    cands = [p0] if p0.is_absolute() else [Path(__file__).resolve().parent / fname,
                                            Path.cwd() / fname]
    for p in cands:
        if p.is_file():
            try:
                ruta = p.resolve()
                contenido = ruta.read_bytes()
                digest = hashlib.sha256(contenido).hexdigest()
                cache_key = (str(ruta), digest)
                if cache_key in _CUSTOM_FONT_CACHE:
                    return _CUSTOM_FONT_CACHE[cache_key]
                data = json.loads(contenido.decode("utf-8"))
                if "glyphs" not in data:
                    raise ValueError("JSON sin clave 'glyphs'")
                _CUSTOM_FONT_CACHE[cache_key] = data
                return data
            except Exception as e:
                print(f"[!] No se pudo leer la fuente {p}: {e}")
    print(f"[!] No encuentro '{fname}' (junto a md2gcode.py ni en la carpeta actual).\n"
          f"    Se usa la fuente 'sans' de respaldo. Genéralo con scan_to_font.py.")
    return None


class TextEngine:
    def __init__(self, font_key: str = DEFAULT_FONT, jitter: Optional[HumanJitterConfig] = None,
                 font_path: Optional[str] = None):
        font_key = font_key if font_key in FONTS else DEFAULT_FONT
        self._hershey_name = FONTS[font_key]["hershey"]
        self._hf_cache: Dict[float, _HF] = {}
        self._space_cache: Dict[float, float] = {}
        if font_path is not None:
            self._custom: Optional[dict] = _load_custom_font(font_path)
        else:
            _cf = FONTS[font_key].get("custom")
            self._custom: Optional[dict] = _load_custom_font(_cf) if _cf else None
        self._layout_cache: Dict[Tuple[str, float, object], Tuple[list, float]] = {}
        self.jitter: HumanJitterConfig = jitter if jitter is not None else HUMAN_JITTER

    def _hf(self, cap_h: float) -> _HF:
        if cap_h not in self._hf_cache:
            hf = _HF()
            hf.load_default_font(self._hershey_name)
            hf.normalize_rendering(cap_h)
            self._hf_cache[cap_h] = hf
        return self._hf_cache[cap_h]

    def text_width(self, text: str, cap_h: float) -> float:
        if not text:
            return 0.0
        if self._custom is not None:
            _, ancho, recs = self._custom_layout(text, cap_h)
            # Un carácter sin trazos al final (p. ej. § como hueco) no deja
            # tinta, pero la pluma sí avanza: hay que contarlo.
            if recs and not recs[-1][0]:
                _, x_ult, w_ult, _ = recs[-1]
                ancho = max(ancho, x_ult + w_ult)
            return ancho
        st = list(self._hf(cap_h).strokes_for_text(text))
        if not st:
            return 0.0
        xs = [p[0] for s in st for p in s]
        return max(xs) if xs else 0.0

    def space_w(self, cap_h: float) -> float:
        if self._custom is not None:
            return (float(self._custom.get("space_w", 420)) +
                    float(self._custom.get("tracking", 140))) * cap_h / float(
                        self._custom.get("units_per_em", 1000))
        if cap_h not in self._space_cache:
            def mx(txt):
                st = list(self._hf(cap_h).strokes_for_text(txt))
                return max(p[0] for s in st for p in s) if st else 0.0
            sp = mx("x b") - mx("xb")
            self._space_cache[cap_h] = max(sp, cap_h * 0.5)
        return self._space_cache[cap_h]

    def _fallback_glyph(self, ch: str, cap_h: float, k: float):
        """Glifo para un carácter que no está en tu JSON → (trazos_mm, ancho_mm)."""
        glyphs = self._custom["glyphs"]
        nf = unicodedata.normalize("NFD", ch)
        if len(nf) == 2 and nf[1] == "\u0308" and nf[0] in glyphs:
            g = glyphs[nf[0]]
            v = g["variants"][0]
            top = max(py for st in v for _, py in st) + 120.0
            w = float(g["width"])
            dots = [[(w * 0.30, top), (w * 0.30, top - 45.0)],
                    [(w * 0.75, top), (w * 0.75, top - 45.0)]]
            return ([[(px * k, py * k) for px, py in st] for st in list(v) + dots], w * k)
        if ch in "•·":
            cx, cy, r = 60.0, float(self._custom.get("baseline", 250)) + 230.0, 50.0
            circ = [(cx + r * math.cos(2 * math.pi * i / 10), cy + r * math.sin(2 * math.pi * i / 10))
                    for i in range(11)]
            return [[(px * k, py * k) for px, py in circ]], 2 * r * k
        try:
            raw = [s for s in self._hf(cap_h).strokes_for_text(ch) if len(s) >= 2]
        except Exception:
            raw = []
        if not raw:
            return [], cap_h * 0.35
        x0 = min(p[0] for s in raw for p in s)
        x1 = max(p[0] for s in raw for p in s)
        return [[(px - x0, py) for px, py in s] for s in raw], x1 - x0

    def _custom_layout(self, text: str, cap_h: float):
        seed = getattr(self.jitter, "seed", None)
        key = (text, cap_h, seed)
        hit = self._layout_cache.get(key)
        if hit is not None:
            return hit
        cf = self._custom
        glyphs = cf["glyphs"]
        k = cap_h / float(cf.get("units_per_em", 1000))
        track = float(cf.get("tracking", 140)) * k
        space = float(cf.get("space_w", 420)) * k
        t = text.translate(_CUSTOM_ALIASES)
        strokes: list = []
        recs: list = []
        word = 0
        x, last_v = 0.0, {}
        for pos, ch in enumerate(t):
            if ch == " ":
                x += space
                word += 1
                continue
            if not ch.isprintable():
                continue
            g = glyphs.get(ch)
            if g is not None:
                variants = g["variants"]
                v = zlib.crc32(f"{seed}|{pos}|{t}".encode("utf-8")) % len(variants)
                if len(variants) > 1 and last_v.get(ch) == v:
                    v = (v + 1) % len(variants)
                last_v[ch] = v
                sts = [[(x + px * k, py * k) for px, py in st] for st in variants[v]]
                strokes.extend(sts)
                recs.append((sts, x, float(g["width"]) * k, word))
                x += float(g["width"]) * k + track
            else:
                sts, w = self._fallback_glyph(ch, cap_h, k)
                sts = [[(x + px, py) for px, py in st] for st in sts]
                strokes.extend(sts)
                recs.append((sts, x, w, word))
                x += w + track
        width = max((p[0] for s in strokes for p in s), default=0.0)
        if len(self._layout_cache) > 4000:
            self._layout_cache.clear()
        self._layout_cache[key] = (strokes, width, recs)
        return strokes, width, recs

    def _human_custom_segments(self, text: str, cap_h: float, x: float, y_top: float,
                               dx: float,
                               alto_pagina_mm: Optional[float] = None,
                               min_y_mm: Optional[float] = None) -> List[Segment]:
        # TAREA 1 / v2.3: alto_pagina_mm y min_y_mm son el alto efectivo y
        # el borde inferior EFECTIVO de la página (pueden diferir de
        # AREA_H / 0.0 si el reglado hizo crecer la página o si la última
        # línea aceptada tiene descendentes por debajo de 0.0 en Y_pagina
        # pero sigue sobre la hoja física). Por defecto AREA_H / 0.0:
        # comportamiento original intacto para llamadores sin estos kwargs.
        hi = float(alto_pagina_mm) if alto_pagina_mm is not None else float(config.AREA_H)
        lo = float(min_y_mm) if min_y_mm is not None else 0.0
        cf, jit = self._custom, self.jitter
        nat = max(0.0, float(getattr(jit, "natural", 1.0)))
        recs = self._custom_layout(text, cap_h)[2]
        width = self.text_width(text, cap_h)
        k = cap_h / float(cf.get("units_per_em", 1000))
        track = float(cf.get("tracking", 140)) * k
        space = float(cf.get("space_w", 420)) * k
        pivot = float(cf.get("baseline", 250.0)) * k
        s_ = max(0.3, cap_h / 5.0)
        u = cap_h / 9.0
        rng = jit.rng_for("linea", text, round(x, 2), round(y_top, 2))
        x_wob = rng.uniform(-1, 1) * 0.40 * u * nat
        tilt = math.tan(math.radians(rng.uniform(-1, 1) * 0.25 * nat))
        w_amp = rng.uniform(0.4, 1.0) * 0.30 * u * nat
        w_per = rng.uniform(60.0, 130.0)
        w_ph = rng.uniform(0.0, 2 * math.pi)
        line_dy = rng.uniform(-1, 1) * 0.20 * u * nat
        line_sz = 1.0 + rng.uniform(-1, 1) * 0.02 * nat
        extra, cur_word, word_dy = 0.0, -1, 0.0
        placed = []
        for sts, gx, gw, widx in recs:
            if widx != cur_word:
                if cur_word >= 0:
                    extra += rng.uniform(-1, 1) * 0.20 * nat * space
                cur_word = widx
                word_dy = rng.uniform(-1, 1) * 0.15 * u * nat
            else:
                extra += rng.uniform(-1, 1) * 0.12 * nat * track
            dy = word_dy + rng.uniform(-1, 1) * jit.baseline_amp * s_
            sz = line_sz * (1.0 + rng.uniform(-1, 1) * jit.size_jitter)
            sh = math.tan(math.radians(rng.uniform(-1, 1) * jit.slant_jitter))
            placed.append((sts, gx, gx + extra, gw, dy, sz, sh))
        end = max((nx + gw for _, _, nx, gw, _, _, _ in placed), default=0.0)
        comp = min(1.0, width / end) if end > 0 and width > 0 else 1.0
        if getattr(self, "_scfg", None) is None:
            self._scfg = dataclasses.replace(jit, baseline_amp=0.0, slant_jitter=0.0,
                                             size_jitter=0.0)
        trazos: List[Stroke] = []
        for sts, gx, nx, gw, dy, sz, sh in placed:
            nx *= comp
            for st in sts:
                if len(st) < 2:
                    continue
                pts = []
                for px, py in st:
                    rx, ry = px - gx, py - pivot
                    xx = nx + (rx + ry * sh) * sz
                    yy = pivot + ry * sz + dy
                    yy += tilt * xx + w_amp * math.sin(2 * math.pi * xx / w_per + w_ph) + line_dy
                    # TAREA 1 / v2.3: clamp vertical contra el alto EFECTIVO
                    # (hi) y el borde inferior EFECTIVO (lo), no contra
                    # AREA_H / 0.0. Sin crecimiento ni descendentes, hi==AREA_H
                    # y lo==0.0 (idéntico a antes).
                    pts.append((x + dx + xx + x_wob,
                                config._clamp(y_top - cap_h + yy, lo, hi)))
                trazos.append(pts)
        out: List[Segment] = []
        for idx, pts in enumerate(self._ajustar_derecha(trazos, x + dx)):
            pts = humanize_glyph_points(pts, self._scfg, cap_h,
                                        char_salt=(text, round(x + dx, 2), round(y_top, 2), idx),
                                        y_min=lo, y_max=hi)
            out.append(Segment(pts))
        return out

    @staticmethod
    def _ajustar_derecha(trazos: List[Stroke], ancla: float) -> List[Stroke]:
        """Mantiene la línea dentro de [0, AREA_W].

        Si algún punto se pasa de forma visible, comprime la línea ENTERA
        desde su inicio (conserva la forma) en lugar de amontonar los puntos
        sobrantes en una raya vertical. Si cabe, no cambia nada.
        """
        max_x = max((p[0] for t in trazos for p in t), default=0.0)
        factor = 1.0
        destino = config.AREA_W - _HOLGURA_DERECHA_MM
        if max_x > config.AREA_W + _TOL_DERECHA_MM and ancla < destino:
            factor = (destino - ancla) / (max_x - ancla)
        out = []
        for t in trazos:
            if factor != 1.0:
                t = [(ancla + (px - ancla) * factor, py) for px, py in t]
            out.append([(config._clamp(px, 0.0, config.AREA_W), py) for px, py in t])
        return out

    def line_h(self, cap_h: float) -> float:
        return cap_h * (1.0 + config.LINE_GAP_RATIO)

    def wrap(self, words: List[str], max_w: float, cap_h: float) -> List[List[str]]:
        if not words:
            return []
        sp    = self.space_w(cap_h)
        limite = max_w + 0.1
        lines: List[List[str]] = []
        cur:   List[str]       = []
        cur_w  = 0.0
        for word in words:
            w = self.text_width(word, cap_h)
            if w > limite:
                # Palabra más ancha que la línea: partirla antes de dibujar.
                if cur:
                    lines.append(cur)
                partes = [""]
                for ch in word:
                    if partes[-1] and self.text_width(partes[-1] + ch, cap_h) > limite:
                        partes.append(ch)
                    else:
                        partes[-1] += ch
                lines.extend([p] for p in partes[:-1])
                cur, cur_w = [partes[-1]], self.text_width(partes[-1], cap_h)
                continue
            if not cur:
                cur, cur_w = [word], w
            else:
                needed = sp + w
                # Se comprueba además la cadena exacta que se va a dibujar:
                # la suma por palabras puede quedarse corta.
                if (cur_w + needed > limite
                        or self.text_width(" ".join(cur + [word]), cap_h) > limite):
                    lines.append(cur)
                    cur, cur_w = [word], w
                else:
                    cur.append(word)
                    cur_w += needed
        if cur:
            lines.append(cur)
        return lines

    def segments(
        self,
        text: str,
        cap_h: float,
        x: float,
        y_top: float,
        align: str = "left",
        cell_w: float = 0.0,
        alto_pagina_mm: Optional[float] = None,
        min_y_mm: Optional[float] = None,
    ) -> List[Segment]:
        # TAREA 1 / v2.3: alto_pagina_mm y min_y_mm son el alto y el borde
        # inferior EFECTIVOS de la página. Por defecto AREA_H / 0.0:
        # comportamiento original intacto para llamadores sin estos kwargs.
        hi = float(alto_pagina_mm) if alto_pagina_mm is not None else float(config.AREA_H)
        lo = float(min_y_mm) if min_y_mm is not None else 0.0
        if not text.strip():
            return []
        tw = self.text_width(text, cap_h)
        dx = 0.0
        if cell_w > 0:
            if align == "center":
                dx = max(0.0, (cell_w - tw) / 2)
            elif align == "right":
                dx = max(0.0, cell_w - tw)
        if self._custom is not None:
            if self.jitter.enabled:
                return self._human_custom_segments(text, cap_h, x, y_top, dx,
                                                   alto_pagina_mm=hi, min_y_mm=lo)
            raw = self._custom_layout(text, cap_h)[0]
        else:
            raw = list(self._hf(cap_h).strokes_for_text(text))
        visibles = [(i, s) for i, s in enumerate(raw) if len(s) >= 2]
        ajustados = self._ajustar_derecha(
            [[(x + dx + hx, hy) for hx, hy in s] for _, s in visibles], x + dx)
        out: List[Segment] = []
        for (stroke_idx, _), stroke in zip(visibles, ajustados):
            # TAREA 1 / v2.3: clamp vertical contra hi/lo (alto y borde
            # inferior EFECTIVOS), no contra AREA_H / 0.0. Sin crecimiento
            # ni descendentes, hi==AREA_H y lo==0.0 (idéntico a antes).
            pts: Stroke = [
                (px, config._clamp(y_top - cap_h + hy, lo, hi))
                for px, hy in stroke
            ]
            if self.jitter.enabled:
                pts = humanize_glyph_points(
                    pts, self.jitter, cap_h,
                    char_salt=(text, round(x + dx, 2), round(y_top, 2), stroke_idx),
                    y_min=lo, y_max=hi,
                )
            out.append(Segment(pts))
        return out