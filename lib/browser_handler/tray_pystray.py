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
from .menu import POLL, SEP, actions_file, cli_args, cli_cmd, latest_log, menu_model, read_status, title_for
from .osl import platform_key

EMOJI = {"red": "🔴", "orange": "🟠", "yellow": "🟡", "green": "🟢", "blue": "🔵", "purple": "🟣",
         "pink": "🟣", "cyan": "🔵"}

NAME = "browser-handler"
GONE = " (everything else works without the icon)"


def label(x):
    """Title with the ● replaced by the colored emoji of the session (unknown colors keep the ●)."""
    t = x["title"]
    return t.replace(menu.DOT, EMOJI[x["color"]], 1) if x["color"] in EMOJI else t


def render(items):
    return menu.render(items, label)


def tooltip(state):
    return NAME + title_for(state)[1]


# icon per bar symbol: (fill RGB, glyph); the dimmed variants go grey
ICONS = {"questionmark.circle": ((150, 150, 150), "?"),
         "exclamationmark.triangle.fill": ((211, 47, 47), "!"),
         "pause.circle.fill": ((245, 124, 0), "II"),
         "ladybug.fill": ((46, 125, 50), ""),
         "ladybug": ((150, 150, 150), "")}


def icon_spec(state):
    symbol, _, dimmed = title_for(state)
    rgb, glyph = ICONS[symbol]
    return ((150, 150, 150) if dimmed else rgb), glyph


def icon_image(state, size=64):
    from PIL import Image, ImageDraw
    rgb, glyph = icon_spec(state)
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((4, 4, size - 4, size - 4), fill=rgb + (255,))
    if glyph:
        box = d.textbbox((0, 0), glyph)
        w, h = box[2] - box[0], box[3] - box[1]
        d.text(((size - w) / 2 - box[0], (size - h) / 2 - box[1]), glyph, fill=(255, 255, 255, 255))
    return img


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
        self.pystray, self.poller, self.busy = pystray, menu.Poller(), False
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
        if self.poller.update(read_status()):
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

    def run_cli(self, args):
        # the CLI can take up to 20 s on start: off the menu thread
        self.busy = True
        self.icon.update_menu()

        def work():
            try:
                subprocess.run([*cli_cmd(), *args], capture_output=True, timeout=60)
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
