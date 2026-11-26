"""N/Y/A approval dialog per OS, with timeout. Every backend returns "N", "Y" or "A"; closing the
window, Escape, the timeout or any failure is "N".

- macOS (in a subprocess: `python -m browser_handler.osl.dialog`): the refined AppKit window drawing
  osl.approval_view when a structured request is given, else (or if it cannot be built) a native NSAlert; both
  with n/y/a keys. AppleScript `display dialog` as the last fallback.
- Linux: tkinter with the input guard when X11 and the guard work, else zenity, kdialog, tkinter (the
  first one installed; if it cannot start, the next).
- Windows: tkinter (bundled with Python).
- tkinter draws osl.approval_view on a Canvas when a structured request is given, else (or if that window
  cannot be built) the plain tk dialog.

Input guard: with a `guard` (inputguard.Guard with a real event source) the tkinter and AppKit dialogs
check that Y and A come from real input; a rejected one is answered "injected". `ask_guarded` returns
(answer, guarded): guarded is False for backends without a guard (zenity, kdialog, AppleScript, Wayland).

Backends take injectable `run` (subprocess.run-like), `which` and `tkmod` so they are testable anywhere.
"""
import json
import math
import os
import shutil
import subprocess
import sys
import time

from browser_handler.osl import platform_key
from browser_handler.osl.appearance import appearance
from browser_handler.osl.guard_sources import make_source
from browser_handler.osl.inputguard import Guard

TITLE = "browser-handler"
BUTTONS = ("N — deny", "Y — this time", "A — always")
LETTERS = ("N", "Y", "A")


def _letter(s):
    s = (s or "").strip()
    return s if s in LETTERS else "N"


def _labels(buttons):
    """N/Y/A labels; two labels (N, Y) mean that "always" is not offered."""
    return tuple(buttons) if buttons else BUTTONS


def timeout_text(secs):
    """Static line for dialogs that cannot show a live countdown."""
    secs = int(secs)
    return f"No answer in {secs} s = denied" if secs < 90 else f"No answer in {round(secs / 60)} min = denied"


def countdown_text(left):
    left = max(int(math.ceil(left)), 0)
    return f"Auto-deny in {left // 60}:{left % 60:02d}"


def progress_bar(left, total, width=24):
    filled = max(0, min(width, math.ceil(width * left / total))) if total > 0 else 0
    return "█" * filled + "░" * (width - filled)


# --- Input guard ---

KEY_WAIT = (0.03, 6)  # (pause, tries): the event source may deliver a key slightly after the toolkit


def make_guard(backend, platform=None, env=None):
    """Guard with its real event source, or None when this system cannot tell real input from injected."""
    try:
        g = Guard(platform=platform, env=os.environ if env is None else env, backend=backend,
                  source=make_source(platform, env))
        return g if g.source is not None and g.available() else None
    except Exception:
        return None


def accept(guard, kind):
    """True when the button action (kind "click") or key press (kind "key") has a real event behind it."""
    try:
        if kind == "click":
            return bool(guard.accept_click(guard.source.click_event()))
        ev = None
        for _ in range(KEY_WAIT[1]):
            while True:  # the newest key counts: a stale unread key must not vouch for a later one
                nxt = guard.source.take("key")
                if nxt is None:
                    break
                ev = nxt
            if ev is not None:
                break
            time.sleep(KEY_WAIT[0])
        return ev is not None and bool(guard.accept_key(ev))
    except Exception:
        return False


class ClickGuard:
    """Adapts a Guard to windows that hand over toolkit events (osl.challenge): the real event comes from
    the source, whatever the toolkit event is."""

    def __init__(self, guard):
        self.guard, self.source = guard, guard.source

    def accept_click(self, _event=None):
        return self.guard.accept_click(self.source.click_event())


# --- macOS ---

def applescript(plain, give_up, buttons=None):
    """AppleScript `display dialog` for the text (escaped as an AppleScript literal)."""
    text = f"{plain}\n\n{timeout_text(give_up)}".replace("\\", "\\\\").replace('"', '\\"')
    buttons = ", ".join(f'"{b}"' for b in _labels(buttons))
    return (f'set r to display dialog "{text}" with title "{TITLE}" buttons {{{buttons}}} default button 1 '
            f'with icon caution giving up after {give_up}\n'
            'if gave up of r then return "N"\n'
            'return text 1 of (button returned of r)')


