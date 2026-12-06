#!/usr/bin/env python3
"""Driver para la prueba de equivalencia: aplica los setters que usa el
puente (cap_body distinto, márgenes no cero, jitter con seed distinta)
y convierte un .md a G-code.

Se corre dos veces con el mismo .md: una contra el md2gcode.py original
(copiado a un temporal, con mi_letra.json sintética junto a él) y otra
contra el paquete modular (PYTHONPATH=raíz modular, --font-path a la
fuente sintética). El original no acepta --font-path en convert(), así
que ese argumento es opcional y solo se pasa en el lado modular.

Uso:
    python driver_setters.py entrada.md --out-dir salida [--font-path fuente.json]
"""
from __future__ import annotations

import argparse
import sys

import md2gcode
from md2gcode import HumanJitterConfig


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("input")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--font-path", default=None)
    args = ap.parse_args()

    # Setters del puente con valores NO predeterminados (como los mandaría
    # el panel): cap_body 7.0 en vez de 9.0, márgenes no cero, interlineado
    # 0.4 en vez de 0.2, jitter con seed 7 en vez de 11.
    md2gcode.set_cap_heights({"body": 7.0, "h1": 7.0, "h2": 6.0})
    md2gcode.set_page_margins(left=5.0, right=5.0, top=3.0, bottom=3.0)
    md2gcode.set_line_gap_ratio(0.4)
    jit = HumanJitterConfig(enabled=True, seed=7, natural=0.7,
                            jitter_amp=0.12, jitter_freq=0.35,
                            baseline_amp=0.22, slant_jitter=2.5,
                            size_jitter=0.035)
    kwargs = {}
    if args.font_path:
        kwargs["font_path"] = args.font_path
    md2gcode.convert(args.input, font_key="mi-letra",
                     output_dir=args.out_dir, output_format="gcode",
                     human_jitter=jit, **kwargs)


if __name__ == "__main__":
    main()
