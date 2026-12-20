"""md2gcode.humanizer_profile — agregación robusta de perfil desde escaneos.

Módulo autónomo (solo stdlib). Punto de integración con el humanizador:
- Sustituir la media simple de inclinación/separación por `aggregate_profile`.
- Sustituir el formato fijo A4 por `ProfileResult.page_format` y
  `page_width_mm`/`page_height_mm`.

Decisiones de diseño:
- La inclinación es CON SIGNO: se acepta cualquier valor finito (negativo,
  positivo o 0). Solo se rechazan bool, NaN, inf y tipos no numéricos.
- Tope de censura simétrico: |inclinacion| >= cap - eps (14.0 - 0.05) se
  trata como censurado (tope) y se excluye SOLO del agregado de inclinación;
  sigue contando para separación. El motivo indica el extremo (+/-).
- Agregación robusta: mediana + recorte por MAD (escala 1.4826, umbral 3.5).
  Se eligió MAD sobre IQR por estabilidad con muestras pequeñas. La mediana
  y el MAD trabajan con valores con signo y conservan el signo del resultado
  (el abs() solo se aplica a desviaciones |v - mediana|, nunca a los datos).
- Hojas dispersas (pocos renglones o poca tinta) se agregan aparte y no
  contaminan el perfil principal.
- Formato de página: Carta por defecto; A4 solo si hay evidencia clara
  (relación de aspecto o tamaño físico cuando hay dpi).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Tuple
import math

__all__ = [
    "ScanSample", "ScanMark", "GroupResult", "ProfileResult",
    "aggregate_profile",
    "INCLINATION_CAP_DEG", "INCLINATION_CAP_EPS",
    "MAD_THRESHOLD", "MAD_SCALE",
    "SPARSE_MIN_LINES", "SPARSE_MIN_COVERAGE",
    "PAGE_LETTER", "PAGE_A4", "ASPECT_TOL",
]

# --------------------------------------------------------------------------
# Constantes configurables
# --------------------------------------------------------------------------
INCLINATION_CAP_DEG: float = 14.0
INCLINATION_CAP_EPS: float = 0.05          # |v| >= cap - eps  => censurado

MAD_SCALE: float = 1.4826                  # consistencia normal
MAD_THRESHOLD: float = 3.5                 # |z| <= umbral => conservado

SPARSE_MIN_LINES: int = 8                  # < => hoja dispersa
SPARSE_MIN_COVERAGE: float = 0.02          # < => hoja dispersa (2% tinta)

PAGE_LETTER: Tuple[float, float] = (215.9, 279.4)
PAGE_A4: Tuple[float, float] = (210.0, 297.0)
ASPECT_TOL: float = 0.02                   # tolerancia relativa de aspecto


# --------------------------------------------------------------------------
# Dataclasses de contrato
# --------------------------------------------------------------------------
@dataclass
class ScanSample:
    """Un escaneo (o resumen por página) listo para agregar."""
    inclination_deg: Optional[float] = None
    line_spacing: Optional[float] = None     # unidad consistente (px, mm...)
    n_lines: Optional[int] = None
    ink_coverage: Optional[float] = None     # fracción 0..1
    width_px: Optional[int] = None
    height_px: Optional[int] = None
    dpi: Optional[float] = None
    label: Optional[str] = None


@dataclass
class ScanMark:
    index: int
    label: Optional[str] = None
    en_tope: bool = False
    dispersa: bool = False
    atipico: bool = False
    motivo_exclusion: Optional[str] = None


@dataclass
class GroupResult:
    nombre: str
    n_scans: int = 0
    n_used: int = 0
    n_excluded: int = 0
    inclination_deg: Optional[float] = None
    line_spacing: Optional[float] = None
    n_en_tope: int = 0
    n_atipicos: int = 0
    warnings: List[str] = field(default_factory=list)


@dataclass
class ProfileResult:
    main: GroupResult
    sparse: GroupResult
    marks: List[ScanMark]
    page_format: str                # "letter" | "a4"
    page_width_mm: float
    page_height_mm: float
    total_scans: int
    warnings: List[str] = field(default_factory=list)


# --------------------------------------------------------------------------
# Utilidades internas
# --------------------------------------------------------------------------
def _is_finite(x) -> bool:
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def _median(vals: List[float]) -> Optional[float]:
    if not vals:
        return None
    s = sorted(vals)
    n = len(s)
    mid = n // 2
    if n % 2:
        return float(s[mid])
    return (s[mid - 1] + s[mid]) / 2.0


def _robust_aggregate(vals, mad_threshold):
    """Devuelve (mediana_recortada, indices_conservados, indices_excluidos).

    Trabaja con valores con signo: la mediana y el resultado conservan el
    signo; abs() solo se usa en desviaciones |v - mediana| para el MAD.
    """
    if not vals:
        return None, [], []
    med = _median(vals)
    mad = _median([abs(v - med) for v in vals])
    if mad == 0.0:
        # >50% idénticos: la mediana ya es robusta; no recortamos para no
        # descartar variaciones pequeñas legítimas.
        return med, list(range(len(vals))), []
    scale = MAD_SCALE * mad
    kept, excl = [], []
    for i, v in enumerate(vals):
        if abs(v - med) / scale <= mad_threshold:
            kept.append(i)
        else:
            excl.append(i)
    if not kept:
        return med, [], list(range(len(vals)))
    return _median([vals[i] for i in kept]), kept, excl


def _add_reason(current: Optional[str], new: str) -> str:
    if not current:
        return new
    parts = [p.strip() for p in current.split(",") if p.strip()]
    if new not in parts:
        parts.append(new)
    return ",".join(parts)


def _validate(samples: List[ScanSample]) -> None:
    for i, s in enumerate(samples):
        if not isinstance(s, ScanSample):
            raise TypeError(
                f"Escaneo {i}: se esperaba ScanSample, recibido {type(s).__name__}."
            )
        if s.inclination_deg is not None:
            if isinstance(s.inclination_deg, bool) or not _is_finite(s.inclination_deg):
                raise ValueError(
                    f"Escaneo {i}: inclinación inválida ({s.inclination_deg!r}); "
                    f"debe ser un número finito (con signo, p.ej. -1.0, 0.0, 2.5)."
                )
        if s.line_spacing is not None:
            if isinstance(s.line_spacing, bool) or not _is_finite(s.line_spacing) or s.line_spacing <= 0:
                raise ValueError(f"Escaneo {i}: separación inválida ({s.line_spacing!r}).")
        if s.n_lines is not None:
            if isinstance(s.n_lines, bool) or not isinstance(s.n_lines, int):
                raise ValueError(f"Escaneo {i}: n_lines debe ser entero ({s.n_lines!r}).")
            if s.n_lines < 0:
                raise ValueError(f"Escaneo {i}: n_lines debe ser >= 0 ({s.n_lines}).")
        if s.ink_coverage is not None:
            if isinstance(s.ink_coverage, bool) or not _is_finite(s.ink_coverage) \
                    or not (0.0 <= s.ink_coverage <= 1.0):
                raise ValueError(f"Escaneo {i}: ink_coverage fuera de [0,1] ({s.ink_coverage!r}).")
        if s.width_px is not None:
            if isinstance(s.width_px, bool) or not isinstance(s.width_px, int):
                raise ValueError(f"Escaneo {i}: width_px debe ser entero ({s.width_px!r}).")
            if s.width_px <= 0:
                raise ValueError(f"Escaneo {i}: width_px debe ser > 0 ({s.width_px}).")
        if s.height_px is not None:
            if isinstance(s.height_px, bool) or not isinstance(s.height_px, int):
                raise ValueError(f"Escaneo {i}: height_px debe ser entero ({s.height_px!r}).")
            if s.height_px <= 0:
                raise ValueError(f"Escaneo {i}: height_px debe ser > 0 ({s.height_px}).")
        if s.dpi is not None:
            if isinstance(s.dpi, bool) or not _is_finite(s.dpi) or s.dpi <= 0:
                raise ValueError(f"Escaneo {i}: dpi inválido ({s.dpi!r}).")


# --------------------------------------------------------------------------
# Inferencia de formato de página
# --------------------------------------------------------------------------
def _infer_page_one(s: ScanSample,
                    letter_mm: Tuple[float, float],
                    a4_mm: Tuple[float, float],
                    aspect_tol: float) -> Tuple[Optional[str], Optional[Tuple[float, float]]]:
    if s.width_px is None or s.height_px is None:
        return None, None
    w, h = s.width_px, s.height_px
    if w <= 0 or h <= 0:
        return None, None
    if h < w:
        w, h = h, w

    if s.dpi is not None and s.dpi > 0:
        w_mm = w * 25.4 / s.dpi
        h_mm = h * 25.4 / s.dpi
        d_letter = math.hypot(w_mm - letter_mm[0], h_mm - letter_mm[1])
        d_a4 = math.hypot(w_mm - a4_mm[0], h_mm - a4_mm[1])
        if d_a4 < d_letter and (d_a4 / a4_mm[1]) < 0.05:
            return "a4", (w_mm, h_mm)
        if (d_letter / letter_mm[1]) < 0.05:
            return "letter", (w_mm, h_mm)
        # dpi no concluyente: caer a relación de aspecto

    ar = h / w
    ar_a4 = a4_mm[1] / a4_mm[0]
    if abs(ar - ar_a4) / ar_a4 <= aspect_tol:
        return "a4", None
    return "letter", None


def _infer_page(samples: List[ScanSample],
                letter_mm, a4_mm, aspect_tol):
    formats: List[str] = []
    for s in samples:
        f, _ = _infer_page_one(s, letter_mm, a4_mm, aspect_tol)
        if f is not None:
            formats.append(f)
    if not formats:
        return "letter", letter_mm[0], letter_mm[1]
    n_a4 = formats.count("a4")
    n_letter = formats.count("letter")
    if n_a4 > n_letter:
        return "a4", a4_mm[0], a4_mm[1]
    return "letter", letter_mm[0], letter_mm[1]


# --------------------------------------------------------------------------
# Agregación por grupo (main / sparse)
# --------------------------------------------------------------------------
def _aggregate_group(name: str,
                     samples: List[ScanSample],
                     indices: List[int],
                     marks: List[ScanMark],
                     cap: float, eps: float, mad_th: float) -> GroupResult:
    if not indices:
        return GroupResult(nombre=name, n_scans=0, n_used=0, n_excluded=0)

    # --- Inclinación (excluir en_tope antes de agregar) ---
    # Tope simétrico: |v| >= cap - eps. El motivo indica el extremo.
    inc_vals: List[float] = []
    inc_pos: List[int] = []
    en_tope_pos = set()
    for pos, i in enumerate(indices):
        v = samples[i].inclination_deg
        if v is None:
            continue
        if abs(v) >= cap - eps:
            en_tope_pos.add(pos)
            marks[i].en_tope = True
            reason = "inclinacion_en_tope_neg" if v < 0 else "inclinacion_en_tope_pos"
            marks[i].motivo_exclusion = _add_reason(
                marks[i].motivo_exclusion, reason
            )
            continue
        inc_vals.append(v)
        inc_pos.append(pos)

    if inc_vals:
        inc_agg, kept_l, excl_l = _robust_aggregate(inc_vals, mad_th)
        inc_kept_pos = {inc_pos[k] for k in kept_l}
        inc_excl_pos = {inc_pos[k] for k in excl_l}
        for k in excl_l:
            i = indices[inc_pos[k]]
            marks[i].atipico = True
            marks[i].motivo_exclusion = _add_reason(
                marks[i].motivo_exclusion, "inclinacion_atipica"
            )
    else:
        inc_agg, inc_kept_pos, inc_excl_pos = None, set(), set()

    # --- Separación de renglones (no se excluye por tope de inclinación) ---
    sp_vals: List[float] = []
    sp_pos: List[int] = []
    for pos, i in enumerate(indices):
        v = samples[i].line_spacing
        if v is None:
            continue
        sp_vals.append(v)
        sp_pos.append(pos)

    if sp_vals:
        sp_agg, kept_l, excl_l = _robust_aggregate(sp_vals, mad_th)
        sp_kept_pos = {sp_pos[k] for k in kept_l}
        sp_excl_pos = {sp_pos[k] for k in excl_l}
        for k in excl_l:
            i = indices[sp_pos[k]]
            marks[i].atipico = True
            marks[i].motivo_exclusion = _add_reason(
                marks[i].motivo_exclusion, "separacion_atipica"
            )
    else:
        sp_agg, sp_kept_pos, sp_excl_pos = None, set(), set()

    used_pos = inc_kept_pos | sp_kept_pos
    n_used = len(used_pos)
    n_excl = len(indices) - n_used

    for pos, i in enumerate(indices):
        if pos not in used_pos and marks[i].motivo_exclusion is None:
            marks[i].motivo_exclusion = "sin_mediciones"

    warnings: List[str] = []
    if inc_agg is None:
        if en_tope_pos and not inc_vals:
            warnings.append(
                f"[{name}] Todas las inclinaciones disponibles están en el "
                f"tope (±{cap}°); inclinación = None (no se reporta el tope)."
            )
        elif indices:
            warnings.append(f"[{name}] Sin inclinaciones utilizables.")
    if sp_agg is None and indices:
        warnings.append(f"[{name}] Sin separaciones de renglón utilizables.")

    return GroupResult(
        nombre=name,
        n_scans=len(indices),
        n_used=n_used,
        n_excluded=n_excl,
        inclination_deg=inc_agg,
        line_spacing=sp_agg,
        n_en_tope=len(en_tope_pos),
        n_atipicos=len(inc_excl_pos | sp_excl_pos),
        warnings=warnings,
    )


# --------------------------------------------------------------------------
# Punto de entrada público
# --------------------------------------------------------------------------
def aggregate_profile(
    samples,
    *,
    inclination_cap_deg: float = INCLINATION_CAP_DEG,
    inclination_cap_eps: float = INCLINATION_CAP_EPS,
    mad_threshold: float = MAD_THRESHOLD,
    sparse_min_lines: int = SPARSE_MIN_LINES,
    sparse_min_coverage: float = SPARSE_MIN_COVERAGE,
    letter_mm: Tuple[float, float] = PAGE_LETTER,
    a4_mm: Tuple[float, float] = PAGE_A4,
    aspect_tol: float = ASPECT_TOL,
) -> ProfileResult:
    """Agrega un perfil robusto a partir de escaneos.

    Ver docstring del módulo para decisiones de diseño.
    """
    # PUNTO DE ADAPTACIÓN: este es el único contrato público a conectar.
    # Reemplazar la media simple por esta función y el A4 fijo por
    # result.page_format / result.page_width_mm / result.page_height_mm.
    if samples is None:
        raise ValueError("aggregate_profile: samples es None.")
    samples = list(samples)
    if not samples:
        raise ValueError("aggregate_profile: lista de escaneos vacía.")
    _validate(samples)

    n = len(samples)
    marks = [ScanMark(index=i, label=samples[i].label) for i in range(n)]

    # Clasificación dispersa / principal
    main_idx: List[int] = []
    sparse_idx: List[int] = []
    for i, s in enumerate(samples):
        is_sparse = False
        if s.n_lines is not None and s.n_lines < sparse_min_lines:
            is_sparse = True
        if s.ink_coverage is not None and s.ink_coverage < sparse_min_coverage:
            is_sparse = True
        if is_sparse:
            sparse_idx.append(i)
            marks[i].dispersa = True
        else:
            main_idx.append(i)

    page_format, page_w_mm, page_h_mm = _infer_page(
        samples, letter_mm, a4_mm, aspect_tol
    )

    main_group = _aggregate_group(
        "main", samples, main_idx, marks,
        inclination_cap_deg, inclination_cap_eps, mad_threshold,
    )
    sparse_group = _aggregate_group(
        "sparse", samples, sparse_idx, marks,
        inclination_cap_deg, inclination_cap_eps, mad_threshold,
    )

    return ProfileResult(
        main=main_group,
        sparse=sparse_group,
        marks=marks,
        page_format=page_format,
        page_width_mm=page_w_mm,
        page_height_mm=page_h_mm,
        total_scans=n,
        warnings=[],
    )