def macos(head, body, secs, run=subprocess.run, sound=True, buttons=None, request=None):
    """N/Y/A, or "injected"; use `macos_guarded` to know whether the input guard was in play."""
    return macos_guarded(head, body, secs, run=run, sound=sound, buttons=buttons, request=request)[0]


def macos_guarded(head, body, secs, run=subprocess.run, sound=True, buttons=None, request=None):
    if sound:
        try:
            subprocess.Popen(["afplay", "/System/Library/Sounds/Glass.aiff"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
    lib = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [lib, os.environ.get("PYTHONPATH")])))
    cmd = [sys.executable, "-m", "browser_handler.osl.dialog", head, body, str(secs), *(buttons or ())]
    kw = {}
    if request is not None:  # the refined window: the structured request goes on stdin
        cmd.insert(3, "--request")
        kw["input"] = json.dumps(request)
    try:
        r = run(cmd, capture_output=True, text=True, timeout=secs + 10, env=env, **kw)
        words = (r.stdout or "").split()
        if words and words[0] == "injected":
            return "injected", True
        if words and words[0] in LETTERS:
            return words[0], words[1:] == ["guarded"]
    except subprocess.TimeoutExpired:
        return "N", False  # the human already saw a dialog: no second one
    except OSError:
        pass
    # Native dialog unavailable (no PyObjC, error): AppleScript, which has no input guard.
    try:
        r = run(["osascript", "-e", applescript(f"{head}\n{body}", secs, buttons)],
                capture_output=True, text=True, timeout=secs + 10)
        return (_letter(r.stdout) if r.returncode == 0 else "N"), False
    except (subprocess.TimeoutExpired, OSError):
        return "N", False


def appkit(head, body, secs, buttons=None, guard=None):
    """Native NSAlert with n/y/a keys (Escape → N), no default Enter button, and a live countdown bar that
    aborts the dialog (N) after `secs`. With a guard, Y and A need a real click or key: else "injected"."""
    from AppKit import (NSAlert, NSApplication, NSApplicationActivationPolicyAccessory, NSEvent, NSKeyDownMask,
                        NSModalPanelRunLoopMode, NSProgressIndicator, NSRunLoop, NSTextField, NSTimer, NSView)
    from Foundation import NSMakeRect, NSObject

    labels = _labels(buttons)
    keys = {"n": 1000, "\x1b": 1000, "y": 1001}  # runModal codes per button
    if len(labels) > 2:
        keys["a"] = 1002
    deadline = time.monotonic() + float(secs)
    by_key = []

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    alert = NSAlert.alloc().init()
    alert.setMessageText_(head)
    alert.setInformativeText_(body)
    alert.setAlertStyle_(1)  # warning
    for label in labels:
        alert.addButtonWithTitle_(label).setKeyEquivalent_("")

    view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, 320, 34))
    clock = NSTextField.labelWithString_(countdown_text(secs))
    clock.setFrame_(NSMakeRect(0, 18, 320, 16))
    bar = NSProgressIndicator.alloc().initWithFrame_(NSMakeRect(0, 4, 320, 10))
    bar.setStyle_(0)  # bar
    bar.setIndeterminate_(False)
    bar.setMinValue_(0.0)
    bar.setMaxValue_(float(secs))
    bar.setDoubleValue_(float(secs))
    view.addSubview_(clock)
    view.addSubview_(bar)
    alert.setAccessoryView_(view)

    class BHDialogTick(NSObject):
        def fire_(self, _):
            left = deadline - time.monotonic()
            if left <= 0:
                NSApplication.sharedApplication().abortModal()
                return
            clock.setStringValue_(countdown_text(left))
            bar.setDoubleValue_(left)

    def on_key(event):
        code = keys.get((event.charactersIgnoringModifiers() or "").lower())
        if code is None:
            return event
        by_key.append(True)
        app.stopModalWithCode_(code)
        # With a guard the event goes on, so the source's own monitor records it whatever the monitor order
        return event if guard is not None else None

    if guard is not None:
        guard.source.start()
    monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(NSKeyDownMask, on_key)
    alert.window().setLevel_(3)  # above normal windows
    target = BHDialogTick.alloc().init()
    timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.25, target, "fire:", None, True)
    NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSModalPanelRunLoopMode)
    app.activateIgnoringOtherApps_(True)
    r = alert.runModal()
    timer.invalidate()
    NSEvent.removeMonitor_(monitor)
    letter = {1000: "N", 1001: "Y", 1002: "A"}.get(r, "N")
    try:
        if guard is not None and letter != "N" and not accept(guard, "key" if by_key else "click"):
            return "injected"
    finally:
        if guard is not None:
            guard.source.stop()
    return letter


