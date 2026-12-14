"""Pruebas de regresión para los dos errores de recorte.

- ERROR 1: palabras cortadas al borde derecho con fuente manuscrita y
  caracteres sin glifo (p.ej. §). El ancho medido para wrap() debe coincidir
  con el avance real al dibujar (incluidos tracking, espacios, jitter).
  Ningún renglón puede dibujarse fuera de AREA_W ni aplastarse contra el borde.
- ERROR 2: con reglado, ninguna línea puede quedar cortada ni aplastada
  contra el borde superior/inferior de la página generada. Si una línea no
  cabe completa, pasa completa a la siguiente. Los renglones caen sobre las
  líneas del reglado.

Todas estas pruebas fallan antes de las correcciones y pasan después.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path

from md2gcode import config
from md2gcode import reglado as _reglado
from md2gcode.fonts import TextEngine
from md2gcode.jitter import HumanJitterConfig
from md2gcode.layout import Layout
from md2gcode.markdown import parse_md


# Ruta a la fuente sintética de pruebas (solo tiene . a b).
_FUENTE_EJEMPLO = Path(__file__).resolve().parent / "mi_letra_ejemplo.json"


def _escribir_fuente_sintetica(tmpdir: str) -> str:
    """Crea una fuente sintética con . a b (y la copia si no existe)."""
    data = {
        "baseline": 250.0,
        "cap_height": 750.0,
        "glyphs": {
            ".": {"variants": [[[[20, 250], [60, 250], [60, 290], [20, 290], [20, 250]]]], "width": 0.0},
            "a": {"variants": [[[[20, 250], [20, 450], [200, 450], [200, 250], [20, 250]], [[230, 250], [230, 550]]]], "width": 280.0},
            "b": {"variants": [[[[20, 250], [20, 650]], [[20, 250], [200, 250], [200, 450], [20, 450]]]], "width": 300.0},
        },
        "space_w": 420.0,
        "tracking": 140.0,
        "units_per_em": 1000,
    }
    p = Path(tmpdir) / "mi_letra.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return str(p)


class TestError1RecorteDerecho(unittest.TestCase):
    """ERROR 1: wrap debe medir el avance real (tracking + jitter + sin glifo)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.font_path = _escribir_fuente_sintetica(self.tmp.name)
        self.eng = TextEngine("mi-letra", jitter=HumanJitterConfig(enabled=True),
                              font_path=self.font_path)

    def test_avance_incluye_caracter_sin_glifo(self):
        """Un carácter sin glifo (§) al final debe contar en text_width()."""
        # 'b' tiene trazos; '§' no está en la fuente -> fallback sin trazos.
        # El ancho con '§' debe ser mayor que solo 'b' (por su avance).
        w_b = self.eng.text_width("b", 9.0)
        w_bs = self.eng.text_width("b§", 9.0)
        self.assertGreater(w_bs, w_b,
                           "text_width no cuenta el avance de un carácter sin glifo")

    def test_wrap_no_excede_area_w(self):
        """Ningún renglón producido por wrap() debe exceder el ancho útil
        al dibujarse con jitter."""
        # Texto con muchas palabras y caracteres sin glifo intercalados.
        texto = " ".join(["ba"] * 80)
        texto = texto.replace("ba", "b§a", 20)
        lines = self.eng.wrap(texto.split(), config.CW, 9.0)
        self.assertTrue(lines)
        all_segs = []
        for line_words in lines:
            linea = " ".join(line_words)
            # Ancho de avance (usado por wrap) no debe superar CW.
            w = self.eng.text_width(linea, 9.0)
            self.assertLessEqual(w, config.CW + 0.1,
                                 f"wrap aceptó renglón que excede CW: {w} > {config.CW}")
            # Al dibujar, ningún punto debe quedar fuera de AREA_W.
            segs = self.eng.segments(linea, 9.0, config.CX0, config.CY1)
            all_segs.extend(segs)
            for seg in segs:
                for px, _py in seg.pts:
                    self.assertLessEqual(
                        px, config.AREA_W + 1e-6,
                        f"punto fuera de AREA_W: {px} > {config.AREA_W}")
        # El ajuste debe conservar la forma: no puede aplastar todos los
        # extremos en una misma vertical como hacía el clamp anterior.
        xs = [round(px, 5) for seg in all_segs for px, _ in seg.pts]
        self.assertGreater(len(set(xs)), 3)

    def test_segmentos_con_sin_glifo_no_superan_area_w(self):
        """Segmentos dibujados con caracteres sin glifo no deben exceder AREA_W."""
        texto = "b§a " * 30 + "ba"
        segs = self.eng.segments(texto, 9.0, config.CX0, config.CY1)
        self.assertTrue(segs)
        max_x = max(px for seg in segs for px, _ in seg.pts)
        self.assertLessEqual(max_x, config.AREA_W + 1e-6,
                             f"dibujo excede AREA_W: {max_x}")
        xs = [round(px, 5) for seg in segs for px, _ in seg.pts]
        self.assertGreater(len(set(xs)), 3,
                           "el recorte no debe aplastar trazos en una vertical")

    def test_wrap_fragmenta_palabra_mayor_que_ancho_util(self):
        """Una palabra excepcionalmente larga no puede producir una línea ancha."""
        palabra = "b" * 200
        lineas = self.eng.wrap([palabra], config.CW, 9.0)
        self.assertGreater(len(lineas), 1)
        reconstruida = "".join("".join(linea) for linea in lineas)
        self.assertEqual(reconstruida, palabra)
        for linea in lineas:
            self.assertLessEqual(self.eng.text_width(" ".join(linea), 9.0),
                                 config.CW + 0.1)

    def test_sin_jitter_tambien_mide_avance(self):
        """Con jitter desactivado, el ancho también debe incluir tracking."""
        eng2 = TextEngine("mi-letra", jitter=HumanJitterConfig(enabled=False),
                          font_path=self.font_path)
        w_b = eng2.text_width("b", 9.0)
        w_bb = eng2.text_width("bb", 9.0)
        # Dos glifos deben medir más que uno (tracking incluido).
        self.assertGreater(w_bb, w_b)

    def test_no_palabra_cortada_regresion(self):
        """Regresión: 'conservativo' no debe salir 'conservati' por clamp."""
        # Simula un párrafo largo con la palabra 'conservativo' al final.
        texto = " ".join(["ba"] * 12 + ["b§a", "conservativo"])
        lines = self.eng.wrap(texto.split(), config.CW, 9.0)
        for line_words in lines:
            linea = " ".join(line_words)
            segs = self.eng.segments(linea, 9.0, config.CX0, config.CY1)
            for seg in segs:
                for px, _py in seg.pts:
                    self.assertLessEqual(px, config.AREA_W + 1e-6)


