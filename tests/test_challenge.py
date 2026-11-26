import random
import types
from unittest import mock

import pytest

from browser_handler.osl import approval_view as av
from browser_handler.osl import challenge as ch


@pytest.fixture(autouse=True)
def _fixed_appearance(monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_APPEARANCE", "light")


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t


class Guard:
    def __init__(self, ok=True):
        self.ok, self.events = ok, []

    def accept_click(self, event):
        self.events.append(event)
        return self.ok


class Ev:
    def __init__(self, x=0, y=0):
        self.x, self.y = x, y


def make_flow(seed=1, guard=None, secs=60, zones=None):
    clock = Clock()
    f = ch.Flow(rng=random.Random(seed), clock=clock, secs=secs, guard=guard, zones=zones)
    return f, clock


def drag_to(f, pos, ev=None):
    f.press(ch.knob_x(ch.START), ch.TRACK_Y)
    f.drag(ch.knob_x(pos))
    return f.release(ev)


def play_bars(f):
    for z in list(f.zones):
        assert drag_to(f, z) is None


def start_final(seed=1, guard=None):
    f, clock = make_flow(seed, guard)
    play_bars(f)
    assert f.step == 3
    return f, clock


# --- zones and positions ---

def test_bar_has_nine_positions_and_starts_at_the_center():
    assert ch.POSITIONS == 9 and ch.START == 4
    assert ch.knob_x(ch.START) == ch.W / 2
    f, _ = make_flow()
    assert f.knob == ch.knob_x(ch.START)


def test_zones_three_in_range_never_on_the_start_and_cover_all_eight_others():
    seen = set()
    for seed in range(400):
        z = ch.pick_zones(random.Random(seed))
        assert len(z) == 3 and all(0 <= p < 9 and p != ch.START for p in z)
        seen.update(z)
    assert seen == set(range(9)) - {ch.START}


def test_position_geometry_roundtrip_and_clamp():
    for p in range(9):
        assert ch.position_at(ch.knob_x(p)) == p
    assert ch.position_at(-100) == 0 and ch.position_at(10_000) == 8


def test_zones_random_not_fixed():
    assert len({tuple(ch.pick_zones(random.Random(s))) for s in range(30)}) > 5


# --- bar rounds ---

def test_release_in_zone_advances_and_springs_back():
    f, _ = make_flow()
    z = f.zones[0]
    f.press(ch.knob_x(ch.START), ch.TRACK_Y)
    f.drag(ch.knob_x(z))
    assert f.knob == ch.knob_x(z)
    assert f.release() is None
    assert f.step == 1 and f.knob == ch.knob_x(ch.START)


def test_release_outside_zone_is_wrong_and_springs_back_to_center():
    f, _ = make_flow()
    bad = (f.zones[0] + 3) % 9
    assert drag_to(f, bad) == "wrong"
    assert f.knob == ch.knob_x(ch.START)


def test_release_at_the_start_is_wrong():
    f, _ = make_flow()
    assert drag_to(f, ch.START) == "wrong"


def test_release_without_grabbing_knob_does_nothing():
    f, _ = make_flow()
    f.press(ch.knob_x(6), ch.TRACK_Y + 100)  # far from the knob
    f.drag(ch.knob_x(6))
    assert f.release() is None and f.step == 0 and f.knob == ch.knob_x(ch.START)


def test_drag_clamped_to_track():
    f, _ = make_flow()
    f.press(ch.knob_x(ch.START), ch.TRACK_Y)
    f.drag(10_000)
    assert f.knob == ch.knob_x(8)
    f.drag(-10_000)
    assert f.knob == ch.knob_x(0)


def test_guard_rejection_on_bar_release_is_injected():
    g = Guard(False)
    f, _ = make_flow(guard=g)
    ev = Ev()
    assert drag_to(f, f.zones[0], ev) == "injected"
    assert g.events == [ev]


def test_three_good_rounds_reach_final():
    f, _ = make_flow()
    play_bars(f)
    assert f.step == 3 and f.field is not None


# --- OK schedule ---

def test_schedule_period_and_visibility():
    s = ch.OkSchedule(random.Random(3))
    starts = s.starts_until(60)
    gaps = [b - a for a, b in zip(starts, starts[1:])]
    assert gaps and all(2.2 <= g <= 3.0 for g in gaps)
    a = starts[0]
    assert not s.visible(a - 0.01) and s.visible(a) and s.visible(a + 0.19) and not s.visible(a + 0.21)


def test_schedule_flash_rate_below_three_per_second():
    s = ch.OkSchedule(random.Random(9))
    starts = s.starts_until(100)
    assert min(b - a for a, b in zip(starts, starts[1:])) >= 2.2


def test_schedule_phase_differs_by_seed():
    assert len({ch.OkSchedule(random.Random(s)).starts_until(5)[0] for s in range(10)}) > 3


# --- field physics ---

def test_balls_stay_inside_box_over_time():
    fl = ch.Field(random.Random(5), 0.0)
    t = 0.0
    for _ in range(2000):
        t += 1 / 60
        fl.step(t)
        for b in fl.balls:
            assert 0 <= b.x <= ch.BOX_W - ch.BTN_W and 0 <= b.y <= ch.BOX_H - ch.BTN_H


def test_border_bounce_reverses_and_randomizes_angle():
    angles = set()
    for seed in range(8):
        fl = ch.Field(random.Random(seed), 0.0)
        b = fl.balls[0]
        b.x, b.y, b.angle, b.speed = 0.5, 100.0, 3.14159, 200.0  # moving left into the wall
        b.next_change = 99
        for o in fl.balls[1:]:
            o.x, o.y, o.speed, o.next_change = ch.BOX_W - ch.BTN_W, 0.0, 0.0, 99
        fl.step(0.05)
        assert b.dx() >= 0
        angles.add(round(b.angle, 3))
    assert len(angles) > 3


def test_collision_separates_and_flips_direction():
    fl = ch.Field(random.Random(1), 0.0)
    a, b, c = fl.balls
    for o in fl.balls:
        o.speed, o.next_change = 100.0, 99
    a.x, a.y, a.angle = 100.0, 50.0, 0.0
    b.x, b.y, b.angle = 100 + ch.BTN_W - 10, 50.0, 3.14159
    c.x, c.y, c.angle = 10.0, 190.0, 0.0
    fl.step(0.001)
    assert a.dx() <= 0 < b.dx()
    assert not ch.overlap(a, b)


def test_speed_changes_every_04_to_1_seconds_and_stays_bounded():
    fl = ch.Field(random.Random(2), 0.0)
    b = fl.balls[0]
    seen_changes, last = [], b.next_change
    assert 0.4 <= last <= 1.0
    t = 0.0
    speeds = set()
    for _ in range(1200):
        t += 1 / 60
        fl.step(t)
        speeds.add(round(b.speed, -1))
        assert ch.SPEED_MIN <= b.speed <= ch.SPEED_MAX
        if b.next_change != last:
            seen_changes.append(b.next_change - last)
            last = b.next_change
    assert seen_changes and all(0.4 - 1e-9 <= d <= 1.02 for d in seen_changes)
    assert len(speeds) > 3


# --- final step ---

def real_button(f):
    return f.field.balls[f.real]


def click_ball(f, i, ev=None):
    b = f.field.balls[i]
    return f.click(b.x + ch.BTN_W / 2 + ch.BOX_X, b.y + ch.BTN_H / 2 + ch.BOX_Y, ev)


def test_only_real_button_ever_has_text():
    f, clock = start_final()
    seen = set()
    for _ in range(600):
        clock.t += 1 / 30
        f.tick(clock())
        texts = [it for it in f.scene() if it[0] == "text" and it[3] == ch.T("ok")]
        seen.add(len(texts))
        assert len(texts) <= 1
    assert seen == {0, 1}


def test_click_real_button_is_ok_at_any_moment_of_the_final_step():
    f, clock = start_final()
    a = f.schedule.starts_until(20)[0]
    offsets = [0.0, a - 0.05, a, a + 0.1, a + 0.21, a + 0.9, a + 1.5, a + 2.0, ch.FINAL_SECS - 0.05]
    for off in offsets:
        g, clock = start_final()
        clock.t = g.final_t0 + off
        g.field.step(clock.t)
        assert click_ball(g, g.real) == "ok", off


def test_click_decoy_is_wrong_even_while_ok_is_showing():
    f, clock = start_final()
    a = f.schedule.starts_until(20)[0]
    clock.t = f.final_t0 + a + 0.1
    f.field.step(clock.t)
    decoy = (f.real + 1) % 3
    assert click_ball(f, decoy) == "wrong"


def test_click_decoy_is_wrong_at_any_moment():
    for off in (0.0, 1.5, 4.0):
        f, clock = start_final()
        clock.t = f.final_t0 + off
        f.field.step(clock.t)
        assert click_ball(f, (f.real + 2) % 3) == "wrong"


def test_ok_grace_is_gone():
    assert not hasattr(ch, "OK_GRACE") and not hasattr(ch.OkSchedule, "valid")


def test_click_on_empty_box_is_ignored():
    f, _ = start_final()
    for b in f.field.balls:
        b.x, b.y = 0.0, 0.0
    assert f.click(ch.BOX_X + ch.BOX_W - 2, ch.BOX_Y + ch.BOX_H - 2) is None


def test_guard_on_final_click_is_injected():
    g = Guard(True)
    f, clock = start_final(guard=g)
    g.ok = False
    ev = Ev()
    assert click_ball(f, f.real, ev) == "injected"
    assert g.events[-1] is ev


def test_final_times_out_after_8_seconds():
    f, clock = start_final()
    clock.t = f.final_t0 + ch.FINAL_SECS - 0.01
    assert f.tick(clock()) is None
    clock.t = f.final_t0 + ch.FINAL_SECS
    assert f.tick(clock()) == "timeout"


def test_overall_deadline_caps_the_final_step():
    f, clock = make_flow(secs=5)
    play_bars(f)
    clock.t = 5.0
    assert f.tick(clock()) == "timeout"


def test_bars_time_out_at_overall_secs():
    f, clock = make_flow(secs=5)
    clock.t = 5.0
    assert f.tick(clock()) == "timeout"


def test_blind_guess_probability_is_one_in_1536():
    assert ch.GUESS_ODDS == 8 * 8 * 8 * 3 == 1536


# --- result screen ---

def test_result_screen_holds_each_verdict_before_returning_it():
    for verdict, secs, word in (("wrong", 1.5, "Not confirmed"), ("injected", 1.5, "Not confirmed"),
                                ("timeout", 1.5, "Not confirmed"), ("ok", 0.7, "Confirmed")):
        f, clock = make_flow()
        assert f.conclude(verdict) is None
        texts = [it[3] for it in f.scene() if it[0] == "text"]
        assert word in texts
        clock.t += secs - 0.01
        assert f.tick(clock()) is None
        clock.t += 0.02
        assert f.tick(clock()) == verdict


def test_result_screen_gives_a_plain_reason():
    for verdict in ("wrong", "injected", "timeout"):
        f, _ = make_flow()
        f.conclude(verdict)
        assert len([it for it in f.scene() if it[0] == "text"]) >= 2
    f, _ = make_flow()
    f.conclude("ok")
    assert ch.T("confirmed") in [it[3] for it in f.scene() if it[0] == "text"]


def test_cancel_closes_without_a_result_screen():
    f, _ = make_flow()
    assert f.conclude("cancel") == "cancel"


def test_input_is_ignored_during_the_result_screen():
    f, clock = start_final()
    f.conclude("wrong")
    assert click_ball(f, f.real) is None
    f2, _ = make_flow()
    f2.conclude("wrong")
    assert f2.press(ch.knob_x(ch.START), ch.TRACK_Y) is None and not f2.dragging


def test_deadline_does_not_replace_a_pending_result():
    f, clock = make_flow(secs=5)
    f.conclude("ok")
    clock.t = 100.0
    assert f.tick(clock()) == "ok"


# --- scene (display list) ---

def test_scene_bar_has_no_text_labels_and_a_solid_gray_target_below_the_knob():
    f, _ = make_flow()
    sc = f.scene()
    assert not [i for i in sc if i[0] == "text" and i[3] in ("0", "YES", "target")]
    kinds = [i[0] for i in sc]
    target = next(i for i, it in enumerate(sc) if it[0] == "oval" and it[5] == "target")
    knob = next(i for i, it in enumerate(sc) if it[0] == "oval" and it[5] == "knob")
    assert target < knob
    assert "tick" not in kinds  # no graduation marks on the bar
    assert all(it[-1] == "knob_border" for it in sc if it[0] == "ring")  # no green target ring any more
    _, cx, cy, r, color, _tag = sc[target]
    assert cx == ch.knob_x(f.zones[0]) and cy == ch.TRACK_Y and r == ch.TARGET_R > ch.KNOB_R == 22
    assert sc[knob][1] == ch.knob_x(ch.START)


def test_target_moves_each_round():
    f, _ = make_flow(zones=[1, 7, 2])
    target = lambda: next(it for it in f.scene() if it[0] == "oval" and it[5] == "target")[1]
    assert target() == ch.knob_x(1)
    drag_to(f, 1)
    assert target() == ch.knob_x(7)


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_target_is_a_theme_gray_distinct_from_panel_track_and_knob(theme):
    t = av.THEMES[theme]
    for color in [None] + list(av.PALETTE.values()):
        f = ch.Flow(rng=random.Random(1), clock=Clock(), theme=theme, color=color)
        sc = f.scene()
        target = _by_tag(sc, "target")[0][4]
        assert target == t["track"]  # same gray as the track
        assert target not in (t["panel"], t["bg"])
        knob = _by_tag(sc, "knob")[0][4]
        assert knob != target
        assert not _by_tag(sc, "knob_border")
        if color is None:
            # gray session: two clearly different grays, no border
            assert knob == ch.GRAY_KNOB[theme]


def test_scene_progress_dots_use_the_session_color():
    f = ch.Flow(rng=random.Random(1), clock=Clock(), theme="light", color=av.PALETTE["purple"])
    dots = lambda: [it[4] for it in f.scene() if it[0] == "oval" and it[5] == "dot"]
    purple, pending = av.PALETTE["purple"], av.THEMES["light"]["chip"]
    assert dots() == [purple, pending, pending]
    drag_to(f, f.zones[0])
    assert dots() == [purple, purple, pending]


def test_scene_time_bar_session_color_then_orange_under_25_percent():
    f = ch.Flow(rng=random.Random(1), clock=Clock(), theme="dark", color=av.PALETTE["pink"])
    clock = f.clock
    play_bars(f)
    bar = lambda: next(it for it in f.scene() if it[0] == "rrect" and it[7] == "timebar")
    clock.t = f.final_t0 + 1
    f.tick(clock())
    assert bar()[6] == av.PALETTE["pink"]
    clock.t = f.final_t0 + ch.FINAL_SECS * 0.8
    f.tick(clock())
    assert bar()[6] == ch.ORANGE


def test_texts():
    assert ch.T("title_bar") == "Drag the circle to the gray circle"
    assert ch.T("title_final") == "Click the button that says OK"
    assert ch.T("window") == "Confirm it is you"
    assert ch.T("footer") == "The circle returns to the center when you let go"
    assert ch.GREEN == "#30d158"


def _by_tag(sc, tag):
    return [it for it in sc if it[-1] == tag or (it[0] == "rrect" and it[7] == tag)]


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_scene_uses_the_approval_dialog_theme_tokens(theme):
    t = av.THEMES[theme]
    f = ch.Flow(rng=random.Random(1), clock=Clock(), theme=theme)
    sc = f.scene()
    assert sc[0][0] == "rrect" and sc[0][7] == "bg" and sc[0][6] == t["bg"] and sc[0][3:5] == (ch.W, ch.H)
    assert _by_tag(sc, "panel")[0][6] == t["panel"]
    assert _by_tag(sc, "track")[0][6] == t["track"]
    texts = {it[3]: it[6] for it in sc if it[0] == "text"}
    assert texts[ch.T("title_bar")] == t["text"] and texts[ch.T("step", n=1)] == t["muted"]
    assert texts[ch.T("footer")] == t["muted"]


def test_unknown_theme_is_light():
    assert ch.Flow(rng=random.Random(1), clock=Clock(), theme="sepia").scene()[0][6] == av.THEMES["light"]["bg"]


def test_scene_strip_dot_name_and_knob_in_the_session_color():
    blue = av.PALETTE["blue"]
    f = ch.Flow(rng=random.Random(1), clock=Clock(), theme="dark", session="api-refactor", color=blue)
    sc = f.scene()
    strip = _by_tag(sc, "strip")[0]
    assert strip[1:6] == (0, 0, ch.W, ch.STRIP, 0) and strip[6] == blue and ch.STRIP == 6
    dot = _by_tag(sc, "session_dot")[0]
    assert dot[4] == blue and dot[3] == av.DOT_R
    name = _by_tag(sc, "session")[0]
    assert name[3] == "api-refactor" and name[5] is True and name[6] == av.THEMES["dark"]["text"]
    assert name[2] == dot[2]  # same row
    assert _by_tag(sc, "knob")[0][4] == blue


def test_scene_without_session_is_gray_and_nameless():
    f = ch.Flow(rng=random.Random(1), clock=Clock(), theme="light")
    sc = f.scene()
    assert _by_tag(sc, "strip")[0][6] == av.NO_COLOR
    assert _by_tag(sc, "session_dot")[0][4] == av.NO_COLOR
    assert _by_tag(sc, "knob")[0][4] == ch.GRAY_KNOB["light"]
    assert not _by_tag(sc, "session")


def test_scene_rejects_a_color_outside_the_palette():
    f = ch.Flow(rng=random.Random(1), clock=Clock(), session="s", color="#123456")
    assert _by_tag(f.scene(), "strip")[0][6] == av.NO_COLOR


def test_long_session_name_is_clipped():
    f = ch.Flow(rng=random.Random(1), clock=Clock(), session="x" * 300, color=av.PALETTE["red"])
    name = _by_tag(f.scene(), "session")[0][3]
    assert name.endswith(av.ELLIPSIS) and ch.NAME_X + av.measure(name, 12, True) <= ch.W - ch.MARGIN


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_final_buttons_are_identical_and_styled_like_the_dialog_buttons(theme):
    t = av.THEMES[theme]
    f = ch.Flow(rng=random.Random(1), clock=Clock(), theme=theme, color=av.PALETTE["red"])
    play_bars(f)
    sc = f.scene()
    borders, fills = _by_tag(sc, "button_border"), _by_tag(sc, "button")
    assert len(borders) == len(fills) == 3
    assert {(it[3], it[4], it[5], it[6]) for it in borders} == {(ch.BTN_W, ch.BTN_H, ch.BTN_R, t["button_border"])}
    assert {(it[3], it[4], it[6]) for it in fills} == {(ch.BTN_W - 2, ch.BTN_H - 2, t["bg"])}
    assert _by_tag(sc, "box")[0][6] == t["panel"]
    assert _by_tag(sc, "timetrack")[0][6] == t["track"]


def test_ok_text_uses_the_theme_text_color():
    f = ch.Flow(rng=random.Random(1), clock=Clock(), theme="light")
    play_bars(f)
    for k in range(400):
        f.clock.t = f.final_t0 + k * 0.02
        f.tick(f.clock())
        ok = [it for it in f.scene() if it[0] == "text" and it[3] == ch.T("ok")]
        if ok:
            assert ok[0][6] == av.THEMES["light"]["text"]
            return
    pytest.fail("OK never shown")


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_result_screen_follows_the_theme(theme):
    for verdict in ("ok", "wrong"):
        f = ch.Flow(rng=random.Random(1), clock=Clock(), theme=theme, color=av.PALETTE["blue"])
        f.conclude(verdict)
        sc = f.scene()
        assert sc[0][6] == av.THEMES[theme]["bg"] and _by_tag(sc, "strip")[0][6] == av.PALETTE["blue"]
        assert _by_tag(sc, "panel")[0][6] == av.THEMES[theme]["panel"]
        assert _by_tag(sc, "badge")[0][4] == (ch.GREEN if verdict == "ok" else ch.ORANGE)


def test_notice_uses_the_theme_orange_tone():
    for theme in ("light", "dark"):
        f = ch.Flow(rng=random.Random(1), clock=Clock(), theme=theme, notice="Careful")
        assert next(it for it in f.scene() if it[0] == "text" and it[3] == "Careful")[6] == \
            av.THEMES[theme]["level_fg"]


def test_scene_stays_inside_the_window():
    f = ch.Flow(rng=random.Random(1), clock=Clock(), session="s", notice="Careful")
    play_bars(f)
    for it in f.scene():
        if it[0] == "rrect":
            assert it[1] >= 0 and it[2] >= 0 and it[1] + it[3] <= ch.W + 1e-6 and it[2] + it[4] <= ch.H + 1e-6
    notice = next(it for it in f.scene() if it[0] == "text" and it[3] == "Careful")
    assert notice[2] < ch.BOX_Y


def test_notice_text_replaces_or_drops_code():
    assert ch.notice_text("Careful {code}!") == "Careful !"
    assert ch.notice_text("Careful") == "Careful"


# --- tkinter layer ---

class FakeCanvas:
    def __init__(self, parent=None, width=0, height=0, bg=None, **kw):
        self.width, self.height, self.bg = width, height, bg
        self.items = []
        self.binds = {}

    def pack(self, *a, **kw):
        pass

    def bind(self, seq, fn):
        self.binds[seq] = fn

    def delete(self, *a):
        self.items = []

    def _add(self, kind, a, kw):
        self.items.append((kind, a, kw))
        return len(self.items)

    def create_rectangle(self, *a, **kw):
        return self._add("rectangle", a, kw)

    def create_arc(self, *a, **kw):
        return self._add("arc", a, kw)

    def create_oval(self, *a, **kw):
        return self._add("oval", a, kw)

    def create_line(self, *a, **kw):
        return self._add("line", a, kw)

    def create_text(self, *a, **kw):
        return self._add("text", a, kw)


class FakeTk:
    TkVersion = 8.6

    def __init__(self, script=None):
        self.script = script
        self.destroyed = False
        self.binds = {}
        self.after_calls = []
        self.canvases = []
        self.labels = []
        self.buttons = {}
        fake = self

        class Widget:
            def __init__(self, parent=None, text=None, command=None, **kw):
                self.text = text
                fake.labels.append(self)
                if command is not None:
                    fake.buttons[text] = command

            def pack(self, *a, **kw):
                pass

            def bind(self, *a):
                pass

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
        self.window_title = t

    def attributes(self, *a):
        pass

    def resizable(self, *a):
        pass

    def configure(self, **kw):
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

    def stage(self):
        return self.canvases[0]

    def texts(self):
        return [w.text for w in self.labels if w.text]


def run(script, clock=None, **kw):
    tk = FakeTk(script)
    kw.setdefault("platform", "linux")
    clock = clock or Clock()
    r = ch.ask("Allow always?", "Page.navigate on x", 30, tkmod=tk, clock=clock, rng=random.Random(4), **kw)
    return r, tk


def frame(tk, clock, dt=1 / 30):
    clock.t += dt
    ms, fn = tk.after_calls.pop()
    fn()


def test_tk_drag_flow_and_timeout():
    clock = Clock()

    def script(tk):
        st = tk.stage()
        zones = ch.pick_zones(random.Random(4))
        for z in zones:
            st.binds["<ButtonPress-1>"](Ev(ch.knob_x(ch.START), ch.TRACK_Y))
            st.binds["<B1-Motion>"](Ev(ch.knob_x(z), ch.TRACK_Y))
            st.binds["<ButtonRelease-1>"](Ev(ch.knob_x(z), ch.TRACK_Y))
            frame(tk, clock)
        clock.t += 100
        frame(tk, clock, 0)
        assert not tk.destroyed
        frame(tk, clock, 2)

    r, tk = run(script, clock)
    assert r == "timeout" and tk.destroyed
    assert tk.window_title == "Confirm it is you"


def test_tk_wrong_release():
    def script(tk):
        st = tk.stage()
        zone = ch.pick_zones(random.Random(4))[0]
        bad = (zone + 4) % 9
        st.binds["<ButtonPress-1>"](Ev(ch.knob_x(ch.START), ch.TRACK_Y))
        st.binds["<B1-Motion>"](Ev(ch.knob_x(bad), ch.TRACK_Y))
        st.binds["<ButtonRelease-1>"](Ev(ch.knob_x(bad), ch.TRACK_Y))
        assert not tk.destroyed
        assert any("Not confirmed" in str(kw.get("text")) for _, _, kw in (frame(tk, clock) or tk.stage().items))
        frame(tk, clock, 2)

    clock = Clock()
    assert run(script, clock)[0] == "wrong"


def test_tk_guard_rejection_is_injected():
    g = Guard(False)

    def script(tk):
        st = tk.stage()
        z = ch.pick_zones(random.Random(4))[0]
        st.binds["<ButtonPress-1>"](Ev(ch.knob_x(ch.START), ch.TRACK_Y))
        st.binds["<B1-Motion>"](Ev(ch.knob_x(z), ch.TRACK_Y))
        st.binds["<ButtonRelease-1>"](Ev(ch.knob_x(z), ch.TRACK_Y))
        frame(tk, clock, 2)

    clock = Clock()
    assert run(script, clock, guard=g)[0] == "injected"
    assert len(g.events) == 1


def test_tk_draws_with_arcs_no_outline():
    def script(tk):
        items = tk.stage().items
        assert any(k == "arc" for k, _, _ in items)
        assert all(kw.get("outline", "") in ("", None) or k == "oval" for k, _, kw in items)
        tk.buttons["Cancel"]()

    run(script)


def test_tk_cancel_escape_and_close():
    assert run(lambda tk: tk.buttons["Cancel"]())[0] == "cancel"
    assert run(lambda tk: tk.binds["<Escape>"](None))[0] == "cancel"
    assert run(lambda tk: tk.binds["WM_DELETE_WINDOW"]())[0] == "cancel"


def test_tk_notice_is_shown_and_same_flow():
    def script(tk):
        assert any("Careful" in str(kw.get("text")) for _, _, kw in tk.stage().items)
        tk.buttons["Cancel"]()

    run(script, notice="Careful {code}")


def test_tk_that_cannot_draw_is_cancel():
    class Old(FakeTk):
        TkVersion = 8.5

    tk = Old(lambda t: pytest.fail("window opened"))
    assert not ch.can_draw(Old(), "darwin") and ch.can_draw(Old(), "linux") and ch.can_draw(FakeTk(), "darwin")
    assert ch.tk("h", "d", 30, tkmod=Old(), platform="darwin", clock=Clock(), rng=random.Random(1)) == "cancel"


def test_no_tk_or_no_display_is_cancel():
    class Broken:
        def Tk(self):
            raise RuntimeError("no display")

    assert ch.ask("h", "d", 30, tkmod=Broken(), platform="linux") == "cancel"
    assert ch.ask("h", "d", 30, tkmod=Broken(), platform="win32") == "cancel"


def test_linux_never_uses_appkit(monkeypatch):
    monkeypatch.setattr(ch, "appkit", lambda *a, **k: pytest.fail("appkit on linux"))
    assert run(lambda tk: tk.buttons["Cancel"](), platform="linux")[0] == "cancel"


def test_tk_draws_the_theme_and_session(monkeypatch):
    def script(tk):
        items = tk.stage().items
        assert tk.stage().bg == av.THEMES["dark"]["bg"]
        assert any(k == "rectangle" and kw.get("fill") == av.PALETTE["green"] for k, _, kw in items)
        name = next(kw for k, _, kw in items if k == "text" and kw.get("text") == "api")
        assert name["font"][1] == -12 and "bold" in name["font"]
        tk.buttons["Cancel"]()

    assert run(script, theme="dark", session="api", color=av.PALETTE["green"])[0] == "cancel"


def test_ask_follows_the_os_appearance_when_no_theme_is_given(monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_APPEARANCE", "dark")

    def script(tk):
        assert tk.stage().bg == av.THEMES["dark"]["bg"]
        tk.buttons["Cancel"]()

    run(script)
    monkeypatch.setenv("BROWSER_HANDLER_APPEARANCE", "light")

    def script_light(tk):
        assert tk.stage().bg == av.THEMES["light"]["bg"]
        tk.buttons["Cancel"]()

    run(script_light)


def test_darwin_passes_theme_and_session_to_appkit(monkeypatch):
    seen = {}
    monkeypatch.setattr(ch, "appkit", lambda *a, **kw: seen.update(kw) or "cancel")
    ch.ask("h", "d", 30, platform="darwin", theme="dark", session="s", color=av.PALETTE["red"])
    assert (seen["theme"], seen["session"], seen["color"]) == ("dark", "s", av.PALETTE["red"])


def test_appkit_window_takes_the_theme_appearance():
    ak = fake_appkit(0)
    ch.appkit("h", "d", 30, ak=ak, theme="dark")
    ak.NSAppearance.appearanceNamed_.assert_called_with("NSAppearanceNameDarkAqua")
    ak = fake_appkit(0)
    ch.appkit("h", "d", 30, ak=ak, theme="light")
    ak.NSAppearance.appearanceNamed_.assert_called_with("NSAppearanceNameAqua")


def test_darwin_uses_appkit_and_failure_is_cancel(monkeypatch):
    seen = {}

    def fake(head, detail, secs, guard=None, notice=None, ak=None, **kw):
        seen.update(head=head)
        return "ok"

    monkeypatch.setattr(ch, "appkit", fake)
    assert ch.ask("h", "d", 30, platform="darwin") == "ok"
    assert seen == {"head": "h"}

    def boom(*a, **k):
        raise ImportError("no PyObjC")

    monkeypatch.setattr(ch, "appkit", boom)
    assert ch.ask("h", "d", 30, platform="darwin") == "cancel"


# --- AppKit layer with an injectable module ---

def fake_appkit(run_code):
    ns = types.SimpleNamespace()

    class NSObject:
        @classmethod
        def alloc(cls):
            return cls()

        def init(self):
            return self

    class NSView(NSObject):
        def initWithFrame_(self, frame):
            return self

    ns.NSObject, ns.NSView = NSObject, NSView
    for name in ("NSApplication", "NSEvent", "NSWindow", "NSColor", "NSBezierPath", "NSFont", "NSString",
                 "NSTimer", "NSRunLoop", "NSModalPanelRunLoopMode", "NSKeyDownMask", "NSTextField",
                 "NSAppearance"):
        setattr(ns, name, mock.MagicMock(name=name))
    ns.NSMakeRect = lambda *a: a
    ns.NSMakePoint = lambda *a: a
    app = ns.NSApplication.sharedApplication.return_value
    app.runModalForWindow_.side_effect = lambda w: run_code
    ns.app = app
    return ns


def test_appkit_result_mapping():
    # AppKit stop codes: 1 = flow verdict stored by the view, -1001 = abort (timeout), anything else = cancel
    assert ch.appkit("h", "d", 30, ak=fake_appkit(-1001)) == "timeout"
    assert ch.appkit("h", "d", 30, ak=fake_appkit(0)) == "cancel"


def test_target_larger_than_knob():
    sc = ch.Flow(rng=random.Random(1), clock=Clock(), theme="light", color=av.PALETTE["blue"]).scene()
    target = next(it for it in sc if it[0] == "oval" and it[5] == "target")
    knob = next(it for it in sc if it[0] == "oval" and it[5] == "knob")
    assert target[3] > knob[3]
