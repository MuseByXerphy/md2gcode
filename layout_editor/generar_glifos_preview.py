"""Genera los glifos Hershey futural embebidos en ``editor.html`` (E4).

La vista previa de bloques del editor HTML dibuja segmentos SVG, no la
fuente del navegador. Los segmentos salen del mismo paquete que usa el
motor (``hershey-fonts``, fuente ``futural`` = ``sans`` en
``md2gcode/fonts.py``), normalizados a altura de caja 1: cada glifo es
``[avance, [trazo, ...]]`` y cada trazo una lista plana
``[x0, y0, x1, y1, ...]`` en el sistema del motor (y hacia arriba,
línea base en 0.25, cima de mayúscula en 1.0). Multiplicar por el
tamaño da los mismos puntos que ``TextEngine.segments`` sin jitter.

ASCII imprimible (32-126) viene tal cual del paquete. El español
(á é í ó ú ü ñ y mayúsculas, ¡ ¿) NO existe en futural: el motor
``sans`` lo omite en silencio al generar. Aquí se compone desde trazos
futural (base + acento de ``'``, diéresis de ``"``, tilde de ``~``
reescalada, ¡/¿ girando !/? 180°) para que la vista previa muestre el
texto que el usuario escribió; eso no significa que el G-code ``sans``
lo trace hoy (con fuente propia sí, si trae esos glifos). El editor lo
avisa y la documentación lo deja como límite conocido.

Uso: ``python layout_editor/generar_glifos_preview.py [--check]``
reescribe la sección entre GLIFOS-BEGIN/GLIFOS-END de editor.html, o
solo comprueba con ``--check`` que lo embebido coincide con lo
generado (exit 1 si no).
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

HTML = Path(__file__).resolve().parent / "editor.html"
INICIO = "/* GLIFOS-BEGIN (generado por generar_glifos_preview.py; no editar a mano) */"
FIN = "/* GLIFOS-END */"

# Español compuesto: carácter -> (base, diacrítico). El diacrítico se
# construye con trazos futural en _diacritico().
_ESPANOL = {
    "á": ("a", "agudo"), "é": ("e", "agudo"), "í": ("i", "agudo_sin_punto"),
    "ó": ("o", "agudo"), "ú": ("u", "agudo"), "ü": ("u", "dieresis"),
    "ñ": ("n", "tilde"),
    "Á": ("A", "agudo"), "É": ("E", "agudo"), "Í": ("I", "agudo"),
    "Ó": ("O", "agudo"), "Ú": ("U", "agudo"), "Ü": ("U", "dieresis"),
    "Ñ": ("N", "tilde"),
    "¡": ("!", "invertido"), "¿": ("?", "invertido"),
}


def _redondear(valor: float) -> float:
    return round(float(valor), 4)


def _glifos_ascii() -> dict:
    """ASCII imprimible desde el paquete, avance incluido.

    El avance se mide con el desplazamiento que el propio paquete da a
    una 'A' puesta detrás del carácter: es el avance real del motor,
    no una estimación por caja.
    """
    from HersheyFonts import HersheyFonts

    hf = HersheyFonts()
    hf.load_default_font("futural")
    hf.normalize_rendering(1.0)
    origen_a = list(hf.strokes_for_text("A"))[0][0][0]
    glifos = {}
    for codigo in range(32, 127):
        ch = chr(codigo)
        trazos = [[_redondear(x) for punto in trazo for x in punto]
                  for trazo in hf.strokes_for_text(ch) if len(trazo) >= 2]
        ambos = list(hf.strokes_for_text(ch + "A"))
        resto = ambos[len(list(hf.strokes_for_text(ch))):]
        avance = _redondear(resto[0][0][0] - origen_a)
        glifos[ch] = [avance, trazos]
    return glifos


def _caja(trazos):
    xs = [t[i] for t in trazos for i in range(0, len(t), 2)]
    ys = [t[i] for t in trazos for i in range(1, len(t), 2)]
    return min(xs), max(xs), min(ys), max(ys)


def _mover(trazos, dx, dy, escala_x=1.0, escala_y=1.0):
    salida = []
    for trazo in trazos:
        nuevo = []
        for i in range(0, len(trazo), 2):
            nuevo.append(_redondear(trazo[i] * escala_x + dx))
            nuevo.append(_redondear(trazo[i + 1] * escala_y + dy))
        salida.append(nuevo)
    return salida


def _diacritico(nombre, base, glifos):
    """Trazos del diacrítico sobre la base, desde trazos futural."""
    avance, trazos_base = base
    x0, x1, _y0, y1 = _caja(trazos_base)
    centro = (x0 + x1) / 2.0
    # Sobre minúscula (cima 0.75) el diacrítico va de ~0.82 a ~1.0;
    # sobre mayúscula (cima 1.0) sube a ~1.07-1.25, como el '(' del
    # propio futural (1.143) también rebasa la caja.
    suelo = y1 + 0.07
    if nombre in ("agudo", "agudo_sin_punto"):
        fuente = glifos["'"][1]
        fx0, fx1, fy0, _fy1 = _caja(fuente)
        return _mover(fuente, centro - (fx0 + fx1) / 2.0, suelo - fy0)
    if nombre == "dieresis":
        fuente = glifos['"'][1]
        fx0, fx1, fy0, _fy1 = _caja(fuente)
        return _mover(fuente, centro - (fx0 + fx1) / 2.0, suelo - fy0)
    if nombre == "tilde":
        fuente = glifos["~"][1]
        fx0, fx1, fy0, fy1 = _caja(fuente)
        ancho = max(0.3, (x1 - x0) * 0.8)
        escala_x = ancho / (fx1 - fx0)
        return _mover(fuente, centro - ancho / 2.0 - fx0 * escala_x,
                      suelo - fy0, escala_x=escala_x)
    raise ValueError(f"diacrítico desconocido: {nombre}")


def generar_glifos() -> dict:
    """ASCII del paquete + español compuesto, listo para embeber."""
    glifos = _glifos_ascii()
    for ch, (base_ch, nombre) in _ESPANOL.items():
        avance, trazos = glifos[base_ch]
        if nombre == "invertido":
            x0, x1, y0, y1 = _caja(trazos)
            girados = []
            for trazo in trazos:
                nuevo = []
                for i in range(0, len(trazo), 2):
                    nuevo.append(_redondear(x0 + x1 - trazo[i]))
                    nuevo.append(_redondear(y0 + y1 - trazo[i + 1]))
                girados.append(nuevo)
            glifos[ch] = [avance, girados]
            continue
        base_trazos = [list(t) for t in trazos]
        if nombre == "agudo_sin_punto":
            # La í pierde el punto de la i: queda el tallo, y el agudo
            # se apoya sobre el tallo (cima 0.75), no sobre el punto
            # quitado (cima ~1.04, que dejaba el acento flotando alto).
            base_trazos = [t for t in base_trazos
                           if min(t[i] for i in range(1, len(t), 2)) < 0.75]
        glifos[ch] = [avance, base_trazos
                      + _diacritico(nombre, (avance, base_trazos), glifos)]
    return glifos


def seccion_js(glifos: dict) -> str:
    datos = json.dumps(glifos, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"))
    return (f"{INICIO}\n"
            "/* futural (sans del motor) a altura de caja 1: "
            "[avance, [trazo plano x,y,...]]; español compuesto de "
            "base+diacrítico futural (ver generar_glifos_preview.py). */\n"
            f"var GLIFOS_FUTURAL = {datos};\n"
            f"{FIN}")


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    html = HTML.read_text(encoding="utf-8")
    if INICIO not in html or FIN not in html:
        print("editor.html no tiene marcadores GLIFOS-BEGIN/END",
              file=sys.stderr)
        return 2
    antes, resto = html.split(INICIO, 1)
    _viejo, despues = resto.split(FIN, 1)
    nuevo = antes + seccion_js(generar_glifos()) + despues
    if "--check" in argv:
        if nuevo != html:
            print("glifos embebidos desactualizados; corre "
                  "generar_glifos_preview.py", file=sys.stderr)
            return 1
        print("glifos embebidos al día")
        return 0
    # Atómico: temporal en el mismo directorio + os.replace, para no
    # dejar editor.html a medias si algo falla escribiendo.
    fd, temporal = tempfile.mkstemp(dir=str(HTML.parent),
                                    prefix=".editor.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as archivo:
            archivo.write(nuevo)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(temporal, HTML)
    except BaseException:
        try:
            os.unlink(temporal)
        except FileNotFoundError:
            pass
        raise
    print(f"glifos embebidos en {HTML}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
