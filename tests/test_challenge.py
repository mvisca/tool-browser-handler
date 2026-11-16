import types
from unittest import mock

import pytest

from browser_handler.osl import challenge

CODE = "407"


@pytest.fixture(autouse=True)
def fixed_code(monkeypatch):
    monkeypatch.setattr(challenge, "new_code", lambda: CODE)


class Ev:
    def __init__(self, x=0, y=0, keysym="", send_event=False):
        self.x, self.y, self.keysym, self.send_event = x, y, keysym, send_event


class FakeCanvas:
    def __init__(self, parent=None, width=0, height=0, **kw):
        self.width, self.height = width, height
        self.items = []  # (kind, args)
        self.binds = {}

    def pack(self, *a, **kw):
        pass

    def bind(self, seq, fn):
        self.binds[seq] = fn

    def create_rectangle(self, *a, **kw):
        self.items.append(("rectangle", a))
        return len(self.items)

    def create_text(self, *a, **kw):
        self.items.append(("text", a))
        return len(self.items)

    def create_line(self, *a, **kw):
        self.items.append(("line", a))
        return len(self.items)

    def delete(self, *a):
        pass

    def coords(self, *a):
        pass

    def itemconfig(self, *a, **kw):
        pass

    def kinds(self):
        return [k for k, _ in self.items]


class FakeTk:
    """tkinter stand-in; `script(fake)` runs inside mainloop to drive the dialog."""

    def __init__(self, script=None):
        self.script = script
        self.destroyed = False
        self.binds = {}
        self.after_calls = []
        self.canvases = []
        self.labels = []
        self.buttons = {}
        self.widget_binds = {}
        fake = self

        class Widget:
            def __init__(self, parent=None, text=None, command=None, **kw):
                self.text = text
                fake.labels.append(self)
                if command is not None:
                    fake.buttons[text] = command

            def pack(self, *a, **kw):
                pass

            def bind(self, seq, fn):
                fake.widget_binds[(self.text, seq)] = fn

            def config(self, text=None, **kw):
                if text is not None:
                    self.text = text

        def canvas(*a, **kw):
            c = FakeCanvas(*a, **kw)
            fake.canvases.append(c)
            return c

        self.Label = self.Button = self.Frame = Widget
        self.Canvas = canvas

    def Tk(self):
        return self

    def title(self, t):
        pass

    def attributes(self, *a):
        pass

    def resizable(self, *a):
        pass

    def bind(self, seq, fn):
        self.binds[seq] = fn

    def protocol(self, name, fn):
        self.binds[name] = fn

    def after(self, ms, fn):
        self.after_calls.append((ms, fn))

    def bell(self):
        pass

    def lift(self):
        pass

    def focus_force(self):
        pass

    def destroy(self):
        self.destroyed = True

    def mainloop(self):
        if self.script:
            self.script(self)

    # helpers for scripts
    def sliders(self):
        return [c for c in self.canvases if c.width == challenge.SLIDER_W]

    def code_canvases(self):
        return [c for c in self.canvases if c.width == challenge.CODE_W]

    def texts(self):
        return [w.text for w in self.labels if w.text]


def run(script, **kw):
    tk = FakeTk(script)
    kw.setdefault("platform", "linux")
    r = challenge.ask("Allow always?", "Page.navigate on x", 30, tkmod=tk, **kw)
    return r, tk


def click(tk, row, digit):
    tk.sliders()[row].binds["<Button-1>"](Ev(x=challenge.tick_x(digit)))


def set_code(tk, code=CODE):
    for row, d in enumerate(code):
        click(tk, row, int(d))


def test_real_new_code_shape():
    seen = {challenge.random_code() for _ in range(200)}
    assert all(len(c) == 3 and c.isdigit() for c in seen)
    assert len(seen) > 20


def test_three_sliders_zero_to_nine():
    def script(tk):
        assert len(tk.sliders()) == 3
        for s in tk.sliders():
            assert sum(1 for k, _ in s.items if k == "text") >= 10  # labeled ticks 0-9
        assert [t for t in tk.texts() if t.startswith("now:")] == ["now: 0"] * 3
        tk.buttons["Cancel"]()

    assert run(script)[0] == "cancel"


def test_digit_geometry_roundtrip():
    for d in range(10):
        assert challenge.digit_at(challenge.tick_x(d)) == d
    assert challenge.digit_at(-50) == 0 and challenge.digit_at(10_000) == 9


