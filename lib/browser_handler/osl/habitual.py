"""The user's habitual browser (the one that opens links): chrome, brave, chromium, other or ''."""
import os
import plistlib
import subprocess

from . import platform_key

LS_PLIST = "Library/Preferences/com.apple.LaunchServices/com.apple.launchservices.secure.plist"
WIN_USERCHOICE = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"


def classify(ident):
    i = (ident or "").strip().lower()
    if not i:
        return ""
    for b in ("chrome", "brave", "chromium"):
        if b in i:
            return b
    return "other"


def _run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=5).stdout


def _read_plist(path):
    with open(path, "rb") as f:
        return plistlib.load(f)


def _read_reg(key, value):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
        return winreg.QueryValueEx(k, value)[0]


def _darwin_id(home, read_plist):
    try:
        d = read_plist(os.path.join(home, LS_PLIST))
    except Exception:
        return ""
    for h in d.get("LSHandlers") or []:
        if isinstance(h, dict) and h.get("LSHandlerURLScheme") == "https" and h.get("LSHandlerRoleAll"):
            return h["LSHandlerRoleAll"]
    return ""


def habitual_browser(*, env=None, platform=None, home=None, run=None, read_plist=None, read_reg=None):
    env = os.environ if env is None else env
    if "BROWSER_HANDLER_HABITUAL" in env:
        return env["BROWSER_HANDLER_HABITUAL"]
    plat = platform_key(platform)
    ident = ""
    try:
        if plat == "darwin":
            ident = _darwin_id(home if home is not None else os.path.expanduser("~"), read_plist or _read_plist)
        elif plat == "windows":
            ident = (read_reg or _read_reg)(WIN_USERCHOICE, "ProgId") or ""
        else:
            ident = (run or _run)(["xdg-settings", "get", "default-web-browser"]) or ""
    except Exception:
        ident = ""
    return classify(ident)
