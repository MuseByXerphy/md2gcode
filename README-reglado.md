# README: Reglado, ecuaciones manuscritas y registro 1:1

Guía de detalle de `md2gcode` para escribir sobre los renglones físicos de tu libreta, componer ecuaciones con tu propia letra y registrar la impresión 1:1 entre una hoja escaneada y la impresora.

Está pensada para quien ya usa `md2gcode` y quiere activar estas funciones. Todas son **opcionales** y están **desactivadas por defecto**: sin ellas, el programa se comporta como siempre.

---

## 1. Qué es el reglado

El motor de `md2gcode` avanza las líneas de texto según el tamaño de la letra (`CAP_H` + `LINE_GAP_RATIO`). No conoce los renglones impresos de la libreta, así que el texto no cae sobre ellos.

El reglado es una **calibración física opcional** que le dice al motor dónde están los renglones de la hoja. Con reglado activo, cada línea de texto se ancla a un renglón: **la línea base de escritura ES el renglón**. Sin reglado, el comportamiento es exactamente el de siempre.

El reglado describe solo geometría de papel:

- paso entre renglones (`paso_mm`),
- posición de la línea de referencia del primer renglón (`primer_renglon_mm`, Y física medida desde el borde inferior de la hoja),
- tipo de hoja (`tipo_hoja`): `cuadriculada`, `doble_raya` o `raya_simple`,
- tipo de papel (`tipo_papel`): `blanco` o `verde_contabilidad`.

`tipo_hoja` y `tipo_papel` son independientes: el papel verde de contabilidad puede tener reglado simple o doble raya.

### Cómo se numeran los renglones

El conteo es **desde arriba**: el renglón 0 es la línea de referencia que devuelve el detector. En `doble_raya`, esa referencia es la línea **inferior** de la primera pareja; en `raya_simple` y `cuadriculada`, es la propia línea horizontal del renglón. Como el origen físico está abajo a la izquierda y Y crece hacia arriba, cada renglón lógico posterior tiene una Y menor:

    Y(n) = primer_renglon_mm - n * paso_mm

`primer_renglon_mm` no se invierte ni se recalcula al cargar la detección: es directamente la Y de esa línea de referencia. Se rechaza una coordenada que llegue al borde inferior de la hoja (Y ≤ 0) o quede por debajo de él. El conteo incluye los índices que cumplen `primer_renglon_mm - n * paso_mm > 0`, sin descontar la separación interna de una pareja.

Para `doble_raya`, la Y del renglón n representa la línea **inferior** de la pareja, que es la base de escritura y la referencia que entrega el detector. La línea **superior** de la pareja n está en `y_renglon(n) + separacion_par_mm`. Por tanto, la separación se suma para localizar la línea superior; nunca se resta de la referencia detectada.

### Crecimiento de página

Cuando el bloque de renglones detectado es más alto que la página, la página **crece** lo justo para que todo el bloque quepa en **una sola página**. El alto se planifica **antes de emitir** la primera página, así que el PDF y el G-code salen ya con el alto crecido.

Ejemplo medido: calibración con primer renglón 228.08 mm, paso 6.9427 mm y margen inferior 13.0 mm → alto de página 224.08 mm. El mapeo hoja-página no cambia (`Y_página = Y_hoja − margen`), así que cada línea base sigue coincidiendo con su renglón del escaneo. La última línea se acepta en la misma página si su `Y_hoja >= 0` (aunque su `Y_página` caiga unas décimas por debajo de 0); solo se omite un renglón si no existe en la hoja física (el cursor del reglado ya se salió de ella).

---

## 2. Formato `reglado.json` (v1)

Archivo JSON versionado, en milímetros. Estructura completa:

```json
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
```

Campos:

| Campo | Tipo | Obligatorio | Descripción |
|---|---|---|---|
| `version` | int | sí | Debe ser 1. |
| `unidades` | str | sí | Debe ser `"mm"`. |
| `tipo_hoja` | str | sí | `cuadriculada` \| `doble_raya` \| `raya_simple`. |
| `tipo_papel` | str | sí | `blanco` \| `verde_contabilidad`. |
| `paso_mm` | float | sí | Separación vertical entre renglones (> 0). |
| `primer_renglon_mm` | float | sí | Y de la línea de referencia del renglón 0 desde el borde inferior; en `doble_raya` es la inferior de la pareja. |
| `alto_hoja_mm` | float | sí | Alto físico de la hoja (> 0). |
| `ancho_hoja_mm` | float | sí | Ancho físico de la hoja (> 0). |
| `separacion_par_mm` | float \| null | solo `doble_raya` | Separación interna de la pareja (0 < s < `paso_mm`). |
| `confianza` | float \| null | no | 0..1 del detector; `null` si es manual. |
| `origen` | str | no | `manual` \| `detector` (defecto `manual`). |

