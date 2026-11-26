# browser-handler: `claude` shell function (zsh and bash ≥ 3.2), sourced from ~/.zshrc / ~/.bashrc by
# `browser-handler setup` (opt-in). It runs the real claude untouched; after it exits, it relaunches it with
# --resume only if browser-handler left a restart record for this shell.
#
# Restart record (written by `browser-handler restart-session`):
#   <state>/restart/<shell pid>         one line "<session id> <color> <epoch seconds>"
#   <state>/restart/<shell pid>.ready   the same file renamed once the color is in the transcript
#   <state> = $BROWSER_HANDLER_STATE_DIR, else $XDG_STATE_HOME/browser-handler (Linux), else
#             ~/.local/state/browser-handler; <shell pid> = BROWSER_HANDLER_WRAPPED in claude's environment.
# Valid: session id [0-9a-f-]{36}, color [A-Za-z0-9_-]+, epoch < 60 s old. The wrapper waits up to 3 s for
# .ready and deletes the record when it uses it or gives up on it (a later rename by the writer then fails).

function claude {
  BROWSER_HANDLER_WRAPPED=$$ command claude "$@"
  local rc=$? rec sid a skip=
  local -a keep
  keep=()
  while rec=$(_browser_handler_restart_record 2>/dev/null) && [ -n "$rec" ]; do
    if [ -z "$skip" ]; then
      skip=0
      for a in "$@"; do
        if [ "$skip" = 1 ]; then
          skip=0
          case "$a" in -*) ;; *) continue ;; esac
        fi
        case "$a" in
          -c|--continue|-p|--print|--resume=*) ;;
          -r|--resume) skip=1 ;;
          *) keep+=("$a") ;;
        esac
      done
    fi
    sid=${rec%% *}
    echo "browser-handler: resuming with ${rec#* }" >&2
    BROWSER_HANDLER_WRAPPED=$$ command claude --resume "$sid" ${keep[@]+"${keep[@]}"}
    rc=$?
  done
  return $rc
}

# Prints "<sid> <color>" and consumes the record if there is a valid ready one for this shell; else nothing.
function _browser_handler_restart_record {
  local d f i=0 sid color ts now
  d=${BROWSER_HANDLER_STATE_DIR:-}
  if [ -z "$d" ]; then
    case "${OSTYPE:-}" in linux*) [ -n "${XDG_STATE_HOME:-}" ] && d=$XDG_STATE_HOME/browser-handler ;; esac
    [ -z "$d" ] && d=$HOME/.local/state/browser-handler
  fi
  f=$d/restart/$$
  [ -f "$f" ] || [ -f "$f.ready" ] || return 0
  while [ ! -f "$f.ready" ] && [ "$i" -lt 30 ]; do
    sleep 0.1
    i=$((i + 1))
  done
  if [ ! -f "$f.ready" ]; then
    rm -f "$f"
    return 0
  fi
  read -r sid color ts < "$f.ready"
  rm -f "$f.ready" "$f"
  [ "${#sid}" -eq 36 ] || return 0
  case "$sid" in *[!0-9a-f-]*) return 0 ;; esac
  case "$color" in ''|*[!A-Za-z0-9_-]*) return 0 ;; esac
  case "$ts" in ''|*[!0-9]*) return 0 ;; esac
  now=$(date +%s)
  [ $((now - ts)) -lt 60 ] || return 0
  sleep 0.5
  echo "$sid $color"
}
