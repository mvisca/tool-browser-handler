# Control humano sobre el navegador del modelo

Estado: **propuesta, sin implementar** (2026-10-02). Base: `browser-dev`
(ver `README.md`). Contexto previo: `PROYECTO.md` (idea original del proxy
en el 9220), `ANALISIS.md` (CDP vs Claude in Chrome).

## Objetivo

Que el humano pueda, sobre el navegador que maneja el modelo:

1. **Ver** un log de las acciones del modelo.
2. **Pausar** al modelo de forma determinista ("humano al control").
3. **Aprobar o denegar** ciertas acciones antes de que se ejecuten.

Hoy la pausa es conversacional: el modelo decide parar y pedir algo. No
está garantizada.

## Por qué hoy no se puede

Las tools del MCP (`chrome-devtools-mcp`) hablan CDP directo con el 9222.
`browser-dev` gestiona el ciclo de vida, pero no está en el camino de las
llamadas: no puede ver ni frenar nada.

## Opción A — Hooks de Claude Code (recomendada primero)

Hook `PreToolUse` con matcher `mcp__browser-dev__.*` (y opcionalmente
`mcp__claude-in-chrome__.*`).

| Función | Cómo |
|---|---|
| Log | El hook escribe la tool y sus argumentos en `~/.local/state/browser-dev/actions.log` |
| Pausa | `browser-dev pause` / `resume` (o un interruptor en el icono) crea o borra un flag; con el flag puesto, el hook deniega con el motivo "humano al control; esperá a que reanude" |
| Variante de pausa | En lugar de denegar al instante, el hook espera hasta N s a la reanudación |
| Aprobación | Para una lista de tools (`navigate_page`, `fill_form`, `evaluate_script`…), el hook responde `ask`: Claude Code pide permiso en la terminal |
| Visibilidad | `status` y el icono muestran "en pausa (humano)" |

- Pros: determinista, log semántico (nombre de la tool + argumentos, sin
  ruido), sin servidor ni proxy, pocas líneas, reversible con `install.sh`.
- Contras: la aprobación es en la terminal, no en la página. Solo cubre
  clientes que son Claude Code.

## Opción B — Proxy CDP en el 9220

```
chrome-devtools-mcp ──ws──▶ browser-handler :9220 ──ws──▶ Chrome debug :9222
                              ├─ log de cada comando CDP
                              ├─ pausa: retiene comandos
                              └─ aprobación: overlay en la página ──binding──▶ proxy
```

`browser-dev start` arranca Chrome en el 9222 y el proxy en el 9220; el
`.mcp.json` apunta solo al 9220. El 9222 no se usa directamente.

### Mecanismo

- **Log:** cada mensaje CDP, con fecha, método y parámetros.
- **Pausa:** el proxy retiene los comandos, o responde un error CDP con el
  motivo. No hace falta un código HTTP: MCP por stdio es JSON-RPC y el
  websocket de CDP también. Si fuera HTTP, existe `423 Locked`.
- **Aprobación en la página:**
  1. El proxy retiene el comando sujeto a aprobación.
  2. Inyecta un overlay Aprobar/Denegar con `Runtime.evaluate` en un mundo
     aislado (`Page.createIsolatedWorld`): el JS de la página no lo ve ni
     lo toca.
  3. El botón llama a un binding (`Runtime.addBinding` en ese mundo), que
     vuelve al proxy como evento `Runtime.bindingCalled`.
  4. El proxy libera el comando o responde un error de denegación.

### Riesgos y mitigaciones

| Riesgo | Mitigación |
|---|---|
| El modelo clica "Aprobar" con `Input.*` | Mientras hay una aprobación pendiente, el proxy retiene todo `Input.*` del modelo: solo llega el clic humano |
| El JS de la página llama al binding | Binding solo en el mundo aislado, con nombre aleatorio por sesión |
| Granularidad: una acción del modelo = muchos comandos CDP (un clic = medir la caja + varios eventos de mouse) | Reglas por método (`Page.navigate`, `Input.*`, `Runtime.evaluate`, `Network.*`); el log crudo se agrupa o se complementa con el de la opción A |
| Timeout: Puppeteer da 180 s por comando por defecto | Responder un error claro antes del timeout ("aprobación pendiente, reintentar") en lugar de colgar |
| Plomería del protocolo | Reescribir `/json/version` y `webSocketDebuggerUrl` hacia el 9220; multiplexar las sesiones por pestaña (`sessionId`, modo flatten) |
| Ciclo de vida | El proxy nace y muere con el navegador (`stop` cierra los dos); el icono lo muestra |
| Exposición | El proxy escucha solo en `127.0.0.1`, con un token en la URL del websocket; `status` lo vigila como al 9222 |

- Pros: aprobación dentro de la página que se depura; cubre cualquier
  cliente CDP (no solo Claude Code); log completo a nivel protocolo.
- Contras: pasa de bash a un servidor con websockets (Node o Python); más
  superficie que mantener y que asegurar. Es lo que se descartó al inicio
  por sobreconstrucción.

## Recomendación

1. **Opción A**: log, pausa y aprobación en terminal.
2. **Opción B** solo si la aprobación dentro de la página es imprescindible,
   o si hay que cubrir clientes que no son Claude Code.

## Relacionado (sin implementar)

- **Varios perfiles a la vez** (p. ej. admin y user persistentes):
  `browser-dev start chrome --profile admin`, un puerto por instancia
  (9222, 9223…) y un MCP por puerto. Para identidades descartables alcanzan
  los contextos aislados de una sola instancia (`new_page` con
  `isolatedContext` en `chrome-devtools-mcp`, `newContext()` en
  Playwright), o `storageState` de Playwright para reusar logins.
- **Desafíos anti-bot** (Cloudflare Turnstile, CAPTCHA): no se automatizan
  ni se evaden. El navegador es visible: los resuelve el humano y el modelo
  sigue con la sesión validada. En sitios propios: regla WAF para la IP o un
  token de test, o staging sin desafío.
