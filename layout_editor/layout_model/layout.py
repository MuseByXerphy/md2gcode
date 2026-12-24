import json, random, re

TIPOS = ("titulo", "parrafo", "lista", "codigo", "cita", "separador")

def block_default():
    return {
        "id": "b0", "tipo": "parrafo",
        "x": 0.0, "y": 0.0, "ancho": 640.0, "alto": 80.0,
        "rotacion": 0.0, "escala": 1.0, "contenido": "",
        "estilo": {"fuente": "sans", "tamano": 26, "alineacion": "left", "sangria": 0.0},
    }

def validate_block(b):
    assert b["tipo"] in TIPOS, f"tipo invalido: {b['tipo']}"
    for k in ("x", "y", "ancho", "alto", "rotacion", "escala"):
        assert isinstance(b[k], (int, float)), f"{k} debe ser numerico"
    assert b["ancho"] > 0 and b["alto"] > 0 and b["escala"] > 0
    assert isinstance(b["contenido"], (str, list))
    return b

def move_block(b, dx=0.0, dy=0.0):
    b["x"] += dx; b["y"] += dy; return b

def scale_block(b, sx=1.0, sy=None):
    # ancho/alto son la caja base sin escalar; la escala visual y de
    # G-code es solo `escala` (multiplicar ambos contaba doble) y es
    # uniforme: una escala distinta por eje no se ignora en silencio.
    if sy is not None and sy != sx:
        raise ValueError("escala uniforme: sy debe ser igual a sx")
    b["escala"] *= sx; return b

def rotate_block(b, deg):
    b["rotacion"] = (b["rotacion"] + deg) % 360; return b

def blocks_to_json(blocks, perfil=None):
    obj = {"blocks": blocks}
    if perfil is not None: obj["perfil"] = perfil
    return json.dumps(obj, indent=2, ensure_ascii=False)

def blocks_from_json(text):
    data = json.loads(text)
    out = []
    for b in data["blocks"]:
        m = block_default(); m.update(b); out.append(validate_block(m))
    return out

def profile_default():
    return {
        "pagina": {"ancho": 800.0, "alto": 1100.0},
        "margenes": {"izq": 60.0, "der": 60.0, "sup": 60.0, "inf": 60.0},
        "parrafo": {"long_renglon": 42, "sangria": 20.0,
                    "espacio_renglones": 6.0, "espacio_bloques": 20.0,
                    "tamano_fuente": 26.0},
        "titulo": {"alineacion": "left", "tamano_fuente": 43.0,
                   "h2_tamano": 35.0, "espacio_antes": 30.0, "espacio_despues": 16.0},
        "lista": {"sangria": 30.0},
        "cita": {"sangria": 40.0, "fuente": "serif"},
        "codigo": {"fuente": "mono", "tamano": 22.0},
        "jitter": {"x": 8.0, "y": 6.0, "rotacion": 1.5, "ancho": 10.0, "max_rotacion": 3.0},
        "errores_frecuentes": ["doble_espacio", "espacio_antes_punto"],
    }

def aplicar_errores_frecuentes(texto, perfil, corregir=False):
    """Por defecto NO corrige (conserva errores). corregir=True aplica limpieza basica."""
    if not corregir:
        return texto
    t = texto
    ef = perfil.get("errores_frecuentes", [])
    if "doble_espacio" in ef:
        t = re.sub(r"  +", " ", t)
    if "espacio_antes_punto" in ef:
        t = re.sub(r" +([.,;:])", r"\1", t)
    return t

# ---------- Markdown simple ----------

