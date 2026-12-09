"""md2gcode/ecuaciones.py — Compositor de ecuaciones en cajas (Ronda 2, Tarea A).

Capa de composición que produce TRAZOS VECTORIALES (nunca imágenes
rasterizadas) a partir de una expresión tipo LaTeX. `latex.py` delega en
ella conservando su interfaz externa (`latex_to_segments`, `latex_width_mm`,
`split_latex`).

Diseño (opt-in):
  - Cada subexpresión se compone como una CAJA con ancho, alto, línea base,
    ascendentes y descendentes.
  - Construcciones soportadas: letras, números, operadores sueltos,
    fracciones (simples y anidadas), superíndices, subíndices y raíces
    (con índice opcional).
  - Prioridad de representación:
      1) glifo manuscrito existente en `mi_letra.json` vía TextEngine;
      2) composición con glifos existentes (misma fuente);
      3) símbolos geométricos propios (barra de fracción, radical);
      4) fallback a mathtext de matplotlib (latex.py actual) para lo que
         no exista.
  - Una fracción alta reserva su altura; el layout avanza el cursor por la
    altura real de la caja (ver layout.py).

El parser es deliberadamente pequeño: no pretende ser TeX. Reconoce:
  - letras, dígitos, + - = ( ) [ ] , . / | < > y espacios;
  - `\\frac{a}{b}`, `\\sqrt{x}`, `\\sqrt[n]{x}`;
  - `a^{b}`, `a_{b}`, `a^{b}_{c}`, `a_{b}^{c}`;
  - `\\pi`, `\\alpha`... como letras griegas si están en la fuente; si no,
    caen al fallback de mathtext.
Cualquier otra cosa se pasa tal cual al fallback de mathtext.
"""

from __future__ import annotations

import dataclasses
import math
import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from . import config
from .model import Segment


# ── cajas ────────────────────────────────────────────────────────────────────

@dataclass
class Caja:
    """Caja de composición.

    Coordenadas locales: origen en la esquina inferior izquierda de la caja;
    la línea base está en y = 0 (las partes con descendentes tienen y < 0).
    """
    ancho: float
    alto: float
    linea_base: float          # Y de la línea base (normalmente 0.0)
    ascendentes: float         # max(y) de la caja (>= 0)
    descendentes: float        # -min(y) de la caja (>= 0)
    segmentos: List[Segment] = field(default_factory=list)

    @property
    def alto_total(self) -> float:
        return self.ascendentes + self.descendentes


def _trasladar(segs: List[Segment], dx: float, dy: float) -> List[Segment]:
    if dx == 0.0 and dy == 0.0:
        return list(segs)
    return [Segment([(x + dx, y + dy) for x, y in s.pts]) for s in segs]


def _bbox_de(segs: List[Segment]) -> Tuple[float, float, float, float]:
    """(xmin, ymin, xmax, ymax) de un conjunto de segmentos. Vacío -> ceros."""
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
    """Construye una Caja a partir de segmentos ya colocados en coordenadas
    locales (línea base en y = linea_base_local)."""
    if not segs:
        return Caja(ancho=ancho, alto=0.0, linea_base=linea_base_local,
                    ascendentes=0.0, descendentes=0.0, segmentos=[])
    xmin, ymin, xmax, ymax = _bbox_de(segs)
    # Normalizar: desplazar para que xmin = 0 y la línea base quede en 0.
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


# ── glifos básicos vía TextEngine ───────────────────────────────────────────

def _glifo_caja(eng, ch: str, cap_h: float) -> Optional[Caja]:
    """Caja de un carácter usando TextEngine (glifo manuscrito si existe;
    si no, Hershey; si no, None para que el llamador use fallback)."""
    if not ch or ch.isspace():
        w = eng.space_w(cap_h) if ch == " " else 0.0
        return Caja(ancho=w, alto=0.0, linea_base=0.0,
                    ascendentes=0.0, descendentes=0.0, segmentos=[])
    # TextEngine.segments coloca la BASE del glifo en y_top - cap_h.
    # Le pedimos y_top = cap_h para que la base quede en 0 (coordenadas
    # locales de la caja).
    try:
        segs = eng.segments(ch, cap_h, 0.0, cap_h)
    except Exception:
        return None
    if not segs:
        return None
    w = eng.text_width(ch, cap_h)
    return _caja_desde_segs(segs, ancho=max(w, 0.0), linea_base_local=0.0)


# ── parser mínimo ────────────────────────────────────────────────────────────

