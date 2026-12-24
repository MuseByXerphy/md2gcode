"""Escritura atómica de salidas del editor.

La salida se escribe completa en un temporal del mismo directorio,
se vacía a disco (``fsync``) y se publica con ``os.replace``: quien
lea el destino ve el archivo anterior entero o el nuevo entero,
nunca uno a medias. Si algo falla antes del reemplazo, el destino
queda intacto y el temporal se borra.
"""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path


def _destino_real(ruta) -> Path:
    destino = Path(ruta)
    # Escribir sobre un enlace debe actualizar su destino, no
    # reemplazar el enlace por un archivo regular.
    if destino.is_symlink():
        destino = destino.resolve(strict=False)
    return destino


def escribir_bytes_atomico(ruta, datos: bytes) -> Path:
    """Escribe ``datos`` en ``ruta`` de forma atómica; devuelve la ruta."""
    if not isinstance(datos, (bytes, bytearray, memoryview)):
        raise TypeError("datos debe ser bytes")
    destino = _destino_real(ruta)
    destino.parent.mkdir(parents=True, exist_ok=True)
    try:
        modo = stat.S_IMODE(destino.stat().st_mode)
    except FileNotFoundError:
        mascara = os.umask(0)
        os.umask(mascara)
        modo = 0o666 & ~mascara
    fd, temporal = tempfile.mkstemp(
        dir=str(destino.parent), prefix=f".{destino.name}.",
        suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as archivo:
            archivo.write(bytes(datos))
            archivo.flush()
            os.fsync(archivo.fileno())
        os.chmod(temporal, modo)
        os.replace(temporal, destino)
    except BaseException:
        try:
            os.unlink(temporal)
        except FileNotFoundError:
            pass
        raise
    # Durabilidad del reemplazo mismo (best effort: hay sistemas de
    # archivos que no aceptan fsync de directorio).
    try:
        dir_fd = os.open(destino.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass
    return Path(ruta)


def escribir_texto_atomico(ruta, texto: str,
                           encoding: str = "utf-8") -> Path:
    """Como ``escribir_bytes_atomico`` pero con texto."""
    return escribir_bytes_atomico(ruta, texto.encode(encoding))
