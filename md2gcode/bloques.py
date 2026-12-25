"""Bloques del editor de estructura -> G-code real.

Contrato de entrada: el JSON que exporta ``layout_editor/editor.html``,
``{"blocks": [...], "perfil": {...}}``. Cada bloque trae ``tipo``,
``x``/``y``/``ancho``/``alto`` en unidades de la página del editor
(origen superior izquierdo, Y hacia abajo), ``rotacion`` en grados en
sentido horario visual (CSS, origen de transformación en la esquina
superior izquierda), ``escala`` y ``contenido``/``estilo``.

Mapeo a la máquina (mm, origen inferior izquierdo, Y hacia arriba):
sin calibración, ajuste uniforme sin deformar de la página del perfil
al área del plotter (175x210 mm en portrait, 210x175 en landscape),
centrado en el eje que sobre. ``estilo.tamano`` está en unidades de
página, así que el tamaño en mm es ``tamano * escala * s`` con ``s``
la escala uniforme; con la página por defecto (800x1100) un párrafo
de 26 sale a unos 5.0 mm de caja, usable para pluma. Es fiel al
layout: cambiar la página/tamaños en el editor cambia el tamaño, no
se estira al convertir.

Con ``calibracion`` activa (hoja guía escaneada de fondo en el editor)
el mapeo es 1:1 contra la hoja física, no un ajuste al área: la
página del editor representa el área física que abarca la imagen
(``hoja_ancho_mm``/``hoja_alto_mm``, o ``imagen_*_px / dpi_* * 25.4``
con dpi por eje. Prioridad por eje: mm explícitos > DPI manual >
DPI del archivo (``dpi_archivo_*``, leído por el editor del PNG/JPEG)
> error pidiendo el dato. Si sx y sy difieren más de 0.5 % la
exportación se bloquea: sería deformación, no calibración fina).
``origen_x_mm``/``origen_y_mm`` es dónde cae la esquina inferior
izquierda de esa hoja en coordenadas del plotter (puede ser negativo
si la hoja es más grande que el área útil, p. ej. carta centrada), y
``escala_x``/``escala_y`` es el ajuste fino de registro. La escala
puede ser anisótropa (``sx != sy``): las esquinas de cada bloque y
los separadores caen exactos en mm, el alto del glifo sigue ``sy`` y
el trazo se deforma en x por ``sx/sy`` para conservar el sitio
relativo sobre la guía. ``opacidad`` es solo de la guía en pantalla;
no entra al G-code ni al PDF. Bloque o trazo fuera del área útil es
error, nunca recorte silencioso. La imagen de fondo no viaja en el
JSON, solo su calibración.

La conversión pura (``bloques_a_campos``) solo usa la stdlib. El motor
(TextEngine, fields, writers) se importa dentro de ``render_bloques``
para no ralentizar el arranque del editor: solo se carga al generar.
El texto es plano (sin LaTeX): ``$...$`` se traza literal y la
comprobación de glifos faltantes también va como texto plano.
"""

from __future__ import annotations

import json
import math
import unicodedata
from pathlib import Path

from .escritura_atomica import escribir_bytes_atomico, escribir_texto_atomico

TIPOS = ("titulo", "parrafo", "lista", "codigo", "cita", "separador")
ALINEACIONES = ("left", "center", "right")

_PERFIL_DEFECTO = {
    "pagina": {"ancho": 800.0, "alto": 1100.0},
    "parrafo": {"espacio_renglones": 6.0},
}
_ESTILO_DEFECTO = {"fuente": "sans", "tamano": 26.0,
                   "alineacion": "left", "sangria": 0.0}
_TOL_MM = 0.01

# Español compuesto para la fuente sans (futural): carácter -> (base,
# diacrítico). Mismos trazos que generar_glifos_preview.py, para que
# el motor trace ñ/á/é/í/ó/ú/ü y mayúsculas acentuadas igual que la
# vista previa (futural no los trae y el motor los omitía en silencio).
_ESPANOL = {
    "á": ("a", "agudo"), "é": ("e", "agudo"), "í": ("i", "agudo_sin_punto"),
    "ó": ("o", "agudo"), "ú": ("u", "agudo"), "ü": ("u", "dieresis"),
    "ñ": ("n", "tilde"),
    "Á": ("A", "agudo"), "É": ("E", "agudo"), "Í": ("I", "agudo"),
    "Ó": ("O", "agudo"), "Ú": ("U", "agudo"), "Ü": ("U", "dieresis"),
    "Ñ": ("N", "tilde"),
    "¡": ("!", "invertido"), "¿": ("?", "invertido"),
}


def _caja_trazos(trazos):
    """(x0, x1, y0, y1) de una lista de trazos [(x,y), ...]."""
    xs = [p[0] for t in trazos for p in t]
    ys = [p[1] for t in trazos for p in t]
    return min(xs), max(xs), min(ys), max(ys)


def _mover_trazos(trazos, dx, dy, escala_x=1.0, escala_y=1.0):
    return [[(round(p[0] * escala_x + dx, 4),
              round(p[1] * escala_y + dy, 4)) for p in t]
            for t in trazos]