class BuildFailed(Exception):
    """The refined window could not be built (nothing was shown): the caller falls back to the NSAlert."""


_APPKIT_NAMES = ("NSApplication", "NSEvent", "NSWindow", "NSView", "NSColor", "NSBezierPath", "NSFont",
                 "NSString", "NSTimer", "NSRunLoop", "NSObject", "NSAppearance", "NSMakeRect", "NSMakePoint",
                 "NSModalPanelRunLoopMode", "NSKeyDownMask")
_CODES = {"N": 1000, "Y": 1001, "A": 1002}


def _load_appkit():
    import types

    import AppKit
    import Foundation
    return types.SimpleNamespace(**{n: getattr(AppKit, n, None) or getattr(Foundation, n)
                                    for n in _APPKIT_NAMES})


def _ns_color(ak, hexcolor, alpha=1.0):
    r, g, b = (int(hexcolor[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return ak.NSColor.colorWithSRGBRed_green_blue_alpha_(r, g, b, alpha)


def _ns_font(ak, size, bold, family):
    weight = 0.3 if bold else 0.0  # semibold / regular
    try:
        if family == "mono":
            return ak.NSFont.monospacedSystemFontOfSize_weight_(size, weight)
        return ak.NSFont.systemFontOfSize_weight_(size, weight)
    except Exception:
        return ak.NSFont.boldSystemFontOfSize_(size) if bold else ak.NSFont.systemFontOfSize_(size)


def _view_measure(ak):
    """approval_view `measure` with the real font metrics."""
    def measure(text, size, bold=False, family="sans"):
        attrs = {"NSFont": _ns_font(ak, size, bold, family)}
        return float(ak.NSString.stringWithString_(text).sizeWithAttributes_(attrs).width)
    return measure


def _rrect(ak, x, y, w, h, r, fill=None, stroke=None):
    r = max(0, min(r, w / 2, h / 2))
    if fill:
        _ns_color(ak, fill).set()
        ak.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(ak.NSMakeRect(x, y, w, h), r, r).fill()
    if stroke:
        path = ak.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
            ak.NSMakeRect(x + 0.5, y + 0.5, w - 1, h - 1), r, r)
        path.setLineWidth_(1)
        _ns_color(ak, stroke).set()
        path.stroke()


def _view_draw(ak, scene, pressed=None):
    """Draw an approval_view display list in a flipped NSView."""
    for it in scene:
        kind = it["kind"]
        if kind == "rect":
            _ns_color(ak, it["fill"]).set()
            ak.NSBezierPath.fillRect_(ak.NSMakeRect(it["x"], it["y"], it["w"], it["h"]))
        elif kind in ("rrect", "button"):
            _rrect(ak, it["x"], it["y"], it["w"], it["h"], it["r"], it.get("fill"), it.get("stroke"))
            if kind == "button" and it["key"] == pressed:
                _ns_color(ak, "#000000", 0.15).set()
                ak.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    ak.NSMakeRect(it["x"], it["y"], it["w"], it["h"]), it["r"], it["r"]).fill()
        elif kind == "oval":
            r = it["r"]
            _ns_color(ak, it["fill"]).set()
            ak.NSBezierPath.bezierPathWithOvalInRect_(ak.NSMakeRect(it["cx"] - r, it["cy"] - r, 2 * r, 2 * r)).fill()
        elif kind == "bar":
            _rrect(ak, it["x"], it["y"], it["w"], it["h"], it["r"], it["track"])
            if it["fraction"] > 0:
                _rrect(ak, it["x"], it["y"], it["w"] * it["fraction"], it["h"], it["r"], it["fill"])
        elif kind == "text" and it["text"]:
            attrs = {"NSFont": _ns_font(ak, it["size"], it["bold"], it["family"]),
                     "NSColor": _ns_color(ak, it["color"])}
            string = ak.NSString.stringWithString_(it["text"])
            sz = string.sizeWithAttributes_(attrs)
            x = it["x"] - {"c": sz.width / 2, "e": sz.width}.get(it["anchor"], 0)
            string.drawAtPoint_withAttributes_(ak.NSMakePoint(x, it["y"] - sz.height / 2), attrs)


def appkit_view(request, secs, guard=None, theme="light", ak=None, clock=None):
    """Refined approval window drawing osl.approval_view: n/y/a keys (Escape → N; "a" only when "always" is
    offered), no default Enter button, a live countdown that aborts to N after `secs`, above other windows.
    With a guard, Y and A need a real click or key: else "injected". Raises BuildFailed before showing
    anything if the window cannot be built."""
    from browser_handler.osl import approval_view as av

    clock = clock or time.monotonic
    deadline = clock() + float(secs)
    by_key, done, pressed = [], [], [None]
    try:
        ak = ak or _load_appkit()
        measure = _view_measure(ak)
        w, h = av.natural_size(request, measure=measure)
        offered = {it["key"] for it in av.scene(request, theme, (w, h), measure=measure) if it["kind"] == "button"}
        keys = {k.lower(): _CODES[k] for k in offered}
        app = ak.NSApplication.sharedApplication()
        app.setActivationPolicy_(1)  # accessory

        def finish(code):
            if not done:
                done.append(code)
                app.stopModalWithCode_(code)

        def current():
            return av.scene(request, theme, (w, h), left=max(0.0, deadline - clock()), total=float(secs),
                            measure=measure)

        class BHApprovalView(ak.NSView):
            def isFlipped(self):
                return True

            def isOpaque(self):
                return True

            def acceptsFirstMouse_(self, _event):
                return True

            def drawRect_(self, _rect):
                _view_draw(ak, current(), pressed[0])

            def bhKey_(self, event):
                p = self.convertPoint_fromView_(event.locationInWindow(), None)
                return av.hit(current(), p.x, p.y)

            def mouseDown_(self, event):
                pressed[0] = self.bhKey_(event)
                self.setNeedsDisplay_(True)

            def mouseUp_(self, event):
                key, down, pressed[0] = self.bhKey_(event), pressed[0], None
                self.setNeedsDisplay_(True)
                if key is not None and key == down and key in offered:
                    finish(_CODES[key])

        class BHApprovalTick(ak.NSObject):
            def fire_(self, _):
                if clock() >= deadline:
                    app.abortModal()
                    return
                view.setNeedsDisplay_(True)

        view = BHApprovalView.alloc().initWithFrame_(ak.NSMakeRect(0, 0, w, h))
        window = ak.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
            ak.NSMakeRect(0, 0, w, h), 1 | 1 << 15, 2, False)  # titled + full-size content, buffered
        window.setTitle_(TITLE)
        window.setTitlebarAppearsTransparent_(True)
        window.setTitleVisibility_(1)  # hidden
        for b in (0, 1, 2):  # close, miniaturize, zoom
            button = window.standardWindowButton_(b)
            if button is not None:
                button.setHidden_(True)
        window.setAppearance_(ak.NSAppearance.appearanceNamed_(
            "NSAppearanceNameDarkAqua" if theme == "dark" else "NSAppearanceNameAqua"))
        window.setContentView_(view)
        window.setLevel_(3)  # above normal windows
        window.center()
        target = BHApprovalTick.alloc().init()
        timer = ak.NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(0.25, target, "fire:", None, True)
    except Exception as e:
        raise BuildFailed(str(e)) from e

    def on_key(event):
        chars = (event.charactersIgnoringModifiers() or "").lower()
        code = 1000 if event.keyCode() == 53 or chars == "\x1b" else keys.get(chars)
        if code is None:
            return event
        by_key.append(True)
        finish(code)
        # With a guard the event goes on, so the source's own monitor records it whatever the monitor order
        return event if guard is not None else None

    if guard is not None:
        guard.source.start()
    try:
        monitor = ak.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(ak.NSKeyDownMask, on_key)
        ak.NSRunLoop.currentRunLoop().addTimer_forMode_(timer, ak.NSModalPanelRunLoopMode)
        app.activateIgnoringOtherApps_(True)
        window.makeKeyAndOrderFront_(None)
        r = app.runModalForWindow_(window)
        timer.invalidate()
        ak.NSEvent.removeMonitor_(monitor)
        window.orderOut_(None)
        letter = {1000: "N", 1001: "Y", 1002: "A"}.get(r, "N")
        if guard is not None and letter != "N" and not accept(guard, "key" if by_key else "click"):
            return "injected"
        return letter
    finally:
        if guard is not None:
            guard.source.stop()


