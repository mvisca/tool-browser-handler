"""Autostart of the tray icon at login, per OS: launchd LaunchAgent (macOS), XDG autostart .desktop
(Linux), HKCU Run value (Windows). Paths, the command runner and winreg are injectable for tests.
The entry names keep the `browser-handler` prefix that doctor looks for."""
import os
import subprocess
import time
from xml.sax.saxutils import escape

from . import platform_key

LABEL = "io.github.mvisca.browser-handler-menubar"
OLD_LABELS = ("io.github.mvisca.chrome-dev-menubar", "io.github.mvisca.browser-dev-menubar")
DESKTOP_NAME = "browser-handler-tray.desktop"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "browser-handler-tray"


def launch_agents_dir(env=None, home=None):
    env = os.environ if env is None else env
    home = home if home is not None else os.path.expanduser("~")
    return env.get("BROWSER_HANDLER_LAUNCH_AGENTS") or os.path.join(home, "Library", "LaunchAgents")


def xdg_autostart_dir(env=None, home=None):
    env = os.environ if env is None else env
    home = home if home is not None else os.path.expanduser("~")
    if env.get("BROWSER_HANDLER_AUTOSTART_DIR"):
        return env["BROWSER_HANDLER_AUTOSTART_DIR"]
    return os.path.join(env.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "autostart")


def _run(argv):
    try:
        return subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode
    except OSError:
        return 127


def plist_xml(argv, log):
    """LaunchAgent. KeepAlive only if it dies with an error: quitting from the icon leaves it closed
    until next login."""
    args = "\n".join(f"    <string>{escape(a)}</string>" for a in argv)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{LABEL}</string>
  <key>ProgramArguments</key>
  <array>
{args}
  </array>
  <key>EnvironmentVariables</key>
  <dict><key>PATH</key><string>/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>StandardErrorPath</key><string>{escape(log)}</string>
</dict>
</plist>
"""


def _desktop_quote(a):
    if not any(c in a for c in ' \t\n"\'\\><~|&;$*?#()`'):
        return a
    return '"' + a.replace("\\", "\\\\").replace('"', '\\"').replace("`", "\\`").replace("$", "\\$") + '"'


def desktop_entry(argv):
    return ("[Desktop Entry]\n"
            "Type=Application\n"
            "Name=browser-handler\n"
            "Comment=browser-handler tray icon\n"
            f"Exec={' '.join(_desktop_quote(a) for a in argv)}\n"
            "X-GNOME-Autostart-enabled=true\n"
            "NoDisplay=true\n"
            "Terminal=false\n")


def windows_command(argv):
    return subprocess.list2cmdline(argv)


def getuid():
    """POSIX uid; 0 where it does not exist (Windows), so macOS paths can still be built on any host."""
    return os.getuid() if hasattr(os, "getuid") else 0


def _domain():
    return f"gui/{getuid()}"


def install(argv, *, log, platform=None, env=None, home=None, run=None, winreg=None, sleep=time.sleep):
    """Registers `argv` to start at login and (macOS) loads and relaunches it. Returns a description."""
    plat = platform_key(platform)
    run = run or _run
    if plat == "darwin":
        d = launch_agents_dir(env, home)
        os.makedirs(d, exist_ok=True)
        plist = os.path.join(d, LABEL + ".plist")
        with open(plist, "w") as f:
            f.write(plist_xml(argv, log))
        target = f"{_domain()}/{LABEL}"
        run(["launchctl", "bootout", target])
        # bootout is asynchronous: bootstrap before it unloads fails with "5: Input/output error"
        for _ in range(20):
            if run(["launchctl", "print", target]) != 0:
                break
            sleep(0.25)
        for _ in range(3):
            if run(["launchctl", "bootstrap", _domain(), plist]) == 0:
                break
            sleep(1)
        # Relaunches the icon so it uses the freshly installed code; doesn't fail if not loaded
        run(["launchctl", "kickstart", "-k", target])
        return plist
    if plat == "linux":
        d = xdg_autostart_dir(env, home)
        os.makedirs(d, exist_ok=True)
        path = os.path.join(d, DESKTOP_NAME)
        with open(path, "w") as f:
            f.write(desktop_entry(argv))
        return path
    reg = winreg or _winreg()
    with reg.CreateKey(reg.HKEY_CURRENT_USER, RUN_KEY) as k:
        reg.SetValueEx(k, RUN_VALUE, 0, reg.REG_SZ, windows_command(argv))
    return "HKCU\\" + RUN_KEY + "\\" + RUN_VALUE


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def matches(argv, *, log, platform=None, env=None, home=None, winreg=None):
    """Whether the autostart entry exists and launches exactly `argv` (a stale or foreign one does not match)."""
    plat = platform_key(platform)
    if plat == "darwin":
        return _read(os.path.join(launch_agents_dir(env, home), LABEL + ".plist")) == plist_xml(argv, log)
    if plat == "linux":
        return _read(os.path.join(xdg_autostart_dir(env, home), DESKTOP_NAME)) == desktop_entry(argv)
    try:
        reg = winreg or _winreg()
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return reg.QueryValueEx(k, RUN_VALUE)[0] == windows_command(argv)
    except (OSError, ImportError):
        return False


def start(*, env=None, home=None, run=None):
    """macOS: starts the registered job without relaunching it (a running icon is left alone). Loads the
    plist first if launchd does not know the job (RunAtLoad starts it). Returns the exit code."""
    run = run or _run
    target = f"{_domain()}/{LABEL}"
    if run(["launchctl", "print", target]) != 0:
        return run(["launchctl", "bootstrap", _domain(), os.path.join(launch_agents_dir(env, home), LABEL + ".plist")])
    return run(["launchctl", "kickstart", target])


def remove(*, platform=None, env=None, home=None, run=None, winreg=None, labels=(LABEL,)):
    """Removes the autostart entry (and on macOS unloads the job). Missing entries are fine."""
    plat = platform_key(platform)
    run = run or _run
    if plat == "darwin":
        d = launch_agents_dir(env, home)
        for label in labels:
            run(["launchctl", "bootout", f"{_domain()}/{label}"])
            try:
                os.remove(os.path.join(d, label + ".plist"))
            except FileNotFoundError:
                pass
        return
    if plat == "linux":
        try:
            os.remove(os.path.join(xdg_autostart_dir(env, home), DESKTOP_NAME))
        except FileNotFoundError:
            pass
        return
    reg = winreg or _winreg()
    try:
        with reg.OpenKey(reg.HKEY_CURRENT_USER, RUN_KEY, 0, reg.KEY_SET_VALUE) as k:
            reg.DeleteValue(k, RUN_VALUE)
    except OSError:
        pass


def _winreg():
    import winreg
    return winreg