def parse_markdown(md):
    blocks, lines, i, n = [], md.splitlines(), 0, len(md.splitlines())
    while i < n:
        line = lines[i]; s = line.strip()
        if s.startswith("```"):
            i += 1; code = []
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i]); i += 1
            if i < n: i += 1
            blocks.append({"tipo": "codigo", "contenido": "\n".join(code)})
            continue
        if s == "---":
            blocks.append({"tipo": "separador", "contenido": ""}); i += 1; continue
        if line.startswith("## "):
            blocks.append({"tipo": "titulo", "contenido": line[3:].strip(), "nivel": 2})
            i += 1; continue
        if line.startswith("# "):
            blocks.append({"tipo": "titulo", "contenido": line[2:].strip(), "nivel": 1})
            i += 1; continue
        if line.startswith("> "):
            q = []
            while i < n and lines[i].startswith("> "):
                q.append(lines[i][2:].strip()); i += 1
            blocks.append({"tipo": "cita", "contenido": " ".join(q)})
            continue
        if re.match(r"^\s*[-*] ", line):
            items = []
            while i < n and re.match(r"^\s*[-*] ", lines[i]):
                items.append(re.sub(r"^\s*[-*] ", "", lines[i])); i += 1
            blocks.append({"tipo": "lista", "contenido": items})
            continue
        if s == "":
            i += 1; continue
        para = [s]; i += 1
        while i < n:
            l2 = lines[i]; s2 = l2.strip()
            if (s2 == "" or s2.startswith("#") or s2.startswith(">")
                or s2.startswith("```") or s2 == "---"
                or re.match(r"^\s*[-*] ", l2)):
                break
            para.append(s2); i += 1
        blocks.append({"tipo": "parrafo", "contenido": " ".join(para)})
    return blocks

# ---------- Layout ----------

