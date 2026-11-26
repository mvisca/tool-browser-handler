"""Claude Code sessions: registry ($STATE/sessions), live detection, session name/color, garbage
collection of session instances and old logs. The instance/port helpers live in cli.instances and
cli.ports_cmd and are imported lazily (they import back from here)."""
import contextlib
import io
import json
import os
import re
import shutil
import time

from ..osl import procs
from .common import LOG_DAYS, SESSION_RE, load_config, matches

TRANSCRIPT_TAIL = 4_000_000  # bytes read from the end of a transcript (it can weigh hundreds of MB)
LOG_SUFFIXES = (".browser.log", ".proxy.log", ".mcp-serve.log")


def row_name(row):
    """Instance/port/profile name from whatever row shape the helpers return."""
    if isinstance(row, str):
        return row.split()[0] if row.split() else ""
    if isinstance(row, dict):
        return row.get("name", "")
    if isinstance(row, (tuple, list)):
        return str(row[0]) if row else ""
    return getattr(row, "name", "")


def _instance_names(cfg):
    from . import instances as inst
    return [n for n in (row_name(r) for r in inst.instances(cfg)) if n]


def _port_names(cfg):
    from . import ports_cmd
    return [n for n in (row_name(r) for r in ports_cmd.port_entries(cfg)) if n]


def _rm(path):
    with contextlib.suppress(OSError):
        os.remove(path)


