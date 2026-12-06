#!/usr/bin/env python3
"""simular_envio.py - ejecuta md2gcode_puente.py con envio MQTT simulado.

Parchea paho.mqtt.client.Client por un FakeClient en memoria que se
comporta como el puente ESP32: responde "listo" retenido en estado,
"inicio:<job>" al START, "ok:<seq>" a cada LINE y "fin:<seq>" al END.
Ningun paquete sale a la red.

Uso (lo llama probar_puente.py):
    python simular_envio.py --md apunte.md --api-url http://127.0.0.1:8765 \
        --api-token TOKEN --salida-dir ./gcode --job prueba --sin-pausa
"""
import argparse
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

import md2gcode_puente  # noqa: E402
import enviar_gcode  # noqa: E402

PUBLICADOS = []


class FakeMsg:
    def __init__(self, topic, payload):
        self.topic = topic
        self.payload = payload if isinstance(payload, bytes) else payload.encode()


class FakeClient:
    """Imita paho.mqtt.client.Client + un puente ESP32 al otro lado."""
    def __init__(self, *args, **kwargs):
        self.on_connect = None
        self.on_message = None
        self.ultimo_seq = 0

    def connect(self, host, port=1883, keepalive=60):
        if self.on_connect:
            self.on_connect(self, None, None, 0)
        return 0

    def subscribe(self, topics, qos=0):
        topicos = [t[0] if isinstance(t, tuple) else t for t in topics] \
            if isinstance(topics, list) else [topics]
        if enviar_gcode.TOPICO_ESTADO in topicos and self.on_message:
            self.on_message(self, None,
                            FakeMsg(enviar_gcode.TOPICO_ESTADO, b"listo"))
        return (0, 1)

    def loop_start(self):
        pass

    def loop_stop(self):
        pass

    def disconnect(self):
        pass

    def _ack(self, texto):
        if self.on_message:
            self.on_message(self, None,
                            FakeMsg(enviar_gcode.TOPICO_ACK, texto))

    def publish(self, topic, payload, qos=0, retain=False):
        PUBLICADOS.append((topic, payload))
        if topic == enviar_gcode.TOPICO_GCODE and isinstance(payload, str):
            partes = payload.split("|", 2)
            if partes[0] == "START" and len(partes) == 3:
                self._ack(f"inicio:{partes[1]}")
            elif partes[0] == "LINE" and len(partes) == 3:
                seq = int(partes[1])
                self.ultimo_seq = max(self.ultimo_seq, seq)
                self._ack(f"ok:{seq}")
            elif partes[0] == "END":
                self._ack(f"fin:{self.ultimo_seq}")
            elif partes[0] == "PREGUNTA":
                self._ack(f"ultimo-ok:{partes[1]}")
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--md", required=True)
    ap.add_argument("--api-url", required=True)
    ap.add_argument("--api-token", required=True)
    ap.add_argument("--salida-dir", required=True)
    ap.add_argument("--job", required=True)
    ap.add_argument("--sin-pausa", action="store_true")
    args = ap.parse_args()

    enviar_gcode.mqtt.Client = FakeClient
    md2gcode_puente.mqtt.Client = FakeClient
    rc = md2gcode_puente.main([
        "--md", args.md, "--api-url", args.api_url,
        "--api-token", args.api_token, "--salida-dir", args.salida_dir,
        "--job", args.job, "--sin-pausa",
    ])
    payloads = [p for t, p in PUBLICADOS if t == enviar_gcode.TOPICO_GCODE]
    starts = [p for p in payloads if p.startswith("START|")]
    lines = [p for p in payloads if p.startswith("LINE|")]
    ends = [p for p in payloads if p.startswith("END|")]
    print(f"Publicados al topico gcode: {len(payloads)} "
          f"(START={len(starts)} LINE={len(lines)} END={len(ends)})")
    print(f"Primer START: {starts[0] if starts else '-'}")
    print(f"Ultimo END: {ends[-1] if ends else '-'}")
    ok = rc == 0 and len(starts) == 1 and len(ends) == 1 and len(lines) > 10
    print("SIMULACION OK" if ok else "SIMULACION FALLO")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
