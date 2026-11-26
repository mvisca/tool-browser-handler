"""browser-handler setup/uninstall (cli/setup.py) and autostart (osl/autostart.py), all in-process with a
fake home, fake launchctl runner, fake processes and fake winreg: nothing touches the real system."""
import json
import os
import subprocess
import sys

import pytest

from browser_handler.cli import setup as S
from browser_handler.osl import autostart as A
from browser_handler.osl.autostart import getuid
from conftest import REPO, WIN, write_fake

ALLOW = [f"Bash(browser-handler {c}*)" for c in
         ("start", "stop", "status", "list", "sessions", "log", "actions", "pause", "restart-session")]
ASK = [f"Bash(browser-handler {c}*)" for c in ("resume", "whitelist", "clean", "mcp", "ports")]
GH_ASK = "Bash(gh pr merge*)"
LABEL = "io.github.mvisca.browser-handler-menubar"


def link_target(path):
    """os.readlink in a comparable form: Windows adds the extended-length path prefix and uses backslashes."""
    t = os.readlink(path)
    if t.startswith("\\\\?\\"):
        t = t[4:]
    return os.path.normcase(os.path.normpath(t))


def norm(path):
    return os.path.normcase(os.path.normpath(str(path)))


class FakeSource:
    def __init__(self, procs=None):
        self.procs = dict(procs or {})  # pid -> argv

    def pids(self):
        return list(self.procs)

    def is_alive(self, pid):
        return pid in self.procs

    def cmdline(self, pid):
        return self.procs.get(pid, [])


class FakeKey:
    def __init__(self, reg):
        self.reg = reg

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class FakeWinreg:
    HKEY_CURRENT_USER = "HKCU"
    REG_SZ = 1
    KEY_SET_VALUE = 2

    def __init__(self):
        self.values = {}  # (root, key, name) -> value

    def CreateKey(self, root, key):
        k = FakeKey(self)
        k.path = (root, key)
        return k

    def OpenKey(self, root, key, reserved=0, access=0):
        k = FakeKey(self)
        k.path = (root, key)
        return k

    def SetValueEx(self, k, name, reserved, typ, value):
        self.values[k.path + (name,)] = value

    def QueryValueEx(self, k, name):
        try:
            return self.values[k.path + (name,)], self.REG_SZ
        except KeyError:
            raise FileNotFoundError(name)

    def DeleteValue(self, k, name):
        try:
            del self.values[k.path + (name,)]
        except KeyError:
            raise FileNotFoundError(name)


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    return h


@pytest.fixture
def settings(tmp_path):
    # Example with a foreign hook and a gh ask; written just as the installer would leave it.
    p = tmp_path / "settings.json"
    d = {
        "model": "opus",
        "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say listo"}]}]},
        "permissions": {"ask": [GH_ASK]},
    }
    p.write_text(json.dumps(d, indent=2) + "\n")
    return p


@pytest.fixture
def mkhost(tmp_path, home, settings):
    calls, killed, spawned = [], [], []

    def run(argv):
        calls.append(" ".join(argv))
        return 1 if argv[:2] == ["launchctl", "print"] else 0

    def make(platform="darwin", procs=None, env=None, **kw):
        e = {"BROWSER_HANDLER_CLAUDE_SETTINGS": str(settings), "PATH": "", "BROWSER_HANDLER_INSTALLED": "chrome",
             "BROWSER_HANDLER_STATE_DIR": str(tmp_path / "state")}
        e.update(env or {})
        kw.setdefault("gi_ok", lambda: True)
        kw.setdefault("ask", lambda q: False)  # never prompt for the shell wrapper
        h = S.Host(platform=platform, home=home.as_posix(), env=e, run=run, source=FakeSource(procs),
                   kill=killed.append, spawn=spawned.append, sleep=lambda s: None,
                   which=lambda c: "/fake/" + c, **kw)
        h.calls, h.killed, h.spawned = calls, killed, spawned
        return h
    return make


def hook_cmds(d, event):
    return [h["command"] for g in d.get("hooks", {}).get(event, []) for h in g["hooks"]]


