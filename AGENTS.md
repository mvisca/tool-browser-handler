# AGENTS.md

## Setup del worktree (feinai)

Las tasks corren en `.worktrees/<TASK>` (gitignored). El `.venv` no se versiona; desde el worktree:

```bash
ln -s ../../.venv .venv
```

Si falta una dependencia de `requirements.txt`:
`uv pip install --python .venv/bin/python -r requirements.txt`.

## Convenciones

- Bash 3.2 (macOS), `set -euo pipefail`; Python del `.venv` (uv). Comentarios en castellano, densidad baja.
- La DB de feinai (`.feinai/`) es estado local: no se commitea.
- Los tests no tocan `~/.local/{share,state}/browser-handler`, `~/.claude` ni `~/.claude.json`: usar
  `BROWSER_HANDLER_STATE_DIR`, `BROWSER_HANDLER_DATA_DIR`, `BROWSER_HANDLER_CLAUDE_SETTINGS`,
  `BROWSER_HANDLER_CLAUDE_JSON` (el `~/.claude.json` que lee `doctor`) y `BROWSER_HANDLER_CLAUDE_SESSIONS`
  (el `~/.claude/sessions` del que `status` y el proxy sacan el nombre de la sesión). `BROWSER_HANDLER_TEST_AGENT="<pid> [<pid>…]"`
  hace que solo esos pids cuenten como agentes (varios = agente hijo bajo uno raíz) (instancias de sesión con un agente falso).

## Quality gates por defecto

```bash
bash -n bin/browser-handler && bash -n install.sh
.venv/bin/python -m pytest tests -q
```
