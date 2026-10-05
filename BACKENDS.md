# Backends de navegador: CDP y Claude in Chrome

| | browser-handler (CDP + chrome-devtools-mcp) | Claude in Chrome |
|---|---|---|
| Navegador | Chrome, Brave o Chromium con perfil de desarrollo | Tu Chrome con tu perfil |
| Lectura de página | `take_snapshot` (árbol de accesibilidad con `uid`) | `read_page`, `find`, `get_page_text` |
| Depuración | Red con cuerpos, consola con stack traces y sourcemaps, trazas de rendimiento, emulación | Consola y red |
| Sesiones | Logins propios del perfil de desarrollo | Tus sesiones ya iniciadas |
| Colaboración | Ventana visible; DevTools abiertas en paralelo | Ventana visible; GIFs de flujos |

## Cuándo usar cada uno

**browser-handler** — "¿por qué va lento o falla?"
- Trazas de rendimiento (LCP, CLS, long tasks).
- Throttling de CPU y red, geolocalización, modo oscuro, emulación de dispositivo.
- Cuerpos de request y response.
- Consola con stack traces y sourcemaps.
- Auditoría de terceros (dominios, scripts, peso).
- Mediciones reproducibles con perfil limpio.

**Claude in Chrome** — "hacé esto en mi cuenta" / "mostrame el flujo"
- Sitios donde ya hay sesión (correo, paneles, intranets).
- Investigación en varias pestañas.
- Grabación de GIFs.
- Pruebas con datos y usuario reales.

**Cualquiera de los dos:** navegar, clicar, rellenar, leer texto y
screenshots en `localhost`.

## Buenas prácticas

- Snapshot (texto) antes que screenshot (imagen): mucho menos contexto.
- Flujo CDP: `take_snapshot` → `uid` → `click` / `fill`; nuevo snapshot tras
  cada navegación.
- Cerrar diálogos del navegador (`alert`, `confirm`) antes de seguir: usar
  `console.log` y la lectura de consola para depurar.
- Desafíos anti-bot y CAPTCHAs: los resuelve el humano en la ventana visible;
  el modelo continúa con la sesión ya validada.

## Identidades de prueba

| Necesidad | Herramienta |
|---|---|
| Varias identidades descartables a la vez (admin y user) | Contextos aislados de una instancia (`new_page` con `isolatedContext`) |
| Logins reutilizables entre corridas | `storageState` de Playwright |
| Logins persistentes, extensiones o ajustes propios por identidad | Perfiles separados (varias instancias, SPEC-001) |
