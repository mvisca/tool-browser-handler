#!/bin/bash
# Instala browser-handler (CLI en ~/.local/bin) y su icono de barra de menús (LaunchAgent al iniciar sesión).
#   ./install.sh               instala o reinstala (migra una instalación previa de chrome-dev o browser-dev)
#   ./install.sh --uninstall   quita el enlace, el LaunchAgent y los hooks/permisos de ~/.claude/settings.json
#                              (no borra perfiles ni el venv)
#   ./install.sh --settings-only [add|remove]   solo hooks/permisos de Claude Code (tests)
# Ejecutable desde cualquier carpeta: resuelve su propia ruta.
set -euo pipefail
REPO="$(cd "$(dirname "$0")" && pwd)"
LABEL="io.github.mvisca.browser-handler-menubar"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LINK="$HOME/.local/bin/browser-handler"
SKILL_LINK="$HOME/.claude/skills/browser-handler"   # skill global, versionada en skills/ del repo
DOMAIN="gui/$(id -u)"
SETTINGS="${BROWSER_HANDLER_CLAUDE_SETTINGS:-$HOME/.claude/settings.json}"

# Hooks SessionStart/SessionEnd y permisos allow/ask de browser-handler en ~/.claude/settings.json; idempotente.
# add | remove. Conserva el resto del fichero y su formato (indent 2).
claude_settings() {
  [ -f "$SETTINGS" ] || { [ "$1" = add ] && echo '{}' >"$SETTINGS" || return 0; }
  /usr/bin/python3 - "$1" "$SETTINGS" "$LINK" <<'PY'
import json, sys
mode, path, link = sys.argv[1:]
d = json.load(open(path))
hooks = d.setdefault("hooks", {})
for event, arg in (("SessionStart", "session-start"), ("SessionEnd", "session-end")):
    cmd = f"{link} {arg}"
    old = f"{link[:-len('browser-handler')]}browser-dev {arg}"  # nombre anterior
    groups = [g for g in hooks.get(event, [])
              if not any(h.get("command") in (cmd, old) for h in g.get("hooks", []))]
    if mode == "add":
        groups.append({"hooks": [{"type": "command", "command": cmd, "timeout": 10}]})
    if groups:
        hooks[event] = groups
    else:
        hooks.pop(event, None)
# Consultas y arranque sin prompt; lo que relaja la protección o escribe config, con prompt.
rules = {
    "allow": ["start", "stop", "status", "list", "sessions", "log", "actions", "pause"],
    "ask": ["resume", "whitelist", "clean", "mcp", "ports"],
}
perms = d.setdefault("permissions", {})
for kind, subs in rules.items():
    lst = perms.setdefault(kind, [])
    new = [f"Bash(browser-handler {s}*)" for s in subs]
    old = ["Bash(browser-dev *)", "Bash(browser-handler *)"]  # reglas anteriores
    lst[:] = [r for r in lst if r not in new + old]
    if mode == "add":
        lst.extend(new)
    if not lst:
        perms.pop(kind)
if not perms:
    d.pop("permissions")
if not hooks:
    d.pop("hooks")
open(path, "w").write(json.dumps(d, indent=2, ensure_ascii=False) + "\n")
PY
}

if [ "${1:-}" = --settings-only ]; then
  case "${2:-add}" in add|remove) ;; *) echo "usage: $0 --settings-only [add|remove]" >&2; exit 2 ;; esac
  mkdir -p "$(dirname "$SETTINGS")"
  claude_settings "${2:-add}"
  exit 0
fi

if [ "${1:-}" = --uninstall ]; then
  claude_settings remove
  if [ "$(uname)" = Darwin ]; then
    launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
    rm -f "$PLIST"
  fi
  [ -L "$LINK" ] && rm -f "$LINK"
  [ -L "$SKILL_LINK" ] && rm -f "$SKILL_LINK"
  echo "browser-handler: uninstalled"
  exit 0
fi

# Migración desde chrome-dev: cerrar su instancia, mover el perfil a browser-handler/chrome, quitar lo viejo.
OLD_LABEL="io.github.mvisca.chrome-dev-menubar"
if [ -f "$HOME/.local/state/chrome-dev/pid" ] || [ -e "$HOME/.local/share/chrome-dev" ]; then
  launchctl bootout "$DOMAIN/$OLD_LABEL" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/$OLD_LABEL.plist"
  old_pid=$(cat "$HOME/.local/state/chrome-dev/pid" 2>/dev/null || true)
  if [ -n "$old_pid" ] && ps -p "$old_pid" -ww -o command= | grep -qF -- "--user-data-dir=$HOME/.local/share/chrome-dev/profile"; then
    kill -TERM "$old_pid"
    for _ in $(seq 1 20); do kill -0 "$old_pid" 2>/dev/null || break; sleep 0.5; done
  fi
  if [ -d "$HOME/.local/share/chrome-dev/profile" ] && [ ! -e "$HOME/.local/share/browser-handler/chrome" ]; then
    mkdir -p "$HOME/.local/share/browser-handler"
    mv "$HOME/.local/share/chrome-dev/profile" "$HOME/.local/share/browser-handler/chrome"
  fi
  rmdir "$HOME/.local/share/chrome-dev" 2>/dev/null || true
  rm -rf "$HOME/.local/state/chrome-dev"
  [ -L "$HOME/.local/bin/chrome-dev" ] && rm -f "$HOME/.local/bin/chrome-dev"
  echo "browser-handler: migrated from chrome-dev"
