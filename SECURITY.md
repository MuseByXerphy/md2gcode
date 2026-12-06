# Seguridad — md2gcode modular + integración ESP32-plotter

Este documento describe el modelo de amenaza de la integración con el
panel del puente ESP32-plotter (v2.4) y lo que NO protege. El motor
md2gcode en sí no escucha en red ni guarda credenciales: todo lo de
abajo es del lado ESP32 / puente (`md2gcode_puente.py`, fuera de este
repo; el firmware completo no está aquí, solo el diff de integración
— ver README, sección de integración ESP32).

## Modelo de amenaza: LAN doméstica de confianza

La ESP32 y la computadora que corre el puente están en la misma red
local (WiFi doméstica o AP `Plotter-ESP32`). **No hay TLS en ningún
tramo.** La seguridad descansa en dos supuestos:

1. Solo dispositivos y personas de confianza están en esa LAN.
2. El token del panel (`X-Api-Token`) es secreto dentro de esa LAN.

Si la red local no es de confianza (WiFi compartida, vecinos, invitados
con acceso a la red), este diseño NO es seguro: cualquiera en la LAN
puede leer el token del tráfico HTTP y usarlo. No expongas el panel a
internet (sin port-forward, sin exponer el puerto 80) y no uses el
broker MQTT público para trabajos que no quieras que otros vean.

## Token y configuración en NVS sin cifrar

- El token del panel (32 hex, generado en el primer arranque e impreso
  una sola vez por serie) y toda la configuración (WiFi, parámetros de
  md2gcode, texto corto ≤ 1024 B) se guardan en Preferences/NVS **sin
  cifrar** (NVS sin cifrar por defecto en ESP32).
- Quien tenga acceso físico a la ESP32 y pueda leer su flash (o borrar
  el NVS por serie) obtiene el token y la clave WiFi. Es el mismo nivel
  que la v2.4 ya tenía; las rutas nuevas no lo empeoran.
- El token es fijo hasta que se borra el NVS (comando `borrar` por
  serie); no hay endpoint para rotarlo ni caducidad. Si se filtra:
  borrar Preferences y regenerarlo, y cambiar la clave WiFi si también
  se expuso.
- No hay límite de intentos ni bloqueo por fuerza bruta en el panel.
- El token se pasa por cabecera `X-Api-Token`, nunca en la URL (la URL
  queda en logs). El puente lo toma de `--api-token` o, preferible, de
  la variable de entorno `PLOTTER_TOKEN` (en `ps` y en el historial del
  shell un argumento es visible). Nunca se guarda en el repo ni en el
  `.md`, y el puente no lo escribe en logs.
- Al arrancar, el sketch corrige `font`/`orientation` corruptos a sus
  defectos; los floats de NVS **no se revalidan** (rango/`isfinite`) al
  leer — pendiente (ver "Pendiente" abajo).

## HTTP sin TLS (solo LAN de confianza)

- El panel sirve HTTP plano en el puerto 80. El token, el texto y los
  parámetros viajan en claro por la red local. Quien capture tráfico
  en la misma WiFi los lee y los reutiliza.
- `origenOk()` (403 ante `Origin` ajeno) solo frena CSRF desde un
  navegador: `curl`, Python o cualquier cliente que no mande `Origin`
  no se frena. La única barrera real es el token.
- En modo AP, la clave del AP vale como token: quien entra a la red
  `Plotter-ESP32` ya está dentro del panel.
- Con el token hay control total del panel (cambiar WiFi, pausar o
  resetear el plotter, cambiar parámetros de md2gcode, leer el texto
  guardado). No hay roles ni permisos por ruta.

## MQTT en 1883 plano sin auth (abortar_job y envío)

- El remitente publica en el puerto **1883 plano, sin TLS ni
  usuario/contraseña** (broker `test.mosquitto.org` por defecto en la
  v2.4, tópicos predecibles). `abortar_job` usa ese mismo canal.
- Cualquier host en la LAN (o en internet, si el broker es público)
  puede publicar G-code falso o acks falsos, o leer el trabajo en
  curso. El README de la v2.4 ya lo advierte ("SOLO PARA PRUEBAS").
