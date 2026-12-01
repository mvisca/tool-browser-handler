"""Instances (browser + profile behind a proxy), profiles and the default browser:
start, stop, clean, use, list, log."""
import contextlib
import glob
import importlib
import json
import os
import shutil
import subprocess
import sys
import time

import psutil

from ..osl import browsers as osl_browsers
from ..osl import habitual as osl_habitual
from ..osl import ports as osl_ports
from ..osl import procs
from .. import watch
from .common import BROWSERS, PROFILE_RE, die, load_config, matches, say
from .ports_cmd import assign_port

_GONE = (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError)


# --- default browser

# the plugin command works without browser-handler on PATH; the CLI form for a manual install
USE_HINT = "/browser-handler:use <browser> (or browser-handler use <browser>)"
PICKED_FILE = "browser-picked"

def installed(cfg=None):
    return osl_browsers.installed_browsers()


def saved_browser(cfg):
    if os.environ.get("BROWSER_HANDLER"):
        return os.environ["BROWSER_HANDLER"]
    try:
        with open(cfg.default_file) as f:
            return f.read().strip()
    except OSError:
        return ""


def default_browser(cfg):
    """The one chosen with `use` if still installed; with no choice, the only one installed; else None."""
    inst = installed(cfg)
    b = saved_browser(cfg)
    if b:
        return b if b in inst else None
    return inst[0] if len(inst) == 1 else None


def habitual_browser(cfg=None):
    return osl_habitual.habitual_browser()


def recommended_browser(cfg):
    """An installed one that is not the usual one (the dev profile is not confused with the personal one)."""
    inst, hab = installed(cfg), habitual_browser(cfg)
    for b in ("chromium", "brave", "chrome"):
        if b in inst and b != hab:
            return b
    return inst[0] if inst else ""


def choose_msg(cfg):
    """What to do when no browser is chosen; read by the agent (start hook, start, mcp-serve, doctor)."""
    inst = installed(cfg)
    if not inst:
        return ("no Chromium-based browser installed (Chrome, Brave or Chromium): install one and choose it "
                f"with {USE_HINT}")
    rec, hab, saved = recommended_browser(cfg), habitual_browser(cfg), saved_browser(cfg)
    note = ""
    if hab in ("", "other"):
        pass
    elif hab == rec:
        note = " (it is the user's usual browser; the development profile is kept separate)"
    else:
        note = f" ({hab} is the user's usual browser: better not to mix them)"
    gone = f" ({saved} is no longer installed)" if saved else ""
    return (f"the development browser has not been chosen{gone}: ask the user and run {USE_HINT} "
            f"· installed: {', '.join(inst)} · recommended: {rec}{note}")


def _picked_file(cfg):
    return os.path.join(cfg.state_dir, PICKED_FILE)


def picked_msg(cfg, b):
    """Told to the agent once when no browser was chosen and the recommended one was taken."""
    hab = habitual_browser(cfg)
    why = f"not {hab}, the user's usual browser" if hab not in ("", "other", b) else "recommended"
    return (f"no development browser was chosen, so it picked {b} as the development browser ({why}; "
            f"installed: {', '.join(installed(cfg))}): tell the user once; to change it: {USE_HINT}")


def auto_choose(cfg):
    """The default browser; with no choice at all, records the recommended one (as `use` would) and leaves a
    one-time notice for the agent. None if nothing is installed or the chosen one is gone."""
    b = default_browser(cfg)
    if b or saved_browser(cfg):
        return b
    b = recommended_browser(cfg)
    if not b:
        return None
    os.makedirs(cfg.state_dir, exist_ok=True)
    with open(cfg.default_file, "w") as f:
        f.write(b + "\n")
    with open(_picked_file(cfg), "w") as f:
        f.write(b + "\n")
    return b


def take_pick_notice(cfg):
    """The pending notice of an automatic pick, once (removing the marker is the claim)."""
    path = _picked_file(cfg)
    try:
        with open(path) as f:
            b = f.read().strip()
        os.remove(path)
    except OSError:
        return ""
    return picked_msg(cfg, b) if b else ""


