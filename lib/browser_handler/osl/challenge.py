"""Confirmation challenge. `ask(...)` returns "ok", "wrong", "cancel", "timeout" or "injected".

Three bar drags, then a moving-button final step (blind-guess odds 1/8 x 1/8 x 1/8 x 1/3 = 1 in 1536; it was
1 in 3000 with a 10-position bar starting at zero, the user chose the centered 9-position layout):

1. A knob sits at the center of a bar with 9 positions (4 on each side); the target is a solid gray circle on
   one of the 8 other positions, drawn anew each round and never on the start. The knob springs back to the
   center on release; releasing outside the target is "wrong".
2. Three identical buttons bounce and collide in a box. Only the real one ever prints text ("OK", 0.2 s every
   2.2-3.0 s, own phase) so the user can tell it apart; clicking it counts at any moment (no time window).
   Any other button is "wrong". 8 s total.

Before closing on ok, wrong, injected or timeout the window shows a result screen ("Confirmed" 0.7 s,
"Not confirmed" + reason 1.5 s); `Flow.conclude` starts it and `Flow.tick` returns the verdict afterwards.

The target and the OK text are drawn on a canvas, never as widget text. `guard.accept_click(event)` (see
inputguard) vetoes a release or final click without a real mouse event: "injected".

All drawing comes from `Flow.scene()` (a display list), so the logic is testable without a toolkit. The look
follows the approval dialog (osl.approval_view): its light/dark tokens, a 6 px strip and a header dot + name in
the color of the session that asked (gray and no name without one). The knob takes the session color (gray
sessions get a border so the knob never blends with the gray target).

- macOS: AppKit (custom NSView). Windows and Linux: tkinter Canvas. No GUI, or a Tk that cannot draw: "cancel".
"""
import math
import random
import secrets
import time
import types

from browser_handler.osl import approval_view as av
from browser_handler.osl import platform_key
from browser_handler.osl.appearance import appearance
from browser_handler.osl.dialog import _ns_font, _tk_families, _tk_font_spec, countdown_text

TEXTS = {
    "window": "Confirm it is you",
    "title_bar": "Drag the circle to the gray circle",
    "title_final": "Click the button that says OK",
    "step": "Step {n} of 4",
    "footer": "The circle returns to the center when you let go",
    "ok": "OK",
    "confirmed": "Confirmed",
    "denied": "Not confirmed",
    "reason_wrong": "That was not the right answer.",
    "reason_injected": "The input did not come from a real mouse click.",
    "reason_timeout": "Time ran out.",
    "cancel": "Cancel",
}


def T(key, **kw):
    return TEXTS[key].format(**kw) if kw else TEXTS[key]


GREEN, ORANGE = "#30d158", "#ff9f0a"

W, H = 520, 326
MARGIN, STRIP = 24, 6
HEADER_Y = STRIP + 20                     # center of the session dot + name row
NAME_X = MARGIN + 2 * av.DOT_R + 8
TITLE_Y, STEP_Y, NOTICE_Y = HEADER_Y + 30, HEADER_Y + 54, HEADER_Y + 72
BOX_X, BOX_Y, BOX_W, BOX_H = MARGIN, HEADER_Y + 84, 472, 170
BTN_W, BTN_H, BTN_R = 104, 56, 8
X0, X1 = 72, 448
POSITIONS, START = 9, 4                   # the knob starts at the center, 4 positions on each side
STEP = (X1 - X0) / (POSITIONS - 1)
TRACK_Y, TRACK_H = BOX_Y + 85, 10
KNOB_R, RING_W, DOT_R = 22, 2, 5
GRAY_KNOB = {"light": "#6e6e76", "dark": "#e5e5ea"}  # knob of a session without color
TARGET_R = KNOB_R * 1.08  # 8 % larger than the knob; the hit is still by position, not by radius
TARGET_GRAY = {"light": "#c2c2c8", "dark": "#8e8e93"}   # clearly apart from the track and the panel in each theme

FINAL_SECS, OK_SHOW = 8.0, 0.2
RESULT_SECS = {"ok": 0.7, "wrong": 1.5, "injected": 1.5, "timeout": 1.5}
PERIOD = (2.2, 3.0)
SPEED_MIN, SPEED_MAX, ACCEL = 90.0, 300.0, 250.0
CHANGE = (0.4, 1.0)
SUBSTEP = 1 / 60
GUESS_ODDS = (POSITIONS - 1) ** 3 * 3


def knob_x(pos):
    return X0 + STEP * pos


