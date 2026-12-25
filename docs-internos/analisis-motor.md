# Análisis del motor md2gcode — mapa para reestructuración modular

Fecha: 2026-12-05. Solo lectura: no se modificó ningún archivo original.
Archivos leídos: `md2gcode/md2gcode.py` (3463 líneas), `md2gcode/run_realista.py`
(258 líneas), `md2gcode/to_notebookCarta.py` (239 líneas), `md2gcode/README.md`.
Referencia de estilo: `md2gcode-glyphs/` (módulos por responsabilidad + README
corto en español). No se ejecutó el motor (en este entorno falta `mistune`);
todo lo afirmado aquí sale de leer el código.

Regla: la fuente real `mi_letra.json` no se copia aquí. Los ejemplos usan la
fuente sintética `md2gcode-glyphs/ejemplo/mi_letra_ejemplo.json` (3 glifos:
`.`, `a`, `b`; cabecera `units_per_em 1000`, `baseline 250.0`,
`cap_height 750.0`, `tracking 140.0`, `space_w 420.0`).

---

## 1. Punto de entrada y flujo completo (Markdown → PDF)

### 1.1. Los tres archivos y su orden

| Paso | Archivo | Qué hace |
|---|---|---|
| 1 | `run_realista.py` | CLI real que usa el usuario. Importa `md2gcode as m`, inyecta mejoras en tiempo de ejecución (monkey-patching, §7) y llama a `m.convert(...)` con `font_key="mi-letra"`, `output_format="pdf"`. |
| 2 | `md2gcode.py` | Motor. Parsea el Markdown, genera trazos (`Segment`) en mm y los escribe en un PDF vectorial de 175×210 mm por página (o G-code). |
| 3 | `to_notebookCarta.py` | Post-proceso. Toma ese PDF y lo coloca dentro de lienzos Carta (215.9×279.4 mm), separando impares/pares para doble cara manual. |

Flujo interno de `md2gcode.py` (función `convert()`, líneas 2671–2750):

```
convert(md_path, font_key, output_dir, merge_gap, orientation, human_jitter, output_format)
  └─ render_pages(md_text, font_key, merge_gap, orientation, human_jitter, output_format)  # 2640
       ├─ _configure_page(orientation)        # fija AREA_W/AREA_H y derivados
       ├─ parse_md(md_text)                   # Markdown → List[Block]
       ├─ TextEngine(font_key, jitter)        # carga fuente (Hershey y/o JSON)
       ├─ Layout(eng, merge_gap, output_format)
       └─ Layout.run(blocks, font_name)       # flujo → segmentos → páginas
            ├─ por bloque: _text_block / _table / _plot_block / _coords_block / _hrule
            ├─ _flush(font_name) por página: process_segments() → PDFWriter o GCodeWriter
            └─ PDF: canvas compartido, serializado una sola vez al final (run, 2566–2569)
  └─ escribe el PDF en <output_dir>/<stem>.pdf  (o un .gcode por página)
```

`render_pages()` (2640–2669) es el núcleo sin tocar disco: devuelve
`List[str]` (G-code, una cadena por página) o `List[bytes]` con un solo
elemento (el PDF completo). `convert()` solo añade lectura/escritura de
archivos e impresión de estadísticas.

### 1.2. Tipos de datos base (líneas 696–728)

- `Point = Tuple[float, float]`, `Stroke = List[Point]` — coordenadas en mm.
- `Segment` (dataclass, 705): un trazo, `pts: Stroke`, con propiedades
  `start`, `end` y método `reversed()`.
- `Block` (dataclass, 721): `kind: str`, `text: str = ""`,
  `rows: Optional[List[List[str]]]`, `aligns`, `plot_cfg: Optional[dict]`,
  `fields: Optional[List[dict]]`. `kind` ∈ `spacer`, `h1/h2/h3`,
  `paragraph`, `list_item`, `hrule`, `plot`, `coords`, `table`
  (y `blank`, solo creado por `run_realista.py`, §7).

### 1.3. El `Layout` y el cursor de página (2145–2572)

`Layout.__init__` (2146): guarda `eng`, `merge_gap`, `_page_num = 1`,
`_cy = CY1` (cursor vertical, empieza arriba), `_segs` (acumulador de la
página actual), `_pages`, `_output_format` (`"gcode"` o `"pdf"`),
`_pdf_canvas` / `_pdf_buf` (canvas reportlab compartido entre páginas).

- `_flush(font_name)` (2166): `process_segments(self._segs, merge_gap)` →
  crea `PDFWriter` (con el canvas compartido) o `GCodeWriter` → `header()`,
  `emit(segs)`, `footer()` → limpia `_segs`, `_page_num += 1`, `_cy = CY1`.
- `_fits(h)` (2193): `(self._cy - h) >= CY0`.
- `_advance(h)` (2196): `self._cy -= h`, con suelo en `CY0`.
- `_add(segs)` (2201): acumula segmentos en la página actual.
- `run(blocks, font_name)` (2514): despacha cada `Block` por `kind` y al
  final hace flush (si `_segs` no está vacío, o si `_flush_count == 0`
  para no devolver un documento vacío). En PDF devuelve
  `[self._pdf_canvas.getpdfdata()]`.

---

## 2. Cómo se carga y usa la fuente

### 2.1. Catálogo de fuentes (líneas 626–647)

`FONTS: Dict[str, Dict]`: 9 fuentes Hershey (`sans` → `futural`,
`sans-medium` → `futuram`, `script` → `scripts`, `script-bold` →
`scriptc`, `serif` → `timesr`, `serif-italic` → `timesi`, `gothic` →
`gothiceng`, `classic` → `rowmans`, `classic-bold` → `rowmand`) y
`"mi-letra": {"hershey": "futural", "custom": "mi_letra.json", ...}`.
`DEFAULT_FONT = "sans"` (649). `list_fonts()` (641) las imprime.

La clave `"hershey"` de `mi-letra` es solo el respaldo para símbolos que
no están en el JSON (`/ + = % *` etc.).

### 2.2. Carga del JSON — `_load_custom_font` (1477–1499)

- Caché global `_CUSTOM_FONT_CACHE: Dict[str, Optional[dict]]` (1468).
- Busca el archivo en: ruta absoluta tal cual, o junto a `md2gcode.py`
  (`Path(__file__).resolve().parent / fname`), o en el directorio actual
  (`Path.cwd() / fname`). Es el primer archivo que existe.
- `json.loads(...)`; exige la clave `"glyphs"` o lo descarta con mensaje.
- Si no lo encuentra: imprime aviso y devuelve `None` → el motor cae al
  modo Hershey (`sans` de respaldo, mensaje "Se usa la fuente 'sans'").

Formato del JSON (cabecera + glifos; verificado en la fuente real solo a
nivel de cabecera y conteo: 99 glifos):

```json
{"units_per_em": 1000, "baseline": 250.0, "cap_height": 750.0,
 "tracking": 140.0, "space_w": 420.0,
 "glyphs": {"a": {"width": 280.5,
                  "variants": [[[[x, y], ...], ...], ...]}, ...}}
```

Cada glifo: `width` (unidades EM) y `variants` (lista de variantes; cada
variante es una lista de trazos; cada trazo, una lista de puntos `[x, y]`
en unidades EM, con `y` creciendo hacia arriba desde el fondo de la caja
EM). La fuente sintética de ejemplo tiene el mismo formato con 3 glifos.

### 2.3. `TextEngine` (1501–1764)

`__init__(font_key, jitter)` (1502): valida `font_key` contra `FONTS`
(si no existe, `DEFAULT_FONT`); guarda `_hershey_name`; cachés
`_hf_cache`, `_space_cache`, `_layout_cache`; carga la fuente custom si
`FONTS[font_key]` tiene `"custom"` → `self._custom` (dict o `None`);
`self.jitter` = el `HumanJitterConfig` pasado o el global `HUMAN_JITTER`.

