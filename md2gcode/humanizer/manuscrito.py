#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Banco vectorial de palabras manuscritas reales + compositor SVG.

Deps: pip install numpy opencv-python pymupdf
  python manuscrito.py construir hojas.pdf --trans transcripciones.json --out salida
  python manuscrito.py componer "frase nueva" --banco salida/banco.json --out frase.svg

transcripciones.json: {"1": ["texto renglon 1", "texto renglon 2"], "2": {"1": "..."}}
(claves = numero de pagina; renglones = lista o dict {n: texto}, de arriba hacia abajo).

Segmentacion: cada renglon se alinea con sus palabras transcritas (programacion dinamica sobre
huecos y ligaduras finas, con ancho esperado por caracteres). Un renglon entra al banco solo si
la segmentacion tiene detectadas = transcritas Y pasa la puerta de credibilidad. Ojo: la alineacion
siempre produce tantas palabras como se transcriben, asi que el conteo por si solo no detecta texto
equivocado; eso lo hace la puerta. --control mide con tus hojas cuantos textos equivocados acepta. Salidas:
tabla.csv (por renglon), cortes.csv (por corte), y debug_pN.jpg con --debug (revisar a ojo).

La puerta solo es fiable con texto conocido. Un renglon de una sola palabra no tiene cortes que
aporten evidencia (su confianza seria 1 por construccion): queda excluido y marcado para revision
manual salvo que se pase --permitir-una-palabra tras revisarlo a ojo. El rescate de margen exige
ademas una confianza minima (--rescate-conf-min, 0.20 por defecto). Al componer, cada variante se
normaliza a la altura x mediana del banco llevada al dpi de salida (--dpi-salida, 300 por defecto;
--altura-x lo fija a mano), para no mezclar tamanos en pixeles crudos de titulos y prosa ni depender
del dpi al que se construyo el banco. El banco se valida al cargarlo y todas las salidas se escriben
de forma atomica (temporal en el mismo directorio + os.replace).
"""
import argparse, csv, html, io, json, math, os, random, re, sys, tempfile, unicodedata
from contextlib import contextmanager
import cv2, numpy as np
try:
    import pymupdf as fitz
except ImportError:
    import fitz

norm = lambda s: unicodedata.normalize("NFC", s).lower()
hx = lambda c: "#%02x%02x%02x" % tuple(int(np.clip(round(float(v)), 0, 255)) for v in c)
num = lambda s: int(re.search(r"\d+", str(s)).group())

_COLOR = re.compile(r"^(#[0-9a-fA-F]{3}|#[0-9a-fA-F]{6}|[a-zA-Z]{1,32})$")


def _es_numero(v):
    """Numero real finito (bool y str no cuentan: un banco editado a mano no cuela texto en el SVG)."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _num(v, campo="numero"):
    if not _es_numero(v):
        raise ValueError(f"{campo} no es un numero finito: {v!r}")
    return float(v)


def _fmt(v, campo="numero"):
    return f"{_num(v, campo):g}"


def _color(v, campo="color"):
    if not isinstance(v, str) or not _COLOR.match(v):
        raise ValueError(f"{campo} no es un color valido (#rgb, #rrggbb o nombre): {v!r}")
    return v


def _attr(v):
    """Valor de atributo SVG escapado (comillas incluidas)."""
    return html.escape(str(v), quote=True)


@contextmanager
def _temporal(ruta):
    """Archivo temporal en el mismo directorio que `ruta`; al salir bien, os.replace atomico.
    Si algo falla, el temporal se borra y el destino anterior queda intacto."""
    ruta = os.fspath(ruta)
    carpeta = os.path.dirname(os.path.abspath(ruta))
    os.makedirs(carpeta, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=carpeta, prefix=".tmp-", suffix=".part")
    try:
        with os.fdopen(fd, "wb") as f:
            yield f
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, ruta)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def escribir_atomico(ruta, datos):
    """Escribe str/bytes en `ruta` de forma atomica (temporal + os.replace)."""
    if isinstance(datos, str):
        datos = datos.encode("utf-8")
    with _temporal(ruta) as f:
        f.write(datos)


# ---------- 1) PDF -> pixeles, quitar rejilla cian, segmentar tinta ----------
def paginas(pdf, dpi):
    with fitz.open(pdf) as d:
        for i, p in enumerate(d, 1):
            px = p.get_pixmap(dpi=dpi, colorspace=fitz.csRGB, alpha=False)
            yield i, np.frombuffer(px.samples, np.uint8).reshape(px.h, px.w, 3).copy()


