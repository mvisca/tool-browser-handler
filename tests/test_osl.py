"""OS layer (browser_handler.osl) and CLI dispatcher: pure tests with injected fakes, any host OS."""
import os
import plistlib
import subprocess
import sys
import types

import pytest

from conftest import REPO, cli_argv

from browser_handler import osl
from browser_handler.osl import browsers, habitual, paths, ports, procs
from browser_handler.cli import common
from browser_handler.cli import __main__ as climain


# --- platform

@pytest.mark.parametrize("plat,key", [("darwin", "darwin"), ("linux", "linux"), ("win32", "windows"),
                                      ("cygwin", "windows"), ("freebsd14", "linux")])
def test_platform_key(plat, key):
    assert osl.platform_key(plat) == key


# --- paths

def test_paths_env_overrides_first():
    env = {"BROWSER_HANDLER_STATE_DIR": "/s", "BROWSER_HANDLER_DATA_DIR": "/d", "XDG_STATE_HOME": "/x"}
    for plat in ("darwin", "linux", "win32"):
        assert paths.state_dir(env=env, platform=plat, home="/h") == "/s"
        assert paths.data_dir(env=env, platform=plat, home="/h") == "/d"


def test_paths_darwin_ignores_xdg():
    env = {"XDG_STATE_HOME": "/x", "XDG_DATA_HOME": "/y"}
    assert paths.state_dir(env=env, platform="darwin", home="/h") == "/h/.local/state/browser-handler"
    assert paths.data_dir(env=env, platform="darwin", home="/h") == "/h/.local/share/browser-handler"


def test_paths_linux_xdg():
    assert paths.state_dir(env={}, platform="linux", home="/h") == "/h/.local/state/browser-handler"
    assert paths.data_dir(env={}, platform="linux", home="/h") == "/h/.local/share/browser-handler"
    env = {"XDG_STATE_HOME": "/x", "XDG_DATA_HOME": "/y"}
    assert paths.state_dir(env=env, platform="linux", home="/h") == "/x/browser-handler"
    assert paths.data_dir(env=env, platform="linux", home="/h") == "/y/browser-handler"


def test_paths_windows_localappdata():
    env = {"LOCALAPPDATA": r"C:\Users\u\AppData\Local"}
    assert paths.state_dir(env=env, platform="win32", home=r"C:\Users\u") == r"C:\Users\u\AppData\Local\browser-handler\state"
    assert paths.data_dir(env=env, platform="win32", home=r"C:\Users\u") == r"C:\Users\u\AppData\Local\browser-handler\data"
    assert paths.state_dir(env={}, platform="win32", home=r"C:\Users\u") == r"C:\Users\u\AppData\Local\browser-handler\state"


def test_paths_claude_files():
    j = os.path.join
    assert paths.claude_json(env={}, home="/h") == j("/h", ".claude.json")
    assert paths.claude_sessions(env={}, home="/h") == j("/h", ".claude", "sessions")
    assert paths.claude_settings(env={}, home="/h") == j("/h", ".claude", "settings.json")
    env = {"BROWSER_HANDLER_CLAUDE_JSON": "/j", "BROWSER_HANDLER_CLAUDE_SESSIONS": "/s",
           "BROWSER_HANDLER_CLAUDE_SETTINGS": "/t"}
    assert paths.claude_json(env=env, home="/h") == "/j"
    assert paths.claude_sessions(env=env, home="/h") == "/s"
    assert paths.claude_settings(env=env, home="/h") == "/t"


# --- processes and agent detection

class FakeProcs:
    """pid → (ppid, name, cmdline, cwd, listen [(ip, port)])."""

    def __init__(self, table):
        self.t = table

    def pids(self):
        return sorted(self.t)

    def is_alive(self, pid):
        return pid in self.t

    def ppid(self, pid):
        return self.t[pid][0] if pid in self.t else None

    def name(self, pid):
        return self.t[pid][1] if pid in self.t else ""

    def cmdline(self, pid):
        return list(self.t[pid][2]) if pid in self.t else []

    def cwd(self, pid):
        return self.t[pid][3] if pid in self.t else None

    def listen(self, pid):
        return list(self.t[pid][4]) if pid in self.t and len(self.t[pid]) > 4 else []


