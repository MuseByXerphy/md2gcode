# README — Reglado, ecuaciones y registro 1:1

Este documento describe el reglado de `md2gcode` (Ronda 1) y las
integraciones opt-in de la Ronda 2: compositor de ecuaciones manuscritas,
registro 1:1 escáner–impresora y reinicio del cursor al cambiar de página.
La calibración del papel sigue siendo independiente del compositor y del
perfil de impresión. Las opciones nuevas están desactivadas por defecto;
sin ellas se conserva el flujo v2.3.

---

## 1. Qué es el reglado

El motor de `md2gcode` avanza las líneas de texto según el tamaño de la
letra (`CAP_H` + `LINE_GAP_RATIO`). No conoce los renglones impresos de la
libreta, así que el texto no cae sobre ellos.

El reglado es una calibración física opcional que le dice al motor dónde
están los renglones de la hoja. Con reglado activo, cada línea de texto se
ancla a un renglón: la línea base de escritura ES el renglón. Sin reglado,
el comportamiento es exactamente el actual.

El reglado describe solo geometría de papel:

- paso entre renglones (`paso_mm`),
- posición de la línea de referencia del primer renglón (`primer_renglon_mm`,
  Y física medida desde el borde inferior de la hoja),
- tipo de hoja (`tipo_hoja`): `cuadriculada`, `doble_raya` o
  `raya_simple`,
- tipo de papel (`tipo_papel`): `blanco` o `verde_contabilidad`.

`tipo_hoja` y `tipo_papel` son independientes: el papel verde de
contabilidad puede tener reglado simple o doble raya.

El conteo es **desde arriba**: el renglón 0 es la línea de referencia que
devuelve el detector. En `doble_raya`, esa referencia es la línea INFERIOR
de la primera pareja; en `raya_simple` y `cuadriculada`, es la propia línea
horizontal del renglón. Como el origen físico está abajo a la izquierda y
Y crece hacia arriba, cada renglón lógico posterior tiene una Y menor:

    Y(n) = primer_renglon_mm - n * paso_mm

`primer_renglon_mm` no se invierte ni se recalcula al cargar la detección:
es directamente la Y de esa línea de referencia. `y_renglon(n)` rechaza
una coordenada que llegue al borde inferior de la hoja (Y ≤ 0) o quede por
debajo de él. El conteo incluye los índices que cumplen
`primer_renglon_mm - n * paso_mm > 0`, sin descontar la separación interna
de una pareja.

Para `doble_raya`, `y_renglon(n)` y
`y_linea_base_doble_raya(n)` representan la línea INFERIOR de la pareja,
que es la base de escritura y la referencia que entrega el detector. La
línea SUPERIOR de la pareja n está en
`y_renglon(n) + separacion_par_mm`. Por tanto, la separación se suma para
localizar la línea superior; nunca se resta de la referencia detectada.

**Crecimiento de página.** Cuando el bloque de renglones detectado es más
alto que la página, la página **CRECE** lo justo para que todo el bloque
quepa en **UNA sola página**. El alto se planifica **antes de emitir** la
primera página (en `layout.py`, con `_planificar_altura` /
`_cy_max_planificado`), así que el PDF y el G-code salen ya con el alto
crecido. Ejemplo medido: calibración con primer renglón 228.08 mm, paso
6.9427 mm y margen inferior 13.0 mm → alto de página 224.08 mm. El mapeo
hoja-página no cambia (`Y_página = Y_hoja − margen`), así que cada línea
base sigue coincidiendo con su renglón del escaneo. La última línea se
acepta en la misma página si su `Y_hoja >= 0` (aunque su `Y_página` caiga
unas décimas por debajo de 0); solo se omite un renglón si no existe en la
hoja física (el cursor del reglado ya se salió de ella).

El módulo `md2gcode/reglado.py` solo convierte posición lógica (renglón n)
en coordenada Y física. No conoce Markdown, fotos, glifos ni G-code.

---

## 2. Formato `reglado.json` (v1)

Archivo JSON versionado, en milímetros. Estructura completa:

    {
      "version": 1,
      "unidades": "mm",
      "tipo_hoja": "raya_simple",
      "tipo_papel": "blanco",
      "paso_mm": 7.0,
      "primer_renglon_mm": 230.0,
      "alto_hoja_mm": 260.0,
      "ancho_hoja_mm": 200.0,
      "separacion_par_mm": null,
      "confianza": null,
      "origen": "manual"
    }

