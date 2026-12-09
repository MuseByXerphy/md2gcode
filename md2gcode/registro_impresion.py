"""md2gcode/registro_impresion.py — Registro 1:1 escáner-impresora (Ronda 2, Tarea B).

Módulo independiente. NO conoce Markdown, glifos ni ecuaciones. Transforma
coordenadas del escaneo (mm físicos de la hoja) en coordenadas de impresión
(mm físicos del PDF), y valida el área imprimible.

Transformación afín:
    [x_pdf]   [kx  -ky·sinθ] [x_mm]   [Δx0]
    [y_pdf] = [ky·sinθ  ky ] [y_mm] + [Δy0]

En la práctica se usa una afín 2D general (a, b, c, d, e, f):
    x_pdf = a·x_mm + b·y_mm + e
    y_pdf = c·x_mm + d·y_mm + f

Calibración en 3 pasos (documentada en el README-reglado.md):
  1) imprimir a 100 % una hoja de prueba con 4 cruces a 15 mm de cada borde
     y reglas de 100 mm en X e Y;
  2) escanear la hoja a 300 dpi contra los topes del cristal;
  3) medir las cruces, calcular escala y traslación por separado (primero
     tamaño, después posición), aplicar la corrección afín inversa al
     exportar, y guardar el perfil. Repetir en 3 hojas y usar la mediana.
  Mínimo 6 puntos de calibración + puntos de control que NO participan.

Tolerancias honestas (declaradas en el perfil, no prometidas):
  - escáner plano: ±0.1 mm apoyando contra el mismo tope;
  - alimentador: ±0.5–1.2 mm en X, ±0.8–1.5 mm en Y, rotación ≤0.3°.
El perfil reporta el error máximo medido en los puntos de control.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union


# ── errores ──────────────────────────────────────────────────────────────────

class RegistroError(ValueError):
    """Error de configuración o de calibración del registro."""


class RegistroArchivoError(RegistroError):
    """Error al leer/escribir registro_impresion.json."""


# ── transformación afín ──────────────────────────────────────────────────────

@dataclass(frozen=True)
class TransformacionAfin:
    """Afín 2D: (x', y') = M·(x, y) + t.

    M = [[a, b], [c, d]], t = (e, f). Incluye escala, rotación, cizalla y
    traslación. La calibración resuelve M y t por mínimos cuadrados a partir
    de ≥3 puntos no colineales (el encargo pide ≥6 para robustez).
    """
    a: float = 1.0
    b: float = 0.0
    c: float = 0.0
    d: float = 1.0
    e: float = 0.0
    f: float = 0.0

    def aplicar(self, x: float, y: float) -> Tuple[float, float]:
        return (self.a * x + self.b * y + self.e,
                self.c * x + self.d * y + self.f)

    def componer(self, otra: "TransformacionAfin") -> "TransformacionAfin":
        """self ∘ otra (aplica otra primero, luego self)."""
        a = self.a * otra.a + self.b * otra.c
        b = self.a * otra.b + self.b * otra.d
        c = self.c * otra.a + self.d * otra.c
        d = self.c * otra.b + self.d * otra.d
        e = self.a * otra.e + self.b * otra.f + self.e
        f = self.c * otra.e + self.d * otra.f + self.f
        return TransformacionAfin(a, b, c, d, e, f)

    def inversa(self) -> "TransformacionAfin":
        det = self.a * self.d - self.b * self.c
        if abs(det) < 1e-12:
            raise RegistroError("Transformación no invertible (det ≈ 0).")
        ia = self.d / det
        ib = -self.b / det
        ic = -self.c / det
        id_ = self.a / det
        ie = -(ia * self.e + ib * self.f)
        if_ = -(ic * self.e + id_ * self.f)
        return TransformacionAfin(ia, ib, ic, id_, ie, if_)

    def escala_xy(self) -> Tuple[float, float]:
        sx = math.hypot(self.a, self.c)
        sy = math.hypot(self.b, self.d)
        return (sx, sy)

    def rotacion_deg(self) -> float:
        return math.degrees(math.atan2(self.c, self.a))

    def a_dict(self) -> Dict[str, float]:
        return {"a": self.a, "b": self.b, "c": self.c,
                "d": self.d, "e": self.e, "f": self.f}

    @classmethod
    def desde_dict(cls, d: Dict[str, Any]) -> "TransformacionAfin":
        return cls(a=float(d["a"]), b=float(d["b"]), c=float(d["c"]),
                   d=float(d["d"]), e=float(d["e"]), f=float(d["f"]))


def _resolver_afin(puntos_mm: List[Tuple[float, float]],
                   puntos_pdf: List[Tuple[float, float]]) -> TransformacionAfin:
    """Mínimos cuadrados para x_pdf = a·x + b·y + e, y_pdf = c·x + d·y + f.

    Con ≥3 puntos no colineales, resuelve las 6 incógnitas. Sin numpy: se
    resuelve el sistema normal 3×3 con eliminación gaussiana.
    """
    if len(puntos_mm) != len(puntos_pdf) or len(puntos_mm) < 3:
        raise RegistroError("Se necesitan ≥3 puntos de calibración emparejados.")
    # Resolver para x_pdf: A·[a,b,e]^T = px
    A = [[x, y, 1.0] for (x, y) in puntos_mm]
    px = [p[0] for p in puntos_pdf]
    py = [p[1] for p in puntos_pdf]
    coef_x = _mincuadrados_3(A, px)
    coef_y = _mincuadrados_3(A, py)
    a, b, e = coef_x
    c, d, f = coef_y
    return TransformacionAfin(a, b, c, d, e, f)


def _mincuadrados_3(A: List[List[float]], v: List[float]) -> Tuple[float, float, float]:
    """Resuelve A·[a,b,e]^T = v por ecuaciones normales (3×3) y Gauss."""
    n = 3
    AtA = [[sum(A[k][i] * A[k][j] for k in range(len(A))) for j in range(n)]
           for i in range(n)]
    Atv = [sum(A[k][i] * v[k] for k in range(len(A))) for i in range(n)]
    # Gauss con pivoteo parcial
    M = [AtA[i][:] + [Atv[i]] for i in range(n)]
    for col in range(n):
        piv = max(range(col, n), key=lambda r: abs(M[r][col]))
        if abs(M[piv][col]) < 1e-12:
            raise RegistroError("Puntos de calibración degenerados (colineales).")
        M[col], M[piv] = M[piv], M[col]
        for r in range(col + 1, n):
            factor = M[r][col] / M[col][col]
            for c in range(col, n + 1):
                M[r][c] -= factor * M[col][c]
    x = [0.0] * n
    for i in range(n - 1, -1, -1):
        s = M[i][n] - sum(M[i][j] * x[j] for j in range(i + 1, n))
        x[i] = s / M[i][i]
    return (x[0], x[1], x[2])


# ── área imprimible ──────────────────────────────────────────────────────────

@dataclass(frozen=True)
class AreaImprimible:
    """Rectángulo (mm) del área imprimible dentro de la hoja física.

    Se distingue:
      - hoja física: (0,0)..(ancho_hoja_mm, alto_hoja_mm);
      - área escaneada: lo que cubre el escaneo (puede ser toda la hoja);
      - área imprimible: lo que la impresora puede entintar (típicamente
        3–5 mm de margen; hasta 12–15 mm en el borde inferior de algunas
        inyecciones). Los puntos fuera se marcan inválidos, no se desplazan.
    """
    x0: float = 0.0
    y0: float = 0.0
    x1: float = 215.9
    y1: float = 279.4

    def contiene(self, x: float, y: float, tol: float = 0.0) -> bool:
        return (self.x0 - tol <= x <= self.x1 + tol
                and self.y0 - tol <= y <= self.y1 + tol)

    def a_dict(self) -> Dict[str, float]:
        return {"x0": self.x0, "y0": self.y0, "x1": self.x1, "y1": self.y1}

    @classmethod
    def desde_dict(cls, d: Dict[str, Any]) -> "AreaImprimible":
        return cls(float(d["x0"]), float(d["y0"]), float(d["x1"]), float(d["y1"]))


# ── perfil ───────────────────────────────────────────────────────────────────

@dataclass
class PerfilRegistro:
    """Perfil de registro escáner-impresora. Independiente de la plantilla.

    Campos:
      - transformacion: afín escaneo→impresión (la corrección se aplica al
        exportar, ver `aplicar`).
      - area_imprimible: rectángulo imprimible dentro de la hoja física.
      - dispositivo, alimentador, orientacion, fecha_calibracion: metadatos.
      - tolerancia_mm: tolerancia declarada (según escáner/alimentador).
      - error_max_control_mm: error máximo medido en puntos de control que
        NO participaron en el cálculo (honestidad, no promesa).
    """
    transformacion: TransformacionAfin
    area_imprimible: AreaImprimible
    dispositivo: str = ""
    alimentador: str = "plano"        # "plano" | "alimentador"
    orientacion: str = "portrait"
    fecha_calibracion: str = ""
    tolerancia_mm: float = 0.1
    error_max_control_mm: Optional[float] = None
    puntos_calibracion_mm: List[Tuple[float, float]] = field(default_factory=list)
    puntos_pdf_mm: List[Tuple[float, float]] = field(default_factory=list)

    def transformar(self, x_mm: float, y_mm: float) -> Tuple[float, float]:
        return self.transformacion.aplicar(x_mm, y_mm)

    def validar(self, x_mm: float, y_mm: float) -> Tuple[bool, str]:
        """¿Es imprimible el punto (en coordenadas de impresión)?"""
        xp, yp = self.transformar(x_mm, y_mm)
        if not self.area_imprimible.contiene(xp, yp):
            return (False, f"punto ({xp:.2f}, {yp:.2f}) mm fuera del área imprimible")
        return (True, "")

    def a_dict(self) -> Dict[str, Any]:
        return {
            "version": 1,
            "unidades": "mm",
            "transformacion": self.transformacion.a_dict(),
            "area_imprimible": self.area_imprimible.a_dict(),
            "dispositivo": self.dispositivo,
            "alimentador": self.alimentador,
            "orientacion": self.orientacion,
            "fecha_calibracion": self.fecha_calibracion,
            "tolerancia_mm": float(self.tolerancia_mm),
            "error_max_control_mm": (None if self.error_max_control_mm is None
                                     else float(self.error_max_control_mm)),
            "puntos_calibracion_mm": [list(p) for p in self.puntos_calibracion_mm],
            "puntos_pdf_mm": [list(p) for p in self.puntos_pdf_mm],
        }

    @classmethod
    def desde_dict(cls, d: Dict[str, Any]) -> "PerfilRegistro":
        return cls(
            transformacion=TransformacionAfin.desde_dict(d["transformacion"]),
            area_imprimible=AreaImprimible.desde_dict(d["area_imprimible"]),
            dispositivo=str(d.get("dispositivo", "")),
            alimentador=str(d.get("alimentador", "plano")),
            orientacion=str(d.get("orientacion", "portrait")),
            fecha_calibracion=str(d.get("fecha_calibracion", "")),
            tolerancia_mm=float(d.get("tolerancia_mm", 0.1)),
            error_max_control_mm=(None if d.get("error_max_control_mm") is None
                                  else float(d["error_max_control_mm"])),
            puntos_calibracion_mm=[tuple(p) for p in d.get("puntos_calibracion_mm", [])],
            puntos_pdf_mm=[tuple(p) for p in d.get("puntos_pdf_mm", [])],
        )


# ── calibración ──────────────────────────────────────────────────────────────

def calibrar(puntos_mm: List[Tuple[float, float]],
             puntos_pdf: List[Tuple[float, float]],
             puntos_control_mm: Optional[List[Tuple[float, float]]] = None,
             puntos_control_pdf: Optional[List[Tuple[float, float]]] = None,
             area_imprimible: Optional[AreaImprimible] = None,
             dispositivo: str = "",
             alimentador: str = "plano",
             orientacion: str = "portrait",
             fecha_calibracion: str = "",
             tolerancia_mm: Optional[float] = None) -> PerfilRegistro:
    """Calibra el registro con ≥6 puntos de calibración (mínimo 3 no
    colineales) y evalúa puntos de control que NO participan."""
    if len(puntos_mm) < 3:
        raise RegistroError("Mínimo 3 puntos no colineales; el encargo pide ≥6.")
    t = _resolver_afin(puntos_mm, puntos_pdf)
    if tolerancia_mm is None:
        tolerancia_mm = 0.1 if alimentador == "plano" else 1.2
    error_max: Optional[float] = None
    if puntos_control_mm and puntos_control_pdf:
        errs: List[float] = []
        for (xm, ym), (xp, yp) in zip(puntos_control_mm, puntos_control_pdf):
            ex, ey = t.aplicar(xm, ym)
            errs.append(math.hypot(ex - xp, ey - yp))
        if errs:
            error_max = max(errs)
    if area_imprimible is None:
        area_imprimible = AreaImprimible()
    return PerfilRegistro(
        transformacion=t, area_imprimible=area_imprimible,
        dispositivo=dispositivo, alimentador=alimentador,
        orientacion=orientacion, fecha_calibracion=fecha_calibracion,
        tolerancia_mm=float(tolerancia_mm), error_max_control_mm=error_max,
        puntos_calibracion_mm=list(puntos_mm),
        puntos_pdf_mm=list(puntos_pdf),
    )


# ── guardar / cargar ─────────────────────────────────────────────────────────

def guardar_perfil(perfil: PerfilRegistro, ruta: Union[str, Path]) -> Path:
    p = Path(ruta)
    if p.parent and not p.parent.exists():
        raise RegistroArchivoError(f"El directorio destino no existe: {p.parent}")
    try:
        p.write_text(json.dumps(perfil.a_dict(), ensure_ascii=False, indent=2) + "\n",
                     encoding="utf-8")
    except OSError as exc:
        raise RegistroArchivoError(f"No se pudo escribir {p}: {exc}") from exc
    return p


def cargar_perfil(ruta: Union[str, Path]) -> PerfilRegistro:
    p = Path(ruta)
    if not p.is_file():
        raise RegistroArchivoError(f"No existe el perfil de registro: {p}")
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RegistroArchivoError(f"No se pudo leer {p}: {exc}") from exc
    if not isinstance(data, dict):
        raise RegistroArchivoError(f"El perfil de {p} debe ser un objeto JSON.")
    try:
        return PerfilRegistro.desde_dict(data)
    except (KeyError, ValueError) as exc:
        raise RegistroArchivoError(f"Perfil de registro inválido en {p}: {exc}") from exc


# ── transformación de segmentos (para exportar) ─────────────────────────────

def transformar_segmentos(segs, perfil: PerfilRegistro,
                          clamp_area: bool = False):
    """Aplica el perfil a una lista de Segment (mm de escaneo → mm de PDF).

    Con clamp_area=False (por defecto), los puntos fuera del área imprimible
    NO se desplazan: se quedan donde caen (el llamador decide avisar).
    Con clamp_area=True se recortan al rectángulo imprimible (solo para
    diagnósticos; rompe el registro 1:1).
    """
    t = perfil.transformacion
    if (t.a, t.b, t.c, t.d, t.e, t.f) == (1.0, 0.0, 0.0, 1.0, 0.0, 0.0):
        # No reconstruir ni recalcular coordenadas: permite que un perfil
        # identidad deje intacta la geometría y la serialización del PDF.
        return list(segs)

    from .model import Segment as _Segment
    out = []
    for s in segs:
        pts = []
        for x, y in s.pts:
            xp, yp = perfil.transformar(x, y)
            if clamp_area:
                a = perfil.area_imprimible
                xp = max(a.x0, min(a.x1, xp))
                yp = max(a.y0, min(a.y1, yp))
            pts.append((xp, yp))
        if len(pts) >= 2:
            out.append(_Segment(pts))
    return out