def test_code_drawn_as_rectangles_not_text():
    def script(tk):
        (code,) = tk.code_canvases()
        assert set(code.kinds()) == {"rectangle"}
        assert len(code.items) >= 3 * 2  # at least segments for each digit
        tk.buttons["Cancel"]()

    run(script)
    assert not any(CODE in t for t in run(lambda tk: tk.buttons["Cancel"]())[1].texts())


def test_seven_segment_digits_are_distinct():
    shapes = {challenge.SEGMENTS[d] for d in range(10)}
    assert len(shapes) == 10


def test_hover_previews_without_changing_value():
    def script(tk):
        tk.sliders()[1].binds["<Motion>"](Ev(x=challenge.tick_x(6)))
        assert tk.texts().count("now: 0") + sum(t.startswith("now: 0") for t in tk.texts()) >= 3
        assert not any(t.startswith("now: 6") for t in tk.texts())
        tk.sliders()[1].binds["<Leave>"](Ev())
        set_code(tk, "000")
        tk.buttons["Confirm"]()

    assert run(script)[0] == "wrong"


def test_hover_alone_does_not_confirm_code():
    def script(tk):
        for row, d in enumerate(CODE):
            tk.sliders()[row].binds["<Motion>"](Ev(x=challenge.tick_x(int(d))))
        tk.buttons["Confirm"]()

    assert run(script)[0] == "wrong"


def test_click_sets_value_and_confirm_ok():
    def script(tk):
        set_code(tk)
        assert "now: 7" in tk.texts()
        tk.buttons["Confirm"]()

    assert run(script)[0] == "ok"


def test_wrong_code_is_wrong_single_attempt():
    def script(tk):
        set_code(tk, "408")
        tk.buttons["Confirm"]()
        assert tk.destroyed

    assert run(script)[0] == "wrong"


def test_confirm_with_nothing_set_is_wrong_not_blocked():
    assert run(lambda tk: tk.buttons["Confirm"]())[0] == "wrong"


def test_arrow_keys_reach_code():
    def script(tk):
        for _ in range(4):
            tk.binds["<Right>"](Ev())
        tk.binds["<Down>"](Ev())
        tk.binds["<Down>"](Ev())
        for _ in range(7):
            tk.binds["<Right>"](Ev())
        tk.buttons["Confirm"]()

    assert run(script)[0] == "ok"


def test_arrow_keys_ignored_when_synthetic():
    def script(tk):
        for _ in range(4):
            tk.binds["<Right>"](Ev(send_event=True))
        tk.binds["<Down>"](Ev())
        tk.binds["<Down>"](Ev())
        for _ in range(7):
            tk.binds["<Right>"](Ev(send_event=True))
        tk.buttons["Confirm"]()

    assert run(script)[0] == "wrong"


def test_arrow_keys_clamped_to_0_9():
    def script(tk):
        tk.binds["<Left>"](Ev())
        for _ in range(20):
            tk.binds["<Right>"](Ev())
        assert "now: 9" in tk.texts()
        tk.buttons["Confirm"]()

    run(script)


def test_cancel_button_escape_and_close():
    assert run(lambda tk: tk.buttons["Cancel"]())[0] == "cancel"
    assert run(lambda tk: tk.binds["<Escape>"](Ev()))[0] == "cancel"
    assert run(lambda tk: tk.binds["WM_DELETE_WINDOW"]())[0] == "cancel"


def test_timeout():
    assert run(lambda tk: tk.after_calls[0][1]())[0] == "timeout"
    tk = FakeTk(lambda t: None)
    challenge.ask("h", "d", 30, tkmod=tk, platform="linux")
    assert tk.after_calls[0][0] == 30000


def test_countdown_text_and_bar_update():
    def script(tk):
        assert any(t.startswith("Auto-deny in 0:30") for t in tk.texts())
        tk.after_calls[1][1]()  # tick
        tk.buttons["Cancel"]()

    run(script)


class Guard:
    def __init__(self, ok):
        self.ok = ok
        self.events = []

    def accept_click(self, event):
        self.events.append(event)
        return self.ok


def test_guard_rejecting_confirm_is_injected():
    g = Guard(False)

    def script(tk):
        set_code(tk)
        tk.buttons["Confirm"]()

    assert run(script, guard=g)[0] == "injected"
    assert len(g.events) == 1


def test_guard_accepting_confirm_is_ok():
    g = Guard(True)

    def script(tk):
        set_code(tk)
        tk.buttons["Confirm"]()

    assert run(script, guard=g)[0] == "ok"


