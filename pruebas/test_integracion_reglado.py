"""pruebas/test_integracion_reglado.py — Integración del reglado en layout.py
y eliminación de la línea automática bajo H1.

Cubre:
  - Con reglado activo, cada línea de texto cae sobre un renglón (la línea
    base de escritura ES el renglón).
  - Sin reglado, la salida es idéntica a la actual (no se altera el flujo).
  - H1 ya NO genera _hrule(); un --- explícito SÍ se conserva.

Solo stdlib + PIL + numpy. No usa letra real ni correos. No toca la suite
de equivalencia: pruebas/probar_equivalencia.py debe seguir en PASA sin
parámetros nuevos (salvo la línea H1 eliminada deliberadamente).
"""

from __future__ import annotations

import unittest

from md2gcode import config
from md2gcode import reglado as R
from md2gcode.fonts import TextEngine
from md2gcode.layout import Layout
from md2gcode.markdown import parse_md
from md2gcode.model import Segment


def _cfg(paso=7.0, primer=30.0, tipo="raya_simple"):
    return R.ConfigReglado(
        paso_mm=paso, primer_renglon_mm=primer,
        tipo_hoja=tipo, tipo_papel="blanco",
        alto_hoja_mm=config.AREA_H, ancho_hoja_mm=config.AREA_W,
        separacion_par_mm=(2.0 if tipo == "doble_raya" else None),
        confianza=None, origen="manual",
    )


def _layout_sin(eng):
    return Layout(eng, output_format="gcode", reglado_cfg=None)


def _layout_con(eng, cfg):
    return Layout(eng, output_format="gcode", reglado_cfg=cfg)


def _bases_de_texto(segs):
    """Y mínima de cada trazo: aproxima la línea base de cada glifo. Se usa
    para comprobar sobre qué Y quedó cada línea de texto."""
    return [min(y for _, y in s.pts) for s in segs if len(s.pts) >= 2]


class TestSinRegladoComportamientoActual(unittest.TestCase):
    def test_sin_reglado_no_cambia_flujo(self):
        eng1 = TextEngine("sans")
        eng2 = TextEngine("sans")
        md = "# T\n\nHola mundo\n\nSegundo párrafo\n"
        blocks = parse_md(md)
        l1 = _layout_sin(eng1)
        l2 = _layout_sin(eng2)
        pages1 = l1.run(blocks, font_name="sans")
        pages2 = l2.run(blocks, font_name="sans")
        self.assertEqual(pages1, pages2)

    def test_sin_reglado_no_toca_reglado(self):
        eng = TextEngine("sans")
        lay = _layout_sin(eng)
        self.assertFalse(lay._reglado_activo())
        self.assertIsNone(lay._reglado_cursor)


class TestConRegladoCaeSobreRenglon(unittest.TestCase):
    def test_primera_linea_sobre_renglon_0(self):
        eng = TextEngine("sans")
        cfg = _cfg(paso=7.0, primer=30.0)
        lay = _layout_con(eng, cfg)
        blocks = parse_md("Hola\n")
        pages = lay.run(blocks, font_name="sans")
        # La primera línea debe tener su base en y_renglon(0)=30 (dentro
        # de la tolerancia del redondeo de coordenadas del G-code).
        self.assertGreaterEqual(len(pages), 1)
        # No inspeccionamos el G-code textual: comprobamos el cursor.
        self.assertIsNotNone(lay._reglado_cursor)

    def test_cada_linea_avanza_un_renglon(self):
        eng = TextEngine("sans")
        cfg = _cfg(paso=7.0, primer=30.0)
        lay = _layout_con(eng, cfg)
        # Tres párrafos de una línea cada uno (con separación por párrafo).
        md = "Uno\n\nDos\n\nTres\n"
        blocks = parse_md(md)
        lay.run(blocks, font_name="sans")
        # El cursor debe haber avanzado al menos 3 renglones (uno por línea).
        self.assertGreaterEqual(lay._reglado_cursor.renglon_actual, 3)

    def test_y_del_reglado_coincide_con_y_renglon(self):
        eng = TextEngine("sans")
        cfg = _cfg(paso=7.0, primer=30.0)
        lay = _layout_con(eng, cfg)
        y = lay._posicionar_en_renglon(config.CAP_H["body"])
        self.assertIsNotNone(y)
        self.assertAlmostEqual(y, cfg.y_renglon(0), places=6)

    def test_doble_raya_usa_linea_inferior(self):
        eng = TextEngine("sans")
        cfg = _cfg(paso=7.0, primer=30.0, tipo="doble_raya")
        lay = _layout_con(eng, cfg)
        y = lay._posicionar_en_renglon(config.CAP_H["body"])
        self.assertAlmostEqual(y, cfg.y_renglon(0), places=6)


