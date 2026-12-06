"""Motor de layout: flujo de bloques, paginación y _text_block. (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

import dataclasses
import io
from typing import Dict, List, Optional

from . import config
from .fields import field_to_segments
from .fonts import DEFAULT_FONT, TextEngine
from .latex import latex_to_segments, latex_width_mm, split_latex
from .model import Block, Segment
from .optimize import process_segments
from .plots import plot_to_segments
from .writers import GCodeWriter, PDFWriter, _HAS_REPORTLAB, _PDFCanvas, _PDF_MM


class Layout:
    def __init__(self, eng: TextEngine, merge_gap: float = config.DEFAULT_MERGE_GAP,
                 output_format: str = "gcode",
                 natural_inicio: Optional[float] = None,
                 natural_resto: Optional[float] = None,
                 bloques_cero: int = 0,
                 pdf_writer_cls=None,
                 pdf_writer_kwargs: Optional[Dict] = None):
        self.eng        = eng
        self.merge_gap  = merge_gap
        self._page_num  = 1
        self._cy        = config.CY1
        self._segs:  List[Segment] = []
        self._pages: List[str]     = []
        self._font_name: str        = DEFAULT_FONT   # se actualiza en run()

        # Jitter natural distinto por bloque (antes en run_realista.py, que
        # envolvía _text_block): si natural_inicio es None, no se toca el
        # jitter y el comportamiento es el del motor original.
        self._natural_inicio = natural_inicio
        self._natural_resto  = natural_resto
        if natural_inicio is not None:
            # _text_block muta eng.jitter.natural por bloque; sin esta
            # copia mutaría el HumanJitterConfig DEL LLAMADOR (o el
            # global HUMAN_JITTER si no pasó ninguno) — hallazgo Claude
            # §6, Bajo. La copia es solo para este Layout.
            self.eng.jitter = dataclasses.replace(self.eng.jitter)
        self._bloques_cero   = bloques_cero
        self._text_block_count = 0
        # Escritor de PDF (antes run_realista.py parcheaba PDFWriter.header
        # y .emit; ahora se inyecta la clase aquí, por defecto PDFWriter).
        self._pdf_writer_cls = pdf_writer_cls if pdf_writer_cls is not None else PDFWriter
        self._pdf_writer_kwargs = pdf_writer_kwargs or {}

        self._output_format = output_format if output_format in ("gcode", "pdf") else "gcode"
        if self._output_format == "pdf" and not _HAS_REPORTLAB:
            raise RuntimeError(
                "reportlab no está instalado — instala con: pip install reportlab"
            )
        self._flush_count = 0          # nº de páginas ya generadas (gcode o pdf)
        self._pdf_canvas  = None       # canvas compartido entre páginas (solo pdf)
        self._pdf_buf     = None       # buffer en memoria que respalda el canvas

    # ── control de página ─────────────────────────────────────────────────────
    def _flush(self, font_name: str):
        segs = process_segments(self._segs, self.merge_gap)

        if self._output_format == "pdf":
            if self._pdf_canvas is None:
                self._pdf_buf    = io.BytesIO()
                self._pdf_canvas = _PDFCanvas(
                    self._pdf_buf, pagesize=(config.AREA_W * _PDF_MM, config.AREA_H * _PDF_MM),
                )
            w = self._pdf_writer_cls(page=self._page_num, font_name=font_name,
                                     canvas=self._pdf_canvas, **self._pdf_writer_kwargs)
            w.header()
            w.emit(segs)
            w.footer()
            # No se llama a w.get(): el canvas es compartido y se serializa
            # una sola vez al final, en run().
        else:
            w = GCodeWriter(page=self._page_num, font_name=font_name)
            w.header()
            w.emit(segs)
            w.footer()
            self._pages.append(w.get())

        self._flush_count += 1
        self._segs     = []
        self._page_num += 1
        self._cy        = config.CY1   # CY1 ya refleja la orientación actual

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
        """
        Renderiza un bloque de texto con word-wrap, paginando automáticamente
        cuando una línea no cabe en la página actual.

        IMPORTANTE: el salto de página se hace AQUÍ DENTRO, y solo se sigue
        dibujando lo que falta. (Antes, esta función devolvía una señal para
        que el llamador hiciera flush() y volviera a llamarla con el texto
        COMPLETO desde cero — eso duplicaba en la página nueva las líneas
        que ya se habían dibujado correctamente en la página vieja.)
        """
        # Jitter natural distinto por bloque (opción nativa; antes lo hacía
        # run_realista.py envolviendo este método): los primeros
        # `bloques_cero` bloques usan natural_inicio y el resto natural_resto.
        if self._natural_inicio is not None:
            self._text_block_count += 1
            self.eng.jitter.natural = (self._natural_inicio
                                       if self._text_block_count <= self._bloques_cero
                                       else self._natural_resto)
        cap = config.CAP_H[style]
        lh  = self.eng.line_h(cap)

        # Detectar si hay LaTeX en el texto
        fragments = split_latex(text)
        has_latex = any(is_lat for _, is_lat in fragments)

        if not has_latex:
            # Camino rápido sin LaTeX (igual que antes)
            lines = self.eng.wrap(text.split(), config.CW - indent, cap)
            for line_words in lines:
                if not self._fits(lh):
                    self._flush(self._font_name)
                self._add(self.eng.segments(" ".join(line_words), cap, config.CX0 + indent, self._cy))
                self._advance(lh)
            return

        # Con LaTeX: recorrer fragmentos de izquierda a derecha
        # Por simplicidad, renderizamos en una sola línea (sin word-wrap entre LaTeX)
        if not self._fits(lh):
            self._flush(self._font_name)

        cur_x = config.CX0 + indent
        y     = self._cy

        for frag, is_lat in fragments:
            frag = frag.strip()
            if not frag:
                continue
            if is_lat:
                # Expresión de bloque ($$...$$) — centrada en nueva línea
                if frag.startswith("$$"):
                    if cur_x > config.CX0 + indent:
                        self._advance(lh)
                        cur_x = config.CX0 + indent
                        y     = self._cy
                    if not self._fits(lh * 1.8):
                        self._flush(self._font_name)
                        cur_x = config.CX0 + indent
                        y     = self._cy
                    expr_segs = latex_to_segments(frag, cap * 1.6, config.CX0, self._cy - lh * 1.8)
                    self._add(expr_segs)
                    self._advance(lh * 2.0)
                    cur_x = config.CX0 + indent
                    y     = self._cy
                else:
                    # Inline $...$
                    expr_segs = latex_to_segments(frag, cap, cur_x, y - cap)
                    w = latex_width_mm(frag, cap)
                    self._add(expr_segs)
                    cur_x += w + self.eng.space_w(cap)
            else:
                # Texto normal: word por word
                for word in frag.split():
                    w = self.eng.text_width(word, cap)
                    if cur_x + w > config.CX1 and cur_x > config.CX0 + indent:
                        self._advance(lh)
                        cur_x = config.CX0 + indent
                        y     = self._cy
                        if not self._fits(lh):
                            self._flush(self._font_name)
                            cur_x = config.CX0 + indent
                            y     = self._cy
                    self._add(self.eng.segments(word, cap, cur_x, y))
                    cur_x += w + self.eng.space_w(cap)

        self._advance(lh)

    def _plot_block(self, cfg: dict):
        """Renderiza una gráfica y la inserta en el flujo del documento."""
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
            return  # No cabe: saltar (simplificado; podría flush)

        y_base = self._cy - h_mm  # esquina inferior de la gráfica

        # Obtener segmentos de la gráfica (relativ a 0,0). Una gráfica
        # que falla no debe perder el documento entero (hallazgo Claude
        # §6, Medio): se avisa y se sigue con el resto de bloques.
        try:
            raw_segs = plot_to_segments(cfg)
        except Exception as exc:
            print(f"[!] Gráfica descartada ({exc}); se sigue con el resto del documento.")
            return

        # Desplazar al origen actual
        ox = config.CX0
        oy = y_base

        displaced: List[Segment] = []
        for seg in raw_segs:
            pts = [(config._clamp(ox + px, 0, config.AREA_W), config._clamp(oy + py, 0, config.AREA_H))
                   for px, py in seg.pts]
            if len(pts) >= 2:
                displaced.append(Segment(pts))
        self._add(displaced)

        # Título encima
        if title_txt:
            cap = config.CAP_H["body"]
            tw  = self.eng.text_width(title_txt, cap)
            tx  = config.CX0 + (w_mm - tw) / 2
            self._add(self.eng.segments(title_txt, cap, max(config.CX0, tx), self._cy))

        self._advance(h_mm)

        # Etiqueta X debajo
        if xlabel:
            cap = config.CAP_H["body"] * 0.85
            tw  = self.eng.text_width(xlabel, cap)
            tx  = config.CX0 + (w_mm - tw) / 2
            self._add(self.eng.segments(xlabel, cap, max(config.CX0, tx), self._cy))
            self._advance(self.eng.line_h(cap))

        self._advance(self.eng.line_h(config.CAP_H["body"]) * 0.5)

    def _coords_block(self, fields: List[dict]):
        """
        Renderiza un bloque ```coords```/```form```: cada campo se traza en
        su posición EXACTA (x, y, en mm absolutos de página), SIN tocar el
        cursor de flujo (self._cy) ni provocar un salto de página. Esto es
        intencional: estos campos representan datos que van sobre líneas
        concretas de un formulario ya impreso, no contenido que fluye junto
        al resto del documento.
        """
        for i, f in enumerate(fields, 1):
            try:
                self._add(field_to_segments(self.eng, f))
            except ValueError as exc:
                # M8: el error identifica el nº de campo dentro del bloque.
                raise ValueError(f"bloque coords, campo nº {i}: {exc}") from exc

    def _hrule(self):
        if not self._fits(4.0):
            return
        y = self._cy - 2.0
        self._add([Segment([(config.CX0, y), (config.CX1, y)])])
        self._advance(4.0)

    def _table(self, rows: List[List[str]], aligns: List[str]):
        """
        Renderiza una tabla Markdown como G-code.

        Correcciones respecto a la versión anterior:
        • Altura de fila DINÁMICA: se calcula según cuántas líneas necesita
          la celda con más contenido, por lo que nunca se encima texto.
        • Escalado EXACTO de columnas: el total siempre es ≤ CW; no se usa
          max(10.0) que podía volver a causar desborde.
        • Si una fila no cabe en la página actual se hace flush y se continúa
          en la página siguiente (excepto para tablas que excedan toda la
          altura disponible, caso en que se corta).
        """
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

        # ── Escalar columnas para que quepan exactamente en CW ────────────────
        if tw > config.CW:
            factor = config.CW / tw          # factor proporcional, siempre < 1
            col_w  = [w * factor for w in col_w]
            tw     = sum(col_w)       # ≈ CW (diferencias de punto flotante)

        x0 = config.CX0

        for ri, row in enumerate(rows):
            is_hdr = (ri == 0)
            cap    = CAP_H_HDR if is_hdr else CAP_H_BD
            lh     = self.eng.line_h(cap)

            # ── Pre-calcular líneas de cada celda para obtener altura real ────
            cell_lines: List[List[List[str]]] = []
            for ci, cell in enumerate(row):
                inner_w = max(1.0, col_w[ci] - 2 * PAD_H)
                wrapped = self.eng.wrap(cell.split(), inner_w, cap) if cell.strip() else []
                cell_lines.append(wrapped if wrapped else [[]])

            max_lines = max(len(wl) for wl in cell_lines)
            row_h     = max_lines * lh + PAD_V * 2

            # ── Salto de página si la fila no cabe ────────────────────────────
            if not self._fits(row_h):
                if ri == 0:
                    # Cabecera no cabe: volcar página actual y reiniciar
                    self._flush(self._font_name)
                else:
                    # Fila de datos no cabe: continuar en nueva página
                    self._flush(self._font_name)
                    # Re-dibujar cabecera en la nueva página antes de esta fila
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
                                    self._add(self.eng.segments(
                                        " ".join(wl), hdr_cap,
                                        hcx + PAD_H, ty,
                                        align=aligns[ci],
                                        cell_w=iw,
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

            # ── Dibujar fila ──────────────────────────────────────────────────
            # N3: si la fila sigue siendo más alta que la página útil
            # tras el flush, el original la dibujaba igualmente con y_bot
            # por debajo de CY0 (tinta fuera del margen). Aquí se corta
            # a la altura disponible en la página actual (tras el flush
            # y el posible re-dibujo de la cabecera) con aviso; las
            # líneas de celda que no caben ya se omiten por el guarda
            # ty-cap >= y_bot + PAD_V*0.5.
            disponible = self._cy - config.CY0
            if row_h > disponible:
                print(f"[!] Fila de tabla más alta que la página "
                      f"({row_h:.1f} mm > {disponible:.1f} mm disponibles): "
                      f"se corta; el resto de la fila no se dibuja.")
                row_h = max(0.0, disponible)
            y_top = self._cy
            y_bot = y_top - row_h

            # Línea horizontal superior
            self._add([Segment([(x0, y_top), (x0 + tw, y_top)])])

            # Texto de celdas — una línea por iteración con ty correcto
            cx = x0
            for ci, wrapped_lines in enumerate(cell_lines):
                inner_w = max(1.0, col_w[ci] - 2 * PAD_H)
                for li, wl in enumerate(wrapped_lines):
                    if not wl or not any(w.strip() for w in wl):
                        continue
                    ty = y_top - PAD_V - li * lh
                    # Solo dibujar si el texto cabe dentro del borde inferior
                    if ty - cap >= y_bot + PAD_V * 0.5:
                        self._add(self.eng.segments(
                            " ".join(wl), cap,
                            cx + PAD_H, ty,
                            align=aligns[ci],
                            cell_w=inner_w,
                        ))
                cx += col_w[ci]

            # Línea horizontal inferior
            self._add([Segment([(x0, y_bot), (x0 + tw, y_bot)])])

            # Líneas verticales
            cx = x0
            for ci in range(n + 1):
                self._add([Segment([(cx, y_top), (cx, y_bot)])])
                if ci < n:
                    cx += col_w[ci]

            # Doble línea bajo cabecera
            if is_hdr:
                y_sep = y_bot + 0.7
                self._add([Segment([(x0, y_sep), (x0 + tw, y_sep)])])

            self._advance(row_h)

        self._advance(self.eng.line_h(CAP_H_BD) * 0.6)

    def _col_widths(self, rows, n, cap_h, cap_b, pad_h) -> List[float]:
        """
        Calcula el ancho natural mínimo de cada columna.
        El mínimo base es 10 mm (dos PAD_H + algo de contenido).
        La escala a CW se aplica en _table(), no aquí.
        """
        w = [10.0] * n
        for ri, row in enumerate(rows):
            cap = cap_h if ri == 0 else cap_b
            for ci, cell in enumerate(row):
                needed = self.eng.text_width(cell, cap) + 2 * pad_h
                if needed > w[ci]:
                    w[ci] = needed
        return w

    def _blank_field(self, height_mm: float):
        """Reserva `height_mm` de espacio realmente en blanco (sin trazo alguno),
        para que la fórmula se rellene a mano después. Si no cabe en lo que
        queda de página, salta de página primero (igual que _text_block con
        una línea de texto). Un BLANCO mayor que la altura útil de la página
        se recorta a esa altura con aviso (hallazgo Claude §6, Medio):
        sin recorte, BLANCO500 generaba 3 páginas, dos vacías."""
        usable = config.CY1 - config.CY0
        if height_mm > usable:
            print(f"[!] BLANCO{height_mm:.0f} mayor que la página útil "
                  f"({usable:.0f} mm): se recorta a {usable:.0f} mm.")
            height_mm = usable
        if not self._fits(height_mm):
            self._flush(self._font_name)
        self._advance(height_mm)

    # ── punto de entrada ──────────────────────────────────────────────────────
    def run(self, blocks: List[Block], font_name: str) -> List:
        """
        Ejecuta el layout completo sobre los bloques ya parseados.

        Devuelve una lista de páginas:
          - output_format="gcode" → List[str]: una cadena G-code por página
            (comportamiento original, sin cambios).
          - output_format="pdf"   → List[bytes] de UN solo elemento: el PDF
            completo (multi-página) ya serializado.
        """
        self._font_name = font_name   # necesario para flush dentro de _table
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
                if k == "h1":
                    self._hrule()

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
