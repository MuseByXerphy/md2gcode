"""md2gcode/faltantes.py — Detección de caracteres faltantes y plantilla.

Orden del usuario 2026-12-14:
  - Las fórmulas se dibujan con los glifos del usuario.
  - Si al generar un archivo aparecen caracteres que aún no están indexados
    en su fuente (mi_letra.json), el programa genera una plantilla con esos
    caracteres faltantes y le pide al usuario que los ingrese (escribirlos
    y escanearlos) antes de generar el documento final.

Regla v2 (corrección):
  - TODOS los símbolos que el render necesita —incluidos los estructurales
    (barra de fracción '─' y signo de raíz '√')— deben tener glifo en la
    fuente. Si no lo tienen, van a la plantilla. Ya no se dibujan vectoriales
    por defecto.
  - El mensaje al usuario es claro y el pipeline debe ABORTAR (ver api.py).

Corrección v3:
  - `caracteres_de_latex` ignora los delimitadores `$` (que `split_latex`
    deja dentro del fragmento LaTeX) y otros caracteres no visibles
    (`~`, `%`). Antes `$` se colaba como literal y se pedía como glifo
    faltante en cualquier fórmula, abortando el render sin motivo.

Corrección v4:
  - `§` (signo de sección) es un HUECO INTERNO INTENCIONAL: se usa como
    marcador de "dejar espacio en blanco" en el texto. NO cuenta como
    faltante ni dispara aborto. Se ignora tanto en texto plano como en
    LaTeX (no se dibuja, no se pide glifo).

Formato de la plantilla: idéntico al denso de md2gcode-glyphs.
"""

from __future__ import annotations

import json
import sys
import unicodedata
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set, Tuple

from . import config


# ── Caracteres que el motor puede resolver SIN glifo propio ──────────────────
# Alias de puntuación que TextEngine traduce (si el alias está en la fuente).
_ALIAS_RENDERIZABLES = set("\"'-–—…\u00a0\t`´“”«»‘’")
_GRIEGAS_UNICODE = set("αβγδεθλμπσφωΓΔΘΛΠΣΦΩ")


# ── Caracteres ignorados por completo (no se dibujan, no se piden) ───────────
# `§` es hueco interno intencional (marcador de espacio en blanco en el
# flujo de texto): nunca es faltante ni aborta.
_IGNORADOS_SIEMPRE = {"§"}


# ── Símbolos estructurales (claves canónicas en la fuente) ───────────────────
CLAVE_BARRA_FRACCION = "─"   # U+2500 BOX DRAWINGS LIGHT HORIZONTAL
CLAVE_RAIZ = "√"             # U+221A SQUARE ROOT


def _normaliza_alias(ch: str) -> str:
    try:
        from .fonts import _CUSTOM_ALIASES
        if ord(ch) in _CUSTOM_ALIASES:
            return _CUSTOM_ALIASES[ord(ch)]
    except Exception:
        pass
    return ch


def _clave_glifo(ch: str) -> Optional[str]:
    """Clave con la que TextEngine buscaría el glifo de `ch`."""
    if not ch or not ch.isprintable() or ch.isspace():
        return None
    if ch in _ALIAS_RENDERIZABLES:
        alias = _normaliza_alias(ch)
        if alias != ch:
            return alias if alias.isprintable() and not alias.isspace() else None
    nf = unicodedata.normalize("NFD", ch)
    if len(nf) == 2 and nf[1] == "\u0308":
        return nf[0]
    return ch


def _glifos_disponibles(fuente: Optional[dict]) -> Set[str]:
    if not fuente or "glyphs" not in fuente:
        return set()
    return set(fuente["glyphs"].keys())


def _resoluble_sin_glifo(ch: str) -> bool:
    """True si `ch` se puede dibujar sin glifo propio (solo alias)."""
    return ch in _ALIAS_RENDERIZABLES


# ── Extracción de caracteres de texto plano ──────────────────────────────────

def caracteres_de_texto(texto: str) -> List[str]:
    vistos: Set[str] = set()
    out: List[str] = []
    for ch in texto:
        if ch in vistos:
            continue
        vistos.add(ch)
        out.append(ch)
    return out


# ── Extracción de caracteres de una expresión LaTeX ──────────────────────────