def _diacritico_trazos(nombre, base_trazos, glifos):
    """Trazos del diacrítico sobre la base, desde trazos futural."""
    x0, x1, _y0, y1 = _caja_trazos(base_trazos)
    centro = (x0 + x1) / 2.0
    suelo = y1 + 0.07
    if nombre in ("agudo", "agudo_sin_punto"):
        fuente = glifos["'"]
        fx0, fx1, fy0, _ = _caja_trazos(fuente)
        return _mover_trazos(fuente, centro - (fx0 + fx1) / 2.0,
                             suelo - fy0)
    if nombre == "dieresis":
        fuente = glifos['"']
        fx0, fx1, fy0, _ = _caja_trazos(fuente)
        return _mover_trazos(fuente, centro - (fx0 + fx1) / 2.0,
                             suelo - fy0)
    if nombre == "tilde":
        fuente = glifos["~"]
        fx0, fx1, fy0, _ = _caja_trazos(fuente)
        ancho = max(0.3, (x1 - x0) * 0.8)
        ex = ancho / (fx1 - fx0)
        return _mover_trazos(fuente, centro - ancho / 2.0 - fx0 * ex,
                             suelo - fy0, escala_x=ex)
    raise ValueError(f"diacrítico desconocido: {nombre}")


def _avance_sans(hf, ch, original):
    """Avance de ch en futural: desplazamiento de una 'A' puesta detrás."""
    origen_a = list(original(hf, "A"))[0][0][0]
    base_count = len(list(original(hf, ch)))
    ambos = list(original(hf, ch + "A"))
    resto = ambos[base_count:]
    if not resto:
        return 0.0
    return round(resto[0][0][0] - origen_a, 4)


def _instalar_composicion_sans():
    """Patchea HersheyFonts.strokes_for_text para componer español en futural.

    Idempotente (marca en la clase). El parche solo compone cuando la
    instancia es futural (se verifica contra la tabla capturada); para
    otra fuente (serif/mono) delega sin tocar. Esto permite tener varias
    fuentes en un mismo proceso sin mezclar acentos.
    """
    from HersheyFonts import HersheyFonts

    if getattr(HersheyFonts, "_md2gcode_espanol", False):
        return

    _original = HersheyFonts.strokes_for_text

    hf = HersheyFonts()
    hf.load_default_font("futural")
    hf.normalize_rendering(1.0)

    ascii_trazos = {}
    for codigo in range(32, 127):
        ch = chr(codigo)
        ascii_trazos[ch] = [list(t) for t in _original(hf, ch)
                            if len(t) >= 2]

    avances = {ch: _avance_sans(hf, ch, _original) for ch in ascii_trazos}

    compuestos = {}
    for ch, (base_ch, nombre) in _ESPANOL.items():
        trazos_base = ascii_trazos.get(base_ch)
        if not trazos_base:
            continue
        if nombre == "invertido":
            x0, x1, y0, y1 = _caja_trazos(trazos_base)
            compuestos[ch] = [
                [(round(x0 + x1 - p[0], 4), round(y0 + y1 - p[1], 4))
                 for p in t] for t in trazos_base]
        else:
            base = trazos_base
            if nombre == "agudo_sin_punto":
                base = [t for t in trazos_base
                        if min(p[1] for p in t) < 0.75]
            diac = _diacritico_trazos(nombre, base, ascii_trazos)
            compuestos[ch] = base + diac
        avances[ch] = avances[base_ch]

    def _escala_instancia(inst):
        """Escala de render de la instancia (normalize_rendering(cap_h)):
        la cima de 'H' vale 1.0 en la tabla capturada."""
        try:
            ys = [p[1] for t in _original(inst, "H") for p in t]
            return max(ys) if ys and max(ys) > 0 else 1.0
        except Exception:
            return 1.0

    def _es_futural(inst, escala):
        try:
            for ch in "aegR":
                trazos = [list(t) for t in _original(inst, ch)]
                cache = ascii_trazos.get(ch) or []
                if len(trazos) != len(cache):
                    return False
                for t, c in zip(trazos, cache):
                    if len(t) != len(c):
                        return False
                    for p, q in zip(t, c):
                        if abs(p[0] / escala - q[0]) > 1e-3 \
                                or abs(p[1] / escala - q[1]) > 1e-3:
                            return False
            return True
        except Exception:
            return False

    def strokes_for_text_con_espanol(self, texto):
        if not any(ch in compuestos for ch in texto):
            yield from _original(self, texto)
            return
        escala = _escala_instancia(self)
        if not _es_futural(self, escala):
            yield from _original(self, texto)
            return
        cursor = 0.0
        for ch in texto:
            if ch in compuestos:
                for trazo in compuestos[ch]:
                    yield [(p[0] * escala + cursor, p[1] * escala)
                           for p in trazo]
                cursor += avances[ch] * escala
            else:
                for trazo in _original(self, ch):
                    yield [(p[0] + cursor, p[1]) for p in trazo]
                cursor += avances.get(ch, 0.0) * escala

    HersheyFonts.strokes_for_text = strokes_for_text_con_espanol
    HersheyFonts._md2gcode_espanol = True


def _chars_sin_glifo(eng, textos, size=10.0):
    """Caracteres distintos (no espacio) que el motor no traza.

    Traza cada carácter con el motor real; si no sale ningún segmento
    (y no es espacio), el carácter se pierde: lo devuelve para que el
    llamador aborte con mensaje claro. Es la comprobación definitiva:
    lo que se valida es lo que el motor dibuja de verdad.
    """
    distintos = []
    for texto, _ in textos:
        for ch in texto:
            if not ch.isspace() and ch not in distintos:
                distintos.append(ch)
    faltan = []
    for ch in distintos:
        try:
            segs = list(eng.segments(ch, size, 0.0, 0.0, align="left",
                                     cell_w=1e6, alto_pagina_mm=1e6,
                                     min_y_mm=-1e6))
        except Exception:
            segs = []
        if not segs:
            faltan.append(ch)
    return faltan



