---
name: browser-handler
description: Manejar el navegador de desarrollo de browser-handler (Chrome/Brave/Chromium aislado, detrás de un proxy con aprobación humana) vía las tools mcp__browser-handler*__. Usar cuando haya que abrir, probar, depurar o medir una web en un navegador de desarrollo (localhost, rendimiento, red, consola, emulación), cuando falten las tools mcp__browser-handler__*, o al repartir trabajo de navegador entre subagentes (mismo perfil o un perfil por agente). No usar para actuar en las cuentas reales del usuario (eso es Claude in Chrome).
---

# browser-handler

Navegador de desarrollo con perfil propio (sin las cuentas ni contraseñas del usuario). Cada comando CDP pasa por un proxy: lectura en whitelist pasa sola; acciones (navegar, clic, escribir, JS, capturas…) abren un diálogo del SO donde el humano responde N/Y/A. Todo queda en un log. Repo y README: `~/code/setup/tool-browser-handler`.

## 1. Comprobar disponibilidad

- ¿Hay tools `mcp__browser-handler__*` (o `mcp__browser-handler-<instancia>__*`) en esta sesión? → usarlas (paso 3). El navegador arranca solo al iniciar la sesión (`mcp-serve`); no hace falta `browser-handler start`.
- Si no las hay:
  1. `browser-handler mcp on <raíz del proyecto>` (pide permiso: es `ask`).
  2. Avisar al usuario: el servidor se carga en la próxima sesión de Claude Code en ese proyecto (o probar `/mcp` para reconectar). No hay forma de cargarlo en la sesión actual sin eso.
- Estado: `browser-handler status` (instancias, puertos, pausa, pendientes). Logs: `browser-handler log`; si el navegador no arrancó vía MCP, `~/.local/state/browser-handler/<instancia>.mcp-serve.log`.

## 2. Elegir el modo

**Solo (un agente, un perfil)** — lo normal. Usar las tools directamente.

**Varios subagentes, mismo perfil** — los subagentes heredan los servidores MCP de la sesión padre, así que comparten navegador y perfil (cookies, sesiones).
- Cada subagente abre su propia pestaña (`new_page`) y trabaja solo en ella (`select_page` con su id antes de cada bloque de acciones); nunca cerrar pestañas ajenas.
- Los diálogos de aprobación son de a uno para todos: más agentes = cola de aprobaciones. Agrupar acciones y evitar pasos innecesarios.

**Un perfil por agente** — cuando los agentes necesitan sesiones aisladas (p. ej. usuario normal vs admin).
1. Por perfil: `browser-handler start <navegador> --profile <nombre>` (asigna puerto fijo la primera vez; instancia `chrome.<nombre>`).
2. `browser-handler mcp on <proyecto> --instance chrome.<nombre>` → servidor `browser-handler-chrome-<nombre>`, tools `mcp__browser-handler-chrome-<nombre>__*`.
3. Un agente por perfil en `.claude/agents/<nombre>.md` con `tools:` limitado a las tools de SU servidor (listarlas una a una), así el aislamiento lo impone Claude Code.
4. Recargar la sesión (los servidores nuevos se cargan al iniciar). Coste: cada servidor suma sus definiciones de tools al contexto.
- Puertos: `browser-handler ports` (fijos por nombre; ocupado → `start` falla, nunca cambia de puerto).

## 3. Trabajar con el proxy

- Lectura (`list_pages`, `take_snapshot`, red, consola…) suele pasar sin diálogo. Preferir `take_snapshot` a capturas.
- Antes de una acción que abrirá diálogo, decir en una línea qué se va a hacer, para que el humano sepa qué aprueba.
- Errores del proxy (vienen como error de la tool, `browser-handler: <motivo>`):
  - `denegado por el humano` → no reintentar; preguntar o cambiar de enfoque.
  - `humano al control (pausa)` → detenerse y esperar a que el usuario reanude. No ejecutar `resume`.
  - `sin respuesta del humano (timeout)` → avisar al usuario antes de reintentar.
- Historial de decisiones: `browser-handler actions [n]`.

## 4. Límites (no negociables)

- Nunca saltarse el proxy: no editar `~/.local/state/browser-handler/*` (paused, whitelist, ports, instances), no matar el proxy ni el navegador con `kill`, no lanzar navegadores con `--remote-debugging-port`, no hablar CDP directo, no usar osascript sobre el diálogo.
- `resume`, `whitelist`, `clean`, `ports` y `mcp` solo a pedido del usuario (son `ask`).
- Para actuar en las cuentas reales del usuario se usa Claude in Chrome, no esto (ver `BACKENDS.md` del repo).
