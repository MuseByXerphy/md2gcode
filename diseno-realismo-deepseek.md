# Diseño realismo DeepSeek (2026-12-14, respondió en chino)
Chat https://chat.deepseek.com/a/chat/s/bf8b2694-d7e8-414b-9402-00e304d624e3
- Alineación: segmentos por orden, relleno cero, remuestreo N_seg=16.
- t~Beta(2,2) minúsculas, Beta(1.5,1.5) mayúsculas; factor deformación f=1-0.3|2t-1|.
- Deformación normalizada por H: escala x ±2-3%, y ±1.5-2.5%, slant ±1.5-2.5°, arco ±0.8-1.5%H, extremos ±0.5-1%H. No rotar >3°, no romper topología/cierres.
- OU τ=25-40 letras, no se reinicia en renglón/página, decaimiento en párrafo; intensidad global S 0.6-1.4.
- Contexto factores 0.75-1.15: inicio palabra 1.1, final 0.9, mayúsculas x0.8, números x0.75 sin baseline.
- Presión ±10%: ataque +8%→0, salida 0→+6%.
- Prueba: firma RMS normalizada Dmin>0.002, p1>0.005, consecutivas >0.004, rechazo <5%, re-muestreo si D<0.003 vs últimas 50.
- 3 variantes = mejora naturalidad, Dirichlet(1.5,1.5,1.5), deformación x0.7.
