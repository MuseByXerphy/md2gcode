"""
md2gcode.py — Markdown → G-code para plotter casero
=====================================================
Área de trabajo : X = 175 mm  |  Y = 210 mm  (portrait)
                  X = 210 mm  |  Y = 175 mm  (landscape con --orientation landscape)
Firmware        : GRBL (G0/G1, coordenadas absolutas)

Uso:
    python md2gcode.py entrada.md
    python md2gcode.py entrada.md --font scripts --output-dir mis_gcodes
    python md2gcode.py entrada.md --orientation landscape
    python md2gcode.py --list-fonts
    python md2gcode.py --print-ai-prompt   ← imprime el prompt de sistema para la IA

Opciones:
    --font NOMBRE           Tipografía a usar (ver --list-fonts)
    --output-dir DIR        Carpeta de salida  (por defecto: gcode/)
    --merge-gap MM          Fusiona trazos a menos de MM mm  (por defecto: 0.5)
    --orientation MODE      portrait (175×210, default) o landscape (210×175)
    --list-fonts            Muestra las tipografías disponibles y sale
    --print-ai-prompt       Imprime el prompt de sistema para la IA y sale

Relleno de formularios / formatos por coordenadas exactas (sin necesidad
de Markdown — ver sección "Funciones nuevas" más abajo para detalles):
    --fields ARCHIVO        Archivo de campos por coordenadas (.json o .txt)
    --fields-data CSV       Datos para generar una copia por fila (mail-merge)
    --print-fields-example  Imprime un archivo de campos de ejemplo y sale
    --blocks ARCHIVO        JSON {blocks, perfil} del editor de estructura
                            (layout_editor/editor.html) -> .gcode de una página
                            (con --output-format pdf: PDF 1:1 del área útil,
                            mismos lugares; con calibracion en el JSON el
                            mapeo es 1:1 contra la hoja guía escaneada)

Variación humana del trazo (opcional, desactivada por defecto):
    --human-jitter          Activa una variación sutil tipo "escritura a mano"
    --jitter-amp MM         Amplitud del temblor punto a punto (default 0.12)
    --jitter-freq F         Frecuencia del temblor, 0=suave 1=errático (default 0.35)
    --jitter-baseline MM    Variación de la línea base por carácter (default 0.18)
    --jitter-slant DEG      Variación de inclinación por carácter (default 1.5)
    --jitter-size F         Variación relativa de tamaño, 0-1 (default 0.025)
    --jitter-overshoot MM   Sobre-trazo al levantar pluma (default 0.25)
    --jitter-pressure MM    Deriva simulando variación de presión (default 0.06)
    --jitter-seed N         Semilla para reproducir la misma variación

Faltantes de glifos (regla v2):
    --sin-plantilla-faltantes
        Genera el documento aunque falten glifos en la fuente (no comprueba
        faltantes ni aborta; los glifos ausentes se omiten en el render).
        Sin este flag, si faltan glifos se genera la plantilla SOLO con los
        faltantes y se ABORTA antes de escribir .gcode/.pdf.

Funciones nuevas:
  ► Relleno de formularios / formatos por coordenadas exactas
      Coloca texto en una posición EXACTA (mm) de la hoja, IGNORANDO el
      flujo normal del documento. Pensado para escribir sobre un
      formulario o formato YA IMPRESO en papel: insertas la hoja impresa
      en el plotter y este solo añade la tinta de los datos, en los
      puntos exactos que tú midas con una regla sobre el papel real.

      Opción A, dentro de un Markdown, con un bloque "coords":
          ```coords
          x=20, y=190, text=Juan Perez Garcia, size=5
          x=20, y=180, text=01/06/2026, size=4.5
          x=150, y=180, text=CDMX, size=4.5, align=right
          ```

      Opción B, sin Markdown, con un archivo de campos independiente:
          python md2gcode.py --fields formulario.txt
          python md2gcode.py --fields formulario.json --output-format pdf

      Para rellenar el MISMO formulario muchas veces con datos distintos
      (mail-merge), usa marcadores {columna} en los textos y un CSV:
          python md2gcode.py --fields plantilla.txt --fields-data datos.csv

      Claves por campo: x, y (mm, obligatorias), text (obligatorio),
      size, align (left/center/right), angle (grados), max_width (mm),
      line_height. Usa --print-fields-example para ver un ejemplo completo.

  ► Gráficas de funciones
      Usa un bloque de código con lenguaje "plot" en el Markdown:

          ```plot
          y = sin(x)
          xrange = -3.14159, 3.14159
          yrange = -1.2, 1.2       (opcional, auto si se omite)
          width  = 80              (mm, opcional, máx. 500)
          height = 50              (mm, opcional, máx. 500)
          samples = 300            (opcional, 10..5000; más se recorta)
          ```

      Funciones disponibles: sin, cos, tan, exp, log, sqrt, abs, pi, e,
      asin, acos, atan, sinh, cosh, tanh, floor, ceil, sign.
      Se pueden graficar varias funciones separando con ; dentro de "y = ...":
          y = sin(x); cos(x)

  ► LaTeX (expresiones matemáticas)
      Escribe expresiones inline con $...$ o en bloque con $$...$$:
          El area es $A = pi r^2$.
          $$integral_0^inf e^(-x^2) dx = sqrt(pi)/2$$
      Se requiere matplotlib con mathtext (sin LaTeX externo).

Dependencias:
    pip install mistune hershey-fonts matplotlib numpy
"""

