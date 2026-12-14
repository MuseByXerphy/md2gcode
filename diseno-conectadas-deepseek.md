# Diseño conectadas DeepSeek (2026-12-14)
Chat: https://chat.deepseek.com/a/chat/s/b00d0289-d8b1-4d10-99b7-c0b5b9258287
Clave: no aprender todos los pares; uniones por tipo de entrada/salida (lower/upper/diag/null), no por par de letras. Muestras: 3 hojas, ~150 palabras: letras sueltas, 30 bigramas frecuentes en español (en, de, la, es, el, que, os, as, er, ar...) 3 veces en palabras distintas, y hoja de bordes (mayúsculas, números, puntuación, dobles).
Extracción: binarizar, segmentar palabras, corte en zona de unión por densidad/curvatura, entrada/salida con punto, ángulo y altura sobre línea base. Unión Bézier cuadrática con 3 parámetros: lift, curvatura, length_ratio; perfil personal connect_rate, avg_lift, pen_lift_rate.
No conectar: mayúsculas, números, puntuación; x/z/dobles según perfil. Variación 3 capas + huella SHA-256 por palabra, cero repetidas en 20 páginas. G-code sin levantar pluma en uniones, avance 10-15% más lento en la unión.