def segmentar(rgb, rejilla, umbral=None, tinta="ambas"):
    """Canal G: la rejilla cian es clara en G, la tinta azul/negra es oscura.
    Devuelve mascara uint8, canal G limpio (rejilla=255) y umbral."""
    r, g, b = (rgb[..., i].astype(np.int16) for i in range(3))
    gg = rgb[..., 1].copy()
    if rejilla:
        gg[(g - r > 35) & (b - r > 35) & (abs(g - b) < 60) & (g > 110)] = 255
    t = int(umbral or np.clip(cv2.threshold(gg, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[0], 80, 160))
    ink = gg < t
    azul = ink & (b - r > 30)
    m = {"ambas": ink, "azul": azul, "negra": ink & ~azul}[tinta]
    h, w = m.shape
    mg = int(.015 * min(h, w))
    m[:mg] = m[-mg:] = False
    m[:, :mg] = m[:, -mg:] = False
    return m.astype(np.uint8), gg, t


# ---------- 2) renglones y palabras ----------
def renglones(m, dpi):
    n, lab, st, cen = cv2.connectedComponentsWithStats(m, connectivity=8)
    H, W = m.shape
    amin = max(6, 12 * (dpi / 300) ** 2)
    ok = np.zeros(n, bool)
    for i in range(1, n):
        x, y, w, h, a = st[i]
        ok[i] = a >= amin and w < .5 * W and h < .2 * H
    prof = ok[lab].sum(1).astype(float)
    s = int(dpi * .02) + 1
    k = np.exp(-.5 * (np.arange(-3 * s, 3 * s + 1) / s) ** 2)
    sp = np.convolve(prof, k / k.sum(), "same")
    if sp.max() <= 0:
        return lab, st, []
    on = sp > .2 * sp[sp > .05 * sp.max()].mean()
    d = np.diff(np.r_[0, on.astype(int), 0])
    runs = []
    for a, b in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
        if runs and a - runs[-1][1] < dpi * .02:
            runs[-1][1] = b
        else:
            runs.append([a, b])
    runs = [r for r in runs if r[1] - r[0] >= dpi * .05]
    if not runs:
        return lab, st, []
    med = np.median([b - a for a, b in runs])

    def split(a, b):
        if b - a <= 1.7 * med:
            return [(a, b)]
        lo, hi = a + int(.3 * (b - a)), a + int(.7 * (b - a))
        mid = lo + int(np.argmin(sp[lo:hi]))
        if sp[mid] > .35 * min(sp[a:mid].max(), sp[mid:b].max()):
            return [(a, b)]                            # banda alta sin valle real (p. ej. titulo): no partir
        return split(a, mid) + split(mid, b)

    bands = [q for a, b in runs for q in split(a, b)]
    ids = [[] for _ in bands]
    for i in np.flatnonzero(ok):
        cy = cen[i][1]
        d = [0 if a <= cy <= b else min(abs(cy - a), abs(cy - b)) for a, b in bands]
        j = int(np.argmin(d))
        if d[j] <= .5 * med:
            ids[j].append(int(i))
    return lab, st, [(a, b, v) for (a, b), v in zip(bands, ids) if v]


# Constantes de la puerta. Todo en unidades de altura x (H) o grosor de trazo (sw): no dependen del dpi.
G0, G1 = .20, .15          # evidencia de un hueco: (hueco/H - G0) / G1, acotada a [-1.5, 3]
MAX_GROSOR = 1.6           # tinta maxima atravesada por un corte sin hueco (en trazos)
MAX_Z = 1.8                # desvio maximo del ancho de UNA palabra (en sigmas)
MAX_RMS = 1.05             # (prosa correcta medida hasta .99) desvio cuadratico medio de anchos del RENGLON (detecta texto equivocado)
HUECO_LIBRE = .35          # hueco sin usar que puede ser ambiguo: >= esto (en H), mayor que el menor usado y en posicion de frontera
TOL_POS = 2.0              # "posicion de frontera": al usarlo, la suma de z^2 de las 2 palabras vecinas sube a lo mas esto
RMS_DUDOSO = .40           # hueco_sobrante solo pesa si ademas los anchos encajan regular
CONF_MIN = .30             # margen minimo: 1-exp(-ventaja sobre la mejor segmentacion alternativa)
RESCATE_HUECO = .65        # rescate de margen: todos los cortes en huecos reales >= esto (en H, evidencia saturada)
RESCATE_RMS = .95          # y anchos que encajan; el margen solo es bajo porque hay huecos de letra parecidos
RESCATE_CONF_MIN = .20     # pero el rescate no vale con confianza casi nula: minimo ajustable (--rescate-conf-min).
                           # El titulo rescatado tenia 0.28; subirlo por encima lo vuelve a excluir, bajarlo
                           # deja pasar rescates cada vez mas dudosos (medirlo con --control, no a ojo).
DPI_SALIDA = 300           # dpi de referencia del compositor: el banco se normaliza a este dpi
ESCALA_MIN, ESCALA_MAX = .5, 2.0   # tope de la normalizacion por altura x (un punto suelto no se vuelve letra)


def peso(tok):
    """Ancho relativo esperado de una palabra segun sus caracteres."""
    t = 0.0
    for ch in unicodedata.normalize("NFD", tok):
        if unicodedata.combining(ch):
            continue
        if ch in "iIl!|.,;:'\"`´¡":
            t += .45
        elif ch in "jfrt()[]1-":
            t += .7
        elif ch in "mwMW%@—":
            t += 1.5
        elif ch.isupper():
            t += 1.3
        else:
            t += 1.0
    return max(t, .45)


def analizar(ids, st, lab):
    """Geometria del renglon: pixeles de tinta, inclinacion, franja x-height y grosor de trazo."""
    x0 = min(st[i][0] for i in ids); x1 = max(st[i][0] + st[i][2] for i in ids)
    y0 = min(st[i][1] for i in ids); y1 = max(st[i][1] + st[i][3] for i in ids)
    lm = np.isin(lab[y0:y1, x0:x1], ids)
    ys, xs = np.nonzero(lm)
    rs = np.convolve(lm.sum(1).astype(float), [1 / 3] * 3, "same")
    core = np.flatnonzero(rs >= .4 * rs.max())
    top, base = int(core[0]), int(core[-1]) + 1
    H = max(base - top, 4)
    dt = cv2.distanceTransform(np.pad(lm.astype(np.uint8), 1), cv2.DIST_L2, 3)
    cresta = (dt > 0) & (dt >= cv2.dilate(dt, np.ones((3, 3), np.uint8)))
    sw = max(2 * float(np.median(dt[cresta])) - 1, 1.0)
    # inclinacion: el cizallado que vuelve mas "picuda" la proyeccion vertical
    mejor = (-1.0, 0.0, None)
    for k in sorted(np.arange(-.5, .51, .05), key=abs):
        u = np.rint(xs + k * (ys - base)).astype(int)
        h = np.bincount(u - u.min()).astype(float)
        s = float((h * h).sum())
        if s > mejor[0] * 1.02:                       # exige mejora clara frente a menor inclinacion
            mejor = (s, float(k), u)
    k, u = mejor[1], mejor[2]
    off = int(u.min()); u = u - off
    enc = (ys >= top) & (ys < base)
    n = int(u.max()) + 1
    return dict(x0=int(x0), y0=int(y0), y1=int(y1), ys=ys + y0, xs=xs + x0, u=u, off=off, k=k,
                base=base + y0, H=H, sw=sw, comp=lab[ys + y0, xs + x0],
                full=np.bincount(u, minlength=n), core=np.bincount(u[enc], minlength=n))


def _tramos(mask):
    d = np.diff(np.r_[0, mask.astype(int), 0])
    return zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1))


def candidatos(g):
    """Fronteras posibles: (a) huecos sin tinta en la franja x-height; (b) valles finos (ligaduras).
    a = fin de la palabra izquierda, b = inicio de la derecha, x = columna de corte."""
    full, core, H, sw = g["full"], g["core"], g["H"], g["sw"]
    n, out = len(full), []
    for a, b in _tramos(core == 0):
        if a == 0 or b == n:
            continue
        mn = full[a:b].min()
        x = a + int(np.median(np.flatnonzero(full[a:b] == mn)))
        hueco = (b - a) / H
        out.append(dict(a=int(a), b=int(b), x=int(x), tipo="hueco", hueco=hueco, grosor=0.0,
                        E=float(np.clip((hueco - G0) / G1, -1.5, 3))))
    for a, b in _tramos((full <= 2.2 * sw) & (core > 0)):
        if a == 0 or b == n:
            continue
        mn = full[a:b].min()
        x = int(a + int(np.median(np.flatnonzero(full[a:b] == mn))))
        if any(c["tipo"] == "hueco" and c["a"] - sw <= x <= c["b"] + sw for c in out):
            continue
        gr = float(full[x] / sw)
        out.append(dict(a=x, b=x, x=x, tipo="ligadura", hueco=0.0, grosor=gr, E=-2.0 - 2 * max(0, gr - 1)))
    return sorted(out, key=lambda c: c["x"])


