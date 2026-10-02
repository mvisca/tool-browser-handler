# browser-dev

Navegador de desarrollo con CDP en `127.0.0.1:9222` — **Chrome, Brave o
Chromium** — con perfil aparte por navegador (`~/.local/share/browser-dev/<navegador>`),
más un icono en la barra de menús que muestra cualquier puerto de depuración
de navegador abierto en la Mac, las sesiones de Claude Code vivas y los
perfiles guardados.

```bash
./install.sh                      # CLI, icono (LaunchAgent), hooks y permiso en ~/.claude/settings.json
browser-dev list                  # soportados e instalados
browser-dev use brave             # fija el navegador por defecto
browser-dev start [chrome|brave|chromium]
browser-dev stop | status [--json] | log
browser-dev clean [navegador]     # borra ese perfil, o todos (cierra antes el navegador que lo use)
browser-dev sessions              # sesiones de Claude Code registradas
./install.sh --uninstall          # quita todo lo anterior salvo perfiles y .venv
```

`install.sh` funciona desde cualquier carpeta (resuelve su propia ruta).

Una instancia a la vez en el puerto. Navegador por defecto: el de `use`, si
no el primero instalado en el orden chrome → brave → chromium. Otro binario
compatible con Chromium: `BROWSER_DEV_BIN=<ruta> browser-dev start <nombre>`.

## Sesiones y limpieza automática

Hooks de Claude Code (user scope): `SessionStart` registra la sesión con el
PID de su proceso `claude`; `SessionEnd` la quita y, si era la última,
cierra el navegador y borra **todos** los perfiles, en segundo plano. No
limpia si:

- el fin de sesión es un `/clear` (abre otra sesión en el mismo proceso);
- queda otra sesión registrada, o cualquier proceso `claude` vivo.

Las sesiones de procesos muertos (TUI matada, sin `SessionEnd`) se descartan
solas. Log de la limpieza: `~/.local/state/browser-dev/reap.log`.

## Icono

Mariquita atenuada = nada abierto · mariquita + `brave :9222` = el propio
abierto en loopback · triángulo + `EXPUESTO` = algún navegador escucha fuera
de `127.0.0.1` (propio o ajeno, de cualquier marca). El menú lista sesiones,
perfiles con tamaño, Iniciar (por navegador), Detener y Limpiar perfiles
(con confirmación).

## Garantías

- `start` no usa `--remote-debugging-address`, verifica que el puerto quede
  en loopback y, si no, cierra el navegador.
- `stop` cierra por PID validando el perfil: no toca los navegadores normales.
- `--use-mock-keychain` (macOS): el perfil dev no usa el llavero del usuario.

## MCP (pendiente: requiere Node)

`mcp/browser-dev.mcp.json` → copiar como `.mcp.json` en cada proyecto que use
el navegador. Sirve igual para los tres navegadores. Pasos en
`../installs/to_install.txt` (entrada Node.js).

## Control humano (propuesta)

Log, pausa y aprobación de acciones del modelo: `CONTROL-HUMANO.md`.
