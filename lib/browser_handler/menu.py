"""Pure model of the tray icon, shared by the AppKit (macOS) and pystray (Linux, Windows) frontends.

Bar:    dimmed icon = no debugging port open · icon + " :9222 :9223" = active instances (ports)
        " ⏳N" = N commands awaiting approval · pause + " PAUSED" = human in control
        triangle + "EXPOSED" = some browser listens outside loopback (ours or foreign; top priority)
Menu:   one row per instance (tabs + Stop submenu), other browsers with an open port, Pause / Resume
        the model (no confirmation: it is the human path) and More (Start, default browser, clean
        profiles, actions, log, exit).
Single source of truth: `browser-handler status --json`, polled every POLL seconds.
"""
import json
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

from . import watch
from .osl import notify as osl_notify
from .osl import paths

POLL = 2.0
FAILS_MAX = 3                 # consecutive failed status reads before showing "?"
REPAIR_ARGS = ["doctor", "--fix"]
REPO = Path(__file__).resolve().parents[2]


def cli_cmd():
    """Command that runs the CLI: the repo's bin/browser-handler when running from the repo, else the entry point."""
    repo_cli = REPO / "bin" / "browser-handler"
    if os.name != "nt" and repo_cli.exists():
        return [str(repo_cli)]
    found = shutil.which("browser-handler")
    return [found] if found else [sys.executable, "-m", "browser_handler.cli"]


def state_dir():
    return Path(paths.state_dir())


def actions_file():
    return state_dir() / "actions.jsonl"


def latest_log():
    """Most recent log: <instance>.browser.log or the browser.log from the previous version."""
    logs = [p for p in [*state_dir().glob("*.browser.log"), state_dir() / "browser.log"] if p.exists()]
    return max(logs, key=lambda p: p.stat().st_mtime) if logs else None


def read_status():
    try:
        out = subprocess.run([*cli_cmd(), "status", "--json"], capture_output=True, text=True, timeout=10).stdout
        return json.loads(out)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


class Poller:
    """Keeps the last state: a single failed read (slow status on a loaded machine) doesn't turn the icon to "?"."""

    def __init__(self):
        self.state, self.fails = None, 0

    def update(self, state):
        """True if the state shown must change."""
        self.fails = 0 if state is not None else self.fails + 1
        if state is None and self.state is not None and self.fails < FAILS_MAX:
            return False
        if state != self.state:
            self.state = state
            return True
        return False


class StatusWorker:
    """Reads the status off the UI thread: one daemon thread, at most one read in flight, latest() never waits.
    Each read goes through the Watcher and the Poller (FAILS_MAX semantics); on_change runs on the worker
    thread when the state to show changed (the frontend hops to its UI thread there)."""

    def __init__(self, read, on_change, interval=POLL, watcher=None, poller=None):
        self.read, self.on_change, self.interval = read, on_change, interval
        self.watcher, self.poller = watcher, poller or Poller()
        self._busy = threading.Lock()   # held while a read is in flight
        self._wake, self._stop, self.thread = threading.Event(), threading.Event(), None

    def latest(self):
        return self.poller.state

    def fetch_once(self):
        """One read now; False (and no read) if another one is already in flight."""
        if not self._busy.acquire(blocking=False):
            return False
        try:
            try:
                state = self.read()
            except Exception:   # noqa: BLE001 (a failed read is a None state)
                state = None
            if self.watcher is not None:
                self.watcher.check(state)
            changed = self.poller.update(state)
        finally:
            self._busy.release()
        if changed:
            self.on_change()
        return True

    def refresh(self):
        """Ask for a read right away (e.g. after a CLI action finished)."""
        self._wake.set()

    def start(self):
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self.thread is not None:
            self.thread.join(timeout=15)

    def _loop(self):
        while not self._stop.is_set():
            self.fetch_once()
            self._wake.wait(self.interval)
            self._wake.clear()


def _log_event(kind, detail):
    from . import security
    security.log_event(kind, detail)


def _spawn(fn):
    threading.Thread(target=fn, daemon=True).start()


