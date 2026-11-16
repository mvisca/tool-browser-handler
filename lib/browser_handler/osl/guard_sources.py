"""Real event sources for the input guard (inputguard.Guard, `source=`).

Each source is importable on any host: platform libraries are imported lazily and their absence makes
probe() return (False, reason), never raise. A source records Event objects; the dialog asks for the event
behind a button action (click_event) or key press (take) and hands it to Guard.accept_click / accept_key.
"""
import collections
import dataclasses
import importlib
import os
import struct
import sys
import threading
import time

from browser_handler.osl.inputguard import Event, _injected

MOUSE_WINDOW = 2.0  # seconds a hardware mouse event counts for a following button action
# NSEventTypeLeftMouseDown, LeftMouseUp, LeftMouseDragged, KeyDown. "click" is the press, "up" the release.
NS_TYPES = {"click": 1, "up": 2, "drag": 6, "key": 10}
K_SOURCE_PID = 41  # kCGEventSourceUnixProcessID
WM_CLICKS = (0x0201, 0x0204, 0x0207)  # WM_{L,R,M}BUTTONDOWN
WM_UPS = (0x0202, 0x0205, 0x0208)  # WM_{L,R,M}BUTTONUP
WM_KEYS = (0x0100, 0x0104)  # WM_KEYDOWN, WM_SYSKEYDOWN


def _import(name):
    try:
        return importlib.import_module(name)
    except Exception:
        return None


def mac_event(nsevent, quartz):
    kinds = {v: k for k, v in NS_TYPES.items()}
    kind = kinds.get(nsevent.type())
    if kind is None:
        return None
    cg = nsevent.CGEvent()
    # No underlying CGEvent (an NSEvent built in-process): cannot prove hardware, so it counts as foreign.
    pid = quartz.CGEventGetIntegerValueField(cg, quartz.kCGEventSourceUnixProcessID) if cg is not None else -1
    return Event(kind, "darwin", source_pid=int(pid))


def win_kind(msg):
    return "click" if msg in WM_CLICKS else "up" if msg in WM_UPS else "key" if msg in WM_KEYS else None


def win_event(kind, flags):
    return Event(kind, "win32", flags=int(flags))


def x11_event(kind, sourceid, devices):
    return Event(kind, "linux", device=devices.get(sourceid, f"unknown-{sourceid}"))


class Source:
    platform = ""

    def __init__(self, loader=None, clock=time.monotonic):
        self._load = loader or _import
        self.clock = clock
        self._ev = collections.deque(maxlen=64)
        self._lock = threading.Lock()
        self._down = None  # [press event, tainted] while a button is held
        self._released = None  # (time, press event or None, up event) of the latest release

    def probe(self):
        return True, ""

    def start(self):
        pass

    def stop(self):
        pass

    def record(self, ev):
        with self._lock:
            now = self.clock()
            if ev.kind == "click":
                self._down = [ev, False]
            elif ev.kind == "drag":
                if self._down is not None and _injected(ev):
                    self._down[1] = True
                return  # drags only vouch for the held press; they never authorise an action
            elif ev.kind == "up":
                press = self._down
                self._down = None
                self._released = (now, press, ev)
            self._ev.append((now, ev))

    def take(self, kind):
        # Oldest unread event of that kind; None when there is none.
        with self._lock:
            for i, (_, ev) in enumerate(self._ev):
                if ev.kind == kind:
                    del self._ev[i]
                    return ev
        return None

    def click_event(self):
        # The latest recent hardware-or-not click, or a click flagged as having no mouse event behind it.
        # A release counts when its press was hardware and the button stayed down, however long the hold
        # (a slow drag); the release itself is judged by the Guard. Plain clicks keep the MOUSE_WINDOW.
        now = self.clock()
        with self._lock:
            if self._released and now - self._released[0] <= MOUSE_WINDOW:
                _, press, up = self._released
                if press is None or press[1] or _injected(press[0]):
                    return Event("click", self.platform, mouse_event=False)
                return dataclasses.replace(up, kind="click")
            for t, ev in reversed(self._ev):
                if ev.kind == "click" and now - t <= MOUSE_WINDOW:
                    return ev
        return Event("click", self.platform, mouse_event=False)


class MacSource(Source):
    platform = "darwin"

    def __init__(self, appkit=None, quartz=None, loader=None, install=None, remove=None, **kw):
        super().__init__(loader, **kw)
        self.appkit = appkit or self._load("AppKit")
        self.quartz = quartz or self._load("Quartz")
        self._install, self._remove, self._tok = install, remove, None

    def probe(self):
        if self.appkit is None:
            return False, "AppKit (pyobjc) not available"
        if self.quartz is None:
            return False, "Quartz (pyobjc) not available"
        return True, ""

    def _handler(self, nsevent):
        try:
            ev = mac_event(nsevent, self.quartz)
            if ev:
                self.record(ev)
        except Exception:
            pass
        return nsevent  # the monitor must pass the event on

    def start(self):
        mask = sum(1 << t for t in NS_TYPES.values())
        if self._install:
            self._tok = self._install(mask, self._handler)
        else:
            self._tok = self.appkit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, self._handler)

    def stop(self):
        if self._tok is None:
            return
        if self._remove:
            self._remove(self._tok)
        else:
            self.appkit.NSEvent.removeMonitor_(self._tok)
        self._tok = None


