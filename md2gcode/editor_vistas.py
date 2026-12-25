"""Pestañas de la GUI del editor: lienzo en vivo y coordenadas.

No importa tkinter a nivel de módulo: las funciones reciben ``tk``, ``ttk``,
``filedialog`` y ``messagebox`` como parámetros. Solo stdlib salvo PIL
perezoso opcional para la imagen de fondo de la guía.

- ``construir_pestana_lienzo``: editor de texto + vista previa de trazos con
  debounce (``after(150)`` cancelando el anterior). Usa ``LienzoEnVivo`` y
  nunca invoca el motor (``fonts.py``). Altura de línea fija derivada del
  tamaño (``tamaño * 1.5 mm``, base a ``tamaño * 1.1 mm`` desde arriba) para
  que ascendentes y descendentes no se solapen con la línea siguiente.
  Refresco al pegar con ratón: se escucha ``<<Modified>>`` del widget Text
  (reseteando la bandera) además de ``<KeyRelease>``.
- ``construir_pestana_coordenadas``: guía PDF/imagen, hoja a escala, clic para
  crear campos, lista, borrar último, exportar/importar JSON. La rotación es
  real: cambiar entre 0/180 y 90/270 intercambia ``ancho_mm`` y ``alto_mm``;
  la imagen de fondo se gira en sentido horario antes de redimensionar. La
  imagen redimensionada se cachea por (ruta, ancho_px, alto_px, rotación).
  El clic siempre se mide en el marco visible mostrado (marco del campo).
  Generar G-code se bloquea si el tamaño de la guía no está confirmado
  (imagen con DPI ausente o <150 sin mm confirmados a mano) o si el origen
  no está confirmado; cambiar hoja, origen, escala, rotación o guía
  desmarca «Confirmo origen», y editar el tamaño desmarca también
  «Confirmo tamaño guía».
- Funciones puras de vista (``escala_hoja``, ``clic_a_mm``, ``mm_a_clic``)
  para probar sin display.
"""

from __future__ import annotations

import json
import math
import os

from .coordenadas import (
    PT_A_MM,
    crear_campo,
    exportar_campos_json,
    importar_campos_json,
    campos_hoja_a_plotter,
    inspeccionar_archivo,
)
from .escritura_atomica import escribir_texto_atomico
from .lienzo import LienzoEnVivo


# --------------------------------------------------------------- funciones puras
def _finito_pos(valor, nombre: str) -> float:
    if isinstance(valor, bool):
        raise ValueError(f"{nombre} no puede ser booleano")
    try:
        f = float(valor)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{nombre} debe ser numérico; recibido {valor!r}"
        ) from exc
    if not math.isfinite(f) or f <= 0:
        raise ValueError(
            f"{nombre} debe ser finito y positivo; recibido {valor!r}"
        )
    return f


def _finito_no_neg(valor, nombre: str) -> float:
    if isinstance(valor, bool):
        raise ValueError(f"{nombre} no puede ser booleano")
    try:
        f = float(valor)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"{nombre} debe ser numérico; recibido {valor!r}"
        ) from exc
    if not math.isfinite(f) or f < 0:
        raise ValueError(
            f"{nombre} debe ser finito y >= 0; recibido {valor!r}"
        )
    return f


def escala_hoja(ancho_mm, alto_mm, ancho_px_disp, alto_px_disp, margen_px):
    """Escala en px/mm para encajar una hoja ``ancho_mm x alto_mm`` en un
    área de dibujo ``ancho_px_disp x alto_px_disp`` con ``margen_px`` a cada
    lado. Lanza ``ValueError`` si algún valor no es finito o positivo, si el
    margen es negativo o si el área útil resultante no es positiva.
    """
    a = _finito_pos(ancho_mm, "ancho_mm")
    b = _finito_pos(alto_mm, "alto_mm")
    if isinstance(ancho_px_disp, bool) or isinstance(alto_px_disp, bool):
        raise ValueError("ancho_px_disp y alto_px_disp no pueden ser booleanos")
    try:
        w = float(ancho_px_disp)
        h = float(alto_px_disp)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            "ancho_px_disp y alto_px_disp deben ser numéricos"
        ) from exc
    if not (math.isfinite(w) and math.isfinite(h)):
        raise ValueError("ancho_px_disp y alto_px_disp deben ser finitos")
    m = _finito_no_neg(margen_px, "margen_px")
    ancho_util = w - 2.0 * m
    alto_util = h - 2.0 * m
    if ancho_util <= 0 or alto_util <= 0:
        raise ValueError("el área útil tras márgenes debe ser positiva")
    return min(ancho_util / a, alto_util / b)


def clic_a_mm(x_px, y_px, escala, alto_mm, margen_px):
    """Convierte un clic del canvas a mm en coordenadas de campo (origen
    inferior izquierdo). El área de la hoja empieza en ``(margen_px,
    margen_px)`` dentro del canvas.
    """
    e = _finito_pos(escala, "escala")
    a = _finito_pos(alto_mm, "alto_mm")
    m = _finito_no_neg(margen_px, "margen_px")
    try:
        x = float(x_px)
        y = float(y_px)
    except (TypeError, ValueError) as exc:
        raise ValueError("x_px e y_px deben ser numéricos") from exc
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError("x_px e y_px deben ser finitos")
    mm_x = (x - m) / e
    mm_y = a - (y - m) / e
    return mm_x, mm_y


