"""browser-handler setup [--settings-only [add|remove]] | uninstall (replace the bash install.sh).

setup: CLI link (~/.local/bin/browser-handler; on Windows the venv's browser-handler.exe), global skill link,
hooks and allow/ask permissions in ~/.claude/settings.json, autostart of the tray icon (launchd / XDG
autostart / HKCU Run) and relaunch of the icon. Migrates a chrome-dev or browser-dev install. A bash
install needs nothing special: same link, same hook commands, same LaunchAgent label (rewritten).
uninstall: removes hooks/permissions, autostart entry, running icon, CLI and skill links (not profiles,
state or the venv). Every outside dependency is injectable through Host (tests never touch the real system).
"""
import copy
import json
import ntpath
import os
import posixpath
import shutil
import subprocess
import sys
import sysconfig
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

from ..osl import autostart, browsers, paths, platform_key, procs
from .common import REPO

TRAY_NAMES = ("browser-handler-tray", "browser-handler-menubar")
HOOKS = (("SessionStart", "session-start"), ("SessionEnd", "session-end"))
HOOK_PROGS = ("browser-handler", "browser-handler.exe", "browser-dev")  # current and previous names
# Queries and startup without prompt; anything that relaxes protection or writes config, with prompt.
RULES = {
    "allow": ["start", "stop", "status", "list", "sessions", "log", "actions", "pause"],
    "ask": ["resume", "whitelist", "clean", "mcp", "ports"],
}
OLD_RULES = ["Bash(browser-dev *)", "Bash(browser-handler *)"]
USAGE = "usage: browser-handler setup [--settings-only [add|remove]]"


def _say(msg):
    print(f"browser-handler: {msg}", flush=True)


def _warn(msg):
    print(f"browser-handler: {msg}", file=sys.stderr, flush=True)


def _terminate(pid, timeout=10):
    try:
        import psutil
        p = psutil.Process(pid)
        p.terminate()
        p.wait(timeout)
    except Exception:
        pass


def _spawn(argv):
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen(argv, **kw)
    except OSError as e:
        _warn(f"could not start the icon: {e}")


@dataclass
class Host:
    """What setup touches outside the repo. Defaults are the real system."""
    platform: Optional[str] = None
    home: Optional[str] = None
    env: Optional[dict] = None
    repo: str = REPO
    run: Optional[Callable] = None  # argv -> exit code (launchctl)
    winreg: Any = None
    source: Any = None  # processes (procs.PsutilSource-like)
    kill: Callable = _terminate
    spawn: Callable = _spawn
    sleep: Callable = time.sleep
    which: Optional[Callable] = None
    version: tuple = field(default_factory=lambda: tuple(sys.version_info[:2]))
    scripts_dir: Optional[str] = None  # Windows: where the browser-handler.exe shim lives
    gi_ok: Optional[Callable] = None  # Linux: () -> can the icon's python import PyGObject (gi)?

    def __post_init__(self):
        self.plat = platform_key(self.platform)
        self.env = os.environ if self.env is None else self.env
        self.home = self.home if self.home is not None else os.path.expanduser("~")
        self.path = ntpath if self.plat == "windows" else posixpath
        if self.which is None:
            self.which = lambda c: shutil.which(c, path=self.env.get("PATH"))

    def j(self, *a):
        return self.path.join(*a)

    @property
    def settings(self):
        return paths.claude_settings(self.env, self.home)

    @property
    def link(self):
        return self.j(self.home, ".local", "bin", "browser-handler")

    @property
    def skill_link(self):
        return self.j(self.home, ".claude", "skills", "browser-handler")

    @property
    def state(self):
        return paths.state_dir(self.env, self.plat, self.home)

    def entry_point(self):
        """Absolute path the hooks call: the ~/.local/bin link, or on Windows the .exe shim."""
        if self.plat == "windows":
            return self.j(self.scripts_dir or sysconfig.get_path("scripts"), "browser-handler.exe")
        return self.link

    def python(self):
        if self.plat == "windows":
            d = self.scripts_dir or os.path.dirname(sys.executable)
            w = self.j(d, "pythonw.exe")  # no console window for the icon
            return w if os.path.exists(w) else sys.executable
        venv = self.j(self.repo, ".venv", "bin", "python")
        return venv if os.path.exists(venv) else sys.executable

    def has_gi(self):
        if self.gi_ok is not None:
            return self.gi_ok()
        try:
            return subprocess.run([self.python(), "-c", "import gi"], capture_output=True, timeout=20).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def tray_argv(self):
        return [self.python(), self.j(self.repo, "bin", "browser-handler-menubar")]