- `_hf(cap_h)` (1516): crea un `HersheyFonts`, `load_default_font(...)`,
  `normalize_rendering(cap_h)`; caché por `cap_h`.
- `text_width(text, cap_h)` (1524): con custom → `_custom_layout(...)[1]`;
  sin custom → trazos Hershey y `max(x)`.
- `space_w(cap_h)` (1535): con custom →
  `(space_w + tracking) * cap_h / units_per_em` (defaults 420 y 140);
  sin custom → mide `mx("x b") - mx("xb")` con Hershey, mínimo `cap_h*0.5`.
- `line_h(cap_h)` (1692): `cap_h * (1.0 + LINE_GAP_RATIO)`.
- `wrap(words, max_w, cap_h)` (1695): word-wrap greedy por ancho; usa
  `space_w` y `text_width`; tolerancia `+0.1` mm.
- `segments(text, cap_h, x, y_top, align="left", cell_w=0.0)` (1718):
  punto de entrada principal. Calcula `dx` por alineación
  (`center`/`right` con `cell_w`); si hay custom y `jitter.enabled` →
  `_human_custom_segments`; si hay custom sin jitter → `_custom_layout`;
  si no → trazos Hershey. Convierte cada trazo a coordenadas de página
  `(x + dx + hx, y_top - cap_h + hy)` con `_clamp` a `[0, AREA_W] ×
  `[0, AREA_H]`; si `jitter.enabled`, aplica `humanize_glyph_points`
  por trazo con sal determinista `(text, round(x+dx,2), round(y_top,2),
  stroke_idx)`.

### 2.4. `_custom_layout(text, cap_h)` (1577–1623)

Devuelve `(strokes, width_mm, recs)` con trazos en mm, `x` desde 0 e `y`
dentro de la caja EM (0 = fondo, `cap_h` = tope), igual que Hershey.

- Caché `_layout_cache[(text, cap_h)]`, se vacía si pasa de 4000 entradas.
- Factor de escala `k = cap_h / units_per_em` (default 1000);
  `track = tracking * k`, `space = space_w * k`.
- `seed = getattr(self.jitter, "seed", None)` — la elección de variante
  depende de la semilla del jitter.
- `text.translate(_CUSTOM_ALIASES)` (1469–1475): normaliza comillas
  tipográficas (`“ ” « » ‘ ’ ´ \`` → `"` o `'`), guiones (`– — − ‐` →
  `-`), `…` → `...`, NBSP/tab → espacio.
- Por carácter: espacio → `x += space`, `word += 1`; no imprimible →
  se salta; si está en `glyphs` → **elección de variante**:
  `v = zlib.crc32(f"{seed}|{pos}|{t}") % len(variants)`; si hay >1
  variante y `last_v[ch] == v`, toma `(v+1) % len(variants)` (nunca
  repite la misma variante dos veces seguidas para el mismo carácter);
  coloca los trazos en `x`, `x += width*k + track`; si no está →
  `_fallback_glyph`.
- `recs` = lista de `(trazos, x_inicio, ancho, nº_palabra)` por glifo;
  la usa `_human_custom_segments` para la variación por palabra/letra.
- `width` = `max(x de todos los puntos)`, 0.0 si no hay trazos.

### 2.5. `_fallback_glyph(ch, cap_h, k)` (1550–1575)

Para un carácter que no está en el JSON, devuelve `(trazos_mm, ancho_mm)`:

1. Diéresis compuesta: si `unicodedata.normalize("NFD", ch)` da 2
   caracteres y el segundo es `\u0308` (diéresis) y la base está en
   `glyphs` → toma `variants[0]` de la base y le añade dos trazos
   verticales de 45 unidades EM encima (`top = max_y + 120`), en
   `x = 0.30*w` y `0.75*w`. Cubre ä ë ï ö ü (+ mayúsculas).
2. Viñeta `•`/`·` → círculo de 10 lados, centro
   `(60, baseline + 230)`, radio 50 (unidades EM), ancho `2*r*k`.
3. Resto → Hershey: `self._hf(cap_h).strokes_for_text(ch)`, filtra
   trazos con <2 puntos, rebase a `x0 = min(x)`; si no hay nada →
   `([], cap_h * 0.35)` (hueco en blanco de 0.35·cap_h).

### 2.6. Variación humana sobre la fuente custom — `_human_custom_segments` (1625–1690)

Solo se usa si `self._custom is not None` y `jitter.enabled`.
Toma `recs` de `_custom_layout` y re-coloca cada trazo con:

- Nivel línea (rng derivado de `jit.rng_for("linea", text, x, y_top)`):
  `x_wob` (±0.40·u), inclinación `tilt` (±0.25°), ondulación
  `w_amp·sin(2πx/w_per + w_ph)` (amplitud 0.4–1.0 × 0.30·u, periodo
  60–130 mm), `line_dy` (±0.20·u), `line_sz` (±2%). `u = cap_h/9.0`,
  todo multiplicado por `nat = max(0, jitter.natural)`.
- Nivel palabra/letra: espacio irregular entre palabras (±0.20·nat·space),
  separación irregular entre letras (±0.12·nat·track), `word_dy`
  (±0.15·u·nat), por letra `dy` (±`baseline_amp`·s_), tamaño
  (`size_jitter`) e inclinación (`slant_jitter`).
- Compresión `comp = min(1.0, width/end)`: la línea nunca se ensancha
  respecto al ancho calculado por `wrap`.
- Por trazo aplica `humanize_glyph_points` con una copia del config
  (`dataclasses.replace(jit, baseline_amp=0, slant_jitter=0,
  size_jitter=0)`, guardada en `self._scfg`) para no duplicar efectos.
- Coordenadas finales con `_clamp` a `[0, AREA_W] × [0, AREA_H]`.

El jitter genérico `humanize_glyph_points` (510–615) y su config están
en §3.3.

---

## 3. Qué es configurable y dónde vive cada parámetro

### 3.1. Constantes de página y hardware (325–409)

| Parámetro | Líneas | Valor / notas |
|---|---|---|
| `BASE_AREA_W`, `BASE_AREA_H` | 329–330 | 175.0 × 210.0 mm (portrait). `run_realista.py` los reescribe con `--area-ancho/--area-alto`. |
| `AREA_W`, `AREA_H` | 332–333 | Derivados; `_configure_page()` los fija según orientación. |
| `MARGIN_L/R/T/B` | 335–338 | **0** (los valores 5.0/6.0 están comentados: `0#5.0`). `run_realista.py` pone left/right = 1.0 vía `set_page_margins`. |
| `CX0, CX1, CY0, CY1, CW` | 340–344 | Área útil derivada: `CX0=MARGIN_L`, `CX1=AREA_W-MARGIN_R`, `CY0=MARGIN_B`, `CY1=AREA_H-MARGIN_T`, `CW=CX1-CX0`. |
| `CURRENT_ORIENTATION` | 346 | `"portrait"`. |
| `_configure_page(orientation)` | 348–370 | Idempotente; landscape → 210×175. Debe llamarse antes de crear `TextEngine`/`Layout`. |
| `set_page_margins(left, right, top, bottom)` | 372–380 | Actualiza márgenes globales y recalcula con `_configure_page(CURRENT_ORIENTATION)`. |
| `TRAVEL_F`, `DRAW_F` | 386–387 | 2700.0 mm/min (viaje y trazo, G-code). |
| `PEN_UP_Z`, `PEN_DOWN_Z`, `PEN_DOWN_F`, `PEN_SETTLE` | 389–392 | 1 mm, 0.0 mm, 5000, 0.0 s. Solo G-code. |
| `DEFAULT_MERGE_GAP` | 403 | 1.0 mm (el comentario dice "antes 0.5"). |

### 3.2. Tipografía: tamaños e interlineado (651–694)

`CAP_H: Dict[str, float]` (656–664) — altura de letra en mm por estilo:

```python
{"h1": 9.0, "h2": 7.5, "h3": 6.0, "body": 9.0, "list": 5.0,
 "tbl_h": 4.5, "tbl_b": 4.0}
```