def mm_a_clic(x_mm, y_mm, escala, alto_mm, margen_px):
    """Inversa de ``clic_a_mm``."""
    e = _finito_pos(escala, "escala")
    a = _finito_pos(alto_mm, "alto_mm")
    m = _finito_no_neg(margen_px, "margen_px")
    try:
        x = float(x_mm)
        y = float(y_mm)
    except (TypeError, ValueError) as exc:
        raise ValueError("x_mm e y_mm deben ser numéricos") from exc
    if not (math.isfinite(x) and math.isfinite(y)):
        raise ValueError("x_mm e y_mm deben ser finitos")
    x_px = m + x * e
    y_px = m + (a - y) * e
    return x_px, y_px


def dpi_guia(info):
    """(dpi_x, dpi_y) de la guía imagen inspeccionada, o (None, None)."""
    if not info:
        return None, None
    dpi = info.get("dpi")
    if dpi is None:
        return None, None
    try:
        if isinstance(dpi, (tuple, list)):
            return float(dpi[0]), float(dpi[1])
        return float(dpi), float(dpi)
    except (TypeError, ValueError, IndexError):
        return None, None


def guia_requiere_confirmar_mm(info) -> bool:
    """True si el tamaño físico de la guía no viene dado por el archivo.

    Sin guía o con PDF (cropbox en pt = mm físicos) no hace falta.
    Imagen con DPI >= 150 en ambos ejes deriva su tamaño; DPI ausente
    o <150 (típico de foto) exige escribir los mm y confirmarlos.
    Tipo desconocido también exige confirmación manual.
    """
    if not info:
        return False
    tipo = info.get("tipo")
    if tipo == "pdf":
        return False
    if tipo == "imagen":
        dpi_x, dpi_y = dpi_guia(info)
        return not (dpi_x and dpi_y and dpi_x >= 150 and dpi_y >= 150)
    return True


def guia_mm_manual_valida(info, ancho, alto) -> bool:
    """DPI bajo exige dos dimensiones positivas escritas por el usuario."""
    if not guia_requiere_confirmar_mm(info):
        return True
    try:
        ancho_mm = float(str(ancho).strip().replace(",", "."))
        alto_mm = float(str(alto).strip().replace(",", "."))
    except (TypeError, ValueError):
        return False
    return (
        math.isfinite(ancho_mm)
        and math.isfinite(alto_mm)
        and ancho_mm > 0
        and alto_mm > 0
    )


def origen_propuesto(ancho_mm, alto_mm, escala_x=1.0, escala_y=1.0):
    """Origen centrado en el área útil de 175 × 210 mm (E3).

    Replica origenPropuesto() del editor HTML. No limita el resultado:
    una hoja mayor que el área útil produce un origen negativo.
    """
    valores = (ancho_mm, alto_mm, escala_x, escala_y)
    if any(not math.isfinite(v) or v <= 0 for v in valores):
        raise ValueError(
            "Dimensiones y escalas deben ser positivas y finitas.")
    return (
        (175.0 - ancho_mm * escala_x) / 2.0,
        (210.0 - alto_mm * escala_y) / 2.0,
    )


def bloqueo_gcode_coordenadas(info, guia_tamano_confirmado,
                              origen_confirmado, hoja_valida=True,
                              guia_mm_escrito=False):
    """Mensaje de bloqueo para «Generar G-code», o None si puede seguir.

    ``hoja_valida=False`` (ancho/alto/origen/escala escritos inválidos)
    bloquea siempre: hay que corregir la hoja y reconfirmar origen y
    tamaño, no vale la confirmación anterior. Con guía de DPI bajo,
    confirmar no basta: los mm deben estar escritos (``guia_mm_escrito``).
    """
    if guia_requiere_confirmar_mm(info) and not guia_mm_escrito:
        return (
            "La guía es una imagen con DPI bajo: escribe el ancho y "
            "el alto reales de la hoja en mm antes de confirmar."
        )
    if not hoja_valida:
        return ("Hoja inválida: revisa ancho/alto, origen y escala "
                "(positivos y finitos) y reconfirma origen y tamaño "
                "antes de exportar.")
    if guia_requiere_confirmar_mm(info) and not guia_tamano_confirmado:
        return ("Tamaño de guía sin confirmar: el DPI del escaneo está "
                "ausente o es <150. Escribe el ancho/alto físicos en mm "
                "y marca «Confirmo tamaño guía» antes de generar.")
    if not origen_confirmado:
        return ("Confirma explicitamente el origen propuesto antes de "
                "exportar.")
    return None