class WinSource(Source):
    platform = "win32"

    def __init__(self, loader=None, platform=None, **kw):
        super().__init__(loader, **kw)
        self._plat = platform or sys.platform
        self._tid = None
        self._thread = None

    def probe(self):
        if self._plat != "win32":
            return False, "not Windows"
        if self._load("ctypes") is None:
            return False, "ctypes not available"
        return True, ""

    def on_hook(self, kind, flags):
        self.record(win_event(kind, flags))

    def start(self):
        # The low-level hooks need a message loop on the thread that installs them: run it in this process.
        ready = threading.Event()
        self._thread = threading.Thread(target=self._loop, args=(ready,), daemon=True)
        self._thread.start()
        ready.wait(2)

    def _loop(self, ready):
        import ctypes
        from ctypes import wintypes
        user32, kernel32 = ctypes.windll.user32, ctypes.windll.kernel32
        LRESULT = ctypes.c_ssize_t
        proc_t = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)
        user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
        user32.CallNextHookEx.restype = LRESULT

        def make(offset):
            # flags: MSLLHOOKSTRUCT = pt(8) mouseData(4) flags(4); KBDLLHOOKSTRUCT = vk scan flags(4th..)
            def proc(code, wparam, lparam):
                kind = win_kind(wparam) if code >= 0 else None
                if kind:
                    flags = ctypes.c_uint32.from_address(lparam + offset[kind]).value
                    self.on_hook(kind, flags)
                return user32.CallNextHookEx(None, code, wparam, lparam)
            return proc_t(proc)

        offsets = {"click": 12, "up": 12, "key": 8}
        procs = [make(offsets), make(offsets)]
        hooks = [user32.SetWindowsHookExW(14, procs[0], None, 0), user32.SetWindowsHookExW(13, procs[1], None, 0)]
        self._tid = kernel32.GetCurrentThreadId()
        ready.set()
        msg = wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            pass
        for h in hooks:
            if h:
                user32.UnhookWindowsHookEx(h)

    def stop(self):
        if self._tid:
            import ctypes
            ctypes.windll.user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT
            self._tid = None


class X11Source(Source):
    platform = "linux"

    def __init__(self, env=None, loader=None, **kw):
        super().__init__(loader, **kw)
        self.env = os.environ if env is None else env
        self.devices = {}
        self._display = None
        self._stop = False

    def probe(self):
        e = self.env
        if e.get("XDG_SESSION_TYPE") == "wayland" or (e.get("WAYLAND_DISPLAY") and not e.get("DISPLAY")):
            return False, "Wayland: no per-device source information"
        if not e.get("DISPLAY"):
            return False, "no X11 display"
        if self._load("Xlib") is None:
            return False, "python-xlib (Xlib) not available"
        return True, ""

    def on_raw(self, kind, sourceid):
        self.record(x11_event(kind, sourceid, self.devices))

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        from Xlib import display
        from Xlib.ext import xinput
        d = self._display = display.Display()
        xinput.query_version(d)  # XI2 must be negotiated before selecting events
        for dev in d.xinput_query_device(xinput.AllDevices).devices:
            self.devices[dev.deviceid] = dev.name
        mask = (1 << xinput.RawButtonPress) | (1 << xinput.RawButtonRelease) | (1 << xinput.RawKeyPress)
        d.screen().root.xinput_select_events([(xinput.AllMasterDevices, mask)])
        kinds = {xinput.RawButtonPress: "click", xinput.RawButtonRelease: "up", xinput.RawKeyPress: "key"}
        while not self._stop:
            ev = d.next_event()
            kind = kinds.get(getattr(ev, "evtype", None))
            if kind and isinstance(ev.data, (bytes, bytearray)):
                # xXIRawEvent body: deviceid u16, time u32, detail u32, sourceid u16 (the slave device)
                self.on_raw(kind, struct.unpack_from("=H", ev.data, 10)[0])

    def stop(self):
        self._stop = True


def make_source(platform=None, env=None, loader=None):
    plat = platform or sys.platform
    if plat == "darwin":
        return MacSource(loader=loader)
    if plat == "win32":
        return WinSource(loader=loader, platform=plat)
    if plat.startswith("linux"):
        return X11Source(env=env, loader=loader)
    return None
