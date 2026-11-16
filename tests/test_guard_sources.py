"""Guard event sources: platform libraries are faked; no hook is installed and no real input is read."""
import sys
import types

import pytest

from browser_handler.osl import guard_sources as gs
from browser_handler.osl import inputguard as ig
from browser_handler.osl.inputguard import Guard


class FakeCG:
    def __init__(self, pid):
        self.pid = pid


class FakeNSEvent:
    def __init__(self, kind, pid):
        self.kind, self.pid = kind, pid

    def type(self):
        return gs.NS_TYPES[self.kind]

    def CGEvent(self):
        return FakeCG(self.pid)


class FakeQuartz:
    kCGEventSourceUnixProcessID = 41

    @staticmethod
    def CGEventGetIntegerValueField(cg, field):
        assert field == 41
        return cg.pid


class FakeMonitorAppKit:
    def __init__(self):
        self.handler = None
        self.removed = None

    class NSEvent:
        pass

    def install(self, mask, handler):
        self.handler = handler
        return "tok"

    def remove(self, tok):
        self.removed = tok


def test_mac_event_reads_source_pid():
    q = FakeQuartz()
    assert gs.mac_event(FakeNSEvent("click", 0), q) == ig.Event("click", "darwin", source_pid=0)
    ev = gs.mac_event(FakeNSEvent("key", 777), q)
    assert (ev.kind, ev.source_pid) == ("key", 777)


def test_mac_event_without_cgevent_is_not_hardware():
    ev = FakeNSEvent("click", 0)
    ev.CGEvent = lambda: None
    out = gs.mac_event(ev, FakeQuartz())
    assert not Guard(platform="darwin", backend="appkit").accept_click(out)


def test_mac_event_ignores_other_types():
    ev = FakeNSEvent("click", 0)
    ev.type = lambda: 999
    assert gs.mac_event(ev, FakeQuartz()) is None


def test_mac_source_feeds_guard_and_returns_event():
    ap = FakeMonitorAppKit()
    src = gs.MacSource(appkit=ap, quartz=FakeQuartz(), install=ap.install, remove=ap.remove)
    assert src.probe() == (True, "")
    src.start()
    out = ap.handler(FakeNSEvent("click", 4321))
    assert out is not None  # monitor must hand the event back
    src.stop()
    assert ap.removed == "tok"
    ev = src.take("click")
    g = Guard(platform="darwin", backend="appkit", source=src)
    assert not g.accept_click(ev) and g.accept_click(ev).reason == "injected"


def test_mac_unavailable_without_libs():
    src = gs.MacSource(appkit=None, quartz=None, loader=lambda n: None)
    ok, reason = src.probe()
    assert not ok and "AppKit" in reason


def test_win_decode_flags():
    assert gs.win_event("click", 0) == ig.Event("click", "win32", flags=0)
    ev = gs.win_event("key", ig.LLKHF_INJECTED)
    assert not Guard(platform="win32", backend="tkinter").accept_key(ev)


def test_win_messages_map_to_kinds():
    assert gs.win_kind(0x0201) == "click"  # WM_LBUTTONDOWN
    assert gs.win_kind(0x0100) == "key"  # WM_KEYDOWN
    assert gs.win_kind(0x0104) == "key"  # WM_SYSKEYDOWN
    assert gs.win_kind(0x0200) is None  # WM_MOUSEMOVE


def test_win_unavailable_off_windows():
    src = gs.WinSource(loader=lambda n: None, platform="darwin")
    ok, reason = src.probe()
    assert not ok and "Windows" in reason


def test_win_source_records_events_through_hook_proc():
    src = gs.WinSource(platform="win32", loader=lambda n: object())
    src.on_hook("click", ig.LLMHF_INJECTED)
    src.on_hook("click", 0)
    assert [e.flags for e in (src.take("click"), src.take("click"))] == [ig.LLMHF_INJECTED, 0]


DEVICES = {2: "Virtual core pointer", 4: "Virtual core XTEST pointer", 9: "Logitech USB Mouse",
           5: "Virtual core XTEST keyboard"}


def test_x11_event_uses_device_name():
    ev = gs.x11_event("click", 4, DEVICES)
    assert ev.device == "Virtual core XTEST pointer"
    assert not Guard(platform="linux", backend="tkinter", env={"DISPLAY": ":0"}).accept_click(ev)
    assert gs.x11_event("click", 9, DEVICES).device == "Logitech USB Mouse"


def test_x11_unknown_device_is_not_trusted_blindly():
    ev = gs.x11_event("click", 99, DEVICES)
    assert ev.device == "unknown-99"


