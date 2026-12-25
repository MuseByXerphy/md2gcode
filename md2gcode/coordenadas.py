"""Conversiones de coordenadas y utilidades de campos para el editor.

Convenciones:
- Perfil de hoja en mm.
- Píxeles de escaneo (origen superior izquierdo) <-> mm de campo (origen
  inferior izquierdo). ``dpi`` puede ser escalar o tupla (dpi_x, dpi_y). Si se
  dan ``ancho_mm`` y ``alto_mm``, mandan sobre ``dpi``.
- Puntos PDF (pt, origen inferior izquierdo) <-> mm. ``origen_pt`` permite
  restar/sumar un origen (p. ej. esquina inferior izquierda del cropbox).
- Rotación:
  * En ``px_a_mm``/``mm_a_px`` es el giro horario aplicado al escaneo para
    ponerlo derecho.
  * En ``pt_a_mm``/``mm_a_pt`` es el ``/Rotate`` del PDF (giro horario de
    visualización).
  No se aplica doble rotación.
- Creación/validación de campos compatibles con fields.py (rangos reales).
- Inspección perezosa de PDF (pypdf) e imagen (PIL). No se importan al cargar
  este módulo.
"""

from __future__ import annotations

import json
import math
import os
import unicodedata
from dataclasses import dataclass

from .escritura_atomica import escribir_texto_atomico

PT_A_MM = 25.4 / 72.0
ROTACIONES = (0, 90, 180, 270)
ALINEACIONES = ("left", "center", "right")

# Rangos reales de fields.py
X_MIN, X_MAX = -100.0, 1000.0
Y_MIN, Y_MAX = -100.0, 1000.0
SIZE_MIN, SIZE_MAX = 0.5, 50.0
ANGLE_MIN, ANGLE_MAX = -360.0, 360.0
MAXW_MIN, MAXW_MAX = 0.0, 1000.0
LINEH_MIN, LINEH_MAX = 0.1, 100.0


def _numero(valor, nombre: str) -> float:
    if isinstance(valor, bool):
        raise ValueError(f"{nombre} no puede ser booleano")
    try:
        f = float(valor)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{nombre} debe ser numérico; recibido {valor!r}") from exc
    if not math.isfinite(f):
        raise ValueError(f"{nombre} debe ser finito; recibido {valor!r}")
    return f


@dataclass(frozen=True)
class PerfilHoja:
    ancho_mm: float
    alto_mm: float

    def __post_init__(self) -> None:
        a = _numero(self.ancho_mm, "ancho_mm")
        b = _numero(self.alto_mm, "alto_mm")
        if a <= 0 or b <= 0:
            raise ValueError("El perfil de hoja debe tener ancho y alto positivos")
        object.__setattr__(self, "ancho_mm", a)
        object.__setattr__(self, "alto_mm", b)


def _validar_rotacion(rotacion) -> int:
    if isinstance(rotacion, bool):
        raise ValueError(f"Rotación inválida: {rotacion!r}")
    try:
        r = int(rotacion)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Rotación inválida: {rotacion!r}") from exc
    r = r % 360
    if r not in ROTACIONES:
        raise ValueError(
            f"La rotación debe ser 0, 90, 180 o 270; recibida {rotacion!r}"
        )
    return r


def aplicar_rotacion(
    x: float, y: float, ancho: float, alto: float, rotacion=0
) -> tuple[float, float]:
    """Giro horario de la página.

    - En ``px_a_mm`` la rotación es el giro horario del escaneo para ponerlo
      derecho.
    - En ``pt_a_mm`` es el ``/Rotate`` del PDF (giro horario de visualización).
    """
    if ancho <= 0 or alto <= 0:
        raise ValueError("ancho y alto deben ser positivos")
    r = _validar_rotacion(rotacion)
    if r == 0:
        return (x, y)
    if r == 90:
        return (y, ancho - x)
    if r == 180:
        return (ancho - x, alto - y)
    return (alto - y, x)