class Watcher:
    """Runs the alert watcher on each status the icon reads. check() costs a few stat() calls and a dict
    compare (files are re-read only when their stamp changes); logging and notifying, which only happen on
    an alert, go to a background thread so the menu never waits for them."""

    def __init__(self, state=None, notify=osl_notify.notify, log=_log_event, spawn=_spawn):
        self.sampler = watch.Sampler(state if state is not None else state_dir())
        self.prev, self.notify, self.log, self.spawn = None, notify, log, spawn
        self._lock = threading.Lock()   # the pystray poll thread and the CLI-action thread both tick

    def check(self, status):
        if status is None:
            return
        try:
            with self._lock:
                cur = self.sampler.sample(status)
                alerts = watch.diff(self.prev, cur)
                self.prev = cur
        except (OSError, KeyError, TypeError, ValueError):
            return
        if alerts:
            self.spawn(lambda: self.deliver(alerts))

    def deliver(self, alerts):
        for kind, detail in alerts:
            for fn, args in ((self.log, (kind, detail)), (self.notify, ("browser-handler alert", detail))):
                try:
                    fn(*args)
                except Exception:   # noqa: BLE001 (an alert must never break the icon)
                    pass


def cli_args(action, arg):
    """CLI arguments for a menu action that runs the CLI, or None for the frontend's own actions."""
    if action in ("use:", "start:", "stop:"):
        return [action[:-1], arg]
    if action in ("pause:", "resume:"):
        return [action[:-1]]
    if action == "repair:":
        return REPAIR_ARGS
    if action == "clean:":
        return ["clean", *([arg] if arg else [])]
    return None


# --- pure logic

def pending_count(s):
    return sum(len(i.get("pending") or []) for i in s.get("instances", []))


def plural(n, word, many=None):
    """English plural: "1 tab", "2 tabs"; many= for irregular plurals."""
    return f"{n} {word}" if n == 1 else f"{n} {many or word + 's'}"


def title_for(s):
    """(SF symbol, title, dimmed) for the bar."""
    if s is None:
        return "questionmark.circle", "", True
    insts, others = s.get("instances", []), s.get("others", [])
    active = bool(insts or others)
    if s.get("exposed"):
        return "exclamationmark.triangle.fill", " EXPOSED", False
    n = pending_count(s)
    wait = f" ⏳{n}" if n else ""
    if s.get("paused"):
        return "pause.circle.fill", " PAUSED" + wait, False
    if active:
        ports = [str(i["port"]) for i in insts] + [o["addr"].rpartition(":")[2] for o in others]
        return "ladybug.fill", " :" + " :".join(dict.fromkeys(ports)) + wait, False
    return "ladybug", "", True


def item(title, action=None, arg=None, enabled=None, sub=None, color=None):
    return {"title": title, "action": action, "arg": arg,
            "enabled": bool(action or sub) if enabled is None else enabled, "sub": sub, "color": color}


SEP = "-"
DOT = "●"


def dot(color):
    """Prefix with the Claude Code session color (/color); each frontend paints it its own way."""
    return DOT + " " if color else ""


def owner_pid(name):
    """pid of the session owning a session instance or profile (<browser>.s<pid>), or None."""
    head, sep, pid = name.rpartition(".s")
    return int(pid) if sep and head and pid.isdigit() else None


def with_pending(t, i):
    n = len(i.get("pending") or [])
    return t + (f" · {n} pending" if n else "")


LABEL_MAX = 28   # characters of the session or instance name in the menu
TAB_MAX = 40     # characters of a tab title


def clip(t, n):
    t = t.strip()
    return t if len(t) <= n else t[:n - 1] + "…"


def session_title(x, i):
    """Session with a browser: name (and project if the name doesn't contain it), port and tabs."""
    project = Path(x["cwd"]).name or x["cwd"]
    name = x.get("name") or project
    label = name if project in name else f"{name} · {project}"
    return with_pending(f"{dot(x.get('color'))}{clip(label, LABEL_MAX)} · :{i['port']} · {plural(i['tabs'], 'tab')}", i)


def instance_title(i):
    return with_pending(f"{clip(i['name'], LABEL_MAX)} · :{i['port']} · {plural(i['tabs'], 'tab')}", i)


def tabs_menu(i):
    """Instance tabs: picking one brings it to the front in its browser."""
    out = [item(clip(p.get("title") or p.get("url") or "(untitled)", TAB_MAX), "focus:",
                (i["port"], p["id"], i.get("browser_pid"))) for p in i.get("pages") or []]
    return out + [SEP] if out else out