def _layout(blocks, perfil, seed=None):
    rng = random.Random(seed) if seed is not None else None
    pg, m = perfil["pagina"], perfil["margenes"]
    x_min, x_max = m["izq"], pg["ancho"] - m["der"]
    y_min = m["sup"]
    ancho_max = x_max - x_min

    y = y_min
    prev_esp = 0.0
    out = []
    for idx, b in enumerate(blocks):
        tipo, contenido = b["tipo"], b["contenido"]

        if tipo == "titulo":
            nivel = b.get("nivel", 1)
            tam = perfil["titulo"]["tamano_fuente"] if nivel == 1 else perfil["titulo"]["h2_tamano"]
            # ancho de titulo menor que el util para que center/right desplacen la caja
            ancho = ancho_max * (0.9 if nivel == 1 else 0.85)
            alto = tam * 1.4
            alin = perfil["titulo"]["alineacion"]
            esp_antes = perfil["titulo"]["espacio_antes"]
            esp_despues = perfil["titulo"]["espacio_despues"]
            sangria, fuente = 0.0, "sans"
        elif tipo == "parrafo":
            tam = perfil["parrafo"]["tamano_fuente"]
            sangria = perfil["parrafo"]["sangria"]
            ancho = ancho_max - sangria
            txt = contenido if isinstance(contenido, str) else " ".join(map(str, contenido))
            lr = max(1, perfil["parrafo"]["long_renglon"])
            lineas = max(1, (len(txt) + lr - 1) // lr)
            alto = lineas * (tam * 1.2 + perfil["parrafo"]["espacio_renglones"])
            alin, esp_antes = "left", 0.0
            esp_despues = perfil["parrafo"]["espacio_bloques"]
            fuente = "sans"
        elif tipo == "lista":
            tam = perfil["parrafo"]["tamano_fuente"]
            sangria = perfil["lista"]["sangria"]
            ancho = ancho_max - sangria
            items = contenido if isinstance(contenido, list) else [str(contenido)]
            alto = max(1, len(items)) * (tam * 1.2 + perfil["parrafo"]["espacio_renglones"])
            alin, esp_antes = "left", 0.0
            esp_despues = perfil["parrafo"]["espacio_bloques"]
            fuente = "sans"
        elif tipo == "cita":
            tam = perfil["parrafo"]["tamano_fuente"]
            sangria = perfil["cita"]["sangria"]
            ancho = ancho_max - sangria
            txt = contenido if isinstance(contenido, str) else " ".join(map(str, contenido))
            lr = max(1, perfil["parrafo"]["long_renglon"])
            lineas = max(1, (len(txt) + lr - 1) // lr)
            alto = lineas * (tam * 1.2 + perfil["parrafo"]["espacio_renglones"])
            alin, esp_antes = "left", 0.0
            esp_despues = perfil["parrafo"]["espacio_bloques"]
            fuente = perfil["cita"].get("fuente", "serif")
        elif tipo == "codigo":
            tam = perfil["codigo"]["tamano"]
            sangria = 0.0; ancho = ancho_max
            txt = contenido if isinstance(contenido, str) else "\n".join(map(str, contenido))
            lineas = max(1, len(txt.splitlines()))
            alto = lineas * (tam * 1.2)
            alin, esp_antes = "left", 0.0
            esp_despues = perfil["parrafo"]["espacio_bloques"]
            fuente = perfil["codigo"].get("fuente", "mono")
        elif tipo == "separador":
            tam, sangria = 4.0, 0.0
            ancho, alto = ancho_max, 4.0
            alin, esp_antes = "left", 0.0
            esp_despues = perfil["parrafo"]["espacio_bloques"]
            fuente = "sans"
        else:
            raise ValueError(tipo)

        # separacion vertical respecto al bloque anterior (solo default y seeded usan esp_antes)
        if idx > 0:
            y += prev_esp + esp_antes

        # posicion horizontal base segun alineacion
        if alin == "center":
            x = x_min + (ancho_max - ancho) / 2
        elif alin == "right":
            x = x_max - ancho
        else:
            x = x_min + sangria

        # 1) jitter ANTES del clamp final
        rot = 0.0
        if rng is not None:
            j = perfil["jitter"]
            x += rng.uniform(-j["x"], j["x"])
            y += rng.uniform(-j["y"], j["y"])
            rot = rng.uniform(-j["rotacion"], j["rotacion"])
            ancho = max(40.0, ancho + rng.uniform(-j["ancho"], j["ancho"]) * 0.5)
            if j.get("max_rotacion"):
                rot = max(-j["max_rotacion"], min(j["max_rotacion"], rot))
            # 2) no-solape vertical con el bloque anterior
            if out:
                prev = out[-1]
                y = max(y, prev["y"] + prev["alto"] + perfil["parrafo"]["espacio_bloques"] * 0.5)

        # 3) clamp horizontal con el ancho ya definitivo
        x = max(x_min, min(x_max - ancho, x))
        y = max(y_min, y)

        # 4) guarda final con valores redondeados a 2 decimales (invariante duro)
        xr = round(float(x), 2)
        yr = round(float(y), 2)
        ancho_r = round(float(ancho), 2)
        if xr < x_min:
            xr = round(float(x_min), 2)
        if xr + ancho_r > x_max:
            # primero intenta mover x; si no cabe, reduce ancho (piso a 2 decimales)
            nuevo_x = round(float(x_max - ancho_r), 2)
            if nuevo_x >= x_min:
                xr = nuevo_x
            else:
                xr = round(float(x_min), 2)
                ancho_r = round(float(x_max - xr), 2)
                if ancho_r <= 0:
                    ancho_r = 1.0
        if yr < y_min:
            yr = round(float(y_min), 2)

        estilo = {"fuente": fuente, "tamano": round(float(tam), 2),
                  "alineacion": alin, "sangria": round(float(sangria), 2)}
        if tipo == "titulo":
            estilo["nivel"] = b.get("nivel", 1)

        out.append({
            "id": f"b{idx}", "tipo": tipo,
            "x": xr, "y": yr,
            "ancho": ancho_r, "alto": round(float(alto), 2),
            "rotacion": round(float(rot), 2), "escala": 1.0,
            "contenido": contenido, "estilo": estilo,
        })

        # 5) cursor vertical derivado de la y FINAL colocada (evita solape tras empuje)
        y = yr + round(float(alto), 2)
        prev_esp = esp_despues
    return out

def layout_default(blocks, perfil=None):
    if perfil is None: perfil = profile_default()
    return _layout(blocks, perfil, seed=None)

def layout_seeded(blocks, perfil=None, seed=0):
    if perfil is None: perfil = profile_default()
    return _layout(blocks, perfil, seed=seed)

# La conversión real vive en el paquete principal (md2gcode/bloques.py)
# para no sombrearlo con este duplicado: exporta el JSON y corre
#   python -m md2gcode --blocks layout.json --output-dir gcode
def to_gcode(layout):
    raise NotImplementedError(
        "usa el CLI del paquete principal: "
        "python -m md2gcode --blocks layout.json")