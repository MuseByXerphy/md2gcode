# Lienzo en vivo y relleno de coordenadas

Trabajo del 2026-12-20 en la rama `editor-estructura`. Código de DeepSeek,
revisión de diseño de ChatGPT y Gemini en paralelo, verificación local con
pruebas contra el motor real. Claude no se usó en esta ronda para guardar
sus tokens.

## Problema

La variante de cada glifo se elegía con
`crc32(semilla|posición|texto_completo)`. Al teclear cambiaba el texto
completo y cambiaban todas las variantes, así que un lienzo en vivo no
podía predecir la variante que usaría el motor al generar.

## Decisión: variante por ocurrencia, compartida

`md2gcode/variantes.py` es la única fuente de la regla: semilla (puede ser
`None`, como `jitter.seed` del motor), carácter ya traducido por alias y
número de ocurrencia de ese carácter en el texto procesado, sin repetir la
variante inmediata anterior del mismo carácter si hay más de una. El motor
(`fonts.py`) y el lienzo llaman a la misma función.

- Anexar texto al final no cambia las variantes anteriores.
- Insertar el mismo carácter antes desplaza las ocurrencias posteriores de
  ese carácter y puede cambiar sus variantes. Se aceptó ese límite: la
  alternativa de guardar una identidad por ocurrencia según el historial de
  edición haría que la predicción dejara de coincidir con el motor, que
  solo recibe texto.
- El alcance es el texto que recibe el motor en cada llamada, normalmente
  una línea. El lienzo predice por línea, igual que el motor.
- La escala del lienzo es la del motor, `k = tamaño / units_per_em`, con
  avance de espacio `space_w * k` sin tracking y de glifo
  `(width + tracking) * k`. Una primera versión usaba
  `tamaño / cap_height` y salía 1.33 veces mayor; lo cazó la auditoría
  contra el motor y ahora hay una prueba de paridad con `TextEngine` real.

## Lienzo sin ralentizar el motor

`md2gcode/lienzo.py` no importa tkinter ni el motor. Caché por línea con
contadores de aciertos, fallos y caracteres recalculados: editar una línea
no recalcula las demás. Debounce con reloj inyectable para no recalcular
por tecla. Los glifos faltantes se marcan con una caja y se listan; no se
inventa letra. El motor solo se invoca al generar PDF o G-code, nunca al
teclear.

## Coordenadas desde PDF o escaneo

`md2gcode/coordenadas.py` convierte píxeles de escaneo (origen superior
izquierdo) y puntos PDF (origen inferior izquierdo) a milímetros de campo
(origen inferior izquierdo, `y` = línea base), que es el formato que ya
acepta `fields.py`.

- Si el usuario da el tamaño físico en mm, manda sobre el dpi.
- El dpi puede ser distinto en x y en y.
- Del PDF se usa el cropbox visible con su desplazamiento respecto al
  origen; `/Rotate` es giro horario de visualización. Ignorar el
  desplazamiento del cropbox movería todo el formulario.
- Los campos se validan con los rangos reales de `fields.py` y las claves
  opcionales no se exportan si no se pidieron. En particular
  `line_height` es milímetros absolutos entre líneas: exportar un valor
  por defecto inventado aplastaría los campos multilínea.
- Esto da coordenadas nominales coherentes sobre la hoja guía. La
  coincidencia física al imprimir sobre la hoja real depende de la
  alimentación, la escala del controlador y la calibración de
  `registro_impresion.py`, que sigue siendo la autoridad para el registro
  escáner-impresora. No se promete registro exacto sin esa calibración y
  una prueba impresa al 100 %.

## Referencias

- PDF 32000, cajas de página y rotación:
  [ISO 32000-2](https://www.iso.org/standard/75839.html) y la documentación
  de [pypdf sobre cajas y rotación](https://pypdf.readthedocs.io/en/stable/user/cropping-and-transforming.html).
- Haines et al. (2016),
  [My Text in Your Handwriting](https://doi.org/10.1145/2897824.2925975).
