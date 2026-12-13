# md2gcode (modular)

Markdown → G-code / PDF para plotter casero, con tu letra. Es el mismo
motor de `md2gcode.py`, partido en un módulo por responsabilidad. La
salida es equivalente a la original salvo las divergencias intencionadas
documentadas abajo (H1 la primera): **streams del PDF equivalentes token
a token** salvo lo documentado, y **G-code equivalente geométricamente**
(no byte a byte, porque H1 ya no dibuja la línea bajo el título). Solo
cambia la organización (y las opciones que antes se inyectaban con
monkey-patching ahora son opciones nativas), más las divergencias
intencionadas listadas abajo (correcciones de bugs del original). El
la suite `pruebas/probar_equivalencia.py` contiene 46 comprobaciones; el
criterio de aceptación es **46/46 PASA, exit 0**. Este documento no afirma
que la ejecución de esta entrega haya pasado: la verificación final se hace
en el entorno local de Muse.

Flujo:

1. `python -m md2gcode.cli_realista entrada.md` → PDF con tu letra
2. `python -m md2gcode.cli_carta out/entrada.pdf -o out/entrada_carta.pdf` → impares/pares en Carta

Cualquier persona puede usar este proyecto y los demás de la familia
(el puente ESP32-plotter y el expansor de glifos): la página con los
enlaces de descarga e instrucciones está en
https://musebyxerphy.github.io/ — con acceso a esa página basta para
descargarlos y utilizarlos.

## Instalación

Python 3.12 o mayor.

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# Opcional (solo LaTeX y gráficas): .venv/bin/pip install -r requirements-optional.txt
```

Dependencias fijadas y verificadas en PyPI el 2026-12-06 (ver
`requirements.txt`); el freeze completo del venv donde se corrió la
prueba de equivalencia está en `pruebas/pip-freeze.txt` (Python 3.12.3).
La GUI usa tkinter, que no va por pip: `sudo apt install python3-tk`.
## 1. El PDF con tu letra (cli_realista)

Es lo que usas siempre. Sustituye a `run_realista.py` sin parchear nada:

```
python -m md2gcode.cli_realista entrada.md
python -m md2gcode.cli_realista entrada.md --bloques-cero 2
python -m md2gcode.cli_realista entrada.md --seed 5 --output-dir out
python -m md2gcode.cli_realista entrada.md --font-path ruta/a/mi_letra.json
```

Qué hace: variación por letra un poco mayor, curvas suavizadas (spline),
trazo con grosor variable y extremos redondos, tono negro medido,
margen interior de 1 mm y `BLANCOnn` como espacio vacío real.

- `--bloques-cero N` (0): los primeros N bloques con `--natural-inicio`
  (0.0) y el resto con `--natural-resto` (0.7).
- `--seed` (11): mismo resultado siempre.
- `--ancho-trazo` (0.28 mm), `--tono` (0.0 = negro), `--gotas` (0.0).
- `--area-ancho` (175.0), `--area-alto` (210.0), `--margen-izq/der` (1.0).
- `--trazo-plano`: desactiva el grosor variable (deja el trazo original).
- `--font-path`: ruta explícita al JSON de la fuente. Sin esto, usa
  `mi_letra.json` junto al paquete o en la carpeta actual.

En el `.md`, un párrafo aislado `BLANCO16` reserva 16 mm de página
totalmente vacíos (sin línea, sin puntos), para rellenar a mano después.
Si no cabe al final de la página, salta de página primero. `BLANCO`
solo acepta enteros: `BLANCO16.5` no casa con el patrón y se imprime
como texto (comportamiento del original). Un `BLANCO` mayor que la
altura útil de la página se recorta a esa altura con aviso (si no,
`BLANCO500` generaba 3 páginas, dos vacías).
## 2. A Carta, doble cara (cli_carta)

```
python -m md2gcode.cli_carta out/entrada.pdf -o out/entrada_carta.pdf
```

Genera `entrada_carta_impares.pdf` (páginas 1, 3, 5...) y
`entrada_carta_pares.pdf` (2, 4, 6...). Al imprimir: papel Carta,
escala 100% ("Tamaño real"), primero impares, voltear la pila sobre su
eje vertical, luego pares. Hoja con borde superior contra el tope
trasero, perforación a la izquierda, centrada con las guías.

- `--left/--right` (15/10), `--top/--bottom` (32.5/13): márgenes de tu
  hoja de libreta en mm.
- `--empezar-derecha`: la página 1 empieza con perforación a la derecha.
- `--carta-completa`: usa toda la Carta como hoja (el PDF de entrada
  debe medir 189.9 x 251.4 mm: `--area-ancho 189.9 --area-alto 251.4`).

## 3. El motor directo (cli)

Para G-code o para fuentes Hershey, sin el trazo realista:

```
python -m md2gcode entrada.md --output-format pdf
python -m md2gcode entrada.md --font scripts --output-dir mis_gcodes
python -m md2gcode entrada.md --orientation landscape
python -m md2gcode --list-fonts
python -m md2gcode --print-ai-prompt
python -m md2gcode --gui
```

- `--font` (sans): tipografía; con `mi-letra` el jitter se activa solo.
- `--font-path`: ruta explícita al JSON (nuevo; sin esto, como antes).
- `--blank`: párrafos `BLANCOnn` como espacio vacío (nuevo).
- `--output-format` (gcode/pdf), `--merge-gap` (1.0 mm),
  `--orientation` (portrait/landscape).
- `--output-dir` (gcode/): si es relativo, se resuelve respecto al
  archivo `.md` de entrada, no al directorio actual (p. ej. con
  `python -m md2gcode docs/apunte.md`, el G-code va a
  `docs/gcode/`, no a `./gcode/`). Una ruta absoluta se usa tal cual.
- `--fields archivo [--fields-data datos.csv]`: relleno por coordenadas
  exactas, sin Markdown; `--print-fields-example` imprime la plantilla.
- `--human-jitter` y `--jitter-*`: variación humana del trazo
  (amp, freq, baseline, slant, size, overshoot, pressure, seed, natural).
  Con `--font mi-letra` se activa sola salvo `--no-human-jitter`.
Desde Python:

```python
from md2gcode import convert, render_pages