Campos:

    Campo                Tipo              Obligatorio          Descripción
    -------------------  ----------------  -------------------  ------------------------------------------------
    version              int               sí                   Debe ser 1.
    unidades             str               sí                   Debe ser "mm".
    tipo_hoja            str               sí                   cuadriculada | doble_raya | raya_simple.
    tipo_papel           str               sí                   blanco | verde_contabilidad.
    paso_mm              float             sí                   Separación vertical entre renglones (> 0).
    primer_renglon_mm    float             sí                   Y de la línea de referencia del renglón 0 desde el borde inferior; en doble_raya es la inferior de la pareja.
    alto_hoja_mm         float             sí                   Alto físico de la hoja (> 0).
    ancho_hoja_mm        float             sí                   Ancho físico de la hoja (> 0).
    separacion_par_mm    float | null      solo doble_raya      Separación interna de la pareja (0 < s < paso_mm).
    confianza            float | null      no                   0..1 del detector; null si es manual.
    origen               str               no                   manual | detector (defecto manual).

Validación estricta al cargar: versión soportada, unidades `mm`, valores
numéricos finitos, `paso_mm` en rango razonable y `primer_renglon_mm`
dentro de la hoja y por encima de 0 mm (borde inferior de la hoja usado
por este módulo). En `doble_raya` no se resta ni se exige margen bajo la
referencia: esta ya es la línea inferior de la primera pareja. `doble_raya` exige
`separacion_par_mm` válida y los otros
tipos la prohíben, `confianza` en [0, 1]. Cualquier fallo lanza
`RegladoArchivoError` con mensaje que indica campo y valor.

API de `reglado.py`: `ConfigReglado`, `CursorReglado`, `cargar_config`,
`guardar_config`, `config_desde_dict`, `config_a_dict`,
`config_por_defecto`, `con_tipo_hoja`.

---

## 3. Detección del reglado con `--detectar-reglado`

`md2gcode/calibrar_reglado.py` detecta el reglado de una foto/escaneo
(PNG/JPG) o de un PDF rasterizable y produce un `reglado.json` v1
compatible.

### Tipos de hoja

- `raya_simple`: una línea horizontal por renglón. El paso es la
  distancia entre líneas.
- `doble_raya`: pares de líneas separadas por una distancia pequeña
  (< ~0,35·paso). `primer_renglon_mm` identifica la línea INFERIOR de la
  primera pareja y es la base de escritura. La línea superior de la pareja n
  está en `y_renglon(n) + separacion_par_mm`. El paso es la distancia entre
  parejas.
- `cuadriculada`: hay estructura vertical regular además de las
  horizontales. El paso es el de las horizontales; las verticales solo
  sirven para clasificar.

### Tipos de papel

- `blanco`: fondo claro, líneas oscuras.
- `verde_contabilidad`: papel verde pálido con líneas verde más oscuro.
  El detector no convierte a gris estándar a ciegas: evalúa los canales
  `gris`, `R`, `G`, `B`, `G−R` y `saturación`, y elige el de mayor
  contraste vertical.

### Regla fundamental

Las líneas verticales nunca participan en el cálculo del paso. Se eliminan
con una apertura morfológica horizontal (kernel `1×L`, `L ≈ ancho/30`,
implementada con filtros 1D de mínimo/máximo separables, sin OpenCV). Solo
se usan, si acaso, para clasificar `cuadriculada`.

### Confianza 0–1

El detector devuelve `confianza` en [0, 1] con componentes explícitos:
`n_renglones`, `cobertura_altura`, `pasos_regulares` (±10 % de la
mediana), `snr`, `fft`, `residuo_rms` del ajuste `y0 + n·T` y
`acuerdo_franjas` (izquierda/derecha). El umbral de aceptación es
`UMBRAL_CONFIANZA_ACEPTABLE = 0.45`.

### Rechazo por confianza insuficiente

Si la confianza es menor que el umbral, el detector lanza
`DeteccionRechazada` (subclase de `ErrorDeteccion`) con `motivo`,
`confianza` y `componentes`. No se inventan valores. La CLI lo captura e
imprime `[RECHAZO] ...` por `stderr` con código de salida `2`. También se
rechaza si el resultado no valida contra `reglado.ConfigReglado` (p. ej.
`primer_renglon_mm` fuera de la hoja) o si se fuerza `doble_raya` sin
separación detectada.

