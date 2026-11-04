# browser-handler

Navegador de desarrollo para que Claude Code lo maneje por CDP (Chrome
DevTools Protocol), con perfiles propios, aprobación humana de cada acción y
limpieza automática.

- Navegadores: **Chrome, Brave y Chromium**.
- Cada instancia corre detrás de un proxy local: el navegador no abre puerto
  CDP propio; el proxy es la única entrada y solo escucha en `127.0.0.1`.
- Cada comando del modelo pasa por la whitelist o por un diálogo del sistema
  (N/Y/A); todo queda en un log.
- Pausa determinista: en pausa el proxy rechaza todo comando.
- Una instancia efímera por sesión de agente, con un único servidor MCP.
- Perfiles con nombre opcionales, cada uno con su puerto fijo.
- `doctor`: diagnóstico de solo lectura cuando una tool falla.
- Icono en la barra de menús: instancias, pausa, aprobaciones pendientes y
  cualquier otro puerto de depuración de la Mac.
- Limpieza de perfiles al cerrar la última sesión de Claude Code.

Diseño del control humano: `CONTROL-HUMANO.md` (SPEC-001 en feinai).
Diagrama: `docs/arquitectura.mmd`.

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
| Entorno Python (proxy, icono, tests) | `.venv/` del repo (uv, `requirements.txt`) |
| Hooks `SessionStart` / `SessionEnd` y permisos `allow` / `ask` | `~/.claude/settings.json` |

Al instalar o actualizar relanza el icono (`launchctl kickstart -k`), para
que use el código nuevo.

`--uninstall` quita el enlace, el LaunchAgent, los hooks y los permisos;
conserva los perfiles, el estado y el `.venv`. El MCP requiere Node (`npx`).

## Comandos

```bash
browser-handler start [navegador] [--profile P]   # lanza una instancia (si ya corre, muestra el estado)
browser-handler stop [instancia|--all]            # la cierra (sin nombre: la única en marcha)
browser-handler status [--json]                   # instancias, pausa, pendientes y otros puertos de depuración
browser-handler pause | resume                    # humano al control / el modelo vuelve a actuar
browser-handler whitelist [list|add M|rm M]       # métodos CDP aprobados sin consultar
browser-handler actions [n]                       # últimas n acciones del log (20)
browser-handler use [navegador]                   # muestra o fija el navegador por defecto
browser-handler list                              # navegadores soportados e instalados
browser-handler log [n]                           # log del navegador más reciente
browser-handler clean [nombre]                    # borra ese perfil, o todos
browser-handler ports [list|add I P|rm I]         # registro de puertos
browser-handler sessions                          # sesiones de Claude Code registradas
browser-handler mcp [on|off] [dir] [--instance N] # MCP del navegador en un proyecto
browser-handler doctor [--instance N]             # diagnóstico de solo lectura (OK/FALLA/AVISO)
browser-handler --help                            # ayuda completa
```

Navegador por defecto: el fijado con `use`; si no, el primero instalado en el
orden chrome → brave → chromium. Cualquier binario compatible con Chromium se
usa con `BROWSER_HANDLER_BIN=<ruta> browser-handler start <nombre>`.

`status` sale con 0 (alguna instancia activa), 3 (parado) o 2 (algún puerto
de depuración expuesto fuera de loopback).

### doctor

`browser-handler doctor [--instance N]` revisa una instancia y no cambia
nada: no arranca, no para, no borra. Lee el estado, el proxy, el log de
acciones, `~/.claude.json` y el `.mcp.json` del cwd; no ejecuta `claude`.

- Sin `--instance`: la instancia de la sesión que lo invoca, si está en
  marcha; si no, la por defecto.
- Una línea por comprobación: navegador instalado, `npx`, proxy vivo,
  `/json/version` en ≤ 2 s, pausa, aprobaciones pendientes (con el método),
  solicitudes `requested` sin decisión en el log, MCP registrado en el cwd e
  icono en marcha.
- `OK` bien · `FALLA … → <acción>` qué hacer · `AVISO` informativo.
- Sale con 1 si hay alguna `FALLA`; si no, con 0.

## Instancias y perfiles

Instancia = navegador + perfil. `start chrome` usa el perfil `default`
(instancia `chrome`); `start chrome --profile admin` crea la instancia
`chrome.admin` con su propio perfil. Perfiles: minúsculas, dígitos, `_` y `-`.

### Instancia por sesión

