# md2gcode

Convierte Markdown en un PDF con tu propia letra manuscrita y en G-code para un plotter casero.

md2gcode toma un archivo `.md` y genera un PDF donde el texto aparece escrito con tu letra (a partir de tu archivo `mi_letra.json`), o bien G-code para trazarlo con un plotter. También puede preparar el PDF en hojas Carta a doble cara para imprimirlo y rellenarlo a mano.

Puedes usar este proyecto y los demás de la familia (el puente ESP32-plotter y el expansor de glifos) desde la página de descargas e instrucciones: <https://musebyxerphy.github.io/>. Con acceso a esa página basta para descargarlos y utilizarlos.

**Sin instalar nada:** md2gcode 2.0.0 también corre directo en el navegador, en <https://musebyxerphy.github.io/app/>. Todo se procesa en tu computadora: tu letra nunca sale de ella.

## Inicio rápido

1. `python -m md2gcode.cli_realista entrada.md` → PDF con tu letra.
2. `python -m md2gcode.cli_carta out/entrada.pdf -o out/entrada_carta.pdf` → impares/pares en Carta.

## Instalación

Python 3.12 o mayor.

```
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
# Opcional (solo LaTeX y gráficas): .venv/bin/pip install -r requirements-optional.txt
```

La GUI usa tkinter, que no va por pip: `sudo apt install python3-tk`.

## 1. El PDF con tu letra (cli_realista)

Es el comando para generar el PDF con tu letra manuscrita:

```
python -m md2gcode.cli_realista entrada.md
python -m md2gcode.cli_realista entrada.md --bloques-cero 2
python -m md2gcode.cli_realista entrada.md --seed 5 --output-dir out
python -m md2gcode.cli_realista entrada.md --font-path ruta/a/mi_letra.json
```

Qué hace: variación por letra un poco mayor, curvas suavizadas (spline), trazo con grosor variable y extremos redondos, tono negro medido, margen interior de 1 mm y `BLANCOnn` como espacio vacío real.

Opciones:

- `--bloques-cero N` (0): los primeros N bloques con `--natural-inicio` (0.0) y el resto con `--natural-resto` (0.7).
- `--seed` (11): mismo resultado siempre.
- `--ancho-trazo` (0.28 mm), `--tono` (0.0 = negro), `--gotas` (0.0).
- `--area-ancho` (175.0), `--area-alto` (210.0), `--margen-izq/der` (1.0).
- `--trazo-plano`: desactiva el grosor variable (deja el trazo original).
- `--font-path`: ruta explícita al JSON de la fuente. Sin esto, usa `mi_letra.json` junto al paquete o en la carpeta actual.

En el `.md`, un párrafo aislado `BLANCO16` reserva 16 mm de página totalmente vacíos (sin línea, sin puntos), para rellenar a mano después. Si no cabe al final de la página, salta de página primero. `BLANCO` solo acepta enteros: `BLANCO16.5` no casa con el patrón y se imprime como texto. Un `BLANCO` mayor que la altura útil de la página se recorta a esa altura con aviso.

## 2. A Carta, doble cara (cli_carta)

```
python -m md2gcode.cli_carta out/entrada.pdf -o out/entrada_carta.pdf
```

Genera `entrada_carta_impares.pdf` (páginas 1, 3, 5...) y `entrada_carta_pares.pdf` (2, 4, 6...).

Al imprimir: papel Carta, escala 100% ("Tamaño real", nunca "ajustar a página"), primero impares, voltear la pila sobre su eje vertical, luego pares. Hoja con borde superior contra el tope trasero, perforación a la izquierda, centrada con las guías.

Opciones:

- `--left/--right` (15/10), `--top/--bottom` (32.5/13): márgenes de tu hoja de libreta en mm.
- `--empezar-derecha`: la página 1 empieza con perforación a la derecha.
- `--carta-completa`: usa toda la Carta como hoja (el PDF de entrada debe medir 189.9 x 251.4 mm: `--area-ancho 189.9 --area-alto 251.4`).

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

Opciones:

- `--font` (sans): tipografía; con `mi-letra` el jitter se activa solo.
- `--font-path`: ruta explícita al JSON de la fuente.
- `--blank`: párrafos `BLANCOnn` como espacio vacío.
- `--output-format` (gcode/pdf), `--merge-gap` (1.0 mm), `--orientation` (portrait/landscape).
- `--output-dir` (gcode/): si es relativo, se resuelve respecto al archivo `.md` de entrada, no al directorio actual (p. ej. con `python -m md2gcode docs/apunte.md`, el G-code va a `docs/gcode/`, no a `./gcode/`). Una ruta absoluta se usa tal cual.
- `--fields archivo [--fields-data datos.csv]`: relleno por coordenadas exactas, sin Markdown; `--print-fields-example` imprime la plantilla.
- `--human-jitter` y `--jitter-*`: variación humana del trazo (amp, freq, baseline, slant, size, overshoot, pressure, seed, natural). Con `--font mi-letra` se activa sola salvo `--no-human-jitter`.

Desde Python:

```python
from md2gcode import convert, render_pages

convert("entrada.md", font_key="mi-letra", output_format="pdf")
paginas = render_pages("# Título\n\nTexto.", font_key="sans", output_format="gcode")
```

Opciones disponibles: `font_path`, `blank_blocks`, `natural_inicio`, `natural_resto`, `bloques_cero`, `pdf_writer_cls`, `pdf_writer_kwargs`.

### Qué entiende el Markdown

Títulos H1-H3, párrafos, listas (sin anidamiento), tablas, `---`, LaTeX `$...$` y `$$...$$`, gráficas (bloque `plot`) y campos por coordenadas (bloque `coords`). Negrita/cursiva no existen: se aplastan a texto plano. Un `$` literal se lee como LaTeX; no hay glifo `$`.

En un bloque `plot`, `samples` se limita a 5000 y `width`/`height` a 500 mm. Una expresión constante (`y = 2`) dibuja una recta horizontal, sin abortar el documento.

## Reglado (opcional): escribir sobre los renglones de la hoja

El reglado ancla cada línea de texto a un renglón físico de la libreta (en vez de fluir por tamaño de letra). La calibración (paso entre renglones, primer renglón, alto y ancho de hoja, tipo de hoja y papel) puede detectarse automáticamente de un escaneo o foto de la hoja, o darse a mano en un `reglado.json` (formato v1, unidades mm).

```
# Detectar la calibración de un escaneo y guardarla
python -m md2gcode.cli_reglado --detectar-reglado hoja.png --salida reglado.json

# Convertir un Markdown aplicando esa calibración
python -m md2gcode.cli_reglado documento.md --reglado reglado.json
```

Cuando el bloque de renglones detectado es más alto que la página, la página crece lo justo para que todo el bloque quepa en una sola página (no se omiten renglones ni se parte el bloque). El alto se planifica antes de emitir la primera página, así que el PDF y el G-code salen ya con el alto crecido. El mapeo hoja-página no cambia (`Y_página = Y_hoja − margen`), así que cada línea base sigue coincidiendo con su renglón del escaneo; la última línea se acepta en la misma página si su `Y_hoja >= 0`.

Detalle completo de la CLI, el formato `reglado.json`, el detector y las garantías de alineación, en `README-reglado.md`.

## Ecuaciones manuscritas (opcional)

El compositor `md2gcode/ecuaciones.py` admite letras, números, operadores, fracciones, raíces y super/subíndices mediante cajas geométricas. No cambia el comportamiento por defecto: `ecuaciones_manuscritas=False` en la API y la opción de CLI está apagada si no se especifica.

Para activarlo explícitamente:

```
python -m md2gcode.cli_registro documento.md --ecuaciones-manuscritas
```

La opción pública equivalente es `api.convert(..., ecuaciones_manuscritas=True)` o `api.render_pages(..., ecuaciones_manuscritas=True)`. Sin ella, `Layout` no pasa el motor tipográfico a `latex.py`: se conserva el renderizado mathtext/esqueleto habitual. Si matplotlib no está disponible, las expresiones LaTeX se omiten incluso si se solicita el compositor.

