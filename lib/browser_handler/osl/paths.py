"""State/data dirs and Claude Code files, env overrides first."""
import ntpath
import os
import posixpath

from . import platform_key

APP = "browser-handler"


def _env(env):
    return os.environ if env is None else env


def _home(home):
    return home if home is not None else os.path.expanduser("~")


def _local_appdata(env, home):
    return env.get("LOCALAPPDATA") or ntpath.join(home, "AppData", "Local")


def state_dir(env=None, platform=None, home=None):
    env, home = _env(env), _home(home)
    if env.get("BROWSER_HANDLER_STATE_DIR"):
        return env["BROWSER_HANDLER_STATE_DIR"]
    plat = platform_key(platform)
    if plat == "windows":
        return ntpath.join(_local_appdata(env, home), APP, "state")
    if plat == "linux" and env.get("XDG_STATE_HOME"):
        return posixpath.join(env["XDG_STATE_HOME"], APP)
    return posixpath.join(home, ".local", "state", APP)


def data_dir(env=None, platform=None, home=None):
    env, home = _env(env), _home(home)
    if env.get("BROWSER_HANDLER_DATA_DIR"):
        return env["BROWSER_HANDLER_DATA_DIR"]
    plat = platform_key(platform)
    if plat == "windows":
        return ntpath.join(_local_appdata(env, home), APP, "data")
    if plat == "linux" and env.get("XDG_DATA_HOME"):
        return posixpath.join(env["XDG_DATA_HOME"], APP)
    return posixpath.join(home, ".local", "share", APP)


def claude_json(env=None, home=None):
    return _env(env).get("BROWSER_HANDLER_CLAUDE_JSON") or os.path.join(_home(home), ".claude.json")


def claude_sessions(env=None, home=None):
    return _env(env).get("BROWSER_HANDLER_CLAUDE_SESSIONS") or os.path.join(_home(home), ".claude", "sessions")


def claude_settings(env=None, home=None):
    return _env(env).get("BROWSER_HANDLER_CLAUDE_SETTINGS") or os.path.join(_home(home), ".claude", "settings.json")


def claude_plugins(env=None, home=None):
    """installed_plugins.json: the registry Claude Code keeps of installed plugins (read-only for us)."""
    return _env(env).get("BROWSER_HANDLER_CLAUDE_PLUGINS") or os.path.join(
        _home(home), ".claude", "plugins", "installed_plugins.json")


def runtime_dir(env=None, platform=None, home=None):
    """Stable runtime of a plugin install (venv, current, version): outlives each versioned plugin folder."""
    d = data_dir(env, platform, home)
    return (ntpath if platform_key(platform) == "windows" else posixpath).join(d, "runtime")
