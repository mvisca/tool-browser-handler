"""Approval of a CDP command by the human: readable text (what it does, risk, parameters) and the
N/Y/A dialog of the OS (osl.dialog). Usage:
  browser-handler-approve <instance> <method> <params-summary>
Prints a letter on stdout and exits 0: N (deny), Y (this time), A (always). On any error: N.
Variables: BROWSER_HANDLER_APPROVE_TIMEOUT (120 s; the dialog gives up 5 s earlier, minimum 5),
  BROWSER_HANDLER_APPROVE_DRYRUN=1 (no dialog: AppleScript to stderr and the letter from
  BROWSER_HANDLER_APPROVE_DRYRUN_ANSWER, default N).
"""
import json
import os
import sys

from browser_handler.osl import dialog

B, M, A = "low", "medium", "HIGH"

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
    "granted": "Grant",
    "denied": "Deny",
    "prompt": "Reset (ask)",
}


def fmt_perm(item):
    raw_name = (item.get("name") if isinstance(item, dict) else item) or "?"
    raw_name = str(raw_name)
    es = PERM_NAMES.get(raw_name)
    return f"{es} ({raw_name})" if es and es != raw_name else raw_name


def describe(inst, method, raw=""):
    """(headline, body) of the dialog. The summary arrives as truncated JSON."""
    dom, _, name = method.partition(".")
    try:
        p = json.loads(raw) if raw else {}
    except ValueError:
        p = None
    g = (p if isinstance(p, dict) else {}).get

    def describe_permissions():
        origin = f" on {g('origin')}" if g("origin") else ""
        if method == "Browser.grantPermissions":
            perms = g("permissions")
            items = [fmt_perm(x) for x in perms] if isinstance(perms, list) and perms else []
            lista = ", ".join(items) if items else "unspecified"
            return f"Grant permission for: {lista}{origin}"
        if method == "Browser.setPermission":
            perm = fmt_perm(g("permission") or "?")
            verb = SETTING_VERBS.get(str(g("setting") or "granted"), f"Set ({g('setting')})")
            return f"{verb} permission for: {perm}{origin}"
        return f"Reset browser permissions{origin}"

    files = g("files") if isinstance(g("files"), list) else []
    files_str = ", ".join(str(f) for f in files[:3]) + ("…" if len(files) > 3 else "")
    dl_extra = " → ".join(str(x) for x in (g("behavior"), g("downloadPath")) if x)
    geo_extra = f" ({g('latitude')}, {g('longitude')})" if g("latitude") is not None and g("longitude") is not None else ""

    # Method → (what it does, risk). Short sentences, in plain language.
    KNOWN = {
        "Page.navigate": (f"Open {g('url', 'an address')}", M),
        "Page.reload": ("Reload the page", M),
        "Page.createIsolatedWorld": ("Prepare an isolated world to run code", M),
        "Page.addScriptToEvaluateOnNewDocument": ("Inject code into every page that opens", A),
        "Page.captureScreenshot": ("Take a screenshot", B),
        "Page.getResourceTree": ("Read the page's resource list", B),
        "Runtime.evaluate": ("Run code in the page", A),
        "Runtime.callFunctionOn": ("Run code in the page", A),
        "Runtime.addBinding": ("Let the page notify the model", B),
        "Runtime.getIsolateId": ("Read an internal identifier", B),
        "Input.dispatchMouseEvent": (f"Use the mouse ({g('type', '?')})", M),
        "Input.dispatchKeyEvent": (f"Press a key ({g('key') or g('text') or '?'})", M),
        "Input.insertText": (f'Type "{g("text", "")}"', M),
        "Target.createTarget": ("Open a new tab", B),
        "Target.closeTarget": ("Close a tab", M),
        "Target.getDevToolsTarget": ("Read tab information", B),
        "Storage.getStorageKey": ("Read the site's storage key", B),
        "Network.setAttachDebugStack": ("Record where each request comes from", B),
        "Log.startViolationsReport": ("Report bad practices in the console", B),
        "Autofill.setAddresses": ("Load test addresses for autofill", B),
        "DOM.resolveNode": ("Locate an element on the page", B),
        "Accessibility.queryAXTree": ("Find elements via accessibility", B),
        "Browser.grantPermissions": (describe_permissions(), A),
        "Browser.setPermission": (describe_permissions(), A),
        "Browser.resetPermissions": (describe_permissions(), M),
        "Browser.setDownloadBehavior": (f"Configure file downloads{f' ({dl_extra})' if dl_extra else ''}", A),
        "Page.setDownloadBehavior": (f"Configure file downloads{f' ({dl_extra})' if dl_extra else ''}", A),
        "Page.handleFileChooser": ("Select local files from disk", A),
        "DOM.setFileInputFiles": (f"Upload local files: {files_str}" if files_str else "Upload local files to the page", A),
        "Emulation.setGeolocationOverride": (f"Simulate GPS location{geo_extra}", A),
        "Security.setIgnoreCertificateErrors": ("Ignore TLS/HTTPS certificate errors", A),
        "Security.setOverrideCertificateErrors": ("Intercept TLS/HTTPS certificate errors", A),
        "Security.handleCertificateError": ("Accept or reject an invalid TLS certificate", A),
        "Network.getCookies": ("Read session cookies", A),
        "Network.getAllCookies": ("Read all browser cookies", A),
    }
    if method in KNOWN:
        what, risk = KNOWN[method]
    elif dom in ("DeviceAccess", "BluetoothEmulation", "WebAuthn", "FedCm"):
        what, risk = (f"Access devices or credentials ({dom})", A)
    elif dom == "Fetch" and name != "disable":
        what, risk = ("Intercept or modify network traffic", A)
    elif dom in ("Storage", "DOMStorage", "IndexedDB") or "Cookie" in name or method.startswith(("Network.clear", "Network.delete")):
        what, risk = ("Read, modify or delete site cookies/data", A)
    elif name in ("enable", "disable"):
        what, risk = (f"{'Enable' if name == 'enable' else 'Disable'} {dom} monitoring", B)
    elif dom == "Debugger" and name.startswith("set"):
        what, risk = ("Adjust the debugger", B)
    elif name.startswith(("get", "query", "describe", "resolve")):
        what, risk = ("Read information", B)
    elif dom == "Emulation":
        what, risk = ("Simulate another device, network or location", B)
    elif method.startswith("Network.set"):
        what, risk = ("Change how the network behaves", M)
    else:
        what, risk = (f"Uncatalogued {dom} action", "?")
    out = [what, f"Risk {risk} · {inst}"]
    # Only meaningful parameters are shown (code, text, coordinates…), never "{}".
    if p is None:
        out.append(raw[:120])
    elif p and method not in ("Page.navigate",):
        for k, v in list(p.items())[:3]:
            v = v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
            out.append(f"{k}: {v[:60]}{'…' if len(v) > 60 else ''}")
    out.append(method)
    return out[0], f"{out[1]}\n\n" + "\n".join(out[2:])


