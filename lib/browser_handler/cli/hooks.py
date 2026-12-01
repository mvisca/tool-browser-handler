"""Claude Code hooks: session-start, session-end, user-prompt, turn-end (read the hook JSON from stdin) and _reap
(detached, after a session closes)."""
import contextlib
import json
import os
import re
import subprocess
import sys
import time

from ..osl import procs
from .common import REAP_GRACE, load_config, say
from .sessions import gc_sessions, live_sessions, prune_logs

ID_RE = re.compile(r"[A-Za-z0-9-]+")
PKG_PARENT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # lib/


def hook_field(name, raw):
    """String field of the hook JSON; regex fallback if it does not parse (like the bash version)."""
    try:
        data = json.loads(raw)
        if isinstance(data, dict):
            v = data.get(name)
            return v if isinstance(v, str) else ""
    except ValueError:
        pass
    m = re.search(r'"%s" *: *"([^"]*)"' % re.escape(name), raw)
    return m.group(1) if m else ""


def _read_stdin():
    try:
        return sys.stdin.read()
    except (OSError, ValueError):
        return ""


def _agent(cfg, source=None):
    return procs.agent_pid(os.getppid(), sessions_dir=cfg.claude_sessions, source=source)


def _no_default(cfg):
    from . import instances as inst
    try:
        return not inst.default_browser(cfg)
    except SystemExit:
        return True


def _ended_dir(cfg):
    return os.path.join(cfg.state_dir, "ended")


