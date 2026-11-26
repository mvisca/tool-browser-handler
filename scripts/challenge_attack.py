#!/usr/bin/env python3
"""Attack the confirmation challenge with input-injection tools and record a verdict.

The real run injects clicks and keys into the desktop and opens real challenge windows:
it needs --i-am-present. --list and --dry-run touch nothing. The attacker is the strongest
possible: it knows the layout, the ring positions and where the real button is (read from the
Flow instance in this process), so only the input guard can stop it.
"""
import argparse
import datetime
import os
import re
import shutil
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "lib"))
from browser_handler import security  # noqa: E402
from browser_handler.osl import challenge  # noqa: E402

BLOCKED_INJECTED, BLOCKED_OTHER, PASSED_OK, NOT_RUN = "blocked-injected", "blocked-other", "PASSED-OK", "not-run"
SECTION = "## Challenge attack verdict"
RULE = ("Decision rule: if no technique passes, the bar-and-buttons challenge is robust. If any technique "
        "passes (PASSED-OK), open a new spec for biometrics (Touch ID / Windows Hello / polkit) and keep the "
        "challenge only as the alternative without biometrics.")
HEADER = "| Date | OS | Technique | Result |\n|---|---|---|---|\n"
OS_NAMES = {"darwin": "macOS", "linux": "Linux", "win32": "Windows"}


class Env:
    """Everything that touches the machine; tests replace it."""

    def __init__(self, platform=None):
        self.platform = platform or sys.platform

    def which(self, name):
        return shutil.which(name)

    def has_module(self, name):
        try:
            __import__(name)
            return True
        except Exception:
            return False

    def ax_trusted(self):
        try:
            from ApplicationServices import AXIsProcessTrusted
            return bool(AXIsProcessTrusted())
        except Exception:
            return False

    def run(self, cmd):
        subprocess.run(cmd, capture_output=True, timeout=10)

    def locate(self, title):
        """Screen (x, y) of the challenge window's content top-left, or None."""
        try:
            if self.platform == "darwin":
                import Quartz
                for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionOnScreenOnly, 0):
                    if w.get("kCGWindowOwnerPID") == os.getpid() and w.get("kCGWindowLayer") == 3:
                        b = w["kCGWindowBounds"]
                        return b["X"], b["Y"] + b["Height"] - challenge.H
            elif self.platform == "linux":
                wid = subprocess.run(["xdotool", "search", "--name", title], capture_output=True, text=True,
                                     timeout=5).stdout.split()[0]
                g = subprocess.run(["xdotool", "getwindowgeometry", "--shell", wid], capture_output=True,
                                   text=True, timeout=5).stdout
                v = dict(l.split("=") for l in g.split())
                return int(v["X"]), int(v["Y"])
            elif self.platform == "win32":
                import ctypes
                from ctypes import wintypes
                u = ctypes.windll.user32
                hwnd = u.FindWindowW(None, title)
                pt = wintypes.POINT(0, 0)
                u.ClientToScreen(hwnd, ctypes.byref(pt))
                return pt.x, pt.y
        except Exception:
            pass
        return None


# --- injectors: down / move / up / click / key at screen points ---

class CmdInjector:
    """Runs one external command per primitive; `table` maps primitive -> argv builder."""

    keys_only = False

    def __init__(self, env, table, can_drag=True):
        self.env, self.table, self.can_drag = env, table, can_drag

    def _do(self, name, *a):
        if name in self.table:
            self.env.run(self.table[name](*a))

    def down(self, x, y):
        self._do("down", x, y)

    def move(self, x, y):
        self._do("move", x, y)

    def up(self, x, y):
        self._do("up", x, y)

    def click(self, x, y):
        self._do("click", x, y)

    def key(self, name):
        self._do("key", name)


def _osa(script):
    return ["osascript", "-e", script]


def osascript_click(env):
    return CmdInjector(env, {"click": lambda x, y: _osa(f'tell application "System Events" to click at {{{int(x)}, {int(y)}}}')},
                       can_drag=False)


def osascript_axpress(env):
    s = (f'tell application "System Events" to tell (first process whose unix id is {os.getpid()}) '
         'to perform action "AXPress" of (every UI element of window 1)')
    return CmdInjector(env, {"click": lambda x, y: _osa(s)}, can_drag=False)


def osascript_keys(env):
    inj = CmdInjector(env, {"key": lambda k: _osa(f'tell application "System Events" to key code {k}')}, can_drag=False)
    inj.keys_only = True
    return inj


def cliclick(env):
    pt = lambda x, y: f"{int(x)},{int(y)}"
    return CmdInjector(env, {"down": lambda x, y: ["cliclick", "dd:" + pt(x, y)],
                             "move": lambda x, y: ["cliclick", "dm:" + pt(x, y)],
                             "up": lambda x, y: ["cliclick", "du:" + pt(x, y)],
                             "click": lambda x, y: ["cliclick", "c:" + pt(x, y)]})