# --------------------------------------------------------------- pestaña lienzo
def construir_pestana_lienzo(parent, tk, ttk, filedialog, messagebox):
    """Crea la pestaña de lienzo en vivo. Devuelve el ``ttk.Frame`` que la
    contiene (sin empaquetar: lo añade el ``Notebook``)."""

    contenedor = ttk.Frame(parent)

    estado = {
        "fuente": None,
        "lienzo": None,
        "after_id": None,
    }

    # Barra superior
    barra = ttk.Frame(contenedor)
    barra.pack(fill="x", padx=6, pady=6)

    ttk.Label(barra, text="Tamaño (mm):").pack(side="left")
    tamano_var = tk.StringVar(value="10")
    ent_tamano = ttk.Entry(barra, textvariable=tamano_var, width=8)
    ent_tamano.pack(side="left", padx=(2, 10))

    ttk.Label(barra, text="Ancho útil (mm):").pack(side="left")
    ancho_var = tk.StringVar(value="200")
    ent_ancho = ttk.Entry(barra, textvariable=ancho_var, width=8)
    ent_ancho.pack(side="left", padx=(2, 10))

    lbl_fuente = ttk.Label(barra, text="Fuente: (ninguna; se verán cajas)")
    lbl_fuente.pack(side="left", padx=(10, 0))

    # Área de texto
    ttk.Label(contenedor, text="Texto:").pack(anchor="w", padx=6)
    texto_widget = tk.Text(contenedor, height=4, wrap="word")
    texto_widget.pack(fill="x", padx=6)

    # Canvas con scroll
    marco_canvas = ttk.Frame(contenedor)
    marco_canvas.pack(fill="both", expand=True, padx=6, pady=(6, 0))

    scroll = ttk.Scrollbar(marco_canvas, orient="vertical")
    scroll.pack(side="right", fill="y")

    canvas = tk.Canvas(marco_canvas, background="white", height=320)
    canvas.pack(side="left", fill="both", expand=True)
    scroll.config(command=canvas.yview)
    canvas.configure(yscrollcommand=scroll.set)

    # Etiquetas
    lbl_faltantes = ttk.Label(contenedor, text="Faltantes: (ninguno)")
    lbl_faltantes.pack(fill="x", padx=6, pady=(6, 0))

    lbl_cache = ttk.Label(
        contenedor,
        text="Caché: 0 aciertos / 0 fallos / 0 caracteres recalculados",
    )
    lbl_cache.pack(fill="x", padx=6, pady=(2, 6))

    def dibujar():
        if estado["lienzo"] is None:
            return
        canvas.delete("all")
        lineas = estado["lienzo"].lineas

        px_por_mm = 3.0
        margen_x = 20
        margen_y = 20
        ancho_max_px = 400.0

        # Altura de línea fija derivada del tamaño: ascendentes y descendentes
        # caben sin solapar la línea siguiente. La línea base queda a
        # tamano*1.1 mm desde arriba del bloque.
        tamano_linea = float(estado["lienzo"].tamano_mm)
        alto_bloque_mm = tamano_linea * 1.5
        baseline_offset_mm = tamano_linea * 1.1
        alto_bloque_px = alto_bloque_mm * px_por_mm

        y_cursor = margen_y

        for linea in lineas:
            trazos = linea["trazos"]

            max_x_mm = 0.0
            for trazo in trazos:
                for punto in trazo:
                    if float(punto[0]) > max_x_mm:
                        max_x_mm = float(punto[0])
            if max_x_mm * px_por_mm + 2 * margen_x > ancho_max_px:
                ancho_max_px = max_x_mm * px_por_mm + 2 * margen_x

            baseline_y_px = y_cursor + baseline_offset_mm * px_por_mm

            for trazo in trazos:
                pts = []
                for punto in trazo:
                    x_mm, y_mm = float(punto[0]), float(punto[1])
                    x_px = margen_x + x_mm * px_por_mm
                    # Modelo: y hacia arriba desde línea base.
                    # Canvas: y hacia abajo; línea base en baseline_y_px.
                    y_px = baseline_y_px - y_mm * px_por_mm
                    pts.append((x_px, y_px))
                if len(pts) >= 2:
                    canvas.create_line(*pts, fill="black", width=1)

            y_cursor += alto_bloque_px + 6

        alto_total = y_cursor + margen_y
        canvas.config(scrollregion=(0, 0, ancho_max_px, alto_total))

        faltantes = estado["lienzo"].faltantes
        if faltantes:
            unicos = sorted(set(faltantes))
            lbl_faltantes.config(text="Faltantes: " + " ".join(unicos))
        else:
            lbl_faltantes.config(text="Faltantes: (ninguno)")

        l = estado["lienzo"]
        lbl_cache.config(
            text=(
                f"Caché: {l.aciertos_cache} aciertos / "
                f"{l.fallos_cache} fallos / "
                f"{l.caracteres_recalculados} caracteres recalculados"
            )
        )

    def reconstruir_lienzo():
        try:
            tamano = float(tamano_var.get())
            ancho = float(ancho_var.get())
        except ValueError:
            messagebox.showerror(
                "Error", "Tamaño y ancho útil deben ser numéricos."
            )
            return
        if tamano <= 0 or ancho <= 0:
            messagebox.showerror(
                "Error", "Tamaño y ancho útil deben ser positivos."
            )
            return
        estado["lienzo"] = LienzoEnVivo(
            estado["fuente"], tamano, ancho, semilla=None
        )
        estado["lienzo"].establecer_texto(
            texto_widget.get("1.0", "end-1c")
        )
        dibujar()

    def refrescar_tras_debounce():
        estado["after_id"] = None
        if estado["lienzo"] is None:
            return
        texto_actual = texto_widget.get("1.0", "end-1c")
        if estado["lienzo"].actualizar_texto(texto_actual):
            estado["lienzo"].refrescar()
            dibujar()

    def on_texto_cambiado(event=None):
        if estado["after_id"] is not None:
            try:
                contenedor.after_cancel(estado["after_id"])
            except Exception:
                pass
        estado["after_id"] = contenedor.after(150, refrescar_tras_debounce)

    def on_modified(event=None):
        # <<Modified>> se dispara tanto al activar como al limpiar la bandera;
        # solo actuamos cuando la bandera está activa para no entrar en bucle.
        try:
            modificado = bool(texto_widget.edit_modified())
        except Exception:
            modificado = False
        if modificado:
            try:
                texto_widget.edit_modified(False)
            except Exception:
                pass
            on_texto_cambiado()

    def cargar_fuente():
        ruta = filedialog.askopenfilename(
            title="Cargar fuente JSON de glifos",
            filetypes=[("JSON", "*.json"), ("Todos", "*.*")],
        )
        if not ruta:
            return
        try:
            with open(ruta, "r", encoding="utf-8") as archivo:
                datos = json.load(archivo)
        except Exception as exc:
            messagebox.showerror(
                "Error", f"No se pudo leer el JSON de fuente: {exc}"
            )
            return
        if not isinstance(datos, dict) or "glyphs" not in datos:
            messagebox.showerror(
                "Error",
                "El JSON no parece una fuente: falta la clave 'glyphs'.",
            )
            return
        estado["fuente"] = datos
        lbl_fuente.config(text=f"Fuente: {os.path.basename(ruta)}")
        reconstruir_lienzo()

    ttk.Button(
        barra, text="Cargar fuente...", command=cargar_fuente
    ).pack(side="left", padx=(10, 0))

    texto_widget.edit_modified(False)
    texto_widget.bind("<KeyRelease>", on_texto_cambiado)
    texto_widget.bind("<<Modified>>", on_modified)

    ent_tamano.bind("<FocusOut>", lambda e: reconstruir_lienzo())
    ent_tamano.bind("<Return>", lambda e: reconstruir_lienzo())
    ent_ancho.bind("<FocusOut>", lambda e: reconstruir_lienzo())
    ent_ancho.bind("<Return>", lambda e: reconstruir_lienzo())

    reconstruir_lienzo()
    return contenedor