def _read_request(stream):
    try:
        req = json.loads(stream.read())
        return req if isinstance(req, dict) else None
    except Exception:
        return None


def appkit_main(argv=None):
    """`[--request] <headline> <body> <seconds> [labels…]` → prints N/Y/A (plus " guarded" when the input
    guard vouched for it) or "injected"; exits 1 without output on error (AppleScript fallback). With
    --request the structured request (JSON on stdin) is drawn in the refined window; if that window cannot
    be built, or the request is unreadable, the NSAlert shows head + body instead."""
    argv = sys.argv[1:] if argv is None else argv
    req = None
    if argv and argv[0] == "--request":
        argv = argv[1:]
        req = _read_request(sys.stdin)
    try:
        guard = make_guard("appkit")
        labels = tuple(argv[3:]) or None
        ans = None
        if req is not None:
            if labels and len(labels) < 3:
                req = dict(req, always=None)
            try:
                ans = appkit_view(req, float(argv[2]), guard=guard, theme=appearance())
            except BuildFailed:
                ans = None
        if ans is None:
            ans = appkit(argv[0], argv[1], float(argv[2]), labels, guard=guard)
        print(ans + (" guarded" if guard is not None and ans in LETTERS else ""))
    except Exception:
        return 1
    return 0


# --- Linux ---

