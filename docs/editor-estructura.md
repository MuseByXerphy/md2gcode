# Editor de estructura

Rama experimental separada del humanizador; `main` estable.

Bloques vectoriales editables (posición, tamaño, escala, rotación), perfil de hábitos de estructura, errores frecuentes conservados sin autocorrección, editor web de un archivo.

## Alcance
El editor es para que el humano edite, cree o modifique; no extrae la huella del usuario, eso es del humanizador. Debe poder usarse por terminal, por relleno de coordenadas y sobre una hoja transparentada como guía.

## Estado
- GUI vieja quitada; interfaz simple con tres pestañas: Documento (cargar documento, ajustar parámetros, PDF), Lienzo en vivo y Coordenadas.
- Lienzo en vivo con variante predicha: misma regla de variante que el motor (`md2gcode/variantes.py`, por ocurrencia del carácter, estable al anexar), caché por línea y debounce; el motor no se invoca por tecla.
- Relleno de coordenadas desde PDF/escaneo: clic sobre la hoja guía a campos mm compatibles con `fields.py`, con dpi por eje, cropbox y rotación; imagen de fondo si hay Pillow, el PDF no se renderiza.
- Detalle y decisiones en `docs/investigacion/lienzo-coordenadas.md`.

## Pendiente
- Conectar bloques al G-code real, paginación, colisiones.
- Validación física 1:1 con impresora y escáner reales.
- Al girar la hoja guía, los campos ya creados no giran con ella.
