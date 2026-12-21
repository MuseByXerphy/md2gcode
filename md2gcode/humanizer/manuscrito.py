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
"""
import argparse, csv, json, math, os, random, re, sys, unicodedata
import cv2, numpy as np
try:
    import pymupdf as fitz
except ImportError:
    import fitz

norm = lambda s: unicodedata.normalize("NFC", s).lower()
hx = lambda c: "#%02x%02x%02x" % tuple(int(v) for v in c)
num = lambda s: int(re.search(r"\d+", str(s)).group())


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


def palabras(ids, st, lab, toks, alineada=True, conf_min=CONF_MIN, max_rms=MAX_RMS, max_z=MAX_Z, ref=None, max_esc=0.0):
    """Devuelve (geometria, x de cortes propuestos, meta). meta['pasa'] solo si la segmentacion es creible."""
    g = analizar(ids, st, lab)
    meta = dict(guiadas="", metodo="guiado", conf="", motivo="", pasa=0, min_hueco="", ambiguo="",
                max_grosor="", peor_z="", rms_z="", escala="", cortes=[])
    n = len(toks)
    if n == 0:
        meta.update(metodo="", motivo="sin_transcripcion")
        return g, [], meta
    r = alinear(g, toks)
    if r is None:
        meta.update(metodo="sin_solucion", motivo="sin_solucion")
        return g, [], meta
    cortes = r["cortes"]
    conf = 1 - math.exp(-max(min((c["margen"] for c in cortes), default=99.0), 0))
    menor = min((c["hueco"] for c in cortes if c["tipo"] == "hueco"), default=None)
    grosor = max((c["grosor"] for c in cortes), default=0.0)
    peor = float(np.abs(r["z"]).max())
    amb = hueco_ambiguo(r, menor or 0.0, max_z)
    meta.update(guiadas=n, conf=round(conf, 2), cortes=cortes, ambiguo=round(amb, 2) if amb else "",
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
    if conf < conf_min:
        fallos.append("margen")
    if not alineada:
        fallos.append("pagina_desalineada")
    if fallos == ["margen"] and cortes and all(c["tipo"] == "hueco" for c in cortes) \
            and menor is not None and menor >= RESCATE_HUECO and meta["rms_z"] <= RESCATE_RMS and not amb:
        # Titulo hoja 6 (conf 0.28): cortes en huecos grandes y anchos correctos; el margen
        # es bajo porque la alternativa usa huecos entre letras casi igual de grandes.
        fallos, meta["motivo"] = [], "margen_rescatado"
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


d_path = lambda cs: "".join("M" + "L".join(f"{x:g} {y:g}" for x, y in c) + "Z" for c in cs)


def svg_palabra(v):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {v["w"]} {v["h"]}" width="{v["w"]}" height="{v["h"]}">'
            f'<path fill="{v["color"]}" fill-rule="evenodd" d="{d_path(v["contornos"])}"/>'
            f'<line id="baseline" x1="0" x2="{v["w"]}" y1="{v["baseline"]}" y2="{v["baseline"]}" '
            f'stroke="#f00" stroke-width=".6" stroke-dasharray="4 3"/></svg>')


# ---------- 3) puerta de calidad + construccion del banco ----------
def cargar_trans(path):
    out = {}
    for k, v in json.load(open(path, encoding="utf-8")).items():
        if not re.search(r"\d+", str(k)):
            continue
        rows = [v[q] for q in sorted(v, key=num)] if isinstance(v, dict) else list(v)
        out[num(k)] = [r.split() if isinstance(r, str) else list(r) for r in rows]
    return out


def _ascii(s):
    return unicodedata.normalize("NFD", s).encode("ascii", "ignore").decode() or "?"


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
    os.makedirs(f"{a.out}/banco_svg", exist_ok=True)
    tr = cargar_trans(a.trans)
    filas, cortes_csv, banco, control = [], [], {}, []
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
            g, xc, meta = palabras(ids, st, lab, toks, bool(alin), a.conf_min, a.max_rms, a.max_ancho, ref, a.max_escala)
            if a.control and toks:                                        # pagina_alineada=True: peor caso
                otros = [t for p in sorted(tr) for t in tr[p]]
                for tipo, falso in [("correcto", toks)] + textos_falsos(toks, otros):
                    mf = palabras(ids, st, lab, falso, True, a.conf_min, a.max_rms, a.max_ancho, ref, a.max_escala)[2]
                    control.append([pg, r, tipo, len(falso), mf["pasa"], mf["conf"], mf["rms_z"], mf["peor_z"],
                                    mf["ambiguo"], mf["escala"], mf["motivo"], " ".join(falso)])
            pasa = int(meta["pasa"] and (alin or not a.exigir_alineacion))
            idx = asignar(g, xc)
            ws = [vectorizar(rgb, gg, lab, g, idx == i, t) for i in range(len(xc) + 1)] if pasa else []
            if pasa and None in ws:
                pasa, ws, meta["motivo"] = 0, [], "palabra_vacia"
            det = len(toks) if pasa else 0
            filas.append(dict(pagina=pg, renglon=r, detectadas=det, reales=len(toks), pasa=pasa, pagina_alineada=alin,
                              guiadas=meta["guiadas"], metodo=meta["metodo"], hueco_ambiguo_xh=meta["ambiguo"], escala_rel=meta["escala"],
                              confianza=meta["conf"], motivo=meta["motivo"], min_hueco_xh=meta["min_hueco"],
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
                    if meta["cortes"] or pasa:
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
                nom = re.sub(r"\W", "_", norm(tk))
                open(f"{a.out}/banco_svg/{nom}_{w['id']}.svg", "w", encoding="utf-8").write(svg_palabra(w))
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
            cv2.imwrite(f"{a.out}/debug_p{pg}.jpg", cv2.resize(dbg[..., ::-1], None, fx=.6, fy=.6), [cv2.IMWRITE_JPEG_QUALITY, 85])
    with open(f"{a.out}/tabla.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, "pagina renglon detectadas reales pasa pagina_alineada guiadas metodo "
                              "confianza motivo min_hueco_xh hueco_ambiguo_xh max_grosor peor_ancho_sigma rms_ancho_sigma escala_rel texto".split(), restval="")
        w.writeheader()
        w.writerows(filas)
    with open(f"{a.out}/cortes.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow("pagina renglon corte palabra_izq palabra_der tipo hueco_xh grosor_trazos margen x_px aceptado".split())
        w.writerows(cortes_csv)
    json.dump(dict(dpi=a.dpi, stats=S, palabras=banco), open(f"{a.out}/banco.json", "w", encoding="utf-8"), ensure_ascii=False)
    nd, nr = sum(f["detectadas"] for f in filas), sum(f["reales"] for f in filas)
    print(f"palabras aceptadas={nd} transcritas={nr} | renglones que pasan={sum(f['pasa'] for f in filas)}/{len(filas)} "
          f"| palabras en banco={sum(map(len, banco.values()))} ({len(banco)} distintas)\n"
          f"Salida: {a.out}/")
    if a.control:
        with open(f"{a.out}/control.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow("pagina renglon tipo palabras pasa confianza rms_ancho_sigma peor_ancho_sigma hueco_ambiguo_xh escala_rel motivo texto".split())
            w.writerows(control)
        print("Control (aceptados / probados); en todo lo que no es 'correcto' se busca 0:")
        for tipo in ("correcto", "otro_renglon", "orden_rotado", "falta_palabra", "sobra_palabra"):
            v = [c[4] for c in control if c[2] == tipo]
            print(f"  {tipo:14s} {sum(v)}/{len(v)}")


# ---------- 5) compositor ----------
def componer(a):
    B = json.load(open(a.banco, encoding="utf-8"))
    P, S = B["palabras"], B["stats"]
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
    gaps = S["gaps"] or [.1 * B["dpi"]]
    lineas, cur, x, last = [], [], 0.0, None
    for t in toks:
        c = cand(t)
        v = rng.choice([u for u in c if u["id"] != last] or c)
        last = v["id"]
        g = rng.choice(gaps) if cur else 0.0
        if cur and x + g + v["w"] > a.ancho:
            lineas.append(cur); cur, x, g = [], 0.0, 0.0
        cur.append((v, x + g))
        x += g + v["w"]
    lineas.append(cur)
    M, by, out = 60, 0.0, []
    for k, ln in enumerate(lineas):
        tilt = math.tan(math.radians(rng.choice(S["tilts"]))) if S["tilts"] else 0.0   # inclinacion medida (muestreada)
        by = M + max(v["baseline"] for v, _ in ln) if k == 0 else by + (rng.choice(S["pitches"]) if S["pitches"] else 1.3 * max(v["h"] for v, _ in ln))
        for v, lx in ln:
            yb = by + tilt * lx + (rng.choice(S["resid"]) if S["resid"] else 0.0)
            out.append((v, M + lx, yb - v["baseline"]))
    W = max(x + v["w"] for v, x, _ in out) + M
    y0 = min(y for _, _, y in out) - M
    H = max(y + v["h"] for v, _, y in out) + M - y0
    s = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 {y0:g} {W:g} {H:g}" width="{W:g}" height="{H:g}">']
    if a.fondo != "none":
        s.append(f'<rect x="0" y="{y0:g}" width="{W:g}" height="{H:g}" fill="{a.fondo}"/>')
    for v, X, Y in out:
        s.append(f'<path data-id="{v["id"]}" transform="translate({X:.1f} {Y:.1f})" fill="{v["color"]}" '
                 f'fill-rule="evenodd" d="{d_path(v["contornos"])}"/>')
    s.append("</svg>")
    open(a.out, "w", encoding="utf-8").write("\n".join(s))
    print(f"SVG: {a.out} (tinta={tin}, renglones={len(lineas)})")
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
    c.set_defaults(f=construir)
    d = sp.add_parser("componer", help="frase nueva -> SVG con palabras reales")
    d.add_argument("frase")
    d.add_argument("--banco", default="salida/banco.json")
    d.add_argument("--out", default="frase.svg")
    d.add_argument("--ancho", type=float, default=2200, help="ancho maximo del renglon (px al dpi del banco)")
    d.add_argument("--semilla", type=int, default=0)
    d.add_argument("--tinta", choices=["auto", "azul", "negra"], default="auto")
    d.add_argument("--fondo", default="#ffffff", help="color o 'none'")
    d.add_argument("--parcial", action="store_true", help="componer omitiendo palabras faltantes")
    d.set_defaults(f=componer)
    a = ap.parse_args()
    sys.exit(a.f(a) or 0)


if __name__ == "__main__":
    main()

# Ejemplo:
#   python manuscrito.py construir hojas.pdf --trans transcripciones.json --out salida --debug
#   python manuscrito.py componer "hola mundo" --banco salida/banco.json --out frase.svg --semilla 3
