#!/usr/bin/env python3
"""probar_puente.py - pruebas del puente md2gcode sin hardware ni red real.

Un solo comando:
    ~/workspace/.venvs/glyphs/bin/python pruebas/probar_puente.py

Pruebas:
  1. Puente con mock del panel + .md local, fuente sans, --no-enviar:
     lee los parametros del mock, renderiza y genera .gcode valido.
  2. Puente con --texto-del-panel (texto del mock), --no-enviar.
  3. Puente con font mi-letra y la fuente SINTETICA
     (md2gcode-glyphs/ejemplo/mi_letra_ejemplo.json, copiada como
     mi_letra.json a un directorio temporal junto a una COPIA de
     md2gcode.py; la fuente real del usuario NO se toca ni se usa: el motor
     busca mi_letra.json junto a md2gcode.py, asi que el temporal
     aislado es obligatorio). En un clon limpio, sin el original, el
     motor aislado se arma con el paquete modular del repo
     (md2gcode/) y la fixture pruebas/mi_letra_ejemplo.json.
  4. Validacion del panel (reglas del diseno §2, espejadas por el mock):
     401 sin token, 400 cap_body fuera de rango, 400 texto > 1024 bytes,
     400 font invalida, POST valido 200 y GET que lo refleja.
  5. Envio MQTT simulado (FakeClient en vez de red): el puente completo
     con --sin-pausa manda START/LINE/END por el protocolo v2 y recibe
     inicio:/ok:/fin:. NINGUNA peticion sale a test.mosquitto.org ni a
     ninguna ESP: todo es localhost + MQTT falso en memoria.
  6. Re-chequeo de 409 antes de CADA pagina (N5): con Remitente y
     revisar_api falsos en memoria, si la 2a pagina encuentra trabajo
     en curso solo se envia la 1a; si todo esta libre, se re-chequea
     una vez por pagina.
  7. Verificacion de texto_sha/texto_bytes (M6): FNV-1a del puente
     coincide con el del mock (mismo algoritmo que el sketch), el
     texto alterado se detecta, y si el panel omite el texto el puente
     falla con error claro en vez de seguir con texto vacio.
  8. validar_parametros (A3): rechaza valores fuera de rango, NaN/Inf
     y booleanos donde van numeros, con el nombre del campo.
  9. Overrides CLI con rango (B12): --cap-body 100 y --jitter-seed -1
     fallan en argparse antes de renderizar.
 10. Importar md2gcode (Claude §6 hallazgo 14): el primer candidato
     valido se usa; si falla al importar, se muestra el error real y
     no hay fallback silencioso; el directorio actual no es candidato.
 11. Redirecciones (Bajo): GET /api/md2gcode que responde 302 no se
     sigue y el token no se reenvia al destino.
 12. abortar_job (Claude §6 hallazgo 13): publica ABORT con
     loop_start() y wait_for_publish(); si no se confirma o no hay
     conexion, lanza RuntimeError en vez de tragarlo.
 13. Ctrl+C (hallazgo 13): KeyboardInterrupt durante el envio llama a
     abortar_job y se propaga; main devuelve 130 sin trabajo en curso;
     si el ABORT falla, no tapa el error original del envio.
 1e. Temporal con nombre unico (A2): un apunte.md existente en
     salida_dir sobrevive intacto a la ejecucion del puente.

Lo que NO se prueba aqui (sin hardware): el sketch real en la ESP32
(solo se verifica que compila), NVS, WiFi/MQTT reales ni GRBL.
"""
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from contextlib import redirect_stderr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
PUENTE = RAIZ / "md2gcode_puente.py"
MOCK = Path(__file__).resolve().parent / "mock_panel.py"
PYTHON = sys.executable
TOKEN = "token-de-prueba"
PUERTO = 8765
BASE = f"http://127.0.0.1:{PUERTO}"


def _motor_modular():
    """(paquete_md2gcode, fuente_ejemplo) del paquete modular.

    Busca primero en la raiz del repo (junto a md2gcode-panel/) y luego
    en el espacio de trabajo (md2gcode-modular/). Devuelve (None, None)
    si no lo encuentra."""
    for base in (RAIZ.parent, Path.home() / "workspace"):
        for raiz in (base, base / "md2gcode-modular"):
            pkg = raiz / "md2gcode"
            fix = raiz / "pruebas" / "mi_letra_ejemplo.json"
            if (pkg / "__init__.py").is_file() and fix.is_file():
                return pkg, fix
    return None, None

