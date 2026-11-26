"""The OS light/dark preference: 'dark' or 'light'. Runner, env and winreg are injectable for tests.
Anything failing, missing or slower than 1 s counts as 'light'; never raises."""
import os
import re
import subprocess

from . import platform_key

TIMEOUT = 1
WIN_PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
PORTAL_READ = ["gdbus", "call", "--session", "--dest", "org.freedesktop.portal.Desktop",
               "--object-path", "/org/freedesktop/portal/desktop",
               "--method", "org.freedesktop.portal.Settings.Read",
               "org.freedesktop.appearance", "color-scheme"]
GSETTINGS_SCHEME = ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"]
GSETTINGS_THEME = ["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"]


class _Timeout(Exception):
    pass


def _out(run, argv):
    """stdout of a successful call, '' on failure; _Timeout when the call is too slow."""
    try:
        r = run(argv, capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        raise _Timeout()
    except Exception:
        return ""
    if getattr(r, "returncode", 1) != 0:
        return ""
    return (getattr(r, "stdout", "") or "").strip()


def _darwin(run):
    return "dark" if _out(run, ["defaults", "read", "-g", "AppleInterfaceStyle"]).lower() == "dark" else "light"


def _windows(winreg):
    if winreg is None:
        import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_PERSONALIZE) as k:
        value = winreg.QueryValueEx(k, "AppsUseLightTheme")[0]
    return "dark" if value == 0 else "light"


def _linux(run):
    # Portal: 0 no preference, 1 dark, 2 light.
    m = re.search(r"uint32\s+(\d+)", _out(run, PORTAL_READ))
    if m and m.group(1) in ("1", "2"):
        return "dark" if m.group(1) == "1" else "light"
    scheme = _out(run, GSETTINGS_SCHEME).strip("'\"")
    if scheme in ("prefer-dark", "prefer-light"):
        return scheme[len("prefer-"):]
    return "dark" if "dark" in _out(run, GSETTINGS_THEME).lower() else "light"


def appearance(platform=None, env=None, run=subprocess.run, winreg=None):
    env = os.environ if env is None else env
    forced = (env.get("BROWSER_HANDLER_APPEARANCE") or "").strip().lower()
    if forced in ("dark", "light"):
        return forced
    plat = platform_key(platform)
    try:
        if plat == "darwin":
            return _darwin(run)
        if plat == "windows":
            return _windows(winreg)
        return _linux(run)
    except Exception:
        return "light"
