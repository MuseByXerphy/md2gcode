"""md2gcode/calibrar_reglado.py — Detector de renglones y clasificador de papel.

Responsabilidad única: a partir de una FOTO/ESCANEO (PNG/JPG) o de un PDF
(extraído a imágenes), estimar el reglado físico de una hoja y devolver una
configuración compatible con `md2gcode/reglado.py`:

    paso_mm, primer_renglon_mm, tipo_hoja, tipo_papel, confianza (0..1)

Si la confianza es insuficiente, RECHAZA la calibración con una excepción
clara (`DeteccionRechazada`) en vez de inventar valores.

Solo stdlib + PIL + numpy; pypdfium2 se importa únicamente para leer PDF.
Nada de OpenCV.

Algoritmo:
  1. Carga de imagen o de las páginas de un PDF (ver PDF más abajo).
  2. Elección de canal por contraste de los renglones (gris, R, G, B, G-R,
     saturación), orientado para que la tinta quede oscura.
  3. Resta de fondo (box blur amplio) + umbral según el ruido del papel.
  4. Enderezado: ángulo en ±15° que maximiza la varianza del perfil de
     proyección horizontal (búsqueda gruesa y fina, rotación con PIL).
  5. Apertura morfológica horizontal (kernel 1×L, L≈ancho/30). Las líneas
     VERTICALES se eliminan y NUNCA participan en el cálculo del paso.
  6. Perfil de proyección horizontal + detección de picos.
  7. Clasificación de tipo de hoja:
       - doble_raya: alternancia hueco corto / hueco largo entre picos, con
         hueco corto < 0.35·T (T = distancia entre parejas).
       - cuadriculada: verticales regulares con separación ≈ paso.
       - raya_simple: el resto.
  8. Paso T = mediana de diferencias entre picos (entre parejas en doble
     raya); primer renglón = ajuste robusto que tolera líneas perdidas.
  9. Tipo de papel según el color del fondo.
 10. Confianza 0..1; si < umbral → DeteccionRechazada con motivo.

ESCALA px → mm:
  - Con `dpi` explícito: escala física 25.4/dpi.
  - Sin `dpi` (imagen): se asume que la imagen cubre la hoja completa y la
    escala es alto_hoja_mm / alto_px. Los DPI de los metadatos no se usan
    (las fotos suelen declarar valores que no corresponden al papel).
  - En ambos casos el borde superior de la imagen es el de la hoja.

PDF:
  Se intenta PIL y, si no puede, se rasteriza cada página con pypdfium2 (a
  `dpi`, o 300 si no se indica) y se usa esa escala física. Se devuelve la
  página con mayor confianza. PDFNoSoportado solo si también falla
  pypdfium2.

CLI mínima:
    python -m md2gcode.calibrar_reglado --help
    python -m md2gcode.calibrar_reglado imagen.png
    python -m md2gcode.calibrar_reglado imagen.png --salida reglado.json
    python -m md2gcode.calibrar_reglado imagen.png --forzar-hoja raya_simple
    python -m md2gcode.calibrar_reglado imagen.png --dpi 300

API importable:
    detectar(ruta, dpi=None, forzar_hoja=None) -> ResultadoDeteccion
    detectar_desde_imagen(imagen_pil, ...) -> ResultadoDeteccion
    resultado_a_config(resultado) -> reglado.ConfigReglado
    resultado_a_dict(resultado) -> dict  (formato reglado.json v1)
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple, Union

import numpy as np
from PIL import Image

# Import del módulo hermano (reglado.py). Se hace tolerante a ejecución
# directa del archivo para que la CLI funcione también como script.
try:
    from . import reglado as _reglado
except ImportError:  # pragma: no cover - ejecución directa
    import importlib.util as _ilu
    _p = Path(__file__).resolve().parent / "reglado.py"
    _spec = _ilu.spec_from_file_location("reglado", _p)
    _reglado = _ilu.module_from_spec(_spec)  # type: ignore[assignment]
    assert _spec is not None and _spec.loader is not None
    _spec.loader.exec_module(_reglado)  # type: ignore[union-attr]


# ── constantes del detector ──────────────────────────────────────────────────

# Confianza mínima para aceptar una calibración. Por debajo → rechazo.
UMBRAL_CONFIANZA_ACEPTABLE: float = 0.45
# Confianza alta (informativa; no cambia la decisión de aceptar/rechazar).
UMBRAL_CONFIANZA_ALTA: float = 0.75

# Rango de ángulos de enderezado (grados).
ANGULO_MAX_DEG: float = 15.0
ANGULO_PASO_DEG: float = 0.5

# Apertura horizontal: L = ancho / DIVISOR_APERTURA.
DIVISOR_APERTURA: int = 30
APERTURA_MIN_PX: int = 15

# Detección de picos en el perfil horizontal.
PICO_PROMINENCIA_REL: float = 0.15   # respecto al máximo del perfil
PICO_ALTURA_REL: float = 0.10        # respecto al máximo del perfil

# Agrupación de picos cercanos (grosor de línea).
AGRUPACION_FRACCION_PASO: float = 0.20

# Doble raya: separación interna < esta fracción del paso.
DOBLE_RAYA_FRACCION: float = 0.35

# Cuadrícula: si el perfil vertical tiene picos regulares cuya mediana de
# separación está cerca del paso horizontal, se clasifica como cuadriculada.
CUADRICULA_TOLERANCIA_REL: float = 0.20

# Resolución de rasterizado de PDF si no se indica otra.
DPI_POR_DEFECTO: float = 300.0

# Umbral mínimo de oscuridad (niveles 0..255) para considerar un píxel tinta.
UMBRAL_TINTA_MIN: float = 8.0

# Rejilla del cuerpo: un pico pertenece a ella si cae a menos de esta fracción
# del paso de un renglón del ajuste. Las líneas del encabezado de una hoja
# (cuadro de título, etc.) no suelen estar en la rejilla: en el escaneo real
# medido, una queda a 0,5 pasos y la otra a 0,10 pasos de la rejilla del
# cuerpo, y las líneas del cuerpo no se desvían más de ~0,02 pasos.
REJILLA_TOLERANCIA_REL: float = 0.06

# Papel verde: el fondo debe tener G por encima de R y de B al menos esto
# (niveles 0..255). Heurística aún no ajustada con escaneos reales.
VERDE_MIN_G_MENOS_R: float = 8.0
VERDE_MIN_G_MENOS_B: float = 4.0

# Canales a evaluar para elegir el de mayor contraste (papel verde incluido).
NOMBRES_CANALES: Tuple[str, ...] = ("gris", "R", "G", "B", "G-R", "saturacion")


# ── errores ──────────────────────────────────────────────────────────────────

class ErrorDeteccion(Exception):
    """Error genérico del detector."""


class PDFNoSoportado(ErrorDeteccion):
    """Ni PIL ni pypdfium2 pudieron rasterizar el PDF."""


class DeteccionRechazada(ErrorDeteccion):
    """La confianza es insuficiente: se rechaza en vez de inventar valores."""

    def __init__(self, motivo: str, confianza: float, componentes: Dict[str, float]):
        super().__init__(
            f"Calibración rechazada (confianza {confianza:.3f} < "
            f"{UMBRAL_CONFIANZA_ACEPTABLE:.2f}): {motivo}. "
            f"Componentes: {componentes}"
        )
        self.motivo = motivo
        self.confianza = confianza
        self.componentes = componentes


# ── resultado ────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ResultadoDeteccion:
    """Resultado del detector, compatible con reglado.json v1."""

    paso_mm: float
    primer_renglon_mm: float
    tipo_hoja: str            # cuadriculada | doble_raya | raya_simple
    tipo_papel: str           # blanco | verde_contabilidad
    confianza: float          # 0..1
    componentes: Dict[str, float] = field(default_factory=dict)
    # Metadatos de diagnóstico (no van a reglado.json salvo los que aplican)
    angulo_deg: float = 0.0
    canal_elegido: str = "gris"
    n_renglones: int = 0
    separacion_par_mm: Optional[float] = None
    ancho_hoja_mm: float = 200.0
    alto_hoja_mm: float = 260.0
    dpi: float = DPI_POR_DEFECTO
    origen_archivo: str = ""


# ── carga de imagen ──────────────────────────────────────────────────────────

def _abrir_imagen(ruta: Union[str, Path]) -> Image.Image:
    p = Path(ruta)
    if not p.is_file():
        raise ErrorDeteccion(f"No existe el archivo: {p}")
    try:
        im = Image.open(p)
        im.load()
        return im
    except Exception as exc:  # noqa: BLE001
        raise ErrorDeteccion(f"No se pudo abrir la imagen {p}: {exc}") from exc


def _paginas_pdf(p: Path, dpi: Optional[float]
                 ) -> Iterator[Tuple[Image.Image, Optional[float]]]:
    """Genera (imagen RGB, dpi de la imagen) por cada página del PDF.

    Primero PIL (dpi desconocido: se devuelve el del llamador); si no puede,
    pypdfium2. PDFNoSoportado solo si fallan los dos.
    """
    if not p.is_file():
        raise ErrorDeteccion(f"No existe el archivo: {p}")
    try:
        im = Image.open(p)
        im.load()
        rgb = im.convert("RGB")
    except Exception:  # noqa: BLE001 - se prueba con pypdfium2
        pass
    else:
        yield rgb, dpi
        return

    dpi_render = float(dpi) if dpi is not None else DPI_POR_DEFECTO
    if not dpi_render > 0:
        raise ErrorDeteccion(f"DPI inválido: {dpi!r}")
    fallo = f"No se puede rasterizar el PDF {p} ni con PIL ni con pypdfium2"
    try:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(str(p))
        n_paginas = len(doc)
    except Exception as exc:  # noqa: BLE001
        raise PDFNoSoportado(f"{fallo}: {exc}") from exc
    try:
        if n_paginas == 0:
            raise PDFNoSoportado(f"{fallo}: el documento no tiene páginas.")
        for i in range(n_paginas):
            try:
                pagina = doc[i]
                rgb = pagina.render(scale=dpi_render / 72.0).to_pil().convert("RGB")
                pagina.close()
            except Exception as exc:  # noqa: BLE001
                raise PDFNoSoportado(f"{fallo} (página {i + 1}): {exc}") from exc
            yield rgb, dpi_render
    finally:
        doc.close()


# ── elección de canal por contraste ─────────────────────────────────────────

def _canal_a_array(im: Image.Image) -> Dict[str, np.ndarray]:
    """Devuelve los canales candidatos como arrays float32 en [0, 255].

    Para papel verde: R, G, G-R, saturación y gris estándar. Se elige el de
    mayor prominencia de picos / mayor contraste vertical, no el gris a ciegas.
    """
    rgb = im.convert("RGB")
    arr = np.asarray(rgb, dtype=np.float32)
    R, G, B = arr[..., 0], arr[..., 1], arr[..., 2]
    gris = 0.299 * R + 0.587 * G + 0.114 * B
    g_menos_r = G - R
    # Saturación tipo HSV: (max-min)/max * 255, seguro frente a max=0.
    mx = np.max(arr, axis=2)
    mn = np.min(arr, axis=2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6) * 255.0, 0.0)
    return {
        "gris": gris,
        "R": R,
        "G": G,
        "B": B,
        "G-R": g_menos_r,
        "saturacion": sat,
    }


def _contraste_vertical(canal: np.ndarray) -> float:
    """Contraste de los renglones: cuánto más oscuras que la fila típica son
    las filas más oscuras (1 %). Se mide en franjas estrechas (mediana de
    todas) para que sirva antes de enderezar. Una línea vertical suma lo
    mismo a todas las filas que cruza, así que no puntúa."""
    valores = []
    for franja in np.array_split(canal, min(48, canal.shape[1]), axis=1):
        perfil = franja.mean(axis=1)
        k = max(1, perfil.size // 100)
        oscuras = np.partition(perfil, k - 1)[:k]
        valores.append(np.median(perfil) - oscuras.mean())
    return float(max(0.0, np.median(valores)))


def _elegir_canal(canales: Dict[str, np.ndarray]) -> Tuple[str, np.ndarray, Dict[str, float]]:
    """Elige el canal con mayor contraste de renglones. G-R y saturación se
    invierten si hace falta para que la tinta quede oscura. Devuelve (nombre,
    array, puntuaciones por canal)."""
    orientados: Dict[str, np.ndarray] = {}
    punt: Dict[str, float] = {}
    for nombre, arr in canales.items():
        if nombre in ("G-R", "saturacion"):
            inv = 255.0 - arr
            if _contraste_vertical(inv) > _contraste_vertical(arr):
                arr = inv
        orientados[nombre] = arr
        punt[nombre] = _contraste_vertical(arr)
    nombre = max(punt, key=punt.get)
    # Gris salvo que otro canal lo supere con claridad (resultado estable).
    if punt[nombre] <= punt["gris"] * 1.15:
        nombre = "gris"
    return nombre, orientados[nombre], punt


# ── preproceso ───────────────────────────────────────────────────────────────

def _normalizar_fondo(canal: np.ndarray) -> np.ndarray:
    """Resta un fondo estimado con box blur amplio (sin scipy). Devuelve
    señal centrada en 0 (negativo = más oscuro que el fondo)."""
    h, w = canal.shape
    radio = max(8, min(h, w) // 20)
    return canal - _box_blur(canal, radio)


def _box_blur(a: np.ndarray, radio: int) -> np.ndarray:
    """Box blur separable con sumas acumuladas (sin scipy)."""
    if radio <= 0:
        return a.copy()
    n = 2 * radio + 1
    out = np.asarray(a, dtype=np.float64)
    for eje in (1, 0):
        relleno = [(0, 0), (0, 0)]
        relleno[eje] = (radio + 1, radio)
        csum = np.cumsum(np.pad(out, relleno, mode="edge"), axis=eje)
        largo = csum.shape[eje]
        out = (np.take(csum, range(n, largo), axis=eje)
               - np.take(csum, range(0, largo - n), axis=eje)) / n
    return out


def _binarizar_tinta(senal: np.ndarray) -> np.ndarray:
    """Máscara True donde hay tinta: más oscuro que el fondo por encima del
    ruido del papel (3 desviaciones robustas, con un mínimo absoluto)."""
    ruido = 1.4826 * float(np.median(np.abs(senal - np.median(senal))))
    return senal < -max(UMBRAL_TINTA_MIN, 3.0 * ruido)


# ── morfología 1D separable (sin OpenCV) ────────────────────────────────────

def _erode_1d(mask: np.ndarray, longitud: int, eje: int) -> np.ndarray:
    """Erosión 1D (mínimo) a lo largo de `eje` con ventana de `longitud`."""
    if longitud <= 1:
        return mask.copy()
    r = longitud // 2
    pad = np.pad(mask, [(r, r) if i == eje else (0, 0) for i in range(mask.ndim)],
                 mode="constant", constant_values=False)
    out = mask.copy()
    # Recorrido directo (vectorizado por ventana): para L≈ancho/30 y
    # máscaras de ~2000×2500, esto es asumible en numpy.
    for d in range(-r, r + 1):
        sl = [slice(None)] * mask.ndim
        sl[eje] = slice(r + d, r + d + mask.shape[eje])
        out &= pad[tuple(sl)]
    return out


def _dilate_1d(mask: np.ndarray, longitud: int, eje: int) -> np.ndarray:
    """Dilatación 1D (máximo) a lo largo de `eje` con ventana de `longitud`."""
    if longitud <= 1:
        return mask.copy()
    r = longitud // 2
    pad = np.pad(mask, [(r, r) if i == eje else (0, 0) for i in range(mask.ndim)],
                 mode="constant", constant_values=False)
    out = mask.copy()
    for d in range(-r, r + 1):
        sl = [slice(None)] * mask.ndim
        sl[eje] = slice(r + d, r + d + mask.shape[eje])
        out |= pad[tuple(sl)]
    return out


def _apertura_horizontal(mask: np.ndarray, longitud: int) -> np.ndarray:
    """Apertura con kernel horizontal 1×L: erosión y luego dilatación en X.
    Conserva trazos largos horizontales; elimina verticales y letras."""
    return _dilate_1d(_erode_1d(mask, longitud, eje=1), longitud, eje=1)


def _apertura_vertical(mask: np.ndarray, longitud: int) -> np.ndarray:
    """Apertura con kernel vertical L×1 (solo para clasificar cuadrícula)."""
    return _dilate_1d(_erode_1d(mask, longitud, eje=0), longitud, eje=0)


# ── enderezado ──────────────────────────────────────────────────────────────

def _varianza_perfil_horizontal(gris: np.ndarray) -> float:
    perfil = gris.sum(axis=1)
    perfil = perfil - perfil.mean()
    return float(perfil.var())


def _estimar_angulo(gris: np.ndarray) -> Tuple[float, np.ndarray]:
    """Busca θ en ±ANGULO_MAX_DEG que maximiza la varianza del perfil
    horizontal. Se puntúa la imagen de "oscuridad" (papel = 0) para que las
    esquinas que añade la rotación no cuenten como estructura. Devuelve
    (θ, imagen rotada en gris)."""
    papel = float(np.median(gris))
    oscuridad = Image.fromarray(np.clip(papel - gris, 0, 255).astype(np.uint8))

    def puntuar(theta: float) -> float:
        rot = oscuridad.rotate(theta, resample=Image.BILINEAR, fillcolor=0)
        return _varianza_perfil_horizontal(np.asarray(rot, dtype=np.float32))

    mejor_theta, mejor_var = 0.0, puntuar(0.0)
    for centro, radio, paso in ((None, ANGULO_MAX_DEG, ANGULO_PASO_DEG),
                                ("mejor", ANGULO_PASO_DEG, 0.05)):
        base = 0.0 if centro is None else mejor_theta
        for k in range(-int(round(radio / paso)), int(round(radio / paso)) + 1):
            theta = base + k * paso
            var = puntuar(theta)
            if var > mejor_var * (1.0 + 1e-6):
                mejor_var, mejor_theta = var, theta
    if abs(mejor_theta) < 1e-9:
        return 0.0, gris
    im = Image.fromarray(np.clip(gris, 0, 255).astype(np.uint8))
    rot = im.rotate(mejor_theta, resample=Image.BILINEAR,
                    fillcolor=int(round(papel)))
    return float(mejor_theta), np.asarray(rot, dtype=np.float32)


# ── detección de picos ──────────────────────────────────────────────────────

def _detectar_picos(perfil: np.ndarray, prominencia_rel: float,
                    altura_rel: float) -> List[int]:
    """Picos del perfil (índices) con supresión de no-máximos y filtros de
    prominencia/altura relativos al máximo."""
    if perfil.size == 0:
        return []
    maxv = float(perfil.max())
    if maxv <= 0:
        return []
    # Suavizado ligero del perfil para estabilizar picos.
    if perfil.size >= 5:
        kernel = np.ones(5, dtype=np.float32) / 5.0
        perfil_s = np.convolve(perfil, kernel, mode="same")
    else:
        perfil_s = perfil
    indices: List[int] = []
    for i in range(1, perfil_s.size - 1):
        if perfil_s[i] >= perfil_s[i - 1] and perfil_s[i] > perfil_s[i + 1]:
            if perfil_s[i] >= altura_rel * maxv:
                indices.append(i)
    # Prominencia: el pico debe destacar sobre sus valles vecinos.
    filtrados: List[int] = []
    for i in indices:
        # Valle a la izquierda y derecha hasta el siguiente máximo menor.
        izq = perfil_s[max(0, i - 50):i]
        der = perfil_s[i + 1:min(perfil_s.size, i + 51)]
        valle_izq = float(izq.min()) if izq.size else 0.0
        valle_der = float(der.min()) if der.size else 0.0
        prom = perfil_s[i] - max(valle_izq, valle_der)
        if prom >= prominencia_rel * maxv:
            filtrados.append(i)
    # Supresión de no-máximos: dejar el mayor en ventanas de ~paso/2.
    if not filtrados:
        return []
    # Agrupación por proximidad (grosor de línea).
    filtrados.sort()
    grupos: List[List[int]] = []
    for i in filtrados:
        if grupos and (i - grupos[-1][-1]) <= 3:
            grupos[-1].append(i)
        else:
            grupos.append([i])
    # Posición = centroide del perfil sin suavizar alrededor del grupo (el
    # suavizado crea mesetas cuyo máximo cae en un borde).
    centros: List[int] = []
    for g in grupos:
        a, b = max(0, g[0] - 3), min(perfil.size, g[-1] + 3)
        pesos = np.where(perfil[a:b] >= 0.5 * perfil[a:b].max(), perfil[a:b], 0.0)
        centros.append(int(round(float(np.average(np.arange(a, b), weights=pesos)))))
    return sorted(set(centros))


def _mediana(vals: Sequence[float]) -> float:
    if not vals:
        return 0.0
    return float(np.median(np.asarray(vals, dtype=np.float64)))


# ── análisis del perfil horizontal ─────────────────────────────────────────

def _analizar_horizontales(mask_h: np.ndarray, alto_px: int,
                           ancho_px: int) -> Tuple[List[int], Dict[str, float]]:
    """Perfil de proyección horizontal sobre la máscara de horizontales.
    Devuelve (picos, componentes de confianza parciales)."""
    perfil = mask_h.sum(axis=1).astype(np.float64)
    if perfil.max() <= 0:
        return [], {"snr": 0.0, "fft": 0.0}
    picos = _detectar_picos(perfil, PICO_PROMINENCIA_REL, PICO_ALTURA_REL)
    if len(picos) < 2:
        return picos, {"snr": 0.0, "fft": 0.0}
    # SNR: pico medio / mediana del perfil.
    med = float(np.median(perfil)) + 1e-9
    snr = float(np.mean([perfil[i] for i in picos]) / med)
    # FFT: potencia del pico espectral dominante.
    perfil_c = perfil - perfil.mean()
    if perfil_c.size >= 8:
        esp = np.abs(np.fft.rfft(perfil_c))
        esp[0] = 0.0
        fft_pot = float(esp.max() / (esp.sum() + 1e-9))
    else:
        fft_pot = 0.0
    return picos, {"snr": snr, "fft": fft_pot}


def _analizar_verticales(mask_v: np.ndarray) -> List[int]:
    """Perfil vertical (solo para clasificar cuadrícula)."""
    perfil = mask_v.sum(axis=0).astype(np.float64)
    if perfil.max() <= 0:
        return []
    return _detectar_picos(perfil, PICO_PROMINENCIA_REL, PICO_ALTURA_REL)


def _parejas_doble_raya(picos: List[int]) -> List[Tuple[int, int]]:
    """Parejas (superior, inferior) si los huecos alternan corto/largo con
    corto < DOBLE_RAYA_FRACCION·T; lista vacía si no es doble raya."""
    if len(picos) < 4:
        return []
    huecos = np.diff(np.asarray(picos, dtype=np.float64))
    corte = (huecos.min() + np.percentile(huecos, 90)) / 2.0
    cortos, largos = huecos[huecos < corte], huecos[huecos >= corte]
    if cortos.size < 2 or largos.size < 1:
        return []
    periodo = float(np.median(cortos) + np.median(largos))
    limite = DOBLE_RAYA_FRACCION * periodo
    es_corto = huecos < limite
    # Dos huecos cortos seguidos no ocurren en doble raya (sí en una raya
    # simple a la que le faltan líneas).
    if np.sum(es_corto[1:] & es_corto[:-1]) > 0.1 * es_corto.sum():
        return []
    parejas: List[Tuple[int, int]] = []
    i = 0
    while i < len(picos) - 1:
        if es_corto[i]:
            parejas.append((picos[i], picos[i + 1]))
            i += 2
        else:
            i += 1
    if len(parejas) < 2 or 2 * len(parejas) < 0.7 * len(picos):
        return []
    return parejas


def _clasificar_tipo_hoja(picos: List[int], paso_px: float,
                          picos_v: List[int]) -> Tuple[str, Optional[float]]:
    """Clasifica cuadriculada / doble_raya / raya_simple.

    Devuelve (tipo, separacion_par_px o None).
    """
    if len(picos) < 2 or paso_px <= 0:
        return "raya_simple", None

    parejas = _parejas_doble_raya(picos)
    if parejas:
        return "doble_raya", _mediana([b - a for a, b in parejas])

    # Cuadrícula: la mayoría de huecos verticales ≈ paso horizontal. Unas
    # pocas columnas sueltas (o muy separadas) no la convierten en cuadrícula.
    if len(picos_v) >= 4:
        huecos_v = np.diff(np.asarray(picos_v, dtype=np.float64))
        iguales = np.abs(huecos_v - paso_px) <= CUADRICULA_TOLERANCIA_REL * paso_px
        if float(np.mean(iguales)) >= 0.6:
            return "cuadriculada", None

    return "raya_simple", None


def _clasificar_papel(canales: Dict[str, np.ndarray]) -> str:
    """Papel verde de contabilidad según el color del FONDO (mediana de cada
    canal; las líneas ocupan poca superficie)."""
    r = float(np.median(canales["R"]))
    g = float(np.median(canales["G"]))
    b = float(np.median(canales["B"]))
    if g - r >= VERDE_MIN_G_MENOS_R and g - b >= VERDE_MIN_G_MENOS_B:
        return "verde_contabilidad"
    return "blanco"


# ── confianza ───────────────────────────────────────────────────────────────

def _calcular_confianza(picos: List[int], paso_px: float, alto_px: int,
                        ancho_px: int, snr: float, fft_pot: float,
                        residuo_rms: float, acuerdo_franjas: float) -> Tuple[float, Dict[str, float]]:
    """Confianza 0..1 con componentes explícitos."""
    n = len(picos)
    if n < 2 or paso_px <= 0:
        return 0.0, {
            "n_renglones": float(n), "cobertura_altura": 0.0,
            "pasos_regulares": 0.0, "snr": float(snr), "fft": float(fft_pot),
            "residuo_rms": float(residuo_rms), "acuerdo_franjas": float(acuerdo_franjas),
        }

    # Cobertura de altura: (último - primero) / alto.
    cobertura = (picos[-1] - picos[0]) / max(1.0, float(alto_px))

    # Fracción de pasos dentro de ±10 % de la mediana.
    difs = [picos[i + 1] - picos[i] for i in range(n - 1)]
    med = _mediana(difs)
    if med <= 0:
        regulares = 0.0
    else:
        regulares = float(np.mean([abs(d - med) <= 0.10 * med for d in difs]))

    # Normalización de cada componente a [0,1].
    c_n = min(1.0, n / 8.0)
    c_cob = min(1.0, cobertura)
    c_reg = regulares
    c_snr = min(1.0, snr / 4.0)
    c_fft = min(1.0, fft_pot * 5.0)
    # Residuo RMS: < 0.5 px a 300 dpi es alta; aquí se normaliza contra paso.
    c_res = 1.0 - min(1.0, residuo_rms / max(1.0, 0.1 * med))
    c_franjas = max(0.0, min(1.0, acuerdo_franjas))

    # Pesos (suman 1).
    componentes = {
        "n_renglones": c_n,
        "cobertura_altura": c_cob,
        "pasos_regulares": c_reg,
        "snr": c_snr,
        "fft": c_fft,
        "residuo_rms": c_res,
        "acuerdo_franjas": c_franjas,
    }
    pesos = {
        "n_renglones": 0.15, "cobertura_altura": 0.10, "pasos_regulares": 0.25,
        "snr": 0.15, "fft": 0.10, "residuo_rms": 0.15, "acuerdo_franjas": 0.10,
    }
    conf = sum(pesos[k] * componentes[k] for k in pesos)
    return float(max(0.0, min(1.0, conf))), componentes


def _ajuste_renglones(picos: List[int]) -> Tuple[float, float, float, List[int]]:
    """Ajusta la rejilla y_k = y0 + k·T del CUERPO de la hoja.

    T0 = mediana de diferencias entre picos. Cada pico se prueba como ancla
    de una rejilla de paso T0 y gana la que más picos reúne (tolerancia
    REJILLA_TOLERANCIA_REL·T0): las líneas fuera de ella (encabezado) no
    cuentan, así que no desplazan el origen. T y y0 se afinan con los picos
    de la rejilla. Devuelve (y0, T, rms, picos_de_la_rejilla), donde y0 es
    la posición ajustada del PRIMER renglón real (el pico más alto de la
    imagen que está en la rejilla), no una línea virtual extrapolada."""
    y = np.sort(np.asarray(picos, dtype=np.float64))
    if y.size < 2:
        return (float(y[0]) if y.size else 0.0), 0.0, 0.0, [int(v) for v in y]
    T0 = float(np.median(np.diff(y)))
    if T0 <= 0:
        return float(y[0]), 0.0, 0.0, [int(v) for v in y]
    tol = REJILLA_TOLERANCIA_REL * T0

    def en_rejilla(ancla: float, paso: float):
        k = np.round((y - ancla) / paso)
        return np.abs(y - (ancla + k * paso)) <= tol, k

    mejor_ancla, mejor_n = float(y[0]), -1
    for ancla in y:
        dentro, _ = en_rejilla(float(ancla), T0)
        if int(dentro.sum()) > mejor_n:
            mejor_ancla, mejor_n = float(ancla), int(dentro.sum())
    dentro, k = en_rejilla(mejor_ancla, T0)
    y_in, k_in = y[dentro], k[dentro]
    T = T0
    if y_in.size >= 2:
        pend = np.diff(y_in) / np.diff(k_in)
        T = float(np.median(pend[np.isfinite(pend)])) if np.isfinite(pend).any() else T0
    y0 = float(np.median(y_in - k_in * T))
    # Reevaluar con el paso afinado y quedarse con la rejilla final.
    k = np.round((y - y0) / T)
    dentro = np.abs(y - (y0 + k * T)) <= tol
    y_in, k_in = y[dentro], k[dentro]
    if y_in.size < 2:
        return float(y[0]), T0, 0.0, [int(v) for v in y]
    y0 = float(np.median(y_in - k_in * T))
    rms = float(np.sqrt(np.mean((y_in - (y0 + k_in * T)) ** 2)))
    primero = y0 + float(k_in.min()) * T
    return primero, T, rms, [int(v) for v in y_in]


def _acuerdo_franjas(mask_h: np.ndarray) -> float:
    """Compara los picos detectados en las franjas izquierda y derecha.
    Devuelve acuerdo 0..1 (1 = idénticos)."""
    h, w = mask_h.shape
    if w < 6:
        return 0.0
    izq = mask_h[:, : w // 2]
    der = mask_h[:, w // 2:]
    p_izq, _ = _analizar_horizontales(izq, h, w // 2)
    p_der, _ = _analizar_horizontales(der, h, w - w // 2)
    if not p_izq or not p_der:
        return 0.0
    # Emparejar picos más cercanos.
    acuerdos = 0
    for i in p_izq:
        if min(abs(i - j) for j in p_der) <= 3:
            acuerdos += 1
    return acuerdos / max(len(p_izq), len(p_der))


# ── núcleo del detector ─────────────────────────────────────────────────────

def detectar_desde_imagen(
    imagen: Image.Image,
    *,
    dpi: Optional[float] = None,
    forzar_hoja: Optional[str] = None,
    forzar_papel: Optional[str] = None,
    ancho_hoja_mm: float = 200.0,
    alto_hoja_mm: float = 260.0,
    origen_archivo: str = "",
) -> ResultadoDeteccion:
    """Detecta el reglado de una imagen PIL ya cargada.

    Con `dpi` la escala es física; sin él, la imagen se toma como la hoja
    completa (alto_hoja_mm).

    Lanza DeteccionRechazada si la confianza < UMBRAL_CONFIANZA_ACEPTABLE.
    """
    if dpi is not None and not dpi > 0:
        raise ErrorDeteccion(f"DPI inválido: {dpi!r}")

    # Forzar tipos: se validan aquí para no propagar valores absurdos.
    if forzar_hoja is not None and forzar_hoja not in _reglado.TIPOS_HOJA:
        raise ErrorDeteccion(
            f"forzar_hoja inválido: {forzar_hoja!r} "
            f"(válidos: {', '.join(_reglado.TIPOS_HOJA)})."
        )
    if forzar_papel is not None and forzar_papel not in _reglado.TIPOS_PAPEL:
        raise ErrorDeteccion(
            f"forzar_papel inválido: {forzar_papel!r} "
            f"(válidos: {', '.join(_reglado.TIPOS_PAPEL)})."
        )

    # 1) Canales y elección por contraste.
    canales = _canal_a_array(imagen)
    canal_nombre, canal_arr, _ = _elegir_canal(canales)

    # 2) Enderezado sobre el canal elegido.
    angulo, canal_rot = _estimar_angulo(canal_arr)
    alto_px, ancho_px = canal_rot.shape

    # 3) Normalización de fondo + umbral de tinta.
    mask_tinta = _binarizar_tinta(_normalizar_fondo(canal_rot))

    # 4) Apertura horizontal (elimina verticales y letras).
    L = max(APERTURA_MIN_PX, int(round(ancho_px / DIVISOR_APERTURA)))
    mask_h = _apertura_horizontal(mask_tinta, L)

    # 5) Perfil horizontal + picos.
    picos, comp_h = _analizar_horizontales(mask_h, alto_px, ancho_px)

    # 6) Estructura vertical (solo para clasificar cuadrícula; NUNCA para paso).
    mask_v = _apertura_vertical(mask_tinta, L)
    picos_v = _analizar_verticales(mask_v)

    # 7) Paso y primer renglón (en píxeles) vía ajuste robusto.
    if len(picos) < 2:
        conf, comps = _calcular_confianza(picos, 0.0, alto_px, ancho_px,
                                          comp_h.get("snr", 0.0),
                                          comp_h.get("fft", 0.0), 0.0, 0.0)
        raise DeteccionRechazada(
            "no se detectaron al menos 2 renglones horizontales", conf, comps
        )

    # Paso inicial: mediana de diferencias (robusta a picos falsos/perdidos).
    difs = [picos[i + 1] - picos[i] for i in range(len(picos) - 1)]
    paso_px_med = _mediana(difs)
    if paso_px_med <= 0:
        conf, comps = _calcular_confianza(picos, 0.0, alto_px, ancho_px,
                                          comp_h.get("snr", 0.0),
                                          comp_h.get("fft", 0.0), 0.0, 0.0)
        raise DeteccionRechazada("paso entre renglones no positivo", conf, comps)

    # Clasificación de tipo de hoja (puede alterar el conjunto de picos).
    tipo_hoja, sep_par_px = _clasificar_tipo_hoja(picos, paso_px_med, picos_v)
    if forzar_hoja is not None:
        tipo_hoja = forzar_hoja
        if tipo_hoja != "doble_raya":
            sep_par_px = None
        elif sep_par_px is None:
            # No se inventa: si se fuerza doble_raya sin separación detectada,
            # se rechaza con motivo claro.
            conf, comps = _calcular_confianza(picos, paso_px_med, alto_px, ancho_px,
                                              comp_h.get("snr", 0.0),
                                              comp_h.get("fft", 0.0), 0.0, 0.0)
            raise DeteccionRechazada(
                "se forzó tipo_hoja='doble_raya' pero no se detectó separación "
                "interna de pareja", conf, comps
            )

    # En doble_raya el paso es entre PAREJAS: se usa la línea inferior.
    picos_para_ajuste = picos
    if tipo_hoja == "doble_raya":
        bases = [b for _, b in _parejas_doble_raya(picos)]
        if len(bases) >= 2:
            picos_para_ajuste = bases

    y0_px, T_px, rms_px, en_rejilla = _ajuste_renglones(picos_para_ajuste)
    if len(en_rejilla) >= 2:
        picos_para_ajuste = en_rejilla  # el encabezado no cuenta como renglón
    if T_px <= 0:
        conf, comps = _calcular_confianza(picos_para_ajuste, 0.0, alto_px,
                                          ancho_px, comp_h.get("snr", 0.0),
                                          comp_h.get("fft", 0.0), rms_px, 0.0)
        raise DeteccionRechazada("ajuste de paso no positivo", conf, comps)

    # 8) Acuerdo entre franjas y confianza.
    acuerdo = _acuerdo_franjas(mask_h)
    conf, comps = _calcular_confianza(
        picos_para_ajuste, T_px, alto_px, ancho_px,
        comp_h.get("snr", 0.0), comp_h.get("fft", 0.0), rms_px, acuerdo,
    )

    if conf < UMBRAL_CONFIANZA_ACEPTABLE:
        raise DeteccionRechazada(
            "confianza insuficiente para aceptar la calibración", conf, comps
        )

    # 9) Conversión px → mm. El eje Y de la imagen crece hacia ABAJO; el de
    # la hoja (reglado.py) crece hacia ARRIBA desde el borde inferior.
    mm_por_px = (25.4 / float(dpi)) if dpi is not None else (alto_hoja_mm / alto_px)
    paso_mm = T_px * mm_por_px
    primer_renglon_mm = alto_hoja_mm - y0_px * mm_por_px

    # Validación final vía ConfigReglado (rechaza valores incoherentes).
    sep_par_mm: Optional[float] = None
    if tipo_hoja == "doble_raya" and sep_par_px is not None:
        sep_par_mm = sep_par_px * mm_por_px

    tipo_papel = _clasificar_papel(canales)
    if forzar_papel is not None:
        tipo_papel = forzar_papel

    # Construir la config para validar; si falla, es rechazo con motivo.
    try:
        _reglado.ConfigReglado(
            paso_mm=paso_mm,
            primer_renglon_mm=primer_renglon_mm,
            tipo_hoja=tipo_hoja,
            tipo_papel=tipo_papel,
            alto_hoja_mm=alto_hoja_mm,
            ancho_hoja_mm=ancho_hoja_mm,
            separacion_par_mm=sep_par_mm,
            confianza=conf,
            origen="detector",
        )
    except _reglado.RegladoError as exc:
        raise DeteccionRechazada(
            f"la calibración detectada no es válida para reglado.json: {exc}",
            conf, comps,
        ) from exc

    return ResultadoDeteccion(
        paso_mm=paso_mm,
        primer_renglon_mm=primer_renglon_mm,
        tipo_hoja=tipo_hoja,
        tipo_papel=tipo_papel,
        confianza=conf,
        componentes=comps,
        angulo_deg=angulo,
        canal_elegido=canal_nombre,
        n_renglones=len(picos_para_ajuste),
        separacion_par_mm=sep_par_mm,
        ancho_hoja_mm=ancho_hoja_mm,
        alto_hoja_mm=alto_hoja_mm,
        dpi=25.4 / mm_por_px,
        origen_archivo=origen_archivo,
    )


def detectar(
    ruta: Union[str, Path],
    *,
    dpi: Optional[float] = None,
    forzar_hoja: Optional[str] = None,
    forzar_papel: Optional[str] = None,
    ancho_hoja_mm: float = 200.0,
    alto_hoja_mm: float = 260.0,
) -> ResultadoDeteccion:
    """Carga una imagen/PDF y detecta el reglado.

    PDF: se analizan todas las páginas y se devuelve la de mayor confianza
    (origen_archivo indica cuál si hay varias). Si ninguna se acepta, se
    lanza el rechazo de mayor confianza.
    """
    p = Path(ruta)
    opciones = dict(
        forzar_hoja=forzar_hoja, forzar_papel=forzar_papel,
        ancho_hoja_mm=ancho_hoja_mm, alto_hoja_mm=alto_hoja_mm,
    )
    if p.suffix.lower() != ".pdf":
        return detectar_desde_imagen(
            _abrir_imagen(p), dpi=dpi, origen_archivo=str(p), **opciones)

    mejor: Optional[ResultadoDeteccion] = None
    mejor_pagina = 0
    rechazo: Optional[DeteccionRechazada] = None
    total = 0
    for total, (imagen, dpi_pagina) in enumerate(_paginas_pdf(p, dpi), 1):
        try:
            res = detectar_desde_imagen(
                imagen, dpi=dpi_pagina, origen_archivo=str(p), **opciones)
        except DeteccionRechazada as exc:
            if rechazo is None or exc.confianza > rechazo.confianza:
                rechazo = exc
            continue
        if mejor is None or res.confianza > mejor.confianza:
            mejor, mejor_pagina = res, total
    if mejor is None:
        assert rechazo is not None
        raise rechazo
    if total > 1:
        mejor = replace(mejor, origen_archivo=f"{p} (página {mejor_pagina})")
    return mejor


# ── conversión a reglado.py ─────────────────────────────────────────────────

def resultado_a_config(res: ResultadoDeteccion) -> "_reglado.ConfigReglado":
    """Convierte el resultado en una ConfigReglado validada (reglado.py)."""
    if not isinstance(res, ResultadoDeteccion):
        raise ErrorDeteccion("resultado_a_config exige un ResultadoDeteccion.")
    return _reglado.ConfigReglado(
        paso_mm=res.paso_mm,
        primer_renglon_mm=res.primer_renglon_mm,
        tipo_hoja=res.tipo_hoja,
        tipo_papel=res.tipo_papel,
        alto_hoja_mm=res.alto_hoja_mm,
        ancho_hoja_mm=res.ancho_hoja_mm,
        separacion_par_mm=res.separacion_par_mm,
        confianza=res.confianza,
        origen="detector",
    )


def resultado_a_dict(res: ResultadoDeteccion) -> Dict[str, Any]:
    """Serializa el resultado al formato reglado.json v1 (para guardar)."""
    return _reglado.config_a_dict(resultado_a_config(res))


# ── CLI mínima ──────────────────────────────────────────────────────────────

def _construir_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="md2gcode.calibrar_reglado",
        description=(
            "Detecta el reglado de una hoja (PNG/JPG o PDF) y "
            "genera reglado.json compatible con md2gcode. Si la confianza es "
            "insuficiente, rechaza la calibración en vez de inventar valores."
        ),
        epilog=(
            "PDF: se rasteriza con pypdfium2 si PIL no puede abrirlo; se usa "
            "la página con mayor confianza."
        ),
    )
    p.add_argument("imagen", help="Ruta a la foto/escaneo (PNG/JPG) o PDF.")
    p.add_argument("--salida", "-o", default=None,
                   help="Ruta de reglado.json a escribir (por defecto: stdout).")
    p.add_argument("--dpi", type=float, default=None,
                   help=f"DPI de la imagen. Sin él, la imagen se toma como la hoja completa "
                        f"(PDF: se rasteriza a {DPI_POR_DEFECTO:.0f}).")
    p.add_argument("--forzar-hoja", choices=list(_reglado.TIPOS_HOJA), default=None,
                   help="Forzar el tipo de hoja cuando la clasificación sea dudosa.")
    p.add_argument("--forzar-papel", choices=list(_reglado.TIPOS_PAPEL), default=None,
                   help="Forzar el tipo de papel.")
    p.add_argument("--ancho-hoja-mm", type=float, default=200.0,
                   help="Ancho físico de la hoja en mm (por defecto 200).")
    p.add_argument("--alto-hoja-mm", type=float, default=260.0,
                   help="Alto físico de la hoja en mm (por defecto 260).")
    p.add_argument("--json", action="store_true",
                   help="Salida JSON con componentes de confianza (a stdout).")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _construir_parser().parse_args(argv)
    try:
        res = detectar(
            args.imagen, dpi=args.dpi,
            forzar_hoja=args.forzar_hoja, forzar_papel=args.forzar_papel,
            ancho_hoja_mm=args.ancho_hoja_mm, alto_hoja_mm=args.alto_hoja_mm,
        )
    except PDFNoSoportado as exc:
        print(f"[PDF] {exc}", file=sys.stderr)
        return 3
    except DeteccionRechazada as exc:
        print(f"[RECHAZO] {exc}", file=sys.stderr)
        return 2
    except ErrorDeteccion as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    data = resultado_a_dict(res)
    if args.json:
        salida = {
            "reglado": data,
            "meta": {
                "confianza": res.confianza,
                "componentes": res.componentes,
                "angulo_deg": res.angulo_deg,
                "canal_elegido": res.canal_elegido,
                "n_renglones": res.n_renglones,
                "dpi": res.dpi,
                "origen_archivo": res.origen_archivo,
            },
        }
        texto = json.dumps(salida, ensure_ascii=False, indent=2) + "\n"
    else:
        texto = json.dumps(data, ensure_ascii=False, indent=2) + "\n"

    if args.salida:
        try:
            Path(args.salida).write_text(texto, encoding="utf-8")
        except OSError as exc:
            print(f"[ERROR] no se pudo escribir {args.salida}: {exc}", file=sys.stderr)
            return 1
        print(f"[OK] reglado escrito en {args.salida} "
              f"(confianza {res.confianza:.3f}, tipo {res.tipo_hoja}, "
              f"papel {res.tipo_papel})", file=sys.stderr)
    else:
        sys.stdout.write(texto)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())


__all__ = [
    "UMBRAL_CONFIANZA_ACEPTABLE",
    "UMBRAL_CONFIANZA_ALTA",
    "ErrorDeteccion",
    "PDFNoSoportado",
    "DeteccionRechazada",
    "ResultadoDeteccion",
    "detectar",
    "detectar_desde_imagen",
    "resultado_a_config",
    "resultado_a_dict",
    "main",
]