Ojo: `body` es 9.0 mm (el comentario `#5` junto al valor sugiere que
antes fue 5.0; el valor activo es 9.0). `LINE_GAP_RATIO = 0.2` (666;
comentario `#0.55` sugiere valor anterior). `line_h = cap_h * (1 +
LINE_GAP_RATIO)`.

- `DEFAULT_CAP_H`, `DEFAULT_LINE_GAP_RATIO`, `DEFAULT_MARGINS` (671–676):
  copias para el botón "Restablecer" de la GUI.
- `CAP_H_LABELS` (679–687): etiquetas legibles para la GUI.
- `set_cap_heights(values)` (683), `set_line_gap_ratio(value)` (690):
  mutan los globales in-place (las usa la GUI y cualquier llamador
  antes de `render_pages`).

### 3.3. Variación humana — `HumanJitterConfig` (411–480)

Dataclass (líneas 411–455) con defaults: `enabled=False`, `seed=None`,
`jitter_amp=0.12`, `jitter_freq=0.35`, `baseline_amp=0.18`,
`slant_jitter=1.5`, `size_jitter=0.025`, `overshoot_amp=0.25`,
`pressure_drift=0.06`, `per_char_seed=True`, `natural=1.0`
(0 = sin variación, 1 = normal, 2 = descuidado).

- `__post_init__` (457): crea `self._rng = random.Random(self.seed)`.
- `rng_for(*salt_parts)` (462): rng determinista por carácter
  (`zlib.crc32(f"{seed}|{clave}")`) si `seed` no es `None` y
  `per_char_seed` es True; si no, reutiliza `self._rng`.
- Global `HUMAN_JITTER = HumanJitterConfig(enabled=False)` (480):
  comportamiento idéntico al original cuando está apagado.
- `_smooth_noise(rng, n, freq)` (482): random walk con vuelta a la media,
  rango ~[-1, 1]; `freq` controla la inercia.
- `humanize_glyph_points(pts, cfg, cap_h, char_salt)` (510): deriva de
  línea base, inclinación (slant) alrededor del primer punto, factor de
  tamaño, temblor punto a punto (atenuado en los extremos), `pressure_drift`
  (desplazamiento senoidal en puntos intermedios) y `overshoot` (extiende
  el último punto con probabilidad 0.35). No cambia el número ni el orden
  de puntos.

### 3.4. Variables globales mutables (riesgo principal para modularizar)

Casi todo el estado de página es global de módulo: `AREA_W/AREA_H`,
`MARGIN_*`, `CX0/CX1/CY0/CY1/CW`, `CURRENT_ORIENTATION`, `CAP_H`,
`LINE_GAP_RATIO`, `HUMAN_JITTER`, `_CUSTOM_FONT_CACHE`. `Layout`,
`TextEngine`, `PDFWriter`, `plot_to_segments`, `latex_to_segments`,
`_skeleton_to_segments` y `field_to_segments` leen esos globales
directamente (p. ej. `_clamp(..., 0.0, AREA_W)`). `run_realista.py`
depende de poder reescribirlos (`m.BASE_AREA_W = ...`,
`m.set_page_margins(...)`, `m.Layout._text_block = ...`). Cualquier
refactor debe decidir si los convierte en un objeto `PageConfig` que se
pasa por constructor (cambio de firma en muchos sitios) o los mantiene
como globales de un módulo `config.py` (menos riesgo, mismo acoplamiento).

### 3.5. Parámetros de CLI de `md2gcode.py` (`main()`, 2894–3032)

`input` (opcional; sin entrada ni `--fields` abre la GUI),
`--font` (default `sans`), `--output-dir` (default `gcode`),
`--output-format` (`gcode`/`pdf`, default `gcode`), `--merge-gap`
(default 1.0), `--orientation` (`portrait`/`landscape`),
`--list-fonts`, `--print-ai-prompt`, `--gui`, `--fields`,
`--fields-data`, `--print-fields-example`, `--human-jitter`,
`--jitter-natural` (default 1.0), `--no-human-jitter`,
`--jitter-amp/freq/baseline/slant/size/overshoot/pressure/seed`.

Detalle: con `--font mi-letra` el jitter se activa solo
(`enabled = args.human_jitter or (bool(FONTS[font].get('custom')) and not
args.no_human_jitter)`, líneas 3016–3021), salvo `--no-human-jitter`.

---

## 4. LaTeX, Markdown y caracteres especiales

### 4.1. LaTeX — `_LATEX_RE`, `split_latex`, motor mathtext

- `_LATEX_RE = re.compile(r"(\$\$[\s\S]+?\$\$|\$[^$\n]+?\$)")` (1446):
  `$$...$$` (bloque, puede cruzar líneas) o `$...$` (inline, sin `$` ni
  salto de línea dentro). No hay escape: un `$` literal en el texto se
  interpreta como LaTeX (de ahí la advertencia del README: no hay glifo
  `$` en la fuente).
- `split_latex(text)` (1448–1464): devuelve `List[Tuple[str, bool]]`
  `(fragmento, es_latex)`, en orden.
- Preservación en el parser: en `_walk`, párrafo (779–786), si el `raw`
  del nodo contiene `$`, el texto se toma del `raw` sin pasar por
  `_text_of` (mistune puede procesar parcialmente el LaTeX); si no,
  `_clean(_text_of(...))`.
- `latex_to_segments(expr, cap_h, x0, y0)` (1342–1417): pipeline
  raster → esqueleto → trazo único:
  1. Limpia los `$` de los extremos.
  2. Renderiza con matplotlib/mathtext a imagen (DPI=200,
     `pt_size = max(8, cap_h*72/25.4)`), ajusta el tamaño de figura al
     bounding box real del texto (+ padding `max(4, pt_size*0.25)`).
  3. Binariza (`gray < 200` = tinta).
  4. Adelgaza con `_zs_thin` (1186–1250, Zhang-Suen vectorizado con
     numpy, dos sub-iteraciones, vecinos P2–P9).
  5. `_skeleton_to_segments` (1252–1340): clasifica píxeles por grado
     (vecinos 8-conexos), recorre greedy desde extremos (grado 1) →
     ramas (≥3) → interior, prefiriendo continuar en la misma dirección;
     convierte px → mm (`x0 + col*px2mm`, `y0 + (H-1-row)*px2mm`,
     `px2mm = 25.4/200`); reduce a `MAX_PTS = 300` puntos por trazo.
  6. Si no hay matplotlib (`_HAS_MPL` False) devuelve `[]` (LaTeX
     deshabilitado, sin error).
- `latex_width_mm(expr, cap_h)` (1419–1441): estima el ancho renderizando
  de nuevo con matplotlib y midiendo el bbox; fallback
  `cap_h * len(clean) * 0.55` si falla.
- Uso en `Layout._text_block` (2205–2282), camino con LaTeX:
  - `$$...$$` (bloque): si ya hay texto en la línea, avanza de línea;
    exige `lh*1.8` de espacio o hace flush; renderiza con
    `cap*1.6` en `(CX0, self._cy - lh*1.8)`; avanza `lh*2.0`. Centrado:
    no hay centrado real — se dibuja desde `CX0` (el comentario del
    código dice "centrada" pero la llamada usa `x0=CX0`).
  - `$...$` (inline): renderiza con `cap` en `(cur_x, y - cap)`, avanza
    `cur_x += latex_width_mm(...) + space_w(cap)`.
  - Texto normal entre fragmentos: palabra por palabra, con salto de
    línea si `cur_x + w > CX1`.
  - Limitación: con LaTeX no hay word-wrap entre fragmentos (el texto
    se procesa fragmento a fragmento, una sola línea lógica por
    `_text_block` salvo los saltos manuales por ancho).

### 4.2. Markdown — `parse_md` / `_walk` (734–841)