# --- ~/.claude/settings.json -------------------------------------------------------------------------

def _quote(path, plat):
    if not any(c in path for c in " \t'\"&()"):
        return path
    return f'"{path}"' if plat == "windows" else "'" + path.replace("'", "'\\''") + "'"


def _is_our_hook(cmd, arg):
    """Hook of browser-handler (or its previous name) for `arg`, whatever path it was installed at."""
    if not isinstance(cmd, str) or not cmd.endswith(" " + arg):
        return False
    prog = cmd[: -len(arg) - 1].strip().strip("'\"")
    return prog.replace("\\", "/").rsplit("/", 1)[-1] in HOOK_PROGS


def plugin_installed(env=None, home=None):
    """Whether browser-handler runs as a Claude Code plugin: CLAUDE_PLUGIN_ROOT (set for plugin hooks) or the
    plugin listed in Claude Code's installed_plugins.json. Never raises; unreadable means not installed."""
    env = os.environ if env is None else env
    if env.get("CLAUDE_PLUGIN_ROOT"):
        return True
    try:
        with open(paths.claude_plugins(env, home), encoding="utf-8") as f:
            plugins = json.load(f).get("plugins", {})
        return any(isinstance(k, str) and k.split("@", 1)[0] == "browser-handler" and v
                   for k, v in plugins.items())
    except (OSError, ValueError, AttributeError):
        return False


def has_our_hooks(d):
    hooks = d.get("hooks")
    if not isinstance(hooks, dict):
        return False
    return any(_is_our_hook(h.get("command"), arg) for event, arg in HOOKS
               for g in hooks.get(event, []) for h in g.get("hooks", []))


def edit_settings(d, mode, entry, plat, hooks_wanted=True):
    """Adds/removes our SessionStart/SessionEnd hooks and allow/ask rules in the settings dict; idempotent.
    hooks_wanted=False (the plugin provides the hooks) removes ours and never adds them.
    Leaves the rest untouched."""
    hooks = d.setdefault("hooks", {})
    for event, arg in HOOKS:
        groups = [g for g in hooks.get(event, [])
                  if not any(_is_our_hook(h.get("command"), arg) for h in g.get("hooks", []))]
        if mode == "add" and hooks_wanted:
            groups.append({"hooks": [{"type": "command", "command": f"{_quote(entry, plat)} {arg}", "timeout": 10}]})
        if groups:
            hooks[event] = groups
        else:
            hooks.pop(event, None)
    perms = d.setdefault("permissions", {})
    for kind, subs in RULES.items():
        lst = perms.setdefault(kind, [])
        new = [f"Bash(browser-handler {s}*)" for s in subs]
        lst[:] = [r for r in lst if r not in new + OLD_RULES]
        if mode == "add":
            lst.extend(new)
        if not lst:
            perms.pop(kind)
    if not perms:
        d.pop("permissions")
    if not hooks:
        d.pop("hooks")
    return d


def claude_settings(mode, host):
    path = host.settings
    if not os.path.exists(path):
        if mode != "add":
            return
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        d = {}
    else:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    before = copy.deepcopy(d)
    plugin = mode == "add" and plugin_installed(host.env, host.home)
    had_hooks = has_our_hooks(d)
    edit_settings(d, mode, host.entry_point(), host.plat, hooks_wanted=not plugin)
    if d == before and os.path.exists(path):
        return  # nothing to change: leave the file untouched
    if plugin and had_hooks:
        _say("plugin installed: removed our hooks from settings.json (the plugin provides them)")
    elif mode == "add" and not plugin and not had_hooks:
        _say("added session hooks to settings.json")
    with open(path, "w", encoding="utf-8") as f:
        f.write(json.dumps(d, indent=2, ensure_ascii=False) + "\n")


# --- migration from chrome-dev / browser-dev --------------------------------------------------------

def _kill_if(host, pid, needle):
    src = host.source or procs.default_source()
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if not src.is_alive(pid) or needle not in " ".join(src.cmdline(pid)):
        return False
    host.kill(pid)
    return True