def _numero(valor, nombre, bloque_id):
    if isinstance(valor, bool):
        raise ValueError(f"bloque {bloque_id}: {nombre} no puede ser booleano")
    try:
        f = float(valor)
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"bloque {bloque_id}: {nombre} debe ser numérico; recibido {valor!r}"
        ) from exc
    if not math.isfinite(f):
        raise ValueError(f"bloque {bloque_id}: {nombre} debe ser finito")
    return f


def _fusionar(base, extra):
    salida = dict(base)
    if isinstance(extra, dict):
        for k, v in extra.items():
            if isinstance(v, dict) and isinstance(salida.get(k), dict):
                salida[k] = _fusionar(salida[k], v)
            else:
                salida[k] = v
    return salida


def cargar_layout(texto):
    """Parsea y normaliza el JSON ``{blocks, perfil}`` del editor.

    Acepta también una lista de bloques a secas (perfil por defecto).
    Fusiona los defaults de perfil y de estilo por bloque sin perder
    claves. Lanza ValueError con el id del bloque si algo no valida.
    """
    try:
        datos = json.loads(texto) if isinstance(texto, (str, bytes)) else texto
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON de bloques inválido: {exc}") from exc
    if isinstance(datos, list):
        datos = {"blocks": datos}
    if not isinstance(datos, dict) or not isinstance(datos.get("blocks"), list):
        raise ValueError("el layout debe ser {blocks: [...], perfil: {...}}")
    if not datos["blocks"]:
        raise ValueError("el layout no contiene bloques")

    if datos.get("perfil") is not None and not isinstance(datos["perfil"], dict):
        raise ValueError("perfil debe ser un objeto")
    perfil = _fusionar(_PERFIL_DEFECTO, datos.get("perfil"))
    if not isinstance(perfil.get("pagina"), dict):
        raise ValueError("perfil.pagina debe ser un objeto")
    if not isinstance(perfil.get("parrafo"), dict):
        raise ValueError("perfil.parrafo debe ser un objeto")
    espacio = _numero(perfil["parrafo"].get("espacio_renglones", 6.0),
                      "perfil.parrafo.espacio_renglones", "-")
    if espacio < 0:
        raise ValueError("perfil.parrafo.espacio_renglones no puede ser negativo")
    perfil["parrafo"]["espacio_renglones"] = espacio
    pagina = perfil["pagina"]
    for clave in ("ancho", "alto"):
        valor = _numero(pagina.get(clave), f"perfil.pagina.{clave}", "-")
        if valor <= 0:
            raise ValueError(f"perfil.pagina.{clave} debe ser positivo")
        pagina[clave] = valor
    perfil["pagina"] = pagina

    # Calibración de hoja guía: hermana de blocks/perfil en el JSON
    # exportado; se acepta también dentro de perfil por compatibilidad.
    cruda_cal = datos.get("calibracion")
    if cruda_cal is None:
        cruda_cal = perfil.pop("calibracion", None)
    else:
        perfil.pop("calibracion", None)
    calibracion = _normalizar_calibracion(cruda_cal)

    bloques = []
    ids = set()
    for i, crudo in enumerate(datos["blocks"]):
        if not isinstance(crudo, dict):
            raise ValueError(f"bloque nº {i + 1}: debe ser un objeto")
        bid = str(crudo.get("id") or f"b{i}")
        if bid in ids:
            raise ValueError(f"bloque {bid}: id duplicado")
        ids.add(bid)
        tipo = crudo.get("tipo")
        if tipo not in TIPOS:
            raise ValueError(f"bloque {bid}: tipo inválido {tipo!r} "
                             f"(válidos: {', '.join(TIPOS)})")
        b = {"id": bid, "tipo": tipo}
        for clave in ("x", "y", "ancho", "alto"):
            b[clave] = _numero(crudo.get(clave), clave, bid)
        if b["ancho"] <= 0 or b["alto"] <= 0:
            raise ValueError(f"bloque {bid}: ancho y alto deben ser positivos")
        b["rotacion"] = _numero(crudo.get("rotacion", 0.0), "rotacion", bid) % 360.0
        b["escala"] = _numero(crudo.get("escala", 1.0), "escala", bid)
        if b["escala"] <= 0:
            raise ValueError(f"bloque {bid}: escala debe ser positiva")
        contenido = crudo.get("contenido", "")
        if isinstance(contenido, list):
            if not all(isinstance(x, str) for x in contenido):
                raise ValueError(f"bloque {bid}: contenido lista debe ser de textos")
        elif not isinstance(contenido, str):
            raise ValueError(f"bloque {bid}: contenido debe ser texto o lista")
        b["contenido"] = contenido
        if crudo.get("estilo") is not None and not isinstance(crudo["estilo"], dict):
            raise ValueError(f"bloque {bid}: estilo debe ser un objeto")
        estilo = _fusionar(_ESTILO_DEFECTO, crudo.get("estilo"))
        estilo["tamano"] = _numero(estilo.get("tamano"), "estilo.tamano", bid)
        if estilo["tamano"] <= 0:
            raise ValueError(f"bloque {bid}: estilo.tamano debe ser positivo")
        if estilo.get("alineacion") not in ALINEACIONES:
            raise ValueError(f"bloque {bid}: alineacion inválida "
                             f"{estilo.get('alineacion')!r}")
        b["estilo"] = estilo
        bloques.append(b)
    return {"blocks": bloques, "perfil": perfil,
            "calibracion": calibracion}


