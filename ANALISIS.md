# Análisis: chrome-devtools-mcp (CDP) vs Claude in Chrome

Fecha: 2026-09-29. Resumen de la conversación que origina el proyecto.
Nota de honestidad: no hay mediciones propias de tokens ni de latencia. Todo
lo de abajo sale del diseño de cada herramienta; lo marcado **[VERIFICAR]**
requiere prueba en esta máquina (macOS, Darwin 25.5).

## 1. Qué es cada cosa

- `reference/browser-cdp-original.md` (parte 2) NO usa la API de DevTools a pelo:
  usa `chrome-devtools-mcp` (servidor MCP oficial de Google) conectado por CDP a
  un navegador lanzado con `--remote-debugging-port=9222`.
- Claude in Chrome es una extensión dentro del Chrome normal, con capa propia de
  permisos por sitio. No expone puerto de depuración.

| | chrome-devtools-mcp (CDP) | Claude in Chrome |
|---|---|---|
| Lectura de página | `take_snapshot` (árbol a11y con `uid`) | `read_page`, `find`, `get_page_text`, screenshots |
| Depuración | red (con cuerpos), consola, emulación, trazas de rendimiento | consola y red, más limitado |
| Latencia | conexión directa | salto extra por la extensión; `browser_batch` compensa |
| Sesión / seguridad | perfil aparte + puerto abierto | perfil real, sin puerto, permisos por sitio |
| Setup | lanzar navegador con flag | instalar extensión |

## 2. Tokens y rendimiento

- Lo que más pesa: screenshots (~1–1,5k tokens c/u) vs texto (snapshot/a11y).
  Ambas herramientas tienen árbol de accesibilidad; el consejo "snapshot antes
  que screenshot" vale para las dos.
- Costo fijo por turno: definiciones de tools + instrucciones del servidor.
  **[VERIFICAR]** no medido en ninguna. Por eso: apagadas por defecto, activar
  la que se use.

## 3. Restricción de seguridad de Chrome ≥ 136

- Con el directorio de datos por defecto, `--remote-debugging-port` se ignora
  (cerró la vía usada por infostealers). Hace falta `--user-data-dir` propio.
- Es seguridad en origen, fricción en efecto: perfil aparte = sin sesiones del
  perfil real; login una vez por sitio, luego el perfil las recuerda.
- Brave hereda el comportamiento. **[VERIFICAR]** en esta Mac.

## 4. ¿El 9222 se ve desde afuera?

- Por defecto enlaza solo a `127.0.0.1`: no desde la red.
- Sí lo alcanzan: cualquier proceso local, y en teoría páginas web (DNS
  rebinding; mitigado por chequeo de `Host` y `Origin`/`--remote-allow-origins`).
- Se expone por error con: `--remote-debugging-address=0.0.0.0`, túneles
  (ssh -R, ngrok), contenedores/VM que publiquen el puerto, `--network host`.
- Comprobación: `lsof -iTCP:9222 -sTCP:LISTEN` → debe ser `127.0.0.1`/`localhost`.

## 5. Casos de uso: qué resuelve cada una

**Solo / mucho mejor con CDP:** trazas de rendimiento (LCP, CLS, long tasks);
throttling de CPU/red, geolocalización, dark mode, emulación de dispositivo;
cuerpos de request/response; consola con stack traces y sourcemaps; manejo de
diálogos sin bloquear la sesión; auditoría de terceros (dominios, scripts,
peso); mediciones reproducibles con perfil limpio.

**Solo / mucho mejor con Claude in Chrome:** sitios donde ya hay sesión
(correo, paneles, intranets) sin perfil aparte ni puerto; recorrer varias
pestañas para investigación; grabar GIF de un flujo (`gif_creator`); probar con
datos/usuario reales; atajos y flujos guardados; arranque inmediato.

**Empate:** navegar, clicar, rellenar, leer texto, screenshots en `localhost`.

Regla práctica: "¿por qué va lento o falla?" → CDP. "Hacé esto en mi cuenta" /
"mostrame el flujo" → Claude in Chrome.

## 6. Correcciones al documento original

- `mcpServers` en `~/.claude/settings.json` no es el lugar: van en
  `~/.claude.json` o `.mcp.json` por proyecto.
- `/snap/bin/brave`, `pkill -x brave`, AppArmor/snap: específicos de Ubuntu,
  no aplican en macOS.

## 7. Estado de configuración global (contexto)

Se añadió `"disableClaudeAiConnectors": true` en `~/.claude/settings.json`.
Queda activo solo headroom (MCP de usuario) y Claude in Chrome
(`claudeInChromeDefaultEnabled: true` en `~/.claude.json`, sin tocar).
