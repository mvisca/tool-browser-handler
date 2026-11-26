"""Approval of a CDP command by the human: plain-language text (what the assistant wants, what it means, how much
control it gets, how long an "always" lasts) and the N/Y/A dialog of the OS (osl.dialog). Usage:
  browser-handler-approve <instance> <method> <params-summary> [<site>]
Prints a letter on stdout and exits 0: N (deny), Y (this time), A (always). On any error: N.
Y and A must come from real input (osl.inputguard); A, and Y where the dialog has no guard (zenity, kdialog,
AppleScript, Wayland), also need the confirmation challenge. A failed one prints "N wrong" / "N injected".
Commands without a specific explanation are recorded in uncovered.md (see browser_handler.uncovered).
Variable: BROWSER_HANDLER_APPROVE_TIMEOUT (120 s; the dialog gives up 5 s earlier, minimum 5).
"""
import json
import os
import sys
import re
import time
from types import SimpleNamespace
from urllib.parse import urlsplit

from browser_handler import catalog, colors, gate, security, uncovered
from browser_handler.osl import dialog, paths

PERM_NAMES = {
    "videoCapture": "camera",
    "camera": "camera",
    "audioCapture": "microphone",
    "microphone": "microphone",
    "geolocation": "location (GPS)",
    "notifications": "notifications",
    "clipboardReadWrite": "read and write clipboard",
    "clipboard-read": "read clipboard",
    "clipboardSanitizedWrite": "write clipboard",
    "clipboard-write": "write clipboard",
    "displayCapture": "screen capture",
    "display-capture": "screen capture",
    "midi": "MIDI devices",
    "midiSysex": "MIDI devices (SysEx)",
    "sensors": "device sensors",
    "accelerometer": "accelerometer",
    "gyroscope": "gyroscope",
    "magnetometer": "magnetometer",
    "ambient-light-sensor": "light sensor",
    "backgroundSync": "background sync",
    "background-sync": "background sync",
    "periodicBackgroundSync": "periodic background sync",
    "backgroundFetch": "background fetch",
    "idleDetection": "idle detection",
    "idle-detection": "idle detection",
    "wakeLockScreen": "keep screen awake",
    "wakeLockSystem": "keep system awake",
    "screen-wake-lock": "keep screen awake",
    "storageAccess": "cross-site cookie access",
    "topLevelStorageAccess": "cross-site cookie access",
    "storage-access": "cross-site cookie access",
    "durableStorage": "persistent storage",
    "persistent-storage": "persistent storage",
    "localFonts": "local system fonts",
    "local-fonts": "local system fonts",
    "windowManagement": "window and screen management",
    "window-placement": "window and screen management",
    "paymentHandler": "payments",
    "protectedMediaIdentifier": "protected content (DRM)",
    "ProtectedMediaIdentifier": "protected content (DRM)",
    "capturedSurfaceControl": "control of captured window/tab",
    "speakerSelection": "speaker selection",
    "speaker-selection": "speaker selection",
    "keyboardLock": "keyboard lock",
    "pointerLock": "pointer lock",
    "handTracking": "hand tracking (VR/AR)",
    "vr": "virtual reality (VR)",
    "ar": "augmented reality (AR)",
    "localNetworkAccess": "local network access",
    "webPrinting": "direct printing",
    "smartCard": "smart card",
}
SETTING_VERBS = {
    "granted": "give a site access to",
    "denied": "block a site's access to",
    "prompt": "reset a site's permission to \"ask\" for",
}
MOUSE_TYPES = {"mousePressed": "press", "mouseReleased": "release", "mouseMoved": "move", "mouseWheel": "scroll"}
DAY = 86400
BROWSER_NAMES = {"chrome": "Chrome", "brave": "Brave", "chromium": "Chromium"}
SESSION_INSTANCE = re.compile(r"(chrome|brave|chromium)\.s([0-9]+)")


def fmt_perm(item):
    raw_name = (item.get("name") if isinstance(item, dict) else item) or "?"
    raw_name = str(raw_name)
    es = PERM_NAMES.get(raw_name)
    return f"{es} ({raw_name})" if es and es != raw_name else raw_name


def clip(v, n=200):
    v = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
    return v[:n] + ("…" if len(v) > n else "")