def _read_session_file(path):
    """(pid or None, agent, cwd) from "<pid> <type> <cwd>" (old format: "<pid> <cwd>")."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            line = f.readline().rstrip("\r\n")
    except OSError:
        return None, "", ""
    parts = line.split(None, 2)
    if not parts:
        return None, "", ""
    pid = int(parts[0]) if parts[0].isdigit() else -1
    agent = parts[1] if len(parts) > 1 else ""
    cwd = parts[2] if len(parts) > 2 else ""
    if agent != "claude":  # old format: the second field is the start of the cwd
        cwd = agent + (" " + cwd if cwd else "")
        agent = ""
    return pid, agent, cwd


def _ps_ok(src):
    """Whether we can inspect processes at all (a sandbox may hide them)."""
    try:
        return bool(src.cmdline(os.getpid()))
    except Exception:
        return False


def live_sessions(cfg, source=None, env=None):
    """[(id, pid, type, cwd)] of the live sessions. Deletes files of dead or non-agent processes and,
    unless BROWSER_HANDLER_NO_PROC_SCAN, registers running claude processes without a file."""
    env = os.environ if env is None else env
    src = source if source is not None else procs.default_source()
    no_scan = bool(env.get("BROWSER_HANDLER_NO_PROC_SCAN"))
    os.makedirs(cfg.sessions, exist_ok=True)
    ps_ok = _ps_ok(src)
    out, seen = [], set()
    files = sorted(f for f in os.listdir(cfg.sessions) if os.path.isfile(os.path.join(cfg.sessions, f)))
    parsed = {f: _read_session_file(os.path.join(cfg.sessions, f)) for f in files}
    for base in files:
        path = os.path.join(cfg.sessions, base)
        pid, agent, cwd = parsed[base]
        if pid is None:
            _rm(path)
            continue
        if pid <= 0 or not src.is_alive(pid):
            if ps_ok:
                _rm(path)
            continue
        if not ps_ok:
            if agent:
                out.append((base, pid, agent, cwd))
            continue
        atype = procs.agent_type_of_pid(pid, cfg.claude_sessions, source=src)
        if not atype and no_scan:
            atype = agent
        if not atype:
            _rm(path)
            continue
        if not no_scan:
            if pid in seen:
                _rm(path)
                continue
            if base == f"claude-{pid}" and sum(1 for f in files if parsed[f][0] == pid
                                               and os.path.exists(os.path.join(cfg.sessions, f))) > 1:
                _rm(path)
                continue
        seen.add(pid)
        out.append((base, pid, atype, cwd))
    if ps_ok and not no_scan:
        for pid in src.pids():
            if pid in seen or "claude" not in " ".join(src.cmdline(pid)):
                continue
            atype = procs.agent_type_of_pid(pid, cfg.claude_sessions, source=src)
            if not atype:
                continue
            cwd = src.cwd(pid)
            if not cwd:
                continue
            base = f"{atype}-{pid}"
            with open(os.path.join(cfg.sessions, base), "w", encoding="utf-8") as f:
                f.write(f"{pid} {atype} {cwd}\n")
            seen.add(pid)
            out.append((base, pid, atype, cwd))
    return out


def _claude_session_json(cfg, pid):
    """(parsed dict, raw text) of ~/.claude/sessions/<pid>.json; ({}, "") if missing."""
    try:
        with open(os.path.join(cfg.claude_sessions, f"{pid}.json"), encoding="utf-8", errors="replace") as f:
            raw = f.read()
    except OSError:
        return {}, ""
    try:
        data = json.loads(raw)
        return (data if isinstance(data, dict) else {}), raw
    except ValueError:
        return {}, raw


def _jfield(data, raw, key):
    v = data.get(key)
    if isinstance(v, str):
        return v
    m = re.search(r'"%s": *"([^"]*)"' % re.escape(key), raw)
    return m.group(1) if m else ""


def session_name_of(cfg, pid):
    """Name of the Claude Code session (/rename) of the agent with that pid; '' if none."""
    data, raw = _claude_session_json(cfg, pid)
    return _jfield(data, raw, "name")


def transcript_path(cfg, pid):
    """~/.claude/projects/<cwd with non-alphanumerics as ->/<session id>.jsonl of that claude pid; '' if unknown."""
    data, raw = _claude_session_json(cfg, pid)
    sid, cwd = _jfield(data, raw, "sessionId"), _jfield(data, raw, "cwd")
    if not sid or not cwd:
        return ""
    return os.path.join(os.path.dirname(cfg.claude_sessions), "projects", re.sub(r"[^A-Za-z0-9]", "-", cwd),
                        f"{sid}.jsonl")


def session_color_of(cfg, pid):
    """Session color (/color): the last agentColor in its transcript (only its tail is read)."""
    t = transcript_path(cfg, pid)
    if not t:
        return ""
    try:
        with open(t, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - TRANSCRIPT_TAIL))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""
    found = re.findall(r'"agentColor":"([a-z]*)"', tail)
    return found[-1] if found else ""


def drop_session(cfg, name):
    """Closes a session instance: stops it, deletes its profile and releases its port."""
    from . import instances as inst
    from . import ports_cmd
    if inst.instance_line(cfg, name):
        with contextlib.redirect_stdout(io.StringIO()):
            inst.stop_one(cfg, name)
    shutil.rmtree(os.path.join(cfg.data, name), ignore_errors=True)
    ports_cmd.release_port(cfg, name)


def gc_sessions(cfg, source=None):
    """Reaps session instances (running, with profile or with port) whose agent is no longer alive."""
    src = source if source is not None else procs.default_source()
    names = set(_instance_names(cfg)) | set(_port_names(cfg))
    with contextlib.suppress(OSError):
        names |= set(os.listdir(cfg.data))
    for n in sorted(x for x in names if matches(SESSION_RE, x)):
        if src.is_alive(int(n.rsplit(".s", 1)[1])):
            continue
        drop_session(cfg, n)


def prune_logs(cfg, now=None):
    """Deletes logs of instances no longer running, unwritten for more than LOG_DAYS days
    (same rounding as `find -mtime +N`)."""
    now = time.time() if now is None else now
    try:
        entries = os.listdir(cfg.state_dir)
    except OSError:
        return
    live = None
    for f in entries:
        if not f.endswith(LOG_SUFFIXES):
            continue
        path = os.path.join(cfg.state_dir, f)
        try:
            if not os.path.isfile(path) or int((now - os.path.getmtime(path)) // 86400) <= LOG_DAYS:
                continue
        except OSError:
            continue
        if live is None:
            live = set(_instance_names(cfg))
        if f[:-len(".log")].rsplit(".", 1)[0] in live:
            continue
        _rm(path)


def sessions(args):
    cfg = load_config()
    rows = live_sessions(cfg)
    for sid, pid, _agent, cwd in rows:
        print(f"  {sid[:8]} · pid {pid} · {cwd}")
    if not rows:
        print("  none")
    return 0