**Validación estricta al cargar:** versión soportada, unidades `mm`, valores numéricos finitos, `paso_mm` en rango razonable y `primer_renglon_mm` dentro de la hoja y por encima de 0 mm (borde inferior de la hoja usado por este módulo). En `doble_raya` no se resta ni se exige margen bajo la referencia: esta ya es la línea inferior de la primera pareja. `doble_raya` exige `separacion_par_mm` válida y los otros tipos la prohíben; `confianza` debe estar en [0, 1]. Cualquier fallo lanza `RegladoArchivoError` con un mensaje que indica campo y valor.

---

## 3. Detección del reglado con `--detectar-reglado`

`md2gcode/calibrar_reglado.py` detecta el reglado de una foto/escaneo (PNG/JPG) o de un PDF rasterizable y produce un `reglado.json` v1 compatible.

### Tipos de hoja

- **`raya_simple`**: una línea horizontal por renglón. El paso es la distancia entre líneas.
- **`doble_raya`**: pares de líneas separadas por una distancia pequeña (< ~0,35·paso). `primer_renglon_mm` identifica la línea **inferior** de la primera pareja y es la base de escritura. La línea superior de la pareja n está en `y_renglon(n) + separacion_par_mm`. El paso es la distancia entre parejas.
- **`cuadriculada`**: hay estructura vertical regular además de las horizontales. El paso es el de las horizontales; las verticales solo sirven para clasificar.

### Tipos de papel

- **`blanco`**: fondo claro, líneas oscuras.
- **`verde_contabilidad`**: papel verde pálido con líneas verde más oscuro. El detector no convierte a gris estándar a ciegas: evalúa los canales `gris`, `R`, `G`, `B`, `G−R` y `saturación`, y elige el de mayor contraste vertical.

### Regla fundamental

Las líneas verticales **nunca** participan en el cálculo del paso. Se eliminan con una apertura morfológica horizontal (kernel `1×L`, `L ≈ ancho/30`, implementada con filtros 1D de mínimo/máximo separables, sin OpenCV). Solo se usan, si acaso, para clasificar `cuadriculada`.

### Confianza 0–1

El detector devuelve `confianza` en [0, 1] con componentes explícitos: `n_renglones`, `cobertura_altura`, `pasos_regulares` (±10 % de la mediana), `snr`, `fft`, `residuo_rms` del ajuste `y0 + n·T` y `acuerdo_franjas` (izquierda/derecha). El umbral de aceptación es `UMBRAL_CONFIANZA_ACEPTABLE = 0.45`.

### Rechazo por confianza insuficiente

Si la confianza es menor que el umbral, el detector lanza `DeteccionRechazada` (subclase de `ErrorDeteccion`) con `motivo`, `confianza` y `componentes`. No se inventan valores. La CLI lo captura e imprime `[RECHAZO] ...` por `stderr` con código de salida `2`. También se rechaza si el resultado no valida contra `reglado.ConfigReglado` (p. ej. `primer_renglon_mm` fuera de la hoja) o si se fuerza `doble_raya` sin separación detectada.

### Límite exacto del PDF

Sin dependencias nuevas no hay un rasterizador de PDF en stdlib+PIL+numpy. `PIL.Image.open(pdf)` solo funciona si el sistema tiene Ghostscript y el plugin de PIL disponible; en la mayoría de equipos no lo está. En ese caso se lanza `PDFNoSoportado` con el límite explicado y la ruta soportada: **convertir el PDF a PNG/JPG externamente** (p. ej. `pdftoppm -png -r 300 entrada.pdf pagina`) y pasar el PNG. No se invocan binarios externos en silencio ni se inventa rasterización.

---

## 4. CLI de reglado: `cli_reglado`

Punto de entrada: `md2gcode/cli_reglado.py` (módulo nuevo y mínimo; no reemplaza a `cli_realista.py`, que no está en el paquete leído).

```bash
python -m md2gcode.cli_reglado --help
```

### Opciones de reglado

| Opción | Efecto |
|---|---|
| `--reglado reglado.json` | Activa una calibración existente al convertir. |
| `--detectar-reglado imagen_o_pdf` | Detecta el reglado y escribe/imprime `reglado.json`. |
| `--salida reglado.json` | Con `--detectar-reglado`: ruta donde escribir. Sin `--salida`, imprime por stdout. |
| `--tipo-hoja {cuadriculada,doble_raya,raya_simple}` | Fuerza el tipo de hoja (detección o `--reglado`). |
| `--tipo-papel {blanco,verde_contabilidad}` | Fuerza el tipo de papel al detectar. |
| `--dpi`, `--ancho-hoja-mm`, `--alto-hoja-mm` | Parámetros físicos de la detección. |
| `--json` | Con `--detectar-reglado`: incluye componentes de confianza. |

### Opciones de conversión (las actuales, reexpuestas)

