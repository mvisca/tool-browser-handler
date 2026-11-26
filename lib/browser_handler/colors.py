"""Claude Code session colors: the palette, the Chrome theme written into a profile, and the frame color of each
session instance (its real /color, else a free one recorded in the profile). Paths are injected; no env reads."""
import json
import os
import time
from collections import Counter

PALETTE = {"red": "#e5484d", "orange": "#f76b15", "yellow": "#ffc53d", "green": "#30a46c", "blue": "#0090ff",
           "purple": "#8e4ec6", "pink": "#d6409f", "cyan": "#00a2c7"}
NO_COLOR = "#8b8d98"
RECORD = "browser-handler-color"
LOCK = ".colors.lock"
LOCK_WAIT, LOCK_STEP, LOCK_STALE = 5.0, 0.05, 10.0


def chrome_int(hex_color):
    """0xFFRRGGBB as the signed int32 Chrome stores in Preferences."""
    v = 0xFF000000 | int(hex_color.lstrip("#"), 16)
    return v - (1 << 32) if v & 0x80000000 else v


def _atomic_write(path, text):
    tmp = f"{path}.tmp{os.getpid()}"
    with open(tmp, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def _sub(d, key):
    v = d.get(key)
    if not isinstance(v, dict):
        v = d[key] = {}
    return v


def write_theme(profile_dir, name):
    """Merge the user-color theme for `name` into <profile>/Default/Preferences; a corrupt file starts from {}."""
    d = os.path.join(profile_dir, "Default")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "Preferences")
    try:
        with open(path) as f:
            prefs = json.load(f)
    except (OSError, ValueError):
        prefs = {}
    if not isinstance(prefs, dict):
        prefs = {}
    theme = _sub(_sub(prefs, "browser"), "theme")
    theme["user_color2"] = chrome_int(PALETTE[name])
    theme["color_variant2"] = 1
    _sub(_sub(prefs, "extensions"), "theme")["id"] = "user_color_theme_id"
    _atomic_write(path, json.dumps(prefs))


def read_frame_color(profile_dir):
    """Recorded frame color of a profile, or "" if missing/invalid."""
    try:
        with open(os.path.join(profile_dir, RECORD)) as f:
            name = f.read().strip()
    except OSError:
        return ""
    return name if name in PALETTE else ""


def _record(profile_dir, name):
    os.makedirs(profile_dir, exist_ok=True)
    _atomic_write(os.path.join(profile_dir, RECORD), name + "\n")


def _lock(data_dir):
    os.makedirs(data_dir, exist_ok=True)
    path = os.path.join(data_dir, LOCK)
    end = time.monotonic() + LOCK_WAIT
    while True:
        try:
            os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return path
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(path) > LOCK_STALE:
                    os.remove(path)
                    continue
            except OSError:
                continue
            if time.monotonic() > end:
                return None   # never block a launch: assign without the lock
            time.sleep(LOCK_STEP)


def frame_color(data_dir, instance, live_instances, real):
    """Frame color for `instance` (profile at data_dir/instance): `real` if it is a palette name, else the recorded
    one, else the first color unused by the other live instances (all used: least used). The result is recorded."""
    profile = os.path.join(data_dir, instance)
    if real in PALETTE:
        _record(profile, real)
        return real
    name = read_frame_color(profile)
    if name:
        return name
    lock = _lock(data_dir)
    try:
        name = read_frame_color(profile)
        if not name:
            used = Counter(read_frame_color(os.path.join(data_dir, i)) for i in live_instances if i != instance)
            name = min(PALETTE, key=lambda n: used[n])   # min keeps palette order on ties
            _record(profile, name)
        return name
    finally:
        if lock:
            try:
                os.remove(lock)
            except OSError:
                pass
