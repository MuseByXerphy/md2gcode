#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Banco vectorial de palabras manuscritas reales + compositor SVG.

Deps: pip install numpy opencv-python pymupdf
  python manuscrito.py construir hojas.pdf --trans transcripciones.json --out salida --debug
  # revisar salida/debug_pN.jpg y descomentar ids en salida/plantilla_aprobados.txt
  python manuscrito.py construir hojas.pdf --trans transcripciones.json --out salida
      --aprobados salida/plantilla_aprobados.txt
  python manuscrito.py componer "frase nueva" --banco salida/banco.json --out frase.svg

transcripciones.json: {"1": ["texto renglon 1", "texto renglon 2"], "2": {"1": "..."}}
(claves = numero de pagina; renglones = lista o dict {n: texto}, de arriba hacia abajo).

Segmentacion: cada renglon se alinea con sus palabras transcritas (programacion dinamica sobre
huecos y ligaduras finas, con ancho esperado por caracteres). Un renglon entra al banco solo si
la segmentacion tiene detectadas = transcritas Y pasa la puerta de credibilidad. Ojo: la alineacion
siempre produce tantas palabras como se transcriben, asi que el conteo por si solo no detecta texto
equivocado; eso lo hace la puerta. --control mide con tus hojas cuantos textos equivocados acepta. Salidas:
tabla.csv (por renglon), cortes.csv (por corte), plantilla_aprobados.txt (ids candidatos comentados
por pagina/renglon/palabra) y debug_pN.jpg con --debug (revisar a ojo; verde=publicado,
naranja=candidato aprobable no publicado, rojo=excluido).

La puerta solo es fiable con texto conocido, asi que construir SIN --aprobados/--aprobar es solo
diagnostico: actualiza tabla/cortes/control/debug/plantilla pero NO publica ni intercambia
banco.json/banco_svg/ (si habia un banco anterior, queda intacto). Para publicar hay que revisar
el debug, descomentar en plantilla_aprobados.txt los ids aprobados y volver a construir con
--aprobados salida/plantilla_aprobados.txt (o --aprobar ID repetido): solo esos ids entran al
banco, tambien en renglones de varias palabras. Un renglon de una sola palabra no tiene cortes que
aporten evidencia (su confianza seria 1 por construccion): queda excluido y marcado para revision
manual, y solo entra si su id exacto se aprueba asi. Cada palabra candidata recibe un id estable
(pagina/renglon/posicion + huella de palabra y caja) en tabla.csv, la plantilla y el debug. Al
componer, --aprobados/--aprobar limita el uso a esos ids y una variante marcada aprobada=false
nunca se usa. El rescate de margen exige ademas una confianza minima (--rescate-conf-min, 0.20).

