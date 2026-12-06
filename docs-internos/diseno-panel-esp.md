# Diseño: ajustes de md2gcode desde el panel web del puente ESP32-plotter v2.4

Solo diseño. No se modificó ningún archivo del sketch, del remitente ni del
repo. Fuentes leídas:

- `~/workspace/plotter-v2.4-final/esp32_plotter_bridge/esp32_plotter_bridge.ino`
  (877 líneas, v2.4 FINAL)
- `~/workspace/plotter-v2.4-final/enviar_gcode.py`
- `~/workspace/plotter-v2.4-final/README.md`, `CONEXIONES.md`
- `~/workspace/md2gcode/md2gcode.py` (solo firmas y constantes; no se copia
  su contenido). Parámetros confirmados por `grep` sobre ese archivo.

Suposición base, explícita: **la ESP32 no renderiza nada**. El render
Markdown → G-code corre en la computadora. El panel solo guarda y expone
parámetros; un script en la computadora los lee, corre md2gcode y manda el
G-code con el protocolo MQTT v2 ya existente.

---

## 1. Cómo funciona hoy el panel

### 1.1 Rutas y registro

Servidor: `WebServer servidorWeb(80)` (línea 131). Todas las rutas se
registran en `configurarServidorWeb()` (líneas 485–512):

| Ruta | Método | Handler | Línea registro |
|---|---|---|---|
| `/` | GET | `paginaInicio()` | 488 |
| `/wifi` | GET | `paginaWifi()` | 489 |
| `/guardar` | POST | `guardarWifi()` | 490 |
| `/control` | POST | `apiControl()` | 491 |
| `/api/status` | GET | `apiStatus()` | 492 |
| `/api/status` | OPTIONS | `responderOptions()` | 493 |
| `/api/control` | POST | `apiControl()` | 494 |
| `/api/control` | OPTIONS | `responderOptions()` | 495 |
| `/api/wifi` | POST | `apiWifi()` | 496 |
| `/api/wifi` | OPTIONS | `responderOptions()` | 497 |
| `/generate_204`, `/hotspot-detect.html`, `/connecttest.txt`, `/ncsi.txt`, `/redirect` | GET | `sondaPortal()` (portal cautivo) | 498–502 |
| `/favicon.ico` | GET | 204 vacío | 503 |
| resto | — | `onNotFound`: si empieza por `/api/` → 404 JSON; si modo AP → redirect a `http://192.168.4.1/`; si no → 404 texto | 504–509 |

Cabeceras que se recogen: `Origin`, `Referer`, `X-Api-Token`, `Cookie`
(`servidorWeb.collectHeaders(hdrs, 4)`, línea 487). Sin `collectHeaders`,
`servidorWeb.header("X-Api-Token")` devuelve vacío.

### 1.2 Autenticación: `autorizadoWeb()` (líneas 317–331)

Acepta el token si coincide con `panelToken` en cualquiera de estas vías:

1. Cabecera `X-Api-Token`.
2. Parámetro `?token=` o campo de formulario `tok`.
3. Cookie que contenga el token (`strstr` sobre la cabecera `Cookie`).
4. En modo AP, además vale la clave del AP (`apClave`) por cualquiera de
   las tres vías anteriores.

El token se genera en el primer arranque: `cargarWifiGuardado()` (líneas
203–222) llama a `generarHex(panelToken, 16)` (16 bytes → 32 hex) si
`panelToken` está vacío, lo guarda en Preferences y lo imprime **una sola
vez** por serie. También se puede reimprimir con el comando serie `token`
(línea 270, en `procesarComandosSerie()`).

`origenOk()` (líneas 333–338): si hay cabecera `Origin`, exige que contenga
`plotter-esp32`, `192.168.4.1` o la IP local de la STA. Si no hay `Origin`,
devuelve `true` (los clientes que no son navegador, como `curl` o el script
puente, no la mandan).

`cors()` (líneas 339–343): `Access-Control-Allow-Origin: *`,
`Allow-Headers: X-Api-Token, Content-Type`,
`Allow-Methods: GET, POST, OPTIONS`. `responderOptions()` (línea 344)
responde 204.

Orden de validación en cada handler de API (`apiStatus` 422, `apiControl`
451, `apiWifi` 467): primero `cors()`, luego `autorizadoWeb()` → 401 JSON
`{"error":"no autorizado"}`, luego `origenOk()` → 403, luego la lógica
propia (409 si hay trabajo en curso, 400 si los datos no validan).

### 1.3 Preferences: lectura y escritura

Namespace `"plotter"`, abierto con `prefs.begin("plotter", false)` y cerrado
con `prefs.end()` en cada uso (no queda abierto). Claves actuales:

| Clave | Variable global | Contenido |
|---|---|---|
| `ssid` | `wifiSsid[33]` (línea 119) | SSID WiFi |
| `pass` | `wifiPass[64]` (línea 120) | clave WiFi, en claro |
| `ptok` | `panelToken[33]` (línea 121) | token del panel, 32 hex |
| `apclave` | `apClave[20]` (línea 122) | clave del AP, `plotter-` + 12 hex |