def _sigma(L):
    return .15 + .25 / np.maximum(L, 1)


def _dp(cand, L, esc, fin, minw):
    """Mejor eleccion de len(L)-1 fronteras: evidencia de cada corte - desajuste de ancho de cada palabra."""
    nodos = [dict(a=0, b=0, E=0.0)] + cand + [dict(a=fin, b=fin, E=0.0)]
    m = len(nodos)
    a = np.array([c["a"] for c in nodos], float); b = np.array([c["b"] for c in nodos], float)
    E = np.array([c["E"] for c in nodos], float)
    W = a[None, :] - b[:, None]                                   # W[i,j] = palabra entre nodo i y nodo j
    valido = (W >= minw) & np.triu(np.ones((m, m), bool), 1)
    lw = np.log(np.maximum(W, 1))
    D = np.full(m, -np.inf); D[0] = 0.0
    atras = []
    for k, l in enumerate(L):
        costo = .5 * ((lw - math.log(esc * l)) / _sigma(l)) ** 2
        M = np.where(valido, D[:, None] - costo, -np.inf)
        if k < len(L) - 1:
            M[:, -1] = -np.inf
        else:
            M[:, :-1] = -np.inf
        atras.append(M.argmax(0))
        D = M.max(0) + E
    if not np.isfinite(D[-1]):
        return None, -np.inf
    j, sel = m - 1, []
    for k in range(len(L) - 1, 0, -1):
        j = int(atras[k][j])
        sel.append(j - 1)
    return sel[::-1], float(D[-1])


def alinear(g, toks):
    """Alinea el renglon con sus palabras transcritas. None si no hay segmentacion posible."""
    cand = candidatos(g)
    L = [peso(t) for t in toks]
    n, fin, H = len(L), len(g["full"]), g["H"]
    minw = max(g["sw"], .12 * H)
    huecos = sorted((c["b"] - c["a"] for c in cand if c["tipo"] == "hueco"), reverse=True)
    esc = max(fin - sum(huecos[:n - 1]), .5 * fin) / sum(L)
    for _ in range(3):                                            # ajusta la escala px/caracter del renglon
        sel, total = _dp(cand, L, esc, fin, minw)
        if sel is None:
            return None
        cortes = [cand[i] for i in sel]
        anchos = np.array([q - p for p, q in zip([0] + [c["b"] for c in cortes], [c["a"] for c in cortes] + [fin])], float)
        nueva = float(anchos.sum() / sum(L))
        if abs(nueva - esc) < .01 * esc:
            break
        esc = nueva
    sel, total = _dp(cand, L, esc, fin, minw)
    if sel is None:
        return None
    cortes = [dict(cand[i]) for i in sel]
    anchos = np.array([q - p for p, q in zip([0] + [c["b"] for c in cortes], [c["a"] for c in cortes] + [fin])], float)
    z = np.log(anchos / (esc * np.array(L))) / _sigma(np.array(L))
    for c in cortes:                                              # ventaja de cada corte sobre prescindir de el
        resto = [q for q in cand if abs(q["x"] - c["x"]) > .3 * H]
        _, alt = _dp(resto, L, esc, fin, minw)
        c["margen"] = float(total - alt) if np.isfinite(alt) else 99.0
    return dict(cortes=cortes, z=z, cand=cand, L=np.array(L), esc=esc, fin=fin, minw=minw)


def hueco_ambiguo(r, menor, max_z):
    """Ancho (en H) del mayor hueco sin usar que compite de verdad con un corte elegido; 0 si ninguno.
    Debe ser mayor que el menor hueco usado Y poder reemplazar a un corte vecino sin estropear los anchos.
    El espacio entre letras sueltas dentro de una palabra larga no cumple lo segundo."""
    cortes, L = r["cortes"], r["L"]
    usados = [c["x"] for c in cortes]

    def z(cs):
        W = np.array([c["a"] for c in cs] + [r["fin"]], float) - np.array([0] + [c["b"] for c in cs], float)
        return np.log(W / (r["esc"] * L)) / _sigma(L) if (W >= r["minw"]).all() else None

    z0, peor = z(cortes), 0.0
    for c in r["cand"]:
        if c["tipo"] != "hueco" or c["x"] in usados or c["hueco"] < HUECO_LIBRE or c["hueco"] <= menor:
            continue
        k = int(np.searchsorted(usados, c["x"]))
        for j in (k - 1, k):                                       # corte vecino a la izquierda / derecha
            if not 0 <= j < len(cortes):
                continue
            z1 = z(cortes[:j] + [c] + cortes[j + 1:])
            if z1 is None:
                continue
            par = slice(j, j + 2)
            if np.abs(z1[par]).max() <= max_z and (z1[par] ** 2).sum() <= (z0[par] ** 2).sum() + TOL_POS:
                peor = max(peor, c["hueco"])
    return peor


def asignar(g, xcortes):
    """Indice de palabra por pixel. Un componente conexo va entero a su palabra dominante
    (no recorta descendentes, tildes ni barras); solo se parte por columna el que une dos palabras."""
    w = np.searchsorted(np.asarray(xcortes), g["u"], side="right")
    for c in np.unique(g["comp"]):
        s = g["comp"] == c
        v = np.bincount(w[s])
        if v.max() >= .85 * v.sum():
            w[s] = v.argmax()
    return w


