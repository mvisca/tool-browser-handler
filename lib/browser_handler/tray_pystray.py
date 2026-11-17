"""Tray icon on Linux and Windows (pystray): the same model as macOS (menu.py); session colors as
colored emoji dots and the bar title in the tooltip (pystray has no text next to the icon).
The menu is a callable: rebuilt from the last state on every update_menu() and, on Windows, on open.
pystray is imported only in main(): the pure helpers load on any host."""
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from . import menu
from .menu import POLL, SEP, actions_file, cli_args, cli_cmd, latest_log, menu_model, read_status
from .osl import platform_key

EMOJI = {"red": "🔴", "orange": "🟠", "yellow": "🟡", "green": "🟢", "blue": "🔵", "purple": "🟣",
         "pink": "🟣", "cyan": "🔵"}

NAME = "browser-handler"
GONE = " (everything else works without the icon)"

_emoji = {}


def has_color_emoji(platform=None, run=None):
    """Can the menu show the colored emoji dots? Windows (Segoe UI Emoji) and macOS: yes. Linux: only if
    fontconfig knows a font with 🟣 (U+1F7E3); without one GTK draws a box. Asked once (run= skips the cache)."""
    if platform_key(platform) != "linux":
        return True
    if run is None and "linux" in _emoji:
        return _emoji["linux"]
    try:
        out = (run or subprocess.run)(["fc-list", ":charset=1f7e3", "family"],
                                      capture_output=True, text=True, timeout=5).stdout
        found = bool(out.strip())
    except (OSError, subprocess.SubprocessError):
        found = False
    if run is None:
        _emoji["linux"] = found
    return found


def label(x, emoji=None):
    """Title with the ● replaced by the colored emoji of the session (unknown colors keep the ●).
    Without a color emoji font, no dot at all: GTK menus cannot color text."""
    t = x["title"]
    if not x["color"]:
        return t
    if not (has_color_emoji() if emoji is None else emoji):
        return t.replace(menu.DOT + " ", "", 1)
    return t.replace(menu.DOT, EMOJI[x["color"]], 1) if x["color"] in EMOJI else t


def render(items, emoji=None):
    emoji = has_color_emoji() if emoji is None else emoji
    return menu.render(items, lambda x: label(x, emoji))


def tooltip(state):
    """GTK trays show no text next to the icon: name, state, ports and pending approvals go here."""
    if state is None:
        return f"{NAME} · state unreadable"
    parts = [NAME]
    if state.get("exposed"):
        parts.append("EXPOSED: a browser listens outside 127.0.0.1")
    if state.get("paused"):
        parts.append("PAUSED")
    ports = [str(i["port"]) for i in state.get("instances", [])] + \
        [o["addr"].rpartition(":")[2] for o in state.get("others", [])]
    parts.append(" ".join(":" + p for p in dict.fromkeys(ports)) if ports else "no browser open")
    n = menu.pending_count(state)
    if n:
        parts.append(f"{n} awaiting approval")
    return " · ".join(parts)


# --- icon: the ladybug (like the SF symbol on macOS), drawn with Pillow

GREY = (150, 150, 150)
RED = (211, 47, 47)
ORANGE = (245, 124, 0)
YELLOW = (255, 193, 7)
BLUE = (21, 101, 192)


def icon_params(state):
    """(body color, badge, badge color) for a state; badge: None, "?", "pause", "warning" or the number
    of open browsers. Gray bug = nothing open; red bug = browsers open; pause and warning badges win."""
    if state is None:
        return GREY, "?", GREY
    n = len(state.get("instances", [])) + len(state.get("others", []))
    body = RED if n else GREY
    if state.get("exposed"):
        return RED, "warning", YELLOW
    if state.get("paused"):
        return body, "pause", ORANGE
    if n:
        return body, n, BLUE
    return GREY, None, None


def _font(px):
    from PIL import ImageFont
    for name in ("DejaVuSans-Bold.ttf", "arialbd.ttf", "Arial Bold.ttf"):
        try:
            return ImageFont.truetype(name, px)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=px)
    except TypeError:   # Pillow < 10.1
        return ImageFont.load_default()


def _text(d, cx, cy, text, px, fill):
    f = _font(px)
    b = d.textbbox((0, 0), text, font=f)
    d.text((cx - (b[0] + b[2]) / 2, cy - (b[1] + b[3]) / 2), text, font=f, fill=fill)


