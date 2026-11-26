"""restart-session: closes a Claude Code session running under the shell wrapper (share/shell/claude-wrap.sh) and
lets the wrapper reopen it with --resume in the same pane, with a color written into its transcript.

State (all under $STATE):
  sessions/<sid>             line 2 "wrapped <shell pid>" when the session-start hook saw BROWSER_HANDLER_WRAPPED
  activity/<claude pid>      "busy" (UserPromptSubmit) or "idle" (Stop, SessionStart); missing = busy
  restart-pending/<pid>      a --when-idle request ("<color>" or empty), run by the Stop hook
  restart/<shell pid>        the record the wrapper reads: "<sid> <color> <epoch>", renamed to .ready when done"""
import contextlib
import json
import os
import re
import signal
import sys
import time

from ..colors import PALETTE, read_frame_color
from ..osl import procs
from .common import BROWSERS, load_config, say
from .sessions import _claude_session_json, _jfield, _read_session_file, transcript_path

WAIT = 10  # s for claude to exit after SIGTERM
SID_RE = re.compile(r"[0-9a-f-]{36}")
USAGE = "usage: browser-handler restart-session [--pid <claude pid>] [--color <name>] [--when-idle]"


def _windows():
    return os.name == "nt"


def _err(msg):
    sys.stdout.flush()
    print(f"browser-handler: {msg}", file=sys.stderr, flush=True)


def _atomic_write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _rm(path):
    with contextlib.suppress(OSError):
        os.remove(path)


# --- state

def _activity_file(cfg, pid):
    return os.path.join(cfg.state_dir, "activity", str(pid))


def _pending_file(cfg, pid):
    return os.path.join(cfg.state_dir, "restart-pending", str(pid))


