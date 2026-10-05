# browser-handler

Navegador de desarrollo para que Claude Code lo maneje por CDP (Chrome
DevTools Protocol), con perfil propio, control de puertos y limpieza
automática.

- Navegadores: **Chrome, Brave y Chromium**.
- CDP en `127.0.0.1:9222`, accesible solo desde la propia Mac.
- Un perfil por navegador en `~/.local/share/browser-handler/<navegador>`.
- Icono en la barra de menús con el estado de todos los puertos de
  depuración de la Mac.
- Limpieza de perfiles al cerrar la última sesión de Claude Code.

## Instalación

```bash
~/code/setup/tool-browser-handler/install.sh              # instala
~/code/setup/tool-browser-handler/install.sh --uninstall  # desinstala
```

`install.sh` funciona desde cualquier carpeta e instala:

| Pieza | Dónde |
|---|---|
| CLI `browser-handler` | enlace en `~/.local/bin` |
| Icono | LaunchAgent `io.github.mvisca.browser-handler-menubar` (arranca al iniciar sesión) |
| Entorno Python del icono | `.venv/` del repo (uv) |
| Hooks `SessionStart` / `SessionEnd` y permiso `Bash(browser-handler *)` | `~/.claude/settings.json` |

`--uninstall` quita el enlace, el LaunchAgent, los hooks y el permiso;
conserva los perfiles y el `.venv`.

## Comandos

```bash
browser-handler start [chrome|brave|chromium]   # arranca (o muestra el estado si ya corre)
browser-handler stop                            # cierra el navegador de desarrollo
browser-handler status [--json]                 # estado propio y de cualquier puerto de depuración de la Mac
browser-handler use <navegador>                 # fija el navegador por defecto
browser-handler list                            # navegadores soportados e instalados
browser-handler log [n]                         # log del navegador
browser-handler clean [navegador]               # borra ese perfil, o todos
browser-handler sessions                        # sesiones de Claude Code registradas
browser-handler mcp [on|off] [dir]              # MCP del navegador en un proyecto
```

Navegador por defecto: el fijado con `use`; si no, el primero instalado en el
orden chrome → brave → chromium. Cualquier binario compatible con Chromium se
usa con `BROWSER_HANDLER_BIN=<ruta> browser-handler start <nombre>`.

`status` sale con 0 (activo), 3 (parado) o 2 (algún puerto de depuración
expuesto a la red).

## Icono

| En la barra | Significa |
|---|---|
| Mariquita tenue | Ningún puerto de depuración abierto |
| Mariquita + `chrome :9222` | Navegador de desarrollo activo, solo en loopback |
| Triángulo + `EXPUESTO` | Algún navegador (propio o ajeno) escucha fuera de `127.0.0.1` |

El menú muestra el navegador activo (PID, versión, pestañas), otros
navegadores con puerto de depuración, las sesiones de Claude Code y los
perfiles con su tamaño, y ofrece Iniciar (por navegador), Detener, Limpiar
perfiles (con confirmación) y Ver log.

## Sesiones y limpieza

- `SessionStart` registra cada sesión de Claude Code con el PID de su proceso.
- `SessionEnd` la retira. Al cerrarse la última sesión, en segundo plano,
  cierra el navegador y borra todos los perfiles de desarrollo.
- La limpieza espera a que no quede ninguna sesión registrada ni ningún
  proceso `claude`; un `/clear` conserva el navegador y los perfiles.
- Las sesiones de procesos terminados se depuran solas.
- Log de la limpieza: `~/.local/state/browser-handler/reap.log`.

## Seguridad

- El puerto CDP queda en loopback; `start` lo verifica y cierra el navegador
  si escuchara en otra interfaz.
- `stop` cierra por PID, validando que el proceso usa el perfil de
  desarrollo.
- El perfil de desarrollo usa un llavero simulado (`--use-mock-keychain`):
  el llavero de macOS del usuario queda intacto.
- Cada perfil de desarrollo es un `--user-data-dir` propio, separado del
  perfil personal del navegador.

## MCP

```bash
browser-handler mcp on [dir]    # registra chrome-devtools-mcp (contra el 9222) en el proyecto dir (por defecto: cwd)
browser-handler mcp off [dir]   # lo quita
browser-handler mcp [dir]       # estado
```

Lee la definición de `mcp/browser-handler.mcp.json` y la registra con scope
local de Claude Code (`~/.claude.json`, por proyecto): no crea ficheros en el
proyecto y las tools solo ocupan contexto donde se activa. Sirve para los tres
navegadores; las tools quedan como `mcp__browser-handler__*` al reabrir Claude
Code. Requiere Node (`npx`); pasos en `../installs/to_install.txt`.

## Estado y datos

| Ruta | Contenido |
|---|---|
| `~/.local/share/browser-handler/<navegador>/` | Perfiles |
| `~/.local/state/browser-handler/` | PID, navegador por defecto, sesiones, logs |

## Más

- `BACKENDS.md`: cuándo usar CDP y cuándo Claude in Chrome.
- `CONTROL-HUMANO.md`: proxy con aprobación humana de cada acción (en
  desarrollo, SPEC-001 en feinai).
