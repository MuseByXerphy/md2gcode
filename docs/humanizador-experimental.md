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

## Verificación 2026-12-20 (20:38): rescate de margen, título hoja 6 dentro
La transcripción de las hojas 6 y 9 se reconstruyó contra la fuente (el
scratch anterior no quedó guardado): reproduce la base conocida, hoja de
control 13/18 y título hoja 6 conf 0.28 fuera por margen. Con esa
transcripción la base de hoja 6 es 8/16 (reportado 6/16) y otro_renglon
75/216 (reportado 69/216); la diferencia es de tokenización de fórmulas.
- Diagnóstico: los cortes del título caen en la frontera correcta (debug),
  todos en huecos >= 0.82H con anchos que encajan (rms 0.90). El margen es
  bajo porque la segmentación alternativa usa huecos entre letras casi
  igual de grandes; no es un corte dudoso.
- Cambio (`manuscrito.py`): si el único fallo es el margen, todos los cortes
  son huecos >= 0.65H, rms <= 0.95 y no hay hueco ambiguo, el renglón pasa
  con motivo `margen_rescatado`.
- Después, mismas hojas a 300 dpi: hoja de control 13/18 (igual), hoja 6
  10/16 (antes 8/16; entran el título y «Integral triple iterada...»).
  Banco de las 10 hojas: 128 palabras (85 distintas), renglones detectados
  9, 18, 16, 13, 17, 16, 19, 6, 18, 11.
- Costo medido: el control de textos equivocados empeora un poco,
  otro_renglon 75/216 a 79/216 en hoja 9 (65/192 en hoja 6). La puerta
  sigue siendo para texto conocido; sin transcripción exacta no es fiable.
- Intentos sin mejora neta, no aplicados: tope/escala de la evidencia de
  hueco, sigma de anchos, bajar conf-min, dispersión de tinta por palabra,
  perfil vertical ascendente/descendente y pesos de letra ajustados
  (residuo LOO 0.259 contra 0.260 del modelo actual). Todos cambiaban
  correctos por equivocados en proporción parecida o peor.
- Muestra13 generada por el compositor desde el banco: «Integral triple en
  coordenadas rectangulares volumen», cobertura 6/6, con «rectangulares»
  del título rescatado. Trazo vectorizado todavía fino.
- Pendiente: hojas par/impar con texto conocido, grosor del trazo,
  conectar el banco al G-code, validación final de Claude antes de main.

## Correcciones 2026-12-24: H1-H7 (solo pruebas sintéticas)
Sin tocar umbrales para subir el 10/16 y sin re-medir escaneos reales en este
cambio; la puerta sigue siendo solo para texto conocido.
- H1: un renglón de una palabra ya no pasa con confianza 1 (no hay cortes que
  aporten evidencia y el ancho encaja por construcción). Queda excluido con
  motivo `una_palabra_revision_manual`, columna `revision_manual` en
  `tabla.csv` y confianza vacía; `--permitir-una-palabra` lo acepta solo tras
  revisarlo a ojo en el debug (motivo `una_palabra_manual`). En el control
  sintético, los textos falsos de una palabra aceptados son 0. Ojo: esto puede
  bajar el conteo por defecto en hojas reales (p. ej. «volumen» era de una
  palabra) hasta que se revise a mano; no es una regresión de la puerta.
- H2: el rescate de margen exige además confianza >= 0.20
  (`--rescate-conf-min`, ajustable; medirlo con `--control`). El título
  rescatado tenía 0.28, así que ese criterio no lo excluye; las demás
  condiciones del rescate (huecos >= 0.65H, rms <= 0.95, sin hueco ambiguo)
  no se relajaron.
- H3: `vectorizar` devuelve `None` si la palabra no produce contornos y el
  renglón entero queda fuera (`palabra_sin_contornos`). El banco se valida al
  cargarlo (`validar_banco`): dpi, variantes no vacías, contornos no vacíos,
  números finitos, baseline/altura x dentro de la caja, ids únicos, tinta y
  color válidos; un banco inválido no compone ni toca la salida anterior.
- H4: el compositor normaliza cada variante a la altura x mediana del banco
  llevada al dpi de salida (`--dpi-salida`, 300 por defecto; `--altura-x` lo
  fija), con tope de escala relativo a la mediana (0.5-2.0). Gaps, pitches y
  residuos también se llevan del dpi del banco al de salida. Ya no se mezclan
  píxeles crudos de título y prosa ni el resultado depende del dpi de escaneo.