- Mitigación pendiente: broker con TLS (8883) + usuario/contraseña +
  ACL de tópicos, o broker local en la LAN de confianza. Hasta entonces,
  no mandes por ese canal nada que no quieras que otro pueda leer o
  falsificar, y no dejes el plotter desatendido con un trabajo en curso.
- El puente valida cada `.gcode` antes de enviarlo (`validar()`: ≤ 79
  caracteres, ASCII, sin M0/M1) y no construye G-code concatenando
  texto del usuario: el texto pasa por md2gcode, no por el remitente.

## Trabajos concurrentes: 409 y reintentos

- `GET` y `POST /api/md2gcode` devuelven **409** si hay un trabajo en
  curso (`hayTrabajo()`); el puente traduce el 409 a error y no envía.
- Hay una ventana TOCTOU: entre `revisar_api()` y el envío de la
  primera página, otro trabajo puede empezar y las líneas se mezclarían.
  Mitigación aplicada en el puente: re-chequear `/api/status` antes de
  cada página (no solo al inicio). Sin idempotencia por id de petición:
  si el puente reintenta un envío tras un fallo de red, puede duplicar
  líneas; el protocolo v2 no reenvía desde 0 tras un reinicio del
  puente (el remitente aborta en vez de reenviar), pero un reintento
  manual con el mismo `job` no está protegido por el ESP32.
- Regla práctica: un solo puente activo a la vez; si un envío falla a
  mitad, revisa `/api/status` antes de reintentar y, ante duda, manda
  `ABORT` y empieza un trabajo nuevo con otro `job`.

## Recuperación de trabajos parciales

- Cada página es un **job MQTT independiente** (`{job}-p001`,
  `{job}-p002`, …). No hay "multi-página" en el protocolo v2.
- `ABORT|job` detiene el trabajo en curso y descarta su cola, pero
  **no revierte las páginas ya trazadas**: lo que ya dibujó la pluma
  queda en el papel. Para rehacer un documento, hay que cambiar la hoja
  y volver a enviar desde la primera página.
- Entre página y página el operador debe cambiar la hoja a mano (el
  puente pausa y pide Enter, salvo `--sin-pausa`).
- Si la ESP32 se reinicia a mitad de un trabajo, el remitente aborta
  en vez de reenviar desde 0: el trabajo queda parcial y hay que
  reenviarlo entero en una hoja nueva.

## El texto y la fuente

- El texto guardado en el panel es visible para quien tenga el token
  (GET). No guardes en el panel textos que no quieras exponer en la
  red local.
- La fuente real (`mi_letra.json`) nunca sale de la computadora: el
  panel solo guarda el nombre `"mi-letra"`, no los glifos. El puente
  comprueba que el JSON existe antes de renderizar y, con
  `strict_font=True`, falla en vez de caer a `sans` si no lo encuentra
  (ver `api.convert(..., strict_font=True)`).
- Límite de texto en el panel: 1024 bytes UTF-8. El puente comprueba
  `texto_bytes` y `texto_sha` (FNV-1a) del panel con `--texto-del-panel`
  antes de renderizar; si no coinciden, no renderiza.

## Pendiente (fuera del alcance de este pase del motor)

Estos hallazgos de la revisión corresponden al sketch y al puente, no
al motor de este repo, y quedan pendientes de aplicar en
`~/workspace/plotter-v2.4-final/` y `~/workspace/md2gcode-panel/`:

- `jsonStrLen()` cuenta `\uXXXX` como 1 byte (subestima el tamaño UTF-8
  real); `buscarClaveJson()` no respeta cadenas JSON. Corregir con un
  parser real (ArduinoJson) en el sketch.
- Validar los 15 parámetros también en el puente (hoy solo valida
  `font`); validar los overrides de CLI con la misma función.
- Archivo temporal del puente con nombre predecible (`{nombre}.md`):
  usar `tempfile.NamedTemporaryFile()`; hoy puede sobrescribir y borrar
  el Markdown original.
- Revalidar floats de NVS (`isfinite`/rango) al arrancar; comprobar el
  resultado de los `put*` de NVS antes de responder 200.
- Confirmar que `campo()` desescapa JSON (`\n`, `\"`, `\\`, `\uXXXX`).
