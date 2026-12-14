"""Aviso de actualizaciones de md2gcode.

Consulta la última release en GitHub y escribe un aviso corto en stderr si
hay una version mas nueva. Nunca lanza excepciones ni bloquea: ante cualquier
error (red, HTTP, JSON, version malformada) falla en silencio.

Se desactiva con la variable de entorno MD2GCODE_SIN_AVISO=1.

Decision documentada: la consulta se realiza siempre (salvo desactivacion
explicita), independientemente de si stderr es interactivo. Solo se imprime
el aviso en stderr, nunca en stdout, para no romper pipelines del CLI.
"""

from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from typing import Callable, Optional

__all__ = ["avisar_si_hay_actualizacion", "comparar_versiones"]

_URL_API = "https://api.github.com/repos/MuseByXerphy/md2gcode/releases/latest"
_URL_RELEASES = "https://github.com/MuseByXerphy/md2gcode/releases"
_USER_AGENT = "md2gcode-update-check"
_TIMEOUT = 3.0
_ENV_DISABLE = "MD2GCODE_SIN_AVISO"

_RE_VERSION = re.compile(r"^v?(\d+(?:\.\d+)*)", re.IGNORECASE)


def _parse_version(texto: object) -> Optional[tuple[int, ...]]:
    """Convierte 'v2.1.0' o '2.1' en tupla de enteros. None si malformada."""
    if not isinstance(texto, str):
        return None
    m = _RE_VERSION.match(texto.strip())
    if not m:
        return None
    try:
        return tuple(int(p) for p in m.group(1).split("."))
    except ValueError:
        return None


def _normalizar(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    n = max(len(a), len(b))
    return (
        a + (0,) * (n - len(a)),
        b + (0,) * (n - len(b)),
    )


def comparar_versiones(actual: str, ultima: str) -> Optional[int]:
    """Devuelve 1 si ultima > actual, 0 si iguales, -1 si ultima < actual.

    Devuelve None si alguna version es malformada. Ignora prefijo 'v' y
    sufijos tipo '-beta', '+build'.
    """
    va = _parse_version(actual)
    vb = _parse_version(ultima)
    if va is None or vb is None:
        return None
    na, nb = _normalizar(va, vb)
    if nb > na:
        return 1
    if nb < na:
        return -1
    return 0


def _descargar_json(url: str, timeout: float = _TIMEOUT) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
    return json.loads(data.decode("utf-8", errors="replace"))


def avisar_si_hay_actualizacion(
    version_actual: Optional[str] = None,
    descargar: Optional[Callable[[str], dict]] = None,
    salida=None,
) -> Optional[str]:
    """Imprime en stderr un aviso si hay version nueva. No lanza excepciones.

    Parametros opcionales (para pruebas):
      version_actual: version a comparar. Si None, usa md2gcode.__version__.
      descargar: callable(url) -> dict. Si None, usa urllib con timeout 3s.
      salida: stream donde escribir. Si None, usa sys.stderr.

    Retorna el mensaje emitido, o None si no hubo aviso.
    """
    try:
        if os.environ.get(_ENV_DISABLE) == "1":
            return None

        if version_actual is None:
            try:
                from . import __version__ as version_actual  # type: ignore
            except Exception:
                return None

        if descargar is None:
            descargar = _descargar_json

        try:
            data = descargar(_URL_API)
        except Exception:
            return None

        if not isinstance(data, dict):
            return None

        tag = data.get("tag_name")
        html = data.get("html_url") or _URL_RELEASES
        if not isinstance(tag, str):
            return None

        cmp = comparar_versiones(version_actual, tag)
        if cmp != 1:
            return None

        out = salida if salida is not None else sys.stderr
        tag_limpio = tag.strip()
        if tag_limpio.lower().startswith("v"):
            tag_limpio = tag_limpio[1:]
        msg = (
            f"[md2gcode] Nueva version disponible: {tag_limpio} "
            f"(instalada: {version_actual}). Descarga: {html}\n"
        )
        try:
            out.write(msg)
            out.flush()
        except Exception:
            return None
        return msg
    except Exception:
        return None
