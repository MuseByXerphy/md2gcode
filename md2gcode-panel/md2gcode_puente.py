#!/usr/bin/env python3
"""md2gcode_puente.py - puente entre el panel ESP32-plotter y md2gcode.

Lee los parametros de render guardados en el panel (GET /api/md2gcode),
renderiza un Markdown con md2gcode en esta computadora, valida cada
pagina .gcode y la envia al plotter por MQTT con el protocolo v2, usando
enviar_gcode.py importado (sin modificarlo).

La ESP32 NO renderiza nada: solo guarda parametros. El texto vive en la
computadora (archivo .md) o, si se pide --texto-del-panel, es el texto
corto (<= 1024 bytes) guardado en el panel.

Uso:
    python3 md2gcode_puente.py --md apunte.md --api-token TOKEN
    python3 md2gcode_puente.py --texto-del-panel --api-token TOKEN
    python3 md2gcode_puente.py --md apunte.md --no-enviar   # solo genera

El token se pasa por la variable PLOTTER_TOKEN (recomendado) o por
--api-token. --api-token queda visible en `ps` y en el historial de
shell; PLOTTER_TOKEN no. Nunca va en la URL ni se escribe en logs ni
archivos.

Recuperacion de trabajos parciales:
    Cada pagina se envia como un trabajo independiente ({job}-p001,
    {job}-p002, ...). Si una pagina falla (timeout, puente reiniciado,
    trabajo en curso), las paginas anteriores ya pueden estar trazadas
    en el papel: el puente no las borra ni las repite. ABORT cancela el
    trabajo actual, pero no revierte las paginas ya trazadas. Para
    reintentar, vuelve a lanzar el puente: genera jobs nuevos y habra
    que cambiar las hojas ya trazadas o descartarlas; no reenvies sobre
    una hoja ya dibujada.

Requiere: paho-mqtt >= 2.0 (remitente; fijado en
md2gcode-modular/requirements-optional.txt como paho-mqtt==2.2.0) y lo
que pida md2gcode (numpy; matplotlib solo para LaTeX). Se usa el
python del venv con esas dependencias.

md2gcode se busca en este orden: $MD2GCODE_DIR si esta definida,
~/workspace/md2gcode-modular (paquete) y ~/workspace/md2gcode
(archivo suelto). El directorio actual NO se busca: un md2gcode.py
en la carpeta desde la que se lanza nunca se usa por accidente. Si
el primer candidato con md2gcode falla al importar, se muestra el
error real y no se prueba con otro candidato (no hay fallback
silencioso entre versiones distintas).
"""

import argparse
import inspect
import json
import math
import os
import sys
import tempfile
import urllib.error
import urllib.request
import uuid
from pathlib import Path

# --- localizar md2gcode: paquete modular primero, original despues ---
# El modular es un paquete (md2gcode-modular/md2gcode/__init__.py); el
# original es un archivo suelto (md2gcode/md2gcode.py). Se acepta cualquiera
# de los dos layouts. El directorio actual NO es candidato: buscar ahi
# podria importar un md2gcode.py ajeno al proyecto sin avisar. (La
# busqueda de la FUENTE mi_letra.json si mira el directorio actual;
# eso es otra cosa, ver comprobar_fuente_mi_letra.)
# La raiz del repo (dos niveles arriba de este archivo, cuando el panel
# vive en <repo>/md2gcode-panel/) tambien es candidata: asi el puente
# funciona desde un clon sin variables de entorno. En el espacio de
# trabajo actual esa ruta es ~/workspace, que no tiene md2gcode.py ni
# md2gcode/__init__.py en su raiz, asi que se salta sin cambiar nada.
_CANDIDATOS_MD2GCODE = [
    Path(__file__).resolve().parent.parent,
    Path.home() / "workspace" / "md2gcode-modular",
    Path.home() / "workspace" / "md2gcode",
]