_TOKEN_RE = re.compile(
    r"\\frac|\\sqrt|\\[A-Za-z]+|\^|_|\{|\}|[A-Za-z0-9+\-=()\[\],./|<>!]|\s+"
)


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
        """Lee { ... } balanceado o un solo token (para \\sqrt x)."""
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
        t = self._next()
        return t

    def parse(self) -> Optional[Caja]:
        caja = self._secuencia()
        return caja

    def _secuencia(self) -> Caja:
        """Compone una secuencia de átomos con sus super/subíndices."""
        piezas: List[Caja] = []
        while self.i < len(self.toks):
            t = self._peek()
            if t in ("}",):
                break
            atomo = self._atomo()
            if atomo is None:
                break
            # super/subíndices
            while self._peek() in ("^", "_"):
                op = self._next()
                arg = self._leer_grupo()
                if arg is None:
                    break
                sub = self._subcaja(arg)
                atomo = self._aplicar_script(atomo, sub, op == "^")
            piezas.append(atomo)
        return _concatenar(piezas)

    def _subcaja(self, texto: str) -> Caja:
        """Compone un subtexto (para scripts y argumentos)."""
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
            return _componer_frac(num, den, self.cap_h)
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
            return _componer_raiz(rad, indice, self.cap_h)
        if t == "{":
            self._next()
            c = self._secuencia()
            if self._peek() == "}":
                self._next()
            return c
        if t.startswith("\\"):
            # Letra griega u otra macro: si la fuente la tiene, glifo; si no,
            # fallback a mathtext (caja vacía + flag).
            self._next()
            nombre = t[1:]
            if nombre in _GRIEGAS:
                return _glifo_caja(self.eng, _GRIEGAS[nombre], self.cap_h) or Caja(0, 0, 0, 0, 0, [])
            return _caja_fallback(t, self.eng, self.cap_h)
        # Carácter normal
        self._next()
        if t == "^" or t == "_":
            return None
        c = _glifo_caja(self.eng, t, self.cap_h)
        if c is None:
            return _caja_fallback(t, self.eng, self.cap_h)
        return c

    def _aplicar_script(self, base: Caja, sub: Caja, es_super: bool) -> Caja:
        """Coloca `sub` como superíndice (o subíndice) de `base`."""
        esc = 0.7
        sub_esc = _escalar_caja(sub, esc)
        dy = 0.0
        if es_super:
            dy = max(base.ascendentes * 0.6, self.cap_h * 0.45)
        else:
            dy = -max(base.descendentes * 0.4 + self.cap_h * 0.15, self.cap_h * 0.15)
        segs = list(base.segmentos)
        segs += _trasladar(sub_esc.segmentos, base.ancho, dy)
        # Recalcular caja
        ancho = base.ancho + sub_esc.ancho
        asc = max(base.ascendentes, dy + sub_esc.ascendentes)
        desc = max(base.descendentes, -(dy - sub_esc.descendentes) if dy < 0 else base.descendentes)
        desc = max(base.descendentes, sub_esc.descendentes - dy if dy < 0 else sub_esc.descendentes)
        return Caja(ancho=ancho, alto=asc + desc, linea_base=0.0,
                    ascendentes=asc, descendentes=desc, segmentos=segs)


_GRIEGAS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ",
    "epsilon": "ε", "theta": "θ", "lambda": "λ", "mu": "μ",
    "pi": "π", "sigma": "σ", "phi": "φ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ",
    "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Omega": "Ω",
}


def _escalar_caja(c: Caja, k: float) -> Caja:
    segs = [Segment([(x * k, y * k) for x, y in s.pts]) for s in c.segmentos]
    return Caja(ancho=c.ancho * k, alto=c.alto * k, linea_base=c.linea_base * k,
                ascendentes=c.ascendentes * k, descendentes=c.descendentes * k,
                segmentos=segs)


def _concatenar(piezas: List[Caja]) -> Caja:
    if not piezas:
        return Caja(0, 0, 0, 0, 0, [])
    x = 0.0
    segs: List[Segment] = []
    asc = 0.0
    desc = 0.0
    for c in piezas:
        segs += _trasladar(c.segmentos, x, 0.0)
        asc = max(asc, c.ascendentes)
        desc = max(desc, c.descendentes)
        x += c.ancho
    return Caja(ancho=x, alto=asc + desc, linea_base=0.0,
                ascendentes=asc, descendentes=desc, segmentos=segs)