### Límite exacto del PDF

Sin dependencias nuevas no hay un rasterizador de PDF en
stdlib+PIL+numpy. `PIL.Image.open(pdf)` solo funciona si el sistema tiene
Ghostscript y el plugin de PIL disponible; en la mayoría de equipos no lo
está. En ese caso se lanza `PDFNoSoportado` con el límite explicado y la
ruta soportada: convertir el PDF a PNG/JPG externamente (p. ej.
`pdftoppm -png -r 300 entrada.pdf pagina`) y pasar el PNG. No se invocan
binarios externos en silencio ni se inventa rasterización.

---

## 4. CLI optativa completa

Punto de entrada: `md2gcode/cli_reglado.py` (módulo nuevo y mínimo; no
reemplaza a `cli_realista.py`, que no está en el paquete leído).

    python -m md2gcode.cli_reglado --help

Opciones de reglado:

    Opción                                                  Efecto
    ------------------------------------------------------  ------------------------------------------------------------
    --reglado reglado.json                                  Activa una calibración existente al convertir.
    --detectar-reglado imagen_o_pdf                         Detecta el reglado y escribe/imprime reglado.json.
    --salida reglado.json                                   Con --detectar-reglado: ruta donde escribir.
                                                            Sin --salida, imprime por stdout.
    --tipo-hoja {cuadriculada,doble_raya,raya_simple}       Fuerza el tipo de hoja (detección o --reglado).
    --tipo-papel {blanco,verde_contabilidad}                Fuerza el tipo de papel al detectar.
    --dpi, --ancho-hoja-mm, --alto-hoja-mm                  Parámetros físicos de la detección.
    --json                                                  Con --detectar-reglado: incluye componentes de confianza.

Opciones de conversión (las actuales, reexpuestas): `--font`,
`--font-path`, `--output-dir`, `--format {gcode,pdf}`, `--orientation`,
`--merge-gap`, `--blank`, `--strict-font`, `--verbose`.

Ejemplos:

    # Detectar y guardar
    python -m md2gcode.cli_reglado --detectar-reglado hoja.png --salida reglado.json

    # Detectar e imprimir por stdout
    python -m md2gcode.cli_reglado --detectar-reglado hoja.png

    # Convertir con reglado
    python -m md2gcode.cli_reglado documento.md --reglado reglado.json

    # Convertir sin reglado (comportamiento actual)
    python -m md2gcode.cli_reglado documento.md

    # Forzar tipo de hoja al detectar
    python -m md2gcode.cli_reglado --detectar-reglado hoja.png \
        --tipo-hoja doble_raya --salida reglado.json

Códigos de salida: `0` ok, `1` error, `2` rechazo por confianza
insuficiente, `3` PDF no soportado.

Sin `--reglado` ni `--tipo-hoja`, la CLI delega en `api.convert` con los
mismos argumentos que el proyecto ya usaba: el comportamiento es
exactamente el actual.

---

## 5. Integración en `layout.py`

Cambios de la Ronda 1 en `md2gcode/layout.py`:

- Parámetro nuevo opcional `reglado_cfg: Optional[ConfigReglado] = None`
  en `Layout.__init__`. Ninguna firma existente cambió.
- Con reglado activo: en `_text_block`, cada línea de texto consulta la Y
  del renglón actual (`CursorReglado`), traza el texto con su base sobre
  esa Y y avanza un renglón. `_cy` se mantiene coherente para bloques que
  no son líneas de texto (plots, tablas, hrules).
- Sin reglado (`reglado_cfg=None`): el camino es el mismo de antes, con
  `_cy` avanzando por tamaño de letra. Ningún `_advance` ni `_flush` extra.
  La salida es idéntica a la actual.
- H1 ya no genera línea automática: se eliminó solo la llamada a
  `_hrule()` tras un H1 en `run()`. Los `---` explícitos (bloque `hrule`)
  se conservan intactos. El espaciado posterior al H1 no cambia más allá
  de la ausencia de la línea.
