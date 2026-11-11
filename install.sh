#!/bin/bash
# Thin wrapper (macOS/Linux): creates the repo's .venv (uv, else python3; on Linux the system python3
# with system site-packages), installs requirements and runs
# `browser-handler setup`, which does the actual install (CLI link, skill, hooks, icon autostart).
#   ./install.sh                                install or reinstall (migrates older installs)
#   ./install.sh --uninstall                    browser-handler uninstall (keeps profiles and the venv)
#   ./install.sh --settings-only [add|remove]   only Claude Code hooks/permissions
set -euo pipefail
REPO="$(cd "$(dirname "$0")" && pwd)"
PY="$REPO/.venv/bin/python"

# Linux: the tray icon needs the system's PyGObject (gi), which is not on PyPI as a wheel: the venv sees
# the system site-packages and is built on the system python3 (where gi lives).
SYS=()
[ "$(uname -s)" = Linux ] && SYS=(--system-site-packages)
if [ ! -x "$PY" ]; then
  if [ "${#SYS[@]}" -gt 0 ] && command -v python3 >/dev/null 2>&1 \
       && python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
    python3 -m venv "${SYS[@]}" "$REPO/.venv"
  elif command -v uv >/dev/null 2>&1; then
    uv venv -q --python '>=3.10' ${SYS[@]+"${SYS[@]}"} "$REPO/.venv"
  elif command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))'; then
    python3 -m venv "$REPO/.venv"
  else
    echo "browser-handler: needs Python >= 3.10" >&2
    exit 1
  fi
fi
if command -v uv >/dev/null 2>&1; then
  uv pip install -q --python "$PY" -r "$REPO/requirements.txt"
else
  "$PY" -m pip install -q -r "$REPO/requirements.txt"
fi

case "${1:-}" in
  --uninstall) shift; exec "$PY" "$REPO/bin/browser-handler" uninstall "$@" ;;
  *) exec "$PY" "$REPO/bin/browser-handler" setup "$@" ;;
esac