def dynamic_text(method, g):
    """(action, effect) of the methods whose text depends on the parameters."""
    if method == "Browser.grantPermissions":
        perms = g("permissions")
        items = [fmt_perm(x) for x in perms] if isinstance(perms, list) and perms else []
        return (f"give a site access to: {', '.join(items) if items else 'unspecified'}",
                "The site will be able to use it without asking you.")
    if method == "Browser.setPermission":
        verb = SETTING_VERBS.get(str(g("setting") or "granted"), f"set ({g('setting')}) the permission for")
        effect = ("The site will be able to use it without asking you." if (g("setting") or "granted") == "granted"
                  else "Your choice for that site changes.")
        return f"{verb}: {fmt_perm(g('permission') or '?')}", effect
    if method == "Browser.resetPermissions":
        return "reset all site permissions to \"ask\"", "Permissions you gave to sites are forgotten."
    return "change how downloads are handled", "Files can be saved to your computer without asking."


def details(method, p, raw, specific, site=None):
    """Meaningful parameters in plain words (never raw JSON for the known ones)."""
    if p is None:
        return [f"Details: {raw[:120]}"]
    g = p.get
    out = []
    if site:
        out.append(f"Site: {site}")
    elif g("origin"):
        out.append(f"Site: {g('origin')}")
    elif method == "Browser.grantPermissions":
        out.append("Site: all sites")
    for key, label in (("url", "Address"), ("expression", "Code"), ("functionDeclaration", "Code"),
                       ("text", "Text"), ("key", "Key"), ("downloadPath", "Folder"), ("behavior", "Behavior")):
        if g(key):
            out.append(f"{label}: {clip(g(key))}")
    if method == "Input.dispatchMouseEvent" and g("type"):
        at = f" at ({g('x')}, {g('y')})" if g("x") is not None and g("y") is not None else ""
        out.append(f"Action: {MOUSE_TYPES.get(g('type'), g('type'))}{at}")
    files = g("files") if isinstance(g("files"), list) else []
    if files:
        out.append("Files: " + ", ".join(str(f) for f in files[:3]) + ("…" if len(files) > 3 else ""))
    if g("latitude") is not None and g("longitude") is not None:
        out.append(f"Position: {g('latitude')}, {g('longitude')}")
    if not specific and not out:
        out += [f"{k}: {clip(v, 60)}" for k, v in list(p.items())[:3] if v not in ({}, [], "", None)]
    return out


def site_name(site):
    """Host (and port) of a site origin, for the dialog text."""
    return urlsplit(site).netloc or site


