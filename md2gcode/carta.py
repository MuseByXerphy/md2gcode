#!/usr/bin/env python3
"""
to_notebookCarta.py — Igual que to_notebookA4.py, pero usando HOJA CARTA
(Letter, 215.9x279.4 mm) como lienzo de impresión en vez de A4.

Coloca un PDF de varias páginas generado por md2gcode.py (175x210 mm cada
página) en la posición correcta dentro de un lienzo Carta, listo para
IMPRESIÓN A DOS CARAS MANUAL sobre hojas de libreta de 200x260 mm.

Por qué Carta funciona igual que A4:
    Tu hoja (200x260 mm) cabe en Carta (215.9x279.4 mm) en ambas
    dimensiones, así que Carta sirve como "lienzo" virtual. Comparado con
    A4 hay más margen horizontal (sobran ~7.95 mm por lado en vez de 5 mm)
    y menos vertical (sobran ~19.4 mm en vez de 37 mm).

Cómo se alimenta tu hoja en la bandeja (se asume lo mismo que en A4):
    • Horizontal: las guías laterales CENTRAN la hoja.
    • Vertical: el borde SUPERIOR de la hoja se empuja contra el tope
      trasero.

DOS ARCHIVOS PARA IMPRESIÓN MANUAL A DOS CARAS:
        • <salida>_impares.pdf → páginas 1, 3, 5, ... (FRENTES, sin espejo)
        • <salida>_pares.pdf   → páginas 2, 4, 6, ... (REVERSOS, con espejo)

    Flujo: imprime IMPARES, voltea la pila sobre su eje vertical, vuelve a
    cargarla e imprime PARES. Con --empezar-derecha se invierte el patrón
    de perforación.

Uso:
    python to_notebookCarta.py entrada.pdf
    python to_notebookCarta.py entrada.pdf --output salida.pdf
    python to_notebookCarta.py entrada.pdf --left 15 --right 10 --top 32.5 --bottom 13
    python to_notebookCarta.py entrada.pdf --empezar-derecha

    Genera: entrada_carta_impares.pdf y entrada_carta_pares.pdf
    (o salida_impares.pdf / salida_pares.pdf si usas --output salida.pdf).

Al imprimir:
    1. Tamaño de papel: Carta (Letter)
    2. Escala: 100% / "Tamaño real" (NUNCA "Ajustar a página")
    3. Imprime primero el archivo _impares.pdf
    4. Voltea la pila sobre su eje vertical y vuelve a cargarla
    5. Imprime el archivo _pares.pdf sobre esa misma pila
"""

import argparse
import sys
from pathlib import Path
from typing import Tuple

from pypdf import PdfReader, PdfWriter, Transformation
from pypdf.generic import RectangleObject

MM = 72.0 / 25.4  # 1 mm en puntos PDF (72 pt = 1 in = 25.4 mm)

# Lienzo de impresión = Carta / Letter (8.5 x 11 in)
CANVAS_W_MM = 215.9
CANVAS_H_MM = 279.4
CANVAS_NAME = "Carta"

# Hoja física real de la libreta
SHEET_W_MM = 200.0
SHEET_H_MM = 260.0

# Márgenes medidos (desde el borde de TU HOJA hasta el área rayada/útil)
DEFAULT_LEFT_MM = 15.0
DEFAULT_RIGHT_MM = 10.0
DEFAULT_TOP_MM = 32.5
DEFAULT_BOTTOM_MM = 13.0