def icon_image(state, size=64):
    """Rendered 4x larger and scaled down (smooth edges at tray sizes)."""
    from PIL import Image, ImageDraw
    body, badge, badge_rgb = icon_params(state)
    S = 256
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    dark = (30, 30, 30, 255) if body != GREY else (85, 85, 85, 255)
    # antennae, head, shell, middle line and spots
    d.line((104, 52, 78, 14), fill=dark, width=10)
    d.line((152, 52, 178, 14), fill=dark, width=10)
    d.ellipse((88, 34, 168, 104), fill=dark)
    d.ellipse((36, 70, 220, 246), fill=body + (255,), outline=dark, width=8)
    d.line((128, 80, 128, 244), fill=dark, width=8)
    for x, y, r in ((84, 128, 17), (172, 128, 17), (78, 184, 15), (178, 184, 15), (108, 222, 11), (148, 222, 11)):
        d.ellipse((x - r, y - r, x + r, y + r), fill=dark)
    if badge is not None:
        cx, cy, r = 186, 186, 64
        if badge == "warning":
            d.polygon([(cx, cy - r - 6), (cx + r + 6, cy + r - 4), (cx - r - 6, cy + r - 4)],
                      fill=badge_rgb + (255,), outline=(255, 255, 255, 255), width=8)
            d.rectangle((cx - 9, cy - 30, cx + 9, cy + 22), fill=(0, 0, 0, 255))
            d.ellipse((cx - 10, cy + 32, cx + 10, cy + 52), fill=(0, 0, 0, 255))
        else:
            d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=badge_rgb + (255,), outline=(255, 255, 255, 255), width=8)
            if badge == "pause":
                d.rectangle((cx - 26, cy - 30, cx - 8, cy + 30), fill=(255, 255, 255, 255))
                d.rectangle((cx + 8, cy - 30, cx + 26, cy + 30), fill=(255, 255, 255, 255))
            else:
                t = "9+" if isinstance(badge, int) and badge > 9 else str(badge)
                _text(d, cx, cy, t, 84 if len(t) == 1 else 64, (255, 255, 255, 255))
    return img.resize((size, size), Image.LANCZOS)


def open_file(path, platform=None):
    if not path or not Path(path).exists():
        return
    plat = platform_key(platform)
    if plat == "windows":
        os.startfile(str(path))   # noqa: S606 (only exists on Windows)
    else:
        subprocess.Popen(["open" if plat == "darwin" else "xdg-open", str(path)],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def raise_window(pid, platform=None, which=shutil.which, run=subprocess.run):
    """Brings the browser's windows to the front where the OS allows (best effort)."""
    if not pid:
        return
    plat = platform_key(platform)
    try:
        if plat == "windows":
            _raise_win32(pid)
        elif plat == "linux" and which("xdotool"):
            run(["xdotool", "search", "--onlyvisible", "--pid", str(pid), "windowactivate"],
                capture_output=True, timeout=5)
        elif plat == "linux" and which("wmctrl"):
            out = run(["wmctrl", "-lp"], capture_output=True, text=True, timeout=5).stdout
            for line in out.splitlines():
                f = line.split()
                if len(f) > 2 and f[2] == str(pid):
                    run(["wmctrl", "-ia", f[0]], capture_output=True, timeout=5)
                    break
    except (OSError, subprocess.SubprocessError):
        pass


def _raise_win32(pid):
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd):
            found.append(hwnd)
        return True

    user32.EnumWindows(each, 0)
    if found:
        user32.ShowWindow(found[0], 9)   # SW_RESTORE
        user32.SetForegroundWindow(found[0])


def focus_tab(port, tid, bpid):
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/json/activate/{tid}", timeout=2).read()
    except OSError:
        pass   # proxy older than /json/activate: at least bring its window to the front
    raise_window(bpid)


# --- Linux: is there a tray to show the icon in?

def tray_missing(env, backend, has_tray):
    """What is missing to show the icon on Linux, or None. backend: pystray backend name or None
    (none loaded); has_tray: True/False, or None if it couldn't be determined."""
    if not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY")):
        return "no graphical session (neither DISPLAY nor WAYLAND_DISPLAY is set)"
    if backend is None:
        return "no tray backend could be loaded (needs AppIndicator or GTK 3 through PyGObject)"
    if backend == "xorg":
        return "the menu needs AppIndicator or GTK 3 through PyGObject; only the bare X backend is available"
    if has_tray is False:
        return "the desktop session has no system tray (needs a StatusNotifier host or an XEmbed tray)"
    return None


