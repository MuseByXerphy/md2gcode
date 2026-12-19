# Editor de estructura

Rama experimental separada del humanizador; `main` estable.

Bloques vectoriales editables (posición, tamaño, escala, rotación), perfil de hábitos de estructura, errores frecuentes conservados sin autocorrección, editor web de un archivo. Pruebas 16/16. Pendiente conectar al G-code real.

## Alcance
El editor es para que el humano edite, cree o modifique; no extrae la huella del usuario, eso es del humanizador. Debe poder usarse por terminal, por relleno de coordenadas y sobre una hoja transparentada como guía.

## Pendiente
- Quitar GUI vieja; interfaz simple: cargar documento, ajustar parámetros, PDF.
- Editor rápido sin ralentizar el motor: lienzo en vivo con variante predicha, relleno de coordenadas desde PDF/escaneo, terminal y hoja transparentada.
- Conectar bloques al G-code real, paginación, colisiones.