def _cal_numero(cal, clave, defecto=None):
    if cal.get(clave) is None:
        return defecto
    return _numero(cal[clave], f"calibracion.{clave}", "-")


def _normalizar_calibracion(cruda):
    """Valida la calibración de hoja guía; None si no hay o está inactiva.

    Devuelve el dict normalizado con ``hoja_ancho_mm``/``hoja_alto_mm``
    ya derivados (de mm directos o de px/dpi por eje).
    """
    if cruda is None:
        return None
    if not isinstance(cruda, dict):
        raise ValueError("calibracion debe ser un objeto")
    if not cruda.get("activa", True):
        return None
    cal = {}
    for clave in ("hoja_ancho_mm", "hoja_alto_mm", "dpi_x", "dpi_y",
                  "dpi_archivo_x", "dpi_archivo_y",
                  "imagen_ancho_px", "imagen_alto_px"):
        valor = _cal_numero(cruda, clave)
        if valor is not None and valor <= 0:
            raise ValueError(f"calibracion.{clave} debe ser positivo")
        cal[clave] = valor
    # Tamaño físico por eje: mm directo manda sobre px/dpi.
    for eje, mm, px, dpi, dpi_arch in (
            ("ancho", "hoja_ancho_mm", "imagen_ancho_px", "dpi_x",
             "dpi_archivo_x"),
            ("alto", "hoja_alto_mm", "imagen_alto_px", "dpi_y",
             "dpi_archivo_y")):
        if cal[mm] is None:
            dpi_efectivo = cal[dpi] if cal[dpi] is not None else cal[dpi_arch]
            if cal[px] is None or dpi_efectivo is None:
                raise ValueError(
                    f"calibracion: falta el {eje} físico de la hoja "
                    f"({mm}, o {px} + {dpi}/{dpi_arch}); "
                    "escribe el tamaño en mm o los DPI del escaneo")
            if dpi_efectivo < 150:
                raise ValueError(f"calibracion: DPI {dpi_efectivo:g} <150 en {eje}; escribe mm fisicos confirmados")
            cal[mm] = cal[px] / dpi_efectivo * 25.4
    cal["origen_x_mm"] = _cal_numero(cruda, "origen_x_mm", 0.0)
    cal["origen_y_mm"] = _cal_numero(cruda, "origen_y_mm", 0.0)
    for clave in ("escala_x", "escala_y"):
        cal[clave] = _cal_numero(cruda, clave, 1.0)
        if cal[clave] <= 0:
            raise ValueError(f"calibracion.{clave} debe ser positiva")
    cal["opacidad"] = _cal_numero(cruda, "opacidad", 0.45)
    if not (0.0 <= cal["opacidad"] <= 1.0):
        raise ValueError("calibracion.opacidad debe estar entre 0 y 1")
    cal["origen_confirmado"] = bool(cruda.get("origen_confirmado"))
    if not cal["origen_confirmado"]:
        raise ValueError("calibracion: confirma explicitamente el origen propuesto antes de exportar")
    cal["activa"] = True
    return cal


def transformacion(layout, area_w=175.0, area_h=210.0):
    """Página del editor -> mm del plotter: {sx, sy, ox, oy, ...}.

    Un punto de página (px, py) con origen superior izquierdo cae en
    ``(ox + px*sx, oy + (pag_h - py)*sy)`` mm. Sin calibración es el
    ajuste uniforme centrado de siempre (sx == sy); con calibración
    activa es el mapeo 1:1 de la hoja guía (ver docstring del módulo).
    """
    datos = cargar_layout(layout)
    pag_w = datos["perfil"]["pagina"]["ancho"]
    pag_h = datos["perfil"]["pagina"]["alto"]
    area_w = _numero(area_w, "area_w", "-")
    area_h = _numero(area_h, "area_h", "-")
    if area_w <= 0 or area_h <= 0:
        raise ValueError("el área debe ser positiva")
    cal = datos["calibracion"]
    if cal is None:
        s = min(area_w / pag_w, area_h / pag_h)
        return {"sx": s, "sy": s,
                "ox": (area_w - pag_w * s) / 2.0,
                "oy": (area_h - pag_h * s) / 2.0,
                "pag_w": pag_w, "pag_h": pag_h, "calibrada": False}
    sx = cal["hoja_ancho_mm"] * cal["escala_x"] / pag_w
    sy = cal["hoja_alto_mm"] * cal["escala_y"] / pag_h
    if abs(sx - sy) / max(sx, sy) > 0.005:
        raise ValueError(
            f"calibracion: sx={sx:.4f} y sy={sy:.4f} difieren más de "
            "0.5 %; el escaneo se deformaría. Revisa tamaño mm/DPI "
            "de la hoja antes de exportar")
    return {"sx": sx, "sy": sy,
            "ox": cal["origen_x_mm"], "oy": cal["origen_y_mm"],
            "pag_w": pag_w, "pag_h": pag_h, "calibrada": True,
            "hoja_ancho_mm": cal["hoja_ancho_mm"],
            "hoja_alto_mm": cal["hoja_alto_mm"],
            "escala_x": cal["escala_x"], "escala_y": cal["escala_y"]}


def _texto_bloque(b):
    contenido = b["contenido"]
    if b["tipo"] == "lista":
        items = contenido if isinstance(contenido, list) else [contenido]
        texto = "\n".join(f"- {item}" for item in items)
    elif isinstance(contenido, list):
        texto = "\n".join(contenido)
    else:
        texto = contenido
    # NFC como la vista previa: un acento descompuesto (NFD) compone al
    # mismo glifo compuesto en vez de perderse o dar error.
    return unicodedata.normalize("NFC", texto)


