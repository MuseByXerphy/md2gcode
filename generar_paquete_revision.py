#!/usr/bin/env python3
"""Regenera ~/workspace/revision-md2gcode-modular.txt con el código corregido.

Uso: python3 generar_paquete_revision.py
Lee los archivos desde ~/workspace/md2gcode-modular/ y
~/workspace/md2gcode-panel/ y escribe el paquete en
~/workspace/revision-md2gcode-modular.txt (sobrescribe).
No incluye letra real ni correos: verifica al final con grep.
"""
import pathlib

WS = pathlib.Path.home() / "workspace"
MOD = WS / "md2gcode-modular"
PANEL = WS / "md2gcode-panel"
OUT = WS / "revision-md2gcode-modular.txt"

HEADER = """================================================================
PAQUETE DE REVISION: md2gcode modular + panel ESP32 (v2, corregido)
================================================================
Fecha: 2026-12-06 (trabajo nocturno, pase de correcciones).
Repositorio NUEVO (aun no creado): md2gcode reestructurado en un paquete
modular, igual que el proyecto del ESP, mas la integracion con el panel
web del puente ESP32-plotter v2.4.

QUE REVISAR:
  1. El paquete modular md2gcode/ : ¿la division en modulos es correcta?
     ¿la salida es equivalente a la original? ¿BLANCO, jitter por bloque y
     trazo realista quedaron bien como opciones nativas (sin
     monkey-patching)? ¿Falta algo o sobra algo?
  2. La integracion con el panel: endpoints GET/POST /api/md2gcode en el
     sketch (archivo completo) y el script puente md2gcode_puente.py.
     ¿Los parametros, rangos, validacion, limite de texto (1024 bytes) y
     el flujo panel -> computadora -> G-code -> ESP32 son correctos y
     seguros?
  3. El README y SECURITY.md: ¿describen cada parte? ¿Falta documentar
     algo?

PRIVACIDAD: en este paquete NO hay letra real de nadie ni correos. Las
pruebas usan solo la fuente sintetica de md2gcode-glyphs (3 glifos).
El nombre "mi_letra.json" aparece solo como nombre de archivo.

CAMBIOS RESPECTO A LA VERSION ANTERIOR (2026-12-06 00:00, revisada por
Gemini, DeepSeek y ChatGPT):
  - plots._eval_expr: eval() sustituido por parser AST con lista blanca.
  - markdown._parse_plot_block: pi/e solo como palabra completa
    (antes rompia la notacion cientifica 1e-3).
  - jitter: clamp final tras el overshoot; pen: clamp despues de suavizar.
  - layout._table: fila mas alta que la pagina se corta con aviso.
  - plots: validacion x0 < x1 (antes ZeroDivisionError).
  - carta.py: valida mediabox de entrada y errores claros con PDFs
    cifrados/corruptos.
  - api.convert: verbose=False por defecto; formato desconocido ->
    ValueError; font desconocida -> aviso; UTF-8 estricto; strict_font
    para el puente.
  - fields.py: validacion de x/y/size/angle/max_width/line_height.
  - imports Point/Stroke corregidos; seed en la clave de _custom_layout.
  - Prueba de equivalencia: 22 comprobaciones; registra el SHA-256 de
    los 3 originales. La equivalencia ya no es byte a byte estricta en
    los casos que corrigen bugs reales del original (P1, N1, N3, P5):
    G-code por cobertura raster (<=0.05%) y streams PDF token a token
    con tolerancia 0.5 pt; los diffs estrictos se imprimen como detalle.
  - Sketch: parser JSON artesanal sustituido por ArduinoJson 7.4.3
    (deserializacion unica, tipos, duplicados rechazados, documento
    integro); limite de cuerpo 8192 B (413); NVS con puts comprobados
    y lectura de verificacion; floats de NVS revalidados al arrancar;
    campo() ahora desescapa JSON (\\n, \\", \\uXXXX); autorizadoWeb()
    en tiempo constante (antes strcmp y cookie por subcadena).
  - Puente: tempfile con nombre unico; validar_parametros() de los 15
    parametros (HTTP + CLI); verifica texto_bytes/texto_sha (FNV-1a);
    re-chequeo 409 antes de cada pagina; PLOTTER_TOKEN recomendado;
    rangos en argparse; excepciones por fase.
  - README: 21 archivos .py; equivalencia precisada; seccion ESP32;
    A5 documentado (valores identicos al original). .gitignore ahora
    excluye mi_letra.json. SECURITY.md nuevo. requirements verificados
    en PyPI + pip freeze.

VERIFICACION YA HECHA (2026-12-06, por el coordinador, no por las IA):
  - Equivalencia original vs modular: PASA, 22 comprobaciones (ver
    arriba los criterios nuevos).
  - Sketch con /api/md2gcode: compila limpio, 1.036.469 bytes flash
    (79%), 60.408 bytes RAM (18%). ArduinoJson 7.4.3.
  - Puente: 44/44 pruebas OK contra panel simulado (sin hardware).

CONTENIDO DE ESTE ARCHIVO:
  A. README.md del paquete modular
  B. requirements.txt, requirements-optional.txt, .gitignore, SECURITY.md
  C. md2gcode/*.py (21 modulos)
  D. pruebas/doc_prueba.md, pruebas/probar_equivalencia.py,
     pruebas/pip-freeze.txt
  E. Panel: sketch COMPLETO (esp32_plotter_bridge.ino, ya no solo el
     diff: las funciones preexistentes tambien van, para verificar
     autorizadoWeb, campo, hayTrabajo, etc.)
  F. md2gcode-panel/md2gcode_puente.py (completo)
  G. md2gcode-panel/enviar_gcode.py (completo: el puente lo importa)
================================================================


"""

def seccion(titulo, ruta):
    p = pathlib.Path(ruta)
    txt = p.read_text(encoding="utf-8")
    return f"{'=' * 64}\n{titulo}\nArchivo: {p}\n{'=' * 64}\n{txt}\n"

def main():
    partes = [HEADER]
    partes.append(seccion("A. README.md", MOD / "README.md"))
    partes.append(seccion("B. requirements.txt", MOD / "requirements.txt"))
    partes.append(seccion("B. requirements-optional.txt", MOD / "requirements-optional.txt"))
    partes.append(seccion("B. .gitignore", MOD / ".gitignore"))
    partes.append(seccion("B. SECURITY.md", MOD / "SECURITY.md"))
    for py in sorted((MOD / "md2gcode").glob("*.py")):
        partes.append(seccion(f"C. md2gcode/{py.name}", py))
    partes.append(seccion("D. pruebas/doc_prueba.md", MOD / "pruebas" / "doc_prueba.md"))
    partes.append(seccion("D. pruebas/probar_equivalencia.py", MOD / "pruebas" / "probar_equivalencia.py"))
    partes.append(seccion("D. pruebas/pip-freeze.txt", MOD / "pruebas" / "pip-freeze.txt"))
    partes.append(seccion("E. Panel: esp32_plotter_bridge.ino (completo)",
                          PANEL / "esp32_plotter_bridge" / "esp32_plotter_bridge.ino"))
    partes.append(seccion("F. md2gcode-panel/md2gcode_puente.py", PANEL / "md2gcode_puente.py"))
    partes.append(seccion("G. md2gcode-panel/enviar_gcode.py", PANEL / "enviar_gcode.py"))
    out = "".join(partes)
    OUT.write_text(out, encoding="utf-8")
    print(f"paquete: {OUT} ({len(out.encode())} bytes, {out.count(chr(10))} lineas)")

if __name__ == "__main__":
    main()
