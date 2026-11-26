"""N/Y/A approval dialog per OS, with timeout. Every backend returns "N", "Y" or "A"; closing the
window, Escape, the timeout or any failure is "N".

- macOS: native AppKit dialog with n/y/a keys (in a subprocess: `python -m browser_handler.osl.dialog`),
  then AppleScript `display dialog` as fallback.
- Linux: tkinter with the input guard when X11 and the guard work, else zenity, kdialog, tkinter (the
  first one installed; if it cannot start, the next).
- Windows: tkinter (bundled with Python).

Input guard: with a `guard` (inputguard.Guard with a real event source) the tkinter and AppKit dialogs
check that Y and A come from real input; a rejected one is answered "injected". `ask_guarded` returns
(answer, guarded): guarded is False for backends without a guard (zenity, kdialog, AppleScript, Wayland).

Backends take injectable `run` (subprocess.run-like), `which` and `tkmod` so they are testable anywhere.
"""
import math
import os
import shutil
import subprocess
import sys
import time

from browser_handler.osl import platform_key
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


def macos(head, body, secs, run=subprocess.run, sound=True, buttons=None):
    """N/Y/A, or "injected"; use `macos_guarded` to know whether the input guard was in play."""
    return macos_guarded(head, body, secs, run=run, sound=sound, buttons=buttons)[0]


def macos_guarded(head, body, secs, run=subprocess.run, sound=True, buttons=None):
    if sound:
        try:
            subprocess.Popen(["afplay", "/System/Library/Sounds/Glass.aiff"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
    lib = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [lib, os.environ.get("PYTHONPATH")])))
    try:
        r = run([sys.executable, "-m", "browser_handler.osl.dialog", head, body, str(secs), *(buttons or ())],
                capture_output=True, text=True, timeout=secs + 10, env=env)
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


def appkit_main(argv=None):
    """`<headline> <body> <seconds> [labels…]` → prints N/Y/A (plus " guarded" when the input guard vouched
    for it) or "injected"; exits 1 without output on error (AppleScript fallback)."""
    argv = sys.argv[1:] if argv is None else argv
    try:
        guard = make_guard("appkit")
        ans = appkit(argv[0], argv[1], float(argv[2]), tuple(argv[3:]) or None, guard=guard)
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
            ans, guarded = macos_guarded(head, body, secs, run=run, sound=sound, buttons=buttons)
            return ("injected" if ans == "injected" else _letter(ans)), guarded
        if key == "windows":
            guard = make_guard("tkinter")
            return tk(head, body, secs, tkmod=tkmod, buttons=buttons, guard=guard), guard is not None
        guard = make_guard("tkinter") if _tk_importable(tkmod) else None
        if guard is not None:
            return tk(head, body, secs, tkmod=tkmod, buttons=buttons, guard=guard), True
        for b in linux_backends(which):
            try:
                if b == "zenity":
                    return zenity(head, body, secs, run=run, buttons=buttons), False
                if b == "kdialog":
                    return kdialog(head, body, secs, run=run, buttons=buttons), False
                return tk(head, body, secs, tkmod=tkmod, buttons=buttons), False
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
