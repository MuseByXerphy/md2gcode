# Modelo de Alex Graves y redes de imagen

Investigación web y con las IA (2026-12-18/19).

## Graves
Alex Graves (2013) predice el siguiente movimiento de la pluma (dx, dy, pen up/down) con LSTM, mezcla gaussiana y atención sobre el texto. Necesita trazos en orden con tiempos; los escaneos son imagen fija. Combinación propuesta: esqueleto del escaneo como grafo + captura con el dedo en pantalla táctil para orden, dirección y levantadas. Herramientas abiertas modernas en PyTorch permiten priming con una frase o afinado con 40-60 líneas; entrenamiento en Google Colab (GPU T4 gratuita, sesiones de hasta 12 h), inferencia en CPU. Veredicto: experimento posterior con puerta de salida, no motor principal.

## Redes solo con imágenes
DiffusionPen, One-DM y WriteViT imitan estilo desde pocas imágenes, pero generan imagen de palabra, no trazos ordenados para el plotter; entrenadas en inglés y con GPU. Quedan como sandbox visual.

## Referencias
- Graves (2013), [Generating Sequences With Recurrent Neural Networks](https://arxiv.org/abs/1308.0850).
- Vasquez, [handwriting-synthesis](https://github.com/sjvasquez/handwriting-synthesis): implementación clásica en TensorFlow.
- [InkSight](https://arxiv.org/abs/2402.05804): conversión de foto de escritura a trazos ordenados, código en [google-research/inksight](https://github.com/google-research/inksight).
- Nikolaidou et al. (2024), [DiffusionPen](https://arxiv.org/abs/2409.06065).
- Dai et al. (2024), [One-DM: One-Shot Diffusion Mimicker](https://arxiv.org/abs/2409.04004), código en [dailenson/One-DM](https://github.com/dailenson/One-DM).
- Nam et al. (2025), [WriteViT](https://arxiv.org/abs/2505.13235).
