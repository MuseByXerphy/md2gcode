"""md2gcode/ecuaciones.py — Compositor de ecuaciones con glifos del usuario.

Orden del usuario 2026-12-14 (regla v2):
  - Las fórmulas se dibujan con los glifos del usuario cuando hay fuente
    personalizada (eng._custom).
  - Fracciones (barra), exponentes/subíndices (escalados y desplazados),
    raíces (signo) e integral/símbolos.
  - Si la fuente es PERSONALIZADA y falta un glifo —incluidos los
    estructurales '─' y '√'— se registra en `Caja.faltantes` y NO se dibuja
    geometría sustituta.
  - Si la fuente es Hershey (eng._custom is None, p. ej. TextEngine("sans")),
    no hay "faltantes" que pedir: se dibuja con los trazos de Hershey y,
    para barra/radical, con geometría vectorial propia (comportamiento
    previo a v2 que las pruebas existentes esperan).
  - Sin matplotlib para la letra.

El parser reconoce:
  - letras, dígitos, operadores + - = ( ) [ ] , . / | < > ! ? : ;
  - \\frac{a}{b}   → barra (glifo '─' en fuente personalizada; geometría en Hershey)
  - \\sqrt{x}, \\sqrt[n]{x} → signo (glifo '√' en fuente personalizada; geometría en Hershey)
  - a^{b}, a_{b}   → escala 0.7 y desplazamiento
  - \\pi, \\alpha... → griega Unicode
  - \\int → glifo '∫'; \\sum, \\pm, ... → su símbolo Unicode
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from . import config
from .model import Segment
from .faltantes import CLAVE_BARRA_FRACCION, CLAVE_RAIZ


# ── cajas ────────────────────────────────────────────────────────────────────

@dataclass
class Caja:
    """Caja de composición. Línea base en y=0, origen en esquina inf. izq."""
    ancho: float
    alto: float
    linea_base: float
    ascendentes: float
    descendentes: float
    segmentos: List[Segment] = field(default_factory=list)
    faltantes: List[str] = field(default_factory=list)

    @property
    def alto_total(self) -> float:
        return self.ascendentes + self.descendentes


def _trasladar(segs: List[Segment], dx: float, dy: float) -> List[Segment]:
    if dx == 0.0 and dy == 0.0:
        return list(segs)
    return [Segment([(x + dx, y + dy) for x, y in s.pts]) for s in segs]


def _bbox_de(segs: List[Segment]) -> Tuple[float, float, float, float]:
    xs: List[float] = []
    ys: List[float] = []
    for s in segs:
        for x, y in s.pts:
            xs.append(x)
            ys.append(y)
    if not xs:
        return (0.0, 0.0, 0.0, 0.0)
    return (min(xs), min(ys), max(xs), max(ys))


def _caja_desde_segs(segs: List[Segment], ancho: float,
                     linea_base_local: float = 0.0) -> Caja:
    if not segs:
        return Caja(ancho=ancho, alto=0.0, linea_base=linea_base_local,
                    ascendentes=0.0, descendentes=0.0, segmentos=[])
    xmin, ymin, xmax, ymax = _bbox_de(segs)
    dx = -xmin
    dy = -linea_base_local
    segs_n = _trasladar(segs, dx, dy)
    _, ymin_n, _, ymax_n = _bbox_de(segs_n)
    return Caja(
        ancho=float(ancho if ancho > 0 else (xmax - xmin)),
        alto=float(ymax_n - ymin_n),
        linea_base=0.0,
        ascendentes=float(max(0.0, ymax_n)),
        descendentes=float(max(0.0, -ymin_n)),
        segmentos=segs_n,
    )


# ── detección de fuente personalizada ────────────────────────────────────────

def _tiene_fuente_personalizada(eng) -> bool:
    return getattr(eng, "_custom", None) is not None


# ── glifos ───────────────────────────────────────────────────────────────────

def _glifo_caja(eng, ch: str, cap_h: float) -> Optional[Caja]:
    """Caja de un carácter usando el motor `eng`.

    - Fuente personalizada: busca en `glyphs` (con alias/diéresis). Si no
      está → None (el llamador lo registra como faltante). NO usa matplotlib.
    - Fuente Hershey (eng._custom is None): usa `eng.segments` directamente
      (traza con Hershey). Si no produce segmentos → None, pero NO es un
      faltante (Hershey no tiene JSON que completar).
    """
    if not ch:
        return None
    if ch.isspace():
        w = eng.space_w(cap_h) if ch == " " else 0.0
        return Caja(ancho=w, alto=0.0, linea_base=0.0,
                    ascendentes=0.0, descendentes=0.0, segmentos=[])

    cf = getattr(eng, "_custom", None)
    if cf is None:
        # Hershey: dibuja con eng.segments.
        try:
            segs = eng.segments(ch, cap_h, 0.0, cap_h)
        except Exception:
            segs = []
        if not segs:
            return None
        try:
            w = eng.text_width(ch, cap_h)
        except Exception:
            xs = [x for s in segs for x, _ in s.pts]
            w = (max(xs) - min(xs)) if xs else cap_h * 0.5
        return _caja_desde_segs(segs, ancho=max(w, 0.0), linea_base_local=0.0)

    # Fuente personalizada: solo glifos del usuario.
    glyphs = cf.get("glyphs", {})
    try:
        from .fonts import _CUSTOM_ALIASES
        if ord(ch) in _CUSTOM_ALIASES:
            ch = _CUSTOM_ALIASES[ord(ch)]
    except Exception:
        pass
    import unicodedata
    nf = unicodedata.normalize("NFD", ch)
    if len(nf) == 2 and nf[1] == "\u0308" and nf[0] in glyphs:
        try:
            segs = eng.segments(ch, cap_h, 0.0, cap_h)
        except Exception:
            return None
        if not segs:
            return None
        w = eng.text_width(ch, cap_h)
        return _caja_desde_segs(segs, ancho=max(w, 0.0), linea_base_local=0.0)
    if ch not in glyphs:
        return None
    try:
        segs = eng.segments(ch, cap_h, 0.0, cap_h)
    except Exception:
        return None
    if not segs:
        return None
    w = eng.text_width(ch, cap_h)
    return _caja_desde_segs(segs, ancho=max(w, 0.0), linea_base_local=0.0)


def _caja_faltante(ch: str) -> Caja:
    return Caja(ancho=0.0, alto=0.0, linea_base=0.0,
                ascendentes=0.0, descendentes=0.0,
                segmentos=[], faltantes=[ch])


# ── geometría propia (solo para Hershey / barra y radical) ───────────────────

def _barra_geometrica(ancho: float, y: float, grosor: float) -> List[Segment]:
    """Barra horizontal geométrica (2 puntos). Usada solo con Hershey."""
    return [Segment([(0.0, y), (ancho, y)])]


def _signo_radical_geometrico(ancho_signo: float, y0: float, y1: float,
                              ancho_total: float) -> List[Segment]:
    """Signo de raíz geométrico: bajada, subida, barra superior. Hershey."""
    alto = y1 - y0
    return [Segment([
        (0.0, y0 + alto * 0.35),
        (ancho_signo * 0.35, y0),
        (ancho_signo, y1),
        (ancho_total, y1),
    ])]


# ── parser mínimo ────────────────────────────────────────────────────────────

_TOKEN_RE = re.compile(
    r"\\frac|\\sqrt|\\int|\\[A-Za-z]+|\^|_|\{|\}|[A-Za-z0-9+\-=()\[\],./|<>!?:;]|\s+"
)

_GRIEGAS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ",
    "epsilon": "ε", "theta": "θ", "lambda": "λ", "mu": "μ",
    "pi": "π", "sigma": "σ", "phi": "φ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ",
    "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Omega": "Ω",
}
_SIMBOLOS_MACRO = {
    "int": "∫", "sum": "∑", "prod": "∏", "infty": "∞",
    "pm": "±", "mp": "∓", "times": "×", "div": "÷",
    "leq": "≤", "geq": "≥", "neq": "≠", "approx": "≈",
    "to": "→", "rightarrow": "→", "leftarrow": "←",
    "cdot": "·", "ldots": "…", "dots": "…",
}
_MACROS_ESTRUCTURA = {
    "left", "right", "mathrm", "mathbf", "mathit", "text", "operatorname",
    "displaystyle", "textstyle", "limits", "nolimits", "quad", "qquad",
}


def _tokenizar(expr: str) -> List[str]:
    return _TOKEN_RE.findall(expr)


class _Parser:
    def __init__(self, tokens: List[str], eng, cap_h: float):
        self.toks = [t for t in tokens if not t.isspace()]
        self.i = 0
        self.eng = eng
        self.cap_h = cap_h

    def _peek(self) -> Optional[str]:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def _next(self) -> Optional[str]:
        t = self._peek()
        if t is not None:
            self.i += 1
        return t

    def _leer_grupo(self) -> Optional[str]:
        if self._peek() == "{":
            self._next()
            prof = 1
            out: List[str] = []
            while self.i < len(self.toks) and prof > 0:
                t = self._next()
                if t == "{":
                    prof += 1
                    out.append(t)
                elif t == "}":
                    prof -= 1
                    if prof > 0:
                        out.append(t)
                else:
                    out.append(t)
            return "".join(out)
        return self._next()

    def parse(self) -> Optional[Caja]:
        return self._secuencia()

    def _secuencia(self) -> Caja:
        piezas: List[Caja] = []
        while self.i < len(self.toks):
            t = self._peek()
            if t in ("}",):
                break
            atomo = self._atomo()
            if atomo is None:
                break
            while self._peek() in ("^", "_"):
                op = self._next()
                arg = self._leer_grupo()
                if arg is None:
                    break
                sub = self._subcaja(arg)
                atomo = _aplicar_script(atomo, sub, op == "^", self.cap_h)
            piezas.append(atomo)
        return _concatenar(piezas)

    def _subcaja(self, texto: str) -> Caja:
        p = _Parser(_tokenizar(texto), self.eng, self.cap_h)
        c = p.parse()
        return c if c is not None else Caja(0, 0, 0, 0, 0, [])

    def _atomo(self) -> Optional[Caja]:
        t = self._peek()
        if t is None or t == "}":
            return None
        if t == "\\frac":
            self._next()
            num = self._subcaja(self._leer_grupo() or "")
            den = self._subcaja(self._leer_grupo() or "")
            return _componer_frac(num, den, self.eng, self.cap_h)
        if t == "\\sqrt":
            self._next()
            indice = None
            if self._peek() == "[":
                self._next()
                idx: List[str] = []
                while self.i < len(self.toks) and self._peek() != "]":
                    idx.append(self._next() or "")
                if self._peek() == "]":
                    self._next()
                indice = self._subcaja("".join(idx)) if idx else None
            rad = self._subcaja(self._leer_grupo() or "")
            return _componer_raiz(rad, indice, self.eng, self.cap_h)
        if t == "\\int":
            self._next()
            c = _glifo_caja(self.eng, "∫", self.cap_h)
            if c is not None:
                return c
            if _tiene_fuente_personalizada(self.eng):
                return _caja_faltante("∫")
            # Hershey: sin glifo de ∫ → caja vacía sin faltante (no rompe).
            return Caja(0, 0, 0, 0, 0, [])
        if t == "{":
            self._next()
            c = self._secuencia()
            if self._peek() == "}":
                self._next()
            return c
        if t.startswith("\\"):
            self._next()
            nombre = t[1:]
            if nombre in _MACROS_ESTRUCTURA:
                return Caja(0, 0, 0, 0, 0, [])
            if nombre in _GRIEGAS:
                ch = _GRIEGAS[nombre]
                c = _glifo_caja(self.eng, ch, self.cap_h)
                if c is not None:
                    return c
                if _tiene_fuente_personalizada(self.eng):
                    return _caja_faltante(ch)
                return Caja(0, 0, 0, 0, 0, [])
            if nombre in _SIMBOLOS_MACRO:
                ch = _SIMBOLOS_MACRO[nombre]
                c = _glifo_caja(self.eng, ch, self.cap_h)
                if c is not None:
                    return c
                if _tiene_fuente_personalizada(self.eng):
                    return _caja_faltante(ch)
                return Caja(0, 0, 0, 0, 0, [])
            # Macro desconocida
            if _tiene_fuente_personalizada(self.eng):
                return _caja_faltante("\\" + nombre)
            return Caja(0, 0, 0, 0, 0, [])
        self._next()
        if t in ("^", "_"):
            return None
        c = _glifo_caja(self.eng, t, self.cap_h)
        if c is not None:
            return c
        if _tiene_fuente_personalizada(self.eng):
            return _caja_faltante(t)
        # Hershey sin trazo para este carácter: caja vacía, sin faltante.
        return Caja(0, 0, 0, 0, 0, [])


def _escalar_caja(c: Caja, k: float) -> Caja:
    segs = [Segment([(x * k, y * k) for x, y in s.pts]) for s in c.segmentos]
    return Caja(ancho=c.ancho * k, alto=c.alto * k, linea_base=c.linea_base * k,
                ascendentes=c.ascendentes * k, descendentes=c.descendentes * k,
                segmentos=segs, faltantes=list(c.faltantes))


def _concatenar(piezas: List[Caja]) -> Caja:
    if not piezas:
        return Caja(0, 0, 0, 0, 0, [])
    x = 0.0
    segs: List[Segment] = []
    asc = 0.0
    desc = 0.0
    falt: List[str] = []
    for c in piezas:
        segs += _trasladar(c.segmentos, x, 0.0)
        asc = max(asc, c.ascendentes)
        desc = max(desc, c.descendentes)
        x += c.ancho
        falt.extend(c.faltantes)
    return Caja(ancho=x, alto=asc + desc, linea_base=0.0,
                ascendentes=asc, descendentes=desc, segmentos=segs,
                faltantes=falt)


def _aplicar_script(base: Caja, sub: Caja, es_super: bool,
                    cap_h: float) -> Caja:
    esc = 0.7
    sub_esc = _escalar_caja(sub, esc)
    if es_super:
        dy = max(base.ascendentes * 0.55, cap_h * 0.45)
    else:
        dy = -max(base.descendentes * 0.40 + cap_h * 0.15, cap_h * 0.15)
    segs = list(base.segmentos)
    segs += _trasladar(sub_esc.segmentos, base.ancho, dy)
    ancho = base.ancho + sub_esc.ancho
    asc = max(base.ascendentes, dy + sub_esc.ascendentes)
    base_min = -base.descendentes
    sub_min = dy - sub_esc.descendentes
    desc = max(0.0, -min(base_min, sub_min))
    falt = list(base.faltantes) + list(sub_esc.faltantes)
    return Caja(ancho=ancho, alto=asc + desc, linea_base=0.0,
                ascendentes=asc, descendentes=desc, segmentos=segs,
                faltantes=falt)


def _componer_frac(num: Caja, den: Caja, eng, cap_h: float) -> Caja:
    """Fracción: numerador, barra, denominador.

    Barra:
      - Fuente personalizada: GLIFO '─' de `glyphs`; si falta → faltante.
      - Hershey (sin _custom): geometría vectorial propia (como antes).
    """
    pad = cap_h * 0.12
    barra_y = cap_h * 0.35
    ancho = max(num.ancho, den.ancho) + 2 * pad
    nx = (ancho - num.ancho) / 2.0
    ny = barra_y + pad + num.descendentes
    dx = (ancho - den.ancho) / 2.0
    dy = barra_y - pad - den.ascendentes
    segs: List[Segment] = []
    segs += _trasladar(num.segmentos, nx, ny)
    segs += _trasladar(den.segmentos, dx, dy)
    falt = list(num.faltantes) + list(den.faltantes)

    if _tiene_fuente_personalizada(eng):
        barra = _glifo_caja(eng, CLAVE_BARRA_FRACCION, cap_h)
        if barra is None:
            falt.append(CLAVE_BARRA_FRACCION)
        else:
            ancho_barra = barra.ancho
            if ancho_barra > 0:
                kx = ancho / ancho_barra
                segs_barra = [Segment([(x * kx, y) for x, y in s.pts])
                              for s in barra.segmentos]
            else:
                segs_barra = []
            y_centro_barra = (barra.ascendentes - barra.descendentes) / 2.0
            segs += _trasladar(segs_barra, 0.0, barra_y - y_centro_barra)
    else:
        # Hershey: geometría propia.
        segs += _barra_geometrica(ancho, barra_y, max(0.35, cap_h * 0.04))

    y_max = max(ny + num.ascendentes, barra_y)
    y_min = min(dy - den.descendentes, barra_y)
    asc = max(0.0, y_max)
    desc = max(0.0, -y_min)
    return Caja(ancho=ancho, alto=asc + desc, linea_base=0.0,
                ascendentes=asc, descendentes=desc, segmentos=segs,
                faltantes=falt)


def _componer_raiz(rad: Caja, indice: Optional[Caja], eng, cap_h: float) -> Caja:
    """Radical: signo + contenido + índice opcional.

    Signo:
      - Fuente personalizada: GLIFO '√' de `glyphs`; si falta → faltante.
      - Hershey (sin _custom): geometría vectorial propia (como antes).
    """
    pad = cap_h * 0.08
    ancho_signo = cap_h * 0.6
    y0 = -rad.descendentes - pad
    y1 = rad.ascendentes + pad
    segs: List[Segment] = []
    falt = list(rad.faltantes)

    if _tiene_fuente_personalizada(eng):
        signo = _glifo_caja(eng, CLAVE_RAIZ, cap_h)
        if signo is None:
            falt.append(CLAVE_RAIZ)
            ancho_signo_real = ancho_signo
        else:
            alto_contenido = max(1e-6, rad.ascendentes + rad.descendentes + 2 * pad)
            alto_signo = signo.alto_total if signo.alto_total > 0 else 1.0
            ky = alto_contenido / alto_signo
            ancho_signo_real = signo.ancho * ky if signo.ancho > 0 else ancho_signo
            segs_signo = [Segment([(x * ky, y * ky) for x, y in s.pts])
                          for s in signo.segmentos]
            dy_signo = y0 + signo.descendentes * ky
            segs += _trasladar(segs_signo, 0.0, dy_signo)
    else:
        # Hershey: geometría propia.
        ancho_signo_real = ancho_signo
        ancho_barra = ancho_signo + rad.ancho + 2 * pad
        segs += _signo_radical_geometrico(ancho_signo, y0, y1, ancho_barra)

    segs += _trasladar(rad.segmentos, ancho_signo_real + pad, 0.0)
    ix = 0.0
    asc = max(y1, rad.ascendentes + pad)
    desc = max(-y0, rad.descendentes + pad)
    if indice is not None:
        idx_esc = _escalar_caja(indice, 0.6)
        ix = -idx_esc.ancho - pad * 0.2
        iy = y1 - idx_esc.ascendentes
        segs += _trasladar(idx_esc.segmentos, ix, iy)
        asc = max(asc, iy + idx_esc.ascendentes)
        desc = max(desc, -(iy - idx_esc.descendentes))
        falt.extend(idx_esc.faltantes)
    xmin = min(ix if indice is not None else 0.0, 0.0)
    segs = _trasladar(segs, -xmin, 0.0)
    ancho_total = ancho_signo_real + rad.ancho + 2 * pad + max(0.0, -ix)
    return Caja(ancho=ancho_total, alto=asc + desc, linea_base=0.0,
                ascendentes=asc, descendentes=desc, segmentos=segs,
                faltantes=falt)


# ── API pública ─────────────────────────────────────────────────────────────

def componer(expr: str, cap_h: float, eng) -> Caja:
    if not expr or not expr.strip():
        return Caja(0, 0, 0, 0, 0, [])
    p = _Parser(_tokenizar(expr), eng, cap_h)
    c = p.parse()
    return c if c is not None else Caja(0, 0, 0, 0, 0, [])


def caja_a_segmentos(c: Caja, x0: float, y_base: float) -> List[Segment]:
    return _trasladar(c.segmentos, x0, y_base)


def caja_a_segmentos_centrada_vertical(c: Caja, x0: float, y_centro: float,
                                       alto_casilla: float) -> List[Segment]:
    asc = c.ascendentes
    desc = c.descendentes
    alto_real = asc + desc
    centro_local = (asc - desc) / 2.0
    dy = y_centro - centro_local
    if alto_casilla > 0 and alto_real > alto_casilla + 1e-9:
        y_lo = y_centro - alto_casilla / 2.0
        y_hi = y_centro + alto_casilla / 2.0
        if dy + asc > y_hi:
            dy = y_hi - asc
        if dy - desc < y_lo:
            dy = y_lo + desc
    return _trasladar(c.segmentos, x0, dy)


def medir(expr: str, cap_h: float, eng) -> Tuple[float, float, float]:
    c = componer(expr, cap_h, eng)
    return (c.ancho, c.ascendentes, c.descendentes)


# ── casilla con escalado ─────────────────────────────────────────────────────

@dataclass
class CajaEscalada:
    caja: Caja
    escala: float
    ancho: float
    ascendentes: float
    descendentes: float
    vacia: bool = False
    faltantes: List[str] = field(default_factory=list)

    @property
    def alto_total(self) -> float:
        return self.ascendentes + self.descendentes


def _avisar_escala_pequena(escala: float, expr: str = "") -> None:
    if escala < config.LATEX_SCALE_MIN:
        etiqueta = f" '{expr[:40]}'" if expr else ""
        print(
            f"[!] LaTeX{etiqueta}: escala {escala:.4f} < "
            f"{config.LATEX_SCALE_MIN:.3f}; la fórmula cabe en la casilla "
            f"pero queda por debajo del tamaño legible.",
            file=sys.stderr,
        )


def encajar_en_casilla(c: Caja, caja_w: float, caja_h: float,
                       avisar: bool = True, expr: str = "") -> CajaEscalada:
    if c.faltantes:
        return CajaEscalada(caja=c, escala=1.0, ancho=0.0,
                            ascendentes=0.0, descendentes=0.0,
                            vacia=True, faltantes=list(c.faltantes))
    ancho = c.ancho
    alto = c.alto_total
    margen = max(0.0, float(config.LATEX_FIT_MARGIN_MM))
    limites: List[float] = []
    if caja_w is not None and caja_w > 0 and ancho > 0:
        util_w = max(0.0, caja_w - margen)
        if util_w <= 0:
            return CajaEscalada(caja=_escalar_caja(c, 0.0), escala=0.0,
                                ancho=0.0, ascendentes=0.0, descendentes=0.0,
                                vacia=True)
        limites.append(util_w / ancho)
    if caja_h is not None and caja_h > 0 and alto > 0:
        util_h = max(0.0, caja_h - margen)
        if util_h <= 0:
            return CajaEscalada(caja=_escalar_caja(c, 0.0), escala=0.0,
                                ancho=0.0, ascendentes=0.0, descendentes=0.0,
                                vacia=True)
        limites.append(util_h / alto)
    if not limites:
        return CajaEscalada(caja=c, escala=1.0, ancho=ancho,
                            ascendentes=c.ascendentes,
                            descendentes=c.descendentes,
                            vacia=(len(c.segmentos) == 0))
    escala = min(1.0, min(limites))
    if abs(escala - 1.0) <= config.LATEX_FIT_EPS:
        return CajaEscalada(caja=c, escala=1.0, ancho=ancho,
                            ascendentes=c.ascendentes,
                            descendentes=c.descendentes,
                            vacia=(len(c.segmentos) == 0))
    if avisar:
        _avisar_escala_pequena(escala, expr)
    c_esc = _escalar_caja(c, escala)
    return CajaEscalada(caja=c_esc, escala=escala, ancho=c_esc.ancho,
                        ascendentes=c_esc.ascendentes,
                        descendentes=c_esc.descendentes,
                        vacia=(len(c.segmentos) == 0),
                        faltantes=list(c.faltantes))


def componer_escalado(expr: str, cap_h: float, eng,
                      caja_w: float = 0.0, caja_h: float = 0.0,
                      avisar: bool = True) -> CajaEscalada:
    c = componer(expr, cap_h, eng)
    return encajar_en_casilla(c, caja_w, caja_h, avisar=avisar, expr=expr)


def medir_fit(expr: str, cap_h: float, eng,
              caja_w: float = 0.0, caja_h: float = 0.0,
              avisar: bool = True
              ) -> Tuple[float, float, float, float]:
    ce = componer_escalado(expr, cap_h, eng, caja_w, caja_h, avisar=avisar)
    return (ce.ancho, ce.ascendentes, ce.descendentes, ce.escala)