- Cada sesión de agente (Claude Code o Antigravity) tiene su instancia:
  `<navegador por defecto>.s<pid del agente>`, p. ej. `brave.s4821`. La
  arranca `mcp-serve` sin `--instance`.
- Es efímera: perfil nuevo (sin logins) y el puerto más bajo libre de
  9225–9231. Al cerrar la sesión se para, se borra su perfil y se libera su
  puerto.
- Hasta 7 sesiones a la vez (menos los puertos que ocupen perfiles con
  nombre). Sin puerto libre, `mcp-serve` falla con `no quedan puertos para la
  sesión <pid> …` en stderr y en su log.
- Las instancias de sesión cuyo agente ya no vive (huérfanas) se recogen en
  `mcp-serve`, `start`, `status` y al cerrar una sesión. Además, el proxy
  comprueba cada 5 s que el agente dueño siga vivo: si murió (p. ej. `kill -9`),
  cierra el navegador y lanza la misma limpieza.
- Los subagentes heredan el servidor de la sesión padre: comparten su
  instancia. Un agente hijo en otro proceso (`claude -p`, en segundo plano)
  tampoco abre navegador: usa la instancia de su agente raíz.
- La pestaña 1 muestra el nombre de la sesión dueña (`/rename`, de
  `~/.claude/sessions/<pid>.json`; si no hay, la carpeta) en un `h1`. La sirve
  el proxy en `/_browser-handler/owner`: se recarga cada minuto y revalida el
  nombre cada 5 s. Está oculta a los clientes CDP (no aparece en
  `/json/list` ni en `Target.getTargets`; cerrarla o adjuntarse da error). El
  menú bar muestra el mismo nombre junto a la instancia y a la sesión.
- Si `mcp-serve` no identifica al agente, usa la instancia por defecto del
  navegador y lo anota en `<instancia>.mcp-serve.log`.
- Los perfiles con nombre (`chrome.admin`) siguen igual: se comparten entre
  sesiones y conservan su puerto.

`start` lanza `browser-handler-proxy`, que a su vez lanza el navegador como
proceso hijo con `--remote-debugging-pipe` y sirve CDP en
`127.0.0.1:<puerto>`. Proxy y navegador nacen y mueren juntos; `stop` cierra
el proxy y este cierra el navegador.

## Puertos

| Instancia | Puerto |
|---|---|
| `chrome` | 9222 (fijo) |
| `brave` | 9223 (fijo) |
| `chromium` | 9224 (fijo) |
| Perfiles con nombre (`chrome.admin`, …) | 9225–9231, fijo |
| Sesiones (`brave.s4821`, …) | 9225–9231, liberado al cerrar |

- Registro: `~/.local/state/browser-handler/ports` (`<instancia> <puerto>`).
- Un perfil con nombre recibe en su primer `start` el puerto más bajo libre del
  registro y lo conserva: `clean` no lo libera; solo `ports rm`.
- Una instancia de sesión toma el más bajo libre y lo libera al cerrarse.
- Puerto ocupado por otro proceso → `start` falla. No prueba otro puerto.
- Perfil existente sin entrada en el registro (registro borrado o liberado) →
  `start` falla y pide asignarlo una vez con `ports add <instancia> <puerto>`.

```bash
browser-handler ports                      # registro; marca las instancias en marcha
browser-handler ports add chrome.admin 9226
browser-handler ports rm chrome.admin      # no las fijas ni una instancia en marcha
```

## Aprobación de comandos

Cada comando del modelo hacia el navegador pasa por el proxy:

1. **Pausa** activa → se rechaza ("humano al control"), también los de la
   whitelist.
2. Método en la **whitelist** → pasa.
3. Resto → diálogo del sistema con la instancia, el método y sus parámetros:
   - **N** — deniega; el modelo recibe "denegado por el humano".
   - **Y** — aprueba esta vez.
   - **A** — aprueba siempre: agrega el método a la whitelist.
   - Sin respuesta en 120 s: deniega.

Los diálogos salen de a uno; peticiones repetidas del mismo método esperan la
misma respuesta. Los eventos del navegador hacia el modelo no pasan por la
aprobación.

### Whitelist

- Fichero: `~/.local/state/browser-handler/whitelist`, un método por línea
  (`Dominio.metodo`, comodín solo al final: `Network.get*`). Editable a mano;
  el proxy lo relee al cambiar.
- Se crea desde `share/whitelist.seed`: habilitar dominios, targets y
  sesiones, y lecturas (árbol DOM y de accesibilidad, cuerpos de red).
  Navegar, input, evaluar JS y screenshots piden aprobación.