def _alto_renglon_px(b, perfil):
    """Distancia base a base en unidades de página, como estima _layout."""
    tam = b["estilo"]["tamano"]
    if b["tipo"] == "titulo":
        return 1.4 * tam
    if b["tipo"] in ("parrafo", "lista", "cita"):
        espacio = _numero((perfil.get("parrafo") or {}).get(
            "espacio_renglones", 6.0), "perfil.parrafo.espacio_renglones", b["id"])
        return 1.2 * tam + espacio
    return 1.2 * tam


def bloques_a_campos(layout, area_w=175.0, area_h=210.0):
    """Conversión pura bloques -> (campos fields.py, segmentos separador).

    Los separadores vuelven como pares de puntos en mm ``[(x1,y1),(x2,y2)]``
    porque no son texto. Lanza ValueError si algún bloque (con su
    rotación y escala) sale del área: nada de recorte silencioso.
    """
    datos = cargar_layout(layout)
    perfil = datos["perfil"]
    tr = transformacion(datos, area_w, area_h)
    pag_h, sx, sy, ox, oy = tr["pag_h"], tr["sx"], tr["sy"], tr["ox"], tr["oy"]
    area_w = _numero(area_w, "area_w", "-")
    area_h = _numero(area_h, "area_h", "-")

    campos = []
    separadores = []
    for b in datos["blocks"]:
        esc = b["escala"]
        rad = math.radians(b["rotacion"])
        cos_r, sin_r = math.cos(rad), math.sin(rad)

        def a_mm(lx, ly, b=b, esc=esc, cos_r=cos_r, sin_r=sin_r):
            # Local (sin escalar) -> escala -> rotación horaria visual en
            # coords de pantalla (Y abajo) sobre la esquina del bloque.
            dx = (lx * cos_r - ly * sin_r) * esc
            dy = (lx * sin_r + ly * cos_r) * esc
            return (ox + (b["x"] + dx) * sx,
                    oy + (pag_h - (b["y"] + dy)) * sy)

        for lx, ly in ((0, 0), (b["ancho"], 0), (0, b["alto"]),
                       (b["ancho"], b["alto"])):
            px, py = a_mm(lx, ly)
            if not (-_TOL_MM <= px <= area_w + _TOL_MM
                    and -_TOL_MM <= py <= area_h + _TOL_MM):
                raise ValueError(
                    f"bloque {b['id']}: sale del área {area_w:g}x{area_h:g} mm "
                    f"(esquina en {px:.2f}, {py:.2f}); sin paginación en v1")

        if b["tipo"] == "separador":
            separadores.append([a_mm(0, b["alto"] / 2.0),
                                a_mm(b["ancho"], b["alto"] / 2.0)])
            continue

        texto = _texto_bloque(b)
        if not texto.strip():
            continue
        tam = b["estilo"]["tamano"]
        # El alto del glifo sigue sy; el layout horizontal se hace en
        # unidades de página escaladas por sy (wrap fiel a la vista) y
        # el trazo se deforma en x por sx/sy al pasar a mm, para que
        # cada punto conserve su sitio relativo sobre la guía.
        size = tam * esc * sy
        if not (0.5 <= size <= 50.0):
            raise ValueError(f"bloque {b['id']}: tamaño resultante {size:.2f} mm "
                             "fuera de 0.5-50 mm")
        align = b["estilo"]["alineacion"]
        ancla_x = {"left": 0.0, "center": b["ancho"] / 2.0,
                   "right": b["ancho"]}[align]
        # En fields.py la y del campo es la base de la primera línea y el
        # glifo sube `size` desde ahí; el ancla local va a `tamano` del
        # borde superior del bloque.
        fx, fy = a_mm(ancla_x, tam)
        campo = {
            "x": fx, "y": fy, "text": texto, "size": size,
            "align": align,
            # CSS horario visual = antihorario negativo en mm (Y arriba).
            "angle": -b["rotacion"],
            "line_height": _alto_renglon_px(b, perfil) * esc * sy,
            "_bloque_id": b["id"],
            "_alto_mm": b["alto"] * esc * sy,
            "_ancho_mm": b["ancho"] * esc * sy,
            "_ancho_fisico_mm": b["ancho"] * esc * sx,
            "_alto_fisico_mm": b["alto"] * esc * sy,
            "_tipo": b["tipo"],
            "_origen_mm": a_mm(0, 0),
            "_rotacion": b["rotacion"],
            "_transformacion": tr,
            "_bloque_xy": (b["x"], b["y"]),
            "_escala": esc,
        }
        if b["tipo"] != "codigo":
            campo["max_width"] = b["ancho"] * esc * sy
        campos.append(campo)
    return campos, separadores


def _lineas_campo(eng, texto, max_width, size):
    lineas = []
    for parrafo in texto.split("\n"):
        if max_width and parrafo.strip():
            envueltas = eng.wrap(parrafo.split(), max_width, size)
            lineas.extend(" ".join(w) for w in envueltas)
        else:
            lineas.append(parrafo)
    return lineas