Los bloques `$$...$$` mantienen la posición de línea base (`y - 1.8·lh`) y reservan como mínimo `2·lh`; una caja manuscrita más alta reserva su altura real para no solaparse con la línea siguiente.

## Registro 1:1 escáner–impresora (opcional)

`registro_impresion.py` calibra una transformación afín de coordenadas físicas (escaneo → impresión), guarda/carga un perfil JSON y puede transformar segmentos antes de exportarlos a PDF. La exportación se realiza con `cli_registro.py`:

```
python -m md2gcode.cli_registro --registro perfil.json \
  --exportar-md documento.md --output-dir salida
```

La transformación se aplica a los segmentos en milímetros antes de que `PDFWriter` los convierta a puntos PDF. Un perfil identidad conserva los segmentos originales. La zona imprimible se valida/recorta en la fase de escritura según el comportamiento de `PDFWriter`.

## Estructura del proyecto

```
md2gcode/
  __init__.py     re-exporta convert, render_pages, ...
  __main__.py     python -m md2gcode
  config.py       página, márgenes, tipografía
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
  cli_realista.py CLI realista
  gui.py          interfaz gráfica con tkinter
  ai_prompt.py    prompt de sistema para la IA, ejemplo de campos
  carta.py        doble cara en Carta
  cli_carta.py    CLI de carta.py
  reglado.py      geometría de papel: ConfigReglado, CursorReglado
  calibrar_reglado.py  detector de renglones y clasificador de papel
  cli_reglado.py  CLI opcional de reglado (detectar / convertir)
  ecuaciones.py   compositor opcional de cajas manuscritas
  registro_impresion.py  calibración afín escáner–impresora
  cli_registro.py CLI opcional de registro 1:1 y exportación PDF
pruebas/
  doc_prueba.md         documento sintético que ejercita todo
  mi_letra_ejemplo.json fuente sintética (3 glifos de líneas rectas,
                        fixture dentro del repo; sin letra real)
  probar_equivalencia.py  suite de comprobaciones
  driver_setters.py     driver de la prueba: setters con valores
                        no predeterminados
  test_reglado.py       tests de reglado.ConfigReglado / CursorReglado
  test_calibrar_reglado.py  tests del detector (calibrar_reglado)
  test_integracion_reglado.py  tests de integración Layout + reglado
  test_ecuaciones.py   11 tests del compositor (fuente sintética/Hershey)
  test_registro_impresion.py  7 tests de calibración y transformación afín
requirements.txt  dependencias con versiones fijadas
```


## Ejecutables y aviso de actualización

Hay ejecutables para Windows y Linux en la Release v2.1.0:
https://github.com/MuseByXerphy/md2gcode/releases/tag/v2.1.0
Descarga `md2gcode-windows.exe` o `md2gcode-linux`. Sin argumentos abre la
interfaz gráfica; con argumentos ejecuta la CLI principal. No incluye
`cli_realista` ni `cli_carta`: para esos usa el código fuente.

Al arrancar, el programa consulta GitHub para ver si hay una versión más
reciente y avisa en la consola con el enlace de descarga. Si no hay internet,
falla en silencio y el programa sigue. Para apagar el aviso usa
`--sin-aviso-actualizacion` o la variable `MD2GCODE_SIN_AVISO=1`.

## Tests del proyecto

Los archivos de pruebas contienen 107 tests: 74 de la base, 11 de ecuaciones, 7 de registro de impresión, 1 de reinicio del cursor en el límite de página, 12 del aviso de actualización y 2 de la caché de fuente. Para ejecutarlos:

```
python -m unittest discover -s pruebas -v
```

El criterio de aceptación es que los 107 terminen sin fallos (exit 0).

## Privacidad

