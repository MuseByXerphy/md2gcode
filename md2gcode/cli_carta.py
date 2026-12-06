"""CLI fino de carta.py: python -m md2gcode.cli_carta entrada.pdf -o salida.pdf.

Toda la lógica vive en md2gcode.carta (fit_pdf); aquí solo se expone main().
"""

from .carta import main

__all__ = ["main"]

if __name__ == "__main__":
    main()
