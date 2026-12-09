#!/usr/bin/env python3
"""Prueba de equivalencia: paquete modular vs md2gcode.py original.

Compara, con la fuente SINTÉTICA (pruebas/mi_letra_ejemplo.json, 3 glifos,
fixture dentro del repo), la salida del original (copiado a un directorio
temporal, sin modificarlo) con la del paquete modular:

  (a) diff textual del G-code (output-format gcode, ambas versiones);
  (b) comparación token a token de los streams de contenido de cada página
      del PDF (con pypdf, descomprimiendo);
  (c) nº de páginas, nº de trazos por página y bounding boxes;
  (d) carta: impares/pares generados por ambas versiones (nº de páginas,
      mediabox, offsets de traslación y streams internos).

Además: casos límite (vacío, tabla que no cabe, BLANCO40 al final de
página, landscape, fuente JSON ausente, LaTeX sin matplotlib, plot con
xrange en notación científica, CRLF, emoji/CJK, LaTeX en lista, fila de
tabla más alta que la página, xrange inválido) y una pasada
opcional con la fuente REAL (solo lectura, sin copiarla; salidas solo en
un directorio temporal; aquí solo se reportan hashes y conteos).

Y cobertura del segundo pase (hallazgos Claude §3/§6): opciones del CLI
realista (--bloques-cero, --trazo-plano, --gotas, --tono), --blank del
CLI del motor, landscape en PDF, setters con valores no
predeterminados, samples enorme acotado, plot con y constante,
BLANCO500, red de seguridad por gráfica, no mutar el jitter del
llamador y estadísticas con LC_ALL=C.

Los casos P1 (plot -1e-3), N3 (fila más alta que la página) y P8
(xrange 0,0) son DIVERGENCIAS DOCUMENTADAS e intencionadas: el modular
corrige un bug del original, así que la salida difiere a propósito
(ver README, "Divergencias intencionadas respecto al original").
Igual para el plot con y constante (el original aborta con TypeError)
y BLANCO500 (el original da 3 páginas, dos vacías; el modular recorta
el blanco a la altura útil y da 2).

La divergencia H1 (Ronda 1) también es intencionada y documentada: tras
un H1 el original dibujaba una línea horizontal de ancho completo
(_hrule) y el modular ya no la dibuja, pero conserva el avance de 4,0 mm.
Esta prueba ignora solo reglas de ancho completo que estén en el original
y falten en el modular, y las CUENTA: el total ignorado en un documento
debe ser igual al nº de bloques H1 de su Markdown; si no cuadra, FALLA.
Un `---` explícito se dibuja en ambos lados y se cancela; si faltara en
uno, el conteo no cuadra (o el modular tendría tinta de más) y FALLA.
Quitar la regla perturba la partición/fusión de trazos cercanos (efecto de
optimize()/merge_segments()): en PDF se admiten vértices a <= 1,25 pt del
trazado del otro motor y en G-code se excluye la banda bajo la regla (ver
las constantes y su justificación más abajo). La sección 7 comprueba con
datos sintéticos que, aun así, un trazo perdido de verdad hace FALLAR.
Ver `contar_h1_markdown`, `gcode_equal_clamped_h1` y
`streams_points_close_h1`.

Al inicio se imprimen y registran los SHA-256 de los tres originales
contra los que se compara.

Los originales deben estar JUNTO al repo, en ../md2gcode
(md2gcode.py, run_realista.py, to_notebookCarta.py) o en la carpeta que
indique MD2GCODE_ORIG_DIR. Si faltan, la prueba FALLA con mensaje claro
indicando la ruta esperada, no da PASA omitiendo checks. El original NO
se incluye en el repo (ver README, "Probar").

Uso:  python3 pruebas/probar_equivalencia.py
      (con el python que tenga las dependencias instaladas; el script
      usa sys.executable, el mismo que lo invoca — sin ruta fija de venv).
Termina imprimiendo PASA o FALLA con el detalle de cada comparación.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import defaultdict
from pathlib import Path

MODULAR_ROOT = Path(__file__).resolve().parent.parent
# Origen de los originales: ../md2gcode por defecto; MD2GCODE_ORIG_DIR lo
# cambia (útil para probar el fallo "no están los originales").
ORIG_SRC = Path(os.environ.get("MD2GCODE_ORIG_DIR") or (MODULAR_ROOT.parent / "md2gcode"))
# Fixture SINTÉTICA dentro del repo (copia de md2gcode-glyphs/ejemplo/,
# 3 glifos de líneas rectas; sin letra real, sin problema de privacidad).
SYNTH_FONT = Path(__file__).resolve().parent / "mi_letra_ejemplo.json"
REAL_FONT = ORIG_SRC / "mi_letra.json"
DOC_PRUEBA = Path(__file__).resolve().parent / "doc_prueba.md"

PY = sys.executable
RESULTS = []  # (nombre, ok, detalle)


def report(nombre, ok, detalle=""):
    RESULTS.append((nombre, ok, detalle))
    print(f"[{'PASA' if ok else 'FALLA'}] {nombre}" + (f" — {detalle}" if detalle else ""))


def run(cmd, cwd, env_extra=None):
    env = dict(os.environ)
    if env_extra:
        env.update(env_extra)
    p = subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=600)
    return p


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ---------------------------------------------------------------------------
# Divergencia H1: regla geométrica y contada.
#
# Tras un H1 el original dibujaba UN segmento horizontal de ancho completo
# (de CX0 a CX1) y avanzaba 4,0 mm. El modular (Ronda 1) conserva el avance
# pero ya no dibuja el segmento. Solo se ignora lo que cumple:
#   (1) geometría: línea horizontal de ancho útil completo (>= 90 % del
#       ancho de página, porque hay márgenes de 1 mm en el PDF realista y
#       de hasta 5 mm en los setters), presente en el original y ausente en
#       el modular. Lo que está en ambos lados (`---`, tablas) se cancela.
#   (2) conteo: el nº de reglas ignoradas se suma POR PÁGINA y el total del
#       documento debe ser IGUAL al nº de bloques H1 de su Markdown.
# ---------------------------------------------------------------------------

ANCHO_REGLA_MIN = 0.9      # fracción del ancho de página
TOL_REGLA_MM = 0.05        # emparejar la misma regla en ambos G-code
BANDA_ALTO_PT = 3.0        # alto máximo de la banda de una regla en PDF
MAX_PUNTOS_SEGMENTO = 2000  # más puntos sin pareja que esto ya es un fallo

# PDF: tolerancia SOLO del fallback por segmentos de _puntos_sin_pareja (la
# comparación token a token y la de puntos siguen en 0,5 pt). Al quitar la
# regla H1, el clamp N1 hace que optimize()/merge_segments() partan o fundan
# distinto la misma tinta, y aparecen vértices de trazo que no coinciden con
# ningún vértice del otro motor aunque están sobre su tinta. Medido (corridas
# locales): a 0,549-1,235 pt del trazado del otro motor (principal p1 0,593;
# BLANCO40 p1 0,549-1,235; fuente real p1 1,011-1,157), mientras que los
# puntos de la regla H1 están a 16-51 pt. 1,25 pt cubre el máximo medido; la
# sección 7 comprueba que un vértice a 1,5 pt (o un trazo perdido) FALLA.
TOL_FALLBACK_SEGMENTOS_PT = 1.25

# G-code: al ignorar una regla H1, los segmentos cortos justo debajo de ella
# quedan perturbados por la misma partición/fusión (medido con letra real en
# p001: 9 de 5021 segmentos, 0,14-0,79 mm, entre Y=150,4 y 182,8 con la regla
# en 192,88 -> 176 celdas, 0,212 %). Solo en las páginas con una regla
# ignorada se excluyen las celdas de la banda [Y-50, Y+2] mm alrededor de
# ella; el resto de la página mantiene el 0,05 % de siempre. Coste conocido:
# dentro de esa banda (una vez por regla ignorada) no se detecta un trazo
# perdido; el detalle de cada comparación informa de las celdas excluidas.
BANDA_REGLA_ABAJO_MM = 50.0
BANDA_REGLA_ARRIBA_MM = 2.0

# TAREA 2 — setters p001 (cap 7, márgenes 5/5/3/3, gap 0.4, seed 7):
# el clamp N1 hace que optimize()/merge_segments() partan o fundan distinto
# la misma tinta al quitar la regla H1, y aparecen celdas de diferencia
# FUERA de la banda [Y-50, Y+2] (medido: diferencias en Y 13,5-121,1 mm;
# p001: 65510 vs 65543 celdas, dif. simétrica 43, 0,066 % de la unión).
# Es el mismo fenómeno que el PDF ya admite con TOL_FALLBACK_SEGMENTOS_PT
# (1,25 pt ≈ 0,44 mm) para los vértices de partición. En G-code se admite
# una celda de diferencia fuera de la banda SOLO si está a <= TOL_PARTICION_MM
# de una celda del otro conjunto (es decir, sobre la misma tinta, partida
# o fusionada de otra forma). Un trazo perdido de verdad está a > 0,5 mm
# de cualquier trazo del otro motor y SIGUE contando: las autopruebas de
# la sección 7 (trazo perdido, `---` ausente, regla de más) deben seguir
# FALLANDO y lo hacen. El umbral global 0,05 % NO cambia: se aplica sobre
# las celdas que quedan tras admitir la partición.
TOL_PARTICION_MM = 0.5


def contar_h1_markdown(path: Path) -> int:
    """Nº de bloques H1 (líneas que empiezan por exactamente un '# ') en un
    .md, ignorando bloques de código ```...```. Determinista y sin depender
    del motor: es el patrón que define un H1 en Markdown."""
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0
    in_code = False
    n = 0
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if re.match(r"^#\s+\S", line):
            n += 1
    return n


def _reglas_gcode(path: Path, w: float, h: float):
    """Movimientos G1 horizontales de ancho completo de un .gcode (tras el
    clamp N1): lista de (nº de línea, y, x_min, x_max)."""
    reglas = []
    cur = None
    for i, line in enumerate(path.read_text().splitlines()):
        m = re.match(r"^G[01] X(-?\d+\.\d+) Y(-?\d+\.\d+)", line)
        if not m:
            continue
        p = (min(max(float(m.group(1)), 0.0), w),
             min(max(float(m.group(2)), 0.0), h))
        if (line.startswith("G1") and cur is not None
                and abs(p[1] - cur[1]) <= 0.001
                and abs(p[0] - cur[0]) >= ANCHO_REGLA_MIN * w):
            reglas.append((i, p[1], min(cur[0], p[0]), max(cur[0], p[0])))
        cur = p
    return reglas


def _celdas_cerca(celdas, otras, tol_celdas: int) -> set:
    """Subconjunto de `celdas` que tiene alguna celda de `otras` a distancia
    de Chebyshev <= tol_celdas (en celdas de la rejilla de 0,05 mm). Sirve
    para admitir los vértices de partición que el clamp N1 añade al
    fusionar/partir distinto la misma tinta (TAREA 2)."""
    if not celdas or not otras:
        return set()
    rejilla = defaultdict(list)
    for (x, y) in otras:
        rejilla[(x, y)].append((x, y))
    # Rejilla de bloques para acelerar la búsqueda: indexamos las celdas
    # del otro conjunto y consultamos las (2*tol+1)^2 vecinas de cada una.
    cercanas = set()
    t = int(tol_celdas)
    for (x, y) in celdas:
        encontrada = False
        for dx in range(-t, t + 1):
            for dy in range(-t, t + 1):
                if (x + dx, y + dy) in rejilla:
                    encontrada = True
                    break
            if encontrada:
                break
        if encontrada:
            cercanas.add((x, y))
    return cercanas


def gcode_equal_clamped_h1(a: Path, b: Path, w: float, h: float):
    """Compara UNA página. Pasos:
      1) reglas de ancho completo en el original (a) y en el modular (b);
      2) se emparejan una a una las que están en ambos (`---`, tablas);
      3) una regla del modular sin pareja -> FALLA;
      4) las del original sin pareja son candidatas H1: se rasteriza el
         original SIN esos movimientos, se excluye la banda perturbada por
         la regla (BANDA_REGLA_*) y el resto debe coincidir con la
         tolerancia de 0,05 % de la unión que ya usaba la suite. Una página
         sin regla ignorada no excluye nada.
      5) TAREA 2 — fuera de la banda, una celda de diferencia se admite si
         está a <= TOL_PARTICION_MM de una celda del otro conjunto (misma
         tinta, partida/fusionada de otra forma por el clamp N1). Un trazo
         perdido de verdad está a > 0,5 mm de todo trazo del otro motor y
         SIGUE contando: las regresiones (trazo perdido, `---` ausente,
         regla de más) siguen FALLANDO.
    Devuelve (ok, detalle, nº de reglas ignoradas en la página). El total
    del documento lo comprueba gcode_docs_h1."""
    libres = _reglas_gcode(b, w, h)
    solo_orig = []
    for regla in _reglas_gcode(a, w, h):
        for j, otra in enumerate(libres):
            if all(abs(x - y) <= TOL_REGLA_MM for x, y in zip(regla[1:], otra[1:])):
                del libres[j]
                break
        else:
            solo_orig.append(regla)
    ra = gcode_raster(a, w, h, omitir={r[0] for r in solo_orig})
    rb = gcode_raster(b, w, h)
    excluidas = 0
    if solo_orig:
        paso = 0.05
        bandas = [(math.floor((r[1] - BANDA_REGLA_ABAJO_MM) / paso),
                   math.floor((r[1] + BANDA_REGLA_ARRIBA_MM) / paso)) for r in solo_orig]

        def _en_banda(c):
            return any(lo <= c[1] <= hi for lo, hi in bandas)
        excluidas = sum(1 for c in (ra ^ rb) if _en_banda(c))
        ra = {c for c in ra if not _en_banda(c)}
        rb = {c for c in rb if not _en_banda(c)}
    # TAREA 2: fuera de banda, admitir solo celdas sobre la misma tinta
    # (a <= TOL_PARTICION_MM de una celda del otro conjunto). El resto
    # cuenta para la diferencia simétrica y decide con el umbral 0,05 %.
    sym_set = ra ^ rb
    tol_celdas = max(1, int(round(TOL_PARTICION_MM / 0.05)))
    solo_a = {c for c in sym_set if c in ra}
    solo_b = {c for c in sym_set if c in rb}
    admitidas_a = _celdas_cerca(solo_a, rb, tol_celdas)
    admitidas_b = _celdas_cerca(solo_b, ra, tol_celdas)
    sym_final = len((solo_a - admitidas_a) | (solo_b - admitidas_b))
    admitidas = len(admitidas_a) + len(admitidas_b)
    union = len(ra | rb)
    ok = not libres and (sym_final / union <= 0.0005 if union else True)
    det = (f"{len(solo_orig)} regla(s) H1 ignorada(s); resto: cobertura "
           f"{len(ra)} vs {len(rb)} celdas, dif. simétrica {sym_final} "
           f"({100.0 * sym_final / max(union, 1):.3f}% de la unión)")
    if admitidas:
        det += (f"; {admitidas} celda(s) de partición admitidas "
                f"(<= {TOL_PARTICION_MM} mm de un trazo del otro motor)")
    if excluidas:
        det += f"; {excluidas} celda(s) de diferencia en la banda de la regla excluidas"

    if libres:
        det += (f"; el modular tiene {len(libres)} regla(s) de ancho completo que "
                f"no están en el original (Y={[round(r[1], 3) for r in libres[:3]]})")
    return ok, det, len(solo_orig)


def gcode_docs_h1(fa, fb, w: float, h: float, n_h1: int, estricto: bool = True):
    """Compara todas las páginas G-code de un documento y exige que el total
    de reglas ignoradas sea n_h1. -> (ok, detalle)."""
    ok = [f.name for f in fa] == [f.name for f in fb]
    det = "" if ok else f"ficheros orig={len(fa)} mod={len(fb)}; "
    total = 0
    for a, b in zip(fa, fb):
        good, d, n = gcode_equal_clamped_h1(a, b, w, h)
        ok = ok and good
        total += n
        extra = f"; estricto: {gcode_diff(a, b)[1]}" if estricto else ""
        det += f"{a.name}: h1-igual={good} ({d}{extra}); "
    det += f"total H1 ignoradas {total}/{n_h1}"
    return ok and total == n_h1, det


def _trazado_pdf(data: bytes):
    """Segmentos rectos del dibujo de un stream (m/l/h; las curvas c se
    aproximan con 8 cuerdas)."""
    nums: list[float] = []
    segs = []
    cur = inicio = None
    for t in data.decode("latin-1").split():
        if t == "m" and len(nums) >= 2:
            cur = inicio = (nums[-2], nums[-1])
        elif t == "l" and len(nums) >= 2 and cur is not None:
            p = (nums[-2], nums[-1])
            segs.append((cur, p))
            cur = p
        elif t == "c" and len(nums) >= 6 and cur is not None:
            p0 = cur
            p1, p2, p3 = ((nums[-6], nums[-5]), (nums[-4], nums[-3]), (nums[-2], nums[-1]))
            for i in range(1, 9):
                s = i / 8.0
                q = tuple((1 - s) ** 3 * p0[k] + 3 * (1 - s) ** 2 * s * p1[k]
                          + 3 * (1 - s) * s ** 2 * p2[k] + s ** 3 * p3[k] for k in (0, 1))
                segs.append((cur, q))
                cur = q
        elif t == "h" and cur is not None and inicio is not None:
            segs.append((cur, inicio))
            cur = inicio
        else:
            try:
                nums.append(float(t))
                continue
            except ValueError:
                pass
        nums = []
    return segs


def _dist_segmento(p, seg) -> float:
    (x0, y0), (x1, y1) = seg
    dx, dy = x1 - x0, y1 - y0
    largo2 = dx * dx + dy * dy
    s = 0.0 if largo2 == 0 else max(0.0, min(1.0, ((p[0] - x0) * dx + (p[1] - y0) * dy) / largo2))
    return math.hypot(p[0] - x0 - s * dx, p[1] - y0 - s * dy)


def _puntos_sin_pareja(pts, otros_pts, otro_stream: bytes, tol: float,
                       tol_segmento: float = TOL_FALLBACK_SEGMENTOS_PT):
    """Puntos de `pts` que no están en el otro dibujo: ni a <= tol de un
    punto suyo (por coordenada) ni a <= tol_segmento de su trazado. Lo
    segundo admite los vértices que añade partir/fundir un trazo de otra
    forma (ver TOL_FALLBACK_SEGMENTOS_PT)."""
    rejilla = defaultdict(list)
    for x, y in otros_pts:
        rejilla[(math.floor(x / tol), math.floor(y / tol))].append((x, y))
    sueltos = []
    for x, y in pts:
        cx, cy = math.floor(x / tol), math.floor(y / tol)
        if not any(abs(x - qx) <= tol and abs(y - qy) <= tol
                   for i in (-1, 0, 1) for j in (-1, 0, 1)
                   for qx, qy in rejilla.get((cx + i, cy + j), ())):
            sueltos.append((x, y))
    if not sueltos or len(sueltos) > MAX_PUNTOS_SEGMENTO:
        return sueltos
    cajas = [(min(a[0], b[0]) - tol_segmento, max(a[0], b[0]) + tol_segmento,
              min(a[1], b[1]) - tol_segmento, max(a[1], b[1]) + tol_segmento, (a, b))
             for a, b in _trazado_pdf(otro_stream)]
    return [p for p in sueltos
            if not any(x0 <= p[0] <= x1 and y0 <= p[1] <= y1
                       and _dist_segmento(p, seg) <= tol_segmento
                       for x0, x1, y0, y1, seg in cajas)]


def _bandas_ancho_completo(pts, ancho_util_pt: float):
    """Agrupa puntos en franjas finas de Y. Una franja es una regla si mide
    <= BANDA_ALTO_PT de alto y abarca casi todo el ancho útil (sirve para un
    segmento de 2 puntos y para el contorno de grosor variable).
    -> (nº de reglas, puntos que no pertenecen a ninguna)."""
    grupos: list[list[tuple[float, float]]] = []
    for p in sorted(pts, key=lambda q: q[1]):
        if grupos and p[1] - grupos[-1][-1][1] <= BANDA_ALTO_PT:
            grupos[-1].append(p)
        else:
            grupos.append([p])
    bandas, fuera = 0, []
    for g in grupos:
        xs = [p[0] for p in g]
        if (g[-1][1] - g[0][1] <= BANDA_ALTO_PT
                and max(xs) - min(xs) >= ANCHO_REGLA_MIN * ancho_util_pt):
            bandas += 1
        else:
            fuera += g
    return bandas, fuera


def streams_points_close_h1(sa, sb, ancho_util_pt: float, n_h1: int,
                            tol: float = 0.5, bandas_pag: list | None = None):
    """Compara streams PDF ignorando solo las reglas H1. Pasos por página:
      1) si pasan la comparación token a token (streams_close), 0 reglas;
      2) si no, comparación por CONJUNTO de puntos con tolerancia, sin exigir
         el mismo nº de puntos ni la misma partición en trazos;
      3) el modular no puede tener nada que falte en el original;
      4) lo que está en el original y falta en el modular debe ser solo
         bandas horizontales de ancho completo, que se cuentan.
    Devuelve (ok, detalle, total de reglas ignoradas). El llamador comprueba
    el total; `bandas_pag`, si se pasa, recibe el conteo de cada página."""
    if len(sa) != len(sb):
        return False, f"nº páginas {len(sa)} vs {len(sb)}", 0
    det = []
    ok = True
    total_h1 = 0
    for i, (a, b) in enumerate(zip(sa, sb), 1):
        good, maxd, ndiff, _ = streams_close(a, b, tol)
        bandas = 0
        if good:
            det.append(f"p{i}: {'=' if a == b else f'~{ndiff} tok, max {maxd:.3f} pt'}")
        else:
            pa, pb = stream_points(a), stream_points(b)
            solo_a = _puntos_sin_pareja(pa, pb, b, tol)
            solo_b = _puntos_sin_pareja(pb, pa, a, tol)
            bandas, fuera = _bandas_ancho_completo(solo_a, ancho_util_pt)
            good = not solo_b and not fuera
            texto = f"p{i}: {len(pa)} vs {len(pb)} puntos, {bandas} H1 ignorada(s)"
            for nombre, resto in (("solo en el original, fuera de banda", fuera),
                                  ("solo en el modular", solo_b)):
                if resto:
                    muestra = [(round(x, 2), round(y, 2)) for x, y in resto[:4]]
                    texto += f", {len(resto)} punto(s) {nombre}: {muestra}"
            det.append(texto)
        ok = ok and good
        total_h1 += bandas
        if bandas_pag is not None:
            bandas_pag.append(bandas)
    return ok, "; ".join(det), total_h1


# ---------------------------------------------------------------------------
# Comparaciones PDF/G-code existentes (sin cambios de tolerancia).
# ---------------------------------------------------------------------------

def pdf_streams(path: Path):
    """-> (n_páginas, [sha stream por página], [mediabox], [(trazos, bbox)])"""
    from pypdf import PdfReader
    r = PdfReader(str(path))
    shas, boxes, geoms = [], [], []
    for page in r.pages:
        data = page.get_contents().get_data()
        shas.append(sha(data))
        mb = page.mediabox
        boxes.append((float(mb.left), float(mb.bottom), float(mb.right), float(mb.top)))
        geoms.append(stream_geometry(data))
    return len(r.pages), shas, boxes, geoms


def stream_geometry(data: bytes):
    """Nº de trazos (operadores S) y bbox de los puntos m/l/c/re del stream."""
    toks = data.decode("latin-1").split()
    nums: list[float] = []
    strokes = 0
    pts: list[tuple[float, float]] = []
    for t in toks:
        if t in ("m", "l"):
            if len(nums) >= 2:
                pts.append((nums[-2], nums[-1]))
            nums = []
        elif t == "c":
            if len(nums) >= 6:
                pts += [(nums[-6], nums[-5]), (nums[-4], nums[-3]), (nums[-2], nums[-1])]
            nums = []
        elif t == "re":
            if len(nums) >= 4:
                x, y, w, h = nums[-4:]
                pts += [(x, y), (x + w, y + h)]
            nums = []
        elif t == "S":
            strokes += 1
            nums = []
        else:
            try:
                nums.append(float(t))
            except ValueError:
                nums = []
    if not pts:
        bbox = None
    else:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        bbox = (round(min(xs), 2), round(min(ys), 2), round(max(xs), 2), round(max(ys), 2))
    return strokes, bbox


def norm_pdf_bytes(b: bytes) -> bytes:
    """Quita lo que reportlab mete distinto en cada ejecución (fechas e ID)."""
    b = re.sub(rb"D:\d{14}[^)]*\)", b"D:FECHA)", b)
    b = re.sub(rb"/ID\s*\[[^\]]*\]", b"/ID[]", b)
    return b


# Tolerancia de comparación de streams PDF: 0.5 pt ≈ 0.18 mm.
# Por P5/N1 el modular clampa al borde lo que el original dibujaba fuera
# de página (hasta ~0.13 mm fuera) y la spline, al calcularse sobre
# puntos sin clampar, mueve sus puntos cercanos al borde unas milésimas
# de mm. La estructura (nº de tokens, operadores, anchos, grises) debe
# ser idéntica; solo las coordenadas pueden diferir, y como mucho 0.5 pt.
STREAM_TOL_PT = 0.5


def streams_close(a: bytes, b: bytes, tol: float = STREAM_TOL_PT):
    """Compara dos streams de contenido PDF token a token con tolerancia.
    -> (ok, max_diff_pt, n_diff, n_nonnum_diff). ok exige mismo nº de
    tokens, mismos tokens no numéricos en el mismo orden y que todo
    número difiera como mucho `tol` puntos."""
    ta, tb = a.decode("latin-1").split(), b.decode("latin-1").split()
    if len(ta) != len(tb):
        return False, float("inf"), -1, -1
    maxd, ndiff, nonnum = 0.0, 0, 0
    for x, y in zip(ta, tb):
        if x == y:
            continue
        try:
            d = abs(float(x) - float(y))
            ndiff += 1
            maxd = max(maxd, d)
        except ValueError:
            nonnum += 1
    return (nonnum == 0 and maxd <= tol), maxd, ndiff, nonnum


def streams_list_close(sa, sb, tol: float = STREAM_TOL_PT):
    """streams_close por página: -> (ok, detalle)."""
    if len(sa) != len(sb):
        return False, f"nº páginas {len(sa)} vs {len(sb)}"
    det = []
    ok = True
    for i, (a, b) in enumerate(zip(sa, sb), 1):
        good, maxd, ndiff, nonnum = streams_close(a, b, tol)
        ok = ok and good
        det.append(f"p{i}: {'=' if a == b else f'~{ndiff} tok, max {maxd:.3f} pt'}")
    return ok, "; ".join(det)


def stream_points(data: bytes):
    """Puntos (x, y) de los operadores m/l/c del stream, ordenados.
    El DIBUJO es el conjunto de puntos: el orden de recorrido y la
    partición en trazos pueden cambiar por el clamp N1 (un punto
    clampado cambia un desempate en optimize() y eso puede invertir un
    trazo o dividirlo en dos) sin cambiar la tinta."""
    toks = data.decode("latin-1").split()
    nums: list[float] = []
    pts: list[tuple[float, float]] = []
    for t in toks:
        if t in ("m", "l"):
            if len(nums) >= 2:
                pts.append((nums[-2], nums[-1]))
            nums = []
        elif t == "c":
            if len(nums) >= 6:
                pts += [(nums[-6], nums[-5]), (nums[-4], nums[-3]), (nums[-2], nums[-1])]
            nums = []
        elif t in ("S", "n", "re"):
            nums = []
        else:
            try:
                nums.append(float(t))
            except ValueError:
                nums = []
    return sorted(pts)


def streams_points_close(sa, sb, tol: float = STREAM_TOL_PT):
    """Compara dos listas de streams por su CONJUNTO DE PUNTOS (m/l/c),
    ordenados, con tolerancia `tol` por coordenada. -> (ok, detalle).
    No exige el mismo orden de recorrido ni la misma partición en
    trazos: el clamp N1 puede dividir un trazo en dos sin cambiar el
    dibujo (landscape p8: 336 vs 337 trazos, mismos puntos con
    dif. 0.000 pt). Es el criterio geométrico del PDF, análogo al
    raster del G-code."""
    if len(sa) != len(sb):
        return False, f"nº páginas {len(sa)} vs {len(sb)}"
    det = []
    ok = True
    for i, (a, b) in enumerate(zip(sa, sb), 1):
        pa, pb = stream_points(a), stream_points(b)
        if len(pa) != len(pb):
            ok = False
            det.append(f"p{i}: nº puntos {len(pa)} vs {len(pb)}")
            continue
        maxd = 0.0
        for (px, py), (qx, qy) in zip(pa, pb):
            maxd = max(maxd, abs(px - qx), abs(py - qy))
        good = maxd <= tol
        ok = ok and good
        det.append(f"p{i}: {len(pa)} puntos, dif. máx. {maxd:.3f} pt"
                   + ("" if good else " (supera tol)"))
    return ok, "; ".join(det)


def gcode_raster(path: Path, w: float, h: float, step: float = 0.05,
                 omitir=frozenset()):
    """Conjunto de celdas (paso 0.05 mm) cubiertas por los trazos con
    pluma abajo de un .gcode, con X/Y clampadas a [0,w]x[0,h] (N1).
    Es la comparación geométrica del DIBUJO: no le afectan el orden de
    recorrido, la inversión de un trazo en optimize() ni la partición
    en trazos de merge_segments(), que son los tres efectos secundarios
    del clamp (un punto clampado cambia un desempate por distancia y
    eso puede invertir un trazo o fusionar otro par).
    `omitir`: nº de línea de movimientos G1 que no se pintan (reglas H1)."""
    cells = set()
    cur = None
    for num, line in enumerate(path.read_text().splitlines()):
        m = re.match(r"^G[01] X(-?\d+\.\d+) Y(-?\d+\.\d+)", line)
        if not m:
            continue
        p = (min(max(float(m.group(1)), 0.0), w),
             min(max(float(m.group(2)), 0.0), h))
        if line.startswith("G1") and cur is not None and num not in omitir:
            length = math.hypot(p[0] - cur[0], p[1] - cur[1])
            n = max(1, int(math.ceil(length / step)))
            for i in range(n + 1):
                t = i / n
                x = cur[0] + (p[0] - cur[0]) * t
                y = cur[1] + (p[1] - cur[1]) * t
                cells.add((int(x // step), int(y // step)))
        cur = p
    return cells


def gcode_equal_clamped(a: Path, b: Path, w: float, h: float):
    """True si dos .gcode dibujan lo mismo (misma cobertura en celdas de
    0.05 mm, diferencia simétrica ≤ 0.05% de la unión) tras clampar
    coordenadas fuera de página (N1). La comparación byte a byte es
    demasiado estricta: el clamp puede invertir un trazo o cambiar una
    fusión, sin cambiar el dibujo."""
    ra, rb = gcode_raster(a, w, h), gcode_raster(b, w, h)
    union = len(ra | rb)
    if union == 0:
        return ra == rb
    return len(ra ^ rb) / union <= 0.0005


def gcode_raster_detail(a: Path, b: Path, w: float, h: float) -> str:
    ra, rb = gcode_raster(a, w, h), gcode_raster(b, w, h)
    union = len(ra | rb)
    sym = len(ra ^ rb)
    return (f"cobertura {len(ra)} vs {len(rb)} celdas, "
            f"dif. simétrica {sym} ({100.0 * sym / max(union, 1):.3f}% de la unión)")


def pdf_raw_streams(path: Path):
    """Streams de contenido en bruto, por página (sin hashear)."""
    from pypdf import PdfReader
    r = PdfReader(str(path))
    return [page.get_contents().get_data() for page in r.pages]


def carta_info(path: Path):
    """(n_páginas, [mediabox], [(tx, ty) por página], [sha stream por página])"""
    from pypdf import PdfReader
    r = PdfReader(str(path))
    boxes, offsets, shas = [], [], []
    for page in r.pages:
        mb = page.mediabox
        boxes.append((round(float(mb.left), 2), round(float(mb.bottom), 2),
                      round(float(mb.right), 2), round(float(mb.top), 2)))
        content = page.get_contents().get_data()
        shas.append(sha(content))
        text = content.decode("latin-1")
        m = re.findall(r"1 0(?:\.0+)? 0(?:\.0+)? 1\s+([-\d.]+)\s+([-\d.]+)\s+cm", text)
        offsets.append([(round(float(a), 2), round(float(b), 2)) for a, b in m])
    return len(r.pages), boxes, offsets, shas


def gcode_diff(a: Path, b: Path):
    ta, tb = a.read_bytes(), b.read_bytes()
    if ta == tb:
        return True, f"sha {sha(ta)[:16]}, {len(ta.splitlines())} líneas"
    la, lb = ta.decode().splitlines(), tb.decode().splitlines()
    for i, (x, y) in enumerate(zip(la, lb)):
        if x != y:
            return False, f"línea {i+1}: orig={x!r} mod={y!r}"
    return False, f"nº líneas orig={len(la)} mod={len(lb)}"


def _ancho_util_pdf_pt(mediabox) -> float:
    """Ancho en pt de la página PDF del dibujo = (right - left). Sirve de
    referencia para decidir si una banda es de ancho completo."""
    return float(mediabox[2]) - float(mediabox[0])


def _escribir_gcode(path: Path, trazos):
    lineas = []
    for t in trazos:
        for i, (x, y) in enumerate(t):
            lineas.append(f"G{0 if i == 0 else 1} X{x:.3f} Y{y:.3f} F2700")
    path.write_text("\n".join(lineas) + "\n")


def _stream_pdf(trazos) -> bytes:
    out = []
    for t in trazos:
        out.append(f"{t[0][0]:.3f} {t[0][1]:.3f} m")
        out += [f"{x:.3f} {y:.3f} l" for x, y in t[1:]]
        out.append("S")
    return " ".join(out).encode("latin-1")


def autopruebas_comparacion():
    """Sección 7: con datos sintéticos, la comparación sigue siendo exigente.
    Cada caso se da por PASA si la comparación se comporta como se espera
    (admite la perturbación de la regla; falla ante un trazo perdido, un
    `---` ausente o una regla de más)."""
    tmp = Path(tempfile.mkdtemp(prefix="md2gcode-autoprueba-"))
    # ----- G-code: página 175x210, regla H1 en Y=190 (banda 140-192) -----
    texto = [[(10 + 3 * i, 8 + 2 * j), (50 + 3 * i, 8 + 2 * j)]
             for j in range(30) for i in range(2)]            # fuera de banda
    en_banda = [[(20, 150 + 5 * j), (45, 150 + 5 * j)] for j in range(8)]
    regla = [(0.0, 190.0), (175.0, 190.0)]
    guion = [(0.0, 100.0), (175.0, 100.0)]                    # un `---`

    (tmp / "o").mkdir()
    (tmp / "m").mkdir()
    n_caso = [0]

    def cmp_g(orig, mod, n_h1=1):
        return gcode_docs_h1([orig], [mod], 175.0, 210.0, n_h1, estricto=False)

    base = texto + en_banda

    def par(trazos_o, trazos_m, n_h1=1):
        """Escribe un par de ficheros con el mismo nombre y los compara."""
        n_caso[0] += 1
        nombre = f"caso{n_caso[0]}.gcode"
        po, pm = tmp / "o" / nombre, tmp / "m" / nombre
        _escribir_gcode(po, trazos_o)
        _escribir_gcode(pm, trazos_m)
        return cmp_g(po, pm, n_h1)

    ok, d = par(base + [regla], base)
    report("autoprueba G-code: regla H1 ausente en el modular se ignora (1/1)", ok, d)
    perturbado = texto + [[(a[0], a[1]), (b[0] + 0.6, b[1] - 0.4)] for a, b in en_banda]
    ok, d = par(base + [regla], perturbado)
    report("autoprueba G-code: segmentos perturbados bajo la regla se admiten", ok, d)
    ok, d = par(base + [regla], base[:5] + base[6:])
    report("autoprueba G-code: trazo perdido fuera de la banda FALLA", not ok, d)
    ok, d = par(base, base[:5] + base[6:], 0)
    report("autoprueba G-code: sin regla ignorada rige el 0,05 % (trazo perdido FALLA)", not ok, d)
    ok, d = par(base + [regla, guion], base)
    report("autoprueba G-code: `---` ausente en el modular FALLA (2 reglas vs 1 H1)", not ok, d)
    ok, d = par(base + [regla, guion], base + [guion])
    report("autoprueba G-code: `---` presente en ambos se cancela (1/1)", ok, d)
    ok, d = par(base + [regla], base + [guion])
    report("autoprueba G-code: regla de más en el modular FALLA", not ok, d)

    # ----- PDF: página 496.063 pt de ancho, regla H1 a Y=546.6 -----
    ancho = 496.063
    palabras = [[(40 + 30 * i, 100 + 20 * j), (60 + 30 * i, 100 + 20 * j), (60 + 30 * i, 112 + 20 * j)]
                for j in range(10) for i in range(8)]
    reglap = [(2.83, 546.6), (493.23, 546.6)]
    guionp = [(2.83, 300.0), (493.23, 300.0)]

    def cmp_p(orig, mod, n_h1=1):
        ok, det, total = streams_points_close_h1(
            [_stream_pdf(orig)], [_stream_pdf(mod)], ancho, n_h1)
        return ok and total == n_h1, f"{det} (reglas {total}/{n_h1})"

    ok, d = cmp_p(palabras + [reglap], palabras)
    report("autoprueba PDF: regla H1 ausente en el modular se ignora (1/1)", ok, d)
    ok, d = cmp_p(palabras + [reglap], palabras[:7] + palabras[8:])
    report("autoprueba PDF: trazo perdido FALLA", not ok, d)
    recto = [(300.0, 400.0), (350.0, 400.0)]
    for desv, esperado in ((1.0, True), (1.5, False)):
        partido = [(300.0, 400.0), (330.0, 400.0 + desv), (350.0, 400.0)]
        ok, d = cmp_p(palabras + [recto, reglap], palabras + [partido])
        report(f"autoprueba PDF: vértice de partición a {desv} pt "
               f"{'se admite' if esperado else 'FALLA'}", ok == esperado, d)
    ok, d = cmp_p(palabras + [reglap, guionp], palabras)
    report("autoprueba PDF: `---` ausente en el modular FALLA (2 reglas vs 1 H1)", not ok, d)
    ok, d = cmp_p(palabras + [reglap, guionp], palabras + [guionp])
    report("autoprueba PDF: `---` presente en ambos se cancela (1/1)", ok, d)
    ok, d = cmp_p(palabras + [reglap], palabras + [guionp])
    report("autoprueba PDF: regla de más en el modular FALLA", not ok, d)


def run_all():
    # (11b) Si faltan los originales, FALLAR con mensaje claro indicando
    # la ruta esperada, no dar PASA omitiendo checks.
    faltantes = [f for f in ("md2gcode.py", "run_realista.py", "to_notebookCarta.py")
                 if not (ORIG_SRC / f).exists()]
    if faltantes:
        for f in faltantes:
            print(f"[!] Falta el original: {ORIG_SRC / f}")
        print(f"[!] La prueba necesita los originales junto al repo, en {ORIG_SRC}/ "
              f"(o apunta a otra carpeta con MD2GCODE_ORIG_DIR). Sin ellos no "
              f"se puede comparar nada.")
        report("originales presentes (md2gcode.py, run_realista.py, to_notebookCarta.py)",
               False, f"faltan en {ORIG_SRC}: {', '.join(faltantes)}")
        print()
        print("FALLA")
        return 1
    if not SYNTH_FONT.exists():
        print(f"[!] Falta la fuente sintética (fixture del repo): {SYNTH_FONT}")
        report("fuente sintética presente (pruebas/mi_letra_ejemplo.json)",
               False, f"no existe {SYNTH_FONT}")
        print()
        print("FALLA")
        return 1

    work = Path(tempfile.mkdtemp(prefix="md2gcode-equiv-"))
    orig_d, mod_d = work / "orig", work / "mod"
    orig_d.mkdir()
    mod_d.mkdir()
    # --- lado original: copias a temporal + fuente SINTÉTICA como mi_letra.json
    for f in ("md2gcode.py", "run_realista.py", "to_notebookCarta.py"):
        shutil.copy2(ORIG_SRC / f, orig_d / f)
    shutil.copy2(SYNTH_FONT, orig_d / "mi_letra.json")
    env_mod = {"PYTHONPATH": str(MODULAR_ROOT)}

    print(f"trabajo en: {work}")
    print(f"fuente sintética: {SYNTH_FONT} (sha {sha(SYNTH_FONT.read_bytes())[:16]})")
    # SHA-256 de los originales contra los que se compara (reproducibilidad:
    # sin hash no se sabe contra qué versión del original se corrió).
    orig_hashes = {}
    for f in ("md2gcode.py", "run_realista.py", "to_notebookCarta.py"):
        h = sha((ORIG_SRC / f).read_bytes())
        orig_hashes[f] = h
        print(f"original {f}: sha256 {h}")
    report("originales: SHA-256 registrados (md2gcode.py, run_realista.py, to_notebookCarta.py)",
           all(len(h) == 64 for h in orig_hashes.values()),
           ", ".join(f"{f[:12]}={h[:12]}" for f, h in orig_hashes.items()))

    # Nº de bloques H1 del documento de prueba (para la divergencia H1).
    n_h1_doc = contar_h1_markdown(DOC_PRUEBA)
    print(f"bloques H1 en doc_prueba.md: {n_h1_doc} (divergencia H1 documentada)")

    # ---------- 1) PDF realista ----------
    p = run([PY, "run_realista.py", str(DOC_PRUEBA), "--output-dir", str(orig_d / "out"),
             "--seed", "11"], cwd=orig_d)
    assert p.returncode == 0, p.stderr[-2000:]
    p = run([PY, "-m", "md2gcode.cli_realista", str(DOC_PRUEBA), "--output-dir", str(mod_d / "out"),
             "--seed", "11", "--font-path", str(SYNTH_FONT)], cwd=mod_d, env_extra=env_mod)
    assert p.returncode == 0, p.stderr[-2000:]
    pdf_o, pdf_m = orig_d / "out" / "doc_prueba.pdf", mod_d / "out" / "doc_prueba.pdf"
    fo, fm = pdf_o.read_bytes(), pdf_m.read_bytes()
    no, so, bo, go = pdf_streams(pdf_o)
    nm, sm, bm, gm = pdf_streams(pdf_m)
    same_norm = norm_pdf_bytes(fo) == norm_pdf_bytes(fm)
    raw_o, raw_m = pdf_raw_streams(pdf_o), pdf_raw_streams(pdf_m)
    ancho_pt = _ancho_util_pdf_pt(bo[0]) if bo else 0.0
    # Divergencia H1 en streams: ignorar solo las bandas de regla H1,
    # contadas contra n_h1_doc. Si el conteo no cuadra, FALLA.
    bandas_pag: list[int] = []
    pts_h1_ok, pts_h1_det, n_h1_pdf = streams_points_close_h1(
        raw_o, raw_m, ancho_pt, n_h1_doc, bandas_pag=bandas_pag)
    # El hash del PDF se sigue REPORTANDO como información, no como veredicto
    # silencioso: con la divergencia H1 no puede ser byte a byte. Se informa
    # del sha y de si normalizado (fechas/ID) coincide; el veredicto real lo
    # dan los streams con la regla H1 aplicada.
    report("pdf: hash byte a byte del archivo (información: difiere por H1; ver streams)",
           same_norm or (pts_h1_ok and n_h1_pdf == n_h1_doc),
           f"orig sha {sha(fo)[:16]} ({len(fo)} B) / mod sha {sha(fm)[:16]} ({len(fm)} B)"
           + (" — idénticos salvo fechas e ID de reportlab (metadatos)"
              if same_norm else
              f" — difieren por la regla H1 ignorada ({n_h1_pdf}/{n_h1_doc} H1) y el "
              f"clamp P5/N1 (streams con tol 0.5 pt: {pts_h1_det})"))
    report("pdf: streams de contenido por página (token a token, tol 0.5 pt; H1 ignorada y contada)",
           pts_h1_ok and n_h1_pdf == n_h1_doc,
           f"{no} pág. — {pts_h1_det}"
           + ("" if n_h1_pdf == n_h1_doc
              else f" — CONTEO H1 NO CUADRA: {n_h1_pdf} vs {n_h1_doc}"))
    report("pdf: nº de páginas y tamaño de página",
           (no, bo) == (nm, bm), f"{no} pág. {bo} vs {nm} pág. {bm}")
    # Trazos exactos en las páginas sin regla H1. En la página de una regla,
    # la diferencia admitida es de 1 trazo por regla (la regla que falta y
    # la partición N1), y solo si su geometría ya cuadra. Bbox con
    # tolerancia 0.5 pt (el clamp P5 recorta la bbox del original en el
    # borde: 496.10 -> 496.06 pt en la pág. 1).
    def _bbox_close(ga, gb, bandas, tol=STREAM_TOL_PT):
        if len(ga) != len(gb) or len(bandas) != len(ga):
            return False
        for (sa, ba), (sb, bb), n in zip(ga, gb, bandas):
            if abs(sa - sb) > n:
                return False
            if ba is None or bb is None:
                if ba != bb:
                    return False
            elif any(abs(x - y) > tol for x, y in zip(ba, bb)):
                return False
        return True
    report("pdf: trazos por página y bounding boxes",
           pts_h1_ok and n_h1_pdf == n_h1_doc and _bbox_close(go, gm, bandas_pag),
           f"orig={go} mod={gm} — reglas H1 por página: {bandas_pag}")

    # ---------- 2) G-code (motor, jitter con valores realistas) ----------
    jit = ["--human-jitter", "--jitter-seed", "11", "--jitter-natural", "0.7",
           "--jitter-baseline", "0.22", "--jitter-slant", "2.5", "--jitter-size", "0.035"]
    p = run([PY, "md2gcode.py", str(DOC_PRUEBA), "--font", "mi-letra",
             "--output-dir", str(orig_d / "g"), "--output-format", "gcode"] + jit, cwd=orig_d)
    assert p.returncode == 0, p.stderr[-2000:]
    p = run([PY, "-m", "md2gcode", str(DOC_PRUEBA), "--font", "mi-letra",
             "--font-path", str(SYNTH_FONT),
             "--output-dir", str(mod_d / "g"), "--output-format", "gcode"] + jit,
            cwd=mod_d, env_extra=env_mod)
    assert p.returncode == 0, p.stderr[-2000:]
    go_files = sorted((orig_d / "g").glob("*.gcode"))
    gm_files = sorted((mod_d / "g").glob("*.gcode"))
    # Criterio: mismo dibujo tras clampar (N1) e ignorar solo las reglas H1,
    # contadas por página y en total contra n_h1_doc. La comparación byte a
    # byte es demasiado estricta porque el clamp puede invertir un trazo en
    # optimize(). Se reporta también el diff estricto (información).
    ok, det = gcode_docs_h1(go_files, gm_files, 175.0, 210.0, n_h1_doc)
    report("gcode: mismo dibujo tras clampar (N1) e ignorar regla H1 contada", ok, det)

    # ---------- 3) Carta (impares/pares) ----------
    p = run([PY, "to_notebookCarta.py", str(pdf_o), "-o", str(orig_d / "carta.pdf")], cwd=orig_d)
    assert p.returncode == 0, p.stderr[-2000:]
    p = run([PY, "-m", "md2gcode.cli_carta", str(pdf_m), "-o", str(mod_d / "carta.pdf")],
            cwd=mod_d, env_extra=env_mod)
    assert p.returncode == 0, p.stderr[-2000:]
    for suf in ("impares", "pares"):
        co = carta_info(orig_d / f"carta_{suf}.pdf")
        cm = carta_info(mod_d / f"carta_{suf}.pdf")
        # Las páginas Carta incrustan el dibujo del PDF: sus streams difieren
        # por lo mismo que el PDF (regla H1 + clamp P5). Se aplica la misma
        # regla H1 contada, con la misma tolerancia; páginas/mediabox/offsets
        # son exactos. El ancho de referencia es el del dibujo (no el de la
        # hoja Carta) y cada mitad debe tener las reglas de sus páginas.
        raw_co = pdf_raw_streams(orig_d / f"carta_{suf}.pdf")
        raw_cm = pdf_raw_streams(mod_d / f"carta_{suf}.pdf")
        esperadas_c = sum(bandas_pag[(0 if suf == "impares" else 1)::2])
        close_ok, close_det, n_h1_c = streams_points_close_h1(
            raw_co, raw_cm, ancho_pt, esperadas_c)
        ok = ((co[0], co[1], co[2]) == (cm[0], cm[1], cm[2]) and close_ok
              and n_h1_pdf == n_h1_doc and n_h1_c == esperadas_c)
        report(f"carta {suf}: páginas, mediabox, offsets y streams (tol 0.5 pt; H1 contada)",
               ok, f"orig={co} mod={cm} — streams: {close_det}"
               + ("" if n_h1_c == esperadas_c
                  else f" — CONTEO H1 NO CUADRA: {n_h1_c} vs {esperadas_c}"))

    # ---------- 4) Casos límite ----------
    # 4a) documento vacío (0 H1)
    (work / "vacio.md").write_text("", encoding="utf-8")
    for label, cmd_o, cmd_m in [
        ("vacío", [PY, "md2gcode.py", str(work / "vacio.md"), "--font", "mi-letra",
                   "--jitter-seed", "11",
                   "--output-dir", str(orig_d / "v"), "--output-format", "gcode"],
         [PY, "-m", "md2gcode", str(work / "vacio.md"), "--font", "mi-letra",
          "--font-path", str(SYNTH_FONT), "--jitter-seed", "11",
          "--output-dir", str(mod_d / "v"), "--output-format", "gcode"]),
    ]:
        p = run(cmd_o, cwd=orig_d)
        q = run(cmd_m, cwd=mod_d, env_extra=env_mod)
        a = list((orig_d / "v").glob("*.gcode"))
        b = list((mod_d / "v").glob("*.gcode"))
        ok = p.returncode == 0 and q.returncode == 0 and len(a) == len(b) == 1
        if ok:
            ok, d = gcode_diff(a[0], b[0])
        else:
            d = f"rc orig={p.returncode} mod={q.returncode} ficheros={len(a)}/{len(b)}"
        report(f"límite: documento {label}", ok, d)

    # 4b) tabla que no cabe (60 filas, celdas largas) — 1 H1 en el .md
    rows = "\n".join(
        f"| {i:02d}:00 | {20 + i * 0.1:.1f} | Celda larga número {i} con texto para forzar el ajuste |"
        for i in range(60))
    (work / "tabla.md").write_text(
        "# Tabla grande\n\n| Hora | Valor | Nota |\n|------|-------|------|\n" + rows + "\n", encoding="utf-8")
    n_h1_tabla = contar_h1_markdown(work / "tabla.md")
    p = run([PY, "md2gcode.py", str(work / "tabla.md"), "--font", "mi-letra",
             "--jitter-seed", "11",
             "--output-dir", str(orig_d / "t"), "--output-format", "pdf"], cwd=orig_d)
    q = run([PY, "-m", "md2gcode", str(work / "tabla.md"), "--font", "mi-letra",
             "--font-path", str(SYNTH_FONT), "--jitter-seed", "11",
             "--output-dir", str(mod_d / "t"), "--output-format", "pdf"],
            cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        po = orig_d / "t" / "tabla.pdf"
        pm = mod_d / "t" / "tabla.pdf"
        no, _, bo, _ = pdf_streams(po)
        nm, _, bm, _ = pdf_streams(pm)
        ancho_t = _ancho_util_pdf_pt(bo[0]) if bo else 0.0
        close_ok, close_det, n_h1_t = streams_points_close_h1(
            pdf_raw_streams(po), pdf_raw_streams(pm), ancho_t, n_h1_tabla)
        ok = (no, bo) == (nm, bm) and close_ok and n_h1_t == n_h1_tabla
        d = (f"{no} pág. (orig) vs {nm} pág. (mod); streams con H1 contada "
             f"({n_h1_t}/{n_h1_tabla}): {close_det}")
    report("límite: tabla que no cabe (re-cabecera)", ok, d)

    # 4c) BLANCO40 al final de página (1 H1)
    paras = "\n\n".join(
        f"Párrafo {i} de relleno para acercarse al final de la página con texto normal."
        for i in range(16))
    (work / "blanco_final.md").write_text(
        "# Título\n\n" + paras + "\n\nBLANCO40\n\nTexto después del blanco.\n", encoding="utf-8")
    n_h1_bf = contar_h1_markdown(work / "blanco_final.md")
    p = run([PY, "run_realista.py", str(work / "blanco_final.md"),
             "--output-dir", str(orig_d / "b"), "--seed", "11"], cwd=orig_d)
    q = run([PY, "-m", "md2gcode.cli_realista", str(work / "blanco_final.md"),
             "--output-dir", str(mod_d / "b"), "--seed", "11",
             "--font-path", str(SYNTH_FONT)], cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        po = orig_d / "b" / "blanco_final.pdf"
        pm = mod_d / "b" / "blanco_final.pdf"
        no, _, bo, _ = pdf_streams(po)
        nm, _, bm, _ = pdf_streams(pm)
        ancho_b = _ancho_util_pdf_pt(bo[0]) if bo else 0.0
        close_ok, close_det, n_h1_b = streams_points_close_h1(
            pdf_raw_streams(po), pdf_raw_streams(pm), ancho_b, n_h1_bf)
        ok = no == nm and close_ok and n_h1_b == n_h1_bf
        d = (f"{no} pág. (orig) vs {nm} pág. (mod), streams con H1 contada "
             f"({n_h1_b}/{n_h1_bf}) y tol 0.5 pt: {close_det}")
    report("límite: BLANCO40 al final de página", ok, d)

    # 4d) landscape (1 H1)
    p = run([PY, "md2gcode.py", str(DOC_PRUEBA), "--font", "mi-letra",
             "--output-dir", str(orig_d / "l"), "--output-format", "gcode",
             "--orientation", "landscape"] + jit, cwd=orig_d)
    q = run([PY, "-m", "md2gcode", str(DOC_PRUEBA), "--font", "mi-letra",
             "--font-path", str(SYNTH_FONT),
             "--output-dir", str(mod_d / "l"), "--output-format", "gcode",
             "--orientation", "landscape"] + jit, cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        a = sorted((orig_d / "l").glob("*.gcode"))
        b = sorted((mod_d / "l").glob("*.gcode"))
        # Landscape: área 210×175; mismo criterio con clamp (N1) y H1
        # contada (el ancho útil en landscape es 210 mm).
        ok, d = gcode_docs_h1(a, b, 210.0, 175.0, n_h1_doc)
    report("límite: orientation landscape (gcode, mismo dibujo tras clamp N1; H1 contada)",
           ok, d)

    # 4e) fuente JSON ausente (cae a sans) — 1 H1 en corto.md
    orig2 = work / "orig2"
    orig2.mkdir()
    for f in ("md2gcode.py", "run_realista.py"):
        shutil.copy2(ORIG_SRC / f, orig2 / f)
    (work / "corto.md").write_text("# Corto\n\nTexto aaa bbb.\n", encoding="utf-8")
    p = run([PY, "md2gcode.py", str(work / "corto.md"), "--font", "mi-letra",
             "--jitter-seed", "11",
             "--output-dir", str(orig2 / "s"), "--output-format", "gcode"], cwd=orig2)
    q = run([PY, "-m", "md2gcode", str(work / "corto.md"), "--font", "mi-letra",
             "--jitter-seed", "11",
             "--output-dir", str(mod_d / "s"), "--output-format", "gcode"],
            cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        a = list((orig2 / "s").glob("*.gcode"))
        b = list((mod_d / "s").glob("*.gcode"))
        ok = len(a) == len(b) == 1
        if ok:
            ok, d = gcode_docs_h1(a, b, 175.0, 210.0,
                                  contar_h1_markdown(work / "corto.md"))
    report("límite: fuente JSON ausente (cae a sans)", ok, d)

    # 4f) LaTeX sin matplotlib (import bloqueado) — 0 H1
    fake = work / "sin_mpl"
    (fake / "matplotlib").mkdir(parents=True)
    (fake / "matplotlib" / "__init__.py").write_text(
        "raise ImportError('matplotlib bloqueado para la prueba')\n", encoding="utf-8")
    (work / "latex.md").write_text("El área es $A = \\pi r^2$ y listo.\n", encoding="utf-8")
    env_fake_o = {"PYTHONPATH": str(fake)}
    env_fake_m = {"PYTHONPATH": str(fake) + ":" + str(MODULAR_ROOT)}
    p = run([PY, "md2gcode.py", str(work / "latex.md"), "--font", "sans",
             "--output-dir", str(orig_d / "x"), "--output-format", "gcode"],
            cwd=orig_d, env_extra=env_fake_o)
    q = run([PY, "-m", "md2gcode", str(work / "latex.md"), "--font", "sans",
             "--output-dir", str(mod_d / "x"), "--output-format", "gcode"],
            cwd=mod_d, env_extra=env_fake_m)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        a = list((orig_d / "x").glob("*.gcode"))
        b = list((mod_d / "x").glob("*.gcode"))
        ok = len(a) == len(b) == 1
        if ok:
            ok, d = gcode_diff(a[0], b[0])
    report("límite: LaTeX sin matplotlib (devuelve vacío, no rompe)", ok, d)

    # ---------- 4g) plot con xrange en notación científica (P1) ----------
    # DIVERGENCIA DOCUMENTADA (intencionada): el original hace
    # val.replace("e", ...) y "1e-3" se rompe (float() falla en silencio y
    # queda el rango por defecto -pi..pi). El modular usa \b y parsea
    # -1e-3..1e-3 correctamente, así que el G-code DIFIERE a propósito.
    (work / "plot_e.md").write_text(
        "# Plot e\n\n```plot\ny = sin(x)\nxrange = -1e-3, 1e-3\nwidth = 80\nheight = 50\n```\n", encoding="utf-8")
    p = run([PY, "md2gcode.py", str(work / "plot_e.md"), "--font", "sans",
             "--output-dir", str(orig_d / "pe"), "--output-format", "gcode"], cwd=orig_d)
    q = run([PY, "-m", "md2gcode", str(work / "plot_e.md"), "--font", "sans",
             "--output-dir", str(mod_d / "pe"), "--output-format", "gcode"],
            cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        a = list((orig_d / "pe").glob("*.gcode"))
        b = list((mod_d / "pe").glob("*.gcode"))
        # El modular debe haber parseado el rango bien (comprobación directa)
        sys.path.insert(0, str(MODULAR_ROOT))
        from md2gcode.markdown import _parse_plot_block
        xr = _parse_plot_block("y = sin(x)\nxrange = -1e-3, 1e-3\n")["xrange"]
        same, _ = gcode_diff(a[0], b[0]) if len(a) == len(b) == 1 else (True, "")
        ok = xr == (-0.001, 0.001) and not same
        d = (f"modular xrange={xr} (esperado (-0.001, 0.001)); "
             f"G-code orig vs mod {'iguales (MAL: el original debería diferir)' if same else 'difieren (esperado: el original usa -pi..pi por el bug P1)'}")
    report("plot: xrange = -1e-3, 1e-3 (P1, divergencia documentada)", ok, d)

    # ---------- 4h) CRLF (P3) — 1 H1 ----------
    (work / "crlf.md").write_bytes(
        b"# Titulo CRLF\r\n\r\nParrafo con tildes: nino, jamon.\r\n\r\n- item uno\r\n- item dos\r\n",
        )
    p = run([PY, "md2gcode.py", str(work / "crlf.md"), "--font", "sans",
             "--output-dir", str(orig_d / "cr"), "--output-format", "gcode"], cwd=orig_d)
    q = run([PY, "-m", "md2gcode", str(work / "crlf.md"), "--font", "sans",
             "--output-dir", str(mod_d / "cr"), "--output-format", "gcode"],
            cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        a = list((orig_d / "cr").glob("*.gcode"))
        b = list((mod_d / "cr").glob("*.gcode"))
        ok = len(a) == len(b) == 1
        if ok:
            ok, d = gcode_docs_h1(a, b, 175.0, 210.0,
                                  contar_h1_markdown(work / "crlf.md"))
    report("límite: documento con CRLF (P3)", ok, d)

    # ---------- 4i) Unicode fuera de Latin-1: emoji y CJK (P3) — 1 H1 ----------
    (work / "unicode.md").write_text(
        "# Unicode 😀\n\nHola 😀 mundo 你好世界 🎉 fin.\n\n- emoji 😀 en lista\n",
        encoding="utf-8")
    p = run([PY, "md2gcode.py", str(work / "unicode.md"), "--font", "sans",
             "--output-dir", str(orig_d / "u"), "--output-format", "gcode"], cwd=orig_d)
    q = run([PY, "-m", "md2gcode", str(work / "unicode.md"), "--font", "sans",
             "--output-dir", str(mod_d / "u"), "--output-format", "gcode"],
            cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        a = list((orig_d / "u").glob("*.gcode"))
        b = list((mod_d / "u").glob("*.gcode"))
        ok = len(a) == len(b) == 1
        if ok:
            ok, d = gcode_docs_h1(a, b, 175.0, 210.0,
                                  contar_h1_markdown(work / "unicode.md"))
    report("límite: emoji y CJK fuera de Latin-1 (P3)", ok, d)

    # ---------- 4j) LaTeX dentro de una lista (P2) — 1 H1 ----------
    (work / "latex_lista.md").write_text(
        "# Lista LaTeX\n\n- el área es $A = \\pi r^2$ y listo\n- segundo elemento $x^2$\n",
        encoding="utf-8")
    p = run([PY, "md2gcode.py", str(work / "latex_lista.md"), "--font", "sans",
             "--output-dir", str(orig_d / "ll"), "--output-format", "gcode"], cwd=orig_d)
    q = run([PY, "-m", "md2gcode", str(work / "latex_lista.md"), "--font", "sans",
             "--output-dir", str(mod_d / "ll"), "--output-format", "gcode"],
            cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        a = list((orig_d / "ll").glob("*.gcode"))
        b = list((mod_d / "ll").glob("*.gcode"))
        ok = len(a) == len(b) == 1
        if ok:
            ok, d = gcode_docs_h1(a, b, 175.0, 210.0,
                                  contar_h1_markdown(work / "latex_lista.md"))
    report("límite: LaTeX dentro de una lista (P2)", ok, d)

    # ---------- 4k) fila de tabla más alta que la página (N3) ----------
    # DIVERGENCIA DOCUMENTADA (intencionada): el original dibuja la fila
    # con y_bot por debajo de CY0 (coordenadas Y negativas en el G-code).
    # El modular la corta a la altura disponible con aviso, así que el
    # G-code DIFIERE a propósito y el modular no baja de Y=0.
    celda_larga = "palabra " * 600
    (work / "tabla_alta.md").write_text(
        "# Tabla alta\n\n| A | B |\n|---|---|\n| x | " + celda_larga + "|\n",
        encoding="utf-8")
    p = run([PY, "md2gcode.py", str(work / "tabla_alta.md"), "--font", "sans",
             "--output-dir", str(orig_d / "ta"), "--output-format", "pdf"], cwd=orig_d)
    q = run([PY, "-m", "md2gcode", str(work / "tabla_alta.md"), "--font", "sans",
             "--output-dir", str(mod_d / "ta"), "--output-format", "pdf"],
            cwd=mod_d, env_extra=env_mod)
    # Comparar en G-code (más directo para ver las Y): regenerar en gcode.
    p2 = run([PY, "md2gcode.py", str(work / "tabla_alta.md"), "--font", "sans",
              "--output-dir", str(orig_d / "tag"), "--output-format", "gcode"], cwd=orig_d)
    q2 = run([PY, "-m", "md2gcode", str(work / "tabla_alta.md"), "--font", "sans",
              "--output-dir", str(mod_d / "tag"), "--output-format", "gcode"],
             cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0 and p2.returncode == 0 and q2.returncode == 0
    d = ""
    if ok:
        def min_y(dire):
            ys = []
            for f in sorted(Path(dire).glob("*.gcode")):
                ys += [float(v) for v in re.findall(r"Y(-?\d+\.\d+)", f.read_text())]
            return min(ys) if ys else None
        y_o, y_m = min_y(orig_d / "tag"), min_y(mod_d / "tag")
        ok = (y_o is not None and y_o < 0.0 and y_m is not None and y_m >= 0.0)
        d = (f"Y mínima orig={y_o} (negativa: dibuja fuera del margen) vs "
             f"mod={y_m} (cortada a la página, N3)")
    report("tabla: fila más alta que la página (N3, divergencia documentada)", ok, d)

    # ---------- 4l) xrange inválido (P8): el original TAMBIÉN falla, pero
    # con ZeroDivisionError (to_mm divide por x1-x0=0); el modular falla
    # con un ValueError claro ("xrange inválido"). Ambos rc!=0; lo que se
    # comprueba es que el modular explica el problema y el original no.
    (work / "plot_malo.md").write_text(
        "# Plot malo\n\n```plot\ny = sin(x)\nxrange = 0, 0\nwidth = 80\nheight = 50\n```\n", encoding="utf-8")
    p = run([PY, "md2gcode.py", str(work / "plot_malo.md"), "--font", "sans",
             "--output-dir", str(orig_d / "pm"), "--output-format", "gcode"], cwd=orig_d)
    q = run([PY, "-m", "md2gcode", str(work / "plot_malo.md"), "--font", "sans",
             "--output-dir", str(mod_d / "pm"), "--output-format", "gcode"],
            cwd=mod_d, env_extra=env_mod)
    ok = (p.returncode != 0 and "ZeroDivisionError" in (p.stderr + p.stdout)
          and q.returncode != 0 and "xrange inválido" in (q.stderr + q.stdout))
    report("plot: xrange = 0, 0 (P8, el modular falla con error claro)",
           ok, f"rc orig={p.returncode} (ZeroDivisionError) mod={q.returncode} (ValueError: xrange inválido)")

    # ---------- 5) Fuente REAL (solo lectura, sin copiarla) ----------
    if REAL_FONT.exists():
        real_o, real_m = work / "real_o", work / "real_m"
        real_o.mkdir()
        real_m.mkdir()
        # original: se corre desde su ubicación real (encuentra mi_letra.json
        # junto a md2gcode.py); modular: --font-path absoluto, solo lectura.
        p = run([PY, "run_realista.py", str(DOC_PRUEBA),
                 "--output-dir", str(real_o), "--seed", "11"], cwd=ORIG_SRC)
        q = run([PY, "-m", "md2gcode.cli_realista", str(DOC_PRUEBA),
                 "--output-dir", str(real_m), "--seed", "11",
                 "--font-path", str(REAL_FONT)], cwd=real_m, env_extra=env_mod)
        ok = p.returncode == 0 and q.returncode == 0
        d = ""
        if ok:
            po = real_o / "doc_prueba.pdf"
            pm = real_m / "doc_prueba.pdf"
            no, _, bo, _ = pdf_streams(po)
            nm, _, bm, _ = pdf_streams(pm)
            ancho_r = _ancho_util_pdf_pt(bo[0]) if bo else 0.0
            close_ok, close_det, n_h1_r = streams_points_close_h1(
                pdf_raw_streams(po), pdf_raw_streams(pm), ancho_r, n_h1_doc)
            ok = no == nm and close_ok and n_h1_r == n_h1_doc
            # Con la letra real solo se reportan conteos: sin coordenadas.
            close_det = re.sub(r": \[\([^\]]*\)\]", "", close_det)
            d = (f"PDF real: {no} pág. (orig) vs {nm} (mod); streams con H1 contada "
                 f"({n_h1_r}/{n_h1_doc}) y tol 0.5 pt: {close_det}")
        report("fuente real: PDF realista (solo hashes/conteos; H1 contada)", ok, d)
        p = run([PY, str(ORIG_SRC / "md2gcode.py"), str(DOC_PRUEBA), "--font", "mi-letra",
                 "--output-dir", str(real_o / "g"), "--output-format", "gcode"] + jit,
                cwd=real_o)
        q = run([PY, "-m", "md2gcode", str(DOC_PRUEBA), "--font", "mi-letra",
                 "--font-path", str(REAL_FONT),
                 "--output-dir", str(real_m / "g"), "--output-format", "gcode"] + jit,
                cwd=real_m, env_extra=env_mod)
        ok = p.returncode == 0 and q.returncode == 0
        d = ""
        if ok:
            a = sorted((real_o / "g").glob("*.gcode"))
            b = sorted((real_m / "g").glob("*.gcode"))
            ok, d = gcode_docs_h1(a, b, 175.0, 210.0, n_h1_doc, estricto=False)
        report("fuente real: G-code (solo hashes/conteos; H1 contada)", ok, d)
    else:
        # Sin fuente real no hay nada que comparar aquí: es lo normal en
        # un clon limpio (la letra real nunca va en el repo). No es un
        # fallo; los checks con la fuente sintética sí corrieron.
        report("fuente real: no existe mi_letra.json, se omite (clon limpio: sin letra real)",
               True, "sin fuente real; los checks con la fuente sintética sí corrieron")

    # ---------- 6) Cobertura del segundo pase (hallazgos Claude §3/§6) ----------
    # 6a) opciones del CLI realista que antes no se cubrían: --bloques-cero,
    # --trazo-plano, --gotas y --tono. doc_prueba.md tiene 1 H1.
    opts = ["--bloques-cero", "2", "--trazo-plano", "--gotas", "0.5", "--tono", "0.3"]
    p = run([PY, "run_realista.py", str(DOC_PRUEBA), "--output-dir", str(orig_d / "o6a"),
             "--seed", "11"] + opts, cwd=orig_d)
    q = run([PY, "-m", "md2gcode.cli_realista", str(DOC_PRUEBA), "--output-dir", str(mod_d / "o6a"),
             "--seed", "11", "--font-path", str(SYNTH_FONT)] + opts, cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        po = orig_d / "o6a" / "doc_prueba.pdf"
        pm = mod_d / "o6a" / "doc_prueba.pdf"
        no, _, bo, _ = pdf_streams(po)
        nm, _, bm, _ = pdf_streams(pm)
        ancho_6a = _ancho_util_pdf_pt(bo[0]) if bo else 0.0
        close_ok, close_det, n_h1_6a = streams_points_close_h1(
            pdf_raw_streams(po), pdf_raw_streams(pm), ancho_6a, n_h1_doc)
        ok = no == nm and close_ok and n_h1_6a == n_h1_doc
        d = (f"{no} pág. (orig) vs {nm} (mod), streams con H1 contada "
             f"({n_h1_6a}/{n_h1_doc}) y tol 0.5 pt: {close_det}")
    else:
        d = f"rc orig={p.returncode} mod={q.returncode}"
    report("cli_realista: --bloques-cero 2 --trazo-plano --gotas 0.5 --tono 0.3", ok, d)

    # 6b) --blank del CLI del motor (opción nueva del modular: el original
    # no tiene --blank y BLANCO40 es texto para él). Solo modular: con
    # --blank el párrafo es espacio vacío (menos trazos que sin --blank).
    (work / "blank_cli.md").write_text(
        "# T\n\nTexto antes.\n\nBLANCO40\n\nTexto despues.\n", encoding="utf-8")
    q1 = run([PY, "-m", "md2gcode", str(work / "blank_cli.md"), "--font", "sans",
              "--output-dir", str(mod_d / "bc1"), "--output-format", "gcode"],
             cwd=mod_d, env_extra=env_mod)
    q2 = run([PY, "-m", "md2gcode", str(work / "blank_cli.md"), "--font", "sans", "--blank",
              "--output-dir", str(mod_d / "bc2"), "--output-format", "gcode"],
             cwd=mod_d, env_extra=env_mod)
    ok = q1.returncode == 0 and q2.returncode == 0
    d = ""
    if ok:
        a = list((mod_d / "bc1").glob("*.gcode"))
        b = list((mod_d / "bc2").glob("*.gcode"))
        ok = len(a) == len(b) == 1
        if ok:
            la, lb = a[0].read_text().splitlines(), b[0].read_text().splitlines()
            ok = la != lb and len(lb) < len(la)
            d = (f"sin --blank: {len(la)} líneas (BLANCO40 dibujado como texto); "
                 f"con --blank: {len(lb)} líneas (espacio vacío)")
    else:
        d = f"rc sin --blank={q1.returncode} con --blank={q2.returncode}"
    report("cli motor: --blank convierte BLANCO40 en espacio vacío (solo modular)", ok, d)

    # 6c) landscape en PDF (antes solo se probaba en G-code). Criterio
    # por conjunto de puntos con la regla H1 contada (el _hrule en
    # landscape abarca el ancho útil, 210 mm), no token a token: el clamp
    # N1 puede dividir un trazo en dos en landscape (p8: 336 vs 337
    # trazos) sin cambiar el dibujo (mismos puntos, dif. 0.000 pt).
    p = run([PY, "md2gcode.py", str(DOC_PRUEBA), "--font", "mi-letra",
             "--output-dir", str(orig_d / "lp"), "--output-format", "pdf",
             "--orientation", "landscape"] + jit, cwd=orig_d)
    q = run([PY, "-m", "md2gcode", str(DOC_PRUEBA), "--font", "mi-letra",
             "--font-path", str(SYNTH_FONT),
             "--output-dir", str(mod_d / "lp"), "--output-format", "pdf",
             "--orientation", "landscape"] + jit, cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        po = orig_d / "lp" / "doc_prueba.pdf"
        pm = mod_d / "lp" / "doc_prueba.pdf"
        no, _, bo, go = pdf_streams(po)
        nm, _, bm, gm = pdf_streams(pm)
        ancho_lp = _ancho_util_pdf_pt(bo[0]) if bo else 0.0
        pts_ok, pts_det, n_h1_lp = streams_points_close_h1(
            pdf_raw_streams(po), pdf_raw_streams(pm), ancho_lp, n_h1_doc)
        ok = (no, bo) == (nm, bm) and pts_ok and n_h1_lp == n_h1_doc
        d = (f"{no} pág. {bo[0]} vs {nm} pág. {bm[0]}; trazos por pág. "
             f"orig={[s for s, _ in go]} mod={[s for s, _ in gm]} "
             f"(p8 difiere en 1 por el clamp N1, mismo dibujo); "
             f"H1 contada {n_h1_lp}/{n_h1_doc}; puntos: {pts_det}")
    else:
        d = f"rc orig={p.returncode} mod={q.returncode}"
    report("límite: orientation landscape en PDF (mismo dibujo: puntos, tol 0.5 pt; H1 contada)", ok, d)

    # 6d) setters con valores NO predeterminados (Claude §3):
    # cap_body 7.0, márgenes 5/5/3/3, line_gap 0.4, jitter seed 7.
    # El driver corre en procesos separados (los setters mutan globales).
    driver = Path(__file__).resolve().parent / "driver_setters.py"
    p = run([PY, str(driver), str(DOC_PRUEBA), "--out-dir", str(orig_d / "s6d")],
            cwd=orig_d, env_extra={"PYTHONPATH": str(orig_d)})
    q = run([PY, str(driver), str(DOC_PRUEBA), "--out-dir", str(mod_d / "s6d"),
             "--font-path", str(SYNTH_FONT)], cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        a = sorted((orig_d / "s6d").glob("*.gcode"))
        b = sorted((mod_d / "s6d").glob("*.gcode"))
        ok, d = gcode_docs_h1(a, b, 175.0, 210.0, n_h1_doc, estricto=False)
    else:
        d = f"rc orig={p.returncode} mod={q.returncode} — {p.stderr[-300:] or q.stderr[-300:]}"
    report("setters no predeterminados (cap 7, márgenes 5/5/3/3, gap 0.4, seed 7)", ok, d)

    # 6e) samples enorme queda acotado (DoS, hallazgo Claude §6 Alto;
    # divergencia documentada: el original tardaría ~10 s y ~900 MB con
    # 3M muestras). Solo modular: debe terminar rápido y con salida acotada.
    (work / "plot_big.md").write_text(
        "# Plot grande\n\n```plot\ny = sin(x)\nsamples = 1000000\nwidth = 80\nheight = 50\n```\n", encoding="utf-8")
    t0 = time.monotonic()
    q = run([PY, "-m", "md2gcode", str(work / "plot_big.md"), "--font", "sans",
             "--output-dir", str(mod_d / "pb"), "--output-format", "gcode"],
            cwd=mod_d, env_extra=env_mod)
    dt = time.monotonic() - t0
    ok = q.returncode == 0 and dt < 60
    d = f"rc={q.returncode}, {dt:.1f} s"
    if q.returncode == 0:
        b = list((mod_d / "pb").glob("*.gcode"))
        ok = ok and len(b) == 1 and b[0].stat().st_size < 1_000_000
        sys.path.insert(0, str(MODULAR_ROOT))
        from md2gcode.markdown import _parse_plot_block
        n = _parse_plot_block("samples = 1000000\n")["samples"]
        ok = ok and n == 5000
        d = f"{dt:.1f} s, {b[0].stat().st_size} B de G-code, samples efectivo={n} (tope 5000)"
    report("plot: samples = 1000000 queda acotado a 5000 (anti-DoS, solo modular)", ok, d)

    # 6f) plot con y constante (hallazgo Claude §6, Medio): el original
    # aborta con TypeError (divergencia documentada); el modular dibuja
    # la recta y sigue con el resto del documento.
    (work / "plot_cte.md").write_text(
        "# Plot cte\n\n```plot\ny = 2\nwidth = 80\nheight = 50\n```\n\nTexto despues.\n", encoding="utf-8")
    p = run([PY, "md2gcode.py", str(work / "plot_cte.md"), "--font", "sans",
             "--output-dir", str(orig_d / "pc"), "--output-format", "gcode"], cwd=orig_d)
    q = run([PY, "-m", "md2gcode", str(work / "plot_cte.md"), "--font", "sans",
             "--output-dir", str(mod_d / "pc"), "--output-format", "gcode"],
            cwd=mod_d, env_extra=env_mod)
    ok = (p.returncode != 0 and "TypeError" in (p.stderr + p.stdout)
          and q.returncode == 0)
    d = f"rc orig={p.returncode} (TypeError) mod={q.returncode}"
    if q.returncode == 0:
        b = list((mod_d / "pc").glob("*.gcode"))
        ok = ok and len(b) == 1 and b[0].stat().st_size > 0
        d += f"; G-code modular: {b[0].stat().st_size} B (recta + texto)"
    report("plot: y = 2 constante (el original aborta con TypeError; el modular la dibuja)", ok, d)

    # 6g) BLANCO mayor que la hoja (hallazgo Claude §6, Medio): el
    # original genera 3 páginas (dos vacías); el modular recorta el
    # blanco a la altura útil: 2 páginas (una en blanco + texto).
    # Divergencia documentada.
    (work / "blanco500.md").write_text("BLANCO500\n\nTexto despues.\n", encoding="utf-8")
    p = run([PY, "run_realista.py", str(work / "blanco500.md"),
             "--output-dir", str(orig_d / "b5"), "--seed", "11"], cwd=orig_d)
    q = run([PY, "-m", "md2gcode.cli_realista", str(work / "blanco500.md"),
             "--output-dir", str(mod_d / "b5"), "--seed", "11",
             "--font-path", str(SYNTH_FONT)], cwd=mod_d, env_extra=env_mod)
    ok = p.returncode == 0 and q.returncode == 0
    d = ""
    if ok:
        no, _, _, _ = pdf_streams(orig_d / "b5" / "blanco500.pdf")
        nm, _, _, _ = pdf_streams(mod_d / "b5" / "blanco500.pdf")
        ok = no == 3 and nm == 2
        d = f"orig={no} pág. (dos vacías) vs mod={nm} pág. (una en blanco + texto)"
    else:
        d = f"rc orig={p.returncode} mod={q.returncode}"
    report("límite: BLANCO500 al inicio (recortado a la página útil)", ok, d)

    # 6h) Red de seguridad por gráfica + no mutar el jitter del llamador
    # (hallazgos Claude §6): checks en proceso contra el paquete modular.
    sys.path.insert(0, str(MODULAR_ROOT))
    from md2gcode import config as _cfg
    from md2gcode import render_pages as _rp
    from md2gcode.fonts import TextEngine as _TE
    from md2gcode.jitter import HumanJitterConfig as _HJC
    from md2gcode.layout import Layout as _Lay
    from md2gcode.model import Block as _Blk
    # 6h1: una gráfica que falla en layout no pierde el documento
    # (el parse ya rechaza xrange 0,0; esto es la red de seguridad).
    _cfg._configure_page("portrait")
    _eng = _TE("sans", jitter=_HJC(enabled=False))
    _lay = _Lay(_eng, output_format="gcode")
    _pages = _lay.run([_Blk(kind="plot", plot_cfg={"exprs": ["sin(x)"], "xrange": (0, 0),
                                                   "yrange": None, "width": 80.0, "height": 50.0,
                                                   "samples": 300, "title": ""}),
                       _Blk(kind="paragraph", text="Texto despues de la grafica mala.")],
                      font_name="sans")
    _g1 = sum(pg.count("\nG1 X") for pg in _pages)
    report("layout: gráfica que falla no pierde el documento (texto sobrevive)",
           len(_pages) == 1 and _g1 > 0, f"{len(_pages)} pág., {_g1} movimientos G1 del texto")
    # 6h2: render_pages con natural por bloque no muta el config del llamador.
    _cfgj = _HJC(enabled=True, natural=1.0, seed=11)
    _rp("# T\n\nHola mundo.\n", font_key="sans", output_format="gcode",
        human_jitter=_cfgj, natural_inicio=0.0, natural_resto=0.7, bloques_cero=1)
    report("layout: _text_block no muta el HumanJitterConfig del llamador",
           _cfgj.natural == 1.0, f"natural del llamador tras render: {_cfgj.natural} (esperado 1.0)")

    # 6i) Lectura de G-code con encoding explícito (api.py:246-247): con
    # LC_ALL=C (y sin coerción a C.UTF-8) el locale por defecto es ASCII
    # y read_text() sin encoding rompía las estadísticas (el G-code lleva
    # "—" en la cabecera). Solo modular.
    (work / "guion.md").write_text("# Título — con raya\n\nTexto con — em dash.\n", encoding="utf-8")
    env_c = {"LC_ALL": "C", "LANG": "C", "PYTHONCOERCECLOCALE": "0"}
    q = run([PY, "-m", "md2gcode", str(work / "guion.md"), "--font", "sans",
             "--output-dir", str(mod_d / "gc"), "--output-format", "gcode"],
            cwd=mod_d, env_extra={**env_mod, **env_c})
    ok = q.returncode == 0 and "Pen-down" in q.stdout
    report("api: estadísticas con LC_ALL=C (read_text con encoding UTF-8)",
           ok, f"rc={q.returncode}" + ("" if ok else f" — {q.stderr[-300:]}"))

    # ---------- 7) La comparación sigue siendo exigente (datos sintéticos) ----------
    autopruebas_comparacion()

    print()
    fails = [r for r in RESULTS if not r[1]]
    return 0 if not fails else 1


def main():
    try:
        rc = run_all()
    except Exception as exc:  # noqa: BLE001 - que siempre imprima el veredicto
        report("ejecución de la prueba (excepción)", False, f"{type(exc).__name__}: {exc}")
        print()
        print("FALLA")
        return 1
    print("PASA" if rc == 0 else "FALLA")
    return rc


if __name__ == "__main__":
    sys.exit(main())