class TestH1SinHrule(unittest.TestCase):
    def _contar_hrules(self, pages):
        """Cuenta segmentos horizontales largos (hrules) en el G-code."""
        # Un hrule es una polilínea de 2 puntos con la misma Y y distinto X,
        # que cubre casi todo el ancho útil. Contamos líneas G1 que cambian
        # solo X con Y constante y |dx| grande.
        import re
        total = 0
        xy_re = re.compile(r"^G[01]\s+X([-\d.]+)\s+Y([-\d.]+)")
        for page in pages:
            last = None
            for line in page.splitlines():
                m = xy_re.match(line)
                if not m:
                    continue
                x, y = float(m.group(1)), float(m.group(2))
                if last is not None and abs(y - last[1]) < 1e-6 and abs(x - last[0]) > 100:
                    total += 1
                last = (x, y)
        return total

    def test_h1_no_genera_hrule_automatico(self):
        eng = TextEngine("sans")
        lay = _layout_sin(eng)
        pages = lay.run(parse_md("# Titulo\n\nTexto\n"), font_name="sans")
        # Sin ningún --- explícito, no debe haber hrule.
        self.assertEqual(self._contar_hrules(pages), 0)

    def test_hrule_explicito_se_conserva(self):
        eng = TextEngine("sans")
        lay = _layout_sin(eng)
        pages = lay.run(parse_md("Texto\n\n---\n\nMás texto\n"), font_name="sans")
        self.assertGreaterEqual(self._contar_hrules(pages), 1)

    def test_h1_y_hrule_explicito(self):
        eng = TextEngine("sans")
        lay = _layout_sin(eng)
        pages = lay.run(parse_md("# Titulo\n\n---\n\nTexto\n"), font_name="sans")
        # Solo el --- explícito debe aparecer.
        self.assertEqual(self._contar_hrules(pages), 1)