convert("entrada.md", font_key="mi-letra", output_format="pdf")
paginas = render_pages("# Título\n\nTexto.", font_key="sans", output_format="gcode")
```

Las firmas de `convert()`, `render_pages()`, `set_page_margins()`,
`set_cap_heights()` y `set_line_gap_ratio()` son las del original.
Opciones nuevas (todas con default = comportamiento original):
`font_path`, `blank_blocks`, `natural_inicio`, `natural_resto`,
`bloques_cero`, `pdf_writer_cls`, `pdf_writer_kwargs`.

## Qué entiende el Markdown

Títulos H1-H3, párrafos, listas (sin anidamiento), tablas, `---`,
LaTeX `$...$` y `$$...$$`, gráficas (bloque `plot`) y campos por
coordenadas (bloque `coords`). Negrita/cursiva no existen: se aplastan
a texto plano. Un `$` literal se lee como LaTeX; no hay glifo `$`.

En un bloque `plot`, `samples` se limita a 5000 y `width`/`height` a
500 mm (topes anti-DoS: sin tope, `samples = 300000` tarda ~1.5 s y
~150 MB, y 3M muestras ~10 s y ~900 MB). Una expresión constante
(`y = 2`) dibuja una recta horizontal, sin abortar el documento.

## Reglado (opcional): escribir sobre los renglones de la hoja

El reglado ancla cada línea de texto a un renglón físico de la libreta
(en vez de fluir por tamaño de letra). La calibración (paso entre
renglones, primer renglón, alto y ancho de hoja, tipo de hoja y papel)
puede **detectarse automáticamente de un escaneo o foto** de la hoja, o
**darse a mano** en un `reglado.json` (formato v1, unidades mm).

```
# Detectar la calibración de un escaneo y guardarla
python -m md2gcode.cli_reglado --detectar-reglado hoja.png --salida reglado.json

