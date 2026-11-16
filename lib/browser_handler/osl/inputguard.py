"""Real-input guard: tells hardware input from injected input for approval controls.

Everything platform specific is data on an Event (filled by a platform event source) so the decision logic runs
on any host. The event sources themselves (NSEvent local monitor, WH_*_LL hooks, XInput2) are NOT implemented
here: they must produce Event objects and are only exercised on real hardware.
Source fields per platform:
  darwin: source_pid  = CGEvent kCGEventSourceUnixProcessID (0 = hardware)
  win32:  flags       = MSLLHOOKSTRUCT.flags (clicks) / KBDLLHOOKSTRUCT.flags (keys)
  linux:  device      = XInput2 source device name (XTEST virtual device = injected)
mouse_event = a hardware mouse event (down/up) was seen right before a button action.
"""
import sys
from dataclasses import dataclass

LLMHF_INJECTED = 0x01
LLMHF_LOWER_IL_INJECTED = 0x02
LLKHF_LOWER_IL_INJECTED = 0x02
LLKHF_INJECTED = 0x10

PLATFORMS = ("darwin", "win32", "linux")
# Dialog backends that expose per-event data; the others (zenity, kdialog, AppleScript) do not.
EVENT_BACKENDS = ("appkit", "tkinter")


@dataclass
class Event:
    kind: str  # "click" | "key"
    platform: str
    source_pid: int = 0
    flags: int = 0
    device: str = ""
    mouse_event: bool = True


class Verdict:
    def __init__(self, ok, reason=""):
        self.ok = ok
        self.reason = reason

    def __bool__(self):
        return self.ok

    def __repr__(self):
        return f"Verdict({self.ok}, {self.reason!r})"


def _injected(ev):
    if ev.platform == "darwin":
        return ev.source_pid != 0
    if ev.platform == "win32":
        mask = (LLKHF_INJECTED | LLKHF_LOWER_IL_INJECTED) if ev.kind == "key" else (
            LLMHF_INJECTED | LLMHF_LOWER_IL_INJECTED)
        return bool(ev.flags & mask)
    return "xtest" in ev.device.lower()


class Guard:
    def __init__(self, platform=None, env=None, backend="tkinter", source=None):
        self.platform = platform or sys.platform
        if self.platform.startswith("linux"):
            self.platform = "linux"
        self.env = {} if env is None else env
        self.backend = backend
        self.source = source  # optional: .probe() -> (ok, reason) from the real event source

    def available(self):
        if self.platform not in PLATFORMS:
            return Verdict(False, f"unsupported platform {self.platform}")
        if self.backend not in EVENT_BACKENDS:
            return Verdict(False, f"dialog backend {self.backend} does not expose input events")
        if self.platform == "linux":
            if self.env.get("XDG_SESSION_TYPE") == "wayland" or (
                    self.env.get("WAYLAND_DISPLAY") and not self.env.get("DISPLAY")):
                return Verdict(False, "Wayland does not allow telling injected input from real input")
            if not self.env.get("DISPLAY"):
                return Verdict(False, "no X11 display")
        if self.source is not None:
            ok, reason = self.source.probe()
            if not ok:
                return Verdict(False, reason)
        return Verdict(True)

    def _check(self, ev, kind):
        av = self.available()
        if not av:
            return Verdict(False, "unavailable")
        if ev.kind != kind or ev.platform != self.platform:
            return Verdict(False, "bad-event")
        if _injected(ev):
            return Verdict(False, "injected")
        if kind == "click" and not ev.mouse_event:
            return Verdict(False, "no-mouse-event")
        return Verdict(True)

    def accept_click(self, event):
        return self._check(event, "click")

    def accept_key(self, event):
        return self._check(event, "key")