def _segmentos_sin_recorte(eng, lineas, size, line_height, align, ancho_mm):
    """Trazos en marco local (x derecha, y arriba, origen en el borde
    superior izquierdo de la caja) sin clamp ni compresión del motor:
    se ensancha temporalmente el área global y se restaura al salir.
    Girar después, ya en mm de página, evita que una línea larga
    rotada se comprima contra el borde antes de girar."""
    from . import config
    from .model import Segment

    guardado = (config.AREA_W, config.AREA_H, config.CX1, config.CY1, config.CW)
    config.AREA_W = config.AREA_H = 1.0e6
    config.CX1 = config.CY1 = config.CW = 1.0e6
    try:
        segs = []
        for i, linea in enumerate(lineas):
            if not linea.strip():
                continue
            segs.extend(eng.segments(
                linea, size, 0.0, -i * line_height,
                align=align, cell_w=ancho_mm,
                alto_pagina_mm=1.0e6, min_y_mm=-1.0e6))
        return [Segment(list(s.pts)) for s in segs]
    finally:
        (config.AREA_W, config.AREA_H, config.CX1,
         config.CY1, config.CW) = guardado


def _motor(font_key, font_path, human_jitter):
    from .fonts import FONTS, TextEngine
    from .jitter import HumanJitterConfig

    jitter = human_jitter if human_jitter is not None else HumanJitterConfig(
        enabled=False)
    pide_custom = bool(font_path) or bool(FONTS.get(font_key, {}).get("custom"))
    if not pide_custom:
        # Determinista sin importar el orden: la composición solo actúa
        # en instancias futural (sans; classic comparte esos glifos).
        _instalar_composicion_sans()
    eng = TextEngine(font_key, jitter=jitter, font_path=font_path)
    if pide_custom and getattr(eng, "_custom", None) is None:
        raise ValueError(
            f"no se pudo cargar la fuente personalizada pedida "
            f"(font={font_key!r}, font_path={font_path!r}); no se traza "
            "con la fuente de respaldo")
    return eng


def _comprobar_faltantes(eng, textos, ruta_plantilla, font_key=None,
                         font_path=None):
    """Ningún carácter se pierde en silencio.

    ``textos``: lista de ``(texto, etiqueta)`` (p. ej. "bloque b3").
    Con fuente personalizada comprueba contra la plantilla
    (``_fal.comprobar_documento``) como antes. Con fuente integrada
    (sans/futural, serif, mono) traza cada carácter distinto con una
    instancia limpia del motor y exige al menos un segmento: si un
    carácter no produce ninguno (y no es espacio) lanza ``ValueError``
    nombrándolo y con los bloques/campos afectados, sin escribir salida.
    """
    if getattr(eng, "_custom", None) is not None:
        from . import faltantes as _fal
        from .api import FaltantesError
        ruta = ruta_plantilla or "plantilla_faltantes.json"
        faltan = _fal.comprobar_documento(
            [(t, False) for t, _ in textos], eng._custom, ruta,
            fuente_ref=eng._custom)
        if faltan:
            raise FaltantesError(faltan, ruta)
        return
    from .fonts import TextEngine
    from .jitter import HumanJitterConfig
    eng_limpio = TextEngine(font_key or "sans",
                            jitter=HumanJitterConfig(enabled=False),
                            font_path=font_path)
    faltan = _chars_sin_glifo(eng_limpio, textos)
    if faltan:
        etiquetas = []
        for ch in faltan:
            for texto, etiqueta in textos:
                if ch in texto and etiqueta not in etiquetas:
                    etiquetas.append(etiqueta)
        raise ValueError(
            "glifo no disponible en la fuente: " +
            ", ".join(f"{ch!r} (U+{ord(ch):04X})" for ch in faltan) +
            "; no se escribe salida. Bloques/campos afectados: " +
            ", ".join(etiquetas))


def _validar_dentro(segs, que="salida"):
    """Error si algún trazo sale del área útil: nada de recorte."""
    from . import config

    for seg in segs:
        for px, py in seg.pts:
            if not (-_TOL_MM <= px <= config.AREA_W + _TOL_MM
                    and -_TOL_MM <= py <= config.AREA_H + _TOL_MM):
                raise ValueError(
                    f"trazo fuera del área {config.AREA_W:g}x{config.AREA_H:g} mm "
                    f"en ({px:.2f}, {py:.2f}); no se emite {que} fuera de máquina")


def _escribir_gcode(segs, font_key, merge_gap, separadores=()):
    from .model import Segment
    from .optimize import process_segments
    from .writers import GCodeWriter

    segs = process_segments(segs, merge_gap)
    # Separadores después del merge: que no se suelden a trazos cercanos.
    segs.extend(Segment(list(puntos)) for puntos in separadores)
    _validar_dentro(segs, "G-code")
    writer = GCodeWriter(page=1, font_name=font_key)
    writer.header()
    writer.emit(segs)
    writer.footer()
    return writer.get()


