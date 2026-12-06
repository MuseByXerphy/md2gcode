"""Motor de gráficas de funciones (eval seguro + segmentos). (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

import ast
import math
from typing import List, Optional

try:
    import numpy as np
except ImportError:
    # Una librería no debe terminar el proceso al importar (hallazgo
    # Claude §6, Bajo): quien importa decide qué hacer con el error.
    raise ImportError("ERROR: instala numpy →  pip install numpy")

from . import config
from .model import Point, Segment


_SAFE_MATH = {
    "sin": np.sin, "cos": np.cos, "tan": np.tan,
    "asin": np.arcsin, "acos": np.arccos, "atan": np.arctan,
    "sinh": np.sinh, "cosh": np.cosh, "tanh": np.tanh,
    "exp": np.exp, "log": np.log, "log10": np.log10, "log2": np.log2,
    "sqrt": np.sqrt, "abs": np.abs,
    "floor": np.floor, "ceil": np.ceil,
    "sign": np.sign,
    "pi": math.pi, "e": math.e,
    "inf": math.inf,
}

# Nodos AST permitidos en una expresión de gráfica. No se admite Attribute
# (nada de ().__class__...), ni Subscript, ni acceso a nada fuera de
# _SAFE_MATH y la variable x: el eval() anterior con {"__builtins__": {}}
# permitía llegar a __subclasses__() por atributos, así que se sustituyó
# por este evaluador de lista blanca (hallazgo P7 de la revisión).
_ALLOWED_BINOPS = (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Mod, ast.Pow, ast.FloorDiv)
_ALLOWED_UNARYOPS = (ast.UAdd, ast.USub)


def _eval_node(node: ast.AST, x: np.ndarray):
    """Evalúa un nodo AST con lista blanca; lanza ValueError si no está permitido."""
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, x)
    if isinstance(node, ast.BinOp):
        if not isinstance(node.op, _ALLOWED_BINOPS):
            raise ValueError(f"operador no permitido: {type(node.op).__name__}")
        left = _eval_node(node.left, x)
        right = _eval_node(node.right, x)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        if isinstance(node.op, ast.Mod):
            return left % right
        if isinstance(node.op, ast.Pow):
            return left ** right
        return left // right  # FloorDiv
    if isinstance(node, ast.UnaryOp):
        if not isinstance(node.op, _ALLOWED_UNARYOPS):
            raise ValueError(f"operador unario no permitido: {type(node.op).__name__}")
        val = _eval_node(node.operand, x)
        return val if isinstance(node.op, ast.UAdd) else -val
    if isinstance(node, ast.Call):
        if not isinstance(node.func, ast.Name):
            raise ValueError("solo se admiten llamadas a funciones por nombre (sin, cos, ...)")
        name = node.func.id
        fn = _SAFE_MATH.get(name)
        if fn is None or not callable(fn):
            raise ValueError(f"función no permitida: {name!r}")
        if node.keywords:
            raise ValueError("no se admiten argumentos por palabra clave")
        return fn(*[_eval_node(a, x) for a in node.args])
    if isinstance(node, ast.Name):
        if node.id == "x":
            return x
        val = _SAFE_MATH.get(node.id)
        if val is None or callable(val):
            raise ValueError(f"nombre no permitido: {node.id!r}")
        return val
    if isinstance(node, ast.Constant):
        if isinstance(node.value, bool) or not isinstance(node.value, (int, float)):
            raise ValueError(f"constante no permitida: {node.value!r}")
        return node.value
    raise ValueError(f"expresión no permitida: nodo {type(node).__name__}")


def _eval_expr(expr: str, x: np.ndarray) -> Optional[np.ndarray]:
    """Evalúa una expresión matemática sobre el array x de forma segura
    (parser AST con lista blanca; sin eval()). Una expresión constante
    (p. ej. y = 2) da un escalar 0-d con np.asarray, que no se puede
    iterar: se difunde a la forma de x (hallazgo Claude §6, Medio)."""
    try:
        tree = ast.parse(expr, mode="eval")
        result = _eval_node(tree, x)
        return np.broadcast_to(np.asarray(result, dtype=float), x.shape)
    except Exception as exc:
        print(f"[!] Error al evaluar expresión '{expr}': {exc}")
        return None


def plot_to_segments(cfg: dict) -> List["Segment"]:
    """
    Convierte una configuración de gráfica en segmentos dibujables.
    Devuelve segmentos con coordenadas absolutas en mm (ya posicionados
    en 0,0 — el Layout los desplazará).
    """
    x0, x1   = cfg["xrange"]
    if not (x0 < x1):
        # P8: to_mm dividiría por cero con x0 == x1 (o rango invertido).
        raise ValueError(f"xrange inválido en la gráfica: x0={x0} debe ser < x1={x1}")
    if cfg.get("yrange"):
        y_lo0, y_hi0 = cfg["yrange"]
        if not (y_lo0 < y_hi0):
            raise ValueError(f"yrange inválido en la gráfica: {y_lo0} debe ser < {y_hi0}")
    n         = min(max(10, int(cfg["samples"])), config.PLOT_MAX_SAMPLES)
    w_mm      = min(max(1.0, float(cfg["width"])),  config.CW)
    h_mm      = min(max(1.0, float(cfg["height"])), config.AREA_H)
    exprs     = cfg["exprs"]
    title_txt = cfg["title"]

    xs = np.linspace(x0, x1, n)

    # Evaluar todas las funciones y determinar rango Y
    ys_list: List[np.ndarray] = []
    for expr in exprs:
        ys = _eval_expr(expr, xs)
        if ys is not None:
            ys_list.append(ys)

    if not ys_list:
        return []

    if cfg["yrange"]:
        y_lo, y_hi = cfg["yrange"]
    else:
        all_y = np.concatenate([y[np.isfinite(y)] for y in ys_list])
        if len(all_y) == 0:
            return []
        y_lo, y_hi = float(all_y.min()), float(all_y.max())
        margin = (y_hi - y_lo) * 0.08 or 0.5
        y_lo -= margin
        y_hi += margin

    # Margen interno para ejes
    PAD_L = 6.0   # mm para etiqueta Y
    PAD_B = 5.0   # mm para etiqueta X
    PAD_T = 4.0 if title_txt else 1.0

    plot_x0 = PAD_L
    plot_y0 = PAD_B
    plot_x1 = w_mm
    plot_y1 = h_mm - PAD_T

    def to_mm(xv, yv):
        px = plot_x0 + (xv - x0) / (x1 - x0) * (plot_x1 - plot_x0)
        py = plot_y0 + (yv - y_lo) / (y_hi - y_lo) * (plot_y1 - plot_y0)
        return px, py

    segs: List[Segment] = []

    # ── Marco de la gráfica ──────────────────────────────────────────────────
    corners = [
        (plot_x0, plot_y0), (plot_x1, plot_y0),
        (plot_x1, plot_y1), (plot_x0, plot_y1),
        (plot_x0, plot_y0),
    ]
    segs.append(Segment(corners))

    # ── Ejes (si pasan por el rango) ─────────────────────────────────────────
    if y_lo <= 0 <= y_hi:
        ym = to_mm(x0, 0)[1]
        segs.append(Segment([(plot_x0, ym), (plot_x1, ym)]))   # eje X
    if x0 <= 0 <= x1:
        xm = to_mm(0, y_lo)[0]
        segs.append(Segment([(xm, plot_y0), (xm, plot_y1)]))   # eje Y

    # ── Marcas en ejes (ticks) ───────────────────────────────────────────────
    TICK = 1.5  # mm
    def nice_ticks(lo, hi, max_ticks=6):
        span = hi - lo
        raw  = span / max_ticks
        mag  = 10 ** math.floor(math.log10(raw)) if raw > 0 else 1
        for step in [mag, 2*mag, 5*mag, 10*mag]:
            start = math.ceil(lo / step) * step
            ticks = []
            v = start
            while v <= hi + 1e-9:
                ticks.append(round(v, 10))
                v += step
            if len(ticks) <= max_ticks:
                return ticks
        return []

    for tx in nice_ticks(x0, x1):
        px, _ = to_mm(tx, y_lo)
        segs.append(Segment([(px, plot_y0 - TICK), (px, plot_y0)]))

    for ty in nice_ticks(y_lo, y_hi):
        _, py = to_mm(x0, ty)
        segs.append(Segment([(plot_x0 - TICK, py), (plot_x0, py)]))

    # ── Curvas ───────────────────────────────────────────────────────────────
    for ys in ys_list:
        pts: List[Point] = []
        for xv, yv in zip(xs, ys):
            if not math.isfinite(yv) or yv < y_lo or yv > y_hi:
                if pts:
                    if len(pts) >= 2:
                        segs.append(Segment(pts))
                    pts = []
                continue
            pts.append(to_mm(xv, yv))
        if len(pts) >= 2:
            segs.append(Segment(pts))

    return segs