def give_up_seconds(env=None):
    """Seconds before the dialog gives up: timeout - 5, minimum 5 (invalid timeout: 120)."""
    t = (env if env is not None else os.environ).get("BROWSER_HANDLER_APPROVE_TIMEOUT", "120")
    t = int(t) if t.isascii() and t.isdigit() else 120
    return max(t - 5, 5)


def plain_text(inst, method, raw=""):
    try:
        head, body = describe(inst, method, raw)
        return f"{head}\n{body}"
    except Exception:
        return f"{inst}\n\n{method}\n{raw}"


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        ans = _answer(argv)
    except Exception:
        ans = "N"
    print(ans if ans in ("N", "Y", "A") else "N")
    return 0


def _answer(argv):
    if len(argv) < 2:
        return "N"
    plain = plain_text(argv[0], argv[1], argv[2] if len(argv) > 2 else "")
    give_up = give_up_seconds()
    if os.environ.get("BROWSER_HANDLER_APPROVE_DRYRUN") == "1":
        print(dialog.applescript(plain, give_up), file=sys.stderr)
        return os.environ.get("BROWSER_HANDLER_APPROVE_DRYRUN_ANSWER", "N")
    head, _, body = plain.partition("\n")
    return dialog.ask(head, body, give_up)


if __name__ == "__main__":
    sys.exit(main())