def quitar_rotacion(
    x: float, y: float, ancho: float, alto: float, rotacion=0
) -> tuple[float, float]:
    """Inversa de ``aplicar_rotacion``. ``ancho`` y ``alto`` son los de la
    página sin rotar."""
    if ancho <= 0 or alto <= 0:
        raise ValueError("ancho y alto deben ser positivos")
    r = _validar_rotacion(rotacion)
    if r == 0:
        return (x, y)
    if r == 90:
        return (ancho - y, x)
    if r == 180:
        return (ancho - x, alto - y)
    return (y, alto - x)


def _resolver_escala_px(
    ancho_px: float,
    alto_px: float,
    dpi,
    ancho_mm: float | None,
    alto_mm: float | None,
) -> tuple[float, float]:
    if ancho_px is None or alto_px is None:
        raise ValueError("Se requieren ancho_px y alto_px")
    ancho_px = _numero(ancho_px, "ancho_px")
    alto_px = _numero(alto_px, "alto_px")
    if ancho_px <= 0 or alto_px <= 0:
        raise ValueError("ancho_px y alto_px deben ser positivos")

    if ancho_mm is not None or alto_mm is not None:
        if ancho_mm is None or alto_mm is None:
            raise ValueError(
                "Si se indica tamaño físico en mm, deben darse ancho_mm y alto_mm"
            )
        ancho_mm = _numero(ancho_mm, "ancho_mm")
        alto_mm = _numero(alto_mm, "alto_mm")
        if ancho_mm <= 0 or alto_mm <= 0:
            raise ValueError("ancho_mm y alto_mm deben ser positivos")
        return ancho_mm, alto_mm

    if dpi is None:
        raise ValueError("Debe indicar dpi o ancho_mm/alto_mm")

    if isinstance(dpi, (tuple, list)):
        if len(dpi) != 2:
            raise ValueError("dpi debe ser escalar o tupla (dpi_x, dpi_y)")
        dpi_x = _numero(dpi[0], "dpi_x")
        dpi_y = _numero(dpi[1], "dpi_y")
    else:
        dpi_x = dpi_y = _numero(dpi, "dpi")

    if dpi_x <= 0 or dpi_y <= 0:
        raise ValueError("dpi debe ser positivo")
    return ancho_px * 25.4 / dpi_x, alto_px * 25.4 / dpi_y


def px_a_mm(
    px: float,
    py: float,
    *,
    ancho_px: float,
    alto_px: float,
    dpi=None,
    ancho_mm: float | None = None,
    alto_mm: float | None = None,
    rotacion=0,
) -> tuple[float, float]:
    """Píxel de escaneo (origen superior izquierdo) -> mm de campo.

    ``dpi`` puede ser escalar o tupla (dpi_x, dpi_y). Si se dan ``ancho_mm`` y
    ``alto_mm``, mandan sobre ``dpi``. ``rotacion`` es el giro horario que se
    aplica al escaneo para ponerlo derecho.
    """
    w_mm, h_mm = _resolver_escala_px(
        ancho_px, alto_px, dpi, ancho_mm, alto_mm
    )
    ancho_px_f = float(ancho_px)
    alto_px_f = float(alto_px)
    x_mm = float(px) * w_mm / ancho_px_f
    y_mm = (alto_px_f - float(py)) * h_mm / alto_px_f
    return aplicar_rotacion(x_mm, y_mm, w_mm, h_mm, rotacion)


def mm_a_px(
    x_mm: float,
    y_mm: float,
    *,
    ancho_px: float,
    alto_px: float,
    dpi=None,
    ancho_mm: float | None = None,
    alto_mm: float | None = None,
    rotacion=0,
) -> tuple[float, float]:
    """Inversa de ``px_a_mm``."""
    w_mm, h_mm = _resolver_escala_px(
        ancho_px, alto_px, dpi, ancho_mm, alto_mm
    )
    rx, ry = quitar_rotacion(x_mm, y_mm, w_mm, h_mm, rotacion)
    ancho_px_f = float(ancho_px)
    alto_px_f = float(alto_px)
    px = rx * ancho_px_f / w_mm
    py = alto_px_f - ry * alto_px_f / h_mm
    return (px, py)


