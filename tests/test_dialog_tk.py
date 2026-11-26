"""Refined tkinter approval window (osl.dialog.tk_view) with a fake tkinter, and its wiring in ask_guarded:
theme, fallback to the plain tk dialog, text backends unchanged."""
import pytest

from browser_handler.osl import approval_view as av
from browser_handler.osl import dialog

REQUEST = {"head": "The assistant wants to open a web address", "effect": "It opens example.com.",
           "details": [], "level": "medium", "level_text": "■■□ Medium control", "always": "5 days",
           "duration_text": "\"Always\" = 5 days on any site", "browser": "Chrome", "site": "example.com",
           "method": "Page.navigate", "session": "my-session", "color": "#8e4ec6"}


class Ev:
    def __init__(self, char="", keysym="", x=0, y=0):
        self.char, self.keysym, self.x, self.y = char, keysym, x, y


class FakeFont:
    def __init__(self, root=None, family="", size=0, weight="normal", **kw):
        self.family, self.size, self.weight = family, size, weight

    def measure(self, text):
        return 7 * len(text)

    def actual(self, key):
        return "Fake Sans"


class FakeTk:
    """tkinter stand-in; `script(fake)` runs inside mainloop and drives binds and after callbacks."""

    def __init__(self, script=None, fail=None):
        self.script, self.fail = script, fail
        self.binds, self.canvas_binds, self.after_calls, self.attrs = {}, {}, [], []
        self.items, self.draws, self.destroyed, self.measured = [], 0, False, []
        self.mainlooped = False
        fake = self

        class Canvas:
            def __init__(self, root, width=0, height=0, **kw):
                if fake.fail == "canvas":
                    raise RuntimeError("no canvas")
                fake.size = (width, height)
                fake.canvas_opts = kw

            def pack(self, **kw):
                pass

            def bind(self, seq, fn):
                fake.canvas_binds[seq] = fn

            def delete(self, what):
                fake.items = []
                fake.draws += 1

            def _add(self, kind, *a, **kw):
                fake.items.append((kind, a, kw))
                return len(fake.items)

            def create_rectangle(self, *a, **kw):
                return self._add("rectangle", *a, **kw)

            def create_polygon(self, *a, **kw):
                return self._add("polygon", *a, **kw)

            def create_oval(self, *a, **kw):
                return self._add("oval", *a, **kw)

            def create_text(self, *a, **kw):
                return self._add("text", *a, **kw)

        class Font(FakeFont):
            def measure(self, text):
                fake.measured.append(text)
                return FakeFont.measure(self, text)

        self.Canvas = Canvas
        self.font = type("fontmod", (), {"Font": Font,
                                         "nametofont": staticmethod(lambda name, root=None: FakeFont())})

    def Tk(self):
        if self.fail == "tk":
            raise RuntimeError("no display")
        return self

    def title(self, t):
        self.window_title = t

    def attributes(self, *a):
        self.attrs.append(a)

    def resizable(self, *a):
        pass

    def configure(self, **kw):
        self.root_opts = kw

    def geometry(self, g):
        self.geom = g

    def update_idletasks(self):
        pass

    def winfo_screenwidth(self):
        return 1920

    def winfo_screenheight(self):
        return 1080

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
        self.mainlooped = True
        if self.script:
            self.script(self)

    # helpers for scripts
    def key(self, char, keysym=None):
        self.binds["<Key>"](Ev(char=char, keysym=keysym or char))

    def tick(self):
        ms, fn = [c for c in self.after_calls if c[0] == dialog.TK_TICK_MS][-1]
        fn()

    def texts(self):
        return [kw.get("text") for kind, a, kw in self.items if kind == "text"]


def center(key, request=REQUEST):
    tk = FakeTk()
    m = dialog._tk_measure(tk.font, tk)
    w, h = av.natural_size(request, measure=m)
    for it in av.scene(request, "light", (w, h), measure=m):
        if it["kind"] == "button" and it["key"] == key:
            return it["x"] + it["w"] / 2, it["y"] + it["h"] / 2
    raise KeyError(key)


def click(key, release=None):
    def go(tk):
        x, y = center(key)
        tk.canvas_binds["<ButtonPress-1>"](Ev(x=x, y=y))
        rx, ry = center(release or key)
        tk.canvas_binds["<ButtonRelease-1>"](Ev(x=rx, y=ry))
    return go