def palabras(ids, st, lab, toks, alineada=True, conf_min=CONF_MIN, max_rms=MAX_RMS, max_z=MAX_Z, ref=None, max_esc=0.0,
             permitir_una_palabra=False, rescate_conf_min=RESCATE_CONF_MIN):
    """Devuelve (geometria, x de cortes propuestos, meta). meta['pasa'] solo si la segmentacion es creible.

    Una sola palabra: no hay cortes, el ancho encaja por construccion (la escala sale del propio
    renglon) y la confianza seria 1 sin evidencia alguna. Queda excluida con
    motivo='una_palabra_revision_manual' y conf='' salvo permitir_una_palabra=True, que significa
    que una persona ya la reviso a ojo en el debug; ni asi se le inventa una confianza."""
    if not _es_numero(rescate_conf_min) or not 0 <= rescate_conf_min <= 1:
        raise ValueError(f"rescate_conf_min fuera de [0, 1]: {rescate_conf_min!r}")
    g = analizar(ids, st, lab)
    meta = dict(guiadas="", metodo="guiado", conf="", motivo="", pasa=0, min_hueco="", ambiguo="",
                max_grosor="", peor_z="", rms_z="", escala="", cortes=[], revision_manual=0)
    n = len(toks)
    if n == 0:
        meta.update(metodo="", motivo="sin_transcripcion")
        return g, [], meta
    r = alinear(g, toks)
    if r is None:
        meta.update(metodo="sin_solucion", motivo="sin_solucion")
        return g, [], meta
    cortes = r["cortes"]
    una = n == 1
    # Sin cortes no hay margen que medir: conf=None, nunca 1.0 por defecto.
    conf = None if una else 1 - math.exp(-max(min(c["margen"] for c in cortes), 0))
    menor = min((c["hueco"] for c in cortes if c["tipo"] == "hueco"), default=None)
    grosor = max((c["grosor"] for c in cortes), default=0.0)
    peor = float(np.abs(r["z"]).max())
    amb = hueco_ambiguo(r, menor or 0.0, max_z)
    meta.update(guiadas=n, conf="" if conf is None else round(conf, 2), cortes=cortes,
                revision_manual=int(una and not permitir_una_palabra),
                ambiguo=round(amb, 2) if amb else "",
                min_hueco="" if menor is None else round(menor, 2), max_grosor=round(grosor, 2), peor_z=round(peor, 2),
                rms_z=round(float(np.sqrt((r["z"] ** 2).mean())), 2))
    fallos = []
    if ref:                                                       # ancho por caracter frente al resto del documento
        meta["escala"] = round(float(r["esc"] / g["H"] / ref), 2)
        if max_esc and abs(math.log(r["esc"] / g["H"] / ref)) > math.log(max_esc):
            fallos.append("escala")
    if peor > max_z:
        fallos.append("ancho_palabra")
    if meta["rms_z"] > max_rms:
        fallos.append("anchos_renglon")
    if grosor > MAX_GROSOR:
        fallos.append("corte_grueso")
    if meta["rms_z"] > RMS_DUDOSO and amb:
        fallos.append("hueco_sobrante")
    if una and not permitir_una_palabra:
        fallos.append("una_palabra_revision_manual")
    elif conf is not None and conf < conf_min:
        fallos.append("margen")
    if not alineada:
        fallos.append("pagina_desalineada")
    if fallos == ["margen"] and cortes and all(c["tipo"] == "hueco" for c in cortes) \
            and menor is not None and menor >= RESCATE_HUECO and meta["rms_z"] <= RESCATE_RMS and not amb \
            and conf is not None and conf >= rescate_conf_min:
        # Titulo hoja 6 (conf 0.28): cortes en huecos grandes y anchos correctos; el margen
        # es bajo porque la alternativa usa huecos entre letras casi igual de grandes. Pero con
        # conf por debajo de rescate_conf_min la alternativa casi empata: no se rescata.
        fallos, meta["motivo"] = [], "margen_rescatado"
    if una and permitir_una_palabra and not fallos:
        meta["motivo"] = "una_palabra_manual"
    meta.update(motivo=meta["motivo"] or "+".join(fallos), pasa=int(not fallos))
    return g, [c["x"] for c in cortes], meta


def textos_falsos(toks, otros):
    """Transcripciones equivocadas a proposito, hechas con texto real del mismo documento."""
    n = len(toks)
    out = []
    ajenos = [t for t in otros if t and t != toks]
    ajenos.sort(key=lambda t: (abs(len(t) - n), " ".join(t)))          # primero las mas parecidas en n.o de palabras
    out += [("otro_renglon", t) for t in ajenos[:12]]
    if n >= 2:
        if toks[1:] + toks[:1] != toks:
            out.append(("orden_rotado", toks[1:] + toks[:1]))
        i = min(range(n), key=lambda k: peso(toks[k]))
        out.append(("falta_palabra", toks[:i] + toks[i + 1:]))
    j = max(range(n), key=lambda k: peso(toks[k]))
    out.append(("sobra_palabra", toks[:j + 1] + toks[j:]))
    return out


