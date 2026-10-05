#!/bin/bash
# Instala browser-handler (CLI en ~/.local/bin) y su icono de barra de menús (LaunchAgent al iniciar sesión).
#   ./install.sh               instala o reinstala (migra una instalación previa de chrome-dev o browser-dev)
#   ./install.sh --uninstall   quita el enlace, el LaunchAgent y los hooks/permiso de ~/.claude/settings.json
#                              (no borra perfiles ni el venv)
# Ejecutable desde cualquier carpeta: resuelve su propia ruta.
set -euo pipefail
REPO="$(cd "$(dirname "$0")" && pwd)"
LABEL="io.github.mvisca.browser-handler-menubar"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
LINK="$HOME/.local/bin/browser-handler"
DOMAIN="gui/$(id -u)"
SETTINGS="$HOME/.claude/settings.json"

# Hooks SessionStart/SessionEnd y permiso Bash(browser-handler *) en ~/.claude/settings.json; idempotente.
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
allow = d.setdefault("permissions", {}).setdefault("allow", [])
rule = "Bash(browser-handler *)"
if "Bash(browser-dev *)" in allow:
    allow.remove("Bash(browser-dev *)")
if mode == "add" and rule not in allow:
    allow.append(rule)
if mode == "remove" and rule in allow:
    allow.remove(rule)
if not allow:
    d["permissions"].pop("allow")
open(path, "w").write(json.dumps(d, indent=2, ensure_ascii=False) + "\n")
PY
}

if [ "${1:-}" = --uninstall ]; then
  claude_settings remove
  launchctl bootout "$DOMAIN/$LABEL" 2>/dev/null || true
  rm -f "$PLIST"
  [ -L "$LINK" ] && rm -f "$LINK"
  echo "browser-handler: desinstalado"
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
  echo "browser-handler: migrado desde chrome-dev"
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
  echo "browser-handler: migrado desde browser-dev"
fi

chmod +x "$REPO/bin/browser-handler"
mkdir -p "$HOME/.local/bin" "$HOME/.local/state/browser-handler" "$(dirname "$PLIST")"
ln -sfn "$REPO/bin/browser-handler" "$LINK"

if ! "$REPO/.venv/bin/python" -c 'import AppKit' 2>/dev/null; then
  uv venv -q "$REPO/.venv"
  uv pip install -q --python "$REPO/.venv/bin/python" pyobjc-framework-Cocoa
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
launchctl bootstrap "$DOMAIN" "$PLIST"
claude_settings add
echo "browser-handler: instalado (CLI: $LINK · icono: $LABEL)"
