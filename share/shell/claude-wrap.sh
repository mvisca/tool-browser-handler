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
#
# Relaunch args: the original options (with their values, learnt from `claude --help`, asked only on relaunch)
# minus -c/-r/-p, the session-id ones and those that move the session elsewhere (-w, --bg, --teleport,
# --from-pr, --cloud, --desktop); positional args (the prompt) and everything after `--` are never
# resent. If --help fails, takes over 3 s or lists no option: only --resume <sid>.
# BROWSER_HANDLER_WRAP_READY_WAIT / BROWSER_HANDLER_WRAP_HELP_WAIT override both waits (tenths of a second).

function claude {
  BROWSER_HANDLER_WRAPPED=$$ command claude "$@"
  local rc=$? rec sid a want spec req opt filtered=
  local -a keep
  keep=()
  while rec=$(_browser_handler_restart_record 2>/dev/null) && [ -n "$rec" ]; do
    if [ -z "$filtered" ]; then
      filtered=1
      spec=$(_browser_handler_claude_opts 2>/dev/null)
      if [ -n "$spec" ]; then
        req=" ${spec%%|*} "
        opt=" ${spec#*|} "
        want=
        for a in "$@"; do
          case "$want" in
            r) want=; keep+=("$a"); continue ;;
            d) want=; continue ;;
            o) want=; case "$a" in -*) ;; *) keep+=("$a"); continue ;; esac ;;
            x) want=; case "$a" in -*) ;; *) continue ;; esac ;;
          esac
          case "$a" in
            --) break ;;
            -c|--continue|-p|--print|--resume=*|--fork-session|--session-id=*) ;;
            -r|--resume) want=x ;;
            --session-id) want=d ;;
            -w|--worktree|--bg|--background|--teleport|--from-pr|--cloud|--desktop)
              case "$req" in
                *" $a "*) want=d ;;
                *) case "$opt" in *" $a "*) want=x ;; esac ;;
              esac ;;
            --worktree=*|--teleport=*|--from-pr=*|--cloud=*) ;;
            --*=*) keep+=("$a") ;;
            -?*)
              keep+=("$a")
              case "$req" in
                *" $a "*) want=r ;;
                *) case "$opt" in *" $a "*) want=o ;; esac ;;
              esac ;;
            *) ;;
          esac
        done
      fi
    fi
    sid=${rec%% *}
    echo "browser-handler: resuming with ${rec#* }" >&2
    BROWSER_HANDLER_WRAPPED=$$ command claude --resume "$sid" ${keep[@]+"${keep[@]}"}
    rc=$?
  done
  return $rc
}

# Prints "<options with a value> |<options with an optional value>" (space separated) from `claude --help`;
# nothing if it fails, outlives the help wait or lists no option.
function _browser_handler_claude_opts {
  local n=${BROWSER_HANDLER_WRAP_HELP_WAIT:-30}
  case "$n" in ''|*[!0-9]*) n=30 ;; esac
  (
    command claude --help </dev/null 2>/dev/null &
    p=$!
    (
      i=0
      while [ "$i" -lt "$n" ] && kill -0 "$p" 2>/dev/null; do
        sleep 0.1
        i=$((i + 1))
      done
      kill "$p" 2>/dev/null
    ) </dev/null >/dev/null 2>&1 &
    w=$!
    wait "$p"
    r=$?
    kill "$w" 2>/dev/null
    [ "$r" -eq 0 ] && echo "__browser_handler_help_ok__"
  ) | awk '
    /^__browser_handler_help_ok__$/ { ok = 1; next }
    /^  -/ {
      any = 1
      s = substr($0, 3); i = index(s, "  "); if (i) s = substr(s, 1, i - 1)
      k = ""; if (index(s, " <")) k = "r"; else if (index(s, " [")) k = "o"
      if (k == "") next
      n = split(s, w, /[ ,]+/)
      for (j = 1; j <= n; j++) if (w[j] ~ /^-/) { if (k == "r") r = r " " w[j]; else o = o " " w[j] }
    }
    END { if (ok && any) print r " |" o }'
}

# Prints "<sid> <color>" and consumes the record if there is a valid ready one for this shell; else nothing.
function _browser_handler_restart_record {
  local d f i=0 n sid color ts now
  d=${BROWSER_HANDLER_STATE_DIR:-}
  if [ -z "$d" ]; then
    case "${OSTYPE:-}" in linux*) [ -n "${XDG_STATE_HOME:-}" ] && d=$XDG_STATE_HOME/browser-handler ;; esac
    [ -z "$d" ] && d=$HOME/.local/state/browser-handler
  fi
  f=$d/restart/$$
  [ -f "$f" ] || [ -f "$f.ready" ] || return 0
  n=${BROWSER_HANDLER_WRAP_READY_WAIT:-30}
  case "$n" in ''|*[!0-9]*) n=30 ;; esac
  while [ ! -f "$f.ready" ] && [ "$i" -lt "$n" ]; do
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