Patrón de escritura (ej. `apiWifi()`, líneas 467–479): validar primero,
copiar a la variable global con `copiarSeguro()`, `prefs.putString()`,
responder, y si hace falta reinicio, `solicitarReinicio()` (líneas 190–192:
programa el reinicio a `millis() + 1200`; `loop()` lo ejecuta, nunca dentro
del handler).

### 1.4 `/api/status`: JSON exacto

`apiStatus()` (líneas 422–449) construye el JSON con `snprintf` sobre el
buffer estático `paginaBuf[4096]` (línea 286), sin `String`, escapando con
`escaparJson()` (líneas 162–171). Respuesta 200, `application/json`,
`Cache-Control: no-store`. Estructura exacta:

```json
{
  "version": "2.4",
  "wifi": {"ssid": "...", "conectado": true, "ip": "192.168.1.x", "ap_ip": "192.168.4.1", "rssi": -55, "canal": 6},
  "modo_ap": false,
  "mqtt": {"conectado": true, "broker": "test.mosquitto.org:1883"},
  "grbl": {"listo": true, "estado": "Idle"},
  "trabajo": {"id": "", "activo": false, "total": 0, "siguiente_seq": 1, "ultimo_ok": 0,
              "progreso_pct": 0, "en_cola": 0, "esperando_ok": false, "esperando_idle": false,
              "fin_recibido": false},
  "sistema": {"uptime_ms": 123456, "heap_libre": 200000, "heap_minimo": 190000},
  "cola_descartada": 0, "mensajes_largos_descartados": 0, "ultimo_error": "",
  "panel": "http://plotter-esp32.local/",
  "endpoints": ["GET /api/status",
                "POST /api/control {accion: pausa|reanudar|reset}",
                "POST /api/wifi {ssid, pass}"],
  "api": {"auth": "cabecera X-Api-Token (en modo AP tambien vale la clave del AP)",
          "control": "POST /api/control con {\"accion\":\"pausa\"|\"reanudar\"|\"reset\"} o formulario",
          "wifi": "POST /api/wifi con {\"ssid\":\"...\",\"pass\":\"...\"} o formulario"}
}
```

Notas: `grbl.estado` es el estado GRBL crudo (`Idle`, `Run`, `Hold`,
`Alarm`, …) copiado en `procesarLineaGrbl()`; `progreso_pct` es
`100 * ultimoSeqOk / totalEsperado` (0 si no hay trabajo). El campo
`endpoints` es la lista que un agente debe actualizar al añadir rutas
nuevas.

### 1.5 Utilidades que se reutilizan tal cual

- `copiarSeguro(dst, n, src)` (líneas 138–142): `strncpy` con NUL garantizado.
- `campo(nombre, dst, n)` (líneas 181–189): lee un campo de formulario
  (`servidorWeb.arg`) o, si hay cuerpo `plain` que empieza por `{`, lo
  extrae del JSON con `valorJson()`. Es el mecanismo que hace que
  `/api/control` y `/api/wifi` acepten formulario **o** JSON sin duplicar
  código.
- `valorJson(cuerpo, clave, dst, n)` (líneas 172–180): extrae **solo valores
  string** (`"clave": "valor"`). No sabe leer números ni booleanos: para un
  número hay que extraer el texto crudo y convertirlo aparte (ver §2.3).
- `hayTrabajo()` (línea 144): `trabajoActivo || esperandoOk ||
  esperandoIdle || finRecibido || colaN > 0`. Es el guarda que usan
  `apiWifi()` y `guardarWifi()` para devolver 409.
- `escaparJson()` / `escaparHtml()` (líneas 150–171).

---

## 2. Nuevas rutas GET/POST `/api/md2gcode`

### 2.1 Dónde registrarlas

En `configurarServidorWeb()`, junto a las demás rutas de API (después de la
línea 497):

```cpp
servidorWeb.on("/api/md2gcode", HTTP_GET, apiMd2gcodeGet);
servidorWeb.on("/api/md2gcode", HTTP_POST, apiMd2gcodePost);
servidorWeb.on("/api/md2gcode", HTTP_OPTIONS, responderOptions);
```

Y añadir `"GET/POST /api/md2gcode"` al array `endpoints` de `apiStatus()`
(línea 440). Sin tocar `onNotFound`: una ruta registrada ya no cae
ahí.

### 2.2 Parámetros: nombre, tipo, rango, defecto

Todos provienen de md2gcode real (verificado por `grep` en
`~/workspace/md2gcode/md2gcode.py`):

