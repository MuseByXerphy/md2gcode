"""Globales de página y tipografía (área, márgenes, CAP_H, interlineado). (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

from typing import Dict


BASE_AREA_W: float = 175.0   # ancho base en portrait (mm) — no cambiar en runtime
BASE_AREA_H: float = 210.0   # alto  base en portrait (mm) — no cambiar en runtime

AREA_W: float = BASE_AREA_W
AREA_H: float = BASE_AREA_H

MARGIN_L: float = 0#5.0
MARGIN_R: float = 0#5.0
MARGIN_T: float = 0#6.0
MARGIN_B: float = 0#6.0

CX0: float = MARGIN_L
CX1: float = AREA_W - MARGIN_R
CY0: float = MARGIN_B
CY1: float = AREA_H - MARGIN_T
CW:  float = CX1 - CX0

CURRENT_ORIENTATION: str = "portrait"


def _configure_page(orientation: str = "portrait") -> None:
    """
    Actualiza las constantes de área en función de la orientación del papel.
    Debe llamarse ANTES de crear TextEngine / Layout.

    portrait  → 175 × 210 mm  (plotter en vertical, predeterminado)
    landscape → 210 × 175 mm  (plotter en horizontal, más ancho)

    Es idempotente: se puede llamar varias veces (p.ej. desde la GUI al
    cambiar parámetros) sin que el área "se invierta" por error.
    """
    global AREA_W, AREA_H, CX0, CX1, CY0, CY1, CW, CURRENT_ORIENTATION
    CURRENT_ORIENTATION = orientation
    if orientation == "landscape":
        AREA_W, AREA_H = BASE_AREA_H, BASE_AREA_W
    else:
        AREA_W, AREA_H = BASE_AREA_W, BASE_AREA_H
    CX0 = MARGIN_L
    CX1 = AREA_W - MARGIN_R
    CY0 = MARGIN_B
    CY1 = AREA_H - MARGIN_T
    CW  = CX1 - CX0


def set_page_margins(left: float = 0.0, right: float = 0.0,
                      top: float = 0.0, bottom: float = 0.0) -> None:
    """Actualiza los márgenes globales y recalcula el área útil manteniendo
    la orientación actual. Pensado para ser llamado desde la GUI."""
    global MARGIN_L, MARGIN_R, MARGIN_T, MARGIN_B
    MARGIN_L, MARGIN_R, MARGIN_T, MARGIN_B = left, right, top, bottom
    _configure_page(CURRENT_ORIENTATION)


TRAVEL_F:    float = 2700.0   # mm/min  viaje con pluma arriba
DRAW_F:      float = 2700.0   # mm/min  velocidad de trazo

PEN_UP_Z:    float = 1      # mm  — vuelo bajo: menos rebote al bajar
PEN_DOWN_Z:  float = 0.0      # mm
PEN_DOWN_F:  float = 5000    # 180 mm/min  — bajada lenta: evita rebote
PEN_SETTLE:  float = 0.0     # 0.08s  — pausa servo tras bajar

# Fusión de trazos: si el hueco entre el fin de un trazo y el inicio del
# siguiente es menor que este valor, se unen en una sola polilínea.
# Esto elimina la mayoría de los puntos causados por subidas/bajadas.
DEFAULT_MERGE_GAP: float = 1.0   # mm antes 0.5

# Topes anti-DoS de los bloques ```plot``` (hallazgo Claude §6, Alto):
# sin tope, samples=300000 tarda ~1.5 s y ~150 MB y samples=3000000,
# ~10 s y ~900 MB (y 78 MB de G-code). Un samples=999999999 cabe en
# 1024 bytes de texto, así que el tope se aplica al parsear
# (markdown.py) y de forma defensiva al renderizar (plots.py).
PLOT_MAX_SAMPLES: int = 5000
PLOT_MAX_MM: float = 500.0   # ancho/alto máximos de una gráfica (mm)


CAP_H: Dict[str, float] = { #aqui se define la altura del texto en milimetros
    "h1":    9.0, #9
    "h2":    7.5, #7.5
    "h3":    6.0, #6
    "body":  9.0, #5
    "list":  5.0, #5
    "tbl_h": 4.5, #4.5
    "tbl_b": 4.0, #4
}

LINE_GAP_RATIO: float = 0.2 #0.55 aqui se define el espaciado total entre lineas

# Copias inmutables de los valores originales, usadas por la GUI para el
# botón "Restablecer valores por defecto" (no se modifican en runtime).
DEFAULT_CAP_H: Dict[str, float] = dict(CAP_H)
DEFAULT_LINE_GAP_RATIO: float   = LINE_GAP_RATIO
DEFAULT_MARGINS: Dict[str, float] = {"left": 0.0, "right": 0.0, "top": 0.0, "bottom": 0.0}

# Etiquetas legibles para cada clave de CAP_H (usadas en la GUI)
CAP_H_LABELS: Dict[str, str] = {
    "h1":    "Título H1 (mm)",
    "h2":    "Subtítulo H2 (mm)",
    "h3":    "Sección H3 (mm)",
    "body":  "Párrafo / body (mm)",
    "list":  "Elemento de lista (mm)",
    "tbl_h": "Cabecera de tabla (mm)",
    "tbl_b": "Celda de tabla (mm)",
}


def set_cap_heights(values: Dict[str, float]) -> None:
    """Actualiza in-place el diccionario global CAP_H (usado por la GUI)."""
    for key, val in values.items():
        if key in CAP_H:
            CAP_H[key] = float(val)


def set_line_gap_ratio(value: float) -> None:
    """Actualiza el espaciado entre líneas global (usado por la GUI)."""
    global LINE_GAP_RATIO
    LINE_GAP_RATIO = float(value)


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


# ── Casillas de fórmulas LaTeX ───────────────────────────────────────────────
# Tolerancia numérica (mm) para considerar que una fórmula "cabe" en su
# casilla. Evita escalados absurdos por ruido de coma flotante.
LATEX_FIT_EPS: float = 1e-6
# Umbral de aviso (NO de corte): si la escala necesaria para caber es menor
# que este valor, se emite una advertencia por stderr porque la fórmula
# queda por debajo del tamaño legible. La fórmula SIEMPRE se escala lo
# necesario para caber dentro de la casilla: este valor nunca provoca que
# se deje de escalar (P0.1).
LATEX_SCALE_MIN: float = 0.05

# Ronda 3 (punto 3 del encargo): holgura (mm) que se resta a la casilla
# antes de calcular la escala, para que la fórmula NO toque el límite
# exacto. Cubre el grosor del trazo (≈0.3 mm con pluma) y errores de
# redondeo. Se aplica por igual en el compositor (ecuaciones.py) y en la
# ruta mathtext (latex.py).
LATEX_FIT_MARGIN_MM: float = 0.35