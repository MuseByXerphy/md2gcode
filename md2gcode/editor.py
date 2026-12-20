"""md2gcode.editor — editor mínimo (cargar documento, parámetros, generar PDF).

Solo stdlib. NO importa tkinter a nivel de módulo: la UI se construye
dentro de main() con import perezoso. La lógica (Params, load_document,
render_pdf) es importable y testeable sin ventana ni display.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

PT_PER_MM = 72.0 / 25.4


@dataclass(frozen=True)
class Params:
    page_width_mm: float = 210.0
    page_height_mm: float = 297.0
    margin_mm: float = 20.0
    font_size_pt: float = 11.0
    line_height: float = 1.35

    def __post_init__(self) -> None:
        if not (50.0 <= self.page_width_mm <= 2000.0):
            raise ValueError("page_width_mm debe estar entre 50 y 2000 mm")
        if not (50.0 <= self.page_height_mm <= 2000.0):
            raise ValueError("page_height_mm debe estar entre 50 y 2000 mm")
        if self.margin_mm < 0:
            raise ValueError("margin_mm no puede ser negativo")
        if self.page_width_mm <= 2 * self.margin_mm or self.page_height_mm <= 2 * self.margin_mm:
            raise ValueError("márgenes demasiado grandes para la página")
        if not (6.0 <= self.font_size_pt <= 72.0):
            raise ValueError("font_size_pt debe estar entre 6 y 72")
        if not (1.0 <= self.line_height <= 3.0):
            raise ValueError("line_height debe estar entre 1.0 y 3.0")


def load_document(path: str | os.PathLike[str]) -> str:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"Documento no encontrado: {p}")
    if not p.is_file():
        raise IsADirectoryError(f"No es un archivo: {p}")
    try:
        return p.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError(f"El documento no es UTF-8 válido: {p} ({exc})") from exc


def _encode_winansi(text: str) -> bytes:
    """Codifica a bytes compatibles con WinAnsiEncoding; '?' si no es representable."""
    out = bytearray()
    for ch in text:
        try:
            out += ch.encode("latin-1")
        except UnicodeEncodeError:
            out += b"?"
    return bytes(out)


def _escape_pdf_string(data: bytes) -> bytes:
    return (data.replace(b"\\", b"\\\\")
                .replace(b"(", b"\\(")
                .replace(b")", b"\\)"))


def wrap_lines(text: str, max_chars: int) -> list[str]:
    if max_chars < 1:
        raise ValueError("max_chars debe ser >= 1")
    result: list[str] = []
    for raw in text.splitlines():
        if raw == "":
            result.append("")
            continue
        remaining = raw
        while len(remaining) > max_chars:
            cut = remaining.rfind(" ", 0, max_chars + 1)
            if cut <= 0:
                cut = max_chars
            result.append(remaining[:cut].rstrip())
            remaining = remaining[cut:].lstrip()
        result.append(remaining)
    if not result:
        result.append("")
    return result


def paginate(lines: list[str], lines_per_page: int) -> list[list[str]]:
    if lines_per_page < 1:
        raise ValueError("lines_per_page debe ser >= 1")
    if not lines:
        return [[]]
    return [lines[i:i + lines_per_page] for i in range(0, len(lines), lines_per_page)]


def _build_pdf(pages: list[list[str]], params: Params) -> bytes:
    width_pt = params.page_width_mm * PT_PER_MM
    height_pt = params.page_height_mm * PT_PER_MM
    margin_pt = params.margin_mm * PT_PER_MM
    font_size = params.font_size_pt
    leading = font_size * params.line_height

    n = len(pages)
    page_ids = [4 + 2 * i for i in range(n)]
    content_ids = [5 + 2 * i for i in range(n)]

    contents: list[bytes] = []
    for page_lines in pages:
        cmds = [f"BT /F1 {font_size:.2f} Tf".encode()]
        x = margin_pt
        y = height_pt - margin_pt - font_size
        for line in page_lines:
            esc = _escape_pdf_string(_encode_winansi(line))
            cmds.append(f"1 0 0 1 {x:.2f} {y:.2f} Tm".encode() + b" (" + esc + b") Tj")
            y -= leading
        cmds.append(b"ET")
        contents.append(b"\n".join(cmds) + b"\n")

    objs: dict[int, bytes] = {}
    kids = " ".join(f"{pid} 0 R" for pid in page_ids).encode()
    objs[1] = b"<< /Type /Catalog /Pages 2 0 R >>"
    objs[2] = b"<< /Type /Pages /Kids [" + kids + b"] /Count " + str(n).encode() + b" >>"
    objs[3] = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    for i in range(n):
        objs[page_ids[i]] = (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 "
            + f"{width_pt:.2f} {height_pt:.2f}".encode()
            + b"] /Resources << /Font << /F1 3 0 R >> >> /Contents "
            + f"{content_ids[i]} 0 R".encode() + b" >>"
        )
        stream = contents[i]
        objs[content_ids[i]] = (
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"endstream"
        )

    max_id = max(objs)
    out = bytearray()
    out += b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"
    offsets = [0] * (max_id + 1)
    for obj_id in range(1, max_id + 1):
        offsets[obj_id] = len(out)
        out += f"{obj_id} 0 obj\n".encode() + objs[obj_id] + b"\nendobj\n"
    xref_pos = len(out)
    out += f"xref\n0 {max_id + 1}\n".encode()
    out += b"0000000000 65535 f \n"
    for obj_id in range(1, max_id + 1):
        out += f"{offsets[obj_id]:010d} 00000 n \n".encode()
    out += (
        b"trailer\n<< /Size " + str(max_id + 1).encode()
        + b" /Root 1 0 R >>\nstartxref\n" + str(xref_pos).encode() + b"\n%%EOF\n"
    )
    return bytes(out)


def render_pdf(text: str, params: Params, output_path: str | os.PathLike[str]) -> Path:
    usable_w_pt = (params.page_width_mm - 2 * params.margin_mm) * PT_PER_MM
    usable_h_pt = (params.page_height_mm - 2 * params.margin_mm) * PT_PER_MM
    avg_char_pt = params.font_size_pt * 0.5  # aprox. Helvetica
    max_chars = max(1, int(usable_w_pt / avg_char_pt))
    leading = params.font_size_pt * params.line_height
    lines_per_page = max(1, int(usable_h_pt / leading))

    lines = wrap_lines(text, max_chars)
    pages = paginate(lines, lines_per_page)
    pdf = _build_pdf(pages, params)

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(pdf)
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    ap = argparse.ArgumentParser(prog="md2gcode-editor", description="Editor mínimo md2gcode")
    ap.add_argument("documento", nargs="?", default="")
    ap.add_argument("-o", "--salida", default="")
    ns = ap.parse_args(argv)

    root = tk.Tk()
    root.title("md2gcode editor")

    doc_var = tk.StringVar(value=ns.documento or "")
    out_var = tk.StringVar(value=ns.salida or "")
    w_var = tk.StringVar(value="210")
    h_var = tk.StringVar(value="297")
    m_var = tk.StringVar(value="20")
    f_var = tk.StringVar(value="11")
    l_var = tk.StringVar(value="1.35")
    status_var = tk.StringVar(value="Listo")

    def _browse_doc() -> None:
        path = filedialog.askopenfilename(title="Abrir documento")
        if path:
            doc_var.set(path)
            if not out_var.get().strip():
                out_var.set(str(Path(path).with_suffix(".pdf")))

    def _browse_out() -> None:
        path = filedialog.asksaveasfilename(
            title="Guardar PDF", defaultextension=".pdf",
            filetypes=[("PDF", "*.pdf")],
        )
        if path:
            out_var.set(path)

    def _generate() -> None:
        try:
            params = Params(
                page_width_mm=float(w_var.get()),
                page_height_mm=float(h_var.get()),
                margin_mm=float(m_var.get()),
                font_size_pt=float(f_var.get()),
                line_height=float(l_var.get()),
            )
            text = load_document(doc_var.get())
            out = out_var.get().strip() or str(Path(doc_var.get()).with_suffix(".pdf"))
            out_var.set(out)
            render_pdf(text, params, out)
            status_var.set(f"PDF generado: {out}")
        except Exception as exc:
            messagebox.showerror("Error", str(exc))
            status_var.set("Error")

    from . import editor_vistas

    notebook = ttk.Notebook(root)
    notebook.pack(fill="both", expand=True)

    frame = ttk.Frame(notebook, padding=8)
    notebook.add(frame, text="Documento")

    ttk.Label(frame, text="Documento").grid(row=0, column=0, sticky="w")
    ttk.Entry(frame, textvariable=doc_var, width=40).grid(row=0, column=1)
    ttk.Button(frame, text="Abrir…", command=_browse_doc).grid(row=0, column=2, padx=4)

    ttk.Label(frame, text="PDF de salida").grid(row=1, column=0, sticky="w")
    ttk.Entry(frame, textvariable=out_var, width=40).grid(row=1, column=1)
    ttk.Button(frame, text="Guardar…", command=_browse_out).grid(row=1, column=2, padx=4)

    ttk.Label(frame, text="Ancho (mm)").grid(row=2, column=0, sticky="w")
    ttk.Entry(frame, textvariable=w_var, width=8).grid(row=2, column=1, sticky="w")
    ttk.Label(frame, text="Alto (mm)").grid(row=3, column=0, sticky="w")
    ttk.Entry(frame, textvariable=h_var, width=8).grid(row=3, column=1, sticky="w")
    ttk.Label(frame, text="Margen (mm)").grid(row=4, column=0, sticky="w")
    ttk.Entry(frame, textvariable=m_var, width=8).grid(row=4, column=1, sticky="w")
    ttk.Label(frame, text="Fuente (pt)").grid(row=5, column=0, sticky="w")
    ttk.Entry(frame, textvariable=f_var, width=8).grid(row=5, column=1, sticky="w")
    ttk.Label(frame, text="Interlineado").grid(row=6, column=0, sticky="w")
    ttk.Entry(frame, textvariable=l_var, width=8).grid(row=6, column=1, sticky="w")

    ttk.Button(frame, text="Generar PDF", command=_generate).grid(
        row=7, column=0, columnspan=3, pady=6
    )
    ttk.Label(frame, textvariable=status_var).grid(
        row=8, column=0, columnspan=3, sticky="w"
    )

    notebook.add(
        editor_vistas.construir_pestana_lienzo(
            notebook, tk, ttk, filedialog, messagebox
        ),
        text="Lienzo en vivo",
    )
    notebook.add(
        editor_vistas.construir_pestana_coordenadas(
            notebook, tk, ttk, filedialog, messagebox
        ),
        text="Coordenadas",
    )

    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())