def _segmentos_bloques(layout, font_key="sans", font_path=None,
                       orientation="portrait", human_jitter=None,
                       ruta_plantilla=None, comprobar_faltantes=True):
    """Layout -> (segmentos mm, separadores mm, avisos), sin escribir.

    Reutiliza el motor real (TextEngine), dibujando cada bloque en su
    marco local sin recorte y transformando los trazos a mm con la
    misma transformación página->mm de ``bloques_a_campos`` (ajuste
    uniforme o calibración 1:1 de hoja guía). G-code y PDF salen de
    estos mismos segmentos: mismos lugares en ambas salidas.
    """
    from . import config
    from .model import Segment

    config._configure_page(orientation)
    campos, separadores = bloques_a_campos(layout, config.AREA_W, config.AREA_H)
    eng = _motor(font_key, font_path, human_jitter)
    if comprobar_faltantes:
        _comprobar_faltantes(
            eng, [(c["text"], c["_bloque_id"]) for c in campos],
            ruta_plantilla, font_key=font_key, font_path=font_path)

    avisos = []
    segs = []
    for campo in campos:
        bid = campo["_bloque_id"]
        alto_mm = campo["_alto_mm"]
        ancho_mm = campo["_ancho_mm"]
        tipo = campo["_tipo"]
        if tipo == "codigo":
            lineas = campo["text"].split("\n")
            for linea in lineas:
                if linea.strip() and eng.text_width(linea, campo["size"]) > ancho_mm + _TOL_MM:
                    raise ValueError(
                        f"bloque {bid}: línea de código más ancha que la caja "
                        f"({eng.text_width(linea, campo['size']):.2f} > "
                        f"{ancho_mm:.2f} mm); no se recorta en silencio")
        else:
            lineas = _lineas_campo(eng, campo["text"], campo["max_width"],
                                   campo["size"])
            necesario = len(lineas) * campo["line_height"]
            if necesario > alto_mm + _TOL_MM:
                avisos.append(
                    f"bloque {bid}: el texto envuelto ocupa {necesario:.1f} mm "
                    f"y la caja mide {alto_mm:.1f} mm; puede solapar el "
                    "bloque siguiente (colisiones pendientes)")
        locales = _segmentos_sin_recorte(
            eng, lineas, campo["size"], campo["line_height"],
            campo["align"], ancho_mm)
        # Local (mm escalados por sy, y arriba, origen esquina superior
        # izquierda) -> unidades de página sin escalar -> rotación
        # horaria visual sobre esa esquina -> mm con sx/sy. Con sx==sy
        # es idéntico a la transformación uniforme de siempre.
        tr = campo["_transformacion"]
        esc = campo["_escala"]
        bx, by = campo["_bloque_xy"]
        rad = math.radians(campo["_rotacion"])
        cos_r, sin_r = math.cos(rad), math.sin(rad)
        for seg in locales:
            puntos = []
            for lx, ly in seg.pts:
                px = lx / (tr["sy"] * esc)
                py = -ly / (tr["sy"] * esc)
                dx = (px * cos_r - py * sin_r) * esc
                dy = (px * sin_r + py * cos_r) * esc
                puntos.append((tr["ox"] + (bx + dx) * tr["sx"],
                               tr["oy"] + (tr["pag_h"] - (by + dy)) * tr["sy"]))
            segs.append(Segment(puntos))

    return segs, separadores, avisos


def render_bloques(layout, font_key="sans", font_path=None,
                   orientation="portrait", merge_gap=0.0,
                   human_jitter=None, ruta_plantilla=None,
                   comprobar_faltantes=True):
    """Layout del editor -> (gcode, avisos). Una sola página.

    GCodeWriter sobre los segmentos de ``_segmentos_bloques``, con la
    comprobación de glifos faltantes como texto plano (aborta con
    FaltantesError y plantilla, sin G-code a medias). Sin jitter salvo
    que se pase explícito: el editor promete la posición que el
    usuario acomodó sobre la guía.
    """
    segs, separadores, avisos = _segmentos_bloques(
        layout, font_key=font_key, font_path=font_path,
        orientation=orientation, human_jitter=human_jitter,
        ruta_plantilla=ruta_plantilla,
        comprobar_faltantes=comprobar_faltantes)
    return _escribir_gcode(segs, font_key, merge_gap, separadores), avisos


_PT_POR_MM = 72.0 / 25.4


def render_bloques_pdf(layout, font_key="sans", font_path=None,
                       orientation="portrait", merge_gap=0.0,
                       human_jitter=None, ruta_plantilla=None,
                       comprobar_faltantes=True):
    """Layout del editor -> (pdf_bytes, avisos), página 1:1.

    PDF vectorial de una página 1:1. Sin calibración, MediaBox del
    área útil (175x210 mm portrait) y coordenadas del plotter. Con
    calibración de hoja guía, MediaBox = hoja física y cada punto se
    pasa de plotter a hoja: hoja=(plotter-origen)/escala, así impreso
    al 100 % cae sobre el mismo lugar del escaneo/plantilla. Los
    segmentos son los mismos del G-code; sin recorte silencioso.
    """
    from . import config
    from .model import Segment
    from .optimize import process_segments

    segs, separadores, avisos = _segmentos_bloques(
        layout, font_key=font_key, font_path=font_path,
        orientation=orientation, human_jitter=human_jitter,
        ruta_plantilla=ruta_plantilla,
        comprobar_faltantes=comprobar_faltantes)
    segs = process_segments(segs, merge_gap)
    segs.extend(Segment(list(puntos)) for puntos in separadores)
    _validar_dentro(segs, "PDF")

    cal = cargar_layout(layout)["calibracion"]
    if cal is not None:
        hoja_w, hoja_h = cal["hoja_ancho_mm"], cal["hoja_alto_mm"]
        segs = [Segment([((x - cal["origen_x_mm"]) / cal["escala_x"],
                           (y - cal["origen_y_mm"]) / cal["escala_y"])
                          for x, y in seg.pts]) for seg in segs]
        for seg in segs:
            for px, py in seg.pts:
                if not (-_TOL_MM <= px <= hoja_w + _TOL_MM
                        and -_TOL_MM <= py <= hoja_h + _TOL_MM):
                    raise ValueError(
                        f"trazo fuera de la hoja física {hoja_w:g}x"
                        f"{hoja_h:g} mm en PDF ({px:.2f}, {py:.2f})")
    else:
        hoja_w, hoja_h = config.AREA_W, config.AREA_H
    ancho_pt = hoja_w * _PT_POR_MM
    alto_pt = hoja_h * _PT_POR_MM
    cmds = [f"{0.3 * _PT_POR_MM:.3f} w", "1 J", "1 j", "0 G"]
    for seg in segs:
        if len(seg.pts) < 2:
            continue
        x0, y0 = seg.pts[0]
        cmds.append(f"{x0 * _PT_POR_MM:.3f} {y0 * _PT_POR_MM:.3f} m")
        for x, y in seg.pts[1:]:
            cmds.append(f"{x * _PT_POR_MM:.3f} {y * _PT_POR_MM:.3f} l")
        cmds.append("S")
    stream = ("\n".join(cmds) + "\n").encode("ascii")
    objs = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 "
            + f"{ancho_pt:.3f} {alto_pt:.3f}".encode()
            + b"] /Contents 4 0 R >>"),
        4: (b"<< /Length " + str(len(stream)).encode()
            + b" >>\nstream\n" + stream + b"endstream"),
    }
    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0] * 5
    for obj_id in range(1, 5):
        offsets[obj_id] = len(out)
        out += f"{obj_id} 0 obj\n".encode() + objs[obj_id] + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 5\n0000000000 65535 f \n"
    for obj_id in range(1, 5):
        out += f"{offsets[obj_id]:010d} 00000 n \n".encode()
    out += (b"trailer\n<< /Size 5 /Root 1 0 R >>\nstartxref\n"
            + str(xref).encode() + b"\n%%EOF\n")
    return bytes(out), avisos