def _offsets_for_side(
    perforacion_izquierda: bool,
    left_mm: float,
    right_mm: float,
    top_mm: float,
    bottom_mm: float,
    sheet_w_mm: float,
    sheet_h_mm: float,
    canvas_w_mm: float,
    canvas_h_mm: float,
) -> Tuple[float, float]:
    """Calcula (offset_x_mm, offset_y_mm) dentro del lienzo, según de qué
    lado queda la perforación en esa página en particular."""
    if not perforacion_izquierda:
        left_mm, right_mm = right_mm, left_mm

    # Horizontal: hoja centrada por las guías laterales
    sheet_left_in_canvas_mm = (canvas_w_mm - sheet_w_mm) / 2.0
    offset_x_mm = sheet_left_in_canvas_mm + left_mm

    # Vertical: borde superior de la hoja contra el tope trasero
    sheet_bottom_in_canvas_mm = canvas_h_mm - sheet_h_mm
    offset_y_mm = sheet_bottom_in_canvas_mm + bottom_mm

    return offset_x_mm, offset_y_mm


# Tamaños de página de entrada que acepta fit_pdf (mm). El original
# asumía 175×210 (o 189.9×251.4 con --carta-completa) sin comprobarlo (A3).
EXPECTED_PAGE_MM = (175.0, 210.0)
EXPECTED_PAGE_CARTA_COMPLETA_MM = (189.9, 251.4)
_PAGE_TOL_MM = 0.5


def _check_input_page_size(reader, carta_completa: bool) -> None:
    """Valida el mediabox de la primera página contra el tamaño esperado
    (A3): 175×210 mm, o 189.9×251.4 mm con --carta-completa; tolerancia
    ±0.5 mm. Un PDF de otro tamaño daría offsets y recortes silenciosos."""
    if not reader.pages:
        raise ValueError("El PDF de entrada no tiene páginas.")
    mb = reader.pages[0].mediabox
    w_mm = (float(mb.right) - float(mb.left)) / MM
    h_mm = (float(mb.top) - float(mb.bottom)) / MM
    exp_w, exp_h = (EXPECTED_PAGE_CARTA_COMPLETA_MM if carta_completa
                    else EXPECTED_PAGE_MM)
    if abs(w_mm - exp_w) > _PAGE_TOL_MM or abs(h_mm - exp_h) > _PAGE_TOL_MM:
        raise ValueError(
            f"El PDF de entrada mide {w_mm:.1f}×{h_mm:.1f} mm en su primera "
            f"página, pero se esperaba {exp_w}×{exp_h} mm "
            f"({'--carta-completa' if carta_completa else '175×210 mm por defecto'}). "
            f"Genera el PDF con md2gcode con el área correspondiente "
            f"(--area-ancho {exp_w} --area-alto {exp_h}) o usa --carta-completa "
            f"si el PDF ya es de {EXPECTED_PAGE_CARTA_COMPLETA_MM[0]}×"
            f"{EXPECTED_PAGE_CARTA_COMPLETA_MM[1]} mm.")