def zenity(head, body, secs, run=subprocess.run, buttons=None):
    """Accept = Y, extra button = A (if offered), Cancel/close/timeout = N."""
    labels = _labels(buttons)
    text = f"{head}\n{body}\n\n{timeout_text(secs)}".replace("&", "&amp;").replace("<", "&lt;")  # Pango markup
    cmd = ["zenity", "--question", f"--title={TITLE}", f"--text={text}",
           f"--ok-label={labels[1]}", f"--cancel-label={labels[0]}", f"--timeout={secs}"]
    if len(labels) > 2:
        cmd.append(f"--extra-button={labels[2]}")
    try:
        r = run(cmd, capture_output=True, text=True, timeout=secs + 10)
    except subprocess.TimeoutExpired:
        return "N"
    if r.returncode == 0:
        return "Y"
    return "A" if len(labels) > 2 and (r.stdout or "").strip() == labels[2] else "N"


def kdialog(head, body, secs, run=subprocess.run, buttons=None):
    """Yes = Y, No = A, Cancel/Escape = N (without "always": Yes = Y, No = N). kdialog has no timeout:
    killed at the deadline (N)."""
    labels = _labels(buttons)
    text = f"{head}\n{body}\n\n{timeout_text(secs)}"
    if len(labels) > 2:
        cmd = ["kdialog", "--title", TITLE, "--warningyesnocancel", text,
               "--yes-label", labels[1], "--no-label", labels[2], "--cancel-label", labels[0]]
    else:
        cmd = ["kdialog", "--title", TITLE, "--warningyesno", text, "--yes-label", labels[1], "--no-label", labels[0]]
    try:
        r = run(cmd, capture_output=True, text=True, timeout=secs)
    except subprocess.TimeoutExpired:
        return "N"
    return {0: "Y", 1: "A" if len(labels) > 2 else "N"}.get(r.returncode, "N")


def linux_backends(which=shutil.which):
    return [b for b in ("zenity", "kdialog") if which(b)] + ["tk"]


# --- tkinter (Windows, Linux last resort) ---