FALLOS = []


def check(nombre, ok, detalle=""):
    print(f"[{'OK ' if ok else 'FALLO'}] {nombre}" + (f" - {detalle}" if detalle else ""))
    if not ok:
        FALLOS.append(nombre)


def http(metodo, ruta, token=TOKEN, datos=None):
    url = BASE + ruta
    cuerpo = json.dumps(datos).encode() if datos is not None else None
    headers = {"Content-Type": "application/json"}
    if token is not None:
        headers["X-Api-Token"] = token
    req = urllib.request.Request(url, data=cuerpo, headers=headers, method=metodo)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except Exception:
            return e.code, {}
    except Exception as e:
        return 0, {"error": str(e)}


def esperar_mock(proc, timeout=20):
    fin = time.time() + timeout
    while time.time() < fin:
        if proc.poll() is not None:
            return False
        try:
            with urllib.request.urlopen(BASE + "/api/status", timeout=2) as r:
                if r.status == 401:
                    return True
        except urllib.error.HTTPError as e:
            if e.code == 401:
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def correr_puente(args, cwd=None, env_extra=None):
    env = dict(os.environ)
    env.pop("PLOTTER_TOKEN", None)
    if env_extra:
        env.update(env_extra)
    p = subprocess.run(
        [PYTHON, str(PUENTE)] + args, cwd=cwd or str(RAIZ),
        env=env, capture_output=True, text=True, timeout=180)
    return p