- `whitelist add|rm` validan el formato del método.

### Log de acciones

`~/.local/state/browser-handler/actions.jsonl`, una línea por comando con
instancia, cliente, método, parámetros (resumidos) y decisión:

| Decisión | Significa |
|---|---|
| `whitelist` | pasó por la whitelist |
| `Y` / `A` / `N` | respuesta del humano |
| `timeout` | sin respuesta en 120 s (denegado) |
| `paused` | rechazado por la pausa |
| `requested` | llegó y espera al humano (se escribe antes del diálogo) |
| `cancelled` | el cliente se desconectó mientras esperaba |

`browser-handler actions [n]` muestra las últimas.

## Pausa

`browser-handler pause` o "Pausar al modelo" en el icono. En pausa todo
comando recibe "humano al control" y el humano usa la ventana del navegador.
`resume` (o "Reanudar al modelo") vuelve a dejar pasar. La pausa es global:
afecta a todas las instancias.

## Icono

| En la barra | Significa |
|---|---|
| Mariquita tenue | Ningún puerto de depuración abierto |
| Mariquita + `:9222 :9225` | Instancias activas (y otros puertos de depuración en loopback) |
| `⏳N` | N aprobaciones pendientes |
| Pausa + `PAUSA` | Modelo en pausa |
| Triángulo + `EXPUESTO` | Algún navegador (propio o ajeno) escucha fuera de `127.0.0.1` |

El menú muestra cada instancia (puerto, pestañas, pendientes, Detener), otros
navegadores con puerto de depuración, las sesiones de Claude Code y los
perfiles con su tamaño, y ofrece Iniciar (por navegador), Pausar/Reanudar,
Limpiar perfiles (con confirmación), Ver acciones y Ver log.

## MCP

```bash
browser-handler mcp on [dir]                          # registra el MCP en dir (por defecto: cwd); recomendado
browser-handler mcp on [dir] --instance chrome.admin  # MCP de un perfil con nombre
browser-handler mcp off [dir] [--instance N]          # lo quita
browser-handler mcp [dir] [--instance N]              # estado
```

- Registra con scope local de Claude Code (`~/.claude.json`, por proyecto) el
  servidor `<repo>/bin/browser-handler mcp-serve [--instance N]`, a partir de
  `mcp/browser-handler.mcp.json`. No crea ficheros en el proyecto.
- Nombre del servidor: `browser-handler` sin `--instance`;
  `browser-handler-<instancia con . → ->` con ella (p. ej.
  `browser-handler-chrome-admin`). Tools: `mcp__<servidor>__*` al reabrir
  Claude Code.
- `mcp-serve` arranca la instancia en segundo plano si no corre y hace exec de
  `chrome-devtools-mcp` contra su puerto: no hace falta `start` manual.
  Errores del arranque: `~/.local/state/browser-handler/<instancia>.mcp-serve.log`.
- Sin `--instance` (lo recomendado): un solo servidor `browser-handler` y una
  instancia por sesión (ver «Instancia por sesión»). El navegador se resuelve
  al arrancar el servidor (sigue a `use`).
- Versión fija: `npx -y chrome-devtools-mcp@1.11.0`. Otra versión con
  `BROWSER_HANDLER_MCP_VERSION=<versión>`.
- `mcp on --instance` exige que la instancia tenga puerto en el registro:
  `start` una vez o `ports add`.
- Proyectos registrados con la definición anterior (`chrome-devtools-mcp`
  directo contra el 9222): repetir `mcp on`.

### Varios agentes con perfiles separados

- Sesiones distintas ya no comparten navegador: cada una tiene su instancia.
- Los subagentes comparten los servidores MCP de la sesión principal: sin más,
  todos usan la instancia de esa sesión. Cada uno en su pestaña.
- Un perfil con nombre por agente (opcional): un MCP por instancia (`mcp on --instance chrome.qa`,
  `mcp on --instance chrome.admin`) y cada agente propio
  (`.claude/agents/*.md`) restringido en `tools` a las de su servidor
  (`mcp__browser-handler-chrome-qa__navigate_page`, …). Un agente sin `tools`
  hereda todas, incluidas las de los otros servidores.
- Diálogos, whitelist y pausa son globales: el diálogo indica la instancia,
  pero `A` y `pause` afectan a todas.
- Varios clientes en una instancia: el proxy entrega el `attachedToTarget` y
  los eventos de una pestaña nueva al cliente que la creó. Así un cliente no
  se queda sin los eventos de carga de su propia navegación.