# --- instances

def profile_of(cfg, name):
    return os.path.join(cfg.data, name)


def _read_json(path):
    try:
        with open(path) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _int(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _can_ps():
    try:
        return bool(psutil.Process(os.getpid()).cmdline())
    except _GONE:
        return False


def _is_proxy_of(pid, name):
    argv = procs.cmdline(pid)
    if not any("browser-handler-proxy" in a for a in argv):
        return False
    return any(argv[i] == "--instance" and argv[i + 1] == name for i in range(len(argv) - 1))


def instances(cfg, read_only=False):
    """[(name, port, proxy pid, browser pid|None)] per live instance; deletes orphan files unless read_only."""
    can_ps = _can_ps()
    out = []
    for f in sorted(glob.glob(os.path.join(glob.escape(cfg.inst_dir), "*.json"))):
        if not os.path.isfile(f):
            continue
        name = os.path.basename(f)[:-len(".json")]
        d = _read_json(f)
        pid = _int(d.get("pid"))
        line = (name, _int(d.get("port")), pid, _int(d.get("browser_pid")))
        if not can_ps:
            if pid:
                out.append(line)
        elif pid and _is_proxy_of(pid, name):
            out.append(line)
        elif not read_only:
            with contextlib.suppress(OSError):
                os.remove(f)
    return out


def instance_line(cfg, name):
    return next((i for i in instances(cfg) if i[0] == name), None)


def _signal(pid, kill=False):
    try:
        p = psutil.Process(pid)
        p.kill() if kill else p.terminate()
    except _GONE:
        pass


def _alive(pid):
    try:
        return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except _GONE:
        return False


def _wait_gone(pid, tries, step):
    for _ in range(tries):
        if not _alive(pid):
            return
        time.sleep(step)


def legacy_own(cfg):
    """Previous version (one browser without proxy): (pid, browser) if still alive with our profile."""
    try:
        with open(cfg.pidfile) as f:
            fields = f.read().split()
    except OSError:
        return None
    if len(fields) < 2 or not fields[0].isdigit():
        return None
    pid, b = int(fields[0]), fields[1]
    if f"--user-data-dir={profile_of(cfg, b)}" not in procs.args_str(pid):
        return None
    return pid, b


def legacy_stop(cfg, quiet=False):
    own = legacy_own(cfg)
    if own:
        pid, b = own
        _signal(pid)
        _wait_gone(pid, 20, 0.5)
        if _alive(pid):
            _signal(pid, kill=True)
        if not quiet:
            say(f"stopped ({b}, pid {pid}, previous version)")
    with contextlib.suppress(OSError):
        os.remove(cfg.pidfile)


def stop_one(cfg, name, quiet=False):
    """SIGTERM to the proxy (it closes the browser); 10 s grace and then SIGKILL to whatever remains."""
    f = os.path.join(cfg.inst_dir, f"{name}.json")
    line = instance_line(cfg, name)
    if not line or not line[2]:
        if not quiet:
            say(f"{name} is not running")
        return
    _, _, pid, bpid = line
    profile = _read_json(f).get("profile_dir") or ""
    watch.mark_stop(cfg.state_dir, name)
    _signal(pid)
    for _ in range(40):
        if not os.path.isfile(f):
            break
        time.sleep(0.25)
    if os.path.isfile(f) or _alive(pid):
        _signal(pid, kill=True)
        with contextlib.suppress(OSError):
            os.remove(f)
    # The browser is only killed if it is still ours (same profile; avoids a recycled PID)
    if bpid and profile and f"--user-data-dir={profile}" in procs.args_str(bpid):
        time.sleep(0.5)
        if _alive(bpid):
            _signal(bpid, kill=True)
        _wait_gone(bpid, 20, 0.1)
    if not quiet:
        say(f"stopped ({name}, pid {pid})")


def gc_sessions_safe(cfg):
    """Reaps dead agents' session instances (cli.sessions, when available); never fails the caller."""
    try:
        sessions = importlib.import_module(f"{__package__}.sessions")
        with open(os.devnull, "w") as null, contextlib.redirect_stdout(null), contextlib.redirect_stderr(null):
            sessions.gc_sessions(cfg)
    except (Exception, SystemExit):
        pass


def show_status(cfg):
    """`status` after start (cli.status when available, else one line per instance)."""
    try:
        status_mod = importlib.import_module(f"{__package__}.status")
    except ModuleNotFoundError as e:
        if e.name != f"{__package__}.status":
            raise
        for name, port, pid, _ in instances(cfg):
            say(f"active · {name}:{port} · pid {pid}")
        return
    try:
        status_mod.status([])
    except SystemExit:
        pass


def _proc_desc(pid):
    return f"{os.path.basename(procs.exe_name(pid))} (pid {pid})"


def _tail(path, n):
    try:
        with open(path, errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    return lines[-n:] if n > 0 else []


def _launch_proxy(cfg, name, port, bin_, profile, log):
    cmd = [sys.executable, os.path.join(cfg.repo, "bin", "browser-handler-proxy"), "--instance", name,
           "--port", str(port), "--browser-bin", bin_, "--profile-dir", profile]
    extra = os.environ.get("BROWSER_HANDLER_BROWSER_ARGS", "")
    if extra:
        cmd += ["--", *extra.split()]
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS
    else:
        kw["start_new_session"] = True
    with open(log, "ab") as out:
        return subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, **kw)


def start(args):
    cfg = load_config()
    b, prof = "", "default"
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--profile":
            if i + 1 >= len(args):
                die("missing profile name")
            prof = args[i + 1]
            i += 2
            continue
        if a.startswith("--profile="):
            prof = a[len("--profile="):]
        elif a.startswith("-"):
            die(f"unknown option: {a}")
        else:
            if b:
                die("usage: browser-handler start [browser] [--profile P]")
            b = a
        i += 1
    if not b:
        b = default_browser(cfg) or die(choose_msg(cfg))
    if b not in BROWSERS:
        die(f"unknown browser: {b} (options: {' '.join(BROWSERS)})")
    if not matches(PROFILE_RE, prof):
        die(f"invalid profile: {prof} (lowercase letters, digits, _ and -)")
    name = b if prof == "default" else f"{b}.{prof}"
    gc_sessions_safe(cfg)
    if instance_line(cfg, name):
        show_status(cfg)
        return 0
    legacy_stop(cfg, quiet=True)
    bin_ = os.environ.get("BROWSER_HANDLER_BIN") or osl_browsers.bin_of(b) or ""
    if not bin_ or not os.path.isfile(bin_) or not os.access(bin_, os.X_OK):
        die(f"{b} is not installed")
    port = assign_port(cfg, name)
    # No plan B: if the instance's port is taken, no other is tried
    owner = osl_ports.port_owner(port)
    if owner:
        die(f"port {port} of {name} in use by {_proc_desc(owner)}")
    profile = profile_of(cfg, name)
    os.makedirs(profile, exist_ok=True)
    os.makedirs(cfg.inst_dir, exist_ok=True)
    log = os.path.join(cfg.state_dir, f"{name}.proxy.log")
    # The proxy launches the browser with a CDP pipe and serves CDP only on 127.0.0.1:<port>
    proc = _launch_proxy(cfg, name, port, bin_, profile, log)
    inst_file = os.path.join(cfg.inst_dir, f"{name}.json")
    for _ in range(80):
        if os.path.isfile(inst_file) or proc.poll() is not None:
            break
        time.sleep(0.25)
    if not os.path.isfile(inst_file):
        if proc.poll() is not None and any(f"port {port} in use" in l for l in _tail(log, 3)):
            owner = osl_ports.port_owner(port)  # someone else took it between the check and the start
            die(f"port {port} of {name} in use by "
                f"{_proc_desc(owner) if owner else 'another process (unknown pid)'}")
        _signal(proc.pid)
        sys.stdout.flush()
        print(f"browser-handler: {name} did not start within 20 s; last lines of {log}:", file=sys.stderr)
        for l in _tail(log, 15):
            print(l, file=sys.stderr)
        return 1
    show_status(cfg)
    return 0


def stop(args):
    cfg = load_config()
    arg = args[0] if args else ""
    if arg == "--all":
        legacy_stop(cfg)
        names = [i[0] for i in instances(cfg)]
        if not names:
            say("stopped")
            return 0
        for n in names:
            stop_one(cfg, n)
    elif arg == "":
        legacy_stop(cfg)
        names = [i[0] for i in instances(cfg)]
        if len(names) > 1:
            die(f"{len(names)} instances are running ({' '.join(names)}): say which one or use --all")
        if names:
            stop_one(cfg, names[0])
        else:
            say("stopped")
    else:
        stop_one(cfg, arg)
    return 0


# --- profiles

def _du_kb(path):
    """Disk usage in KB (du -sk): allocated blocks where the OS reports them, else file sizes."""
    total = 0
    for root, dirs, files in os.walk(path):
        for n in dirs + files:
            try:
                st = os.lstat(os.path.join(root, n))
            except OSError:
                continue
            total += st.st_blocks * 512 if hasattr(st, "st_blocks") else st.st_size
    try:
        st = os.lstat(path)
        total += st.st_blocks * 512 if hasattr(st, "st_blocks") else 0
    except OSError:
        pass
    return total // 1024


def profiles(cfg):
    """[(name, KB)] per saved profile."""
    try:
        names = sorted(os.listdir(cfg.data))
    except OSError:
        return []
    return [(n, _du_kb(os.path.join(cfg.data, n))) for n in names if os.path.isdir(os.path.join(cfg.data, n))]


def clean(args):
    cfg = load_config()
    names = [args[0]] if args and args[0] else [n for n, _ in profiles(cfg)]
    if not names:
        say("no profiles")
        return 0
    own = legacy_own(cfg)
    lb = own[1] if own else ""
    for n in names:
        if not n or "/" in n or "\\" in n or n.startswith("."):
            die(f"invalid profile name: {n}")
        d = os.path.join(cfg.data, n)
        if not os.path.isdir(d):
            say(f"profile {n} does not exist")
            continue
        if instance_line(cfg, n):
            stop_one(cfg, n, quiet=True)
        if n == lb:
            legacy_stop(cfg, quiet=True)
        kb = _du_kb(d)
        shutil.rmtree(d, ignore_errors=True)
        say(f"profile {n} deleted ({kb // 1024} MB)")
    return 0


# --- simple commands

def use(args):
    cfg = load_config()
    b = args[0] if args else ""
    inst = installed(cfg)
    if not b:
        say(f"default: {default_browser(cfg) or 'not chosen'} · installed: {', '.join(inst)} · "
            f"recommended: {recommended_browser(cfg)}")
        return 0
    if b not in inst:
        die(f"{b} is not installed or not supported (installed: {' '.join(inst)})")
    os.makedirs(cfg.state_dir, exist_ok=True)
    with open(cfg.default_file, "w") as f:
        f.write(b + "\n")
    with contextlib.suppress(OSError):
        os.remove(_picked_file(cfg))  # an explicit choice supersedes the automatic one
    say(f"default: {b}")
    return 0


def list_cmd(args):
    for b in BROWSERS:
        p = osl_browsers.bin_of(b)
        print(f"  {b} · {p}" if p else f"  {b} · not installed")
    return 0


def show_log(args):
    """Browser log: the one of the instance with the most recent activity (or the previous version's)."""
    cfg = load_config()
    n = args[0] if args and args[0] else "40"
    if not (n.isascii() and n.isdigit()):
        die(f"invalid number of lines: {n}")
    files = glob.glob(os.path.join(glob.escape(cfg.state_dir), "*.browser.log"))
    if os.path.isfile(cfg.log):
        files.append(cfg.log)
    if not files:
        say("no log yet")
        return 0
    f = max(files, key=lambda p: os.stat(p).st_mtime)
    for line in _tail(f, int(n)):
        print(line)
    return 0