Parser: `mistune.create_markdown(renderer="ast", plugins=[_table_plugin])`
(753). `_text_of(node)` (734–747): extrae texto plano del AST
(`text` → `raw`; `softbreak`/`linebreak` → `" "`; `code_span` → `raw`;
recursivo en `children`). `_clean(s)` (749): colapsa espacios y recorta.

| Nodo mistune | Bloque generado |
|---|---|
| `blank_line` | `spacer` (uno por grupo de líneas en blanco) |
| `heading` (nivel 1–6) | `h{min(level,3)}` (H4–H6 se tratan como H3) |
| `paragraph` | `paragraph` (con la preservación de `$` de §4.1) |
| `list` (sin anidamiento) | un `list_item` por ítem; prefijo `"{idx}."` si ordenada, `"•"` si no |
| `block_code` con `lang == "plot"` | `plot` (`_parse_plot_block`) |
| `block_code` con `lang in ("coords","form","campos")` | `coords` (`_parse_coords_block`) |
| `block_code` otro lenguaje | `paragraph` con el código tal cual (`_clean(raw)`) |
| `thematic_break` (`---`) | `hrule` |
| `block_quote` | `paragraph` con prefijo `"> "` |
| `table` | `table` (filas + `aligns` de la cabecera) |
| otro | recursión a los hijos (`_walk(kids)`) |

Formato en `Layout.run` (2514): `spacer` → avanza `line_h(body)*0.45`
si cabe; `h1/h2/h3` → pre-espacio `line_h*0.4` si cabe, `_text_block`,
y si es `h1`, `_hrule()` debajo; `paragraph` → `_text_block(body)`;
`list_item` → `_text_block(list, indent=2.0)`; `hrule` → `_hrule()`;
`plot` → `_plot_block`; `coords` → `_coords_block`; `table` →
pre-espacio `line_h(body)*0.5` y `_table`.

**Negrita/cursiva**: no existen como tales. `_text_of` extrae solo el
texto visible (`strong`/`emphasis` se aplastan al texto plano); el
prompt `AI_SYSTEM_PROMPT` lo prohíbe explícitamente. Enlaces: solo el
texto visible. Imágenes y HTML: no soportados (el prompt los prohíbe;
`_walk` no tiene rama para ellos y caen en la recursión genérica o se
pierden). Caracteres Unicode exóticos/emoji: no hay glifo; caen en
`_fallback_glyph` (Hershey) o en hueco en blanco.

### 4.3. Caracteres especiales y normalización

- `_CUSTOM_ALIASES` (1469–1475, §2.4): comillas/guiones/elipsis/NBSP.
- `_fallback_glyph`: diéresis compuestas (ä ë ï ö ü) y viñeta `•`.
- En `parse_md`, `_clean` colapsa todo el whitespace a un espacio.
- `BLANCO` no lo entiende el motor: lo añade `run_realista.py` (§7).

---

## 5. Cómo se genera el PDF

### 5.1. Librería y escala

reportlab (`reportlab.pdfgen.canvas.Canvas`, importado en 145–150 como
`_PDFCanvas`; `_PDF_MM = reportlab.lib.units.mm`). Si no está instalado,
`_HAS_REPORTLAB = False` y el PDF está deshabilitado (error solo al
usarlo). **1 mm del área de trabajo == 1 mm en el PDF**: todas las
coordenadas se multiplican por `_PDF_MM` al dibujar.

### 5.2. `PDFWriter` (2053–2139)

Misma interfaz que `GCodeWriter` (`header()` / `emit(segs)` / `footer()` /
`get()`), para sustituirla sin tocar `Layout`.

- `__init__(page, font_name, canvas=None)` (2076): si no recibe canvas,
  crea uno propio sobre un `BytesIO` con `pagesize=(AREA_W*_PDF_MM,
  AREA_H*_PDF_MM)` y `self._owns_canvas = True`; si lo recibe, lo
  comparte (`_owns_canvas = False`). Contadores de diagnóstico
  `_n_strokes`, `_n_clamped`.
- `header()` (2092): `setPageSize((AREA_W*_PDF_MM, AREA_H*_PDF_MM))`
  (por si mezclan orientaciones), `setTitle(f"md2gcode — página
  {page}")`, `setAuthor("md2gcode")`, `setLineWidth(0.3*_PDF_MM)`,
  `setStrokeColorRGB(0,0,0)`.
- `emit(segs)` (2104): por segmento, `_bounded(seg.pts)` y dibuja un
  `path` reportlab (`moveTo` + `lineTo`, `drawPath(stroke=1, fill=0)`).
  Trazo de 0.3 mm, negro, extremos/uniones por defecto (reportlab:
  butt/miter) — `run_realista.py` los cambia a redondos (§7).
- `_bounded(pts)` (2117): recorta cada punto a `[0, AREA_W] ×
  [0, AREA_H]` con `_clamp`, contando los recortados.
- `footer()` (2101): `showPage()`.
- `get()` (2133): si comparte canvas devuelve `b""`; si es propio,
  `self._c.getpdfdata()`.

### 5.3. Paginación

La decide `Layout`, no el writer: `_text_block` hace flush cuando la
siguiente línea no cabe (`_fits(lh)`); `_table` hace flush por fila y
re-dibuja la cabecera en la página nueva; `_plot_block` no pagina (si no
cabe, salta el bloque: `return` sin dibujar, línea 2302); `_hrule` no
dibuja si no caben 4 mm; `_coords_block` nunca pagina ni mueve `_cy`.

### 5.4. Hoja de libreta 200×260, guías y líneas

El PDF del motor **no** dibuja la hoja de libreta ni sus renglones: es
solo tinta sobre un área de 175×210 mm (portrait) con origen en la
esquina inferior izquierda, `y` hacia arriba. No hay guías, ni líneas de
renglón, ni márgenes dibujados. La correspondencia con la hoja física de
200×260 mm la hace `to_notebookCarta.py` (§6) por traslación. Las únicas
líneas "de regla" que genera el motor son `_hrule()` (línea horizontal
bajo H1 y por `---`, de `CX0` a `CX1` en `_cy - 2.0`, avance 4 mm) y el
marco/ejes/ticks de las gráficas (`plot_to_segments`).

### 5.5. `GCodeWriter` (1977–2047) — salida alternativa

Cabecera con `G21`, `G90`, `G92 X0 Y0 Z0`, `G0 Z1 F500`, `G4 P0.3`,
viaje a `(CX0, CY1)`; `emit`: por segmento, `G0` (viaje) + `G1 Z0`
(bajar) + `G1 X/Y` (trazar) + subir; pie: vuelve a `(0,0)`, `M2`.
Usa `TRAVEL_F`/`DRAW_F`/`PEN_*`. `convert` escribe un `.gcode` por
página (`<stem>.gcode` si es una, `<stem>_p001.gcode`… si son varias).

---

## 6. `to_notebookCarta.py` — qué hace exactamente

Entrada: el PDF de 175×210 mm de `run_realista.py`. Salida: dos PDF
Carta (215.9×279.4 mm). No modifica el contenido de las páginas: solo
las coloca con una traslación.

Constantes (49–66): `MM = 72.0/25.4` (puntos por mm); lienzo Carta
`CANVAS_W_MM = 215.9`, `CANVAS_H_MM = 279.4`; hoja física
`SHEET_W_MM = 200.0`, `SHEET_H_MM = 260.0`; márgenes medidos de la hoja
de libreta `DEFAULT_LEFT_MM = 15.0`, `DEFAULT_RIGHT_MM = 10.0`,
`DEFAULT_TOP_MM = 32.5`, `DEFAULT_BOTTOM_MM = 13.0`.

`_offsets_for_side(perforacion_izquierda, left, right, top, bottom,
sheet_w/h, canvas_w/h)` (69–98): devuelve `(offset_x_mm, offset_y_mm)`.

- Si la perforación no está a la izquierda, intercambia `left`/`right`.
- Horizontal: hoja centrada por las guías →
  `offset_x = (canvas_w - sheet_w)/2 + left`.
