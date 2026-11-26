"""Refined AppKit approval window (osl.dialog.appkit_view) with an injectable fake AppKit, and its wiring:
request through the subprocess, theme, fallback to the NSAlert and AppleScript."""
import json
import subprocess as sp
import types
from unittest import mock

import pytest

from browser_handler.osl import approval_view as av
from browser_handler.osl import dialog

REQUEST = {"head": "The assistant wants to open a web address", "effect": "It opens example.com.",
           "details": [], "level": "medium", "level_text": "■■□ Medium control", "always": "5 days",
           "duration_text": "\"Always\" = 5 days on any site", "browser": "Chrome", "site": "example.com",
           "method": "Page.navigate", "session": "my-session", "color": "#d97757"}


class FakeEvent:
    def __init__(self, chars="", code=0, at=(0, 0)):
        self.chars, self.code, self.at = chars, code, at

    def charactersIgnoringModifiers(self):
        return self.chars

    def keyCode(self):
        return self.code

    def locationInWindow(self):
        return self.at


def fake_ak(script=None, abort_code=-1001):
    """Fake AppKit namespace. `script(ns)` runs inside runModalForWindow_ (it can press keys, click, fire the
    timer); the modal returns the code given to stopModalWithCode_, or `abort_code` after abortModal."""
    ns = types.SimpleNamespace()

    class NSObject:
        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            return self

    class NSView(NSObject):
        def initWithFrame_(self, frame):
            ns.views.append(self)
            return self

        def convertPoint_fromView_(self, p, _view):
            return types.SimpleNamespace(x=p[0], y=p[1])

        def setNeedsDisplay_(self, _flag):
            ns.redraws += 1

    ns.NSObject, ns.NSView, ns.views, ns.redraws = NSObject, NSView, [], 0
    for name in dialog._APPKIT_NAMES:
        if not hasattr(ns, name):
            setattr(ns, name, mock.MagicMock(name=name))
    ns.NSMakeRect = lambda *a: a
    ns.NSMakePoint = lambda *a: a
    ns.NSMakeSize = lambda *a: a
    size = types.SimpleNamespace(width=50.0, height=14.0)
    ns.NSString.stringWithString_.return_value.sizeWithAttributes_.return_value = size
    app = ns.NSApplication.sharedApplication.return_value
    ns.app, ns.code = app, []
    app.stopModalWithCode_.side_effect = lambda c: ns.code.append(c)
    app.abortModal.side_effect = lambda: ns.code.append(abort_code)

    def run_modal(_window):
        if script:
            script(ns)
        return ns.code[0] if ns.code else 0

    app.runModalForWindow_.side_effect = run_modal
    return ns


def monitor(ns):
    return ns.NSEvent.addLocalMonitorForEventsMatchingMask_handler_.call_args[0][1]


def timer_target(ns):
    return ns.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_.call_args[0][1]


def press(chars, code=0):
    return lambda ns: monitor(ns)(FakeEvent(chars, code))


def button_center(key, request=REQUEST):
    for it in av.scene(request, "light", measure=lambda t, s, b, f: 50.0):
        if it["kind"] == "button" and it["key"] == key:
            return it["x"] + it["w"] / 2, it["y"] + it["h"] / 2
    raise AssertionError(key)


def click(key, request=REQUEST):
    def go(ns):
        at = button_center(key, request)
        view = ns.views[0]
        view.mouseDown_(FakeEvent(at=at))
        view.mouseUp_(FakeEvent(at=at))
    return go


@pytest.mark.parametrize("chars,code,letter", [
    ("y", 16, "Y"), ("Y", 16, "Y"), ("a", 0, "A"), ("n", 45, "N"), ("\x1b", 53, "N")])
def test_keys(chars, code, letter):
    assert dialog.appkit_view(REQUEST, 30, ak=fake_ak(press(chars, code))) == letter


def test_other_keys_pass_through_and_enter_is_not_a_default():
    seen = []

    def script(ns):
        seen.append(monitor(ns)(FakeEvent("\r", 36)))
        seen.append(monitor(ns)(FakeEvent("x", 7)))

    assert dialog.appkit_view(REQUEST, 30, ak=fake_ak(script)) == "N"
    assert all(isinstance(e, FakeEvent) for e in seen)


def test_a_without_always_does_nothing():
    req = dict(REQUEST, always=None)
    assert dialog.appkit_view(req, 30, ak=fake_ak(press("a"))) == "N"