- H5: todas las salidas (tabla, cortes, control, banco.json, banco_svg/,
  debug, SVG compuesto) se escriben con temporal en el mismo directorio +
  `os.replace`; si algo falla, el destino anterior queda intacto y el temporal
  se borra. Al terminar, `banco_svg/` se limpia de SVG de construcciones
  anteriores y de temporales `.tmp-*.part`.
- H6: `tests/test_manuscrito.py`, 23 pruebas sintéticas (barras dibujadas por
  programa y bancos inventados; ninguna letra real), incluido extremo a
  extremo construir -> control -> componer y la CLI.
- H7: colores validados (#rgb, #rrggbb o nombre), números validados como
  finitos (texto/NaN/inf rechazados) y atributos SVG escapados (`data-id`,
  `fill`, fondo).
- Pendiente: hojas par/impar de texto conocido del usuario para llenar el banco,
  su juicio de parecido sobre muestras generadas, grosor del trazo, conectar
  el banco al G-code y validación final de Claude antes de main. El conteo
  13/18 y 10/16 no se re-midió con escaneos reales en este cambio.

## Correcciones 2026-12-24: H8-H11 (solo pruebas sintéticas)
Sin escaneos reales en este cambio; material sintético dibujado por programa.
- H10: cada palabra candidata tiene id estable `p<pág>r<renglón>w<pos>-<huella>`
  (huella de palabra normalizada y caja en pulgadas) en `ids_candidatos` de
  `tabla.csv` y junto a la palabra suelta en el debug. Reejecutar la misma
  construcción da el mismo id; si la palabra o su caja cambian, el id cambia.
- H8: aprobación manual por id con `--aprobados archivo` (un id por línea o
  JSON) o `--aprobar ID` repetible. Una palabra suelta solo entra si su id
  exacto está aprobado (motivo `una_palabra_aprobada_manual`); ya no hay
  aprobación en bloque (`--permitir-una-palabra` queda obsoleto y no aprueba
  nada). Si se pasa lista al construir, solo esos ids entran al banco, también
  en renglones de varias palabras (sin lista entra lo que pasa la puerta).
  Cada variante guarda `aprobada` y `aprobacion` (`manual`/`puerta`). Al
  componer, una variante `aprobada=false` nunca se usa y con lista solo se
  usan esos ids; la cobertura se mide sobre variantes usables (`sin_aprobar`
  en el resumen). Bancos viejos sin campo `aprobada` siguen componiendo sin
  lista.
- H9: normalización por renglón/hoja. Cada variante guarda `xh_renglon`
  (altura x de su renglón), `xh_hoja` (mediana de la hoja), `xh_documento`
  (mediana de hojas), `escala_hoja` y `xh_normalizada`
  (= `xh_renglon`/`escala_hoja`). El compositor escala por `xh_normalizada`,
  no por la `x_height` ruidosa de la palabra: las palabras de un renglón
  comparten escala y una hoja escaneada con zoom queda corregida. Gaps,
  pitches y residuos se guardan ya en escala de documento. Bancos viejos sin
  estos campos caen a `x_height`.
- H11: el banco nuevo se prepara y valida en un directorio temporal y solo se
  intercambia si no está vacío (`banco_svg/` por renombre de directorio,
  conservando archivos no `.svg`; `banco.json` al final, con vuelta atrás).
  Si ninguna palabra entra, se actualizan tabla/cortes/control/debug con los
  ids candidatos, se devuelve error y el banco bueno anterior y su
  `banco_svg/` quedan intactos; sin banco anterior no se crea uno vacío.
- Pruebas: `tests/test_manuscrito.py`, 32 sintéticas (antes 23), incluidos
  ids estables entre construcciones, lista estricta, hoja sintética al doble
  de zoom y banco vacío que no reemplaza el bueno byte a byte.
- Pendiente: lo mismo que en H1-H7 (hojas par/impar, juicio de parecido,
  grosor, G-code, validación final de Claude). Aprobar ids a mano exige mirar
  el debug; la puerta sigue siendo solo para texto conocido.

## Correcciones 2026-12-24: H8/H9/H11/H12 restantes (solo pruebas sintéticas)
Sustituye lo dicho arriba en esos puntos (en particular, ya no entra al banco
lo que pasa la puerta sin aprobación manual). Sin escaneos reales.
- H8: construir sin `--aprobados`/`--aprobar` es solo diagnóstico: actualiza
  `tabla.csv`, `cortes.csv`, `control.csv` (con `--control`), `debug_pN.jpg`
  (con `--debug`) y `plantilla_aprobados.txt`, devuelve 0 con salida clara y
  NO intercambia ni crea `banco.json`/`banco_svg/`; si había banco anterior
  queda byte a byte intacto. En `tabla.csv` esos renglones llevan
  `en_banco=0`, `pasa=0` y motivo `sin_aprobados_no_publicado` si pasaban la
  puerta. Con aprobados solo entran esos ids (también en renglones de varias
  palabras; la suelta solo con su id exacto) y cada variante publicada lleva
  `aprobada=true`, `aprobacion="manual"`. Lista vacía (plantilla sin
  descomentar) o sin coincidencias: error, diagnósticos actualizados y banco
  anterior intacto.
- H12: `plantilla_aprobados.txt` en la carpeta de salida, escrita atómicamente,
  con los ids candidatos comentados agrupados por página/renglón/palabra y su
  estado (pasa la puerta / revisión manual / excluido). Descomentar una línea
  y pasar el archivo a `--aprobados` aprueba ese id (el parser ya aceptaba
  comentarios). Al regenerarla se conservan descomentados los ids aprobados en
  esa corrida y los ya marcados antes, para no perder la revisión; marcado no
  significa publicado.
- H9: la mediana `xh_hoja` sale solo de renglones utilizables: página alineada
  (detectados = transcritos), transcritos, de 2+ palabras y que pasan la
  puerta, descartando alturas atípicas fuera de un factor 1.5 de la mediana
  (títulos). Sueltos, sin transcribir y páginas desalineadas no contaminan.
  `xh_documento` es la mediana de las `xh_hoja` válidas. Hoja sin renglones
  utilizables: no aparece en `escala.xh_hoja`, sus variantes publicadas usan
  `xh_hoja = xh_documento` (`escala_hoja=1`, `xh_hoja_origen` lo indica; si
  tampoco hay documento, escala 1) y queda aviso en `stats.avisos_escala` y
  `escala.avisos`, además de en la plantilla y en stderr. También se avisa si
  una hoja tiene menos de 3 renglones utilizables o si se descartaron alturas
  atípicas. Límite: con 1-2 renglones utilizables la mediana sigue siendo
  frágil (p. ej. un título y una prosa); el aviso lo señala.
- H11: antes de publicar diagnósticos se borran los `debug_p*.jpg` de corridas
  anteriores y `control.csv` si no se pasa `--control`; los debug nuevos se
  guardan en memoria y se escriben atómicamente con el resto, así no quedan
  páginas de la corrida anterior ni sin `--debug`. En el debug: verde =
  publicado, naranja = candidato aprobable no publicado, rojo = excluido, con
  el id junto a cada candidata.
- Pruebas: `tests/test_manuscrito.py`, 37 sintéticas (antes 32): diagnóstico
  sin banco con banco anterior intacto, lista vacía, plantilla ida y vuelta
  por CLI y por API, limpieza de debug/control viejos, mediana solo de
  utilizables con título/suelto/desalineada y hoja sin utilizables con
  escala 1 y aviso. Muestra sintética generada por programa (barras, no letra
  real) en `~/workspace/proactivity/humanizador-h8-h12-muestra.png`.
- Pendiente: lo mismo de antes (hojas par/impar, juicio de parecido, grosor,
  G-code, validación final de Claude antes de main). Aprobar ids exige mirar
  el debug; la puerta sigue siendo solo para texto conocido.

## Correcciones 2026-12-24: publicación atómica completa (solo pruebas sintéticas)
Sustituye lo dicho arriba sobre borrado previo de diagnósticos y orden de la
plantilla. Sin escaneos reales.
- Publicación en una sola transacción con backup y rollback
  (`_publicar_transaccion`): banco (`banco_svg/` + `banco.json`, solo si hay
  ids aprobados que entren y el banco valida), `tabla.csv`, `cortes.csv`,
  `control.csv`, `debug_pN.jpg` y `plantilla_aprobados.txt` se preparan en un
  temporal dentro de la salida y cada entrada anterior se respalda antes de
  tocar ningún destino; se instalan en ese orden con `os.replace`. Si
  cualquier paso falla, el rollback restaura en orden inverso todo lo tocado
  desde el backup (por renombre o por copia) y no queda mezcla de corridas;
  el temporal con los backups solo se borra tras el éxito o un rollback
  completo, y si el rollback también falla se conserva y se avisa su ruta.
- Los diagnósticos viejos (`debug_p*.jpg` que ya no salen, `control.csv` sin
  `--control`) y los restos `.tmp-*.part` se borran dentro de la transacción,
  con backup, nunca antes: un fallo no deja la salida sin los diagnósticos
  anteriores. Sin `banco_svg/` anterior, un intercambio fallido no deja el
  nuevo huérfano; los archivos no `.svg` de `banco_svg/` se conservan.
- La plantilla se genera y publica al final, ya intercambiado el banco, así
  «publicado en esta corrida» solo aparece si el banco entró de verdad; si su
  generación o instalación falla, el rollback deshace también el banco. Sin
  intercambio (diagnóstico, lista vacía o sin coincidencias) la plantilla no
  anuncia publicados.
- Debug completo o nada: si una página no se puede codificar, se aborta sin
  publicar un debug parcial y sin tocar banco, diagnósticos ni plantilla.
- Pruebas: `tests/test_manuscrito.py`, 43 sintéticas (antes 37): fallo a mitad
  instalando `banco_svg/`/`banco.json`/`tabla.csv`/`control.csv`/`debug_p1.jpg`/
  plantilla, al borrar diagnósticos viejos y al generar la plantilla, todo con
  foto byte a byte del conjunto anterior; debug parcial de una y dos páginas;
  rollback tras el intercambio y backup conservado si el rollback falla.
  Muestra sintética generada por programa (barras, no letra real) en
  `~/workspace/proactivity/humanizador-publicacion-atomica-muestra.png`.
- Pendiente: lo mismo de antes (hojas par/impar, juicio de parecido, grosor,
  G-code, validación final de Claude antes de main).

## Correcciones 2026-12-24 (noche): revisión final de Claude, NO APTO -> correcciones
Claude revisó la cabeza 034ce0f: NO APTO para main. Publicación atómica
cerrada ante excepciones. Fallos corregidos (código de DeepSeek, pruebas de
Muse; sin escaneos reales):
- M4 tamaños desiguales: `xh_normalizada` y `xh_efectiva` usan la mediana
  `xh_hoja` en renglones normales; solo un título (`H >= 1.5*xh_hoja`)
  conserva su H. Bancos con `xh_renglon`/`xh_hoja`/`xh_documento` se
  recalculan con esta regla al componer.
- M5 caja: la clave del banco, el id candidato y la búsqueda al componer
  conservan mayúsculas/minúsculas. Sin coincidencia exacta, una única
  variante de otra caja se usa con aviso; si hay varias, no se elige.
  Bancos viejos con claves en minúscula siguen cargando; los ids de
  palabras con mayúsculas cambian y hay que reaprob­arlos.
- m1: la transacción de publicación deja `manifiesto.json` en el temporal
  (con entradas tocadas y marca de comprometida); la siguiente corrida
  recupera un corte de luz/kill -9 restaurando lo tocado o limpiando si ya
  estaba comprometida. Temporal sin manifiesto: aviso, no se toca.
- m2: la plantilla avisa que la lista reemplaza el banco, no acumula.
- m3: variantes con `aprobacion="puerta"` ya no se usan; aviso y a
  reconstruir/aprobar a mano.
- Pruebas: `tests/test_manuscrito_regresiones.py` (12 nuevas).
- Pendiente: hojas par/impar de texto conocido, remedición control 13/18 y
  hoja 6 10/16, juicio de parecido y grosor, conexión a G-code y
  revalidación de Claude antes de main. Hasta remediar, no aprobar
  renglones solo de mayúsculas, cifras o letras altas.
- Revalidación de Claude 2026-12-24 (noche): APTO como experimental para
  remedición y banco con aprobación manual. Menores cerrados después
  (código ChatGPT, DeepSeek en límite): m1 la restauración copia sin
  consumir el backup, así una recuperación interrumpida se completa en la
  siguiente corrida, y construir recupera antes de leer la salida; m3 solo
  se usan variantes `aprobacion="manual"` (puerta y bancos sin campo ya no
  componen, con aviso). m5 no aplicaba: el nombre SVG ya lleva el id
  completo, distinto entre casa/CASA. Pendiente lo mismo: hojas par/impar,
  remedición 13/18 y 10/16, parecido/grosor, G-code y main solo con
  decisión del usuario.
