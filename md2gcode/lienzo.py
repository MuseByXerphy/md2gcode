"""Modelo de lienzo en vivo para previsualizar texto con variantes de glifo.

No importa tkinter ni el motor (fonts.py). Depende de stdlib y de
``variantes.py``.

Escala y avances replican al motor:
- ``k = tamano_mm / units_per_em`` (no ``tamano_mm / cap_height``).
- Espacio: ``space_w * k`` (sin tracking).
- Glifo: ``(width + tracking) * k``.
- Trazos en y relativos a la línea base: ``(y_u - baseline) * k``.

La predicción coincide cuando el motor recibe esa misma línea. Los alias
tipográficos se traducen antes de contar ocurrencias y antes de ajustar líneas.
"""

from __future__ import annotations

import time
from collections import OrderedDict

from .variantes import iterar_texto, traducir_alias

_FUENTE_POR_DEFECTO = {
    "units_per_em": 1000,
    "baseline": 0,
    "cap_height": 700,
    "tracking": 0,
    "space_w": 500,
    "glyphs": {},
}


class LienzoEnVivo:
    """Lienzo que recalcula solo las líneas cambiadas mediante caché.

    Parámetros:
    - ``fuente``: dict de fuente o ``None`` (fuente vacía con caja).
    - ``tamano_mm``: altura de mayúsculas en mm (escala la fuente vía
      ``tamano_mm / units_per_em``).
    - ``ancho_util_mm``: ancho disponible para ajustar líneas.
    - ``semilla``: semilla de selección de variantes. Por defecto ``None``
      (igual que el motor cuando ``jitter.seed`` es ``None``).
    - ``reloj``: callable que devuelve segundos (inyectable en pruebas).
    - ``debounce_s``: espera mínima antes de permitir refresco.
    """

    def __init__(
        self,
        fuente: dict | None,
        tamano_mm: float,
        ancho_util_mm: float,
        semilla=None,
        *,
        max_cache: int = 256,
        reloj=time.monotonic,
        debounce_s: float = 0.15,
    ) -> None:
        if fuente is None:
            fuente = dict(_FUENTE_POR_DEFECTO)
        self.fuente = fuente

        self.tamano_mm = float(tamano_mm)
        if not (self.tamano_mm > 0):
            raise ValueError("tamano_mm debe ser positivo")

        self.ancho_util_mm = float(ancho_util_mm)
        if not (self.ancho_util_mm > 0):
            raise ValueError("ancho_util_mm debe ser positivo")

        self.semilla = semilla
        self.reloj = reloj
        self.debounce_s = float(debounce_s)
        if self.debounce_s < 0:
            raise ValueError("debounce_s no puede ser negativo")

        self._glyphs = fuente.get("glyphs") or {}
        units = float(fuente.get("units_per_em", 1000) or 1000)
        if units <= 0:
            units = 1000.0
        self._units = units
        self._baseline = float(fuente.get("baseline", 0) or 0)
        self._escala = self.tamano_mm / self._units
        self._tracking = float(fuente.get("tracking", 0) or 0)
        self._space_w = float(fuente.get("space_w", 500) or 500)
        self._fallback_w = self._units * 0.5

        self._max_cache = max(1, int(max_cache))
        self._cache: OrderedDict[str, tuple[list, list[str]]] = OrderedDict()

        self.aciertos_cache = 0
        self.fallos_cache = 0
        self.caracteres_recalculados = 0

        self._texto = ""
        self._lineas: list[dict] = []
        self._faltantes: list[str] = []
        self._pendiente = False
        self._pendiente_desde = 0.0

    # ------------------------------------------------------------------ API
    @property
    def texto(self) -> str:
        """Texto ya traducido por alias (lo que realmente se dibuja)."""
        return self._texto

    @property
    def lineas(self) -> list[dict]:
        return self._lineas

    @property
    def faltantes(self) -> list[str]:
        return list(self._faltantes)

    def actualizar_texto(self, texto: str) -> bool:
        """Registra el texto nuevo y programa un refresco con debounce.

        Devuelve ``True`` si el texto (traducido) cambió. No recalcula nada.
        """
        texto_t = traducir_alias(texto)
        if texto_t == self._texto:
            return False
        self._texto = texto_t
        self._pendiente = True
        self._pendiente_desde = self.reloj()
        return True

    def debe_refrescar(self) -> bool:
        """Indica si el debounce ya venció y hay refresco pendiente."""
        if not self._pendiente:
            return False
        return (self.reloj() - self._pendiente_desde) >= self.debounce_s

    def refrescar(self) -> list[dict]:
        """Recalcula las líneas cambiadas y devuelve la lista de líneas."""
        self._pendiente = False
        return self._recalcular()

    def refrescar_si_toca(self) -> list[dict] | None:
        """Refresca solo si ``debe_refrescar()`` es verdadero."""
        if self.debe_refrescar():
            return self.refrescar()
        return None

    def establecer_texto(self, texto: str) -> list[dict]:
        """Fija el texto y refresca de inmediato (sin debounce)."""
        self._texto = traducir_alias(texto)
        self._pendiente = False
        return self._recalcular()

    # ------------------------------------------------------------- interno
    def _ancho_unidades(self, ch: str) -> float:
        if ch == " ":
            return self._space_w
        g = self._glyphs.get(ch)
        if not g:
            return self._fallback_w
        w = g.get("width")
        if w is None:
            return self._fallback_w
        return float(w)

    def _avance_mm(self, ch: str) -> float:
        if ch == " ":
            return self._space_w * self._escala
        g = self._glyphs.get(ch)
        if not g:
            return (self._fallback_w + self._tracking) * self._escala
        w = g.get("width")
        w_u = self._fallback_w if w is None else float(w)
        return (w_u + self._tracking) * self._escala

    def _ancho_linea_mm(self, texto: str) -> float:
        return sum(self._avance_mm(ch) for ch in texto)

    def _partir_palabra(self, palabra: str) -> list[str]:
        trozos: list[str] = []
        actual = ""
        for ch in palabra:
            candidato = actual + ch
            if actual and self._ancho_linea_mm(candidato) > self.ancho_util_mm:
                trozos.append(actual)
                actual = ch
            else:
                actual = candidato
        if actual:
            trozos.append(actual)
        return trozos or [""]

    def _envolver_parrafo(self, parrafo: str) -> list[str]:
        if parrafo == "":
            return [""]
        tokens = parrafo.split(" ")
        lineas: list[str] = []
        linea = ""
        for palabra in tokens:
            candidato = palabra if linea == "" else linea + " " + palabra
            if self._ancho_linea_mm(candidato) <= self.ancho_util_mm:
                linea = candidato
            else:
                if linea != "":
                    lineas.append(linea)
                    linea = ""
                if self._ancho_linea_mm(palabra) <= self.ancho_util_mm:
                    linea = palabra
                else:
                    trozos = self._partir_palabra(palabra)
                    lineas.extend(trozos[:-1])
                    linea = trozos[-1]
        lineas.append(linea)
        return lineas

    def _envolver(self, texto: str) -> list[str]:
        lineas: list[str] = []
        for parrafo in texto.split("\n"):
            lineas.extend(self._envolver_parrafo(parrafo))
        return lineas

    def _n_variantes_de(self, ch: str) -> int:
        if ch == " ":
            return 1
        g = self._glyphs.get(ch)
        if not g:
            return 1
        variantes = g.get("variants") or []
        return max(1, len(variantes))

    def _calcular_linea(self, texto_linea: str) -> tuple[list, list[str]]:
        trazos: list = []
        faltantes: list[str] = []
        cursor = 0.0
        escala = self._escala
        baseline = self._baseline

        for ch, idx, _occ in iterar_texto(
            texto_linea, self._n_variantes_de, self.semilla
        ):
            if ch == " ":
                cursor += self._space_w * escala
                continue

            g = self._glyphs.get(ch)
            variantes = (g.get("variants") if g else None) or []
            if not g or not variantes:
                faltantes.append(ch)
                w_mm = self._fallback_w * escala
                x0, y0 = cursor, 0.0
                x1, y1 = cursor + w_mm, self.tamano_mm
                trazos.append(
                    [[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]
                )
                cursor += (self._fallback_w + self._tracking) * escala
                continue

            variante = variantes[idx % len(variantes)]
            for trazo in variante:
                puntos = []
                for punto in trazo:
                    x_u = float(punto[0])
                    y_u = float(punto[1])
                    puntos.append(
                        [cursor + x_u * escala, (y_u - baseline) * escala]
                    )
                trazos.append(puntos)

            w = g.get("width")
            w_u = self._fallback_w if w is None else float(w)
            cursor += (w_u + self._tracking) * escala

        return trazos, faltantes

    def _recalcular(self) -> list[dict]:
        lineas_texto = self._envolver(self._texto)
        salida: list[dict] = []
        faltantes_global: list[str] = []

        for lt in lineas_texto:
            if lt in self._cache:
                self.aciertos_cache += 1
                self._cache.move_to_end(lt)
                trazos, faltantes = self._cache[lt]
            else:
                self.fallos_cache += 1
                trazos, faltantes = self._calcular_linea(lt)
                self.caracteres_recalculados += len(lt)
                self._cache[lt] = (trazos, faltantes)
                self._cache.move_to_end(lt)
                while len(self._cache) > self._max_cache:
                    self._cache.popitem(last=False)

            salida.append(
                {"texto": lt, "trazos": trazos, "faltantes": list(faltantes)}
            )
            faltantes_global.extend(faltantes)

        self._lineas = salida
        self._faltantes = faltantes_global
        return salida