"""Three-slider confirmation challenge. `ask(...)` returns "ok", "wrong", "cancel", "timeout" or "injected".

The human must set three sliders (0-9, stacked vertically) to a random 3-digit code drawn as an image in
another area of the dialog (no text a script could read from the widget tree). Hovering a tick only previews
it, a click sets it, arrow keys move the focused slider (only from a real key event). "Confirm" is always
enabled and there is a single attempt: a wrong code is "wrong". `guard.accept_click(event)` (see inputguard)
vetoes a confirm click that has no real mouse event: "injected".

With `notice`, the code is shown only inside the notice text ("{code}" is replaced, or the code is appended)
and the code box is hidden.

- macOS: AppKit (NSSlider with tick marks, NSTrackingArea for hover).
- Windows and Linux: tkinter (Canvas sliders). No tkinter or no display: "cancel".
"""
import secrets
import time
import types

from browser_handler.osl import platform_key
from browser_handler.osl.dialog import TITLE, countdown_text, progress_bar

SLIDER_W, SLIDER_H = 300, 46
TICK_X0, TICK_STEP = 20, 29
CODE_W, CODE_H = 150, 56
DIGIT_W, DIGIT_H, SEG = 34, 48, 6

# 7-segment layout of each digit
SEGMENTS = {0: "abcdef", 1: "bc", 2: "abdeg", 3: "abcdg", 4: "bcfg", 5: "acdfg", 6: "acdefg", 7: "abc",
            8: "abcdefg", 9: "abcdfg"}


def random_code():
    return "".join(str(secrets.randbelow(10)) for _ in range(3))


def new_code():
    return random_code()


def tick_x(digit):
    return TICK_X0 + TICK_STEP * digit


def digit_at(x):
    return max(0, min(9, round((x - TICK_X0) / TICK_STEP)))


def notice_text(notice, code):
    return notice.replace("{code}", code) if "{code}" in notice else f"{notice}\nCode: {code}"