def position_at(x):
    return max(0, min(POSITIONS - 1, round((x - X0) / STEP)))


def pick_zones(rng):
    """One target per round, each drawn independently among the positions other than the start."""
    others = [p for p in range(POSITIONS) if p != START]
    return [rng.choice(others) for _ in range(3)]


def notice_text(notice, code=""):
    return notice.replace("{code}", code).strip() if "{code}" in notice else notice


# --- OK schedule ---

class OkSchedule:
    """When the real button shows OK, relative to the start of the final step."""

    def __init__(self, rng):
        self.rng = rng
        self.starts = [rng.uniform(0.3, PERIOD[1])]

    def starts_until(self, t):
        while self.starts[-1] <= t:
            self.starts.append(self.starts[-1] + self.rng.uniform(*PERIOD))
        return self.starts

    def _since(self, t):
        prev = [s for s in self.starts_until(t) if s <= t]
        return t - prev[-1] if prev else None

    def visible(self, t):
        d = self._since(t)
        return d is not None and d < OK_SHOW


# --- bouncing buttons ---

class Ball:
    def __init__(self, x, y, angle, speed, next_change):
        self.x, self.y, self.angle, self.speed, self.next_change = x, y, angle, speed, next_change
        self.rate = 0.0

    def dx(self):
        return math.cos(self.angle) * self.speed

    def dy(self):
        return math.sin(self.angle) * self.speed

    def set_velocity(self, vx, vy):
        self.angle = math.atan2(vy, vx)


def overlap(a, b):
    return abs(a.x - b.x) < BTN_W and abs(a.y - b.y) < BTN_H


class Field:
    def __init__(self, rng, t0):
        self.rng = rng
        self.last = t0
        slot = BOX_W / 3
        self.balls = [Ball(i * slot + rng.uniform(0, slot - BTN_W), rng.uniform(0, BOX_H - BTN_H),
                           rng.uniform(0, 2 * math.pi), rng.uniform(SPEED_MIN, SPEED_MAX),
                           t0 + rng.uniform(*CHANGE)) for i in range(3)]

    def step(self, now):
        while now - self.last > 1e-9:
            dt = min(SUBSTEP, now - self.last)
            self.last += dt
            self._advance(dt)

    def _retarget(self, b, t):
        mode = self.rng.choice(("accel", "decel", "fast"))
        b.rate = {"accel": ACCEL, "decel": -ACCEL, "fast": 0.0}[mode]
        if mode == "fast":
            b.speed = SPEED_MAX
        b.next_change = t + self.rng.uniform(*CHANGE)

    def _advance(self, dt):
        for b in self.balls:
            if self.last >= b.next_change:
                self._retarget(b, self.last)
            b.speed = max(SPEED_MIN, min(SPEED_MAX, b.speed + b.rate * dt))
            b.x += b.dx() * dt
            b.y += b.dy() * dt
            self._walls(b)
        for i, a in enumerate(self.balls):
            for b in self.balls[i + 1:]:
                if overlap(a, b):
                    self._collide(a, b)

    def _walls(self, b):
        u, m = self.rng.uniform, 0.2
        if b.x < 0:
            b.x, b.angle = 0.0, u(-math.pi / 2 + m, math.pi / 2 - m)
        elif b.x > BOX_W - BTN_W:
            b.x, b.angle = BOX_W - BTN_W, math.pi - u(-math.pi / 2 + m, math.pi / 2 - m)
        if b.y < 0:
            b.y, b.angle = 0.0, u(m, math.pi - m)
        elif b.y > BOX_H - BTN_H:
            b.y, b.angle = BOX_H - BTN_H, -u(m, math.pi - m)

    def _collide(self, a, b):
        ox, oy = BTN_W - abs(a.x - b.x), BTN_H - abs(a.y - b.y)
        for p in (a, b):
            p.vx, p.vy = p.dx(), p.dy()
        if ox < oy:
            lo, hi = (a, b) if a.x < b.x else (b, a)
            lo.x -= ox / 2 + 0.01
            hi.x += ox / 2 + 0.01
            lo.set_velocity(-abs(lo.vx), lo.vy)
            hi.set_velocity(abs(hi.vx), hi.vy)
        else:
            lo, hi = (a, b) if a.y < b.y else (b, a)
            lo.y -= oy / 2 + 0.01
            hi.y += oy / 2 + 0.01
            lo.set_velocity(lo.vx, -abs(lo.vy))
            hi.set_velocity(hi.vx, abs(hi.vy))
        for p in (a, b):
            p.x = max(0.0, min(BOX_W - BTN_W, p.x))
            p.y = max(0.0, min(BOX_H - BTN_H, p.y))