# Convertir un Markdown aplicando esa calibración
python -m md2gcode.cli_reglado documento.md --reglado reglado.json
```

**Crecimiento de página.** Cuando el bloque de renglones detectado es
más alto que la página, la página **CRECE** lo justo para que todo el
bloque quepa en **UNA sola página** (no se omiten renglones ni se parte
el bloque). El alto se planifica **antes de emitir** la primera página,
así que el PDF y el G-code salen ya con el alto crecido. Ejemplo
medido: calibración con primer renglón 228.08 mm, paso 6.9427 mm y
margen inferior 13.0 mm → alto de página 224.08 mm. El mapeo
hoja-página no cambia (`Y_página = Y_hoja − margen`), así que cada
línea base sigue coincidiendo con su renglón del escaneo; la última
línea se acepta en la misma página si su `Y_hoja >= 0` (aunque su
`Y_página` caiga unas décimas por debajo de 0).

Detalle completo de la CLI, el formato `reglado.json`, el detector y
las garantías de alineación, en `README-reglado.md`.

## Estructura

27 archivos `.py` en `md2gcode/` (un módulo por responsabilidad):

```
md2gcode/
  __init__.py     re-exporta convert, render_pages, ...
  __main__.py     python -m md2gcode
  config.py       página, márgenes, tipografía (globales del módulo)
  model.py        Point, Stroke, Segment, Block
  fonts.py        catálogo, carga del JSON, TextEngine
  jitter.py       HumanJitterConfig, humanize_glyph_points
  markdown.py     parser Markdown a bloques (+ BLANCOnn)
  latex.py        LaTeX: mathtext -> esqueleto -> trazos
  plots.py        gráficas de funciones
  fields.py       relleno por coordenadas + mail-merge
  layout.py       Layout: flujo, paginación, BLANCO, jitter por bloque
  optimize.py     orden y fusión de trazos
  writers.py      GCodeWriter, PDFWriter
  pen.py          RealisticPDFWriter: trazo tipo pluma
  api.py          render_pages, convert, render_fields, convert_fields
  cli.py          CLI del motor
  cli_realista.py CLI realista (antes run_realista.py)
  gui.py          interfaz gráfica con tkinter
  ai_prompt.py    prompt de sistema para la IA, ejemplo de campos
  carta.py        doble cara en Carta (antes to_notebookCarta.py)
  cli_carta.py    CLI fino de carta.py
  reglado.py      geometría de papel: ConfigReglado, CursorReglado
  calibrar_reglado.py  detector de renglones y clasificador de papel
  cli_reglado.py  CLI optativa de reglado (detectar / convertir)
  ecuaciones.py   compositor opt-in de cajas manuscritas
  registro_impresion.py  calibración afín escáner–impresora
  cli_registro.py CLI optativa de registro 1:1 y exportación PDF
pruebas/
  doc_prueba.md         documento sintético que ejercita todo
  mi_letra_ejemplo.json fuente SINTÉTICA (3 glifos de líneas rectas,
                        fixture dentro del repo; sin letra real)
  probar_equivalencia.py  original vs modular, un solo comando
  driver_setters.py     driver de la prueba: setters con valores
                        no predeterminados
  test_reglado.py       tests de reglado.ConfigReglado / CursorReglado
  test_calibrar_reglado.py  tests del detector (calibrar_reglado)
  test_integracion_reglado.py  tests de integración Layout + reglado
  test_ecuaciones.py   11 tests del compositor (fuente sintética/Hershey)
  test_registro_impresion.py  7 tests de calibración y transformación afín