# ---------- 4) vectorizar palabra ----------
def vectorizar(rgb, gg, lab, g, sel, t, S=3):
    """Vectoriza los pixeles g[sel] (una palabra completa)."""
    H, W = gg.shape
    ys, xs = g["ys"][sel], g["xs"][sel]
    if xs.size == 0:
        return None
    x0, x1, y0, y1 = int(xs.min()), int(xs.max()) + 1, int(ys.min()), int(ys.max()) + 1
    ox, ex, oy, ey = max(x0 - 3, 0), min(x1 + 3, W), max(y0 - 3, 0), min(y1 + 3, H)
    m = np.zeros((ey - oy, ex - ox), np.uint8)
    m[ys - oy, xs - ox] = 1
    gc = gg[oy:ey, ox:ex]
    ajena = (lab[oy:ey, ox:ex] > 0) & (m == 0)
    borde = (cv2.dilate(m, np.ones((3, 3), np.uint8)) > 0) & ~ajena
    soft = np.where(borde, gc, 255).astype(np.uint8)
    # borde a media altura entre tinta y papel: un umbral alto de segmentacion no engrosa el trazo
    papel = np.median(gc[(m == 0) & (gc > t)]) if ((m == 0) & (gc > t)).any() else 255
    tv = min(float(t), (float(np.percentile(gc[m > 0], 20)) + float(papel)) / 2)
    up = cv2.resize(soft, None, fx=S, fy=S, interpolation=cv2.INTER_CUBIC)
    cs, _ = cv2.findContours((up < tv).astype(np.uint8), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    cont = []
    for c in cs:
        if len(c) < 4 or cv2.contourArea(c) < 2 * S * S:
            continue
        a = cv2.approxPolyDP(c, 1.0, True)[:, 0, :].astype(float)
        a = (a + .5) / S + [ox - x0, oy - y0]
        cont.append(np.round(a, 1).tolist())
    if not cont:
        # Tinta presente pero nada vectorizable (puntos sueltos, trazo de 1 px): la palabra no
        # puede entrar al banco como variante vacia que el compositor contaria como cubierta.
        return None
    mm = m[y0 - oy:y1 - oy]
    rs = np.convolve(mm.sum(1).astype(float), [1 / 3] * 3, "same")
    core = np.flatnonzero(rs >= .4 * rs.max())
    top, base = int(core[0]), int(core[-1]) + 1          # baseline relativa al borde superior
    mo = cv2.moments(mm, True)
    slant = math.degrees(math.atan2(-mo["mu11"], mo["mu02"])) if mo["mu02"] > 0 else 0.0
    px = m > 0
    sub = rgb[oy:ey, ox:ex]
    oscuro = px & (gc <= np.percentile(gc[px], 30))
    br = np.median(sub[px][:, 2].astype(int) - sub[px][:, 0].astype(int))
    return dict(w=x1 - x0, h=y1 - y0, baseline=base, x_height=base - top,
                slant=round(slant, 2), tinta="azul" if br > 30 else "negra",
                color=hx(sub[oscuro].mean(0)), contornos=cont, bbox=[x0, y0, x1, y1])


def d_path(cs, escala=1.0):
    """Path SVG desde contornos [[x, y], ...]; valida numeros y aplica la escala de normalizacion."""
    s = _num(escala, "escala")
    if s <= 0:
        raise ValueError(f"escala no positiva: {escala!r}")
    if not isinstance(cs, (list, tuple)) or not cs:
        raise ValueError("contornos vacios o no es una lista")
    partes = []
    for c in cs:
        if not isinstance(c, (list, tuple)) or len(c) < 3:
            raise ValueError(f"contorno con menos de 3 puntos: {c!r}")
        pts = []
        for p in c:
            if not isinstance(p, (list, tuple)) or len(p) != 2:
                raise ValueError(f"punto de contorno invalido: {p!r}")
            pts.append(f"{_num(p[0], 'x') * s:g} {_num(p[1], 'y') * s:g}")
        partes.append("M" + "L".join(pts) + "Z")
    return "".join(partes)


def svg_palabra(v):
    w, h, base = _fmt(v["w"], "w"), _fmt(v["h"], "h"), _fmt(v["baseline"], "baseline")
    if _num(v["w"], "w") <= 0 or _num(v["h"], "h") <= 0:
        raise ValueError(f"w/h no positivos: {v['w']!r} x {v['h']!r}")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">'
            f'<path fill="{_attr(_color(v["color"]))}" fill-rule="evenodd" d="{_attr(d_path(v["contornos"]))}"/>'
            f'<line id="baseline" x1="0" x2="{w}" y1="{base}" y2="{base}" '
            f'stroke="#f00" stroke-width=".6" stroke-dasharray="4 3"/></svg>')


# ---------- 3) puerta de calidad + construccion del banco ----------
def cargar_trans(path):
    out = {}
    with open(path, encoding="utf-8") as f:
        datos = json.load(f)
    for k, v in datos.items():
        if not re.search(r"\d+", str(k)):
            continue
        rows = [v[q] for q in sorted(v, key=num)] if isinstance(v, dict) else list(v)
        out[num(k)] = [r.split() if isinstance(r, str) else list(r) for r in rows]
    return out


def _ascii(s):
    return unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode() or "?"


def validar_banco(B):
    """Valida un banco cargado de JSON antes de componer. Lanza ValueError con el motivo.

    Un banco editado a mano o de una version vieja no debe componer palabras vacias ni colar
    texto en atributos del SVG: ids y colores se validan/escapan, todo numero debe ser finito
    y cada variante debe traer contornos no vacios y altura x usable para normalizar."""
    if not isinstance(B, dict):
        raise ValueError("el banco no es un objeto JSON")
    dpi = B.get("dpi")
    if not _es_numero(dpi) or not 10 <= dpi <= 10000:
        raise ValueError(f"banco sin dpi valido (hace falta para normalizar tamanos): {dpi!r}")
    P = B.get("palabras")
    if not isinstance(P, dict) or not P:
        raise ValueError("el banco no trae 'palabras'")
    ids = set()
    for tok, variantes in P.items():
        if not isinstance(tok, str) or not tok:
            raise ValueError(f"clave de palabra invalida: {tok!r}")
        if not isinstance(variantes, list) or not variantes:
            raise ValueError(f"'{tok}': sin variantes")
        for v in variantes:
            donde = f"'{tok}' variante {v.get('id')!r}" if isinstance(v, dict) else f"'{tok}'"
            if not isinstance(v, dict):
                raise ValueError(f"{donde}: no es un objeto")
            if not isinstance(v.get("id"), str) or not v["id"]:
                raise ValueError(f"{donde}: id invalido")
            if v["id"] in ids:
                raise ValueError(f"{donde}: id duplicado")
            ids.add(v["id"])
            for campo in ("w", "h", "baseline", "x_height"):
                if not _es_numero(v.get(campo)) or v[campo] <= 0 or v[campo] > 100000:
                    raise ValueError(f"{donde}: {campo} invalido: {v.get(campo)!r}")
            if v["baseline"] > v["h"] or v["x_height"] > v["h"]:
                raise ValueError(f"{donde}: baseline/x_height fuera de la caja h={v['h']!r}")
            _color(v.get("color"), f"{donde} color")
            if v.get("tinta") not in ("azul", "negra"):
                raise ValueError(f"{donde}: tinta invalida: {v.get('tinta')!r}")
            d_path(v.get("contornos"))                    # contornos no vacios, puntos numericos
            for c in v["contornos"]:
                for x, y in c:
                    if abs(x) > 1e6 or abs(y) > 1e6:
                        raise ValueError(f"{donde}: punto de contorno fuera de rango: {[x, y]!r}")
    S = B.get("stats") or {}
    if not isinstance(S, dict):
        raise ValueError("'stats' no es un objeto")
    for campo in ("gaps", "tilts", "resid", "pitches"):
        v = S.get(campo) or []
        if not isinstance(v, list) or not all(_es_numero(x) and abs(x) <= 100000 for x in v):
            raise ValueError(f"stats.{campo} invalido: {v!r}")
        if campo in ("gaps", "pitches") and any(x < 0 for x in v):
            raise ValueError(f"stats.{campo} con valores negativos: {v!r}")
    return B


def cargar_banco(path):
    with open(path, encoding="utf-8") as f:
        return validar_banco(json.load(f))