fi

# Migración desde browser-dev (nombre anterior): cerrar su instancia, mover perfiles y estado, quitar lo viejo.
OLD_LABEL="io.github.mvisca.browser-dev-menubar"
OLD_SHARE="$HOME/.local/share/browser-dev"
OLD_STATE="$HOME/.local/state/browser-dev"
if [ -e "$OLD_SHARE" ] || [ -e "$OLD_STATE" ] || [ -f "$HOME/Library/LaunchAgents/$OLD_LABEL.plist" ]; then
  launchctl bootout "$DOMAIN/$OLD_LABEL" 2>/dev/null || true
  rm -f "$HOME/Library/LaunchAgents/$OLD_LABEL.plist"
  old_pid=$(cut -d' ' -f1 "$OLD_STATE/pid" 2>/dev/null || true)
  if [ -n "$old_pid" ] && ps -p "$old_pid" -ww -o command= | grep -qF -- "--user-data-dir=$OLD_SHARE/"; then
    kill -TERM "$old_pid"
    for _ in $(seq 1 20); do kill -0 "$old_pid" 2>/dev/null || break; sleep 0.5; done
    rm -f "$OLD_STATE/pid"
  fi
  if [ -d "$OLD_SHARE" ] && [ ! -e "$HOME/.local/share/browser-handler" ]; then
    mv "$OLD_SHARE" "$HOME/.local/share/browser-handler"
  fi
  if [ -d "$OLD_STATE" ] && [ ! -e "$HOME/.local/state/browser-handler" ]; then
    mv "$OLD_STATE" "$HOME/.local/state/browser-handler"
  fi
  rm -rf "$OLD_SHARE" "$OLD_STATE"
  [ -L "$HOME/.local/bin/browser-dev" ] && rm -f "$HOME/.local/bin/browser-dev"
  echo "browser-handler: migrated from browser-dev"
fi

chmod +x "$REPO/bin/browser-handler"
for f in browser-handler-proxy browser-handler-approve; do
  [ -f "$REPO/bin/$f" ] && chmod +x "$REPO/bin/$f"
done
mkdir -p "$HOME/.local/bin" "$HOME/.local/state/browser-handler"
[ "$(uname)" = Darwin ] && mkdir -p "$(dirname "$PLIST")"
ln -sfn "$REPO/bin/browser-handler" "$LINK"
mkdir -p "$(dirname "$SKILL_LINK")"
[ -e "$SKILL_LINK" ] && [ ! -L "$SKILL_LINK" ] || ln -sfn "$REPO/skills/browser-handler" "$SKILL_LINK"

if command -v uv >/dev/null 2>&1; then
  [ -x "$REPO/.venv/bin/python" ] || uv venv -q "$REPO/.venv"
  uv pip install -q --python "$REPO/.venv/bin/python" -r "$REPO/requirements.txt"
else
  [ -x "$REPO/.venv/bin/python" ] || python3 -m venv "$REPO/.venv"
  "$REPO/.venv/bin/pip" install -q -r "$REPO/requirements.txt"
fi

# Linux: sin icono de barra de menús ni LaunchAgent; el diálogo de aprobación usa zenity.
if [ "$(uname)" != Darwin ]; then
  claude_settings add
  echo "browser-handler: installed (CLI: $LINK)"
  exit 0
fi

# KeepAlive solo si muere con error: "Salir del icono" lo deja cerrado hasta el próximo login.
cat >"$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$LABEL</string>
  <key>ProgramArguments</key>
  <array>
    <string>$REPO/.venv/bin/python</string>
    <string>$REPO/bin/browser-handler-menubar</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>StandardErrorPath</key><string>$HOME/.local/state/browser-handler/menubar.log</string>
</dict>
</plist>
EOF

launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
# bootout es asíncrono: bootstrap antes de que se descargue falla con "5: Input/output error"
for i in $(seq 1 20); do launchctl print "$DOMAIN/$LABEL" >/dev/null 2>&1 || break; sleep 0.25; done
for i in 1 2 3; do launchctl bootstrap "$DOMAIN" "$PLIST" 2>/dev/null && break; sleep 1; done \
  || launchctl bootstrap "$DOMAIN" "$PLIST"
# Relanza el icono para que use el código recién instalado; no falla si el agente no quedó cargado.
launchctl kickstart -k "$DOMAIN/$LABEL" 2>/dev/null || true
claude_settings add
echo "browser-handler: installed (CLI: $LINK · icon: $LABEL)"