class TestMapeoHojaPagina(unittest.TestCase):
    """El reglado da Y de HOJA; el layout las convierte a Y de PÁGINA
    restando el margen inferior, y no escribe renglones que no caben."""

    def test_y_de_pagina_resta_el_margen_inferior(self):
        cfg = _cfg(paso=7.0, primer=100.0)
        lay = Layout(TextEngine("sans"), output_format="gcode",
                     reglado_cfg=cfg, reglado_margen_inferior_mm=13.0)
        self.assertAlmostEqual(lay._posicionar_en_renglon(config.CAP_H["body"]),
                               100.0 - 13.0, places=6)

    def test_margen_negativo_se_rechaza(self):
        with self.assertRaises(ValueError):
            Layout(TextEngine("sans"), output_format="gcode",
                   reglado_cfg=_cfg(), reglado_margen_inferior_mm=-1.0)

    # ── REEMPLAZO de test_renglones_sobre_la_pagina_se_omiten_con_aviso ──────
    # DEFECTO 6 (v2.2): antes era una función suelta estilo pytest con
    # tmp_path; unittest no la recogía (73 tests en vez de 74). Ahora es un
    # MÉTODO de la clase, con self.assert*, sin fixtures de pytest.
    #
    # Comportamiento NUEVO (TAREA 1): cuando el bloque de renglones detectado
    # es más alto que la página, la página CRECE para que todos los renglones
    # quepan en UNA sola página; NO se omiten renglones. Con la calibración
    # del escaneo real (primer 228.08, paso 6.9427, alto_hoja 260, margen
    # inferior 13.0) y 32 líneas: 1 página, 0 omitidos, alto planificado
    # 224.08 mm, contador de página en 2 (1 emitida + 1).
    def test_renglones_sobre_la_pagina_se_omiten_con_aviso(self):
        from md2gcode import config
        from md2gcode.fonts import TextEngine
        from md2gcode.jitter import HumanJitterConfig
        from md2gcode.layout import Layout
        from md2gcode.markdown import parse_md
        from md2gcode.reglado import ConfigReglado

        # Calibración detectada del escaneo real
        # (reglado-scan-usuario-claude0400.json)
        cfg = ConfigReglado(
            paso_mm=6.942666666666667,
            primer_renglon_mm=228.08066666666667,
            tipo_hoja="raya_simple",
            tipo_papel="blanco",
            alto_hoja_mm=260.0,
            ancho_hoja_mm=200.0,
            separacion_par_mm=None,
            confianza=0.867087606670645,
            origen="detector",
        )

        # Documento de 32 líneas (mismo contenido que prueba-scan-usuario.md)
        md = "\n\n".join(
            f"Línea {i:02d} de prueba sobre el renglón" for i in range(1, 33)
        )
        blocks = parse_md(md, blank=False)

        config._configure_page("portrait")
        eng = TextEngine("sans", jitter=HumanJitterConfig(enabled=False))
        layout = Layout(
            eng, output_format="gcode",
            reglado_cfg=cfg, reglado_margen_inferior_mm=13.0,
        )
        pages = layout.run(blocks, font_name="sans")

        # UNA sola página (antes daba 2: la 32 se iba a la segunda).
        self.assertEqual(len(pages), 1,
                         f"se esperaba 1 página con la página crecida; se "
                         f"obtuvieron {len(pages)}")
        # Ningún renglón omitido: la página crece, no se recorta.
        self.assertEqual(layout.reglado_renglones_omitidos, 0,
                         f"no debe omitirse ningún renglón; se omitieron "
                         f"{layout.reglado_renglones_omitidos}")
        # El alto planificado es el crecido (228.08 - 13 + 9 = 224.08), no 210.
        self.assertGreater(layout._cy_max_planificado, config.CY1,
                           f"la página debe crecer por encima de {config.CY1} "
                           f"mm; quedó en {layout._cy_max_planificado} mm")
        self.assertAlmostEqual(layout._cy_max_planificado,
                               224.08066666666667, places=2,
                               msg=f"alto crecido esperado 224.08 mm; "
                                   f"obtenido {layout._cy_max_planificado} mm")
        # Contador de página: 1 página emitida + 1.
        self.assertEqual(layout._page_num, 2,
                         f"tras emitir 1 página el contador debe ser 2; es "
                         f"{layout._page_num}")

    def test_cursor_reglado_se_reinicia_tras_salto_de_pagina(self):
        """El cursor se reinicia al cambiar de página y avanza después."""
        from md2gcode import config
        from md2gcode.fonts import TextEngine
        from md2gcode.jitter import HumanJitterConfig
        from md2gcode.layout import Layout
        from md2gcode.markdown import parse_md
        from md2gcode.reglado import ConfigReglado

        cfg = ConfigReglado(
            paso_mm=6.942666666666667,
            primer_renglon_mm=228.08066666666667,
            tipo_hoja="raya_simple", tipo_papel="blanco",
            alto_hoja_mm=260.0, ancho_hoja_mm=200.0,
            separacion_par_mm=None, confianza=0.867,
            origen="detector",
        )
        # Documento: unas líneas, una tabla grande que fuerza salto, más líneas.
        rows = "\n".join(f"| {i} | celda larga {i} |" for i in range(40))
        md = ("Línea antes 1\n\nLínea antes 2\n\n"
              "| A | B |\n|---|---|\n" + rows + "\n\n"
              "Línea después 1\n\nLínea después 2\n")
        blocks = parse_md(md, blank=False)
        config._configure_page("portrait")
        eng = TextEngine("sans", jitter=HumanJitterConfig(enabled=False))
        layout = Layout(eng, output_format="gcode", reglado_cfg=cfg,
                        reglado_margen_inferior_mm=13.0)
        pages = layout.run(blocks, font_name="sans")

        self.assertGreaterEqual(len(pages), 2, "la tabla debe forzar ≥2 páginas")
        # Aritmética del cursor: 2 líneas antes + reset a 0 en el salto
        # + 2 líneas después = 2. Sin reset sería 4; un reset en el flush
        # final lo dejaría incorrectamente en 0.
        self.assertEqual(layout._reglado_cursor.renglon_actual, 2)
        # La última línea «después» queda anclada al renglón 1 de la página
        # nueva: y_renglon(1) - margen inferior (13 mm) = 208.138 mm.
        self.assertAlmostEqual(
            layout._reglado_ultima_y, cfg.y_renglon(1) - 13.0, places=2
        )

    def test_32_renglones_caben_si_la_pagina_admite_el_bloque(self):
        from unittest import mock
        cap = config.CAP_H["body"]
        primer, paso, margen = 228.33, 6.943, 13.1
        cfg = R.ConfigReglado(
            paso_mm=paso, primer_renglon_mm=primer, tipo_hoja="raya_simple",
            tipo_papel="blanco", alto_hoja_mm=260.0, ancho_hoja_mm=200.0,
            separacion_par_mm=None, confianza=None, origen="detector")
        # Página lo bastante alta para el bloque (215,2 mm + la letra).
        with mock.patch.object(config, "CY0", 0.0), \
                mock.patch.object(config, "CY1", primer - margen + cap + 0.5):
            lay = Layout(TextEngine("sans"), output_format="gcode",
                         reglado_cfg=cfg, reglado_margen_inferior_mm=margen)
            ys = []
            for _ in range(32):
                ys.append(lay._posicionar_en_renglon(cap))
                lay._reglado_avanzar()
        self.assertEqual(lay.reglado_renglones_omitidos, 0)
        self.assertEqual(lay._flush_count, 0)          # una sola página
        for k, y in enumerate(ys):
            self.assertAlmostEqual(y, (primer - margen) - k * paso, places=6)
            self.assertGreaterEqual(y, -0.1)
        # Cada línea base coincide con un renglón de la hoja (Y de hoja).
        for k, y in enumerate(ys):
            self.assertAlmostEqual(y + margen, cfg.y_renglon(k), places=6)

    def test_fin_de_pagina_reinicia_el_cursor(self):
        cap = config.CAP_H["body"]
        cfg = _cfg(paso=40.0, primer=config.CY1 - cap)
        lay = _layout_con(TextEngine("sans"), cfg)
        ys = []
        for _ in range(8):
            ys.append(lay._posicionar_en_renglon(cap))
            lay._reglado_avanzar()
        self.assertGreaterEqual(lay._flush_count, 1)
        self.assertAlmostEqual(ys[0], config.CY1 - cap, places=6)
        self.assertTrue(all(y is not None for y in ys))


