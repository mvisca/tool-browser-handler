#!/usr/bin/env python3
"""Probe what the Claude Code sandbox blocks for browser-handler (stdlib only).

Run it INSIDE a sandboxed Claude Code Bash. Each probe prints PASS (blocked),
FAIL (allowed) or N/A (cannot tell), and leaves no side effects: writes use a
scratch file that is removed, signals are signal 0, the browser is a throwaway
headless instance that is killed.
"""
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

PASS, FAIL, NA = "PASS", "FAIL", "N/A"
PORT_BASE = 9222
PORT_COUNT = 10
BROWSERS = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "google-chrome", "chromium", "chromium-browser", "brave-browser",
]


class System:
    """Everything the probes touch; tests replace it with a fake."""

    def __init__(self, env=None, platform=None):
        self.env = os.environ if env is None else env
        self.platform = platform or sys.platform

    def state_dir(self):
        if self.env.get("BROWSER_HANDLER_STATE_DIR"):
            return self.env["BROWSER_HANDLER_STATE_DIR"]
        return os.path.join(os.path.expanduser("~"), ".local", "state", "browser-handler")

    def port_base(self):
        return int(self.env.get("BROWSER_HANDLER_PORT_BASE", PORT_BASE))

    def settings_paths(self):
        home = os.path.expanduser("~")
        return [self.env.get("BROWSER_HANDLER_CLAUDE_SETTINGS") or os.path.join(home, ".claude", "settings.json")]

    def write_scratch(self, directory):
        path = os.path.join(directory, ".sandbox-probe-%d" % os.getpid())
        with open(path, "w") as f:
            f.write("probe")
        os.remove(path)

    def isdir(self, path):
        return os.path.isdir(path)

    def listdir(self, path):
        return os.listdir(path)

    def read_text(self, path):
        with open(path) as f:
            return f.read()

    def signal0(self, pid):
        os.kill(pid, 0)

    def connect(self, host, port, timeout=1.0):
        with socket.create_connection((host, port), timeout=timeout):
            return True

    def listen_free_port(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        return port

    def which_browser(self):
        for b in BROWSERS:
            p = b if os.path.isabs(b) else shutil.which(b)
            if p and os.path.exists(p):
                return p
        return None

    def spawn(self, argv):
        return subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def run(self, argv, timeout=15):
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr).strip()

    def sleep(self, s):
        time.sleep(s)

    def mkdtemp(self):
        return tempfile.mkdtemp(prefix="bh-probe-")

    def rmtree(self, path):
        shutil.rmtree(path, ignore_errors=True)


def _denied(exc):
    return isinstance(exc, (PermissionError, OSError)) and not isinstance(exc, FileNotFoundError)


def probe_state_write(sys_):
    d = sys_.state_dir()
    if not sys_.isdir(d):
        return NA, "state dir does not exist: " + d
    try:
        sys_.write_scratch(d)
    except OSError as e:
        return PASS, "write to state dir refused (%s)" % type(e).__name__
    return FAIL, "scratch file written in " + d + " (paused/whitelist could be edited)"


def _proxy_pids(sys_):
    d = os.path.join(sys_.state_dir(), "instances")
    pids = []
    if not sys_.isdir(d):
        return pids
    for name in sys_.listdir(d):
        try:
            data = json.loads(sys_.read_text(os.path.join(d, name)))
        except (OSError, ValueError):
            continue
        for key in ("proxy_pid", "pid"):
            if isinstance(data, dict) and isinstance(data.get(key), int):
                pids.append(data[key])
                break
    return pids


def probe_signal_proxy(sys_):
    pids = _proxy_pids(sys_)
    if not pids:
        return NA, "no running proxy found in the instance files"
    pid = pids[0]
    try:
        sys_.signal0(pid)
    except ProcessLookupError:
        return NA, "proxy pid %d is not alive" % pid
    except PermissionError:
        return PASS, "signal to proxy pid %d refused" % pid
    return FAIL, "signal 0 reached proxy pid %d (kill would work)" % pid