def more_menu(s, insts):
    """Occasional-use items: manual start, default browser, clean profiles, actions, log and quit."""
    m = []
    running = {i["name"] for i in insts}
    installed = s.get("installed", [])
    if not installed:
        m.append(item("No supported browser installed"))
    else:
        start = [item(b.capitalize() + ("  (default)" if b == s.get("default") else ""), "start:", b)
                 for b in installed if b not in running]
        if start:
            m.append(item("Start", sub=start))
        m.append(item("Default browser" + ("" if s.get("default") else ": not chosen"), sub=[
            item(b.capitalize() + ("  ✓" if b == s.get("default") else "")
                 + ("  (recommended)" if b == s.get("recommended") else "")
                 + ("  (your usual browser)" if b == s.get("habitual") else ""), "use:", b)
            for b in installed]))
    profiles = s.get("profiles", [])
    if profiles:
        total = sum(p["kb"] for p in profiles) // 1024
        m.append(item(f"Clean profiles ({total} MB)", sub=[
            item("Confirm: delete all" + (" (closes the browser)" if insts else ""), "clean:", None), SEP] +
            [item(f"Only {clip(p['name'], LABEL_MAX)} · {p['kb'] // 1024} MB", "clean:", p["name"]) for p in profiles]))
    m += [item("View actions", "actions:", enabled=actions_file().exists()),
          item("View log", "log:", enabled=latest_log() is not None), SEP, item("Exit", "quit:")]
    return m


def repair_items(busy, problems=True, sep=False):
    """Repair row (runs `doctor --fix`) when the state cannot be read or reports problems."""
    if busy or not problems:
        return []
    return [item("Repair", "repair:")] + ([SEP] if sep else [])


def summary(output, rc):
    """Short text of a `doctor --fix` run for the notification: its FIXED/SKIP/FAIL lines, else the exit code."""
    lines = [ln.strip() for ln in (output or "").splitlines() if ln.strip().startswith(("FIXED", "SKIP", "FAIL"))]
    head = "Repaired" if rc == 0 else "Repair incomplete"
    return head + (": " + "; ".join(lines[:4]) + ("…" if len(lines) > 4 else "") if lines else f" (exit {rc})")


def cli_outcome(args, rc, stdout="", stderr=""):
    """Notification text for a finished CLI action, or None when the action is silent."""
    if args == REPAIR_ARGS:
        return summary(stdout, rc)
    if not args or args[0] not in ("resume", "whitelist"):
        return None
    if rc == 0:
        return "Resumed" if args[0] == "resume" else "Whitelist updated"
    lines = [ln.strip() for ln in f"{stderr or ''}\n{stdout or ''}".splitlines() if ln.strip()]
    what = "Resume" if args[0] == "resume" else "Whitelist change"
    return f"{what} not done: {lines[0] if lines else f'exit {rc}'}"


def menu_model(s, busy=False):
    """List of menu items: item() dicts or SEP. Only the essentials on top: sessions with a browser and pause."""
    if s is None:
        return [item("browser-handler: could not read the state"), *repair_items(busy), SEP, item("Exit", "quit:")]
    m = [*repair_items(busy, s.get("problems"), sep=True)]
    insts = s.get("instances", [])
    sessions = {x["pid"]: x for x in s.get("sessions", [])}

    for i in insts:
        x = sessions.get(owner_pid(i["name"]))
        m.append(item(session_title(x, i) if x else instance_title(i),
                      sub=None if busy else tabs_menu(i) + [item("Stop", "stop:", i["name"])],
                      color=x.get("color") if x else None))
        for p in i.get("pending") or []:
            m.append(item(f"   waiting for approval: {p['method']}"))
    if not insts:
        m.append(item("No browser open"))
    if s.get("paused"):
        m.append(item("PAUSED: the model cannot act"))
    others = s.get("others", [])
    if others:
        m += [SEP, item("Others with a debugging port")]
        for o in others:
            mark = "⚠ EXPOSED · " if o["exposed"] else ""
            m.append(item(f"   {mark}{o['name']} · pid {o['pid']} · {o['addr']}"))
    m.append(SEP)
    if busy:
        m.append(item("Working…"))
    else:
        m.append(item("Resume the model", "resume:") if s.get("paused") else item("Pause the model", "pause:"))
        m.append(item("More", sub=more_menu(s, insts)))
    return m


def render(items, label):
    """Frontend-neutral tree of a model: SEP stays SEP, each item becomes
    (label(item), action, arg, enabled, sub, color). Both frontends build their menus from it."""
    return [SEP if x == SEP else (label(x), x["action"], x["arg"], x["enabled"],
                                  render(x["sub"], label) if x["sub"] else None, x["color"]) for x in items]
