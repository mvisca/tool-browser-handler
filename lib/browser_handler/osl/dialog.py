"""N/Y/A approval dialog per OS, with timeout. Every backend returns "N", "Y" or "A"; closing the
window, Escape, the timeout or any failure is "N".

- macOS: native AppKit dialog with n/y/a keys (in a subprocess: `python -m browser_handler.osl.dialog`),
  then AppleScript `display dialog` as fallback.
- Linux: zenity, then kdialog, then tkinter (the first one installed; if it cannot start, the next).
- Windows: tkinter (bundled with Python).

Backends take injectable `run` (subprocess.run-like), `which` and `tkmod` so they are testable anywhere.
"""
import os
import shutil
import subprocess
import sys

from browser_handler.osl import platform_key

TITLE = "browser-handler"
BUTTONS = ("N — deny", "Y — this time", "A — always")
LETTERS = ("N", "Y", "A")


def _letter(s):
    s = (s or "").strip()
    return s if s in LETTERS else "N"


# --- macOS ---

def applescript(plain, give_up):
    """AppleScript `display dialog` for the text (escaped as an AppleScript literal)."""
    text = plain.replace("\\", "\\\\").replace('"', '\\"')
    buttons = ", ".join(f'"{b}"' for b in BUTTONS)
    return (f'set r to display dialog "{text}" with title "{TITLE}" buttons {{{buttons}}} default button 1 '
            f'with icon caution giving up after {give_up}\n'
            'if gave up of r then return "N"\n'
            'return text 1 of (button returned of r)')


def macos(head, body, secs, run=subprocess.run, sound=True):
    if sound:
        try:
            subprocess.Popen(["afplay", "/System/Library/Sounds/Glass.aiff"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            pass
    lib = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, [lib, os.environ.get("PYTHONPATH")])))
    try:
        r = run([sys.executable, "-m", "browser_handler.osl.dialog", head, body, str(secs)],
                capture_output=True, text=True, timeout=secs + 10, env=env)
        ans = (r.stdout or "").strip()
        if ans in LETTERS:
            return ans
    except subprocess.TimeoutExpired:
        return "N"  # the human already saw a dialog: no second one
    except OSError:
        pass
    # Native dialog unavailable (no PyObjC, error): AppleScript.
    try:
        r = run(["osascript", "-e", applescript(f"{head}\n{body}", secs)],
                capture_output=True, text=True, timeout=secs + 10)
        return _letter(r.stdout) if r.returncode == 0 else "N"
    except (subprocess.TimeoutExpired, OSError):
        return "N"


def appkit(head, body, secs):
    """Native NSAlert with n/y/a keys (Escape → N), no default Enter button, aborted after `secs`."""
    from AppKit import (NSAlert, NSApplication, NSApplicationActivationPolicyAccessory, NSEvent,
                        NSKeyDownMask, NSModalPanelRunLoopMode, NSRunLoop, NSTimer)
    from Foundation import NSObject

    keys = {"n": 1000, "\x1b": 1000, "y": 1001, "a": 1002}  # runModal codes per button

    class BHDialogAbort(NSObject):
        def fire_(self, _):
            NSApplication.sharedApplication().abortModal()

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    alert = NSAlert.alloc().init()
    alert.setMessageText_(head)
    alert.setInformativeText_(body)
    alert.setAlertStyle_(1)  # warning
    for label in BUTTONS:
        alert.addButtonWithTitle_(label).setKeyEquivalent_("")

    def on_key(event):
        code = keys.get((event.charactersIgnoringModifiers() or "").lower())
        if code is None:
            return event
        app.stopModalWithCode_(code)
        return None

    monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(NSKeyDownMask, on_key)
    alert.window().setLevel_(3)  # above normal windows
    target = BHDialogAbort.alloc().init()
    timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(float(secs), target, "fire:", None, False)
    NSRunLoop.currentRunLoop().addTimer_forMode_(timer, NSModalPanelRunLoopMode)
    app.activateIgnoringOtherApps_(True)
    r = alert.runModal()
    NSEvent.removeMonitor_(monitor)
    return {1000: "N", 1001: "Y", 1002: "A"}.get(r, "N")


