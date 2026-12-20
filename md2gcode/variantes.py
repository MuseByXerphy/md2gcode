"""Variantes de glifos compartidas por el motor y el lienzo en vivo.

Reglas de selección:
- Determinista con semilla. La semilla puede ser ``None``; ``None`` se
  normaliza de forma fija (misma predicción en ambos lados).
- Estable al anexar texto al final: no depende de la posición global ni del
  texto completo, sino de la ocurrencia del carácter dentro del texto
  traducido por alias.
- No repite la variante inmediata anterior del mismo carácter cuando hay más
  de una variante.
- Insertar el mismo carácter antes del actual desplaza las ocurrencias
  posteriores de ese carácter y, por tanto, puede cambiar sus variantes.

El motor (fonts.py) y el lienzo en vivo (lienzo.py) deben trabajar sobre el
texto traducido por alias (``traducir_alias``) y recorrerlo con
``iterar_texto`` para predecir exactamente la misma variante. El motor procesa
por llamada el texto que recibe (normalmente una línea); la predicción del
lienzo coincide cuando el motor recibe esa misma línea.
"""

from __future__ import annotations

import zlib
from typing import Callable, Iterator

# Traducción de alias que aplica el motor antes de contar ocurrencias.
_ALIAS_MAP = {
    "\u201c": '"',  # comilla izquierda
    "\u201d": '"',  # comilla derecha
    "\u00ab": '"',  # «
    "\u00bb": '"',  # »
    "\u2018": "'",  # comilla simple izquierda
    "\u2019": "'",  # comilla simple derecha
    "\u00b4": "'",  # acento agudo
    "`": "'",       # backtick
    "\u2013": "-",  # en dash
    "\u2014": "-",  # em dash
    "\u2212": "-",  # signo menos
    "\u2010": "-",  # hyphen
    "\u2026": "...",  # puntos suspensivos
    "\u00a0": " ",  # espacio duro
    "\t": " ",      # tabulador
}


def traducir_alias(texto: str) -> str:
    """Traduce alias tipográficos igual que el motor.

    Comillas curvas y « » -> ``"``; ‘ ’ ´ ` -> ``'``;
    – — − ‐ -> ``-``; … -> ``...``; espacio duro y tabulador -> espacio.
    """
    if not texto:
        return texto
    return "".join(_ALIAS_MAP.get(ch, ch) for ch in texto)


def _validar_n(n: int) -> None:
    if not isinstance(n, int) or isinstance(n, bool) or n < 1:
        raise ValueError(
            f"El número de variantes debe ser un entero >= 1; recibido {n!r}"
        )


def _resolver_n(n_variantes, caracter: str) -> int:
    n = n_variantes(caracter) if callable(n_variantes) else n_variantes
    _validar_n(n)
    return n


def _clave_crc(semilla, caracter: str, ocurrencia: int) -> bytes:
    if semilla is None:
        s = "None"
    else:
        s = str(semilla)
    return f"{s}|{caracter!r}|{ocurrencia}".encode("utf-8")


def indice_variante(
    caracter: str,
    ocurrencia: int,
    variante_anterior: int | None,
    n: int,
    semilla=None,
) -> int:
    """Devuelve el índice de variante para un carácter y su ocurrencia.

    Función pura. ``ocurrencia`` es el número de veces que ``caracter`` ha
    aparecido antes en el texto (0 para la primera). ``variante_anterior`` es
    el índice usado en la ocurrencia anterior del mismo carácter, o ``None`` si
    es la primera. ``n`` es el número de variantes del glifo y debe ser >= 1.
    ``semilla`` puede ser ``None``; se normaliza de forma determinista.
    """
    _validar_n(n)
    if not isinstance(ocurrencia, int) or isinstance(ocurrencia, bool) or ocurrencia < 0:
        raise ValueError(
            f"La ocurrencia debe ser un entero >= 0; recibida {ocurrencia!r}"
        )
    if n == 1:
        return 0

    base = zlib.crc32(_clave_crc(semilla, caracter, ocurrencia)) % n
    if variante_anterior is not None and base == variante_anterior:
        return (base + 1) % n
    return base


def iterar_texto(
    texto: str,
    n_variantes: int | Callable[[str], int],
    semilla=None,
) -> Iterator[tuple[str, int, int]]:
    """Itera ``(caracter, indice_variante, ocurrencia)`` para cada carácter.

    Aplica ``traducir_alias`` al texto antes de contar ocurrencias, igual que
    el motor. ``n_variantes`` puede ser un entero o una función
    ``caracter -> entero``. La ocurrencia se cuenta por carácter dentro del
    texto traducido y se reinicia en cada llamada.
    """
    texto_t = traducir_alias(texto)
    ocurrencias: dict[str, int] = {}
    anteriores: dict[str, int] = {}
    for caracter in texto_t:
        occ = ocurrencias.get(caracter, 0)
        ocurrencias[caracter] = occ + 1
        n = _resolver_n(n_variantes, caracter)
        idx = indice_variante(caracter, occ, anteriores.get(caracter), n, semilla)
        anteriores[caracter] = idx
        yield (caracter, idx, occ)