def test_injected_beats_wrong():
    def script(tk):
        set_code(tk, "000")
        tk.buttons["Confirm"]()

    assert run(script, guard=Guard(False))[0] == "injected"


def test_notice_hides_code_box_and_shows_code_in_text():
    def script(tk):
        assert tk.code_canvases() == []
        assert any("Read this: {code}".replace("{code}", CODE) in t for t in tk.texts())
        tk.buttons["Cancel"]()

    run(script, notice="Read this: {code}")


def test_notice_without_placeholder_appends_code():
    def script(tk):
        assert any("Injected input detected" in t and CODE in t for t in tk.texts())
        tk.buttons["Cancel"]()

    run(script, notice="Injected input detected")


def test_no_notice_code_not_in_any_text():
    def script(tk):
        assert not any(CODE in t for t in tk.texts())
        tk.buttons["Cancel"]()

    run(script)


def test_no_tk_or_no_display_is_cancel():
    class Broken:
        def Tk(self):
            raise RuntimeError("no display")

    assert challenge.ask("h", "d", 30, tkmod=Broken(), platform="linux") == "cancel"
    assert challenge.ask("h", "d", 30, tkmod=Broken(), platform="win32") == "cancel"


def test_linux_never_uses_appkit(monkeypatch):
    monkeypatch.setattr(challenge, "appkit", lambda *a, **k: pytest.fail("appkit on linux"))
    assert run(lambda tk: tk.buttons["Cancel"](), platform="linux")[0] == "cancel"


def test_darwin_uses_appkit_and_failure_is_cancel(monkeypatch):
    seen = {}

    def fake(head, detail, secs, code, guard=None, notice=None, ak=None):
        seen.update(head=head, code=code)
        return "ok"

    monkeypatch.setattr(challenge, "appkit", fake)
    assert challenge.ask("h", "d", 30, platform="darwin") == "ok"
    assert seen == {"head": "h", "code": CODE}

    def boom(*a, **k):
        raise ImportError("no PyObjC")

    monkeypatch.setattr(challenge, "appkit", boom)
    assert challenge.ask("h", "d", 30, platform="darwin") == "cancel"


# --- AppKit layer with an injectable module ---

def fake_appkit(run_code, event=None):
    """Namespace standing in for AppKit/Foundation: records views, returns run_code from runModal."""
    ns = types.SimpleNamespace()

    class NSObject:
        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            return self

    ns.NSObject = NSObject
    for name in ("NSAlert", "NSApplication", "NSEvent", "NSTextField", "NSView", "NSSlider", "NSImage",
                 "NSImageView", "NSProgressIndicator", "NSTimer", "NSRunLoop", "NSTrackingArea",
                 "NSFont", "NSColor", "NSString", "NSModalPanelRunLoopMode", "NSKeyDownMask"):
        setattr(ns, name, mock.MagicMock(name=name))
    ns.NSMakeRect = lambda *a: a
    ns.NSMakeSize = lambda *a: a
    alert = ns.NSAlert.alloc.return_value.init.return_value
    alert.runModal.side_effect = lambda: run_code
    app = ns.NSApplication.sharedApplication.return_value
    app.currentEvent.return_value = event
    ns.alert, ns.app = alert, app
    return ns


def test_appkit_confirm_ok_wrong_cancel_timeout():
    # NSAlertFirstButtonReturn = 1000 (Confirm), 1001 (Cancel); abortModal = -1001
    assert challenge.appkit("h", "d", 30, "123", ak=fake_appkit(1000)) == "wrong"
    assert challenge.appkit("h", "d", 30, "000", ak=fake_appkit(1000)) == "ok"
    assert challenge.appkit("h", "d", 30, "000", ak=fake_appkit(1001)) == "cancel"
    assert challenge.appkit("h", "d", 30, "000", ak=fake_appkit(-1001)) == "timeout"


def test_appkit_guard_rejection_is_injected():
    ev = object()
    g = Guard(False)
    assert challenge.appkit("h", "d", 30, "123", guard=g, ak=fake_appkit(1000, event=ev)) == "injected"
    assert g.events == [ev]


def test_appkit_notice_hides_code_image():
    ak = fake_appkit(1001)
    challenge.appkit("h", "d", 30, "123", notice="Careful {code}", ak=ak)
    assert ak.NSImageView.alloc.called is False
    ak2 = fake_appkit(1001)
    challenge.appkit("h", "d", 30, "123", ak=ak2)
    assert ak2.NSImageView.alloc.called is True