def duration(method, site=None):
    """(how long "always" lasts, sentence about it); the first is None when "always" is not offered."""
    ttl = gate.method_ttl(method)
    if ttl == 0:
        return None, "Asked every time — this is never remembered."
    where = f"on {site_name(site)} only" if site else "on any site"
    if ttl is None:
        return "until removed", f"\"A\" keeps this approved until you remove it, {where}."
    days = f"{ttl // DAY} day" + ("s" if ttl // DAY != 1 else "")
    return days, f"\"A\" keeps this approved for {days}, {where}."


def buttons_for(method, site=None):
    """Dialog labels: N, Y and (when it can be remembered) A with its real duration."""
    days, _ = duration(method)
    on = f" on {site_name(site)}" if site else ""
    labels = ("N — Deny", "Y — Only this time")
    if not days:
        return labels
    return labels + (f"A — {days.capitalize()}{on}" if days == "until removed" else f"A — For {days}{on}",)


def explain(inst, method, raw="", site=None):
    """Everything about a request: headline, body, and whether it had a specific explanation."""
    try:
        p = json.loads(raw) if raw else {}
    except ValueError:
        p = None
    p_dict = p if isinstance(p, dict) else {}
    recognized = True
    if method in catalog.DYNAMIC:
        action, effect = dynamic_text(method, p_dict.get)
        level, specific = catalog.DYNAMIC[method], True
    elif method in catalog.KNOWN:
        action, effect, level = catalog.KNOWN[method]
        specific = True
    else:
        action, effect, level, recognized = catalog.generic(method)
        specific = False
    control = f"Control granted:  {catalog.MARKS[level]} {level}" + ("" if recognized else " (unrecognized)")
    _, always = duration(method, site)
    info = details(method, p, raw, specific, site)
    lines = [effect, "", control, f"Browser: {inst}", *info, "", always, f"Technical: {method}"]
    return {"head": f"The assistant wants to {action}", "body": "\n".join(lines), "specific": specific,
            "recognized": recognized, "level": level, "action": action, "effect": effect, "details": info}


def session_identity(inst, env=None):
    """(name, hex color) of who asks: a session instance shows its session name (else the instance name) and its
    real Claude Code color, else its browser frame color, else gray; any other instance is gray."""
    m = SESSION_INSTANCE.fullmatch(inst)
    if not m:
        return inst, colors.NO_COLOR
    from browser_handler.cli.sessions import session_color_of, session_name_of
    cfg = SimpleNamespace(claude_sessions=paths.claude_sessions(env=env))
    pid = m.group(2)
    name = session_name_of(cfg, pid) or inst
    real = session_color_of(cfg, pid)
    if real not in colors.PALETTE:
        real = colors.read_frame_color(os.path.join(paths.data_dir(env=env), inst))
    return name, colors.PALETTE.get(real, colors.NO_COLOR)


def request(inst, method, raw="", site=None, env=None):
    """Structured request for the refined dialog (osl.approval_view)."""
    e = explain(inst, method, raw, site)
    days, _ = duration(method, site)
    browser = inst.split(".", 1)[0]
    name, color = session_identity(inst, env)
    level = e["level"]
    return {
        "head": e["head"], "effect": e["effect"],
        "details": [d for d in e["details"] if not (site and d.startswith("Site: "))],
        "level": level,
        "level_text": f"{catalog.MARKS[level]} {level.capitalize()} control" + (
            "" if e["recognized"] else " (unrecognized)"),
        "always": days,
        "browser": BROWSER_NAMES.get(browser, browser), "site": site_name(site) if site else "", "method": method,
        "session": name, "color": color,
    }


def describe(inst, method, raw="", site=None):
    """(headline, body) of the dialog. The summary arrives as truncated JSON."""
    e = explain(inst, method, raw, site)
    return e["head"], e["body"]


def give_up_seconds(env=None):
    """Seconds before the dialog gives up: timeout - 5, minimum 5 (invalid timeout: 120)."""
    t = (env if env is not None else os.environ).get("BROWSER_HANDLER_APPROVE_TIMEOUT", "120")
    t = int(t) if t.isascii() and t.isdigit() else 120
    return max(t - 5, 5)


def plain_text(inst, method, raw="", site=None):
    try:
        head, body = describe(inst, method, raw, site)
        return f"{head}\n{body}"
    except Exception:
        return f"{inst}\n\n{method}\n{raw}"


def ask_dialog(head, body, secs, buttons=None, request=None):
    """Show the N/Y/A dialog: (letter or "injected", whether the dialog had the input guard). Tests replace it."""
    return dialog.ask_guarded(head, body, secs, buttons=buttons, request=request)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        ans = _answer(argv)
    except Exception:
        ans = "N"
    print(ans if ans in ("N", "Y", "A", "N wrong", "N injected") else "N")
    return 0


def _answer(argv):
    if len(argv) < 2:
        return "N"
    inst, method, raw = argv[0], argv[1], argv[2] if len(argv) > 2 else ""
    site = argv[3] if len(argv) > 3 and argv[3] else None
    plain = plain_text(inst, method, raw, site)
    give_up = give_up_seconds()
    try:
        e = explain(inst, method, raw, site)
        if not e["specific"]:
            uncovered.record(method, inst, raw, e["action"], e["level"], e["recognized"])
        buttons = buttons_for(method, site)
    except Exception:
        buttons = None
    try:
        req = request(inst, method, raw, site)
    except Exception:
        req = None
    t0 = time.monotonic()
    head, _, body = plain.partition("\n")
    ans, guarded = ask_dialog(head, body, give_up, buttons=buttons, request=req)
    return _verify(ans, guarded, inst, method, give_up + 5 - (time.monotonic() - t0), req)


def _verify(ans, guarded, inst, method, left, req=None):
    """Apply the guard result and the challenge to the human's letter. The challenge shows the same session
    name and color as the dialog (from the structured request)."""
    what = f"{method} on {inst}"
    if ans == "injected":
        security.report("injected", what)
        return "N injected"
    if ans not in ("Y", "A"):
        return "N" if ans != "N" else ans
    if ans == "Y" and guarded:
        return "Y"
    req = req or {}
    result = security.confirm("Confirm approval", f"{ans} {what}", secs=max(left - 2, 15),
                              session=req.get("session"), color=req.get("color"))
    if result == "ok":
        return ans
    return f"N {result}" if result in ("wrong", "injected") else "N"


if __name__ == "__main__":
    sys.exit(main())
