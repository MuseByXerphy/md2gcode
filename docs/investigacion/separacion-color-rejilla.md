# Separación por color de la rejilla

Verificación propia y revisión de Claude (2026-12-19).

## Problema
La calibración en grises medía la rejilla cian impresa como tinta: 26 y luego 16 líneas base frente a 5 renglones reales en simulación a 300 dpi.

## Solución
Tinta negra: los tres canales bajos. Rejilla cian, margen rojo y cruces magenta conservan al menos un canal alto y saturación alta, así que se excluyen por color. Barra de 100 mm y texto impresos se enmascaran por coordenadas conocidas de la plantilla. Escaneo en grises o pseudo-gris aborta con aviso claro salvo `--forzar-grises`, que marca el perfil como calidad degradada. Imprimir y escanear en color, pluma negra.

## Referencias
- Lopresti y Kavallieratou (2010), [Ruling Line Removal in Handwritten Page Images](https://doi.org/10.1007/978-3-642-13562-6_8).
