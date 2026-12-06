"""Relleno por coordenadas: parseo de campos y mail-merge. (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

from pathlib import Path
import csv
import json
import math
from typing import Dict, List, TYPE_CHECKING

if TYPE_CHECKING:
    from .fonts import TextEngine

from . import config
from .markdown import _parse_coords_block
from .model import Segment, Stroke


def parse_fields_text(raw: str) -> List[dict]:
    """Misma sintaxis que un bloque ```coords``` de Markdown, pero leída
    directamente de un archivo de texto independiente (sin envolverlo en
    un documento Markdown). Es el formato usado por --fields cuando el
    archivo NO termina en .json."""
    return _parse_coords_block(raw)


def load_fields_file(path: str) -> List[dict]:
    """
    Carga un archivo de "campos de formulario" (plantilla de coordenadas)
    para el modo --fields. Soporta dos formatos, detectados por extensión:

      .json            → lista de objetos:
                          [{"x": 20, "y": 190, "text": "...", "size": 5}, ...]
      cualquier otra    → el mismo formato de líneas "clave=valor" usado
                          en los bloques ```coords``` de Markdown.
    """
    p = Path(path)
    raw = p.read_text(encoding="utf-8", errors="replace")
    if p.suffix.lower() == ".json":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError(f"JSON de campos inválido en {p}: {exc}") from exc
        if not isinstance(data, list):
            raise ValueError(f"El JSON de campos debe ser una lista de objetos: {p}")
        return [dict(item) for item in data if isinstance(item, dict)]
    return parse_fields_text(raw)


def _rotate_pts(pts: Stroke, cx: float, cy: float, angle_deg: float) -> Stroke:
    """Rota una lista de puntos (mm) alrededor de (cx, cy), en sentido
    antihorario, por angle_deg grados. Si angle_deg es 0, devuelve los
    puntos sin tocar (camino rápido para el caso, mucho más común, de
    texto horizontal)."""
    if not angle_deg:
        return pts
    rad = math.radians(angle_deg)
    s, c = math.sin(rad), math.cos(rad)
    out: Stroke = []
    for x, y in pts:
        dx, dy = x - cx, y - cy
        rx = dx * c - dy * s
        ry = dx * s + dy * c
        out.append((config._clamp(cx + rx, 0.0, config.AREA_W), config._clamp(cy + ry, 0.0, config.AREA_H)))
    return out


def _field_float(field: dict, name: str, default, lo: float, hi: float) -> float:
    """Lee un número de un campo de coordenadas con validación estricta
    (M8): debe ser finito y estar en [lo, hi]. Antes los valores malos
    (NaN, Inf, texto, fuera de rango) se sustituían en silencio por el
    defecto; ahora se lanza ValueError identificando el campo y el
    dict completo, para que el error no se cuele en un trazado físico.
    `default` None = obligatorio (no hay valor por defecto)."""
    raw = field.get(name, default)
    if raw is None:
        raise ValueError(f"campo '{name}' inválido (falta) en el campo de coordenadas: {field!r}")
    if isinstance(raw, bool):
        raise ValueError(f"campo '{name}' inválido (booleano, se esperaba número) "
                         f"en el campo de coordenadas: {field!r}")
    try:
        val = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"campo '{name}' inválido (no numérico: {raw!r}) "
                         f"en el campo de coordenadas: {field!r}") from None
    if not math.isfinite(val):
        raise ValueError(f"campo '{name}' inválido (no finito: {raw!r}) "
                         f"en el campo de coordenadas: {field!r}")
    if not (lo <= val <= hi):
        raise ValueError(f"campo '{name}' fuera de rango: {val} (válido {lo}..{hi}) "
                         f"en el campo de coordenadas: {field!r}")
    return val


def field_to_segments(eng: "TextEngine", field: dict) -> List[Segment]:
    """
    Convierte UN campo de coordenadas (dict con x, y, text, ...; ver
    _parse_coords_block para las claves soportadas) en una lista de
    Segment ya posicionados en mm absolutos de página.

    No participa en el flujo de Layout (no avanza ni respeta el cursor de
    línea actual, no pagina): el punto (x, y) es siempre absoluto sobre la
    página actual, como corresponde a "escribir sobre una línea concreta
    de un formulario ya impreso".

    Validación (M8): x, y, size, angle, max_width y line_height deben ser
    finitos y estar en rango; un valor inválido lanza ValueError (no se
    sustituye en silencio por un defecto).
    """
    # M8: los rangos de x/y NO dependen de la orientación actual: el
    # mismo documento con coords debe poder renderizarse en portrait
    # (210 mm) y en landscape (175 mm) como hacía el original, que
    # clampaba los puntos fuera de página. El rango solo caza valores
    # absurdos (un folio mide como mucho ~300 mm); lo fuera de página
    # se recorta como antes en eng.segments().
    x = _field_float(field, "x", None, -100.0, 1000.0)
    y = _field_float(field, "y", None, -100.0, 1000.0)

    text = str(field.get("text", "")).replace("\\n", "\n")
    if not text.strip():
        return []

    size = _field_float(field, "size", field.get("cap", 5.0), 0.5, 50.0)

    align = str(field.get("align", "left")).strip().lower()
    if align not in ("left", "center", "right"):
        align = "left"

    angle = _field_float(field, "angle", 0.0, -360.0, 360.0)

    max_w_raw = field.get("max_width", field.get("width"))
    max_w = (_field_float(field, "max_width", max_w_raw, 0.0, 1000.0)
             if max_w_raw not in (None, "") else None)

    lh_raw = field.get("line_height", field.get("leading"))
    if lh_raw in (None, ""):
        line_h_mm = size * (1.0 + config.LINE_GAP_RATIO)
    else:
        line_h_mm = _field_float(field, "line_height", lh_raw, 0.1, 100.0)

    segs: List[Segment] = []
    cur_y = y
    for paragraph in text.split("\n"):
        if max_w and paragraph.strip():
            wrapped = eng.wrap(paragraph.split(), max_w, size)
            sublines = [" ".join(w) for w in wrapped] if wrapped else [""]
        else:
            sublines = [paragraph]

        for sub in sublines:
            if sub.strip():
                tw = eng.text_width(sub, size)
                if align == "center":
                    x_left = x - tw / 2
                elif align == "right":
                    x_left = x - tw
                else:
                    x_left = x
                piece = eng.segments(sub, size, x_left, cur_y + size)
                if angle:
                    piece = [Segment(_rotate_pts(s.pts, x, y, angle)) for s in piece]
                segs.extend(piece)
            cur_y -= line_h_mm

    return segs


def _read_csv_rows(path: str) -> List[Dict[str, str]]:
    """Lee un CSV de datos (cabecera + filas) para el modo de relleno
    masivo de formularios (--fields-data, estilo "mail-merge")."""
    p = Path(path)
    with p.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        return [dict(row) for row in reader]


def _apply_row_to_fields(fields: List[dict], row: Dict[str, str]) -> List[dict]:
    """
    Sustituye marcadores {columna} en el texto de cada campo por los
    valores de una fila de datos (p.ej. text="Estimado {nombre}:" con una
    columna 'nombre' en el CSV). Si falta alguna columna referenciada, el
    texto se deja tal cual (no se lanza excepción) para no interrumpir un
    lote grande de formularios por un solo error de plantilla.
    """
    out: List[dict] = []
    for f in fields:
        f2 = dict(f)
        if "text" in f2:
            try:
                f2["text"] = str(f2["text"]).format(**row)
            except (KeyError, IndexError, ValueError):
                pass
        out.append(f2)
    return out
