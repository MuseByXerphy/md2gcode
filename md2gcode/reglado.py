"""md2gcode/reglado.py — Configuración de reglado (renglones de la libreta).

Responsabilidad única: convertir una posición LÓGICA de renglón (n) en una
coordenada Y física (mm) sobre la hoja, y construir esa configuración desde
un archivo de calibración JSON versionado.

NO conoce Markdown, fotografías, glifos, fuentes, LaTeX, PDF ni G-code.
Solo stdlib.

Sistema de coordenadas (idéntico al resto del proyecto: config.CY0/CY1,
origen abajo-izquierda, Y crece hacia arriba):
  - `primer_renglon_mm` es la Y física del renglón 0: el renglón MÁS ALTO
    de la hoja donde se escribe (el que devuelve el detector), medida
    desde el borde inferior de la hoja.
  - `paso_mm` es la separación vertical entre renglones consecutivos.
  - Se escribe de arriba abajo: Y(n) = primer_renglon_mm - n * paso_mm
  - Y(n) debe quedar dentro de [0, alto_hoja_mm]; si no, se rechaza.

Tipos:
  - tipo_hoja: "cuadriculada" | "doble_raya" | "raya_simple"
  - tipo_papel: "blanco" | "verde_contabilidad"
  Ambos son independientes: el papel verde de contabilidad puede tener
  reglado simple o doble raya (el tipo de hoja describe la geometría; el
  tipo de papel describe el color/contraste).

`reglado.json` (v1, unidades mm) — estructura mínima:
{
  "version": 1,
  "unidades": "mm",
  "tipo_hoja": "raya_simple",
  "tipo_papel": "blanco",
  "paso_mm": 7.0,
  "primer_renglon_mm": 30.0,
  "alto_hoja_mm": 260.0,
  "ancho_hoja_mm": 200.0,
  "separacion_par_mm": null,      // solo doble_raya; null si no aplica
  "confianza": null,              // 0..1 o null si la puso un humano
  "origen": "manual"              // "manual" | "detector"
}
La validación es estricta: versión soportada, unidades "mm", valores
positivos y coherentes, renglón dentro de la hoja y, para doble_raya,
separacion_par_mm > 0 y < paso_mm.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, Optional, Tuple, Union


# ── constantes de dominio ────────────────────────────────────────────────────

VERSION_SOPORTADA: int = 1
UNIDADES_SOPORTADAS: Tuple[str, ...] = ("mm",)

TIPOS_HOJA: Tuple[str, ...] = ("cuadriculada", "doble_raya", "raya_simple")
TIPOS_PAPEL: Tuple[str, ...] = ("blanco", "verde_contabilidad")
ORIGENES: Tuple[str, ...] = ("manual", "detector")

# Tolerancias de validación (mm). No son parámetros de dibujo: solo evitan
# aceptar calibraciones absurdas por error de tecleo o de detección.
PASO_MIN_MM: float = 1.0
PASO_MAX_MM: float = 100.0
PRIMER_RENGLON_MIN_MM: float = 0.0
CONFIANZA_MIN: float = 0.0
CONFIANZA_MAX: float = 1.0


# ── errores ──────────────────────────────────────────────────────────────────

class RegladoError(ValueError):
    """Error de configuración de reglado (valor inválido o incoherente)."""


class RegladoArchivoError(RegladoError):
    """Error al leer o interpretar el archivo reglado.json."""


# ── configuración ────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ConfigReglado:
    """Configuración inmutable de reglado.

    Atributos
    ---------
    paso_mm : float
        Separación vertical entre renglones consecutivos (> 0).
    primer_renglon_mm : float
        Y física del renglón 0 (línea base de la primera línea de escritura),
        medida desde el borde inferior de la hoja.
    tipo_hoja : str
        "cuadriculada" | "doble_raya" | "raya_simple".
    tipo_papel : str
        "blanco" | "verde_contabilidad".
    alto_hoja_mm : float
        Alto físico de la hoja (mm). Debe ser > primer_renglon_mm.
    ancho_hoja_mm : float
        Ancho físico de la hoja (mm). Solo se valida > 0; no interviene en Y.
    separacion_par_mm : float | None
        Solo doble_raya: separación interna de cada pareja de líneas
        (0 < separacion_par_mm < paso_mm). None en los demás tipos.
    confianza : float | None
        Confianza 0..1 del detector, o None si la calibración es manual.
    origen : str
        "manual" | "detector".
    """

    paso_mm: float
    primer_renglon_mm: float
    tipo_hoja: str
    tipo_papel: str
    alto_hoja_mm: float
    ancho_hoja_mm: float
    separacion_par_mm: Optional[float] = None
    confianza: Optional[float] = None
    origen: str = "manual"

    # ── validación ───────────────────────────────────────────────────────────

    def __post_init__(self) -> None:
        # Tipos y valores finitos
        for nombre, valor in (
            ("paso_mm", self.paso_mm),
            ("primer_renglon_mm", self.primer_renglon_mm),
            ("alto_hoja_mm", self.alto_hoja_mm),
            ("ancho_hoja_mm", self.ancho_hoja_mm),
        ):
            if not isinstance(valor, (int, float)) or isinstance(valor, bool):
                raise RegladoError(f"{nombre} debe ser numérico (recibido {valor!r}).")
            if not math.isfinite(float(valor)):
                raise RegladoError(f"{nombre} debe ser finito (recibido {valor!r}).")

        if self.tipo_hoja not in TIPOS_HOJA:
            raise RegladoError(
                f"tipo_hoja inválido: {self.tipo_hoja!r} "
                f"(válidos: {', '.join(TIPOS_HOJA)})."
            )
        if self.tipo_papel not in TIPOS_PAPEL:
            raise RegladoError(
                f"tipo_papel inválido: {self.tipo_papel!r} "
                f"(válidos: {', '.join(TIPOS_PAPEL)})."
            )
        if self.origen not in ORIGENES:
            raise RegladoError(
                f"origen inválido: {self.origen!r} (válidos: {', '.join(ORIGENES)})."
            )

        if not (PASO_MIN_MM <= float(self.paso_mm) <= PASO_MAX_MM):
            raise RegladoError(
                f"paso_mm fuera de rango razonable "
                f"[{PASO_MIN_MM}, {PASO_MAX_MM}] mm: {self.paso_mm!r}."
            )
        if float(self.alto_hoja_mm) <= 0:
            raise RegladoError(f"alto_hoja_mm debe ser > 0: {self.alto_hoja_mm!r}.")
        if float(self.ancho_hoja_mm) <= 0:
            raise RegladoError(f"ancho_hoja_mm debe ser > 0: {self.ancho_hoja_mm!r}.")
        if not (PRIMER_RENGLON_MIN_MM <= float(self.primer_renglon_mm) <= float(self.alto_hoja_mm)):
            raise RegladoError(
                f"primer_renglon_mm debe estar dentro de la hoja "
                f"[0, {self.alto_hoja_mm}] mm: {self.primer_renglon_mm!r}."
            )

        if self.confianza is not None:
            c = self.confianza
            if not isinstance(c, (int, float)) or isinstance(c, bool) or not math.isfinite(float(c)):
                raise RegladoError(f"confianza debe ser numérica o None (recibido {c!r}).")
            if not (CONFIANZA_MIN <= float(c) <= CONFIANZA_MAX):
                raise RegladoError(
                    f"confianza fuera de [0, 1]: {c!r}."
                )

        if self.tipo_hoja == "doble_raya":
            if self.separacion_par_mm is None:
                raise RegladoError(
                    "tipo_hoja='doble_raya' exige separacion_par_mm (> 0 y < paso_mm)."
                )
            s = self.separacion_par_mm
            if not isinstance(s, (int, float)) or isinstance(s, bool) or not math.isfinite(float(s)):
                raise RegladoError(
                    f"separacion_par_mm debe ser numérica (recibido {s!r})."
                )
            if not (0.0 < float(s) < float(self.paso_mm)):
                raise RegladoError(
                    f"separacion_par_mm debe cumplir 0 < s < paso_mm "
                    f"({s!r} vs paso {self.paso_mm!r})."
                )
        else:
            if self.separacion_par_mm is not None:
                raise RegladoError(
                    f"separacion_par_mm solo aplica a tipo_hoja='doble_raya'; "
                    f"para {self.tipo_hoja!r} debe ser None."
                )

    # ── consultas de geometría ───────────────────────────────────────────────

    def y_renglon(self, n: int) -> float:
        """Y física (mm desde el borde inferior) del renglón n.

        n=0 es el primer renglón, el más alto (primer_renglon_mm); los
        siguientes bajan un paso cada uno. n debe ser >= 0. Lanza
        RegladoError si n es negativo o si el renglón cae fuera de la hoja
        (por debajo de su borde inferior).
        """
        if not isinstance(n, int) or isinstance(n, bool):
            raise RegladoError(f"n debe ser entero (recibido {n!r}).")
        if n < 0:
            raise RegladoError(f"n debe ser >= 0 (recibido {n!r}).")
        y = float(self.primer_renglon_mm) - n * float(self.paso_mm)
        if y < PRIMER_RENGLON_MIN_MM - 1e-9:
            raise RegladoError(
                f"renglón {n} cae fuera de la hoja: Y={y:.3f} mm < "
                f"{PRIMER_RENGLON_MIN_MM} mm (borde inferior)."
            )
        return y

    def renglones_en_hoja(self) -> int:
        """Número de renglones que caben en la hoja (n = 0 .. N-1)."""
        if float(self.paso_mm) <= 0:
            return 0
        # Cuántos pasos caben desde primer_renglon_mm hasta el borde inferior.
        hueco = float(self.primer_renglon_mm) - PRIMER_RENGLON_MIN_MM
        if hueco < -1e-9:
            return 0
        return int(math.floor(hueco / float(self.paso_mm) + 1e-9)) + 1

    def y_linea_base_doble_raya(self, n: int) -> float:
        """Para doble_raya, la línea base de escritura es la línea INFERIOR
        de la pareja del renglón n. Para los demás tipos, equivale a
        y_renglon(n)."""
        if self.tipo_hoja != "doble_raya":
            return self.y_renglon(n)
        return self.y_renglon(n)  # la inferior es la de referencia por diseño

    # ── navegación de estado (sin mutar la configuración) ────────────────────

    def avanzar(self, n_actual: int) -> int:
        """Devuelve el índice del renglón siguiente (n_actual + 1)."""
        if not isinstance(n_actual, int) or isinstance(n_actual, bool) or n_actual < 0:
            raise RegladoError(f"n_actual inválido: {n_actual!r}.")
        return n_actual + 1


# ── cursor de reglado (estado mutable mínimo) ────────────────────────────────

class CursorReglado:
    """Estado de avance sobre una ConfigReglado: qué renglón toca ahora.

    Es un objeto pequeño y explícito para que layout.py no tenga que llevar
    el índice a mano ni duplicar la lógica de "reiniciar". No conoce el
    documento: solo avanza, reinicia y da la Y del renglón actual.
    """

    __slots__ = ("_cfg", "_n")

    def __init__(self, cfg: ConfigReglado):
        if not isinstance(cfg, ConfigReglado):
            raise RegladoError("CursorReglado exige una ConfigReglado.")
        self._cfg = cfg
        self._n = 0

    @property
    def config(self) -> ConfigReglado:
        return self._cfg

    @property
    def renglon_actual(self) -> int:
        return self._n

    def y_actual(self) -> float:
        """Y física del renglón actual."""
        return self._cfg.y_renglon(self._n)

    def avanzar(self) -> int:
        """Avanza un renglón y devuelve el nuevo índice."""
        self._n = self._cfg.avanzar(self._n)
        return self._n

    def reiniciar(self) -> None:
        """Vuelve al primer renglón (n=0)."""
        self._n = 0

    def ir_a(self, n: int) -> int:
        """Salta al renglón n (validado) y devuelve el índice."""
        # y_renglon valida n y que quepa en la hoja
        self._cfg.y_renglon(n)
        self._n = n
        return self._n


# ── construcción desde JSON ──────────────────────────────────────────────────

_CLAVES_OBLIGATORIAS: Tuple[str, ...] = (
    "version", "unidades", "tipo_hoja", "tipo_papel",
    "paso_mm", "primer_renglon_mm", "alto_hoja_mm", "ancho_hoja_mm",
)


def _leer_json(ruta: Union[str, Path]) -> Dict[str, Any]:
    p = Path(ruta)
    if not p.is_file():
        raise RegladoArchivoError(f"No existe el archivo de reglado: {p}")
    try:
        texto = p.read_text(encoding="utf-8")
    except OSError as exc:
        raise RegladoArchivoError(f"No se pudo leer {p}: {exc}") from exc
    try:
        data = json.loads(texto)
    except json.JSONDecodeError as exc:
        raise RegladoArchivoError(f"JSON inválido en {p}: {exc}") from exc
    if not isinstance(data, dict):
        raise RegladoArchivoError(f"El JSON de {p} debe ser un objeto (dict).")
    return data


def _num(data: Dict[str, Any], clave: str) -> float:
    if clave not in data:
        raise RegladoArchivoError(f"Falta la clave obligatoria {clave!r} en reglado.json.")
    v = data[clave]
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise RegladoArchivoError(f"{clave!r} debe ser numérico (recibido {v!r}).")
    return float(v)


def _texto(data: Dict[str, Any], clave: str) -> str:
    if clave not in data:
        raise RegladoArchivoError(f"Falta la clave obligatoria {clave!r} en reglado.json.")
    v = data[clave]
    if not isinstance(v, str):
        raise RegladoArchivoError(f"{clave!r} debe ser texto (recibido {v!r}).")
    return v


def config_desde_dict(data: Dict[str, Any]) -> ConfigReglado:
    """Construye y valida una ConfigReglado a partir de un dict ya parseado."""
    if not isinstance(data, dict):
        raise RegladoArchivoError("La configuración debe ser un objeto (dict).")

    faltan = [k for k in _CLAVES_OBLIGATORIAS if k not in data]
    if faltan:
        raise RegladoArchivoError(
            f"Faltan claves obligatorias en reglado.json: {', '.join(faltan)}."
        )

    version = data["version"]
    if not isinstance(version, int) or isinstance(version, bool):
        raise RegladoArchivoError(f"'version' debe ser entero (recibido {version!r}).")
    if version != VERSION_SOPORTADA:
        raise RegladoArchivoError(
            f"Versión de reglado.json no soportada: {version!r} "
            f"(soportada: {VERSION_SOPORTADA})."
        )

    unidades = _texto(data, "unidades")
    if unidades not in UNIDADES_SOPORTADAS:
        raise RegladoArchivoError(
            f"'unidades' no soportada: {unidades!r} "
            f"(soportadas: {', '.join(UNIDADES_SOPORTADAS)})."
        )

    tipo_hoja = _texto(data, "tipo_hoja")
    tipo_papel = _texto(data, "tipo_papel")
    paso_mm = _num(data, "paso_mm")
    primer_renglon_mm = _num(data, "primer_renglon_mm")
    alto_hoja_mm = _num(data, "alto_hoja_mm")
    ancho_hoja_mm = _num(data, "ancho_hoja_mm")

    separacion_par_mm: Optional[float]
    if data.get("separacion_par_mm") is None:
        separacion_par_mm = None
    else:
        separacion_par_mm = _num(data, "separacion_par_mm")

    confianza: Optional[float]
    if data.get("confianza") is None:
        confianza = None
    else:
        confianza = _num(data, "confianza")

    origen = data.get("origen", "manual")
    if not isinstance(origen, str):
        raise RegladoArchivoError(f"'origen' debe ser texto (recibido {origen!r}).")

    try:
        return ConfigReglado(
            paso_mm=paso_mm,
            primer_renglon_mm=primer_renglon_mm,
            tipo_hoja=tipo_hoja,
            tipo_papel=tipo_papel,
            alto_hoja_mm=alto_hoja_mm,
            ancho_hoja_mm=ancho_hoja_mm,
            separacion_par_mm=separacion_par_mm,
            confianza=confianza,
            origen=origen,
        )
    except RegladoError as exc:
        # Se reetiqueta como error de archivo para que el llamador sepa que
        # el problema vino de reglado.json (contexto útil en la CLI).
        raise RegladoArchivoError(f"reglado.json inválido: {exc}") from exc


def cargar_config(ruta: Union[str, Path]) -> ConfigReglado:
    """Carga y valida reglado.json. Lanza RegladoArchivoError si falla."""
    return config_desde_dict(_leer_json(ruta))


def config_a_dict(cfg: ConfigReglado) -> Dict[str, Any]:
    """Serializa una ConfigReglado al formato de reglado.json (v1)."""
    if not isinstance(cfg, ConfigReglado):
        raise RegladoError("config_a_dict exige una ConfigReglado.")
    return {
        "version": VERSION_SOPORTADA,
        "unidades": "mm",
        "tipo_hoja": cfg.tipo_hoja,
        "tipo_papel": cfg.tipo_papel,
        "paso_mm": float(cfg.paso_mm),
        "primer_renglon_mm": float(cfg.primer_renglon_mm),
        "alto_hoja_mm": float(cfg.alto_hoja_mm),
        "ancho_hoja_mm": float(cfg.ancho_hoja_mm),
        "separacion_par_mm": (None if cfg.separacion_par_mm is None
                              else float(cfg.separacion_par_mm)),
        "confianza": (None if cfg.confianza is None else float(cfg.confianza)),
        "origen": cfg.origen,
    }


def guardar_config(cfg: ConfigReglado, ruta: Union[str, Path]) -> Path:
    """Escribe reglado.json (v1) y devuelve la ruta. No crea directorios."""
    p = Path(ruta)
    if p.parent and not p.parent.exists():
        raise RegladoArchivoError(
            f"El directorio destino no existe: {p.parent}"
        )
    data = config_a_dict(cfg)
    try:
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                     encoding="utf-8")
    except OSError as exc:
        raise RegladoArchivoError(f"No se pudo escribir {p}: {exc}") from exc
    return p


# ── utilidades de conveniencia (sin efectos globales) ───────────────────────

def config_por_defecto(
    alto_hoja_mm: float = 260.0,
    ancho_hoja_mm: float = 200.0,
) -> ConfigReglado:
    """Configuración neutra de raya simple sobre papel blanco.

    No es una calibración real: es un punto de partida explícito para que
    quien no tenga reglado.json pueda construir una a mano. El llamador
    sigue siendo responsable de fijar paso y primer renglón correctos.
    """
    return ConfigReglado(
        paso_mm=7.0,
        primer_renglon_mm=30.0,
        tipo_hoja="raya_simple",
        tipo_papel="blanco",
        alto_hoja_mm=float(alto_hoja_mm),
        ancho_hoja_mm=float(ancho_hoja_mm),
        separacion_par_mm=None,
        confianza=None,
        origen="manual",
    )


def con_tipo_hoja(cfg: ConfigReglado, tipo_hoja: str) -> ConfigReglado:
    """Devuelve una copia con otro tipo_hoja (útil para forzar la
    clasificación desde la CLI). Si el nuevo tipo es doble_raya y no había
    separacion_par_mm, se rechaza: no se inventa el dato."""
    if tipo_hoja not in TIPOS_HOJA:
        raise RegladoError(
            f"tipo_hoja inválido: {tipo_hoja!r} (válidos: {', '.join(TIPOS_HOJA)})."
        )
    if tipo_hoja == "doble_raya" and cfg.separacion_par_mm is None:
        raise RegladoError(
            "No se puede forzar tipo_hoja='doble_raya' sin separacion_par_mm."
        )
    if tipo_hoja != "doble_raya" and cfg.separacion_par_mm is not None:
        return replace(cfg, tipo_hoja=tipo_hoja, separacion_par_mm=None)
    return replace(cfg, tipo_hoja=tipo_hoja)


__all__ = [
    "VERSION_SOPORTADA",
    "UNIDADES_SOPORTADAS",
    "TIPOS_HOJA",
    "TIPOS_PAPEL",
    "ORIGENES",
    "RegladoError",
    "RegladoArchivoError",
    "ConfigReglado",
    "CursorReglado",
    "config_desde_dict",
    "config_a_dict",
    "cargar_config",
    "guardar_config",
    "config_por_defecto",
    "con_tipo_hoja",
]