requirements.txt  dependencias con versiones fijadas
```
## Qué cambió respecto al original

Equivalencia de salida demostrada para los casos probados (ver
"Probar"), **salvo las divergencias intencionadas documentadas abajo**
(H1 la primera): streams del PDF equivalentes token a token, y G-code
equivalente geométricamente (no byte a byte, porque H1 ya no dibuja la
línea bajo el título; ver "Divergencias intencionadas"). Solo
organización y tres cosas que antes se hacían parcheando en
`run_realista.py`:

- `BLANCOnn` es un `kind` nativo (`blank`) de `Layout.run`; `parse_md`
  lo convierte con `blank=True`.
- El jitter distinto por bloque (`natural_inicio` / `natural_resto` /
  `bloques_cero`) es opción nativa de `Layout` y `api.convert`.
- El trazo realista es `RealisticPDFWriter(PDFWriter)` en `pen.py`;
  `Layout` recibe la clase escritora por parámetro.

Dos añadidos que no cambian nada si no se usan: `--font-path`
(ruta explícita al JSON de la fuente) y `--blank` en el CLI.
Las constantes mágicas no se tocaron (DPI 200 LaTeX, umbral 200,
MAX_PTS 300, TRAVEL_F/DRAW_F 2700, merge_gap 1.0) ni la fórmula de
elección de variante (`zlib.crc32(f"{seed}|{pos}|{t}")`).

### Nota sobre los valores "raros" de config.py (A5, falsa alarma)

`MARGIN_L = 0#5.0`, `LINE_GAP_RATIO = 0.2 #0.55` y los `#9`, `#7.5`…
de `CAP_H` **son idénticos al original**: `md2gcode.py` tiene las
mismas líneas literales (líneas 335–338, 653, 663). Los comentarios
`#5.0`, `#0.55`, `#9` son históricos del original (valores anteriores
que quedaron comentados), no cambios del pase modular. No se tocaron
para no divergir del original.

Los globales de página/tipografía siguen en `config.py` (fase 1, la
más segura): se importa el módulo, no los valores sueltos. Pasar a un
objeto `PageConfig` queda para una fase 2.
### Divergencias intencionadas respecto al original

Correcciones de bugs reales del original; en estos casos la salida
**difiere a propósito** y la prueba de equivalencia lo registra como
divergencia documentada, no como fallo:

- **H1 — sin línea bajo el título (Ronda 1)**: el original dibujaba,
  tras cada H1, una línea horizontal de ancho completo (`_hrule`) y
  avanzaba 4,0 mm. El modular ya no dibuja la línea, pero **conserva el
  avance de 4,0 mm** (con la misma guarda `_fits(4.0)`), así que el
  espaciado posterior no cambia. Los `---` explícitos siguen
  dibujándose. La prueba de equivalencia ignora solo reglas de ancho
  completo que estén en el original y falten en el modular, y las
  cuenta: el total ignorado en un documento debe ser igual al nº de
  bloques H1 de su Markdown (`contar_h1_markdown`); si no cuadra, o si
  un `---` falta en un lado, FALLA. Quitar la regla perturba además la
  partición y fusión de trazos cercanos (efecto de `optimize()` /
  `merge_segments()`): en PDF se admiten vértices a ≤ 1,25 pt del
  trazado del otro motor (medido: 0,549–1,235 pt; la regla está a
  16–51 pt) y en G-code se excluye, solo en las páginas con una regla
  ignorada, la banda de 50 mm bajo ella y 2 mm sobre ella. Coste
  conocido: dentro de esa banda no se detectaría un trazo perdido; el
  resto de la página mantiene el 0,05 % de siempre.
- **P1 — plot con notación científica**: `xrange = -1e-3, 1e-3` se
  rompía en el original (sustituía la `e` de `1e-3` por 2.718… y caía
  al rango por defecto en silencio). Ahora `pi`/`e` solo se sustituyen
  como palabra completa (`\b`) y el rango se parsea bien.
- **P8 — xrange inválido**: `xrange = 0, 0` (o invertido) ahora lanza
  `ValueError` con el rango recibido; el original lo tragaba y usaba
  el rango por defecto.
- **N1 — overshoot de jitter sin clamp**: el último punto de un trazo
  con sobre-trazo podía salir del área (X negativa con margen 0).
  Ahora se hace clamp final a `[0, AREA_W]×[0, AREA_H]`.
- **N3 — fila de tabla más alta que la página**: el original la
  dibujaba con `y_bot` por debajo de `CY0` (Y negativas en el G-code).
  Ahora se corta a la altura disponible con aviso por consola.
- **P5 — clamp tras suavizar**: en `RealisticPDFWriter` el clamp se
  hace después de la spline Catmull-Rom (antes, la spline podía sacar
  puntos del área en el PDF). Solo afecta al PDF realista y solo si la
  spline sobrepasa el borde.