def tk(head, body, secs, tkmod=None, buttons=None, guard=None):
    """Three buttons (two without "always"), n/y/a keys, Escape or closing → N, N after `secs`, with a
    live countdown. With a guard, Y and A need a real click or key: else "injected"."""
    labels = _labels(buttons)
    letters = LETTERS[:len(labels)]
    try:
        if tkmod is None:
            import tkinter as tkmod
        root = tkmod.Tk()
    except Exception:
        return "N"
    answer = ["N"]

    def done(letter, kind="click"):
        if guard is not None and letter != "N" and not accept(guard, kind):
            letter = "injected"
        answer[0] = letter
        root.destroy()

    def on_key(event):
        letter = (getattr(event, "char", "") or "").lower()
        if letter.upper() in letters:
            done(letter.upper(), "key")

    try:
        root.title(TITLE)
        root.resizable(False, False)
        root.attributes("-topmost", True)
        tkmod.Label(root, text=head, font="TkHeadingFont", justify="left", wraplength=520).pack(
            anchor="w", padx=16, pady=(14, 4))
        tkmod.Label(root, text=body, justify="left", wraplength=520).pack(anchor="w", padx=16)
        deadline = time.monotonic() + secs
        clock = tkmod.Label(root, text=f"{countdown_text(secs)}\n{progress_bar(secs, secs)}", justify="left")
        clock.pack(anchor="w", padx=16, pady=(8, 0))
        row = tkmod.Frame(root)
        row.pack(padx=16, pady=14, anchor="e")
        for label, letter in zip(labels, letters):
            tkmod.Button(row, text=label, command=lambda l=letter: done(l)).pack(side="left", padx=4)
        root.bind("<Key>", on_key)
        root.bind("<Escape>", lambda e: done("N"))
        root.protocol("WM_DELETE_WINDOW", lambda: done("N"))
        root.after(int(secs * 1000), lambda: done("N"))

        def tick():
            left = deadline - time.monotonic()
            clock.config(text=f"{countdown_text(left)}\n{progress_bar(left, secs)}")
            root.after(1000, tick)

        root.after(1000, tick)
        root.bell()
        root.lift()
        root.focus_force()
        if guard is not None:
            guard.source.start()
        root.mainloop()
    except Exception:
        return "N"
    finally:
        if guard is not None:
            try:
                guard.source.stop()
            except Exception:
                pass
    return "injected" if answer[0] == "injected" else _letter(answer[0])


TK_TICK_MS = 250
_TK_ANCHOR = {"w": "w", "c": "center", "e": "e"}


def _tk_families(fontmod, root):
    """(sans, mono) families of the Tk defaults (Segoe UI on Windows, the desktop font on Linux)."""
    out = []
    for name, fallback in (("TkDefaultFont", "Helvetica"), ("TkFixedFont", "Courier")):
        try:
            out.append(fontmod.nametofont(name, root=root).actual("family") or fallback)
        except Exception:
            out.append(fallback)
    return tuple(out)


def _tk_font_spec(families, size, bold, family):
    """Font tuple with a pixel size (negative), the scene's unit."""
    return (families[1] if family == "mono" else families[0], -int(round(size))) + (("bold",) if bold else ())


def _tk_measure(fontmod, root):
    """approval_view `measure` with the real Tk font metrics."""
    families, cache = _tk_families(fontmod, root), {}

    def measure(text, size, bold=False, family="sans"):
        k = (size, bold, family)
        if k not in cache:
            name, px = _tk_font_spec(families, size, bold, family)[:2]
            cache[k] = fontmod.Font(root, family=name, size=px, weight="bold" if bold else "normal")
        return cache[k].measure(text)
    measure.families = families
    return measure


def _shade(hexcolor, amount=0.15):
    r, g, b = (int(int(hexcolor[i:i + 2], 16) * (1 - amount)) for i in (1, 3, 5))
    return f"#{r:02x}{g:02x}{b:02x}"