Al componer, cada variante se normaliza por la altura x de su renglon corregida por la escala de
su hoja, no por la altura x ruidosa de la palabra suelta; bancos viejos sin esos campos caen a
x_height. La mediana de altura x de una hoja (xh_hoja) sale solo de renglones transcritos, de
pagina alineada, de 2+ palabras y que pasan la puerta, descartando alturas atipicas (titulos);
xh_documento es la mediana de las xh_hoja validas. Una hoja sin renglones utilizables no inventa
escala: usa xh_documento (escala_hoja=1, o escala 1 si tampoco hay documento) con aviso en
stats.avisos_escala. El objetivo es la mediana del banco llevada al dpi de salida (--dpi-salida,
300 por defecto; --altura-x lo fija a mano), para no mezclar tamanos en pixeles crudos de titulos
y prosa ni depender del dpi de escaneo. El banco se valida al cargarlo. La publicacion de una construccion es una sola
transaccion (temporal + backup + os.replace, con rollback): banco.json/banco_svg/ si hay ids
aprobados que entren, tabla/cortes/control/debug y plantilla_aprobados.txt se preparan y respaldan
antes de tocar la salida y se instalan en ese orden, la plantilla al final y generada despues del
intercambio del banco, para que nunca diga "publicado" de un banco que no entro. Los debug_p*.jpg
viejos y control.csv (sin --control) solo se borran dentro de esa transaccion, nunca antes: si
algo falla a mitad (incluido un debug que no se puede codificar completo, sin debug parcial), el
rollback restaura banco, diagnosticos y plantilla anteriores y no queda mezcla de corridas; si ni
el rollback puede restaurar, el backup se conserva en el temporal y se avisa su ruta. Una
construccion sin aprobados o vacia actualiza los diagnosticos pero no reemplaza un banco bueno ni
su banco_svg/.
"""
import argparse, csv, hashlib, html, io, json, math, os, random, re, shutil, sys, tempfile, unicodedata
from contextlib import contextmanager
import cv2, numpy as np
try:
    import pymupdf as fitz
except ImportError:
    import fitz

clave = lambda s: unicodedata.normalize("NFC", s)
norm = lambda s: clave(s).lower()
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


def _nombre_salida(nombre):
    """Nombre de una entrada de la transaccion: solo basename, sin rutas."""
    if not isinstance(nombre, str) or not nombre or nombre in (".", "..") \
            or os.path.basename(nombre) != nombre:
        raise ValueError(f"nombre de salida invalido: {nombre!r}")
    return nombre


def _escribir_preparado(ruta, datos):
    if isinstance(datos, str):
        datos = datos.encode("utf-8")
    if not isinstance(datos, (bytes, bytearray)):
        raise ValueError(f"contenido de salida no es str/bytes: {type(datos).__name__}")
    with open(ruta, "wb") as f:
        f.write(datos)
        f.flush()
        os.fsync(f.fileno())


def _quitar_entrada(ruta):
    if os.path.islink(ruta) or os.path.isfile(ruta):
        os.unlink(ruta)
    elif os.path.isdir(ruta):
        shutil.rmtree(ruta)
    elif os.path.lexists(ruta):
        os.unlink(ruta)


def _restaurar_entrada(estado):
    """Restaura una entrada tocada desde su backup sin consumirlo.

    Copia, no renombra: el backup permanece hasta que toda la
    transaccion termina, asi una recuperacion interrumpida puede
    repetirse en la siguiente corrida. El destino actual (archivo,
    directorio o enlace) se elimina primero: nunca se escribe a traves
    de un enlace ni dentro de un directorio residual."""
    dst, backup, tipo = estado["dst"], estado["backup"], estado["tipo_anterior"]
    if tipo == "archivo":
        # Sobre un archivo regular copy2 sobrescribe sin borrar (si el
        # borrado fue justo lo que fallo, el rollback no lo repite); un
        # enlace o directorio en su sitio si se quita antes, para no
        # escribir a traves del enlace.
        if os.path.islink(dst) or os.path.isdir(dst):
            _quitar_entrada(dst)
        shutil.copy2(backup, dst, follow_symlinks=False)
        return
    _quitar_entrada(dst)
    if tipo == "ninguno":
        return
    if tipo == "enlace":
        os.symlink(estado["enlace"], dst)
        return
    if tipo == "directorio":
        shutil.copytree(backup, dst, symlinks=True)
        return
    raise ValueError(f"tipo_anterior desconocido: {tipo!r}")


_MANIFIESTO = "manifiesto.json"


def _escribir_manifiesto(staging, estados, comprometida=False):
    datos = {
        "version": 1,
        "comprometida": bool(comprometida),
        "entradas": [
            {
                "nombre": e["nombre"],
                "tipo_anterior": e["tipo_anterior"],
                "enlace": e["enlace"],
                "tocada": bool(e.get("tocada")),
                "backup": (os.path.basename(e["backup"])
                           if e["tipo_anterior"] != "ninguno" else None),
            }
            for e in estados
        ],
    }
    ruta = os.path.join(staging, _MANIFIESTO)
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ruta)


def _marcar_manifiesto_comprometido(staging):
    """Marca como resuelta una transaccion cuyo rollback ya se completo."""
    ruta = os.path.join(staging, _MANIFIESTO)
    tmp = ruta + ".tmp"
    with open(ruta, encoding="utf-8") as f:
        datos = json.load(f)
    datos["comprometida"] = True
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, ruta)


def _recuperar_transacciones_pendientes(out):
    """Recupera publicaciones interrumpidas (kill -9/corte de luz) al iniciar.

    Si el manifiesto dice comprometida=True, la publicacion ya se completo y
    solo quedan restos del temporal: se borran. Si no, se restaura cada
    entrada tocada desde su backup y se borra el temporal; las no tocadas
    conservan su estado anterior intacto y no se pisan. Sin manifiesto no
    se toca nada (pudo quedar de una preparacion anterior a este
    mecanismo): se avisa y se conserva."""
    if not os.path.isdir(out):
        return
    for nombre in sorted(os.listdir(out)):
        staging = os.path.join(out, nombre)
        if not (nombre.startswith(".tmp-publicacion-") and os.path.isdir(staging)
                and not os.path.islink(staging)):
            continue
        ruta_man = os.path.join(staging, _MANIFIESTO)
        if not os.path.isfile(ruta_man):
            print(f"[aviso] temporal de publicacion sin manifiesto; no se toca: {staging}",
                  file=sys.stderr)
            continue
        try:
            with open(ruta_man, encoding="utf-8") as f:
                datos = json.load(f)
            if not isinstance(datos, dict) or not isinstance(datos.get("entradas"), list):
                raise ValueError("manifiesto invalido")
            if datos.get("comprometida"):
                shutil.rmtree(staging, ignore_errors=True)
                continue
            for e in datos["entradas"]:
                if not isinstance(e, dict):
                    raise ValueError("entrada de manifiesto invalida")
                if not e.get("tocada", True):
                    continue
                nombre_salida = _nombre_salida(e.get("nombre"))
                tipo = e.get("tipo_anterior")
                if tipo not in ("ninguno", "archivo", "directorio", "enlace"):
                    raise ValueError(f"tipo_anterior invalido en manifiesto: {tipo!r}")
                backup = None
                if tipo != "ninguno":
                    b = e.get("backup")
                    _nombre_salida(b)
                    backup = os.path.join(staging, "backup", b)
                    if not os.path.exists(backup):
                        raise FileNotFoundError(f"falta el backup de {nombre_salida}: {backup}")
                estado = dict(nombre=nombre_salida, dst=os.path.join(out, nombre_salida),
                              backup=backup, tipo_anterior=tipo, enlace=e.get("enlace"))
                _restaurar_entrada(estado)
            # Restauracion completa: resolver el manifiesto antes de
            # borrar backups; un corte en el borrado no debe dejar un
            # manifiesto que exija backups ya desaparecidos (m6).
            try:
                _marcar_manifiesto_comprometido(staging)
            except Exception:
                pass
            shutil.rmtree(staging, ignore_errors=True)
        except Exception as e:
            raise RuntimeError(f"no se pudo recuperar la publicacion pendiente {staging}: {e}") from e


def _publicar_transaccion(out, entradas):
    """Publica un conjunto de entradas de `out` como una sola transaccion.

    `entradas` es una lista ordenada de (nombre, datos) o
    (nombre, datos, opciones):
    - datos str/bytes: archivo nuevo; callable sin argumentos: archivo cuyo
      contenido se genera en su turno de instalacion (la plantilla, despues
      del intercambio del banco), no antes;
    - datos dict {archivo: contenido}: directorio nuevo (banco_svg/); con
      opciones={"preservar_no_svg": True} se copian dentro los archivos y
      subdirectorios anteriores que no sean .svg ni temporales .part;
    - datos None: borrar el archivo anterior (debug/control viejos y restos
      .tmp-*.part), solo dentro de la transaccion, nunca antes.

    Todo se prepara en un temporal dentro de `out` y cada entrada anterior se
    respalda (copia) antes de tocar ningun destino. La instalacion sigue el
    orden dado con os.replace. Si cualquier paso falla, el rollback restaura
    en orden inverso cada entrada tocada desde su backup y el conjunto
    anterior queda como estaba (sin mezcla de corridas); el temporal con los
    backups solo se borra tras el exito o tras un rollback completo. Si el
    rollback tambien falla, se conserva el temporal y se lanza RuntimeError
    con su ruta: el backup nunca se destruye en un finally."""
    out = os.fspath(out)
    normalizadas = []
    vistos = set()
    for entrada in entradas:
        nombre, datos = entrada[0], entrada[1]
        opciones = entrada[2] if len(entrada) > 2 else {}
        _nombre_salida(nombre)
        if nombre in vistos:
            raise ValueError(f"entrada duplicada en la publicacion: {nombre!r}")
        vistos.add(nombre)
        if isinstance(datos, dict):
            for sub in datos:
                _nombre_salida(sub)
        elif datos is not None and not callable(datos) \
                and not isinstance(datos, (str, bytes, bytearray)):
            raise ValueError(f"contenido invalido para {nombre!r}: {type(datos).__name__}")
        normalizadas.append((nombre, datos, opciones or {}))
    os.makedirs(out, exist_ok=True)
    _recuperar_transacciones_pendientes(out)
    for nombre, datos, _ in normalizadas:                 # preflight: no tocar nada si un destino no cuadra
        dst = os.path.join(out, nombre)
        if isinstance(datos, dict):
            if os.path.lexists(dst) and not os.path.isdir(dst):
                raise ValueError(f"{dst} existe y no es un directorio; no se toca la salida anterior")
        elif os.path.isdir(dst) and not os.path.islink(dst):
            raise ValueError(f"{dst} es un directorio; no se toca la salida anterior")
    staging = tempfile.mkdtemp(dir=out, prefix=".tmp-publicacion-")
    preparados = os.path.join(staging, "nuevos")
    respaldos = os.path.join(staging, "backup")
    os.makedirs(preparados)
    os.makedirs(respaldos)
    estados = []
    try:
        # Preparacion completa (contenidos nuevos + backups) sin tocar destinos.
        for i, (nombre, datos, opciones) in enumerate(normalizadas):
            dst = os.path.join(out, nombre)
            estado = dict(nombre=nombre, dst=dst, preparado=os.path.join(preparados, str(i)),
                          backup=os.path.join(respaldos, str(i)), tocada=False,
                          tipo_anterior="ninguno", enlace=None)
            if os.path.islink(dst):
                estado.update(tipo_anterior="enlace", enlace=os.readlink(dst))
            elif os.path.isdir(dst):
                estado["tipo_anterior"] = "directorio"
                shutil.copytree(dst, estado["backup"])
            elif os.path.lexists(dst):
                estado["tipo_anterior"] = "archivo"
                shutil.copy2(dst, estado["backup"])
            if isinstance(datos, dict):
                os.makedirs(estado["preparado"])
                for sub, contenido in datos.items():
                    _escribir_preparado(os.path.join(estado["preparado"], sub), contenido)
                if opciones.get("preservar_no_svg") and estado["tipo_anterior"] == "directorio":
                    for sub in sorted(os.listdir(dst)):
                        ruta = os.path.join(dst, sub)
                        if sub.endswith(".svg") or (sub.startswith(".tmp-") and sub.endswith(".part")):
                            continue
                        destino = os.path.join(estado["preparado"], sub)
                        if sub in datos:
                            raise ValueError(f"{sub!r} choca con un archivo nuevo de {nombre}/")
                        if os.path.isdir(ruta) and not os.path.islink(ruta):
                            shutil.copytree(ruta, destino)
                        elif os.path.isfile(ruta):
                            shutil.copy2(ruta, destino)
            elif datos is not None and not callable(datos):
                _escribir_preparado(estado["preparado"], datos)
            estados.append(estado)
        _escribir_manifiesto(staging, estados)
        # Instalacion en orden. La plantilla (callable) se genera aqui, en su
        # turno, con el banco ya intercambiado; si su generacion o cualquier
        # instalacion/borrado falla, el rollback de abajo lo deshace todo.
        for estado, (nombre, datos, _) in zip(estados, normalizadas):
            if callable(datos):
                _escribir_preparado(estado["preparado"], datos())
            estado["tocada"] = True
            _escribir_manifiesto(staging, estados)
            if datos is None:
                if estado["tipo_anterior"] != "ninguno":
                    _quitar_entrada(estado["dst"])
            elif isinstance(datos, dict):
                if estado["tipo_anterior"] != "ninguno":
                    _quitar_entrada(estado["dst"])        # el backup ya guarda el directorio anterior
                os.replace(estado["preparado"], estado["dst"])
            else:
                os.replace(estado["preparado"], estado["dst"])
    except BaseException as e:
        errores = []
        for estado in reversed(estados):
            if not estado["tocada"]:
                continue
            try:
                _restaurar_entrada(estado)
            except Exception as re:                       # seguir restaurando el resto
                errores.append(f"{estado['nombre']}: {re}")
        if errores:
            raise RuntimeError(
                f"publicacion fallida ({e}) y rollback incompleto ({'; '.join(errores)}); "
                f"backup conservado en {staging}") from e
        # Rollback completo: resolver el manifiesto antes de borrar los
        # backups (m6); si marcarlo falla, manda el error original.
        try:
            _marcar_manifiesto_comprometido(staging)
        except Exception:
            pass
        shutil.rmtree(staging, ignore_errors=True)
        raise
    _escribir_manifiesto(staging, estados, comprometida=True)
    shutil.rmtree(staging, ignore_errors=True)            # exito: backups ya no hacen falta


def id_candidato(pagina, renglon, pos, token, bbox, dpi):
    """Id estable de una palabra candidata, para revisarla y aprobarla a mano.

    Lleva pagina/renglon/posicion legibles y una huella corta de la palabra
    normalizada y su caja en pulgadas (bbox en px / dpi). Reejecutar la misma
    construccion da el mismo id; si la palabra o su caja cambian, el id cambia
    y una aprobacion vieja no se aplica por accidente a otra palabra."""
    if not _es_numero(dpi) or dpi <= 0:
        raise ValueError(f"dpi no positivo para el id candidato: {dpi!r}")
    caja = [round(_num(v, "bbox") / float(dpi), 3) for v in bbox]
    if len(caja) != 4:
        raise ValueError(f"bbox de candidato invalida: {bbox!r}")
    huella = hashlib.sha1(json.dumps([int(pagina), clave(str(token)), caja],
                                      ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()[:10]
    return f"p{int(pagina)}r{int(renglon)}w{int(pos)}-{huella}"


def cargar_aprobados(path=None, ids=None):
    """Ids aprobados a mano, o None si no se paso ninguna lista.

    Archivo: un id por linea (se aceptan comas/punto y coma y comentarios con
    #) o JSON (lista, u objeto con clave 'aprobados'). `ids` son los --aprobar
    repetidos de la CLI. Devolver None (sin lista) no es lo mismo que una lista
    vacia: al construir, sin lista es solo diagnostico y no se publica banco;
    con lista, solo entran/se usan los ids listados (una lista vacia, p. ej.
    la plantilla sin descomentar, no aprueba nada y no publica)."""
    if path is None and not ids:
        return None
    out = set()
    if path is not None:
        with open(path, encoding="utf-8") as f:
            texto = f.read()
        limpio = texto.strip()
        if limpio.startswith(("[", "{")):
            datos = json.loads(limpio)
            if isinstance(datos, dict):
                datos = datos.get("aprobados")
            if not isinstance(datos, list):
                raise ValueError("aprobados JSON: se espera una lista o {'aprobados': [...]}")
            out.update(datos)
        else:
            for linea in texto.splitlines():
                out.update(re.split(r"[\s,;]+", linea.split("#", 1)[0].strip()))
    out.update(ids or [])
    out.discard("")
    for v in out:
        if not isinstance(v, str) or not v or any(ch.isspace() for ch in v):
            raise ValueError(f"id aprobado invalido: {v!r}")
    return out


def _aprobados_de_args(a):
    return cargar_aprobados(getattr(a, "aprobados", None), getattr(a, "aprobar", None))


def _diagnosticos_viejos(out, control, debug_nuevos=()):
    """Diagnosticos de la corrida anterior que esta corrida ya no produce (H11).

    Solo los lista, no borra nada: los debug_p*.jpg de `out` que no estan en
    `debug_nuevos` (sin --debug, todos) y control.csv si esta corrida no pasa
    --control. Su borrado va como entradas None de la transaccion de
    publicacion, con backup, para que un fallo a mitad no deje la salida sin
    los diagnosticos anteriores ni con mezcla de corridas."""
    viejos = []
    if not os.path.isdir(out):
        return viejos
    for nombre in sorted(os.listdir(out)):
        ruta = os.path.join(out, nombre)
        if not os.path.isfile(ruta):
            continue
        if (nombre.startswith("debug_p") and nombre.endswith(".jpg")
                and nombre not in debug_nuevos) \
                or (nombre == "control.csv" and not control):
            viejos.append(nombre)
    return viejos


def _ids_marcados_en_plantilla(out):
    """Ids ya descomentados en la plantilla anterior de `out` (o conjunto vacio).

    Al regenerar plantilla_aprobados.txt se conservan descomentados para que
    reejecutar el diagnostico no borre la revision ya hecha; eso no los
    publica: publicar exige pasar --aprobados/--aprobar en esa corrida."""
    ruta = os.path.join(out, "plantilla_aprobados.txt")
    if not os.path.isfile(ruta):
        return set()
    try:
        return cargar_aprobados(ruta) or set()
    except (OSError, ValueError):
        return set()


def _texto_plantilla(filas, marcados, publicados, avisos_escala):
    """plantilla_aprobados.txt (H12): ids candidatos comentados por pagina/renglon/palabra.

    `filas` es una lista de dicts {pagina, renglon, texto, estado,
    candidatos=[(id, token), ...]}. Cada id va comentado con '# ' salvo los
    ya marcados/aprobados, que van descomentados; el parser de
    cargar_aprobados acepta el comentario tras el id, asi que descomentar una
    linea basta para aprobarla al pasar el archivo a --aprobados."""
    lineas = [
        "# Plantilla de aprobados del banco de palabra completa.",
        "# Revisa el debug (debug_pN.jpg) y descomenta (quita el '# ' inicial) solo",
        "# los ids que apruebas. Luego publica con:",
        "#   construir <hojas.pdf> --trans <transcripciones.json> --out <esta carpeta> \\",
        "#       --aprobados <esta carpeta>/plantilla_aprobados.txt",
        "# Sin --aprobados/--aprobar no se publica banco.json ni banco_svg/: la",
        "# corrida es solo diagnostico y el banco anterior queda intacto.",
        "# Esta lista reemplaza el banco al publicar: no se acumula con lo ya",
        "# publicado. Para conservar palabras ya publicadas, manten sus ids",
        "# descomentados aqui (o pasalos con --aprobar en la misma corrida).",
        "# Verde en el debug = publicado; naranja = candidato aprobable no",
        "# publicado; rojo = excluido (aprobar su id no lo mete al banco).",
    ]
    for aviso in avisos_escala or []:
        lineas.append(f"# Aviso de escala: {aviso}")
    pagina_actual = None
    for fila in filas:
        if fila["pagina"] != pagina_actual:
            pagina_actual = fila["pagina"]
            lineas += ["", f"# ===== pagina {pagina_actual} ====="]
        texto = fila["texto"].replace("\n", " ")
        lineas.append(f"# p{fila['pagina']} r{fila['renglon']}: \"{texto}\" [{fila['estado']}]")
        if not fila["candidatos"]:
            lineas.append("#   (sin ids candidatos en este renglon)")
        for cid, token in fila["candidatos"]:
            if cid in publicados:
                nota = "publicado en esta corrida"
            elif cid in marcados:
                nota = "marcado, no publicado en esta corrida"
            else:
                nota = fila["estado"]
            prefijo = "" if cid in marcados else "# "
            lineas.append(f"{prefijo}{cid}  # {token} - {nota}")
    return "\n".join(lineas) + "\n"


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
             una_palabra_aprobada=False, rescate_conf_min=RESCATE_CONF_MIN):
    """Devuelve (geometria, x de cortes propuestos, meta). meta['pasa'] solo si la segmentacion es creible.

    Una sola palabra: no hay cortes, el ancho encaja por construccion (la escala sale del propio
    renglon) y la confianza seria 1 sin evidencia alguna. Queda excluida con
    motivo='una_palabra_revision_manual' y conf='' salvo una_palabra_aprobada=True, que significa
    que una persona aprobo a mano el id estable exacto de esa palabra tras verla en el debug;
    ni asi se le inventa una confianza. No hay aprobacion en bloque de palabras sueltas."""
    if not _es_numero(rescate_conf_min) or not 0 <= rescate_conf_min <= 1:
        raise ValueError(f"rescate_conf_min fuera de [0, 1]: {rescate_conf_min!r}")
    g = analizar(ids, st, lab)
    meta = dict(guiadas="", metodo="guiado", conf="", motivo="", pasa=0, min_hueco="", ambiguo="",
                max_grosor="", peor_z="", rms_z="", escala="", esc_px="", cortes=[], revision_manual=0)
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
    meta.update(guiadas=n, conf="" if conf is None else round(conf, 2), cortes=cortes, esc_px=float(r["esc"]),
                revision_manual=int(una and not una_palabra_aprobada),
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
    if una and not una_palabra_aprobada:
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
    if una and una_palabra_aprobada and not fallos:
        meta["motivo"] = "una_palabra_aprobada_manual"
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
            if "aprobada" in v and not isinstance(v["aprobada"], bool):
                raise ValueError(f"{donde}: aprobada no es booleano: {v['aprobada']!r}")
            if "aprobacion" in v and v["aprobacion"] not in ("manual", "puerta"):
                raise ValueError(f"{donde}: aprobacion invalida: {v['aprobacion']!r}")
            # Escala renglon/hoja (H9): opcionales en bancos viejos, pero si
            # vienen deben ser numeros positivos utilizables para normalizar.
            for campo in ("xh_renglon", "xh_hoja", "xh_documento", "xh_normalizada", "escala_hoja"):
                if campo in v and (not _es_numero(v[campo]) or not 0 < v[campo] <= 100000):
                    raise ValueError(f"{donde}: {campo} invalido: {v[campo]!r}")
            for campo in ("pagina", "renglon", "pos"):
                if campo in v and (not isinstance(v[campo], int) or isinstance(v[campo], bool) or v[campo] < 1):
                    raise ValueError(f"{donde}: {campo} invalido: {v[campo]!r}")
            if "bbox" in v and (not isinstance(v["bbox"], list) or len(v["bbox"]) != 4
                                or not all(_es_numero(x) and abs(x) <= 1e6 for x in v["bbox"])):
                raise ValueError(f"{donde}: bbox invalida: {v['bbox']!r}")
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


def xh_efectiva(v):
    """Altura x con la que se normaliza una variante (H9).

    Se usa la del renglon corregida por la escala de la hoja
    (xh_renglon * xh_documento / xh_hoja), salvo que el renglon sea un
    titulo (xh_renglon >= 1.5 * xh_hoja): entonces se conserva su H para
    que el titulo se normalice al tamano de la prosa. Un renglon normal
    con H algo mayor por letras altas (p. ej. 'll 12 ff') no mueve la
    escala: se usa la mediana de la hoja. Una hoja escaneada con zoom
    queda corregida por su mediana frente a la del documento. Bancos
    viejos sin estos campos caen a la x_height de la palabra; si traen
    xh_renglon/xh_hoja/xh_documento se recalcula con esta regla aunque
    tambien traigan una xh_normalizada antigua."""
    if all(_es_numero(v.get(c)) and v[c] > 0 for c in ("xh_renglon", "xh_hoja", "xh_documento")):
        h, hoja, doc = float(v["xh_renglon"]), float(v["xh_hoja"]), float(v["xh_documento"])
        ref = h if h >= 1.5 * hoja else hoja
        return float(ref * doc / hoja)
    if _es_numero(v.get("xh_normalizada")) and v["xh_normalizada"] > 0:
        return float(v["xh_normalizada"])
    if _es_numero(v.get("xh_renglon")) and v["xh_renglon"] > 0:
        return float(v["xh_renglon"])
    return float(v["x_height"])


def variantes_usables(B, aprobados=None):
    """Variantes que el compositor puede usar: {palabra: [variantes]}.

    Solo se usan variantes con aprobacion='manual' y aprobada no False.
    Las de aprobacion='puerta', sin campo aprobacion (banco anterior a
    H8) o con cualquier otro valor no se usan: hay que reconstruir el
    banco y aprobarlas manualmente. Si se pasa una lista de ids, ademas
    solo esos ids se usan."""
    out = {}
    rechazadas = 0
    for tok, variantes in B["palabras"].items():
        usables = []
        for v in variantes:
            if v.get("aprobacion") != "manual" or v.get("aprobada") is False:
                rechazadas += 1
                continue
            if aprobados is not None and v["id"] not in aprobados:
                continue
            usables.append(v)
        if usables:
            out[tok] = usables
    if rechazadas:
        print(f"[aviso] {rechazadas} variante(s) sin aprobación manual no se usan; "
              f"reconstruye el banco y aprueba manualmente los ids necesarios", file=sys.stderr)
    return out


def _mediana_robusta(valores, factor=1.5):
    """(mediana, conservados, descartados) descartando alturas atipicas.

    Un titulo mucho mas alto (o una banda mal segmentada mucho mas baja) no
    debe mover la mediana de la hoja: se conservan solo valores dentro de un
    factor `factor` de la mediana inicial y se recalcula la mediana. Con muy
    pocos renglones la mediana ya es fragil; eso lo avisa escalas_documento."""
    vals = sorted(float(v) for v in valores if _es_numero(v) and v > 0)
    if not vals:
        return None, [], 0
    med = float(np.median(vals))
    conservados = [v for v in vals if med / factor <= v <= med * factor]
    return float(np.median(conservados)), conservados, len(vals) - len(conservados)


def escalas_documento(a, tr):
    """Escalas del documento en una pasada previa (H9).

    Devuelve (ref, xh_hoja, xh_documento, info):
    - Renglon utilizable para escala: pagina alineada (detectados =
      transcritos), transcrito, de 2+ palabras y que pasa la puerta sin la
      referencia de escala. Titulos atipicos en altura, palabras sueltas,
      renglones sin transcribir y paginas desalineadas no contaminan.
    - xh_hoja[pg]: mediana robusta de alturas x de los renglones utilizables
      de la hoja; solo aparece si la hoja tiene alguno. Sin renglones
      utilizables no se inventa: la hoja queda fuera de xh_hoja, al publicar
      se usa xh_documento (escala_hoja=1) y queda aviso en info['avisos']
      (que construir guarda en stats.avisos_escala).
    - xh_documento: mediana de las xh_hoja validas (mediana de medianas: una
      hoja con muchos renglones no domina y una hoja atipica no lo arrastra);
      None si ninguna hoja tiene renglones utilizables.
    - ref: mediana de (px por unidad de ancho / altura x) en los renglones
      utilizables conservados (puerta de escala)."""
    conf_min = getattr(a, "conf_min", CONF_MIN)
    max_rms = getattr(a, "max_rms", MAX_RMS)
    max_ancho = getattr(a, "max_ancho", MAX_Z)
    rescate_conf = getattr(a, "rescate_conf_min", RESCATE_CONF_MIN)
    v, xh_hoja, utilizables, descartados, sin_datos, avisos = [], {}, {}, {}, [], []
    for pg, rgb in paginas(a.pdf, a.dpi):
        m, _, _ = segmentar(rgb, pg <= a.pag_rejilla, a.umbral, a.tinta)
        lab, st, lins = renglones(m, a.dpi)
        real = tr.get(pg, [])
        filas = []                                        # (altura x, esc/H) utilizables
        if len(lins) == len(real):                        # pagina desalineada: nada utilizable
            for (_, _, ids), toks in zip(lins, real):
                if len(toks) < 2:                         # sueltos/titulo de una palabra: fuera
                    continue
                g, _, meta = palabras(ids, st, lab, toks, True, conf_min, max_rms, max_ancho,
                                      None, 0.0, False, rescate_conf)
                if meta["pasa"] and _es_numero(meta["esc_px"]):
                    filas.append((float(g["H"]), float(meta["esc_px"]) / float(g["H"])))
        alturas = [h for h, _ in filas]
        mediana, conservadas, n_descartados = _mediana_robusta(alturas)
        if mediana is None:
            sin_datos.append(pg)
            utilizables[pg] = 0
            continue
        xh_hoja[pg] = mediana
        utilizables[pg] = len(conservadas)
        if n_descartados:
            descartados[pg] = n_descartados
            avisos.append(f"p{pg}: {n_descartados} renglon(es) utilizable(s) con altura x atipica "
                          f"(posible titulo) no cuentan para xh_hoja")
        med0 = float(np.median(alturas))                  # mismo filtro que _mediana_robusta
        v += [e for h, e in filas if med0 / 1.5 <= h <= med0 * 1.5]
        if len(conservadas) < 3:
            avisos.append(f"p{pg}: xh_hoja con solo {len(conservadas)} renglon(es) utilizable(s); "
                          f"revisar la escala de esa hoja")
    xh_documento = float(np.median(list(xh_hoja.values()))) if xh_hoja else None
    for pg in sin_datos:
        if xh_documento is not None:
            avisos.append(f"p{pg}: sin renglones transcritos/alineados utilizables para xh_hoja; "
                          f"se usa xh_documento (escala_hoja=1)")
        else:
            avisos.append(f"p{pg}: sin renglones transcritos/alineados utilizables para xh_hoja y "
                          f"sin xh_documento; escala_hoja=1")
    info = dict(renglones_utilizables=utilizables,
                renglones_descartados_altura=descartados,
                hojas_sin_renglones_utilizables=sin_datos,
                avisos=avisos)
    return (float(np.median(v)) if v else None), xh_hoja, xh_documento, info


def escala_documento(a, tr):
    """Mediana de (px por unidad de ancho / altura x) en renglones utilizables."""
    return escalas_documento(a, tr)[0]


def _entradas_banco(out, banco_dict, svgs):
    """Entradas de transaccion para banco_svg/ + banco.json, o None si vacio.

    Valida el banco (ida y vuelta por JSON) y los nombres SVG antes de tocar
    la salida: un banco vacio o invalido nunca reemplaza un banco bueno ni
    borra su banco_svg/. Los restos .tmp-*.part de escrituras interrumpidas
    se borran dentro de la misma transaccion, con backup, no despues del
    intercambio sin vuelta atras."""
    palabras = banco_dict.get("palabras") or {}
    total = sum(len(vs) for vs in palabras.values()) if isinstance(palabras, dict) else 0
    if not total:
        if svgs:
            raise ValueError(f"banco temporal inconsistente: 0 variantes y {len(svgs)} SVG")
        return None
    if len(svgs) != total:
        raise ValueError(f"banco temporal inconsistente: {total} variantes y {len(svgs)} SVG")
    nombres = [nombre for nombre, _ in svgs]
    if len(set(nombres)) != len(nombres) or any(
            _nombre_salida(n) != n or not n.endswith(".svg") for n in nombres):
        raise ValueError(f"nombres SVG invalidos o duplicados: {nombres!r}")
    texto = json.dumps(banco_dict, ensure_ascii=False, allow_nan=False)
    validar_banco(json.loads(texto))                    # no se intercambia un banco invalido
    entradas = [("banco_svg", dict(svgs), {"preservar_no_svg": True}),
                ("banco.json", texto)]
    if os.path.isdir(out):
        for nombre in sorted(os.listdir(out)):
            ruta = os.path.join(out, nombre)
            if os.path.isfile(ruta) and not os.path.islink(ruta) \
                    and nombre.startswith(".tmp-") and nombre.endswith(".part"):
                entradas.append((nombre, None))
    return entradas


def _intercambiar_banco(out, banco_dict, svgs):
    """Intercambia banco.json + banco_svg/ en una transaccion con backup (H11).

    Devuelve False sin tocar el banco anterior si el resultado esta vacio.
    Si no, banco_svg/ (conservando archivos que no sean .svg) y banco.json se
    instalan con rollback completo: si el intercambio falla en cualquier
    paso, incluido el borrado de restos .tmp-*.part ya con el banco nuevo en
    su sitio, se restaura el banco anterior desde el backup; sin banco_svg/
    anterior, el nuevo se retira y no queda huerfano."""
    entradas = _entradas_banco(out, banco_dict, svgs)
    if entradas is None:
        return False
    _publicar_transaccion(out, entradas)
    return True

def construir(a):
    rescate_conf = getattr(a, "rescate_conf_min", RESCATE_CONF_MIN)
    if not _es_numero(rescate_conf) or not 0 <= rescate_conf <= 1:
        print(f"--rescate-conf-min fuera de [0, 1]: {rescate_conf!r}", file=sys.stderr)
        return 2
    if not _es_numero(a.dpi) or a.dpi <= 0:
        print(f"--dpi no positivo: {a.dpi!r}", file=sys.stderr)
        return 2
    if getattr(a, "permitir_una_palabra", False):
        print("--permitir-una-palabra ya no aprueba en bloque: revisa el id estable de cada "
              "palabra suelta en tabla.csv/debug y apruebalo con --aprobados/--aprobar", file=sys.stderr)
        return 2
    try:
        aprobados = _aprobados_de_args(a)
        tr = cargar_trans(a.trans)
    except (OSError, ValueError) as e:
        print(f"No se construye: {e}", file=sys.stderr)
        return 2
    os.makedirs(a.out, exist_ok=True)
    try:
        # Recuperar una publicacion interrumpida antes de leer la salida
        # anterior (plantilla marcada, banco); tambien se recupera al
        # publicar, como proteccion entre ambas fases.
        _recuperar_transacciones_pendientes(a.out)
    except RuntimeError as e:
        print(f"No se construye: {e}", file=sys.stderr)
        return 2
    # Sin aprobados: solo diagnostico + plantilla, no se publica banco (H8).
    # Con aprobados (aunque la lista este vacia): solo esos ids pueden entrar.
    diagnostico = aprobados is None
    marcados_previos = _ids_marcados_en_plantilla(a.out)
    filas, cortes_csv, banco, control, svgs = [], [], {}, [], []
    filas_plantilla, debug_bytes, publicados = [], {}, set()
    paginas_vistas = []
    ids_vistos = set()
    S = dict(gaps=[], tilts=[], resid=[], pitches=[])
    ref, xh_hoja, xh_documento, info_escala = escalas_documento(a, tr)
    S["avisos_escala"] = info_escala["avisos"]
    for aviso in info_escala["avisos"]:
        print(f"[aviso escala] {aviso}", file=sys.stderr)
    for pg, rgb in paginas(a.pdf, a.dpi):
        paginas_vistas.append(pg)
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
                                   False, rescate_conf)
            if a.control and toks:                                        # pagina_alineada=True: peor caso
                otros = [t for p in sorted(tr) for t in tr[p]]
                for tipo, falso in [("correcto", toks)] + textos_falsos(toks, otros):
                    # El control mide la puerta sin aprobaciones manuales: un
                    # texto falso de una palabra nunca pasa por estar aprobado.
                    mf = palabras(ids, st, lab, falso, True, a.conf_min, a.max_rms, a.max_ancho, ref, a.max_escala,
                                  False, rescate_conf)[2]
                    control.append([pg, r, tipo, len(falso), mf["pasa"], mf["conf"], mf["rms_z"], mf["peor_z"],
                                    mf["ambiguo"], mf["escala"], mf["motivo"], " ".join(falso)])
            idx = asignar(g, xc)
            # Ids estables de candidato (H10): tambien para la palabra suelta
            # excluida, que es la que hay que revisar y aprobar por id (H8).
            candidatos = []
            if toks and (len(toks) == 1 or meta["cortes"]):
                for i, tk in enumerate(toks):
                    s = idx == i
                    if s.any():
                        caja = [int(g["xs"][s].min()), int(g["ys"][s].min()),
                                int(g["xs"][s].max()) + 1, int(g["ys"][s].max()) + 1]
                    else:
                        caja = [int(g["xs"].min()), int(g["ys"].min()),
                                int(g["xs"].max()) + 1, int(g["ys"].max()) + 1]
                    candidatos.append(id_candidato(pg, r, i + 1, tk, caja, a.dpi))
                ids_vistos.update(candidatos)
            aprobados_linea = [c for c in candidatos if aprobados is not None and c in aprobados]
            if len(toks) == 1 and aprobados_linea:
                meta["revision_manual"] = 0
                if meta["motivo"] == "una_palabra_revision_manual":
                    # Solo faltaba la revision manual y ese id exacto ya se
                    # aprobo a mano; cualquier otro fallo sigue excluyendo.
                    meta.update(pasa=1, motivo="una_palabra_aprobada_manual")
            pasa_puerta = int(meta["pasa"] and (alin or not a.exigir_alineacion))
            if meta["pasa"] and not pasa_puerta:
                meta["motivo"] = "pagina_desalineada"
            ws = [vectorizar(rgb, gg, lab, g, idx == i, t) for i in range(len(xc) + 1)] if pasa_puerta else []
            if pasa_puerta and (not ws or None in ws):
                # Sin contornos no hay variante: el renglon entero queda fuera, no entra a medias.
                pasa_puerta, ws, meta["motivo"] = 0, [], "palabra_sin_contornos"
            # Solo entran ids aprobados a mano (H8), tambien en renglones de
            # varias palabras. Sin --aprobados/--aprobar no entra nada: la
            # corrida es diagnostico y el banco anterior no se toca.
            if pasa_puerta and aprobados is not None:
                entran = [i for i, c in enumerate(candidatos) if c in aprobados]
            else:
                entran = []
            if pasa_puerta and diagnostico:
                meta["motivo"] = "+".join(x for x in (meta["motivo"], "sin_aprobados_no_publicado") if x)
            elif pasa_puerta and not entran:
                meta["motivo"] = "sin_ids_aprobados"
            elif entran and len(entran) < len(toks):
                meta["motivo"] = "+".join(x for x in (meta["motivo"], "aprobacion_parcial") if x)
            publicados.update(candidatos[i] for i in entran)
            if pasa_puerta:
                estado_plantilla = "pasa la puerta; candidato a aprobar"
            elif meta["revision_manual"]:
                estado_plantilla = "revision manual (una palabra); aprobable por id"
            else:
                estado_plantilla = f"excluido ({meta['motivo'] or 'sin_motivo'}); aprobar el id no lo mete al banco"
            filas_plantilla.append(dict(pagina=pg, renglon=r, texto=" ".join(toks),
                                        estado=estado_plantilla,
                                        candidatos=list(zip(candidatos, toks))))
            pasa = int(bool(entran))
            det = len(entran)
            filas.append(dict(pagina=pg, renglon=r, detectadas=det, en_banco=det, reales=len(toks), pasa=pasa,
                              pagina_alineada=alin,
                              guiadas=meta["guiadas"], metodo=meta["metodo"], hueco_ambiguo_xh=meta["ambiguo"], escala_rel=meta["escala"],
                              confianza=meta["conf"], motivo=meta["motivo"], revision_manual=meta["revision_manual"],
                              ids_candidatos=";".join(candidatos), ids_aprobados=";".join(aprobados_linea),
                              min_hueco_xh=meta["min_hueco"],
                              max_grosor=meta["max_grosor"], peor_ancho_sigma=meta["peor_z"], rms_ancho_sigma=meta["rms_z"],
                              texto=" ".join(toks)))
            for i, c in enumerate(meta["cortes"]):
                cortes_csv.append([pg, r, i + 1, toks[i], toks[i + 1], c["tipo"], round(c["hueco"], 2),
                                   round(c["grosor"], 2), round(min(c["margen"], 99), 2), c["x"] + g["off"] + g["x0"], pasa_puerta])
            if diagnostico and pasa_puerta:
                print(f"[candidato] p{pg} r{r}: pasa la puerta pero no se publica sin "
                      f"--aprobados/--aprobar; ids en plantilla_aprobados.txt", file=sys.stderr)
            elif not pasa:
                print(f"[excluido] p{pg} r{r}: reales={len(toks)} conf={meta['conf']} rms={meta['rms_z']} "
                      f"motivo={meta['motivo']}" + (f" id={candidatos[0]}" if meta["revision_manual"] and candidatos else ""),
                      file=sys.stderr)
            if dbg is not None:
                # Verde=publicado, naranja=candidato aprobable no publicado,
                # rojo=excluido (la revision manual tambien es aprobable).
                col = (0, 160, 0) if pasa else (230, 140, 0) if (pasa_puerta or meta["revision_manual"]) else (220, 0, 0)
                for i in range(len(xc) + 1):
                    s = idx == i
                    if not s.any():
                        continue
                    bx, by = int(g["xs"][s].min()), int(g["ys"][s].min())
                    cv2.rectangle(dbg, (bx, by), (int(g["xs"][s].max()), int(g["ys"][s].max())), col, 2)
                    if (meta["cortes"] or pasa or pasa_puerta or meta["revision_manual"]) and i < len(toks):
                        cv2.putText(dbg, _ascii(toks[i]), (bx, by - 4), cv2.FONT_HERSHEY_SIMPLEX, .9, col, 2)
                    if i < len(candidatos):
                        # El id a aprobar, visible junto a cada candidata.
                        cv2.putText(dbg, candidatos[i], (bx, max(18, by - 34)),
                                    cv2.FONT_HERSHEY_SIMPLEX, .5, col, 2)
                for x in xc:                                      # linea de corte, con la inclinacion del renglon
                    p = [(int(x + g["off"] + g["x0"] - g["k"] * (y + g["y0"] - g["base"])), int(y + g["y0"]))
                         for y in (0, g["y1"] - g["y0"])]
                    cv2.line(dbg, p[0], p[1], (150, 0, 200), 2)
                cv2.putText(dbg, str(r), (5, int((y0 + y1) / 2)), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (220, 0, 0), 3)
            if not entran:
                continue
            # Hoja sin renglones utilizables: no se inventa escala (H9). Se
            # usa xh_documento (escala_hoja=1); si tampoco hay documento,
            # escala 1 con la altura del propio renglon como referencia.
            if pg in xh_hoja:
                xh_hoja_pg, origen_xh = float(xh_hoja[pg]), "hoja"
                xh_doc = float(xh_documento or xh_hoja_pg)
            elif xh_documento is not None:
                xh_hoja_pg = xh_doc = float(xh_documento)
                origen_xh = "documento_sin_renglones_utilizables"
            else:
                xh_hoja_pg = xh_doc = float(g["H"])
                origen_xh = "sin_documento_escala_1"
            escala_hoja = xh_hoja_pg / xh_doc if xh_doc else 1.0
            for i in entran:
                w, tk = ws[i], toks[i]
                h_renglon = float(g["H"])
                if h_renglon < 1.5 * float(xh_hoja_pg):
                    xh_ref = float(xh_hoja_pg)
                else:
                    xh_ref = h_renglon
                xh_norm = round(xh_ref / float(escala_hoja), 4)
                w.update(id=candidatos[i], pagina=pg, renglon=r, pos=i + 1,
                         aprobada=True, aprobacion="manual",
                         xh_renglon=h_renglon, xh_hoja=xh_hoja_pg, xh_documento=xh_doc,
                         xh_hoja_origen=origen_xh,
                         escala_hoja=round(float(escala_hoja), 6),
                         xh_normalizada=xh_norm)
                banco.setdefault(clave(tk), []).append(w)
                nom = re.sub(r"\W", "_", clave(tk)) or "_"
                # Se juntan y se intercambian al final en temporal (H11): si
                # la construccion falla o queda vacia, el banco anterior no
                # queda mezclado ni reemplazado.
                svgs.append((f"{nom}_{w['id']}.svg", svg_palabra(w)))
            # Stats en escala de documento: gaps/resid/pitches de una hoja con
            # zoom se dividen por su escala_hoja (H9). Solo huecos entre
            # palabras vecinas que entraron las dos.
            for i, j in zip(entran, entran[1:]):
                if j == i + 1:
                    gp = ws[j]["bbox"][0] - ws[i]["bbox"][2]
                    if gp > 0:
                        S["gaps"].append(float(gp) / escala_hoja)
            ab = np.array([ws[i]["bbox"][1] + ws[i]["baseline"] for i in entran], float)
            cx = np.array([(ws[i]["bbox"][0] + ws[i]["bbox"][2]) / 2 for i in entran], float)
            if len(entran) >= 3:
                s, c = np.polyfit(cx, ab, 1)
                S["tilts"].append(round(math.degrees(math.atan(s)), 3))
                S["resid"] += np.round((ab - (s * cx + c)) / escala_hoja, 2).tolist()
            lb = float(np.median(ab))
            if prev and prev[0] == r - 1:
                S["pitches"].append(round((lb - prev[1]) / escala_hoja, 1))
            prev = (r, lb)
        for r in range(len(lins) + 1, len(real) + 1):
            filas.append(dict(pagina=pg, renglon=r, detectadas=0, en_banco=0, reales=len(real[r - 1]), pasa=0,
                              pagina_alineada=alin, metodo="sin_detectar", motivo="sin_detectar",
                              texto=" ".join(real[r - 1])))
            filas_plantilla.append(dict(pagina=pg, renglon=r, texto=" ".join(real[r - 1]),
                                        estado="excluido (sin_detectar); aprobar el id no lo mete al banco",
                                        candidatos=[]))
        if dbg is not None:
            # Se guarda en memoria y se publica con el resto en la transaccion
            # final (H11). Debug completo o nada: si una pagina no se puede
            # codificar se aborta sin publicar un debug parcial y sin tocar
            # banco, diagnosticos ni plantilla anteriores.
            try:
                ok, buf = cv2.imencode(".jpg", cv2.resize(dbg[..., ::-1], None, fx=.6, fy=.6),
                                       [cv2.IMWRITE_JPEG_QUALITY, 85])
            except Exception as e:
                ok, buf = False, None
                print(f"[error] debug p{pg} no se pudo codificar: {e}", file=sys.stderr)
            if not ok or buf is None:
                print(f"No se publica nada: debug incompleto (falta p{pg}); banco, diagnosticos "
                      f"y plantilla anteriores quedan intactos.", file=sys.stderr)
                return 2
            debug_bytes[pg] = buf.tobytes()
    if aprobados is not None:
        desconocidos = sorted(aprobados - ids_vistos)
        if desconocidos:
            print(f"[aviso] ids aprobados que no coinciden con ningun candidato: {', '.join(desconocidos)}",
                  file=sys.stderr)
    if a.debug and set(debug_bytes) != set(paginas_vistas):
        print(f"No se publica nada: debug incompleto (paginas {sorted(debug_bytes)} de "
              f"{paginas_vistas}); banco, diagnosticos y plantilla anteriores quedan intactos.",
              file=sys.stderr)
        return 2
    # Todo el contenido se prepara en memoria y se publica en UNA transaccion
    # (H11): banco (si hay ids que entren) + tabla/cortes/control/debug +
    # plantilla, con backup y rollback del conjunto. Los diagnosticos viejos
    # (debug_p*.jpg que ya no salen, control.csv sin --control) se borran
    # dentro de la transaccion, nunca antes, y la plantilla se genera al
    # final, ya intercambiado el banco, para que "publicado en esta corrida"
    # solo aparezca si el banco entro de verdad.
    buf = io.StringIO()
    w = csv.DictWriter(buf, "pagina renglon detectadas en_banco reales pasa pagina_alineada guiadas metodo "
                            "confianza motivo revision_manual ids_candidatos ids_aprobados min_hueco_xh hueco_ambiguo_xh max_grosor peor_ancho_sigma rms_ancho_sigma escala_rel texto".split(), restval="")
    w.writeheader()
    w.writerows(filas)
    tabla_texto = buf.getvalue()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow("pagina renglon corte palabra_izq palabra_der tipo hueco_xh grosor_trazos margen x_px aceptado".split())
    w.writerows(cortes_csv)
    cortes_texto = buf.getvalue()
    control_texto = None
    if a.control:
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow("pagina renglon tipo palabras pasa confianza rms_ancho_sigma peor_ancho_sigma hueco_ambiguo_xh escala_rel motivo texto".split())
        w.writerows(control)
        control_texto = buf.getvalue()
    nd, nr = sum(f["en_banco"] for f in filas), sum(f["reales"] for f in filas)
    n_candidatos = sum(len(f["candidatos"]) for f in filas_plantilla)
    anterior = os.path.join(a.out, "banco.json")
    entradas_banco = None
    if not diagnostico and aprobados:
        banco_dict = dict(dpi=a.dpi, stats=S, palabras=banco,
                          escala=dict(xh_documento=xh_documento,
                                      xh_hoja={str(pg): v for pg, v in sorted(xh_hoja.items())},
                                      renglones_utilizables={str(pg): v for pg, v in
                                                             sorted(info_escala["renglones_utilizables"].items())},
                                      renglones_descartados_altura={str(pg): v for pg, v in
                                                                    sorted(info_escala["renglones_descartados_altura"].items())},
                                      hojas_sin_renglones_utilizables=info_escala["hojas_sin_renglones_utilizables"],
                                      avisos=info_escala["avisos"]))
        try:
            entradas_banco = _entradas_banco(a.out, banco_dict, svgs)
        except (OSError, ValueError) as e:
            print(f"No se publica nada (banco invalido o inconsistente): {e}; banco, "
                  f"diagnosticos y plantilla anteriores quedan intactos.", file=sys.stderr)
            return 2
    publica_banco = entradas_banco is not None
    # Sin intercambio no hay publicados que anunciar en la plantilla, aunque
    # hubiera candidatos que pasaran la puerta o ids aprobados sin coincidencia.
    publicados_plantilla = publicados if publica_banco else set()
    marcados = (aprobados or set()) | marcados_previos
    debug_nuevos = {f"debug_p{pg}.jpg" for pg in debug_bytes}
    entradas = list(entradas_banco or [])
    entradas += [("tabla.csv", tabla_texto), ("cortes.csv", cortes_texto)]
    if a.control:
        entradas.append(("control.csv", control_texto))
    entradas += [(f"debug_p{pg}.jpg", datos) for pg, datos in sorted(debug_bytes.items())]
    entradas += [(nombre, None)
                 for nombre in _diagnosticos_viejos(a.out, a.control, debug_nuevos)]
    entradas.append(("plantilla_aprobados.txt",
                     lambda: _texto_plantilla(filas_plantilla, marcados,
                                              publicados_plantilla, info_escala["avisos"])))
    try:
        _publicar_transaccion(a.out, entradas)
    except (OSError, ValueError, RuntimeError) as e:
        detalle = ("revisa el backup conservado" if "backup conservado" in str(e)
                   else "banco, diagnosticos y plantilla anteriores quedan restaurados")
        print(f"No se publica nada: {e}; {detalle}.", file=sys.stderr)
        return 2
    if a.control:
        print("Control (aceptados / probados); en todo lo que no es 'correcto' se busca 0 "
              "(un 'correcto' de una palabra tampoco pasa sin aprobar su id):")
        for tipo in ("correcto", "otro_renglon", "orden_rotado", "falta_palabra", "sobra_palabra"):
            v = [c[4] for c in control if c[2] == tipo]
            print(f"  {tipo:14s} {sum(v)}/{len(v)}")
    if diagnostico:
        # H8: sin aprobados no se intercambia ni se crea banco; el anterior
        # (banco.json y banco_svg/) queda exactamente como estaba.
        detalle = ("se conserva intacto el banco anterior y su banco_svg/"
                   if os.path.exists(anterior) else "no habia banco anterior y no se crea ninguno")
        print(f"Modo diagnostico (sin --aprobados/--aprobar): no se publico banco.json ni "
              f"banco_svg/; {detalle}.\n"
              f"candidatos={n_candidatos} transcritas={nr} | renglones que pasan la puerta="
              f"{sum(1 for f in filas_plantilla if f['estado'].startswith('pasa la puerta'))}/{len(filas)}\n"
              f"Revisa {a.out}/debug_pN.jpg, descomenta los ids aprobados en "
              f"{a.out}/plantilla_aprobados.txt y vuelve a construir con "
              f"--aprobados {a.out}/plantilla_aprobados.txt para publicar solo esos ids.\n"
              f"Salida: {a.out}/ (solo diagnosticos y plantilla)")
        return 0
    if not aprobados:
        print("[aviso] lista de aprobados vacia (plantilla sin descomentar?): no se publico "
              "banco.json ni banco_svg/ y el banco anterior queda intacto. Descomenta ids en "
              f"{a.out}/plantilla_aprobados.txt y vuelve a construir con --aprobados.",
              file=sys.stderr)
        print(f"palabras en banco nuevo=0 transcritas={nr} | candidatos={n_candidatos}\n"
              f"Salida: {a.out}/ (diagnosticos y plantilla actualizados, banco no reemplazado)")
        return 2
    if not publica_banco:
        if os.path.exists(anterior):
            try:
                cargar_banco(anterior)
                detalle = "se conserva intacto el banco bueno anterior y su banco_svg/"
            except (OSError, ValueError):
                detalle = "el banco anterior tampoco es valido y no se toco"
        else:
            detalle = "no habia banco anterior y no se crea uno vacio"
        print(f"[aviso] banco vacio: ningun id aprobado entro ({nd}/{nr} transcritas); {detalle}. "
              f"Revisa ids_candidatos en {a.out}/tabla.csv y la plantilla "
              f"{a.out}/plantilla_aprobados.txt.", file=sys.stderr)
        print(f"palabras en banco nuevo=0 transcritas={nr} | candidatos={n_candidatos}\n"
              f"Salida: {a.out}/ (diagnosticos y plantilla actualizados, banco no reemplazado)")
        return 2
    print(f"palabras publicadas={nd} transcritas={nr} | renglones con ids publicados="
          f"{sum(f['pasa'] for f in filas)}/{len(filas)} "
          f"| palabras en banco={sum(map(len, banco.values()))} ({len(banco)} distintas)\n"
          f"Salida: {a.out}/")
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
        aprobados = _aprobados_de_args(a)
        B = cargar_banco(a.banco)
    except (OSError, ValueError) as e:
        print(f"No se compone: banco invalido o aprobados invalidos: {e}", file=sys.stderr)
        return 2
    # Solo se usan variantes aprobadas/usables (H8): aprobada=false nunca, y
    # con lista de ids solo esos ids. La cobertura se mide sobre eso, no
    # sobre todo lo que haya en el archivo del banco.
    P = variantes_usables(B, aprobados)
    S = B.get("stats") or {}
    toks_originales = [clave(t) for t in a.frase.split()]
    resueltas, avisos_caja = [], []
    for t in toks_originales:
        if t in P:
            resueltas.append(t)
            continue
        equivalentes = [k for k in P if norm(k) == norm(t)]
        if len(equivalentes) == 1:
            resueltas.append(equivalentes[0])
            avisos_caja.append(f"palabra '{t}': sin coincidencia exacta de caja; se usa '{equivalentes[0]}'")
        elif len(equivalentes) > 1:
            resueltas.append(None)
            avisos_caja.append(f"palabra '{t}': sin coincidencia exacta de caja y ambigua entre {equivalentes!r}; no se usa")
        else:
            resueltas.append(None)
    for aviso in avisos_caja:
        print(f"[aviso] {aviso}", file=sys.stderr)
    esta = [r is not None for r in resueltas]
    falta = sorted({t for t, e in zip(toks_originales, esta) if not e})
    sin_aprobar = sorted({t for t in falta
                          if t in B["palabras"] or any(norm(k) == norm(t) for k in B["palabras"])})
    print(json.dumps(dict(palabras=len(toks_originales), cubiertas=sum(esta),
                          cobertura=round(sum(esta) / max(1, len(toks_originales)), 3),
                          faltan=falta, sin_aprobar=sin_aprobar), ensure_ascii=False))
    if falta and not a.parcial:
        print("No se compone: faltan palabras reales aprobadas en el banco (no se inventan letras). "
              "--parcial las omite.", file=sys.stderr)
        return 2
    toks = [r for r in resueltas if r is not None]
    if not toks:
        return 2
    tin = a.tinta if a.tinta != "auto" else max(("azul", "negra"), key=lambda k: sum(any(v["tinta"] == k for v in P[t]) for t in toks))
    rng = random.Random(a.semilla)
    cand = lambda t: [v for v in P[t] if v["tinta"] == tin] or P[t]
    # Normalizacion (H9): altura x objetivo = mediana de la altura x efectiva
    # (renglon corregido por hoja; x_height en bancos viejos) de las variantes
    # usables, llevada del dpi del banco al de salida (o --altura-x). Cada
    # variante escala por objetivo/xh_efectiva, con tope, para que una palabra
    # de titulo y una de prosa no se mezclen en pixeles crudos y el resultado
    # no dependa del dpi ni del zoom de la hoja. gaps/pitches/resid ya vienen
    # en escala de documento y solo van del dpi del banco al de salida; la
    # inclinacion no tiene unidades y no se toca.
    factor_dpi = dpi_salida / B["dpi"]
    xh_mediana = float(np.median([xh_efectiva(v) for vs in P.values() for v in vs]))
    objetivo = float(altura_x) if altura_x is not None else xh_mediana * factor_dpi
    tipica = objetivo / xh_mediana        # escala que recibe una palabra de altura x mediana

    def escala(v):
        # Tope relativo a la mediana, no absoluto: a 600 dpi la escala tipica ya es 0.5 y un
        # tope absoluto de 0.5 recortaria justo la normalizacion que se busca.
        return float(tipica * np.clip(xh_mediana / xh_efectiva(v), ESCALA_MIN, ESCALA_MAX))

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
    c = sp.add_parser("construir", help="PDF + transcripciones -> diagnosticos + plantilla; "
                                       "con --aprobados/--aprobar publica banco.json + banco_svg/")
    c.add_argument("pdf")
    c.add_argument("--trans", default="transcripciones.json")
    c.add_argument("--out", default="salida")
    c.add_argument("--dpi", type=int, default=400, help="resolucion de render (defecto 400)")
    c.add_argument("--pag-rejilla", type=int, default=4, help="hojas 1..N con rejilla cian")
    c.add_argument("--umbral", type=int, help="umbral canal G (por defecto Otsu acotado)")
    c.add_argument("--tinta", choices=["ambas", "azul", "negra"], default="ambas")
    c.add_argument("--exigir-alineacion", action="store_true", help="excluir paginas cuyo n.o de renglones no coincide")
    c.add_argument("--debug", action="store_true", help="guarda debug_pN.jpg (verde=publicado, naranja=candidato aprobable, rojo=excluido)")
    c.add_argument("--control", action="store_true", help="prueba la puerta con textos equivocados y guarda control.csv")
    c.add_argument("--conf-min", type=float, default=CONF_MIN, help="margen minimo")
    c.add_argument("--max-rms", type=float, default=MAX_RMS, help="desajuste medio de anchos tolerado por renglon")
    c.add_argument("--max-ancho", type=float, default=MAX_Z, help="desajuste maximo tolerado de una palabra")
    c.add_argument("--max-escala", type=float, default=0.0,
                   help="excluir si el ancho por caracter difiere mas de este factor de la mediana (p. ej. 1.5; 0 = apagado)")
    c.add_argument("--aprobados", help="archivo de ids aprobados a mano (uno por linea, JSON o la "
                                       "plantilla_aprobados.txt descomentada); solo esos ids se publican. "
                                       "Sin --aprobados/--aprobar: solo diagnostico, no se publica banco")
    c.add_argument("--aprobar", action="append", default=[],
                   help="id estable aprobado a mano (repetible); ver plantilla_aprobados.txt/tabla.csv")
    c.add_argument("--permitir-una-palabra", action="store_true",
                   help="obsoleto: ya no aprueba en bloque; aprueba el id exacto con --aprobados/--aprobar")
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
    d.add_argument("--aprobados", help="archivo de ids aprobados a mano; solo esos ids se usan")
    d.add_argument("--aprobar", action="append", default=[],
                   help="id estable aprobado a mano (repetible); solo esos ids se usan")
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
#   # revisar salida/debug_pN.jpg y descomentar ids en salida/plantilla_aprobados.txt
#   python manuscrito.py construir hojas.pdf --trans transcripciones.json --out salida \
#       --aprobados salida/plantilla_aprobados.txt
#   python manuscrito.py componer "hola mundo" --banco salida/banco.json --out frase.svg --semilla 3