_MACROS_GRIEGAS = {
    "alpha", "beta", "gamma", "delta", "epsilon", "theta", "lambda",
    "mu", "pi", "sigma", "phi", "omega",
    "Gamma", "Delta", "Theta", "Lambda", "Pi", "Sigma", "Phi", "Omega",
}
_MACROS_SIMBOLOS = {
    "int": "∫", "sum": "∑", "prod": "∏", "infty": "∞",
    "pm": "±", "mp": "∓", "times": "×", "div": "÷",
    "leq": "≤", "geq": "≥", "neq": "≠", "approx": "≈",
    "to": "→", "rightarrow": "→", "leftarrow": "←",
    "cdot": "·", "ldots": "…", "dots": "…",
}
# Macros de estructura: NO aportan carácter visible por sí mismas.
_MACROS_ESTRUCTURA = {
    "left", "right", "mathrm", "mathbf", "mathit", "text", "operatorname",
    "displaystyle", "textstyle", "limits", "nolimits", "quad", "qquad",
    ",", ";", ":", "!", " ", "\\",
}
# Macros que necesitan un glifo ESTRUCTURAL (barra de fracción / raíz).
_MACROS_ESTRUCTURALES = {
    "frac": CLAVE_BARRA_FRACCION,
    "sqrt": CLAVE_RAIZ,
}


def caracteres_de_latex(expr: str) -> Tuple[List[str], List[str]]:
    """Extrae de una expresión LaTeX:
      - `literales`: caracteres visibles que deben tener glifo.
      - `estructurales`: claves de símbolos estructurales ('─', '√') que
        aparecen si se usa \\frac / \\sqrt.

    No incluye llaves, `^`, `_`, delimitadores `$`, `~`/`%` (no visibles),
    ni `§` (hueco interno intencional). Los contenidos de \\frac/\\sqrt sí
    se recorren.
    """
    literales: List[str] = []
    estructurales: List[str] = []
    i, n = 0, len(expr)
    while i < n:
        ch = expr[i]
        if ch == "\\":
            j = i + 1
            if j < n and expr[j].isalpha():
                while j < n and expr[j].isalpha():
                    j += 1
                nombre = expr[i + 1:j]
                if nombre in _MACROS_GRIEGAS:
                    from .ecuaciones import _GRIEGAS
                    literales.append(_GRIEGAS[nombre])
                elif nombre in _MACROS_ESTRUCTURALES:
                    estructurales.append(_MACROS_ESTRUCTURALES[nombre])
                elif nombre in _MACROS_ESTRUCTURA:
                    pass
                elif nombre in _MACROS_SIMBOLOS:
                    literales.append(_MACROS_SIMBOLOS[nombre])
                else:
                    literales.append("\\" + nombre)
                i = j
            else:
                i = (j + 1) if j < n else (i + 1)
            continue
        # Estructura y no visibles: llaves, scripts, delimitadores $,
        # espacio no separable (~) y comentario (%). `§` es hueco interno
        # intencional. Nada de esto se dibuja.
        if ch in "{}^_&$%~" or ch in _IGNORADOS_SIEMPRE:
            i += 1
            continue
        if ch.isspace():
            i += 1
            continue
        literales.append(ch)
        i += 1

    def _dedup(seq: List[str]) -> List[str]:
        vistos: Set[str] = set()
        out: List[str] = []
        for x in seq:
            if x not in vistos:
                vistos.add(x)
                out.append(x)
        return out
    return _dedup(literales), _dedup(estructurales)


# ── API principal ────────────────────────────────────────────────────────────

def faltantes_de_caracteres(caracteres: Iterable[str],
                            fuente: Optional[dict]) -> List[str]:
    disponibles = _glifos_disponibles(fuente)
    faltan: List[str] = []
    vistos: Set[str] = set()
    for ch in caracteres:
        if ch in vistos:
            continue
        vistos.add(ch)
        if not ch or not ch.isprintable() or ch.isspace():
            continue
        if ch in _IGNORADOS_SIEMPRE:
            continue
        if _resoluble_sin_glifo(ch):
            continue
        clave = _clave_glifo(ch)
        if clave is None:
            continue
        if ch in _GRIEGAS_UNICODE and ch in disponibles:
            continue
        nf = unicodedata.normalize("NFD", ch)
        if len(nf) == 2 and nf[1] == "\u0308" and nf[0] in disponibles:
            continue
        if ch in _ALIAS_RENDERIZABLES:
            alias = _normaliza_alias(ch)
            if alias and alias in disponibles:
                continue
        if clave in disponibles:
            continue
        faltan.append(ch)
    return faltan


def faltantes_en_texto(texto: str, fuente: Optional[dict]) -> List[str]:
    return faltantes_de_caracteres(caracteres_de_texto(texto), fuente)


def faltantes_en_latex(expr: str, fuente: Optional[dict]) -> List[str]:
    """Caracteres + estructurales que una expresión LaTeX necesita y la
    fuente no tiene. Los estructurales ('─', '√') se piden como glifo."""
    literales, estructurales = caracteres_de_latex(expr)
    candidatos = list(literales) + list(estructurales)
    return faltantes_de_caracteres(candidatos, fuente)