@pytest.mark.parametrize("char,keysym,letter", [
    ("y", "y", "Y"), ("Y", "Y", "Y"), ("a", "a", "A"), ("n", "n", "N"), ("\x1b", "Escape", "N")])
def test_keys(char, keysym, letter):
    tk = FakeTk(lambda t: t.key(char, keysym))
    assert dialog.tk_view(REQUEST, 30, tkmod=tk) == letter
    assert tk.destroyed and tk.window_title == "browser-handler"


def test_escape_binding_and_close_are_n():
    assert dialog.tk_view(REQUEST, 30, tkmod=FakeTk(lambda t: t.binds["<Escape>"](Ev()))) == "N"
    assert dialog.tk_view(REQUEST, 30, tkmod=FakeTk(lambda t: t.binds["WM_DELETE_WINDOW"]())) == "N"


def test_enter_and_other_keys_do_nothing():
    def script(t):
        t.key("\r", "Return")
        t.key("x")
        assert not t.destroyed
        assert "<Return>" not in t.binds

    assert dialog.tk_view(REQUEST, 30, tkmod=FakeTk(script)) == "N"


def test_a_without_always_does_nothing():
    req = dict(REQUEST, always=None)

    def script(t):
        t.key("a")
        assert not t.destroyed

    assert dialog.tk_view(req, 30, tkmod=FakeTk(script)) == "N"


@pytest.mark.parametrize("key", ["N", "Y", "A"])
def test_click_on_buttons(key):
    assert dialog.tk_view(REQUEST, 30, tkmod=FakeTk(click(key))) == key


def test_press_and_release_on_different_buttons_does_nothing():
    def script(t):
        click("N", release="Y")(t)
        assert not t.destroyed

    assert dialog.tk_view(REQUEST, 30, tkmod=FakeTk(script)) == "N"


def test_countdown_redraws_and_timeout_is_n():
    now = [100.0]

    def script(t):
        assert any(s.startswith("Auto-deny in 0:30") for s in t.texts())
        now[0] += 10
        draws = t.draws
        t.tick()
        assert t.draws > draws and any(s.startswith("Auto-deny in 0:20") for s in t.texts())
        assert not t.destroyed
        now[0] += 21
        t.tick()
        assert t.destroyed

    tk = FakeTk(script)
    assert dialog.tk_view(REQUEST, 30, tkmod=tk, clock=lambda: now[0]) == "N"


def test_hard_deadline_is_scheduled():
    tk = FakeTk(lambda t: [fn() for ms, fn in t.after_calls if ms == 30000])
    assert dialog.tk_view(REQUEST, 30, tkmod=tk) == "N"


def test_window_is_topmost_titled_and_sized():
    tk = FakeTk(lambda t: t.key("n"))
    dialog.tk_view(REQUEST, 30, tkmod=tk, theme="dark")
    assert ("-topmost", True) in tk.attrs
    assert tk.size == av.natural_size(REQUEST, measure=dialog._tk_measure(tk.font, tk))
    assert tk.root_opts["bg"] == av.THEMES["dark"]["bg"]


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_draws_every_item_kind(theme):
    tk = FakeTk(lambda t: t.key("n"))
    dialog.tk_view(REQUEST, 30, tkmod=tk, theme=theme)
    kinds = {k for k, a, kw in tk.items}
    assert {"rectangle", "polygon", "oval", "text"} <= kinds
    fills = {kw.get("fill") for k, a, kw in tk.items}
    assert av.THEMES[theme]["bg"] in fills and "#8e4ec6" in fills
    assert "my-session" in tk.texts() and "Page.navigate" in tk.texts()
    fonts = [kw["font"] for k, a, kw in tk.items if k == "text"]
    assert all(isinstance(f, tuple) and f[1] < 0 for f in fonts)  # pixel sizes, like the scene


def test_measure_uses_real_font_metrics():
    tk = FakeTk()
    assert dialog._tk_measure(tk.font, tk)("hello", 12, False, "sans") == 35
    assert tk.measured == ["hello"]