def _importar_md2gcode():
    """Importa md2gcode como modulo; devuelve (modulo, directorio).
    Orden de busqueda: $MD2GCODE_DIR si apunta a una carpeta con
    md2gcode.py o con el paquete md2gcode/ (para pruebas con una copia
    aislada), luego la raiz del repo (dos niveles arriba de este
    archivo), y luego ~/workspace/md2gcode-modular y
    ~/workspace/md2gcode. El directorio actual NO se busca.
    Si el primer candidato con md2gcode falla al importar, se muestra
    el error real de importacion y NO se prueba con otro candidato:
    un fallback silencioso podria usar otra version de md2gcode sin
    avisar."""
    candidatos = list(_CANDIDATOS_MD2GCODE)
    extra = os.environ.get("MD2GCODE_DIR")
    if extra:
        candidatos.insert(0, Path(extra))
    for d in candidatos:
        if (d / "md2gcode.py").is_file() or (d / "md2gcode" / "__init__.py").is_file():
            sys.path.insert(0, str(d))
            try:
                import md2gcode  # noqa: PLC0415
            except ImportError as e:
                sys.path.pop(0)
                raise RuntimeError(
                    f"md2gcode en {d} fallo al importar (no se probo "
                    f"con otro candidato): {e}"
                ) from e
            return md2gcode, d
    raise RuntimeError(
        "no se encontro md2gcode (buscado como paquete en la raiz del "
        "repo, ~/workspace/md2gcode-modular y como archivo en "
        "~/workspace/md2gcode; con $MD2GCODE_DIR se puede apuntar a "
        "otra carpeta)"
    )


# enviar_gcode.py vive junto a este script; se importa sin ejecutar nada
# (tiene guarda if __name__ == "__main__").
sys.path.insert(0, str(Path(__file__).resolve().parent))
import enviar_gcode  # noqa: E402

from enviar_gcode import BROKER_DEF, Remitente, revisar_api, validar  # noqa: E402

import paho.mqtt.client as mqtt  # noqa: E402

FUENTES_VALIDAS = {
    "sans", "sans-medium", "script", "script-bold", "serif", "serif-italic",
    "gothic", "classic", "classic-bold", "mi-letra",
}

# Parametros del panel con sus defectos (diseno §2.2). Si el panel no
# devuelve alguno, se usa el defecto; los overrides de CLI mandan sobre
# el panel.
DEFECTOS = {
    "font": "sans", "orientation": "portrait",
    "cap_body": 9.0, "cap_h1": 9.0, "cap_h2": 7.5, "cap_h3": 6.0,
    "cap_list": 5.0, "line_gap": 0.2,
    "margin_l": 0.0, "margin_r": 0.0, "margin_t": 0.0, "margin_b": 0.0,
    "merge_gap": 1.0, "jitter": False, "jitter_seed": None,
}

# Rangos numericos, identicos a los del sketch (esp32_plotter_bridge.ino,
# apiMd2gcodePost: caps 3-15, line_gap 0-1, margenes 0-30, merge_gap 0-5).
RANGOS_NUM = {
    "cap_body": (3.0, 15.0), "cap_h1": (3.0, 15.0),
    "cap_h2": (3.0, 15.0), "cap_h3": (3.0, 15.0),
    "cap_list": (3.0, 15.0), "line_gap": (0.0, 1.0),
    "margin_l": (0.0, 30.0), "margin_r": (0.0, 30.0),
    "margin_t": (0.0, 30.0), "margin_b": (0.0, 30.0),
    "merge_gap": (0.0, 5.0),
}
JITTER_SEED_MAX = 2147483647  # 2^31 - 1, como en el sketch.


