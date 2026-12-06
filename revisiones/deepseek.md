# Revisión de DeepSeek — md2gcode modular (2026-12-06 00:03 CST)

Chat: https://chat.deepseek.com/a/chat/s/d4b95c1e-115e-4bbc-b29a-21f252834c56
Veredicto: **NO APTO (en el estado del paquete entregado)**.
Causa principal: DeepSeek solo leyó el primer 43% del archivo
("Length limit reached"), se cortó en jitter.py y no vio las secciones
D (pruebas), E (diff del sketch) ni F (puente) ni 8 módulos. El paquete
SÍ los contiene (verificado: D en línea 4485/4591, E en 5009, F en
5376, módulos presentes); es un límite de lectura de DeepSeek, no un
paquete incompleto. Se le reenvió la parte 2 con lo que no leyó.

## Hallazgos reales (de lo que sí leyó)

### Crítica
- C1. Paquete "incompleto" (falso: es su límite de lectura; ver arriba).

### Alta
- A1. Cache de _custom_layout no incluye seed. fonts.py: key =
  (text, cap_h), variante depende de seed. Al cambiar seed se reutilizan
  variantes viejas. Corrección: key = (text, cap_h, seed) o invalidar
  cache al cambiar jitter.
- A2. _rotate_pts anota Stroke sin importarlo. fields.py (importa solo
  Segment). Corrección: from .model import Segment, Stroke.
- A3. carta.py no valida el tamaño de página de entrada. fit_pdf /
  --carta-completa asumen 175×210 o 189.9×251.4 sin comprobarlo.
  Corrección: leer mediabox, tolerancia ±0.5 mm, abortar si no coincide.
- A4. README afirma "PDF idéntico" cuando la evidencia dice "idéntico
  salvo metadatos". Corrección: "G-code byte a byte idéntico; streams
  del PDF idénticos token a token; el archivo difiere solo en metadatos
  (fechas e ID, ~64 bytes)".