class FakeSource:
    def __init__(self):
        self.started = self.stopped = 0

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
    assert dialog.tk_view(REQUEST, 30, tkmod=FakeTk(click("Y")), guard=g) == "injected"
    assert g.source.started == 1 and g.source.stopped == 1


def test_guard_real_click_passes_and_n_never_blocked():
    assert dialog.tk_view(REQUEST, 30, tkmod=FakeTk(click("A")), guard=FakeGuard(True)) == "A"
    assert dialog.tk_view(REQUEST, 30, tkmod=FakeTk(click("N")), guard=FakeGuard(False)) == "N"


def test_guard_key_without_real_event_is_injected(monkeypatch):
    monkeypatch.setattr(dialog, "KEY_WAIT", (0, 1))
    assert dialog.tk_view(REQUEST, 30, tkmod=FakeTk(lambda t: t.key("y")), guard=FakeGuard(True)) == "injected"


@pytest.mark.parametrize("fail", ["tk", "canvas"])
def test_construction_failure_is_raised_as_build_error(fail):
    tk = FakeTk(fail=fail)
    g = FakeGuard(True)
    with pytest.raises(dialog.BuildFailed):
        dialog.tk_view(REQUEST, 30, tkmod=tk, guard=g)
    assert not tk.mainlooped and g.source.started == 0
    if fail == "canvas":
        assert tk.destroyed


# --- ask_guarded wiring ---

def test_linux_guarded_uses_the_refined_window_with_theme(monkeypatch):
    seen = {}
    monkeypatch.setenv("BROWSER_HANDLER_APPEARANCE", "dark")
    monkeypatch.setattr(dialog, "tk_view", lambda req, secs, tkmod=None, guard=None, theme=None, **kw:
                        seen.update(req=req, secs=secs, theme=theme, guard=guard) or "Y")
    monkeypatch.setattr(dialog, "tk", lambda *a, **kw: pytest.fail("plain tk used"))
    g = FakeGuard(True)
    ans = dialog.ask_guarded("h", "b", 25, platform="linux", tkmod=FakeTk(), request=REQUEST,
                             make_guard=lambda backend: g)
    assert ans == ("Y", True)
    assert seen == {"req": REQUEST, "secs": 25, "theme": "dark", "guard": g}


@pytest.mark.parametrize("platform", ["linux", "win32"])
def test_build_failure_falls_back_to_plain_tk(monkeypatch, platform):
    def broken(*a, **kw):
        raise dialog.BuildFailed("x")

    monkeypatch.setattr(dialog, "tk_view", broken)
    monkeypatch.setattr(dialog, "tk", lambda head, body, secs, tkmod=None, buttons=None, guard=None: "A")
    ans, _ = dialog.ask_guarded("h", "b", 25, platform=platform, tkmod=FakeTk(), request=REQUEST,
                                make_guard=lambda backend: FakeGuard(True))
    assert ans == "A"


def test_windows_two_labels_hide_always(monkeypatch):
    seen = {}
    monkeypatch.setattr(dialog, "tk_view", lambda req, secs, **kw: seen.update(req=req) or "N")
    dialog.ask_guarded("h", "b", 25, platform="win32", tkmod=FakeTk(), request=REQUEST,
                       buttons=("N — Deny", "Y — Only this time"), make_guard=lambda backend: None)
    assert seen["req"]["always"] is None


def test_linux_without_guard_keeps_text_backends_first(monkeypatch):
    calls = []
    monkeypatch.setattr(dialog, "tk_view", lambda *a, **kw: pytest.fail("refined window before zenity"))
    monkeypatch.setattr(dialog, "zenity", lambda head, body, secs, run=None, buttons=None:
                        calls.append((head, body)) or "Y")
    ans = dialog.ask_guarded("h", "b", 25, platform="linux", which=lambda n: "/usr/bin/zenity", tkmod=FakeTk(),
                             request=REQUEST, make_guard=lambda backend: None)
    assert ans == ("Y", False) and calls == [("h", "b")]


def test_linux_last_resort_tk_draws_the_request(monkeypatch):
    monkeypatch.setattr(dialog, "tk_view", lambda req, secs, **kw: "Y")
    ans = dialog.ask_guarded("h", "b", 25, platform="linux", which=lambda n: None, tkmod=FakeTk(),
                             request=REQUEST, make_guard=lambda backend: None)
    assert ans == ("Y", False)