La única consulta de red es el aviso de actualización a GitHub al arrancar; se apaga con `--sin-aviso-actualizacion` o `MD2GCODE_SIN_AVISO=1`. Tu letra es dato personal. En este paquete no hay letra real de nadie: las pruebas usan solo la fuente sintética (3 glifos de líneas rectas). No subas a Git `mi_letra.json`, escaneos ni salidas: el `.gitignore` ya los excluye (`/mi_letra.json`, `/mi_letra*.json`, `/escaneo*`, `/plantilla.*`).

## Integración con el panel ESP32 (próximamente)

Estamos trabajando en la integración con el panel del plotter ESP32: poder ajustar los parámetros de md2gcode desde el panel web y mandar el documento a trazar sin tocar la computadora. Pronto estará disponible. Mientras tanto, md2gcode: el núcleo de este repo: está disponible y funcionando: Markdown → PDF con tu letra / G-code, como se describe arriba.

El firmware del plotter vive en su propio repo (proyecto separado): <https://github.com/MuseByXerphy/esp32-plotter-bridge> (público).

## Ampliar tu letra: expansor de glifos

Para añadir glifos nuevos a `mi_letra.json` (letras, símbolos, griegas...), usa el expansor de letras: <https://github.com/MuseByXerphy/md2gcode-glyphs> (público).

- `generar_plantilla.py`: genera la rejilla manuscrita para escribir los glifos nuevos a mano.
- `vectorizar_simbolos.py`: vectoriza el escaneo de la rejilla.
- `fusionar_glifos.py`: fusiona los glifos nuevos en tu fuente.

La fuente real nunca va a ningún repo: solo la sintética de pruebas (`pruebas/mi_letra_ejemplo.json`).

## Problemas habituales

- `No encuentro 'mi_letra.json'`: cae a `sans` con aviso. Pon el JSON junto al paquete, en la carpeta actual, o pasa `--font-path`.
- El PDF sale con trazo fino y recto: estás usando el CLI del motor (`python -m md2gcode`); el trazo realista es `cli_realista`.
- `BLANCO16` se imprime como texto: en el CLI del motor falta `--blank`; en `cli_realista` siempre está activo. `BLANCO16.5` se imprime como texto siempre: BLANCO solo acepta enteros.
- LaTeX no sale: falta matplotlib. `requirements.txt` ya lo instala; si instalaste solo lo mínimo, haz `pip install matplotlib`. Sin él, las fórmulas se omiten sin romper el documento.
- GUI no abre: falta tkinter (`sudo apt install python3-tk` en Debian).

## Dudas o errores

Si tienes una duda, si algo no te funciona o si encuentras un error en el
programa, abre un aviso (issue) en este repositorio:
https://github.com/MuseByXerphy/md2gcode/issues

Describe qué hiciste, qué esperabas y qué pasó. Así queda registrado y se
puede corregir.

## Hazlo crecer

Si modificas el programa, le añades una integración nueva o corriges algo,
no dudes en subirlo al repositorio principal con un pull request. El punto
es que esto vaya creciendo entre todos. Si no sabes si tu cambio encaja,
abre primero un aviso (issue) y lo platicamos.

## Licencia

MIT.
## Editor en esta rama

La interfaz tiene tres pestañas: Documento (cargar documento, ajustar
parámetros, generar PDF), Lienzo en vivo y Coordenadas.

- Lienzo en vivo: al teclear se predice la variante de cada glifo con la
  misma regla que usa el motor al generar (variante por ocurrencia del
  carácter, estable al anexar texto, sin repetir la variante inmediata del
  mismo carácter). Recalcula solo las líneas cambiadas, con caché y espera
  breve tras teclear; el motor no se invoca por tecla. Carga tu
  `mi_letra.json` para ver tu letra; sin fuente se ven cajas y los glifos
  faltantes se listan.
