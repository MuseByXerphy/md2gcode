"""md2gcode/cli_registro.py — CLI optativa del registro 1:1 (Ronda 2, Tarea B).

Módulo NUEVO y mínimo, mismo patrón que cli_reglado.py: no reemplaza a
cli_realista.py, cli_reglado.py ni api.py. Solo aporta:

    --calibrar-registro ESCANEO   calibra desde el escaneo de la hoja de prueba
    --registro PERFIL.json        aplica un perfil al exportar
    --dispositivo, --alimentador, --orientacion, --fecha  metadatos del perfil
    --area-imprimible x0,y0,x1,y1  área imprimible (mm)
    --salida PERFIL.json          con --calibrar-registro: dónde guardar
    --puntos-calibracion archivo  puntos de calibración (x_mm y_mm x_pdf y_pdf)
    --puntos-control archivo      puntos de control (no participan)
    --exportar-md DOC.md          exporta a PDF con el perfil aplicado

Sin --calibrar-registro ni --registro, delega en api.convert con los mismos
argumentos que ya usa el proyecto: el comportamiento es el actual.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from . import api as _api
from . import registro_impresion as _reg
from . import reglado as _reglado
from .config import _configure_page
from .fonts import DEFAULT_FONT
from .writers import _HAS_REPORTLAB


def _leer_puntos(path: str) -> Tuple[List[Tuple[float, float]], List[Tuple[float, float]]]:
    """Lee un archivo de puntos: una línea por punto, 4 números (x_mm y_mm x_pdf y_pdf)."""
    mm: List[Tuple[float, float]] = []
    pdf: List[Tuple[float, float]] = []
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError(f"No existe el archivo de puntos: {p}")
    for ln, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.replace(",", " ").split()
        if len(parts) != 4:
            raise ValueError(f"Línea {ln} de {p}: se esperaban 4 números (x_mm y_mm x_pdf y_pdf)")
        xm, ym, xp, yp = (float(v) for v in parts)
        mm.append((xm, ym))
        pdf.append((xp, yp))
    return mm, pdf


def _parse_area(s: str) -> _reg.AreaImprimible:
    parts = s.replace(",", " ").split()
    if len(parts) != 4:
        raise ValueError("--area-imprimible espera x0,y0,x1,y1 (mm)")
    x0, y0, x1, y1 = (float(v) for v in parts)
    return _reg.AreaImprimible(x0, y0, x1, y1)


def _calibrar_y_escribir(args) -> int:
    try:
        mm, pdf = _leer_puntos(args.puntos_calibracion)
        ctrl_mm = ctrl_pdf = None
        if args.puntos_control:
            ctrl_mm, ctrl_pdf = _leer_puntos(args.puntos_control)
        area = _parse_area(args.area_imprimible) if args.area_imprimible else _reg.AreaImprimible()
        perfil = _reg.calibrar(
            mm, pdf,
            puntos_control_mm=ctrl_mm, puntos_control_pdf=ctrl_pdf,
            area_imprimible=area,
            dispositivo=args.dispositivo or "",
            alimentador=args.alimentador or "plano",
            orientacion=args.orientacion or "portrait",
            fecha_calibracion=args.fecha or "",
        )
    except (FileNotFoundError, ValueError, _reg.RegistroError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    if args.salida:
        try:
            _reg.guardar_perfil(perfil, args.salida)
        except _reg.RegistroArchivoError as exc:
            print(f"[ERROR] {exc}", file=sys.stderr)
            return 1
        print(f"[OK] perfil de registro escrito en {args.salida} "
              f"(tolerancia {perfil.tolerancia_mm} mm, "
              f"error control {perfil.error_max_control_mm})", file=sys.stderr)
    else:
        import json
        print(json.dumps(perfil.a_dict(), ensure_ascii=False, indent=2))
    return 0


def _exportar_con_registro(args) -> int:
    if not args.registro:
        print("[ERROR] --exportar-md exige --registro", file=sys.stderr)
        return 1
    if not args.exportar_md:
        print("[ERROR] --registro exige --exportar-md DOC.md", file=sys.stderr)
        return 1
    try:
        perfil = _reg.cargar_perfil(args.registro)
    except _reg.RegistroArchivoError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    src = Path(args.exportar_md)
    if not src.is_file():
        print(f"[ERROR] no existe {src}", file=sys.stderr)
        return 1
    out_dir = Path(args.output_dir or "gcode")
    if not out_dir.is_absolute():
        out_dir = src.parent / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    # Exportación de impresión: PDF a tamaño físico exacto, sin fondo ni
    # ajustes automáticos. Se construye Layout directamente para aplicar la
    # afín a los segmentos antes de entregarlos a PDFWriter.
    _configure_page(args.orientation or "portrait")
    from .fonts import TextEngine
    from .jitter import HumanJitterConfig
    from .layout import Layout
    from .markdown import parse_md
    md_text = src.read_text(encoding="utf-8")
    eng = TextEngine(args.font or DEFAULT_FONT,
                     jitter=HumanJitterConfig(enabled=False),
                     font_path=args.font_path)
    blocks = parse_md(md_text, blank=False)
    # Aplicar la transformación afín a los segmentos en mm antes de que
    # PDFWriter los convierta a puntos PDF y aplique el recorte físico.
    # Con perfil identidad, transformar_segmentos devuelve los segmentos
    # originales para conservar el PDF byte a byte.
    transform = lambda segs: _reg.transformar_segmentos(segs, perfil)
    layout = Layout(
        eng,
        output_format="pdf",
        ecuaciones_manuscritas=args.ecuaciones_manuscritas,
        segment_transform=transform,
    )
    pages = layout.run(blocks, font_name=args.font or DEFAULT_FONT)
    target = out_dir / f"{src.stem}.pdf"
    target.write_bytes(pages[0] if pages else b"")
    print(f"[OK] exportado {target}", file=sys.stderr)
    return 0


def construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="md2gcode.cli_registro",
        description=(
            "CLI optativa del registro 1:1 (Ronda 2): calibra el registro "
            "escáner-impresora desde la hoja de prueba o aplica un perfil al "
            "exportar. Sin estas opciones, el comportamiento es el actual."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("markdown", nargs="?", default=None,
                   help="Documento Markdown a convertir (opcional con --exportar-md).")
    g = p.add_argument_group("Registro 1:1 (Ronda 2)")
    g.add_argument("--calibrar-registro", metavar="ESCANEO", default=None,
                   help="Calibra desde el escaneo de la hoja de prueba.")
    g.add_argument("--registro", metavar="PERFIL_JSON", default=None,
                   help="Aplica un perfil de registro al exportar.")
    g.add_argument("--salida", metavar="PERFIL_JSON", default=None,
                   help="Con --calibrar-registro: ruta donde guardar el perfil.")
    g.add_argument("--puntos-calibracion", metavar="ARCHIVO", default=None,
                   help="Puntos de calibración: x_mm y_mm x_pdf y_pdf por línea.")
    g.add_argument("--puntos-control", metavar="ARCHIVO", default=None,
                   help="Puntos de control (no participan en el cálculo).")
    g.add_argument("--area-imprimible", metavar="x0,y0,x1,y1", default=None,
                   help="Área imprimible en mm (defecto: toda la hoja).")
    g.add_argument("--dispositivo", default="", help="Nombre del dispositivo.")
    g.add_argument("--alimentador", choices=["plano", "alimentador"], default="plano",
                   help="Tipo de alimentación (afecta a la tolerancia por defecto).")
    g.add_argument("--fecha", default="", help="Fecha de calibración (texto libre).")
    g.add_argument("--exportar-md", metavar="DOC.md", default=None,
                   help="Exporta el documento a PDF con el perfil aplicado.")
    o = p.add_argument_group("Opciones de conversión")
    o.add_argument("--font", default=DEFAULT_FONT)
    o.add_argument("--font-path", default=None)
    o.add_argument("--output-dir", default="gcode")
    o.add_argument("--orientation", choices=["portrait", "landscape"], default="portrait")
    o.add_argument("--format", choices=["gcode", "pdf"], default="pdf")
    o.add_argument(
        "--ecuaciones-manuscritas",
        action="store_true",
        help="Activa el compositor manuscrito de ecuaciones (opt-in).",
    )
    o.add_argument("--verbose", "-v", action="store_true")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = construir_parser().parse_args(argv)
    if args.calibrar_registro:
        return _calibrar_y_escribir(args)
    if args.exportar_md or args.registro:
        return _exportar_con_registro(args)
    # Sin opciones de registro: delegar en api.convert (comportamiento actual)
    if args.markdown is None:
        construir_parser().print_help(sys.stderr)
        return 1
    try:
        _api.convert(
            args.markdown, font_key=args.font, output_dir=args.output_dir,
            orientation=args.orientation, output_format=args.format,
            font_path=args.font_path, verbose=args.verbose,
            ecuaciones_manuscritas=args.ecuaciones_manuscritas,
        )
    except Exception as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["construir_parser", "main"]