def appkit_main(argv=None):
    """`<headline> <body> <seconds>` → prints N/Y/A; exits 1 without output on error (AppleScript fallback)."""
    argv = sys.argv[1:] if argv is None else argv
    try:
        print(appkit(argv[0], argv[1], float(argv[2])))
    except Exception:
        return 1
    return 0


# --- Linux ---

def zenity(head, body, secs, run=subprocess.run):
    """Accept = Y, extra button = A, Cancel/close/timeout = N."""
    text = f"{head}\n{body}".replace("&", "&amp;").replace("<", "&lt;")  # Pango markup
    cmd = ["zenity", "--question", f"--title={TITLE}", f"--text={text}",
           f"--ok-label={BUTTONS[1]}", f"--cancel-label={BUTTONS[0]}", f"--extra-button={BUTTONS[2]}",
           f"--timeout={secs}"]
    try:
        r = run(cmd, capture_output=True, text=True, timeout=secs + 10)
    except subprocess.TimeoutExpired:
        return "N"
    if r.returncode == 0:
        return "Y"
    return "A" if (r.stdout or "").startswith("A —") else "N"


def kdialog(head, body, secs, run=subprocess.run):
    """Yes = Y, No = A, Cancel/Escape = N. kdialog has no timeout: killed at the deadline (N)."""
    cmd = ["kdialog", "--title", TITLE, "--warningyesnocancel", f"{head}\n{body}",
           "--yes-label", BUTTONS[1], "--no-label", BUTTONS[2], "--cancel-label", BUTTONS[0]]
    try:
        r = run(cmd, capture_output=True, text=True, timeout=secs)
    except subprocess.TimeoutExpired:
        return "N"
    return {0: "Y", 1: "A"}.get(r.returncode, "N")


def linux_backends(which=shutil.which):
    return [b for b in ("zenity", "kdialog") if which(b)] + ["tk"]


# --- tkinter (Windows, Linux last resort) ---

def tk(head, body, secs, tkmod=None):
    """Three buttons, n/y/a keys, Escape or closing → N, N after `secs`."""
    try:
        if tkmod is None:
            import tkinter as tkmod
        root = tkmod.Tk()
    except Exception:
        return "N"
    answer = ["N"]

    def done(letter):
        answer[0] = letter
        root.destroy()

    def on_key(event):
        letter = (getattr(event, "char", "") or "").lower()
        if letter in ("n", "y", "a"):
            done(letter.upper())

    try:
        root.title(TITLE)
        root.resizable(False, False)
        root.attributes("-topmost", True)
        tkmod.Label(root, text=head, font="TkHeadingFont", justify="left", wraplength=520).pack(
            anchor="w", padx=16, pady=(14, 4))
        tkmod.Label(root, text=body, justify="left", wraplength=520).pack(anchor="w", padx=16)
        row = tkmod.Frame(root)
        row.pack(padx=16, pady=14, anchor="e")
        for label, letter in zip(BUTTONS, LETTERS):
            tkmod.Button(row, text=label, command=lambda l=letter: done(l)).pack(side="left", padx=4)
        root.bind("<Key>", on_key)
        root.bind("<Escape>", lambda e: done("N"))
        root.protocol("WM_DELETE_WINDOW", lambda: done("N"))
        root.after(int(secs * 1000), lambda: done("N"))
        root.bell()
        root.lift()
        root.focus_force()
        root.mainloop()
    except Exception:
        return "N"
    return _letter(answer[0])


# --- Selection ---

def ask(head, body, secs, platform=None, which=shutil.which, run=subprocess.run, tkmod=None, sound=True):
    """N/Y/A from the human on this OS. On Linux, a backend that cannot start yields to the next."""
    key = platform_key(platform)
    try:
        if key == "darwin":
            return _letter(macos(head, body, secs, run=run, sound=sound))
        if key == "windows":
            return tk(head, body, secs, tkmod=tkmod)
        for b in linux_backends(which):
            try:
                if b == "zenity":
                    return zenity(head, body, secs, run=run)
                if b == "kdialog":
                    return kdialog(head, body, secs, run=run)
                return tk(head, body, secs, tkmod=tkmod)
            except OSError:
                continue
    except Exception:
        pass
    return "N"


if __name__ == "__main__":
    sys.exit(appkit_main())
