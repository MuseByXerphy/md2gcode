"""Interfaz gráfica con tkinter (vista previa desde G-code). (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

import sys
from typing import Dict, List, Tuple

try:
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    _HAS_TK = True
except ImportError:
    tk = None
    _HAS_TK = False

from . import config
from .api import _pen_events, convert, parse_gcode_strokes, render_pages
from .config import _configure_page, set_cap_heights, set_line_gap_ratio, set_page_margins
from .fonts import DEFAULT_FONT, FONTS
from .jitter import HumanJitterConfig


SAMPLE_MD = """\
# Título H1 de ejemplo

## Subtítulo H2

### Sección H3

Este es un párrafo de cuerpo de texto (body). Sirve para comprobar cómo \
se ajusta el tamaño de letra y el espaciado entre líneas cuando el \
contenido es más largo que una sola línea y necesita partirse en varias.

- Primer elemento de la lista
- Segundo elemento, un poco más largo que el anterior
1. Elemento numerado uno
2. Elemento numerado dos

| Columna A | Columna B |
|-----------|-----------|
| dato 1    | dato 2    |
| dato 3    | dato 4    |

---

Línea final de texto tras el separador horizontal.
"""


class _NumericVar:
    """
    Envuelve un tk.StringVar para campos numéricos del formulario.
    Si el usuario deja el campo vacío o escribe algo no numérico, get()
    devuelve un valor por defecto en lugar de lanzar una excepción, para
    que la vista previa nunca se rompa mientras se está escribiendo.
    """
    def __init__(self, master, value: float):
        self.var = tk.StringVar(master=master, value=str(value))

    def get(self, default: float = 0.0) -> float:
        try:
            return float(self.var.get())
        except (ValueError, TypeError):
            return default

    def set(self, value: float) -> None:
        self.var.set(str(value))


class Md2GCodeGUI(tk.Tk if _HAS_TK else object):
    """Ventana principal: panel de parámetros a la izquierda + vista previa
    a la derecha, dibujada a escala real (mm) del área de trabajo."""

    PREVIEW_PAD = 18  # px de margen alrededor de la hoja dentro del canvas

    def __init__(self):
        super().__init__()
        self.title("md2gcode — parámetros y vista previa")
        self.geometry("1180x760")
        self.minsize(980, 600)

        self._last_strokes: List[List[Tuple[float, float]]] = []
        self._last_area:    Tuple[float, float] = (config.AREA_W, config.AREA_H)
        self._last_box:     Tuple[float, float, float, float] = (config.CX0, config.CX1, config.CY0, config.CY1)

        self._build_vars()
        self._build_widgets()
        self.after(150, self.update_preview)

    # ── variables ────────────────────────────────────────────────────────
    def _build_vars(self):
        self.var_font        = tk.StringVar(master=self, value=DEFAULT_FONT)
        self.var_orientation = tk.StringVar(master=self, value="portrait")

        self.cap_vars: Dict[str, _NumericVar] = {
            key: _NumericVar(self, config.CAP_H[key]) for key in config.CAP_H
        }
        self.var_line_gap = _NumericVar(self, config.LINE_GAP_RATIO)

        self.margin_vars: Dict[str, _NumericVar] = {
            "left":   _NumericVar(self, config.MARGIN_L),
            "right":  _NumericVar(self, config.MARGIN_R),
            "top":    _NumericVar(self, config.MARGIN_T),
            "bottom": _NumericVar(self, config.MARGIN_B),
        }

        self.var_merge_gap = _NumericVar(self, config.DEFAULT_MERGE_GAP)

        self.var_jitter_enabled = tk.BooleanVar(master=self, value=False)
        jc = HumanJitterConfig()
        self.jitter_vars: Dict[str, _NumericVar] = {
            "jitter_amp":     _NumericVar(self, jc.jitter_amp),
            "jitter_freq":    _NumericVar(self, jc.jitter_freq),
            "baseline_amp":   _NumericVar(self, jc.baseline_amp),
            "slant_jitter":   _NumericVar(self, jc.slant_jitter),
            "size_jitter":    _NumericVar(self, jc.size_jitter),
            "overshoot_amp":  _NumericVar(self, jc.overshoot_amp),
            "pressure_drift": _NumericVar(self, jc.pressure_drift),
        }
        self.var_jitter_seed = tk.StringVar(master=self, value="42")

        # B4: la GUI no exponía --font-path, --blank ni salida PDF.
        self.var_font_path = tk.StringVar(master=self, value="")
        self.var_blank = tk.BooleanVar(master=self, value=False)
        self.var_output_format = tk.StringVar(master=self, value="gcode")

        self.var_status = tk.StringVar(master=self, value="Listo.")

    # ── construcción de widgets ─────────────────────────────────────────
    def _add_numeric_row(self, parent, row: int, label_text: str,
                          numvar: "_NumericVar", width: int = 8):
        ttk.Label(parent, text=label_text).grid(
            row=row, column=0, sticky="w", padx=(8, 4), pady=3)
        entry = ttk.Entry(parent, textvariable=numvar.var, width=width)
        entry.grid(row=row, column=1, sticky="w", padx=(0, 8), pady=3)
        entry.bind("<Return>",   lambda e: self.update_preview())
        entry.bind("<FocusOut>", lambda e: self.update_preview())
        return entry

    def _build_widgets(self):
        paned = ttk.PanedWindow(self, orient="horizontal")
        paned.pack(fill="both", expand=True)

        left  = ttk.Frame(paned, padding=8)
        right = ttk.Frame(paned, padding=8)
        paned.add(left,  weight=0)
        paned.add(right, weight=1)

        notebook = ttk.Notebook(left)
        notebook.pack(fill="both", expand=True)

        tab_text = ttk.Frame(notebook, padding=10)
        tab_page = ttk.Frame(notebook, padding=10)
        tab_adv  = ttk.Frame(notebook, padding=10)
        notebook.add(tab_text, text="Texto y fuente")
        notebook.add(tab_page, text="Página")
        notebook.add(tab_adv,  text="Avanzado")

        # ── Tab 1: Texto y fuente ───────────────────────────────────────
        ttk.Label(tab_text, text="Tipografía:").grid(
            row=0, column=0, sticky="w", padx=(8, 4), pady=(0, 6))
        font_combo = ttk.Combobox(
            tab_text, textvariable=self.var_font, state="readonly",
            values=list(FONTS.keys()), width=16)
        font_combo.grid(row=0, column=1, sticky="w", pady=(0, 6))
        font_combo.bind("<<ComboboxSelected>>", lambda e: self.update_preview())

        ttk.Separator(tab_text, orient="horizontal").grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=6)
        ttk.Label(tab_text, text="Altura de cada tipo de texto (mm):",
                  font=("", 9, "bold")).grid(row=2, column=0, columnspan=2,
                                              sticky="w", padx=8)

        order = ["h1", "h2", "h3", "body", "list", "tbl_h", "tbl_b"]
        r = 3
        for key in order:
            self._add_numeric_row(tab_text, r, config.CAP_H_LABELS[key], self.cap_vars[key])
            r += 1

        ttk.Separator(tab_text, orient="horizontal").grid(
            row=r, column=0, columnspan=2, sticky="ew", pady=6)
        r += 1
        self._add_numeric_row(tab_text, r, "Espaciado entre líneas (factor)",
                               self.var_line_gap)

        # ── Tab 2: Página ───────────────────────────────────────────────
        ttk.Label(tab_page, text="Orientación:").grid(
            row=0, column=0, sticky="w", padx=8, pady=(0, 6))
        orient_frame = ttk.Frame(tab_page)
        orient_frame.grid(row=0, column=1, sticky="w")
        ttk.Radiobutton(orient_frame, text="Portrait (175×210 mm)", value="portrait",
                         variable=self.var_orientation,
                         command=self.update_preview).pack(anchor="w")
        ttk.Radiobutton(orient_frame, text="Landscape (210×175 mm)", value="landscape",
                         variable=self.var_orientation,
                         command=self.update_preview).pack(anchor="w")

        ttk.Separator(tab_page, orient="horizontal").grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=6)
        ttk.Label(tab_page, text="Márgenes (mm):", font=("", 9, "bold")).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=8)
        self._add_numeric_row(tab_page, 3, "Izquierdo", self.margin_vars["left"])
        self._add_numeric_row(tab_page, 4, "Derecho",   self.margin_vars["right"])
        self._add_numeric_row(tab_page, 5, "Superior",  self.margin_vars["top"])
        self._add_numeric_row(tab_page, 6, "Inferior",  self.margin_vars["bottom"])

        # ── Tab 3: Avanzado ─────────────────────────────────────────────
        self._add_numeric_row(tab_adv, 0, "Fusión de trazos (mm)", self.var_merge_gap)
        ttk.Separator(tab_adv, orient="horizontal").grid(
            row=1, column=0, columnspan=2, sticky="ew", pady=6)
        ttk.Checkbutton(tab_adv, text="Variación humana del trazo (jitter)",
                         variable=self.var_jitter_enabled,
                         command=self.update_preview).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=8, pady=(0, 4))
        self._add_numeric_row(tab_adv, 3, "Amplitud temblor (mm)",
                               self.jitter_vars["jitter_amp"])
        self._add_numeric_row(tab_adv, 4, "Frecuencia temblor (0–1)",
                               self.jitter_vars["jitter_freq"])
        self._add_numeric_row(tab_adv, 5, "Var. línea base (mm)",
                               self.jitter_vars["baseline_amp"])
        self._add_numeric_row(tab_adv, 6, "Var. inclinación (°)",
                               self.jitter_vars["slant_jitter"])
        self._add_numeric_row(tab_adv, 7, "Var. tamaño (0–1)",
                               self.jitter_vars["size_jitter"])
        self._add_numeric_row(tab_adv, 8, "Sobre-trazo (mm)",
                               self.jitter_vars["overshoot_amp"])
        self._add_numeric_row(tab_adv, 9, "Deriva de presión (mm)",
                               self.jitter_vars["pressure_drift"])
        ttk.Label(tab_adv, text="Semilla (vacío = aleatorio)").grid(
            row=10, column=0, sticky="w", padx=8, pady=3)
        seed_entry = ttk.Entry(tab_adv, textvariable=self.var_jitter_seed, width=8)
        seed_entry.grid(row=10, column=1, sticky="w", pady=3)
        seed_entry.bind("<Return>",   lambda e: self.update_preview())
        seed_entry.bind("<FocusOut>", lambda e: self.update_preview())

        # ── B4: --font-path, --blank y salida PDF (antes solo en CLI) ─────
        ttk.Separator(tab_adv, orient="horizontal").grid(
            row=11, column=0, columnspan=2, sticky="ew", pady=6)
        ttk.Label(tab_adv, text="Ruta fuente JSON").grid(
            row=12, column=0, sticky="w", padx=8, pady=3)
        font_path_entry = ttk.Entry(tab_adv, textvariable=self.var_font_path, width=24)
        font_path_entry.grid(row=12, column=1, sticky="w", pady=3)
        font_path_entry.bind("<Return>",   lambda e: self.update_preview())
        font_path_entry.bind("<FocusOut>", lambda e: self.update_preview())
        ttk.Checkbutton(tab_adv, text="BLANCOnn como espacio vacío (--blank)",
                         variable=self.var_blank,
                         command=self.update_preview).grid(
            row=13, column=0, columnspan=2, sticky="w", padx=8, pady=3)
        ttk.Label(tab_adv, text="Salida al convertir:").grid(
            row=14, column=0, sticky="w", padx=8, pady=3)
        fmt_frame = ttk.Frame(tab_adv)
        fmt_frame.grid(row=14, column=1, sticky="w")
        ttk.Radiobutton(fmt_frame, text="G-code", value="gcode",
                         variable=self.var_output_format).pack(anchor="w")
        ttk.Radiobutton(fmt_frame, text="PDF", value="pdf",
                         variable=self.var_output_format).pack(anchor="w")

        # ── botones del panel izquierdo ─────────────────────────────────
        btns = ttk.Frame(left)
        btns.pack(fill="x", pady=(10, 0))
        ttk.Button(btns, text="Actualizar vista previa",
                   command=self.update_preview).pack(fill="x", pady=2)
        ttk.Button(btns, text="Restablecer valores por defecto",
                   command=self.reset_defaults).pack(fill="x", pady=2)
        ttk.Button(btns, text="Convertir archivo .md…",
                   command=self.convert_file).pack(fill="x", pady=(10, 2))

        # ── panel derecho: vista previa ─────────────────────────────────
        ttk.Label(right, text="Vista previa (H1 · H2 · H3 · párrafo · lista · tabla):",
                  font=("", 9, "bold")).pack(anchor="w")
        self.canvas = tk.Canvas(right, background="#d9d9d9", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True, pady=(4, 4))
        self.canvas.bind("<Configure>", lambda e: self._redraw_canvas())

        ttk.Label(right, textvariable=self.var_status, anchor="w",
                  relief="sunken").pack(fill="x")

    # ── lógica de parámetros ────────────────────────────────────────────
    def _apply_params(self):
        """Vuelca los valores de la GUI a los globales que usa el motor de
        layout (mismo mecanismo que usaría una llamada por línea de
        comandos, solo que editable en vivo)."""
        _configure_page(self.var_orientation.get())
        set_page_margins(
            left=self.margin_vars["left"].get(0.0),
            right=self.margin_vars["right"].get(0.0),
            top=self.margin_vars["top"].get(0.0),
            bottom=self.margin_vars["bottom"].get(0.0),
        )
        cap_values = {k: v.get(config.DEFAULT_CAP_H[k]) for k, v in self.cap_vars.items()}
        set_cap_heights(cap_values)
        set_line_gap_ratio(self.var_line_gap.get(config.DEFAULT_LINE_GAP_RATIO))

    def _build_jitter_cfg(self) -> HumanJitterConfig:
        seed_txt = self.var_jitter_seed.get().strip()
        seed = int(seed_txt) if seed_txt.lstrip("-").isdigit() else None
        return HumanJitterConfig(
            enabled        = self.var_jitter_enabled.get(),
            seed           = seed,
            jitter_amp     = self.jitter_vars["jitter_amp"].get(),
            jitter_freq    = self.jitter_vars["jitter_freq"].get(),
            baseline_amp   = self.jitter_vars["baseline_amp"].get(),
            slant_jitter   = self.jitter_vars["slant_jitter"].get(),
            size_jitter    = self.jitter_vars["size_jitter"].get(),
            overshoot_amp  = self.jitter_vars["overshoot_amp"].get(),
            pressure_drift = self.jitter_vars["pressure_drift"].get(),
        )

    # ── vista previa ─────────────────────────────────────────────────────
    def update_preview(self):
        try:
            self._apply_params()
            jitter_cfg = self._build_jitter_cfg()
            pages = render_pages(
                SAMPLE_MD,
                font_key     = self.var_font.get(),
                merge_gap    = self.var_merge_gap.get(config.DEFAULT_MERGE_GAP),
                orientation  = self.var_orientation.get(),
                human_jitter = jitter_cfg,
                font_path    = self.var_font_path.get().strip() or None,
                blank_blocks = self.var_blank.get(),
            )
        except Exception as exc:
            self.var_status.set(f"Error al generar la vista previa: {exc}")
            return

        gcode   = pages[0] if pages else ""
        strokes = parse_gcode_strokes(gcode)

        self._last_strokes = strokes
        self._last_area    = (config.AREA_W, config.AREA_H)
        self._last_box     = (config.CX0, config.CX1, config.CY0, config.CY1)
        self._redraw_canvas()

        downs, moves = _pen_events(gcode)
        extra = f"   (+{len(pages) - 1} página(s) más)" if len(pages) > 1 else ""
        self.var_status.set(
            f"Fuente: {self.var_font.get()}   |   Página: {config.AREA_W:.0f}×{config.AREA_H:.0f} mm   |   "
            f"Trazos: {len(strokes)}   |   Bajadas de pluma: {downs}   |   "
            f"Movimientos: {moves}{extra}"
        )

    def _redraw_canvas(self):
        """Redibuja el canvas con los últimos trazos calculados, adaptando
        la escala al tamaño actual de la ventana (sin recalcular layout)."""
        cv = self.canvas
        cv.delete("all")

        cw = cv.winfo_width()  or 600
        ch = cv.winfo_height() or 700
        area_w, area_h = self._last_area
        cx0, cx1, cy0, cy1 = self._last_box
        pad = self.PREVIEW_PAD

        avail_w = max(cw - 2 * pad, 50)
        avail_h = max(ch - 2 * pad, 50)
        scale = max(min(avail_w / area_w, avail_h / area_h), 0.1)

        ox = (cw - area_w * scale) / 2
        oy = (ch - area_h * scale) / 2

        def to_px(x_mm: float, y_mm: float) -> Tuple[float, float]:
            return ox + x_mm * scale, oy + (area_h - y_mm) * scale

        # hoja de papel
        x0, y0 = to_px(0.0, area_h)
        x1, y1 = to_px(area_w, 0.0)
        cv.create_rectangle(x0, y0, x1, y1, fill="white", outline="#999999")

        # rejilla de referencia cada 20 mm
        gx = 20.0
        x = gx
        while x < area_w:
            px0, py0 = to_px(x, area_h)
            px1, py1 = to_px(x, 0.0)
            cv.create_line(px0, py0, px1, py1, fill="#eeeeee")
            x += gx
        y = gx
        while y < area_h:
            px0, py0 = to_px(0.0, y)
            px1, py1 = to_px(area_w, y)
            cv.create_line(px0, py0, px1, py1, fill="#eeeeee")
            y += gx

        # área útil (dentro de márgenes), si hay margen visible
        if (cx0, cx1, cy0, cy1) != (0.0, area_w, 0.0, area_h):
            mx0, my0 = to_px(cx0, cy1)
            mx1, my1 = to_px(cx1, cy0)
            cv.create_rectangle(mx0, my0, mx1, my1, outline="#bbbbbb", dash=(4, 2))

        # trazos del documento de ejemplo
        for stroke in self._last_strokes:
            if len(stroke) < 2:
                continue
            flat: List[float] = []
            for x_mm, y_mm in stroke:
                px, py = to_px(x_mm, y_mm)
                flat.extend((px, py))
            cv.create_line(*flat, fill="#1a1a1a", width=1.3,
                            capstyle="round", joinstyle="round")

        cv.create_text(cw - pad, ch - pad, anchor="se",
                        text=f"{area_w:.0f}×{area_h:.0f} mm   ·   {scale:.2f} px/mm",
                        fill="#888888", font=("", 8))

    # ── acciones ─────────────────────────────────────────────────────────
    def reset_defaults(self):
        for k, v in self.cap_vars.items():
            v.set(config.DEFAULT_CAP_H[k])
        self.var_line_gap.set(config.DEFAULT_LINE_GAP_RATIO)
        self.var_font.set(DEFAULT_FONT)
        self.var_orientation.set("portrait")
        for k, v in self.margin_vars.items():
            v.set(config.DEFAULT_MARGINS[k])
        self.var_merge_gap.set(config.DEFAULT_MERGE_GAP)
        self.var_jitter_enabled.set(False)
        jc_defaults = HumanJitterConfig()
        for k, v in self.jitter_vars.items():
            v.set(getattr(jc_defaults, k))
        self.var_jitter_seed.set("42")
        self.var_font_path.set("")
        self.var_blank.set(False)
        self.var_output_format.set("gcode")
        self.update_preview()

    def convert_file(self):
        path = filedialog.askopenfilename(
            title="Selecciona un archivo Markdown (.md)",
            filetypes=[("Markdown", "*.md *.markdown"), ("Todos los archivos", "*.*")],
        )
        if not path:
            return

        out_dir = filedialog.askdirectory(
            title="Carpeta de salida (cancelar = carpeta 'gcode' junto al .md)"
        )

        try:
            self._apply_params()
            jitter_cfg = self._build_jitter_cfg()
            produced = convert(
                md_path      = path,
                font_key     = self.var_font.get(),
                output_dir   = out_dir if out_dir else "gcode",
                merge_gap    = self.var_merge_gap.get(config.DEFAULT_MERGE_GAP),
                orientation  = self.var_orientation.get(),
                human_jitter = jitter_cfg,
                font_path    = self.var_font_path.get().strip() or None,
                blank_blocks = self.var_blank.get(),
                output_format = self.var_output_format.get(),
                verbose      = False,
            )
        except Exception as exc:
            messagebox.showerror("Error al convertir", str(exc))
            return

        nombres = "\n".join(p.name for p in produced)
        messagebox.showinfo(
            "Conversión completa",
            f"Se generaron {len(produced)} archivo(s) "
            f"({self.var_output_format.get()}) en:\n"
            f"{produced[0].parent}\n\n{nombres}",
        )
        self.update_preview()


def launch_gui():
    if not _HAS_TK:
        print("[!] tkinter no está disponible en este Python.")
        print("    Instálalo, por ejemplo en Debian/Ubuntu:  sudo apt install python3-tk")
        sys.exit(1)
    app = Md2GCodeGUI()
    app.mainloop()
