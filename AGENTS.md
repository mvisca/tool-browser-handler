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
- Los tests no tocan `~/.local/{share,state}/browser-handler` ni `~/.claude`: usar
  `BROWSER_HANDLER_STATE_DIR`, `BROWSER_HANDLER_DATA_DIR` y `BROWSER_HANDLER_CLAUDE_SETTINGS`.

## Quality gates por defecto

```bash
bash -n bin/browser-handler && bash -n install.sh
.venv/bin/python -m pytest tests -q
```