def settings_run(mode, host, settings):
    assert S.setup(["--settings-only", mode], host) == 0
    return json.loads(settings.read_text(encoding="utf-8"))


# --- settings.json ------------------------------------------------------------------------------------

def test_add_migra_browser_dev(settings, home, mkhost):
    d = json.loads(settings.read_text(encoding="utf-8"))
    old = f"{home.as_posix()}/.local/bin/browser-dev"
    for event, arg in (("SessionStart", "session-start"), ("SessionEnd", "session-end")):
        d["hooks"][event] = [{"hooks": [{"type": "command", "command": f"{old} {arg}"}]}]
    d["permissions"]["allow"] = ["Bash(browser-dev *)", "Bash(browser-handler *)"]
    settings.write_text(json.dumps(d, indent=2) + "\n")

    d = settings_run("add", mkhost(), settings)
    link = f"{home.as_posix()}/.local/bin/browser-handler"
    assert hook_cmds(d, "SessionStart") == [f"{link} session-start"]
    assert hook_cmds(d, "SessionEnd") == [f"{link} session-end"]
    assert "Bash(browser-dev *)" not in d["permissions"]["allow"]
    assert "Bash(browser-handler *)" not in d["permissions"]["allow"]


def test_add_idempotente(settings, home, mkhost):
    host = mkhost()
    settings_run("add", host, settings)
    d = settings_run("add", host, settings)
    link = f"{home.as_posix()}/.local/bin/browser-handler"
    assert hook_cmds(d, "SessionStart") == [f"{link} session-start"]
    assert hook_cmds(d, "SessionEnd") == [f"{link} session-end"]
    assert hook_cmds(d, "UserPromptSubmit") == [f"{link} user-prompt"]
    assert hook_cmds(d, "Stop") == ["say listo", f"{link} turn-end"]  # the user's own Stop hook is kept
    assert d["permissions"]["allow"] == ALLOW
    assert d["permissions"]["ask"] == [GH_ASK] + ASK


def test_remove_restaura(settings, mkhost):
    original = settings.read_text(encoding="utf-8")
    host = mkhost()
    settings_run("add", host, settings)
    settings_run("add", host, settings)
    settings_run("remove", host, settings)
    assert settings.read_text(encoding="utf-8") == original


def test_add_reemplaza_hook_de_otra_ruta_y_respeta_ajenos(settings, mkhost):
    d = json.loads(settings.read_text(encoding="utf-8"))
    d["hooks"]["SessionStart"] = [
        {"hooks": [{"type": "command", "command": "/old/repo/bin/browser-handler session-start"}]},
        {"hooks": [{"type": "command", "command": "/x/not-browser-handler session-start"}]},
    ]
    settings.write_text(json.dumps(d), encoding="utf-8")
    d = settings_run("add", mkhost(), settings)
    cmds = hook_cmds(d, "SessionStart")
    assert "/old/repo/bin/browser-handler session-start" not in cmds
    assert cmds[0] == "/x/not-browser-handler session-start" and len(cmds) == 2


def test_settings_inexistente(tmp_path, mkhost):
    p = tmp_path / "nested" / "s.json"
    host = mkhost(env={"BROWSER_HANDLER_CLAUDE_SETTINGS": str(p)})
    assert S.setup(["--settings-only", "remove"], host) == 0
    assert not p.exists()
    d = settings_run("add", host, p)
    assert d["permissions"]["allow"] == ALLOW
    settings_run("remove", host, p)
    assert json.loads(p.read_text(encoding="utf-8")) == {}


def test_settings_only_modo_invalido(mkhost):
    assert S.setup(["--settings-only", "x"], mkhost()) == 2


def test_windows_hook_usa_el_shim_exe_entre_comillas(settings, mkhost, tmp_path):
    scripts = r"C:\Users\Ana Pérez\bh\.venv\Scripts"
    d = settings_run("add", mkhost("win32", scripts_dir=scripts), settings)
    assert hook_cmds(d, "SessionStart") == [f'"{scripts}\\browser-handler.exe" session-start']
    d = settings_run("add", mkhost("win32", scripts_dir=scripts), settings)
    assert len(hook_cmds(d, "SessionStart")) == 1
    settings_run("remove", mkhost("win32", scripts_dir=scripts), settings)
    assert "SessionStart" not in json.loads(settings.read_text(encoding="utf-8")).get("hooks", {})