def main():
    tmp = Path(tempfile.mkdtemp(prefix="prueba-puente-"))
    print(f"Directorio temporal: {tmp}")
    mock = subprocess.Popen(
        [PYTHON, str(MOCK), "--puerto", str(PUERTO), "--font", "sans",
         "--texto", "# Nota del panel\nTexto *corto* del panel."],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if not esperar_mock(mock):
            print("FALLO: el mock no arranco")
            return 1
        print("Mock del panel en marcha.")

        # --- Prueba 4 primero: validacion del panel (mock) ---
        cod, _ = http("GET", "/api/md2gcode", token=None)
        check("4a. GET sin token -> 401", cod == 401, f"HTTP {cod}")
        cod, r = http("GET", "/api/md2gcode")
        check("4b. GET con token -> 200 y font sans",
              cod == 200 and r["md2gcode"]["font"] == "sans", f"HTTP {cod}")
        cod, r = http("POST", "/api/md2gcode", datos={"cap_body": 99})
        check("4c. POST cap_body=99 -> 400 con el campo",
              cod == 400 and r.get("error") == "parametro invalido: cap_body",
              f"HTTP {cod} {r}")
        cod, r = http("POST", "/api/md2gcode", datos={"texto": "x" * 1025})
        check("4d. POST texto 1025 bytes -> 400 texto demasiado largo",
              cod == 400 and "1024" in r.get("error", ""), f"HTTP {cod} {r}")
        cod, r = http("POST", "/api/md2gcode", datos={"font": "wingdings"})
        check("4e. POST font invalida -> 400 font",
              cod == 400 and r.get("error") == "parametro invalido: font",
              f"HTTP {cod} {r}")
        cod, r = http("POST", "/api/md2gcode",
                      datos={"font": "sans", "cap_body": 8.0, "jitter_seed": 7})
        check("4f. POST valido -> 200 y refleja lo guardado",
              cod == 200 and r["md2gcode"]["cap_body"] == 8.0
              and r["md2gcode"]["jitter_seed"] == 7, f"HTTP {cod} {r}")
        cod, r = http("GET", "/api/md2gcode")
        check("4g. GET refleja el POST (cap_body 8.0, seed 7)",
              cod == 200 and r["md2gcode"]["cap_body"] == 8.0
              and r["md2gcode"]["jitter_seed"] == 7, f"HTTP {cod}")
        # Dejar el mock en sans / valores por defecto para las pruebas 1-2.
        http("POST", "/api/md2gcode",
             datos={"cap_body": 9.0, "jitter_seed": None, "font": "sans"})

        # --- Prueba 1: .md local, sans, --no-enviar ---
        md1 = tmp / "apunte.md"
        md1.write_text("# Prueba de panel\nHola *mundo*.\n\n- uno\n- dos\n",
                       encoding="utf-8")
        out1 = tmp / "gcode1"
        # 1e (A2): un apunte.md existente en salida_dir debe sobrevivir.
        out1.mkdir(parents=True, exist_ok=True)
        centinela = out1 / "apunte.md"
        centinela.write_text("ORIGINAL DEL USUARIO - NO BORRAR\n",
                             encoding="utf-8")
        p = correr_puente(["--md", str(md1), "--api-url", BASE,
                           "--api-token", TOKEN, "--salida-dir", str(out1),
                           "--no-enviar"])
        gcode1 = sorted(out1.glob("*.gcode"))
        ok1 = p.returncode == 0 and len(gcode1) == 1
        detalle1 = f"rc={p.returncode} archivos={[g.name for g in gcode1]}"
        if not ok1:
            detalle1 += f"\n{p.stdout}\n{p.stderr}"
        check("1. Puente .md local + sans + --no-enviar genera 1 .gcode",
              ok1, detalle1)
        if gcode1:
            sys.path.insert(0, str(RAIZ))
            from enviar_gcode import validar  # noqa: PLC0415
            try:
                lineas = validar(gcode1[0].read_text().splitlines())
                texto_g = gcode1[0].read_text()
                check("1b. validar() acepta el .gcode generado",
                      len(lineas) > 10, f"{len(lineas)} lineas")
                check("1c. el .gcode trae movimientos G1 y pluma Z",
                      "G1" in texto_g and "Z0" in texto_g,
                      f"{len(texto_g)} bytes")
            except Exception as e:
                check("1b. validar() acepta el .gcode generado", False, str(e))
        check("1d. el token no aparece en la salida del puente",
              TOKEN not in p.stdout and TOKEN not in p.stderr)
        ok1e = centinela.is_file() and centinela.read_text(
            encoding="utf-8") == "ORIGINAL DEL USUARIO - NO BORRAR\n"
        check("1e. el temporal no sobrescribe ni borra un apunte.md "
              "existente en salida_dir", ok1e,
              "" if ok1e else "el centinela cambio o desaparecio")

        # --- Prueba 2: --texto-del-panel ---
        out2 = tmp / "gcode2"
        p = correr_puente(["--texto-del-panel", "--api-url", BASE,
                           "--api-token", TOKEN, "--salida-dir", str(out2),
                           "--no-enviar"])
        gcode2 = sorted(out2.glob("*.gcode"))
        check("2. Puente --texto-del-panel genera .gcode",
              p.returncode == 0 and len(gcode2) == 1,
              f"rc={p.returncode} archivos={[g.name for g in gcode2]}"
              + ("" if p.returncode == 0 else f"\n{p.stdout}\n{p.stderr}"))

        # --- Prueba 3: mi-letra con fuente SINTETICA, motor aislado ---
        aislado = tmp / "motor-sintetico"
        aislado.mkdir()
        orig = Path.home() / "workspace" / "md2gcode" / "md2gcode.py"
        orig_fuente = (Path.home() / "workspace" / "md2gcode-glyphs"
                       / "ejemplo" / "mi_letra_ejemplo.json")
        if orig.is_file() and orig_fuente.is_file():
            shutil.copy(orig, aislado / "md2gcode.py")
            shutil.copy(orig_fuente, aislado / "mi_letra.json")
        else:
            # En un clon limpio no existe el original: motor aislado con
            # el paquete modular del repo + la fixture sintetica.
            pkg, fix = _motor_modular()
            if pkg is None:
                raise RuntimeError(
                    "prueba 3: no hay motor aislado (ni md2gcode.py "
                    "original ni paquete modular con fixture)")
            shutil.copytree(pkg, aislado / "md2gcode")
            shutil.copy(fix, aislado / "mi_letra.json")
        mock_mi = subprocess.Popen(
            [PYTHON, str(MOCK), "--puerto", str(PUERTO + 1),
             "--font", "mi-letra", "--texto", ""],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            base_mi = f"http://127.0.0.1:{PUERTO + 1}"
            ok_mock = False
            for _ in range(40):
                try:
                    with urllib.request.urlopen(base_mi + "/api/status", timeout=2):
                        pass
                except urllib.error.HTTPError as e:
                    if e.code == 401:
                        ok_mock = True
                        break
                except Exception:
                    pass
                time.sleep(0.3)
            check("3a. mock mi-letra en marcha", ok_mock)
            md3 = tmp / "letra.md"
            md3.write_text("a b a.\n", encoding="utf-8")
            out3 = tmp / "gcode3"
            p = correr_puente(
                ["--md", str(md3), "--api-url", base_mi,
                 "--api-token", TOKEN, "--salida-dir", str(out3),
                 "--no-enviar"],
                cwd=str(aislado),
                env_extra={"MD2GCODE_DIR": str(aislado)})
            gcode3 = sorted(out3.glob("*.gcode"))
            check("3b. Puente mi-letra (sintetica) genera .gcode",
                  p.returncode == 0 and len(gcode3) == 1,
                  f"rc={p.returncode} archivos={[g.name for g in gcode3]}"
                  + ("" if p.returncode == 0 else f"\n{p.stdout}\n{p.stderr}"))
            check("3c. el motor uso la fuente sintetica (sin aviso de "
                  "mi_letra.json ausente)",
                  "No encuentro 'mi_letra.json'" not in p.stdout
                  and "No encuentro 'mi_letra.json'" not in p.stderr,
                  "aviso presente" if "No encuentro" in p.stdout + p.stderr else "")
            check("3d. la fuente real del usuario no se copio al temporal",
                  not (aislado / "mi_letra.json").read_text().count("usuario")
                  and len((aislado / "mi_letra.json").read_text()) < 5000,
                  f"{(aislado / 'mi_letra.json').stat().st_size} bytes "
                  "(sintetica: 3 glifos)")
            if gcode3 and gcode1:
                check("3e. el G-code mi-letra difiere del sans (otra fuente)",
                      gcode3[0].read_text() != gcode1[0].read_text())
        finally:
            mock_mi.terminate()

        # --- Prueba 5: envio MQTT simulado (sin red) ---
        out5 = tmp / "gcode5"
        sim = RAIZ / "pruebas" / "simular_envio.py"
        p = subprocess.run(
            [PYTHON, str(sim), "--md", str(md1), "--api-url", BASE,
             "--api-token", TOKEN, "--salida-dir", str(out5),
             "--job", "prueba", "--sin-pausa"],
            cwd=str(RAIZ), capture_output=True, text=True, timeout=180,
            env={**os.environ, "PLOTTER_TOKEN": ""})
        check("5. Envio MQTT simulado: START/LINE/END + acks, fin OK",
              p.returncode == 0 and "SIMULACION OK" in p.stdout,
              f"rc={p.returncode}\n{p.stdout[-1500:]}\n{p.stderr[-500:]}")

        # --- Pruebas 6-9: unitarias en memoria (sin red ni hardware) ---
        sys.path.insert(0, str(RAIZ))
        import md2gcode_puente as puente  # noqa: PLC0415

        # --- Prueba 6: re-chequeo de 409 antes de CADA pagina (N5) ---
        g6 = tmp / "gcode6"
        g6.mkdir()
        p1 = g6 / "p1.gcode"
        p2 = g6 / "p2.gcode"
        p1.write_text("G1 X0 Y0\nG1 X1 Y1\n", encoding="utf-8")
        p2.write_text("G1 X2 Y2\nG1 X3 Y3\n", encoding="utf-8")
        enviados6 = []

        class FakeRemitente6:
            def __init__(self, broker, job):
                self.job = job

            def enviar(self, lineas):
                enviados6.append(self.job)

        orig_revisar = puente.revisar_api
        orig_remitente = puente.Remitente
        try:
            llamadas = {"n": 0}

            def revisar_2a_falla(url, token):
                llamadas["n"] += 1
                if llamadas["n"] >= 2:
                    raise RuntimeError("ya hay un trabajo activo: otro-job")

            puente.revisar_api = revisar_2a_falla
            puente.Remitente = FakeRemitente6
            try:
                puente.enviar_paginas([p1, p2], "mock", "job6",
                                      BASE, TOKEN, True)
                check("6a. trabajo en curso en la 2a pagina: aborta antes "
                      "de enviarla", False, "no lanzo error")
            except RuntimeError as e:
                check("6a. trabajo en curso en la 2a pagina: aborta antes "
                      "de enviarla",
                      enviados6 == ["job6-p001"] and llamadas["n"] == 2
                      and "pagina 2" in str(e),
                      f"enviados={enviados6} revisiones={llamadas['n']} "
                      f"error={e}")
            # 6b: sin trabajo en curso, se re-chequea una vez por pagina.
            enviados6.clear()
            llamadas["n"] = 0
            puente.revisar_api = lambda url, token: (
                llamadas.__setitem__("n", llamadas["n"] + 1))
            total6 = puente.enviar_paginas([p1, p2], "mock", "job6",
                                           BASE, TOKEN, True)
            check("6b. sin trabajo en curso: se envian las 2 paginas y se "
                  "re-chequea la API una vez por pagina",
                  enviados6 == ["job6-p001", "job6-p002"]
                  and llamadas["n"] == 2 and total6 == 4,
                  f"enviados={enviados6} revisiones={llamadas['n']}")
        finally:
            puente.revisar_api = orig_revisar
            puente.Remitente = orig_remitente

        # --- Prueba 7: verificacion de texto_sha/texto_bytes (M6) ---
        cod, r = http("GET", "/api/md2gcode")
        texto_mock = r["md2gcode"]["texto"]
        check("7a. FNV-1a del puente coincide con texto_sha del mock "
              "(mismo algoritmo que el sketch)",
              cod == 200
              and puente.fnv1a32_texto(texto_mock)
              == r["md2gcode"]["texto_sha"]
              and len(texto_mock.encode("utf-8"))
              == r["md2gcode"]["texto_bytes"]
              and puente.fnv1a32_texto("") == "811c9dc5",
              f"sha={r['md2gcode'].get('texto_sha')} "
              f"bytes={r['md2gcode'].get('texto_bytes')}")
        params7 = dict(puente.DEFECTOS)
        params7.update({"texto_panel": texto_mock,
                        "texto_bytes": len(texto_mock.encode("utf-8")),
                        "texto_sha": puente.fnv1a32_texto(texto_mock)})
        try:
            ok7 = puente.verificar_texto_panel(params7) == texto_mock
        except Exception as e:
            ok7 = False
            check("7b. texto correcto pasa la verificacion", False, str(e))
        else:
            check("7b. texto correcto pasa la verificacion", ok7)
        params7b = dict(params7)
        # Alteracion con la MISMA longitud (corto -> largo) para que la
        # comprobacion de texto_bytes pase y sea texto_sha quien la detecte.
        params7b["texto_panel"] = texto_mock.replace("corto", "largo")
        try:
            puente.verificar_texto_panel(params7b)
            check("7c. texto alterado se detecta por texto_sha", False,
                  "no lanzo error")
        except RuntimeError as e:
            check("7c. texto alterado se detecta por texto_sha",
                  "texto_sha" in str(e), str(e))
        params7c = dict(params7)
        params7c["texto_panel"] = None
        try:
            puente.verificar_texto_panel(params7c)
            check("7d. panel sin texto: error claro, no seguir vacio",
                  False, "no lanzo error")
        except RuntimeError as e:
            check("7d. panel sin texto: error claro, no seguir vacio",
                  "--texto-del-panel no se puede usar" in str(e), str(e))
        # 7e: de extremo a extremo con un mock que omite el texto.
        mock_sin = subprocess.Popen(
            [PYTHON, str(MOCK), "--puerto", str(PUERTO + 2),
             "--omitir-texto"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            base_sin = f"http://127.0.0.1:{PUERTO + 2}"
            ok_sin = False
            for _ in range(40):
                try:
                    with urllib.request.urlopen(base_sin + "/api/status",
                                                timeout=2):
                        pass
                except urllib.error.HTTPError as e:
                    if e.code == 401:
                        ok_sin = True
                        break
                except Exception:
                    pass
                time.sleep(0.3)
            check("7e. mock que omite el texto en marcha", ok_sin)
            if ok_sin:
                p = correr_puente(["--texto-del-panel", "--api-url", base_sin,
                                   "--api-token", TOKEN,
                                   "--salida-dir", str(tmp / "gcode7"),
                                   "--no-enviar"])
                check("7f. --texto-del-panel con panel sin texto falla "
                      "con error claro",
                      p.returncode != 0
                      and "--texto-del-panel no se puede usar" in p.stderr,
                      f"rc={p.returncode} stderr={p.stderr.strip()[:200]}")
        finally:
            mock_sin.terminate()

        # --- Prueba 8: validar_parametros (A3) ---
        casos8 = [
            ("cap_body", 100), ("cap_body", float("nan")),
            ("cap_body", float("inf")), ("cap_body", True),
            ("line_gap", -0.1), ("margin_l", 30.1),
            ("merge_gap", 5.1), ("jitter", "si"),
            ("jitter_seed", -1), ("jitter_seed", 2147483648),
            ("jitter_seed", 1.5), ("jitter_seed", True),
            ("font", "wingdings"), ("orientation", "diagonal"),
        ]
        for clave, malo in casos8:
            params8 = dict(puente.DEFECTOS)
            params8[clave] = malo
            try:
                puente.validar_parametros(params8)
                check(f"8. validar_parametros rechaza {clave}={malo!r}",
                      False, "no lanzo ValueError")
            except ValueError as e:
                check(f"8. validar_parametros rechaza {clave}={malo!r}",
                      clave in str(e), str(e))
        try:
            ok8 = puente.validar_parametros(dict(puente.DEFECTOS)) is not None
            p_seed = dict(puente.DEFECTOS)
            p_seed["jitter_seed"] = 7.0
            puente.validar_parametros(p_seed)
            ok8 = ok8 and p_seed["jitter_seed"] == 7 \
                and isinstance(p_seed["jitter_seed"], int)
        except Exception as e:
            ok8 = False
            check("8. validar_parametros acepta los defectos y "
                  "normaliza jitter_seed 7.0 -> 7", False, str(e))
        else:
            check("8. validar_parametros acepta los defectos y normaliza "
                  "jitter_seed 7.0 -> 7", ok8)

        # --- Prueba 9: overrides CLI con rango (B12) ---
        p = correr_puente(["--md", str(md1), "--api-url", BASE,
                           "--api-token", TOKEN,
                           "--salida-dir", str(tmp / "gcode9"),
                           "--no-enviar", "--cap-body", "100"])
        check("9a. --cap-body 100 falla en argparse antes de renderizar",
              p.returncode == 2 and "cap-body" in p.stderr
              and not (tmp / "gcode9").exists(),
              f"rc={p.returncode} stderr={p.stderr.strip()[-120:]}")
        p = correr_puente(["--md", str(md1), "--api-url", BASE,
                           "--api-token", TOKEN,
                           "--salida-dir", str(tmp / "gcode9"),
                           "--no-enviar", "--jitter-seed", "-1"])
        check("9b. --jitter-seed -1 falla en argparse antes de renderizar",
              p.returncode == 2 and "jitter-seed" in p.stderr,
              f"rc={p.returncode} stderr={p.stderr.strip()[-120:]}")

        # --- Prueba 10: _importar_md2gcode (hallazgo 14) ---
        def _limpiar_importado():
            sys.modules.pop("md2gcode", None)
            for d in (tmp / "mod-falso", tmp / "mod-roto"):
                s = str(d)
                while s in sys.path:
                    sys.path.remove(s)

        dir_falso = tmp / "mod-falso"
        dir_falso.mkdir()
        (dir_falso / "md2gcode.py").write_text(
            'MARCADOR_PRUEBA = "falso-ok"\n', encoding="utf-8")
        dir_roto = tmp / "mod-roto"
        dir_roto.mkdir()
        (dir_roto / "md2gcode.py").write_text(
            'raise ImportError("modulo roto de prueba")\n', encoding="utf-8")
        env_orig = os.environ.get("MD2GCODE_DIR")
        try:
            os.environ["MD2GCODE_DIR"] = str(dir_falso)
            mod10, dir10 = puente._importar_md2gcode()
            check("10a. el primer candidato valido se usa (MD2GCODE_DIR)",
                  getattr(mod10, "MARCADOR_PRUEBA", None) == "falso-ok"
                  and dir10 == dir_falso, f"dir={dir10}")
            _limpiar_importado()
            os.environ["MD2GCODE_DIR"] = str(dir_roto)
            try:
                puente._importar_md2gcode()
                check("10b. candidato que falla al importar: muestra el "
                      "error real, sin fallback silencioso",
                      False, "no lanzo error")
            except RuntimeError as e:
                check("10b. candidato que falla al importar: muestra el "
                      "error real, sin fallback silencioso",
                      "modulo roto de prueba" in str(e)
                      and "md2gcode" not in sys.modules,
                      str(e))
            _limpiar_importado()
        finally:
            _limpiar_importado()
            if env_orig is None:
                os.environ.pop("MD2GCODE_DIR", None)
            else:
                os.environ["MD2GCODE_DIR"] = env_orig
        check("10c. el directorio actual no es candidato de importacion",
              len(puente._CANDIDATOS_MD2GCODE) == 3
              and puente._CANDIDATOS_MD2GCODE[0] == RAIZ.parent
              and all(str(d).endswith(n) for d, n in zip(
                  puente._CANDIDATOS_MD2GCODE[1:],
                  ("md2gcode-modular", "md2gcode"))),
              f"candidatos={puente._CANDIDATOS_MD2GCODE}")
        cands_orig = puente._CANDIDATOS_MD2GCODE
        try:
            puente._CANDIDATOS_MD2GCODE = []
            os.environ["MD2GCODE_DIR"] = str(tmp)
            try:
                puente._importar_md2gcode()
                check("10d. sin candidatos: error claro de no encontrado",
                      False, "no lanzo error")
            except RuntimeError as e:
                check("10d. sin candidatos: error claro de no encontrado",
                      "no se encontro md2gcode" in str(e), str(e))
        finally:
            puente._CANDIDATOS_MD2GCODE = cands_orig
            if env_orig is None:
                os.environ.pop("MD2GCODE_DIR", None)
            else:
                os.environ["MD2GCODE_DIR"] = env_orig

        # --- Prueba 11: redirecciones (el token no se reenvia) ---
        visto11 = {"n": 0, "token": None}

        class _HRedir(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path == "/api/md2gcode":
                    self.send_response(302)
                    self.send_header("Location", "/api/otro")
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                elif self.path == "/api/otro":
                    visto11["n"] += 1
                    visto11["token"] = self.headers.get("X-Api-Token")
                    cuerpo = b"{}"
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(cuerpo)))
                    self.end_headers()
                    self.wfile.write(cuerpo)
                else:
                    self.send_response(404)
                    self.send_header("Content-Length", "0")
                    self.end_headers()

        srv11 = ThreadingHTTPServer(("127.0.0.1", PUERTO + 3),
                                    _HRedir)
        threading.Thread(target=srv11.serve_forever, daemon=True).start()
        try:
            try:
                puente.leer_parametros_panel(
                    f"http://127.0.0.1:{PUERTO + 3}", TOKEN)
                check("11a. 302 en /api/md2gcode: error claro, no se sigue",
                      False, "no lanzo error")
            except RuntimeError as e:
                check("11a. 302 en /api/md2gcode: error claro, no se sigue",
                      "redirig" in str(e) and "302" in str(e), str(e))
            check("11b. el destino de la redireccion nunca se pidio "
                  "(el token no se reenvio)",
                  visto11["n"] == 0 and visto11["token"] is None,
                  f"peticiones={visto11['n']} token={visto11['token']!r}")
        finally:
            srv11.shutdown()
            srv11.server_close()

        # --- Prueba 12: abortar_job con confirmacion ---
        class _InfoAbort:
            def __init__(self, cliente):
                self.cliente = cliente
                self.rc = 0

            def wait_for_publish(self, timeout=None):
                self.cliente.esperado = True
                return self.cliente.confirmar

        class _ClienteAbort:
            instancias = []
            confirmar = True
            fallar_connect = False

            def __init__(self, *a, **k):
                self.loop_started = False
                self.esperado = False
                self.publicado = None
                _ClienteAbort.instancias.append(self)

            def connect(self, host, port=1883, keepalive=60):
                if _ClienteAbort.fallar_connect:
                    raise OSError("conexion rechazada (simulada)")
                return 0

            def loop_start(self):
                self.loop_started = True

            def loop_stop(self):
                pass

            def disconnect(self):
                pass

            def publish(self, topic, payload, qos=0, retain=False):
                self.publicado = (topic, payload)
                return _InfoAbort(self)

        cliente_orig = puente.mqtt.Client
        try:
            puente.mqtt.Client = _ClienteAbort
            _ClienteAbort.instancias.clear()
            puente.abortar_job("mock", "job-ab")
            cli12 = _ClienteAbort.instancias[-1]
            check("12a. abortar_job publica ABORT con loop_start() y "
                  "wait_for_publish()",
                  cli12.publicado == (puente.enviar_gcode.TOPICO_GCODE,
                                      "ABORT|job-ab")
                  and cli12.loop_started and cli12.esperado,
                  f"publicado={cli12.publicado} loop={cli12.loop_started} "
                  f"esperado={cli12.esperado}")
            _ClienteAbort.confirmar = False
            try:
                puente.abortar_job("mock", "job-ab")
                check("12b. ABORT sin confirmacion: lanza RuntimeError",
                      False, "no lanzo error")
            except RuntimeError as e:
                check("12b. ABORT sin confirmacion: lanza RuntimeError",
                      "timeout" in str(e), str(e))
            finally:
                _ClienteAbort.confirmar = True
            _ClienteAbort.fallar_connect = True
            try:
                puente.abortar_job("mock", "job-ab")
                check("12c. ABORT sin conexion MQTT: lanza RuntimeError",
                      False, "no lanzo error")
            except RuntimeError as e:
                check("12c. ABORT sin conexion MQTT: lanza RuntimeError",
                      "sin conexion MQTT" in str(e), str(e))
            finally:
                _ClienteAbort.fallar_connect = False
        finally:
            puente.mqtt.Client = cliente_orig

        # --- Prueba 13: Ctrl+C ---
        abortados13 = []
        orig_abortar = puente.abortar_job
        orig_revisar13 = puente.revisar_api
        orig_remitente13 = puente.Remitente
        try:
            puente.revisar_api = lambda url, token: None
            puente.abortar_job = lambda b, j, timeout=10: (
                abortados13.append((b, j)))

            class _RemitenteKB:
                def __init__(self, broker, job):
                    self.job = job

                def enviar(self, lineas):
                    raise KeyboardInterrupt()

            puente.Remitente = _RemitenteKB
            try:
                puente.enviar_paginas([p1], "mock", "jobkb",
                                      BASE, TOKEN, True)
                check("13a. KeyboardInterrupt durante el envio: aborta "
                      "el trabajo y se propaga",
                      False, "no lanzo KeyboardInterrupt")
            except KeyboardInterrupt:
                check("13a. KeyboardInterrupt durante el envio: aborta "
                      "el trabajo y se propaga",
                      abortados13 == [("mock", "jobkb-p001")]
                      and puente._JOB_EN_CURSO is None,
                      f"abortados={abortados13} "
                      f"en_curso={puente._JOB_EN_CURSO}")

            class _RemitenteFallo:
                def __init__(self, broker, job):
                    pass

                def enviar(self, lineas):
                    raise RuntimeError("fallo de envio simulado")

            puente.Remitente = _RemitenteFallo
            puente.abortar_job = lambda b, j, timeout=10: (_ for _ in ()).throw(
                RuntimeError("sin mqtt (simulado)"))
            buf13 = io.StringIO()
            try:
                with redirect_stderr(buf13):
                    puente.enviar_paginas([p1], "mock", "jobf",
                                          BASE, TOKEN, True)
                check("13b. fallo de envio + ABORT que falla: no tapa el "
                      "error original",
                      False, "no lanzo error")
            except RuntimeError as e:
                check("13b. fallo de envio + ABORT que falla: no tapa el "
                      "error original",
                      "fallo el job jobf-p001" in str(e)
                      and "fallo de envio simulado" in str(e)
                      and "AVISO" in buf13.getvalue(),
                      f"error={e} aviso={buf13.getvalue().strip()[:80]}")
            puente.abortar_job = orig_abortar
            orig_leer = puente.leer_parametros_panel
            puente.leer_parametros_panel = lambda url, token: (_ for _ in ()).throw(
                KeyboardInterrupt())
            try:
                rc13 = puente.main(["--md", str(md1), "--api-url", BASE,
                                    "--api-token", TOKEN,
                                    "--salida-dir", str(tmp / "gcode13"),
                                    "--no-enviar"])
                check("13c. main con Ctrl+C sin trabajo en curso: "
                      "devuelve 130",
                      rc13 == 130, f"rc={rc13}")
            finally:
                puente.leer_parametros_panel = orig_leer
        finally:
            puente.abortar_job = orig_abortar
            puente.revisar_api = orig_revisar13
            puente.Remitente = orig_remitente13

        return 1 if FALLOS else 0
    finally:
        mock.terminate()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