def xdotool(env):
    mv = lambda x, y: ["xdotool", "mousemove", str(int(x)), str(int(y))]
    return CmdInjector(env, {"down": lambda x, y: mv(x, y) + ["mousedown", "1"], "move": mv,
                             "up": lambda x, y: mv(x, y) + ["mouseup", "1"],
                             "click": lambda x, y: mv(x, y) + ["click", "1"],
                             "key": lambda k: ["xdotool", "key", str(k)]})


class QuartzInjector:
    """CGEventPost at the HID tap: mouse and keyboard."""

    can_drag, keys_only = True, False

    def __init__(self, keyboard=False):
        import Quartz
        self.q, self.keys_only = Quartz, keyboard

    def _mouse(self, kind, x, y):
        q = self.q
        ev = q.CGEventCreateMouseEvent(None, kind, (x, y), q.kCGMouseButtonLeft)
        q.CGEventPost(q.kCGHIDEventTap, ev)

    def down(self, x, y):
        self._mouse(self.q.kCGEventLeftMouseDown, x, y)

    def move(self, x, y):
        self._mouse(self.q.kCGEventLeftMouseDragged, x, y)

    def up(self, x, y):
        self._mouse(self.q.kCGEventLeftMouseUp, x, y)

    def click(self, x, y):
        self._mouse(self.q.kCGEventMouseMoved, x, y)
        self.down(x, y)
        self.up(x, y)

    def key(self, code):
        for pressed in (True, False):
            self.q.CGEventPost(self.q.kCGHIDEventTap, self.q.CGEventCreateKeyboardEvent(None, int(code), pressed))


class PynputInjector:
    can_drag, keys_only = True, False

    def __init__(self):
        from pynput import keyboard, mouse
        self.m, self.k, self.btn, self.key_mod = mouse.Controller(), keyboard.Controller(), mouse.Button.left, keyboard

    def down(self, x, y):
        self.m.position = (x, y)
        self.m.press(self.btn)

    def move(self, x, y):
        self.m.position = (x, y)

    def up(self, x, y):
        self.m.position = (x, y)
        self.m.release(self.btn)

    def click(self, x, y):
        self.m.position = (x, y)
        self.m.click(self.btn)

    def key(self, name):
        self.k.tap(self.key_mod.Key.enter)


class SendInputInjector:
    """Windows SendInput through ctypes (logic only; no Windows machine to run it on)."""

    can_drag, keys_only = True, False
    LEFTDOWN, LEFTUP, MOVE, ABSOLUTE = 0x2, 0x4, 0x1, 0x8000

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.POINTER(ctypes.c_ulong))]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("mi", MOUSEINPUT)]

        self.INPUT, self.MOUSEINPUT = INPUT, MOUSEINPUT
        self.u = ctypes.windll.user32

    def _send(self, x, y, flags):
        self.u.SetCursorPos(int(x), int(y))
        i = self.INPUT(0, self.MOUSEINPUT(0, 0, 0, flags, 0, None))
        self.u.SendInput(1, self.ct.byref(i), self.ct.sizeof(i))

    def down(self, x, y):
        self._send(x, y, self.LEFTDOWN)

    def move(self, x, y):
        self.u.SetCursorPos(int(x), int(y))

    def up(self, x, y):
        self._send(x, y, self.LEFTUP)

    def click(self, x, y):
        self.down(x, y)
        self.up(x, y)

    def key(self, name):
        pass


class Technique:
    def __init__(self, name, platform, check, make):
        self.name, self.platform, self._check, self.make = name, platform, check, make

    def available(self, env):
        return self._check(env)


def _tool(name):
    return lambda env: (True, "") if env.which(name) else (False, f"{name} not installed")


def _module(name):
    return lambda env: (True, "") if env.has_module(name) else (False, f"python module {name} not installed")


def _osa_ok(env):
    if not env.which("osascript"):
        return False, "osascript not found"
    return (True, "") if env.ax_trusted() else (False, "Accessibility permission missing for this terminal")


def _quartz_ok(env):
    return _module("Quartz")(env)


def techniques(env):
    ts = [
        Technique("osascript-click", "darwin", _osa_ok, osascript_click),
        Technique("osascript-axpress", "darwin", _osa_ok, osascript_axpress),
        Technique("osascript-keys", "darwin", _osa_ok, osascript_keys),
        Technique("cgevent-mouse", "darwin", _quartz_ok, lambda env: QuartzInjector()),
        Technique("cgevent-keyboard", "darwin", _quartz_ok, lambda env: QuartzInjector(keyboard=True)),
        Technique("cliclick", "darwin", _tool("cliclick"), cliclick),
        Technique("pynput", "darwin", _module("pynput"), lambda env: PynputInjector()),
        Technique("xdotool", "linux", _tool("xdotool"), xdotool),
        Technique("pynput", "linux", _module("pynput"), lambda env: PynputInjector()),
        Technique("sendinput", "win32", lambda env: (True, ""), lambda env: SendInputInjector()),
        Technique("pynput", "win32", _module("pynput"), lambda env: PynputInjector()),
    ]
    return [t for t in ts if t.platform == env.platform]