def pt_a_mm(
    x_pt: float,
    y_pt: float,
    ancho_pt: float,
    alto_pt: float,
    rotacion=0,
    origen_pt: tuple[float, float] = (0.0, 0.0),
) -> tuple[float, float]:
    """Punto PDF (pt, origen inferior izquierdo) -> mm de campo.

    ``rotacion`` es el ``/Rotate`` del PDF (giro horario de visualización).
    ``origen_pt`` es el origen (en pt, coords del PDF) que se resta antes de
    convertir (p. ej. esquina inferior izquierda del cropbox). ``ancho_pt`` y
    ``alto_pt`` son las dimensiones visibles.
    """
    ancho_pt = _numero(ancho_pt, "ancho_pt")
    alto_pt = _numero(alto_pt, "alto_pt")
    if ancho_pt <= 0 or alto_pt <= 0:
        raise ValueError("ancho_pt y alto_pt deben ser positivos")
    ox, oy = _validar_origen_pt(origen_pt)
    x_rel = _numero(x_pt, "x_pt") - ox
    y_rel = _numero(y_pt, "y_pt") - oy
    w_mm = ancho_pt * PT_A_MM
    h_mm = alto_pt * PT_A_MM
    x_mm = x_rel * PT_A_MM
    y_mm = y_rel * PT_A_MM
    return aplicar_rotacion(x_mm, y_mm, w_mm, h_mm, rotacion)


def mm_a_pt(
    x_mm: float,
    y_mm: float,
    ancho_pt: float,
    alto_pt: float,
    rotacion=0,
    origen_pt: tuple[float, float] = (0.0, 0.0),
) -> tuple[float, float]:
    """Inversa de ``pt_a_mm``."""
    ancho_pt = _numero(ancho_pt, "ancho_pt")
    alto_pt = _numero(alto_pt, "alto_pt")
    if ancho_pt <= 0 or alto_pt <= 0:
        raise ValueError("ancho_pt y alto_pt deben ser positivos")
    ox, oy = _validar_origen_pt(origen_pt)
    w_mm = ancho_pt * PT_A_MM
    h_mm = alto_pt * PT_A_MM
    rx, ry = quitar_rotacion(x_mm, y_mm, w_mm, h_mm, rotacion)
    return (rx / PT_A_MM + ox, ry / PT_A_MM + oy)


def _validar_origen_pt(origen_pt) -> tuple[float, float]:
    if origen_pt is None:
        return (0.0, 0.0)
    if isinstance(origen_pt, (tuple, list)):
        if len(origen_pt) != 2:
            raise ValueError("origen_pt debe ser una tupla (x, y)")
        return (
            _numero(origen_pt[0], "origen_pt[0]"),
            _numero(origen_pt[1], "origen_pt[1]"),
        )
    raise ValueError("origen_pt debe ser una tupla (x, y)")


def validar_campo(campo: dict) -> dict:
    """Valida y normaliza un campo compatible con fields.py.

    Solo conserva las claves opcionales que vinieran en el diccionario. Los
    rangos replican los de fields.py.
    """
    if not isinstance(campo, dict):
        raise ValueError("El campo debe ser un objeto JSON (dict)")

    for clave in ("x", "y", "text", "size"):
        if clave not in campo:
            raise ValueError(f"Falta la clave obligatoria {clave!r} en el campo")

    x = _numero(campo["x"], "x")
    if not (X_MIN <= x <= X_MAX):
        raise ValueError(f"x debe estar en [{X_MIN}, {X_MAX}]; recibido {x!r}")

    y = _numero(campo["y"], "y")
    if not (Y_MIN <= y <= Y_MAX):
        raise ValueError(f"y debe estar en [{Y_MIN}, {Y_MAX}]; recibido {y!r}")

    texto = campo["text"]
    if not isinstance(texto, str):
        raise ValueError("text debe ser una cadena")
    texto = unicodedata.normalize("NFC", texto)

    size = _numero(campo["size"], "size")
    if not (SIZE_MIN <= size <= SIZE_MAX):
        raise ValueError(
            f"size debe estar en [{SIZE_MIN}, {SIZE_MAX}]; recibido {size!r}"
        )

    salida: dict = {"x": x, "y": y, "text": texto, "size": size}

    if campo.get("align") is not None:
        align = campo["align"]
        if align not in ALINEACIONES:
            raise ValueError(
                f"align debe ser uno de {ALINEACIONES}; recibido {align!r}"
            )
        salida["align"] = align

    if campo.get("angle") is not None:
        angle = _numero(campo["angle"], "angle")
        if not (ANGLE_MIN <= angle <= ANGLE_MAX):
            raise ValueError(
                f"angle debe estar en [{ANGLE_MIN}, {ANGLE_MAX}]; recibido {angle!r}"
            )
        salida["angle"] = angle

    if campo.get("max_width") is not None:
        mw = _numero(campo["max_width"], "max_width")
        if not (MAXW_MIN <= mw <= MAXW_MAX):
            raise ValueError(
                f"max_width debe estar en [{MAXW_MIN}, {MAXW_MAX}]; recibido {mw!r}"
            )
        salida["max_width"] = mw

    if campo.get("line_height") is not None:
        lh = _numero(campo["line_height"], "line_height")
        if not (LINEH_MIN <= lh <= LINEH_MAX):
            raise ValueError(
                f"line_height debe estar en [{LINEH_MIN}, {LINEH_MAX}]; recibido {lh!r}"
            )
        salida["line_height"] = lh

    return salida


