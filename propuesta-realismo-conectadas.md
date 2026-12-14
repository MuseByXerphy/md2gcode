# Propuesta decidida: realismo + conectadas (2026-12-14)
Comparados ChatGPT y Kimi (realismo), DeepSeek y Gemini (conectadas). Coinciden en lo esencial.
Decisión: base Kimi (diagnóstico del código real) + parámetros ChatGPT + conectadas por tipo DeepSeek con muestras Gemini.
1. Clave de ocurrencia (semilla, página, renglón, ocurrencia): hoy la variante sale del hash de la línea entera, líneas idénticas salen idénticas. Arreglo primero.
2. Interpolación continua entre las 2 variantes (alinear, remuestreo por arco), extrapolación acotada.
3. Estado de la mano correlacionado (OU por mm de escritura): inclinación, tamaño, línea base, presión derivan suave por renglón y página.
4. Deformación local suave por aparición + contexto + presión por pasadas.
5. Conectadas: uniones por tipo de entrada/salida (bajo/alto/diagonal/nulo), no por par; muestras 2-3 hojas de palabras y frases reales; no conectar mayúsculas, números, puntuación.
6. Prueba: 20 páginas, cero letras ni palabras idénticas, distancia mínima medida.
Muestras que se pedirían al usuario: 2-3 hojas con palabras frecuentes y frases corridas escritas normal, escaneadas.
Orden: núcleo anti-repetición primero, conectadas después. Sin implementar hasta su sí.

## Actualización 2026-12-14 13:13 (3 opciones más, combinadas)
Realismo Gemini y DeepSeek, conectadas ChatGPT. Se suma: t~Beta(2,2)/Beta(1.5,1.5), OU 3 escalas micro/renglón/fatiga sin reinicio, factores contexto 0.75-1.15, familias F1-F6 con prioridad real>familia>síntesis>no conectar, confianza 0.70, historial 20 págs, muestras 3 hojas (60-80 palabras + sílabas, 8-12 frases). Orden y decisión anteriores se mantienen.
