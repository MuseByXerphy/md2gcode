# Diseño realismo Gemini (2026-12-14)
Chat https://gemini.google.com/app/f25da6f58a04d684
- Interpolación continua w entre variantes, remuestreo arco N=24-40; w evoluciona suave, no pegado a 0/1.
- Deformación: escala X/Y ±3.5-6% (|sx-sy|≤5%), slant ±2.5°, curvatura arco ±0.08-0.18mm, nodos ±0.06-0.15mm, baseline ±0.12-0.25mm.
- OU 3 escalas: micro λ 8-15mm, renglón 60-120mm, página/fatiga f 0-1 crece y se reinicia parcial.
- Contexto: enlace reduce espacio -0.15 a -0.40mm; inicio palabra +0.10-0.25mm; final cola +2-6%; mayúsculas ruido 60-75%; números varianza 40-65%.
- Presión por u: ataque 0-0.15, cuerpo ±15-25%, salida -10 a -25%.
- 2 variantes suficiente; 3 triángulo baricéntrico, 4 más cobertura.
- Prueba 20 págs: RMS normalizado ≥0.02-0.05mm entre pares, continuidad OU, bounds.
