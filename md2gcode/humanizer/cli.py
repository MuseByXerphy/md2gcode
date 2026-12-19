import argparse, json
from .calibracion import DEFAULTS, load_gray, measure_scan
from .perfil import load, save, summarize
from .motor import HumanizerEngine

def cmd_calibrar(args):
    if not 10 <= len(args.scans) <= 20:
        print(f"Aviso: se esperaban 10-20 escaneos; llegaron {len(args.scans)}")
    records = []
    for i, path in enumerate(args.scans):
        page = args.primera_pagina + i
        gray, dpi = load_gray(path, args.dpi)
        records.append(measure_scan(
            gray, dpi,
            page_parity="odd" if page % 2 else "even",
            margin_mm=args.margin_mm, grid_mm=args.grid_mm))
    meta = {
        "dpi_declarado": args.dpi, "page_mm": args.page_mm,
        "margin_mm": args.margin_mm, "grid_mm": args.grid_mm,
        "primera_pagina": args.primera_pagina,
        "ink_threshold": DEFAULTS["ink_threshold"],
        "nota": "rejilla y margen no se detectan en la imagen",
    }
    save(summarize(records, meta), args.out)
    print(f"OK: {len(records)} escaneos -> {args.out}")

def cmd_plan(args):
    perfil = load(args.perfil)
    glyphs = load(args.glifos) if args.glifos else None
    engine = HumanizerEngine(perfil, glyphs=glyphs, seed=args.seed,
                             double_pass=args.double_pass)
    plan = engine.page_plan(args.texto, seed=args.seed,
                            page_number=args.pagina)
    print(json.dumps(plan, indent=2, ensure_ascii=False))

def main(argv=None):
    p = argparse.ArgumentParser(prog="md2gcode-humanizer")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("calibrar")
    c.add_argument("scans", nargs="+")
    c.add_argument("--dpi", type=float, default=None)
    c.add_argument("--page-mm", type=float, nargs=2, default=DEFAULTS["page_mm"])
    c.add_argument("--margin-mm", type=float, default=20.0)
    c.add_argument("--grid-mm", type=float, default=10.0)
    c.add_argument("--primera-pagina", type=int, default=1)
    c.add_argument("-o", "--out", default="perfil_humanizador.json")
    c.set_defaults(fn=cmd_calibrar)
    q = sub.add_parser("plan")
    q.add_argument("--perfil", default="perfil_humanizador.json")
    q.add_argument("--glifos", default=None, help="mi_letra.json opcional")
    q.add_argument("--seed", type=int, default=0)
    q.add_argument("--pagina", type=int, default=1)
    q.add_argument("--double-pass", action="store_true")
    q.add_argument("texto")
    q.set_defaults(fn=cmd_plan)
    args = p.parse_args(argv)
    args.fn(args)

if __name__ == "__main__":
    main()