def activity(cfg, pid):
    """'busy', 'idle' or '' (unknown)."""
    try:
        with open(_activity_file(cfg, pid), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def set_activity(cfg, pid, state):
    _atomic_write(_activity_file(cfg, pid), state + "\n")


def forget(cfg, pid):
    """Drops the activity and any pending request of a closed session."""
    _rm(_activity_file(cfg, pid))
    _rm(_pending_file(cfg, pid))


def take_pending(cfg, pid):
    """Claims the pending request: its color ('' = default) or None. Only one caller gets it."""
    path = _pending_file(cfg, pid)
    try:
        with open(path, encoding="utf-8") as f:
            color = f.read().strip()
        os.remove(path)
    except OSError:
        return None
    return color


def _session_lines(cfg, pid):
    """Lines of the registered session file of that claude pid, [] if none."""
    with contextlib.suppress(OSError):
        for name in os.listdir(cfg.sessions):
            path = os.path.join(cfg.sessions, name)
            if _read_session_file(path)[0] == pid:
                with contextlib.suppress(OSError), open(path, encoding="utf-8", errors="replace") as f:
                    return f.read().splitlines()
    return []


def wrapped_shell(cfg, pid, source=None):
    """Pid of the wrapper shell of that claude session if it is restartable (registered as wrapped and the shell
    is still its parent), else None."""
    pid = int(pid)
    for line in _session_lines(cfg, pid)[1:]:
        parts = line.split()
        if len(parts) == 2 and parts[0] == "wrapped" and parts[1].isdigit():
            shell = int(parts[1])
            return shell if procs.parent_pid(pid, source=source) == shell else None
    return None


def default_color(cfg, pid):
    """Frame color of the session's browser instance (<browser>.s<pid>), '' if none."""
    for b in BROWSERS:
        name = read_frame_color(os.path.join(cfg.data, f"{b}.s{pid}"))
        if name:
            return name
    return ""


# --- restart

class Refused(Exception):
    pass


class NoTranscript(Refused):
    """Restartable session with no message yet: Claude Code writes the transcript at the first message."""
    def __init__(self, target):
        super().__init__("the session has no transcript yet (no message sent): send a message first, "
                         "or pass --when-idle to restart after its first turn")
        self.target = target


def _target_ok(cfg, pid, source=None):
    """(shell pid, session id, transcript path) of a restartable live session; raises Refused otherwise."""
    if not procs.is_alive(pid, source=source):
        raise Refused(f"no running process {pid}")
    shell = wrapped_shell(cfg, pid, source=source)
    if not shell:
        raise Refused("this Claude Code session is not restartable (it was not started from the shell wrapper)")
    data, raw = _claude_session_json(cfg, pid)
    sid = _jfield(data, raw, "sessionId")
    if not SID_RE.fullmatch(sid):
        raise Refused("cannot find the session id of that Claude Code process")
    path = transcript_path(cfg, pid)
    if not path:
        raise Refused("cannot find the session transcript")
    if not os.path.isfile(path):
        raise NoTranscript((shell, sid, path))
    return shell, sid, path


def _append_color(path, color, sid):
    rec = json.dumps({"type": "agent-color", "agentColor": color, "sessionId": sid}, separators=(",", ":"))
    with open(path, "rb+") as f:
        f.seek(0, os.SEEK_END)
        nl = b""
        if f.tell():
            f.seek(-1, os.SEEK_END)
            nl = b"" if f.read(1) == b"\n" else b"\n"
        f.write(nl + rec.encode("utf-8") + b"\n")


def _running(pid):
    """Alive and not a zombie (the shell may not have reaped it yet)."""
    import psutil
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except psutil.Error:
        return False


def spawn_detached(cfg, args):
    """Runs `browser-handler <args>` detached; output appended to $STATE/restart.log."""
    from .hooks import spawn_cli
    spawn_cli(cfg, args, "restart.log")


def _do_restart(cfg, pid, color, shell, sid, path, wait, kill, append):
    rdir = os.path.join(cfg.state_dir, "restart")
    rec = os.path.join(rdir, str(shell))
    _atomic_write(rec, f"{sid} {color} {int(time.time())}\n")
    say(f"restarting the Claude Code session with color {color}")
    try:
        kill(pid, signal.SIGTERM)
    except OSError as e:
        _rm(rec)
        _err(f"could not signal the Claude Code process: {e}")
        return 1
    end = time.monotonic() + wait
    while _running(pid) and time.monotonic() < end:
        time.sleep(0.05)
    if _running(pid):
        _rm(rec)
        _err(f"Claude Code did not exit within {wait} s; left running, not restarted")
        return 1
    try:
        append(path, color, sid)
    except OSError as e:
        _err(f"could not write the color into the transcript ({e}); resuming without it")
    try:
        os.rename(rec, rec + ".ready")
    except FileNotFoundError:
        _err("the shell wrapper gave up waiting; reopen the session with claude --resume " + sid)
        return 1
    return 0


def restart_session(args, cfg=None, source=None, wait=WAIT, kill=os.kill, append=None, spawn=None):
    cfg = cfg or load_config()
    pid, color, when_idle = None, "", False
    it = iter(args)
    for a in it:
        if a == "--pid":
            v = next(it, "")
            if not v.isdigit():
                _err(USAGE)
                return 2
            pid = int(v)
        elif a == "--color":
            color = next(it, "")
        elif a == "--when-idle":
            when_idle = True
        else:
            _err(USAGE)
            return 2
    if _windows():
        _err("restart-session is not supported on Windows: apply the color with /color")
        return 1
    if pid is None:
        found = procs.agent_pid(os.getppid(), sessions_dir=cfg.claude_sessions, source=source)
        if not found:
            _err("no Claude Code session found: pass --pid")
            return 1
        pid = found[0]
    if color and color not in PALETTE:
        _err(f"unknown color {color} (one of: {', '.join(PALETTE)})")
        return 1
    first_turn = False
    try:
        shell, sid, path = _target_ok(cfg, pid, source=source)
    except NoTranscript as e:
        if not when_idle:
            _err(str(e))
            return 1
        (shell, sid, path), first_turn = e.target, True
    except Refused as e:
        _err(str(e))
        return 1
    color = color or default_color(cfg, pid)
    if not color:
        _err("no color to apply: the session has no browser instance with a color; pass --color")
        return 1
    if first_turn:
        # a transcript with only the color record is not resumable: wait for the Stop hook of the first turn
        _atomic_write(_pending_file(cfg, pid), color + "\n")
        # the first turn may have ended between the check and the write
        if not (os.path.isfile(path) and activity(cfg, pid) == "idle" and take_pending(cfg, pid) is not None):
            say(f"the Claude Code session will restart with color {color} after its first turn")
            return 0
    elif when_idle and activity(cfg, pid) != "idle":
        _atomic_write(_pending_file(cfg, pid), color + "\n")
        # the Stop hook may have run between the check and the write
        if activity(cfg, pid) != "idle" or take_pending(cfg, pid) is None:
            say(f"the Claude Code session will restart with color {color} after the current turn")
            return 0
    detached = os.getsid(0) == os.getpid()  # spawned by spawn_cli (its parent may still be a hook of claude)
    if not detached and pid in procs.parent_chain(os.getpid(), source=source):
        # we run inside that session: claude takes its children down when it exits
        (spawn or spawn_detached)(cfg, ["restart-session", "--pid", str(pid), "--color", color])
        say(f"restarting the Claude Code session with color {color}")
        return 0
    return _do_restart(cfg, pid, color, shell, sid, path, wait, kill, append or _append_color)
