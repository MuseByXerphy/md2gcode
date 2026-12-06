# Revisión de ChatGPT — md2gcode modular (2026-12-06 00:03 CST)

Chat: https://chatgpt.com/c/6b14f91c-0624-83ea-9745-d17cc20edbcc
Veredicto: **NO APTO todavía** para publicar el repo privado con la
integración presentada como terminada. MATIZ (sección 6): para crear
el repo privado como espacio de trabajo SÍ lo considera APTO; la
integración ESP32 queda pendiente de aprobación hasta resolver A1, A2,
A3 y probarla con hardware real. No rehacer el motor.
Sin fallos críticos demostrados.

## Equivalencia

Geométrica y de contenido muy bien respaldada; identidad binaria
absoluta, no. G-code byte a byte exacto; streams PDF idénticos token
a token (evidencia fuerte de geometría, orden de dibujo, valores).
Archivo PDF completo no idéntico: metadatos/ID (64 B). La afirmación
debe limitarse a "equivalencia de salida demostrada para los casos
probados". Recomienda prueba de estructura completa del PDF
(páginas, MediaBox/CropBox, rotaciones, recursos, fuentes, streams,
metadatos por separado) + hashes SHA-256 de ambos PDF.
Fuente real: hashes/conteos, no reproducible sin ella; privacidad
coherente (fuente sintética de 3 glifos en el paquete).

## Panel ESP32

15 parámetros correctos en diseño (rangos explícitos, 400 en vez de
recortar, copias temporales, todo o nada). Auth en buen orden
(cors, autorizadoWeb, origenOk, hayTrabajo), pero el diff no incluye
la implementación de autorizadoWeb()/origenOk()/cors(), así que no
puede certificar la comparación del token ni el CORS. HTTP sin TLS:
el token viaja sin cifrar; solo red de confianza, documentarlo.

### Altos
- A1. Parser JSON artesanal en el sketch (buscarClaveJson, valorJsonNum,
  jsonStrLen, campoPresente, esCuerpoJson, campoNum, campoBool; diff
  líneas 199–319). No es un parser: claves duplicadas, claves en
  anidadas, JSON malformado, sufijos numéricos inválidos (strtod).
  Corrección: usar ArduinoJson, deserializar una vez, raíz objeto,
  tipos, rechazar duplicados, documento íntegro; validar sobre objeto
  temporal. No ampliar el parser actual.
- A2. BLOQUEANTE. Archivo temporal con nombre predecible en el puente
  (md2gcode_puente.py líneas 5530–5549): tmp_md = salida_dir /
  f"{nombre_base}.md"; puede sobrescribir el Markdown original y
  borrarlo en el finally. tempfile está importado y no se usa.
  Corrección: tempfile.NamedTemporaryFile() o mkstemp(), nombre único.
- A3. Validación incompleta de los 15 parámetros en el puente
  (líneas 5473–5495, 5634–5655): solo comprueba font. No valida
  orientation, 5 alturas, line_gap, 4 márgenes, merge_gap, tipo/rango
  de jitter y jitter_seed; los overrides de CLI tampoco pasan por
  validación común. Corrección: validar_parametros() para HTTP y CLI,
  antes de render_con_parametros(); rechazar NaN, Inf, booleanos donde
  van números y fuera de rango.

### Medios
- M1. jsonStrLen() cuenta \uXXXX como 1 byte (é = 2 B en UTF-8).
  Corrección: longitud del texto ya decodificado por un parser.
- M2. Sin límite de tamaño del cuerpo HTTP completo (solo texto 1024 B).
  Corrección: limitar recepción, 413.
- M3. No se comprueban resultados de putString/putFloat/putBool/putInt
  en NVS; puede dar 200 sin guardar. Corrección: comprobar y no dar 200
  hasta confirmar.
- M4. Token expuesto en argumentos (--api-token visible en ps/historial).
  Corrección: PLOTTER_TOKEN principal o getpass.
- M5. HTTP sin cifrado (token). Corrección: documentar red de confianza.
- M6. No se verifica texto_bytes/texto_sha del panel. Corrección:
  comprobar longitud y hash (FNV-1a) del texto UTF-8 recibido.
- M7. Sin control de concurrencia en config global. Corrección:
  documentar no concurrente; fase 2 PageConfig.
- M8. Validación insuficiente de campos por coordenadas (fields.py
  1685–1721): NaN/Inf/límites no comprobados, sustituciones silenciosas.