- Vertical: borde superior contra el tope trasero →
  `offset_y = (canvas_h - sheet_h) + bottom`.

`fit_pdf(...)` (100–173): lee con `pypdf.PdfReader`; por cada página
(1-indexada): `es_frente = (page_num % 2 == 1)`; perforación izquierda
en frentes por defecto, o al revés con `--empezar-derecha`
(`perforacion_izquierda = not es_frente`); calcula offsets; crea una
página en blanco Carta en el writer que toca (`writer_impares` o
`writer_pares`); `blank.merge_transformed_page(page,
Transformation().translate(tx=offset_x*MM, ty=offset_y*MM))`; fija
`mediabox = (0, 0, canvas_w_pt, canvas_h_pt)`; imprime una línea por
página con tipo, lado de perforación y offsets.

**Precisión importante**: no hay espejo geométrico del contenido. El
término "reversos, con espejo" del README/docstring se refiere solo a
que la posición se refleja (se intercambian los márgenes
izquierdo/derecho al cambiar el lado de la perforación); el código no
aplica `scale(-1, 1)` ni rotación: solo `Transformation().translate(...)`.
El efecto de "dar la vuelta a la pila sobre su eje vertical" lo hace el
usuario físicamente al imprimir.

`main()` (175–238): CLI. `--output/-o` (default `<entrada>_carta.pdf`);
de ahí salen `<base>_impares.pdf` y `<base>_pares.pdf` (con el `-o` de
ejemplo del README: `entrada_carta_impares.pdf`,
`entrada_carta_pares.pdf`). `--left/right/top/bottom`,
`--sheet-width/--sheet-height`, `--empezar-derecha`.
`--carta-completa`: ignora la libreta y usa toda la Carta como hoja
(`sheet = 215.9×279.4`, márgenes 13/13/14/14); exige que el PDF de
entrada se generara con `--area-ancho 189.9 --area-alto 251.4`.

---

## 7. `run_realista.py` — qué inyecta sobre el motor

Importa `md2gcode as m` y hace monkey-patching antes de llamar a
`m.convert(...)` (línea 256, con `font_key="mi-letra"`,
`output_format="pdf"`, `orientation="portrait"`,
`merge_gap=m.DEFAULT_MERGE_GAP`). Los comentarios numeran las secciones
1, 2, 3, 5, 4 (en ese orden en el archivo).

### 7.1. Sección 1 — área y márgenes (líneas 55–57)

```python
m.BASE_AREA_W, m.BASE_AREA_H = args.area_ancho, args.area_alto   # 175.0 × 210.0
m.set_page_margins(left=args.margen_izq, right=args.margen_der, top=0.0, bottom=0.0)
```

Pone el área de escritura en 175×210 mm y un margen interior de 1 mm a
cada lado para que `m._clamp` no aplaste la tinta contra el borde.
(Depende de que `BASE_AREA_*` sean globales reescribibles y de que
`_configure_page` se llame después, dentro de `render_pages`.)

### 7.2. Sección 2 — jitter natural distinto al inicio (60–74)

Envuelve `m.Layout._text_block`: cuenta los bloques (`_count["n"]`) y
antes de cada llamada fija `self.eng.jitter.natural` a
`args.natural_inicio` (default 0.0) para los primeros `--bloques-cero`
bloques, y a `args.natural_resto` (default 0.7) para el resto. Luego
llama al `_text_block` original. Mutación del `HumanJitterConfig`
compartido, por bloque.

### 7.3. `_suavizar(pts, paso=0.35)` (77–106)

Spline Catmull-Rom centrípeta: convierte los polígonos angulosos de la
letra vectorizada en curvas suaves que pasan por los puntos originales.
Si `n < 3`, devuelve los puntos tal cual. Segmentos de `paso` 0.35 mm
(`k = max(1, int(seg/paso))` subdivisiones por tramo).

### 7.4. Sección 3 — trazo tipo pluma en el PDF (109–163)

Si no se pasa `--trazo-plano`, sustituye dos métodos de `PDFWriter`:

- `PDFWriter.header` → `_header`: `setPageSize`, título/autor, y
  `setLineCap(1)` (extremos redondos) + `setLineJoin(1)` (uniones
  redondas). No fija `setLineWidth` ni color (los fija `_emit` por
  tramo).
- `PDFWriter.emit` → `_emit(segs)`: por segmento, `_suavizar` sobre
  `self._bounded(seg.pts)`; RNG por página
  `random.Random(args.seed*1000 + self._page)` (seed default 11);
  tono gris `args.tono` (default 0.0 = negro); ancho base
  `w0 = ancho_trazo * uniform(0.88, 1.14)` (`--ancho-trazo` default
  0.28 mm); ancho variable por punto: dos senos (1.3 y 3.1 ciclos,
  amplitudes 0.12 y 0.06, fases aleatorias) por entrada/salida más
  fina (factores 0.80→1.0 en el primer 12% y 0.72→1.0 en el último
  15%); dibuja en tramos de ~7 segmentos con el ancho medio del
  tramo (`setLineWidth(media * MM)`); si `--gotas > 0`, con esa
  probabilidad dibuja un círculo de tinta al inicio del trazo
  (`radio = w0*0.62*MM`). Incrementa `self._n_strokes`.

### 7.5. Sección 5 — bloque `BLANCOnn` (166–251)

- `_BLANK_RE = re.compile(r"^BLANCO(\d+)$")` (168).
- Envuelve `m.parse_md` (`_parse_md_con_blancos`, 172–185): tras el
  parseo original, todo `Block(kind="paragraph")` cuyo texto (con
  strip) sea solo `BLANCOnn` se convierte en
  `m.Block(kind="blank", text="nn")`.
- `Layout._blank_field(height_mm)` (188–199): si no cabe
  (`not self._fits(height_mm)`), hace flush; luego `self._advance(h)`.
  Reserva espacio realmente vacío: no dibuja nada.
- `Layout.run = _run_con_blancos` (201–251): **copia literal del
  `Layout.run` original** con una rama añadida para `kind == "blank"`
  (convierte `block.text` a float, default 40.0 si falla, y llama a
  `_blank_field`). El resto de ramas es idéntico al original. Es el
  acoplamiento más frágil: si cambia `Layout.run` en el motor, esta
  copia se desincroniza.
- Nota: el comentario de la sección 5 dice "renglón en blanco dibujado
  con un trazo recto real", pero la implementación actual no dibuja
  ningún trazo: solo reserva espacio vacío. El comentario está
  desactualizado respecto al código.

### 7.6. Sección 4 — jitter humano (253–256, ejecutado al final del archivo)

```python
cfg = m.HumanJitterConfig(enabled=True,
    natural=args.natural_inicio if args.bloques_cero else args.natural_resto,
    seed=args.seed, jitter_amp=0.12, jitter_freq=0.35, baseline_amp=0.22,
    slant_jitter=2.5, size_jitter=0.035, overshoot_amp=0.25, pressure_drift=0.06)
```

Valores más marcados que los defaults del motor (`baseline_amp` 0.22
vs 0.18, `slant_jitter` 2.5 vs 1.5, `size_jitter` 0.035 vs 0.025).
Se pasa como `human_jitter=cfg` a `m.convert`.

### 7.7. Qué pasaría si se quitara `run_realista.py`

Sin él, `md2gcode.py --font mi-letra --output-format pdf` seguiría
funcionando, pero la salida cambiaría en todo lo visible:

- Trazo de 0.3 mm fijo, negro, extremos/uniones rectos (no redondos),
  sin suavizado Catmull-Rom ni grosor variable ni tono medido.
- Jitter con los valores del motor, no los de `run_realista.py`
  (además el jitter se activaría solo por ser `mi-letra`, con
  `natural=1.0` fijo para todo el documento).
- `BLANCOnn` se imprimiría como texto literal ("BLANCO16" escrito con
  la fuente) en vez de reservar espacio vacío.
- Márgenes 0 en vez de 1 mm; área 175×210 igual (es el default), pero
  sin la garantía de que `BASE_AREA_*` se fije antes.
