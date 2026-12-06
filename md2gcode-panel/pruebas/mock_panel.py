#!/usr/bin/env python3
"""mock_panel.py - panel ESP32 simulado para probar md2gcode_puente.py.

Implementa lo justo para las pruebas, con las mismas reglas del diseno
(docs-internos/diseno-panel-esp.md §2):
  GET  /api/md2gcode -> JSON de parametros (con texto si cabe)
  POST /api/md2gcode -> 401 sin token, 409 si hay trabajo, 400 por campo
      invalido (nombre del campo), 400 si texto > 1024 bytes, 200 con lo
      guardado. Todo o nada.
  GET  /api/status   -> GRBL listo, MQTT conectado, sin trabajo activo.

NO es el sketch: es un espejo de sus reglas para probar el puente sin
hardware. El sketch real solo se verifica compilando (ver informe).

Uso: python3 mock_panel.py [--puerto 8765] [--font sans] [--texto "..."]
"""
import argparse
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOKEN = "token-de-prueba"

DEFECTOS = {
    "font": "sans", "orientation": "portrait",
    "cap_body": 9.0, "cap_h1": 9.0, "cap_h2": 7.5, "cap_h3": 6.0,
    "cap_list": 5.0, "line_gap": 0.2,
    "margin_l": 0.0, "margin_r": 0.0, "margin_t": 0.0, "margin_b": 0.0,
    "merge_gap": 1.0, "jitter": False, "jitter_seed": None,
    "texto": "",
}
FUENTES = {"sans", "sans-medium", "script", "script-bold", "serif",
           "serif-italic", "gothic", "classic", "classic-bold", "mi-letra"}
RANGOS = {
    "cap_body": (3.0, 15.0), "cap_h1": (3.0, 15.0), "cap_h2": (3.0, 15.0),
    "cap_h3": (3.0, 15.0), "cap_list": (3.0, 15.0), "line_gap": (0.0, 1.0),
    "margin_l": (0.0, 30.0), "margin_r": (0.0, 30.0),
    "margin_t": (0.0, 30.0), "margin_b": (0.0, 30.0),
    "merge_gap": (0.0, 5.0),
}


class Estado:
    def __init__(self, params, omitir_texto=False):
        self.params = dict(params)
        self.trabajo_activo = False
        self.omitir_texto = omitir_texto
        self.lock = threading.Lock()


def fnv1a32(texto):
    h = 2166136261
    for b in texto.encode("utf-8"):
        h ^= b
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def cuerpo_md2gcode(estado):
    p = estado.params
    texto = p.get("texto", "")
    d = dict(p)
    d["texto_bytes"] = len(texto.encode("utf-8"))
    d["texto_sha"] = f"{fnv1a32(texto):08x}"
    if estado.omitir_texto:
        # El sketch real omite la clave "texto" cuando no cabe en el
        # buffer de respuesta (sigue devolviendo texto_bytes/sha).
        d.pop("texto", None)
    return {"ok": True, "md2gcode": d}


def validar_post(datos, estado):
    """Devuelve (codigo, cuerpo). Valida campo por campo, todo o nada."""
    nuevo = dict(estado.params)
    if "texto" in datos:
        t = datos["texto"]
        if not isinstance(t, str):
            return 400, {"error": "parametro invalido: texto"}
        if len(t.encode("utf-8")) > 1024:
            return 400, {"error": "texto demasiado largo: maximo 1024 bytes"}
        if any(ord(c) < 0x20 and c not in ("\n", "\t") for c in t):
            return 400, {"error": "parametro invalido: texto"}
        nuevo["texto"] = t
    if "font" in datos:
        if datos["font"] not in FUENTES:
            return 400, {"error": "parametro invalido: font"}
        nuevo["font"] = datos["font"]
    if "orientation" in datos:
        if datos["orientation"] not in ("portrait", "landscape"):
            return 400, {"error": "parametro invalido: orientation"}
        nuevo["orientation"] = datos["orientation"]
    for clave, (lo, hi) in RANGOS.items():
        if clave in datos:
            v = datos[clave]
            if not isinstance(v, (int, float)) or isinstance(v, bool):
                return 400, {"error": f"parametro invalido: {clave}"}
            if not (lo <= v <= hi):
                return 400, {"error": f"parametro invalido: {clave}"}
            nuevo[clave] = float(v)
    if "jitter" in datos:
        if not isinstance(datos["jitter"], bool):
            return 400, {"error": "parametro invalido: jitter"}
        nuevo["jitter"] = datos["jitter"]
    if "jitter_seed" in datos:
        v = datos["jitter_seed"]
        if v is None:
            nuevo["jitter_seed"] = None
        elif isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 2147483647:
            nuevo["jitter_seed"] = v
        else:
            return 400, {"error": "parametro invalido: jitter_seed"}
    return 200, nuevo