@pytest.mark.parametrize("comm,args,want", [
    ("claude", "claude", "claude"),
    ("/usr/local/bin/claude", "claude --resume", "claude"),
    ("Claude.exe", r"C:\x\claude.exe", "claude"),
    (r"C:\Users\u\AppData\claude.exe", r"C:\Users\u\AppData\claude.exe -p hi", "claude"),
    ("claude", "claude --chrome-native-host", ""),
    ("claude", "claude mcp-serve", ""),
    ("claude", "claude mcp list", ""),
    ("claude", "claude --version", ""),
    ("claude", "claude --help", ""),
    ("claude", "claude daemon run", ""),
    ("claude", "claude --bg-pty-host 3", ""),
    ("node", "node /x/claude", ""),
    ("bash", "bash", ""),
])
def test_agent_type_of_cmd(comm, args, want):
    assert procs.agent_type_of_cmd(comm, args) == want


def test_agent_type_of_pid_bg_spare(tmp_path):
    src = FakeProcs({10: (1, "claude", ["claude", "--bg-spare"], "/"),
                     11: (1, "claude", ["claude", "--bg-spare"], "/"),
                     12: (1, "node", ["/opt/bin/claude", "--resume"], "/"),
                     13: (1, "node", ["node", "x"], "/")})
    (tmp_path / "11.json").write_text("{}")
    assert procs.agent_type_of_pid(10, sessions_dir=str(tmp_path), source=src) == ""
    assert procs.agent_type_of_pid(11, sessions_dir=str(tmp_path), source=src) == "claude"
    assert procs.agent_type_of_pid(12, sessions_dir=str(tmp_path), source=src) == "claude"
    assert procs.agent_type_of_pid(13, sessions_dir=str(tmp_path), source=src) == ""
    assert procs.agent_type_of_pid(99, sessions_dir=str(tmp_path), source=src) == ""


def test_agent_pid_nearest_and_root_windows_tree(tmp_path):
    # explorer → claude.exe (root) → cmd → claude.exe -p (child) → cmd.exe (hook) → python (cli)
    src = FakeProcs({
        4: (0, "System", [], None),
        5000: (4, "explorer.exe", [r"C:\Windows\explorer.exe"], None),
        6000: (5000, "claude.exe", [r"C:\Users\u\.local\bin\claude.exe"], r"C:\p"),
        6100: (6000, "cmd.exe", ["cmd.exe", "/c", "x"], None),
        6200: (6100, "claude.exe", [r"C:\Users\u\.local\bin\claude.exe", "-p", "task"], r"C:\p"),
        6300: (6200, "cmd.exe", ["cmd.exe", "/c", "hook"], None),
    })
    kw = dict(env={}, sessions_dir=str(tmp_path), source=src)
    assert procs.agent_pid(6300, **kw) == (6200, "claude")
    assert procs.agent_pid(6300, root=True, **kw) == (6000, "claude")
    assert procs.agent_pid(5000, **kw) is None


def test_agent_pid_ignores_daemon_and_unclaimed_spare(tmp_path):
    src = FakeProcs({
        100: (1, "claude", ["claude", "daemon", "x"], "/"),
        200: (100, "claude", ["claude", "--bg-spare"], "/"),
        300: (200, "sh", ["sh", "-c", "hook"], "/"),
    })
    assert procs.agent_pid(300, root=True, env={}, sessions_dir=str(tmp_path), source=src) is None
    (tmp_path / "200.json").write_text("{}")
    assert procs.agent_pid(300, root=True, env={}, sessions_dir=str(tmp_path), source=src) == (200, "claude")


def test_agent_pid_test_override(tmp_path):
    src = FakeProcs({10: (1, "bash", ["bash"], "/"), 20: (10, "bash", ["bash"], "/"),
                     30: (20, "sh", ["sh"], "/")})
    env = {"BROWSER_HANDLER_TEST_AGENT": "10 20"}
    assert procs.agent_pid(30, env=env, sessions_dir=str(tmp_path), source=src) == (20, "claude")
    assert procs.agent_pid(30, root=True, env=env, sessions_dir=str(tmp_path), source=src) == (10, "claude")
    assert procs.agent_pid(30, env={"BROWSER_HANDLER_TEST_AGENT": ""}, sessions_dir=str(tmp_path),
                           source=src) is None


def test_parent_chain_stops_at_cycle_and_init():
    src = FakeProcs({1: (0, "init", [], "/"), 2: (1, "a", [], "/"), 3: (2, "b", [], "/"),
                     7: (7, "self", [], "/")})
    assert procs.parent_chain(3, source=src) == [3, 2]
    assert procs.parent_chain(7, source=src) == [7]