def _read_first(path):
    try:
        with open(path) as f:
            return (f.read().split() or [""])[0]
    except OSError:
        return ""


def _rm_symlink(p):
    if os.path.islink(p):
        os.remove(p)


def migrate(host):
    """Old installs under the POSIX defaults (macOS/Linux only)."""
    if host.plat == "windows":
        return
    j, h = host.j, host.home
    share, state, binp = j(h, ".local", "share"), j(h, ".local", "state"), j(h, ".local", "bin")
    agents = autostart.launch_agents_dir(host.env, h)

    # chrome-dev: close its instance, move the profile to browser-handler/chrome, remove the old bits
    cd_share, cd_state = j(share, "chrome-dev"), j(state, "chrome-dev")
    if os.path.isfile(j(cd_state, "pid")) or os.path.exists(cd_share):
        if host.plat == "darwin":
            autostart.remove(platform="darwin", env=host.env, home=h, run=host.run, labels=autostart.OLD_LABELS[:1])
        _kill_if(host, _read_first(j(cd_state, "pid")), f"--user-data-dir={j(cd_share, 'profile')}")
        dest = j(share, "browser-handler", "chrome")
        if os.path.isdir(j(cd_share, "profile")) and not os.path.exists(dest):
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.move(j(cd_share, "profile"), dest)
        try:
            os.rmdir(cd_share)
        except OSError:
            pass
        shutil.rmtree(cd_state, ignore_errors=True)
        _rm_symlink(j(binp, "chrome-dev"))
        _say("migrated from chrome-dev")

    # browser-dev (previous name): close its instance, move profiles and state, remove the old bits
    bd_share, bd_state = j(share, "browser-dev"), j(state, "browser-dev")
    bd_plist = j(agents, autostart.OLD_LABELS[1] + ".plist")
    if os.path.exists(bd_share) or os.path.exists(bd_state) or os.path.isfile(bd_plist):
        if host.plat == "darwin":
            autostart.remove(platform="darwin", env=host.env, home=h, run=host.run, labels=autostart.OLD_LABELS[1:])
        if _kill_if(host, _read_first(j(bd_state, "pid")), f"--user-data-dir={bd_share}/"):
            try:
                os.remove(j(bd_state, "pid"))
            except OSError:
                pass
        for old, new in ((bd_share, j(share, "browser-handler")), (bd_state, j(state, "browser-handler"))):
            if os.path.isdir(old) and not os.path.exists(new):
                shutil.move(old, new)
            shutil.rmtree(old, ignore_errors=True)
        _rm_symlink(j(binp, "browser-dev"))
        _say("migrated from browser-dev")

    # Dangling links to launchers removed from the repo (bash CLI era)
    for name in ("browser-handler-py",):
        p = j(binp, name)
        if os.path.islink(p) and not os.path.exists(p):
            os.remove(p)


# --- pieces -----------------------------------------------------------------------------------------

def _is_old_skill_copy(d):
    """A real directory holding only a SKILL.md that declares this tool's skill (an old copy of the repo's)."""
    try:
        if os.listdir(d) != ["SKILL.md"]:
            return False
        with open(os.path.join(d, "SKILL.md"), encoding="utf-8") as f:
            lines = f.read().splitlines()
    except (OSError, UnicodeDecodeError):
        return False
    if not lines or lines[0].strip() != "---":
        return False
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line.split(":", 1)[0].strip() == "name":
            return line.split(":", 1)[1].strip() == "browser-handler"
    return False


def _backup_skill_copy(dst):
    """Moves the old copy aside (its SKILL.md renamed so Claude Code does not load it twice)."""
    bak = f"{dst}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
    os.rename(dst, bak)
    os.rename(os.path.join(bak, "SKILL.md"), os.path.join(bak, "SKILL.md.old"))
    _say(f"replaced an old copy of the skill (backup: {bak})")


def link_skill(host):
    src, dst = host.j(host.repo, "skills", "browser-handler"), host.skill_link
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if os.path.exists(dst) and not os.path.islink(dst):
        if not _is_old_skill_copy(dst):
            _warn(f"skill left as is (it is not a plain old copy): {dst}")
            return
        _backup_skill_copy(dst)
    if os.path.islink(dst):
        os.remove(dst)
    try:
        os.symlink(src, dst, target_is_directory=True)
    except OSError:
        _warn(f"skill not linked (needs permission to create symlinks): {dst} → {src}")