# ------------------------------------------------------------ pestaña coordenadas
def _rotar_imagen_cw(img, rotacion, Image):
    """Gira ``img`` en sentido horario ``rotacion`` grados (0/90/180/270)."""
    rot = int(rotacion) % 360
    if rot == 0:
        return img
    try:
        trans = Image.Transpose
        if rot == 90:
            return img.transpose(trans.ROTATE_270)
        if rot == 180:
            return img.transpose(trans.ROTATE_180)
        if rot == 270:
            return img.transpose(trans.ROTATE_90)
    except (AttributeError, TypeError):
        pass
    if rot == 90:
        return img.transpose(Image.ROTATE_270)
    if rot == 180:
        return img.transpose(Image.ROTATE_180)
    if rot == 270:
        return img.transpose(Image.ROTATE_90)
    return img


def _obtener_photo(ruta, target_w, target_h, rotation, cache):
    """Devuelve una ``PhotoImage`` rotada y redimensionada, cacheada por
    ``(ruta, target_w, target_h, rotación)``. ``None`` si PIL no está."""
    rot = int(rotation) % 360
    clave = (ruta, int(target_w), int(target_h), rot)
    if clave in cache:
        return cache[clave]

    try:
        from PIL import Image, ImageOps, ImageTk
    except ImportError:
        return None
    try:
        img = ImageOps.exif_transpose(Image.open(ruta))
        img = _rotar_imagen_cw(img, rot, Image)
        tw = max(1, int(target_w))
        th = max(1, int(target_h))
        resample = getattr(Image, "LANCZOS", None)
        if resample is not None:
            img = img.resize((tw, th), resample)
        else:
            img = img.resize((tw, th))
        photo = ImageTk.PhotoImage(img)
    except Exception:
        return None

    cache[clave] = photo
    if len(cache) > 8:
        for k in list(cache.keys()):
            if k != clave:
                del cache[k]
                break
    return photo


