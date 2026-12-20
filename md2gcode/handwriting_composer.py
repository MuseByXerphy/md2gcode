#!/usr/bin/env python3
"""Markdown a G-code de plotter de pluma y PDF vectorial Carta.

El banco JSON usa EXCLUSIVAMENTE variantes y ejemplares capturados; este módulo
nunca inventa glifos, conectores ni trazos de respaldo. Esquema (coordenadas en em,
x hacia la derecha, y hacia arriba y línea base y=0):

    {
      "version": 1,
      "units": "normalized",
      "variants": {
        "a": [
          {"id": "a-001", "width": 0.52,
           "polylines": [[[0.0, 0.0], [0.5, 0.7]]],
           "entry": {"point": [0.0, 0.0], "direction": [1.0, 1.0]},
           "exit": {"point": [0.5, 0.7], "direction": [1.0, 1.0]},
           "confidence": 1.0,
           "provenance": {"source": "captura", "sample_id": "s-1",
                          "captured_at": "2026-01-01T00:00:00Z"}}
        ]
      },
      "ligatures": {}
    }

Validación estricta: ``version`` debe ser el entero 1, ``units`` debe ser
``"normalized"``, ``variants`` y ``ligatures`` deben ser objetos y las claves de
ligadura tienen exactamente dos caracteres. Cada variante/ejemplar tiene ``id``
textual único en todo el banco (también entre ejemplares de ligaduras rechazadas),
``width`` finito y > 0, ``polylines`` no vacía con listas de >= 2 puntos [x, y]
finitos, ``entry``/``exit`` con ``point`` finito y ``direction`` no nula (que se
normaliza a longitud 1), ``confidence`` finita en [0, 1] y ``provenance`` con
``source`` y ``sample_id`` cadenas no vacías (``captured_at``, si aparece, es una
cadena). Las claves de ``variants`` son cadenas no vacías y sus valores listas no
vacías. Cada ligadura exige ``accepted`` booleano, ``count`` entero >= 0 y
``exemplars`` lista; si ``accepted`` es true además exige ``count >= 1`` y
``exemplars`` no vacío. Si ``accepted`` es false jamás se usa la ligadura. Todos
los fallos lanzan ValueError indicando la ruta JSON del dato. ``direction`` se
almacena normalizada en las copias internas del banco.

Tokenización y selección (documentación del algoritmo): dentro de cada palabra se
avanza de izquierda a derecha probando primero el bigrama como ligadura aceptada,
después la clave más larga de ``variants`` (desempate lexicográfico estable) y por
último un faltante de un carácter. Espacios y tabuladores solo avanzan. Para cada
ocurrencia se puntúan sus variantes o ejemplares con una suma determinista:
penalización ``entry_distance_weight`` por la distancia euclídea en mm entre la
salida del token anterior y la entrada candidata ya transformadas, más
``entry_angle_weight`` por el ángulo en radianes entre ambas direcciones; más el
mínimo coste análogo (pesos ``lookahead_distance_weight`` y
``lookahead_angle_weight``) entre la salida candidata y las entradas de los
candidatos del token siguiente; menos ``confidence_weight * confidence``; más
``repeat_penalty`` repartido según recencia para ids presentes en la ventana
``anti_repeat_window``. En inicio/fin de palabra, renglón o página los contextos
anterior y de lookahead son neutros (coste contextual cero). Además, si el texto
tiene otro id disponible, el último id usado para ese mismo texto queda excluido de
forma dura. Las puntuaciones empatadas se desempatan con SHA-256 de
``seed``, texto, id, contador de ocurrencia e índice (nunca con hash() ni con
PYTHONHASHSEED). El historial se guarda por texto y se actualiza en orden de
emisión, también dentro de la misma palabra.

Maquetación y coordenadas: Carta vertical de 215.9 x 279.4 mm, coordenadas internas
en mm con x hacia la derecha e y hacia abajo desde arriba. Un punto normalizado
(x, y) de una variante con ``escala`` s y tamaño em E mm se transforma a
``(x_base + x*E*s, y_base - y*E*s)``. ``Placement.x_mm`` es el origen horizontal
del avance, ``width_mm``/``advance_mm`` es el avance real de la variante y
``page`` es 1-based. Las direcciones absolutas llevan su y invertida, igual que
las coordenadas. El ajuste de palabras usa los anchos de las variantes ya
seleccionadas; una palabra más ancha que un renglón se divide por tokens con aviso.
La política ``on_missing='error'`` reúne todos los faltantes y lanza
MissingGlyphError antes de devolver documento o escribir archivos; ``'skip'`` no
crea Placement para el faltante, avanza ``missing_advance_mm`` y añade un aviso.

G-code usa origen abajo a la izquierda (y_gcode = alto_página - y_interna), Z para
subir/bajar pluma, G0 para viajes y G1 exclusivamente para trazos. PDF es PDF 1.4
escrito a mano, con MediaBox [0 0 612 792] y únicamente operadores vectoriales.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import math
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional

PAGE_WIDTH_MM = 215.9
PAGE_HEIGHT_MM = 279.4
PDF_WIDTH_PT = 612
PDF_HEIGHT_PT = 792
MM_TO_PT = 72.0 / 25.4


class MissingGlyphError(ValueError):
    """Error que reúne los textos sin variante del banco (primera aparición)."""

    def __init__(self, missing: Iterable[str]):
        ordered: list[str] = []
        seen: set[str] = set()
        for item in missing:
            if item not in seen:
                seen.add(item)
                ordered.append(item)
        self.missing = ordered
        self.texts = self.missing
        self.missing_texts = self.missing
        detail = ", ".join(repr(x) for x in self.missing)
        super().__init__(f"Faltan variantes en el banco para {len(ordered)} texto(s): {detail}")


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _require_number(value: Any, path: str) -> float:
    if not _is_number(value):
        raise ValueError(f"{path}: se esperaba un número finito, recibido {value!r}")
    return float(value)


def _require_point(value: Any, path: str) -> list[float]:
    if not isinstance(value, list) or len(value) != 2:
        raise ValueError(f"{path}: se esperaba una lista [x, y] de 2 coordenadas")
    return [_require_number(value[0], f"{path}[0]"), _require_number(value[1], f"{path}[1]")]


def _require_junction(value: Any, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{path}: se esperaba un objeto entry/exit")
    for key in ("point", "direction"):
        if key not in value:
            raise ValueError(f"{path}.{key}: campo obligatorio ausente")
    point = _require_point(value["point"], f"{path}.point")
    direction = _require_point(value["direction"], f"{path}.direction")
    norm = math.hypot(direction[0], direction[1])
    if norm == 0.0:
        raise ValueError(f"{path}.direction: la dirección no puede ser nula")
    return {"point": point, "direction": [direction[0] / norm, direction[1] / norm]}


def _validate_variant(obj: Any, path: str, seen_ids: set[str]) -> dict[str, Any]:
    if not isinstance(obj, dict):
        raise ValueError(f"{path}: variante/ejemplar debe ser un objeto")
    required = ("id", "width", "polylines", "entry", "exit", "confidence", "provenance")
    for key in required:
        if key not in obj:
            raise ValueError(f"{path}.{key}: campo obligatorio ausente")

    variant_id = obj["id"]
    if not isinstance(variant_id, str) or not variant_id.strip():
        raise ValueError(f"{path}.id: id debe ser una cadena no vacía")
    if variant_id in seen_ids:
        raise ValueError(f"{path}.id: id duplicado en el banco: {variant_id!r}")
    seen_ids.add(variant_id)

    width = _require_number(obj["width"], f"{path}.width")
    if width <= 0.0:
        raise ValueError(f"{path}.width: width debe ser > 0")

    polylines_raw = obj["polylines"]
    if not isinstance(polylines_raw, list) or not polylines_raw:
        raise ValueError(f"{path}.polylines: polylines debe ser una lista no vacía")
    polylines: list[list[list[float]]] = []
    for i, polyline in enumerate(polylines_raw):
        ppath = f"{path}.polylines[{i}]"
        if not isinstance(polyline, list) or len(polyline) < 2:
            raise ValueError(f"{ppath}: cada polyline necesita al menos 2 puntos")
        polylines.append([_require_point(pt, f"{ppath}[{j}]") for j, pt in enumerate(polyline)])

    entry = _require_junction(obj["entry"], f"{path}.entry")
    exit_ = _require_junction(obj["exit"], f"{path}.exit")

    confidence = _require_number(obj["confidence"], f"{path}.confidence")
    if not 0.0 <= confidence <= 1.0:
        raise ValueError(f"{path}.confidence: confidence debe estar en [0, 1]")

    provenance = obj["provenance"]
    if not isinstance(provenance, dict):
        raise ValueError(f"{path}.provenance: provenance debe ser un objeto")
    for key in ("source", "sample_id"):
        if key not in provenance or not isinstance(provenance[key], str) or not provenance[key].strip():
            raise ValueError(f"{path}.provenance.{key}: debe ser una cadena no vacía")
    if "captured_at" in provenance and not isinstance(provenance["captured_at"], str):
        raise ValueError(f"{path}.provenance.captured_at: debe ser una cadena")

    return {
        "id": variant_id,
        "width": width,
        "polylines": polylines,
        "entry": entry,
        "exit": exit_,
        "confidence": confidence,
        "provenance": copy.deepcopy(provenance),
    }


class GlyphBank:
    """Banco validado de variantes y ligaduras; las listas internas son copias."""

    def __init__(self, variants: dict[str, list[dict[str, Any]]], ligatures: dict[str, dict[str, Any]]):
        self.version = 1
        self.units = "normalized"
        self.variants = variants
        self.ligatures = ligatures
        self.variant_keys_sorted = sorted(variants.keys(), key=lambda k: (-len(k), k))
        self.accepted_ligatures = {
            key: value for key, value in ligatures.items() if value["accepted"]
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "GlyphBank":
        if not isinstance(data, dict):
            raise ValueError("$: el banco raíz debe ser un objeto JSON")
        for key in ("version", "units", "variants", "ligatures"):
            if key not in data:
                raise ValueError(f"$.{key}: campo obligatorio ausente")
        version = data["version"]
        if not isinstance(version, int) or isinstance(version, bool) or version != 1:
            raise ValueError("$.version: version debe ser el entero 1")
        if data["units"] != "normalized" or not isinstance(data["units"], str):
            raise ValueError('$.units: units debe ser exactamente "normalized"')

        variants_raw = data["variants"]
        if not isinstance(variants_raw, dict):
            raise ValueError("$.variants: variants debe ser un objeto")
        ligatures_raw = data["ligatures"]
        if not isinstance(ligatures_raw, dict):
            raise ValueError("$.ligatures: ligatures debe ser un objeto")

        seen_ids: set[str] = set()
        variants: dict[str, list[dict[str, Any]]] = {}
        for key, values in variants_raw.items():
            kpath = f"$.variants[{key!r}]"
            if not isinstance(key, str) or not key:
                raise ValueError(f"{kpath}: la clave de variants debe ser texto no vacío")
            if not isinstance(values, list) or not values:
                raise ValueError(f"{kpath}: debe ser una lista no vacía de variantes")
            variants[key] = [
                _validate_variant(value, f"{kpath}[{i}]", seen_ids)
                for i, value in enumerate(values)
            ]

        ligatures: dict[str, dict[str, Any]] = {}
        for key, value in ligatures_raw.items():
            lpath = f"$.ligatures[{key!r}]"
            if not isinstance(key, str) or len(key) != 2:
                raise ValueError(f"{lpath}: la clave de una ligadura debe tener exactamente 2 caracteres")
            if not isinstance(value, dict):
                raise ValueError(f"{lpath}: la ligadura debe ser un objeto")
            for field_name in ("accepted", "count", "exemplars"):
                if field_name not in value:
                    raise ValueError(f"{lpath}.{field_name}: campo obligatorio ausente")
            accepted = value["accepted"]
            if not isinstance(accepted, bool):
                raise ValueError(f"{lpath}.accepted: accepted debe ser booleano")
            count = value["count"]
            if not isinstance(count, int) or isinstance(count, bool) or count < 0:
                raise ValueError(f"{lpath}.count: count debe ser un entero >= 0")
            exemplars_raw = value["exemplars"]
            if not isinstance(exemplars_raw, list):
                raise ValueError(f"{lpath}.exemplars: exemplars debe ser una lista")
            if accepted and (count < 1 or not exemplars_raw):
                raise ValueError(f"{lpath}: accepted=true exige count>=1 y exemplars no vacío")
            exemplars = [
                _validate_variant(ex, f"{lpath}.exemplars[{i}]", seen_ids)
                for i, ex in enumerate(exemplars_raw)
            ]
            ligatures[key] = {
                "accepted": accepted,
                "count": count,
                "exemplars": exemplars,
            }
        return cls(variants, ligatures)

    @classmethod
    def load(cls, ruta: os.PathLike[str] | str) -> "GlyphBank":
        path = Path(ruta)
        try:
            with path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
        except json.JSONDecodeError as exc:
            raise ValueError(f"{path}: JSON inválido: {exc.msg}") from exc
        return cls.from_dict(data)


_DEFAULT_HEADING_SCALES = {1: 2.0, 2: 1.7, 3: 1.45, 4: 1.3, 5: 1.15, 6: 1.05}


@dataclass
class Config:
    """Parámetros de composición, selección, maquetación y salidas.

    ``size_mm`` es el tamaño em base; ``line_spacing`` es multiplicador de línea.
    ``space_width`` está expresado en em y ``missing_advance_mm`` directamente en
    mm. ``heading_scales`` asigna multiplicadores de escala a niveles 1..6.
    Los pesos de puntuación se documentan en el docstring del módulo; ``weights``
    opcional admite sus nombres abreviados (entry_distance, entry_angle,
    lookahead_distance, lookahead_angle, confidence, repeat).
    """

    seed: int = 0
    size_mm: float = 4.0
    margin_mm: float = 15.0
    margin_left_mm: Optional[float] = None
    margin_right_mm: Optional[float] = None
    margin_top_mm: Optional[float] = None
    margin_bottom_mm: Optional[float] = None
    line_spacing: float = 1.4
    heading_scales: dict[int, float] = field(default_factory=lambda: dict(_DEFAULT_HEADING_SCALES))
    space_width: float = 0.45
    tab_width_spaces: float = 4.0
    on_missing: str = "error"
    missing_advance_mm: float = 3.0
    anti_repeat_window: int = 4
    repeat_window: Optional[int] = None
    entry_distance_weight: float = 1.0
    entry_angle_weight: float = 2.0
    lookahead_distance_weight: float = 0.6
    lookahead_angle_weight: float = 1.0
    confidence_weight: float = 1.5
    repeat_penalty: float = 40.0
    weights: Optional[dict[str, float]] = None
    quote_indent_mm: float = 8.0
    list_indent_mm: float = 4.0
    block_gap_lines: float = 0.4
    code_scale: float = 1.0
    z_up: float = 5.0
    z_down: float = 0.0
    travel_feed: float = 3000.0
    draw_feed: float = 1500.0
    park_x_mm: float = 0.0
    park_y_mm: float = 0.0
    line_width_mm: float = 0.35
    page_pause: bool = True

    def __post_init__(self) -> None:
        if self.weights:
            aliases = {
                "entry_distance": "entry_distance_weight",
                "entry_dist": "entry_distance_weight",
                "entry_angle": "entry_angle_weight",
                "lookahead_distance": "lookahead_distance_weight",
                "lookahead_angle": "lookahead_angle_weight",
                "confidence": "confidence_weight",
                "repeat": "repeat_penalty",
                "anti_repeat": "repeat_penalty",
            }
            for key, value in self.weights.items():
                target = aliases.get(key, key)
                if (hasattr(self, target) and target.endswith("_weight")) or target == "repeat_penalty":
                    setattr(self, target, value)
        if self.repeat_window is not None:
            self.anti_repeat_window = self.repeat_window

        merged_headings = dict(_DEFAULT_HEADING_SCALES)
        if not isinstance(self.heading_scales, dict):
            raise ValueError("Config.heading_scales debe ser un diccionario")
        for level, value in self.heading_scales.items():
            if not isinstance(level, int) or isinstance(level, bool) or level not in range(1, 7):
                raise ValueError(f"Config.heading_scales: nivel inválido {level!r}")
            if not _is_number(value) or value <= 0:
                raise ValueError(f"Config.heading_scales[{level}] debe ser > 0 y finito")
            merged_headings[level] = float(value)
        self.heading_scales = merged_headings

        finite_fields = (
            "size_mm", "margin_mm", "line_spacing", "space_width", "tab_width_spaces",
            "missing_advance_mm", "entry_distance_weight", "entry_angle_weight",
            "lookahead_distance_weight", "lookahead_angle_weight", "confidence_weight",
            "repeat_penalty", "quote_indent_mm", "list_indent_mm", "block_gap_lines",
            "code_scale", "z_up", "z_down", "travel_feed", "draw_feed", "park_x_mm",
            "park_y_mm", "line_width_mm",
        )
        for name in finite_fields:
            value = getattr(self, name)
            if not _is_number(value):
                raise ValueError(f"Config.{name} debe ser un número finito")
            setattr(self, name, float(value))
        for name in ("margin_left_mm", "margin_right_mm", "margin_top_mm", "margin_bottom_mm"):
            value = getattr(self, name)
            if value is not None:
                if not _is_number(value):
                    raise ValueError(f"Config.{name} debe ser número finito o None")
                setattr(self, name, float(value))

        if self.size_mm <= 0 or self.line_spacing <= 0 or self.code_scale <= 0 or self.line_width_mm <= 0:
            raise ValueError("Config: size_mm, line_spacing, code_scale y line_width_mm deben ser > 0")
        for name in ("margin_mm", "space_width", "missing_advance_mm", "tab_width_spaces",
                     "quote_indent_mm", "list_indent_mm", "block_gap_lines"):
            if getattr(self, name) < 0:
                raise ValueError(f"Config.{name} debe ser >= 0")
        for name in ("margin_left_mm", "margin_right_mm", "margin_top_mm", "margin_bottom_mm"):
            value = getattr(self, name)
            if value is not None and value < 0:
                raise ValueError(f"Config.{name} debe ser >= 0")
        if self.travel_feed <= 0 or self.draw_feed <= 0:
            raise ValueError("Config: los feeds deben ser > 0")
        if not isinstance(self.anti_repeat_window, int) or isinstance(self.anti_repeat_window, bool) or self.anti_repeat_window < 0:
            raise ValueError("Config.anti_repeat_window debe ser un entero >= 0")
        if not isinstance(self.seed, int) or isinstance(self.seed, bool):
            raise ValueError("Config.seed debe ser un entero")
        if self.on_missing not in ("error", "skip"):
            raise ValueError("Config.on_missing debe ser 'error' o 'skip'")
        if not isinstance(self.page_pause, bool):
            raise ValueError("Config.page_pause debe ser booleano")

        ml, mr, mt, mb = self.margins()
        if ml + mr >= PAGE_WIDTH_MM or mt + mb >= PAGE_HEIGHT_MM:
            raise ValueError("Config: los márgenes dejan un área imprimible vacía")

    def margins(self) -> tuple[float, float, float, float]:
        return (
            self.margin_mm if self.margin_left_mm is None else self.margin_left_mm,
            self.margin_mm if self.margin_right_mm is None else self.margin_right_mm,
            self.margin_mm if self.margin_top_mm is None else self.margin_top_mm,
            self.margin_mm if self.margin_bottom_mm is None else self.margin_bottom_mm,
        )

    def em_mm(self, scale: float = 1.0) -> float:
        return self.size_mm * scale

    def line_height_mm(self, scale: float = 1.0) -> float:
        return self.size_mm * scale * self.line_spacing


@dataclass
class Placement:
    """Colocación absoluta de una variante o ejemplar emitido (página 1-based)."""

    text: str
    variant_id: str
    page: int
    x_mm: float
    y_baseline_mm: float
    scale: float
    polylines: list[list[tuple[float, float]]]
    entry: dict[str, Any]
    exit: dict[str, Any]
    provenance: dict[str, Any]
    advance_mm: float = 0.0

    @property
    def escala(self) -> float:
        return self.scale

    @property
    def width_mm(self) -> float:
        return self.advance_mm

    @property
    def y_mm(self) -> float:
        return self.y_baseline_mm

    @property
    def sample_id(self) -> str:
        return str(self.provenance["sample_id"])


@dataclass
class Document:
    """Documento compuesto; ``pages`` es el número total de páginas."""

    pages: int
    placements: list[Placement]
    warnings: list[str]
    config: Config = field(default_factory=Config)
    page_width_mm: float = PAGE_WIDTH_MM
    page_height_mm: float = PAGE_HEIGHT_MM

    @property
    def page_count(self) -> int:
        return self.pages


@dataclass(frozen=True)
class _TokenSpec:
    text: str
    kind: str  # variant, ligature, missing
    candidates: tuple[dict[str, Any], ...]


@dataclass
class _Block:
    kind: str
    text: str = ""
    level: int = 0
    marker: str = ""
    indent_mm: float = 0.0
    lines: list[str] = field(default_factory=list)


def _angle_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    dot = max(-1.0, min(1.0, a[0] * b[0] + a[1] * b[1]))
    return math.acos(dot)


def _internal_direction(direction: list[float]) -> tuple[float, float]:
    # En el banco y crece hacia arriba; internamente y crece hacia abajo.
    return (direction[0], -direction[1])


def _abs_junction(junction: dict[str, Any], origin_x: float, baseline_y: float, em_mm: float) -> dict[str, Any]:
    px, py = junction["point"]
    dx, dy = _internal_direction(junction["direction"])
    norm = math.hypot(dx, dy)
    return {
        "point": [origin_x + px * em_mm, baseline_y - py * em_mm],
        "direction": [dx / norm, dy / norm],
    }


_PROTECTED_ESCAPE_START = 0xE000


def _strip_inline_markdown(source: str) -> str:
    """Quita énfasis, código en línea y destinos; conserva escapes y código literal."""
    table: dict[str, str] = {}
    reverse: dict[str, str] = {}
    next_code = _PROTECTED_ESCAPE_START

    def protect_char(ch: str) -> str:
        nonlocal next_code
        if ch in (" ", "\t"):
            return ch
        if ch in reverse:
            return reverse[ch]
        while chr(next_code) in source or chr(next_code) in table:
            next_code += 1
        token = chr(next_code)
        next_code += 1
        table[token] = ch
        reverse[ch] = token
        return token

    escaped: list[str] = []
    i = 0
    while i < len(source):
        ch = source[i]
        if ch == "\\" and i + 1 < len(source):
            escaped.append(protect_char(source[i + 1]))
            i += 2
        elif ch == "\\":
            escaped.append(protect_char("\\"))
            i += 1
        else:
            escaped.append(ch)
            i += 1
    s = "".join(escaped)

    def repl_code(match: re.Match[str]) -> str:
        return "".join(protect_char(ch) for ch in match.group(1))

    s = re.sub(r"`([^`\n]*)`", repl_code, s)
    s = re.sub(r"!\[([^\]]*)\]\((?:[^()\n]|\([^()\n]*\))*\)", lambda m: m.group(1), s)
    s = re.sub(r"\[([^\]]*)\]\((?:[^()\n]|\([^()\n]*\))*\)", lambda m: m.group(1), s)

    patterns = (
        re.compile(r"\*\*(.+?)\*\*", re.S),
        re.compile(r"__(.+?)__", re.S),
        re.compile(r"\*(.+?)\*", re.S),
        re.compile(r"_(.+?)_", re.S),
    )
    for _ in range(4):
        before = s
        for pattern in patterns:
            s = pattern.sub(lambda m: m.group(1), s)
        if s == before:
            break
    return s.translate(str.maketrans(table))


_FENCE_RE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_HEADING_RE = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?[ \t]*$")
_LIST_RE = re.compile(r"^([ \t]*)([-+*]|\d+\.)[ \t]+(.*)$")
_QUOTE_RE = re.compile(r"^ {0,3}(>+)[ \t]?(.*)$")


def _parse_blocks(markdown: str, config: Config) -> list[_Block]:
    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    blocks: list[_Block] = []
    paragraph: list[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            text = " ".join(part.strip(" \t") for part in paragraph).strip(" \t")
            if text:
                blocks.append(_Block("paragraph", text=text))
            paragraph.clear()

    i = 0
    while i < len(lines):
        line = lines[i]
        fence = _FENCE_RE.match(line)
        if fence:
            flush_paragraph()
            run = fence.group(1)
            ch = run[0]
            length = len(run)
            code_lines: list[str] = []
            i += 1
            closed = False
            while i < len(lines):
                candidate = lines[i]
                stripped = candidate.lstrip(" ")
                if len(candidate) - len(stripped) <= 3 and stripped.startswith(ch * length):
                    rest = stripped.lstrip(ch)
                    if rest.strip() == "":
                        closed = True
                        i += 1
                        break
                code_lines.append(candidate)
                i += 1
            blocks.append(_Block("code", lines=code_lines))
            continue

        if not line.strip():
            flush_paragraph()
            i += 1
            continue

        heading = _HEADING_RE.match(line)
        if heading:
            flush_paragraph()
            hashes, title = heading.group(1), heading.group(2) or ""
            title = re.sub(r"[ \t]+#+[ \t]*$", "", title)
            blocks.append(_Block("heading", text=title, level=len(hashes)))
            i += 1
            continue

        item = _LIST_RE.match(line)
        if item:
            flush_paragraph()
            leading = item.group(1).replace("\t", "    ")
            indent_mm = (len(leading) / 2.0) * config.list_indent_mm if leading else 0.0
            blocks.append(_Block("list", text=item.group(3), marker=item.group(2), indent_mm=indent_mm))
            i += 1
            continue

        quote = _QUOTE_RE.match(line)
        if quote:
            flush_paragraph()
            quote_parts: list[str] = []
            level = len(quote.group(1))
            while i < len(lines):
                qm = _QUOTE_RE.match(lines[i])
                if not qm:
                    break
                level = max(level, len(qm.group(1)))
                quote_parts.append(qm.group(2).strip(" \t"))
                i += 1
            blocks.append(_Block("quote", text=" ".join(p for p in quote_parts if p),
                                 indent_mm=level * config.quote_indent_mm))
            continue

        paragraph.append(line)
        i += 1

    flush_paragraph()
    return blocks


class Composer:
    """Compone Markdown usando solo trazos del banco y selección reproducible."""

    def __init__(self, banco: GlyphBank, config: Optional[Config] = None):
        if not isinstance(banco, GlyphBank):
            raise TypeError("Composer: banco debe ser una instancia de GlyphBank")
        self.bank = banco
        self.config = config if config is not None else Config()
        if not isinstance(self.config, Config):
            raise TypeError("Composer: config debe ser una instancia de Config")

    def _tokenize_word(self, word: str) -> list[_TokenSpec]:
        specs: list[_TokenSpec] = []
        i = 0
        ligatures = self.bank.ligatures
        variants = self.bank.variants
        ordered_keys = self.bank.variant_keys_sorted
        while i < len(word):
            if i + 2 <= len(word):
                bigram = word[i:i + 2]
                lig = ligatures.get(bigram)
                if lig is not None and lig["accepted"]:
                    specs.append(_TokenSpec(bigram, "ligature", tuple(lig["exemplars"])))
                    i += 2
                    continue
            matched: Optional[str] = None
            for key in ordered_keys:
                if word.startswith(key, i):
                    matched = key
                    break
            if matched is not None:
                specs.append(_TokenSpec(matched, "variant", tuple(variants[matched])))
                i += len(matched)
            else:
                ch = word[i]
                self._missing_seen.setdefault(ch, None)
                specs.append(_TokenSpec(ch, "missing", ()))
                i += 1
        return specs

    def _select_tokens(
        self,
        specs: list[_TokenSpec],
        scale: float,
        state: dict[str, dict[str, Any]],
    ) -> list[tuple[_TokenSpec, Optional[dict[str, Any]], float, float]]:
        """Selecciona una secuencia sin mutar ``state``; devuelve posiciones relativas.

        La distancia y el ángulo son invariantes a la traslación horizontal del
        grupo, por lo que el lookahead usa coordenadas locales exactas mientras la
        secuencia permanezca en un mismo renglón y palabra.
        """
        cfg = self.config
        em = cfg.em_mm(scale)
        window = cfg.anti_repeat_window
        hist = {k: list(v) for k, v in state["hist"].items()}
        occ = dict(state["occ"])
        selected: list[tuple[_TokenSpec, Optional[dict[str, Any]], float, float]] = []
        x_rel = 0.0
        prev_drawn: Optional[tuple[float, dict[str, Any]]] = None

        def entry_point_rel(cand: dict[str, Any], start_x: float) -> tuple[float, float]:
            px, py = cand["entry"]["point"]
            return (start_x + px * em, -py * em)

        def exit_point_rel(cand: dict[str, Any], start_x: float) -> tuple[float, float]:
            px, py = cand["exit"]["point"]
            return (start_x + px * em, -py * em)

        for idx, spec in enumerate(specs):
            advance = cfg.missing_advance_mm if spec.kind == "missing" else None
            if spec.kind == "missing":
                chosen = None
                selected.append((spec, None, x_rel, float(advance)))
                x_rel += float(advance)
                continue

            candidates = list(spec.candidates)
            used = hist.get(spec.text, [])
            last_id = used[-1] if used else None
            if last_id is not None and len(candidates) > 1:
                alternatives = [c for c in candidates if c["id"] != last_id]
                if alternatives:
                    candidates = alternatives

            occ_number = occ.get(spec.text, 0)
            best_cand: Optional[dict[str, Any]] = None
            best_key: Optional[tuple[float, str]] = None

            for cand in candidates:
                cand_advance = cand["width"] * em
                cost = -cfg.confidence_weight * cand["confidence"]
                c_entry = entry_point_rel(cand, x_rel)
                c_entry_dir = _internal_direction(cand["entry"]["direction"])

                if prev_drawn is not None:
                    prev_x, prev_cand = prev_drawn
                    p_exit = exit_point_rel(prev_cand, prev_x)
                    p_exit_dir = _internal_direction(prev_cand["exit"]["direction"])
                    dist = math.hypot(c_entry[0] - p_exit[0], c_entry[1] - p_exit[1])
                    angle = _angle_between(p_exit_dir, c_entry_dir)
                    cost += cfg.entry_distance_weight * dist + cfg.entry_angle_weight * angle

                if idx + 1 < len(specs) and specs[idx + 1].kind != "missing":
                    next_specs = specs[idx + 1].candidates
                    next_start = x_rel + cand_advance
                    c_exit = exit_point_rel(cand, x_rel)
                    c_exit_dir = _internal_direction(cand["exit"]["direction"])
                    best_next = math.inf
                    for next_cand in next_specs:
                        n_entry = entry_point_rel(next_cand, next_start)
                        n_dir = _internal_direction(next_cand["entry"]["direction"])
                        ndist = math.hypot(n_entry[0] - c_exit[0], n_entry[1] - c_exit[1])
                        nangle = _angle_between(c_exit_dir, n_dir)
                        ncost = cfg.lookahead_distance_weight * ndist + cfg.lookahead_angle_weight * nangle
                        if ncost < best_next:
                            best_next = ncost
                    if best_next is not math.inf:
                        cost += best_next

                if window > 0 and used:
                    recent = used[-window:]
                    count_recent = len(recent)
                    for pos, used_id in enumerate(recent):
                        if used_id == cand["id"]:
                            age = count_recent - pos
                            cost += cfg.repeat_penalty / age

                digest = hashlib.sha256(
                    f"{cfg.seed}\0{spec.text}\0{cand['id']}\0{occ_number}\0{idx}".encode("utf-8")
                ).digest()
                tie = int.from_bytes(digest[:8], "big") / float(1 << 64)
                key = (cost + tie * 1e-7, cand["id"])
                if best_key is None or key < best_key:
                    best_key = key
                    best_cand = cand

            assert best_cand is not None
            chosen_advance = best_cand["width"] * em
            selected.append((spec, best_cand, x_rel, chosen_advance))
            text = spec.text
            bucket = hist.setdefault(text, [])
            bucket.append(best_cand["id"])
            keep = max(1, window)
            if len(bucket) > keep:
                del bucket[:len(bucket) - keep]
            occ[text] = occ_number + 1
            prev_drawn = (x_rel, best_cand)
            x_rel += chosen_advance

        return selected

    @staticmethod
    def _commit_records(
        records: list[tuple[_TokenSpec, Optional[dict[str, Any]], float, float]],
        state: dict[str, dict[str, Any]],
        window: int,
    ) -> None:
        keep = max(1, window)
        for spec, cand, _rel, _adv in records:
            if cand is None:
                continue
            bucket = state["hist"].setdefault(spec.text, [])
            bucket.append(cand["id"])
            if len(bucket) > keep:
                del bucket[:len(bucket) - keep]
            state["occ"][spec.text] = state["occ"].get(spec.text, 0) + 1

    def _flow_items(self, text: str, scale: float) -> list[tuple[str, Any]]:
        em = self.config.em_mm(scale)
        items: list[tuple[str, Any]] = []
        for match in re.finditer(r"[ \t]+|[^ \t]+", text):
            chunk = match.group(0)
            if chunk[0] in (" ", "\t"):
                advance = 0.0
                for ch in chunk:
                    factor = self.config.tab_width_spaces if ch == "\t" else 1.0
                    advance += self.config.space_width * factor * em
                items.append(("space", advance))
            else:
                items.append(("word", self._tokenize_word(chunk)))
        return items

    def _line_extents(
        self, records: list[tuple[_TokenSpec, Optional[dict[str, Any]], float, float]], scale: float
    ) -> tuple[float, float]:
        em = self.config.em_mm(scale)
        top = 0.8 * em
        bottom = 0.25 * em
        for _spec, cand, _rel, _adv in records:
            if cand is None:
                continue
            ys = [pt[1] for poly in cand["polylines"] for pt in poly]
            top = max(top, max(ys) * em)
            bottom = max(bottom, -min(ys) * em)
        return top, bottom

    def _emit_line(
        self,
        records: list[tuple[_TokenSpec, Optional[dict[str, Any]], float, float]],
        line_base_x: float,
        scale: float,
        force_blank: bool = False,
    ) -> None:
        cfg = self.config
        ml, _mr, mt, mb = cfg.margins()
        bottom_limit = PAGE_HEIGHT_MM - mb
        em = cfg.em_mm(scale)
        top_ext, bottom_ext = self._line_extents(records, scale)

        def baseline_for_new_page() -> float:
            return min(mt + top_ext, bottom_limit)

        baseline = baseline_for_new_page() if not self._page_has_line else self._next_baseline
        if self._page_has_line and baseline + bottom_ext > bottom_limit + 1e-9:
            self._page += 1
            self._page_has_line = False
            self._next_baseline = mt
            baseline = baseline_for_new_page()
        if not self._page_has_line and baseline + bottom_ext > bottom_limit:
            baseline = max(mt, bottom_limit - bottom_ext)
            self._warnings.append(
                f"Aviso: línea más alta que el área útil en página {self._page}; se ajusta dentro de página."
            )

        for spec, cand, rel_x, advance in records:
            if cand is None:
                if cfg.on_missing == "skip":
                    self._warnings.append(
                        f"Página {self._page}: texto faltante {spec.text!r} omitido; "
                        f"avanza {advance:.3f} mm sin dibujar."
                    )
                continue
            origin_x = line_base_x + rel_x
            polylines: list[list[tuple[float, float]]] = []
            for polyline in cand["polylines"]:
                polylines.append([
                    (origin_x + pt[0] * em, baseline - pt[1] * em) for pt in polyline
                ])
            entry = _abs_junction(cand["entry"], origin_x, baseline, em)
            exit_ = _abs_junction(cand["exit"], origin_x, baseline, em)
            self._placements.append(Placement(
                text=spec.text,
                variant_id=cand["id"],
                page=self._page,
                x_mm=origin_x,
                y_baseline_mm=baseline,
                scale=scale,
                polylines=polylines,
                entry=entry,
                exit=exit_,
                provenance=copy.deepcopy(cand["provenance"]),
                advance_mm=advance,
            ))

        self._next_baseline = baseline + cfg.line_height_mm(scale)
        self._page_has_line = True

    def _layout_flow(
        self,
        text: str,
        scale: float,
        left_x: float,
        right_x: float,
        wrap: bool = True,
        prefix_marker: Optional[str] = None,
        cont_left_x: Optional[float] = None,
        preserve_leading: bool = False,
    ) -> None:
        cfg = self.config
        window = cfg.anti_repeat_window
        work_state = {"hist": {k: list(v) for k, v in self._state["hist"].items()},
                      "occ": dict(self._state["occ"])}
        em = cfg.em_mm(scale)
        space_adv = cfg.space_width * em
        flow_text = text if preserve_leading else text.lstrip(" \t")
        items = self._flow_items(flow_text, scale)

        cur_left = left_x
        cur_x = left_x
        cur_records: list[tuple[_TokenSpec, Optional[dict[str, Any]], float, float]] = []
        cur_has_content = False
        pending_space = 0.0
        continuation_left = left_x if cont_left_x is None else cont_left_x

        if prefix_marker is not None:
            marker_specs = self._tokenize_word(prefix_marker)
            marker_selected = self._select_tokens(marker_specs, scale, work_state)
            self._commit_records(marker_selected, work_state, window)
            cur_records.extend(marker_selected)
            marker_width = sum(rec[3] for rec in marker_selected)
            continuation_left = (left_x + marker_width + space_adv) if cont_left_x is None else cont_left_x
            cur_x = left_x + marker_width + space_adv
            cur_has_content = True

        def flush_line() -> None:
            nonlocal cur_left, cur_x, cur_records, cur_has_content, pending_space, line_count
            self._emit_line(cur_records, cur_left, scale, force_blank=not cur_records)
            line_count += 1
            cur_left = continuation_left
            cur_x = cur_left
            cur_records = []
            cur_has_content = False
            pending_space = 0.0

        def append_records(records_to_add: list[tuple[_TokenSpec, Optional[dict[str, Any]], float, float]], abs_start_x: float) -> None:
            nonlocal cur_x, cur_has_content, pending_space
            shifted = [(spec, cand, (abs_start_x - cur_left) + rel, adv)
                       for spec, cand, rel, adv in records_to_add]
            cur_records.extend(shifted)
            self._commit_records(records_to_add, work_state, window)
            cur_x = abs_start_x + sum(rec[3] for rec in records_to_add)
            if records_to_add:
                cur_has_content = True
            pending_space = 0.0

        line_count = 0
        for kind, payload in items:
            if kind == "space":
                if cur_has_content:
                    pending_space += float(payload)
                elif preserve_leading:
                    cur_x += float(payload)
                continue

            specs: list[_TokenSpec] = payload
            selected = self._select_tokens(specs, scale, work_state)
            word_width = sum(rec[3] for rec in selected)
            space_before = pending_space if cur_has_content else 0.0
            full_available = right_x - continuation_left

            if wrap and cur_has_content and word_width <= full_available + 1e-9 \
                    and cur_x + space_before + word_width > right_x + 1e-9:
                flush_line()
                selected = self._select_tokens(specs, scale, work_state)
                word_width = sum(rec[3] for rec in selected)
                space_before = 0.0

            if wrap and cur_x + space_before + word_width > right_x + 1e-9:
                # Palabra que no cabe completa en el renglón disponible: se parte por tokens.
                remaining = specs
                if cur_has_content:
                    flush_line()
                offset = 0
                warned_split = False
                while offset < len(remaining):
                    avail_now = right_x - cur_x
                    seg_selected = self._select_tokens(remaining[offset:], scale, work_state)
                    end = offset
                    accum = 0.0
                    while end < len(remaining):
                        adv = seg_selected[end - offset][3]
                        if end > offset and accum + adv > avail_now + 1e-9:
                            break
                        accum += adv
                        end += 1
                        if end - offset == 1 and accum > avail_now + 1e-9:
                            break
                    piece_specs = remaining[offset:end]
                    piece = self._select_tokens(piece_specs, scale, work_state)
                    piece_width = sum(rec[3] for rec in piece)
                    while len(piece_specs) > 1 and cur_x + piece_width > right_x + 1e-9:
                        piece_specs = piece_specs[:-1]
                        piece = self._select_tokens(piece_specs, scale, work_state)
                        piece_width = sum(rec[3] for rec in piece)
                    if not warned_split:
                        preview = text if len(text) <= 30 else text[:27] + "..."
                        self._warnings.append(
                            f"Palabra más larga que el renglón, dividida por tokens: {preview!r}"
                        )
                        warned_split = True
                    append_records(piece, cur_x)
                    offset = end
                    if offset < len(remaining):
                        flush_line()
                word_width = 0.0
                space_before = 0.0
                continue

            append_records(selected, cur_x + space_before)

        if cur_records or not cur_has_content:
            flush_line()
        self._state = work_state

    def compose(self, markdown: str) -> Document:
        """Compone Markdown y devuelve Document(pages, placements, warnings)."""
        if not isinstance(markdown, str):
            raise TypeError("compose(markdown): markdown debe ser str")
        cfg = self.config
        self._placements = []
        self._warnings = []
        self._missing_seen: dict[str, None] = {}
        self._state = {"hist": {}, "occ": {}}
        self._page = 1
        self._page_has_line = False
        _ml, _mr, mt, _mb = cfg.margins()
        self._next_baseline = mt

        blocks = _parse_blocks(markdown, cfg)
        for block in blocks:
            ml, mr, _mt, _mb = cfg.margins()
            left = ml
            right = PAGE_WIDTH_MM - mr
            scale = 1.0
            prefix = None
            cont_left = None
            wrap = True

            if block.kind == "heading":
                scale = cfg.heading_scales[block.level]
                content = _strip_inline_markdown(block.text)
            elif block.kind == "paragraph":
                content = _strip_inline_markdown(block.text)
            elif block.kind == "quote":
                left = ml + block.indent_mm
                content = _strip_inline_markdown(block.text)
            elif block.kind == "list":
                left = ml + block.indent_mm
                prefix = block.marker
                content = _strip_inline_markdown(block.text)
                cont_left = None
            elif block.kind == "code":
                scale = cfg.code_scale
                for raw_line in block.lines:
                    self._layout_flow(raw_line, scale, left, right, wrap=False, preserve_leading=True)
                self._next_baseline += cfg.block_gap_lines * cfg.line_height_mm(scale)
                continue
            else:
                content = block.text

            if block.kind == "list" and prefix is not None:
                # Calcula sangría francesa a partir del avance real del marcador.
                probe_state = {"hist": {k: list(v) for k, v in self._state["hist"].items()},
                               "occ": dict(self._state["occ"])}
                marker_probe = self._select_tokens(self._tokenize_word(prefix), scale, probe_state)
                marker_advance = sum(rec[3] for rec in marker_probe)
                cont_left = left + marker_advance + cfg.space_width * cfg.em_mm(scale)

            self._layout_flow(content, scale, left, right, wrap=wrap,
                              prefix_marker=prefix, cont_left_x=cont_left)
            self._next_baseline += cfg.block_gap_lines * cfg.line_height_mm(scale)

        if cfg.on_missing == "error" and self._missing_seen:
            raise MissingGlyphError(list(self._missing_seen.keys()))

        return Document(
            pages=max(1, self._page),
            placements=self._placements,
            warnings=list(self._warnings),
            config=copy.deepcopy(cfg),
            page_width_mm=PAGE_WIDTH_MM,
            page_height_mm=PAGE_HEIGHT_MM,
        )


def _fmt3(value: float) -> str:
    rounded = round(float(value), 3)
    if rounded == 0.0:
        rounded = 0.0
    return f"{rounded:.3f}"


def _clean_comment(value: Any) -> str:
    return str(value).replace("\r", " ").replace("\n", " ")


def to_gcode(documento: Document, config: Optional[Config] = None) -> str:
    """Convierte un Document a G-code (G21, G90, Z para pluma, origen abajo-izquierda)."""
    if not isinstance(documento, Document):
        raise TypeError("to_gcode espera un Document")
    cfg = config if config is not None else documento.config
    height = documento.page_height_mm
    width = documento.page_width_mm
    total_pages = max([max(1, int(documento.pages))] + [p.page for p in documento.placements])

    by_page: dict[int, list[Placement]] = {i: [] for i in range(1, total_pages + 1)}
    for placement in documento.placements:
        by_page.setdefault(placement.page, []).append(placement)

    lines = [
        "; md2gcode",
        f"; pages {total_pages}; page size {_fmt3(width)} x {_fmt3(height)} mm",
        "G21",
        "G90",
        "; pen up",
        f"G0 Z{_fmt3(cfg.z_up)}",
    ]
    pen_is_up = True

    def pen_up() -> None:
        nonlocal pen_is_up
        if not pen_is_up:
            lines.append("; pen up")
            lines.append(f"G0 Z{_fmt3(cfg.z_up)}")
            pen_is_up = True

    def pen_down() -> None:
        nonlocal pen_is_up
        if pen_is_up:
            lines.append("; pen down")
            lines.append(f"G0 Z{_fmt3(cfg.z_down)}")
            pen_is_up = False

    for page_num in range(1, total_pages + 1):
        if page_num > 1:
            pen_up()
            if cfg.page_pause:
                lines.append("M0")
        lines.append(f"; page {page_num} of {total_pages} size {_fmt3(width)} x {_fmt3(height)} mm")
        for placement in by_page.get(page_num, []):
            sample_id = placement.provenance.get("sample_id", "") if isinstance(placement.provenance, dict) else ""
            lines.append(
                f"; token text={_clean_comment(placement.text)} "
                f"variant_id={_clean_comment(placement.variant_id)} "
                f"sample_id={_clean_comment(sample_id)}"
            )
            for polyline in placement.polylines:
                if len(polyline) < 2:
                    continue
                pen_up()
                x0, y0 = polyline[0]
                y0_g = height - y0
                lines.append(f"G0 X{_fmt3(x0)} Y{_fmt3(y0_g)} F{_fmt3(cfg.travel_feed)}")
                pen_down()
                for x, y in polyline[1:]:
                    y_g = height - y
                    lines.append(f"G1 X{_fmt3(x)} Y{_fmt3(y_g)} F{_fmt3(cfg.draw_feed)}")
        pen_up()

    pen_up()
    lines.append(f"G0 Z{_fmt3(cfg.z_up)}")
    lines.append(f"G0 X{_fmt3(cfg.park_x_mm)} Y{_fmt3(cfg.park_y_mm)} F{_fmt3(cfg.travel_feed)}")
    lines.append("M2")
    return "\n".join(lines) + "\n"


def pdf_bytes(documento: Document, config: Optional[Config] = None) -> bytes:
    """Genera PDF 1.4 Carta con solo trazos vectoriales y xref calculado en bytes."""
    if not isinstance(documento, Document):
        raise TypeError("pdf_bytes espera un Document")
    cfg = config if config is not None else documento.config
    height_mm = documento.page_height_mm
    total_pages = max([max(1, int(documento.pages))] + [p.page for p in documento.placements])
    by_page: dict[int, list[Placement]] = {i: [] for i in range(1, total_pages + 1)}
    for placement in documento.placements:
        by_page.setdefault(placement.page, []).append(placement)

    # IDs: 1 catalog, 2 pages; por página se asignan objeto de página y contenido.
    page_obj_ids = [3 + 2 * i for i in range(total_pages)]
    content_obj_ids = [4 + 2 * i for i in range(total_pages)]
    objects: dict[int, bytes] = {}
    objects[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    kids = " ".join(f"{oid} 0 R" for oid in page_obj_ids)
    objects[2] = f"<< /Type /Pages /Kids [{kids}] /Count {total_pages} >>".encode("ascii")

    lw_pt = cfg.line_width_mm * MM_TO_PT
    for index in range(total_pages):
        page_num = index + 1
        page_id = page_obj_ids[index]
        content_id = content_obj_ids[index]
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PDF_WIDTH_PT} {PDF_HEIGHT_PT}] "
            f"/Resources << >> /Contents {content_id} 0 R >>"
        ).encode("ascii")

        commands = ["q", f"{lw_pt:.4f} w", "1 J", "1 j"]
        for placement in by_page.get(page_num, []):
            for polyline in placement.polylines:
                if len(polyline) < 2:
                    continue
                coords: list[str] = []
                for point_index, (x_mm, y_mm) in enumerate(polyline):
                    x_pt = x_mm * MM_TO_PT
                    y_pt = (height_mm - y_mm) * MM_TO_PT
                    coords.append(f"{x_pt:.3f} {y_pt:.3f} {'m' if point_index == 0 else 'l'}")
                commands.append("\n".join(coords) + "\nS")
        commands.append("Q\n")
        stream = "\n".join(commands).encode("ascii")
        header = f"<< /Length {len(stream)} >>\nstream\n".encode("ascii")
        objects[content_id] = header + stream + b"endstream"

    max_obj = max(objects)
    buf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0] * (max_obj + 1)
    for obj_id in range(1, max_obj + 1):
        offsets[obj_id] = len(buf)
        buf.extend(f"{obj_id} 0 obj\n".encode("ascii"))
        buf.extend(objects[obj_id])
        buf.extend(b"\nendobj\n")

    xref_offset = len(buf)
    buf.extend(f"xref\n0 {max_obj + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for obj_id in range(1, max_obj + 1):
        buf.extend(f"{offsets[obj_id]:010d} 00000 n \n".encode("ascii"))
    buf.extend(
        f"trailer\n<< /Size {max_obj + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode("ascii")
    )
    return bytes(buf)


def _write_text_destination(destination: Any, text: str) -> None:
    if hasattr(destination, "write"):
        destination.write(text)
    else:
        Path(destination).write_text(text, encoding="utf-8")


def _write_bytes_destination(destination: Any, data: bytes) -> None:
    if hasattr(destination, "write"):
        destination.write(data)
    else:
        Path(destination).write_bytes(data)


def write_pdf(documento: Document, ruta: os.PathLike[str] | str | Any) -> None:
    """Escribe el PDF de ``documento`` en ``ruta`` (o objeto binario con write)."""
    data = pdf_bytes(documento)
    _write_bytes_destination(ruta, data)


def _load_bank_argument(banco_json: Any) -> GlyphBank:
    if isinstance(banco_json, GlyphBank):
        return banco_json
    if isinstance(banco_json, dict):
        return GlyphBank.from_dict(banco_json)
    if isinstance(banco_json, os.PathLike):
        return GlyphBank.load(banco_json)
    if isinstance(banco_json, str):
        stripped = banco_json.lstrip()
        if stripped.startswith("{"):
            try:
                data = json.loads(banco_json)
            except json.JSONDecodeError as exc:
                raise ValueError(f"JSON de banco inválido: {exc.msg}") from exc
            return GlyphBank.from_dict(data)
        return GlyphBank.load(banco_json)
    raise TypeError("banco_json debe ser GlyphBank, dict, ruta JSON o texto JSON")


def _load_markdown_argument(md: Any) -> str:
    if isinstance(md, os.PathLike):
        return Path(md).read_text(encoding="utf-8")
    if isinstance(md, str):
        if "\n" not in md and "\r" not in md and len(md) < 240:
            try:
                candidate = Path(md)
                if candidate.is_file():
                    return candidate.read_text(encoding="utf-8")
            except OSError:
                pass
        return md
    raise TypeError("md debe ser texto Markdown o ruta a archivo .md")


def convert(md: Any, banco_json: Any, gcode: Any, pdf: Any, config: Optional[Config] = None) -> Document:
    """Compone y escribe G-code y PDF. Ante faltantes en modo error no escribe nada.

    ``md`` puede ser texto Markdown o ruta; ``banco_json`` puede ser GlyphBank,
    dict, ruta o texto JSON; ``gcode`` y ``pdf`` son rutas o objetos con ``write``.
    """
    cfg = config if config is not None else Config()
    markdown = _load_markdown_argument(md)
    bank = _load_bank_argument(banco_json)
    document = Composer(bank, cfg).compose(markdown)
    # Ambos resultados se materializan antes de tocar cualquier destino.
    gcode_text = to_gcode(document)
    pdf_data = pdf_bytes(document)
    _write_text_destination(gcode, gcode_text)
    _write_bytes_destination(pdf, pdf_data)
    return document


def build_arg_parser() -> argparse.ArgumentParser:
    defaults = Config()
    parser = argparse.ArgumentParser(
        prog="md2gcode.py",
        description="Compone Markdown con un banco de variantes real y genera G-code y PDF Carta.",
    )
    parser.add_argument("input", metavar="entrada.md", help="archivo Markdown de entrada")
    parser.add_argument("--bank", required=True, help="archivo JSON del banco de variantes")
    parser.add_argument("--gcode", required=True, help="ruta de salida .gcode")
    parser.add_argument("--pdf", required=True, help="ruta de salida .pdf")
    parser.add_argument("--seed", type=int, default=defaults.seed, help="semilla de selección determinista")
    parser.add_argument("--size-mm", type=float, default=defaults.size_mm, help="tamaño em en mm")
    parser.add_argument("--margin-mm", type=float, default=defaults.margin_mm, help="margen uniforme en mm")
    parser.add_argument("--on-missing", choices=("error", "skip"), default=defaults.on_missing,
                        help="política ante textos sin variante")
    parser.add_argument("--no-page-pause", action="store_true", help="no emitir M0 entre páginas")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        cfg = Config(
            seed=args.seed,
            size_mm=args.size_mm,
            margin_mm=args.margin_mm,
            on_missing=args.on_missing,
            page_pause=not args.no_page_pause,
        )
        markdown = Path(args.input).read_text(encoding="utf-8")
        bank = GlyphBank.load(args.bank)
        document = convert(markdown, bank, args.gcode, args.pdf, cfg)
    except MissingGlyphError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except (ValueError, OSError, TypeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    for warning in document.warnings:
        print(warning, file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
