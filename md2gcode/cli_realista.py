"""cli_realista — Genera el PDF con mi-letra lo más parecido posible a
escritura real con pluma.

Sustituye a run_realista.py sin tocar el motor ni parchearlo en tiempo de
ejecución: lo que antes se inyectaba con monkey-patching ahora son
opciones nativas del paquete:

  • Variación por letra un poco mayor (inclinación, tamaño, línea base).
  • Curvas suavizadas (spline) en vez de polígonos angulosos.
  • Trazo con grosor variable (presión), extremos y uniones redondeados
    (no puntiagudos), tono negro medido de tu escaneo y grosor fino (0.28 mm).
  • Espacios en blanco reales para rellenar fórmulas a mano: en el .md, un
    párrafo con SOLO el texto "BLANCOnn" (p. ej. "BLANCO18") reserva nn mm
    de página totalmente vacíos (sin línea, sin puntos, sin ningún trazo).
  • Margen interior mínimo para que la tinta no se corte en el borde.
  • Opcional: los primeros N bloques con jitter natural distinto (p. ej. 0)
    y el resto con otro (p. ej. 1).

Regla v2 (faltantes de glifos):
  - Antes de generar, se comprueban faltantes en texto y fórmulas. Si
    faltan glifos en `mi_letra.json`, se genera la plantilla y se ABORTA.
  - Con `--sin-plantilla-faltantes` se omite la comprobación y se genera
    el PDF igualmente (los glifos ausentes se omiten en el render).

Uso:
    python -m md2gcode.cli_realista entrada.md
    python -m md2gcode.cli_realista entrada.md --bloques-cero 2
    python -m md2gcode.cli_realista entrada.md --seed 5 --output-dir out
    python -m md2gcode.cli_realista entrada.md --font-path mi_letra_ejemplo.json
    python -m md2gcode.cli_realista entrada.md --sin-plantilla-faltantes
"""

from __future__ import annotations

import argparse
import sys

from . import __version__, config
from .actualizaciones import avisar_si_hay_actualizacion
from .console import configurar_consola
from .api import convert
from .jitter import HumanJitterConfig
from .pen import RealisticPDFWriter
from .writers import PDFWriter


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        description="Genera el PDF con mi-letra lo más parecido a escritura real con pluma.",
    )
    ap.add_argument("--version", action="version",
                    version=f"md2gcode {__version__}",
                    help="Muestra la versión del programa y sale")
    ap.add_argument(
        "--sin-aviso-actualizacion",
        action="store_true",
        help="No consultar si hay una version nueva de md2gcode.",
    )
    ap.add_argument("input")
    ap.add_argument("--output-dir", default="out")
    ap.add_argument("--bloques-cero", type=int, default=0,
                    help="nº de bloques iniciales (título/párrafos) con natural=--natural-inicio")
    ap.add_argument("--natural-inicio", type=float, default=0.0)
    ap.add_argument("--natural-resto", type=float, default=0.7)
    ap.add_argument("--seed", type=int, default=11, help="semilla (mismo resultado siempre)")
    ap.add_argument("--ancho-trazo", type=float, default=0.28,
                    help="grosor medio de la pluma (mm); tu escaneo mide ≈0.45 mm (usa --ancho-trazo 0.46)")
    ap.add_argument("--tono", type=float, default=0.0,
                    help="gris de la tinta 0=negro puro (el escaneo mide 0-2 de 255)")
    ap.add_argument("--gotas", type=float, default=0.0,
                    help="prob. de gotita de tinta al inicio del trazo (el escaneo no tiene)")
    ap.add_argument("--area-ancho", type=float, default=175.0,
                    help="ancho del área de escritura en mm (175 = hoja de libreta 200x260mm con sus márgenes de to_notebookCarta.py; usa 189.9 solo con --carta-completa)")
    ap.add_argument("--area-alto", type=float, default=210.0,
                    help="alto del área de escritura en mm (210 = hoja de libreta; usa 251.4 solo con --carta-completa)")
    ap.add_argument("--margen-izq", type=float, default=1.0)
    ap.add_argument("--margen-der", type=float, default=1.0)
    ap.add_argument("--trazo-plano", action="store_true",
                    help="desactiva el grosor variable/tinta (deja el trazo original)")
    ap.add_argument("--font-path", default=None,
                    help="ruta explícita al JSON de la fuente (para probar con otra "
                         "letra sin que el archivo se llame mi_letra.json)")
    ap.add_argument("--sin-plantilla-faltantes", action="store_true",
                    help="genera el documento aunque falten glifos en la fuente "
                         "(no comprueba faltantes ni aborta; los glifos ausentes "
                         "se omiten en el render).")
    return ap