- Coordenadas: carga un PDF o escaneo como guía, escribe el tamaño físico
  de la hoja en mm si hace falta (manda sobre el dpi) y haz clic donde va
  cada texto. Genera campos en mm con origen en la esquina inferior
  izquierda e `y` en la línea base, exportables a JSON en el formato que
  ya acepta el relleno por coordenadas. La imagen de guía se muestra de
  fondo; el PDF no se dibuja, solo se usan sus dimensiones y rotación.
  Si el escaneo no trae DPI o es <150, «Generar G-code» se bloquea hasta
  escribir los mm físicos y marcar «Confirmo tamaño guía»; cambiar hoja,
  origen, escala, rotación o guía desmarca «Confirmo origen» (y editar
  el tamaño desmarca también el tamaño de guía).
  Esto da coordenadas nominales sobre la guía: la coincidencia física al
  imprimir sobre la hoja real depende de la calibración de registro
  escáner-impresora y de una prueba impresa al 100 %.
- Bloques sobre hoja guía (`layout_editor/editor.html`): carga el escaneo
  como plantilla transparente (opacidad ajustable), dibuja los bloques
  encima y redimensiona tocando esquinas (escala todo el elemento, letra
  incluida) o bordes (solo la caja), con mouse o dedo. La vista previa
  dibuja segmentos Hershey futural embebidos en SVG (la `sans` del
  motor, generados desde el paquete con
  `layout_editor/generar_glifos_preview.py`), con el wrap, alineación y
  tamaño de `bloques.py`; no usa la fuente del navegador ni es tu letra
  propia. La calibración
  (mm vacíos por defecto; prioridad mm > DPI manual > DPI del archivo PNG/JPEG > pedir dato; sx/sy >0.5 % bloquea; escala fina) viaja en el JSON
  exportado y el mapeo a mm es 1:1 contra la hoja: el G-code
  (`--blocks layout.json`) y el PDF 1:1 (`--blocks layout.json
  --output-format pdf`, imprimir al 100 %) caen en los mismos lugares
  que se acomodaron sobre la guía, dentro del área útil 175×210 mm;
  bloque fuera es error, no recorte. Al conocer el tamaño físico se
  propone el origen que centra esa hoja (con su escala) en el área útil
  —no una carta fija— y cambiar origen, escala, tamaño de hoja, escaneo
  o importar un layout desmarca la confirmación: sin confirmar el
  origen no se exporta. Mientras el escaneo carga (imagen y DPI son
  asíncronos) tampoco se exporta ni se confirma, y el resultado de una
  carga vieja no se aplica si ya se cargó otro escaneo, se quitó, se
  importó un layout o se tocó la calibración. Una hoja inválida (mm,
  DPI, escala u origen escritos mal, DPI <150 sin mm, sx/sy deformados)
  desmarca la confirmación, no deja confirmar hasta corregirla y bloquea
  la exportación; hay que reconfirmar origen y tamaño. La vista previa
  compone el español también si el texto viene descompuesto (NFD). Las
  salidas del editor (G-code y PDF de bloques, JSON de coordenadas, PDF
  del editor y plantilla de faltantes) se escriben atómicamente: si algo
  falla, el archivo anterior queda intacto. La imagen de fondo no se
  guarda en el JSON. Detalle en `docs/editor-estructura.md`.

## Pendiente en esta rama
- Paginación y colisiones de bloques (hoy una página; aviso si el texto supera su caja).
- Validación física 1:1 del relleno de coordenadas y de la hoja guía
  calibrada con impresora, escáner y plotter reales, y revisión final
  de la ronda E3/E4/E7.
- Al girar la hoja guía, los campos ya creados no giran con ella.
- Límites de la vista previa HTML (E4): es futural/`sans`, no la fuente
  propia que luego use `--font-path`. El español (á é í ó ú ü ñ ¡ ¿) se
  compone en la vista previa desde base + diacrítico futural porque
  futural no lo trae; ojo, el motor `sans` hoy omite esos caracteres en
  el G-code (con fuente propia que los tenga sí salen) y el editor lo
  avisa. Carácter fuera del juego embebido (ASCII + ese español) se
  marca con caja roja y ocupa un hueco visible, así que con esos
  caracteres —o con español— el wrap de la vista previa puede diferir
  del G-code `sans`, que los omite. Sin jitter en la vista previa,
  igual que en la ruta de bloques sin `--human-jitter`.
