"""Pruebas sinteticas de md2gcode/humanizer/manuscrito.py (H1-H5, H7).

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


def args_construir(pdf, trans, out, **kw):
    base = dict(pdf=str(pdf), trans=str(trans), out=str(out), dpi=300, pag_rejilla=0,
                umbral=None, tinta="ambas", exigir_alineacion=False, debug=True,
                control=True, conf_min=M.CONF_MIN, max_rms=M.MAX_RMS,
                max_ancho=M.MAX_Z, max_escala=0.0, permitir_una_palabra=False,
                rescate_conf_min=M.RESCATE_CONF_MIN)
    base.update(kw)
    return argparse.Namespace(**base)


def variante(vid, w=100, h=50, baseline=40, x_height=40, color="#111111", tinta="negra"):
    return dict(id=vid, w=w, h=h, baseline=baseline, x_height=x_height, slant=0.0,
                tinta=tinta, color=color,
                contornos=[[[0, 0], [w, 0], [w, baseline], [0, baseline]]],
                bbox=[0, 0, w, h])


def banco(palabras, dpi=300, stats=None):
    return dict(dpi=dpi, palabras=palabras,
                stats=stats or dict(gaps=[30], tilts=[0], resid=[0], pitches=[90]))


def args_componer(frase, banco_path, out, **kw):
    base = dict(frase=frase, banco=str(banco_path), out=str(out), ancho=2200, semilla=0,
                tinta="auto", fondo="#ffffff", parcial=False,
                dpi_salida=M.DPI_SALIDA, altura_x=None)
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
        meta = M.palabras(lins[1][2], st, lab, ["volumen"], permitir_una_palabra=True)[2]
        self.assertEqual(meta["pasa"], 1)
        self.assertEqual(meta["motivo"], "una_palabra_manual")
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


class TestExtremoAExtremo(unittest.TestCase):
    """Construir + componer con hoja sintetica; control de una palabra en 0."""

    def _construir(self, tmp, **kw):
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
        (out / "banco_svg").mkdir(parents=True)
        (out / "banco_svg" / "viejo_p9r9w9.svg").write_text("resto", encoding="utf-8")
        (out / "banco_svg" / "nota.txt").write_text("no tocar", encoding="utf-8")
        (out / ".tmp-abc.part").write_text("resto", encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc = M.construir(args_construir(pdf, trans, out, **kw))
        self.assertEqual(rc, 0)
        return out

    def test_construir_control_y_componer(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self._construir(tmp)
            with open(out / "tabla.csv", encoding="utf-8") as f:
                tabla = list(csv.DictReader(f))
            self.assertEqual([r["pasa"] for r in tabla], ["1", "0", "0", "1"])
            self.assertEqual([r["revision_manual"] for r in tabla], ["0", "1", "1", "0"])
            self.assertEqual(tabla[1]["confianza"], "")
            self.assertEqual(tabla[1]["motivo"], "una_palabra_revision_manual")
            B = M.cargar_banco(out / "banco.json")
            self.assertEqual(sorted(B["palabras"]), ["casa", "grande", "hola", "mundo"])
            svgs = sorted(p.name for p in (out / "banco_svg").glob("*.svg"))
            self.assertEqual(len(svgs), 4)
            self.assertNotIn("viejo_p9r9w9.svg", svgs)               # resto limpiado
            self.assertTrue((out / "banco_svg" / "nota.txt").exists())
            self.assertFalse((out / ".tmp-abc.part").exists())       # temporal limpiado
            self.assertTrue((out / "debug_p1.jpg").exists())
            with open(out / "control.csv", encoding="utf-8") as f:
                control = list(csv.DictReader(f))
            de_una = [r for r in control if r["palabras"] == "1"]
            self.assertTrue(de_una)
            # H1: 0 falsos de una palabra (y el correcto tampoco pasa sin revision)
            self.assertTrue(all(r["pasa"] == "0" for r in de_una), de_una)
            falso = [r for r in control if r["tipo"] == "otro_renglon" and r["texto"] == "titulo"]
            self.assertTrue(falso and all(r["pasa"] == "0" for r in falso))
            frase = Path(tmp) / "frase.svg"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = M.componer(args_componer("hola mundo casa grande", out / "banco.json", frase))
            self.assertEqual(rc, 0)
            ps = paths(frase)
            self.assertEqual(len(ps), 4)
            self.assertTrue(all(p.get("data-escala") for p in ps))

    def test_cli_extremo_a_extremo(self):
        with tempfile.TemporaryDirectory() as tmp:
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
            r = subprocess.run([sys.executable, str(_RUTA), "construir", str(pdf),
                                "--trans", str(trans), "--out", str(out), "--dpi", "300",
                                "--pag-rejilla", "0", "--control",
                                "--rescate-conf-min", "0.20"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("renglones que pasan=2/4", r.stdout)
            self.assertIn("otro_renglon", r.stdout)
            frase = Path(tmp) / "frase.svg"
            r = subprocess.run([sys.executable, str(_RUTA), "componer", "hola mundo",
                                "--banco", str(out / "banco.json"), "--out", str(frase),
                                "--dpi-salida", "300"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(len(paths(frase)), 2)

    def test_permitir_una_palabra_tras_revision(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = self._construir(tmp, permitir_una_palabra=True)
            with open(out / "tabla.csv", encoding="utf-8") as f:
                tabla = list(csv.DictReader(f))
            self.assertEqual([r["pasa"] for r in tabla], ["1", "1", "1", "1"])
            self.assertEqual(tabla[1]["motivo"], "una_palabra_manual")
            B = M.cargar_banco(out / "banco.json")
            self.assertIn("volumen", B["palabras"])
            self.assertIn("titulo", B["palabras"])


if __name__ == "__main__":
    unittest.main()
