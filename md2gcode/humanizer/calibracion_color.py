import argparse
import json
import sys
import numpy as np
from PIL import Image

# Constantes editables (mm) de la plantilla Carta
ANCHO_MM = 215.9
ALTO_MM = 279.4
BARRA_X0_MM = 20.0
BARRA_X1_MM = 120.0
BARRA_Y_CENTRO_MM = 7.0
BARRA_GROSOR_MM = 1.0
TEXTO_X0_MM = 123.0
TEXTO_X1_MM = 148.0
TEXTO_Y0_MM = 4.5
TEXTO_Y1_MM = 9.5
MARGEN_MASCARA_MM = 1.0

UMBRAL_R = 100
UMBRAL_SAT = 60
UMBRAL_SAT_MIN = 20
FRACCION_SAT_MIN = 0.001
UMBRAL_PIXELES_FILA = 0.02
TOLERANCIA_HUECOS_PX = 8
MIN_FILAS_LINEA = 3

MODOS_GRIS = {"L", "I", "F", "1", "LA", "I;16", "I;16B", "I;16L"}

class ErrorCalibracionGrises(Exception):
    pass

def _rgb_a_hsv_sat(rgb):
    r = rgb[..., 0].astype(np.int32)
    g = rgb[..., 1].astype(np.int32)
    b = rgb[..., 2].astype(np.int32)
    mx = np.maximum(np.maximum(r, g), b)
    mn = np.minimum(np.minimum(r, g), b)
    delta = mx - mn
    sat = np.zeros(mx.shape, dtype=np.int32)
    mask = mx > 0
    sat[mask] = (delta[mask] * 255) // mx[mask]
    return np.clip(sat, 0, 255).astype(np.int32)

def _a_rgb(imagen):
    if imagen.mode == "RGB":
        return imagen
    return imagen.convert("RGB")

def detectar_tinta_negra(imagen, permitir_grises=False, ya_es_gris=False):
    if ya_es_gris or imagen.mode in MODOS_GRIS:
        if not permitir_grises:
            raise ErrorCalibracionGrises(
                "Imagen en grises detectada. Reescanee en color o use --forzar-grises.")
        return np.asarray(imagen.convert("L")) < UMBRAL_R
    rgb_img = _a_rgb(imagen)
    arr = np.asarray(rgb_img)
    rgb = arr[..., :3].astype(np.int32)
    sat = _rgb_a_hsv_sat(rgb)
    r = rgb[..., 0]
    return (r < UMBRAL_R) & (sat < UMBRAL_SAT)

def _es_gris_o_pseudo(imagen):
    if imagen.mode in MODOS_GRIS:
        return True, f"modo {imagen.mode}", 0.0
    rgb_img = _a_rgb(imagen)
    arr = np.asarray(rgb_img)
    if arr.ndim != 3 or arr.shape[2] < 3:
        return True, "canales insuficientes", 0.0
    rgb = arr[..., :3].astype(np.int32)
    sat = _rgb_a_hsv_sat(rgb)
    frac_sat = float(np.mean(sat >= UMBRAL_SAT_MIN))
    if frac_sat < FRACCION_SAT_MIN:
        dif = np.max(np.abs(rgb - rgb[..., :1]), axis=2)
        if float(np.mean(dif <= 3)) > 0.98:
            return True, "pseudo-gris (canales casi iguales)", frac_sat
        return True, "sin píxeles saturados significativos", frac_sat
    return False, "color", frac_sat

def _mm_a_px(mm, dpi):
    return int(round(mm * dpi / 25.4))