def _es_numero(v):
    """Numero JSON valido: int/float, pero nunca bool (en Python bool es
    subclase de int y JSON true/false no son numeros)."""
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def validar_parametros(params):
    """Valida los 15 parametros (diseno §2.2, mismos rangos que el sketch).
    Se aplica a lo recibido por HTTP y a los overrides de CLI, ANTES de
    renderizar. Rechaza NaN/Inf, booleanos donde van numeros y valores
    fuera de rango, con ValueError que dice el nombre del campo.
    Devuelve el mismo dict, con jitter_seed normalizado a int si venia
    como float entero (7.0 -> 7)."""
    font = params.get("font")
    if font not in FUENTES_VALIDAS:
        raise ValueError(f"parametro invalido: font={font!r} no esta en la "
                         f"lista cerrada: {sorted(FUENTES_VALIDAS)}")
    orient = params.get("orientation")
    if orient not in ("portrait", "landscape"):
        raise ValueError(
            f"parametro invalido: orientation={orient!r} "
            "(debe ser 'portrait' o 'landscape')")
    for clave, (lo, hi) in RANGOS_NUM.items():
        v = params.get(clave)
        if not _es_numero(v):
            raise ValueError(
                f"parametro invalido: {clave}={v!r} debe ser un numero")
        if not math.isfinite(v):
            raise ValueError(
                f"parametro invalido: {clave}={v!r} no es finito (NaN/Inf)")
        if not lo <= v <= hi:
            raise ValueError(
                f"parametro invalido: {clave}={v} fuera de rango {lo}..{hi}")
    jitter = params.get("jitter")
    if not isinstance(jitter, bool):
        raise ValueError(
            f"parametro invalido: jitter={jitter!r} debe ser true/false")
    semilla = params.get("jitter_seed")
    if semilla is not None:
        if isinstance(semilla, bool):
            raise ValueError(
                "parametro invalido: jitter_seed debe ser un entero o null")
        if isinstance(semilla, float):
            if not math.isfinite(semilla) or semilla != int(semilla):
                raise ValueError(
                    f"parametro invalido: jitter_seed={semilla!r} debe ser "
                    "un entero o null")
            semilla = int(semilla)
        if not isinstance(semilla, int):
            raise ValueError(
                f"parametro invalido: jitter_seed={semilla!r} debe ser un "
                "entero o null")
        if not 0 <= semilla <= JITTER_SEED_MAX:
            raise ValueError(
                f"parametro invalido: jitter_seed={semilla} fuera de rango "
                f"0..{JITTER_SEED_MAX}")
        params["jitter_seed"] = semilla
    return params


def fnv1a32_texto(texto):
    """FNV-1a de 32 bits, MISMO algoritmo que el sketch (fnv1a32 en
    esp32_plotter_bridge.ino): base 2166136261 (0x811c9dc5), primo
    16777619 (0x01000193), sobre los bytes UTF-8 del texto, en hex
    minusculo de 8 digitos ("%08x")."""
    h = 2166136261
    for b in texto.encode("utf-8"):
        h ^= b
        h = (h * 16777619) & 0xFFFFFFFF
    return f"{h:08x}"


def verificar_texto_panel(params):
    """Resuelve y verifica el texto del panel (--texto-del-panel).
    Devuelve el texto. Falla con error claro si el panel no entrego el
    texto (lo omite cuando no cabe en la respuesta), si esta vacio, o
    si la longitud UTF-8 o el FNV-1a no coinciden con texto_bytes /
    texto_sha del panel."""
    texto = params.get("texto_panel")
    if texto is None:
        raise RuntimeError(
            "--texto-del-panel no se puede usar: el panel no entrego el "
            "texto en /api/md2gcode (no cabe en la respuesta); usa "
            "--md archivo.md")
    if texto == "":
        raise RuntimeError("no hay texto guardado en el panel")
    n_bytes = len(texto.encode("utf-8"))
    esperado_bytes = params.get("texto_bytes")
    if esperado_bytes is not None and n_bytes != esperado_bytes:
        raise RuntimeError(
            f"el texto del panel no coincide: longitud UTF-8 {n_bytes} "
            f"bytes, el panel dice texto_bytes={esperado_bytes}")
    sha = fnv1a32_texto(texto)
    esperado_sha = params.get("texto_sha")
    if esperado_sha is not None and sha != str(esperado_sha).lower():
        raise RuntimeError(
            f"el texto del panel no coincide: FNV-1a {sha}, el panel dice "
            f"texto_sha={esperado_sha} (texto alterado o corrupto)")
    return texto


