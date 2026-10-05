# Control humano: proxy CDP con aprobación

Estado: **en desarrollo** — SPEC-001 en feinai (`feinai list --spec SPEC-001`).

Un proxy por instancia de navegador registra cada comando CDP del modelo, lo
deja pasar si está en la whitelist o si el humano lo aprueba desde un diálogo
del sistema operativo, y permite pausar al modelo.

```
chrome-devtools-mcp ──ws──▶ browser-handler-proxy 127.0.0.1:9222 ══pipe══▶ navegador (hijo)
                              ├─ log de cada comando
                              ├─ whitelist → pasa
                              ├─ resto → diálogo del SO: N / Y / A
                              └─ pausa → humano al control
```

## Funcionamiento

- **Pipe:** el proxy lanza el navegador como proceso hijo con
  `--remote-debugging-pipe` y habla CDP con él por los descriptores 3 y 4.
  El proxy es la única entrada al navegador; ambos nacen y mueren juntos.
- **Multiplexado:** varios clientes (por ejemplo, dos sesiones de Claude Code)
  comparten el pipe; el proxy renumera los mensajes y devuelve cada respuesta
  a su cliente.
- **Aprobación:** cada comando fuera de la whitelist abre un diálogo del
  sistema operativo con la instancia, el método y sus parámetros:
  - **N** — deniega; el modelo recibe "denegado por el humano".
  - **Y** — aprueba esta vez.
  - **A** — aprueba siempre: agrega el método a la whitelist.
  - Sin respuesta en 120 s: deniega.
- **Whitelist:** `~/.local/state/browser-handler/whitelist`, un método CDP por
  línea (`Dominio.metodo`, con comodín final `Dominio.prefijo*`). Se siembra
  con comandos de mantenimiento y lectura; las acciones (navegar, input,
  evaluar JS, escribir storage, screenshots) piden aprobación.
- **Log:** `~/.local/state/browser-handler/actions.jsonl`, una línea por comando
  (incluidos los de la whitelist) con la decisión.
- **Pausa:** `browser-handler pause` / `resume` o el interruptor del icono; en
  pausa todo comando recibe "humano al control".
- **Varios perfiles:** `browser-handler start [navegador] --profile NOMBRE`, un
  proxy por instancia en los puertos 9222–9231 y un servidor MCP por puerto.

## Comandos

```bash
browser-handler start chrome --profile admin   # segunda instancia, p. ej. en 9223
browser-handler stop chrome.admin | --all
browser-handler pause | resume
browser-handler whitelist [list | add <metodo> | rm <metodo>]
browser-handler actions [n]
```

## Permisos de Claude Code

| Regla | Comandos |
|---|---|
| `allow` | `start`, `stop`, `status`, `list`, `sessions`, `log`, `actions`, `pause` |
| `ask` | `resume`, `whitelist`, `clean` |

El modelo puede arrancar, consultar y pausarse; reanudarse, editar la
whitelist y borrar perfiles requieren la aprobación del humano.

## Alcance de la protección

El proxy controla todo lo que el modelo hace a través del navegador. Las
acciones del modelo en la shell las gobiernan los permisos de Claude Code.