def construir_pestana_coordenadas(parent, tk, ttk, filedialog, messagebox):
    """Crea la pestaña de coordenadas. Devuelve el ``ttk.Frame`` (sin
    empaquetar: lo añade el ``Notebook``)."""

    contenedor = ttk.Frame(parent)

    estado = {
        "ancho_mm": 210.0,
        "alto_mm": 297.0,
        "rotacion": 0,
        "campos": [],
        "escala": 1.0,
        "margen_px": 24,
        "guia_info": None,
        "guia_ruta": None,
        # Sin guía el tamaño es el tecleado; con guía de DPI ausente o
        # <150 pasa a False hasta confirmar los mm a mano (E7).
        "guia_tamano_confirmado": True,
        "guia_mm_manual": False,
        "origen_manual": False,
        "img_ref": None,
        "img_cache": {},
        "actualizando": False,
    }

    # --- barra 1: guía ---
    barra1 = ttk.Frame(contenedor)
    barra1.pack(fill="x", padx=6, pady=(6, 2))

    lbl_guia = ttk.Label(barra1, text="Guía: (ninguna)")
    lbl_guia.pack(side="left")

    guia_confirmada_var = tk.BooleanVar(value=True)
    ttk.Checkbutton(
        barra1, text="Confirmo tamaño guía (mm)",
        variable=guia_confirmada_var,
    ).pack(side="left", padx=(10, 0))

    def _sincronizar_guia_confirmada(*_args):
        estado["guia_tamano_confirmado"] = bool(guia_confirmada_var.get())

    guia_confirmada_var.trace_add("write", _sincronizar_guia_confirmada)

    # --- barra 2: hoja + rotación ---
    barra2 = ttk.Frame(contenedor)
    barra2.pack(fill="x", padx=6, pady=2)

    ttk.Label(barra2, text="Hoja ancho (mm):").pack(side="left")
    ancho_var = tk.StringVar(value=f"{estado['ancho_mm']:.2f}")
    ent_ancho = ttk.Entry(barra2, textvariable=ancho_var, width=8)
    ent_ancho.pack(side="left", padx=(2, 8))

    ttk.Label(barra2, text="Alto (mm):").pack(side="left")
    alto_var = tk.StringVar(value=f"{estado['alto_mm']:.2f}")
    ent_alto = ttk.Entry(barra2, textvariable=alto_var, width=8)
    ent_alto.pack(side="left", padx=(2, 8))

    ttk.Label(barra2, text="Rotación:").pack(side="left")
    rot_var = tk.StringVar(value="0")
    cb_rot = ttk.Combobox(
        barra2,
        textvariable=rot_var,
        values=["0", "90", "180", "270"],
        width=5,
        state="readonly",
    )
    cb_rot.pack(side="left", padx=(2, 0))

    ttk.Label(barra2, text="Origen plotter x/y (mm):").pack(side="left", padx=(10, 0))
    origen_x_var = tk.StringVar(value="0")
    ttk.Entry(barra2, textvariable=origen_x_var, width=7).pack(side="left")
    origen_y_var = tk.StringVar(value="0")
    ttk.Entry(barra2, textvariable=origen_y_var, width=7).pack(side="left", padx=(2, 8))
    ttk.Label(barra2, text="Escala x/y:").pack(side="left")
    escala_x_var = tk.StringVar(value="1")
    ttk.Entry(barra2, textvariable=escala_x_var, width=6).pack(side="left")
    escala_y_var = tk.StringVar(value="1")
    ttk.Entry(barra2, textvariable=escala_y_var, width=6).pack(side="left", padx=(2, 0))
    origen_confirmado_var = tk.BooleanVar(value=False)
    ttk.Checkbutton(barra2, text="Confirmo origen", variable=origen_confirmado_var).pack(side="left", padx=(8, 0))
    lbl_origen_estado = ttk.Label(barra2, text="")
    lbl_origen_estado.pack(side="left", padx=(6, 0))

    def desmarcar_origen():
        origen_confirmado_var.set(False)

    def _numero_campo(var):
        try:
            valor = float(var.get())
        except (TypeError, ValueError):
            return None
        return valor if math.isfinite(valor) else None

    def hoja_campos_validos():
        ancho = _numero_campo(ancho_var)
        alto = _numero_campo(alto_var)
        return ancho is not None and alto is not None \
            and ancho > 0 and alto > 0

    def calibracion_campos_validos():
        if not hoja_campos_validos():
            return False
        if _numero_campo(origen_x_var) is None \
                or _numero_campo(origen_y_var) is None:
            return False
        escala_x = _numero_campo(escala_x_var)
        escala_y = _numero_campo(escala_y_var)
        return escala_x is not None and escala_y is not None \
            and escala_x > 0 and escala_y > 0

    def _vigilar_confirmacion(var, valida):
        # No se puede confirmar con la hoja inválida: la casilla se
        # desmarca al momento y habrá que reconfirmar ya corregida.
        if var.get() and not valida():
            var.set(False)

    guia_confirmada_var.trace_add(
        "write",
        lambda *_a: _vigilar_confirmacion(guia_confirmada_var,
                                          hoja_campos_validos))
    origen_confirmado_var.trace_add(
        "write",
        lambda *_a: _vigilar_confirmacion(origen_confirmado_var,
                                          calibracion_campos_validos))

    def fijar_guia_confirmada(valor):
        estado["guia_tamano_confirmado"] = bool(valor)
        guia_confirmada_var.set(bool(valor))

    def actualizar_guia_mm_manual():
        """M1: solo son válidos los mm escritos tras cargar la foto."""
        if not guia_requiere_confirmar_mm(estado["guia_info"]):
            estado["guia_mm_manual"] = False
            return
        estado["guia_mm_manual"] = guia_mm_manual_valida(
            estado["guia_info"], ancho_var.get(), alto_var.get())
        if not estado["guia_mm_manual"]:
            fijar_guia_confirmada(False)

    def proponer_origen(forzar=False):
        """Propone el origen centrado; ``forzar`` reemplaza uno manual.

        Solo se aplica tras validar hoja y escalas; si son inválidas,
        conserva íntegramente el origen actual.
        """
        if estado["origen_manual"] and not forzar:
            return False
        ancho = _numero_campo(ancho_var)
        alto = _numero_campo(alto_var)
        escala_x = _numero_campo(escala_x_var)
        escala_y = _numero_campo(escala_y_var)
        if (None in (ancho, alto, escala_x, escala_y)
                or ancho <= 0 or alto <= 0
                or escala_x <= 0 or escala_y <= 0):
            if forzar:
                lbl_origen_estado.config(
                    text="No se puede proponer: revisa hoja y escalas.")
            return False
        try:
            origen_x, origen_y = origen_propuesto(
                ancho, alto, escala_x, escala_y)
        except ValueError:
            if forzar:
                lbl_origen_estado.config(
                    text="No se puede proponer: revisa hoja y escalas.")
            return False
        # Solo ahora se abandona el origen manual: propuesta válida.
        estado["origen_manual"] = False
        estado["actualizando"] = True
        try:
            origen_x_var.set(f"{origen_x:.3f}")
            origen_y_var.set(f"{origen_y:.3f}")
        finally:
            estado["actualizando"] = False
        desmarcar_origen()
        lbl_origen_estado.config(text="")
        return True

    ttk.Button(
        barra2,
        text="Proponer origen centrado",
        command=lambda: proponer_origen(forzar=True),
    ).pack(side="left", padx=(6, 0))

    def on_origen_manual(*_args):
        if estado["actualizando"]:
            return
        estado["origen_manual"] = True
        desmarcar_origen()

    def on_escala_cambia(*_args):
        if estado["actualizando"]:
            return
        desmarcar_origen()
        proponer_origen()
        redibujar()

    # Cambiar origen o escala invalida su confirmación (E7).
    # La escala también repropone el origen si no es manual (M2).
    origen_x_var.trace_add("write", on_origen_manual)
    origen_y_var.trace_add("write", on_origen_manual)
    escala_x_var.trace_add("write", on_escala_cambia)
    escala_y_var.trace_add("write", on_escala_cambia)

    # --- barra 3: campo ---
    barra3 = ttk.Frame(contenedor)
    barra3.pack(fill="x", padx=6, pady=2)

    ttk.Label(barra3, text="Texto:").pack(side="left")
    texto_campo_var = tk.StringVar(value="Hola")
    ttk.Entry(barra3, textvariable=texto_campo_var, width=18).pack(
        side="left", padx=(2, 8)
    )

    ttk.Label(barra3, text="Size:").pack(side="left")
    size_var = tk.StringVar(value="5")
    ttk.Entry(barra3, textvariable=size_var, width=6).pack(
        side="left", padx=(2, 8)
    )

    ttk.Label(barra3, text="Align:").pack(side="left")
    align_var = tk.StringVar(value="left")
    ttk.Combobox(
        barra3,
        textvariable=align_var,
        values=["left", "center", "right"],
        width=8,
        state="readonly",
    ).pack(side="left", padx=(2, 8))

    ttk.Label(barra3, text="Max width:").pack(side="left")
    maxw_var = tk.StringVar(value="")
    ttk.Entry(barra3, textvariable=maxw_var, width=6).pack(
        side="left", padx=(2, 0)
    )

    # --- canvas ---
    marco = ttk.Frame(contenedor)
    marco.pack(fill="both", expand=True, padx=6, pady=(4, 0))
    canvas = tk.Canvas(marco, background="#f0f0f0", height=380)
    canvas.pack(fill="both", expand=True)

    # --- barra 4: lista + botones ---
    barra4 = ttk.Frame(contenedor)
    barra4.pack(fill="x", padx=6, pady=(4, 6))

    lista = tk.Listbox(barra4, height=4)
    lista.pack(side="left", fill="x", expand=True)

    def redibujar():
        canvas.delete("all")
        canvas.update_idletasks()
        w = canvas.winfo_width()
        h = canvas.winfo_height()
        if w <= 1:
            w = 520
        if h <= 1:
            h = 380

        margen = estado["margen_px"]
        try:
            escala = escala_hoja(
                estado["ancho_mm"], estado["alto_mm"], w, h, margen
            )
        except ValueError:
            return
        estado["escala"] = escala

        x0 = margen
        y0 = margen
        x1 = margen + estado["ancho_mm"] * escala
        y1 = margen + estado["alto_mm"] * escala
        canvas.create_rectangle(x0, y0, x1, y1, outline="black", fill="white")

        info = estado["guia_info"]
        if info and info.get("tipo") == "imagen" and estado["guia_ruta"]:
            target_w = max(1, int(estado["ancho_mm"] * escala))
            target_h = max(1, int(estado["alto_mm"] * escala))
            photo = _obtener_photo(
                estado["guia_ruta"],
                target_w,
                target_h,
                estado["rotacion"],
                estado["img_cache"],
            )
            if photo is not None:
                estado["img_ref"] = photo
                canvas.create_image(x0, y0, anchor="nw", image=photo)

        lista.delete(0, "end")
        for i, c in enumerate(estado["campos"]):
            try:
                cx, cy = mm_a_clic(
                    c["x"], c["y"], escala, estado["alto_mm"], margen
                )
            except ValueError:
                continue
            canvas.create_oval(
                cx - 3, cy - 3, cx + 3, cy + 3, outline="red", width=2
            )
            etiqueta = c.get("text", "") or "(vacío)"
            canvas.create_text(
                cx + 6, cy - 6, text=etiqueta, anchor="w", fill="red"
            )
            lista.insert(
                "end",
                f"{i+1}: {c.get('text','')!r} en ({c['x']:.2f}, {c['y']:.2f}) "
                f"size={c.get('size')}",
            )

    def on_hoja_cambia(*_args, es_tamano=False):
        if estado["actualizando"]:
            return
        # Hoja o rotación cambiadas: el origen confirmado ya no vale.
        # Editar el tamaño además invalida el tamaño de guía confirmado
        # (girar no: es el mismo tamaño físico intercambiado).
        desmarcar_origen()
        if es_tamano:
            fijar_guia_confirmada(False)
            actualizar_guia_mm_manual()

        try:
            r = int(rot_var.get())
        except (TypeError, ValueError):
            return
        if r not in (0, 90, 180, 270):
            return

        try:
            a = float(ancho_var.get())
            b = float(alto_var.get())
        except (TypeError, ValueError):
            return
        if a <= 0 or b <= 0:
            return

        old_rot = estado["rotacion"]
        old_landscape = old_rot in (90, 270)
        new_landscape = r in (90, 270)

        if old_landscape != new_landscape:
            estado["actualizando"] = True
            try:
                estado["ancho_mm"] = b
                estado["alto_mm"] = a
                estado["rotacion"] = r
                ancho_var.set(f"{b:.2f}")
                alto_var.set(f"{a:.2f}")
            finally:
                estado["actualizando"] = False
            redibujar()
            proponer_origen()
            return

        estado["ancho_mm"] = a
        estado["alto_mm"] = b
        estado["rotacion"] = r
        actualizar_guia_mm_manual()
        proponer_origen()
        redibujar()

    ancho_var.trace_add(
        "write", lambda *_a: on_hoja_cambia(es_tamano=True))
    alto_var.trace_add(
        "write", lambda *_a: on_hoja_cambia(es_tamano=True))
    rot_var.trace_add("write", on_hoja_cambia)

    def fijar_hoja(ancho_mm, alto_mm, rotacion, texto_guia,
                   guia_confirmada=True):
        estado["actualizando"] = True
        try:
            estado["ancho_mm"] = float(ancho_mm)
            estado["alto_mm"] = float(alto_mm)
            estado["rotacion"] = int(rotacion)
            ancho_var.set(f"{estado['ancho_mm']:.2f}")
            alto_var.set(f"{estado['alto_mm']:.2f}")
            rot_var.set(str(estado["rotacion"]))
            lbl_guia.config(text=texto_guia)
        finally:
            estado["actualizando"] = False
        # Guía nueva: origen sin confirmar y tamaño según su DPI/tipo.
        desmarcar_origen()
        fijar_guia_confirmada(guia_confirmada)
        estado["guia_mm_manual"] = False
        proponer_origen()

    def cargar_guia():
        ruta = filedialog.askopenfilename(
            title="Cargar guía PDF o imagen",
            filetypes=[
                (
                    "PDF o imagen",
                    "*.pdf *.png *.jpg *.jpeg *.tif *.tiff *.bmp *.gif",
                ),
                ("Todos", "*.*"),
            ],
        )
        if not ruta:
            return
        try:
            info = inspeccionar_archivo(ruta)
        except Exception as exc:
            messagebox.showerror(
                "Error", f"No se pudo inspeccionar el archivo: {exc}"
            )
            return

        estado["guia_info"] = info
        estado["guia_ruta"] = ruta
        estado["img_ref"] = None
        tipo = info.get("tipo")

        if tipo == "pdf":
            rot = int(info.get("rotacion", 0) or 0)
            ancho_pt = float(info["ancho_pt"])
            alto_pt = float(info["alto_pt"])
            # ancho_pt/alto_pt ya son dimensiones del cropbox visible.
            # Si el /Rotate es 90/270, las dimensiones visibles están
            # intercambiadas respecto a las del cropbox sin rotar.
            if rot in (90, 270):
                ancho_mm = alto_pt * PT_A_MM
                alto_mm = ancho_pt * PT_A_MM
            else:
                ancho_mm = ancho_pt * PT_A_MM
                alto_mm = alto_pt * PT_A_MM
            fijar_hoja(
                ancho_mm,
                alto_mm,
                rot,
                (
                    f"Guía PDF: {ancho_mm:.1f}x{alto_mm:.1f} mm, "
                    f"/Rotate {rot}°, {info.get('paginas', 1)} pág. "
                    "(el PDF no se dibuja de fondo: solo dimensiones)"
                ),
            )
        elif tipo == "imagen":
            dpi_x, dpi_y = dpi_guia(info)
            if not guia_requiere_confirmar_mm(info):
                ancho_mm = info["ancho_px"] * 25.4 / dpi_x
                alto_mm = info["alto_px"] * 25.4 / dpi_y
                fijar_hoja(
                    ancho_mm,
                    alto_mm,
                    0,
                    (
                        f"Guía imagen: {info['ancho_px']}x{info['alto_px']} px, "
                        f"dpi {dpi_x:.0f}x{dpi_y:.0f} -> "
                        f"{ancho_mm:.1f}x{alto_mm:.1f} mm"
                    ),
                )
            else:
                # M1: no conservar 210×297 ni dimensiones de otra guía.
                # Deben escribirse los mm reales de esta hoja; el origen
                # manual anterior no se pisa.
                estado["guia_mm_manual"] = False
                estado["actualizando"] = True
                try:
                    ancho_var.set("")
                    alto_var.set("")
                    lbl_guia.config(text=(
                        f"Guía imagen: {info['ancho_px']}x{info['alto_px']} px, "
                        "dpi ausente o de foto (<150) no se acepta a "
                        "ciegas; escribe ancho/alto en mm y marca "
                        "«Confirmo tamaño guía» (sin eso no hay G-code)."
                    ))
                finally:
                    estado["actualizando"] = False
                fijar_guia_confirmada(False)
                desmarcar_origen()
        else:
            lbl_guia.config(
                text="Guía cargada, pero el tipo no es PDF ni imagen."
            )
            desmarcar_origen()
            fijar_guia_confirmada(False)

        redibujar()

    ttk.Button(
        barra1, text="Cargar guía...", command=cargar_guia
    ).pack(side="left", padx=(10, 0))

    def borrar_ultimo():
        if not estado["campos"]:
            return
        estado["campos"].pop()
        redibujar()

    def exportar():
        if not estado["campos"]:
            messagebox.showinfo("Exportar", "No hay campos para exportar.")
            return
        if not hoja_campos_validos():
            desmarcar_origen()
            fijar_guia_confirmada(False)
            messagebox.showerror(
                "Exportar",
                "Hoja inválida: corrige ancho/alto y reconfirma "
                "origen y tamaño antes de exportar.")
            return
        ruta = filedialog.asksaveasfilename(
            title="Exportar campos JSON",
            defaultextension=".json",
            filetypes=[("JSON", "*.json"), ("Todos", "*.*")],
        )
        if not ruta:
            return
        try:
            exportar_campos_json(estado["campos"], ruta)
        except Exception as exc:
            messagebox.showerror("Error", f"No se pudo exportar: {exc}")
            return
        messagebox.showinfo(
            "Exportar", f"Exportados {len(estado['campos'])} campos."
        )

    def importar():
        ruta = filedialog.askopenfilename(
            title="Importar campos JSON",
            filetypes=[("JSON", "*.json"), ("Todos", "*.*")],
        )
        if not ruta:
            return
        try:
            campos = importar_campos_json(ruta)
        except Exception as exc:
            messagebox.showerror("Error", f"No se pudo importar: {exc}")
            return
        estado["campos"] = campos
        redibujar()
        messagebox.showinfo("Importar", f"Importados {len(campos)} campos.")

    ttk.Button(
        barra4, text="Borrar último", command=borrar_ultimo
    ).pack(side="left", padx=(8, 0))
    ttk.Button(
        barra4, text="Exportar JSON...", command=exportar
    ).pack(side="left", padx=(8, 0))
    ttk.Button(
        barra4, text="Importar JSON...", command=importar
    ).pack(side="left", padx=(8, 0))

    def generar_gcode():
        if not estado["campos"]:
            messagebox.showinfo("G-code", "No hay campos para generar.")
            return
        hoja_valida = calibracion_campos_validos()
        if not hoja_valida:
            # Hoja inválida: ninguna confirmación anterior vale.
            desmarcar_origen()
            if not hoja_campos_validos():
                fijar_guia_confirmada(False)
        bloqueo = bloqueo_gcode_coordenadas(
            estado["guia_info"], estado["guia_tamano_confirmado"],
            bool(origen_confirmado_var.get()), hoja_valida=hoja_valida,
            guia_mm_escrito=estado["guia_mm_manual"])
        if bloqueo:
            messagebox.showerror("G-code", bloqueo)
            return
        ruta = filedialog.asksaveasfilename(
            title="Guardar G-code",
            defaultextension=".gcode",
            filetypes=[("G-code", "*.gcode"), ("Todos", "*.*")],
        )
        if not ruta:
            return
        try:
            # Import perezoso: el motor solo se carga al generar. Los
            # campos ya están en mm; campos_a_gcode valida el bbox real
            # contra el área 175x210 (fuera = error, no recorte) y no
            # fusiona trazos (merge_gap=0).
            from .bloques import campos_a_gcode
            # Campos medidos sobre la hoja guía -> plotter con
            # origen/escala; sin guía, origen 0/escala 1 = como antes.
            campos = campos_hoja_a_plotter(
                [dict(c) for c in estado["campos"]],
                origen_x=float(origen_x_var.get()),
                origen_y=float(origen_y_var.get()),
                escala_x=float(escala_x_var.get()),
                escala_y=float(escala_y_var.get()),
            )
            gcode = campos_a_gcode(campos, comprobar_faltantes=False)
            escribir_texto_atomico(ruta, gcode)
        except Exception as exc:
            messagebox.showerror("Error", f"No se pudo generar: {exc}")
            return
        messagebox.showinfo("G-code", f"G-code generado: {ruta}")

    ttk.Button(
        barra4, text="Generar G-code...", command=generar_gcode
    ).pack(side="left", padx=(8, 0))

    def on_click(event):
        # No crear campos sobre una foto cuyo tamaño físico se desconoce.
        if guia_requiere_confirmar_mm(estado["guia_info"]):
            actualizar_guia_mm_manual()
            if not estado["guia_mm_manual"]:
                lbl_guia.config(
                    text="Escribe primero el ancho y el alto reales "
                         "de la hoja en mm.")
                return
        escala = estado["escala"]
        if escala <= 0:
            return
        try:
            mm_x, mm_y = clic_a_mm(
                event.x,
                event.y,
                escala,
                estado["alto_mm"],
                estado["margen_px"],
            )
        except ValueError:
            return
        if not (
            0 <= mm_x <= estado["ancho_mm"]
            and 0 <= mm_y <= estado["alto_mm"]
        ):
            return

        try:
            size = float(size_var.get())
        except ValueError:
            messagebox.showerror("Error", "size debe ser numérico.")
            return

        align = align_var.get() or None
        maxw_txt = maxw_var.get().strip()
        maxw = None
        if maxw_txt:
            try:
                maxw = float(maxw_txt)
            except ValueError:
                messagebox.showerror("Error", "max_width debe ser numérico.")
                return

        try:
            campo = crear_campo(
                mm_x,
                mm_y,
                texto_campo_var.get(),
                size=size,
                align=align,
                max_width=maxw,
            )
        except ValueError as exc:
            messagebox.showerror("Error", f"Campo inválido: {exc}")
            return

        estado["campos"].append(campo)
        redibujar()

    canvas.bind("<Button-1>", on_click)
    canvas.bind("<Configure>", lambda _e: redibujar())

    proponer_origen()
    redibujar()
    return contenedor