def segment_rects(digit, x0, y0):
    """Rectangles (x1, y1, x2, y2) of the lit segments of `digit` inside a DIGIT_W x DIGIT_H cell."""
    w, h, t = DIGIT_W, DIGIT_H, SEG
    mid = h // 2
    boxes = {"a": (t, 0, w - t, t), "b": (w - t, t, w, mid), "c": (w - t, mid, w, h - t),
             "d": (t, h - t, w - t, h), "e": (0, mid, t, h - t), "f": (0, t, t, mid),
             "g": (t, mid - t // 2, w - t, mid + t // 2)}
    return [(x0 + a, y0 + b, x0 + c, y0 + d) for s in SEGMENTS[digit] for a, b, c, d in [boxes[s]]]


class Core:
    """UI-independent state: slider values, previews, focus and the verdict."""

    def __init__(self, code):
        self.code = code
        self.values = [0, 0, 0]
        self.preview = [None, None, None]
        self.focus = 0

    def hover(self, row, digit):
        self.preview[row] = digit

    def leave(self, row):
        self.preview[row] = None

    def click(self, row, digit):
        self.values[row] = max(0, min(9, int(digit)))
        self.preview[row] = None
        self.focus = row

    def move(self, delta):
        self.values[self.focus] = max(0, min(9, self.values[self.focus] + delta))

    def shift_focus(self, delta):
        self.focus = max(0, min(2, self.focus + delta))

    def matches(self):
        return "".join(map(str, self.values)) == self.code

    def now_text(self, row):
        p = self.preview[row]
        return f"now: {self.values[row]}" + (f"   (preview {p})" if p is not None else "")


def _real_key(guard, event):
    if getattr(event, "send_event", False):
        return False
    accept = getattr(guard, "accept_key", None)
    return bool(accept(event)) if accept else True


# --- tkinter (Windows, Linux) ---

def tk(head, detail, secs, code, guard=None, notice=None, tkmod=None):
    try:
        if tkmod is None:
            import tkinter as tkmod
        root = tkmod.Tk()
    except Exception:
        return "cancel"
    st = Core(code)
    result = []
    last_click = [None]

    def finish(r):
        if not result:
            result.append(r)
            root.destroy()

    def confirm():
        if guard is not None and not guard.accept_click(last_click[0]):
            return finish("injected")
        finish("ok" if st.matches() else "wrong")

    try:
        root.title(TITLE)
        root.resizable(False, False)
        root.attributes("-topmost", True)
        tkmod.Label(root, text=head, font="TkHeadingFont", justify="left", wraplength=520).pack(
            anchor="w", padx=16, pady=(14, 4))
        tkmod.Label(root, text=detail, justify="left", wraplength=520).pack(anchor="w", padx=16)
        if notice:
            tkmod.Label(root, text=notice_text(notice, code), justify="left", wraplength=520,
                        fg="#b00020").pack(anchor="w", padx=16, pady=(8, 0))
        else:
            box = tkmod.Canvas(root, width=CODE_W, height=CODE_H, bg="white", highlightthickness=1)
            box.pack(anchor="w", padx=16, pady=(8, 0))
            box.create_rectangle(0, 0, CODE_W, CODE_H, fill="white", outline="")
            for i, ch in enumerate(code):
                for r in segment_rects(int(ch), 8 + i * (DIGIT_W + 12), 4):
                    box.create_rectangle(*r, fill="black", outline="")

        labels, canvases = [], []

        def draw(row):
            c = canvases[row]
            c.delete("all")
            c.create_line(TICK_X0, 14, tick_x(9), 14)
            for d in range(10):
                c.create_rectangle(tick_x(d) - 1, 10, tick_x(d) + 1, 18, fill="black")
                c.create_text(tick_x(d), 32, text=str(d))
            if st.preview[row] is not None:
                x = tick_x(st.preview[row])
                c.create_rectangle(x - 5, 8, x + 5, 20, outline="gray")
            x = tick_x(st.values[row])
            c.create_rectangle(x - 6, 6, x + 6, 22, fill="#1a73e8", outline="")
            labels[row].config(text=st.now_text(row))

        def bind_row(row):
            c = canvases[row]

            def motion(e):
                st.hover(row, digit_at(e.x))
                draw(row)

            def leave(e):
                st.leave(row)
                draw(row)

            def press(e):
                st.click(row, digit_at(e.x))
                draw(row)

            c.bind("<Motion>", motion)
            c.bind("<Leave>", leave)
            c.bind("<Button-1>", press)

        for row in range(3):
            frame = tkmod.Frame(root)
            frame.pack(anchor="w", padx=16, pady=(8, 0))
            canvases.append(tkmod.Canvas(frame, width=SLIDER_W, height=SLIDER_H))
            canvases[row].pack(side="left")
            labels.append(tkmod.Label(frame, text=st.now_text(row), width=18, anchor="w"))
            labels[row].pack(side="left", padx=8)
            bind_row(row)
            draw(row)

        def key(delta=0, focus=0):
            def handler(e):
                if not _real_key(guard, e):
                    return
                if focus:
                    st.shift_focus(focus)
                if delta:
                    st.move(delta)
                    draw(st.focus)
            return handler

        root.bind("<Left>", key(delta=-1))
        root.bind("<Right>", key(delta=1))
        root.bind("<Up>", key(focus=-1))
        root.bind("<Down>", key(focus=1))
        root.bind("<Escape>", lambda e: finish("cancel"))
        root.protocol("WM_DELETE_WINDOW", lambda: finish("cancel"))

        deadline = time.monotonic() + secs
        root.after(int(secs * 1000), lambda: finish("timeout"))
        clock = tkmod.Label(root, text=f"{countdown_text(secs)}\n{progress_bar(secs, secs)}", justify="left")
        clock.pack(anchor="w", padx=16, pady=(8, 0))

        def tick():
            if result:
                return
            left = deadline - time.monotonic()
            clock.config(text=f"{countdown_text(left)}\n{progress_bar(left, secs)}")
            root.after(1000, tick)

        root.after(1000, tick)
        row = tkmod.Frame(root)
        row.pack(padx=16, pady=14, anchor="e")
        ok = tkmod.Button(row, text="Confirm", command=confirm)
        ok.pack(side="left", padx=4)
        ok.bind("<Button-1>", lambda e: last_click.__setitem__(0, e))
        tkmod.Button(row, text="Cancel", command=lambda: finish("cancel")).pack(side="left", padx=4)
        root.bell()
        root.lift()
        root.focus_force()
        root.mainloop()
    except Exception:
        return "cancel"
    return result[0] if result else "cancel"


# --- macOS (AppKit) ---

_APPKIT_NAMES = ("NSAlert", "NSApplication", "NSEvent", "NSTextField", "NSView", "NSSlider", "NSImage",
                 "NSImageView", "NSProgressIndicator", "NSTimer", "NSRunLoop", "NSTrackingArea", "NSFont",
                 "NSColor", "NSString", "NSObject", "NSMakeRect", "NSMakeSize", "NSModalPanelRunLoopMode",
                 "NSKeyDownMask")


def _load_appkit():
    import AppKit
    import Foundation
    return types.SimpleNamespace(**{n: getattr(AppKit, n, None) or getattr(Foundation, n)
                                    for n in _APPKIT_NAMES})


def appkit(head, detail, secs, code, guard=None, notice=None, ak=None):
    ak = ak or _load_appkit()
    st = Core(code)
    deadline = time.monotonic() + float(secs)
    W, ROW_H = 360, 56
    show_code = not notice
    top = 34 + 3 * ROW_H + (60 if show_code else 0) + (60 if notice else 0)

    app = ak.NSApplication.sharedApplication()
    app.setActivationPolicy_(1)  # accessory
    alert = ak.NSAlert.alloc().init()
    alert.setMessageText_(head)
    alert.setInformativeText_(detail)
    alert.setAlertStyle_(1)
    alert.addButtonWithTitle_("Confirm").setKeyEquivalent_("")  # always enabled, no default Enter
    alert.addButtonWithTitle_("Cancel").setKeyEquivalent_("\x1b")

    view = ak.NSView.alloc().initWithFrame_(ak.NSMakeRect(0, 0, W, top))
    y = top
    if notice:
        y -= 60
        label = ak.NSTextField.labelWithString_(notice_text(notice, code))
        label.setFrame_(ak.NSMakeRect(0, y, W, 56))
        view.addSubview_(label)
    if show_code:
        y -= 60
        img = ak.NSImage.alloc().initWithSize_(ak.NSMakeSize(CODE_W, CODE_H))
        img.lockFocus()
        attrs = {"NSFont": ak.NSFont.monospacedSystemFontOfSize_weight_(40, 0.5), "NSColor": ak.NSColor.blackColor()}
        ak.NSString.stringWithString_(code).drawAtPoint_withAttributes_((8, 4), attrs)
        img.unlockFocus()
        box = ak.NSImageView.alloc().initWithFrame_(ak.NSMakeRect(0, y, CODE_W, CODE_H))
        box.setImage_(img)
        view.addSubview_(box)

    sliders, nows = [], []

    class BHChallengeTarget(ak.NSObject):
        def slide_(self, sender):
            row = sliders.index(sender)
            st.click(row, round(sender.doubleValue()))
            nows[row].setStringValue_(st.now_text(row))

        def mouseMoved_(self, event):
            for row, s in enumerate(sliders):
                x = s.convertPoint_fromView_(event.locationInWindow(), None).x
                frame = s.frame()
                if 0 <= x <= frame.size.width:
                    st.hover(row, max(0, min(9, round((x - 8) / (frame.size.width - 16) * 9))))
                    nows[row].setStringValue_(st.now_text(row))

        def mouseExited_(self, event):
            for row in range(3):
                st.leave(row)
                nows[row].setStringValue_(st.now_text(row))

        def fire_(self, _):
            left = deadline - time.monotonic()
            if left <= 0:
                app.abortModal()
                return
            clock.setStringValue_(countdown_text(left))
            bar.setDoubleValue_(left)

    target = BHChallengeTarget.alloc().init()
    for row in range(3):
        y -= ROW_H
        s = ak.NSSlider.alloc().initWithFrame_(ak.NSMakeRect(0, y + 18, 240, 28))
        s.setMinValue_(0.0)
        s.setMaxValue_(9.0)
        s.setIntegerValue_(0)
        s.setNumberOfTickMarks_(10)
        s.setAllowsTickMarkValuesOnly_(True)
        s.setTarget_(target)
        s.setAction_("slide:")
        view.addSubview_(s)
        area = ak.NSTrackingArea.alloc().initWithRect_options_owner_userInfo_(
            s.bounds(), 0x1 | 0x2 | 0x80 | 0x200, target, None)  # enter/exit, moved, always, visible rect
        s.addTrackingArea_(area)
        for d in range(10):
            digit = ak.NSTextField.labelWithString_(str(d))
            digit.setFrame_(ak.NSMakeRect(8 + d * (240 - 16) / 9 - 4, y, 10, 14))
            view.addSubview_(digit)
        now = ak.NSTextField.labelWithString_(st.now_text(row))
        now.setFrame_(ak.NSMakeRect(250, y + 20, 110, 20))
        view.addSubview_(now)
        sliders.append(s)
        nows.append(now)

    y -= 34
    clock = ak.NSTextField.labelWithString_(countdown_text(secs))
    clock.setFrame_(ak.NSMakeRect(0, y + 18, W, 16))
    bar = ak.NSProgressIndicator.alloc().initWithFrame_(ak.NSMakeRect(0, y + 4, W, 10))
    bar.setStyle_(0)
    bar.setIndeterminate_(False)
    bar.setMinValue_(0.0)
    bar.setMaxValue_(float(secs))
    bar.setDoubleValue_(float(secs))
    view.addSubview_(clock)
    view.addSubview_(bar)
    alert.setAccessoryView_(view)

    def on_key(event):
        delta = {123: -1, 124: 1}.get(event.keyCode())
        shift = {126: -1, 125: 1}.get(event.keyCode())
        if delta is None and shift is None:
            return event
        if _real_key(guard, event):
            if shift:
                st.shift_focus(shift)
            else:
                st.move(delta)
                sliders[st.focus].setIntegerValue_(st.values[st.focus])
                nows[st.focus].setStringValue_(st.now_text(st.focus))
        return None

    monitor = ak.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(ak.NSKeyDownMask, on_key)
    window = alert.window()
    window.setLevel_(3)
    window.setAcceptsMouseMovedEvents_(True)
    timer = ak.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.25, target, "fire:", None, True)
    ak.NSRunLoop.currentRunLoop().addTimer_forMode_(timer, ak.NSModalPanelRunLoopMode)
    app.activateIgnoringOtherApps_(True)
    r = alert.runModal()
    timer.invalidate()
    ak.NSEvent.removeMonitor_(monitor)
    if r == 1000:
        if guard is not None and not guard.accept_click(app.currentEvent()):
            return "injected"
        return "ok" if st.matches() else "wrong"
    return "timeout" if r == -1001 else "cancel"


# --- Selection ---

def ask(headline, detail, secs, guard=None, notice=None, platform=None, tkmod=None):
    """Run the challenge on this OS; no GUI (or no tkinter / PyObjC) is "cancel"."""
    try:
        code = new_code()
        if platform_key(platform) == "darwin":
            return appkit(headline, detail, secs, code, guard=guard, notice=notice)
        return tk(headline, detail, secs, code, guard=guard, notice=notice, tkmod=tkmod)
    except Exception:
        return "cancel"
