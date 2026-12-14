"""Pruebas ejecutables: faltantes + plantilla + compositor con glifos.

Ejecutar:
    python -m md2gcode.pruebas_faltantes
o:
    python pruebas_faltantes.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from md2gcode import faltantes as fal
from md2gcode import ecuaciones as ec
from md2gcode import latex as lx
from md2gcode import api


# ── Fuente mínima de prueba (formato md2gcode-glyphs) ────────────────────────

def fuente_minima(con_estructurales: bool = False) -> dict:
    """Fuente con letras a-z, dígitos y operadores; SIN 'x', 'ñ', '∫',
    griegas. Si `con_estructurales`, añade '─' y '√'."""
    def g(w, pts=None):
        if pts is None:
            pts = [[(0.0, 0.0), (0.0, 700.0)]]
        return {"width": w, "variants": [pts]}
    glyphs = {}
    for ch in "abcdefghijklmnopqrstuvwyz":   # falta 'x' a propósito
        glyphs[ch] = g(560)
    for ch in "0123456789":
        glyphs[ch] = g(560)
    for ch in "+-=()[],./|<>":
        glyphs[ch] = g(380)
    if con_estructurales:
        glyphs["─"] = g(700, [[(0.0, 350.0), (700.0, 350.0)]])
        glyphs["√"] = g(620, [[(0.0, 100.0), (150.0, 0.0),
                               (620.0, 700.0)]])
    return {
        "units_per_em": 1000,
        "baseline": 250,
        "tracking": 140,
        "space_w": 420,
        "glyphs": glyphs,
    }


class _EngineFalso:
    def __init__(self, fuente: dict):
        self._custom = fuente
        self.jitter = type("J", (), {"enabled": False})()

    def space_w(self, cap_h: float) -> float:
        return self._custom["space_w"] * cap_h / self._custom["units_per_em"]

    def text_width(self, text: str, cap_h: float) -> float:
        k = cap_h / self._custom["units_per_em"]
        w = 0.0
        for ch in text:
            g = self._custom["glyphs"].get(ch)
            w += (g["width"] * k if g else 0.0) + self._custom["tracking"] * k
        return w

    def segments(self, text: str, cap_h: float, x: float, y_top: float,
                 align: str = "left", cell_w: float = 0.0,
                 alto_pagina_mm=None, min_y_mm=None):
        from md2gcode.model import Segment
        k = cap_h / self._custom["units_per_em"]
        x0 = x
        out = []
        for ch in text:
            g = self._custom["glyphs"].get(ch)
            if g is None:
                continue
            for st in g["variants"][0]:
                pts = [(x0 + px * k, y_top - cap_h + py * k) for px, py in st]
                out.append(Segment(pts))
            x0 += g["width"] * k + self._custom["tracking"] * k
        return out


# ── Pruebas ──────────────────────────────────────────────────────────────────

def prueba_has_mpl_exportado():
    # api.py importa _HAS_MPL desde latex.py.
    assert hasattr(lx, "_HAS_MPL"), "latex.py debe definir _HAS_MPL"
    assert isinstance(lx._HAS_MPL, bool)
    assert api._HAS_MPL is lx._HAS_MPL
    print("[OK] _HAS_MPL exportado y compatible con api.py")


def prueba_deteccion_texto():
    f = fuente_minima()
    assert fal.faltantes_en_texto("abc", f) == []
    assert fal.faltantes_en_texto("axc", f) == ["x"]
    assert fal.faltantes_en_texto("a ñ", f) == ["ñ"]
    print("[OK] detección en texto")


def prueba_deteccion_latex():
    f = fuente_minima()
    assert fal.faltantes_en_latex("a+b", f) == []
    assert fal.faltantes_en_latex("x+1", f) == ["x"]
    assert fal.faltantes_en_latex(r"\frac{a}{x}", f) == ["x", "─"] or \
        set(fal.faltantes_en_latex(r"\frac{a}{x}", f)) == {"x", "─"}
    assert fal.faltantes_en_latex(r"\sqrt{x}", f) == ["x", "√"] or \
        set(fal.faltantes_en_latex(r"\sqrt{x}", f)) == {"x", "√"}
    # Estructurales SIEMPRE se piden si no están en la fuente
    assert "─" in fal.faltantes_en_latex(r"\frac{a}{b}", f)
    assert "√" in fal.faltantes_en_latex(r"\sqrt{b}", f)
    assert "π" in fal.faltantes_en_latex(r"\pi", f)
    assert "∫" in fal.faltantes_en_latex(r"\int_0^1", f)
    print("[OK] detección en LaTeX (incluye estructurales)")


def prueba_plantilla_solo_faltantes():
    f = fuente_minima()
    falt = fal.faltantes_en_latex(r"x + \frac{a}{x} + \int_0^1", f)
    assert "x" in falt and "∫" in falt and "─" in falt, falt
    with tempfile.TemporaryDirectory() as td:
        ruta = os.path.join(td, "plantilla.json")
        fal.generar_plantilla(falt, ruta, fuente_ref=f)
        data = json.loads(Path(ruta).read_text(encoding="utf-8"))
        for key in ("units_per_em", "baseline", "tracking", "space_w", "glyphs"):
            assert key in data, key
        assert set(data["glyphs"].keys()) == set(falt), data["glyphs"].keys()
        for ch, g in data["glyphs"].items():
            assert "width" in g and "variants" in g
            assert g["variants"] == [[]], g
    print("[OK] plantilla solo con faltantes (incluye estructurales)")


def prueba_compositor_sin_estructurales_falla():
    """Sin '─' ni '√' en la fuente, fracción/raíz registran faltante y NO
    dibujan geometría sustituta."""
    f = fuente_minima(con_estructurales=False)
    eng = _EngineFalso(f)
    c = ec.componer(r"\frac{a}{b}", 5.0, eng)
    assert "─" in c.faltantes, c.faltantes
    # No debe haber segmento horizontal generado por geometría
    horizontales = [s for s in c.segmentos
                    if len(s.pts) == 2 and abs(s.pts[0][1] - s.pts[1][1]) < 1e-6
                    and abs(s.pts[0][0] - s.pts[1][0]) > 1e-6]
    assert not horizontales, "no debe dibujarse barra geométrica"
    c2 = ec.componer(r"\sqrt{b}", 5.0, eng)
    assert "√" in c2.faltantes, c2.faltantes
    print("[OK] estructurales sin glifo -> faltante, sin geometría")


def prueba_compositor_con_estructurales():
    f = fuente_minima(con_estructurales=True)
    eng = _EngineFalso(f)
    c = ec.componer(r"\frac{a}{b}", 5.0, eng)
    assert not c.faltantes, c.faltantes
    horizontales = [s for s in c.segmentos
                    if len(s.pts) == 2 and abs(s.pts[0][1] - s.pts[1][1]) < 1e-6
                    and abs(s.pts[0][0] - s.pts[1][0]) > 1e-6]
    assert horizontales, "debe dibujarse la barra desde el glifo '─'"
    c2 = ec.componer(r"\sqrt{b}", 5.0, eng)
    assert not c2.faltantes, c2.faltantes
    assert c2.segmentos
    # Superíndice
    c3 = ec.componer("a^b", 5.0, eng)
    assert not c3.faltantes
    assert c3.ascendentes > ec.componer("a", 5.0, eng).ascendentes
    print("[OK] compositor con estructurales en la fuente")


def prueba_latex_api_con_glifos():
    f = fuente_minima(con_estructurales=True)
    eng = _EngineFalso(f)
    segs = lx.latex_to_segments("$a+b$", 5.0, 10.0, 20.0, eng=eng)
    assert segs
    segs2 = lx.latex_to_segments("$x+1$", 5.0, 10.0, 20.0, eng=eng)
    assert segs2 == []
    w, asc, desc, esc = lx.latex_medidas_fit("$a+b$", 5.0, eng=eng,
                                             caja_w=50.0, caja_h=10.0)
    assert w > 0 and esc > 0
    print("[OK] API latex con glifos")


def prueba_preparar_documento_aborta():
    f = fuente_minima(con_estructurales=False)
    eng = _EngineFalso(f)
    textos = ["Hola ", "$a+b$", " y x"]
    with tempfile.TemporaryDirectory() as td:
        ruta = os.path.join(td, "plantilla.json")
        try:
            api.preparar_documento(textos, eng, ruta)
            raise AssertionError("debió lanzar FaltantesError")
        except api.FaltantesError as e:
            assert "H" in e.faltantes and "x" in e.faltantes, e.faltantes
            assert Path(ruta).is_file()
            data = json.loads(Path(ruta).read_text(encoding="utf-8"))
            assert set(data["glyphs"].keys()) == set(e.faltantes)
    print("[OK] preparar_documento aborta y genera plantilla")


def prueba_ejecutar_con_faltantes_no_llama():
    f = fuente_minima(con_estructurales=False)
    eng = _EngineFalso(f)
    llamado = {"n": 0}

    def _func():
        llamado["n"] += 1
        return 42

    with tempfile.TemporaryDirectory() as td:
        ruta = os.path.join(td, "plantilla.json")
        res = api.ejecutar_con_faltantes(
            _func, textos=["$x+1$"], eng=eng, ruta_plantilla=ruta)
        assert res is None, res
        assert llamado["n"] == 0, "no debe ejecutar func si hay faltantes"
        assert Path(ruta).is_file()
    print("[OK] ejecutar_con_faltantes aborta sin llamar a func")


def prueba_ejecutar_con_faltantes_llama():
    f = fuente_minima(con_estructurales=True)
    eng = _EngineFalso(f)

    def _func():
        return 7

    with tempfile.TemporaryDirectory() as td:
        ruta = os.path.join(td, "plantilla.json")
        res = api.ejecutar_con_faltantes(
            _func, textos=["$a+b$"], eng=eng, ruta_plantilla=ruta)
        assert res == 7, res
        assert not Path(ruta).exists()
    print("[OK] ejecutar_con_faltantes ejecuta func si no hay faltantes")


def main():
    prueba_has_mpl_exportado()
    prueba_deteccion_texto()
    prueba_deteccion_latex()
    prueba_plantilla_solo_faltantes()
    prueba_compositor_sin_estructurales_falla()
    prueba_compositor_con_estructurales()
    prueba_latex_api_con_glifos()
    prueba_preparar_documento_aborta()
    prueba_ejecutar_con_faltantes_no_llama()
    prueba_ejecutar_con_faltantes_llama()
    print("\nTodas las pruebas pasaron.")


if __name__ == "__main__":
    main()