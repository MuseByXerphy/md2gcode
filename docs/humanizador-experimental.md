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

## Verificación 2026-12-20: banco de palabra completa (manuscrito.py)
Código candidato probado en los 10 escaneos reales a 300 dpi, sin aplicar todavía:
- Renglones detectados por hoja: 9, 18, 16, 13, 17, 16, 19, 6, 18, 11 (total 143).
- Hoja de control con transcripción conocida: 18 renglones exactos, pero solo 1/18
  pasa la puerta de palabras (detectadas = reales). En prosa el conteo base queda
  corto y el valle guiado por la transcripción se rechaza con confianza 0.51-0.58,
  bajo el umbral 0.7.
- Título de control: 4 palabras detectadas contra 6 reales a 300 dpi.
- La tinta azul se detecta usando ambas tintas; limitar a tinta negra pierde los
  títulos azules. Al vectorizar, un umbral alto engrosa el trazo.
- Pendiente: recalibrar la confianza del valle guiado y repetir la tabla renglón
  por renglón contra la fuente antes de integrar el código. Solo los renglones que
  pasen la puerta entran al banco de palabra completa.

## Verificación 2026-12-20 (19:21): DP guiado, puerta recalibrada e integrada
`md2gcode/humanizer/manuscrito.py` (deps: numpy, opencv, pymupdf; no van en
requirements). Segmentación por DP que alinea el renglón con la transcripción
(costo por hueco, ancho esperado y posición) y puerta por margen contra la mejor
segmentación alternativa. Verificado localmente a 300 dpi en escaneos reales:
- Hoja de control (18 renglones, transcripción conocida): 13/18 pasan
  (antes 1/18; primera ronda del DP, 4/18). La prosa pasa; quedan fuera un
  renglón de prosa (ancho_palabra+hueco_sobrante) y las fórmulas.
  Cortes aceptados revisados en la imagen debug: caen en la frontera correcta.
- Hoja del título (16 renglones): 6/16. El título «Integral triple en
  coordenadas rectangulares» sigue fuera por margen (conf 0.28 < 0.30);
  «volumen» pasa.
- Control de textos equivocados (`--control`): otro_renglon 69/216 aceptados,
  orden_rotado 6/16, falta_palabra 6/16, sobra_palabra 8/18. La puerta es débil
  si la transcripción no es exacta: usarla con texto conocido (hojas par/impar)
  y revisar a ojo el debug de los aceptados con confianza baja.
- Muestra12 generada por el compositor desde el banco (palabras completas
  reales, sin promediar): trazo vectorizado todavía fino.
- Pendiente: hojas par/impar con texto conocido para llenar el banco, título
  hoja 6, grosor del trazo al vectorizar, conectar el banco al G-code.