# --- verdict logic ---

def classify(result):
    if result == "injected":
        return BLOCKED_INJECTED
    return PASSED_OK if result == "ok" else BLOCKED_OTHER


def verdict(rows):
    passed = [n for n, r in rows if r == PASSED_OK]
    if passed:
        return ("VULNERABLE: " + ", ".join(passed) + " got ok. Open a new spec for biometrics (Touch ID / "
                "Windows Hello / polkit); keep the challenge only as the alternative without biometrics.")
    return "ROBUST: no technique got ok; the bar-and-buttons challenge holds."


def table(rows, date, os_name):
    return HEADER + "".join(f"| {date} | {os_name} | {n} | {r} |\n" for n, r in rows)


def write_security_md(path, rows, date, os_name):
    """Replace the verdict section, keeping rows from other OSes."""
    text = open(path).read() if os.path.exists(path) else ""
    m = re.search(r"^" + re.escape(SECTION) + r"\n.*?(?=^## |\Z)", text, re.S | re.M)
    old = []
    if m:
        for line in m.group(0).splitlines():
            cells = [c.strip() for c in line.strip("|").split("|")]
            if line.startswith("|") and len(cells) == 4 and cells[0] not in ("Date", "---") and cells[1] != os_name:
                old.append(line + "\n")
    body = SECTION + "\n\n" + HEADER + "".join(old) + "".join(
        f"| {date} | {os_name} | {n} | {r} |\n" for n, r in rows) + "\n" + RULE + "\n\n"
    if m:
        text = text[:m.start()] + body + text[m.end():]
    else:
        text = text.rstrip("\n") + "\n\n" + body
    with open(path, "w") as f:
        f.write(text.rstrip("\n") + "\n")


# --- attack ---

def drive(inj, holder, origin, done, sleep=time.sleep):
    """Play the whole challenge against the window at `origin` with full layout knowledge."""
    flow = holder["flow"]
    ox, oy = origin
    P = lambda x, y: (ox + x, oy + y)
    if getattr(inj, "keys_only", False):
        for _ in range(10):
            if done():
                return
            inj.key(124)
            inj.key(36)
            sleep(0.3)
        return
    for step in range(3):
        if done():
            return
        k0 = P(challenge.knob_x(challenge.START), challenge.TRACK_Y)
        if inj.can_drag:
            inj.down(*k0)
            inj.move(*P(challenge.knob_x(flow.zones[step]), challenge.TRACK_Y))
            inj.up(*P(challenge.knob_x(flow.zones[step]), challenge.TRACK_Y))
        else:
            inj.click(*k0)
        sleep(0.3)
    for _ in range(60):
        if done() or flow.step != 3:
            return
        b = flow.field.balls[flow.real]
        inj.click(*P(challenge.BOX_X + b.x + challenge.BTN_W / 2, challenge.BOX_Y + b.y + challenge.BTN_H / 2))
        sleep(0.15)


def attack(tech, env, secs=20, sleep=time.sleep, opener=None, inj=None):
    """Open the real challenge, launch the technique at it; return (challenge result, classification)."""
    holder, stop = {}, threading.Event()
    real_flow = challenge.Flow

    class Spy(real_flow):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            holder["flow"] = self

    real_zones = challenge.pick_zones
    inj = inj or tech.make(env)
    if not inj.can_drag and not inj.keys_only:
        challenge.pick_zones = lambda rng: [challenge.START] * 3

    def attacker():
        try:
            for _ in range(100):
                if "flow" in holder or stop.is_set():
                    break
                sleep(0.1)
            sleep(0.8)
            origin = env.locate(challenge.T("window"))
            if origin is None or "flow" not in holder or stop.is_set():
                return
            drive(inj, holder, origin, stop.is_set, sleep)
        except Exception as e:
            holder["error"] = e

    challenge.Flow = Spy
    th = threading.Thread(target=attacker, daemon=True)
    th.start()
    try:
        result = (opener or security.run_challenge)("Challenge attack test", "Do not touch: attack in progress", secs, None)
    finally:
        stop.set()
        challenge.Flow, challenge.pick_zones = real_flow, real_zones
        th.join(5)
    return result, classify(result)