def _tk_rrect(c, x, y, w, h, r, fill=None, stroke=None):
    r = max(0, min(r, w / 2, h / 2))
    if r <= 0:
        return c.create_rectangle(x, y, x + w, y + h, fill=fill or "", outline=stroke or "")
    pts = [x + r, y, x + w - r, y, x + w, y, x + w, y + r, x + w, y + h - r, x + w, y + h,
           x + w - r, y + h, x + r, y + h, x, y + h, x, y + h - r, x, y + r, x, y]
    return c.create_polygon(pts, smooth=True, fill=fill or "", outline=stroke or "")


def _tk_view_draw(c, scene, families, pressed=None):
    """Draw an approval_view display list on a tk Canvas."""
    c.delete("all")
    for it in scene:
        kind = it["kind"]
        if kind == "rect":
            c.create_rectangle(it["x"], it["y"], it["x"] + it["w"], it["y"] + it["h"], fill=it["fill"], outline="")
        elif kind in ("rrect", "button"):
            fill = it.get("fill")
            if kind == "button" and it["key"] == pressed and fill:
                fill = _shade(fill)
            _tk_rrect(c, it["x"], it["y"], it["w"], it["h"], it["r"], fill, it.get("stroke"))
        elif kind == "oval":
            r = it["r"]
            c.create_oval(it["cx"] - r, it["cy"] - r, it["cx"] + r, it["cy"] + r, fill=it["fill"], outline="")
        elif kind == "bar":
            _tk_rrect(c, it["x"], it["y"], it["w"], it["h"], it["r"], it["track"])
            if it["fraction"] > 0:
                _tk_rrect(c, it["x"], it["y"], max(it["h"], it["w"] * it["fraction"]), it["h"], it["r"], it["fill"])
        elif kind == "text" and it["text"]:
            c.create_text(it["x"], it["y"], text=it["text"], fill=it["color"],
                          font=_tk_font_spec(families, it["size"], it["bold"], it["family"]),
                          anchor=_TK_ANCHOR.get(it["anchor"], "w"))


def tk_view(request, secs, tkmod=None, guard=None, theme="light", clock=None):
    """Refined approval window drawing osl.approval_view on a tk Canvas: n/y/a keys (Escape → N; "a" only
    when "always" is offered), no default Enter button, a live countdown that ends in N after `secs`, above
    other windows. A button answers when pressed and released on it. With a guard, Y and A need a real click
    or key: else "injected". Raises BuildFailed before showing anything if the window cannot be built."""
    from browser_handler.osl import approval_view as av

    clock = clock or time.monotonic
    deadline = clock() + float(secs)
    answer, pressed, root = [], [None], None
    try:
        if tkmod is None:
            import tkinter as tkmod
            import tkinter.font  # noqa: F401
        root = tkmod.Tk()
        measure = _tk_measure(tkmod.font, root)
        w, h = av.natural_size(request, measure=measure)

        def current():
            return av.scene(request, theme, (w, h), left=max(0.0, deadline - clock()), total=float(secs),
                            measure=measure)

        offered = {it["key"] for it in current() if it["kind"] == "button"}
        bg = av.THEMES.get(theme, av.THEMES["light"])["bg"]
        root.title(TITLE)
        root.resizable(False, False)
        root.configure(bg=bg)
        root.attributes("-topmost", True)
        canvas = tkmod.Canvas(root, width=w, height=h, bg=bg, highlightthickness=0, borderwidth=0)
        canvas.pack()

        def redraw():
            _tk_view_draw(canvas, current(), measure.families, pressed[0])

        def done(letter, kind="click"):
            if answer:
                return
            if guard is not None and letter != "N" and not accept(guard, kind):
                letter = "injected"
            answer.append(letter)
            root.destroy()

        def on_key(event):
            if getattr(event, "keysym", "") == "Escape" or getattr(event, "char", "") == "\x1b":
                return done("N", "key")
            letter = (getattr(event, "char", "") or "").upper()
            if letter in offered:
                done(letter, "key")

        def on_press(event):
            pressed[0] = av.hit(current(), event.x, event.y)
            redraw()

        def on_release(event):
            key, down, pressed[0] = av.hit(current(), event.x, event.y), pressed[0], None
            redraw()
            if key is not None and key == down and key in offered:
                done(key)

        def tick():
            if answer:
                return
            if clock() >= deadline:
                return done("N")
            redraw()
            root.after(TK_TICK_MS, tick)

        canvas.bind("<ButtonPress-1>", on_press)
        canvas.bind("<ButtonRelease-1>", on_release)
        root.bind("<Key>", on_key)
        root.bind("<Escape>", lambda e: done("N", "key"))
        root.protocol("WM_DELETE_WINDOW", lambda: done("N"))
        root.after(int(float(secs) * 1000), lambda: done("N"))  # hard deadline even if a redraw fails
        root.after(TK_TICK_MS, tick)
        redraw()
        try:
            root.update_idletasks()
            root.geometry(f"{w}x{h}+{max(0, (root.winfo_screenwidth() - w) // 2)}"
                          f"+{max(0, (root.winfo_screenheight() - h) // 3)}")
        except Exception:
            pass
    except Exception as e:
        if root is not None:
            try:
                root.destroy()
            except Exception:
                pass
        raise BuildFailed(str(e)) from e

    if guard is not None:
        guard.source.start()
    try:
        root.bell()
        root.lift()
        root.focus_force()
        root.mainloop()
    except Exception:
        pass
    finally:
        if guard is not None:
            try:
                guard.source.stop()
            except Exception:
                pass
    a = answer[0] if answer else "N"
    return "injected" if a == "injected" else _letter(a)


