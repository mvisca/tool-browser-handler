"""`doctor [--instance NAME] [--fix | --report [--output FILE]]`: diagnosis, one OK/FAIL/WARN line per check and
what to do on each FAIL. Exits 1 on any FAIL. With --fix: checks, safe repairs (cli.repair), checks again.
With --report: anonymized Markdown report (cli.report) instead of the plain lines."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys

from ..osl import browsers as osl_browsers
from ..osl import platform_key, procs
from ..osl.autostart import getuid
from . import instances as inst
from .common import INST_RE, MENUBAR_LABEL, die, inst_browser, inst_profile, load_config, matches, say
from .ports_cmd import port_entry
from .status import browser_version, http_json

TRAY_NAMES = ("browser-handler-tray", "browser-handler-menubar")


class Report:
    def __init__(self):
        self.fails = 0
        self.keys = set()  # keys of the checks that failed (for repairs)

    def ok(self, msg):
        print(f"OK    {msg}")

    def fail(self, msg, key=None):
        print(f"FAIL  {msg}")
        self.fails = 1
        if key:
            self.keys.add(key)

    def warn(self, msg):
        print(f"WARN  {msg}")


def logical_cwd(env=None):
    """$PWD if it is the current directory (like bash), else the physical one."""
    env = os.environ if env is None else env
    phys = os.getcwd()
    pwd = env.get("PWD")
    try:
        if pwd and os.path.isabs(pwd) and os.path.samefile(pwd, phys):
            return pwd
    except OSError:
        pass
    return phys


def mcp_registration(claude_json, cwds):
    """('ok', server) | ('no', None) | ('unreadable', None): read by hand, `claude mcp get` may launch mcp-serve."""
    servers, readable = [], True
    try:
        with open(claude_json) as f:
            projects = json.load(f).get("projects") or {}
    except (OSError, ValueError, AttributeError):
        projects, readable = {}, False
    try:
        for c in cwds:
            servers += list((projects.get(c) or {}).get("mcpServers") or {})
    except (AttributeError, TypeError):
        pass
    try:
        with open(os.path.join(cwds[0], ".mcp.json")) as f:
            servers += list(json.load(f).get("mcpServers") or {})
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    ours = [s for s in servers if s == "browser-handler" or s.startswith("browser-handler-")]
    if ours:
        return "ok", "browser-handler" if "browser-handler" in ours else ours[0]
    return ("no" if readable else "unreadable"), None


def stale_requests(actions_file, name, pending_methods):
    """[(method, ts)] requested with no later decision from the same client and method (last 500 lines)."""
    try:
        with open(actions_file, errors="replace") as f:
            lines = f.read().splitlines()[-500:]
    except OSError:
        return []
    open_ = []
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if not isinstance(e, dict) or e.get("instance") != name:
            continue
        key = (e.get("client"), e.get("method"))
        if e.get("decision") == "requested":
            open_.append((key, e.get("ts", "?")))
        else:
            for i, (k, _) in enumerate(open_):
                if k == key:
                    del open_[i]
                    break
    return [(m, ts) for (_, m), ts in open_ if m not in pending_methods]


# --- icon, per OS

def tray_running(source=None):
    src = source if source is not None else procs.default_source()
    for pid in src.pids():
        args = " ".join(src.cmdline(pid))
        if any(n in args for n in TRAY_NAMES):
            return True
    return False


def linux_autostart_entry(env=None, home=None):
    env = os.environ if env is None else env
    home = home or os.path.expanduser("~")
    d = os.path.join(env.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "autostart")
    try:
        return any(f.startswith("browser-handler") and f.endswith(".desktop") for f in os.listdir(d))
    except OSError:
        return False


def windows_autostart_entry():
    try:
        import winreg
    except ImportError:
        return False
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
            i = 0
            while True:
                try:
                    n, _, _ = winreg.EnumValue(k, i)
                except OSError:
                    return False
                if n.lower().startswith("browser-handler"):
                    return True
                i += 1
    except OSError:
        return False


def check_icon(rep, plat=None, autostart=None, running=None):
    """macOS: the launchd job is running. Linux/Windows: autostart entry + running tray process
    (on Linux the icon is optional: without an entry, only a WARN)."""
    plat = platform_key(plat)
    if plat == "darwin":
        if not shutil.which("launchctl"):
            rep.warn("launchctl missing: icon not checked")
            return
        try:
            r = subprocess.run(["launchctl", "list", MENUBAR_LABEL], capture_output=True, text=True, timeout=5)
            up = r.returncode == 0 and re.search(r'"PID" *=', r.stdout) is not None
        except (OSError, subprocess.SubprocessError):
            up = False
        if up:
            rep.ok("icon running")
        else:
            rep.fail(f"icon stopped → launchctl kickstart -k gui/{getuid()}/{MENUBAR_LABEL} (or rerun browser-handler setup)", key="icon")
        return
    if autostart is None:
        autostart = linux_autostart_entry() if plat == "linux" else windows_autostart_entry()
    if running is None:
        running = tray_running()
    if running:
        rep.ok("icon running")
    elif not autostart:
        msg = "icon not installed → browser-handler setup"
        if plat == "linux":
            rep.warn(msg + " (optional: everything else works without a tray)")
        else:
            rep.fail(msg)
    else:
        rep.fail("icon stopped → start browser-handler-tray (or rerun browser-handler setup)", key="icon")


def doctor(args):
    cfg = load_config()
    name, fix, report, output = "", False, False, None
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--instance":
            if i + 1 >= len(args):
                die("missing instance name")
            name = args[i + 1]
            i += 2
        elif a.startswith("--instance="):
            name = a[len("--instance="):]
            i += 1
        elif a == "--fix":
            fix = True
            i += 1
        elif a == "--report":
            report = True
            i += 1
        elif a == "--output" and i + 1 < len(args):
            output = args[i + 1]
            i += 2
        elif a.startswith("--output="):
            output = a[len("--output="):]
            i += 1
        else:
            die("usage: browser-handler doctor [--instance NAME] [--fix | --report [--output FILE]]")
    if (output is not None and not report) or (report and fix):
        die("usage: browser-handler doctor [--instance NAME] [--fix | --report [--output FILE]]")
    if name and not matches(INST_RE, name):
        die(f"invalid instance: {name}")
    if report:
        return write_report(cfg, name, output)
    rep = diagnose(cfg, name)
    if not fix:
        return rep.fails
    from . import repair
    results = repair.run(cfg, rep, instance=name or None)
    if not results:
        print("OK    nothing to repair")
    for status, msg in results:
        print(repair.line(status, msg))
    print()
    return diagnose(cfg, name).fails


def write_report(cfg, name, output):
    from . import report
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rep = diagnose(cfg, name)
    text = report.build(cfg, name or inst.default_browser(cfg) or "", buf.getvalue())
    if output:
        with open(output, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        say(f"report written to {output}")
    else:
        sys.stdout.write(text)
    return rep.fails


def diagnose(cfg, name):
    # Read-only: instances(read_only=True) does not delete orphan files
    insts = {n: (n, p, pid, b) for n, p, pid, b in inst.instances(cfg, read_only=True)}
    if not name:
        name = inst.default_browser(cfg)
        if not name:
            print("browser-handler doctor")
            rep = Report()
            rep.fail(inst.choose_msg(cfg))
            sys.stdout.flush()
            return rep
        agent = procs.agent_pid(os.getppid(), root=True, sessions_dir=cfg.claude_sessions)
        if agent and f"{name}.s{agent[0]}" in insts:
            name = f"{name}.s{agent[0]}"
    b, prof = inst_browser(name), inst_profile(name)
    rep = Report()
    line = insts.get(name)
    port = line[1] if line else port_entry(cfg, name)
    print(f"browser-handler doctor · instance {name} · port {port if port else 'unassigned'}")

    bin_ = os.environ.get("BROWSER_HANDLER_BIN") or osl_browsers.bin_of(b) or ""
    if bin_ and os.path.isfile(bin_) and (os.name == "nt" or os.access(bin_, os.X_OK)):
        rep.ok(f"browser {b} installed")
    else:
        rep.fail(f"browser {b} not installed → install it or choose another with browser-handler use <browser>")

    if shutil.which("npx"):
        rep.ok("npx available")
    else:
        rep.fail("npx missing → install Node (the MCP server needs it)")

    if line:
        rep.ok(f"proxy alive (pid {line[2]})")
        ver = browser_version(port, timeout=2)
        if ver:
            rep.ok(f"/json/version responds ({ver})")
        else:
            rep.fail(f"/json/version does not respond within 2 s → instance stuck: browser-handler stop {name} "
                     "and reopen the session")
    else:
        rep.fail(f"proxy of {name} down → browser-handler start {b}"
                 f"{'' if prof == 'default' else ' --profile ' + prof} or reopen the session")

    if os.path.isfile(cfg.paused):
        rep.fail("pause active → the human is in control: wait for browser-handler resume")
    else:
        rep.ok("not paused")

    pending = []
    if line:
        st = http_json(port, "/_browser-handler/state", timeout=2)
        if isinstance(st, dict) and isinstance(st.get("pending"), list):
            pending = [p for p in st["pending"] if isinstance(p, dict)]
        if pending:
            for p in pending:
                rep.fail(f"approval pending: {p.get('method', '?')} (since {p.get('since', '?')}) "
                         "→ answer the approval dialog")
        else:
            rep.ok("no pending approvals")

    # requested with no later decision from the same client and method (pending ones were already shown above)
    for m, since in stale_requests(cfg.actions, name, {p.get("method", "?") for p in pending}):
        if m:
            rep.warn(f"request without decision in the log: {m} ({since}) → the proxy may have restarted midway; "
                     "retry the action")

    pwd = logical_cwd()
    kind, server = mcp_registration(cfg.claude_json, [pwd, os.getcwd()])
    if kind == "ok":
        rep.ok(f"MCP {server} registered in {pwd}")
    elif kind == "no":
        rep.fail(f"MCP browser-handler not registered in {pwd} → browser-handler mcp on and reopen the session")
    else:
        rep.warn(f"cannot read {cfg.claude_json}: MCP registration not checked")

    check_icon(rep)
    sys.stdout.flush()
    return rep