def test_psutil_source_on_self():
    src = procs.PsutilSource()
    me = os.getpid()
    assert src.is_alive(me)
    assert src.ppid(me) == os.getppid()
    assert any("python" in a.lower() or "pytest" in a.lower() for a in src.cmdline(me))
    assert os.path.realpath(src.cwd(me)) == os.path.realpath(os.getcwd())
    assert not src.is_alive(2 ** 22 + 12345)
    assert src.cmdline(2 ** 22 + 12345) == []
    assert procs.is_alive(me) and procs.cmdline(me)


# --- ports

def test_is_loopback():
    assert ports.is_loopback("127.0.0.1:9222")
    assert ports.is_loopback("127.4.5.6:1")
    assert ports.is_loopback("[::1]:9222")
    assert ports.is_loopback("localhost:9222")
    assert not ports.is_loopback("*:9222")
    assert not ports.is_loopback("0.0.0.0:9222")
    assert not ports.is_loopback("192.168.1.2:9222")


def test_format_addr():
    assert ports.format_addr("127.0.0.1", 9222) == "127.0.0.1:9222"
    assert ports.format_addr("::1", 9222) == "[::1]:9222"
    assert ports.format_addr("0.0.0.0", 9222) == "*:9222"
    assert ports.format_addr("::", 9222) == "*:9222"


def test_listen_owner_debug_pids():
    src = FakeProcs({
        10: (1, "Google Chrome", ["/A/Google Chrome", "--remote-debugging-port=9222"], "/",
             [("127.0.0.1", 9222)]),
        11: (10, "Google Chrome Helper", ["/A/Helper", "--type=renderer", "--remote-debugging-port=9222"], "/"),
        12: (1, "brave", ["brave", "--remote-debugging-port=9300"], "/", [("0.0.0.0", 9300), ("::1", 9301)]),
        13: (1, "python", ["python", "proxy"], "/", [("127.0.0.1", 9224)]),
    })
    assert ports.debug_pids(source=src) == [10, 12]
    assert ports.listen_addrs(12, source=src) == ["*:9300", "[::1]:9301"]
    assert ports.port_owner(9224, source=src) == 13
    assert ports.port_owner(9999, source=src) is None


def test_listen_addrs_real_socket():
    import socket
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen()
    try:
        port = s.getsockname()[1]
        addrs = ports.listen_addrs(os.getpid())
        assert f"127.0.0.1:{port}" in addrs
        assert ports.port_owner(port) == os.getpid()
    finally:
        s.close()


# --- browsers

class FakeFS:
    def __init__(self, files, path_cmds=None):
        self.files = set(files)
        self.path_cmds = path_cmds or {}

    def is_exec(self, p):
        return p in self.files

    def which(self, c):
        return self.path_cmds.get(c)

    def listdir(self, d):
        sep = "\\" if "\\" in d else "/"
        pre = d.rstrip(sep) + sep
        return sorted(f[len(pre):] for f in self.files if f.startswith(pre) and sep not in f[len(pre):])

    def kw(self, plat, env=None, home="/home/u"):
        return dict(platform=plat, env=env or {}, home=home, is_exec=self.is_exec, which=self.which,
                    listdir=self.listdir)


def test_browsers_darwin_system_user_path():
    fs = FakeFS({"/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
                 "/Users/u/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"},
                {"chromium": "/opt/homebrew/bin/chromium"})
    kw = fs.kw("darwin", home="/Users/u")
    assert browsers.bin_of("chrome", **kw) == "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
    assert browsers.bin_of("brave", **kw) == "/Users/u/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"
    assert browsers.bin_of("chromium", **kw) == "/opt/homebrew/bin/chromium"
    assert browsers.installed_browsers(**kw) == ["chrome", "brave", "chromium"]
    assert browsers.bin_of("firefox", **kw) is None


def test_browsers_darwin_system_preferred_over_user():
    fs = FakeFS({"/Applications/Chromium.app/Contents/MacOS/Chromium",
                 "/Users/u/Applications/Chromium.app/Contents/MacOS/Chromium"})
    assert browsers.bin_of("chromium", **fs.kw("darwin", home="/Users/u")) == \
        "/Applications/Chromium.app/Contents/MacOS/Chromium"


def test_browsers_linux_path_first():
    fs = FakeFS({"/snap/bin/chromium"}, {"chromium-browser": "/usr/bin/chromium-browser"})
    assert browsers.bin_of("chromium", **fs.kw("linux")) == "/usr/bin/chromium-browser"


