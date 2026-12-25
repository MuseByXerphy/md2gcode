"""Pruebas sinteticas de md2gcode/humanizer/manuscrito.py (H1-H12).

Todo el material es sintetico: barras dibujadas por programa y bancos de
variantes inventados. Ninguna letra ni escaneo real.
"""

import argparse
import contextlib
import copy
import csv
import importlib.util
import io
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

try:
    import cv2
    import numpy as np
    import pymupdf
except ImportError as e:  # deps opcionales del humanizador, no van en requirements
    raise unittest.SkipTest(f"faltan deps del humanizador: {e}")

_RUTA = Path(__file__).resolve().parents[1] / "md2gcode" / "humanizer" / "manuscrito.py"
_spec = importlib.util.spec_from_file_location("manuscrito", _RUTA)
M = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(M)

NS = "{http://www.w3.org/2000/svg}"


def imagen_sintetica():
    """Hoja sintetica: 2 renglones de 2 palabras y 2 de una palabra (barras)."""
    img = np.full((700, 1200, 3), 255, np.uint8)

    def palabra(x, y, w, h=40):
        xx = x
        while xx + 6 <= x + w:
            img[y:y + h, xx:xx + 6] = 0
            xx += 14

    palabra(100, 80, 138); palabra(278, 80, 220)      # hola mundo
    palabra(100, 200, 160)                            # volumen (una palabra)
    palabra(100, 320, 140)                            # titulo (una palabra)
    palabra(100, 440, 140); palabra(280, 440, 200)    # casa grande
    return img


TRANS = {"1": ["hola mundo", "volumen", "titulo", "casa grande"]}


def crear_pdf(ruta, imagenes):
    doc = pymupdf.open()
    for img in imagenes:
        ok, png = cv2.imencode(".png", img)
        assert ok
        pagina = doc.new_page(width=img.shape[1] * 72 / 300, height=img.shape[0] * 72 / 300)
        pagina.insert_image(pagina.rect, stream=png.tobytes())
    doc.save(ruta)
    doc.close()


def hoja_barras(renglones, ancho=1500, alto=1000):
    """Hoja sintetica de barras: renglones = [(y, [(x, ancho_palabra, alto), ...]), ...]."""
    img = np.full((alto, ancho, 3), 255, np.uint8)
    for y, palabras in renglones:
        for x, w, h in palabras:
            xx = x
            while xx + 6 <= x + w:
                img[y:y + h, xx:xx + 6] = 0
                xx += 14
    return img


def args_construir(pdf, trans, out, **kw):
    base = dict(pdf=str(pdf), trans=str(trans), out=str(out), dpi=300, pag_rejilla=0,
                umbral=None, tinta="ambas", exigir_alineacion=False, debug=True,
                control=True, conf_min=M.CONF_MIN, max_rms=M.MAX_RMS,
                max_ancho=M.MAX_Z, max_escala=0.0, permitir_una_palabra=False,
                aprobados=None, aprobar=[], rescate_conf_min=M.RESCATE_CONF_MIN)
    base.update(kw)
    return argparse.Namespace(**base)


def variante(vid, w=100, h=50, baseline=40, x_height=40, color="#111111", tinta="negra", **extra):
    v = dict(id=vid, w=w, h=h, baseline=baseline, x_height=x_height, slant=0.0,
             tinta=tinta, color=color, aprobada=True, aprobacion="manual",
             contornos=[[[0, 0], [w, 0], [w, baseline], [0, baseline]]],
             bbox=[0, 0, w, h])
    v.update(extra)
    return v


def banco(palabras, dpi=300, stats=None):
    return dict(dpi=dpi, palabras=palabras,
                stats=stats or dict(gaps=[30], tilts=[0], resid=[0], pitches=[90]))


def args_componer(frase, banco_path, out, **kw):
    base = dict(frase=frase, banco=str(banco_path), out=str(out), ancho=2200, semilla=0,
                tinta="auto", fondo="#ffffff", parcial=False,
                dpi_salida=M.DPI_SALIDA, altura_x=None, aprobados=None, aprobar=[])
    base.update(kw)
    return argparse.Namespace(**base)


def componer_en(tmp, B, frase, **kw):
    bp = Path(tmp) / "banco.json"
    bp.write_text(json.dumps(B), encoding="utf-8")
    out = Path(tmp) / "frase.svg"
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        rc = M.componer(args_componer(frase, bp, out, **kw))
    return rc, out


def paths(svg_path):
    raiz = ET.parse(svg_path).getroot()
    return raiz.findall(f"{NS}path")


def translate(p):
    m = re.fullmatch(r"translate\(([-\d.]+) ([-\d.]+)\)", p.get("transform"))
    return float(m.group(1)), float(m.group(2))


class TestUnaPalabra(unittest.TestCase):
    """H1: una palabra no pasa sola con confianza 1; revision manual."""

    def _linea_unica(self):
        img = imagen_sintetica()
        m, gg, t = M.segmentar(img, False)
        lab, st, lins = M.renglones(m, 300)
        return lab, st, lins

    def test_correcta_y_falsa_quedan_fuera(self):
        lab, st, lins = self._linea_unica()
        ids = lins[1][2]                                    # renglon "volumen"
        for toks in (["volumen"], ["integral"], ["x"]):
            meta = M.palabras(ids, st, lab, toks)[2]
            self.assertEqual(meta["pasa"], 0, toks)
            self.assertEqual(meta["conf"], "", toks)         # nunca 1.0 inventado
            self.assertEqual(meta["revision_manual"], 1, toks)
            self.assertEqual(meta["motivo"], "una_palabra_revision_manual", toks)

    def test_permitir_tras_revision_manual(self):
        lab, st, lins = self._linea_unica()
        meta = M.palabras(lins[1][2], st, lab, ["volumen"], una_palabra_aprobada=True)[2]
        self.assertEqual(meta["pasa"], 1)
        self.assertEqual(meta["motivo"], "una_palabra_aprobada_manual")
        self.assertEqual(meta["conf"], "")
        self.assertEqual(meta["revision_manual"], 0)


class TestRescateMargen(unittest.TestCase):
    """H2: el rescate exige confianza minima (0.20, ajustable)."""

    def _meta(self, conf, hueco=0.8, z=(0.1, -0.1), ambiguo=0.0, **kw):
        margen = -math.log(1 - conf)
        r = dict(cortes=[dict(tipo="hueco", hueco=hueco, grosor=0.0, margen=margen, x=50)],
                 z=np.array(z, float), cand=[], L=np.array([4.0, 4.0]),
                 esc=30.0, fin=240, minw=5.0)
        with mock.patch.object(M, "analizar", return_value={"H": 40}), \
                mock.patch.object(M, "alinear", return_value=r), \
                mock.patch.object(M, "hueco_ambiguo", return_value=ambiguo):
            return M.palabras([], None, None, ["hola", "mundo"], **kw)[2]

    def test_conf_bajo_el_minimo_no_rescata(self):
        meta = self._meta(0.15)
        self.assertEqual((meta["pasa"], meta["motivo"]), (0, "margen"))
        meta = self._meta(0.05)
        self.assertEqual((meta["pasa"], meta["motivo"]), (0, "margen"))

    def test_conf_del_titulo_rescatado_sigue_pasando(self):
        meta = self._meta(0.28)                              # titulo hoja 6 medido
        self.assertEqual((meta["pasa"], meta["motivo"]), (1, "margen_rescatado"))

    def test_minimo_ajustable(self):
        self.assertEqual(self._meta(0.15, rescate_conf_min=0.10)["pasa"], 1)
        self.assertEqual(self._meta(0.28, rescate_conf_min=0.29)["pasa"], 0)
        with self.assertRaises(ValueError):
            self._meta(0.28, rescate_conf_min=1.5)

    def test_otras_condiciones_del_rescate_no_se_relajan(self):
        self.assertEqual(self._meta(0.28, hueco=0.60)["pasa"], 0)        # hueco < 0.65H
        self.assertEqual(self._meta(0.28, z=(1.0, 1.0))["pasa"], 0)      # rms > 0.95
        self.assertEqual(self._meta(0.28, ambiguo=0.5)["pasa"], 0)       # hueco ambiguo