| Parámetro JSON | Tipo | Rango válido | Defecto | Origen en md2gcode |
|---|---|---|---|---|
| `texto` | string | 0–1024 bytes UTF-8 (ver §3) | `""` (vacío = sin texto guardado) | entrada `.md` / `render_pages(md_text, ...)` |
| `font` | string | una de las 10 claves de `FONTS` (ver abajo) | `"sans"` | `--font`, `DEFAULT_FONT = "sans"` (línea 638) |
| `orientation` | string | `"portrait"` \| `"landscape"` | `"portrait"` | `--orientation`; área 175×210 mm portrait, 210×175 landscape (`BASE_AREA_W/H`, líneas 329–330) |
| `cap_body` | número | 3.0–15.0 mm | 9.0 | `CAP_H["body"] = 9.0` (líneas 654–662) |
| `cap_h1` | número | 3.0–15.0 mm | 9.0 | `CAP_H["h1"] = 9.0` |
| `cap_h2` | número | 3.0–15.0 mm | 7.5 | `CAP_H["h2"] = 7.5` |
| `cap_h3` | número | 3.0–15.0 mm | 6.0 | `CAP_H["h3"] = 6.0` |
| `cap_list` | número | 3.0–15.0 mm | 5.0 | `CAP_H["list"] = 5.0` |
| `line_gap` | número | 0.0–1.0 (ratio) | 0.2 | `LINE_GAP_RATIO = 0.2` (línea 665) |
| `margin_l` / `margin_r` / `margin_t` / `margin_b` | número | 0.0–30.0 mm | 0.0 | `MARGIN_L/R/T/B = 0` (líneas 335–338) |
| `merge_gap` | número | 0.0–5.0 mm | 1.0 | `DEFAULT_MERGE_GAP = 1.0` (línea 392), `--merge-gap` |
| `jitter` | boolean | `true` \| `false` | `false` | `--human-jitter` (con `--font mi-letra` se activa solo salvo `--no-human-jitter`) |
| `jitter_seed` | entero o `null` | 0–2³¹−1 o `null` (aleatorio) | `null` | `--jitter-seed` |

Fuentes válidas para `font` (claves de `FONTS`, líneas 621–636):
`sans`, `sans-medium`, `script`, `script-bold`, `serif`, `serif-italic`,
`gothic`, `classic`, `classic-bold`, `mi-letra`.

**Ojo — `mi-letra`:** es la caligrafía del usuario. El motor la busca como
`mi_letra.json` junto a `md2gcode.py` o en la carpeta actual (comentario en
las líneas 630–633). El panel solo valida que el nombre esté en la lista;
no puede saber si ese JSON existe en la computadora. Si el script puente no
lo encuentra, md2gcode debe fallar con error claro antes de enviar nada.
Para ejemplos y pruebas, usar **solo** la fuente sintética
`~/workspace/md2gcode-glyphs/ejemplo/mi_letra_ejemplo.json` — nunca la
fuente real del usuario ni sus glifos.

**Lo que NO se expone como parámetro:** velocidad de trazo/viaje
(`TRAVEL_F`/`DRAW_F = 2700 mm/min`, líneas 381–382) ni la geometría del
área (175×210 mm fijos). Cambiarlos desde el panel sería tocar constantes
de hardware/mecánica; quedan fuera a propósito.

### 2.3 Validación en el sketch

Patrón a seguir: el mismo de `apiWifi()` (líneas 467–479) y
`guardarWifiComun()` (líneas 401–407).

1. `cors()` → `autorizadoWeb()` → 401 → `origenOk()` → 403.
2. `hayTrabajo()` → 409 `{"error":"hay un trabajo en curso"}`. Los
   parámetros no se cambian a mitad de un trazado (igual que el WiFi).
3. Validar campo por campo; al primer fallo, 400 con el nombre del campo:
   `{"error":"parametro invalido: cap_body"}`. No guardar nada si algo
   falla (todo o nada).
4. Strings: reutilizar `campo()` (líneas 181–189). Para `font` y
   `orientation`, comparar contra la lista cerrada con `strcmp`.
5. Números: `campo()` + `valorJson()` solo devuelven strings, así que hace
   falta un helper nuevo, p. ej. `valorJsonNum(cuerpo, clave, &out)` que
   extraiga el número crudo del JSON (buscar `"clave":`, saltar espacios,
   leer con `strtod`) y devuelva `false` si no hay número. Después,
   comprobar rango con `v >= min && v <= max` y `isfinite(v)`. Un número
   fuera de rango es 400, no se recorta en silencio (el sketch nunca recorta
   en silencio: ver el comentario de la cola en las líneas ~86 y
   `guardarWifiComun`).
6. `jitter`: aceptar JSON `true`/`false` o string `"true"`/`"false"`;
   cualquier otra cosa es 400. `valorJson()` no lee booleanos: el mismo
   helper numérico puede detectar el literal `true`/`false`.
7. `texto`: longitud en bytes ≤ 1024 (ver §3). Rechazar caracteres de
   control (`< 0x20` salvo `\n` y `\t`) porque `escaparJson()` los
   convertiría en `\u00XX` y el `snprintf` del GET podría desbordar el
   buffer. El texto se guarda tal cual (Markdown), sin interpretar.

Variables globales nuevas (junto a `wifiSsid`/`wifiPass`, líneas 119–122):

```cpp
char mdFont[16] = "sans";
char mdOrient[16] = "portrait";
char mdTexto[1025] = "";          // 1024 bytes + NUL
float mdCapBody = 9.0, mdCapH1 = 9.0, mdCapH2 = 7.5, mdCapH3 = 6.0, mdCapList = 5.0;
float mdLineGap = 0.2, mdMergeGap = 1.0;
float mdMarginL = 0, mdMarginR = 0, mdMarginT = 0, mdMarginB = 0;
bool mdJitter = false;
long mdJitterSeed = -1;           // -1 = aleatorio (null)
```

### 2.4 Dónde guardarlos: Preferences

Namespace `"plotter"` (el mismo que WiFi/token). Claves nuevas:

| Clave NVS | Tipo | Valor |
|---|---|---|
| `mdfont` | string | `font` |
| `mdorient` | string | `orientation` |
| `mdcapb` | float | `cap_body` |
| `mdcap1` | float | `cap_h1` |
| `mdcap2` | float | `cap_h2` |
| `mdcap3` | float | `cap_h3` |
| `mdcapl` | float | `cap_list` |
| `mdgap` | float | `line_gap` |
| `mdmerge` | float | `merge_gap` |
| `mdml` / `mdmr` / `mdmt` / `mdmb` | float | márgenes |
| `mdjit` | bool (`putBool`) | `jitter` |
| `mdseed` | int (`putInt`, -1 = null) | `jitter_seed` |
| `mdtexto` | string | `texto` (≤ 1024 bytes) |

Carga en `cargarWifiGuardado()` (líneas 203–222), junto a `ssid`/`pass`/
`ptok`/`apclave`, con los defectos de §2.2 si la clave no existe
(`prefs.getFloat("mdcapb", 9.0)`, etc.). Escritura en el POST con
`prefs.putString/putFloat/putBool/putInt`, en el mismo `prefs.begin/
prefs.end()` del handler. No hace falta reinicio tras guardar parámetros
(a diferencia del WiFi): los valores quedan en RAM y en NVS a la vez.

### 2.5 JSON de request y de response (exactos)

**POST /api/md2gcode** — acepta JSON o formulario (vía `campo()`), igual que
`/api/control` y `/api/wifi`. Todos los campos son opcionales: los que no
vienen se quedan como están (PATCH parcial). Para restablecer un campo a su
defecto, mandar su valor por defecto explícito.

Request (ejemplo completo):

```json
{
  "texto": "# Apunte\nTexto en *Markdown* para trazar.",
  "font": "mi-letra",
  "orientation": "portrait",
  "cap_body": 9.0,
  "cap_h1": 9.0,
  "cap_h2": 7.5,
  "cap_h3": 6.0,
  "cap_list": 5.0,
  "line_gap": 0.2,
  "margin_l": 0.0,
  "margin_r": 0.0,
  "margin_t": 0.0,
  "margin_b": 0.0,
  "merge_gap": 1.0,
  "jitter": false,
  "jitter_seed": null
}
```

Response 200 (éxito, refleja lo guardado):

```json
{"ok": true, "md2gcode": {"font": "mi-letra", "orientation": "portrait",
 "cap_body": 9.0, "cap_h1": 9.0, "cap_h2": 7.5, "cap_h3": 6.0, "cap_list": 5.0,
 "line_gap": 0.2, "margin_l": 0.0, "margin_r": 0.0, "margin_t": 0.0, "margin_b": 0.0,
 "merge_gap": 1.0, "jitter": false, "jitter_seed": null,
 "texto_bytes": 38, "texto_sha": "a1b2c3d4"}}
```

`texto_sha`: hash corto (p. ej. FNV-1a de 32 bits en hex) del texto guardado,
para que el script puente detecte si el texto cambió sin descargar el texto
entero. `texto_bytes`: longitud en bytes.

Errores: 401 `{"error":"no autorizado"}`, 403
`{"error":"origen no permitido"}`, 409 `{"error":"hay un trabajo en curso"}`,
400 `{"error":"parametro invalido: <nombre>"}`.

**GET /api/md2gcode** — exige token, igual que `apiStatus()`. Devuelve lo
mismo que el POST 200 pero con `"ok": true` y el objeto `md2gcode`. **No
devuelve el texto completo**: devuelve `texto_bytes` y `texto_sha`, y el
texto solo si cabe (≤ 1024 bytes) en un campo `texto` aparte. Motivo: el
buffer de respuesta es `paginaBuf[4096]` (línea 286); con el JSON de
parámetros (~450 bytes) más el texto escapado, un texto de 1024 bytes cabe
justo; uno mayor no. Si en el futuro el límite sube, el GET debe seguir
devolviendo metadatos y el texto por una ruta aparte.

---

## 3. El texto a trazar y la RAM de la ESP32

### 3.1 Límites reales medidos en el código

- `paginaBuf[4096]` (línea 286): buffer estático único para **toda**
  respuesta HTML o JSON. Un texto de 1024 bytes escapado a JSON puede
  ocupar hasta ~6 KB si tiene muchos caracteres de control o comillas
  (cada `"` → `\"`, cada control → `\u00XX`, 6 bytes). Por eso el GET no
  debe escapar el texto dentro del mismo `snprintf` sin comprobar antes
  que cabe.
- `grblRx[128]`, `lineaSerie[96]`, `ItemCola.texto[96]` (líneas 87–114):
  el resto del sketch trabaja con buffers de ≤ 128 bytes. Un texto grande
  no encaja en ninguna de sus estructuras.
- NVS (Preferences): cada valor string tiene un límite práctico de ~4 KB
  por entrada (página NVS de 4096 bytes); más de eso, `putString` falla.
  No verificado en este hardware: no se probó escribir 4 KB en NVS aquí.