- Sin seed fija reproducible por página (el motor sin `--jitter-seed`
  usa `seed=None`, no determinista).

Es decir: el motor solo no reproduce el PDF que el usuario imprime hoy.
El refactor debe convertir estas inyecciones en parámetros/opciones
reales del paquete, no eliminarlas.

---

## 8. Dependencias y cómo se corre hoy

### 8.1. Dependencias de `md2gcode.py` (112–165)

| Librería | Uso | Si falta |
|---|---|---|
| `mistune` (+ plugin `mistune.plugins.table.table`) | Parser Markdown → AST | `sys.exit` con error |
| `HersheyFonts` (paquete `hershey-fonts`) | Fuentes vectoriales de respaldo | `sys.exit` con error |
| `numpy` | Gráficas, Zhang-Suen, binarización LaTeX | `sys.exit` con error |
| `matplotlib` (backend `Agg`) | LaTeX/mathtext y medición de anchos | Opcional: `_HAS_MPL=False`, LaTeX devuelve `[]` y ancho 0.0 |
| `reportlab` | Salida PDF | Opcional: `_HAS_REPORTLAB=False`, PDF deshabilitado |
| `tkinter` (stdlib) | GUI | Opcional: `_HAS_TK=False`, CLI sigue funcionando |

`to_notebookCarta.py` necesita `pypdf` (`PdfReader`, `PdfWriter`,
`Transformation`, `RectangleObject`). `run_realista.py` solo usa stdlib
(`argparse`, `math`, `random`, `re`) más `md2gcode`.

Comando de instalación del README de `md2gcode`:

```bash
pip install reportlab matplotlib numpy mistune pypdf pypdfium2 hershey-fonts --break-system-packages
```

Sin versiones fijadas. **Discrepancia verificada**: `pypdfium2` se
instala pero no aparece en ninguno de los tres archivos (grep sin
resultados); probablemente es un resto de una versión anterior o se usa
fuera de estos scripts. El proyecto hermano `md2gcode-glyphs` sí fija
versiones (`requirements.txt`: `reportlab==5.1.3`, `numpy==2.5.5`,
`opencv-python-headless==5.1.0.95`, `scikit-image==0.26.0`;
`requirements-dev.txt`: `Pillow==13.0.0`).

### 8.2. Comandos exactos de uso (README de `md2gcode`)

```bash
# 1) Markdown -> PDF con tu letra (siempre por run_realista.py, nunca md2gcode.py directo)
python run_realista.py entrada.md --output-dir out

# 2) Ese PDF -> hoja Carta, posicionado como hoja de libreta
python to_notebookCarta.py out/entrada.pdf -o out/entrada_carta.pdf
```

Genera `out/entrada_carta_impares.pdf` (páginas 1, 3, 5…) y
`out/entrada_carta_pares.pdf` (páginas 2, 4, 6…). Al imprimir: papel
Carta, escala 100% ("Tamaño real"), primero impares, voltear la pila
sobre su eje vertical, luego pares; hoja con borde superior contra el
tope trasero, perforación a la izquierda, centrada con las guías.

Opciones principales de `run_realista.py`: `--bloques-cero N` (0),
`--natural-inicio` (0.0), `--natural-resto` (0.7), `--seed` (11),
`--ancho-trazo` (0.28 mm), `--tono` (0.0), `--gotas` (0.0),
`--area-ancho` (175.0), `--area-alto` (210.0), `--margen-izq/der`
(1.0), `--trazo-plano` (off). De `to_notebookCarta.py`:
`--left/--right` (15/10), `--top/--bottom` (32.5/13),
`--empezar-derecha`, `--carta-completa`.

Otros modos del motor directo (poco usados por el usuario, pero parte de la
API): `python md2gcode.py entrada.md --output-format pdf`,
`--orientation landscape`, `--list-fonts`, `--print-ai-prompt`,
`--fields formulario.txt [--fields-data datos.csv]`,
`--print-fields-example`, `--gui` (o sin argumentos, abre la GUI).

---

## 9. Propuesta de división en módulos

Estilo a copiar de `md2gcode-glyphs`: un módulo por responsabilidad,
funciones públicas con nombre claro (`generar`, `vectorizar_celda`,
`fusionar`, `main(argv=None)`), `requirements.txt` con versiones
fijadas, README corto en español, pruebas en `pruebas/`. Nombres
propuestos (paquete `md2gcode/` + dos CLI finos):

```
md2gcode/
  __init__.py          # re-exporta convert, render_pages, __version__
  __main__.py          # python -m md2gcode
  config.py            # página, tipografía, jitter (ver 9.1)
  model.py             # Point/Stroke/Segment/Block (9.2)
  fonts.py             # catálogo, carga JSON, TextEngine (9.3)
  jitter.py            # HumanJitterConfig, humanize_glyph_points (9.4)
  markdown.py          # parse_md, _walk, plot/coords parsers (9.5)
  latex.py             # _LATEX_RE, split_latex, motor mathtext (9.6)
  plots.py             # motor de gráficas (9.7)
  fields.py            # campos por coordenadas + mail-merge (9.8)
  layout.py            # Layout (9.9)
  optimize.py          # optimize/merge_segments/process_segments (9.10)
  writers.py           # GCodeWriter, PDFWriter (9.11)
  pen.py               # trazo realista: _suavizar + PDFWriter realista (9.12)
  api.py               # render_pages, convert, render_fields, convert_fields (9.13)
  cli.py               # main() de md2gcode.py (9.14)
  gui.py               # Md2GCodeGUI, SAMPLE_MD, launch_gui (9.15)
  ai_prompt.py         # AI_SYSTEM_PROMPT, FIELDS_EXAMPLE (9.16)
  carta.py             # to_notebookCarta.py: fit_pdf, _offsets_for_side (9.17)
  cli_realista.py      # run_realista.py como CLI del paquete (9.18)
  cli_carta.py         # thin wrapper de carta.py (9.18)
```

### 9.1. `config.py` — constantes de página y tipografía

- De líneas 325–409: `BASE_AREA_W/H`, `AREA_W/H`, `MARGIN_*`,
  `CX0/CX1/CY0/CY1/CW`, `CURRENT_ORIENTATION`, `_configure_page()`,
  `set_page_margins()`, `TRAVEL_F`, `DRAW_F`, `PEN_UP_Z/DOWN_Z/DOWN_F/
  SETTLE`, `DEFAULT_MERGE_GAP`, `_clamp()` (2578, hoy en §10; es
  utilidad genérica, puede vivir aquí).
- De 651–694: `CAP_H`, `LINE_GAP_RATIO`, `DEFAULT_CAP_H`,
  `DEFAULT_LINE_GAP_RATIO`, `DEFAULT_MARGINS`, `CAP_H_LABELS`,
  `set_cap_heights()`, `set_line_gap_ratio()`.
- **Riesgo**: son globales mutados desde `run_realista.py`, la GUI y
  `render_pages`. La opción segura es mantenerlos como globales de
  `config.py` e importarlos (`from .config import AREA_W...`) — pero
  `from x import y` congela el valor; hay que importar el módulo
  (`import config` y usar `config.AREA_W`) o convertirlos en un objeto
  `PageConfig` mutable que se pasa por constructor. Si se pasa por
  constructor, cambian las firmas de `TextEngine`, `Layout`,
  `PDFWriter`, `plot_to_segments`, `latex_to_segments` y
  `field_to_segments`: más limpio, más riesgo. Recomendación: fase 1
  con globales en `config.py` (comportamiento idéntico), fase 2 con
  `PageConfig` si se quiere.

### 9.2. `model.py` — tipos

- Líneas 696–728: `Point`, `Stroke`, `Segment` (con `start`/`end`/
  `reversed`), `Block` (incluir `kind="blank"` como valor documentado,
  hoy solo existe vía `run_realista.py`).

### 9.3. `fonts.py` — catálogo y motor de texto

