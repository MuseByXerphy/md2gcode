# Seguridad — md2gcode (motor)

El motor md2gcode es una herramienta local: no escucha en red, no abre
puertos, no guarda credenciales ni envía nada a ningún sitio. Convierte
Markdown local en PDF o G-code en la misma computadora donde se ejecuta.

## Lo que sí conviene saber

- **Gráficas de funciones (bloques `plot`)**: las expresiones se evalúan
  con un parser AST de lista blanca (`sin`/`cos`/`log`/`sqrt`/`exp`,
  `x`, `pi`, `e`), no con `eval()`. Un texto malicioso no ejecuta código.
- **Límites anti-DoS**: `samples` se limita a 5000 y `width`/`height`
  del plot a 500 mm. Sin tope, un documento con `samples = 3000000`
  tardaba ~10 s y ~900 MB de memoria.
- **LaTeX y gráficas**: usan matplotlib (`mathtext`). Sin matplotlib,
  las fórmulas se omiten sin romper el documento.
- **`--font-path` y `--fields` leen archivos locales**: solo los que el
  usuario que ejecuta la herramienta indique. No se ejecuta contenido
  de archivos ajenos como código.
- **Tu letra es dato personal**: `mi_letra.json`, escaneos y salidas
  nunca van al repo (ver README, sección Privacidad, y `.gitignore`).
  Las pruebas usan solo la fuente sintética
  (`pruebas/mi_letra_ejemplo.json`, 3 glifos de líneas rectas).

## Integración con el panel ESP32

La integración con el panel del plotter ESP32 está en trabajo y **no**
forma parte de este repo (ver README, sección "Integración con el panel
ESP32 (próximamente)"). Cuando esté disponible, su modelo de amenaza
(HTTP/MQTT en la LAN, token del panel) se documentará en el repo del
plotter: https://github.com/MuseByXerphy/esp32-plotter-bridge