# --- autostart ---------------------------------------------------------------------------------------

def test_macos_setup_escribe_plist_y_relanza_el_icono(home, mkhost, settings):
    host = mkhost("darwin")
    assert S.setup([], host) == 0
    plist = home / "Library/LaunchAgents" / f"{LABEL}.plist"
    text = plist.read_text()
    assert f"<string>{REPO}/bin/browser-handler-menubar</string>" in text
    assert "<key>SuccessfulExit</key><false/>" in text
    target = f"gui/{getuid()}/{LABEL}"
    assert f"launchctl kickstart -k {target}" in host.calls
    # The kickstart comes after loading the LaunchAgent.
    boot = next(i for i, c in enumerate(host.calls) if c.startswith("launchctl bootstrap "))
    assert host.calls.index(f"launchctl kickstart -k {target}") > boot
    assert link_target(home / ".local/bin/browser-handler") == norm(f"{REPO}/bin/browser-handler")
    assert link_target(home / ".claude/skills/browser-handler") == norm(f"{REPO}/skills/browser-handler")
    assert hook_cmds(json.loads(settings.read_text(encoding="utf-8")), "SessionStart") == \
        [f"{home.as_posix()}/.local/bin/browser-handler session-start"]
    assert host.spawned == [] and host.killed == []

    # Idempotent; uninstall removes plist, links and hooks
    assert S.setup([], host) == 0
    assert S.uninstall([], host) == 0
    assert not plist.exists()
    assert not os.path.lexists(home / ".local/bin/browser-handler")
    assert not os.path.lexists(home / ".claude/skills/browser-handler")
    assert f"launchctl bootout {target}" in host.calls
    assert "SessionStart" not in json.loads(settings.read_text(encoding="utf-8"))["hooks"]


def test_launch_agents_dir_por_env(tmp_path, mkhost, home):
    d = tmp_path / "agents"
    assert S.setup([], mkhost("darwin", env={"BROWSER_HANDLER_LAUNCH_AGENTS": str(d)})) == 0
    assert (d / f"{LABEL}.plist").exists()
    assert not (home / "Library").exists()


def test_linux_desktop_y_relanzamiento(home, mkhost):
    procs = {4242: ["/usr/bin/python3", "/r/bin/browser-handler-menubar"], 7: ["bash"]}
    host = mkhost("linux", procs=procs, env={"DISPLAY": ":0"})
    assert S.setup([], host) == 0
    desk = home / ".config/autostart/browser-handler-tray.desktop"
    text = desk.read_text()
    assert "[Desktop Entry]" in text and A._desktop_quote(f"{REPO}/bin/browser-handler-menubar") in text
    assert host.killed == [4242]
    assert host.spawned == [host.tray_argv()]
    assert host.calls == []  # no launchctl on Linux
    assert S.uninstall([], host) == 0
    assert not desk.exists()
    assert host.killed == [4242, 4242]


def test_linux_sin_display_no_lanza_icono(tmp_path, mkhost):
    d = tmp_path / "auto"
    host = mkhost("linux", env={"BROWSER_HANDLER_AUTOSTART_DIR": str(d)})
    assert S.setup([], host) == 0
    assert (d / "browser-handler-tray.desktop").exists()
    assert host.spawned == []


def test_xdg_config_home(tmp_path, home):
    assert A.xdg_autostart_dir({"XDG_CONFIG_HOME": str(tmp_path / "c")}, str(home)) == str(tmp_path / "c/autostart")


def test_desktop_exec_cita_rutas_con_espacios():
    assert 'Exec="/a b/python" /r/x\n' in A.desktop_entry(["/a b/python", "/r/x"])


def test_windows_valor_run_en_hkcu(mkhost, tmp_path):
    reg = FakeWinreg()
    host = mkhost("win32", winreg=reg, scripts_dir=str(tmp_path))
    assert S.setup([], host) == 0
    key = ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run", "browser-handler-tray")
    assert "browser-handler-menubar" in reg.values[key]
    assert host.spawned == [host.tray_argv()]
    assert S.uninstall([], host) == 0
    assert key not in reg.values
    assert S.uninstall([], host) == 0  # missing value is fine