# --- flow ---

class Flow:
    """UI-independent state: bar rounds, final step, deadlines, verdict and the display list."""

    def __init__(self, rng=None, clock=time.monotonic, secs=60, guard=None, zones=None, notice=None,
                 theme="light", session=None, color=None):
        self.rng = rng or secrets.SystemRandom()
        self.clock, self.guard, self.notice = clock, guard, notice
        self.theme = theme = theme if theme in av.THEMES else "light"
        self.t = av.THEMES[theme]
        self.target = TARGET_GRAY[theme]
        self.session = session or ""
        self.color = av.session_color({"color": color})
        self.zones = list(zones) if zones else pick_zones(self.rng)
        self.step = 0
        self.knob = knob_x(START)
        self.dragging = False
        self.field = self.schedule = self.real = self.final_t0 = None
        self.result = self.result_until = None
        self.deadline = clock() + float(secs)

    # input
    def press(self, x, y):
        if self.result is None and self.step < 3 and math.hypot(x - self.knob, y - TRACK_Y) <= KNOB_R + 6:
            self.dragging = True

    def drag(self, x):
        if self.dragging and self.result is None:
            self.knob = max(knob_x(0), min(knob_x(POSITIONS - 1), x))

    def release(self, event=None):
        if not self.dragging or self.result is not None:
            return None
        self.dragging = False
        pos = position_at(self.knob)
        self.knob = knob_x(START)
        if self.guard is not None and not self.guard.accept_click(event):
            return "injected"
        if pos != self.zones[self.step]:
            return "wrong"
        self.step += 1
        if self.step == 3:
            self._start_final()
        return None

    def _start_final(self):
        self.final_t0 = self.clock()
        self.field = Field(self.rng, self.final_t0)
        self.schedule = OkSchedule(self.rng)
        self.real = self.rng.randrange(3)

    def click(self, x, y, event=None):
        if self.step != 3 or self.result is not None:
            return None
        hit = next((i for i, b in enumerate(self.field.balls)
                    if BOX_X + b.x <= x <= BOX_X + b.x + BTN_W and BOX_Y + b.y <= y <= BOX_Y + b.y + BTN_H), None)
        if hit is None:
            return None
        if self.guard is not None and not self.guard.accept_click(event):
            return "injected"
        if hit == self.real:
            return "ok"
        return "wrong"

    def conclude(self, verdict):
        """Start the result screen for a verdict (cancel closes at once); returns it once the screen is done."""
        if self.result is None:
            self.result = verdict
            self.result_until = self.clock() + RESULT_SECS.get(verdict, 0.0)
            self.dragging = False
        return self.result if self.clock() >= self.result_until else None

    # time
    def final_deadline(self):
        return min(self.final_t0 + FINAL_SECS, self.deadline)

    def tick(self, now):
        if self.result is not None:
            return self.result if now >= self.result_until else None
        if self.step == 3:
            self.field.step(now)
        end = self.final_deadline() if self.step == 3 else self.deadline
        return "timeout" if now >= end else None

    # drawing
    def _frame(self):
        """Background, strip and the session header, shared by every screen."""
        t, c = self.t, self.color
        sc = [("rrect", 0, 0, W, H, 0, t["bg"], "bg"),
              ("rrect", 0, 0, W, STRIP, 0, c, "strip"),
              ("oval", MARGIN + av.DOT_R, HEADER_Y, av.DOT_R, c, "session_dot")]
        if self.session:
            name = av.clip(self.session, W - MARGIN - NAME_X, 12, True)
            sc.append(("text", NAME_X, HEADER_Y, name, 12, True, t["text"], "w", "session"))
        return sc

    def scene(self):
        if self.result is not None:
            return self._result_scene()
        t, c = self.t, self.color
        final = self.step == 3
        sc = self._frame() + [
            ("text", MARGIN, TITLE_Y, T("title_final" if final else "title_bar"), 20, True, t["text"], "w"),
            ("text", MARGIN, STEP_Y, T("step", n=self.step + 1), 13, False, t["muted"], "w")]
        if self.notice:
            sc.append(("text", MARGIN, NOTICE_Y, notice_text(self.notice), 11, False, t["level_fg"], "w"))
        for i in range(3):
            sc.append(("oval", W - MARGIN - DOT_R - (2 - i) * 18, TITLE_Y, DOT_R, c if i <= self.step else t["chip"],
                       "dot"))
        if final:
            return sc + self._final_scene()
        sc.append(("rrect", BOX_X, BOX_Y, BOX_W, BOX_H, 8, t["panel"], "panel"))
        sc.append(("rrect", X0, TRACK_Y - TRACK_H / 2, X1 - X0, TRACK_H, TRACK_H / 2, t["track"], "track"))
        sc.append(("oval", knob_x(self.zones[self.step]), TRACK_Y, TARGET_R, self.target, "target"))
        # Gray session: the knob is a clearly different gray from the target, no border
        knob = GRAY_KNOB[self.theme] if c == av.NO_COLOR else c
        sc.append(("oval", self.knob, TRACK_Y, KNOB_R, knob, "knob"))
        sc.append(("text", W / 2, BOX_Y + BOX_H - 22, T("footer"), 12, False, t["muted"], "c"))
        return sc

    def _result_scene(self):
        t = self.t
        ok = self.result == "ok"
        sc = self._frame() + [
            ("rrect", BOX_X, BOX_Y, BOX_W, BOX_H, 8, t["panel"], "panel"),
            ("oval", W / 2, BOX_Y + 52, 26, GREEN if ok else ORANGE, "badge"),
            ("text", W / 2, BOX_Y + 100, T("confirmed" if ok else "denied"), 22, True, t["text"], "c")]
        if not ok:
            sc.append(("text", W / 2, BOX_Y + 132, T("reason_" + self.result), 13, False, t["muted"], "c"))
        return sc

    def _final_scene(self):
        t = self.t
        now = self.clock() - self.final_t0
        sc = [("rrect", BOX_X, BOX_Y, BOX_W, BOX_H, 8, t["panel"], "box")]
        for b in self.field.balls:
            # All three drawn the same, like the dialog's secondary buttons (border, then the fill inside it);
            # filled with the window background so they stand out from the box
            x, y = BOX_X + b.x, BOX_Y + b.y
            sc.append(("rrect", x, y, BTN_W, BTN_H, BTN_R, t["button_border"], "button_border"))
            sc.append(("rrect", x + 1, y + 1, BTN_W - 2, BTN_H - 2, BTN_R - 1, t["bg"], "button"))
        if self.schedule.visible(now):
            b = self.field.balls[self.real]
            sc.append(("text", BOX_X + b.x + BTN_W / 2, BOX_Y + b.y + BTN_H / 2, T("ok"), 22, True, t["text"], "c"))
        y = BOX_Y + BOX_H + 14
        left = max(0.0, self.final_deadline() - self.clock())
        frac = left / FINAL_SECS
        sc.append(("rrect", BOX_X, y, BOX_W, 8, 4, t["track"], "timetrack"))
        if frac > 0:
            w = max(8.0, BOX_W * frac)
            sc.append(("rrect", BOX_X, y, w, 8, 4, ORANGE if frac < 0.25 else self.color, "timebar"))
        return sc


