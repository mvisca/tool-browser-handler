"""Plain-language explanations of CDP commands for the approval dialog.

KNOWN maps a method to (what the assistant wants to do, what it means for the user, control level).
Methods missing here get a generic explanation (`generic`) and are recorded in `uncovered.md`
(see browser_handler.uncovered) so that someone can add them by hand.

Levels of control granted: LOW (looks, changes nothing), MEDIUM (acts in the page like the user),
HIGH (touches the user's data or computer, or runs code).
"""

LOW, MEDIUM, HIGH = "LOW", "MEDIUM", "HIGH"
MARKS = {LOW: "■□□", MEDIUM: "■■□", HIGH: "■■■"}

PAGE_CODE = "It can read and change anything you see there, including data you are logged in with."

KNOWN = {
    "Page.navigate": ("open a web address", "The page changes to another site.", MEDIUM),
    "Page.reload": ("reload the page", "Unsaved changes in the page may be lost.", MEDIUM),
    "Page.createIsolatedWorld": ("prepare a private space to run code in the page",
                                 "Needed before it can run code; nothing runs yet.", MEDIUM),
    "Page.addScriptToEvaluateOnNewDocument": (
        "run its own code in every page that opens",
        "That code runs on every page you open in this browser, before the page's own code.", HIGH),
    "Page.removeScriptToEvaluateOnNewDocument": ("stop running its own code in new pages",
                                                 "Removes code it injected earlier.", LOW),
    "Page.captureScreenshot": ("take a screenshot of the page",
                               "It sees what is on screen, including private information.", LOW),
    "Page.getResourceTree": ("list the files the page loads", "It only reads names; nothing changes.", LOW),
    "Page.bringToFront": ("bring a tab to the front", "That tab becomes the visible one.", LOW),
    "Page.setInterceptFileChooserDialog": ("take over the file-selection window",
                                           "File pickers will not open on screen; it will answer them.", MEDIUM),
    "Page.handleJavaScriptDialog": ("answer a pop-up message of the page",
                                    "It accepts or dismisses an alert the page is showing.", MEDIUM),
    "Page.handleFileChooser": ("choose files from your computer for the page",
                               "The chosen files are uploaded to the site.", HIGH),
    "Runtime.evaluate": ("run code inside the page", PAGE_CODE, HIGH),
    "Runtime.callFunctionOn": ("run code inside the page", PAGE_CODE, HIGH),
    "Runtime.addBinding": ("let the page send messages to the assistant", "Nothing changes in the page.", LOW),
    "Runtime.getIsolateId": ("read an internal browser identifier", "It only reads; nothing changes.", LOW),
    "Input.dispatchMouseEvent": ("use the mouse in the page", "It can press buttons and links as if you did.", MEDIUM),
    "Input.dispatchKeyEvent": ("press a key in the page", "It can type or trigger shortcuts as if you did.", MEDIUM),
    "Input.insertText": ("type text in the page", "The text goes into whatever field is selected.", MEDIUM),
    "Target.createTarget": ("open a new tab", "A new tab appears in the controlled browser.", LOW),
    "Target.closeTarget": ("close a tab", "Unsaved work in that tab may be lost.", MEDIUM),
    "Target.getDevToolsTarget": ("read tab information", "It only reads; nothing changes.", LOW),
    "Storage.getStorageKey": ("read the site's storage key", "It only reads; nothing changes.", LOW),
    "Network.setAttachDebugStack": ("record where each request comes from", "Only observes; nothing changes.", LOW),
    "Network.overrideNetworkState": ("simulate a different internet connection",
                                     "The page behaves as if it were offline or slow.", MEDIUM),
    "Network.emulateNetworkConditionsByRule": ("simulate a different internet connection",
                                               "The page behaves as if it were offline or slow.", MEDIUM),
    "Network.setUserAgentOverride": ("change how the browser introduces itself to sites",
                                     "Sites may show a different version of the page.", MEDIUM),
    "Network.getCookies": ("read the cookies of the site",
                           "Cookies can hold logins: with them someone can act as you.", HIGH),
    "Network.getAllCookies": ("read all the cookies of the browser",
                              "Cookies can hold logins: with them someone can act as you.", HIGH),
    "Log.startViolationsReport": ("report bad practices in the console", "Only observes; nothing changes.", LOW),
    "Autofill.setAddresses": ("load test addresses for autofill", "Only affects autofill suggestions.", LOW),
    "DOM.resolveNode": ("locate an element on the page", "It only reads; nothing changes.", LOW),
    "DOM.pushNodesByBackendIdsToFrontend": ("locate elements on the page", "It only reads; nothing changes.", LOW),
    "DOM.scrollIntoViewIfNeeded": ("scroll to an element", "The page scrolls; nothing else changes.", LOW),
    "DOM.markUndoableState": ("mark a point to undo page edits", "Nothing visible changes.", LOW),
    "DOM.setFileInputFiles": ("send files from your computer to the page",
                              "The chosen files are uploaded to the site.", HIGH),
    "Accessibility.queryAXTree": ("find elements through accessibility", "It only reads; nothing changes.", LOW),
    "Browser.setContentsSize": ("resize the page area of the window", "The window content changes size.", LOW),
    "Browser.setWindowBounds": ("move or resize the browser window", "The window changes place or size.", LOW),
    "CSS.setStyleSheetText": ("change the look of the page", "The page looks different; the site is not changed.", MEDIUM),
    "Emulation.setGeolocationOverride": ("fake the browser's location",
                                         "Sites will believe you are at that position.", HIGH),
    "Security.setIgnoreCertificateErrors": (
        "ignore website security certificate errors",
        "Sites with invalid security are accepted; the connection may not be private.", HIGH),
    "Security.setOverrideCertificateErrors": (
        "take over website security certificate errors",
        "It decides what happens with sites whose security is invalid.", HIGH),
    "Security.handleCertificateError": (
        "accept or reject a site with an invalid security certificate",
        "Accepting means the connection may not be private.", HIGH),
}

