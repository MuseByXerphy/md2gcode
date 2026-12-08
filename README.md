# md2gcode (modular)

Markdown → G-code / PDF para plotter casero, con tu letra. Es el mismo
motor de `md2gcode.py`, partido en un módulo por responsabilidad. La
salida es equivalente a la original: **G-code idéntico byte a byte;
streams del PDF idénticos token a token; el archivo PDF completo es
idéntico salvo metadatos (fechas e ID de reportlab, ~64 bytes)**. Solo
cambia la organización (y las opciones que antes se inyectaban con
monkey-patching ahora son opciones nativas), más las divergencias
intencionadas listadas abajo (correcciones de bugs del original).

Flujo:

1. `python -m md2gcode.cli_realista entrada.md` → PDF con tu letra
2. `python -m md2gcode.cli_carta out/entrada.pdf -o out/entrada_carta.pdf` → impares/pares en Carta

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

## Estructura

21 archivos `.py` en `md2gcode/` (un módulo por responsabilidad):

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
pruebas/
  doc_prueba.md         documento sintético que ejercita todo
  mi_letra_ejemplo.json fuente SINTÉTICA (3 glifos de líneas rectas,
                        fixture dentro del repo; sin letra real)
  probar_equivalencia.py  original vs modular, un solo comando
  driver_setters.py     driver de la prueba: setters con valores
                        no predeterminados
requirements.txt  dependencias con versiones fijadas
```

## Qué cambió respecto al original

Equivalencia de salida demostrada para los casos probados (ver
"Probar"): G-code byte a byte, streams del PDF idénticos token a token,
PDF completo idéntico salvo fechas e ID de reportlab (~64 bytes).
Solo organización y tres cosas que antes se hacían parcheando en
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
estadísticas con `LC_ALL=C`. Al inicio imprime los SHA-256 de los tres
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

Los casos P1, N3 y P8 son divergencias intencionadas (ver arriba): el
modular corrige el bug y la salida difiere a propósito. Igual para el
plot con `y = 2` (el original aborta con `TypeError`) y `BLANCO500`
(el original da 3 páginas, dos vacías; el modular, 2).

Resultado (2026-12-06): **PASA** — 32 comprobaciones, 0 fallos.
Documento de prueba sintético: 8 páginas; G-code con la misma
cobertura (celdas de 0.05 mm, diferencia simétrica 0% en 7 páginas y
0.011% en landscape p008: el original llega a X=-0.135 e Y=210.005 y
el modular clampa a 0/210, y eso puede invertir un trazo o cambiar una
fusión — mismo dibujo, distinto orden de recorrido); streams del PDF
con la misma estructura y coordenadas iguales salvo ≤0.38 pt (0.13 mm)
por el clamp P5; PDF completo idéntico salvo fechas e ID de reportlab
(metadatos, 64 bytes) y ese clamp; Carta: 4 impares + 4 pares, offsets
(65.06, 91.84) pt en impares y (50.88, 91.84) pt en pares, streams con
la misma tolerancia. Con la fuente real: 9 páginas, streams y G-code
con el mismo criterio (solo hashes y conteos). Landscape en PDF: 9
páginas, mismo conjunto de puntos (dif. máx. 0.000 pt); en la p8 el
modular parte un trazo en dos (337 vs 336 trazos) por el clamp N1,
mismo dibujo. SHA-256 de los
originales comparados (2026-12-06, impresos también al inicio de cada
corrida):

```
md2gcode.py:        17fd7c985611af3366f33071c97cb15f1e7aa61e2151350fd71dddfd27c113f8
run_realista.py:    f8407fc14f1f8a73948ce2626829eb301b7b3c9406aa30993660e2d8fccdf50c
to_notebookCarta.py: 2c6388ece69872f75edc4ebd2e4516311afc4cad43c02951ccd4b3cc89e87e84
```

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
https://github.com/MuseByXerphy/esp32-plotter-bridge (privado).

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