- Líneas 626–649: `FONTS`, `DEFAULT_FONT`, `list_fonts()`.
- Líneas 1467–1500: `_CUSTOM_FONT_CACHE`, `_CUSTOM_ALIASES`,
  `_load_custom_font()`.
- Líneas 1501–1764: `TextEngine` completo (`_hf`, `text_width`,
  `space_w`, `_fallback_glyph`, `_custom_layout`,
  `_human_custom_segments`, `line_h`, `wrap`, `segments`).
- **Riesgo**: `TextEngine` depende de `config` (globales de área para
  `_clamp`, `CAP_H` no — lo recibe por parámetro), de `jitter.py`
  (`HumanJitterConfig`, `humanize_glyph_points`) y de `HersheyFonts`.
  `_custom_layout` depende de `jitter.seed` para elegir variante: si
  cambia la semilla o el formato de la sal (`f"{seed}|{pos}|{t}"`),
  cambia qué variante se dibuja. No tocar esa fórmula.
- `_load_custom_font` busca junto al archivo y en cwd: al mover el
  módulo, `Path(__file__).parent` cambia; hay que mantener la búsqueda
  junto al paquete y aceptar una ruta de fuente explícita por parámetro
  (hoy no existe: la ruta es solo el nombre `mi_letra.json`).

### 9.4. `jitter.py` — variación humana

- Líneas 411–615: `HumanJitterConfig` (con `__post_init__` y
  `rng_for`), `HUMAN_JITTER`, `_smooth_noise`,
  `humanize_glyph_points`.
- Sin dependencias de página salvo `_clamp` (para `freq`) y `zlib`/
  `random`/`math`. Módulo casi puro: el más fácil de extraer y probar
  solo.

### 9.5. `markdown.py` — parser Markdown

- Líneas 734–841: `_text_of`, `_clean`, `parse_md`, `_walk`.
- Líneas 842–1037: `_parse_plot_block`, `_FIELD_KV_RE`,
  `_parse_field_line`, `_parse_coords_block` (el parseo de `coords`
  podría ir a `fields.py`; dejar el dispatcher aquí).
- Depende de `mistune` y del modelo `Block`. No depende de fuentes ni
  de página: extraíble sin riesgo de cambiar la salida, salvo no
  alterar el orden de `_walk` ni la preservación de `$` en párrafos.

### 9.6. `latex.py` — LaTeX

- Líneas 1186–1464: `_zs_thin`, `_skeleton_to_segments`,
  `latex_to_segments`, `latex_width_mm`, `_LATEX_RE`, `split_latex`.
- Depende de `numpy`, `matplotlib` (opcional) y de los globales de
  área (`AREA_W/H` en `_px_to_mm` vía `_clamp`). El DPI=200, el umbral
  de binarización (200), `MAX_PTS = 300` y `pt_size` son constantes
  mágicas que fijan la salida: no cambiarlas.
- **Riesgo alto de cambio de salida**: matplotlib depende de la versión
  instalada (las fuentes mathtext pueden variar entre versiones); fijar
  la versión en `requirements.txt` si la equivalencia debe ser exacta.

### 9.7. `plots.py` — gráficas de funciones

- Líneas 1043–1180: `_SAFE_MATH`, `_eval_expr`, `plot_to_segments`
  (con `to_mm` y `nice_ticks` internas).
- Depende de `numpy` y de `CW` (ancho máximo). `eval` con
  `{"__builtins__": {}}` y `_SAFE_MATH`: no ampliar el namespace sin
  revisar (es la superficie de `eval`).

### 9.8. `fields.py` — relleno por coordenadas

- Líneas 1781–1902: `_rotate_pts`, `field_to_segments`,
  `_read_csv_rows`, `_apply_row_to_fields`.
- Líneas 982–1037: `parse_fields_text`, `load_fields_file`,
  `FIELDS_EXAMPLE` (o `FIELDS_EXAMPLE` a `ai_prompt.py`).
- `field_to_segments` depende de `TextEngine` y de `LINE_GAP_RATIO` y
  del área (`_clamp`). No toca `Layout._cy`: mantener esa invariante.

### 9.9. `layout.py` — motor de layout

- Líneas 2145–2572: `Layout` completo (`_flush`, `_fits`, `_advance`,
  `_add`, `_text_block`, `_plot_block`, `_coords_block`, `_hrule`,
  `_table`, `_col_widths`, `run`).
- Es el módulo con más dependencias (engine, latex, plots, fields,
  writers, optimize, config). Extraerlo tal cual, sin reordenar ramas.
- **Riesgo**: `run_realista.py` sustituye `Layout.run` y
  `Layout._text_block` por monkey-patching; si `Layout` cambia de
  módulo, el parche debe importar desde el nuevo sitio. En el refactor,
  convertir `blank` en un `kind` nativo de `Layout.run` y el jitter
  por-bloque en una opción de `Layout`/`TextEngine` (ver 9.18), y
  eliminar el parcheo.

### 9.10. `optimize.py` — optimizador y fusión

- Líneas 1908–1970: `_d2`, `optimize` (nearest-neighbour con posible
  inversión de segmento), `merge_segments`, `process_segments`.
- Puro (solo depende de `CX0/CY1` como punto inicial de `optimize`).
  Fácil de probar solo con listas de `Segment`.

### 9.11. `writers.py` — salidas

- Líneas 1977–2139: `GCodeWriter` y `PDFWriter`.
- `PDFWriter` depende de reportlab y de `AREA_W/H` y `_PDF_MM`.
  Mantener la interfaz `header()/emit()/footer()/get()` y el
  comportamiento del canvas compartido (`_owns_canvas`, `get()` →
  `b""` si no es propio).

### 9.12. `pen.py` — trazo realista (hoy en `run_realista.py`)

- `_suavizar` (77–106) y el `_header`/`_emit` realistas (109–163):
  convertirlos en una subclase `RealisticPDFWriter(PDFWriter)` o en
  parámetros de `PDFWriter` (`line_cap/join`, `stroke_width_mm`,
  `tone`, `seed`, `smooth_step`, `droplets`), en vez de parchear
  métodos de clase. Los valores por defecto de `run_realista.py`
  (`ancho 0.28`, `tono 0.0`, `gotas 0.0`, `seed 11`, tramos de 7,
  factores 0.88–1.14, senos 1.3/3.1, entrada/salida 0.80/0.72) deben
  quedar como defaults del CLI realista, no del motor base.
- **Riesgo**: `_emit` usa `random.Random(seed*1000 + page)`; cualquier
  cambio en el orden de consumo del RNG cambia el trazo. No reordenar
  los bucles ni los `uniform()`.

### 9.13. `api.py` — API pública

- Líneas 2640–2890: `render_pages`, `convert`, `render_fields`,
  `convert_fields`, más `_pen_events` y `parse_gcode_strokes`
  (2582–2634, utilidades de G-code; `parse_gcode_strokes` la usa la
  GUI para la vista previa).
- Mantener las firmas exactas (`convert(md_path, font_key, output_dir,
  merge_gap, orientation, human_jitter, output_format) -> List[Path]`)
  para no romper `run_realista.py` ni la GUI.

### 9.14. `cli.py` — CLI del motor

- Líneas 2894–3032: `main()` con todo `argparse` (incluidas las
  opciones `--jitter-*` y `--fields*`). La construcción de
  `jitter_cfg` (3016–3029) —incluida la activación automática con
  `mi-letra`— debe conservarse literal.

### 9.15. `gui.py` — interfaz gráfica

- Líneas 3037–3461: `SAMPLE_MD`, `_NumericVar`, `Md2GCodeGUI`
  (`_build_vars`, `_add_numeric_row`, `_build_widgets`,
  `_apply_params`, `_build_jitter_cfg`, `update_preview`,
  `_redraw_canvas`, `reset_defaults`, `convert_file`), `launch_gui()`.
- Depende de `tkinter` (opcional) y de `parse_gcode_strokes` para la
  vista previa. Es el módulo más grande que menos usa el usuario; se puede
  dejar para el final.