def test_x11_unavailable_on_wayland_and_without_display():
    assert not gs.X11Source(env={"XDG_SESSION_TYPE": "wayland", "DISPLAY": ":0"}, loader=lambda n: object()).probe()[0]
    ok, reason = gs.X11Source(env={}, loader=lambda n: object()).probe()
    assert not ok and "display" in reason
    ok, reason = gs.X11Source(env={"DISPLAY": ":0"}, loader=lambda n: None).probe()
    assert not ok and "Xlib" in reason


def test_x11_source_records_raw_events():
    src = gs.X11Source(env={"DISPLAY": ":0"}, loader=lambda n: object())
    src.devices = dict(DEVICES)
    src.on_raw("key", 5)
    src.on_raw("click", 9)
    assert src.take("key").device == "Virtual core XTEST keyboard"
    assert src.take("click").device == "Logitech USB Mouse"


def test_take_without_event_returns_none_and_mouse_event_false():
    src = gs.WinSource(platform="win32", loader=lambda n: object())
    assert src.take("click") is None


def test_click_needs_prior_mouse_event():
    src = gs.WinSource(platform="win32", loader=lambda n: object())
    src.on_hook("key", 0)  # button activated by key only
    ev = src.click_event()
    assert ev.mouse_event is False
    src.on_hook("click", 0)
    assert src.click_event().mouse_event is True


def test_mouse_event_expires():
    t = [0.0]
    src = gs.WinSource(platform="win32", loader=lambda n: object(), clock=lambda: t[0])
    src.on_hook("click", 0)
    t[0] = 5.0
    assert src.click_event().mouse_event is False


def test_make_source_picks_per_platform_and_never_raises():
    for plat, cls in (("darwin", gs.MacSource), ("win32", gs.WinSource), ("linux", gs.X11Source)):
        assert isinstance(gs.make_source(plat, env={}, loader=lambda n: None), cls)
    assert gs.make_source("freebsd") is None


def test_import_absence_is_not_an_exception():
    assert gs._import("definitely_not_a_module_xyz") is None


def test_probe_plugs_into_guard():
    src = gs.X11Source(env={"DISPLAY": ":0"}, loader=lambda n: None)
    g = Guard(platform="linux", backend="tkinter", env={"DISPLAY": ":0"}, source=src)
    v = g.available()
    assert not v and "Xlib" in v.reason


def _mac_src(t):
    return gs.MacSource(appkit=object(), quartz=FakeQuartz(), clock=lambda: t[0])


def _feed(src, kind, pid):
    src._handler(FakeNSEvent(kind, pid))


def test_slow_hardware_drag_release_is_accepted():
    t = [0.0]
    src = _mac_src(t)
    _feed(src, "click", 0)
    for t[0] in (1.0, 3.0, 6.0):
        _feed(src, "drag", 0)
    t[0] = 7.0
    _feed(src, "up", 0)
    ev = src.click_event()
    assert Guard(platform="darwin", backend="appkit", source=src).accept_click(ev)


def test_injected_release_without_hardware_press_is_rejected():
    t = [0.0]
    src = _mac_src(t)
    _feed(src, "up", 999)
    g = Guard(platform="darwin", backend="appkit", source=src)
    assert g.accept_click(src.click_event()).reason in ("no-mouse-event", "injected")
    assert not g.accept_click(src.click_event())
    _feed(src, "up", 0)  # hardware-looking release with no press seen
    v = g.accept_click(src.click_event())
    assert not v and v.reason == "no-mouse-event"


def test_injected_release_after_hardware_press_is_rejected():
    t = [0.0]
    src = _mac_src(t)
    _feed(src, "click", 0)
    t[0] = 5.0
    _feed(src, "up", 999)
    assert not Guard(platform="darwin", backend="appkit", source=src).accept_click(src.click_event())


def test_injected_drag_taints_the_press():
    t = [0.0]
    src = _mac_src(t)
    _feed(src, "click", 0)
    _feed(src, "drag", 999)
    t[0] = 5.0
    _feed(src, "up", 0)
    assert not Guard(platform="darwin", backend="appkit", source=src).accept_click(src.click_event())


def test_plain_click_keeps_window():
    t = [0.0]
    src = _mac_src(t)
    _feed(src, "click", 0)
    t[0] = 0.1
    _feed(src, "up", 0)
    g = Guard(platform="darwin", backend="appkit", source=src)
    assert g.accept_click(src.click_event())
    t[0] = 9.0  # old click and release are stale
    assert src.click_event().mouse_event is False


def test_win_and_x11_record_release():
    assert gs.win_kind(0x0202) == "up" and gs.win_kind(0x0201) == "click"
    src = gs.WinSource(platform="win32", loader=lambda n: object())
    src.on_hook("click", 0)
    src.on_hook("up", 0)
    assert src.click_event().mouse_event is True