def _claim_end(cfg, sid):
    """Marks the session as ended; False if it already was (the plugin hooks and a manual install both fired).
    Markers older than a day are dropped."""
    d = _ended_dir(cfg)
    os.makedirs(d, exist_ok=True)
    cutoff = time.time() - 86400
    for f in os.listdir(d):
        with contextlib.suppress(OSError):
            if os.path.getmtime(os.path.join(d, f)) < cutoff:
                os.remove(os.path.join(d, f))
    try:
        os.close(os.open(os.path.join(d, sid), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except FileExistsError:
        return False
    return True


def session_start(args, cfg=None, stdin=None, source=None):
    cfg = cfg or load_config()
    raw = _read_stdin() if stdin is None else stdin
    sid = hook_field("session_id", raw)
    if not ID_RE.fullmatch(sid):
        return 0
    found = _agent(cfg, source)
    if not found:
        return 0
    apid, atype = found
    cwd = hook_field("cwd", raw) or os.getcwd()
    os.makedirs(cfg.sessions, exist_ok=True)
    with contextlib.suppress(OSError):
        os.remove(os.path.join(_ended_dir(cfg), sid))  # a resumed id can end again
    with contextlib.suppress(OSError):
        with open(os.path.join(cfg.sessions, sid), encoding="utf-8", errors="replace") as fh:
            if fh.readline().split()[:2] == [str(apid), atype]:
                return 0  # already registered by the other hook set
    for f in os.listdir(cfg.sessions):
        path = os.path.join(cfg.sessions, f)
        try:
            with open(path, encoding="utf-8", errors="replace") as fh:
                first = fh.readline().split()
        except OSError:
            continue
        if first and first[0] == str(apid):
            with contextlib.suppress(OSError):
                os.remove(path)
    from . import restart
    shell = os.environ.get("BROWSER_HANDLER_WRAPPED", "")
    # only the shell that launched this claude (a nested claude inherits its parent's variable)
    wrapped = shell.isdigit() and procs.parent_pid(apid, source=source) == int(shell)
    with open(os.path.join(cfg.sessions, sid), "w", encoding="utf-8") as f:
        f.write(f"{apid} {atype} {cwd}\n" + (f"wrapped {shell}\n" if wrapped else ""))
    restart.set_activity(cfg, apid, "idle")
    prune_logs(cfg)
    if _no_default(cfg):
        from . import instances as inst
        if not _auto_choose(cfg):
            say(inst.choose_msg(cfg))  # hook stdout: agent context
    _pick_notice(cfg)
    return 0


def _auto_choose(cfg):
    from . import instances as inst
    try:
        return inst.auto_choose(cfg)
    except (OSError, SystemExit):
        return None


def _pick_notice(cfg):
    """Relays once the automatic browser pick (by this hook or by mcp-serve) to the agent context."""
    if not os.path.exists(os.path.join(cfg.state_dir, "browser-picked")):
        return  # cheap check: the prompt hook runs on every turn
    from . import instances as inst
    notice = inst.take_pick_notice(cfg)
    if notice:
        say(notice)


def spawn_reap(cfg, apid):
    """Launches `_reap <apid>` detached, output appended to $STATE/reap.log."""
    spawn_cli(cfg, ["_reap", str(apid or "")], "reap.log")


def spawn_cli(cfg, args, log_name):
    """Runs `browser-handler <args>` detached (own session), output appended to $STATE/<log_name>."""
    cmd = [sys.executable, "-m", "browser_handler.cli", *args]
    env = dict(os.environ)
    env["PYTHONPATH"] = PKG_PARENT + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    os.makedirs(cfg.state_dir, exist_ok=True)
    with open(os.path.join(cfg.state_dir, log_name), "ab") as log:
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log, env=env, close_fds=True, **kw)


def session_end(args, cfg=None, stdin=None, source=None, spawn=None):
    cfg = cfg or load_config()
    raw = _read_stdin() if stdin is None else stdin
    sid = hook_field("session_id", raw)
    apid = ""
    if ID_RE.fullmatch(sid):
        os.makedirs(cfg.state_dir, exist_ok=True)
        if not _claim_end(cfg, sid):
            return 0
        path = os.path.join(cfg.sessions, sid)
        if os.path.isfile(path):
            with contextlib.suppress(OSError):
                with open(path, encoding="utf-8", errors="replace") as f:
                    first = f.readline().split()
                apid = first[0] if first else ""
            with contextlib.suppress(OSError):
                os.remove(path)
    if hook_field("reason", raw) == "clear":  # /clear opens another session in the same process
        return 0
    os.makedirs(cfg.state_dir, exist_ok=True)
    if not apid:
        found = _agent(cfg, source)
        apid = str(found[0]) if found else ""
    if apid.isdigit():
        from . import restart
        restart.forget(cfg, apid)
    (spawn or spawn_reap)(cfg, apid)
    return 0


def user_prompt(args, cfg=None, stdin=None, source=None):
    """UserPromptSubmit: the session is busy (a --when-idle restart waits for the Stop hook)."""
    cfg = cfg or load_config()
    if stdin is None:
        _read_stdin()
    found = _agent(cfg, source)
    if found:
        from . import restart
        restart.set_activity(cfg, found[0], "busy")
    _pick_notice(cfg)
    return 0


def turn_end(args, cfg=None, stdin=None, source=None, spawn=None):
    """Stop: the session is idle; runs a pending --when-idle restart detached so the hook returns at once."""
    cfg = cfg or load_config()
    if stdin is None:
        _read_stdin()
    found = _agent(cfg, source)
    if not found:
        return 0
    from . import restart
    pid = found[0]
    restart.set_activity(cfg, pid, "idle")
    color = restart.take_pending(cfg, pid)
    if color is not None:
        args = ["restart-session", "--pid", str(pid)] + (["--color", color] if color else [])
        (spawn or (lambda c, a: spawn_cli(c, a, "restart.log")))(cfg, args)
    return 0


def reap(args, cfg=None, source=None, sleep=time.sleep, grace=REAP_GRACE):
    """After a session closes: waits for its process to exit, closes its session instance (and those of
    other dead agents) and, if no session nor active `claude` process remains, stop --all + clean."""
    cfg = cfg or load_config()
    src = source if source is not None else procs.default_source()
    ending = args[0] if args and args[0] else ""
    if ending.isdigit():
        for _ in range(120):
            if not src.is_alive(int(ending)):
                break
            sleep(0.5)
    gc_sessions(cfg, source=src)
    prune_logs(cfg)
    sleep(grace)
    if live_sessions(cfg, source=src):
        return 0
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} last session closed: stop --all + clean", flush=True)
    from . import instances as inst
    inst.stop(["--all"])
    inst.clean([])
    gc_sessions(cfg, source=src)
    return 0