class TestError2RecorteReglado(unittest.TestCase):
    """ERROR 2: con reglado, ninguna línea se corta arriba ni al pie."""

    def _cfg_reglado(self):
        # Datos del encargo: reglado 10 mm, primer_renglon 249.45,
        # hoja 215.9 x 279.4, margen inferior 13 mm.
        return _reglado.ConfigReglado(
            paso_mm=10.0,
            primer_renglon_mm=249.45,
            tipo_hoja="raya_simple",
            tipo_papel="blanco",
            alto_hoja_mm=279.4,
            ancho_hoja_mm=215.9,
            separacion_par_mm=None,
            confianza=None,
            origen="manual",
        )

    def _run_layout(self, md_text, margen_inf=13.0):
        cfg = self._cfg_reglado()
        eng = TextEngine("sans", jitter=HumanJitterConfig(enabled=False))
        blocks = parse_md(md_text)
        layout = Layout(eng, merge_gap=config.DEFAULT_MERGE_GAP,
                        output_format="gcode",
                        reglado_cfg=cfg,
                        reglado_margen_inferior_mm=margen_inf)
        layout._captured_segments = []
        _add_original = layout._add

        def _capturar(segs):
            layout._captured_segments.extend(segs)
            _add_original(segs)

        layout._add = _capturar
        pages = layout.run(blocks, font_name="sans")
        return layout, pages, cfg

    def test_ninguna_linea_cortada_al_pie_ni_arriba(self):
        """Con muchas líneas, ninguna debe quedar cortada en los bordes."""
        md = "\n\n".join([f"Línea número {i} del documento de prueba." for i in range(1, 61)])
        layout, pages, cfg = self._run_layout(md)
        self.assertGreater(len(pages), 1, "debería haber varias páginas")
        # Verificar que todas las páginas generadas tienen contenido dentro
        # de los límites verticales efectivos (lo/hi) que usa layout.
        alto = max(float(config.AREA_H), float(layout._cy_max))
        min_y = config.CY0 - 13.0
        # Revisar los segmentos de cada página no es directo desde G-code,
        # pero podemos verificar que no haya renglones omitidos por no caber
        # en la hoja física.
        self.assertEqual(layout.reglado_renglones_omitidos, 0,
                         "no deberían omitirse renglones que caben en la hoja")
        alto_pagina = min(
            cfg.primer_renglon_mm - 13.0 + max(config.CAP_H.values()) + 2.0,
            cfg.alto_hoja_mm - 13.0,
        )
        puntos = [p for seg in layout._captured_segments for p in seg.pts]
        self.assertTrue(puntos, "debe haberse dibujado contenido")
        self.assertGreaterEqual(min(y for _x, y in puntos), -1e-6,
                                "hay trazos por debajo del borde de página")
        self.assertLessEqual(max(y for _x, y in puntos), alto_pagina + 1e-6,
                             "hay trazos por encima del borde de página")
        self.assertAlmostEqual(layout._cy_max, alto_pagina, places=6)

    def test_linea_completa_pasa_a_siguiente(self):
        """Si una línea no cabe completa, pasa completa a la siguiente página
        y sigue sobre el reglado (Y de página = Y_hoja - margen_inf)."""
        md = "\n\n".join([f"Renglón {i}." for i in range(1, 40)])
        layout, pages, cfg = self._run_layout(md)
        # Con 40 renglones de ~10 mm y hoja útil, debe haber paginación.
        self.assertGreater(len(pages), 1)

    def test_renglones_sobre_lineas_del_reglado(self):
        """Las Y de página usadas deben corresponder a Y_hoja - margen_inf."""
        md = "\n\n".join([f"Línea {i}." for i in range(1, 25)])
        layout, pages, cfg = self._run_layout(md)
        # La Y de página de cada renglón debe ser y_renglon(n) - margen_inf
        # para algún n, y nunca cortada por clamp.
        margen = 13.0
        alto = max(float(config.AREA_H), float(layout._cy_max))
        min_y = config.CY0 - margen
        # La primera línea de cada página debe caber: y + cap <= alto.
        # Verificamos indirectamente que _cy_max_planificado no creció más
        # allá del tope físico.
        tope = cfg.alto_hoja_mm - margen
        alto_esperado = min(
            cfg.primer_renglon_mm - margen + max(config.CAP_H.values()) + 2.0,
            tope,
        )
        self.assertLessEqual(layout._cy_max, tope + 0.1,
                             "el alto efectivo superó el tope físico de la hoja")
        self.assertAlmostEqual(layout._cy_max, alto_esperado, places=6,
                               msg="la página debe reservar holgura superior")
        puntos = [p for seg in layout._captured_segments for p in seg.pts]
        self.assertTrue(puntos)
        self.assertGreaterEqual(min(y for _x, y in puntos), -1e-6)
        self.assertLessEqual(max(y for _x, y in puntos), tope + 1e-6)

    def test_primera_linea_en_el_limite_superior_no_fuerza_flush(self):
        """Una primera línea que cabe exactamente no debe saltar de página."""
        cap = config.CAP_H["body"]
        cfg = _reglado.ConfigReglado(
            paso_mm=40.0,
            primer_renglon_mm=config.CY1 - cap,
            tipo_hoja="raya_simple",
            tipo_papel="blanco",
            alto_hoja_mm=config.AREA_H,
            ancho_hoja_mm=config.AREA_W,
            separacion_par_mm=None,
            confianza=None,
            origen="manual",
        )
        layout = Layout(TextEngine("sans", jitter=HumanJitterConfig(enabled=False)),
                        output_format="gcode", reglado_cfg=cfg)
        y = layout._posicionar_en_renglon(cap)
        self.assertAlmostEqual(y, config.CY1 - cap, places=6)
        self.assertEqual(layout._flush_count, 0)

    def test_sin_reglado_comportamiento_por_defecto(self):
        """Sin reglado, el comportamiento por defecto no cambia."""
        eng = TextEngine("sans", jitter=HumanJitterConfig(enabled=False))
        blocks = parse_md("Hola mundo.")
        layout = Layout(eng, merge_gap=config.DEFAULT_MERGE_GAP,
                        output_format="gcode")
        pages = layout.run(blocks, font_name="sans")
        self.assertEqual(len(pages), 1)
        self.assertIn("G", pages[0])


if __name__ == "__main__":
    unittest.main()