def hacer_handler(estado):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _json(self, codigo, obj):
            cuerpo = json.dumps(obj).encode("utf-8")
            self.send_response(codigo)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(cuerpo)))
            self.end_headers()
            self.wfile.write(cuerpo)

        def _auth(self):
            return self.headers.get("X-Api-Token") == TOKEN

        def do_GET(self):
            if self.path == "/api/md2gcode":
                if not self._auth():
                    return self._json(401, {"error": "no autorizado"})
                with estado.lock:
                    return self._json(200, cuerpo_md2gcode(estado))
            if self.path == "/api/status":
                if not self._auth():
                    return self._json(401, {"error": "no autorizado",
                                            "auth": "cabecera X-Api-Token"})
                return self._json(200, {
                    "version": "2.4",
                    "wifi": {"ssid": "mock", "conectado": True,
                             "ip": "127.0.0.1", "ap_ip": "192.168.4.1",
                             "rssi": -50, "canal": 6},
                    "modo_ap": False,
                    "mqtt": {"conectado": True, "broker": "mock:1883"},
                    "grbl": {"listo": True, "estado": "Idle"},
                    "trabajo": {"id": "", "activo": False, "total": 0,
                                "siguiente_seq": 1, "ultimo_ok": 0,
                                "progreso_pct": 0, "en_cola": 0,
                                "esperando_ok": False, "esperando_idle": False,
                                "fin_recibido": False},
                    "sistema": {"uptime_ms": 1, "heap_libre": 200000,
                                "heap_minimo": 190000},
                    "cola_descartada": 0, "mensajes_largos_descartados": 0,
                    "ultimo_error": "", "panel": "http://127.0.0.1/",
                    "endpoints": ["GET /api/status",
                                  "GET/POST /api/md2gcode"],
                    "api": {"auth": "cabecera X-Api-Token"},
                })
            return self._json(404, {"error": "no existe"})

        def do_POST(self):
            if self.path != "/api/md2gcode":
                return self._json(404, {"error": "no existe"})
            if not self._auth():
                return self._json(401, {"error": "no autorizado"})
            with estado.lock:
                if estado.trabajo_activo:
                    return self._json(409, {"error": "hay un trabajo en curso"})
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    datos = json.loads(self.rfile.read(n) or b"{}")
                except Exception:
                    return self._json(400, {"error": "parametro invalido: json"})
                codigo, res = validar_post(datos, estado)
                if codigo != 200:
                    return self._json(codigo, res)
                estado.params = res
                return self._json(200, cuerpo_md2gcode(estado))

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers",
                             "X-Api-Token, Content-Type")
            self.send_header("Access-Control-Allow-Methods",
                             "GET, POST, OPTIONS")
            self.end_headers()
    return H


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--puerto", type=int, default=8765)
    ap.add_argument("--font", default="sans")
    ap.add_argument("--texto", default="# Prueba\nHola *mundo*.")
    ap.add_argument("--omitir-texto", action="store_true",
                    help="omite la clave 'texto' en GET /api/md2gcode")
    args = ap.parse_args()
    params = dict(DEFECTOS)
    params["font"] = args.font
    params["texto"] = args.texto
    srv = ThreadingHTTPServer(("127.0.0.1", args.puerto),
                              hacer_handler(Estado(params, args.omitir_texto)))
    print(f"mock_panel en http://127.0.0.1:{args.puerto} "
          f"(token: {TOKEN!r} solo para pruebas)")
    srv.serve_forever()


if __name__ == "__main__":
    main()