# --- tkinter (Windows, Linux) ---

def can_draw(tkmod, platform=None):
    """System Python 3.9 (Tk 8.5) on recent macOS opens a blank window: refuse it."""
    return not (platform_key(platform) == "darwin" and float(getattr(tkmod, "TkVersion", 9)) < 8.6)


def _tk_rrect(c, x, y, w, h, r, fill):
    r = min(r, w / 2, h / 2)
    if r <= 0:
        return c.create_rectangle(x, y, x + w, y + h, fill=fill, outline="")
    d = 2 * r
    for cx, cy, start in ((x, y, 90), (x + w - d, y, 0), (x, y + h - d, 180), (x + w - d, y + h - d, 270)):
        c.create_arc(cx, cy, cx + d, cy + d, start=start, extent=90, style="pieslice", fill=fill, outline="")
    c.create_rectangle(x + r, y, x + w - r, y + h, fill=fill, outline="")
    c.create_rectangle(x, y + r, x + w, y + h - r, fill=fill, outline="")


def _tk_draw(c, scene, families=("Helvetica", "Courier")):
    c.delete("all")
    for it in scene:
        kind = it[0]
        if kind == "rrect":
            _tk_rrect(c, *it[1:7])
        elif kind == "oval":
            _, cx, cy, r, fill, _tag = it
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=fill, outline="")
        elif kind == "ring":
            cx, cy, r, color, width = it[1:6]
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill="", outline=color, width=width)
        elif kind == "tick":
            c.create_line(it[1], it[2], it[1], it[3], fill=it[4], width=2)
        elif kind == "text":
            x, y, s, size, bold, color, anchor = it[1:8]
            c.create_text(x, y, text=s, fill=color, font=_tk_font_spec(families, size, bold, "sans"),
                          anchor="center" if anchor == "c" else anchor)


