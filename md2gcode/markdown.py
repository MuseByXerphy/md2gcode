"""Parser Markdown (mistune) a bloques; parseo de plot y coords. (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

import math
import re
from typing import List

try:
    import mistune
    from mistune.plugins.table import table as _table_plugin
except ImportError:
    # Una librería no debe terminar el proceso al importar (hallazgo
    # Claude §6, Bajo): quien importa decide qué hacer con el error.
    raise ImportError("ERROR: instala mistune →  pip install mistune")
from . import config
from .model import Block


def _text_of(node) -> str:
    if isinstance(node, dict):
        t = node.get("type", "")
        if t == "text":
            return node.get("raw", "")
        if t in ("softbreak", "linebreak"):
            return " "
        if t == "code_span":
            return node.get("raw", "")
        return _text_of(node.get("children") or [])
    if isinstance(node, list):
        return "".join(_text_of(c) for c in node)
    return ""


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


_BLANK_RE = re.compile(r"^BLANCO(\d+)$")


def parse_md(md_text: str, blank: bool = False) -> List[Block]:
    parser = mistune.create_markdown(renderer="ast", plugins=[_table_plugin])
    blocks = _walk(parser(md_text))
    if not blank:
        return blocks
    # BLANCOnn: un párrafo aislado "BLANCOnn" reserva nn mm de página
    # totalmente vacíos (sin trazo alguno). Antes lo hacía run_realista.py
    # parcheando parse_md; ahora es una opción nativa del parser.
    out: List[Block] = []
    for b in blocks:
        mo = _BLANK_RE.match(b.text.strip()) if b.kind == "paragraph" and b.text else None
        if mo:
            out.append(Block(kind="blank", text=mo.group(1)))
        else:
            out.append(b)
    return out


def _walk(nodes) -> List[Block]:
    out: List[Block] = []
    if not nodes:
        return out

    for node in nodes:
        t = node.get("type", "")

        if t == "blank_line":
            if not out or out[-1].kind != "spacer":
                out.append(Block(kind="spacer"))

        elif t == "heading":
            level = node["attrs"]["level"]
            text  = _clean(_text_of(node.get("children", [])))
            out.append(Block(kind=f"h{min(level, 3)}", text=text))

        elif t == "paragraph":
            text = _clean(_text_of(node.get("children", [])))
            # LaTeX: se preserva por concatenación de los hijos text
            # (_text_of); NO hay rama raw_para: en el AST de mistune el
            # nodo paragraph no trae "raw" (solo los nodos text lo traen),
            # así que node.get("raw", "") siempre era "" y esa rama era
            # código muerto (P2). La prueba de LaTeX dentro de listas
            # (probar_equivalencia.py) cubre que $...$ sobrevive en listas.
            if text:
                out.append(Block(kind="paragraph", text=text))

        elif t == "list":
            ordered = node.get("attrs", {}).get("ordered", False)
            for idx, item in enumerate(node.get("children", []), 1):
                if item.get("type") == "list_item":
                    text = _clean(_text_of(item.get("children", [])))
                    if text:
                        prefix = f"{idx}." if ordered else "•"
                        out.append(Block(kind="list_item", text=f"{prefix} {text}"))

        elif t == "block_code":
            lang = (node.get("attrs") or {}).get("info", "").strip().lower()
            raw  = node.get("raw", "")
            if lang == "plot":
                cfg = _parse_plot_block(raw)
                out.append(Block(kind="plot", plot_cfg=cfg))
            elif lang in ("coords", "form", "campos"):
                flds = _parse_coords_block(raw)
                out.append(Block(kind="coords", fields=flds))
            else:
                text = _clean(raw)
                if text:
                    out.append(Block(kind="paragraph", text=text))

        elif t == "thematic_break":
            out.append(Block(kind="hrule"))

        elif t == "block_quote":
            text = _clean(_text_of(node.get("children", [])))
            if text:
                out.append(Block(kind="paragraph", text="> " + text))

        elif t == "table":
            rows:   List[List[str]] = []
            aligns: List[str]       = []
            head = next((c for c in node["children"] if c["type"] == "table_head"), None)
            body = next((c for c in node["children"] if c["type"] == "table_body"), None)
            if head:
                cells = head.get("children", [])
                rows.append([_clean(_text_of(c.get("children", []))) for c in cells])
                aligns = [c["attrs"].get("align") or "left" for c in cells]
            if body:
                for tr in body.get("children", []):
                    if tr.get("type") == "table_row":
                        rows.append([
                            _clean(_text_of(c.get("children", [])))
                            for c in tr.get("children", [])
                        ])
            if rows:
                out.append(Block(kind="table", rows=rows, aligns=aligns))

        else:
            kids = node.get("children")
            if isinstance(kids, list):
                out.extend(_walk(kids))

    return out


def _subst_consts(val: str) -> str:
    """Sustituye pi/e por su valor numérico SOLO como palabra completa.

    El código anterior hacía val.replace("pi", ...).replace("e", ...),
    que rompía la notación científica: xrange = -1e-3, 1e-3 se convertía
    en basura (la "e" de 1e-3 se sustituía por 2.718...) y el float()
    fallaba en silencio dejando el rango por defecto (P1). Con \b no se
    toca la "e" de 1e-3 (entre dígitos no hay límite de palabra) ni la
    de "exp" o "sqrt".
    """
    val = re.sub(r"\bpi\b", repr(math.pi), val)
    val = re.sub(r"\be\b", repr(math.e), val)
    return val


def _parse_range(val: str, key: str, default: tuple) -> tuple:
    """Parsea "a, b" (con pi/e como palabra) y valida a < b (P8)."""
    parts = _subst_consts(val).split(",")
    try:
        lo, hi = float(parts[0]), float(parts[1])
    except Exception:
        print(f"[!] {key} inválido ({val!r}); se usa el valor por defecto {default}")
        return default
    if not (lo < hi):
        raise ValueError(f"{key} inválido en el bloque plot: {lo} debe ser < {hi} (recibido {val!r})")
    return (lo, hi)


def _parse_plot_block(raw: str) -> dict:
    """
    Parsea el contenido de un bloque ```plot```.
    Formato libre, una directiva por línea:
        y = sin(x); cos(x)
        xrange = -pi, pi
        yrange = -1.5, 1.5
        width  = 80
        height = 50
        samples = 300
        xlabel = x
        ylabel = y
        title  = Mi gráfica

    Topes (anti-DoS, hallazgo Claude §6): samples se limita a
    config.PLOT_MAX_SAMPLES (5000) y width/height a
    config.PLOT_MAX_MM (500 mm); valores mayores se recortan en
    silencio al parsear y de forma defensiva al renderizar.
    """
    cfg: dict = {
        "exprs":   ["x"],
        "xrange":  (-math.pi, math.pi),
        "yrange":  None,
        "width":   80.0,
        "height":  50.0,
        "samples": 300,
        "xlabel":  "",
        "ylabel":  "",
        "title":   "",
    }
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip().lower()
        val = val.strip()
        if key == "y":
            cfg["exprs"] = [e.strip() for e in val.split(";") if e.strip()]
        elif key == "xrange":
            cfg["xrange"] = _parse_range(val, "xrange", cfg["xrange"])
        elif key == "yrange":
            cfg["yrange"] = _parse_range(val, "yrange", cfg["yrange"])
        elif key == "width":
            try:
                cfg["width"] = min(max(1.0, float(val)), config.PLOT_MAX_MM)
            except Exception:
                pass
        elif key == "height":
            try:
                cfg["height"] = min(max(1.0, float(val)), config.PLOT_MAX_MM)
            except Exception:
                pass
        elif key == "samples":
            try:
                cfg["samples"] = min(max(10, int(val)), config.PLOT_MAX_SAMPLES)
            except Exception:
                pass
        elif key == "xlabel":
            cfg["xlabel"] = val
        elif key == "ylabel":
            cfg["ylabel"] = val
        elif key == "title":
            cfg["title"] = val
    return cfg


# ─── helper: parse bloque coords / form (relleno por coordenadas) ───────────

# Acepta valores entre comillas (para que puedan contener comas, p.ej.
# text="Pérez, Juan") o sin comillas (cortando en la siguiente coma).
_FIELD_KV_RE = re.compile(
    r'(\w+)\s*=\s*("(?:[^"\\]|\\.)*"|\'(?:[^\'\\]|\\.)*\'|[^,]+)'
)


def _parse_field_line(line: str) -> dict:
    """Parsea UNA línea 'clave=valor, clave=valor, ...' de un campo de
    coordenadas. Las claves se normalizan a minúsculas; los valores entre
    comillas se desentrecomillan y \\n se convierte en salto de línea real."""
    out: dict = {}
    for m in _FIELD_KV_RE.finditer(line):
        key = m.group(1).strip().lower()
        val = m.group(2).strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        out[key] = val.replace("\\n", "\n")
    return out


def _parse_coords_block(raw: str) -> List[dict]:
    """
    Parsea el contenido de un bloque ```coords``` (alias: ```form```,
    ```campos```). Una línea = un campo de texto en una posición EXACTA
    (mm) de la página, pensado para rellenar formularios/formatos ya
    impresos en papel:

        x=20, y=190, text=Juan Perez Garcia, size=5
        x=20, y=180, text="01/06/2026", size=4.5, align=left
        x=150, y=180, text=CDMX, size=4.5, align=right
        x=20, y=150, text="Comentario que se ajusta solo", size=4, max_width=80

    Claves soportadas por campo:
        x, y          posición en mm del punto de referencia (obligatorias).
                      El origen (0,0) es la esquina INFERIOR IZQUIERDA de la
                      hoja; x crece a la derecha, y crece hacia arriba.
                      Es la línea base IZQUIERDA del texto, salvo que se
                      use align=center/right (ver abajo).
        text          texto a trazar (obligatorio). Usa \\n para forzar un
                      salto de línea manual dentro del mismo campo.
        size          altura de letra en mm (por defecto 5.0).
        align         left | center | right — de qué lado de (x, y) se
                      ancla el texto (por defecto left).
        angle         rotación en grados, sentido antihorario, alrededor
                      de (x, y) (por defecto 0 — horizontal).
        max_width     si se indica (mm), el texto se ajusta automáticamente
                      a varias líneas para no superar este ancho.
        line_height   alto de línea en mm para texto multilínea (por
                      defecto se calcula igual que el resto del documento).
    """
    fields: List[dict] = []
    for line in raw.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        f = _parse_field_line(line)
        if "x" in f and "y" in f and "text" in f:
            fields.append(f)
        elif f:
            print(f"[!] Campo de coordenadas ignorado (falta x/y/text): {line!r}")
    return fields