def campos_a_gcode(campos, font_key="sans", font_path=None,
                   orientation="portrait", merge_gap=0.0,
                   human_jitter=None, ruta_plantilla=None,
                   comprobar_faltantes=True):
    """Campos mm del editor de coordenadas -> G-code de una página.

    Misma semántica que fields.py (x/y ancla según align, y base de la
    primera línea, angle antihorario), pero dibujando en marco local
    sin recorte y validando el bbox final: texto que sale del área es
    error, no compresión silenciosa. merge_gap 0 por defecto para no
    soldar trazos en un relleno por coordenadas exactas.
    """
    from . import config
    from .coordenadas import validar_campo
    from .model import Segment

    config._configure_page(orientation)
    validados = [validar_campo(c) for c in campos]
    if not validados:
        raise ValueError("no hay campos para generar")
    eng = _motor(font_key, font_path, human_jitter)
    if comprobar_faltantes:
        _comprobar_faltantes(
            eng, [(c["text"], f"campo {i}")
                  for i, c in enumerate(validados, 1)],
            ruta_plantilla, font_key=font_key, font_path=font_path)

    segs = []
    for i, campo in enumerate(validados, 1):
        size = campo["size"]
        line_height = campo.get("line_height", size * (1.0 + config.LINE_GAP_RATIO))
        lineas = _lineas_campo(eng, campo["text"], campo.get("max_width"), size)
        rad = math.radians(campo.get("angle", 0.0))
        cos_r, sin_r = math.cos(rad), math.sin(rad)
        for n, linea in enumerate(lineas):
            if not linea.strip():
                continue
            ancho_linea = eng.text_width(linea, size)
            align = campo.get("align", "left")
            dx = {"left": 0.0, "center": -ancho_linea / 2.0,
                  "right": -ancho_linea}[align]
            locales = _segmentos_sin_recorte(
                eng, [linea], size, line_height, "left", 0.0)
            for seg in locales:
                puntos = []
                for lx, ly in seg.pts:
                    lx2 = lx + dx
                    # Local: borde superior en ly=0; en el campo el
                    # borde superior va `size` sobre la base (ancla).
                    ly2 = ly + size - n * line_height
                    puntos.append((campo["x"] + lx2 * cos_r - ly2 * sin_r,
                                   campo["y"] + lx2 * sin_r + ly2 * cos_r))
                for px, py in puntos:
                    if not (-_TOL_MM <= px <= config.AREA_W + _TOL_MM
                            and -_TOL_MM <= py <= config.AREA_H + _TOL_MM):
                        raise ValueError(
                            f"campo nº {i} ({campo['text']!r}): el texto sale "
                            f"del área {config.AREA_W:g}x{config.AREA_H:g} mm; "
                            "no se recorta en silencio")
                segs.append(Segment(puntos))
    return _escribir_gcode(segs, font_key, merge_gap)


def generar_gcode_bloques(ruta_json, ruta_salida, **kwargs):
    """Lee el JSON del editor y escribe el .gcode solo si el render acabó.

    Devuelve (ruta_salida, avisos). Si faltan glifos o un bloque sale
    del área, no queda archivo a medias.
    """
    texto = Path(ruta_json).read_text(encoding="utf-8")
    if "ruta_plantilla" not in kwargs:
        kwargs["ruta_plantilla"] = str(
            Path(ruta_salida).parent / "plantilla_faltantes.json")
    gcode, avisos = render_bloques(texto, **kwargs)
    salida = escribir_texto_atomico(ruta_salida, gcode)
    return salida, avisos


def generar_pdf_bloques(ruta_json, ruta_salida, **kwargs):
    """Como ``generar_gcode_bloques`` pero PDF 1:1 del área útil."""
    texto = Path(ruta_json).read_text(encoding="utf-8")
    if "ruta_plantilla" not in kwargs:
        kwargs["ruta_plantilla"] = str(
            Path(ruta_salida).parent / "plantilla_faltantes.json")
    pdf, avisos = render_bloques_pdf(texto, **kwargs)
    salida = escribir_bytes_atomico(ruta_salida, pdf)
    return salida, avisos