## Permisos de Claude Code

`install.sh` agrega a `~/.claude/settings.json`:

| Regla | Comandos `Bash(browser-handler <cmd>*)` |
|---|---|
| `allow` | `start`, `stop`, `status`, `list`, `sessions`, `log`, `actions`, `pause` |
| `ask` | `resume`, `whitelist`, `clean`, `mcp`, `ports` |

El modelo puede arrancar, consultar y pausarse; reanudarse, editar la
whitelist, borrar perfiles y tocar el MCP o el registro de puertos requieren
la aprobación del humano. `doctor` no está en ninguna de las dos listas:
Claude Code pide permiso según su configuración por defecto.

## Sesiones y limpieza

- `SessionStart` registra cada sesión de Claude Code con el PID de su proceso.
- `SessionEnd` la retira y, en segundo plano, cierra su instancia de sesión
  (perfil y puerto). Al cerrarse la última sesión, además cierra todas las
  instancias y borra todos los perfiles (el registro de puertos de los
  perfiles con nombre se conserva).
- La limpieza espera a que no quede ninguna sesión registrada ni ningún
  proceso `claude`; un `/clear` conserva navegador y perfiles.
- Las sesiones de procesos terminados se depuran solas.
- Log de la limpieza: `~/.local/state/browser-handler/reap.log`.

## Seguridad

- El navegador no abre puerto: habla CDP por pipe solo con su proxy.
- El proxy escucha solo en `127.0.0.1`; rechaza `Host` distinto de
  `127.0.0.1`/`localhost` y `Origin` que no sea local (403). El endpoint WS
  lleva un token por arranque (sin token: 404), publicado en `/json/version`.
- `stop` cierra por PID, validando que el navegador usa el perfil de la
  instancia.
- Perfiles con llavero simulado (`--use-mock-keychain`) y `--user-data-dir`
  propio, separados del perfil personal del navegador.
- **Límite:** el proxy no protege contra un modelo que use la shell para
  saltárselo (editar el estado, matar procesos, lanzar otro navegador,
  `osascript`). Eso lo cubren los permisos de Claude Code.

## Estado y datos

| Ruta | Contenido |
|---|---|
| `~/.local/share/browser-handler/<instancia>/` | Perfiles (`chrome`, `chrome.admin`, `brave.s4821`, …) |
| `~/.local/state/browser-handler/instances/` | Una ficha JSON por instancia en marcha (la escribe el proxy) |
| `~/.local/state/browser-handler/ports` | Registro de puertos |
| `~/.local/state/browser-handler/whitelist` | Whitelist |
| `~/.local/state/browser-handler/actions.jsonl` | Log de acciones |
| `~/.local/state/browser-handler/paused` | Existe mientras dura la pausa |
| `~/.local/state/browser-handler/<instancia>.{proxy,browser,mcp-serve}.log` | Logs por instancia |
| `~/.local/state/browser-handler/` | Además: navegador por defecto, sesiones, `reap.log`, `menubar.log` |

Variables: `BROWSER_HANDLER_STATE_DIR`, `BROWSER_HANDLER_DATA_DIR`,
`BROWSER_HANDLER_BIN`, `BROWSER_HANDLER_APPROVER` (aprobador alternativo),
`BROWSER_HANDLER_APPROVE_TIMEOUT` (120 s), `BROWSER_HANDLER_MCP_VERSION`
(versión de chrome-devtools-mcp, 1.11.0), `BROWSER_HANDLER_CLAUDE_JSON`
(`~/.claude.json` que lee `doctor`). Solo para tests:
`BROWSER_HANDLER_PORT_BASE` y `BROWSER_HANDLER_TEST_AGENT`.

## Skill

`skills/browser-handler/SKILL.md`, enlazada como skill global en
`~/.claude/skills/browser-handler` por `install.sh`. Le dice a Claude cómo
comprobar y activar el MCP, elegir modo (solo, varios subagentes en una
instancia, perfiles con nombre), qué timeout usar, cómo pedir el login al
humano, reaccionar a denegaciones, pausa y timeouts, usar `doctor` ante un
fallo y qué no hacer para no saltarse el proxy.

## Más

- `BACKENDS.md`: cuándo usar CDP y cuándo Claude in Chrome.
- `CONTROL-HUMANO.md`: diseño del proxy con aprobación humana.
- `docs/arquitectura.mmd`: diagrama de la arquitectura.