- **Crecimiento de página (TAREA 1).** `run()` llama a `_planificar_altura`
  antes de emitir la primera página: fija `_cy_max_planificado` (y
  `_cy_max`) al alto que necesita el bloque completo de renglones, con
  `_altura_necesaria_reglado` (primer renglón − margen + cap máximo). Sin
  reglado, `_cy_max` es `config.CY1` y todo es idéntico al original. En
  `_flush` se pasa `alto_pagina_mm` a `GCodeWriter`/`PDFWriter` (por
  introspección) y el alto crecido al canvas del PDF; al empezar una
  página nueva, `_cy_max` vuelve a `_cy_max_planificado` (el crecimiento
  es por página).
- **Paso del alto/borde efectivo a los glifos.** El texto ya no se dibuja
  con `eng.segments(...)` directo: pasa por `_segments_texto`, que
  entrega a `TextEngine.segments` el alto efectivo
  (`max(AREA_H, _cy_max)`) y el borde inferior efectivo
  (`min_y = CY0 − margen_inf` cuando hay reglado, `CY0` cuando no). Así
  los glifos no se recortan a 210 mm en las líneas por encima de la
  página, y los descendentes de la última línea aceptada (base con
  `Y_hoja >= 0` aunque `Y_página < 0`) no se aplastan a 0.0. Se usa en
  `_text_block` (con y sin reglado, y en `_render_latex_line`), `_table`
  (cabecera y celdas) y `_plot_block` (título y etiqueta X); por
  introspección, para no romper motores/subclases sin esos kwargs.

---

## 6. Flujo de prueba paso a paso

### 6.1 Pruebas nuevas

    # Unidad de reglado.py
    python -m unittest pruebas.test_reglado -v

    # Detector con imágenes sintéticas
    python -m unittest pruebas.test_calibrar_reglado -v

    # Integración en layout.py y H1 sin _hrule
    python -m unittest pruebas.test_integracion_reglado -v

Qué cubren:

- `test_reglado.py`: Y descendente del renglón n (renglón 0 arriba),
  conteo hasta 0 mm, caso medido del detector, base inferior de doble raya,
  avanzar, reiniciar, construcción desde `reglado.json`, validación,
  errores claros, ida y vuelta y utilidades.
- `test_calibrar_reglado.py`: imágenes sintéticas de cuadrícula, doble
  raya, raya simple y papel verde de contabilidad; las columnas verticales
  nunca contaminan el paso; rechazo por confianza insuficiente; imagen en
  blanco rechaza; resultado compatible con `reglado.json` v1.
- `test_integracion_reglado.py`: con reglado cada línea cae sobre un
  renglón; sin reglado la salida es idéntica a la actual; H1 no genera
  hrule; `---` explícito se conserva; y, con la calibración del escaneo
  real, el documento de 32 líneas sale en **1 página** (no se omiten
  renglones; la página crece).

Solo stdlib + PIL + numpy para el reglado/detector. Sin letra real ni
correos. Los tres archivos originales de reglado contienen 74 pruebas
(40 de `reglado.py`, 17 del detector y 17 de integración); con Ronda 2,
el repositorio contiene **93 tests**: esos 74 + 11 de ecuaciones + 7 de
registro de impresión + 1 de reinicio del cursor al final de página.

### 6.2 Suite de equivalencia

La suite `pruebas/probar_equivalencia.py` **sí se modificó** para la
divergencia H1: se añadió una banda en G-code (50 mm bajo la regla
ignorada y 2 mm sobre ella, solo en las páginas con una regla ignorada),
un fallback de 1,25 pt en PDF para los vértices de partición que el clamp
N1 añade al fusionar/partir distinto la misma tinta, y el conteo de
reglas ignoradas contra el número de H1 del Markdown
(`contar_h1_markdown`); si el conteo no cuadra, o si un `---` falta en un
lado, FALLA. Las pruebas nuevas de reglado no la tocan.

La suite contiene **46 comprobaciones**. El criterio de aceptación de
esta corrección es **46/46 PASA, exit 0**, con el compositor manuscrito
desactivado. No se afirma aquí que esta entrega haya obtenido ese resultado:
la verificación final corresponde a la ejecución local de Muse.

### 6.3 Flujo con escaneos reales

