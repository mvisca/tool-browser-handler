# Proyecto candidato: browser-handler ("super browser skill")

Estado (2026-10-02): **brief original, superado en parte.** Implementado como `browser-dev`
(ver `README.md`): gestión del navegador dev, icono de barra, hooks de sesión, sin proxy.
El proxy del 9220 quedó como opción B de `CONTROL-HUMANO.md`.
Contexto y evidencia: `ANALISIS.md`. Material de partida completo:
`reference/browser-cdp-original.md`.

## Objetivo

Una skill + un proxy MCP que decidan por tarea qué backend de navegador usar y
gestionen el ciclo de vida del navegador de desarrollo.

1. **Skill de decisión** — discrimina CDP vs Claude in Chrome según la tarea
   (matriz de `ANALISIS.md` §5).
2. **Proxy MCP local** — un único punto de entrada que enruta a:
   - `9222`: Chrome/Brave dev con CDP (perfil aparte).
   - `9221`: plugin propio (ver Fase 2), si no se puede llegar a Claude in Chrome.
3. **Gestión del 9222**: abrir/cerrar, estado, PID, perfil.
4. **Gestión de cookies y sesiones** de la instancia dev.

## Hecho clave por resolver primero (viabilidad)

¿Se puede proxyar Claude in Chrome? **Hipótesis: no por puerto.** La extensión
no expone un puerto CDP; la comunicación con Claude Code pasa por el canal de
la propia extensión/cuenta Anthropic (autenticada), no por un endpoint local
que se pueda reenviar. **[VERIFICAR]** antes de diseñar: inspeccionar cómo
conecta (native messaging, websocket local, relay remoto) sin romper términos
ni saltar su capa de permisos. Si no hay ruta local legítima, se descarta el
proxy hacia Claude in Chrome y se pasa a Fase 2. Nota: no se debe eludir la
autenticación ni las reglas de seguridad de esa extensión.

## Arquitectura propuesta

```
Claude Code ──MCP──▶ browser-handler (proxy, 127.0.0.1:9220)
                        ├─▶ 9222  Chrome/Brave dev (CDP, perfil dedicado)
                        └─▶ 9221  plugin propio (extensión + bridge)  [Fase 2]
```

Diseño "estilo depurador": 9220 es el punto único; los puertos de detrás
nunca se documentan ni se usan directamente.

### Componentes

- **router**: decide backend por herramienta/tarea o por parámetro explícito.
- **lifecycle**: `dev_start`, `dev_stop`, `dev_status`. Lanza con
  `--remote-debugging-port=9222 --user-data-dir=<perfil dedicado>`; guarda el
  PID y cierra por PID (no `pkill -f`). macOS: ruta de app en
  `/Applications`, no snap.
- **sessions/cookies**: vía CDP `Network.getAllCookies`, `Network.setCookies`,
  `Storage.clearDataForOrigin`; listar pestañas/targets; exportar e importar
  estado por sitio; borrar por dominio.
- **guardas**: enlace solo a `127.0.0.1`; token de autenticación en el proxy;
  allowlist de orígenes; log de acciones; nunca `--remote-debugging-address`.
- **MCP**: reexpone (o envuelve) `chrome-devtools-mcp` apuntando a 9220 y
  añade tools propias (`dev_start/stop/status`, `cookies_*`, `sessions_*`,
  `pick_backend`).

## Fase 2 — Plugin propio (si Claude in Chrome no es proxyable)

Extensión propia que use `chrome.debugger`/scripting y hable con el proxy por
un puerto local (9221, websocket o native messaging). Ventaja: opera en el
perfil real del usuario sin abrir 9222. Coste: mantener una extensión, permisos
amplios, revisión de seguridad. Es equivalente funcional a Claude in Chrome
pero bajo control propio.

## Entregables

1. Skill `browser-handler` (SKILL.md con matriz de decisión y reglas).
2. Servidor proxy + MCP (lenguaje a decidir; Node por afinidad con
   `chrome-devtools-mcp`).
3. Scripts de ciclo de vida macOS (Chrome y Brave).
4. Plugin/extensión (solo si Fase 1 lo requiere).
5. Config de MCP **por proyecto** (`.mcp.json`), nunca global.

## Preguntas abiertas

- ¿Brave o Chrome como instancia dev en esta Mac? Verificar que respeta
  `--remote-debugging-port` con `--user-data-dir` propio.
- ¿Cuánto cuesta en tokens tener cargado el MCP proxy vs los dos por
  separado? Medir.
- ¿Cookies: solo dev o también importar desde el perfil real? (riesgo: sacar
  credenciales del perfil real; requiere decisión explícita del usuario.)
- Nombre del directorio: se creó como `browser-handler` (el pedido decía
  "brower-handler", asumido typo).

## Próximos pasos sugeridos

1. Prueba de viabilidad: lanzar el navegador dev en macOS con perfil propio y
   confirmar `curl 127.0.0.1:9222/json/version`.
2. Investigar el canal de Claude in Chrome (decide Fase 2).
3. Prototipo del router + `dev_start/stop`.
4. Skill con la matriz de decisión.