- Heap: la v2.4 usa 59.304 bytes de RAM estática (18%) según el README;
  el heap libre se ve en `/api/status` (`sistema.heap_libre`). Suele quedar
  > 150 KB libres, pero el heap no es el problema: el problema es que
  **todo el código está escrito para buffers estáticos pequeños** y un
  texto de varios KB obligaría a `malloc` dinámico en el handler, justo lo
  que la v2.4 eliminó a propósito (sin `String` en rutas calientes).

### 3.2 Decisión

**Límite: 1024 bytes UTF-8 para el texto guardado en la ESP32.**
Cubre un título, una frase, una lista corta o un párrafo (~150–200
palabras en español). El POST que lo exceda devuelve 400:

```json
{"error":"texto demasiado largo: maximo 1024 bytes"}
```

**El texto completo NO vive en la ESP32.** El flujo normal es: el texto
vive en la computadora (archivo `.md` local). El panel guarda solo los
parámetros de render y, opcionalmente, un texto corto (≤ 1024 bytes) para
trazados rápidos de una frase. El script puente (§4) usa el `.md` local por
defecto y solo usa el texto del panel si se le pide explícitamente
(`--texto-del-panel`).

Alternativa descartada: guardar el texto en varios valores NVS
(`mdtexto0`, `mdtexto1`, …) o en SPIFFS/LittleFS. Añade fragmentación,
reescritura parcial y un GET paginado, para un beneficio que no existe:
la computadora ya tiene el texto y el panel no lo necesita para nada más
que mostrarlo. No se implementa.

---

## 4. Lado de la computadora: script puente

### 4.1 Nombre y argumentos

Nombre propuesto: `md2gcode_puente.py`, junto a `enviar_gcode.py` y
`md2gcode.py` en la computadora (no en la ESP32). No reutiliza el nombre
`enviar_gcode.py`: ese script sigue existiendo tal cual para enviar un
`.gcode` ya hecho.

```
python3 md2gcode_puente.py [--md archivo.md] [--texto-del-panel]
    [--api-url http://plotter-esp32.local] [--api-token TOKEN]
    [--broker test.mosquitto.org] [--job ID] [--salida-dir ./gcode]
    [--no-enviar] [--font ...] [--orientation ...]   (override local opcional)
```

- `--md`: texto en la computadora (defecto si existe: el `.md` que se le
  pase; si no se pasa ni `--md` ni `--texto-del-panel`, error).
- `--texto-del-panel`: en vez del `.md` local, usa el texto guardado en la
  ESP32 (GET `/api/md2gcode` → campo `texto`).
- `--no-enviar`: solo genera el G-code, no lo manda al plotter (para
  revisar antes).

### 4.2 Flujo paso a paso

1. **Leer parámetros del panel.** `GET {api-url}/api/md2gcode` con cabecera
   `X-Api-Token: TOKEN`. Si 401 → error "revisa el token del panel"
   (mismo mensaje que `revisar_api()` en `enviar_gcode.py`). Guardar el
   JSON en memoria; no escribir el token en ningún log ni archivo.
2. **Resolver el texto.** Si `--texto-del-panel`: usar `resp["md2gcode"]
   ["texto"]`; si viene vacío → error "no hay texto guardado en el panel".
   Si `--md`: leer el archivo local (UTF-8). El texto del panel y el del
   archivo nunca se mezclan: uno u otro.
3. **Resolver la fuente.** Si `font == "mi-letra"`, comprobar que existe
   `mi_letra.json` junto a `md2gcode.py` o en el directorio de trabajo
   (es lo que hace el motor, comentario en `md2gcode.py` líneas 630–633).
   Si no existe → error antes de renderizar. Para pruebas, la fuente
   sintética es `~/workspace/md2gcode-glyphs/ejemplo/mi_letra_ejemplo.json`.
4. **Renderizar.** Importar `md2gcode` como módulo (misma carpeta) y llamar
   a `convert()` — ver §4.3. Antes de llamar, aplicar los parámetros que no
   tienen flag de CLI: `set_page_margins(l, r, t, b)` (línea 372),
   `set_cap_heights({...})` (línea 683) y `set_line_gap_ratio(v)` (línea
   690). Los que sí tienen flag (`--font`, `--orientation`,
   `--merge-gap`, `--human-jitter`, `--jitter-seed`) se pasan como
   argumentos de `convert()` / `render_pages()`.
5. **Recoger el G-code.** `convert()` devuelve `List[Path]`: un `.gcode`
   por página (`{stem}.gcode` si es una página, `{stem}_pNNN.gcode` si son
   varias; `md2gcode.py` líneas 2717–2719). Guardar la lista.
6. **Comprobar el puente.** Reutilizar `revisar_api()` de
   `enviar_gcode.py` (`GET /api/status`, exige `grbl.listo`,
   `mqtt.conectado` y `trabajo.activo == false`). Si ya hay un trabajo
   activo → error, no enviar.
7. **Enviar página por página, como trabajos separados.** Por cada archivo
   `.gcode`, en orden: `validar()` sus líneas y `Remitente(broker,
   job).enviar(lineas)` con un `job` distinto por página
   (`{job}-p001`, `{job}-p002`, …). Entre página y página, la pluma queda
   donde terminó la anterior: el operador debe cambiar la hoja. El script
   debe avisar por consola "cambia la hoja y pulsa Enter" antes de cada
   página salvo la primera (o aceptar `--sin-pausa`).
