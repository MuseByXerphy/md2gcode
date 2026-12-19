# Humanizador experimental

Rama experimental; `main` se mantiene estable.

## Avances 2026-12-18/19
- Investigación: escaneos reales + captura táctil para orden de trazos; Graves como experimento posterior; redes de imagen fuera del producto.
- `md2gcode/humanizer/`: calibración de escaneos, perfil_humanizador.json, motor página/renglón/letra OU/AR(1) con semilla, CLI.
- Separación por color: la rejilla cian impresa no se cuenta como tinta; escaneo en grises aborta salvo `--forzar-grises` con calidad degradada; barra/texto impresos enmascarados por coordenadas.
- `captura/index.html`: captura táctil de trazos (x, y, t, pen up/down) exporta JSON.
- `layout_editor/`: bloques vectoriales editables, perfil de hábitos de estructura, errores frecuentes conservados sin autocorrección, editor web de un archivo; pruebas 16/16.
- Pendiente: conectar layout al G-code real, validar con escaneos reales, hábitos solo tras validación.

## Alcance
El humanizador incluye el extractor de estructura: extraer la huella del usuario (letra y hábitos de estructura) es parte del humanizador. El editor es aparte.

## Pendiente
- Probar con escaneos reales del usuario (color, pluma negra, sin recortar).
- Generar perfil_humanizador.json y validar contra páginas reales.
- Captura táctil para orden de trazos; Graves solo si quedan defectos de orden.