def link_cli(host):
    if host.plat == "windows":
        if not os.path.exists(host.entry_point()):
            _warn(f"needs the browser-handler entry point in the venv: {host.entry_point()} not found")
        return
    for f in ("browser-handler", "browser-handler-proxy", "browser-handler-approve"):
        p = host.j(host.repo, "bin", f)
        if os.path.isfile(p):
            os.chmod(p, os.stat(p).st_mode | 0o111)
    os.makedirs(os.path.dirname(host.link), exist_ok=True)
    if os.path.islink(host.link) or os.path.exists(host.link):
        os.remove(host.link)
    os.symlink(host.j(host.repo, "bin", "browser-handler"), host.link)


def prerequisites(host):
    """What is missing, as what is needed (never how to install it). Python is fatal; the rest warns."""
    if tuple(host.version) < (3, 10):
        return f"needs Python ≥ 3.10 (running {host.version[0]}.{host.version[1]})"
    if not host.which("npx"):
        _warn("needs Node.js with npx on PATH (for the MCP server); not found")
    if not browsers.installed_browsers(env=host.env, platform=host.plat, home=host.home):
        _warn("needs a Chromium-based browser (Chrome, Brave or Chromium); none found")
    if host.plat == "linux" and not host.has_gi():
        _warn(f"the tray icon needs PyGObject (gi, with GTK 3 or AppIndicator) importable from {host.python()} "
              "(a venv with system site-packages sees the system's); not found. "
              "The icon is optional: everything else works without it")
    return None


def _tray_pids(host):
    src = host.source or procs.default_source()
    me = os.getpid()
    out = []
    for pid in src.pids():
        if pid == me:
            continue
        args = " ".join(src.cmdline(pid))
        if any(n in args for n in TRAY_NAMES):
            out.append(pid)
    return out


def stop_tray(host):
    for pid in _tray_pids(host):
        host.kill(pid)


def has_gui(host):
    if host.plat == "linux":
        return bool(host.env.get("DISPLAY") or host.env.get("WAYLAND_DISPLAY"))
    return True


def install_autostart(host):
    """Registers the icon at login and relaunches it so it runs the freshly installed code."""
    log = host.j(host.state, "menubar.log")
    where = autostart.install(host.tray_argv(), log=log, platform=host.plat, env=host.env, home=host.home,
                              run=host.run, winreg=host.winreg, sleep=host.sleep)
    if host.plat != "darwin":  # launchd already relaunched it (kickstart -k)
        stop_tray(host)
        if has_gui(host):
            host.spawn(host.tray_argv())
    return where


# --- commands ---------------------------------------------------------------------------------------

def setup(args, host=None):
    host = host or Host()
    if args and args[0] == "--settings-only":
        mode = args[1] if len(args) > 1 else "add"
        if mode not in ("add", "remove") or len(args) > 2:
            print(USAGE, file=sys.stderr)
            return 2
        claude_settings(mode, host)
        return 0
    if args:
        print(USAGE, file=sys.stderr)
        return 2
    err = prerequisites(host)
    if err:
        _warn(err)
        return 1
    migrate(host)
    os.makedirs(host.state, exist_ok=True)
    link_cli(host)
    link_skill(host)
    where = install_autostart(host)
    claude_settings("add", host)
    icon = autostart.LABEL if host.plat == "darwin" else where
    _say(f"installed (CLI: {host.entry_point()} · icon: {icon})")
    return 0


def uninstall(args, host=None):
    host = host or Host()
    if args:
        print("usage: browser-handler uninstall", file=sys.stderr)
        return 2
    claude_settings("remove", host)
    if plugin_installed(host.env, host.home):
        _say("the plugin is still installed: run '/plugin uninstall browser-handler' in Claude Code to remove it")
    autostart.remove(platform=host.plat, env=host.env, home=host.home, run=host.run, winreg=host.winreg)
    if host.plat != "darwin":  # launchd bootout already stopped it
        stop_tray(host)
    if host.plat != "windows":
        _rm_symlink(host.link)
    _rm_symlink(host.skill_link)
    _say("uninstalled")
    return 0
