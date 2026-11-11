# AGENTS.md

## Worktree setup (feinai)

Tasks run in `.worktrees/<TASK>` (gitignored). The `.venv` is not versioned; from the worktree:

```bash
ln -s ../../.venv .venv
```

If a dependency from `requirements.txt` is missing:
`uv pip install --python .venv/bin/python -r requirements.txt`.

## Conventions

- The CLI is Python (`bin/browser-handler` → `browser_handler.cli`, re-executed under the `.venv`); install.sh is Bash 3.2 (macOS), `set -euo pipefail`. Test fakes are Python (`write_fake` in `tests/conftest.py`), never bash. Comments in English, low density.
- The feinai DB (`.feinai/`) is local state: it is not committed.
- Tests do not touch `~/.local/{share,state}/browser-handler`, `~/.claude` or `~/.claude.json`: use
  `BROWSER_HANDLER_STATE_DIR`, `BROWSER_HANDLER_DATA_DIR`, `BROWSER_HANDLER_CLAUDE_SETTINGS`,
  `BROWSER_HANDLER_CLAUDE_JSON` (the `~/.claude.json` read by `doctor`) and `BROWSER_HANDLER_CLAUDE_SESSIONS`
  (the `~/.claude/sessions` from which `status` and the proxy get the session name). `BROWSER_HANDLER_INSTALLED` and `BROWSER_HANDLER_HABITUAL` fix the installed browsers and the user's habitual one. `BROWSER_HANDLER_TEST_AGENT="<pid> [<pid>…]"`
  makes only those pids count as agents (several = child agent under a root one) (session instances with a fake agent).

## Default quality gates

```bash
bash -n install.sh
.venv/bin/python -m pytest tests -q
```
