# Diseño conectadas ChatGPT (2026-12-14)
Chat https://chatgpt.com/c/6b203f10-dc68-83e9-9752-4844c895f50c
- Muestras: 3 hojas nuevas: 60-80 palabras diseñadas por grupos + sílabas ba/be/bi..., 8-12 frases naturales 100-150 palabras; 600dpi grises sin JPEG.
- Extracción semiautomática: esqueleto, segmentación asistida en zonas ambiguas, entrada/cuerpo/salida con ángulos/curvatura normalizados por H.
- Unión objeto independiente Bézier cúbica; convención cuerpo termina en salida.
- Modelo 3 niveles: letra, conexión por familias F1-F6, contexto; distinguir frecuencia vs probabilidad de conectar.
- Prioridad: real > familia > síntesis geométrica > no conectar. Puntuación ponderada 35/20/15/15/15, confianza mínima 0.70.
- Variación: longitud ±8%, altura ±0.08H, ángulo ±5°, curvatura ±10%; semilla jerárquica doc/página/palabra/aparición; historial 20 págs penaliza repetición.
- Pruebas: 80/20 por palabras, error posición ≤0.05H, tangente ≤8°, diversidad 200 apariciones cero idénticas, regresión equivalencia.
- 6 rondas, módulos ligaduras_* separados, optativo.
