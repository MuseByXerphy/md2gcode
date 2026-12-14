"""Lanzador unico para md2gcode.

Sin argumentos: abre la GUI tkinter.
Con argumentos: delega en md2gcode.cli.main().
"""

import sys

from md2gcode.console import configurar_consola


def _gui_disponible():
    try:
        import tkinter  # noqa: F401
        return True
    except Exception:
        return False


def main():
    configurar_consola()
    if len(sys.argv) > 1:
        from md2gcode.cli import main as cli_main
        return cli_main()

    if not _gui_disponible():
        sys.stderr.write(
            "md2gcode: no se encontro tkinter. Instala python3-tk (Linux) "
            "o usa la CLI pasando argumentos.\n"
        )
        return 1

    from md2gcode.actualizaciones import avisar_si_hay_actualizacion
    avisar_si_hay_actualizacion()
    from md2gcode.gui import launch_gui
    launch_gui()
    return 0


if __name__ == "__main__":
    sys.exit(main())
