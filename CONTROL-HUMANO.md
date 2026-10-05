# Control humano: proxy CDP con aprobación

Estado: **implementado** — opción B′ (proxy por instancia, navegador por pipe,
aprobación desde un diálogo del SO). Spec: SPEC-001 en feinai
(`feinai show SPEC-001`, tareas: `feinai list --spec SPEC-001`). Uso en el
`README.md`; diagrama en `docs/arquitectura.mmd`.

Un proxy por instancia de navegador registra cada comando CDP del modelo, lo
deja pasar si está en la whitelist o si el humano lo aprueba desde un diálogo
del sistema operativo, y permite pausar al modelo.

```
Claude Code ──stdio──▶ browser-handler mcp-serve ──exec──▶ chrome-devtools-mcp
                                                              │ ws
                                                              ▼
                              browser-handler-proxy 127.0.0.1:<puerto> ══pipe══▶ navegador (hijo)
                              ├─ log de cada comando
                              ├─ pausa → "humano al control"
                              ├─ whitelist → pasa
                              └─ resto → diálogo del SO: N / Y / A
```

## Funcionamiento

- **Pipe:** el proxy lanza el navegador como proceso hijo con
  `--remote-debugging-pipe` y habla CDP con él por los descriptores 3 y 4.
  El navegador no abre puerto: el proxy es la única entrada y ambos nacen y
  mueren juntos.
- **HTTP/WS:** el proxy sirve `/json/version`, `/json/list` y el WebSocket
  de navegador (`/devtools/browser/<token>`) solo en `127.0.0.1`; `Host` u
  `Origin` no locales → 403, token incorrecto → 404.
- **Multiplexado:** varios clientes (por ejemplo, dos sesiones de Claude Code)
  comparten el pipe; el proxy renumera los mensajes, devuelve cada respuesta
  a su cliente y enruta los eventos por `sessionId`.
- **Aprobación:** cada comando fuera de la whitelist abre un diálogo del
  sistema operativo con la instancia, el método y sus parámetros:
  - **N** — deniega; el modelo recibe "denegado por el humano".
  - **Y** — aprueba esta vez.
  - **A** — aprueba siempre: agrega el método a la whitelist.
  - Sin respuesta en 120 s: deniega.
  Un diálogo a la vez; peticiones repetidas del mismo método comparten la
  respuesta. El aprobador es intercambiable (`BROWSER_HANDLER_APPROVER`).
- **Whitelist:** `~/.local/state/browser-handler/whitelist`, un método CDP por
  línea (`Dominio.metodo`, con comodín final `Dominio.prefijo*`). Se siembra
  desde `share/whitelist.seed` con comandos de mantenimiento y lectura; las
  acciones (navegar, input, evaluar JS, screenshots) piden aprobación. Una
  sola whitelist global, por método (no por parámetros ni por perfil).
- **Log:** `~/.local/state/browser-handler/actions.jsonl`, una línea por comando
  (incluidos los de la whitelist) con la decisión: `whitelist`, `Y`, `A`, `N`,
  `timeout`, `paused`; además `requested` al llegar un comando que espera al
  humano y `cancelled` si el cliente se desconecta mientras espera.
- **Pausa:** `browser-handler pause` / `resume` o el interruptor del icono; en
  pausa todo comando, también los de la whitelist, recibe "humano al
  control". Global: afecta a todas las instancias.
- **Varios perfiles:** `browser-handler start [navegador] --profile NOMBRE`.
  Puertos deterministas: chrome 9222, brave 9223, chromium 9224; cada
  instancia extra recibe una vez el más bajo libre de 9225–9231 y lo conserva
  (registro `~/.local/state/browser-handler/ports`; solo `ports rm` lo
  libera). Puerto ocupado → `start` falla, sin alternativa.
- **MCP:** un servidor por instancia (`browser-handler mcp on --instance N`).
  `mcp-serve` arranca la instancia si no corre y hace exec de
  `chrome-devtools-mcp` contra su puerto.

## Comandos

```bash
browser-handler start chrome --profile admin   # instancia chrome.admin, p. ej. en 9225
browser-handler stop chrome.admin | --all
browser-handler pause | resume
browser-handler whitelist [list | add <metodo> | rm <metodo>]
browser-handler actions [n]
browser-handler ports [list | add <instancia> <puerto> | rm <instancia>]
browser-handler mcp on --instance chrome.admin
```

## Permisos de Claude Code

| Regla | Comandos |
|---|---|
| `allow` | `start`, `stop`, `status`, `list`, `sessions`, `log`, `actions`, `pause` |
| `ask` | `resume`, `whitelist`, `clean`, `mcp`, `ports` |

El modelo puede arrancar, consultar y pausarse; reanudarse, editar la
whitelist, borrar perfiles y cambiar el MCP o el registro de puertos
requieren la aprobación del humano.

## Alcance de la protección

El proxy controla todo lo que el modelo hace a través del navegador. No
protege contra un modelo que use la shell para saltárselo (editar ficheros de
estado, matar procesos, lanzar un navegador propio, `osascript`): eso lo
gobiernan los permisos de Claude Code.

Descartado por diseño: aprobación dentro de la página (overlay) y hooks
`PreToolUse` como mecanismo de aprobación.
