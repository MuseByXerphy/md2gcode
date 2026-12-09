"""md2gcode/cli_reglado.py — CLI optativa de la Ronda 1 para el reglado.

Módulo NUEVO y mínimo: no reemplaza a cli_realista.py (no incluido en el
paquete leído) ni duplica api.py, layout.py, reglado.py ni
calibrar_reglado.py. Solo aporta el punto de entrada argparse que el
encargo pide como "CLI (toda optativa)":

    --reglado reglado.json        activa una calibración existente
    --detectar-reglado img|pdf    detecta y escribe/imprime reglado.json
    --salida reglado.json         con --detectar-reglado: ruta de salida
    --tipo-hoja {cuadriculada,doble_raya,raya_simple}
                                  fuerza el tipo de hoja (detección o --reglado)

Sin ninguna de esas opciones, el comportamiento es EXACTAMENTE el actual:
delega en api.convert con los mismos argumentos que ya usa el proyecto, y
no toca layout.py ni reglado.py.

Modos de uso:
  1) Convertir un Markdown con reglado ya calibrado:
        python -m md2gcode.cli_reglado documento.md --reglado reglado.json
  2) Detectar el reglado desde una imagen/PDF y guardarlo:
        python -m md2gcode.cli_reglado --detectar-reglado hoja.png \
            --salida reglado.json
  3) Detectar e imprimir el JSON por stdout (sin --salida):
        python -m md2gcode.cli_reglado --detectar-reglado hoja.png
  4) Convertir sin reglado (comportamiento actual):
        python -m md2gcode.cli_reglado documento.md
  5) Forzar tipo de hoja al detectar o al cargar una calibración:
        python -m md2gcode.cli_reglado --detectar-reglado hoja.png \
            --tipo-hoja doble_raya --salida reglado.json
        python -m md2gcode.cli_reglado documento.md --reglado reglado.json \
            --tipo-hoja raya_simple

IMPORTS: solo módulos del proyecto que aparecen en los archivos leídos del
paquete (api.py, layout.py, config.py, fonts.py, markdown.py, writers.py,
reglado.py, calibrar_reglado.py) y stdlib. No se importa nada de ronda 2
(ecuaciones.py, registro_impresion.py) ni módulos no presentes en el
paquete. `_api._validate_output_format`, `_api._resolve_out_dir`,
`_api._resolve_font_key`, `_api._check_strict_font` y `_api._pen_events`
son helpers YA existentes en api.py (leído en el paquete) y se reutilizan
en vez de duplicarlos. No se modifica api.py desde aquí.

NOTA DE COMPATIBILIDAD: api.convert y api.render_pages (en el api.py leído)
NO aceptan `reglado_cfg` en su firma. Para no reescribir api.py (no
autorizado en esta ronda) y no duplicar su lógica, cuando hay reglado este
módulo construye un Layout con los mismos argumentos que usaría
api.render_pages. Si en el repo real api.py ya acepta `reglado_cfg`
(integración hecha en otra ronda), este módulo lo detecta por introspección
y lo usa directamente.
"""

from __future__ import annotations

import argparse
import inspect
import json
import sys
from pathlib import Path
from typing import List, Optional, Sequence

from . import api as _api
from . import calibrar_reglado as _cal
from . import reglado as _reglado
from .config import _configure_page
from .fonts import DEFAULT_FONT, TextEngine
from .jitter import HumanJitterConfig
from .layout import Layout
from .markdown import parse_md
from .writers import _HAS_REPORTLAB


# ── utilidades internas ─────────────────────────────────────────────────────

def _api_acepta(nombre: str, parametro: str) -> bool:
    """True si la función `nombre` de api.py acepta el kwarg `parametro`.
    Permite usar la integración nativa si el repo la tiene, sin asumirla."""
    fn = getattr(_api, nombre, None)
    if fn is None:
        return False
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    if parametro in sig.parameters:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD
               for p in sig.parameters.values())


def _cargar_reglado(ruta: str, tipo_hoja: Optional[str]) -> _reglado.ConfigReglado:
    """Carga reglado.json y, si se pidió, fuerza el tipo de hoja."""
    cfg = _reglado.cargar_config(ruta)
    if tipo_hoja is not None:
        cfg = _reglado.con_tipo_hoja(cfg, tipo_hoja)
    return cfg


