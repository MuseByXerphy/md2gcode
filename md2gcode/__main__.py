"""python -m md2gcode — CLI del motor."""

if __name__ == "__main__":
    try:
        from .cli import main
    except ImportError as exc:
        # Sin dependencias (mistune, HersheyFonts, numpy...) el import
        # ya no termina el proceso con sys.exit (hallazgo Claude §6,
        # Bajo): aquí se traduce a un mensaje claro y salida 1.
        print(f"[!] {exc}")
        raise SystemExit(1)
    main()