def faltantes_de_documento(fragmentos: Iterable[Tuple[str, bool]],
                           fuente: Optional[dict]) -> List[str]:
    acc: List[str] = []
    vistos: Set[str] = set()
    for texto, es_latex in fragmentos:
        lista = (faltantes_en_latex(texto, fuente) if es_latex
                 else faltantes_en_texto(texto, fuente))
        for ch in lista:
            if ch not in vistos:
                vistos.add(ch)
                acc.append(ch)
    return acc


# ── Plantilla densa (mismo formato que md2gcode-glyphs) ──────────────────────

def _width_estimado(ch: str, fuente_ref: Optional[dict],
                    cap_h_ref: float = 0.0) -> int:
    if ch == CLAVE_BARRA_FRACCION:
        return 700
    if ch == CLAVE_RAIZ:
        return 620
    if fuente_ref and "glyphs" in fuente_ref:
        upem = float(fuente_ref.get("units_per_em", 1000))
        for ref in ("x", "a", "o", "n"):
            g = fuente_ref["glyphs"].get(ref)
            if g and g.get("width"):
                base = float(g["width"])
                if ch.isdigit() and ch not in "0":
                    return int(base)
                if ch.isalpha():
                    return int(base)
                break
        if ch.isalnum():
            return int(upem * 0.55)
        return int(upem * 0.35)
    if ch.isalnum():
        return 560
    if ch in "()[]{}":
        return 320
    return 380


def _glifo_vacio(width: int) -> dict:
    return {"width": int(width), "variants": [[]]}


def generar_plantilla(faltantes: Iterable[str],
                      ruta: str,
                      fuente_ref: Optional[dict] = None,
                      cap_h_ref: float = 0.0) -> str:
    lista = list(dict.fromkeys(faltantes))
    ref = fuente_ref or {}
    plantilla = {
        "units_per_em": int(ref.get("units_per_em", 1000)),
        "baseline": int(ref.get("baseline", 250)),
        "tracking": int(ref.get("tracking", 140)),
        "space_w": int(ref.get("space_w", 420)),
        "glyphs": {},
    }
    for ch in lista:
        w = _width_estimado(ch, ref, cap_h_ref)
        plantilla["glyphs"][ch] = _glifo_vacio(w)
    p = Path(ruta)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(plantilla, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return str(p)


def _repr_char(ch: str) -> str:
    if ch == " ":
        return "␣"
    if ch.isspace():
        return f"\\u{ord(ch):04x}"
    if ch.isprintable():
        return f"'{ch}'"
    return f"\\u{ord(ch):04x}"


def mensaje_usuario(faltantes: List[str], ruta_plantilla: str) -> str:
    if not faltantes:
        return ""
    visibles = " ".join(_repr_char(ch) for ch in faltantes)
    return (
        "\n"
        "════════════════════════════════════════════════════════════════════\n"
        "  FALTAN GLIFOS EN TU FUENTE (mi_letra.json)\n"
        "════════════════════════════════════════════════════════════════════\n"
        f"  Caracteres/símbolos que el documento necesita y aún no están\n"
        f"  indexados en tu fuente:\n"
        f"    {visibles}\n"
        f"  ({len(faltantes)} faltante(s))\n"
        "\n"
        "  Nota: los símbolos estructurales ('─' barra de fracción, '√'\n"
        "  radical) también se piden como glifo. Escanéalos como cualquier\n"
        "  otro carácter.\n"
        "\n"
        f"  Se generó una plantilla SOLO con esos faltantes:\n"
        f"    {ruta_plantilla}\n"
        "\n"
        "  Cómo continuar:\n"
        "    1) Escribe a mano cada carácter de la plantilla (uno por celda).\n"
        "    2) Escanéalo y pásalo por scan_to_font.py para obtener el JSON\n"
        "       con los glifos rellenos.\n"
        "    3) Fusiona ese JSON en mi_letra.json (o vuelve a ejecutar el\n"
        "       programa indicando el nuevo archivo) y regenera el documento.\n"
        "\n"
        "  El documento final NO se generará hasta que estos glifos existan.\n"
        "  (Si quieres generar de todos modos, usa --sin-plantilla-faltantes.)\n"
        "════════════════════════════════════════════════════════════════════\n"
    )


def comprobar_documento(fragmentos: Iterable[Tuple[str, bool]],
                        fuente: Optional[dict],
                        ruta_plantilla: str,
                        fuente_ref: Optional[dict] = None,
                        salida=sys.stderr) -> List[str]:
    faltan = faltantes_de_documento(fragmentos, fuente)
    if not faltan:
        return []
    ruta = generar_plantilla(faltan, ruta_plantilla,
                             fuente_ref=fuente_ref or fuente)
    print(mensaje_usuario(faltan, ruta), file=salida)
    return faltan