1. Escanear la hoja física (o cargar su PDF).
2. Detectar el reglado:

       python -m md2gcode.cli_reglado --detectar-reglado hoja.png --salida reglado.json

   Si la confianza es insuficiente, la CLI rechaza con `[RECHAZO]` y
   código 2; en ese caso, revisar la imagen o forzar el tipo de hoja con
   `--tipo-hoja` solo si se está seguro.
3. Convertir con reglado:

       python -m md2gcode.cli_reglado documento.md --reglado reglado.json

4. Comprobar que el texto cae sobre los renglones en el PDF/G-code
   generado. `layout.py` ya no conserva `config.CY0` sin cambios cuando hay
   reglado: el borde inferior efectivo es `CY0 − margen_inf` (con el
   margen por defecto, −13.0), y la página crece si el bloque de renglones
   es más alto que la página (ver secciones 1 y 5). La última línea se
   acepta en la misma página si su `Y_hoja >= 0`.

---

## 7. Ronda 2: ecuaciones manuscritas (opt-in)

El módulo `md2gcode/ecuaciones.py` compone expresiones con glifos y
elementos geométricos: letras/números, operadores, fracciones, raíces y
super/subíndices. La integración se activa explícitamente mediante:

```
python -m md2gcode.cli_registro documento.md --ecuaciones-manuscritas
```

En la API, el parámetro es `ecuaciones_manuscritas=True` para `convert()` o
`render_pages()`. Su valor por defecto es `False`. Sin la opción, `Layout`
no entrega `TextEngine` a `latex_to_segments()` ni a `latex_width_mm()`;
por tanto, las expresiones siguen el camino mathtext/esqueleto de v2.3.
Si matplotlib no está disponible, LaTeX se omite y no se usa el compositor
como sustituto.

Los bloques `$$...$$` mantienen la línea base de v2.3:
`y - 1.8 * lh`, con una reserva mínima de `2 * lh`. Si el compositor está
activado y la caja es más alta, se reserva su altura real.

## 8. Ronda 2: registro 1:1 escáner–impresora (opt-in)

`md2gcode/registro_impresion.py` representa la calibración como una
transformación afín 2D:

```
x_pdf = a*x_mm + b*y_mm + e
y_pdf = c*x_mm + d*y_mm + f
```

El perfil contiene la transformación, el área imprimible, metadatos y
tolerancias declaradas. `calibrar()` estima los seis parámetros a partir
de puntos emparejados y puede medir el error en puntos de control separados.
`guardar_perfil()` y `cargar_perfil()` persisten el JSON.

La exportación con perfil se hace con `cli_registro.py`:

```
python -m md2gcode.cli_registro --registro perfil.json \\
  --exportar-md documento.md --output-dir salida
```

`Layout` transforma los segmentos en milímetros antes de pasarlos a
`PDFWriter`; no se transforma un PDF ya serializado. Un perfil identidad
devuelve los segmentos originales, para no introducir cambios numéricos.
El perfil no altera el G-code ni `cli_reglado.py`. La precisión física
depende del escáner, el alimentador y la calibración; las tolerancias del
JSON son mediciones declaradas, no garantías.

## 9. Ronda 2: cursor de reglado (Tarea C)

`_flush()` no reinicia inmediatamente el cursor. Marca el reinicio como
pendiente y `_posicionar_en_renglon()` lo consume antes de ubicar el primer
contenido de la página siguiente. Esto conserva `renglon_actual` tras el
flush final de `run()` y reinicia a renglón 0 cuando hay un salto de página
real.

## 10. Verificación completa

Ejecutar desde la raíz del repositorio:

```
python -m unittest discover -s pruebas -v
python pruebas/probar_equivalencia.py
```

El inventario contiene **93 tests** (74 de la Ronda 1 + 11 de ecuaciones
+ 7 de registro + 1 de Tarea C) y **46 comprobaciones** en la suite de
equivalencia. Los criterios de aceptación son 93 tests sin fallos (exit 0)
y 46/46 PASA (exit 0) con `--ecuaciones-manuscritas` desactivado. No se
declara que esos resultados hayan sido obtenidos en esta sesión; la
verificación final se ejecuta en el entorno local de Muse.

Los tests y `pruebas/mi_letra_ejemplo.json` usan datos sintéticos. El
fixture de fuente incluido es de líneas rectas y no contiene letra real.
No se incorporan correos personales ni una fuente manuscrita privada.

---
