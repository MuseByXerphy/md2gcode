# Editor de estructura

Rama experimental separada del humanizador; `main` estable.

Bloques vectoriales editables (posición, tamaño, escala, rotación), perfil de hábitos de estructura, errores frecuentes conservados sin autocorrección, editor web de un archivo.

## Alcance
El editor es para que el humano edite, cree o modifique; no extrae la huella del usuario, eso es del humanizador. Debe poder usarse por terminal, por relleno de coordenadas y sobre una hoja transparentada como guía.

## Estado
- GUI vieja quitada; interfaz simple con tres pestañas: Documento (cargar documento, ajustar parámetros, PDF), Lienzo en vivo y Coordenadas.
- Lienzo en vivo con variante predicha: misma regla de variante que el motor (`md2gcode/variantes.py`, por ocurrencia del carácter, estable al anexar), caché por línea y debounce; el motor no se invoca por tecla.
- Relleno de coordenadas desde PDF/escaneo: clic sobre la hoja guía a campos mm compatibles con `fields.py`, con dpi por eje, cropbox y rotación; imagen de fondo si hay Pillow, el PDF no se renderiza. Botón «Generar G-code…» en esa pestaña: campos mm de hoja convertidos a plotter con origen/escala de la pestaña (`campos_hoja_a_plotter`) y al motor real (`campos_a_gcode`, sin fusionar trazos). Orientación EXIF aplicada; DPI de foto (<150) no se acepta a ciegas, se confirma el tamaño en mm; el PDF guía no se dibuja de fondo y la pestaña lo avisa, con error si el texto de un campo sale del área 175x210 mm.
- Bloques al G-code real (`md2gcode/bloques.py`): el JSON `{blocks, perfil}` que exporta `layout_editor/editor.html` se convierte con `python -m md2gcode --blocks layout.json --output-dir gcode` (fuente con `--font`/`--font-path`). Ajuste uniforme sin deformar de la página del perfil al área del plotter, centrado; rotación horaria del editor a ángulo antihorario en mm con pivote en la esquina del bloque; escala multiplica tamaño, ancho de wrap y avance; separador como segmento real; lista con guion; código sin envolver y con error si una línea supera su caja. Texto plano, sin LaTeX. Sin jitter salvo `--human-jitter` explícito y `merge_gap` 0 por defecto en esta ruta. Glifos faltantes abortan con plantilla, sin `.gcode` a medias. Bloque fuera del área es error con su id, no recorte silencioso. El motor se importa solo al generar, nunca por tecla.
- Con la página por defecto (800x1100) el tamaño sale fiel al layout y usable para pluma: párrafo `tamano` 26 a unos 5.0 mm de caja, título 43 a unos 8.2 mm, código 22 a unos 4.2 mm; renglón estimado de 42 caracteres. Cambiar página/tamaños en el editor cambia el tamaño, no se estira al convertir.
- Handles de resize en `layout_editor/editor.html` (mouse y dedo, Pointer Events): tocar una esquina achica/agranda todo el elemento vía `escala` (caja y letra, esquina opuesta fija); tocar un borde cambia solo `ancho`/`alto` (borde opuesto fijo, respeta rotación). La vista previa y la lectura en mm se actualizan al arrastrar.
- Hoja guía calibrada en el mismo editor: cargar el escaneo como fondo transparente (opacidad ajustable, bloques encima), con tamaño físico en mm (vacíos por defecto) o DPI x/y × píxeles; prioridad mm explícitos > DPI manual > DPI del archivo (PNG pHYs / JPEG JFIF-EXIF leído al cargar, `dpi_archivo_*` en el JSON) > pedir el dato, origen de la esquina inferior izquierda de la hoja en coordenadas del plotter y escala fina x/y. Al cargar la imagen la página adopta su proporción (los bloques conservan su sitio relativo), para que la letra no se deforme cuando el tamaño físico calza con la imagen. El marco rojo muestra el área útil 175x210 sobre la guía; bloque fuera se marca y al generar es error, no recorte. El JSON exporta `{blocks, perfil, calibracion}`; la imagen no viaja en el JSON, solo la calibración.
- Con calibración activa el mapeo página->mm es 1:1 contra la hoja (`md2gcode/bloques.py: transformacion`), no el ajuste uniforme al área; sin calibración se conserva el ajuste de siempre. Si `sx` y `sy` difieren más de 0.5 % la exportación se bloquea en el editor y en Python (deformación, p. ej. escaneo A4 con mm de carta); la escala fina sigue para ajustes menores.
- PDF 1:1 de bloques: `python -m md2gcode --blocks layout.json --output-format pdf` genera una página vectorial de los mismos segmentos que el G-code; sin calibración MediaBox del área útil, con calibración MediaBox de la hoja física y puntos en coordenadas de hoja `(plotter-origen)/escala` (mismo lugar sobre la plantilla impreso al 100 %); trazo fuera del área es error antes de emitir, sin clamp.
- Reparto de trabajo: ChatGPT ideas, Gemini/Perplexity investigación, DeepSeek código, Muse ejecutor, Claude revisión final, el usuario prueba en hardware. En esta ronda (handles + hoja guía) el subagente ejecutor no tuvo navegador, así que NO se consultó a DeepSeek ni a Claude: fue revisión e implementación interna paralela, con pruebas automatizadas (transformaciones, resize JS puro vía node, export G-code/PDF). La revisión final de Claude sigue pendiente, no se afirma hecha.
- Origen propuesto (E3): al conocer el tamaño físico de la hoja (mm o px/DPI) el editor HTML propone el origen que centra esa hoja, con su escala fina, en el área útil 175×210; ya no hay origen de carta fijo. Si el origen sigue siendo la propuesta, cambiar hoja/escala lo recentra; si se tecleó a mano no se sobrescribe (botón «Proponer origen centrado» para forzarlo). Cambiar origen, escala, tamaño de hoja, escaneo (cargar/quitar) o importar un layout desmarca la confirmación, y exportar sigue bloqueado sin confirmar (también en Python, `bloques.py`).
- Vista previa de bloques (E4): `editor.html` dibuja cada bloque como segmentos SVG Hershey futural embebidos (la `sans` del motor), generados desde el paquete `hershey-fonts` por `layout_editor/generar_glifos_preview.py` (`--check` verifica que lo embebido coincide), sin fuente del navegador. Wrap, alineación, tamaño, alto de renglón, lista con guion, código sin envolver y separador siguen a `bloques.py`/`TextEngine` (tolerancia de wrap 0.1 mm convertida a unidades de página). ASCII tal cual del paquete; español (á é í ó ú ü ñ y mayúsculas, ¡ ¿) compuesto de base + diacrítico futural. Carácter no embebido: caja roja marcada y aviso, no se finge.
- Coordenadas Tk (E7): «Generar G-code» se bloquea si el tamaño de la guía no está confirmado (imagen con DPI ausente o <150 sin mm confirmados con «Confirmo tamaño guía»; PDF y DPI ≥150 derivan su tamaño) o si el origen no está confirmado. Cambiar hoja, origen, escala, rotación o guía desmarca «Confirmo origen»; editar el tamaño desmarca también «Confirmo tamaño guía» (girar no, es el mismo tamaño intercambiado). Ayudantes puros `guia_requiere_confirmar_mm`/`bloqueo_gcode_coordenadas` en `editor_vistas.py`.
- Correcciones de carrera/hoja/acentos/atomicidad: la carga del escaneo en `editor.html` lleva id y revisión de calibración; imagen y DPI se aplican juntos solo si esa carga sigue vigente, así un resultado viejo no pisa otro escaneo, un quitar fondo, un layout importado ni un cambio de calibración hecho mientras cargaba. Mientras carga no se exporta ni se confirma. Hoja inválida (valor presente no positivo o no finito, escala/origen borrados, DPI efectivo <150 sin mm en ese eje, sx/sy >0.5 %) desmarca la confirmación en HTML y en Tk, no deja confirmar hasta corregirla, bloquea exportar/generar y exige reconfirmar origen y tamaño (`errorHojaCalibracion` en el JS puro, espejo de `_normalizar_calibracion`; `hoja_valida` en `bloqueo_gcode_coordenadas`). La í de la vista previa apoya el agudo sobre el tallo sin punto y el texto descompuesto (NFD, p. ej. i + U+0301) se compone a NFC antes de buscar glifo, así ningún acento cae en la caja roja. Salidas del editor atómicas con `md2gcode/escritura_atomica.py` (temporal en el mismo directorio, fsync y `os.replace`; conserva modo y destino de enlace): G-code/PDF de bloques, JSON de coordenadas, G-code Tk, PDF del editor y plantilla de faltantes. Pruebas en `tests/test_editor_correcciones.py` y el caso Tk de hoja inválida en `tests/test_editor_e3_e4_e7.py`.
- Paquete del editor renombrado `layout_editor/layout_model/` (antes `layout_editor/md2gcode/`, tapaba al paquete principal en pytest desde la raíz).
- Detalle y decisiones en `docs/investigacion/lienzo-coordenadas.md`.