# --- prerequisites and migration ---------------------------------------------------------------------

def test_python_viejo_falla_diciendo_que_hace_falta(mkhost, capsys, home):
    assert S.setup([], mkhost(version=(3, 9))) == 1
    assert "needs Python ≥ 3.10" in capsys.readouterr().err
    assert not (home / ".local").exists()


def test_faltan_npx_y_navegador_avisa_sin_comandos_de_instalacion(mkhost, capsys):
    host = mkhost("linux", env={"BROWSER_HANDLER_INSTALLED": ""})
    host.which = lambda c: None
    assert S.setup([], host) == 0
    err = capsys.readouterr().err
    assert "needs Node.js with npx" in err
    assert "needs a Chromium-based browser (Chrome, Brave or Chromium)" in err
    for word in ("apt", "brew", "winget", "install "):
        assert word not in err


def test_linux_sin_gi_avisa_que_hace_falta(mkhost, capsys):
    """The venv cannot see the system's PyGObject: warns (what is needed, not how) and installs anyway."""
    assert S.setup([], mkhost("linux", gi_ok=lambda: False)) == 0
    err = capsys.readouterr().err
    assert "the tray icon needs PyGObject (gi" in err and "system site-packages" in err
    for word in ("apt", "dnf", "pip ", "install "):
        assert word not in err
    assert S.setup([], mkhost("linux")) == 0
    assert "PyGObject" not in capsys.readouterr().err
    assert S.setup([], mkhost("darwin", gi_ok=lambda: False)) == 0   # only Linux needs gi
    assert "PyGObject" not in capsys.readouterr().err


def test_migra_browser_dev(home, mkhost):
    share, state = home / ".local/share/browser-dev", home / ".local/state/browser-dev"
    (share / "chrome").mkdir(parents=True)
    state.mkdir(parents=True)
    (state / "pid").write_text("555 chrome\n")
    agents = home / "Library/LaunchAgents"
    agents.mkdir(parents=True)
    (agents / "io.github.mvisca.browser-dev-menubar.plist").write_text("x")
    (home / ".local/bin").mkdir(parents=True)
    os.symlink("/nowhere", home / ".local/bin/browser-dev")
    host = mkhost("darwin", procs={555: ["chrome", f"--user-data-dir={share.as_posix()}/chrome"]})
    assert S.setup([], host) == 0
    assert host.killed == [555]
    assert (home / ".local/share/browser-handler/chrome").is_dir()
    assert (home / ".local/state/browser-handler").is_dir()
    assert not share.exists() and not state.exists()
    assert not (agents / "io.github.mvisca.browser-dev-menubar.plist").exists()
    assert not os.path.lexists(home / ".local/bin/browser-dev")
    assert f"launchctl bootout gui/{getuid()}/io.github.mvisca.browser-dev-menubar" in host.calls


def test_migra_chrome_dev(home, mkhost):
    prof = home / ".local/share/chrome-dev/profile"
    prof.mkdir(parents=True)
    (prof / "Prefs").write_text("{}")
    host = mkhost("linux")
    assert S.setup([], host) == 0
    assert (home / ".local/share/browser-handler/chrome/Prefs").exists()
    assert not (home / ".local/share/chrome-dev").exists()
    assert host.killed == []


def test_skill_propia_del_usuario_no_se_toca(home, mkhost):
    own = home / ".claude/skills/browser-handler"
    own.mkdir(parents=True)
    assert S.setup([], mkhost("linux")) == 0
    assert own.is_dir() and not own.is_symlink()
    assert S.uninstall([], mkhost("linux")) == 0
    assert own.is_dir()