# Methods with a dynamic text (it depends on the parameters): approve.py builds the text, the level is here.
DYNAMIC = {
    "Browser.grantPermissions": HIGH,
    "Browser.setPermission": HIGH,
    "Browser.resetPermissions": MEDIUM,
    "Browser.setDownloadBehavior": HIGH,
    "Page.setDownloadBehavior": HIGH,
}


def generic(method):
    """(action, effect, level, recognized) for a method without a specific entry."""
    dom, _, name = method.partition(".")
    if dom in ("DeviceAccess", "BluetoothEmulation", "WebAuthn", "FedCm"):
        return (f"access devices or credentials ({dom})", "It may reach hardware or sign-in credentials.", HIGH, True)
    if dom == "Fetch" and name != "disable":
        return ("intercept or modify the traffic between the page and the internet",
                "It can read or alter what the page sends and receives.", HIGH, True)
    if dom in ("Storage", "DOMStorage", "IndexedDB") or "Cookie" in name or method.startswith(("Network.clear", "Network.delete")):
        return ("read, change or delete data stored by sites", "That can include logins and saved information.", HIGH, True)
    if name in ("enable", "disable"):
        return (f"turn {'on' if name == 'enable' else 'off'} {dom} monitoring", "Only observes; nothing changes.", LOW, True)
    if dom == "Debugger" and name.startswith("set"):
        return ("adjust the debugger", "Only affects debugging; the page is not changed.", LOW, True)
    if name.startswith(("get", "query", "describe", "resolve")):
        return (f"read information from the browser ({dom})", "It only reads; nothing changes.", LOW, True)
    if dom == "Emulation":
        return ("simulate another device, network or location", "Sites may behave differently.", MEDIUM, True)
    if method.startswith("Network.set"):
        return ("change how the network behaves", "Page requests may behave differently.", MEDIUM, True)
    return (f"do something we can't describe yet: \"{dom} {name}\"",
            "If unsure, deny — it will be reviewed later.", HIGH, False)