def _has_tray():
    """StatusNotifier watcher on the session bus or XEmbed tray owner on X; None if neither can be asked."""
    answers = []
    try:
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        r = bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "NameHasOwner",
                          GLib.Variant("(s)", ("org.kde.StatusNotifierWatcher",)), GLib.VariantType("(b)"),
                          Gio.DBusCallFlags.NONE, 2000, None)
        answers.append(bool(r.unpack()[0]))
    except Exception:   # noqa: BLE001 (no gi, no session bus: unknown)
        pass
    try:
        from Xlib import X, display
        d = display.Display()
        atom = d.intern_atom("_NET_SYSTEM_TRAY_S%d" % d.get_default_screen())
        answers.append(d.get_selection_owner(atom) != X.NONE)
        d.close()
    except Exception:   # noqa: BLE001 (no X: unknown)
        pass
    return any(answers) if answers else None


def _import_pystray():
    import pystray
    return pystray


def load_pystray(linux, env=os.environ, importer=_import_pystray):
    """pystray, or None. On Linux pystray stops at the first backend that fails with something other than
    ImportError (AppIndicator missing raises ValueError): the remaining backends are tried one by one."""
    tries = [None] + (["gtk", "xorg"] if linux and not env.get("PYSTRAY_BACKEND") else [])
    for backend in tries:
        if backend:
            env["PYSTRAY_BACKEND"] = backend
            for m in [m for m in sys.modules if m == "pystray" or m.startswith("pystray.")]:
                del sys.modules[m]
        try:
            return importer()
        except Exception:   # noqa: BLE001 (pystray raises whatever its backends raise)
            continue
    return None


class Tray:
    def __init__(self, pystray):
        self.pystray, self.poller, self.busy, self.watcher = pystray, menu.Poller(), False, menu.Watcher()
        self.icon = pystray.Icon(NAME, icon_image(None), tooltip(None), menu=pystray.Menu(self.items))

    def items(self):
        return [self.to_item(x) for x in render(menu_model(self.poller.state, self.busy))]

    def to_item(self, x):
        P = self.pystray
        if x == SEP:
            return P.Menu.SEPARATOR
        title, action, arg, enabled, sub, _ = x
        if sub:
            return P.MenuItem(title, P.Menu(*[self.to_item(y) for y in sub]), enabled=enabled)
        return P.MenuItem(title, (lambda icon, it: self.act(action, arg)) if action else None, enabled=enabled)

    def redraw(self):
        self.icon.icon = icon_image(self.poller.state)
        self.icon.title = tooltip(self.poller.state)
        self.icon.update_menu()

    def tick(self):
        state = read_status()
        self.watcher.check(state)
        if self.poller.update(state):
            self.redraw()

    def poll(self, icon):
        icon.visible = True
        while True:
            self.tick()
            time.sleep(POLL)

    def act(self, action, arg):
        args = cli_args(action, arg)
        if args is not None:
            self.run_cli(args)
        elif action == "focus:":
            threading.Thread(target=focus_tab, args=arg, daemon=True).start()
        elif action == "actions:":
            open_file(actions_file())
        elif action == "log:":
            open_file(latest_log())
        elif action == "quit:":
            self.icon.stop()

    def notify(self, text):
        try:
            self.icon.notify(text, "browser-handler")
        except Exception:   # noqa: BLE001 (not every backend supports notifications)
            pass

    def run_cli(self, args):
        # the CLI can take up to 20 s on start: off the menu thread
        self.busy = True
        self.icon.update_menu()

        def work():
            try:
                r = subprocess.run([*cli_cmd(), *args], capture_output=True, text=True, timeout=60)
                text = menu.cli_outcome(args, r.returncode, r.stdout, r.stderr)
                if text:
                    self.notify(text)
            except (OSError, subprocess.SubprocessError):
                pass
            self.busy = False
            self.tick()
            self.icon.update_menu()

        threading.Thread(target=work, daemon=True).start()

    def run(self):
        self.icon.run(setup=self.poll)


def main():
    linux = platform_key() == "linux"
    if linux and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        sys.exit(f"browser-handler-tray: {tray_missing(os.environ, None, None)}{GONE}")
    pystray = load_pystray(linux)
    if linux:
        backend = pystray.Icon.__module__.rpartition("._")[2] if pystray else None
        why = tray_missing(os.environ, backend, _has_tray() if backend else None)
        if why:
            sys.exit(f"browser-handler-tray: {why}{GONE}")
    elif pystray is None:
        sys.exit("browser-handler-tray: the icon needs pystray and Pillow, which are missing")
    Tray(pystray).run()
    return 0