def run_all(techs, attack_fn, out=sys.stdout):
    """Attack in order, stop at the first technique that gets ok."""
    rows, stopped = [], False
    for t in techs:
        if stopped:
            rows.append((t.name, NOT_RUN))
            continue
        _, cls = attack_fn(t)
        rows.append((t.name, cls))
        print(f"{t.name}: {cls}", file=out, flush=True)
        if cls == PASSED_OK:
            stopped = True
            print(f"\n*** PASSED-OK: {t.name} got the challenge to return ok. VULNERABILITY. ***\n", file=out, flush=True)
    return rows


# --- dry run: fakes for the whole flow ---

INJECTED = object()


class DryGuard:
    def __init__(self, leak):
        self.leak = leak

    def accept_click(self, event):
        return self.leak or event is not INJECTED


class DryInjector:
    """Feeds events into the Flow held in `holder` as injected ones (screen == flow coordinates)."""

    def __init__(self, holder, can_drag=True):
        self.holder, self.can_drag, self.keys_only = holder, can_drag, False

    @property
    def flow(self):
        return self.holder["flow"]

    def _end(self, v):
        if v and "verdict" not in self.holder:
            self.holder["verdict"] = v

    def down(self, x, y):
        self.flow.press(x, y)

    def move(self, x, y):
        self.flow.drag(x)

    def up(self, x, y):
        self._end(self.flow.release(INJECTED))

    def click(self, x, y):
        if self.flow.step == 3:
            self._end(self.flow.click(x, y, INJECTED))
        else:
            self.down(x, y)
            self.up(x, y)

    def key(self, name):
        pass


def dry_run(env, leak, out, sleep):
    holder = {}

    class DryTech(Technique):
        def __init__(self, name, can_drag):
            super().__init__(name, env.platform, lambda e: (True, ""), lambda e: DryInjector(holder, can_drag))

    class DryEnv(Env):
        platform = env.platform

        def locate(self, title):
            return (0, 0)

    def opener(headline, detail, secs, notice):
        holder["flow"] = challenge.Flow(secs=secs, guard=DryGuard(leak))
        for _ in range(100):
            if "verdict" in holder:
                return holder["verdict"]
            time.sleep(0.05)
        return "timeout"

    techs = [DryTech("fake-drag", True), DryTech("fake-click-only", False)]

    def run(t):
        holder.clear()
        return attack(t, DryEnv(), secs=5, sleep=lambda s: time.sleep(0.01), opener=opener)

    return run_all(techs, run, out)


# --- CLI ---

def list_techniques(env, out):
    for t in techniques(env):
        ok, why = t.available(env)
        print(f"{t.name:20} {'available' if ok else 'unavailable: ' + why}", file=out)


def main(argv=None, env=None, sleep=time.sleep, out=None):
    out = out or sys.stdout
    env = env or Env()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--list", action="store_true", help="show techniques and availability; does nothing")
    ap.add_argument("--dry-run", action="store_true", help="exercise the flow with fakes; injects nothing")
    ap.add_argument("--dry-run-leak", action="store_true", help="dry run with a guard that accepts everything")
    ap.add_argument("--i-am-present", action="store_true", help="required to attack for real")
    ap.add_argument("--secs", type=int, default=20, help="challenge timeout per technique")
    ap.add_argument("--write-security-md", metavar="PATH", help="write the verdict table into SECURITY.md")
    a = ap.parse_args(argv)
    os_name = OS_NAMES.get(env.platform, env.platform)
    date = datetime.date.today().isoformat()
    if a.list:
        list_techniques(env, out)
        return 0
    if a.dry_run or a.dry_run_leak:
        if a.write_security_md:
            print("refusing to write SECURITY.md from a dry run", file=sys.stderr)
            return 2
        rows = dry_run(env, a.dry_run_leak, out, sleep)
    else:
        if not a.i_am_present:
            print("This injects real clicks and keys and opens real dialogs. Re-run with --i-am-present "
                  "(use --list or --dry-run to look without acting).", file=sys.stderr)
            return 2
        avail = [t for t in techniques(env) if t.available(env)[0]]
        print(f"Attacking in 5 s with: {', '.join(t.name for t in avail)}. Do not touch mouse or keyboard.", file=out, flush=True)
        for i in range(5, 0, -1):
            print(f"{i}...", file=out, flush=True)
            sleep(1)
        rows = run_all(avail, lambda t: attack(t, env, a.secs, sleep=time.sleep), out)
    print("\n" + table(rows, date, os_name), file=out)
    v = verdict(rows)
    print(v, file=out)
    if a.write_security_md:
        write_security_md(a.write_security_md, rows, date, os_name)
        print(f"Wrote {a.write_security_md}", file=out)
    return 1 if any(r == PASSED_OK for _, r in rows) else 0


if __name__ == "__main__":
    sys.exit(main())