def _detectar_y_escribir(imagen: str, salida: Optional[str],
                         tipo_hoja: Optional[str],
                         tipo_papel: Optional[str],
                         dpi: Optional[float],
                         ancho_mm: float, alto_mm: float,
                         con_json: bool) -> int:
    """Ejecuta la detección y escribe/imprime reglado.json.
    Devuelve el código de salida del proceso."""
    try:
        res = _cal.detectar(
            imagen, dpi=dpi,
            forzar_hoja=tipo_hoja, forzar_papel=tipo_papel,
            ancho_hoja_mm=ancho_mm, alto_hoja_mm=alto_mm,
        )
    except _cal.PDFNoSoportado as exc:
        print(f"[PDF] {exc}", file=sys.stderr)
        return 3
    except _cal.DeteccionRechazada as exc:
        print(f"[RECHAZO] {exc}", file=sys.stderr)
        return 2
    except _cal.ErrorDeteccion as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    data = _cal.resultado_a_dict(res)
    if con_json:
        salida_obj = {
            "reglado": data,
            "meta": {
                "confianza": res.confianza,
                "componentes": res.componentes,
                "angulo_deg": res.angulo_deg,
                "canal_elegido": res.canal_elegido,
                "n_renglones": res.n_renglones,
                "dpi": res.dpi,
                "origen_archivo": res.origen_archivo,
            },
        }
        texto = json.dumps(salida_obj, ensure_ascii=False, indent=2) + "\n"
    else:
        texto = json.dumps(data, ensure_ascii=False, indent=2) + "\n"

    if salida:
        try:
            Path(salida).write_text(texto, encoding="utf-8")
        except OSError as exc:
            print(f"[ERROR] no se pudo escribir {salida}: {exc}", file=sys.stderr)
            return 1
        print(f"[OK] reglado escrito en {salida} "
              f"(confianza {res.confianza:.3f}, tipo {res.tipo_hoja}, "
              f"papel {res.tipo_papel})", file=sys.stderr)
    else:
        sys.stdout.write(texto)
    return 0


def _convertir_con_reglado(
    md_path: str,
    cfg: _reglado.ConfigReglado,
    font_key: str,
    output_dir: str,
    merge_gap: float,
    orientation: str,
    output_format: str,
    font_path: Optional[str],
    blank_blocks: bool,
    strict_font: bool,
    verbose: bool,
    margen_inferior_mm: float = 13.0,
) -> List[Path]:
    """Convierte un Markdown aplicando el reglado.

    Si api.convert/render_pages ya aceptan `reglado_cfg`, se delega en ellos.
    Si no (api.py leído no lo acepta), se construye el Layout aquí con los
    mismos argumentos que usaría api.render_pages, para no modificar api.py
    ni duplicar su lógica de bloques (que vive en Layout.run).
    """
    # Camino preferido: api ya integrada.
    if _api_acepta("convert", "reglado_cfg"):
        extra = {}
        if _api_acepta("convert", "reglado_margen_inferior_mm"):
            extra["reglado_margen_inferior_mm"] = margen_inferior_mm
        else:
            print("[AVISO] api.convert no acepta reglado_margen_inferior_mm: "
                  "las Y de hoja se usan sin restar el margen inferior.",
                  file=sys.stderr)
        return _api.convert(
            md_path, font_key=font_key, output_dir=output_dir,
            merge_gap=merge_gap, orientation=orientation,
            output_format=output_format, font_path=font_path,
            blank_blocks=blank_blocks, verbose=verbose,
            strict_font=strict_font, reglado_cfg=cfg, **extra,
        )

    # Camino de compatibilidad: construir Layout con reglado_cfg,
    # reutilizando helpers ya existentes de api.py.
    src = Path(md_path)
    if not src.exists():
        raise FileNotFoundError(f"No existe: {src}")
    output_format = _api._validate_output_format(output_format)
    if output_format == "pdf" and not _HAS_REPORTLAB:
        raise RuntimeError(
            "reportlab no está instalado — instala con: pip install reportlab"
        )
    out_dir = _api._resolve_out_dir(src, output_dir)
    font_key = _api._resolve_font_key(font_key)
    try:
        md_text = src.read_text(encoding="utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise ValueError(
            f"El archivo {src} no es UTF-8 válido ({exc}); "
            f"guárdalo como UTF-8."
        ) from exc

    _configure_page(orientation)
    jitter_cfg = HumanJitterConfig(enabled=False)
    eng = TextEngine(font_key, jitter=jitter_cfg, font_path=font_path)
    _api._check_strict_font(font_key, font_path, eng, strict_font)
    blocks = parse_md(md_text, blank=blank_blocks)
    layout = Layout(
        eng, merge_gap=merge_gap, output_format=output_format,
        pdf_writer_cls=None, pdf_writer_kwargs=None,
        reglado_cfg=cfg, reglado_margen_inferior_mm=margen_inferior_mm,
    )
    pages = layout.run(blocks, font_name=font_key)
    if layout.reglado_renglones_omitidos:
        print(f"[AVISO] {layout.reglado_renglones_omitidos} renglón(es) quedan "
              f"por encima de la página y no se escriben (por página).",
              file=sys.stderr)

    produced: List[Path] = []
    if output_format == "pdf":
        target = out_dir / f"{src.stem}.pdf"
        target.write_bytes(pages[0] if pages else b"")
        produced.append(target)
    else:
        for i, gcode in enumerate(pages, 1):
            name = f"{src.stem}.gcode" if len(pages) == 1 else f"{src.stem}_p{i:03d}.gcode"
            target = out_dir / name
            target.write_text(gcode, encoding="utf-8")
            produced.append(target)

    if verbose:
        downs = sum(_api._pen_events(p.read_text(encoding="utf-8"))[0]
                    for p in produced) if output_format == "gcode" else None
        moves = sum(_api._pen_events(p.read_text(encoding="utf-8"))[1]
                    for p in produced) if output_format == "gcode" else None
        print(f"\n[OK]  {src.name}")
        print(f"      Fuente       : {font_key}")
        print(f"      Formato      : {output_format}")
        print(f"      Orientación  : {orientation}  (área configurada)")
        print(f"      Reglado      : ACTIVADO  (paso {cfg.paso_mm} mm, "
              f"primer renglón {cfg.primer_renglon_mm} mm, "
              f"hoja {cfg.tipo_hoja}, papel {cfg.tipo_papel})")
        print(f"      Páginas      : {len(produced)}")
        print(f"      Carpeta      : {out_dir}/")
        if downs is not None:
            print(f"      Pen-down     : {downs}")
            print(f"      Movimientos  : {moves}")
        print()
        for t in produced:
            print(f"      → {t.name}")
    return produced