from __future__ import annotations

import argparse
import sys

from . import __version__, config
from .actualizaciones import avisar_si_hay_actualizacion
from .console import configurar_consola
from .ai_prompt import AI_SYSTEM_PROMPT, FIELDS_EXAMPLE
from .api import FaltantesError, convert, convert_fields
from .fonts import DEFAULT_FONT, FONTS, list_fonts
from .jitter import HumanJitterConfig
from .writers import _HAS_REPORTLAB


def main():
    configurar_consola()
    ap = argparse.ArgumentParser(
        description="Convierte Markdown a G-code para plotter casero.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    ap.add_argument("--version",        action="version",
                    version=f"md2gcode {__version__}",
                    help="Muestra la versión del programa y sale")
    ap.add_argument(
        "--sin-aviso-actualizacion",
        action="store_true",
        help="No consultar si hay una version nueva de md2gcode.",
    )
    ap.add_argument("input",            nargs="?",  help="Archivo .md de entrada")
    ap.add_argument("--font",           default=DEFAULT_FONT,
                    help=f"Tipografía (default: {DEFAULT_FONT})")
    ap.add_argument("--font-path",      default=None,
                    help="Ruta explícita al JSON de la fuente manuscrita (p. ej. otra "
                         "letra sin que el archivo se llame mi_letra.json). "
                         "Sin esto se usa el 'custom' del catálogo de --font.")
    ap.add_argument("--blank",          action="store_true",
                    help="Convierte párrafos aislados BLANCOnn en nn mm de página "
                         "en blanco (para rellenar a mano después).")
    ap.add_argument("--output-dir",     default="gcode",
                    help="Carpeta donde se guardan los .gcode/.pdf (default: gcode/)")
    ap.add_argument("--output-format",  default="gcode",
                    choices=["gcode", "pdf"],
                    help="Formato de salida: gcode (uno o varios .gcode) o "
                         "pdf (un único PDF vectorial multi-página) (default: gcode)")
    ap.add_argument("--merge-gap",      type=float, default=None,
                    help=f"Fusiona trazos a menos de X mm (default: "
                         f"{config.DEFAULT_MERGE_GAP}; con --blocks: 0, para "
                         "no soldar letras pequeñas entre sí)")
    ap.add_argument("--orientation",    default="portrait",
                    choices=["portrait", "landscape"],
                    help="Orientación del papel: portrait (175×210) o landscape (210×175) (default: portrait)")
    ap.add_argument("--list-fonts",     action="store_true",
                    help="Muestra las tipografías disponibles y sale")
    ap.add_argument("--print-ai-prompt", action="store_true",
                    help="Imprime el prompt de sistema para la IA generadora de Markdown y sale")

    # ── relleno de formularios/formatos por coordenadas exactas ────────────
    ap.add_argument("--fields",         default=None,
                    help="Archivo de campos por coordenadas (.json o .txt) para rellenar "
                         "un formulario/formato ya impreso, SIN necesidad de un .md de entrada")
    ap.add_argument("--fields-data",    default=None,
                    help="CSV con datos (cabecera = nombres de columna) para generar una "
                         "copia por fila usando --fields como plantilla con marcadores {columna}")
    ap.add_argument("--print-fields-example", action="store_true",
                    help="Imprime un archivo de campos de ejemplo (formato --fields) y sale")
    ap.add_argument("--blocks", default=None,
                    help="JSON {blocks, perfil} exportado por el editor de "
                         "estructura (layout_editor/editor.html); genera un "
                         ".gcode de una página con los bloques en su sitio")

    # ── opciones de variación "humana" del trazo (opcionales) ──────────────
    ap.add_argument("--human-jitter",   action="store_true",
                    help="Activa una variación sutil tipo 'escritura a mano' en los trazos "
                         "(desactivada por defecto; no afecta al G-code si no se usa)")
    ap.add_argument("--jitter-natural", type=float, default=HumanJitterConfig.natural,
                    help="[mi-letra] intensidad de la irregularidad de línea/palabra/letra "
                         "(0=nada, 1=normal, 2=descuidado; default 1)")
    ap.add_argument("--no-human-jitter", action="store_true",
                    help="con --font mi-letra la variación humana se activa sola; esto la apaga")
    ap.add_argument("--jitter-amp",     type=float, default=HumanJitterConfig.jitter_amp,
                    help=f"Amplitud (mm) del temblor punto a punto (default: {HumanJitterConfig.jitter_amp})")
    ap.add_argument("--jitter-freq",    type=float, default=HumanJitterConfig.jitter_freq,
                    help=f"Frecuencia del temblor, 0=suave 1=errático (default: {HumanJitterConfig.jitter_freq})")
    ap.add_argument("--jitter-baseline", type=float, default=HumanJitterConfig.baseline_amp,
                    help=f"Variación (mm) de la línea base por carácter (default: {HumanJitterConfig.baseline_amp})")
    ap.add_argument("--jitter-slant",   type=float, default=HumanJitterConfig.slant_jitter,
                    help=f"Variación de inclinación por carácter, en grados (default: {HumanJitterConfig.slant_jitter})")
    ap.add_argument("--jitter-size",    type=float, default=HumanJitterConfig.size_jitter,
                    help=f"Variación relativa de tamaño por carácter, 0-1 (default: {HumanJitterConfig.size_jitter})")
    ap.add_argument("--jitter-overshoot", type=float, default=HumanJitterConfig.overshoot_amp,
                    help=f"Extensión (mm) de pequeños sobre-trazos al levantar pluma (default: {HumanJitterConfig.overshoot_amp})")
    ap.add_argument("--jitter-pressure", type=float, default=HumanJitterConfig.pressure_drift,
                    help=f"Deriva (mm) simulando variación de presión (default: {HumanJitterConfig.pressure_drift})")
    ap.add_argument("--jitter-seed",    type=int, default=None,
                    help="Semilla aleatoria para reproducir exactamente la misma variación (default: aleatoria)")

    # ── faltantes de glifos (regla v2) ─────────────────────────────────────
    ap.add_argument("--sin-plantilla-faltantes", action="store_true",
                    help="genera el documento aunque falten glifos en la fuente "
                         "(no comprueba faltantes ni aborta; los glifos ausentes "
                         "se omiten en el render).")

    args = ap.parse_args()
    if not getattr(args, "sin_aviso_actualizacion", False):
        avisar_si_hay_actualizacion()

    if args.list_fonts:
        list_fonts()
        sys.exit(0)

    if args.print_ai_prompt:
        print(AI_SYSTEM_PROMPT)
        sys.exit(0)

    if args.print_fields_example:
        print(FIELDS_EXAMPLE)
        sys.exit(0)

    if args.blocks and (args.input or args.fields or args.fields_data):
        print("[!] --blocks es excluyente con la entrada .md y con --fields")
        sys.exit(1)
    if args.merge_gap is None:
        args.merge_gap = 0.0 if args.blocks else config.DEFAULT_MERGE_GAP

    if not args.input and not args.fields and not args.blocks:
        from .editor import main as editor_main
        sys.exit(editor_main())

    if args.font not in FONTS:
        print(f"[!] Fuente desconocida: '{args.font}'")
        list_fonts()
        sys.exit(1)

    if args.output_format == "pdf" and not args.blocks and not _HAS_REPORTLAB:
        print("[!] --output-format pdf requiere reportlab → pip install reportlab")
        sys.exit(1)

    jitter_cfg = HumanJitterConfig(
        # Con --blocks la posición es la que el usuario acomodó en el
        # editor: jitter solo si lo pide explícito, no el automático.
        enabled        = (args.human_jitter or
                          (not args.blocks
                           and bool(FONTS[args.font].get('custom'))
                           and not args.no_human_jitter)),
        natural        = args.jitter_natural,
        seed           = args.jitter_seed,
        jitter_amp     = args.jitter_amp,
        jitter_freq    = args.jitter_freq,
        baseline_amp   = args.jitter_baseline,
        slant_jitter   = args.jitter_slant,
        size_jitter    = args.jitter_size,
        overshoot_amp  = args.jitter_overshoot,
        pressure_drift = args.jitter_pressure,
    )

    # Regla v2: ¿comprobar faltantes o no?
    comprobar_faltantes = not args.sin_plantilla_faltantes
    if not comprobar_faltantes:
        print("[!] --sin-plantilla-faltantes: se omite la comprobación de "
              "glifos; los glifos ausentes se omitirán en el render.",
              file=sys.stderr)

    if args.blocks:
        from pathlib import Path

        from .bloques import generar_gcode_bloques, generar_pdf_bloques
        src = Path(args.blocks)
        out_dir = Path(args.output_dir)
        if not out_dir.is_absolute():
            out_dir = src.parent / out_dir
        try:
            generar = (generar_pdf_bloques if args.output_format == "pdf"
                       else generar_gcode_bloques)
            salida, avisos = generar(
                src, out_dir / f"{src.stem}.{args.output_format}",
                font_key=args.font, font_path=args.font_path,
                orientation=args.orientation, merge_gap=args.merge_gap,
                human_jitter=jitter_cfg,
                comprobar_faltantes=comprobar_faltantes,
            )
        except FaltantesError as exc:
            print(f"[!] {exc}")
            sys.exit(1)
        except (FileNotFoundError, ValueError, RuntimeError) as exc:
            print(f"[!] {exc}")
            sys.exit(1)
        for aviso in avisos:
            print(f"[!] {aviso}", file=sys.stderr)
        print(f"[OK]  {src.name} -> {salida}")
        sys.exit(0)

    if args.fields:
        try:
            convert_fields(
                fields_path  = args.fields,
                data_path    = args.fields_data,
                font_key     = args.font,
                output_dir   = args.output_dir,
                merge_gap    = args.merge_gap,
                orientation  = args.orientation,
                human_jitter = jitter_cfg,
                output_format = args.output_format,
                font_path    = args.font_path,
                verbose      = True,
                comprobar_faltantes = comprobar_faltantes,
            )
        except FaltantesError as exc:
            print(f"[!] {exc}")
            sys.exit(1)
        except (FileNotFoundError, ValueError, RuntimeError) as exc:
            print(f"[!] {exc}")
            sys.exit(1)
        sys.exit(0)

    if not args.input:
        print("[!] Falta el archivo .md de entrada (o usa --fields para el modo por coordenadas)")
        sys.exit(1)

    # Error claro sin traceback para fallos esperados (archivo que no
    # existe, xrange inválido, reportlab ausente, faltantes de glifos...),
    # igual que la rama --fields de arriba.
    try:
        convert(
            md_path      = args.input,
            font_key     = args.font,
            output_dir   = args.output_dir,
            merge_gap    = args.merge_gap,
            orientation  = args.orientation,
            human_jitter = jitter_cfg,
            output_format = args.output_format,
            font_path    = args.font_path,
            blank_blocks = args.blank,
            verbose      = True,
            comprobar_faltantes = comprobar_faltantes,
        )
    except FaltantesError as exc:
        print(f"[!] {exc}")
        sys.exit(1)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"[!] {exc}")
        sys.exit(1)

if __name__ == "__main__":
    main()