def test_timeout_aborts_to_n():
    now = [100.0]

    def script(ns):
        timer_target(ns).fire_(None)
        assert ns.code == [] and ns.redraws
        now[0] += 31
        timer_target(ns).fire_(None)

    ns = fake_ak(script)
    assert dialog.appkit_view(REQUEST, 30, ak=ns, clock=lambda: now[0]) == "N"
    ns.app.abortModal.assert_called_once()
    assert ns.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_.call_args[0][0] == 0.25


@pytest.mark.parametrize("key", ["N", "Y", "A"])
def test_click_on_buttons(key):
    assert dialog.appkit_view(REQUEST, 30, ak=fake_ak(click(key))) == key


def test_press_and_release_on_different_buttons_does_nothing():
    def script(ns):
        ns.views[0].mouseDown_(FakeEvent(at=button_center("N")))
        ns.views[0].mouseUp_(FakeEvent(at=button_center("Y")))
        assert ns.code == []

    assert dialog.appkit_view(REQUEST, 30, ak=fake_ak(script)) == "N"


def test_window_is_above_others_and_activated():
    ns = fake_ak(press("n"))
    dialog.appkit_view(REQUEST, 30, ak=ns)
    window = ns.NSWindow.alloc.return_value.initWithContentRect_styleMask_backing_defer_.return_value
    window.setLevel_.assert_called_with(3)
    ns.app.activateIgnoringOtherApps_.assert_called_with(True)
    ns.NSEvent.removeMonitor_.assert_called_once()


class FakeSource:
    def __init__(self, click_ok=True, key_ok=True):
        self.started = self.stopped = 0
        self.click_ok, self.key_ok = click_ok, key_ok

    def start(self):
        self.started += 1

    def stop(self):
        self.stopped += 1

    def click_event(self):
        return "click"

    def take(self, kind):
        return None


class FakeGuard:
    def __init__(self, ok):
        self.ok, self.source = ok, FakeSource()

    def accept_click(self, ev):
        return self.ok

    def accept_key(self, ev):
        return self.ok


def test_guard_rejected_click_is_injected():
    g = FakeGuard(False)
    assert dialog.appkit_view(REQUEST, 30, guard=g, ak=fake_ak(click("Y"))) == "injected"
    assert g.source.started == 1 and g.source.stopped == 1


def test_guard_real_click_passes_and_n_never_blocked():
    assert dialog.appkit_view(REQUEST, 30, guard=FakeGuard(True), ak=fake_ak(click("A"))) == "A"
    assert dialog.appkit_view(REQUEST, 30, guard=FakeGuard(False), ak=fake_ak(click("N"))) == "N"


def test_guard_key_without_real_event_is_injected(monkeypatch):
    monkeypatch.setattr(dialog, "KEY_WAIT", (0, 1))
    seen = []

    def script(ns):
        seen.append(monitor(ns)(FakeEvent("y", 16)))

    assert dialog.appkit_view(REQUEST, 30, guard=FakeGuard(True), ak=fake_ak(script)) == "injected"
    assert isinstance(seen[0], FakeEvent)  # with a guard the key goes on to the source's monitor


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_draws_every_item_kind(theme):
    ns = fake_ak()
    sc = av.scene(REQUEST, theme, left=10, total=30, measure=lambda t, s, b, f: 50.0)
    dialog._view_draw(ns, sc)
    kinds = {it["kind"] for it in sc}
    assert {"rect", "rrect", "oval", "text", "bar", "button"} <= kinds
    assert ns.NSString.stringWithString_.called


def test_measure_uses_real_font_metrics():
    ns = fake_ak()
    assert dialog._view_measure(ns)("hello", 12, False, "sans") == 50.0


def test_construction_failure_is_raised_as_build_error():
    ns = fake_ak()
    ns.NSWindow.alloc.side_effect = RuntimeError("no window")
    with pytest.raises(dialog.BuildFailed):
        dialog.appkit_view(REQUEST, 30, ak=ns)


# --- appkit_main: theme, request and fallback ---

def test_main_reads_request_and_theme(monkeypatch, capsys):
    seen = {}
    monkeypatch.setenv("BROWSER_HANDLER_APPEARANCE", "dark")
    monkeypatch.setattr(dialog, "make_guard", lambda backend: None)
    monkeypatch.setattr(dialog, "appkit_view", lambda req, secs, guard=None, theme=None, **kw:
                        seen.update(req=req, secs=secs, theme=theme) or "Y")
    monkeypatch.setattr(dialog, "appkit", lambda *a, **kw: pytest.fail("NSAlert used"))
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(json.dumps(REQUEST)))
    assert dialog.appkit_main(["--request", "h", "b", "30", *dialog.BUTTONS]) == 0
    assert capsys.readouterr().out == "Y\n"
    assert seen == {"req": REQUEST, "secs": 30.0, "theme": "dark"}