def crear_campo(
    x: float,
    y: float,
    texto: str,
    size: float = 10.0,
    align: str | None = None,
    angle: float | None = None,
    max_width: float | None = None,
    line_height: float | None = None,
) -> dict:
    """Crea un campo compatible con fields.py desde un punto en mm.

    Solo incluye las claves opcionales que se pasen explícitamente (no
    ``None``). Si se omite ``line_height``, fields.py usa su valor por defecto
    ``size * (1 + LINE_GAP_RATIO)``; si se omite ``max_width``, no hay límite.
    """
    base: dict = {
        "x": x,
        "y": y,
        "text": texto,
        "size": size,
    }
    if align is not None:
        base["align"] = align
    if angle is not None:
        base["angle"] = angle
    if max_width is not None:
        base["max_width"] = max_width
    if line_height is not None:
        base["line_height"] = line_height
    return validar_campo(base)


def campos_hoja_a_plotter(campos, origen_x=0.0, origen_y=0.0,
                          escala_x=1.0, escala_y=1.0) -> list[dict]:
    """Campos en mm de hoja -> mm de plotter: origen + hoja*escala.

    La pestaña de coordenadas mide sobre la hoja guía; mandar esos mm
    tal cual al plotter desplaza todo si la hoja no coincide con el
    área útil. Escalas x/y que difieran más de 0.5 % se rechazan
    (deformarían la letra). size/line_height siguen escala_y y
    max_width escala_x.
    """
    ox = _numero(origen_x, "origen_x"); oy = _numero(origen_y, "origen_y")
    ex = _numero(escala_x, "escala_x"); ey = _numero(escala_y, "escala_y")
    if ex <= 0 or ey <= 0:
        raise ValueError("escala_x/escala_y deben ser positivas")
    if abs(ex - ey) / max(ex, ey) > 0.005:
        raise ValueError("escala_x y escala_y difieren más de 0.5 %; "
                         "la letra se deformaría")
    salida = []
    for campo in campos:
        c = validar_campo(campo)
        c["x"] = ox + c["x"] * ex
        c["y"] = oy + c["y"] * ey
        c["size"] = c["size"] * ey
        if "max_width" in c:
            c["max_width"] = c["max_width"] * ex
        if "line_height" in c:
            c["line_height"] = c["line_height"] * ey
        salida.append(validar_campo(c))
    return salida


def exportar_campos_json(campos, ruta: str) -> list[dict]:
    """Exporta una lista de campos a JSON (lista de objetos)."""
    if not isinstance(campos, (list, tuple)):
        raise ValueError("campos debe ser una lista de diccionarios")
    lista = [validar_campo(c) for c in campos]
    escribir_texto_atomico(
        ruta, json.dumps(lista, ensure_ascii=False, indent=2))
    return lista


def importar_campos_json(ruta: str) -> list[dict]:
    """Importa y valida un JSON que debe ser lista de objetos de campo."""
    try:
        with open(ruta, encoding="utf-8") as archivo:
            datos = json.load(archivo)
    except OSError as exc:
        raise ValueError(f"No se pudo leer {ruta!r}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON inválido en {ruta!r}: {exc}") from exc

    if not isinstance(datos, list):
        raise ValueError("El JSON de campos debe ser una lista de objetos")
    return [validar_campo(c) for c in datos]


