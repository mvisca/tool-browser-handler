#!/usr/bin/env python3
"""Proof of concept for the input guard sources. Run by hand on a real machine.

  python3 scripts/guard_poc.py              # click and type: each event is judged hardware or injected
  python3 scripts/guard_poc.py --inject     # injects synthetic events itself and prints how they are judged
  python3 scripts/guard_poc.py --seconds 30 # listening time (default 20)

macOS opens a small window (events are seen by the app's own local monitor); Windows and X11 hooks are global.
--inject uses CGEventPost + osascript (macOS), SendInput (Windows), xdotool (X11). Expect: injected -> REJECT.
"""
import os
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))

from browser_handler.osl import guard_sources as gs  # noqa: E402
from browser_handler.osl.inputguard import Guard  # noqa: E402

seen = []


def judge(guard, src):
    for kind in ("click", "key"):
        while True:
            ev = src.take(kind)
            if ev is None:
                break
            v = guard.accept_click(ev) if kind == "click" else guard.accept_key(ev)
            label = "HARDWARE" if v else f"REJECT({v.reason})"
            detail = {"darwin": f"source_pid={ev.source_pid}", "win32": f"flags={ev.flags:#x}",
                      "linux": f"device={ev.device!r}"}[ev.platform]
            print(f"{kind:5} {label:18} {detail}", flush=True)
            seen.append((kind, bool(v)))


def inject_mac():
    import Quartz
    # CGEventPost: synthetic events carry this process as source PID once they hit the window's monitor.
    time.sleep(1.5)
    pos = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
    for t in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateMouseEvent(None, t, pos, 0))
    for down in (True, False):
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, Quartz.CGEventCreateKeyboardEvent(None, 0, down))
    # osascript (System Events) goes through a different path: report what it looks like.
    subprocess.run(["osascript", "-e", 'tell application "System Events" to key code 0'], timeout=10)
    subprocess.run(["osascript", "-e", 'tell application "System Events" to click at {%d, %d}' % (pos.x, pos.y)],
                   timeout=10)


def inject_win():
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    time.sleep(1.5)

    class MI(ctypes.Structure):
        _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("data", wintypes.DWORD),
                    ("flags", wintypes.DWORD), ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

    class KI(ctypes.Structure):
        _fields_ = [("vk", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]

    class U(ctypes.Union):
        _fields_ = [("mi", MI), ("ki", KI)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", U)]

    def send(i):
        u.SendInput(1, ctypes.byref(i), ctypes.sizeof(INPUT))
    for flag in (0x0002, 0x0004):  # left down/up
        send(INPUT(0, U(mi=MI(0, 0, 0, flag, 0, 0))))
    for flag in (0, 2):  # key down/up (vk 'A')
        send(INPUT(1, U(ki=KI(0x41, 0, flag, 0, 0))))


def inject_x11():
    time.sleep(1.5)
    subprocess.run(["xdotool", "click", "1"], timeout=10)
    subprocess.run(["xdotool", "key", "a"], timeout=10)


def run_mac(src, guard, args):
    import AppKit
    app = AppKit.NSApplication.sharedApplication()
    app.setActivationPolicy_(AppKit.NSApplicationActivationPolicyRegular)
    win = AppKit.NSWindow.alloc().initWithContentRect_styleMask_backing_defer_(
        ((200, 200), (360, 120)), AppKit.NSWindowStyleMaskTitled, AppKit.NSBackingStoreBuffered, False)
    win.setTitle_("guard_poc: click here and type")
    win.makeKeyAndOrderFront_(None)
    app.activateIgnoringOtherApps_(True)
    src.start()
    end = time.time() + args.seconds
    while time.time() < end:
        ev = app.nextEventMatchingMask_untilDate_inMode_dequeue_(
            AppKit.NSEventMaskAny, AppKit.NSDate.dateWithTimeIntervalSinceNow_(0.1), AppKit.NSDefaultRunLoopMode, True)
        if ev is not None:
            app.sendEvent_(ev)
        judge(guard, src)
    src.stop()


def run_global(src, guard, args):
    src.start()
    time.sleep(0.5)
    end = time.time() + args.seconds
    while time.time() < end:
        judge(guard, src)
        time.sleep(0.1)
    src.stop()


def main(argv):
    import argparse
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--inject", action="store_true")
    p.add_argument("--seconds", type=float, default=20)
    args = p.parse_args(argv)
    src = gs.make_source()
    if src is None:
        print("unsupported platform"); return 2
    backend = "appkit" if sys.platform == "darwin" else "tkinter"
    guard = Guard(backend=backend, env=dict(os.environ), source=src)
    av = guard.available()
    print(f"platform={guard.platform} available={bool(av)} {av.reason}")
    if not av:
        return 1
    if args.inject:
        args.seconds = min(args.seconds, 8)
        inj = {"darwin": inject_mac, "win32": inject_win, "linux": inject_x11}[guard.platform]
        threading.Thread(target=inj, daemon=True).start()
    (run_mac if guard.platform == "darwin" else run_global)(src, guard, args)
    hw = sum(1 for _, ok in seen if ok)
    print(f"summary: {len(seen)} events, {hw} hardware, {len(seen) - hw} rejected")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