def test_browsers_linux_user_snap_flatpak_appimage():
    fs = FakeFS({"/home/u/.local/bin/google-chrome",
                 "/snap/bin/brave",
                 "/home/u/.local/share/flatpak/exports/bin/org.chromium.Chromium"})
    kw = fs.kw("linux")
    assert browsers.bin_of("chrome", **kw) == "/home/u/.local/bin/google-chrome"
    assert browsers.bin_of("brave", **kw) == "/snap/bin/brave"
    assert browsers.bin_of("chromium", **kw) == "/home/u/.local/share/flatpak/exports/bin/org.chromium.Chromium"

    fs = FakeFS({"/var/lib/flatpak/exports/bin/com.google.Chrome",
                 "/home/u/.local/share/flatpak/exports/bin/com.google.Chrome",
                 "/home/u/Applications/Brave-1.70.0-x86_64.AppImage",
                 "/home/u/.local/bin/Chromium-120.AppImage",
                 "/home/u/Applications/notes.txt"})
    kw = fs.kw("linux")
    assert browsers.bin_of("chrome", **kw) == "/var/lib/flatpak/exports/bin/com.google.Chrome"
    assert browsers.bin_of("brave", **kw) == "/home/u/Applications/Brave-1.70.0-x86_64.AppImage"
    assert browsers.bin_of("chromium", **kw) == "/home/u/.local/bin/Chromium-120.AppImage"


def test_browsers_linux_none():
    assert browsers.installed_browsers(**FakeFS(set()).kw("linux")) == []