class _SinRedireccion(urllib.request.HTTPRedirectHandler):
    """Rechaza cualquier redireccion HTTP (3xx): urllib reenvia las
    cabeceras, incluida X-Api-Token, al destino de la redireccion,
    que podria ser otro host. Ante un 3xx se lanza HTTPError con el
    codigo y no se sigue la redireccion ni se reenvia el token."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            newurl, code,
            f"el panel redirigio (HTTP {code}) a {newurl}; no se sigue "
            "la redireccion para no reenviar el token X-Api-Token",
            headers, fp)


def leer_parametros_panel(api_url, token):
    """GET {api-url}/api/md2gcode con X-Api-Token. Devuelve el dict md2gcode.
    No sigue redirecciones (ver _SinRedireccion)."""
    url = api_url.rstrip("/") + "/api/md2gcode"
    req = urllib.request.Request(url, headers={"X-Api-Token": token})
    # Opener propio con el redirect handler que rechaza 3xx; el opener
    # por defecto de urlopen los seguiria reenviando el token.
    opener = urllib.request.build_opener(_SinRedireccion())
    try:
        with opener.open(req, timeout=10) as r:
            cuerpo = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise RuntimeError("/api/md2gcode devolvio HTTP 401 (revisa el token del panel)")
        if e.code == 409:
            raise RuntimeError("/api/md2gcode devolvio HTTP 409 (hay un trabajo en curso)")
        detalle = f": {e.msg}" if e.msg else ""
        raise RuntimeError(f"/api/md2gcode devolvio HTTP {e.code}{detalle}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"leer panel: no se pudo conectar a {api_url}: {e.reason}")
    try:
        resp = json.loads(cuerpo.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise RuntimeError(f"leer panel: el panel devolvio una respuesta no JSON en /api/md2gcode: {e}")
    if not isinstance(resp, dict):
        raise RuntimeError("leer panel: /api/md2gcode devolvio un JSON que no es un objeto")
    params = resp.get("md2gcode") or {}
    # Defectos para lo que el panel no devuelva; el resto se valida abajo.
    out = dict(DEFECTOS)
    out.update({k: v for k, v in params.items() if k in DEFECTOS})
    out["texto_panel"] = params.get("texto")
    out["texto_bytes"] = params.get("texto_bytes")
    out["texto_sha"] = params.get("texto_sha")
    return out


def comprobar_fuente_mi_letra(md2gcode_dir):
    """Si font es mi-letra, el JSON debe existir junto a md2gcode.py (o junto
    al paquete md2gcode/) o en el directorio actual (es lo que busca el
    motor). Si no, error claro antes de renderizar."""
    for c in (Path(md2gcode_dir) / "mi_letra.json",
              Path(md2gcode_dir) / "md2gcode" / "mi_letra.json",
              Path.cwd() / "mi_letra.json"):
        if c.is_file():
            return c
    raise RuntimeError(
        "font es 'mi-letra' pero no se encontro mi_letra.json junto a "
        f"md2gcode ({md2gcode_dir}) ni en la carpeta actual ({Path.cwd()})"
    )


def render_con_parametros(md2gcode, texto_md, params, salida_dir, nombre_base):
    """Aplica los setters del diseno §4.2 paso 4 y llama a convert() con
    output_format gcode. Devuelve la lista de .gcode generados."""
    md2gcode.set_page_margins(
        params["margin_l"], params["margin_r"],
        params["margin_t"], params["margin_b"],
    )
    md2gcode.set_cap_heights({
        "body": params["cap_body"], "h1": params["cap_h1"],
        "h2": params["cap_h2"], "h3": params["cap_h3"],
        "list": params["cap_list"],
    })
    md2gcode.set_line_gap_ratio(params["line_gap"])
    jitter_cfg = md2gcode.HumanJitterConfig(
        enabled=bool(params["jitter"]),
        seed=params["jitter_seed"],
    )
    salida_dir.mkdir(parents=True, exist_ok=True)
    # convert() toma una ruta .md: el texto resuelto se escribe a un
    # archivo temporal con nombre UNICO dentro de salida_dir (nunca
    # salida_dir/{nombre_base}.md, que podia sobrescribir y borrar el
    # Markdown original del usuario).
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8",
                                     suffix=".md", dir=str(salida_dir),
                                     prefix=f"{nombre_base}-",
                                     delete=False) as f:
        f.write(texto_md)
        tmp_md = Path(f.name)
    try:
        kwargs = dict(
            font_key=params["font"],
            output_dir=str(salida_dir.resolve()),
            merge_gap=params["merge_gap"],
            orientation=params["orientation"],
            human_jitter=jitter_cfg,
            output_format="gcode",
        )
        # B6: modo estricto de fuente para trabajos del panel (la fuente
        # viene explicita del panel; si no cargo, no se debe enviar
        # G-code con otra fuente). El motor lo anade en paralelo: si
        # convert() aun no acepta strict_font, se llama sin el y se
        # avisa; si lo acepta, se usa.
        try:
            acepta_strict = "strict_font" in inspect.signature(
                md2gcode.convert).parameters
        except (TypeError, ValueError):
            acepta_strict = False
        if acepta_strict:
            kwargs["strict_font"] = True
        else:
            print("AVISO: el motor md2gcode no acepta strict_font (version "
                  "sin modo estricto); si la fuente pedida no carga, el "
                  "motor puede caer a otra fuente sin avisar")
        producidos = md2gcode.convert(str(tmp_md), **kwargs)
    finally:
        try:
            tmp_md.unlink()
        except OSError:
            pass
    return [Path(p) for p in producidos]


# Trabajo que se esta enviando en este momento (broker, job), o None.
# Lo pone enviar_paginas antes de Remitente.enviar() y lo quita al
# terminar (o al abortar): el handler de KeyboardInterrupt de main lo
# usa para abortar el trabajo en curso antes de salir.
_JOB_EN_CURSO = None


def abortar_job(broker, job, timeout=10):
    """Publica ABORT|job y espera la confirmacion de publicacion
    (wait_for_publish con timeout). Lanza RuntimeError si no hay
    conexion MQTT o la publicacion no se confirma: el error se
    reporta, no se traga en silencio. Quien lo llama decide si ese
    fallo tapa o no el error original (ver _abortar_sin_fallo)."""
    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    try:
        c.connect(broker, 1883, 10)
    except Exception as e:
        raise RuntimeError(
            f"no se pudo abortar {job}: sin conexion MQTT con {broker}: {e}"
        ) from e
    c.loop_start()
    try:
        info = c.publish(enviar_gcode.TOPICO_GCODE, f"ABORT|{job}", qos=1)
        # paho devuelve MQTTMessageInfo; un cliente falso (pruebas) puede
        # devolver None: en ese caso no hay confirmacion que esperar.
        if info is not None and hasattr(info, "wait_for_publish"):
            try:
                confirmado = info.wait_for_publish(timeout=timeout)
            except Exception as e:
                raise RuntimeError(
                    f"no se pudo abortar {job}: {e}") from e
            if not confirmado:
                raise RuntimeError(
                    f"no se pudo abortar {job}: timeout esperando la "
                    f"confirmacion de ABORT ({timeout} s)")
            if getattr(info, "rc", mqtt.MQTT_ERR_SUCCESS) != mqtt.MQTT_ERR_SUCCESS:
                raise RuntimeError(
                    f"no se pudo abortar {job}: publish devolvio "
                    f"rc={info.rc}")
    finally:
        try:
            c.loop_stop()
        except Exception:
            pass
        try:
            c.disconnect()
        except Exception:
            pass


def _abortar_sin_fallo(broker, job):
    """abortar_job como mejor esfuerzo: si el ABORT falla, avisa por
    stderr pero no lanza nada (el llamador ya tiene un error o una
    interrupcion que reportar)."""
    try:
        abortar_job(broker, job)
    except RuntimeError as e:
        print(f"AVISO: {e}", file=sys.stderr)


def enviar_paginas(archivos, broker, job_base, api_url, token, sin_pausa):
    """Valida cada .gcode y lo envia como un job distinto ({job}-p001...),
    con pausa de cambio de hoja entre paginas salvo --sin-pausa.
    Antes de CADA pagina se re-chequea la API (409 si hay un trabajo en
    curso): si el puente esta ocupado, se aborta antes de enviar esa
    pagina, sin tocar las ya enviadas."""
    total_lineas = 0
    for i, arch in enumerate(archivos, 1):
        job = f"{job_base}-p{i:03d}"
        try:
            lineas = validar(arch.read_text(encoding="utf-8").splitlines())
        except (OSError, ValueError) as e:
            raise RuntimeError(
                f"validar pagina {i}: no se pudo validar {arch.name}: {e}")
        if i > 1 and not sin_pausa:
            input(f"Pagina {i}/{len(archivos)}: cambia la hoja y pulsa Enter "
                  f"(job {job})...")
        try:
            revisar_api(api_url, token)
        except RuntimeError as e:
            raise RuntimeError(
                f"pagina {i}/{len(archivos)}: no se envia (revisar API): {e}")
        print(f"Enviando pagina {i}/{len(archivos)}: {arch.name} "
              f"({len(lineas)} lineas, job {job})")
        global _JOB_EN_CURSO
        _JOB_EN_CURSO = (broker, job)
        try:
            Remitente(broker, job).enviar(lineas)
        except KeyboardInterrupt:
            # Ctrl+C a mitad del envio: abortar el trabajo en curso
            # antes de salir, o seguiria trazando en el plotter.
            _JOB_EN_CURSO = None
            _abortar_sin_fallo(broker, job)
            raise
        except Exception as e:
            _JOB_EN_CURSO = None
            _abortar_sin_fallo(broker, job)
            raise RuntimeError(
                f"enviar pagina {i}: fallo el job {job}: {e}")
        _JOB_EN_CURSO = None
        total_lineas += len(lineas)
    return total_lineas


def _float_en_rango(lo, hi, nombre):
    """type de argparse: float dentro de [lo, hi]; fuera de rango falla
    con error de argparse (codigo 2) antes de renderizar."""
    def convertir(s):
        try:
            v = float(s)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{nombre} debe ser un numero")
        if not math.isfinite(v) or not lo <= v <= hi:
            raise argparse.ArgumentTypeError(
                f"{nombre} debe estar entre {lo} y {hi} (llego {s})")
        return v
    return convertir


def _jitter_seed_cli(s):
    """type de argparse: entero 0..2147483647."""
    try:
        v = int(s)
    except ValueError:
        raise argparse.ArgumentTypeError("--jitter-seed debe ser un entero")
    if not 0 <= v <= JITTER_SEED_MAX:
        raise argparse.ArgumentTypeError(
            f"--jitter-seed debe estar entre 0 y {JITTER_SEED_MAX}")
    return v


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Renderiza Markdown con md2gcode y lo envia al plotter "
                    "ESP32/GRBL usando los parametros del panel.",
        epilog="Token: usa la variable de entorno PLOTTER_TOKEN (recomendado); "
               "--api-token queda visible en ps y en el historial de shell. "
               "Cada pagina se envia como un trabajo independiente "
               "({job}-p001...): si una pagina falla, las anteriores ya "
               "pueden estar trazadas y ABORT no las revierte. md2gcode se "
               "busca en $MD2GCODE_DIR, ~/workspace/md2gcode-modular y "
               "~/workspace/md2gcode (nunca en el directorio actual); si el "
               "primer candidato falla al importar, se muestra el error y "
               "no se prueba con otro.")
    ap.add_argument("--md", default=None, help="archivo .md local con el texto")
    ap.add_argument("--texto-del-panel", action="store_true",
                    help="usa el texto corto guardado en el panel en vez del .md")
    ap.add_argument("--api-url", default="http://plotter-esp32.local",
                    help="base del panel (defecto: http://plotter-esp32.local)")
    ap.add_argument("--api-token", default=None,
                    help="token del panel (X-Api-Token). Se recomienda "
                         "PLOTTER_TOKEN: --api-token queda visible en ps y "
                         "en el historial de shell")
    ap.add_argument("--broker", default=BROKER_DEF)
    ap.add_argument("--job", default=None, help="id base del trabajo")
    ap.add_argument("--salida-dir", default="./gcode",
                    help="carpeta donde se escriben los .gcode")
    ap.add_argument("--no-enviar", action="store_true",
                    help="solo genera el G-code, no lo manda al plotter")
    ap.add_argument("--sin-pausa", action="store_true",
                    help="no pedir cambio de hoja entre paginas")
    # Overrides locales (mandan sobre los valores del panel). Los rangos
    # son los del sketch; fuera de rango argparse falla antes de renderizar.
    ap.add_argument("--font", default=None, choices=sorted(FUENTES_VALIDAS))
    ap.add_argument("--orientation", default=None,
                    choices=["portrait", "landscape"])
    ap.add_argument("--merge-gap", type=_float_en_rango(0.0, 5.0, "--merge-gap"),
                    default=None)
    ap.add_argument("--line-gap", type=_float_en_rango(0.0, 1.0, "--line-gap"),
                    default=None)
    ap.add_argument("--cap-body", type=_float_en_rango(3.0, 15.0, "--cap-body"),
                    default=None)
    ap.add_argument("--cap-h1", type=_float_en_rango(3.0, 15.0, "--cap-h1"),
                    default=None)
    ap.add_argument("--cap-h2", type=_float_en_rango(3.0, 15.0, "--cap-h2"),
                    default=None)
    ap.add_argument("--cap-h3", type=_float_en_rango(3.0, 15.0, "--cap-h3"),
                    default=None)
    ap.add_argument("--cap-list", type=_float_en_rango(3.0, 15.0, "--cap-list"),
                    default=None)
    ap.add_argument("--margin-l", type=_float_en_rango(0.0, 30.0, "--margin-l"),
                    default=None)
    ap.add_argument("--margin-r", type=_float_en_rango(0.0, 30.0, "--margin-r"),
                    default=None)
    ap.add_argument("--margin-t", type=_float_en_rango(0.0, 30.0, "--margin-t"),
                    default=None)
    ap.add_argument("--margin-b", type=_float_en_rango(0.0, 30.0, "--margin-b"),
                    default=None)
    ap.add_argument("--jitter", action="store_true", default=None)
    ap.add_argument("--no-jitter", action="store_true")
    ap.add_argument("--jitter-seed", type=_jitter_seed_cli, default=None)
    args = ap.parse_args(argv)

    token = args.api_token or os.environ.get("PLOTTER_TOKEN") or ""
    if not token:
        print("ERROR: falta el token del panel (variable PLOTTER_TOKEN, "
              "recomendado, o --api-token)", file=sys.stderr)
        return 2
    if bool(args.md) == bool(args.texto_del_panel):
        print("ERROR: pasa --md archivo.md o --texto-del-panel (uno solo)",
              file=sys.stderr)
        return 2

    try:
        # 1. Parametros del panel.
        params = leer_parametros_panel(args.api_url, token)
        # Overrides locales.
        for cli, clave in [
            (args.font, "font"), (args.orientation, "orientation"),
            (args.merge_gap, "merge_gap"), (args.line_gap, "line_gap"),
            (args.cap_body, "cap_body"), (args.cap_h1, "cap_h1"),
            (args.cap_h2, "cap_h2"), (args.cap_h3, "cap_h3"),
            (args.cap_list, "cap_list"), (args.margin_l, "margin_l"),
            (args.margin_r, "margin_r"), (args.margin_t, "margin_t"),
            (args.margin_b, "margin_b"), (args.jitter_seed, "jitter_seed"),
        ]:
            if cli is not None:
                params[clave] = cli
        if args.jitter:
            params["jitter"] = True
        if args.no_jitter:
            params["jitter"] = False
        # Validar los 15 parametros (panel + overrides CLI) ANTES de
        # renderizar; ValueError dice el nombre del campo.
        try:
            validar_parametros(params)
        except ValueError as e:
            raise ValueError(f"validar parametros: {e}")
        print(f"Parametros del panel: font={params['font']} "
              f"orientacion={params['orientation']} "
              f"cap_body={params['cap_body']} cap_h1={params['cap_h1']} "
              f"cap_h2={params['cap_h2']} cap_h3={params['cap_h3']} "
              f"cap_list={params['cap_list']} line_gap={params['line_gap']} "
              f"margenes=({params['margin_l']},{params['margin_r']},"
              f"{params['margin_t']},{params['margin_b']}) "
              f"merge_gap={params['merge_gap']} jitter={params['jitter']} "
              f"jitter_seed={params['jitter_seed']} "
              f"texto_sha={params.get('texto_sha')}")
        # 2. Resolver el texto (uno u otro, nunca mezclados).
        md2gcode, md2gcode_dir = _importar_md2gcode()
        if args.texto_del_panel:
            try:
                texto = verificar_texto_panel(params)
            except RuntimeError as e:
                raise RuntimeError(f"leer texto del panel: {e}")
            nombre_base = "panel"
        else:
            ruta_md = Path(args.md)
            if not ruta_md.is_file():
                print(f"ERROR: no existe el archivo: {ruta_md}", file=sys.stderr)
                return 2
            texto = ruta_md.read_text(encoding="utf-8")
            nombre_base = ruta_md.stem
        # 3. Fuente mi-letra: comprobar que el JSON existe antes de renderizar.
        if params["font"] == "mi-letra":
            donde = comprobar_fuente_mi_letra(md2gcode_dir)
            print(f"Fuente mi-letra: {donde}")
        # 4. Renderizar.
        salida_dir = Path(args.salida_dir)
        try:
            archivos = render_con_parametros(
                md2gcode, texto, params, salida_dir, nombre_base)
        except (RuntimeError, ValueError, OSError) as e:
            raise RuntimeError(f"renderizar: {e}")
        print(f"Render: {len(archivos)} pagina(s): "
              + ", ".join(a.name for a in archivos))
        # 5. Validar cada .gcode (limpiar/validar de enviar_gcode.py).
        for arch in archivos:
            try:
                n = len(validar(arch.read_text(encoding="utf-8").splitlines()))
            except (OSError, ValueError) as e:
                raise RuntimeError(f"validar {arch.name}: {e}")
            print(f"Validado: {arch.name} ({n} lineas)")
        if args.no_enviar:
            print("Modo --no-enviar: G-code generado, no se envia nada.")
            return 0
        # 6. Comprobar el puente antes de enviar (ademas, enviar_paginas
        # re-chequea la API antes de CADA pagina).
        try:
            revisar_api(args.api_url, token)
        except RuntimeError as e:
            raise RuntimeError(f"revisar API antes de enviar: {e}")
        # 7. Enviar pagina por pagina como jobs distintos.
        job_base = args.job or f"md2gcode-{uuid.uuid4().hex[:8]}"
        total = enviar_paginas(archivos, args.broker, job_base,
                               args.api_url, token, args.sin_pausa)
        print(f"Fin: {len(archivos)} pagina(s), {total} lineas, "
              f"jobs {job_base}-p001..p{len(archivos):03d}.")
        return 0
    except KeyboardInterrupt:
        # Ctrl+C: si hay un trabajo enviandose, abortarlo antes de
        # salir (enviar_paginas ya aborto y limpio _JOB_EN_CURSO si la
        # interrupcion fue durante el envio; aqui queda el caso de
        # interrumpir en otra fase, p. ej. renderizando).
        if _JOB_EN_CURSO is not None:
            broker_kb, job_kb = _JOB_EN_CURSO
            try:
                abortar_job(broker_kb, job_kb)
                print(f"Interrumpido (Ctrl+C): trabajo {job_kb} abortado.",
                      file=sys.stderr)
            except RuntimeError as e:
                print(f"Interrumpido (Ctrl+C): AVISO {e}", file=sys.stderr)
        else:
            print("Interrumpido por el usuario (Ctrl+C).", file=sys.stderr)
        return 130
    except (RuntimeError, ValueError, OSError, TimeoutError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        # Errores no esperados (p. ej. MQTT): sin traceback, con el tipo.
        print(f"ERROR inesperado ({type(e).__name__}): {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