### 9.16. `ai_prompt.py` — textos largos

- `AI_SYSTEM_PROMPT` (157–323) y `FIELDS_EXAMPLE` (1039–1065). Solo
  datos; extraerlos no cambia nada.

### 9.17. `carta.py` — doble cara en Carta

- `to_notebookCarta.py` íntegro: `MM`, `CANVAS_*`, `SHEET_*`,
  `DEFAULT_*_MM`, `_offsets_for_side`, `fit_pdf`, `main`.
- Ya es un módulo independiente (solo depende de `pypdf`); basta
  moverlo tal cual. Mantener los nombres de salida
  `<base>_impares.pdf` / `<base>_pares.pdf` y los mensajes por página.

### 9.18. Los CLI finos (sustitutos de `run_realista.py` y `to_notebookCarta.py`)

- `cli_realista.py`: `argparse` actual de `run_realista.py` (líneas
  24–52) + construcción de `HumanJitterConfig` (253–256) + llamada a
  `api.convert`. El bloque `BLANCOnn` y el jitter por-bloque deben
  pasar a ser opciones nativas: p. ej. `parse_md(..., blank=True)` o
  un post-proceso de bloques en `markdown.py`, y
  `Layout(..., natural_por_bloque=[(n_bloques, natural_inicio),
  ...])` o un parámetro `natural_inicio/natural_resto/bloques_cero`
  en `api.convert`. Lo importante es que `Layout.run` deje de ser
  copiado en el wrapper.
- `cli_carta.py`: `python -m md2gcode.carta` o un script fino que
  importe `carta.main()`.

### 9.19. Orden de extracción recomendado (de menor a mayor riesgo)

1. `ai_prompt.py`, `model.py`, `config.py` (mover datos; sin lógica).
2. `jitter.py`, `optimize.py` (lógica pura, testeable sola).
3. `writers.py`, `plots.py`, `fields.py`, `latex.py` (dependencias
   claras; fijar versiones de matplotlib/reportlab).
4. `fonts.py`, `markdown.py` (núcleo de texto; no tocar fórmulas de
   variante ni `_CUSTOM_ALIASES`).
5. `layout.py`, `api.py`, `cli.py` (ensamblaje; aquí vive el riesgo de
   orden de llamadas y de globales).
6. `pen.py` + `cli_realista.py` (eliminar el monkey-patching;
   convertir `BLANCOnn` y el jitter por-bloque en opciones nativas).
7. `carta.py` (mover tal cual; independiente).
8. `gui.py` (al final; la usa poco el usuario).

---

## 10. Cómo demostrar que la versión modular da la misma salida

### 10.1. Documento de prueba

Crear un `.md` de prueba que ejercite todo (no usar textos reales de
el usuario sin su permiso; basta un documento sintético con el mismo
repertorio): H1 + H2 + H3, párrafos largos (varias páginas, para probar
paginación), lista ordenada y con viñetas, tabla de 3–4 columnas con
celda larga (wrap + salto de página con re-cabecera), `---`, bloque
```plot con dos funciones, `$...$` inline, `$$...$$` en bloque,
bloque ```coords con 2–3 campos, párrafo `BLANCO16` aislado, y
caracteres con tilde/ñ/`¡`/`¿`/diéresis (ä) para probar `_fallback_glyph`
y `_CUSTOM_ALIASES`. Generarlo con la fuente sintética
(`mi_letra_ejemplo.json`, solo glifos `.`, `a`, `b`) para el resto de
caracteres, que caerán en el fallback Hershey: así la prueba no depende
de la fuente real y es reproducible por cualquiera. Además, una segunda
pasada con la fuente real del usuario, en local y sin subir el PDF a ningún
sitio, para confirmar que la variante elegida por glifo no cambia.

Comandos (equivalentes en ambas versiones):

```bash
python run_realista.py prueba.md --output-dir out_orig --seed 11
python -m md2gcode.cli_realista prueba.md --output-dir out_nueva --seed 11
python to_notebookCarta.py out_orig/prueba.pdf -o out_orig/prueba_carta.pdf
python -m md2gcode.carta out_nueva/prueba.pdf -o out_nueva/prueba_carta.pdf
```

### 10.2. Qué comparar del PDF

Por orden de fuerza (de más a menos estricto):

1. **Bytes del PDF (hash)**: el objetivo ideal. Reportlab mete
   metadatos (fecha de creación, IDs) que pueden variar entre
   ejecuciones; si el hash difiere, comparar el contenido
   descomprimido de los streams (`qpdf --qdf` o `pypdf` + descomprimir)
   en vez del archivo entero. Si ni así coincide, bajar al nivel 2.
2. **Operadores de dibujo por página**: extraer con `pypdf` los
   streams de contenido de cada página y compararlos token a token
   (coordenadas de `m/l/c`, grosores `w`, grises `g`). Es la prueba
   decisiva: el PDF es solo una lista de paths; si los operadores son
   idénticos, la tinta es idéntica. Cuidado: `run_realista.py` usa
   `random.Random(seed*1000 + page)`, así que con el mismo `--seed`
   debe ser determinista; si difiere, el orden de consumo del RNG
   cambió.
3. **Geometría**: nº de páginas, tamaño de página (175×210 mm),
   nº de trazos por página (`PDFWriter._n_strokes`), bounding box de
   la tinta por página. Un cambio en `wrap`, `CAP_H`, márgenes o
   jitter se ve aquí aunque los operadores difieran en decimales.
4. **Render rasterizado**: convertir ambas versiones a PNG a 150 DPI
   (p. ej. con `pypdfium2` o `pdftoppm`) y comparar píxel a píxel
   (diff con tolerancia 0 o umbral pequeño). Detecta cambios visuales
   aunque los operadores se reordenen. Guardar las imágenes diff.
5. **G-code como control**: generar también `--output-format gcode`
   en ambas versiones y hacer `diff` textual: el G-code es texto
   plano con coordenadas a 3 decimales y no tiene metadatos de PDF,
   así que un `diff` limpio es la prueba más simple de que el layout,
   el jitter y la fusión de trazos son idénticos.
6. **Doble cara**: comparar `*_impares.pdf` y `*_pares.pdf` (nº de
   páginas por archivo, offsets de traslación en los streams,
   `mediabox` Carta). Es un módulo independiente; debe ser byte a
   byte igual salvo metadatos.

### 10.3. Casos límite que hay que probar aparte

- Documento vacío (el motor hace flush aunque no haya segmentos:
  `elif self._flush_count == 0`).
- Tabla que no cabe en una página (re-cabecera en la página nueva).
- Gráfica que no cabe (el motor la salta en silencio).
- `BLANCO40` al final de página (salto antes de reservar).
- Expresión LaTeX con matplotlib ausente (debe devolver `[]` sin
  romper el documento) — probar con `matplotlib` desinstalado o
  simulando `_HAS_MPL = False`.
- Fuente JSON ausente (cae a `sans` con aviso).
- `--orientation landscape` (210×175) y `--carta-completa`
  (189.9×251.4).

---

## 11. Cosas que no pude verificar leyendo el código

- No ejecuté el motor (falta `mistune` en este entorno): no comprobé
  que los comandos del §8.2 funcionen tal cual ni medí tiempos.
- No verifiqué si `pypdfium2` se usa en algún otro script fuera de
  estos tres archivos; solo que no aparece en ellos.
- El comentario de `CAP_H["body"]` (`#5`) y de `LINE_GAP_RATIO`
  (`#0.55`) sugieren valores anteriores, pero no hay historial en los
  archivos para confirmarlo.
- El docstring de `_text_block` dice que la expresión de bloque
  `$$...$$` se centra, pero el código la dibuja desde `CX0`: no hay
  centrado real. Lo marco como discrepancia comentario/código, no
  como bug confirmado.
- Igual con el comentario de la sección 5 de `run_realista.py` ("trazo
  recto real" para `BLANCO`): el código solo reserva espacio vacío.
