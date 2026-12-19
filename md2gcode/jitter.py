"""Variación humana del trazo (HumanJitterConfig y humanize_glyph_points). (Extraído de md2gcode.py; la lógica no cambia.)"""

from __future__ import annotations

from dataclasses import dataclass
import math
import random
import zlib
from typing import List, Optional

from . import config
from .model import Point


@dataclass
class HumanJitterConfig:
    """
    Configuración de la variación "humana" aplicada a los trazos.

    enabled        : activa/desactiva toda la función (por defecto, apagada).
    seed           : semilla del generador aleatorio. None = no determinista
                      (cada ejecución da un resultado distinto). Un entero fijo
                      permite reproducir exactamente el mismo "temblor".
    jitter_amp     : amplitud máxima (mm) del ruido punto a punto, simulando
                      el pequeño temblor de una mano real. Se aplica a cada
                      punto interior de cada trazo.
    jitter_freq    : "frecuencia" del ruido (0-1). Valores bajos = ruido suave
                      y de baja frecuencia (ondulación), valores altos = ruido
                      más errático punto a punto.
    baseline_amp   : variación vertical (mm) de la línea base de cada letra,
                      como si la mano no mantuviera una alineación perfecta.
    slant_jitter   : variación aleatoria (grados) de la inclinación de cada
                      carácter, simulando que no todas las letras se inclinan
                      exactamente igual.
    size_jitter    : variación aleatoria relativa (0-1) del tamaño de cada
                      carácter; p.ej. 0.04 = ±4% de variación de altura/ancho.
    overshoot_amp  : probabilidad/extensión (mm) de pequeños "sobre-trazos" al
                      final de algunos trazos, como cuando una pluma real se
                      pasa un poco antes de levantarse.
    pressure_drift : variación simulada de "presión" que se traduce en un
                      ligero desplazamiento extra en puntos centrales del
                      trazo (da un aspecto menos uniforme al engrosamiento
                      aparente de la línea, aunque el plotter no controle
                      presión real).
    per_char_seed  : si True, cada carácter recibe una variación distinta
                      pero reproducible (basada en su posición); si False,
                      toda la variación depende únicamente de `seed` y del
                      orden de generación.
    """
    enabled:        bool  = False
    seed:           Optional[int] = None
    jitter_amp:     float = 0.12   # mm
    jitter_freq:    float = 0.35   # 0-1
    baseline_amp:   float = 0.18   # mm
    slant_jitter:   float = 1.5    # grados
    size_jitter:    float = 0.025  # fracción (0-1)
    overshoot_amp:  float = 0.25   # mm
    pressure_drift: float = 0.06   # mm
    per_char_seed:  bool  = True
    natural:        float = 1.0    # [MI-LETRA] 0=sin variación de línea/palabra/letra, 1=normal, 2=descuidado

    def __post_init__(self):
        # rng propio: no contamina random global ni depende de orden de
        # llamadas externas. Si seed es None, se inicializa sin determinismo.
        self._rng = random.Random(self.seed)

    def rng_for(self, *salt_parts) -> random.Random:
        """
        Devuelve un generador aleatorio determinista derivado de `seed` y de
        `salt_parts` (p.ej. índice del carácter, texto, posición x/y).
        Si seed es None o per_char_seed es False, reutiliza el rng global
        de esta configuración (no determinista entre ejecuciones distintas).
        """
        if self.seed is None or not self.per_char_seed:
            return self._rng
        key = "|".join(str(p) for p in salt_parts)
        local_seed = zlib.crc32(f"{self.seed}|{key}".encode("utf-8")) & 0xFFFFFFFF
        return random.Random(local_seed)


# Configuración global activa. Por defecto DESACTIVADA: el comportamiento
# del programa es exactamente el mismo que antes de añadir esta función.
# Se puede sustituir/ajustar desde main()/convert() o manualmente.
HUMAN_JITTER = HumanJitterConfig(enabled=False)


def _smooth_noise(rng: random.Random, n: int, freq: float) -> List[float]:
    """
    Genera una secuencia de ruido suave de longitud n en el rango ~[-1, 1].

    freq controla cuánto "salta" el ruido entre puntos consecutivos:
      - freq bajo  (≈0.0-0.3): ruido de baja frecuencia, ondulación suave,
        ideal para imitar la deriva natural de una mano.
      - freq alto  (≈0.7-1.0): ruido más nervioso, punto a punto.

    Implementación: random walk con "vuelta a la media" (mean-reversion)
    suave, sin dependencias externas (no usa numpy para no acoplar esta
    función a otras partes del programa).
    """
    if n <= 0:
        return []
    freq = config._clamp(freq, 0.0, 1.0)
    # cuanto mayor la frecuencia, menos memoria del valor anterior se conserva
    inertia = 1.0 - (0.15 + 0.8 * freq)
    vals: List[float] = []
    cur = rng.uniform(-1.0, 1.0)
    for _ in range(n):
        step = rng.uniform(-1.0, 1.0)
        cur = cur * inertia + step * (1.0 - inertia)
        cur = config._clamp(cur, -1.0, 1.0)
        vals.append(cur)
    return vals


