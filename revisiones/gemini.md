# Revisión de Gemini — md2gcode modular (2026-12-05 23:59 CST)

Chat: https://gemini.google.com/app/8ff3c04992b6313b
Veredicto: **APTO (con observaciones)** para crear el repositorio privado.
No ejecutó el código (sin terminal en su entorno): análisis estático.
Sin fallos de severidad crítica.

## Equivalencia

Cierta a nivel de geometría, trazos y contenido en los casos probados,
pero matizable: el PDF no es idéntico byte a byte sin normalizar fechas
e /ID de ReportLab; el README debe decirlo explícito en vez de "nada
cambia en el PDF" o "hash byte a byte".
Cobertura incompleta en probar_equivalencia.py: no se prueban bloques
plot ni coords/--fields/--fields-data (rotaciones, mail-merge), ni
--trazo-plano, --bloques-cero, --gotas, --tono.
`stream_geometry`: el operador `re` solo añade dos esquinas, no cuatro;
no se validan atributos gráficos (setLineWidth, setLineCap, setLineJoin,
grises) más allá del stream completo.
Estado global: varias conversiones con distintas áreas/márgenes en el
mismo proceso pueden contaminarse.

## Panel ESP32 — seguridad

Auth bien: apiMd2gcodeGet/Post aplican cors(), autorizadoWeb() (401),
origenOk() (403), hayTrabajo() (409). Token por --api-token o
PLOTTER_TOKEN en X-Api-Token (mejor por variable de entorno que por
línea de comandos). La robustez real de autorizadoWeb()/origenOk()/NVS
depende del código base no incluido (diff parcial).
Validación: texto 0–1024 B (sin controles <0x20 salvo \n y \t, vacío
para limpiar), font lista cerrada de 10, orientation, 11 numéricos con
rangos, jitter bool, jitter_seed 0..2147483647. Todo o nada antes de
escribir RAM/NVS.
Puntos débiles: jsonStrLen() cuenta \uXXXX como 1 byte (puede pasar
>1024 B UTF-8 reales); buscarClaveJson() busca "clave" en todo el
cuerpo sin respetar cadenas; el puente no comprueba texto_bytes ni
texto_sha con --texto-del-panel.
hayTrabajo(): GET y POST dan 409 si hay trabajo; el puente traduce el
409 a RuntimeError pero no consulta el estado antes de renderizar
(revisar_api va después de generar) ni reintenta.

## Fallos

### Alta
1. jsonStrLen() inexacto con escapes \uXXXX. Sketch, líneas ~236–247.
   Corrección: decodificar u16 (pares surrogate 0xD800..0xDFFF) y sumar
   1–4 bytes según el rango Unicode antes de comparar con 1024.
2. Mutación persistente de estado global en config.py. cli_realista.py
   ~76–77 sobrescribe BASE_AREA_W/H y llama set_page_margins(); queda
   alterado para llamadas posteriores en el mismo proceso. Corrección:
   guardar/restaurar con try/finally o encapsular en PageConfig pasado
   a Layout y writers.

### Media
3. No se verifican texto_bytes ni texto_sha en --texto-del-panel.
   md2gcode_puente.py leer_parametros_panel ~118–123, main ~255–261.
   Corrección: calcular FNV-1a 32 bits y longitud UTF-8 del texto y
   compararlos con params, RuntimeError si no coinciden.
4. buscarClaveJson sin conciencia de cadenas. Sketch ~206–215.
   Corrección: avanzar respetando "..." con escapes y llaves/corchetes
   al localizar claves de nivel superior.
5. Doble validación de cada .gcode y puerto MQTT fijo en abortar_job.
   md2gcode_puente.py enviar_paginas ~170–194, main ~275–285.
   Corrección: validar una sola vez, comprobar revisar_api antes de
   enviar, parametrizar puerto/cliente MQTT en abortar_job.

### Baja
6. Anotaciones de tipo sin importar en tiempo de ejecución: fields.py
   ~62 (Stroke), latex.py ~163, ~181 (Point, Stroke), optimize.py ~12
   (Point), writers.py ~50 (Segment). Corrección: importar desde .model.
7. README: el árbol enumera 21 archivos .py (no 19); "nada cambia en el
   PDF" es falso por los metadatos; "las pruebas usan solo la fuente
   sintética" es falso (hay una pasada con la fuente real, solo hashes).
   Corrección: conteo 21 y aclarar alcance de la equivalencia.
