"""Real-input guard: all events here are simulated; no hook is installed and no real input is read."""
import pytest

from browser_handler.osl import inputguard as ig
from browser_handler.osl.inputguard import Guard, Event


def mac(**kw):
    return Event(kind=kw.pop("kind", "click"), platform="darwin", source_pid=kw.pop("source_pid", 0), **kw)


def win(flags=0, **kw):
    return Event(kind=kw.pop("kind", "click"), platform="win32", flags=flags, **kw)


def x11(device="Logitech USB Mouse", **kw):
    return Event(kind=kw.pop("kind", "click"), platform="linux", device=device, **kw)


def key(ev):
    ev.kind = "key"
    return ev


GUARDS = {
    "darwin": lambda **k: Guard(platform="darwin", backend="appkit", **k),
    "win32": lambda **k: Guard(platform="win32", backend="tkinter", **k),
    "linux": lambda **k: Guard(platform="linux", backend="tkinter", env={"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"}, **k),
}


@pytest.mark.parametrize("plat,make", [("darwin", mac), ("win32", win), ("linux", x11)])
def test_hardware_click_and_key_accepted(plat, make):
    g = GUARDS[plat]()
    assert g.available()
    assert g.accept_click(make())
    assert g.accept_key(make(kind="key"))


@pytest.mark.parametrize("ev", [
    mac(source_pid=4321),
    mac(kind="key", source_pid=4321),
    win(flags=ig.LLMHF_INJECTED),
    win(flags=ig.LLMHF_LOWER_IL_INJECTED),
    win(kind="key", flags=ig.LLKHF_INJECTED),
    win(kind="key", flags=ig.LLKHF_LOWER_IL_INJECTED),
    x11(device="Virtual core XTEST pointer"),
    x11(kind="key", device="Virtual core XTEST keyboard"),
])
def test_injected_rejected(ev):
    g = GUARDS[ev.platform]()
    ok = g.accept_key(ev) if ev.kind == "key" else g.accept_click(ev)
    assert not ok
    assert ok.reason == "injected"


@pytest.mark.parametrize("make", [mac, win, x11])
def test_button_without_mouse_event_rejected(make):
    g = GUARDS[make().platform]()
    ok = g.accept_click(make(mouse_event=False))
    assert not ok and ok.reason == "no-mouse-event"


def test_key_does_not_need_mouse_event():
    assert GUARDS["darwin"]().accept_key(mac(kind="key", mouse_event=False))


def test_wrong_kind_rejected():
    g = GUARDS["darwin"]()
    assert not g.accept_click(mac(kind="key"))
    assert not g.accept_key(mac(kind="click"))


def test_foreign_platform_event_rejected():
    assert not GUARDS["darwin"]().accept_click(win())


def test_unavailable_guard_rejects_everything_and_reports_why():
    g = Guard(platform="linux", backend="tkinter", env={"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"})
    av = g.available()
    assert not av and "Wayland" in av.reason
    ok = g.accept_click(x11())
    assert not ok and ok.reason == "unavailable"


@pytest.mark.parametrize("backend", ["zenity", "kdialog", "osascript"])
def test_backends_without_events_unavailable(backend):
    plat = "darwin" if backend == "osascript" else "linux"
    g = Guard(platform=plat, backend=backend, env={"XDG_SESSION_TYPE": "x11", "DISPLAY": ":0"})
    av = g.available()
    assert not av and backend in av.reason
    assert not g.accept_key(Event(kind="key", platform=plat))


def test_x11_without_display_unavailable():
    g = Guard(platform="linux", backend="tkinter", env={})
    assert not g.available()


def test_source_probe_failure_reported():
    class Src:
        def probe(self):
            return False, "CGEvent source PID not readable from local monitor"
    g = Guard(platform="darwin", backend="appkit", source=Src())
    av = g.available()
    assert not av and "not readable" in av.reason


def test_unknown_platform_unavailable():
    assert not Guard(platform="plan9", backend="tkinter").available()


def test_default_platform_follows_sys_platform(monkeypatch):
    monkeypatch.setattr(ig.sys, "platform", "win32")
    assert Guard(backend="tkinter").platform == "win32"
