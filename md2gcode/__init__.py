"""md2gcode — Markdown a G-code / PDF para plotter casero (paquete modular).

Misma salida que el md2gcode.py original; solo cambia la organización:
un módulo por responsabilidad, sin monkey-patching.
"""

from .api import convert, convert_fields, render_fields, render_pages
from .config import set_cap_heights, set_line_gap_ratio, set_page_margins
from .jitter import HumanJitterConfig

__version__ = "2.1.0"

__all__ = [
    "convert", "convert_fields", "render_fields", "render_pages",
    "set_cap_heights", "set_line_gap_ratio", "set_page_margins",
    "HumanJitterConfig", "__version__",
]