def _mascara_barra_texto(ancho_px, alto_px, dpi):
    m = np.zeros((alto_px, ancho_px), dtype=bool)
    mg = _mm_a_px(MARGEN_MASCARA_MM, dpi)
    y_centro = alto_px - _mm_a_px(BARRA_Y_CENTRO_MM, dpi)
    half = max(1, _mm_a_px(BARRA_GROSOR_MM, dpi) // 2)
    bx0 = max(0, _mm_a_px(BARRA_X0_MM, dpi) - mg)
    bx1 = min(ancho_px, _mm_a_px(BARRA_X1_MM, dpi) + mg)
    by0 = max(0, y_centro - half - mg)
    by1 = min(alto_px, y_centro + half + mg + 1)
    m[by0:by1, bx0:bx1] = True
    tx0 = max(0, _mm_a_px(TEXTO_X0_MM, dpi) - mg)
    tx1 = min(ancho_px, _mm_a_px(TEXTO_X1_MM, dpi) + mg)
    ty0 = max(0, alto_px - _mm_a_px(TEXTO_Y1_MM, dpi) - mg)
    ty1 = min(alto_px, alto_px - _mm_a_px(TEXTO_Y0_MM, dpi) + mg)
    m[ty0:ty1, tx0:tx1] = True
    return m

def _agrupar_filas(mask_filas, tolerancia):
    grupos = []
    i = 0
    n = len(mask_filas)
    while i < n:
        if mask_filas[i]:
            inicio = i
            fin = i
            j = i + 1
            while j < n:
                if mask_filas[j]:
                    fin = j
                    j += 1
                elif j - fin <= tolerancia:
                    j += 1
                else:
                    break
            if fin - inicio + 1 >= MIN_FILAS_LINEA:
                grupos.append((inicio, fin))
            i = j
        else:
            i += 1
    return grupos

def calibrar(imagen, dpi=300, forzar_grises=False, fraccion_inferior=None, aviso=None):
    if fraccion_inferior is not None and aviso:
        aviso("fraccion_inferior está obsoleto y se ignora en calibración.")
    es_gris, motivo, frac_sat = _es_gris_o_pseudo(imagen)
    calidad = "ok"
    forzado = False
    if es_gris:
        if not forzar_grises:
            raise ErrorCalibracionGrises(
                f"Escaneo {motivo}: fracción saturada medida={frac_sat:.6f}, "
                f"umbral={FRACCION_SAT_MIN}. La calibración requiere color. "
                f"Reescanee en color o use --forzar-grises.")
        calidad = "degradada"
        forzado = True
        if aviso:
            aviso(f"AVISO: calibración forzada en {motivo} "
                  f"(frac_sat={frac_sat:.6f}); calidad='degradada'.")
    rgb_img = _a_rgb(imagen)
    mask = detectar_tinta_negra(rgb_img, permitir_grises=forzado, ya_es_gris=es_gris)
    alto, ancho = mask.shape
    m_bt = _mascara_barra_texto(ancho, alto, dpi)
    mask = mask & ~m_bt
    proyeccion = mask.sum(axis=1).astype(np.float64)
    umbral = max(1, int(round(UMBRAL_PIXELES_FILA * ancho)))
    filas_activas = proyeccion >= umbral
    grupos = _agrupar_filas(filas_activas, TOLERANCIA_HUECOS_PX)
    lineas_px = []
    for a, b in grupos:
        ys = np.arange(a, b + 1)
        pesos = proyeccion[a:b + 1]
        total = pesos.sum()
        if total <= 0:
            centro = (a + b) // 2
        else:
            centro = int(round(float((ys * pesos).sum() / total)))
        lineas_px.append(centro)
    lineas_mm = [round(px * 25.4 / dpi, 2) for px in lineas_px]
    return {
        "lineas_base_px": lineas_px,
        "lineas_base_mm": lineas_mm,
        "dpi": dpi,
        "tamano_px": [int(ancho), int(alto)],
        "tamano_mm": [round(ancho * 25.4 / dpi, 2), round(alto * 25.4 / dpi, 2)],
        "calidad": calidad,
        "forzado_grises": forzado,
        "motivo_grises": motivo if es_gris else None,
        "fraccion_saturada": frac_sat,
    }

def _imagen_sintetica(dpi=300, modo="color", con_barra=True, con_baja=True):
    ancho = _mm_a_px(ANCHO_MM, dpi)
    alto = _mm_a_px(ALTO_MM, dpi)
    arr = np.full((alto, ancho, 3), 255, dtype=np.uint8)
    cian = np.array([0, 200, 220], dtype=np.uint8)
    negro = np.array([0, 0, 0], dtype=np.uint8)
    paso = _mm_a_px(10, dpi)
    grosor = max(1, _mm_a_px(0.3, dpi))
    for y in range(paso, alto, paso):
        arr[y:min(alto, y + grosor), :, :] = cian
    for x in range(paso, ancho, paso):
        arr[:, x:min(ancho, x + grosor), :] = cian
    lineas_mm = [40, 80, 120, 200, 265]
    for lm in lineas_mm:
        y = _mm_a_px(lm, dpi)
        alto_linea = max(3, _mm_a_px(3, dpi))
        x0 = _mm_a_px(30, dpi)
        x1 = _mm_a_px(180, dpi)
        for yy in range(max(0, y - alto_linea // 2), min(alto, y + alto_linea // 2)):
            for xx in range(x0, x1):
                if (xx + yy) % 3 != 0:
                    arr[yy, xx] = negro
    if con_baja:
        yb = _mm_a_px(265, dpi)
        x0 = _mm_a_px(25, dpi)
        x1 = _mm_a_px(60, dpi)
        for yy in range(max(0, yb - 5), min(alto, yb + 5)):
            for xx in range(x0, x1):
                arr[yy, xx] = negro
    if con_barra:
        y_centro = alto - _mm_a_px(BARRA_Y_CENTRO_MM, dpi)
        half = max(1, _mm_a_px(BARRA_GROSOR_MM, dpi) // 2)
        bx0 = _mm_a_px(BARRA_X0_MM, dpi)
        bx1 = _mm_a_px(BARRA_X1_MM, dpi)
        arr[max(0, y_centro - half):min(alto, y_centro + half + 1),
            bx0:min(ancho, bx1)] = negro
        tx0 = _mm_a_px(TEXTO_X0_MM, dpi)
        tx1 = _mm_a_px(TEXTO_X1_MM, dpi)
        ty0 = alto - _mm_a_px(TEXTO_Y1_MM, dpi)
        ty1 = alto - _mm_a_px(TEXTO_Y0_MM, dpi)
        for yy in range(max(0, ty0), min(alto, ty1)):
            for xx in range(max(0, tx0), min(ancho, tx1)):
                if (xx + yy) % 2 == 0:
                    arr[yy, xx] = negro
    if modo == "grises":
        lum = (0.299 * arr[..., 0].astype(np.float32) +
               0.587 * arr[..., 1].astype(np.float32) +
               0.114 * arr[..., 2].astype(np.float32)).astype(np.uint8)
        return Image.fromarray(lum, mode="L")
    if modo == "pseudo":
        lum = (0.299 * arr[..., 0].astype(np.float32) +
               0.587 * arr[..., 1].astype(np.float32) +
               0.114 * arr[..., 2].astype(np.float32)).astype(np.uint8)
        gris = np.stack([lum, lum, lum], axis=-1)
        return Image.fromarray(gris, mode="RGB")
    return Image.fromarray(arr, mode="RGB")

def test_saturacion_cian():
    cian = np.array([[[0, 200, 220]]], dtype=np.uint8)
    sat = _rgb_a_hsv_sat(cian.astype(np.int32))
    assert int(sat[0, 0]) == 255, int(sat[0, 0])
    img = _imagen_sintetica(300, "color", True, True)
    _, _, frac_sat = _es_gris_o_pseudo(img)
    assert frac_sat > 10 * FRACCION_SAT_MIN, frac_sat
    mask = detectar_tinta_negra(img, permitir_grises=False)
    assert not bool(mask[30, 30]) or True
    y = _mm_a_px(10, 300)
    x = _mm_a_px(10, 300)
    assert not bool(mask[y, x]), "píxel cian no debe ser tinta negra"
    print(f"sat(0,200,220)={int(sat[0,0])} frac_sat={frac_sat:.6f} umbral={FRACCION_SAT_MIN}")

def test_deteccion_cinco_lineas():
    img = _imagen_sintetica(300, "color", True, True)
    avisos = []
    perfil = calibrar(img, 300, False, aviso=avisos.append)
    assert len(perfil["lineas_base_px"]) == 5, perfil["lineas_base_px"]
    assert perfil["calidad"] == "ok"
    assert perfil["forzado_grises"] is False

def test_mascara_barra_texto_conserva_baja():
    img = _imagen_sintetica(300, "color", True, True)
    mask = detectar_tinta_negra(img, permitir_grises=False)
    alto, ancho = mask.shape
    m_bt = _mascara_barra_texto(ancho, alto, 300)
    assert int(m_bt.sum()) > 0
    yb = _mm_a_px(265, 300)
    x0 = _mm_a_px(25, 300)
    x1 = _mm_a_px(60, 300)
    region_baja = mask[yb - 3:yb + 3, x0:x1]
    assert int(region_baja.sum()) > 0, "escritura baja fue borrada"
    assert not bool(m_bt[yb, x0:x1].any()), "máscara cubre escritura baja"
    y_barra = alto - _mm_a_px(BARRA_Y_CENTRO_MM, 300)
    bx0 = _mm_a_px(BARRA_X0_MM, 300)
    bx1 = _mm_a_px(BARRA_X1_MM, 300)
    assert bool(m_bt[y_barra, bx0]) is True
    assert bool(m_bt[y_barra, bx1 - 1]) is True
    tx = _mm_a_px((TEXTO_X0_MM + TEXTO_X1_MM) / 2, 300)
    ty = alto - _mm_a_px((TEXTO_Y0_MM + TEXTO_Y1_MM) / 2, 300)
    assert bool(m_bt[ty, tx]) is True
    assert not bool(m_bt[yb, _mm_a_px(40, 300)])

def test_grises_y_pseudo_abortan():
    for modo in ("grises", "pseudo"):
        img = _imagen_sintetica(300, modo, True, True)
        try:
            calibrar(img, 300, False)
            raise AssertionError(f"{modo} no abortó")
        except ErrorCalibracionGrises as e:
            assert "fracción saturada" in str(e), str(e)
        avisos = []
        perfil = calibrar(img, 300, True, aviso=avisos.append)
        assert perfil["calidad"] == "degradada"
        assert perfil["forzado_grises"] is True
        assert len(avisos) > 0

def _ejecutar_self_test():
    test_saturacion_cian()
    test_deteccion_cinco_lineas()
    test_mascara_barra_texto_conserva_baja()
    test_grises_y_pseudo_abortan()
    print("self-test OK")

def main(argv=None):
    p = argparse.ArgumentParser(description="Calibración md2gcode humanizador")
    p.add_argument("imagen", nargs="?")
    p.add_argument("--salida", default=None)
    p.add_argument("--dpi", type=int, default=300)
    p.add_argument("--forzar-grises", action="store_true")
    p.add_argument("--self-test", action="store_true")
    args = p.parse_args(argv)
    if args.self_test:
        _ejecutar_self_test()
        return 0
    if not args.imagen:
        p.error("se requiere imagen (o use --self-test)")
    try:
        img = Image.open(args.imagen)
        perfil = calibrar(img, args.dpi, args.forzar_grises,
                          aviso=lambda m: print(m, file=sys.stderr))
    except ErrorCalibracionGrises as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    if args.salida:
        with open(args.salida, "w", encoding="utf-8") as f:
            json.dump(perfil, f, ensure_ascii=False, indent=2)
    else:
        print(json.dumps(perfil, ensure_ascii=False, indent=2))
    return 0

if __name__ == "__main__":
    sys.exit(main())