def test_skill_copia_vieja_se_reemplaza_con_copia_de_seguridad(home, mkhost):
    old = home / ".claude/skills/browser-handler"
    old.mkdir(parents=True)
    (old / "SKILL.md").write_text("---\nname: browser-handler\ndescription: old\n---\nold body\n")
    host = mkhost("linux")
    assert S.setup([], host) == 0
    assert old.is_symlink() and link_target(old) == norm(f"{REPO}/skills/browser-handler")
    [bak] = [p for p in old.parent.iterdir() if p.name.startswith("browser-handler.bak-")]
    assert (bak / "SKILL.md.old").read_text().endswith("old body\n") and not (bak / "SKILL.md").exists()
    assert S.setup([], host) == 0   # idempotent: no second backup
    assert len(list(old.parent.iterdir())) == 2


@pytest.mark.parametrize("files", [
    {"SKILL.md": "---\nname: browser-handler\n---\nx\n", "notes.txt": "mine"},   # extra file
    {"SKILL.md": "---\nname: other\n---\nx\n"},                                   # not this tool's skill
    {"SKILL.md": "no frontmatter\n"},
])
def test_skill_personalizada_se_conserva_y_avisa(home, mkhost, capsys, files):
    own = home / ".claude/skills/browser-handler"
    own.mkdir(parents=True)
    for n, t in files.items():
        (own / n).write_text(t)
    assert S.setup([], mkhost("linux")) == 0
    assert own.is_dir() and not own.is_symlink() and sorted(f.name for f in own.iterdir()) == sorted(files)
    assert [p.name for p in own.parent.iterdir()] == ["browser-handler"]
    assert "skill left as is" in capsys.readouterr().err


# --- install.sh: thin wrapper ------------------------------------------------------------------------

def test_install_sh_es_un_wrapper_fino():
    text = (REPO / "install.sh").read_text()
    for gone in ("launchctl", "LaunchAgents", "settings.json", "<plist"):
        assert gone not in text
    assert 'bin/browser-handler" setup' in text and 'bin/browser-handler" uninstall' in text


@pytest.mark.skipif(WIN, reason="install.sh is macOS/Linux only")
def test_install_sh_pasa_argumentos_a_setup(tmp_path, home, settings):
    # Fake uv (the venv already exists): only --settings-only, which touches nothing but the settings file.
    fake = tmp_path / "fakebin"
    fake.mkdir()
    write_fake(fake, "uv", "import sys; sys.exit(0)\n")
    env = dict(os.environ, HOME=str(home), BROWSER_HANDLER_CLAUDE_SETTINGS=str(settings),
               PATH=f"{fake}{os.pathsep}{os.environ['PATH']}")
    subprocess.run([str(REPO / "install.sh"), "--settings-only", "add"], env=env, check=True)
    d = json.loads(settings.read_text(encoding="utf-8"))
    assert hook_cmds(d, "SessionStart") == [f"{home.as_posix()}/.local/bin/browser-handler session-start"]


# --- coexistence with the plugin install ---------------------------------------------------------------

def plugins_file(tmp_path, listed=True):
    p = tmp_path / "installed_plugins.json"
    plugins = {"browser-handler@mvisca": [{"scope": "user"}]} if listed else {"other@x": [{"scope": "user"}]}
    p.write_text(json.dumps({"version": 2, "plugins": plugins}), encoding="utf-8")
    return p


def test_plugin_detection(tmp_path):
    assert not S.plugin_installed({"BROWSER_HANDLER_CLAUDE_PLUGINS": str(tmp_path / "none.json")}, str(tmp_path))
    assert S.plugin_installed({"BROWSER_HANDLER_CLAUDE_PLUGINS": str(plugins_file(tmp_path))}, str(tmp_path))
    assert not S.plugin_installed({"BROWSER_HANDLER_CLAUDE_PLUGINS": str(plugins_file(tmp_path, False))},
                                  str(tmp_path))
    assert S.plugin_installed({"CLAUDE_PLUGIN_ROOT": "/x", "BROWSER_HANDLER_CLAUDE_PLUGINS": "/nope"}, str(tmp_path))


def test_plugin_present_setup_adds_no_hooks_and_keeps_permissions(settings, mkhost, tmp_path, capsys):
    host = mkhost(env={"BROWSER_HANDLER_CLAUDE_PLUGINS": str(plugins_file(tmp_path))})
    d = settings_run("add", host, settings)
    assert "SessionStart" not in d["hooks"] and "SessionEnd" not in d["hooks"]
    assert hook_cmds(d, "Stop") == ["say listo"]
    assert d["permissions"]["allow"] == ALLOW
    assert capsys.readouterr().out == ""