def tk(head, detail, secs, guard=None, notice=None, tkmod=None, platform=None, clock=None, rng=None,
       theme="light", session=None, color=None):
    try:
        if tkmod is None:
            import tkinter as tkmod
            import tkinter.font  # noqa: F401
        if not can_draw(tkmod, platform):
            return "cancel"
        root = tkmod.Tk()
    except Exception:
        return "cancel"
    flow = Flow(rng=rng, clock=clock or time.monotonic, secs=secs, guard=guard, notice=notice, theme=theme,
                session=session, color=color)
    t = flow.t
    families = _tk_families(getattr(tkmod, "font", None), root)
    result = []

    def finish(r):
        if not result:
            result.append(r)
            root.destroy()

    try:
        root.title(T("window"))
        root.resizable(False, False)
        root.configure(bg=t["bg"])
        root.attributes("-topmost", True)
        canvas = tkmod.Canvas(root, width=W, height=H, bg=t["bg"], highlightthickness=0)
        canvas.pack()
        tkmod.Button(root, text=T("cancel"), command=lambda: finish("cancel"), bg=t["button"], fg=t["text"],
                     activebackground=t["button_border"], activeforeground=t["text"], highlightbackground=t["bg"],
                     relief="flat").pack(anchor="e", padx=MARGIN, pady=(0, 12))

        def verdict(r):
            if r:
                r = flow.conclude(r)
                if r:
                    finish(r)

        def press(e):
            verdict(flow.click(e.x, e.y, e) if flow.step == 3 else flow.press(e.x, e.y))

        canvas.bind("<ButtonPress-1>", press)
        canvas.bind("<B1-Motion>", lambda e: flow.drag(e.x))
        canvas.bind("<ButtonRelease-1>", lambda e: verdict(flow.release(e)))
        root.bind("<Escape>", lambda e: finish("cancel"))
        root.protocol("WM_DELETE_WINDOW", lambda: finish("cancel"))

        def frame():
            if result:
                return
            r = flow.tick(flow.clock())
            if r:
                r = flow.conclude(r)
                if r:
                    return finish(r)
            _tk_draw(canvas, flow.scene(), families)
            root.after(16, frame)

        _tk_draw(canvas, flow.scene(), families)
        root.after(16, frame)
        root.bell()
        root.lift()
        root.focus_force()
        root.mainloop()
    except Exception:
        return "cancel"
    return result[0] if result else "cancel"


# --- macOS (AppKit) ---

_APPKIT_NAMES = ("NSApplication", "NSEvent", "NSWindow", "NSView", "NSColor", "NSBezierPath", "NSFont",
                 "NSString", "NSTimer", "NSRunLoop", "NSObject", "NSAppearance", "NSMakeRect", "NSMakePoint",
                 "NSModalPanelRunLoopMode", "NSKeyDownMask")


def _load_appkit():
    import AppKit
    import Foundation
    return types.SimpleNamespace(**{n: getattr(AppKit, n, None) or getattr(Foundation, n)
                                    for n in _APPKIT_NAMES})