def _tk_any(head, body, secs, tkmod=None, buttons=None, guard=None, request=None):
    """The refined tk window for a structured request; the plain tk dialog without one or if it cannot be
    built."""
    if request is not None:
        if buttons and len(buttons) < 3:
            request = dict(request, always=None)
        try:
            return tk_view(request, secs, tkmod=tkmod, guard=guard, theme=appearance())
        except BuildFailed:
            pass
    return tk(head, body, secs, tkmod=tkmod, buttons=buttons, guard=guard)


# --- Selection ---

def _tk_importable(tkmod):
    if tkmod is not None:
        return True
    try:
        import tkinter  # noqa: F401
        return True
    except Exception:
        return False


def ask_guarded(head, body, secs, platform=None, which=shutil.which, run=subprocess.run, tkmod=None, sound=True,
                buttons=None, make_guard=None, request=None):
    """(answer, guarded): N/Y/A from the human on this OS, or "injected" when the input guard rejected the
    Y/A. `guarded` tells whether the backend verified the input (the caller then asks the challenge for Y too
    when it did not). On Linux a backend that cannot start yields to the next; tkinter with the guard is
    preferred over zenity/kdialog. `request` is the structured content for the refined window
    (osl.approval_view); the text-only backends use head + body."""
    key = platform_key(platform)
    if make_guard is None:
        real = platform_key() == key  # a simulated platform has no real event source
        make_guard = lambda backend: globals()["make_guard"](backend) if real else None  # noqa: E731
    try:
        if key == "darwin":
            ans, guarded = macos_guarded(head, body, secs, run=run, sound=sound, buttons=buttons, request=request)
            return ("injected" if ans == "injected" else _letter(ans)), guarded
        if key == "windows":
            guard = make_guard("tkinter")
            return _tk_any(head, body, secs, tkmod=tkmod, buttons=buttons, guard=guard,
                           request=request), guard is not None
        guard = make_guard("tkinter") if _tk_importable(tkmod) else None
        if guard is not None:
            return _tk_any(head, body, secs, tkmod=tkmod, buttons=buttons, guard=guard, request=request), True
        for b in linux_backends(which):
            try:
                if b == "zenity":
                    return zenity(head, body, secs, run=run, buttons=buttons), False
                if b == "kdialog":
                    return kdialog(head, body, secs, run=run, buttons=buttons), False
                return _tk_any(head, body, secs, tkmod=tkmod, buttons=buttons, request=request), False
            except OSError:
                continue
    except Exception:
        pass
    return "N", False


def ask(head, body, secs, platform=None, which=shutil.which, run=subprocess.run, tkmod=None, sound=True,
        buttons=None):
    """N/Y/A from the human on this OS (a guard-rejected answer counts as N)."""
    ans, _ = ask_guarded(head, body, secs, platform=platform, which=which, run=run, tkmod=tkmod, sound=sound,
                         buttons=buttons)
    return ans if ans in LETTERS else "N"


if __name__ == "__main__":
    sys.exit(appkit_main())