def _componer_frac(num: Caja, den: Caja, cap_h: float) -> Caja:
    """Fracción: numerador arriba, barra, denominador abajo. Reserva altura."""
    pad = cap_h * 0.12
    barra_y = cap_h * 0.35
    ancho = max(num.ancho, den.ancho) + 2 * pad
    # numerador centrado
    nx = (ancho - num.ancho) / 2.0
    ny = barra_y + pad + num.descendentes
    # denominador centrado
    dx = (ancho - den.ancho) / 2.0
    dy = barra_y - pad - den.ascendentes
    segs: List[Segment] = []
    segs += _trasladar(num.segmentos, nx, ny)
    segs += _trasladar(den.segmentos, dx, dy)
    # barra de fracción (segmento horizontal) en y = barra_y
    segs.append(Segment([(0.0, barra_y), (ancho, barra_y)]))
    asc = max(ny + num.ascendentes, barra_y)
    desc = max(-(dy - den.descendentes), 0.0) if dy < 0 else den.descendentes - dy
    desc = max(desc, -(dy - den.descendentes), 0.0)
    return Caja(ancho=ancho, alto=asc + desc, linea_base=0.0,
                ascendentes=asc, descendentes=desc, segmentos=segs)


def _componer_raiz(rad: Caja, indice: Optional[Caja], cap_h: float) -> Caja:
    """Radical: signo geométrico + contenido. Índice opcional arriba-izq."""
    pad = cap_h * 0.08
    alto_signo = rad.ascendentes + rad.descendentes + 2 * pad
    ancho_signo = cap_h * 0.6
    # Signo de raíz: bajada, subida, barra superior
    y0 = -rad.descendentes - pad
    y1 = rad.ascendentes + pad
    segs_signo = [
        Segment([(0.0, y0 + alto_signo * 0.35),
                 (ancho_signo * 0.35, y0),
                 (ancho_signo, y1),
                 (ancho_signo + rad.ancho + 2 * pad, y1)]),
    ]
    segs: List[Segment] = list(segs_signo)
    segs += _trasladar(rad.segmentos, ancho_signo + pad, 0.0)
    ix = 0.0
    iy = 0.0
    asc = y1
    desc = -y0
    if indice is not None:
        idx_esc = _escalar_caja(indice, 0.6)
        ix = -idx_esc.ancho - pad * 0.2
        iy = y1 - idx_esc.ascendentes
        segs += _trasladar(idx_esc.segmentos, ix, iy)
        asc = max(asc, iy + idx_esc.ascendentes)
        desc = max(desc, -(iy - idx_esc.descendentes))
    ancho_total = ancho_signo + rad.ancho + 2 * pad + max(0.0, -ix)
    # renormalizar x para que xmin = 0
    xmin = min(-ix if indice is not None else 0.0, 0.0)
    segs = _trasladar(segs, -xmin, 0.0)
    return Caja(ancho=ancho_total, alto=asc + desc, linea_base=0.0,
                ascendentes=asc, descendentes=desc, segmentos=segs)


def _caja_fallback(token: str, eng, cap_h: float) -> Caja:
    """Fallback: mathtext de matplotlib (latex.py actual) para el token."""
    try:
        from .latex import latex_to_segments as _mpl
    except Exception:
        return Caja(0, 0, 0, 0, 0, [])
    try:
        segs = _mpl("$" + token + "$", cap_h, 0.0, cap_h)
    except Exception:
        segs = []
    if not segs:
        return Caja(0, 0, 0, 0, 0, [])
    return _caja_desde_segs(segs, ancho=0.0, linea_base_local=0.0)


# ── API pública ─────────────────────────────────────────────────────────────

def componer(expr: str, cap_h: float, eng) -> Caja:
    """Compone `expr` como Caja (con segmentos en coordenadas locales)."""
    if not expr or not expr.strip():
        return Caja(0, 0, 0, 0, 0, [])
    p = _Parser(_tokenizar(expr), eng, cap_h)
    c = p.parse()
    return c if c is not None else Caja(0, 0, 0, 0, 0, [])


def caja_a_segmentos(c: Caja, x0: float, y_base: float) -> List[Segment]:
    """Coloca la caja con su línea base en y_base y su borde izquierdo en x0."""
    return _trasladar(c.segmentos, x0, y_base)


def medir(expr: str, cap_h: float, eng) -> Tuple[float, float, float]:
    """(ancho, ascendentes, descendentes) de la caja compuesta."""
    c = componer(expr, cap_h, eng)
    return (c.ancho, c.ascendentes, c.descendentes)