`--font`, `--font-path`, `--output-dir`, `--format {gcode,pdf}`, `--orientation`, `--merge-gap`, `--blank`, `--strict-font`, `--verbose`.

### Ejemplos

```bash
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
```

### Códigos de salida

- `0`: ok
- `1`: error
- `2`: rechazo por confianza insuficiente
- `3`: PDF no soportado

Sin `--reglado` ni `--tipo-hoja`, la CLI delega en `api.convert` con los mismos argumentos que el proyecto ya usaba: el comportamiento es exactamente el actual.

---

## 5. Flujo de trabajo con escaneos reales

1. **Escanea** la hoja física (o carga su PDF).
2. **Detecta** el reglado:

   ```bash
   python -m md2gcode.cli_reglado --detectar-reglado hoja.png --salida reglado.json
   ```

   Si la confianza es insuficiente, la CLI rechaza con `[RECHAZO]` y código 2; en ese caso, revisa la imagen o fuerza el tipo de hoja con `--tipo-hoja` solo si estás seguro.
3. **Convierte** con reglado:

   ```bash
   python -m md2gcode.cli_reglado documento.md --reglado reglado.json
   ```

4. **Comprueba** que el texto cae sobre los renglones en el PDF/G-code generado. Con reglado, el borde inferior efectivo es `CY0 − margen_inf` (con el margen por defecto, −13.0), y la página crece si el bloque de renglones es más alto que la página (ver secciones 1 y 2). La última línea se acepta en la misma página si su `Y_hoja >= 0`.

---

## 6. Ecuaciones manuscritas (opt-in)

El módulo `md2gcode/ecuaciones.py` compone expresiones con glifos y elementos geométricos: letras/números, operadores, fracciones, raíces y super/subíndices. La integración se activa explícitamente mediante:

```bash
python -m md2gcode.cli_registro documento.md --ecuaciones-manuscritas
```

En la API, el parámetro es `ecuaciones_manuscritas=True` para `convert()` o `render_pages()`. Su valor por defecto es `False`. Sin la opción, `Layout` no entrega `TextEngine` a `latex_to_segments()` ni a `latex_width_mm()`; por tanto, las expresiones siguen el camino mathtext/esqueleto habitual. Si matplotlib no está disponible, LaTeX se omite y no se usa el compositor como sustituto.

Los bloques `$$...$$` mantienen la línea base habitual: `y - 1.8 * lh`, con una reserva mínima de `2 * lh`. Si el compositor está activado y la caja es más alta, se reserva su altura real.

---

## 7. Registro 1:1 escáner–impresora (opt-in)

`md2gcode/registro_impresion.py` representa la calibración como una transformación afín 2D:

    x_pdf = a*x_mm + b*y_mm + e
    y_pdf = c*x_mm + d*y_mm + f

El perfil contiene la transformación, el área imprimible, metadatos y tolerancias declaradas. `calibrar()` estima los seis parámetros a partir de puntos emparejados y puede medir el error en puntos de control separados. `guardar_perfil()` y `cargar_perfil()` persisten el JSON.

La exportación con perfil se hace con `cli_registro.py`:

```bash
python -m md2gcode.cli_registro --registro perfil.json \
  --exportar-md documento.md --output-dir salida
```

`Layout` transforma los segmentos en milímetros antes de pasarlos a `PDFWriter`; no se transforma un PDF ya serializado. Un perfil identidad devuelve los segmentos originales, para no introducir cambios numéricos. El perfil no altera el G-code ni `cli_reglado.py`.

**Sobre la precisión:** la precisión física depende del escáner, el alimentador y la calibración; las tolerancias del JSON son mediciones declaradas, **no garantías**. Ten en cuenta los márgenes de seguridad de tu impresora y las limitaciones de los alimentadores de hojas.

---

## 8. Comportamiento al cambiar de página

Al cambiar de página, el cursor de reglado no se reinicia inmediatamente: el reinicio queda **pendiente** y se consume antes de ubicar el primer contenido de la página siguiente. Esto conserva `renglon_actual` tras el flush final y reinicia a renglón 0 cuando hay un salto de página real.

---

## 9. Tests

El repositorio contiene **107 tests**. Para ejecutarlos desde la raíz del repositorio:

```bash
python -m unittest discover -s pruebas -v
```

Los tests y `pruebas/mi_letra_ejemplo.json` usan datos sintéticos. El fixture de fuente incluido es de líneas rectas y no contiene letra real.

---

## 10. Privacidad

La única consulta de red es el aviso de actualización a GitHub al arrancar; se apaga con `--sin-aviso-actualizacion` o `MD2GCODE_SIN_AVISO=1`. Tu letra real **no va en ningún repo**. Los tests usan datos sintéticos y el fixture de fuente incluido es de líneas rectas, sin letra real. No se incorporan correos personales ni una fuente manuscrita privada.