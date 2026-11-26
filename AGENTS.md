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
- Plugin releases: Claude Code updates an installed plugin only when `version` in `.claude-plugin/plugin.json` changes
  (same version = no update, even with new commits). Bump it (semver) together with `version` in `pyproject.toml`
  (a test keeps them equal) in the commit that publishes a release.
- Tests do not touch `~/.local/{share,state}/browser-handler`, `~/.claude` or `~/.claude.json`: use
  `BROWSER_HANDLER_STATE_DIR`, `BROWSER_HANDLER_DATA_DIR`, `BROWSER_HANDLER_CLAUDE_SETTINGS`,
  `BROWSER_HANDLER_CLAUDE_PLUGINS` (the `installed_plugins.json` read to detect the plugin install), `BROWSER_HANDLER_CLAUDE_JSON` (the `~/.claude.json` read by `doctor`) and `BROWSER_HANDLER_CLAUDE_SESSIONS`
  (the `~/.claude/sessions` from which `status` and the proxy get the session name), `BROWSER_HANDLER_SHELL_RC`
  (os.pathsep list of rc files setup edits for the claude shell wrapper, instead of `~/.zshrc` and `~/.bashrc`). `BROWSER_HANDLER_INSTALLED` and `BROWSER_HANDLER_HABITUAL` fix the installed browsers and the user's habitual one; `BROWSER_HANDLER_APPEARANCE=dark|light` fixes the OS light/dark preference. `BROWSER_HANDLER_TEST_AGENT="<pid> [<pid>…]"`
  makes only those pids count as agents (several = child agent under a root one) (session instances with a fake agent).
  `BROWSER_HANDLER_NO_PROC_SCAN=1` skips the scan for foreign debugging ports; `BROWSER_HANDLER_LOG_FLUSH` (seconds, default 1.2) shortens the grouping of whitelisted lines in the action log; `BROWSER_HANDLER_PORT_BASE` moves the
  fixed ports (9222…) so tests never collide with a real instance.
- Tests that cannot run on an OS are skipped with `pytest.mark.skipif(..., reason=...)`, never silently.
- Platform code goes in `lib/browser_handler/osl/` with injectable platform/env/home/runner, so all three OS are
  tested on any host.

## Default quality gates

```bash
.venv/bin/python -m py_compile bin/browser-handler   # Python launcher (bash -n no longer applies)
bash -n install.sh
.venv/bin/python -m pytest tests -q
```

## Linux: suite in the `linux-gui` container

Ubuntu 24.04 with chromium, zenity, node and a KDE Plasma (X11) desktop on `DISPLAY=:1`; defined in
`~/code/setup/linux-vm-mv` (`make up`, `make app`). Python deps go in a venv inside the
copy (nothing system-wide); on Linux the venv uses `--system-site-packages` so the tray sees the system PyGObject.

```bash
docker exec -u dev linux-gui mkdir -p /home/dev/bh
git archive HEAD | docker exec -i -u dev linux-gui tar -x -C /home/dev/bh
docker exec -u dev -w /home/dev/bh linux-gui bash -c \
  'python3 -m venv --system-site-packages .venv && .venv/bin/pip install -q -r requirements.txt \
   && .venv/bin/python -m pytest tests -q'
docker exec -u dev linux-gui rm -rf /home/dev/bh   # remove the copy afterwards
```

The automated suite runs in the throwaway copy above and never touches the container's real install. The real
install is the manual test environment: browser-handler as a plugin (marketplace `mvisca-tfs` added from the local
clone `/home/dev/code/setup/tool-browser-handler`, no manual install). Update it only for a manual check, by
bundle (no network):

```bash
git bundle create /tmp/bh.bundle main
docker cp /tmp/bh.bundle linux-gui:/tmp/bh.bundle
docker exec -u dev -w /home/dev/code/setup/tool-browser-handler linux-gui bash -c \
  'export PATH=$HOME/.local/bin:$PATH; git pull --ff-only /tmp/bh.bundle main \
   && claude plugin marketplace update mvisca-tfs \
   && claude plugin update browser-handler@mvisca-tfs'
```

Its desktop is at http://localhost:6080 (noVNC); Claude Code is logged in there, with Konsole and Terminator.
`xdotool` and ImageMagick (`import -window root`) drive and capture it; do not drive it while the user is using it.

## Windows

No local machine: `.github/workflows/tests.yml` runs the suite on `windows-latest`, **manual only**
(`workflow_dispatch`). Do not trigger it nor push for it without the user's explicit approval. Notes: `.py` files
are not executable (tests run the CLI through `sys.executable`, fakes get a `.cmd` shim), `npx` is `npx.cmd`,
the proxy uses `--remote-debugging-io-pipes` with inherited handles, autostart is the HKCU Run value.