def escala_documento(a, tr):
    """Mediana de (px por unidad de ancho / altura x) en todos los renglones de 2+ palabras."""
    v = []
    for pg, rgb in paginas(a.pdf, a.dpi):
        m, _, _ = segmentar(rgb, pg <= a.pag_rejilla, a.umbral, a.tinta)
        lab, st, lins = renglones(m, a.dpi)
        for (_, _, ids), toks in zip(lins, tr.get(pg, [])):
            if len(toks) >= 2:
                g = analizar(ids, st, lab)
                r = alinear(g, toks)
                if r is not None:
                    v.append(r["esc"] / g["H"])
    return float(np.median(v)) if v else None


def construir(a):
    permitir_una = bool(getattr(a, "permitir_una_palabra", False))
    rescate_conf = getattr(a, "rescate_conf_min", RESCATE_CONF_MIN)
    if not _es_numero(rescate_conf) or not 0 <= rescate_conf <= 1:
        print(f"--rescate-conf-min fuera de [0, 1]: {rescate_conf!r}", file=sys.stderr)
        return 2
    if not _es_numero(a.dpi) or a.dpi <= 0:
        print(f"--dpi no positivo: {a.dpi!r}", file=sys.stderr)
        return 2
    os.makedirs(f"{a.out}/banco_svg", exist_ok=True)
    tr = cargar_trans(a.trans)
    filas, cortes_csv, banco, control, svgs = [], [], {}, [], []
    S = dict(gaps=[], tilts=[], resid=[], pitches=[])
    ref = escala_documento(a, tr)
    for pg, rgb in paginas(a.pdf, a.dpi):
        m, gg, t = segmentar(rgb, pg <= a.pag_rejilla, a.umbral, a.tinta)
        lab, st, lins = renglones(m, a.dpi)
        real = tr.get(pg, [])
        alin = int(len(lins) == len(real))
        if not alin:
            print(f"[aviso] p{pg}: {len(lins)} renglones detectados vs {len(real)} transcritos", file=sys.stderr)
        dbg, prev = (rgb.copy() if a.debug else None), None
        for r, (y0, y1, ids) in enumerate(lins, 1):
            toks = real[r - 1] if r <= len(real) else []
            g, xc, meta = palabras(ids, st, lab, toks, bool(alin), a.conf_min, a.max_rms, a.max_ancho, ref, a.max_escala,
                                   permitir_una, rescate_conf)
            if a.control and toks:                                        # pagina_alineada=True: peor caso
                otros = [t for p in sorted(tr) for t in tr[p]]
                for tipo, falso in [("correcto", toks)] + textos_falsos(toks, otros):
                    mf = palabras(ids, st, lab, falso, True, a.conf_min, a.max_rms, a.max_ancho, ref, a.max_escala,
                                  permitir_una, rescate_conf)[2]
                    control.append([pg, r, tipo, len(falso), mf["pasa"], mf["conf"], mf["rms_z"], mf["peor_z"],
                                    mf["ambiguo"], mf["escala"], mf["motivo"], " ".join(falso)])
            pasa = int(meta["pasa"] and (alin or not a.exigir_alineacion))
            idx = asignar(g, xc)
            ws = [vectorizar(rgb, gg, lab, g, idx == i, t) for i in range(len(xc) + 1)] if pasa else []
            if pasa and (not ws or None in ws):
                # Sin contornos no hay variante: el renglon entero queda fuera, no entra a medias.
                pasa, ws, meta["motivo"] = 0, [], "palabra_sin_contornos"
            det = len(toks) if pasa else 0
            filas.append(dict(pagina=pg, renglon=r, detectadas=det, reales=len(toks), pasa=pasa, pagina_alineada=alin,
                              guiadas=meta["guiadas"], metodo=meta["metodo"], hueco_ambiguo_xh=meta["ambiguo"], escala_rel=meta["escala"],
                              confianza=meta["conf"], motivo=meta["motivo"], revision_manual=meta["revision_manual"],
                              min_hueco_xh=meta["min_hueco"],
                              max_grosor=meta["max_grosor"], peor_ancho_sigma=meta["peor_z"], rms_ancho_sigma=meta["rms_z"],
                              texto=" ".join(toks)))
            for i, c in enumerate(meta["cortes"]):
                cortes_csv.append([pg, r, i + 1, toks[i], toks[i + 1], c["tipo"], round(c["hueco"], 2),
                                   round(c["grosor"], 2), round(min(c["margen"], 99), 2), c["x"] + g["off"] + g["x0"], pasa])
            if not pasa:
                print(f"[excluido] p{pg} r{r}: reales={len(toks)} conf={meta['conf']} rms={meta['rms_z']} "
                      f"motivo={meta['motivo']}", file=sys.stderr)
            if dbg is not None:
                col = (0, 160, 0) if pasa else (220, 0, 0)
                for i in range(len(xc) + 1):
                    s = idx == i
                    if not s.any():
                        continue
                    bx, by = int(g["xs"][s].min()), int(g["ys"][s].min())
                    cv2.rectangle(dbg, (bx, by), (int(g["xs"][s].max()), int(g["ys"][s].max())), col, 2)
                    if (meta["cortes"] or pasa or meta["revision_manual"]) and i < len(toks):
                        cv2.putText(dbg, _ascii(toks[i]), (bx, by - 4), cv2.FONT_HERSHEY_SIMPLEX, .9, col, 2)
                for x in xc:                                      # linea de corte, con la inclinacion del renglon
                    p = [(int(x + g["off"] + g["x0"] - g["k"] * (y + g["y0"] - g["base"])), int(y + g["y0"]))
                         for y in (0, g["y1"] - g["y0"])]
                    cv2.line(dbg, p[0], p[1], (150, 0, 200), 2)
                cv2.putText(dbg, str(r), (5, int((y0 + y1) / 2)), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (220, 0, 0), 3)
            if not pasa:
                continue
            for i, (w, tk) in enumerate(zip(ws, toks)):
                w.update(id=f"p{pg}r{r}w{i + 1}", pagina=pg, renglon=r, pos=i + 1)
                banco.setdefault(norm(tk), []).append(w)
                nom = re.sub(r"\W", "_", norm(tk)) or "_"
                # Se juntan y se escriben al final, atomico: si la construccion falla a mitad,
                # el banco_svg anterior no queda mezclado con el nuevo.
                svgs.append((f"{nom}_{w['id']}.svg", svg_palabra(w)))
            S["gaps"] += [float(gp) for u, v in zip(ws, ws[1:]) if (gp := v["bbox"][0] - u["bbox"][2]) > 0]  # solo huecos medibles
            ab = np.array([w["bbox"][1] + w["baseline"] for w in ws], float)
            cx = np.array([(w["bbox"][0] + w["bbox"][2]) / 2 for w in ws], float)
            if len(ws) >= 3:
                s, c = np.polyfit(cx, ab, 1)
                S["tilts"].append(round(math.degrees(math.atan(s)), 3))
                S["resid"] += np.round(ab - (s * cx + c), 2).tolist()
            lb = float(np.median(ab))
            if prev and prev[0] == r - 1:
                S["pitches"].append(round(lb - prev[1], 1))
            prev = (r, lb)
        for r in range(len(lins) + 1, len(real) + 1):
            filas.append(dict(pagina=pg, renglon=r, detectadas=0, reales=len(real[r - 1]), pasa=0, pagina_alineada=alin,
                              metodo="sin_detectar", motivo="sin_detectar",
                              texto=" ".join(real[r - 1])))
        if dbg is not None:
            ok, buf = cv2.imencode(".jpg", cv2.resize(dbg[..., ::-1], None, fx=.6, fy=.6),
                                   [cv2.IMWRITE_JPEG_QUALITY, 85])
            if ok:
                escribir_atomico(f"{a.out}/debug_p{pg}.jpg", buf.tobytes())
    # Todas las salidas atomicas (temporal + os.replace); banco_svg se limpia de restos al final.
    buf = io.StringIO()
    w = csv.DictWriter(buf, "pagina renglon detectadas reales pasa pagina_alineada guiadas metodo "
                            "confianza motivo revision_manual min_hueco_xh hueco_ambiguo_xh max_grosor peor_ancho_sigma rms_ancho_sigma escala_rel texto".split(), restval="")
    w.writeheader()
    w.writerows(filas)
    escribir_atomico(f"{a.out}/tabla.csv", buf.getvalue())
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow("pagina renglon corte palabra_izq palabra_der tipo hueco_xh grosor_trazos margen x_px aceptado".split())
    w.writerows(cortes_csv)
    escribir_atomico(f"{a.out}/cortes.csv", buf.getvalue())
    for nombre, svg in svgs:
        escribir_atomico(f"{a.out}/banco_svg/{nombre}", svg)
    escribir_atomico(f"{a.out}/banco.json",
                     json.dumps(dict(dpi=a.dpi, stats=S, palabras=banco), ensure_ascii=False))
    nuevos = {nombre for nombre, _ in svgs}
    for carpeta in (a.out, f"{a.out}/banco_svg"):
        for nombre in os.listdir(carpeta):
            ruta = os.path.join(carpeta, nombre)
            if not os.path.isfile(ruta):
                continue
            if nombre.startswith(".tmp-") and nombre.endswith(".part"):
                os.unlink(ruta)                                   # resto de una escritura interrumpida
            elif carpeta.endswith("banco_svg") and nombre.endswith(".svg") and nombre not in nuevos:
                os.unlink(ruta)                                   # variante de una construccion anterior
    nd, nr = sum(f["detectadas"] for f in filas), sum(f["reales"] for f in filas)
    print(f"palabras aceptadas={nd} transcritas={nr} | renglones que pasan={sum(f['pasa'] for f in filas)}/{len(filas)} "
          f"| palabras en banco={sum(map(len, banco.values()))} ({len(banco)} distintas)\n"
          f"Salida: {a.out}/")
    if a.control:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow("pagina renglon tipo palabras pasa confianza rms_ancho_sigma peor_ancho_sigma hueco_ambiguo_xh escala_rel motivo texto".split())
        w.writerows(control)
        escribir_atomico(f"{a.out}/control.csv", buf.getvalue())
        print("Control (aceptados / probados); en todo lo que no es 'correcto' se busca 0 "
              "(un 'correcto' de una palabra tampoco pasa: revision manual):")
        for tipo in ("correcto", "otro_renglon", "orden_rotado", "falta_palabra", "sobra_palabra"):
            v = [c[4] for c in control if c[2] == tipo]
            print(f"  {tipo:14s} {sum(v)}/{len(v)}")
    return 0