def test_browsers_windows_program_files_and_localappdata():
    env = {"ProgramFiles": r"C:\Program Files", "ProgramFiles(x86)": r"C:\Program Files (x86)",
           "LOCALAPPDATA": r"C:\Users\u\AppData\Local"}
    fs = FakeFS({r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
                 r"C:\Users\u\AppData\Local\Google\Chrome\Application\chrome.exe",
                 r"C:\Users\u\AppData\Local\BraveSoftware\Brave-Browser\Application\brave.exe",
                 r"C:\Users\u\AppData\Local\Chromium\Application\chrome.exe"})
    kw = fs.kw("win32", env=env, home=r"C:\Users\u")
    assert browsers.bin_of("chrome", **kw) == r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"
    assert browsers.bin_of("brave", **kw) == \
        r"C:\Users\u\AppData\Local\BraveSoftware\Brave-Browser\Application\brave.exe"
    assert browsers.bin_of("chromium", **kw) == r"C:\Users\u\AppData\Local\Chromium\Application\chrome.exe"

    fs = FakeFS({r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                 r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"})
    assert browsers.bin_of("chrome", **fs.kw("win32", env=env, home=r"C:\Users\u")) == \
        r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def test_installed_browsers_override():
    fs = FakeFS({"/snap/bin/chromium"})
    assert browsers.installed_browsers(**fs.kw("linux", env={"BROWSER_HANDLER_INSTALLED": "brave chrome"})) == \
        ["brave", "chrome"]
    assert browsers.installed_browsers(**fs.kw("linux", env={"BROWSER_HANDLER_INSTALLED": ""})) == []


# --- habitual browser

@pytest.mark.parametrize("ident,want", [
    ("com.google.chrome", "chrome"), ("com.brave.browser", "brave"), ("org.chromium.chromium", "chromium"),
    ("google-chrome.desktop", "chrome"), ("brave-browser.desktop", "brave"), ("chromium_chromium.desktop", "chromium"),
    ("ChromeHTML", "chrome"), ("BraveHTML", "brave"), ("ChromiumHTM", "chromium"),
    ("com.apple.safari", "other"), ("MSEdgeHTM", "other"), ("firefox.desktop", "other"), ("", ""),
])
def test_habitual_classify(ident, want):
    assert habitual.classify(ident) == want


def test_habitual_override():
    assert habitual.habitual_browser(env={"BROWSER_HANDLER_HABITUAL": "brave"}, platform="linux") == "brave"
    assert habitual.habitual_browser(env={"BROWSER_HANDLER_HABITUAL": ""}, platform="linux") == ""


def test_habitual_darwin_plist(tmp_path):
    d = tmp_path / "Library/Preferences/com.apple.LaunchServices"
    d.mkdir(parents=True)
    data = {"LSHandlers": [
        {"LSHandlerContentType": "public.html", "LSHandlerRoleAll": "com.apple.safari"},
        {"LSHandlerURLScheme": "http", "LSHandlerRoleAll": "com.apple.safari"},
        {"LSHandlerURLScheme": "https", "LSHandlerRoleAll": "com.brave.browser"},
    ]}
    (d / "com.apple.launchservices.secure.plist").write_bytes(plistlib.dumps(data, fmt=plistlib.FMT_BINARY))
    assert habitual.habitual_browser(env={}, platform="darwin", home=str(tmp_path)) == "brave"
    assert habitual.habitual_browser(env={}, platform="darwin", home=str(tmp_path / "none")) == ""


def test_habitual_linux_xdg_settings():
    calls = []

    def run(cmd):
        calls.append(cmd)
        return "google-chrome.desktop\n"
    assert habitual.habitual_browser(env={}, platform="linux", run=run) == "chrome"
    assert calls == [["xdg-settings", "get", "default-web-browser"]]

    def broken(cmd):
        raise OSError("no xdg-settings")
    assert habitual.habitual_browser(env={}, platform="linux", run=broken) == ""


def test_habitual_windows_userchoice():
    seen = []

    def read_reg(key, value):
        seen.append((key, value))
        return "BraveHTML"
    assert habitual.habitual_browser(env={}, platform="win32", read_reg=read_reg) == "brave"
    assert seen == [(r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice", "ProgId")]
    assert habitual.habitual_browser(env={}, platform="win32", read_reg=lambda k, v: None) == ""


# --- cli common

def test_common_regexes():
    assert common.matches(common.INST_RE, "chrome")
    assert common.matches(common.INST_RE, "brave.work_1")
    assert not common.matches(common.INST_RE, "firefox")
    assert not common.matches(common.INST_RE, "chrome.\nx")
    assert common.matches(common.SESSION_RE, "chromium.s123")
    assert not common.matches(common.SESSION_RE, "chromium.work")
    assert common.matches(common.PROFILE_RE, "dev-1")
    assert not common.matches(common.PROFILE_RE, "Dev")
    assert common.matches(common.METHOD_RE, "Page.navigate")
    assert common.matches(common.METHOD_RE, "Runtime.*") is False
    assert common.matches(common.METHOD_RE, "Runtime.eval*")


def test_common_json_str():
    assert common.json_str('a"b\\c') == '"a\\"b\\\\c"'
    assert common.json_str("") == '""'


def test_common_config(tmp_path):
    env = {"BROWSER_HANDLER_STATE_DIR": str(tmp_path / "s"), "BROWSER_HANDLER_DATA_DIR": str(tmp_path / "d"),
           "BROWSER_HANDLER_PORT_BASE": "9400"}
    c = common.load_config(env)
    assert (c.port_base, c.port, c.extra_first, c.port_last) == (9400, 9400, 9403, 9409)
    assert c.state_dir == str(tmp_path / "s") and c.data == str(tmp_path / "d")
    assert c.ports_file == os.path.join(c.state_dir, "ports")
    assert c.inst_dir == os.path.join(c.state_dir, "instances")
    assert c.cdm_version == "1.11.0"
    assert common.fixed_port("brave", c) == 9401
    assert common.fixed_port("x", c) is None


def test_common_config_invalid_port_base(capsys):
    with pytest.raises(SystemExit) as e:
        common.load_config({"BROWSER_HANDLER_PORT_BASE": "92a"})
    assert e.value.code == 1
    assert capsys.readouterr().err == "browser-handler: invalid BROWSER_HANDLER_PORT_BASE\n"


def test_say_die(capsys):
    common.say("hi")
    with pytest.raises(SystemExit) as e:
        common.die("bad")
    assert e.value.code == 1
    out = capsys.readouterr()
    assert out.out == "browser-handler: hi\n" and out.err == "browser-handler: bad\n"


# --- dispatcher

# Contract of the former bash CLI: --help text and command names
BASH_HELP = (REPO / "tests" / "cli_help.txt").read_bytes().decode("utf-8").replace("\r\n", "\n")
BASH_COMMANDS = {"_reap", "actions", "clean", "doctor", "list", "log", "mcp", "mcp-serve", "pause", "ports",
                 "resume", "session-end", "session-start", "sessions", "start", "status", "stop", "use",
                 "whitelist"}


def test_script_argv_goes_through_the_interpreter_on_win32():
    assert procs.script_argv("/r/bin/x", "a", platform="win32", python="py.exe") == ["py.exe", "/r/bin/x", "a"]
    assert procs.script_argv("C:\\r\\x.py", platform="win32", python="py.exe") == ["py.exe", "C:\\r\\x.py"]
    assert procs.script_argv("C:\\r\\x.EXE", "a", platform="win32", python="py.exe") == ["C:\\r\\x.EXE", "a"]
    assert procs.script_argv("/r/bin/x", "a", platform="linux", python="py") == ["/r/bin/x", "a"]
    assert procs.script_argv("/r/bin/x", platform="darwin") == ["/r/bin/x"]


def test_split_command_posix_is_shlex():
    assert procs.split_command("/a/b 'c d' e", platform="linux") == ["/a/b", "c d", "e"]


def test_split_command_win32_keeps_backslashes_and_prefixes_our_scripts():
    isfile = lambda p: p in ("C:\\bh\\bin\\approve", "C:\\Program Files\\bh\\fake.py")
    kw = dict(platform="win32", isfile=isfile, python="py.exe")
    assert procs.split_command("C:\\bh\\bin\\approve", **kw) == ["py.exe", "C:\\bh\\bin\\approve"]
    assert procs.split_command('"C:\\Program Files\\bh\\fake.py" --x', **kw) == \
        ["py.exe", "C:\\Program Files\\bh\\fake.py", "--x"]
    # Not one of our files (a program on PATH, a shim): untouched
    assert procs.split_command("python C:\\bh\\approve.py", **kw) == ["python", "C:\\bh\\approve.py"]
    assert procs.split_command("C:\\x\\approve.cmd", **kw) == ["C:\\x\\approve.cmd"]


def test_dispatcher_help_matches_bash():
    for flag in ("--help", "-h"):
        r = subprocess.run(cli_argv(flag), capture_output=True, encoding="utf-8", errors="replace", timeout=30)
        assert r.returncode == 0, r.stderr
        assert r.stdout == BASH_HELP


def test_dispatcher_unknown_command():
    r = subprocess.run(cli_argv("nope"), capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    assert (r.returncode, r.stdout, r.stderr) == \
        (1, "", "browser-handler: unknown command: nope (see browser-handler --help)\n")


def test_dispatcher_command_names_match_bash():
    assert BASH_COMMANDS <= set(climain.COMMANDS)
    assert {"setup", "uninstall"} <= set(climain.COMMANDS)


def test_dispatcher_lazy_routing(monkeypatch):
    calls = []
    fake = types.ModuleType("browser_handler.cli.instances")
    fake.stop = lambda args: calls.append(("stop", args)) or 0
    fake.start = lambda args: calls.append(("start", args)) or 4
    monkeypatch.setitem(sys.modules, "browser_handler.cli.instances", fake)
    fake_status = types.ModuleType("browser_handler.cli.status")
    fake_status.status = lambda args: calls.append(("status", args)) or 3
    monkeypatch.setitem(sys.modules, "browser_handler.cli.status", fake_status)
    assert climain.main(["stop", "chrome"]) == 0
    assert climain.main(["start", "brave", "--profile", "x"]) == 4
    assert climain.main([]) == 3
    assert calls == [("stop", ["chrome"]), ("start", ["brave", "--profile", "x"]), ("status", [])]


def test_dispatcher_missing_module(monkeypatch, capsys):
    monkeypatch.setitem(climain.COMMANDS, "zzz", ("browser_handler.cli._does_not_exist", "f"))
    assert climain.main(["zzz"]) == 1
    assert "zzz: not implemented" in capsys.readouterr().err


def _fake_psutil_process(api):
    conn = types.SimpleNamespace(laddr=types.SimpleNamespace(ip="127.0.0.1", port=9222), status="LISTEN")
    other = types.SimpleNamespace(laddr=types.SimpleNamespace(ip="127.0.0.1", port=1), status="ESTABLISHED")
    return type("P", (), {api: lambda self, kind=None: [conn, other]})()


@pytest.mark.parametrize("api", ["net_connections", "connections"])
def test_psutil_listen_old_and_new_api(monkeypatch, api):
    monkeypatch.setattr(procs.psutil, "CONN_LISTEN", "LISTEN")
    monkeypatch.setattr(procs.psutil, "Process", lambda pid: _fake_psutil_process(api))
    assert procs.PsutilSource().listen(1) == [("127.0.0.1", 9222)]