def test_plugin_present_removes_our_manual_hooks(settings, mkhost, tmp_path, capsys):
    settings_run("add", mkhost(), settings)
    capsys.readouterr()
    host = mkhost(env={"BROWSER_HANDLER_CLAUDE_PLUGINS": str(plugins_file(tmp_path))})
    d = settings_run("add", host, settings)
    assert hook_cmds(d, "SessionStart") == [] and hook_cmds(d, "SessionEnd") == []
    assert d["permissions"]["allow"] == ALLOW
    assert capsys.readouterr().out.count("removed our hooks") == 1
    first = settings.read_bytes()
    mtime = settings.stat().st_mtime_ns
    settings_run("add", host, settings)
    assert settings.read_bytes() == first and settings.stat().st_mtime_ns == mtime
    assert capsys.readouterr().out == ""


def test_plugin_present_then_removed_hooks_come_back_once(settings, mkhost, tmp_path):
    pf = plugins_file(tmp_path)
    env = {"BROWSER_HANDLER_CLAUDE_PLUGINS": str(pf)}
    with_plugin, without = mkhost(env=env), mkhost(env=env)
    settings_run("add", without, settings)  # a manual install first (plugin file lists it though)
    pf.write_text(json.dumps({"plugins": {}}), encoding="utf-8")
    settings_run("add", without, settings)
    settings_run("add", without, settings)
    d = json.loads(settings.read_text(encoding="utf-8"))
    link = f"{without.home}/.local/bin/browser-handler"
    assert hook_cmds(d, "SessionStart") == [f"{link} session-start"]
    manual_bytes = settings.read_bytes()
    pf.write_text(json.dumps({"plugins": {"browser-handler@m": [{}]}}), encoding="utf-8")
    for _ in range(2):
        settings_run("add", with_plugin, settings)
    assert hook_cmds(json.loads(settings.read_text()), "SessionStart") == []
    pf.write_text(json.dumps({"plugins": {}}), encoding="utf-8")
    for _ in range(3):
        settings_run("add", without, settings)
    assert settings.read_bytes() == manual_bytes


def test_double_manual_setup_is_byte_identical_and_not_rewritten(settings, mkhost):
    host = mkhost()
    settings_run("add", host, settings)
    first, mtime = settings.read_bytes(), settings.stat().st_mtime_ns
    settings_run("add", host, settings)
    assert settings.read_bytes() == first and settings.stat().st_mtime_ns == mtime


def test_uninstall_notes_plugin_still_installed(mkhost, tmp_path, capsys):
    assert S.uninstall([], mkhost(env={"BROWSER_HANDLER_CLAUDE_PLUGINS": str(plugins_file(tmp_path))})) == 0
    assert "/plugin uninstall browser-handler" in capsys.readouterr().out
    assert S.uninstall([], mkhost()) == 0
    assert "/plugin uninstall" not in capsys.readouterr().out


# --- icon kept by the plugin: autostart matches, python of the runtime venv, ensure_icon ------------------

def test_autostart_matches_per_os(tmp_path, home):
    argv, log = ["/v/bin/python", "/p/bin/browser-handler-menubar"], "/s/menubar.log"
    env = {"BROWSER_HANDLER_LAUNCH_AGENTS": str(tmp_path / "la"), "BROWSER_HANDLER_AUTOSTART_DIR": str(tmp_path / "xdg")}
    reg = FakeWinreg()
    for plat in ("darwin", "linux", "win32"):
        kw = dict(log=log, platform=plat, env=env, home=str(home), winreg=reg)
        assert not A.matches(argv, **kw)
        A.install(argv, run=lambda a: 1, sleep=lambda s: None, **kw)
        assert A.matches(argv, **kw)
        assert not A.matches(["/other/python", argv[1]], **kw)


