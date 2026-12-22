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
- Detalle y decisiones en `docs/investigacion/lienzo-coordenadas.md`.

## Pendiente
- Paginación (hoy una sola página; bloque fuera del área es error) y colisiones (hoy solo aviso si el texto envuelto supera el alto de su caja).
- Validación física 1:1 con impresora y escáner reales.
- Al girar la hoja guía, los campos ya creados no giran con ella.
- Selector de fuente propia en la GUI de coordenadas (hoy `sans`; la CLI `--blocks` sí acepta `--font`/`--font-path`) y pestaña de bloques en la GUI Tk (hoy el editor de bloques es `editor.html` + CLI).