- A5. Contradicción README ("constantes no tocadas") vs config.py
  (MARGIN_L = 0#5.0, LINE_GAP_RATIO 0.2 #0.55, CAP_H #9 #7.5...).
  VERIFICADO: es FALSA ALARMA. El original md2gcode.py tiene las
  mismas líneas literales (líneas 335–338, 653, 663): MARGIN_L = 0#5.0,
  LINE_GAP_RATIO = 0.2 #0.55, etc. El coordinador copió el original
  tal cual. Solo hay que aclararlo en el README (los "#5.0" son
  comentarios viejos del original, no cambios).

### Media
- M1. api.convert imprime siempre ([OK]...). Corrección: verbose=False
  o logging; la GUI pasa verbose=False.
- M2. parse_gcode_strokes asume pen-down = G1 con Z <= PEN_DOWN_Z.
  Si writers emite G0 Z0 no lo detecta. Corrección: comprobar el
  contrato con writers.py; aceptar G0/G1 si hace falta.
- M3. requirements.txt: versiones no verificables. Corrección: adjuntar
  pip freeze del entorno donde se corrió la equivalencia.
- M4. render_pages/convert silencian font_key desconocido (cae a sans).
  Corrección: warnings.warn o ValueError en la API.
- M5. Estado global mutable no thread-safe (config.py, _configure_page).
  Corrección: documentar "no usar desde hilos"; fase 2 PageConfig.

### Baja
- B1. _CUSTOM_FONT_CACHE no se invalida si el JSON cambia en disco.
  Corrección: cachear por (ruta, mtime, size) o clear_font_cache().
- B2. _scfg en TextEngine queda obsoleto si cambia self.jitter.
  Corrección: recalcular o no cachearlo.
- B3. README dice "19 módulos" pero la estructura lista 21.
- B4. La GUI no expone --font-path, --blank ni --output-format pdf.
  Corrección: documentarlo como limitación o añadir los campos.
- B5. carta.py no maneja PDFs cifrados ni corruptos. Corrección:
  capturar PdfReadError/FileNotDecryptedError.
- B6. ai_prompt.py desactualizado ("mi_letra.json junto a md2gcode.py").
  Corrección: "junto al paquete md2gcode/ o en la carpeta actual".
- B7. Faltan .gitignore y LICENSE en el paquete (el README los menciona).
  Corrección: adjuntarlos; el .gitignore es necesario.

## Parte 2 (2026-12-06 00:09 CST)

Se reenvió la parte 2 (E, F, D, módulos restantes) al mismo chat.
DeepSeek leyó solo el primer 76% de la parte 2: leyó E, F, D,
jitter.py, latex.py y layout.py completos; markdown.py cortado justo
después de `def _text_of(node) -> str:`; model.py, optimize.py,
pen.py, plots.py y writers.py siguen sin aparecer en ninguno de los
dos archivos. Veredicto actualizado: **NO APTO (todavía), pero por
poco**.

### Panel (E y F) — verificado por DeepSeek
- Auth: X-Api-Token en cabecera, nunca en URL; 401 sin token o mal;
  origenOk() 403 extra (CSRF). Token 32 hex, NVS ptok. autorizadoWeb()
  no está en el diff: no verificable si es comparación en tiempo
  constante (riesgo bajo en ESP32 con latencia de red).
- 15 parámetros todos validados (font enum 10, orientation enum,
  5 caps 3–15, line_gap 0–1, 4 márgenes 0–30, merge_gap 0–5, jitter
  bool estricto, jitter_seed 0–2³¹-1 o null, isfinite). Campos
  desconocidos se ignoran (estilo PATCH; un typo no se rechaza, bajo).
- Límite 1024: jsonStrLen cuenta desescapado antes de extraer; form
  arg().length() > 1024 → 400. Bug N2 (media): \uXXXX contado como 1
  (é = 2 B en UTF-8): 1024 \u00e9 dan 1024 pero son 2048 B; strncpy
  trunca seguro, texto corrupto. No rechaza bytes UTF-8 inválidos.
- hayTrabajo() → 409 en GET y POST; el puente falla rápido (código 2).
  TOCTOU N5 (media): entre revisar_api y Remitente.enviar no hay
  re-chequeo de 409; si otro trabajo empieza en medio, se envían
  líneas concurrentes. Mitigación: revisar_api antes de cada página o
  que el ESP32 rechace líneas si hayTrabajo(). Sin idempotencia,
  timeout ni cancelación.
- NVS: token, font, orient, texto, 11 floats, jitter, seed en claro
  (NVS sin cifrar por defecto; documentar). Al arrancar se corrigen
  font/orient corruptos; los floats NO se revalidan (isfinite/rango)
  al leer. MQTT: sin credenciales en NVS desde el diff.
- Puente: token por --api-token o PLOTTER_TOKEN, nunca en URL ni logs.
  Sin subprocess/os.system. tmp_md con nombre predecible: sin path
  traversal, se borra en finally; puede sobrescribir y borrar un foo.md
  existente en salida_dir (B13, bajo para DeepSeek; ChatGPT lo marcó
  bloqueante A2). abortar_job MQTT 1883 plano sin user/pass (N4, media):
  cualquier host en LAN puede publicar G-code; mitigar con TLS 8883 +
  user/pass + ACL o documentar modelo de amenaza. Overrides CLI sin
  rango (--cap-body 100 pasa a set_cap_heights, B12). input() entre
  páginas bloquea CI/cron (--sin-pausa lo evita).
- Contrato de campo() (preexistente, no en el diff): debe unescapear
  JSON (\n, \", \\, \uXXXX); si no, el texto se corrompe en silencio
  (medio, confirmar en el sketch v2.4).

### Equivalencia (D + módulos)
- probar_equivalencia.py: G-code bytes, streams PDF SHA-256 por página,
  norm_pdf_bytes sustituye fechas e ID, mediabox, trazos/bbox, Carta
  (páginas, mediabox, offsets, SHA), 6 casos borde (vacío, tabla 60
  filas, BLANCO40, landscape, fuente ausente, LaTeX sin matplotlib),
  fuente real solo hashes/conteos. Correcto.
- Falta crítica: el test NO registra el SHA-256 del original
  (md2gcode.py, run_realista.py, to_notebookCarta.py); sin hash no hay
  reproducibilidad. Tampoco pip freeze ni versión de Python.
- A5 SIGUE sin resolverse para DeepSeek (no tiene el original). PERO
  MUSE LO VERIFICÓ DIRECTAMENTE: el original md2gcode.py tiene las
  mismas líneas literales (335–338, 653, 663): MARGIN_L = 0#5.0,
  LINE_GAP_RATIO = 0.2 #0.55, CAP_H con #9 #7.5 etc. Es falsa alarma;
  los comentarios son históricos del original. La corrección es
  documentarlo y añadir el hash del original al test (ítem 2).
- Cobertura: faltan Unicode fuera de Latin-1 (emoji, CJK) y CRLF.

### Confirmaciones y degradaciones
- A1 degradado a Baja: no es bug en uso actual (TextEngine nuevo por
  llamada, _layout_cache vacío); solo si se reutiliza un TextEngine
  cambiando seed.
- A2 confirmado en fields.py, latex.py y fonts.py (Stroke sin importar;
  con `from __future__ import annotations` no rompe, pero flake8/pyright
  lo marcan). Baja.
- M2 (parse_gcode_strokes asume G1): no verificable sin writers.py.
- M5 confirmado: _configure_page al inicio de render_pages,
  config.AREA_W/MARGIN_*/CAP_H mutables; cli_realista muta
  config.BASE_AREA_W/H. Media.

### Fallos nuevos (parte 2)
- N1 Media. Overshoot de jitter sin clamp final: humanize_glyph_points
  pone out[-1] = (x1 + ux*ext, y1 + uy*ext) sin clamp; fonts.segments
  hace clamp ANTES de llamar, no después. Con overshoot_amp=0.25,
  scale=cap_h/5=1.8, ext hasta 0.45 mm; con margen 0 el G-code puede
  salir con X negativa. En cli_realista (márgenes 1 mm) no se dispara;
  en el CLI del motor con --human-jitter sí. Corrección: clamp final.
- N2 Media. jsonStrLen subestima \uXXXX (ver 2.3).
- N3 Media. Fila de tabla más alta que la página: layout.py _table, si
  row_h > CY1-CY0 hace _flush y luego dibuja la fila igualmente con
  y_bot por debajo de CY0. Corrección: tras _flush, cortar la fila
  (o truncar celdas) con aviso.
- N4 Media. MQTT sin TLS ni auth en abortar_job (ver 2.6).
- N5 Media. TOCTOU revisar_api → Remitente.enviar (ver 2.4).
- B8 Baja. latex.py _zs_thin: np.roll envuelve en bordes; pad de 4 px
  lo mitiga. Informativo.
- B9 Baja. layout.py _plot_block: si la gráfica no cabe, return
  silencioso sin aviso.
- B10 Baja. Typo «desplazamine to extra» en docstring de
  pressure_drift (jitter.py).
- B11 Alto no verificable. markdown.py cortado: no se puede evaluar
  parse_md, _parse_coords_block, _parse_plot_block (parser de entrada).
- B12 Baja. Override --cap-body 100 sin rango.
- B13 Baja. tmp_md puede sobrescribir/borrar foo.md existente.
- B14 Baja. _plot_block: título dibujado tras avanzar h_mm; total_h
  lo incluye; _fits puede pasar y el título quedar apretado al borde.
- No verificables (módulos ausentes): pen.py (footer/showPage,
  trazo realista), writers.py (formato Z0.0/Z0, afecta a
  parse_gcode_strokes), optimize.py (merge_gap=1.0, jitter),
  model.py (tipos base), plots.py, markdown.py (resto).

### Lista corta parte 2 (bloqueante)
1. Adjuntar el resto: markdown.py completo, model.py, optimize.py,
   pen.py, plots.py, writers.py.
2. Añadir SHA-256 del original al output de probar_equivalencia.py y
   al README.
3. Resolver A5 (verificado por Muse: falsa alarma; documentar y
   borrar los comentarios #5.0/#0.55 si son históricos, o restaurar).
4. Corregir N1 (clamp final en humanize_glyph_points).
5. Corregir N2 (contar \uXXXX como bytes UTF-8).
6. Confirmar el contrato de campo() para JSON (unescape).
7. Verificar requirements.txt contra PyPI y adjuntar pip freeze.
8. SECURITY.md o sección README: token/config en NVS sin cifrar,
   MQTT 1883 plano sin auth en abortar_job, modelo de amenaza LAN.
Recomendado: N4/N5 (TLS+auth MQTT o documentar LAN aislada;
re-chequear 409 antes de cada enviar), N3 (cortar fila con aviso),
importar Stroke en fields/latex/fonts, A1 (seed en clave, defensivo),
NVS al arrancar (isfinite/rango), puente (validar overrides CLI,
tempfile.NamedTemporaryFile), casos borde (CRLF, Unicode no Latin-1,
--font-path inválido, dos render_pages con seed distinta),
.gitignore + LICENSE. Después: PageConfig fase 2, GUI, B1/B2, B5.

Token en cabecera, nunca en URL; comparación en tiempo constante;
no exponer sin TLS; CORS sin * con credenciales; rate limit.
Validar los 15 parámetros en sketch Y puente; rechazar NaN/Inf;
campos desconocidos rechazados o ignorados explícitos.
Límite de texto antes de parsear; 413 claro, no truncar.
Job concurrente: máquina de estados, 409, timeout, cancelación,
idempotencia por id de petición; que el estado no quede bloqueado.
NVS sin cifrar por defecto: documentarlo, validar valores al arrancar.
MQTT: credenciales fuera de Git, TLS si no es local, ACL de tópicos;
el puente no debe construir G-code concatenando texto del usuario;
tempfile sin path traversal; sin subprocess shell=True; límite de
tamaño del G-code y confirmar recepción.

## Checklist de DeepSeek (bloqueantes antes del repo)

Adjuntar los 8 módulos + pruebas + diff + puente (hecho en parte 2);
resolver A5 (aclarar valores del original — verificado, es falso
positivo); A4 (precisar "idéntico"); A1, A2, A3; verificar M3 (pip
freeze); adjuntar .gitignore y decidir LICENSE; SECURITY.md o sección
sobre token, NVS y credenciales MQTT.
Recomendado: B3, B6, M1, M2, M4, M5.
Después: fase 2 PageConfig, GUI, B1/B2, B5, tests de concurrencia y
hardware, CI.

## Parte 3 (2026-12-06 00:14 CST) — VEREDICTO FINAL

DeepSeek leyó la parte 3 completa (sin aviso de límite). Veredicto
final: **NO APTO (todavía), pero a una corrección de distancia**.
Con parte 1+2+3 el paquete md2gcode/ queda cubierto (los 21 archivos
del README). Siguen faltando: enviar_gcode.py (el puente lo importa;
está en ~/workspace/md2gcode-panel/, idéntico al original verificado,
pero no estaba en el paquete), el sketch .ino completo (solo el diff)
y el SHA-256 del original.

### Confirmaciones buenas
- pen.RealisticPDFWriter hereda PDFWriter.footer() → showPage();
  canvas compartido de layout._flush correcto. Trazo como dice el
  README (Catmull-Rom centrípeta paso 0.35, setLineCap/Join 1, gray,
  widths senoidales, droplets, seed 11).
- M2 CORREGIDO (no era bug): GCodeWriter._z_down emite G1 Z0.0 F5000;
  api.parse_gcode_strokes lo detecta (0.0 <= 0.0). _pen_events cuenta
  "Z0.0" exacto; header G92 X0 Y0 Z0 no coincide (bien). _travel/_draw
  .3f, header estacionamiento .2f; _pen_events cuenta ambos.
- optimize.merge_segments respeta merge_gap=1.0 (gap2 = gap*gap) y
  opera sobre puntos ya jitterizados (documentado). optimize es
  nearest-neighbour desde (CX0, CY1), invierte si el final está más
  cerca; reordena, no altera.
- model.py correcto (Point, Stroke, Segment, Block). plots.py
  coherente. markdown.py: mistune AST + tabla, BLANCOnn solo en
  paragraph con blank=True, coords con comillas y \n real, aligns del
  table_head.

### Fallos nuevos (parte 3)
- P7 Media (NUEVO, el más grave). plots._eval_expr usa eval con
  {"__builtins__": {}} pero sin bloquear acceso a atributos/subclases:
  ().__class__.__bases__[0].__subclasses__() puede alcanzar clases y
  ejecutar código. En CLI con .md propio riesgo bajo; en el flujo del
  panel (texto de 1024 B que el puente pasa a md2gcode), un bloque plot
  malicioso se ejecutaría en la computadora del puente. Severidad
  media-alta en ese contexto. Corrección: parser AST con lista blanca
  (ast.parse + NodeVisitor: BinOp, UnaryOp, Call a _SAFE_MATH, Name,
  Constant, Attribute limitado) o simpleeval/asteval. No cubierto por
  la prueba (usa sin/cos legítimos).
- P1 Media (NUEVO). markdown._parse_plot_block: val.replace("pi",
  str(math.pi)).replace("e", str(math.e)) sustituye CUALQUIER "e":
  xrange = -1e-3, 1e-3 → 12.718...-3 (roto). Corrección: regex con
  límites de palabra (\bpi\b, \be\b) o parser de tokens; añadir caso
  de prueba con xrange = -1e-3, 1e-3. El plot de doc_prueba.md usa
  -3.14159/3.14159 y -1.2/1.2, sin "e".
- P5 Baja. pen.emit: _bounded se aplica ANTES de _suavizar, no después;
  la spline Catmull-Rom puede sobrepasar extremos sin reclamp.
  Corrección: pts = self._bounded(_suavizar(seg.pts, step)).
  PDFWriter no tiene este problema (no suaviza).
- P6 Baja. Comentario engañoso en merge_segments («añadir punto de
  conexión suave + puntos») pero solo hace cur.pts.extend(nxt.pts); el
  hueco ≤1 mm se dibuja recto. Intencional, comentario miente.
- P8 Baja. to_mm divide por cero si x0 == x1 (xrange = 0, 0 →
  ZeroDivisionError; el try de _eval_expr no lo cubre). Corrección:
  validar x0 < x1 en _parse_plot_block o plot_to_segments.
- P2 Baja. Rama raw_para probablemente muerta (_walk paragraph:
  node.get("raw", "") no existe en AST de mistune; LaTeX se preserva
  por concatenación de hijos text). Sin prueba de LaTeX dentro de
  listas (_text_of en list_item no aplica la lógica raw; $x^2$ en
  lista podría aplanarse mal). Hueco de prueba.
- P3 Baja. CRLF y Unicode sin prueba explícita (_clean colapsa \r\n
  con \s+; strip quita \r; en teoría funciona). Añadir dos casos.
- P4 Baja. block_quote prefija "> " y pasa a paragraph; README no lo
  documenta.
- A2 ampliado a optimize.py (_d2 sin importar Point) y plots.py
  (pts: List[Point] sin importar). Baja.
- model.Segment.start/end fallan con IndexError si pts=[]; sin
  __post_init__ que lo valide. Frágil, no se dispara en la práctica.

### Lista corta definitiva (bloqueante, 8)
1. P7: sustituir eval por parser AST con lista blanca (o simpleeval).
2. P1: regex \bpi\b, \be\b en _parse_plot_block + caso de prueba
   xrange = -1e-3, 1e-3.
3. SHA-256 del original en probar_equivalencia.py y README.
4. A5: borrar comentarios #5.0/#0.55/#9 si son históricos (verificado
   por Muse: el original tiene los mismos valores literales).
5. enviar_gcode.py: adjuntarlo o documentar que es dependencia externa
   y dónde vive.
6. N1: clamp final en humanize_glyph_points.
7. N2: jsonStrLen con bytes UTF-8 del code point.
8. N3: layout._table, cortar fila con aviso si row_h > CY1-CY0 tras
   _flush.
Recomendado: N4/N5 (TLS+auth MQTT, re-chequear 409), P5 (clamp tras
suavizar), P8 (x0<x1), P2 (raw_para + prueba LaTeX en listas), P3
(CRLF/Unicode), A2 (importar Point/Stroke en fields, latex, fonts,
optimize, plots), A1 (seed en clave), NVS al arrancar (isfinite/rango),
puente (validar overrides CLI, tempfile), P6 (comentario), .gitignore
+ LICENSE. Después: PageConfig fase 2, GUI, B1/B2, B5, Segment
__post_init__.