def main(argv=None) -> None:
    configurar_consola()
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "sin_aviso_actualizacion", False):
        avisar_si_hay_actualizacion()

    # Rangos (hallazgo Claude §6, Bajo): antes --area-ancho 0, --tono 2
    # o --gotas -1 se aceptaban sin avisar. Los valores por defecto no
    # cambian; solo se rechazan los fuera de rango con error claro.
    if args.area_ancho <= 0:
        ap.error(f"--area-ancho debe ser > 0 (recibido {args.area_ancho})")
    if args.area_alto <= 0:
        ap.error(f"--area-alto debe ser > 0 (recibido {args.area_alto})")
    if args.ancho_trazo <= 0:
        ap.error(f"--ancho-trazo debe ser > 0 (recibido {args.ancho_trazo})")
    if not 0.0 <= args.tono <= 1.0:
        ap.error(f"--tono debe estar entre 0 y 1 (recibido {args.tono})")
    if args.gotas < 0:
        ap.error(f"--gotas debe ser >= 0 (recibido {args.gotas})")

    # 1) Margen interior: evita que _clamp aplaste la tinta contra el borde.
    config.BASE_AREA_W, config.BASE_AREA_H = args.area_ancho, args.area_alto
    config.set_page_margins(left=args.margen_izq, right=args.margen_der, top=0.0, bottom=0.0)

    # 4) Variación humana por letra (algo más marcada que la de fábrica).
    cfg = HumanJitterConfig(
        enabled=True, natural=args.natural_inicio if args.bloques_cero else args.natural_resto,
        seed=args.seed,
        jitter_amp=0.12, jitter_freq=0.35,
        baseline_amp=0.22, slant_jitter=2.5, size_jitter=0.035,
        overshoot_amp=0.25, pressure_drift=0.06,
    )

    # 3) Trazo tipo pluma en el PDF (o plano con --trazo-plano).
    if args.trazo_plano:
        writer_cls, writer_kwargs = PDFWriter, {}
    else:
        writer_cls = RealisticPDFWriter
        writer_kwargs = dict(stroke_width=args.ancho_trazo, tone=args.tono,
                             seed=args.seed, droplets=args.gotas)

    # 5) Regla v2: ¿comprobar faltantes o no?
    comprobar_faltantes = not args.sin_plantilla_faltantes
    if not comprobar_faltantes:
        print("[!] --sin-plantilla-faltantes: se omite la comprobación de "
              "glifos; los glifos ausentes se omitirán en el render.",
              file=sys.stderr)

    convert(md_path=args.input, font_key="mi-letra", output_dir=args.output_dir,
            merge_gap=config.DEFAULT_MERGE_GAP, orientation="portrait",
            human_jitter=cfg, output_format="pdf",
            font_path=args.font_path,
            natural_inicio=args.natural_inicio, natural_resto=args.natural_resto,
            bloques_cero=args.bloques_cero, blank_blocks=True,
            pdf_writer_cls=writer_cls, pdf_writer_kwargs=writer_kwargs,
            comprobar_faltantes=comprobar_faltantes,
            verbose=True)


if __name__ == "__main__":
    main()