## Pendiente
- Paginación (hoy una sola página; bloque fuera del área es error) y colisiones (hoy solo aviso si el texto envuelto supera el alto de su caja).
- Validación física 1:1 con impresora, escáner y plotter reales (registro hoja-plotter con el origen/escala de calibración) y revisión final de la ronda E3/E4/E7.
- Al girar la hoja guía, los campos ya creados no giran con ella.
- Selector de fuente propia en la GUI de coordenadas (hoy `sans`; la CLI `--blocks` sí acepta `--font`/`--font-path`) y pestaña de bloques en la GUI Tk (hoy el editor de bloques es `editor.html` + CLI).
- Límites E4: la vista previa es futural/`sans`, no la fuente propia de `--font-path`, y va sin jitter como la ruta de bloques por defecto. El español compuesto sale igual en G-code/PDF `sans` (ver correcciones 2026-12-24 noche abajo); carácter sin glifo aborta con error, no se omite.
- Correcciones 2026-12-24 (noche), revisión final de Claude NO APTO sobre
  c483564 (código DeepSeek C1/C2/M3 y ChatGPT M1/M2 al llegar DeepSeek a su
  límite; Muse aplicó y probó): C1 la vista previa ya no se desplaza ni se
  comprime (`.block` sin border/padding, marcas con outline/box-shadow).
  C2 el español compuesto (á é í ó ú ü ñ Á É Í Ó Ú Ü Ñ ¡ ¿) se traza en
  G-code/PDF `sans` igual que en la vista previa, con NFC; cualquier
  carácter sin glifo en fuente integrada aborta nombrándolo y con los
  bloques/campos afectados, sin escribir salida (antes ñ/acentos se
  perdían en silencio con [OK]). En fuentes integradas no futural
  (serif, sans-medium) el español da ese error; `classic` comparte los
  glifos futural y compone igual. M1 Tk: foto con DPI <150 vacía ancho/alto,
  el clic no crea campos y confirmar no basta hasta escribir los mm
  reales. M2 Tk propone el origen centrado ((175-ancho*escala_x)/2,
  (210-alto*escala_y)/2) al iniciar, cargar guía y cambiar hoja/escala,
  sin pisar un origen tecleado a mano y desmarcando la confirmación.
  M3 imagen corrupta en el HTML bloquea exportar de verdad
  (`cargaFondoFallida`) hasta cargar una válida, quitar el fondo o
  escribir mm y reconfirmar. Pruebas: `test_c2_sin_perdida_silenciosa.py`,
  `test_editor_revision_c1_m3.py`, `test_editor_m1_m2.py` y Tk real con
  xvfb (foto sin DPI -> clic sin mm -> escribir 210x297 -> confirmar ->
  genera). Pendiente: validación física 1:1 (después de C1/C2), origen
  real/pasos por mm/pluma levantada, paginación, colisiones, selector de
  fuente en GUI y revalidación de Claude antes de main.