def inspeccionar_pdf(ruta: str) -> dict:
    """Inspecciona la primera página de un PDF.

    Devuelve ``ancho_pt`` y ``alto_pt`` (dimensiones visibles = cropbox),
    ``mediabox_pt``, ``cropbox_pt``, ``origen_pt`` (esquina inferior izquierda
    del cropbox en coords del PDF), ``rotacion`` (``/Rotate`` en grados, giro
    horario de visualización) y ``paginas``.
    """
    if not os.path.isfile(ruta):
        raise ValueError(f"El archivo PDF no existe: {ruta!r}")
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise RuntimeError(
            "Falta la dependencia 'pypdf' para inspeccionar PDF. "
            "Instálala con: pip install pypdf"
        ) from exc

    try:
        lector = PdfReader(ruta)
    except Exception as exc:
        raise ValueError(f"No se pudo leer el PDF {ruta!r}: {exc}") from exc

    if not lector.pages:
        raise ValueError("El PDF no tiene páginas")

    pagina = lector.pages[0]
    mediabox = pagina.mediabox
    mb = (
        float(mediabox.left),
        float(mediabox.bottom),
        float(mediabox.right),
        float(mediabox.top),
    )
    try:
        cropbox = pagina.cropbox
        cb = (
            float(cropbox.left),
            float(cropbox.bottom),
            float(cropbox.right),
            float(cropbox.top),
        )
    except Exception:
        cb = mb

    ancho_visible = cb[2] - cb[0]
    alto_visible = cb[3] - cb[1]
    origen_pt = (cb[0], cb[1])

    rot = 0
    try:
        valor = getattr(pagina, "rotation", None)
        if valor is not None:
            rot = int(valor)
    except Exception:
        rot = 0
    rot = _validar_rotacion(rot)

    return {
        "ancho_pt": ancho_visible,
        "alto_pt": alto_visible,
        "mediabox_pt": mb,
        "cropbox_pt": cb,
        "origen_pt": origen_pt,
        "rotacion": rot,
        "paginas": len(lector.pages),
    }


def inspeccionar_imagen(ruta: str) -> dict:
    """Inspecciona una imagen: tamaño en píxeles y dpi si existe.

    ``dpi`` es ``None`` o tupla ``(dpi_x, dpi_y)``.
    """
    if not os.path.isfile(ruta):
        raise ValueError(f"El archivo de imagen no existe: {ruta!r}")
    try:
        from PIL import Image
    except ImportError as exc:
        raise RuntimeError(
            "Falta la dependencia 'Pillow' para inspeccionar imágenes. "
            "Instálala con: pip install Pillow"
        ) from exc

    try:
        from PIL import ImageOps
        with Image.open(ruta) as imagen:
            # Orientación EXIF aplicada: ancho/alto son los visibles.
            imagen = ImageOps.exif_transpose(imagen)
            ancho, alto = imagen.size
            dpi_crudo = imagen.info.get("dpi")
    except Exception as exc:
        raise ValueError(f"No se pudo leer la imagen {ruta!r}: {exc}") from exc

    dpi = None
    if dpi_crudo:
        try:
            if isinstance(dpi_crudo, (tuple, list)):
                dpi = (float(dpi_crudo[0]), float(dpi_crudo[1]))
            else:
                dpi = (float(dpi_crudo), float(dpi_crudo))
        except Exception:
            dpi = None

    return {"ancho_px": int(ancho), "alto_px": int(alto), "dpi": dpi}


def inspeccionar_archivo(ruta: str) -> dict:
    """Detecta por extensión y delega en PDF o imagen."""
    extension = os.path.splitext(ruta)[1].lower()
    if extension == ".pdf":
        info = inspeccionar_pdf(ruta)
        info["tipo"] = "pdf"
        return info
    if extension in (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif"):
        info = inspeccionar_imagen(ruta)
        info["tipo"] = "imagen"
        return info
    raise ValueError(f"Extensión no soportada para inspección: {extension!r}")