# ── parser ──────────────────────────────────────────────────────────────────

def construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="md2gcode.cli_reglado",
        description=(
            "CLI optativa de la Ronda 1: convierte Markdown a G-code/PDF "
            "aplicando opcionalmente un reglado calibrado, o detecta el "
            "reglado de una foto/escaneo y lo guarda como reglado.json. "
            "Sin las opciones de reglado, el comportamiento es el actual."
        ),
        epilog=(
            "Ejemplos:\n"
            "  python -m md2gcode.cli_reglado doc.md --reglado reglado.json\n"
            "  python -m md2gcode.cli_reglado --detectar-reglado hoja.png "
            "--salida reglado.json\n"
            "  python -m md2gcode.cli_reglado --detectar-reglado hoja.png  "
            "# imprime por stdout\n"
            "  python -m md2gcode.cli_reglado doc.md   # sin reglado (actual)\n"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    # Entrada principal (Markdown) — opcional si se usa --detectar-reglado.
    p.add_argument("markdown", nargs="?", default=None,
                   help="Documento Markdown a convertir (opcional con --detectar-reglado).")

    g = p.add_argument_group("Reglado (Ronda 1)")
    g.add_argument("--reglado", metavar="REGLADO_JSON", default=None,
                   help="Activa la calibración de reglado desde un reglado.json.")
    g.add_argument("--detectar-reglado", metavar="IMAGEN_O_PDF", default=None,
                   help="Detecta el reglado de una imagen/PDF y escribe/imprime reglado.json.")
    g.add_argument("--salida", metavar="REGLADO_JSON", default=None,
                   help="Con --detectar-reglado: ruta donde escribir reglado.json "
                        "(si se omite, se imprime por stdout).")
    g.add_argument("--tipo-hoja", choices=list(_reglado.TIPOS_HOJA), default=None,
                   help="Fuerza el tipo de hoja (detección o calibración cargada).")
    g.add_argument("--tipo-papel", choices=list(_reglado.TIPOS_PAPEL), default=None,
                   help="Fuerza el tipo de papel al detectar.")
    g.add_argument("--dpi", type=float, default=None,
                   help="DPI de la imagen para --detectar-reglado.")
    g.add_argument("--ancho-hoja-mm", type=float, default=200.0,
                   help="Ancho físico de la hoja en mm (detección; defecto 200).")
    g.add_argument("--alto-hoja-mm", type=float, default=260.0,
                   help="Alto físico de la hoja en mm (detección; defecto 260).")
    g.add_argument("--json", action="store_true",
                   help="Con --detectar-reglado: incluye componentes de confianza.")

    o = p.add_argument_group("Salida y opciones de conversión (las actuales)")
    o.add_argument("--margen-inferior-mm", type=float, default=13.0,
                   help="Con reglado: margen inferior de la hoja bajo la página "
                        "de escritura, en mm (defecto 13, el --bottom de "
                        "carta.py). Y de página = Y de hoja - este margen.")
    o.add_argument("--font", default=DEFAULT_FONT,
                   help=f"Tipografía (defecto {DEFAULT_FONT}).")
    o.add_argument("--font-path", default=None,
                   help="Ruta explícita al JSON de una fuente personalizada.")
    o.add_argument("--output-dir", default="gcode",
                   help="Carpeta de salida (defecto gcode).")
    o.add_argument("--format", choices=["gcode", "pdf"], default="gcode",
                   help="Formato de salida (defecto gcode).")
    o.add_argument("--orientation", choices=["portrait", "landscape"],
                   default="portrait", help="Orientación (defecto portrait).")
    o.add_argument("--merge-gap", type=float, default=None,
                   help="Fusión de trazos en mm (defecto del proyecto).")
    o.add_argument("--blank", action="store_true",
                   help="Interpretar párrafos BLANCOnn como espacio vacío.")
    o.add_argument("--strict-font", action="store_true",
                   help="Falla si la fuente personalizada no carga (no cae a sans).")
    o.add_argument("--verbose", "-v", action="store_true",
                   help="Imprime resumen de la conversión.")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = construir_parser().parse_args(argv)

    # Modo detección: escribe/imprime reglado.json y termina.
    if args.detectar_reglado is not None:
        if args.markdown is not None:
            print("[ERROR] --detectar-reglado no se combina con un Markdown "
                  "de entrada; ejecuta la detección y luego convierte.",
                  file=sys.stderr)
            return 1
        if args.reglado is not None:
            print("[ERROR] --detectar-reglado y --reglado son excluyentes.",
                  file=sys.stderr)
            return 1
        return _detectar_y_escribir(
            args.detectar_reglado, args.salida,
            args.tipo_hoja, args.tipo_papel, args.dpi,
            args.ancho_hoja_mm, args.alto_hoja_mm, args.json,
        )

    # Modo conversión (con o sin reglado).
    if args.markdown is None:
        construir_parser().print_help(sys.stderr)
        return 1

    # Cargar reglado si se pidió (con posible forzado de tipo de hoja).
    cfg: Optional[_reglado.ConfigReglado] = None
    if args.reglado is not None:
        try:
            cfg = _cargar_reglado(args.reglado, args.tipo_hoja)
        except _reglado.RegladoArchivoError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1
        except _reglado.RegladoError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1
    elif args.tipo_hoja is not None:
        print("[ERROR] --tipo-hoja requiere --reglado (o usar --detectar-reglado).",
              file=sys.stderr)
        return 1

    merge_gap = args.merge_gap
    if merge_gap is None:
        merge_gap = _api.config.DEFAULT_MERGE_GAP  # mismo valor que el proyecto

    if cfg is None:
        # SIN reglado: EXACTAMENTE el camino actual de api.convert.
        try:
            _api.convert(
                args.markdown, font_key=args.font, output_dir=args.output_dir,
                merge_gap=merge_gap, orientation=args.orientation,
                output_format=args.format, font_path=args.font_path,
                blank_blocks=args.blank, verbose=args.verbose,
                strict_font=args.strict_font,
            )
        except (FileNotFoundError, ValueError, RuntimeError) as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1
        return 0

    # CON reglado: delega o construye Layout (ver _convertir_con_reglado).
    try:
        _convertir_con_reglado(
            args.markdown, cfg, font_key=args.font,
            output_dir=args.output_dir, merge_gap=merge_gap,
            orientation=args.orientation, output_format=args.format,
            font_path=args.font_path, blank_blocks=args.blank,
            strict_font=args.strict_font, verbose=args.verbose,
            margen_inferior_mm=args.margen_inferior_mm,
        )
    except (FileNotFoundError, ValueError, RuntimeError,
            _reglado.RegladoError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = ["construir_parser", "main"]