class TestSinContornosYValidacion(unittest.TestCase):
    """H3: vectorizar sin contornos -> None; banco validado al cargar."""

    def test_pixel_suelto_no_vectoriza(self):
        rgb = np.full((50, 50, 3), 255, np.uint8)
        gg = np.full((50, 50), 255, np.uint8)
        lab = np.zeros((50, 50), np.int32)
        g = dict(ys=np.array([25]), xs=np.array([25]))
        self.assertIsNone(M.vectorizar(rgb, gg, lab, g, np.array([True]), 80))

    def test_palabra_sintetica_si_vectoriza(self):
        rgb = np.full((80, 120, 3), 255, np.uint8)
        rgb[20:60, 10:110] = 0
        gg = rgb[..., 1].copy()
        lab = np.zeros((80, 120), np.int32)
        lab[20:60, 10:110] = 1
        ys, xs = np.nonzero(lab)
        g = dict(ys=ys, xs=xs)
        v = M.vectorizar(rgb, gg, lab, g, np.ones(len(xs), bool), 80)
        self.assertIsNotNone(v)
        self.assertTrue(v["contornos"])
        self.assertGreater(v["x_height"], 0)

    def test_banco_invalido_rechazado(self):
        bueno = banco({"hola": [variante("a")], "mundo": [variante("b")]})
        M.validar_banco(copy.deepcopy(bueno))
        casos = []
        b = copy.deepcopy(bueno); b["palabras"]["hola"][0]["contornos"] = []; casos.append(b)
        b = copy.deepcopy(bueno); del b["palabras"]["hola"][0]["x_height"]; casos.append(b)
        b = copy.deepcopy(bueno); b["palabras"]["hola"][0]["color"] = 'red" onload="x'; casos.append(b)
        b = copy.deepcopy(bueno); b["palabras"]["hola"][0]["w"] = "100"; casos.append(b)
        b = copy.deepcopy(bueno); b["palabras"]["hola"][0]["w"] = float("nan"); casos.append(b)
        b = copy.deepcopy(bueno); b["palabras"]["hola"][0]["baseline"] = 999; casos.append(b)
        b = copy.deepcopy(bueno); del b["dpi"]; casos.append(b)
        b = copy.deepcopy(bueno); b["stats"]["gaps"] = ["30"]; casos.append(b)
        b = copy.deepcopy(bueno); b["palabras"]["mundo"][0]["id"] = "a"; casos.append(b)
        b = copy.deepcopy(bueno); b["palabras"]["hola"][0]["tinta"] = "roja"; casos.append(b)
        b = copy.deepcopy(bueno); b["palabras"]["hola"] = []; casos.append(b)
        for i, b in enumerate(casos):
            with self.subTest(caso=i), self.assertRaises(ValueError):
                M.validar_banco(b)

    def test_componer_banco_invalido_no_toca_la_salida(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "frase.svg"
            out.write_text("anterior", encoding="utf-8")
            malo = banco({"hola": [variante("a", color='red" onload="x')]})
            bp = Path(tmp) / "banco.json"
            bp.write_text(json.dumps(malo), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = M.componer(args_componer("hola", bp, out))
            self.assertEqual(rc, 2)
            self.assertEqual(out.read_text(encoding="utf-8"), "anterior")


class TestNormalizacionCompositor(unittest.TestCase):
    """H4: altura x y dpi normalizados, no pixeles crudos."""

    def _banco_mixto(self):
        # "grande" de titulo (xh 80) y "chica" de prosa (xh 40), banco a 600 dpi.
        return banco({"grande": [variante("g", w=200, h=100, baseline=80, x_height=80)],
                      "chica": [variante("c", w=100, h=50, baseline=40, x_height=40)]},
                     dpi=600, stats=dict(gaps=[60], tilts=[0], resid=[0], pitches=[120]))

    def test_titulo_y_prosa_quedan_al_mismo_tamano(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = componer_en(tmp, self._banco_mixto(), "grande chica grande chica")
            self.assertEqual(rc, 0)
            ps = paths(out)
            self.assertEqual(len(ps), 4)
            # objetivo = mediana xh 60 llevada de 600 a 300 dpi = 30; escalas .375 y .75
            self.assertEqual([p.get("data-escala") for p in ps], ["0.375", "0.75", "0.375", "0.75"])
            xs = [translate(p)[0] for p in ps]
            ys = [translate(p)[1] for p in ps]
            # ancho normalizado 75 en ambas, hueco 60@600dpi -> 30, margen 60
            self.assertEqual(xs, [60, 165, 270, 375])
            self.assertEqual(len(set(ys)), 1)                # misma linea base
            for p in ps:                                     # contorno escalado a 75 de ancho
                nums = [float(n) for n in re.findall(r"[-\d.]+", p.get("d"))]
                self.assertEqual(max(nums[::2]), 75)

    def test_mismo_banco_a_otro_dpi_da_la_misma_geometria(self):
        b600 = self._banco_mixto()
        b300 = banco({"grande": [variante("g", w=100, h=50, baseline=40, x_height=40)],
                      "chica": [variante("c", w=50, h=25, baseline=20, x_height=20)]},
                     dpi=300, stats=dict(gaps=[30], tilts=[0], resid=[0], pitches=[60]))
        geometrias = []
        for B in (b600, b300):
            with tempfile.TemporaryDirectory() as tmp:
                rc, out = componer_en(tmp, B, "grande chica grande")
                self.assertEqual(rc, 0)
                geometrias.append([(p.get("transform"), p.get("d"), p.get("fill"))
                                   for p in paths(out)])
        self.assertEqual(geometrias[0], geometrias[1])

    def test_altura_x_y_tope_de_escala(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = componer_en(tmp, self._banco_mixto(), "grande chica", altura_x=60)
            self.assertEqual(rc, 0)
            self.assertEqual([p.get("data-escala") for p in paths(out)], ["0.75", "1.5"])
        b = banco({"punto": [variante("p", w=10, h=10, baseline=5, x_height=5)],
                   "hola": [variante("h")], "mundo": [variante("m")]})
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = componer_en(tmp, b, "punto hola")
            self.assertEqual(rc, 0)
            self.assertEqual(paths(out)[0].get("data-escala"), "2")   # tope, no 8

    def test_salto_de_linea_con_ancho_normalizado(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = componer_en(tmp, self._banco_mixto(), "grande chica grande", ancho=200)
            self.assertEqual(rc, 0)
            ys = [translate(p)[1] for p in paths(out)]
            self.assertEqual(len(set(ys)), 2)                # 75+30+75 cabe, la 3a salta


class TestEscrituraAtomica(unittest.TestCase):
    """H5: temporal + os.replace, sin restos, destino intacto si falla."""

    def test_escribir_y_sobrescribir_sin_restos(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "sub" / "salida.txt"
            M.escribir_atomico(ruta, "uno")
            M.escribir_atomico(ruta, "dos")
            self.assertEqual(ruta.read_text(encoding="utf-8"), "dos")
            self.assertEqual(os.listdir(ruta.parent), ["salida.txt"])

    def test_fallo_al_reemplazar_deja_el_anterior(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "salida.txt"
            ruta.write_text("anterior", encoding="utf-8")
            with mock.patch.object(M.os, "replace", side_effect=OSError("boom")):
                with self.assertRaises(OSError):
                    M.escribir_atomico(ruta, "nuevo")
            self.assertEqual(ruta.read_text(encoding="utf-8"), "anterior")
            self.assertEqual(os.listdir(tmp), ["salida.txt"])          # sin .tmp-*.part

    def test_fallo_al_escribir_deja_el_anterior(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "salida.txt"
            ruta.write_text("anterior", encoding="utf-8")
            with self.assertRaises(RuntimeError):
                with M._temporal(ruta) as f:
                    f.write(b"parcial")
                    raise RuntimeError("boom")
            self.assertEqual(ruta.read_text(encoding="utf-8"), "anterior")
            self.assertEqual(os.listdir(tmp), ["salida.txt"])


class TestSvgSeguro(unittest.TestCase):
    """H7: colores/numeros validados y atributos escapados."""

    def test_svg_palabra_valido_e_invalido(self):
        ET.fromstring(M.svg_palabra(variante("a")))
        for cambios in (dict(color='red" onload="x'), dict(color="url(javascript:x)"),
                        dict(w="100"), dict(w=float("inf")), dict(baseline="40"),
                        dict(contornos=[]), dict(contornos=[[[0, 0], ["1", 2], [3, 4]]])):
            v = variante("a"); v.update(cambios)
            with self.subTest(cambios=cambios), self.assertRaises(ValueError):
                M.svg_palabra(v)

    def test_id_malicioso_queda_escapado(self):
        v = variante('x" onload="alert(1)')
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = componer_en(tmp, banco({"hola": [v]}), "hola")
            self.assertEqual(rc, 0)
            texto = out.read_text(encoding="utf-8")
            self.assertIn("&quot;", texto)
            p = paths(out)[0]                                # parsea como XML
            self.assertEqual(p.get("data-id"), 'x" onload="alert(1)')
            self.assertIsNone(p.get("onload"))

    def test_fondo_malicioso_rechazado(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "frase.svg"
            out.write_text("anterior", encoding="utf-8")
            bp = Path(tmp) / "banco.json"
            bp.write_text(json.dumps(banco({"hola": [variante("a")]})), encoding="utf-8")
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = M.componer(args_componer("hola", bp, out, fondo='red" onload="x'))
            self.assertEqual(rc, 2)
            self.assertEqual(out.read_text(encoding="utf-8"), "anterior")
            rc, out2 = componer_en(tmp, banco({"hola": [variante("a")]}), "hola", fondo="#abc")
            self.assertEqual(rc, 0)


class TestAprobacionManualIds(unittest.TestCase):
    """H8/H10: ids estables; solo ids aprobados entran/se usan."""

    def test_id_estable_y_sensible_a_palabra_y_caja(self):
        a = M.id_candidato(1, 2, 1, "Volumen", [100, 200, 260, 240], 300)
        self.assertEqual(a, M.id_candidato(1, 2, 1, "Volumen", [100, 200, 260, 240], 300))
        # La caja distingue (M5): "Volumen" y "volumen" no comparten id.
        self.assertNotEqual(a, M.id_candidato(1, 2, 1, "volumen", [100, 200, 260, 240], 300))
        self.assertRegex(a, r"^p1r2w1-[0-9a-f]{10}$")
        self.assertNotEqual(a, M.id_candidato(1, 2, 1, "titulo", [100, 200, 260, 240], 300))
        self.assertNotEqual(a, M.id_candidato(1, 2, 1, "Volumen", [130, 200, 290, 240], 300))
        # Misma caja fisica a otro dpi: mismo id.
        self.assertEqual(a, M.id_candidato(1, 2, 1, "Volumen", [200, 400, 520, 480], 600))

    def test_cargar_aprobados_texto_json_y_vacio(self):
        with tempfile.TemporaryDirectory() as tmp:
            txt = Path(tmp) / "aprobados.txt"
            txt.write_text("# revisados\np1r2w1-abc, p1r3w1-def\n\n", encoding="utf-8")
            self.assertEqual(M.cargar_aprobados(txt), {"p1r2w1-abc", "p1r3w1-def"})
            js = Path(tmp) / "aprobados.json"
            js.write_text(json.dumps({"aprobados": ["x1", "x2"]}), encoding="utf-8")
            self.assertEqual(M.cargar_aprobados(js, ["x3"]), {"x1", "x2", "x3"})
            vacio = Path(tmp) / "vacio.txt"
            vacio.write_text("# ninguno\n", encoding="utf-8")
            self.assertEqual(M.cargar_aprobados(vacio), set())   # lista vacia != sin lista
            self.assertIsNone(M.cargar_aprobados())
            with self.assertRaises(ValueError):
                M.cargar_aprobados(ids=["con espacio"])

    def test_componer_solo_usa_aprobadas(self):
        B = banco({"hola": [variante("no", aprobada=False, aprobacion="manual"),
                            variante("si", aprobada=True, aprobacion="manual")],
                   "mundo": [variante("legado")]})               # sin campo: banco viejo
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = componer_en(tmp, B, "hola mundo")
            self.assertEqual(rc, 0)
            self.assertEqual([p.get("data-id") for p in paths(out)], ["si", "legado"])
            # Con lista de ids, solo esos se usan aunque haya mas variantes.
            rc, out = componer_en(tmp, B, "hola mundo", aprobar=["legado"])
            self.assertEqual(rc, 2)                              # hola queda sin aprobar
            rc, out = componer_en(tmp, B, "hola mundo", aprobar=["si", "legado"])
            self.assertEqual(rc, 0)
            self.assertEqual([p.get("data-id") for p in paths(out)], ["si", "legado"])
            # Ni aprobando su id se usa una variante marcada aprobada=false.
            rc, out = componer_en(tmp, B, "hola", aprobar=["no"])
            self.assertEqual(rc, 2)

    def test_banco_con_aprobacion_o_escala_invalidas_rechazado(self):
        for extra in (dict(aprobada="si"), dict(aprobacion="a ojo"),
                      dict(xh_normalizada=0), dict(xh_renglon=-40), dict(escala_hoja="2")):
            B = banco({"hola": [variante("a", **extra)]})
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                M.validar_banco(B)


class TestEscalaRenglonHoja(unittest.TestCase):
    """H9: normalizar por renglon/hoja, no por la palabra suelta."""

    def test_xh_efectiva(self):
        self.assertEqual(M.xh_efectiva(variante("a", x_height=40)), 40)
        self.assertEqual(M.xh_efectiva(variante("a", xh_renglon=80)), 80)
        # Renglon de titulo (80) en hoja normal: queda 80, se normaliza al componer.
        self.assertEqual(M.xh_efectiva(variante("a", xh_renglon=80, xh_hoja=40, xh_documento=40)), 80)
        # Hoja con zoom 2x: renglon 80 en hoja de mediana 80, documento 40 -> 40.
        self.assertEqual(M.xh_efectiva(variante("a", xh_renglon=80, xh_hoja=80, xh_documento=40)), 40)
        self.assertEqual(M.xh_efectiva(variante("a", xh_normalizada=55, xh_renglon=80)), 55)

    def test_mediana_robusta_descarta_titulo_atipico(self):
        mediana, conservadas, descartados = M._mediana_robusta([40, 41, 39, 80])
        self.assertEqual((mediana, conservadas, descartados), (40.0, [39.0, 40.0, 41.0], 1))
        self.assertEqual(M._mediana_robusta([80]), (80.0, [80.0], 0))
        self.assertEqual(M._mediana_robusta([]), (None, [], 0))

    def test_compositor_usa_xh_normalizada_no_la_de_la_palabra(self):
        # Misma x_height de palabra, distinto renglon: titulo se encoge.
        B = banco({"titulo": [variante("t", w=200, h=100, baseline=80, x_height=40, xh_normalizada=80)],
                   "prosa": [variante("p", w=100, h=50, baseline=40, x_height=40, xh_normalizada=40)]})
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = componer_en(tmp, B, "titulo prosa")
            self.assertEqual(rc, 0)
            self.assertEqual([p.get("data-escala") for p in paths(out)], ["0.75", "1.5"])
        # Mismo renglon, distinta x_height de palabra: misma escala, se
        # conserva el tamano relativo dentro del renglon.
        B = banco({"alta": [variante("a", w=100, h=60, baseline=50, x_height=50, xh_normalizada=40)],
                   "baja": [variante("b", w=100, h=30, baseline=25, x_height=25, xh_normalizada=40)]})
        with tempfile.TemporaryDirectory() as tmp:
            rc, out = componer_en(tmp, B, "alta baja")
            self.assertEqual(rc, 0)
            self.assertEqual([p.get("data-escala") for p in paths(out)], ["1", "1"])


class TestExtremoAExtremo(unittest.TestCase):
    """Construir + componer con hoja sintetica; control de una palabra en 0."""

    def _tabla(self, out):
        with open(Path(out) / "tabla.csv", encoding="utf-8") as f:
            return list(csv.DictReader(f))

    def _foto(self, out):
        """Foto byte a byte de toda la salida (para probar rollback completo)."""
        out = Path(out)
        return {str(p.relative_to(out)): p.read_bytes()
                for p in sorted(out.rglob("*")) if p.is_file()}

    def _reconstruir(self, tmp, out, espera_rc=0, **kw):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = M.construir(args_construir(Path(tmp) / "hojas.pdf", Path(tmp) / "trans.json", out, **kw))
        self.assertEqual(rc, espera_rc)
        return rc

    def _construir(self, tmp, espera_rc=0, sembrar_restos=True, **kw):
        Path(tmp).mkdir(parents=True, exist_ok=True)
        img = imagen_sintetica()
        ok, png = cv2.imencode(".png", img)
        self.assertTrue(ok)
        pdf = Path(tmp) / "hojas.pdf"
        doc = pymupdf.open()
        pagina = doc.new_page(width=1200 * 72 / 300, height=700 * 72 / 300)
        pagina.insert_image(pagina.rect, stream=png.tobytes())
        doc.save(pdf)
        doc.close()
        trans = Path(tmp) / "trans.json"
        trans.write_text(json.dumps(TRANS), encoding="utf-8")
        out = Path(tmp) / "salida"
        if sembrar_restos:
            (out / "banco_svg").mkdir(parents=True)
            (out / "banco_svg" / "viejo_p9r9w9.svg").write_text("resto", encoding="utf-8")
            (out / "banco_svg" / "nota.txt").write_text("no tocar", encoding="utf-8")
            (out / ".tmp-abc.part").write_text("resto", encoding="utf-8")
            (out / "debug_p99.jpg").write_text("pagina vieja", encoding="utf-8")
            (out / "debug_p1.jpg").write_text("debug viejo", encoding="utf-8")
            (out / "control.csv").write_text("control viejo", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = M.construir(args_construir(pdf, trans, out, **kw))
        self.assertEqual(rc, espera_rc)
        return out

    def test_construir_control_y_componer(self):
        """H8/H11/H12: sin aprobados solo diagnostico+plantilla; con ids se publica."""
        with tempfile.TemporaryDirectory() as tmp:
            out = self._construir(tmp)                       # sin --aprobados/--aprobar
            tabla = self._tabla(out)
            self.assertEqual([r["pasa"] for r in tabla], ["0", "0", "0", "0"])
            self.assertEqual([r["en_banco"] for r in tabla], ["0", "0", "0", "0"])
            self.assertEqual([r["revision_manual"] for r in tabla], ["0", "1", "1", "0"])
            self.assertEqual(tabla[0]["motivo"], "sin_aprobados_no_publicado")
            self.assertEqual(tabla[3]["motivo"], "sin_aprobados_no_publicado")
            self.assertEqual(tabla[1]["confianza"], "")
            self.assertEqual(tabla[1]["motivo"], "una_palabra_revision_manual")
            # H10: la palabra suelta excluida trae su id estable para revisarla.
            self.assertRegex(tabla[1]["ids_candidatos"], r"^p1r2w1-[0-9a-f]{10}$")
            self.assertRegex(tabla[2]["ids_candidatos"], r"^p1r3w1-[0-9a-f]{10}$")
            # H8: no se publico banco; el banco_svg/ sembrado queda intacto.
            self.assertFalse((out / "banco.json").exists())
            self.assertEqual((out / "banco_svg" / "viejo_p9r9w9.svg").read_text(encoding="utf-8"), "resto")
            self.assertEqual((out / "banco_svg" / "nota.txt").read_text(encoding="utf-8"), "no tocar")
            self.assertTrue((out / ".tmp-abc.part").exists())
            # H11: debug de la corrida anterior borrado, debug/control nuevos.
            self.assertFalse((out / "debug_p99.jpg").exists())
            self.assertNotEqual((out / "debug_p1.jpg").read_bytes(), b"debug viejo")
            with open(out / "control.csv", encoding="utf-8") as f:
                control = list(csv.DictReader(f))
            de_una = [r for r in control if r["palabras"] == "1"]
            self.assertTrue(de_una)
            # H1: 0 falsos de una palabra (y el correcto tampoco pasa sin revision)
            self.assertTrue(all(r["pasa"] == "0" for r in de_una), de_una)
            falso = [r for r in control if r["tipo"] == "otro_renglon" and r["texto"] == "titulo"]
            self.assertTrue(falso and all(r["pasa"] == "0" for r in falso))
            # H12: plantilla con candidatos comentados por pagina/renglon/palabra.
            plantilla = (out / "plantilla_aprobados.txt").read_text(encoding="utf-8")
            self.assertIn("# p1 r1: \"hola mundo\" [pasa la puerta; candidato a aprobar]", plantilla)
            self.assertIn("# p1 r2: \"volumen\" [revision manual", plantilla)
            for fila in tabla:
                for cid in fila["ids_candidatos"].split(";"):
                    self.assertIn(f"# {cid}  #", plantilla)
            self.assertEqual(M.cargar_aprobados(out / "plantilla_aprobados.txt"), set())
            self.assertFalse([n for n in os.listdir(out) if n.startswith(".tmp-") and n.endswith(".part")
                              and n != ".tmp-abc.part"])
            # Publicar aprobando solo los ids que pasan la puerta (r1 y r4).
            ids_puerta = [cid for fila in (tabla[0], tabla[3])
                          for cid in fila["ids_candidatos"].split(";")]
            self._reconstruir(tmp, out, aprobar=ids_puerta)
            tabla = self._tabla(out)
            self.assertEqual([r["pasa"] for r in tabla], ["1", "0", "0", "1"])
            self.assertEqual([r["en_banco"] for r in tabla], ["2", "0", "0", "2"])
            B = M.cargar_banco(out / "banco.json")
            self.assertEqual(sorted(B["palabras"]), ["casa", "grande", "hola", "mundo"])
            for variantes in B["palabras"].values():
                for v in variantes:
                    self.assertTrue(v["aprobada"])
                    self.assertEqual(v["aprobacion"], "manual")   # solo ids aprobados (H8)
                    self.assertGreater(v["xh_renglon"], 0)          # H9
                    self.assertGreater(v["xh_normalizada"], 0)
                    self.assertIn(v["id"], ids_puerta)
            self.assertIn("avisos_escala", B["stats"])              # H9: aviso en stats
            self.assertFalse([n for n in os.listdir(out) if n.startswith(".tmp-banco")])
            svgs = sorted(p.name for p in (out / "banco_svg").glob("*.svg"))
            self.assertEqual(len(svgs), 4)
            self.assertNotIn("viejo_p9r9w9.svg", svgs)               # resto limpiado al publicar
            self.assertTrue((out / "banco_svg" / "nota.txt").exists())
            self.assertFalse((out / ".tmp-abc.part").exists())       # temporal limpiado al publicar
            # La plantilla regenerada deja descomentados los ids publicados.
            self.assertEqual(M.cargar_aprobados(out / "plantilla_aprobados.txt"), set(ids_puerta))
            frase = Path(tmp) / "frase.svg"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = M.componer(args_componer("hola mundo casa grande", out / "banco.json", frase))
            self.assertEqual(rc, 0)
            ps = paths(frase)
            self.assertEqual(len(ps), 4)
            self.assertTrue(all(p.get("data-escala") for p in ps))

    def test_cli_extremo_a_extremo(self):
        """CLI: diagnostico sin banco -> descomentar plantilla -> publicar -> componer."""
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "hojas.pdf"
            crear_pdf(pdf, [imagen_sintetica()])
            trans = Path(tmp) / "trans.json"
            trans.write_text(json.dumps(TRANS), encoding="utf-8")
            out = Path(tmp) / "salida"
            base = [sys.executable, str(_RUTA), "construir", str(pdf),
                    "--trans", str(trans), "--out", str(out), "--dpi", "300",
                    "--pag-rejilla", "0"]
            r = subprocess.run(base + ["--control", "--debug", "--rescate-conf-min", "0.20"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("Modo diagnostico (sin --aprobados/--aprobar): no se publico banco.json", r.stdout)
            self.assertIn("renglones que pasan la puerta=2/4", r.stdout)
            self.assertIn("otro_renglon", r.stdout)
            self.assertFalse((out / "banco.json").exists())          # H8: sin aprobados no publica
            self.assertFalse((out / "banco_svg").exists())
            self.assertTrue((out / "debug_p1.jpg").exists())
            # H12: descomentar todos los ids de la plantilla y pasarla a --aprobados.
            plantilla = out / "plantilla_aprobados.txt"
            lineas = [ln[2:] if re.match(r"# p\d+r\d+w\d+-", ln) else ln
                      for ln in plantilla.read_text(encoding="utf-8").splitlines()]
            plantilla.write_text("\n".join(lineas) + "\n", encoding="utf-8")
            self.assertEqual(len(M.cargar_aprobados(plantilla)), 6)
            r = subprocess.run(base + ["--aprobados", str(plantilla)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("palabras publicadas=6", r.stdout)
            self.assertEqual(sorted(M.cargar_banco(out / "banco.json")["palabras"]),
                             ["casa", "grande", "hola", "mundo", "titulo", "volumen"])
            frase = Path(tmp) / "frase.svg"
            r = subprocess.run([sys.executable, str(_RUTA), "componer", "hola mundo",
                                "--banco", str(out / "banco.json"), "--out", str(frase),
                                "--dpi-salida", "300"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(len(paths(frase)), 2)
            # H8 por CLI: aprobar solo el id de "volumen" deja solo esa palabra.
            tabla = self._tabla(out)
            id_volumen = tabla[1]["ids_candidatos"]
            aprobados = Path(tmp) / "aprobados.txt"
            aprobados.write_text(f"# revisado a ojo\n{id_volumen}\n", encoding="utf-8")
            r = subprocess.run(base + ["--aprobados", str(aprobados)],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(sorted(M.cargar_banco(out / "banco.json")["palabras"]), ["volumen"])
            r = subprocess.run([sys.executable, str(_RUTA), "componer", "volumen",
                                "--banco", str(out / "banco.json"), "--out", str(frase),
                                "--aprobar", id_volumen],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual([p.get("data-id") for p in paths(frase)], [id_volumen])

    def test_aprobar_ids_estables_una_palabra_y_lista_estricta(self):
        """H8/H10: sin aprobados no se publica nada; con lista solo esos ids."""
        with tempfile.TemporaryDirectory() as tmp:
            out_a = self._construir(Path(tmp) / "a")
            out_b = self._construir(Path(tmp) / "b")
            self.assertFalse((out_a / "banco.json").exists())   # diagnostico, no banco
            self.assertFalse((out_b / "banco.json").exists())
            tabla_a, tabla_b = self._tabla(out_a), self._tabla(out_b)
            ids_a = [r["ids_candidatos"] for r in tabla_a]
            self.assertEqual(ids_a, [r["ids_candidatos"] for r in tabla_b])   # estables
            id_volumen, id_titulo = tabla_a[1]["ids_candidatos"], tabla_a[2]["ids_candidatos"]
            # Aprobar solo "volumen": entra ella y nada mas (lista estricta).
            self._reconstruir(Path(tmp) / "a", out_a, aprobar=[id_volumen])
            tabla = self._tabla(out_a)
            self.assertEqual([r["pasa"] for r in tabla], ["0", "1", "0", "0"])
            self.assertEqual(tabla[0]["motivo"], "sin_ids_aprobados")
            self.assertEqual(tabla[1]["motivo"], "una_palabra_aprobada_manual")
            self.assertEqual(tabla[1]["revision_manual"], "0")
            self.assertEqual(tabla[1]["ids_aprobados"], id_volumen)
            self.assertEqual(tabla[2]["motivo"], "una_palabra_revision_manual")
            B = M.cargar_banco(out_a / "banco.json")
            self.assertEqual(sorted(B["palabras"]), ["volumen"])
            v = B["palabras"]["volumen"][0]
            self.assertEqual((v["id"], v["aprobada"], v["aprobacion"]), (id_volumen, True, "manual"))
            # Aprobar todos los candidatos: entra todo, todo manual.
            todos = [i for fila in ids_a for i in fila.split(";") if i]
            self._reconstruir(Path(tmp) / "a", out_a, aprobar=todos)
            tabla = self._tabla(out_a)
            self.assertEqual([r["pasa"] for r in tabla], ["1", "1", "1", "1"])
            B = M.cargar_banco(out_a / "banco.json")
            self.assertEqual(sorted(B["palabras"]),
                             ["casa", "grande", "hola", "mundo", "titulo", "volumen"])
            self.assertTrue(all(v["aprobacion"] == "manual"
                                for vs in B["palabras"].values() for v in vs))
            self.assertNotEqual(id_volumen, id_titulo)
            # La aprobacion en bloque ya no existe y no toca el banco.
            antes = (out_a / "banco.json").read_bytes()
            self._reconstruir(Path(tmp) / "a", out_a, espera_rc=2, permitir_una_palabra=True)
            self.assertEqual((out_a / "banco.json").read_bytes(), antes)

    def test_banco_vacio_no_reemplaza_el_bueno(self):
        """H8/H11: sin aprobados, lista vacia o sin coincidencias -> banco intacto."""
        with tempfile.TemporaryDirectory() as tmp:
            out = self._construir(tmp)                       # diagnostico
            ids = [cid for fila in self._tabla(out) for cid in fila["ids_candidatos"].split(";") if cid]
            self._reconstruir(tmp, out, aprobar=ids)         # banco bueno publicado
            banco_antes = (out / "banco.json").read_bytes()
            svg_antes = {p.name: p.read_bytes() for p in (out / "banco_svg").iterdir()}
            self.assertTrue(svg_antes)

            def intacto():
                self.assertEqual((out / "banco.json").read_bytes(), banco_antes)
                self.assertEqual({p.name: p.read_bytes() for p in (out / "banco_svg").iterdir()}, svg_antes)
                self.assertFalse([n for n in os.listdir(out) if n.startswith(".tmp-banco")])

            # Sin aprobados otra vez: diagnostico rc=0, banco byte a byte igual
            # y la plantilla conserva descomentados los ids ya marcados.
            self._reconstruir(tmp, out)
            intacto()
            tabla = self._tabla(out)
            self.assertEqual([r["en_banco"] for r in tabla], ["0", "0", "0", "0"])
            self.assertEqual(tabla[0]["motivo"], "sin_aprobados_no_publicado")
            self.assertEqual(M.cargar_aprobados(out / "plantilla_aprobados.txt"), set(ids))
            # Lista vacia (plantilla sin descomentar pasada a --aprobados): rc=2.
            vacio = Path(tmp) / "vacio.txt"
            vacio.write_text("# ninguno descomentado\n", encoding="utf-8")
            self._reconstruir(tmp, out, espera_rc=2, aprobados=str(vacio))
            intacto()
            # Ningun id aprobado coincide: banco nuevo vacio, rc=2.
            self._reconstruir(tmp, out, espera_rc=2, aprobar=["p9r9w9-0000000000"])
            intacto()
            tabla = self._tabla(out)                       # diagnostico actualizado
            self.assertEqual([r["en_banco"] for r in tabla], ["0", "0", "0", "0"])
            self.assertEqual(tabla[0]["motivo"], "sin_ids_aprobados")
            self.assertTrue(tabla[1]["ids_candidatos"])    # id para revisar sigue ahi
            self.assertTrue((out / "plantilla_aprobados.txt").exists())
            # Sin banco anterior tampoco se crea uno vacio ni en diagnostico.
            out2 = self._construir(Path(tmp) / "nuevo", sembrar_restos=False)
            self.assertFalse((out2 / "banco.json").exists())
            self.assertFalse((out2 / "banco_svg").exists())
            self.assertTrue((out2 / "tabla.csv").exists())
            self.assertTrue((out2 / "plantilla_aprobados.txt").exists())
            self._reconstruir(Path(tmp) / "nuevo", out2, espera_rc=2, aprobar=["p9r9w9-0000000000"])
            self.assertFalse((out2 / "banco.json").exists())
            self.assertFalse((out2 / "banco_svg").exists())

    def test_intercambio_fallido_restaura_el_banco_anterior(self):
        """H11: si el swap temporal falla, banco y banco_svg/ quedan como estaban."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "salida"
            (out / "banco_svg").mkdir(parents=True)
            (out / "banco.json").write_text('{"anterior": true}', encoding="utf-8")
            (out / "banco_svg" / "viejo.svg").write_text("viejo", encoding="utf-8")
            nuevo = banco({"hola": [variante("nuevo", aprobada=True, aprobacion="manual")]})
            real_replace = os.replace

            def falla_en_banco(src, dst):
                if str(dst).endswith("banco.json"):
                    raise OSError("boom")
                return real_replace(src, dst)

            with mock.patch.object(M.os, "replace", side_effect=falla_en_banco):
                with self.assertRaises(OSError):
                    M._intercambiar_banco(out, nuevo, [("hola_nuevo.svg", M.svg_palabra(nuevo["palabras"]["hola"][0]))])
            self.assertEqual((out / "banco.json").read_text(encoding="utf-8"), '{"anterior": true}')
            self.assertEqual([p.name for p in (out / "banco_svg").iterdir()], ["viejo.svg"])
            self.assertFalse([n for n in os.listdir(out) if n.startswith(".tmp-banco")])
            self.assertFalse([n for n in os.listdir(out) if n.startswith(".tmp-publicacion")])

    def test_intercambio_fallido_sin_banco_svg_anterior_no_deja_huerfano(self):
        """H11: sin banco_svg/ anterior, un fallo no deja el nuevo huerfano."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "salida"
            out.mkdir(parents=True)
            (out / "banco.json").write_text('{"anterior": true}', encoding="utf-8")
            nuevo = banco({"hola": [variante("nuevo", aprobada=True, aprobacion="manual")]})
            real_replace = os.replace

            def falla_en_banco(src, dst):
                if str(dst).endswith("banco.json"):
                    raise OSError("boom")
                return real_replace(src, dst)

            with mock.patch.object(M.os, "replace", side_effect=falla_en_banco):
                with self.assertRaises(OSError):
                    M._intercambiar_banco(out, nuevo, [("hola_nuevo.svg", M.svg_palabra(nuevo["palabras"]["hola"][0]))])
            self.assertEqual((out / "banco.json").read_text(encoding="utf-8"), '{"anterior": true}')
            self.assertFalse((out / "banco_svg").exists())
            self.assertEqual(os.listdir(out), ["banco.json"])

    def test_fallo_tras_intercambiar_restaura_desde_backup(self):
        """H11: fallar borrando un resto .tmp-*.part ya con el banco nuevo en
        su sitio restaura banco, banco_svg/ y el resto desde el backup."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "salida"
            (out / "banco_svg").mkdir(parents=True)
            (out / "banco.json").write_text('{"anterior": true}', encoding="utf-8")
            (out / "banco_svg" / "viejo.svg").write_text("viejo", encoding="utf-8")
            (out / "banco_svg" / "nota.txt").write_text("no tocar", encoding="utf-8")
            (out / "banco_svg" / "sub").mkdir()
            (out / "banco_svg" / "sub" / "keep.txt").write_text("quedate", encoding="utf-8")
            (out / ".tmp-resto.part").write_text("resto", encoding="utf-8")
            antes = self._foto(out)
            nuevo = banco({"hola": [variante("nuevo", aprobada=True, aprobacion="manual")]})
            real_unlink = os.unlink

            def falla_en_resto(ruta, *a, **kw):
                if Path(ruta).parent == out and str(ruta).endswith(".part"):
                    raise OSError("boom")
                return real_unlink(ruta, *a, **kw)

            with mock.patch.object(M.os, "unlink", side_effect=falla_en_resto):
                with self.assertRaises(OSError):
                    M._intercambiar_banco(out, nuevo, [("hola_nuevo.svg", M.svg_palabra(nuevo["palabras"]["hola"][0]))])
            self.assertEqual(self._foto(out), antes)
            # Y sin el fallo, el resto se borra y el banco nuevo entra.
            self.assertTrue(M._intercambiar_banco(
                out, nuevo, [("hola_nuevo.svg", M.svg_palabra(nuevo["palabras"]["hola"][0]))]))
            self.assertFalse((out / ".tmp-resto.part").exists())
            self.assertEqual(sorted(M.cargar_banco(out / "banco.json")["palabras"]), ["hola"])
            self.assertFalse((out / "banco_svg" / "viejo.svg").exists())
            self.assertEqual((out / "banco_svg" / "nota.txt").read_text(encoding="utf-8"), "no tocar")
            self.assertEqual((out / "banco_svg" / "sub" / "keep.txt").read_text(encoding="utf-8"),
                             "quedate")

    def test_rollback_fallido_conserva_el_backup(self):
        """H11: si ni el rollback puede restaurar, el backup no se destruye."""
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "salida"
            (out / "banco_svg").mkdir(parents=True)
            (out / "banco.json").write_text('{"anterior": true}', encoding="utf-8")
            (out / "banco_svg" / "viejo.svg").write_text("viejo", encoding="utf-8")
            nuevo = banco({"hola": [variante("nuevo", aprobada=True, aprobacion="manual")]})
            real_replace, real_copy2 = os.replace, shutil.copy2

            def falla_replace(src, dst):
                if str(dst).endswith("banco.json"):
                    raise OSError("boom replace")
                return real_replace(src, dst)

            def falla_copy2(src, dst, *a, **kw):
                if str(dst).endswith("banco.json"):
                    raise OSError("boom copy")
                return real_copy2(src, dst, *a, **kw)

            with mock.patch.object(M.os, "replace", side_effect=falla_replace), \
                    mock.patch.object(M.shutil, "copy2", side_effect=falla_copy2):
                with self.assertRaises(RuntimeError) as cm:
                    M._intercambiar_banco(out, nuevo, [("hola_nuevo.svg", M.svg_palabra(nuevo["palabras"]["hola"][0]))])
            m = re.search(r"backup conservado en (\S+)", str(cm.exception))
            self.assertIsNotNone(m, str(cm.exception))
            staging = Path(m.group(1))
            try:
                respaldos = [p.read_bytes() for p in staging.rglob("*") if p.is_file()]
                self.assertIn(b'{"anterior": true}', respaldos)
            finally:
                shutil.rmtree(staging, ignore_errors=True)

    def _publicado(self, tmp):
        """Salida sintetica ya publicada (banco+diagnosticos+plantilla)."""
        out = self._construir(tmp)                           # diagnostico
        ids = [cid for fila in self._tabla(out)
               for cid in fila["ids_candidatos"].split(";") if cid]
        self._reconstruir(tmp, out, aprobar=ids)             # publica todo
        return out, ids

    def test_fallo_a_mitad_no_mezcla_corridas(self):
        """H11: fallar instalando banco/tabla/debug/plantilla restaura todo el
        conjunto anterior (banco, diagnosticos viejos y plantilla), sin borrar
        debug/control viejos antes del exito."""
        with tempfile.TemporaryDirectory() as tmp:
            out, ids = self._publicado(tmp)
            (out / "debug_p99.jpg").write_text("pagina vieja", encoding="utf-8")
            antes = self._foto(out)
            real_replace = os.replace
            for destino in ("banco_svg", "banco.json", "tabla.csv", "debug_p1.jpg",
                            "plantilla_aprobados.txt"):
                with self.subTest(destino=destino):
                    def falla(src, dst, destino=destino):
                        if str(dst).endswith(destino):
                            raise OSError("boom")
                        return real_replace(src, dst)
                    # Sin --control: el exito borraria control.csv y debug_p99;
                    # el fallo debe conservarlos byte a byte.
                    with mock.patch.object(M.os, "replace", side_effect=falla):
                        self._reconstruir(tmp, out, espera_rc=2, aprobar=ids[:2],
                                          debug=True, control=False)
                    self.assertEqual(self._foto(out), antes)
                    self.assertFalse([n for n in os.listdir(out)
                                      if n.startswith(".tmp-publicacion")])
            # Fallar instalando control.csv o borrando un diagnostico viejo
            # tambien restaura el conjunto entero.
            def falla_control(src, dst):
                if str(dst).endswith("control.csv"):
                    raise OSError("boom")
                return real_replace(src, dst)
            with mock.patch.object(M.os, "replace", side_effect=falla_control):
                self._reconstruir(tmp, out, espera_rc=2, aprobar=ids[:2],
                                  debug=True, control=True)
            self.assertEqual(self._foto(out), antes)
            real_unlink = os.unlink

            def falla_borrado(ruta, *a, **kw):
                if Path(ruta).parent == out and Path(ruta).name == "debug_p99.jpg":
                    raise OSError("boom")
                return real_unlink(ruta, *a, **kw)
            with mock.patch.object(M.os, "unlink", side_effect=falla_borrado):
                self._reconstruir(tmp, out, espera_rc=2, aprobar=ids[:2],
                                  debug=True, control=False)
            self.assertEqual(self._foto(out), antes)
            # Sin fallo: entra el subconjunto, y solo entonces se borran los
            # diagnosticos viejos (control.csv y debug_p99.jpg).
            self._reconstruir(tmp, out, aprobar=ids[:2], debug=True, control=False)
            self.assertEqual(sorted(M.cargar_banco(out / "banco.json")["palabras"]),
                             ["hola", "mundo"])
            self.assertFalse((out / "control.csv").exists())
            self.assertFalse((out / "debug_p99.jpg").exists())
            self.assertTrue((out / "debug_p1.jpg").exists())

    def test_plantilla_se_genera_tras_el_intercambio(self):
        """H11/H12: al generar la plantilla el banco nuevo ya esta instalado y
        la plantilla anterior sigue en su sitio; si el intercambio falla, la
        plantilla no anuncia publicados que no entraron."""
        with tempfile.TemporaryDirectory() as tmp:
            out, ids = self._publicado(tmp)
            plantilla_antes = (out / "plantilla_aprobados.txt").read_text(encoding="utf-8")
            visto = {}
            real_texto = M._texto_plantilla

            def espia(filas, marcados, publicados, avisos):
                visto["palabras"] = sorted(M.cargar_banco(out / "banco.json")["palabras"])
                visto["plantilla"] = (out / "plantilla_aprobados.txt").read_text(encoding="utf-8")
                visto["publicados"] = set(publicados)
                return real_texto(filas, marcados, publicados, avisos)

            with mock.patch.object(M, "_texto_plantilla", side_effect=espia):
                self._reconstruir(tmp, out, aprobar=ids[:2])
            self.assertEqual(visto["palabras"], ["hola", "mundo"])   # banco ya intercambiado
            self.assertEqual(visto["plantilla"], plantilla_antes)   # plantilla aun la anterior
            self.assertEqual(visto["publicados"], set(ids[:2]))
            self.assertIn("publicado en esta corrida",
                          (out / "plantilla_aprobados.txt").read_text(encoding="utf-8"))
            # Si generar la plantilla falla ya intercambiado el banco, el
            # rollback restaura banco, diagnosticos y plantilla anteriores.
            antes = self._foto(out)
            with mock.patch.object(M, "_texto_plantilla", side_effect=RuntimeError("boom")):
                self._reconstruir(tmp, out, espera_rc=2, aprobar=ids)
            self.assertEqual(self._foto(out), antes)

    def test_debug_parcial_no_publica_nada(self):
        """H11: si una pagina de debug no se codifica, no hay debug parcial ni
        se toca banco/diagnosticos/plantilla anteriores."""
        with tempfile.TemporaryDirectory() as tmp:
            out, ids = self._publicado(tmp)
            antes = self._foto(out)
            with mock.patch.object(M.cv2, "imencode", return_value=(False, None)):
                self._reconstruir(tmp, out, espera_rc=2, aprobar=ids[:2], debug=True)
            self.assertEqual(self._foto(out), antes)
            with mock.patch.object(M.cv2, "imencode", side_effect=cv2.error("boom")):
                self._reconstruir(tmp, out, espera_rc=2, aprobar=ids[:2], debug=True)
            self.assertEqual(self._foto(out), antes)
            # Dos paginas y la segunda no codifica: tampoco queda la primera.
            pdf2 = Path(tmp) / "dos.pdf"
            crear_pdf(pdf2, [imagen_sintetica(), imagen_sintetica()])
            trans2 = Path(tmp) / "trans2.json"
            trans2.write_text(json.dumps({"1": TRANS["1"], "2": TRANS["1"]}), encoding="utf-8")
            out2 = Path(tmp) / "salida2"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(M.construir(args_construir(pdf2, trans2, out2)), 0)
            self.assertTrue((out2 / "debug_p1.jpg").exists())
            self.assertTrue((out2 / "debug_p2.jpg").exists())
            antes2 = self._foto(out2)
            real_imencode = cv2.imencode
            llamadas = []

            def segunda_falla(*a, **kw):
                llamadas.append(1)
                return real_imencode(*a, **kw) if len(llamadas) == 1 else (False, None)
            with mock.patch.object(M.cv2, "imencode", side_effect=segunda_falla), \
                    contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(M.construir(args_construir(pdf2, trans2, out2)), 2)
            self.assertEqual(self._foto(out2), antes2)

    def test_hoja_con_zoom_se_normaliza_por_hoja(self):
        """H9 extremo a extremo: hoja 2 al doble, misma escala normalizada."""
        def hoja(escala):
            img = np.full((900, 1500, 3), 255, np.uint8)

            def palabra(x, y, w, h):
                xx = x
                while xx + 6 * escala <= x + w:
                    img[y:y + h, xx:xx + 6 * escala] = 0
                    xx += 14 * escala

            palabra(100, 80, 138 * escala, 40 * escala)
            palabra(100 + 178 * escala, 80, 220 * escala, 40 * escala)       # hola mundo
            palabra(100, 80 + 160 * escala, 140 * escala, 40 * escala)
            palabra(100 + 180 * escala, 80 + 160 * escala, 200 * escala, 40 * escala)  # casa grande
            return img

        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "hojas.pdf"
            doc = pymupdf.open()
            for escala in (1, 2):
                ok, png = cv2.imencode(".png", hoja(escala))
                self.assertTrue(ok)
                pagina = doc.new_page(width=1500 * 72 / 300, height=900 * 72 / 300)
                pagina.insert_image(pagina.rect, stream=png.tobytes())
            doc.save(pdf)
            doc.close()
            trans = Path(tmp) / "trans.json"
            trans.write_text(json.dumps({"1": ["hola mundo", "casa grande"],
                                         "2": ["hola mundo", "casa grande"]}), encoding="utf-8")
            out = Path(tmp) / "salida"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = M.construir(args_construir(pdf, trans, out, debug=False, control=False))
            self.assertEqual(rc, 0)
            self.assertFalse((out / "banco.json").exists())   # diagnostico sin aprobados
            ids = [cid for fila in self._tabla(out) for cid in fila["ids_candidatos"].split(";") if cid]
            self._reconstruir(tmp, out, aprobar=ids, debug=False, control=False)
            B = M.cargar_banco(out / "banco.json")
            self.assertAlmostEqual(B["escala"]["xh_hoja"]["2"] / B["escala"]["xh_hoja"]["1"], 2.0, delta=0.15)
            for tok in ("hola", "mundo", "casa", "grande"):
                vs = sorted(B["palabras"][tok], key=lambda v: v["pagina"])
                self.assertEqual(len(vs), 2, tok)
                self.assertAlmostEqual(vs[1]["escala_hoja"] / vs[0]["escala_hoja"], 2.0, delta=0.15)
                # La altura x normalizada coincide pese al zoom de la hoja 2.
                self.assertAlmostEqual(vs[0]["xh_normalizada"], vs[1]["xh_normalizada"], delta=3.0)
            # Gaps y pitches tambien en escala de documento, no duplicados.
            self.assertTrue(B["stats"]["gaps"])
            self.assertLess(max(B["stats"]["gaps"]), 90)
            self.assertTrue(B["stats"]["pitches"])
            self.assertLess(max(B["stats"]["pitches"]), 300)

    def test_mediana_hoja_solo_renglones_utilizables(self):
        """H9: titulo/suelto/desalineada/sin utilizables no contaminan xh_hoja."""
        prosa = [(240, [(100, 138, 40), (278, 220, 40)]),          # hola mundo
                 (360, [(100, 140, 40), (280, 200, 40)]),          # casa grande
                 (480, [(100, 138, 40), (278, 140, 40)])]          # hola casa
        p1 = hoja_barras([(60, [(100, 344, 80), (514, 456, 80)])]  # titulo grande (h=80)
                         + prosa + [(600, [(100, 160, 40)])], alto=760)   # volumen suelto
        p2 = hoja_barras([(80, [(100, 276, 80), (456, 440, 80)]),
                          (320, [(100, 280, 80), (460, 400, 80)])], alto=560)  # desalineada
        p3 = hoja_barras([(100, [(100, 240, 60)])], alto=320)      # solo una suelta
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "hojas.pdf"
            crear_pdf(pdf, [p1, p2, p3])
            trans = Path(tmp) / "trans.json"
            trans.write_text(json.dumps(
                {"1": ["titulo grande", "hola mundo", "casa grande", "hola casa", "volumen"],
                 "2": ["hola mundo"], "3": ["volumen"]}), encoding="utf-8")
            args = args_construir(pdf, trans, Path(tmp) / "salida")
            ref, xh_hoja, xh_documento, info = M.escalas_documento(args, M.cargar_trans(trans))
            self.assertEqual(set(xh_hoja), {1})                    # p2/p3 sin escala inventada
            self.assertAlmostEqual(xh_hoja[1], 40, delta=3)        # prosa, no el titulo de 80
            self.assertAlmostEqual(xh_documento, 40, delta=3)
            self.assertEqual(info["hojas_sin_renglones_utilizables"], [2, 3])
            self.assertEqual(info["renglones_utilizables"][1], 3)
            self.assertEqual(info["renglones_descartados_altura"], {1: 1})
            self.assertTrue(any(a.startswith("p2: sin renglones") for a in info["avisos"]))
            self.assertTrue(any(a.startswith("p3: sin renglones") for a in info["avisos"]))
            self.assertTrue(any("atipica" in a for a in info["avisos"]))
            self.assertIsNotNone(ref)

    def test_hoja_sin_utilizables_publica_con_escala_1_y_aviso(self):
        """H9: suelta aprobada en hoja sin utilizables -> escala_hoja=1 + aviso en stats."""
        p1 = hoja_barras([(80, [(100, 138, 40), (278, 220, 40)]),
                          (220, [(100, 140, 40), (280, 200, 40)]),
                          (360, [(100, 138, 40), (278, 140, 40)])], alto=520)
        p2 = hoja_barras([(100, [(100, 240, 60)])], alto=320)      # volumen suelto, h=60
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "hojas.pdf"
            crear_pdf(pdf, [p1, p2])
            trans = Path(tmp) / "trans.json"
            trans.write_text(json.dumps({"1": ["hola mundo", "casa grande", "hola casa"],
                                         "2": ["volumen"]}), encoding="utf-8")
            out = Path(tmp) / "salida"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = M.construir(args_construir(pdf, trans, out))
            self.assertEqual(rc, 0)
            self.assertIn("# Aviso de escala: p2:", (out / "plantilla_aprobados.txt").read_text(encoding="utf-8"))
            ids = [cid for fila in self._tabla(out) for cid in fila["ids_candidatos"].split(";") if cid]
            self._reconstruir(tmp, out, aprobar=ids)
            B = M.cargar_banco(out / "banco.json")
            self.assertEqual(B["escala"]["hojas_sin_renglones_utilizables"], [2])
            self.assertNotIn("2", B["escala"]["xh_hoja"])
            self.assertTrue(any(a.startswith("p2: sin renglones") for a in B["stats"]["avisos_escala"]))
            v = B["palabras"]["volumen"][0]
            self.assertEqual(v["escala_hoja"], 1.0)
            self.assertEqual(v["xh_hoja"], v["xh_documento"])
            self.assertEqual(v["xh_hoja_origen"], "documento_sin_renglones_utilizables")
            self.assertAlmostEqual(v["xh_normalizada"], v["xh_renglon"], delta=0.01)

    def test_limpieza_debug_y_control_viejos(self):
        """H11: debug_p*.jpg/control viejos se borran solo al publicar con exito."""
        with tempfile.TemporaryDirectory() as tmp:
            out = self._construir(tmp)                       # debug+control: p99 fuera, p1 nuevo
            self.assertFalse((out / "debug_p99.jpg").exists())
            self.assertTrue((out / "debug_p1.jpg").exists())
            self.assertTrue((out / "control.csv").exists())
            # Sin --debug ni --control no queda ninguna pagina ni control viejo.
            (out / "debug_p99.jpg").write_text("vieja", encoding="utf-8")
            (out / "debug_p2.jpg").write_text("vieja", encoding="utf-8")
            (out / "control.csv").write_text("viejo", encoding="utf-8")
            self._reconstruir(tmp, out, debug=False, control=False)
            self.assertEqual(list(out.glob("debug_p*.jpg")), [])
            self.assertFalse((out / "control.csv").exists())
            self.assertTrue((out / "tabla.csv").exists())
            self.assertTrue((out / "plantilla_aprobados.txt").exists())
            self.assertFalse((out / "banco.json").exists())  # sigue sin publicar
            # Con --debug y sin --control: solo la pagina actual, sin control.
            (out / "debug_p99.jpg").write_text("vieja", encoding="utf-8")
            (out / "control.csv").write_text("viejo", encoding="utf-8")
            self._reconstruir(tmp, out, debug=True, control=False)
            self.assertEqual([p.name for p in out.glob("debug_p*.jpg")], ["debug_p1.jpg"])
            self.assertFalse((out / "control.csv").exists())
            # Listar los viejos no borra nada: el borrado va dentro de la
            # transaccion, con backup, y solo se consuma si publica bien.
            (out / "nota.txt").write_text("quedate", encoding="utf-8")
            viejos = M._diagnosticos_viejos(out, control=False)
            self.assertEqual(viejos, ["debug_p1.jpg"])
            self.assertTrue((out / "debug_p1.jpg").exists())
            self.assertEqual(M._diagnosticos_viejos(out, control=True,
                                                    debug_nuevos={"debug_p1.jpg"}), [])
            self.assertTrue((out / "nota.txt").exists())
            self.assertTrue((out / "plantilla_aprobados.txt").exists())

    def test_plantilla_roundtrip_y_marcados_se_conservan(self):
        """H12: descomentar en la plantilla aprueba; regenerarla conserva lo marcado."""
        with tempfile.TemporaryDirectory() as tmp:
            out = self._construir(tmp)                       # diagnostico
            plantilla = out / "plantilla_aprobados.txt"
            id_volumen = self._tabla(out)[1]["ids_candidatos"]
            self.assertEqual(M.cargar_aprobados(plantilla), set())
            lineas = [ln[2:] if ln.startswith(f"# {id_volumen}") else ln
                      for ln in plantilla.read_text(encoding="utf-8").splitlines()]
            plantilla.write_text("\n".join(lineas) + "\n", encoding="utf-8")
            self.assertEqual(M.cargar_aprobados(plantilla), {id_volumen})
            self._reconstruir(tmp, out, aprobados=str(plantilla))
            self.assertEqual(sorted(M.cargar_banco(out / "banco.json")["palabras"]), ["volumen"])
            # Regenerada: el publicado sigue descomentado, el resto comentado.
            texto = plantilla.read_text(encoding="utf-8")
            self.assertEqual(M.cargar_aprobados(plantilla), {id_volumen})
            self.assertIn(f"{id_volumen}  # volumen - publicado en esta corrida", texto)
            self.assertFalse([n for n in os.listdir(out) if n.startswith(".tmp-") and n.endswith(".part")])
            # Diagnostico posterior: banco intacto y lo marcado se conserva.
            banco_antes = (out / "banco.json").read_bytes()
            self._reconstruir(tmp, out)
            self.assertEqual((out / "banco.json").read_bytes(), banco_antes)
            texto = plantilla.read_text(encoding="utf-8")
            self.assertEqual(M.cargar_aprobados(plantilla), {id_volumen})
            self.assertIn("marcado, no publicado en esta corrida", texto)


if __name__ == "__main__":
    unittest.main()