# ---------- 5) compositor ----------
def componer(a):
    dpi_salida = getattr(a, "dpi_salida", DPI_SALIDA)
    altura_x = getattr(a, "altura_x", None)
    if not _es_numero(dpi_salida) or dpi_salida <= 0:
        print(f"--dpi-salida no positivo: {dpi_salida!r}", file=sys.stderr)
        return 2
    if altura_x is not None and (not _es_numero(altura_x) or altura_x <= 0):
        print(f"--altura-x no positiva: {altura_x!r}", file=sys.stderr)
        return 2
    if not _es_numero(a.ancho) or a.ancho <= 0:
        print(f"--ancho no positivo: {a.ancho!r}", file=sys.stderr)
        return 2
    try:
        fondo = None if a.fondo == "none" else _color(a.fondo, "--fondo")
        B = cargar_banco(a.banco)
    except (OSError, ValueError) as e:
        print(f"No se compone: banco invalido: {e}", file=sys.stderr)
        return 2
    P = B["palabras"]
    S = B.get("stats") or {}
    toks = [norm(t) for t in a.frase.split()]
    esta = [t in P for t in toks]
    falta = sorted({t for t, e in zip(toks, esta) if not e})
    print(json.dumps(dict(palabras=len(toks), cubiertas=sum(esta), cobertura=round(sum(esta) / max(1, len(toks)), 3),
                          faltan=falta), ensure_ascii=False))
    if falta and not a.parcial:
        print("No se compone: faltan palabras reales en el banco (no se inventan letras). --parcial las omite.", file=sys.stderr)
        return 2
    toks = [t for t, e in zip(toks, esta) if e]
    if not toks:
        return 2
    tin = a.tinta if a.tinta != "auto" else max(("azul", "negra"), key=lambda k: sum(any(v["tinta"] == k for v in P[t]) for t in toks))
    rng = random.Random(a.semilla)
    cand = lambda t: [v for v in P[t] if v["tinta"] == tin] or P[t]
    # Normalizacion: altura x objetivo = mediana del banco llevada del dpi del banco al de
    # salida (o --altura-x). Cada variante escala por objetivo/x_height, con tope, para que
    # una palabra de titulo y una de prosa no se mezclen en pixeles crudos y el resultado no
    # dependa del dpi al que se escaneo. gaps/pitches/resid tambien van del dpi del banco al
    # de salida; la inclinacion no tiene unidades y no se toca.
    factor_dpi = dpi_salida / B["dpi"]
    xh_mediana = float(np.median([v["x_height"] for vs in P.values() for v in vs]))
    objetivo = float(altura_x) if altura_x is not None else xh_mediana * factor_dpi
    tipica = objetivo / xh_mediana        # escala que recibe una palabra de altura x mediana

    def escala(v):
        # Tope relativo a la mediana, no absoluto: a 600 dpi la escala tipica ya es 0.5 y un
        # tope absoluto de 0.5 recortaria justo la normalizacion que se busca.
        return float(tipica * np.clip(xh_mediana / v["x_height"], ESCALA_MIN, ESCALA_MAX))

    gaps = [g * factor_dpi for g in (S.get("gaps") or [])] or [.35 * objetivo]
    pitches = [p * factor_dpi for p in (S.get("pitches") or [])]
    resid = [r * factor_dpi for r in (S.get("resid") or [])]
    tilts = S.get("tilts") or []
    lineas, cur, x, last = [], [], 0.0, None
    for t in toks:
        c = cand(t)
        v = rng.choice([u for u in c if u["id"] != last] or c)
        last = v["id"]
        esc = escala(v)
        ancho_v = v["w"] * esc
        g = rng.choice(gaps) if cur else 0.0
        if cur and x + g + ancho_v > a.ancho:
            lineas.append(cur); cur, x, g = [], 0.0, 0.0
        cur.append((v, x + g, esc))
        x += g + ancho_v
    lineas.append(cur)
    M, by, out = 60 * dpi_salida / DPI_SALIDA, 0.0, []
    for k, ln in enumerate(lineas):
        tilt = math.tan(math.radians(rng.choice(tilts))) if tilts else 0.0   # inclinacion medida (muestreada)
        if k == 0:
            by = M + max(v["baseline"] * esc for v, _, esc in ln)
        else:
            by += rng.choice(pitches) if pitches else 1.3 * max(v["h"] * esc for v, _, esc in ln)
        for v, lx, esc in ln:
            yb = by + tilt * lx + (rng.choice(resid) if resid else 0.0)
            out.append((v, M + lx, yb - v["baseline"] * esc, esc))
    W = max(x + v["w"] * esc for v, x, _, esc in out) + M
    y0 = min(y for _, _, y, _ in out) - M
    H = max(y + v["h"] * esc for v, _, y, esc in out) + M - y0
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 {_fmt(y0, "y0")} {_fmt(W, "ancho_svg")} {_fmt(H, "alto_svg")}" '
         f'width="{_fmt(W, "ancho_svg")}" height="{_fmt(H, "alto_svg")}">']
    if fondo is not None:
        s.append(f'<rect x="0" y="{_fmt(y0, "y0")}" width="{_fmt(W, "ancho_svg")}" height="{_fmt(H, "alto_svg")}" '
                 f'fill="{_attr(fondo)}"/>')
    for v, X, Y, esc in out:
        s.append(f'<path data-id="{_attr(v["id"])}" data-escala="{esc:.4g}" '
                 f'transform="translate({_fmt(X, "x")} {_fmt(Y, "y")})" fill="{_attr(_color(v["color"]))}" '
                 f'fill-rule="evenodd" d="{_attr(d_path(v["contornos"], esc))}"/>')
    s.append("</svg>")
    escribir_atomico(a.out, "\n".join(s))
    print(f"SVG: {a.out} (tinta={tin}, renglones={len(lineas)}, altura_x={objetivo:.1f}px a {dpi_salida:g} dpi)")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    c = sp.add_parser("construir", help="PDF + transcripciones -> tabla.csv + banco.json + banco_svg/")
    c.add_argument("pdf")
    c.add_argument("--trans", default="transcripciones.json")
    c.add_argument("--out", default="salida")
    c.add_argument("--dpi", type=int, default=400, help="resolucion de render (defecto 400)")
    c.add_argument("--pag-rejilla", type=int, default=4, help="hojas 1..N con rejilla cian")
    c.add_argument("--umbral", type=int, help="umbral canal G (por defecto Otsu acotado)")
    c.add_argument("--tinta", choices=["ambas", "azul", "negra"], default="ambas")
    c.add_argument("--exigir-alineacion", action="store_true", help="excluir paginas cuyo n.o de renglones no coincide")
    c.add_argument("--debug", action="store_true", help="guarda debug_pN.jpg (verde=pasa, rojo=excluido)")
    c.add_argument("--control", action="store_true", help="prueba la puerta con textos equivocados y guarda control.csv")
    c.add_argument("--conf-min", type=float, default=CONF_MIN, help="margen minimo")
    c.add_argument("--max-rms", type=float, default=MAX_RMS, help="desajuste medio de anchos tolerado por renglon")
    c.add_argument("--max-ancho", type=float, default=MAX_Z, help="desajuste maximo tolerado de una palabra")
    c.add_argument("--max-escala", type=float, default=0.0,
                   help="excluir si el ancho por caracter difiere mas de este factor de la mediana (p. ej. 1.5; 0 = apagado)")
    c.add_argument("--permitir-una-palabra", action="store_true",
                   help="aceptar renglones de una palabra YA revisados a ojo en el debug (sin esto quedan "
                        "excluidos para revision manual: no hay cortes que aporten evidencia)")
    c.add_argument("--rescate-conf-min", type=float, default=RESCATE_CONF_MIN,
                   help="confianza minima para el rescate de margen (defecto 0.20; por encima de --conf-min no rescata nada)")
    c.set_defaults(f=construir)
    d = sp.add_parser("componer", help="frase nueva -> SVG con palabras reales")
    d.add_argument("frase")
    d.add_argument("--banco", default="salida/banco.json")
    d.add_argument("--out", default="frase.svg")
    d.add_argument("--ancho", type=float, default=2200, help="ancho maximo del renglon (px al dpi de salida)")
    d.add_argument("--semilla", type=int, default=0)
    d.add_argument("--tinta", choices=["auto", "azul", "negra"], default="auto")
    d.add_argument("--dpi-salida", type=float, default=DPI_SALIDA,
                   help="dpi de referencia al que se normaliza el banco (defecto 300)")
    d.add_argument("--altura-x", type=float, default=None,
                   help="altura x objetivo en px al dpi de salida (defecto: mediana del banco normalizada)")
    d.add_argument("--fondo", default="#ffffff", help="color #rgb/#rrggbb/nombre o 'none'")
    d.add_argument("--parcial", action="store_true", help="componer omitiendo palabras faltantes")
    d.set_defaults(f=componer)
    a = ap.parse_args()
    sys.exit(a.f(a) or 0)


if __name__ == "__main__":
    main()

# Ejemplo:
#   python manuscrito.py construir hojas.pdf --trans transcripciones.json --out salida --debug
#   python manuscrito.py componer "hola mundo" --banco salida/banco.json --out frase.svg --semilla 3
