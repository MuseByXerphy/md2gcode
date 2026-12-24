# Editor de estructura

Rama experimental separada del humanizador; `main` estable.

Bloques vectoriales editables (posición, tamaño, escala, rotación), perfil de hábitos de estructura, errores frecuentes conservados sin autocorrección, editor web de un archivo.

## Alcance
El editor es para que el humano edite, cree o modifique; no extrae la huella del usuario, eso es del humanizador. Debe poder usarse por terminal, por relleno de coordenadas y sobre una hoja transparentada como guía.

## Estado
- GUI vieja quitada; interfaz simple con tres pestañas: Documento (cargar documento, ajustar parámetros, PDF), Lienzo en vivo y Coordenadas.
- Lienzo en vivo con variante predicha: misma regla de variante que el motor (`md2gcode/variantes.py`, por ocurrencia del carácter, estable al anexar), caché por línea y debounce; el motor no se invoca por tecla.
- Relleno de coordenadas desde PDF/escaneo: clic sobre la hoja guía a campos mm compatibles con `fields.py`, con dpi por eje, cropbox y rotación; imagen de fondo si hay Pillow, el PDF no se renderiza. Botón «Generar G-code…» en esa pestaña: campos mm al motor real (`campos_a_gcode`, sin fusionar trazos), con error si el texto de un campo sale del área 175x210 mm.
- Bloques al G-code real (`md2gcode/bloques.py`): el JSON `{blocks, perfil}` que exporta `layout_editor/editor.html` se convierte con `python -m md2gcode --blocks layout.json --output-dir gcode` (fuente con `--font`/`--font-path`). Ajuste uniforme sin deformar de la página del perfil al área del plotter, centrado; rotación horaria del editor a ángulo antihorario en mm con pivote en la esquina del bloque; escala multiplica tamaño, ancho de wrap y avance; separador como segmento real; lista con guion; código sin envolver y con error si una línea supera su caja. Texto plano, sin LaTeX. Sin jitter salvo `--human-jitter` explícito y `merge_gap` 0 por defecto en esta ruta. Glifos faltantes abortan con plantilla, sin `.gcode` a medias. Bloque fuera del área es error con su id, no recorte silencioso. El motor se importa solo al generar, nunca por tecla.
- Con la página por defecto (800x1100) el tamaño sale fiel al layout y usable para pluma: párrafo `tamano` 26 a unos 5.0 mm de caja, título 43 a unos 8.2 mm, código 22 a unos 4.2 mm; renglón estimado de 42 caracteres. Cambiar página/tamaños en el editor cambia el tamaño, no se estira al convertir.
- Handles de resize en `layout_editor/editor.html` (mouse y dedo, Pointer Events): tocar una esquina achica/agranda todo el elemento vía `escala` (caja y letra, esquina opuesta fija); tocar un borde cambia solo `ancho`/`alto` (borde opuesto fijo, respeta rotación). La vista previa y la lectura en mm se actualizan al arrastrar.
- Hoja guía calibrada en el mismo editor: cargar el escaneo como fondo transparente (opacidad ajustable, bloques encima), con tamaño físico de lo que abarca la imagen en mm o DPI x/y × píxeles (mm manda sobre DPI), origen de la esquina inferior izquierda de la hoja en coordenadas del plotter y escala fina x/y. Al cargar la imagen la página adopta su proporción (los bloques conservan su sitio relativo), para que la letra no se deforme cuando el tamaño físico calza con la imagen. El marco rojo muestra el área útil 175x210 sobre la guía; bloque fuera se marca y al generar es error, no recorte. El JSON exporta `{blocks, perfil, calibracion}`; la imagen no viaja en el JSON, solo la calibración.
- Con calibración activa el mapeo página->mm es 1:1 contra la hoja (`md2gcode/bloques.py: transformacion`), no el ajuste uniforme al área; sin calibración se conserva el ajuste de siempre. Escala anisótropa (`sx != sy`) permitida: esquinas y separadores exactos en mm, alto de glifo según `sy` y trazo deformado en x por `sx/sy` para conservar el sitio sobre la guía.
- PDF 1:1 de bloques: `python -m md2gcode --blocks layout.json --output-format pdf` genera una página vectorial con MediaBox exacto del área útil, de los mismos segmentos que el G-code (mismos lugares impreso al 100 %); trazo fuera del área es error antes de emitir, sin clamp.
- reparto de trabajo: ChatGPT ideas, Gemini/Perplexity investigación, DeepSeek código, Muse ejecutor, Claude revisión final, usuario prueba en hardware. En esta ronda (handles + hoja guía) el subagente ejecutor no tuvo navegador, así que NO se consultó a DeepSeek ni a Claude: fue revisión e implementación interna paralela, con pruebas automatizadas (transformaciones, resize JS puro vía node, export G-code/PDF). La revisión final de Claude sigue pendiente, no se afirma hecha.
- Detalle y decisiones en `docs/investigacion/lienzo-coordenadas.md`.

## Pendiente
- Paginación (hoy una sola página; bloque fuera del área es error) y colisiones (hoy solo aviso si el texto envuelto supera el alto de su caja).
- Validación física 1:1 con impresora, escáner y plotter reales (registro hoja-plotter con el origen/escala de calibración) y revisión final de Claude de esta ronda.
- Al girar la hoja guía, los campos ya creados no giran con ella.
- Selector de fuente propia en la GUI de coordenadas (hoy `sans`; la CLI `--blocks` sí acepta `--font`/`--font-path`) y pestaña de bloques en la GUI Tk (hoy el editor de bloques es `editor.html` + CLI).