8. **Fin.** Resumen: páginas enviadas, líneas totales, job ids. Salir 0.
   Cualquier error en los pasos 1–7 → salir distinto de 0 sin dejar un
   trabajo a medias (el `ABORT|job` ya lo hace `enviar_gcode.py` en su
   `except`).

### 4.3 Qué se reutiliza de `enviar_gcode.py` y qué hay que añadir

Reutilizar por importación (el archivo tiene guarda `if __name__ ==
"__main__"`, así que se puede importar sin ejecutar nada):

| De `enviar_gcode.py` | Uso en el puente |
|---|---|
| `limpiar()` y `validar()` | validar cada `.gcode` generado (límite 79 caracteres, ASCII, sin M0/M1) |
| `revisar_api(url, token)` | comprobar `/api/status` antes de enviar |
| `Remitente` (clase, con `enviar()`) | enviar cada página por MQTT con el protocolo v2 (START/LINE/END/ABORT/PREGUNTA, acks, no reenviar desde 0 tras reinicio) |
| `TOPICO_GCODE`, `TOPICO_ESTADO`, `TOPICO_ACK`, `TOPICO_CONTROL`, `BROKER_DEF`, `MAX_LINEA` | constantes del protocolo, sin duplicarlas |
| `main()` | **no** se reutiliza: el puente tiene su propio `main()` y sus argumentos |

Añadir (nuevo código, solo en `md2gcode_puente.py`):

- `leer_parametros_panel(api_url, token)` → dict (GET `/api/md2gcode`,
  `urllib.request` con cabecera `X-Api-Token`, mismo estilo que
  `revisar_api()`).
- `render_con_parametros(texto_md, params, salida_dir)` → `List[Path]`:
  importa `md2gcode`, llama a los tres setters (§4.2 paso 4) y a
  `convert()` con `font`, `orientation`, `merge_gap`, `human_jitter` y
  `output_format="gcode"`. Ojo: los setters tocan globales del módulo
  (`CAP_H`, `LINE_GAP_RATIO`, `MARGIN_*`), así que no son seguros para
  hilos; el puente es monohilo, no es problema.
- `enviar_paginas(archivos, broker, job_base, api_url, token)` → bucle del
  paso 7, con la pausa de cambio de hoja.
- Validación local de que `font` está en la lista cerrada antes de llamar
  a md2gcode (defensa en profundidad; el panel ya lo validó).

No hay que tocar `enviar_gcode.py` ni `md2gcode.py`.

### 4.4 Dependencias

Las mismas que ya existen: `paho-mqtt` (remitente) y lo que pida md2gcode
(`numpy`, `matplotlib` para LaTeX, `reportlab` solo si se genera PDF — aquí
no). El token se pasa por `--api-token` o variable de entorno
`PLOTTER_TOKEN`; nunca se guarda en el repo ni en el `.md`.

---

## 5. Flujo de datos completo (punta a punta)

```
1. Usuario (navegador / curl)
     POST /api/md2gcode  {font, orientation, cap_body, ..., texto?}
     ── HTTP, cabecera X-Api-Token ──▶ ESP32 (panel, puerto 80)
     ESP32 valida → guarda en Preferences (namespace "plotter", claves md*)
     ◀── 200 {"ok": true, "md2gcode": {...}} ──

2. Computadora — md2gcode_puente.py
     GET /api/md2gcode (X-Api-Token) ──▶ ESP32 ──▶ JSON de parámetros
     Lee texto: archivo .md local (normal) o texto del panel (≤ 1024 B)
     Importa md2gcode → set_page_margins / set_cap_heights /
     set_line_gap_ratio → convert(texto, font, orientation, merge_gap, ...)
     ──▶ 1..N archivos .gcode (uno por página, 175×210 mm)

3. Computadora — enviar_gcode.py (importado por el puente)
     validar() cada .gcode (≤ 79 car., ASCII, sin M0/M1)
     GET /api/status → GRBL listo, MQTT conectado, sin trabajo activo
     MQTT (broker, puerto 1883) ──▶ START|job|total, LINE|seq|gcode,
     END|job ──▶ ESP32
     ◀── acks: inicio:, ok:, fin:, ultimo-ok: ──

4. ESP32 (puente v2.4, sin cambios en esta parte)
     Cola (TAM_COLA 32) → limpiarGcode() → Serial2 115200
     ──▶ Arduino UNO (GRBL 1.1f, Grbl_Pen_Servo, pluma por Z)
     ◀── ok / <Idle> / ALARM: ──
     MQTT ──▶ ack al remitente; fin solo tras <Idle> real

5. Mecánica: CNC Shield V3, drivers X/Y, servo SG90 en Z+ (D11).
   El G-code de md2gcode ya trae la pluma arriba/abajo como movimientos
   en Z (firmware Grbl_Pen_Servo), no como M3 S...
```

Suposición explícita repetida: el paso 2 (render) corre **solo** en la
computadora. La ESP32 no ve Markdown ni PDF ni fuentes; solo guarda
parámetros y mueve bytes de G-code por MQTT/serie.

---

## 6. Seguridad

### 6.1 Qué protege el token en las rutas nuevas