- M9. Excepciones de transporte incompletas en el puente. Corrección:
  separar HTTP/URL/JSON/MQTT/validación.
- M10. No se verifica que el servidor persistió la config (sin lectura
  de verificación tras escribir NVS).

### Bajos
- B1. README no describe la integración ESP32 (arquitectura, 15
  parámetros, GET/POST, códigos, token, puente, MQTT, --texto-del-panel,
  --no-enviar, multipágina, seguridad, recuperación). Corrección:
  añadir el apartado. También dejar claro que el repo no incluye el
  firmware completo original, solo el diff.
- B2. 19 módulos declarados vs 21 archivos en md2gcode/.
- B3. Dependencias opcionales mezcladas (matplotlib obligatorio aunque
  el README contempla funcionar sin él; tkinter no va por pip).
  Corrección: grupos base/PDF/LaTeX/GUI/ESP32.
- B4. Formatos desconocidos caen silenciosamente a G-code (api.py
  643–644, 790–792). Corrección: ValueError.
- B5. Lectura de Markdown con errors="replace" (api.py 655).
  Corrección: UTF-8 estricto por defecto.
- B6. Fallback de fuente poco explícito para trabajos físicos
  (fonts.py _load_custom_font). Corrección: modo estricto en el puente
  que no envíe G-code si la fuente pedida no cargó.
- B7. Stroke en anotaciones sin importar (fields.py 1656). Corrección:
  importar desde model.py; comprobar con mypy/pyright.
- B8. tempfile importado y sin uso en el puente (líneas 5403–5411).
- B9. Sin documentación de recuperación de trabajos parciales (páginas
  como jobs independientes; ABORT no revierte páginas ya trazadas).

## Arquitectura / dependencias / errores

División modular aprobada (19/21 módulos, no volver al monolito).
BLANCO nativo, jitter por bloque y trazo realista: correctos.
Config global (config.py 1493–1603): principal deuda; no bloquearía el
primer repo, pero documentar que no es seguro para concurrentes.
requirements: reportlab 5.1.3, numpy 2.5.5, mistune 3.4.0,
hershey-fonts 2.1.0, matplotlib 3.11.2, pypdf 7.2.0. Falta matriz de
CI (Python 3.12+). api.convert: errors="replace", formatos desconocidos
a G-code, fallback a sans. fields.py sustituye valores malos por
defectos sin avisar. Puente: except (RuntimeError, ValueError, OSError)
no cubre todo el transporte.

## Checklist sección 6 (imprescindible antes del repo)

Corregir temp del puente (A2); parser JSON real (A1); UTF-8 y texto
decodificado; límite cuerpo HTTP; validar 15 parámetros en puente;
comprobar puts NVS; verificar que no hay fuentes reales, escaneos ni
credenciales; verificar que .gitignore excluye lo privado (ChatGPT no
pudo verificarlo: el .gitignore NO estaba en el paquete); añadir
LICENSE o dejar explícito repo privado restringido.
Recomendado después: etiqueta 2.0.0; tests unitarios de los 15
parámetros; tests de JSON malformado/duplicados/Unicode/cuerpos
grandes; hardware real; ciclo completo panel→puente→MQTT→plotter;
desconexión/recuperación; CI Python 3.12+; separar dependencias;
documentar integración; PageConfig fase 2; regresión de fields;
docs de seguridad y recuperación.
Conclusión: no tocar la arquitectura del motor; tres intervenciones
prioritarias (parser+HTTP del ESP32; temp+validación del puente;
pruebas de integración y docs). Conservar las 15 pruebas de
equivalencia como regresión.

## Verificación propia de Muse (2026-12-06 00:05)

ChatGPT no pudo verificar el .gitignore porque no estaba en el
paquete. Lo revisé: `~/workspace/md2gcode-modular/.gitignore` excluye
__pycache__/, *.py[cod], *.pdf, *.gcode, out/, gcode/, .venv/,
*.egg-info/, build/, dist/ — pero NO excluye mi_letra.json,
mi_letra*.json, escaneos ni plantilla.*. El README dice que el usuario
ponga su mi_letra.json junto al paquete, así que su letra real podría
subirse por accidente. Hay que añadir /mi_letra.json, /mi_letra*.json,
/escaneo*, /plantilla.* (como en el repo de glyphs) e incluir el
.gitignore en el paquete de revisión. Tampoco hay LICENSE ni
SECURITY.md en md2gcode-modular (pendiente de decidir).