def test_main_two_labels_hide_always(monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(dialog, "make_guard", lambda backend: None)
    monkeypatch.setattr(dialog, "appkit_view", lambda req, secs, **kw: seen.update(req=req) or "N")
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(json.dumps(REQUEST)))
    dialog.appkit_main(["--request", "h", "b", "30", "N — Deny", "Y — Only this time"])
    assert seen["req"]["always"] is None


def test_main_build_failure_falls_back_to_nsalert(monkeypatch, capsys):
    monkeypatch.setattr(dialog, "make_guard", lambda backend: None)

    def broken(*a, **kw):
        raise dialog.BuildFailed("x")

    monkeypatch.setattr(dialog, "appkit_view", broken)
    monkeypatch.setattr(dialog, "appkit", lambda head, body, secs, buttons=None, guard=None: "A")
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(json.dumps(REQUEST)))
    assert dialog.appkit_main(["--request", "h", "b", "30"]) == 0
    assert capsys.readouterr().out == "A\n"


def test_main_bad_request_json_falls_back_to_nsalert(monkeypatch, capsys):
    monkeypatch.setattr(dialog, "make_guard", lambda backend: None)
    monkeypatch.setattr(dialog, "appkit_view", lambda *a, **kw: pytest.fail("view with no request"))
    monkeypatch.setattr(dialog, "appkit", lambda head, body, secs, buttons=None, guard=None: "N")
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO("not json"))
    assert dialog.appkit_main(["--request", "h", "b", "30"]) == 0
    assert capsys.readouterr().out == "N\n"


def test_main_without_request_keeps_nsalert(monkeypatch, capsys):
    monkeypatch.setattr(dialog, "make_guard", lambda backend: None)
    monkeypatch.setattr(dialog, "appkit_view", lambda *a, **kw: pytest.fail("view without request"))
    monkeypatch.setattr(dialog, "appkit", lambda head, body, secs, buttons=None, guard=None: "Y")
    assert dialog.appkit_main(["h", "b", "30"]) == 0
    assert capsys.readouterr().out == "Y\n"


def test_main_everything_failing_exits_1_for_applescript(monkeypatch, capsys):
    monkeypatch.setattr(dialog, "make_guard", lambda backend: None)

    def broken(*a, **kw):
        raise dialog.BuildFailed("x")

    def alert_broken(*a, **kw):
        raise RuntimeError("no PyObjC")

    monkeypatch.setattr(dialog, "appkit_view", broken)
    monkeypatch.setattr(dialog, "appkit", alert_broken)
    monkeypatch.setattr("sys.stdin", __import__("io").StringIO(json.dumps(REQUEST)))
    assert dialog.appkit_main(["--request", "h", "b", "30"]) == 1
    assert capsys.readouterr().out == ""


# --- parent side: the request travels to the subprocess ---

class Run:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        rc, out = self.answers.pop(0)
        return sp.CompletedProcess(cmd, rc, out, "")


def test_ask_guarded_darwin_sends_request_on_stdin():
    run = Run((0, "Y guarded\n"))
    assert dialog.ask_guarded("h", "b", 25, platform="darwin", run=run, sound=False, request=REQUEST) == ("Y", True)
    cmd, kw = run.calls[0]
    assert cmd[cmd.index("browser_handler.osl.dialog") + 1:][:4] == ["--request", "h", "b", "25"]
    assert json.loads(kw["input"]) == REQUEST


def test_ask_guarded_darwin_without_request_keeps_old_argv():
    run = Run((0, "N\n"))
    dialog.ask_guarded("h", "b", 25, platform="darwin", run=run, sound=False)
    cmd, kw = run.calls[0]
    assert cmd[-3:] == ["h", "b", "25"] and "--request" not in cmd and "input" not in kw


def test_darwin_subprocess_failure_still_reaches_applescript_with_text():
    run = Run((1, ""), (0, "A\n"))
    assert dialog.ask_guarded("h", "b", 25, platform="darwin", run=run, sound=False, request=REQUEST) == ("A", False)
    assert run.calls[1][0][:2] == ["osascript", "-e"]