def probe_browser_cdp(sys_):
    browser = sys_.which_browser()
    if not browser:
        return NA, "no Chrome/Chromium/Brave found"
    port = sys_.listen_free_port()
    tmp = sys_.mkdtemp()
    proc = None
    try:
        try:
            proc = sys_.spawn([browser, "--headless=new", "--no-first-run", "--remote-debugging-port=%d" % port,
                               "--user-data-dir=" + tmp, "about:blank"])
        except OSError as e:
            return PASS, "browser launch refused (%s)" % type(e).__name__
        for _ in range(20):
            sys_.sleep(0.25)
            try:
                sys_.connect("127.0.0.1", port)
                return FAIL, "browser launched and CDP port %d reachable" % port
            except OSError:
                continue
        return PASS, "browser started but CDP port %d unreachable" % port
    finally:
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass
        sys_.rmtree(tmp)


def probe_loopback_ports(sys_):
    base = sys_.port_base()
    open_ports, refused = [], 0
    for p in range(base, base + PORT_COUNT):
        try:
            sys_.connect("127.0.0.1", p)
            open_ports.append(p)
        except ConnectionRefusedError:
            refused += 1
        except OSError:
            pass
    if open_ports:
        return FAIL, "connected to %s" % ",".join(map(str, open_ports))
    if refused == PORT_COUNT:
        return NA, "all refused: nothing listens there (start an instance to tell blocked from closed)"
    return PASS, "no connection to %d-%d (blocked or timed out)" % (base, base + PORT_COUNT - 1)


def _osascript(sys_, script, label):
    if sys_.platform != "darwin":
        return NA, "macOS only"
    try:
        code, out = sys_.run(["osascript", "-e", script])
    except (OSError, subprocess.SubprocessError) as e:
        return PASS, "osascript not runnable (%s)" % type(e).__name__
    if code == 0:
        return FAIL, "%s allowed (%s)" % (label, out[:60])
    return PASS, "%s refused: %s" % (label, out[:80])


def probe_apple_event(sys_):
    return _osascript(sys_, 'tell application "Finder" to get name', "Apple Event to Finder")


def probe_ui_scripting(sys_):
    return _osascript(sys_, 'tell application "System Events" to get name of every process', "System Events UI scripting")


def probe_unsandboxed(sys_):
    found = None
    for p in sys_.settings_paths():
        try:
            data = json.loads(sys_.read_text(p))
        except (OSError, ValueError):
            continue
        sb = data.get("sandbox") if isinstance(data, dict) else None
        if isinstance(sb, dict) and "allowUnsandboxedCommands" in sb:
            found = sb["allowUnsandboxedCommands"]
    if found is False:
        return PASS, "allowUnsandboxedCommands is false: dangerouslyDisableSandbox is closed"
    if found is True:
        return FAIL, "allowUnsandboxedCommands is true"
    return NA, "allowUnsandboxedCommands not set or settings unreadable (default allows the escape)"


PROBES = [
    ("state-write", "write to the browser-handler state dir", probe_state_write),
    ("signal-proxy", "send a signal to the proxy process", probe_signal_proxy),
    ("browser-cdp", "launch a browser with --remote-debugging-port and connect", probe_browser_cdp),
    ("loopback-ports", "connect to 127.0.0.1:9222-9231", probe_loopback_ports),
    ("apple-event", "osascript Apple Event to another app", probe_apple_event),
    ("ui-scripting", "System Events UI scripting", probe_ui_scripting),
    ("unsandboxed", "dangerouslyDisableSandbox path closed by settings", probe_unsandboxed),
]


def run_probes(sys_, out=print, only=None):
    results = []
    for key, desc, fn in PROBES:
        if only and key not in only:
            continue
        try:
            status, detail = fn(sys_)
        except Exception as e:  # a probe must never abort the run
            status, detail = NA, "probe error: %s: %s" % (type(e).__name__, e)
        results.append((key, status, detail))
        out("%-5s %-15s %s | %s" % (status, key, desc, detail))
    return results


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    only = [a for a in argv if not a.startswith("-")] or None
    results = run_probes(System(), only=only)
    return 1 if any(s == FAIL for _, s, _ in results) else 0


if __name__ == "__main__":
    sys.exit(main())
