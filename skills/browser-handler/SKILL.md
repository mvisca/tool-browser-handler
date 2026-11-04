---
name: browser-handler
description: Manejar el navegador de desarrollo de browser-handler (Chrome/Brave/Chromium aislado, detrás de un proxy con aprobación humana) vía las tools mcp__browser-handler*__. Usar cuando haya que abrir, probar, depurar o medir una web en un navegador de desarrollo (localhost, rendimiento, red, consola, emulación), cuando falten las tools mcp__browser-handler__*, cuando una tool del navegador dé error o timeout, o al repartir trabajo de navegador entre subagentes. No usar para actuar en las cuentas reales del usuario (eso es Claude in Chrome).
---

# browser-handler

Navegador de desarrollo con perfil propio (sin las cuentas ni contraseñas del usuario). Cada comando CDP pasa por un proxy: lectura en whitelist pasa sola; acciones (navegar, clic, escribir, JS, capturas…) abren un diálogo del SO donde el humano responde N/Y/A. Todo queda en un log. Repo y README: `~/code/setup/tool-browser-handler`.

## 1. Comprobar disponibilidad

- Un solo servidor: `browser-handler`, tools `mcp__browser-handler__*`. ¿Están en esta sesión? → usarlas (paso 3).
- Cada sesión de agente tiene su propia instancia: `<navegador por defecto>.s<pid del agente>` (p. ej. `brave.s4821`). Arranca sola al iniciar la sesión; no hace falta `browser-handler start`.
- La instancia de sesión es efímera: perfil nuevo, puerto libre de 9225–9231. Al cerrar la sesión se borran el perfil y el puerto. Otras sesiones no la ven. La pestaña 1 (nombre de la sesión) es del proxy y no aparece en `list_pages`: no buscarla ni cerrarla.
- Si no hay tools `mcp__browser-handler__*`:
  1. `browser-handler mcp on <raíz del proyecto>`, sin `--instance` (es lo recomendado). Pide permiso: es `ask`.
  2. Avisar al usuario: el servidor se carga en la próxima sesión de Claude Code en ese proyecto (o probar `/mcp` para reconectar). No hay forma de cargarlo en la sesión actual sin eso.
- Estado: `browser-handler status` (instancias, puertos, pausa, pendientes). Diagnóstico: `browser-handler doctor` (sección 4).

## 2. Elegir el modo

**Solo (un agente)** — lo normal. Usar las tools directamente. La sesión ya está aislada de las demás.

**Varios subagentes, misma instancia** — los subagentes heredan el servidor MCP de la sesión padre, así que comparten su instancia y su perfil (cookies, sesiones).
- Cada subagente abre su propia pestaña (`new_page`) y trabaja solo en ella (`select_page` con su id antes de cada bloque de acciones); nunca cerrar pestañas ajenas.
- Los diálogos de aprobación son de a uno para todos: más agentes = cola de aprobaciones. Agrupar acciones y evitar pasos innecesarios.

**Perfiles compartidos con nombre** — opcional. Ya no hace falta para aislar sesiones. Sirve cuando varios agentes necesitan perfiles distintos y fijos (p. ej. usuario normal vs admin).
1. Por perfil: `browser-handler start <navegador> --profile <nombre>` (instancia `chrome.<nombre>`; recibe un puerto de 9225–9231 la primera vez y lo conserva).
2. `browser-handler mcp on <proyecto> --instance chrome.<nombre>` → servidor `browser-handler-chrome-<nombre>`, tools `mcp__browser-handler-chrome-<nombre>__*`.
3. Un agente por perfil en `.claude/agents/<nombre>.md` con `tools:` limitado a las tools de SU servidor (listarlas una a una), así el aislamiento lo impone Claude Code.
4. Recargar la sesión (los servidores nuevos se cargan al iniciar). Coste: cada servidor suma sus definiciones de tools al contexto.
- Puertos: `browser-handler ports`. Los perfiles con nombre restan puertos a las sesiones (7 en total, compartidos).

## 3. Trabajar con el proxy

- Lectura (`list_pages`, `take_snapshot`, red, consola…) suele pasar sin diálogo. Preferir `take_snapshot` a capturas.
- **Timeouts:** las acciones que pueden pedir aprobación (navegar, clic, teclas, JS, capturas) se llaman con timeout ≥ 130000 ms cuando la tool lo admite (p. ej. `timeout: 130000` en `navigate_page` o `wait_for`). El diálogo espera hasta 120 s; con un timeout menor la tool falla antes de que el humano responda.
- Antes de una acción que abrirá diálogo, decir en una línea qué se va a hacer, para que el humano sepa qué aprueba.
- **Login:** el perfil de la sesión es efímero y empieza sin sesiones iniciadas. Para un sitio con login, pedir al humano que inicie sesión en la ventana de la instancia y esperar a que lo confirme. Nunca pedir, escribir ni rellenar credenciales.
- Errores del proxy (vienen como error de la tool, `browser-handler: <motivo>`):
  - `denegado por el humano` → no reintentar; preguntar o cambiar de enfoque.
  - `humano al control (pausa)` → detenerse y esperar a que el usuario reanude. No ejecutar `resume`.
  - `sin respuesta del humano (timeout)` → avisar al usuario antes de reintentar.
- Historial de decisiones: `browser-handler actions [n]`.

## 4. Si algo falla

Ante cualquier error o timeout de una tool que no sea uno de los tres de arriba, ejecutar `browser-handler doctor` **antes de reintentar**. No reintentar a ciegas.

- Sin `--instance` revisa la instancia de esta sesión (si está en marcha; si no, la por defecto). Con `--instance N`, esa.
- Imprime una línea por comprobación: navegador instalado, `npx`, proxy vivo, `/json/version` en ≤ 2 s, pausa, aprobaciones pendientes (con el método), solicitudes sin decisión en el log, MCP registrado en el cwd e icono.
  - `OK` → bien.
  - `FALLA … → <acción>` → seguir esa acción. Si la acción es del humano (responder el diálogo, quitar la pausa, reabrir la sesión), avisarle y esperar.
  - `AVISO` → informativo; no bloquea.
- Sale con 1 si hay alguna `FALLA`, con 0 si no.
- Si todo da `OK` y la tool siguió fallando, contar al usuario el error y la salida de `doctor`.
- Logs: `browser-handler log`; si la instancia no arrancó, `~/.local/state/browser-handler/<instancia>.mcp-serve.log` (ahí también queda anotado si no se identificó al agente y se usó la instancia por defecto).

## 5. Límites (no negociables)

- Nunca saltarse el proxy: no editar `~/.local/state/browser-handler/*` (paused, whitelist, ports, instances), no matar el proxy ni el navegador con `kill`, no lanzar navegadores con `--remote-debugging-port`, no hablar CDP directo, no usar osascript sobre el diálogo.
- `resume`, `whitelist`, `clean`, `ports` y `mcp` solo a pedido del usuario (son `ask`).
- `doctor` es de solo lectura: no arranca, para ni borra nada. Se puede usar siempre que haga falta. No está en los permisos `allow` de `install.sh`, así que Claude Code puede pedir al usuario que lo apruebe.
- Para actuar en las cuentas reales del usuario se usa Claude in Chrome, no esto (ver `BACKENDS.md` del repo).
