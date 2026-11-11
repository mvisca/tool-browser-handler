"""Browser discovery in system and user locations, per OS, in preference order."""
import fnmatch
import ntpath
import os
import posixpath
import shutil

from . import platform_key

BROWSERS = ("chrome", "brave", "chromium")

_MAC_APP = {
    "chrome": "Google Chrome.app/Contents/MacOS/Google Chrome",
    "brave": "Brave Browser.app/Contents/MacOS/Brave Browser",
    "chromium": "Chromium.app/Contents/MacOS/Chromium",
}
_CMDS = {
    "chrome": ("google-chrome", "google-chrome-stable"),
    "brave": ("brave-browser", "brave"),
    "chromium": ("chromium", "chromium-browser"),
}
_FLATPAK = {"chrome": "com.google.Chrome", "brave": "com.brave.Browser", "chromium": "org.chromium.Chromium"}
_APPIMAGE = {  # matched lowercase
    "chrome": ("google-chrome*.appimage",),
    "brave": ("brave*.appimage",),
    "chromium": ("chromium*.appimage", "ungoogled-chromium*.appimage"),
}
_WIN_REL = {
    "chrome": r"Google\Chrome\Application\chrome.exe",
    "brave": r"BraveSoftware\Brave-Browser\Application\brave.exe",
    "chromium": r"Chromium\Application\chrome.exe",
}


def _default_is_exec(path):
    return os.path.isfile(path) and (os.name == "nt" or os.access(path, os.X_OK))


def _default_listdir(d):
    try:
        return sorted(os.listdir(d))
    except OSError:
        return []


def bin_of(browser, *, platform=None, env=None, home=None, is_exec=None, which=None, listdir=None):
    """Absolute path of the browser's binary, or None."""
    if browser not in BROWSERS:
        return None
    env = os.environ if env is None else env
    home = home if home is not None else os.path.expanduser("~")
    is_exec = is_exec or _default_is_exec
    listdir = listdir or _default_listdir
    which = which or (lambda c: shutil.which(c, path=env.get("PATH")))
    plat = platform_key(platform)

    if plat == "windows":
        for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            if env.get(var):
                p = ntpath.join(env[var], _WIN_REL[browser])
                if is_exec(p):
                    return p
        return None

    j = posixpath.join
    if plat == "darwin":
        for base in ("/Applications", j(home, "Applications")):
            p = j(base, _MAC_APP[browser])
            if is_exec(p):
                return p
        for c in _CMDS[browser]:
            if which(c):
                return which(c)
        return None

    for c in _CMDS[browser]:
        if which(c):
            return which(c)
    paths = [j(d, c) for d in (j(home, ".local", "bin"), "/snap/bin") for c in _CMDS[browser]]
    paths += [j(d, _FLATPAK[browser]) for d in
              ("/var/lib/flatpak/exports/bin", j(home, ".local", "share", "flatpak", "exports", "bin"))]
    for p in paths:
        if is_exec(p):
            return p
    for d in (j(home, "Applications"), j(home, ".local", "bin")):
        for f in listdir(d):
            if any(fnmatch.fnmatchcase(f.lower(), pat) for pat in _APPIMAGE[browser]) and is_exec(j(d, f)):
                return j(d, f)
    return None


def installed_browsers(*, env=None, **kw):
    """Installed supported browsers, in BROWSERS order. BROWSER_HANDLER_INSTALLED (set, even empty) overrides."""
    env = os.environ if env is None else env
    if "BROWSER_HANDLER_INSTALLED" in env:
        return env["BROWSER_HANDLER_INSTALLED"].split()
    return [b for b in BROWSERS if bin_of(b, env=env, **kw)]
