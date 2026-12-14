"""Motor de layout: flujo de bloques, paginación y _text_block. (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

import dataclasses
import inspect
import io
import warnings
from typing import Dict, List, Optional

from . import config
from . import reglado as _reglado
from .fields import field_to_segments
from .fonts import DEFAULT_FONT, TextEngine
from .latex import (latex_to_segments, latex_width_mm, split_latex, latex_to_segments_legacy,
                    latex_width_mm_legacy)
from .model import Block, Segment
from .optimize import process_segments
from .plots import plot_to_segments
from .writers import GCodeWriter, PDFWriter, _HAS_REPORTLAB, _PDFCanvas, _PDF_MM


REGLADO_TOL_BORDE_MM = 0.1
# Cuánto puede bajar la tinta del borde de la página (ruido de calibración).
REGLADO_TOL_PIE_MM = 0.2
# Aire sobre el primer renglón para paréntesis, acentos y ascendentes.
REGLADO_HOLGURA_SUP_MM = 2.0
_SIN_LIMITE_MM = 1.0e6


def _altura_necesaria_reglado(cfg, cap_max: float, margen_inf: float) -> float:
    if cfg is None:
        return 0.0
    tope_hoja = float(cfg.alto_hoja_mm) - float(margen_inf)
    alto = float(cfg.primer_renglon_mm) - float(margen_inf) + float(cap_max)
    return max(0.0, min(alto, tope_hoja))


def _firma_acepta(fn, nombre: str) -> bool:
    try:
        sig = inspect.signature(fn)
    except (TypeError, ValueError):
        return False
    if nombre in sig.parameters:
        return True
    return any(p.kind == inspect.Parameter.VAR_KEYWORD
               for p in sig.parameters.values())


_KIND_A_CAP_H = {
    "h1": "h1", "h2": "h2", "h3": "h3",
    "paragraph": "body", "list_item": "list",
}


def _cap_de_kind(kind: str) -> float:
    clave = _KIND_A_CAP_H.get(kind, "body")
    return float(config.CAP_H.get(clave, config.CAP_H["body"]))


class Layout:
    def __init__(self, eng: TextEngine, merge_gap: float = config.DEFAULT_MERGE_GAP,
                 output_format: str = "gcode",
                 natural_inicio: Optional[float] = None,
                 natural_resto: Optional[float] = None,
                 bloques_cero: int = 0,
                 pdf_writer_cls=None,
                 pdf_writer_kwargs: Optional[Dict] = None,
                 reglado_cfg: Optional[_reglado.ConfigReglado] = None,
                 reglado_margen_inferior_mm: float = 0.0,
                 ecuaciones_manuscritas: bool = False,
                 segment_transform=None):
        self.eng        = eng
        self.merge_gap  = merge_gap
        self.ecuaciones_manuscritas = bool(ecuaciones_manuscritas)
        if segment_transform is not None and not callable(segment_transform):
            raise TypeError("segment_transform debe ser callable o None")
        self._segment_transform = segment_transform
        self._page_num  = 1
        self._cy        = config.CY1
        self._segs:  List[Segment] = []
        self._pages: List[str]     = []
        self._font_name: str        = DEFAULT_FONT
        self._natural_inicio = natural_inicio
        self._natural_resto  = natural_resto
        if natural_inicio is not None:
            self.eng.jitter = dataclasses.replace(self.eng.jitter)
        self._bloques_cero   = bloques_cero
        self._text_block_count = 0
        self._pdf_writer_cls = pdf_writer_cls if pdf_writer_cls is not None else PDFWriter
        self._pdf_writer_kwargs = pdf_writer_kwargs or {}
        self._output_format = output_format if output_format in ("gcode", "pdf") else "gcode"
        if self._output_format == "pdf" and not _HAS_REPORTLAB:
            raise RuntimeError(
                "reportlab no está instalado — instala con: pip install reportlab"
            )
        self._flush_count = 0
        self._pdf_canvas  = None
        self._pdf_buf     = None
        if reglado_cfg is not None and not isinstance(reglado_cfg, _reglado.ConfigReglado):
            raise TypeError(
                "reglado_cfg debe ser reglado.ConfigReglado o None "
                f"(recibido {type(reglado_cfg).__name__})."
            )
        self._reglado_cfg: Optional[_reglado.ConfigReglado] = reglado_cfg
        self._reglado_cursor: Optional[_reglado.CursorReglado] = (
            _reglado.CursorReglado(reglado_cfg) if reglado_cfg is not None else None
        )
        self._reglado_ultima_y: Optional[float] = None
        # El flush final también cierra una página, pero no debe borrar el
        # cursor observable al terminar run(). El reinicio se consume al
        # empezar a posicionar contenido en la página siguiente.
        self._reglado_reinicio_pendiente = False
        if not (reglado_margen_inferior_mm >= 0.0):
            raise ValueError("reglado_margen_inferior_mm debe ser >= 0 "
                             f"(recibido {reglado_margen_inferior_mm!r}).")
        self._reglado_margen_inf: float = float(reglado_margen_inferior_mm)
        self.reglado_renglones_omitidos: int = 0
        self._cy_max: float = config.CY1
        self._cy_max_planificado: float = config.CY1
        self._cy_max_base: float = config.CY1
        self._avisado_segments_alto = False
        # True mientras se mide un renglón: se dibuja sin recorte vertical.
        self._sin_recorte = False
        self._reglado_segs: List[Segment] = []

    # ── planificación ─────────────────────────────────────────────────────────
    def _planificar_altura(self, blocks: List[Block]) -> None:
        if self._reglado_cfg is None:
            self._cy_max = config.CY1
            self._cy_max_planificado = config.CY1
            self._cy_max_base = config.CY1
            return
        cap_max = max(float(v) for v in config.CAP_H.values())
        for b in blocks:
            if b.kind in ("h1", "h2", "h3", "paragraph", "list_item"):
                cap_max = max(cap_max, _cap_de_kind(b.kind))
        alto = _altura_necesaria_reglado(self._reglado_cfg, cap_max,
                                         self._reglado_margen_inf)
        alto = max(float(config.CY1), alto)
        self._cy_max_planificado = alto
        tope = float(self._reglado_cfg.alto_hoja_mm) - self._reglado_margen_inf
        self._cy_max_base = max(float(config.CY1),
                                min(alto + REGLADO_HOLGURA_SUP_MM, tope))
        self._cy_max = self._cy_max_base

    def _segments_texto(self, text: str, cap_h: float, x: float, y_top: float,
                        align: str = "left", cell_w: float = 0.0) -> List[Segment]:
        alto = max(float(config.AREA_H), float(self._cy_max))
        min_y = float(config.CY0) - (float(self._reglado_margen_inf)
                                     if self._reglado_cfg is not None else 0.0)
        if self._sin_recorte:
            alto, min_y = _SIN_LIMITE_MM, -_SIN_LIMITE_MM
        kw = {}
        if _firma_acepta(self.eng.segments, "alto_pagina_mm"):
            kw["alto_pagina_mm"] = alto
        elif not self._avisado_segments_alto:
            self._avisado_segments_alto = True
            warnings.warn(
                "TextEngine.segments no acepta alto_pagina_mm: fonts.py "
                "recortará los glifos a config.AREA_H (210 mm). Pasa "
                "alto_pagina_mm a TextEngine.segments para cerrar la TAREA 1.",
                stacklevel=2)
        if _firma_acepta(self.eng.segments, "min_y_mm"):
            kw["min_y_mm"] = min_y
        return self.eng.segments(text, cap_h, x, y_top,
                                  align=align, cell_w=cell_w, **kw)

    # ── reglado ───────────────────────────────────────────────────────────────
    def _reglado_activo(self) -> bool:
        return self._reglado_cursor is not None

    def _reglado_y_siguiente(self) -> Optional[float]:
        if self._reglado_cursor is None:
            return None
        try:
            return self._reglado_cursor.y_actual()
        except _reglado.RegladoError:
            return None

    def _reglado_avanzar(self) -> None:
        if self._reglado_cursor is not None:
            try:
                self._reglado_cursor.avanzar()
            except _reglado.RegladoError:
                pass

    def _reglado_reiniciar(self) -> None:
        if self._reglado_cursor is not None:
            self._reglado_cursor.reiniciar()
            self._reglado_ultima_y = None

    def _reglado_omitir(self) -> None:
        self.reglado_renglones_omitidos += 1
        if self.reglado_renglones_omitidos == 1:
            warnings.warn(
                "reglado: hay renglones que no caben completos en la hoja; "
                "esos renglones no se escriben.",
                stacklevel=3)

    def _posicionar_en_renglon(self, cap_h: float, dibujar=None) -> Optional[float]:
        """Y de página del siguiente renglón donde la línea cabe COMPLETA.

        `dibujar(y)` devuelve los trazos de la línea apoyada en `y`; se miden
        sin recorte y quedan en `self._reglado_segs`. Si la tinta baja del
        borde, la línea pasa entera a la página siguiente. Si se sale por
        arriba de la hoja, pasa al renglón siguiente. None = no cabe en
        ningún renglón.
        """
        if self._reglado_cursor is None:
            return None
        tope = float(self._reglado_cfg.alto_hoja_mm) - self._reglado_margen_inf
        reinicios = 0
        while True:
            if self._reglado_reinicio_pendiente:
                self._reglado_reiniciar()
                self._reglado_reinicio_pendiente = False
            y_hoja = self._reglado_y_siguiente()
            y = None if y_hoja is None else y_hoja - self._reglado_margen_inf
            segs: List[Segment] = []
            cabe_al_pie = y is not None and y >= -REGLADO_TOL_PIE_MM
            if cabe_al_pie:
                if dibujar is not None:
                    self._sin_recorte = True
                    try:
                        segs = dibujar(y)
                    finally:
                        self._sin_recorte = False
                ys = [py for s in segs for _, py in s.pts]
                cabe_al_pie = min(ys, default=y) >= -REGLADO_TOL_PIE_MM
            if not cabe_al_pie:
                pagina_nueva = (not self._segs
                                and self._reglado_cursor.renglon_actual == 0)
                if reinicios >= 1 or pagina_nueva:
                    self._reglado_omitir()
                    return None
                self._flush(self._font_name)
                reinicios += 1
                continue
            arriba = max(ys + [y + cap_h])
            if arriba > tope + REGLADO_TOL_BORDE_MM:
                self._reglado_omitir()
                self._reglado_avanzar()
                continue
            self._cy_max = max(self._cy_max, arriba)
            self._reglado_segs = segs
            self._reglado_ultima_y = y
            return y

    # ── control de página ─────────────────────────────────────────────────────
    def _crear_canvas_pdf(self, alto_mm: float) -> None:
        if self._pdf_canvas is not None:
            # No crear otro lienzo aunque cambie el alto: se perderían las
            # páginas anteriores.
            return
        self._pdf_buf    = io.BytesIO()
        self._pdf_canvas = _PDFCanvas(
            self._pdf_buf, pagesize=(config.AREA_W * _PDF_MM, alto_mm * _PDF_MM),
        )

    def _flush(self, font_name: str):
        segs = process_segments(self._segs, self.merge_gap)
        if self._output_format == "pdf" and self._segment_transform is not None:
            segs = self._segment_transform(segs)

        if self._output_format == "pdf":
            alto_pdf = max(float(config.AREA_H), float(self._cy_max))
            self._crear_canvas_pdf(alto_pdf)
            kw = {}
            if _firma_acepta(self._pdf_writer_cls.__init__, "alto_pagina_mm"):
                kw["alto_pagina_mm"] = float(alto_pdf)
            w = self._pdf_writer_cls(page=self._page_num, font_name=font_name,
                                     canvas=self._pdf_canvas,
                                     **self._pdf_writer_kwargs, **kw)
            w.header()
            w.emit(segs)
            w.footer()
        else:
            kw = {}
            if _firma_acepta(GCodeWriter.__init__, "alto_pagina_mm"):
                kw["alto_pagina_mm"] = float(self._cy_max)
            w = GCodeWriter(page=self._page_num, font_name=font_name, **kw)
            w.header()
            w.emit(segs)
            w.footer()
            self._pages.append(w.get())

        self._flush_count += 1
        self._segs     = []
        self._page_num += 1
        self._cy_max    = self._cy_max_base
        self._cy        = self._cy_max
        # TAREA C: el flush puede ser el último de run(). No reiniciar aquí:
        # dejar el cursor observable y aplazar el reinicio hasta que se vaya
        # a posicionar contenido en la página nueva.
        if self._reglado_cursor is not None:
            self._reglado_reinicio_pendiente = True

    def _fits(self, h: float) -> bool:
        return (self._cy - h) >= config.CY0

    def _advance(self, h: float):
        self._cy -= h
        if self._cy < config.CY0:
            self._cy = config.CY0

    def _add(self, segs: List[Segment]):
        self._segs.extend(segs)

    # ── bloques ───────────────────────────────────────────────────────────────
    def _text_block(self, text: str, style: str, indent: float = 0.0) -> None:
        if self._natural_inicio is not None:
            self._text_block_count += 1
            self.eng.jitter.natural = (self._natural_inicio
                                       if self._text_block_count <= self._bloques_cero
                                       else self._natural_resto)
        cap = config.CAP_H[style]
        lh  = self.eng.line_h(cap)
        fragments = split_latex(text)
        has_latex = any(is_lat for _, is_lat in fragments)

        if not has_latex:
            lines = self.eng.wrap(text.split(), config.CW - indent, cap)
            for line_words in lines:
                linea = " ".join(line_words)
                if self._reglado_activo():
                    y_reg = self._posicionar_en_renglon(
                        cap, lambda y: self._segments_texto(
                            linea, cap, config.CX0 + indent, y + cap))
                    if y_reg is not None:
                        self._add(self._reglado_segs)
                        self._reglado_avanzar()
                        self._cy = y_reg
                        self._advance(lh)
                    continue
                if not self._fits(lh):
                    self._flush(self._font_name)
                self._add(self._segments_texto(
                    linea, cap, config.CX0 + indent, self._cy))
                self._advance(lh)
            return

        if self._reglado_activo():
            def dibujar(y):
                pagina, self._segs = self._segs, []
                try:
                    self._render_latex_line(fragments, cap, indent, y + cap,
                                            avanzar_flujo=False)
                    return self._segs
                finally:
                    self._segs = pagina

            y_reg = self._posicionar_en_renglon(cap, dibujar)
            if y_reg is not None:
                self._add(self._reglado_segs)
                self._reglado_avanzar()
                self._cy = y_reg
                self._advance(lh)
            return
        if not self._fits(lh):
            self._flush(self._font_name)
        self._render_latex_line(fragments, cap, indent, self._cy)
        self._advance(lh)

    def _render_latex_line(self, fragments, cap: float, indent: float,
                           y_top: float, avanzar_flujo: bool = True) -> None:
        """Dibuja fragmentos de texto y LaTeX.

        El compositor manuscrito es opt-in. Sin él, las llamadas a latex.py
        conservan exactamente el camino mathtext/esqueleto de v2.3.
        """
        cur_x = config.CX0 + indent
        y = y_top
        lh = self.eng.line_h(cap)
        lim = ({"y_min": -_SIN_LIMITE_MM, "y_max": _SIN_LIMITE_MM}
               if self._sin_recorte else {})

        # Con fuente propia (u opt-in) se componen glifos; con Hershey se
        # conserva el mathtext de 2.1.0.
        glifos = (self.ecuaciones_manuscritas
                  or getattr(self.eng, "_custom", None) is not None)

        for frag, is_lat in fragments:
            frag = frag.strip()
            if not frag:
                continue
            if is_lat:
                if frag.startswith("$$"):
                    # Un bloque ocupa nueva línea. Mantener el salto previo
                    # establecido por v2.3 cuando había texto antes del bloque.
                    if cur_x > config.CX0 + indent:
                        if avanzar_flujo:
                            self._advance(lh)
                            y = self._cy
                        else:
                            y = y_top
                        cur_x = config.CX0 + indent

                    asc = desc = 0.0
                    if glifos:
                        try:
                            from . import ecuaciones as _ec
                            caja = _ec.componer(frag.strip("$"), cap * 1.6, self.eng)
                            asc, desc = caja.ascendentes, caja.descendentes
                        except Exception:
                            asc = desc = lh * 0.8

                    # Un bloque bajo conserva las 2 líneas de v2.3; uno alto
                    # reserva su caja real para no invadir el renglón siguiente.
                    alto_reserva = max(asc + desc, 2.0 * lh)
                    # Con el compositor apagado, conservar también el umbral
                    # de salto de página de v2.3 (1.8·lh); el avance posterior
                    # sigue siendo 2·lh, como establecía aquella versión.
                    alto_comprobacion = (
                        alto_reserva if glifos else 1.8 * lh
                    )
                    if avanzar_flujo and not self._fits(alto_comprobacion):
                        self._flush(self._font_name)
                        cur_x = config.CX0 + indent
                        y = self._cy

                    # La línea base queda exactamente donde v2.3 colocaba el
                    # mathtext: y - 1.8·lh. La caja manuscrita usa la misma base.
                    y_base = y - lh * 1.8
                    if glifos:
                        expr_segs = latex_to_segments(
                            frag, cap * 1.6, config.CX0, y_base, eng=self.eng, **lim
                        )
                    else:
                        expr_segs = latex_to_segments_legacy(
                            frag, cap * 1.6, config.CX0, y_base, **lim
                        )
                    self._add(expr_segs)

                    if avanzar_flujo:
                        self._advance(alto_reserva)
                        y = self._cy
                    else:
                        y = y_top
                    cur_x = config.CX0 + indent
                else:
                    if glifos:
                        expr_segs = latex_to_segments(
                            frag, cap, cur_x, y - cap, eng=self.eng, **lim
                        )
                        w = latex_width_mm(frag, cap, eng=self.eng)
                    else:
                        expr_segs = latex_to_segments_legacy(frag, cap, cur_x, y - cap, **lim)
                        w = latex_width_mm_legacy(frag, cap)
                    self._add(expr_segs)
                    cur_x += w + self.eng.space_w(cap)
            else:
                for word in frag.split():
                    w = self.eng.text_width(word, cap)
                    if cur_x + w > config.CX1 and cur_x > config.CX0 + indent:
                        cur_x = config.CX0 + indent
                        if avanzar_flujo:
                            self._advance(lh)
                            y = self._cy
                            if not self._fits(lh):
                                self._flush(self._font_name)
                                cur_x = config.CX0 + indent
                                y = self._cy
                        else:
                            y -= lh
                    self._add(self._segments_texto(word, cap, cur_x, y))
                    cur_x += w + self.eng.space_w(cap)

    def _plot_block(self, cfg: dict):
        w_mm = min(cfg.get("width", 80.0), config.CW)
        h_mm = cfg.get("height", 50.0)
        title_txt = cfg.get("title", "")
        xlabel    = cfg.get("xlabel", "")
        total_h = h_mm + (self.eng.line_h(config.CAP_H["body"]) if title_txt else 0) + \
                  (self.eng.line_h(config.CAP_H["body"]) if xlabel else 0)
        pre = self.eng.line_h(config.CAP_H["body"]) * 0.5
        if self._fits(pre):
            self._advance(pre)
        if not self._fits(total_h):
            return
        y_base = self._cy - h_mm
        try:
            raw_segs = plot_to_segments(cfg)
        except Exception as exc:
            print(f"[!] Gráfica descartada ({exc}); se sigue con el resto del documento.")
            return
        ox = config.CX0
        oy = y_base
        displaced: List[Segment] = []
        for seg in raw_segs:
            pts = [(config._clamp(ox + px, 0, config.AREA_W),
                    config._clamp(oy + py, 0, self._cy_max))
                   for px, py in seg.pts]
            if len(pts) >= 2:
                displaced.append(Segment(pts))
        self._add(displaced)
        if title_txt:
            cap = config.CAP_H["body"]
            tw  = self.eng.text_width(title_txt, cap)
            tx  = config.CX0 + (w_mm - tw) / 2
            self._add(self._segments_texto(title_txt, cap, max(config.CX0, tx), self._cy))
        self._advance(h_mm)
        if xlabel:
            cap = config.CAP_H["body"] * 0.85
            tw  = self.eng.text_width(xlabel, cap)
            tx  = config.CX0 + (w_mm - tw) / 2
            self._add(self._segments_texto(xlabel, cap, max(config.CX0, tx), self._cy))
            self._advance(self.eng.line_h(cap))
        self._advance(self.eng.line_h(config.CAP_H["body"]) * 0.5)

    def _coords_block(self, fields: List[dict]):
        for i, f in enumerate(fields, 1):
            try:
                self._add(field_to_segments(self.eng, f))
            except ValueError as exc:
                raise ValueError(f"bloque coords, campo nº {i}: {exc}") from exc

    def _hrule(self):
        if not self._fits(4.0):
            return
        y = self._cy - 2.0
        self._add([Segment([(config.CX0, y), (config.CX1, y)])])
        self._advance(4.0)

    def _table(self, rows: List[List[str]], aligns: List[str]):
        if not rows:
            return
        n = max(len(r) for r in rows)
        rows   = [r + [""] * (n - len(r)) for r in rows]
        aligns = (aligns or []) + ["left"] * n
        aligns = aligns[:n]
        CAP_H_HDR, CAP_H_BD = config.CAP_H["tbl_h"], config.CAP_H["tbl_b"]
        PAD_H, PAD_V = 2.0, 1.5
        col_w = self._col_widths(rows, n, CAP_H_HDR, CAP_H_BD, PAD_H)
        tw    = sum(col_w)
        if tw > config.CW:
            factor = config.CW / tw
            col_w  = [w * factor for w in col_w]
            tw     = sum(col_w)
        x0 = config.CX0
        for ri, row in enumerate(rows):
            is_hdr = (ri == 0)
            cap    = CAP_H_HDR if is_hdr else CAP_H_BD
            lh     = self.eng.line_h(cap)
            cell_lines: List[List[List[str]]] = []
            for ci, cell in enumerate(row):
                inner_w = max(1.0, col_w[ci] - 2 * PAD_H)
                wrapped = self.eng.wrap(cell.split(), inner_w, cap) if cell.strip() else []
                cell_lines.append(wrapped if wrapped else [[]])
            max_lines = max(len(wl) for wl in cell_lines)
            row_h     = max_lines * lh + PAD_V * 2
            if not self._fits(row_h):
                if ri == 0:
                    self._flush(self._font_name)
                else:
                    self._flush(self._font_name)
                    hdr_cap  = CAP_H_HDR
                    hdr_lh   = self.eng.line_h(hdr_cap)
                    hdr_lines: List[List[List[str]]] = []
                    for ci, cell in enumerate(rows[0]):
                        iw = max(1.0, col_w[ci] - 2 * PAD_H)
                        wr = self.eng.wrap(cell.split(), iw, hdr_cap) if cell.strip() else []
                        hdr_lines.append(wr if wr else [[]])
                    hdr_max  = max(len(wl) for wl in hdr_lines)
                    hdr_row_h = hdr_max * hdr_lh + PAD_V * 2
                    if self._fits(hdr_row_h):
                        yt = self._cy
                        yb = yt - hdr_row_h
                        self._add([Segment([(x0, yt), (x0 + tw, yt)])])
                        hcx = x0
                        for ci, hl in enumerate(hdr_lines):
                            iw = max(1.0, col_w[ci] - 2 * PAD_H)
                            for li, wl in enumerate(hl):
                                if not wl or not any(w.strip() for w in wl):
                                    continue
                                ty = yt - PAD_V - li * hdr_lh
                                if ty - hdr_cap >= yb + PAD_V * 0.5:
                                    self._add(self._segments_texto(
                                        " ".join(wl), hdr_cap,
                                        hcx + PAD_H, ty,
                                        align=aligns[ci], cell_w=iw,
                                    ))
                            hcx += col_w[ci]
                        self._add([Segment([(x0, yb), (x0 + tw, yb)])])
                        hcx = x0
                        for ci in range(n + 1):
                            self._add([Segment([(hcx, yt), (hcx, yb)])])
                            if ci < n:
                                hcx += col_w[ci]
                        y_sep = yb + 0.7
                        self._add([Segment([(x0, y_sep), (x0 + tw, y_sep)])])
                        self._advance(hdr_row_h)
            disponible = self._cy - config.CY0
            if row_h > disponible:
                print(f"[!] Fila de tabla más alta que la página "
                      f"({row_h:.1f} mm > {disponible:.1f} mm disponibles): "
                      f"se corta; el resto de la fila no se dibuja.")
                row_h = max(0.0, disponible)
            y_top = self._cy
            y_bot = y_top - row_h
            self._add([Segment([(x0, y_top), (x0 + tw, y_top)])])
            cx = x0
            for ci, wrapped_lines in enumerate(cell_lines):
                inner_w = max(1.0, col_w[ci] - 2 * PAD_H)
                for li, wl in enumerate(wrapped_lines):
                    if not wl or not any(w.strip() for w in wl):
                        continue
                    ty = y_top - PAD_V - li * lh
                    if ty - cap >= y_bot + PAD_V * 0.5:
                        self._add(self._segments_texto(
                            " ".join(wl), cap,
                            cx + PAD_H, ty,
                            align=aligns[ci], cell_w=inner_w,
                        ))
                cx += col_w[ci]
            self._add([Segment([(x0, y_bot), (x0 + tw, y_bot)])])
            cx = x0
            for ci in range(n + 1):
                self._add([Segment([(cx, y_top), (cx, y_bot)])])
                if ci < n:
                    cx += col_w[ci]
            if is_hdr:
                y_sep = y_bot + 0.7
                self._add([Segment([(x0, y_sep), (x0 + tw, y_sep)])])
            self._advance(row_h)
        self._advance(self.eng.line_h(CAP_H_BD) * 0.6)

    def _col_widths(self, rows, n, cap_h, cap_b, pad_h) -> List[float]:
        w = [10.0] * n
        for ri, row in enumerate(rows):
            cap = cap_h if ri == 0 else cap_b
            for ci, cell in enumerate(row):
                needed = self.eng.text_width(cell, cap) + 2 * pad_h
                if needed > w[ci]:
                    w[ci] = needed
        return w

    def _blank_field(self, height_mm: float):
        usable = config.CY1 - config.CY0
        if height_mm > usable:
            print(f"[!] BLANCO{height_mm:.0f} mayor que la página útil "
                  f"({usable:.0f} mm): se recorta a {usable:.0f} mm.")
            height_mm = usable
        if not self._fits(height_mm):
            self._flush(self._font_name)
        self._advance(height_mm)

    def run(self, blocks: List[Block], font_name: str) -> List:
        self._font_name = font_name
        self._planificar_altura(blocks)
        self._cy = self._cy_max
        for block in blocks:
            k = block.kind
            if k == "blank":
                try:
                    w = float(block.text)
                except (TypeError, ValueError):
                    w = 40.0
                self._blank_field(w)
            elif k == "spacer":
                gap = self.eng.line_h(config.CAP_H["body"]) * 0.45
                if self._fits(gap):
                    self._advance(gap)
            elif k in ("h1", "h2", "h3"):
                pre = self.eng.line_h(config.CAP_H[k]) * 0.4
                if self._fits(pre):
                    self._advance(pre)
                self._text_block(block.text, k)
                if k == "h1" and self._fits(4.0):
                    self._advance(4.0)
            elif k == "paragraph":
                self._text_block(block.text, "body")
            elif k == "list_item":
                self._text_block(block.text, "list", indent=2.0)
            elif k == "hrule":
                self._hrule()
            elif k == "plot" and block.plot_cfg:
                self._plot_block(block.plot_cfg)
            elif k == "coords" and block.fields:
                self._coords_block(block.fields)
            elif k == "table" and block.rows:
                pre = self.eng.line_h(config.CAP_H["body"]) * 0.5
                if self._fits(pre):
                    self._advance(pre)
                self._table(block.rows, block.aligns or [])
        if self._segs:
            self._flush(font_name)
        elif self._flush_count == 0:
            self._flush(font_name)
        if self._output_format == "pdf":
            pdf_bytes = self._pdf_canvas.getpdfdata() if self._pdf_canvas is not None else b""
            return [pdf_bytes]
        return self._pages


def lh_local(cap: float, eng: TextEngine) -> float:
    return eng.line_h(cap)