- **P7 — eval() en gráficas**: `_eval_expr` usaba `eval()` y permitía
  acceso a atributos (`().__class__.__bases__…`); ahora es un parser
  AST con lista blanca (sin/cos/log/sqrt/exp y el resto de
  `_SAFE_MATH`, más `x`, `pi`, `e`). Las expresiones legítimas dan lo
  mismo; los ataques devuelven `None` con aviso.
- **DoS por samples sin máximo**: `samples` se limita a 5000 y
  `width`/`height` del plot a 500 mm (antes sin tope: 300k muestras
  ~1.5 s y ~150 MB, 3M ~10 s y ~900 MB). Con valores normales no cambia
  nada (el valor por defecto es 300).
- **Plot con y constante**: `y = 2` abortaba toda la conversión con
  `TypeError` (array 0-d no iterable); ahora se difunde a la forma de
  `x` y dibuja la recta. Además, una gráfica que falle en el layout se
  descarta con aviso y el documento sigue (antes se perdía entero).
- **BLANCO mayor que la hoja**: `BLANCO500` generaba 3 páginas, dos
  vacías; ahora el blanco se recorta a la altura útil de la página con
  aviso (2 páginas: una en blanco + texto).
El resto de endurecimientos no cambia la salida en entradas válidas:
fuente desconocida avisa (`warnings.warn`), formato desconocido es
`ValueError`, lectura de Markdown en UTF-8 estricto por defecto,
campos de coordenadas inválidos son `ValueError` (antes se sustituían
en silencio por defectos), `convert()` no imprime salvo
`verbose=True` (la CLI pasa `verbose=True`), y `carta.py` valida el
tamaño de página de entrada (175×210 mm, o 189.9×251.4 mm con
`--carta-completa`, ±0.5 mm) y da error claro con PDFs cifrados o
corruptos.

### Limitaciones conocidas

- **Estado global mutable, no thread-safe**: `config.py` (`AREA_W/H`,
  márgenes, `CAP_H`, `LINE_GAP_RATIO`) y `cli_realista.py` (que
  sobrescribe `BASE_AREA_W/H`) mutan globales del módulo. No usar
  desde varios hilos ni hacer varias conversiones con distintos
  parámetros en el mismo proceso sin reconfigurar antes de cada una.
  Pasar a `PageConfig` queda para una fase 2.
- **GUI**: expone fuente, orientación, márgenes, alturas de letra,
  interlineado, merge-gap, jitter, `--font-path`, `--blank` y salida
  G-code/PDF. No expone el relleno por coordenadas (`--fields`), ni
  las opciones del CLI realista (`--ancho-trazo`, `--tono`, `--gotas`,
  `--bloques-cero`, `--trazo-plano`): para eso, usa la CLI.
- **LaTeX sin matplotlib**: las fórmulas se omiten sin romper el
  documento (aviso por consola).
- **`block_quote`**: se aplasta a párrafo con prefijo `"> "`.
- **Sin vista previa de PDF en la GUI**: la vista previa dibuja el
  G-code de ejemplo, no el PDF realista.
- **Acoplamientos por nombres privados (pendiente)**: `layout` importa
  `_PDFCanvas`/`_PDF_MM` de `writers`, `gui` importa `_pen_events` de
  `api` y `fields` importa `_parse_coords_block` de `markdown`. Se
  dejan como están por ahora: desacoplarlos es arriesgado y no cambia
  la salida.
## Probar (equivalencia con el original)

```
.venv/bin/python pruebas/probar_equivalencia.py
```