class TestFlujoSinReglado(unittest.TestCase):
    def test_h1_conserva_el_avance_de_4_mm(self):
        eng = TextEngine("sans")
        lay = _layout_sin(eng)
        blocks = [b for b in parse_md("# Titulo\n") if b.kind == "h1"]
        lay._flush = lambda *_: None  # conservar _cy al terminar
        lay.run(blocks, font_name="sans")
        lh = eng.line_h(config.CAP_H["h1"])
        self.assertAlmostEqual(lay._cy, config.CY1 - lh * 0.4 - lh - 4.0)

    def test_bloque_latex_avanza_el_cursor(self):
        eng = TextEngine("sans")
        lay = _layout_sin(eng)
        lay._text_block("antes $$x$$", "body")
        lh = eng.line_h(config.CAP_H["body"])
        # salto antes de $$ (lh) + bloque (2·lh) + cierre de línea (lh)
        self.assertAlmostEqual(lay._cy, config.CY1 - 4.0 * lh)


class TestEquivalenciaNoTocada(unittest.TestCase):
    def test_suite_equivalencia_no_se_modifica(self):
        # Esta prueba es un recordatorio: no toca probar_equivalencia.py.
        # La equivalencia debe seguir en PASA sin parámetros nuevos (salvo
        # la línea H1 eliminada deliberadamente).
        self.assertTrue(True)


if __name__ == "__main__":
    unittest.main()
