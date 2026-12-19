# Humanizador desde escaneos reales

Investigación con Perplexity, Gemini y ChatGPT (2026-12-18).

## Conclusión
Ruta decidida: escaneos limpios en papel blanco (rejilla de 1 cm solo guía transparentada bajo la hoja, margen de 2 cm impar/par como referencia) → medición por renglón, palabra y letra → `perfil_humanizador.json` con distribuciones y correlaciones → estado página/renglón/letra con procesos AR(1)/OU y semilla → selección contextual de variantes → ligaduras solo con evidencia → validación contra páginas reales (distribuciones, autocorrelación, repeticiones en documentos largos, prueba ciega).

10-20 escaneos alcanzan para estadística global y letras frecuentes, no para correlaciones finas ni ligaduras raras; se usa agrupamiento jerárquico para lo poco frecuente.

## Referencias
- Haines, Mac Aodha y Brostow (2016), [My Text in Your Handwriting](https://doi.org/10.1145/2897824.2925975): glifos, ligaduras, espaciado, grosor y repetición.
- Lin y Wan (2007), [Style-preserving English handwriting synthesis](https://doi.org/10.1109/ICDAR.2007.4376975): jerarquía de glifos, conexiones, tamaño e inclinación.
- Lopresti y Kavallieratou (2010), [Ruling Line Removal in Handwritten Page Images](https://doi.org/10.1007/978-3-642-13562-6_8): eliminación de líneas guía.