def humanize_glyph_points(
    pts: List[Point],
    cfg: HumanJitterConfig,
    cap_h: float,
    char_salt,
    y_min: float = 0.0,
    y_max: Optional[float] = None,
) -> List[Point]:
    """
    Aplica variación "humana" a los puntos de UN trazo (stroke) de UN
    carácter, ya en coordenadas de página (mm).

    Esta función es puramente aditiva sobre las coordenadas: nunca cambia
    el número de puntos, el orden, ni el contenido del trazo, por lo que es
    segura de aplicar antes de optimize()/merge_segments() sin romper la
    fusión de trazos cercanos (los huecos cambian ligerísimamente, lo cual
    es justamente parte del efecto deseado).

    Parámetros
    ----------
    pts        : lista de puntos (x, y) en mm del trazo original.
    cfg        : HumanJitterConfig con la intensidad deseada.
    cap_h      : altura de la fuente (mm) usada para escalar la variación
                 proporcionalmente al tamaño del texto (un H1 tiembla un
                 poco más en mm absolutos que un texto de tabla, pero
                 visualmente la proporción se mantiene).
    char_salt  : tupla/valor usado para derivar un rng reproducible por
                 carácter cuando cfg.per_char_seed es True.
    """
    if not cfg.enabled or len(pts) < 2:
        return pts

    rng = cfg.rng_for(*char_salt)
    n = len(pts)

    # Escala de la variación en función del tamaño de letra: un cap_h mayor
    # permite (visualmente) un temblor algo mayor en mm absolutos.
    scale = max(0.3, cap_h / 5.0)

    # 1) Deriva de línea base: desplazamiento vertical único para todo el
    #    trazo, simulando que la mano no mantiene perfectamente la línea.
    baseline_dy = rng.uniform(-1.0, 1.0) * cfg.baseline_amp * scale

    # 2) Inclinación aleatoria (slant): rota ligeramente el trazo alrededor
    #    de su propio punto base (el primer punto), simulando que cada
    #    carácter no se inclina exactamente igual.
    slant_deg = rng.uniform(-1.0, 1.0) * cfg.slant_jitter
    slant_rad = math.radians(slant_deg)
    sin_s, cos_s = math.sin(slant_rad), math.cos(slant_rad)
    base_x, base_y = pts[0]

    # 3) Variación de tamaño: pequeño factor de escala uniforme del trazo
    #    respecto a su punto base, simulando letras "un poco más grandes
    #    o pequeñas" dentro de la misma palabra.
    size_factor = 1.0 + rng.uniform(-1.0, 1.0) * cfg.size_jitter

    # 4) Ruido punto a punto suave (temblor de mano) en X e Y, generado por
    #    separado para cada eje.
    noise_x = _smooth_noise(rng, n, cfg.jitter_freq)
    noise_y = _smooth_noise(rng, n, cfg.jitter_freq)

    out: List[Point] = []
    for i, (x, y) in enumerate(pts):
        # Aplicar tamaño + inclinación respecto al punto base del trazo
        dx, dy = (x - base_x) * size_factor, (y - base_y) * size_factor
        rx = dx * cos_s - dy * sin_s
        ry = dx * sin_s + dy * cos_s
        nx, ny = base_x + rx, base_y + ry

        # Deriva de línea base (constante en todo el trazo)
        ny += baseline_dy

        # Temblor punto a punto, atenuado en los extremos del trazo para que
        # los puntos de conexión entre trazos sigan encajando con suavidad
        # (evita "saltos" visibles al unir letras).
        edge_atten = 1.0
        if n > 2:
            edge_pos = i / (n - 1)
            edge_atten = min(1.0, edge_pos * 4.0, (1.0 - edge_pos) * 4.0 + 0.15)
        amp = cfg.jitter_amp * scale * edge_atten
        nx += noise_x[i] * amp
        ny += noise_y[i] * amp

        # "Pressure drift": pequeño desplazamiento adicional hacia/desde el
        # centro del trazo en puntos intermedios, dando un aspecto menos
        # geométricamente perfecto sin afectar el inicio/fin del trazo.
        if cfg.pressure_drift > 0 and 0 < i < n - 1:
            drift = math.sin(edge_pos * math.pi) * cfg.pressure_drift * scale
            ny += drift * 0.5
            nx += drift * 0.25

        out.append((nx, ny))

    # 5) Overshoot: extiende muy ligeramente el último punto del trazo en la
    #    dirección de avance, como cuando la pluma "se pasa" un poco antes
    #    de levantarse. Solo aplica a trazos con al menos 2 puntos y se hace
    #    con baja probabilidad para que no ocurra en todas las letras.
    if cfg.overshoot_amp > 0 and n >= 2 and rng.random() < 0.35:
        (x0, y0), (x1, y1) = out[-2], out[-1]
        ddx, ddy = (x1 - x0), (y1 - y0)
        dist = math.hypot(ddx, ddy)
        if dist > 1e-6:
            ux, uy = ddx / dist, ddy / dist
            ext = rng.uniform(0.0, 1.0) * cfg.overshoot_amp * scale
            out[-1] = (x1 + ux * ext, y1 + uy * ext)

    # N1: clamp final tras el overshoot. El resto del pipeline hace clamp
    # ANTES de llamar aquí, así que sin esto el sobre-trazo podía sacar el
    # último punto del área (con margen 0, X negativa en el G-code).
    # Límites iguales que en el resto del módulo: [0, AREA_W] x [0, AREA_H].
    # y_min / y_max: límites verticales de la página real (con reglado puede
    # medir más que AREA_H). Por defecto [0, AREA_H], como siempre.
    out[-1] = (config._clamp(out[-1][0], 0.0, config.AREA_W),
               config._clamp(out[-1][1], y_min,
                             config.AREA_H if y_max is None else y_max))

    return out