def fit_pdf(
    input_path: Path,
    output_impares_path: Path,
    output_pares_path: Path,
    left_mm: float,
    right_mm: float,
    top_mm: float,
    bottom_mm: float,
    sheet_w_mm: float = SHEET_W_MM,
    sheet_h_mm: float = SHEET_H_MM,
    canvas_w_mm: float = CANVAS_W_MM,
    canvas_h_mm: float = CANVAS_H_MM,
    empezar_derecha: bool = False,
    carta_completa: bool = False,
) -> None:
    # Márgenes: sin validar, --left 150 --right 150 se aceptaban sin
    # avisar y el área útil quedaba en negativo (hallazgo Claude §6,
    # Bajo). left+right debe ser menor que el ancho de la hoja y
    # top+bottom menor que su alto; ningún margen puede ser negativo.
    for name, val in (("left", left_mm), ("right", right_mm),
                      ("top", top_mm), ("bottom", bottom_mm)):
        if val < 0:
            raise ValueError(f"Margen --{name} inválido: {val} mm (no puede ser negativo).")
    if sheet_w_mm <= 0 or sheet_h_mm <= 0:
        raise ValueError(f"Tamaño de hoja inválido: {sheet_w_mm}×{sheet_h_mm} mm (debe ser > 0).")
    if left_mm + right_mm >= sheet_w_mm:
        raise ValueError(
            f"Márgenes --left {left_mm} y --right {right_mm} suman "
            f"{left_mm + right_mm} mm, más que el ancho de la hoja "
            f"({sheet_w_mm} mm): no queda área útil.")
    if top_mm + bottom_mm >= sheet_h_mm:
        raise ValueError(
            f"Márgenes --top {top_mm} y --bottom {bottom_mm} suman "
            f"{top_mm + bottom_mm} mm, más que el alto de la hoja "
            f"({sheet_h_mm} mm): no queda área útil.")
    # B5: PDFs cifrados o corruptos dan error claro en vez de un
    # traceback críptico de pypdf (o un PDF vacío a medias).
    try:
        reader = PdfReader(str(input_path))
        if reader.is_encrypted:
            raise ValueError(
                f"El PDF de entrada está cifrado: {input_path}. "
                f"Quita la contraseña antes de pasarlo a Carta.")
        _check_input_page_size(reader, carta_completa)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(
            f"No se pudo leer el PDF de entrada {input_path} "
            f"(¿corrupto o no es un PDF?): {exc}") from exc
    writer_impares = PdfWriter()  # páginas 1,3,5... (frentes, sin espejo)
    writer_pares = PdfWriter()    # páginas 2,4,6... (reversos, con espejo)

    canvas_w_pt = canvas_w_mm * MM
    canvas_h_pt = canvas_h_mm * MM

    n_pages = len(reader.pages)
    n_impares = 0
    n_pares = 0

    for i, page in enumerate(reader.pages):
        page_num = i + 1  # 1-indexado
        # Página impar (1,3,5...) = frente; par (2,4,6...) = reverso.
        es_frente = (page_num % 2 == 1)
        # Si la página 1 empieza con perforación a la izquierda (default),
        # los frentes van con perforación izquierda y los reversos con
        # perforación derecha (espejo). --empezar-derecha invierte todo.
        if empezar_derecha:
            perforacion_izquierda = not es_frente
        else:
            perforacion_izquierda = es_frente

        offset_x_mm, offset_y_mm = _offsets_for_side(
            perforacion_izquierda, left_mm, right_mm, top_mm, bottom_mm,
            sheet_w_mm, sheet_h_mm, canvas_w_mm, canvas_h_mm,
        )

        writer = writer_impares if es_frente else writer_pares
        blank = writer.add_blank_page(width=canvas_w_pt, height=canvas_h_pt)
        transform = Transformation().translate(
            tx=offset_x_mm * MM, ty=offset_y_mm * MM
        )
        blank.merge_transformed_page(page, transform)
        blank.mediabox = RectangleObject((0, 0, canvas_w_pt, canvas_h_pt))

        if es_frente:
            n_impares += 1
        else:
            n_pares += 1

        lado = "IZQUIERDA" if perforacion_izquierda else "DERECHA"
        tipo = "frente (impar)" if es_frente else "reverso (par, espejo)"
        destino = output_impares_path.name if es_frente else output_pares_path.name
        print(f"  página {page_num}/{n_pages}: {tipo:<22} "
              f"perforación {lado:<9} "
              f"offset x={offset_x_mm:.2f}mm y={offset_y_mm:.2f}mm  -> {destino}")

    with open(output_impares_path, "wb") as f:
        writer_impares.write(f)
    with open(output_pares_path, "wb") as f:
        writer_pares.write(f)

    print()
    print(f"[OK] {n_pages} página(s) procesada(s) "
          f"({n_impares} impares, {n_pares} pares).")
    print(f"     Lienzo de impresión: {CANVAS_NAME} ({canvas_w_mm:.1f} x {canvas_h_mm:.1f} mm)")
    print(f"     Impares (frentes)  guardadas en: {output_impares_path}")
    print(f"     Pares   (reversos) guardadas en: {output_pares_path}")
    print()
    print("Al imprimir:")
    print(f"  1. Tamaño de papel: {CANVAS_NAME} (Letter)")
    print("  2. Escala: 100% / 'Tamaño real' (NO 'Ajustar a página')")
    print(f"  3. Imprime primero: {output_impares_path.name}")
    print("  4. Voltea la pila sobre su eje vertical y vuelve a cargarla en la bandeja")
    print(f"  5. Imprime: {output_pares_path.name}")
    print("  6. Mete la primera hoja con el borde SUPERIOR contra el tope trasero, "
          f"perforación a la {'DERECHA' if empezar_derecha else 'IZQUIERDA'}, "
          "centrada con las guías laterales.")


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                  formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", type=Path, help="PDF generado por md2gcode.py (175x210 mm)")
    ap.add_argument("--output", "-o", type=Path, default=None,
                     help="Nombre base del PDF de salida (default: <entrada>_carta.pdf). "
                          "Se generan DOS archivos a partir de este nombre: "
                          "<base>_impares.pdf y <base>_pares.pdf")
    ap.add_argument("--left", type=float, default=DEFAULT_LEFT_MM,
                     help=f"Margen izquierdo de tu hoja en mm (default {DEFAULT_LEFT_MM})")
    ap.add_argument("--right", type=float, default=DEFAULT_RIGHT_MM,
                     help=f"Margen derecho de tu hoja en mm (default {DEFAULT_RIGHT_MM})")
    ap.add_argument("--top", type=float, default=DEFAULT_TOP_MM,
                     help=f"Margen superior de tu hoja en mm (default {DEFAULT_TOP_MM})")
    ap.add_argument("--bottom", type=float, default=DEFAULT_BOTTOM_MM,
                     help=f"Margen inferior de tu hoja en mm (default {DEFAULT_BOTTOM_MM})")
    ap.add_argument("--sheet-width", type=float, default=SHEET_W_MM,
                     help=f"Ancho de tu hoja física en mm (default {SHEET_W_MM})")
    ap.add_argument("--sheet-height", type=float, default=SHEET_H_MM,
                     help=f"Alto de tu hoja física en mm (default {SHEET_H_MM})")
    ap.add_argument("--carta-completa", action="store_true",
                     help="Usa TODA la hoja Carta (sin libreta): equivale a --sheet-width 215.9 "
                          "--sheet-height 279.4 --left 13 --right 13 --top 14 --bottom 14. "
                          "El PDF de entrada debe medir 189.9 x 251.4 mm "
                          "(md2gcode / run_realista.py --area-ancho 189.9 --area-alto 251.4).")
    ap.add_argument("--empezar-derecha", action="store_true",
                     help="La página 1 (primer frente) tiene la perforación "
                          "a la DERECHA en vez de la izquierda (default).")
    args = ap.parse_args()
    if args.carta_completa:
        args.sheet_width, args.sheet_height = CANVAS_W_MM, CANVAS_H_MM
        args.left = args.right = 13.0
        args.top = args.bottom = 14.0

    if not args.input.exists():
        ap.error(f"No existe el archivo: {args.input}")

    output_base = args.output or args.input.with_name(args.input.stem + "_carta.pdf")
    output_impares = output_base.with_name(output_base.stem + "_impares" + output_base.suffix)
    output_pares = output_base.with_name(output_base.stem + "_pares" + output_base.suffix)

    try:
        fit_pdf(
            input_path=args.input,
            output_impares_path=output_impares,
            output_pares_path=output_pares,
            left_mm=args.left,
            right_mm=args.right,
            top_mm=args.top,
            bottom_mm=args.bottom,
            sheet_w_mm=args.sheet_width,
            sheet_h_mm=args.sheet_height,
            empezar_derecha=args.empezar_derecha,
            carta_completa=args.carta_completa,
        )
    except ValueError as exc:
        print(f"[!] {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
