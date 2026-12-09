"""API pública: render_pages, convert, render_fields, convert_fields. (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

from pathlib import Path
import re
import warnings
from typing import Dict, List, Optional, Tuple

from . import config
from .config import _configure_page
from .fields import _apply_row_to_fields, _read_csv_rows, field_to_segments, load_fields_file
from .fonts import DEFAULT_FONT, FONTS, TextEngine
from .jitter import HumanJitterConfig
from .latex import _HAS_MPL
from .layout import Layout
from .markdown import parse_md
from .model import Segment
from .optimize import process_segments
from .writers import GCodeWriter, PDFWriter, _HAS_REPORTLAB


def _resolve_font_key(font_key: str) -> str:
    """Fuente desconocida: avisa (warnings.warn) en vez de caer en
    silencio a sans (M4). Devuelve la clave válida a usar."""
    if font_key in FONTS:
        return font_key
    warnings.warn(
        f"Fuente desconocida: {font_key!r}; se usa '{DEFAULT_FONT}' "
        f"(válidas: {sorted(FONTS)})", UserWarning, stacklevel=3)
    return DEFAULT_FONT


def _check_strict_font(font_key: str, font_path: Optional[str], eng: "TextEngine",
                       strict_font: bool) -> None:
    """Modo estricto de fuente (B6): si strict_font es
    True y se pidió una fuente personalizada (font con 'custom', o
    --font-path explícito) y no se pudo cargar su JSON, falla con
    ValueError en vez de caer a sans y trazar un trabajo físico con la
    letra equivocada. Con strict_font=False (por defecto) el
    comportamiento es el de siempre: aviso y respaldo a sans."""
    if not strict_font:
        return
    needs_custom = bool(font_path) or bool(FONTS[font_key].get("custom"))
    if needs_custom and getattr(eng, "_custom", None) is None:
        raise ValueError(
            f"No se pudo cargar la fuente personalizada pedida "
            f"(font={font_key!r}, font_path={font_path!r}): el JSON no "
            f"existe o no es válido. Con strict_font=True no se cae a "
            f"'sans'; revisa la ruta antes de enviar nada al plotter.")


def _validate_output_format(output_format: str) -> str:
    """Un formato desconocido es ValueError, no un fallback silencioso
    a gcode (B4)."""
    if output_format not in ("gcode", "pdf"):
        raise ValueError(
            f"Formato de salida desconocido: {output_format!r} "
            f"(válidos: 'gcode', 'pdf')")
    return output_format


def _resolve_out_dir(src: Path, output_dir: str) -> Path:
    """Carpeta de salida: un --output-dir relativo se resuelve respecto
    al archivo de entrada, no al directorio actual (ver README); una
    ruta absoluta se usa tal cual. La crean convert() y
    convert_fields() con la misma lógica (antes duplicada)."""
    out_dir = (src.parent / output_dir) if not Path(output_dir).is_absolute() else Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    return out_dir


def _pen_events(gcode: str) -> Tuple[int, int]:
    """Cuenta pen-down y total comandos de movimiento."""
    downs = gcode.count(f"Z{config.PEN_DOWN_Z:.1f}")
    moves = sum(1 for ln in gcode.splitlines() if ln.startswith(("G0 X", "G1 X")))
    return downs, moves


_GCODE_XY_RE = re.compile(r"^G[01]\s+X([-\d.]+)\s+Y([-\d.]+)")
_GCODE_Z_RE  = re.compile(r"^G[01]\s+Z([-\d.]+)")


def parse_gcode_strokes(gcode: str) -> List[List[Tuple[float, float]]]:
    """
    Reconstruye las polilíneas de "pluma abajo" a partir de un texto G-code
    ya generado por este programa (sin tocar las clases internas de
    layout). Se usa para dibujar la vista previa en la GUI: cada elemento
    devuelto es una lista de puntos (x, y) en mm que representan un trazo
    continuo de tinta sobre el papel.
    """
    strokes: List[List[Tuple[float, float]]] = []
    cur:     List[Tuple[float, float]] = []
    pen_down = False
    last_xy: Optional[Tuple[float, float]] = None

    for raw_line in gcode.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";"):
            continue

        mz = _GCODE_Z_RE.match(line)
        if mz:
            z_val = float(mz.group(1))
            if line.startswith("G1") and z_val <= config.PEN_DOWN_Z + 1e-6:
                pen_down = True
                cur = [last_xy] if last_xy else []
            else:
                if pen_down and len(cur) >= 2:
                    strokes.append(cur)
                pen_down = False
                cur = []
            continue

        mxy = _GCODE_XY_RE.match(line)
        if mxy:
            last_xy = (float(mxy.group(1)), float(mxy.group(2)))
            if pen_down:
                cur.append(last_xy)

    if pen_down and len(cur) >= 2:
        strokes.append(cur)

    return strokes


def render_pages(
    md_text:      str,
    font_key:     str   = DEFAULT_FONT,
    merge_gap:    float = config.DEFAULT_MERGE_GAP,
    orientation:  str   = "portrait",
    human_jitter: Optional[HumanJitterConfig] = None,
    output_format: str  = "gcode",
    # Opciones nuevas (todas con default = comportamiento original):
    font_path:    Optional[str] = None,   # ruta explícita al JSON de la fuente
    blank_blocks: bool = False,           # párrafos BLANCOnn -> espacio vacío
    natural_inicio: Optional[float] = None,  # jitter natural por bloque
    natural_resto: Optional[float] = None,
    bloques_cero: int = 0,
    pdf_writer_cls=None,                  # clase escritora de PDF (p. ej. realista)
    pdf_writer_kwargs: Optional[Dict] = None,
    strict_font: bool = False,            # B6: fallar si la fuente pedida no cargó
    ecuaciones_manuscritas: bool = False, # R2: compositor manuscrito opt-in
) -> List:
    """
    Núcleo de la conversión, sin tocar disco: toma texto Markdown ya leído
    y devuelve la lista de páginas (una cadena de G-code por página, o un
    PDF ya serializado en un único elemento de bytes si
    output_format="pdf").

    Usa los valores ACTUALES de CAP_H, LINE_GAP_RATIO y márgenes globales,
    por lo que basta llamar a set_cap_heights()/set_line_gap_ratio()/
    set_page_margins() antes de invocarla (así es como la GUI previsualiza
    cambios de parámetros sin escribir archivos).

    Un formato de salida desconocido lanza ValueError (no cae a gcode);
    una fuente desconocida avisa con warnings.warn y usa 'sans'.
    Con strict_font=True, una fuente personalizada que no cargó lanza
    ValueError en vez de caer a 'sans'.
    """
    _configure_page(orientation)
    output_format = _validate_output_format(output_format)

    font_key = _resolve_font_key(font_key)
    blocks   = parse_md(md_text, blank=blank_blocks)

    jitter_cfg = human_jitter if human_jitter is not None else HumanJitterConfig(enabled=False)

    eng    = TextEngine(font_key, jitter=jitter_cfg, font_path=font_path)
    _check_strict_font(font_key, font_path, eng, strict_font)
    layout = Layout(eng, merge_gap=merge_gap, output_format=output_format,
                    natural_inicio=natural_inicio, natural_resto=natural_resto,
                    bloques_cero=bloques_cero,
                    pdf_writer_cls=pdf_writer_cls,
                    pdf_writer_kwargs=pdf_writer_kwargs,
                    ecuaciones_manuscritas=ecuaciones_manuscritas)
    return layout.run(blocks, font_name=font_key)


def convert(
    md_path:     str,
    font_key:    str   = DEFAULT_FONT,
    output_dir:  str   = "gcode",
    merge_gap:   float = config.DEFAULT_MERGE_GAP,
    orientation: str   = "portrait",
    human_jitter: Optional[HumanJitterConfig] = None,
    output_format: str = "gcode",
    font_path:    Optional[str] = None,
    blank_blocks: bool = False,
    natural_inicio: Optional[float] = None,
    natural_resto: Optional[float] = None,
    bloques_cero: int = 0,
    pdf_writer_cls=None,
    pdf_writer_kwargs: Optional[Dict] = None,
    verbose: bool = False,                # M1: False = no imprime el resumen
    strict_font: bool = False,            # B6: fallar si la fuente pedida no cargó
    encoding_errors: str = "strict",      # B5: UTF-8 estricto por defecto
    ecuaciones_manuscritas: bool = False, # R2: compositor manuscrito opt-in
) -> List[Path]:
    """Convierte un .md a .gcode/.pdf. Con verbose=False (por defecto) no
    imprime nada; la CLI pasa verbose=True. Un formato desconocido lanza
    ValueError; una fuente desconocida avisa y usa 'sans'."""
    src = Path(md_path)
    if not src.exists():
        raise FileNotFoundError(f"No existe: {src}")

    output_format = _validate_output_format(output_format)
    if output_format == "pdf" and not _HAS_REPORTLAB:
        raise RuntimeError(
            "reportlab no está instalado — instala con: pip install reportlab"
        )

    # Carpeta de salida: relativa al MD o ruta absoluta si empieza con /
    out_dir = _resolve_out_dir(src, output_dir)

    font_key    = _resolve_font_key(font_key)
    font_label  = f"{font_key} ({font_path or FONTS[font_key].get('custom') or FONTS[font_key]['hershey']})"
    try:
        md_text = src.read_text(encoding="utf-8", errors=encoding_errors)
    except UnicodeDecodeError as exc:
        raise ValueError(
            f"El archivo {src} no es UTF-8 válido ({exc}); "
            f"guárdalo como UTF-8 o pasa encoding_errors='replace' "
            f"para tolerar bytes inválidos.") from exc
    jitter_cfg  = human_jitter if human_jitter is not None else HumanJitterConfig(enabled=False)

    pages = render_pages(
        md_text, font_key=font_key, merge_gap=merge_gap,
        orientation=orientation, human_jitter=jitter_cfg,
        output_format=output_format, font_path=font_path,
        blank_blocks=blank_blocks,
        natural_inicio=natural_inicio, natural_resto=natural_resto,
        bloques_cero=bloques_cero,
        pdf_writer_cls=pdf_writer_cls, pdf_writer_kwargs=pdf_writer_kwargs,
        strict_font=strict_font,
        ecuaciones_manuscritas=ecuaciones_manuscritas,
    )

    produced: List[Path] = []
    total_downs: Optional[int] = None
    total_moves: Optional[int] = None

    if output_format == "pdf":
        pdf_bytes = pages[0] if pages else b""
        target = out_dir / f"{src.stem}.pdf"
        target.write_bytes(pdf_bytes)
        produced.append(target)
    else:
        for i, gcode in enumerate(pages, 1):
            if len(pages) == 1:
                name = f"{src.stem}.gcode"
            else:
                name = f"{src.stem}_p{i:03d}.gcode"
            target = out_dir / name
            target.write_text(gcode, encoding="utf-8")
            produced.append(target)

        # Estadísticas (solo tienen sentido para G-code)
        total_downs = sum(_pen_events(p.read_text(encoding="utf-8"))[0] for p in produced)
        total_moves = sum(_pen_events(p.read_text(encoding="utf-8"))[1] for p in produced)

    if verbose:
        print(f"\n[OK]  {src.name}")
        print(f"      Fuente       : {font_label}")
        print(f"      Formato      : {output_format}")
        print(f"      Orientación  : {orientation}  ({config.AREA_W:.0f}×{config.AREA_H:.0f} mm)")
        print(f"      LaTeX        : {'sí (matplotlib)' if _HAS_MPL else 'no (instala matplotlib)'}")
        print(f"      Páginas      : {len(produced)}")
        print(f"      Carpeta      : {out_dir}/")
        if total_downs is not None:
            print(f"      Pen-down     : {total_downs}  (menos = menos rebotes)")
            print(f"      Movimientos  : {total_moves}")
        print(f"      Merge gap    : {merge_gap} mm")
        if jitter_cfg.enabled:
            print(f"      Trazo humano : ACTIVADO  (jitter={jitter_cfg.jitter_amp}mm, "
                  f"baseline={jitter_cfg.baseline_amp}mm, slant={jitter_cfg.slant_jitter}°, "
                  f"seed={jitter_cfg.seed})")
        else:
            print("      Trazo humano : desactivado")
        print()
        for t in produced:
            print(f"      → {t.name}")

    return produced


def render_fields(
    fields:       List[dict],
    font_key:     str   = DEFAULT_FONT,
    merge_gap:    float = config.DEFAULT_MERGE_GAP,
    orientation:  str   = "portrait",
    human_jitter: Optional[HumanJitterConfig] = None,
    output_format: str  = "gcode",
    font_path:    Optional[str] = None,
    strict_font: bool = False,
) -> List:
    """
    Núcleo del modo "por coordenadas": sin tocar disco y sin pasar por
    Markdown. Toma una lista de campos (dicts con x, y, text, ...; ver
    _parse_coords_block para las claves soportadas) y devuelve una lista
    de UNA sola página — una cadena de G-code, o un único PDF en bytes si
    output_format="pdf" — con cada texto trazado en su posición exacta.

    Es la contraparte de render_pages() para el caso en que no hay un
    documento que fluya, solo un conjunto de datos que hay que colocar
    sobre un formulario o formato ya impreso en papel.
    """
    _configure_page(orientation)
    output_format = _validate_output_format(output_format)
    font_key   = _resolve_font_key(font_key)
    jitter_cfg = human_jitter if human_jitter is not None else HumanJitterConfig(enabled=False)
    eng = TextEngine(font_key, jitter=jitter_cfg, font_path=font_path)
    _check_strict_font(font_key, font_path, eng, strict_font)

    segs: List[Segment] = []
    for f in fields:
        segs.extend(field_to_segments(eng, f))
    segs = process_segments(segs, merge_gap)

    if output_format == "pdf":
        if not _HAS_REPORTLAB:
            raise RuntimeError(
                "reportlab no está instalado — instala con: pip install reportlab"
            )
        w = PDFWriter(page=1, font_name=font_key)
        w.header()
        w.emit(segs)
        w.footer()
        return [w.get()]

    w = GCodeWriter(page=1, font_name=font_key)
    w.header()
    w.emit(segs)
    w.footer()
    return [w.get()]


def convert_fields(
    fields_path:  str,
    data_path:    Optional[str] = None,
    font_key:     str   = DEFAULT_FONT,
    output_dir:   str   = "gcode",
    merge_gap:    float = config.DEFAULT_MERGE_GAP,
    orientation:  str   = "portrait",
    human_jitter: Optional[HumanJitterConfig] = None,
    output_format: str  = "gcode",
    font_path:    Optional[str] = None,
    verbose: bool = False,
    strict_font: bool = False,
) -> List[Path]:
    """
    Convierte un archivo de "campos de formulario" (plantilla de
    coordenadas, ver load_fields_file) en uno o varios archivos
    .gcode/.pdf, sin necesidad de un documento Markdown.

    - Sin data_path: genera UNA copia usando los textos literales del
      archivo de campos (para rellenar un formulario una sola vez).
    - Con data_path (CSV con cabecera): genera UNA copia POR FILA del
      CSV, sustituyendo marcadores {columna} en los textos de la
      plantilla. Pensado para rellenar el mismo formulario muchas veces
      con datos distintos (nombres, fechas, folios...).
    """
    src = Path(fields_path)
    if not src.exists():
        raise FileNotFoundError(f"No existe: {src}")

    output_format = _validate_output_format(output_format)
    if output_format == "pdf" and not _HAS_REPORTLAB:
        raise RuntimeError(
            "reportlab no está instalado — instala con: pip install reportlab"
        )

    out_dir = _resolve_out_dir(src, output_dir)

    font_key       = _resolve_font_key(font_key)
    template_fields = load_fields_file(str(src))
    if not template_fields:
        raise ValueError(
            f"El archivo de campos no contiene campos válidos (x, y, text): {src}"
        )
    jitter_cfg = human_jitter if human_jitter is not None else HumanJitterConfig(enabled=False)

    rows: List[Optional[Dict[str, str]]]
    if data_path:
        rows = list(_read_csv_rows(data_path))
        if not rows:
            raise ValueError(f"El archivo de datos no contiene filas: {data_path}")
    else:
        rows = [None]

    multi = len(rows) > 1
    ext   = "pdf" if output_format == "pdf" else "gcode"
    produced: List[Path] = []

    for i, row in enumerate(rows, 1):
        fields = _apply_row_to_fields(template_fields, row) if row is not None else template_fields
        pages = render_fields(
            fields, font_key=font_key, merge_gap=merge_gap,
            orientation=orientation, human_jitter=jitter_cfg,
            output_format=output_format, font_path=font_path,
            strict_font=strict_font,
        )
        content = pages[0] if pages else (b"" if output_format == "pdf" else "")
        name   = f"{src.stem}_{i:03d}.{ext}" if multi else f"{src.stem}.{ext}"
        target = out_dir / name
        if output_format == "pdf":
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
        produced.append(target)

    if verbose:
        print(f"\n[OK]  {src.name}")
        print("      Modo         : relleno por coordenadas (formulario/formato)")
        print(f"      Campos       : {len(template_fields)}")
        if data_path:
            print(f"      Datos        : {Path(data_path).name}  ({len(rows)} fila(s) → {len(rows)} copia(s))")
        print(f"      Fuente       : {font_key} ({font_path or FONTS[font_key].get('custom') or FONTS[font_key]['hershey']})")
        print(f"      Formato      : {output_format}")
        print(f"      Orientación  : {orientation}  ({config.AREA_W:.0f}×{config.AREA_H:.0f} mm)")
        print(f"      Carpeta      : {out_dir}/")
        print()
        for t in produced:
            print(f"      → {t.name}")

    return produced