Compara original (copiado a un temporal, sin tocarlo) contra modular,
con la fuente sintética (`pruebas/mi_letra_ejemplo.json`: 3 glifos, sin
letra real): diff textual del G-code, streams de contenido del PDF
token a token, páginas/trazos/bounding boxes, impares/pares de Carta,
casos límite (vacío, tabla que no cabe, BLANCO40 al final, landscape,
fuente ausente, LaTeX sin matplotlib, plot con `xrange = -1e-3, 1e-3`,
CRLF, emoji/CJK, LaTeX en lista, fila de tabla más alta que la página,
`xrange = 0, 0`) y una pasada con la fuente real (solo lectura, sin
copiarla; solo se reportan hashes y conteos). Además, cobertura del
segundo pase: opciones del CLI realista (`--bloques-cero`,
`--trazo-plano`, `--gotas`, `--tono`), `--blank` del CLI del motor,
landscape en PDF, setters con valores no predeterminados,
`samples = 1000000` acotado, plot con `y = 2` constante, `BLANCO500`,
red de seguridad por gráfica, no mutar el jitter del llamador y
estadísticas con `LC_ALL=C`. Al final, la sección 7 son autopruebas
con datos sintéticos que comprueban que la comparación H1 sigue siendo
exigente (un trazo perdido, un vértice a 1,5 pt, un `---` ausente o una
regla de más hacen FALLAR). Al inicio imprime los SHA-256 de los tres
originales contra los que compara (`md2gcode.py`, `run_realista.py`,
`to_notebookCarta.py`). Termina imprimiendo PASA o FALLA.

### Reproducir desde un clon limpio

La prueba necesita, JUNTO al repo (no dentro: el original no se
incluye en el repo), una carpeta `md2gcode/` con los tres originales:

```
<carpeta-padre>/
  md2gcode-modular/    ← este repo (clon)
  md2gcode/            ← originales, fuera del repo
    md2gcode.py
    run_realista.py
    to_notebookCarta.py
```

O apunta a otra ubicación con `MD2GCODE_ORIG_DIR=/ruta/a/originales`.
La fuente sintética ya va dentro del repo
(`pruebas/mi_letra_ejemplo.json`); la fuente real NO hace falta: si no
existe `mi_letra.json` junto a los originales, esa pasada se omite y se
anota como tal. El script usa el python que lo invoca
(`sys.executable`, sin ruta fija de venv). Si los originales no están,
la prueba FALLA con mensaje claro indicando la ruta esperada, no da
PASA omitiendo checks.

Los casos H1, P1, N3 y P8 son divergencias intencionadas (ver arriba): el
modular corrige el bug o quita la línea, y la salida difiere a propósito.
Igual para el plot con `y = 2` (el original aborta con `TypeError`) y
`BLANCO500` (el original da 3 páginas, dos vacías; el modular, 2).

La suite contiene **46 comprobaciones**. El criterio de aceptación de
esta corrección es **46/46 PASA, exit 0**, con las opciones nuevas
desactivadas. No se afirma aquí que esta entrega haya obtenido ese
resultado: el veredicto debe salir de ejecutar el script en el entorno
local de Muse. La última línea indica PASA o FALLA y el proceso devuelve
código 0 o 1. SHA-256 de los originales contra los que se comparó (2026-12-06,
impresos también al inicio de cada corrida):

```
md2gcode.py:        17fd7c985611af3366f33071c97cb15f1e7aa61e2151350fd71dddfd27c113f8
run_realista.py:    f8407fc14f1f8a73948ce2626829eb301b7b3c9406aa30993660e2d8fccdf50c
to_notebookCarta.py: 2c6388ece69872f75edc4ebd2e4516311afc4cad43c02951ccd4b3cc89e87e84
```
## Ecuaciones manuscritas (opt-in)

El compositor `md2gcode/ecuaciones.py` admite letras, números, operadores,
fracciones, raíces y super/subíndices mediante cajas geométricas. No cambia
el comportamiento por defecto: `ecuaciones_manuscritas=False` en la API y
la opción de CLI está apagada si no se especifica.

Para activarlo explícitamente:

```
python -m md2gcode.cli_registro documento.md --ecuaciones-manuscritas
```

La opción pública equivalente es `api.convert(...,
ecuaciones_manuscritas=True)` o `api.render_pages(...,
ecuaciones_manuscritas=True)`. Sin ella, `Layout` no pasa el motor tipográfico
a `latex.py`: se conserva el renderizado mathtext/esqueleto de v2.3. Si
matplotlib no está disponible, las expresiones LaTeX se omiten incluso si
se solicita el compositor.

Los bloques `$$...$$` mantienen la posición de línea base de v2.3
(`y - 1.8·lh`) y reservan como mínimo `2·lh`; una caja manuscrita más alta
reserva su altura real para no solaparse con la línea siguiente.