def _ns_color(ak, hexcolor):
    r, g, b = (int(hexcolor[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return ak.NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, 1.0)


def _ak_draw(ak, scene):
    for it in scene:
        kind = it[0]
        if kind == "rrect":
            _, x, y, w, h, r, fill, _tag = it
            r = min(r, w / 2, h / 2)
            _ns_color(ak, fill).set()
            ak.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(ak.NSMakeRect(x, y, w, h), r, r).fill()
        elif kind in ("oval", "ring"):
            cx, cy, r, color = it[1:5]
            path = ak.NSBezierPath.bezierPathWithOvalInRect_(ak.NSMakeRect(cx - r, cy - r, 2 * r, 2 * r))
            _ns_color(ak, color).set()
            if kind == "ring":
                path.setLineWidth_(it[5])
                path.stroke()
            else:
                path.fill()
        elif kind == "tick":
            path = ak.NSBezierPath.bezierPath()
            path.moveToPoint_(ak.NSMakePoint(it[1], it[2]))
            path.lineToPoint_(ak.NSMakePoint(it[1], it[3]))
            path.setLineWidth_(2)
            _ns_color(ak, it[4]).set()
            path.stroke()
        elif kind == "text":
            x, y, s, size, bold, color, anchor = it[1:8]
            attrs = {"NSFont": _ns_font(ak, size, bold, "sans"), "NSColor": _ns_color(ak, color)}
            string = ak.NSString.stringWithString_(s)
            sz = string.sizeWithAttributes_(attrs)
            left = x - sz.width / 2 if anchor == "c" else x
            string.drawAtPoint_withAttributes_(ak.NSMakePoint(left, y - sz.height / 2), attrs)


def appkit(head, detail, secs, guard=None, notice=None, ak=None, clock=None, rng=None, theme="light",
           session=None, color=None):
    ak = ak or _load_appkit()
    flow = Flow(rng=rng, clock=clock or time.monotonic, secs=secs, guard=guard, notice=notice, theme=theme,
                session=session, color=color)
    verdict = []
    app = ak.NSApplication.sharedApplication()
    app.setActivationPolicy_(1)  # accessory

    def finish(r):
        if not verdict:
            verdict.append(r)
            app.stopModalWithCode_(1)

    def conclude(r):
        if r:
            r = flow.conclude(r)
            if r:
                finish(r)

    class BHChallengeView(ak.NSView):
        def isFlipped(self):
            return True

        def drawRect_(self, rect):
            _ak_draw(ak, flow.scene())

        def bhPoint_(self, event):
            p = self.convertPoint_fromView_(event.locationInWindow(), None)
            return p.x, p.y

        def mouseDown_(self, event):
            x, y = self.bhPoint_(event)
            conclude(flow.click(x, y, event) if flow.step == 3 else flow.press(x, y))

        def mouseDragged_(self, event):
            flow.drag(self.bhPoint_(event)[0])
            self.setNeedsDisplay_(True)

        def mouseUp_(self, event):
            conclude(flow.release(event))
            self.setNeedsDisplay_(True)

    class BHChallengeTarget(ak.NSObject):
        def fire_(self, _):
            conclude(flow.tick(flow.clock()))
            view.setNeedsDisplay_(True)

        def windowWillClose_(self, _):
            app.stopModalWithCode_(0)

    view = BHChallengeView.alloc().initWithFrame_(ak.NSMakeRect(0, 0, W, H))
    target = BHChallengeTarget.alloc().init()
    window = ak.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        ak.NSMakeRect(0, 0, W, H), 1 | 2, 2, False)  # titled, closable, buffered
    window.setTitle_(T("window"))
    if getattr(ak, "NSAppearance", None) is not None:
        window.setAppearance_(ak.NSAppearance.appearanceNamed_(
            "NSAppearanceNameDarkAqua" if flow.t is av.THEMES["dark"] else "NSAppearanceNameAqua"))
    window.setContentView_(view)
    window.setDelegate_(target)
    window.setLevel_(3)
    window.center()

    def on_key(event):
        if event.keyCode() == 53:  # Escape
            app.stopModalWithCode_(0)
            return None
        return event

    monitor = ak.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(ak.NSKeyDownMask, on_key)
    timer = ak.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(1 / 60, target, "fire:", None, True)
    ak.NSRunLoop.currentRunLoop().addTimer_forMode_(timer, ak.NSModalPanelRunLoopMode)
    app.activateIgnoringOtherApps_(True)
    window.makeKeyAndOrderFront_(None)
    r = app.runModalForWindow_(window)
    timer.invalidate()
    ak.NSEvent.removeMonitor_(monitor)
    window.orderOut_(None)
    if verdict:
        return verdict[0]
    return "timeout" if r == -1001 else "cancel"


# --- Selection ---

def ask(headline, detail, secs, guard=None, notice=None, platform=None, tkmod=None, clock=None, rng=None,
        theme=None, session=None, color=None):
    """Run the challenge on this OS; no GUI (or no tkinter / PyObjC) is "cancel". `theme` defaults to the OS
    light/dark preference; `session`/`color` name who asked (none: gray, no name)."""
    try:
        look = {"theme": theme or appearance(platform), "session": session, "color": color}
        if platform_key(platform) == "darwin":
            return appkit(headline, detail, secs, guard=guard, notice=notice, clock=clock, rng=rng, **look)
        return tk(headline, detail, secs, guard=guard, notice=notice, tkmod=tkmod, platform=platform,
                  clock=clock, rng=rng, **look)
    except Exception:
        return "cancel"