- Sin token válido no hay GET ni POST a `/api/md2gcode`: `autorizadoWeb()`
  devuelve 401 antes de leer o escribir nada (mismo orden que `apiStatus`
  / `apiControl` / `apiWifi`).
- El token no viaja en la URL en uso normal (cabecera `X-Api-Token`); las
  vías `?token=` / `tok` / cookie existen para el formulario HTML, y el
  script puente no debe usarlas (la URL queda en logs del proxy/navegador).
- `origenOk()` frena CSRF desde un navegador: un POST con `Origin` de otro
  sitio da 403. (Solo vale contra navegadores; ver §6.2.)
- El texto guardado no se ejecuta: es Markdown que se renderiza en la
  computadora, y el G-code resultante pasa por `validar()` (79 car.,
  ASCII imprimible, sin `$?!~%` al inicio, sin M0/M1) antes de enviarse.
- Cambiar parámetros con un trabajo en curso da 409 (`hayTrabajo()`),
  igual que cambiar el WiFi.

### 6.2 Qué NO protege (qué puede hacer alguien con acceso a la red local)

- **HTTP sin TLS.** El token viaja en claro por la red local. Quien pueda
  capturar tráfico (o esté en la misma WiFi) lo lee y lo reutiliza. Esto ya
  es así en toda la v2.4; las rutas nuevas no lo empeoran ni lo arreglan.
  No hay forma limpia de poner HTTPS en el `WebServer` de la ESP32 sin
  certificados.
- **Con el token, control total del panel**: cambiar WiFi (`/api/wifi`),
  pausar/resetear el plotter (`/api/control`), cambiar los parámetros de
  md2gcode y leer el texto corto guardado. No hay roles ni permisos por
  ruta: un solo token lo abre todo.
- **Sin el token, pero en la red local**: `origenOk()` no frena a `curl`,
  Python o cualquier cliente que no mande `Origin` (devuelve `true` si no
  hay cabecera). La única barrera real es el token. En modo AP, además,
  la clave del AP vale como token (`autorizadoWeb()`, líneas 325–330):
  quien entra a la red `Plotter-ESP32` ya está dentro del panel.