def test_host_python_falls_back_to_the_plugin_runtime_venv(tmp_path, home, mkhost):
    data = tmp_path / "data"
    host = mkhost("linux", env={"BROWSER_HANDLER_DATA_DIR": str(data)}, repo=str(tmp_path / "plugin"))
    py = data / "runtime" / "venv" / "bin" / "python"
    py.parent.mkdir(parents=True)
    py.write_text("")
    assert host.python() == str(py)
    assert host.tray_argv() == [str(py), str(tmp_path / "plugin" / "bin" / "browser-handler-menubar")]
    (tmp_path / "plugin" / ".venv" / "bin").mkdir(parents=True)
    (tmp_path / "plugin" / ".venv" / "bin" / "python").write_text("")
    assert host.python() == str(tmp_path / "plugin" / ".venv" / "bin" / "python")  # the repo's .venv first


def test_host_python_windows_uses_pythonw_of_the_runtime_venv(monkeypatch, mkhost):
    host = mkhost("win32", env={"BROWSER_HANDLER_DATA_DIR": "C:\\data"}, repo="C:\\plugin")
    exist = {"C:\\data\\runtime\\venv\\Scripts\\python.exe"}
    monkeypatch.setattr(S.os.path, "exists", lambda p: p in exist)
    assert host.python() == "C:\\data\\runtime\\venv\\Scripts\\python.exe"
    exist.add("C:\\data\\runtime\\venv\\Scripts\\pythonw.exe")
    assert host.python() == "C:\\data\\runtime\\venv\\Scripts\\pythonw.exe"


def test_ensure_icon_macos_installs_then_starts_without_relaunching(tmp_path, mkhost, home):
    host = mkhost("darwin")
    target = f"gui/{getuid()}/{LABEL}"
    assert S.ensure_icon(host) == "installed"
    assert (home / f"Library/LaunchAgents/{LABEL}.plist").exists()
    assert f"launchctl kickstart -k {target}" in host.calls
    del host.calls[:]
    # plist in place, job not loaded (launchctl print fails in this fake): load it, RunAtLoad starts it
    assert S.ensure_icon(host) == "started"
    assert any(c.startswith(f"launchctl bootstrap gui/{getuid()}") for c in host.calls)
    assert not any("kickstart -k" in c for c in host.calls)
    # loaded: plain kickstart (starts it only if stopped; never a second icon)
    host.run = lambda argv: host.calls.append(" ".join(argv)) or 0
    del host.calls[:]
    assert S.ensure_icon(host) == "started"
    assert host.calls == [f"launchctl print {target}", f"launchctl kickstart {target}"]


def test_ensure_icon_macos_reports_a_failed_start(mkhost):
    host = mkhost("darwin")
    S.ensure_icon(host)
    host.run = lambda argv: 1
    assert S.ensure_icon(host) == "failed"


def test_ensure_icon_linux_never_starts_a_second_icon(tmp_path, mkhost):
    auto = tmp_path / "auto"
    host = mkhost("linux", env={"BROWSER_HANDLER_AUTOSTART_DIR": str(auto), "DISPLAY": ":0"})
    assert S.ensure_icon(host) == "installed"
    assert (auto / "browser-handler-tray.desktop").exists() and host.spawned == [host.tray_argv()]
    host.source = FakeSource({4242: host.tray_argv()})
    assert S.ensure_icon(host) is None
    assert len(host.spawned) == 1 and host.killed == []
    host.source = FakeSource({})
    assert S.ensure_icon(host) == "started" and len(host.spawned) == 2
    host.env = {k: v for k, v in host.env.items() if k != "DISPLAY"}
    assert S.ensure_icon(host) == "no-gui" and len(host.spawned) == 2


def test_ensure_icon_windows_rewrites_a_stale_run_value(tmp_path, mkhost):
    reg = FakeWinreg()
    host = mkhost("win32", winreg=reg, scripts_dir=str(tmp_path))
    key = ("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Run", "browser-handler-tray")
    reg.values[key] = "C:\\old\\pythonw.exe C:\\old\\bin\\browser-handler-menubar"
    assert S.ensure_icon(host) == "installed"
    assert reg.values[key] == A.windows_command(host.tray_argv())
    host.source = FakeSource({9: host.tray_argv()})
    assert S.ensure_icon(host) is None