## Registro 1:1 escáner–impresora (opt-in)

`registro_impresion.py` calibra una transformación afín de coordenadas
físicas (escaneo → impresión), guarda/carga un perfil JSON y puede
transformar segmentos antes de exportarlos a PDF. La exportación se realiza
con `cli_registro.py`:

```
python -m md2gcode.cli_registro --registro perfil.json \\
  --exportar-md documento.md --output-dir salida
```

La transformación se aplica a los segmentos en milímetros antes de que
`PDFWriter` los convierta a puntos PDF. Un perfil identidad conserva los
segmentos originales. La zona imprimible se valida/recorta en la fase de
escritura según el comportamiento de `PDFWriter`; no se afirma que la
tolerancia declarada sea una garantía física.

## Tarea C: cursor de reglado entre páginas

Al cerrar una página, `Layout` deja pendiente el reinicio del cursor. El
reinicio se consume cuando se solicita la primera posición de renglón de la
página siguiente. Así, un flush final no borra el `renglon_actual` observable
al terminar `run()`, mientras que el salto real de página sí empieza en el
renglón 0.

## Tests del proyecto

Los archivos de pruebas contienen **93 tests**: 74 de la base de Ronda 1,
11 de ecuaciones, 7 de registro de impresión y 1 de reinicio del cursor en
el límite de página. Para ejecutarlos:

```
python -m unittest discover -s pruebas -v
```

El criterio de aceptación es que los 93 terminen sin fallos (exit 0).
La cifra describe el conjunto de pruebas, no un resultado de ejecución
de esta sesión.

## Privacidad

Tu letra es dato personal. En este paquete no hay letra real de nadie:
las pruebas usan solo la fuente sintética (3 glifos de líneas rectas).
La pasada con la fuente real de la prueba de equivalencia es solo
hashes y conteos (se lee `~/workspace/md2gcode/mi_letra.json` sin
copiarla a ningún archivo del paquete). No subas a Git `mi_letra.json`,
escaneos ni salidas: el `.gitignore` ya los excluye
(`/mi_letra.json`, `/mi_letra*.json`, `/escaneo*`, `/plantilla.*`).

## Integración con el panel ESP32 (próximamente)

Estamos trabajando en la integración con el panel del plotter ESP32:
poder ajustar los parámetros de md2gcode desde el panel web y mandar
el documento a trazar sin tocar la computadora. Pronto estará
disponible. Mientras tanto, md2gcode — el núcleo de este repo — está
disponible y funcionando: Markdown → PDF con tu letra / G-code, como
se describe arriba.

El firmware del plotter vive en su propio repo (proyecto separado):
https://github.com/MuseByXerphy/esp32-plotter-bridge (público).

## Ampliar tu letra: expansor de glifos

Para añadir glifos nuevos a `mi_letra.json` (letras, símbolos, griegas…),
usa el expansor de letras:
https://github.com/MuseByXerphy/md2gcode-glyphs (público).

- `generar_plantilla.py` — genera la rejilla manuscrita para escribir
  los glifos nuevos a mano.
- `vectorizar_simbolos.py` — vectoriza el escaneo de la rejilla.
- `fusionar_glifos.py` — fusiona los glifos nuevos en tu fuente.

La fuente real nunca va a ningún repo: solo la sintética de pruebas
(`pruebas/mi_letra_ejemplo.json`).
## Problemas habituales

- `No encuentro 'mi_letra.json'`: cae a `sans` con aviso. Pon el JSON
  junto al paquete, en la carpeta actual, o pasa `--font-path`.
- El PDF sale con trazo fino y recto: estás usando el CLI del motor
  (`python -m md2gcode`); el trazo realista es `cli_realista`.
- `BLANCO16` se imprime como texto: en el CLI del motor falta `--blank`;
  en `cli_realista` siempre está activo. `BLANCO16.5` se imprime como
  texto siempre: BLANCO solo acepta enteros.
- LaTeX no sale: falta matplotlib (`pip install matplotlib`); sin él,
  las fórmulas se omiten sin romper el documento.
- GUI no abre: falta tkinter (`sudo apt install python3-tk` en Debian).