- **MQTT sin auth ni TLS** (`test.mosquitto.org:1883`, tópicos predecibles
  `xerphy/plotter/...`): cualquiera puede publicar G-code falso o acks
  falsos, o leer el trabajo. El README ya lo advierte ("SOLO PARA
  PRUEBAS"). Las rutas nuevas no tocan MQTT, pero el G-code que mandan
  viaja por ese canal.
- **Sin límite de intentos ni caducidad del token.** No hay rate limiting
  ni bloqueo por fuerza bruta; el token es fijo hasta que se borra el NVS
  (`borrar` por serie). Si se filtra, hay que borrar Preferences y
  regenerarlo (no hay endpoint para rotarlo; es una mejora pendiente, no
  parte de este diseño).
- **El texto guardado es visible para quien tenga el token** (GET). No
  guardar en el panel textos que no se quieran exponer en la red local.
  La fuente real (`mi_letra.json`) nunca sale de la computadora: el panel
  solo guarda el nombre `"mi-letra"`, no los glifos.

---

## 7. Riesgos y límites: lo que NO se puede implementar limpio desde el panel

1. **Márgenes, tamaños de letra e interlineado no tienen flag de CLI en
   md2gcode.** `MARGIN_*` (líneas 335–338), `CAP_H` (líneas 654–662) y
   `LINE_GAP_RATIO` (línea 665) son globales del módulo que solo se
   cambian con `set_page_margins()` (línea 372), `set_cap_heights()`
   (línea 683), `set_line_gap_ratio()` (línea 690) o desde la GUI. El
   puente **tiene** que importar md2gcode como módulo; no se puede hacer
   solo llamando a `md2gcode.py` por línea de comandos. Si algún día se
   añade un flag `--cap-body` al CLI, el puente se simplifica; hasta
   entonces, la importación es obligatoria y hay que documentarla.
2. **El texto largo no cabe en la ESP32.** Límite de 1024 bytes (§3). Un
   apunte de varias páginas no se guarda en el panel: vive en la
   computadora y el panel solo guarda los parámetros. Esto es una decisión
   de diseño, no un bug a corregir.
3. **No hay vista previa.** El panel no puede mostrar cómo quedará el
   trazado: no renderiza, no tiene la fuente y no genera PDF. La
   verificación visual se hace en la computadora (`--output-format pdf`
   o `--no-enviar` + revisar el `.gcode`). No fingir una previsualización
   en el panel.
4. **Varias páginas = varios trabajos MQTT.** `convert()` devuelve un
   `.gcode` por página y el protocolo v2 no tiene "multi-página": cada
   página es un `job` distinto con su propio START/END. Entre páginas hay
   que cambiar la hoja a mano. No hay forma de que la ESP32 lo haga solo.
5. **El panel no sabe si la fuente existe en la computadora.** Valida el
   nombre contra la lista cerrada, pero `mi-letra` sin `mi_letra.json` en
   la PC falla en el render, no en el POST. El error aparece en el script
   puente, no en el panel. Aceptado: el panel no puede saberlo.
6. **Sin cola de trabajos de md2gcode.** Si dos personas (o dos
   ejecuciones del puente) mandan parámetros a la vez, la última escritura
   gana y no hay bloqueo. El 409 de `hayTrabajo()` solo protege mientras
   un trazado está en curso, no mientras otro cliente está renderizando.
7. **Los parámetros no llevan versión.** Si el panel guarda `cap_body` y
   luego se actualiza md2gcode con otra semántica, no hay forma de saber
   con qué versión se guardaron. Mitigación barata: incluir
   `"version": "2.4"` del firmware en el GET (ya existe en `/api/status`)
   y que el puente registre en su log los parámetros usados en cada job.
8. **NVS no es para escrituras frecuentes.** Cada POST escribe en flash.
   Cambiar parámetros 100 veces al día no rompe nada a corto plazo (NVS
   hace wear leveling), pero no es una base de datos: no guardar ahí el
   historial de trabajos ni el texto completo.
9. **La orientación landscape no cambia el papel físico.** Solo gira el
   área de 175×210 a 210×175 mm. La hoja de libreta sigue siendo la misma;
   si la hoja no cabe girada en la máquina, el trazado se recorta por
   `AREA_W/AREA_H` en silencio (los puntos se limitan con `_clamp` en el
   motor). El panel no puede detectar el tamaño real de la hoja.

---

## 8. Cómo verificar que el sketch sigue compilando

No se compiló nada en este diseño (tarea de solo lectura). Cuando se aplique
el cambio, compilar con el `arduino-cli` que ya existe en este entorno:

```bash
~/workspace/.tools/arduino-cli/arduino-cli \
  --config-file ~/workspace/.tools/arduino-cli/arduino-cli.yaml \
  compile --fqbn esp32:esp32:esp32 \
  --offline \
  ~/workspace/plotter-v2.4-final/esp32_plotter_bridge/esp32_plotter_bridge.ino
```

Verificado en este entorno (solo lectura, sin compilar):

- `arduino-cli` 1.6.0 en `~/workspace/.tools/arduino-cli/arduino-cli`.
- Config en `~/workspace/.tools/arduino-cli/arduino-cli.yaml` (data y user
  bajo `~/workspace/.tools/arduino-cli/`).
- Core ESP32 **3.3.13** instalado:
  `~/workspace/.tools/arduino-cli/data/packages/esp32/hardware/esp32/3.3.13/`
  (el que usa la v2.4 según el README).
- Librería **PubSubClient 2.8** instalada:
  `~/workspace/.tools/arduino-cli/user/libraries/PubSubClient/`
  (`library.properties` dice `version=2.8`).
- El sketch ya tiene un directorio `build/esp32.esp32.esp32/` de una
  compilación anterior; compilar encima es normal, no hay que borrarlo.

Advertencia: `arduino-cli core list` / `lib list` fallan ahora mismo en este
entorno porque intentan descargar el índice y el proxy devuelve un error
TLS (`tls: first record does not look like a TLS handshake`). Por eso el
comando lleva `--offline`: el core y la librería ya están instalados en
local y no hace falta descargar nada. Si `--offline` no basta, compilar con
el IDE de Arduino con el mismo core 3.3.13 y PubSubClient 2.8.0.

Criterio de aceptación: compilación limpia, sin errores ni warnings nuevos,
y tamaño parecido al de la v2.4 (1.013.085 bytes de flash, 77%; 59.304 bytes
de RAM, 18%). Un aumento de unos pocos KB por las rutas nuevas es normal;
un salto grande indica que algo (p. ej. un buffer o `String`) se coló.

---

## 9. Resumen de cambios (para aplicar en una copia aparte, no aquí)

**En el sketch** (`esp32_plotter_bridge.ino`, copia aparte):

1. Globales nuevas (§2.3) junto a `wifiSsid`/`wifiPass` (líneas 119–122).
2. Carga en `cargarWifiGuardado()` (líneas 203–222) y claves NVS nuevas
   (§2.4).
3. Helper `valorJsonNum()` para números/booleanos en JSON (nuevo;
   `valorJson()` solo lee strings).
4. Handlers `apiMd2gcodeGet()` / `apiMd2gcodePost()` con el orden
   `cors()` → `autorizadoWeb()` → `origenOk()` → `hayTrabajo()` →
   validación → guardar → responder.
5. Registro de las 3 rutas en `configurarServidorWeb()` (§2.1) y añadir el
   endpoint al array de `apiStatus()`.
6. Hash FNV-1a del texto para `texto_sha` (helper nuevo, ~10 líneas).

**En la computadora** (archivos nuevos, el repo del plotter no se toca):

1. `md2gcode_puente.py` (§4): lee parámetros, renderiza con md2gcode
   como módulo, envía con `enviar_gcode.py` importado.
2. Nada que cambiar en `enviar_gcode.py` ni en `md2gcode.py`.

**No verificado leyendo el código (decirlo claro):**

- Que un string NVS de 1024 bytes se escriba y lea bien en esta ESP32
  (límite práctico de NVS por entrada no probado aquí).
- Que el heap libre en marcha deje margen para el `snprintf` del GET con
  el texto incluido (depende del trabajo en curso; `/api/status` lo muestra
  en `sistema.heap_libre`).
- La compilación con las rutas nuevas (el comando está en §8; no se ejecutó
  por ser tarea de solo lectura).
