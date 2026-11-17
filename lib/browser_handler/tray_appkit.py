"""Tray icon on macOS: NSStatusItem (PyObjC) with SF symbols, attributed titles and colored session dots.
The menu is filled on open (menuNeedsUpdate_): rebuilding it while open delays the submenus.
Loads without PyObjC (only label() then): the model lives in menu.py and is tested there."""
import subprocess
import sys
import threading
import urllib.request
from pathlib import Path

from . import menu
from .menu import POLL, SEP, actions_file, cli_args, cli_cmd, latest_log, menu_model, read_status, title_for

try:
    import objc
    from AppKit import (NSApplication, NSApplicationActivateAllWindows, NSApplicationActivationPolicyAccessory,
                        NSColor, NSFont, NSFontAttributeName, NSForegroundColorAttributeName, NSImage, NSMenu,
                        NSMenuItem, NSRunningApplication, NSStatusBar, NSVariableStatusItemLength,
                        NSWorkspace)
    from Foundation import (NSMutableAttributedString, NSObject, NSRunLoop, NSRunLoopCommonModes,
                            NSTimer, NSURL)
except ImportError:
    objc = None


def label(x):
    """Title as shown: the ● stays and is painted with the session color (with_dot)."""
    return x["title"]


def notify(text):
    """macOS notification through osascript (arguments are passed, never interpolated into the script)."""
    script = "on run argv\ndisplay notification (item 1 of argv) with title \"browser-handler\"\nend run"
    try:
        subprocess.run(["osascript", "-e", script, text], capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def render(items):
    return menu.render(items, label)


if objc is not None:
    def symbol(name, desc):
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(name, desc)
        img.setTemplate_(True)
        return img

    def open_file(path):
        if path and Path(path).exists():
            NSWorkspace.sharedWorkspace().openURL_(NSURL.fileURLWithPath_(str(path)))

    def styled_info_title(title):
        """Applies color and visual hierarchy to informational rows to avoid macOS's unreadable gray."""
        reg = NSFont.menuFontOfSize_(0.0)
        bold = NSFont.boldSystemFontOfSize_(reg.pointSize() if reg else 13.0)
        label_c = NSColor.labelColor()
        secondary = NSColor.secondaryLabelColor()
        orange = NSColor.systemOrangeColor()
        red = NSColor.systemRedColor()

        def attr(font, color):
            return {NSFontAttributeName: font, NSForegroundColorAttributeName: color}

        if "EXPOSED" in title:
            return NSMutableAttributedString.alloc().initWithString_attributes_(title, attr(bold, red))
        if title.startswith("PAUSED:") or "waiting for approval:" in title:
            return NSMutableAttributedString.alloc().initWithString_attributes_(title, attr(bold, orange))
        if title.startswith("   "):
            s = NSMutableAttributedString.alloc().initWithString_attributes_(title, attr(reg, label_c))
            sep = title.find(" · ")
            if sep != -1:
                s.addAttributes_range_(attr(reg, secondary), (sep, len(title) - sep))
            return s
        if title.startswith("Others with a debugging port"):
            s = NSMutableAttributedString.alloc().initWithString_attributes_(title, attr(bold, label_c))
            paren = title.find(" (")
            if paren != -1:
                s.addAttributes_range_(attr(reg, secondary), (paren, len(title) - paren))
            return s
        return NSMutableAttributedString.alloc().initWithString_attributes_(title, attr(reg, secondary))

    SESSION_COLORS = {"red": "systemRedColor", "blue": "systemBlueColor", "green": "systemGreenColor",
                      "yellow": "systemYellowColor", "purple": "systemPurpleColor", "orange": "systemOrangeColor",
                      "pink": "systemPinkColor", "cyan": "systemCyanColor"}

    def with_dot(title, styled, color):
        """Paints the leading ● (after the indent) with the session color."""
        s = NSMutableAttributedString.alloc().initWithAttributedString_(styled)
        i, name = title.find(menu.DOT), SESSION_COLORS.get(color)
        if i != -1 and name:
            s.addAttribute_value_range_(NSForegroundColorAttributeName, getattr(NSColor, name)(), (i, 1))
        return s

    class Bar(NSObject):
        def init(self):
            self = objc.super(Bar, self).init()
            self.poller, self.busy, self.watcher = menu.Poller(), False, menu.Watcher()
            self.item = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
            self.menu = NSMenu.alloc().init()
            self.menu.setAutoenablesItems_(False)
            self.menu.setDelegate_(self)   # filled on open: rebuilding it while open delays the submenus
            self.item.setMenu_(self.menu)
            self.timer = NSTimer.timerWithTimeInterval_target_selector_userInfo_repeats_(POLL, self, "tick:", None, True)
            NSRunLoop.currentRunLoop().addTimer_forMode_(self.timer, NSRunLoopCommonModes)
            self.tick_(None)
            return self

        def tick_(self, _):
            state = read_status()
            self.watcher.check(state)
            if self.poller.update(state):
                self.rebuild()

        # --- actions (the CLI can take up to 20 s on start: off the main thread)
        @objc.python_method
        def run_cli(self, args):
            self.busy = True
            self.rebuild()

            def work():
                r = subprocess.run([*cli_cmd(), *args], capture_output=True, text=True, timeout=60)
                text = menu.cli_outcome(args, r.returncode, r.stdout, r.stderr)
                if text:
                    notify(text)
                self.busy = False
                self.performSelectorOnMainThread_withObject_waitUntilDone_("tick:", None, False)
                self.performSelectorOnMainThread_withObject_waitUntilDone_("redraw:", None, False)

            threading.Thread(target=work, daemon=True).start()

        def redraw_(self, _):
            self.rebuild()

        def act_(self, sender):
            action, arg = sender.representedObject()
            args = cli_args(action, arg)
            if args is not None:
                self.run_cli(args)
            elif action == "focus:":
                self.focus(*arg)
            elif action == "actions:":
                open_file(actions_file())
            elif action == "log:":
                open_file(latest_log())
            elif action == "quit:":
                NSApplication.sharedApplication().terminate_(None)

        @objc.python_method
        def focus(self, port, tid, bpid):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/json/activate/{tid}", timeout=2).read()
            except OSError:
                pass   # proxy older than /json/activate: at least bring its window to the front
            app = NSRunningApplication.runningApplicationWithProcessIdentifier_(bpid) if bpid else None
            if app:
                app.activateWithOptions_(NSApplicationActivateAllWindows)

        # --- menu
        @objc.python_method
        def fill(self, nsmenu, nodes):
            for x in nodes:
                if x == SEP:
                    nsmenu.addItem_(NSMenuItem.separatorItem())
                    continue
                title, action, arg, enabled, sub, color = x
                it = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, "act:" if action else None, "")
                if action:
                    it.setTarget_(self)
                    it.setRepresentedObject_((action, arg))
                if sub:
                    m = NSMenu.alloc().init()
                    m.setAutoenablesItems_(False)
                    self.fill(m, sub)
                    it.setSubmenu_(m)
                it.setEnabled_(enabled)
                if not action and not sub:
                    it.setAttributedTitle_(styled_info_title(title))
                if color:
                    it.setAttributedTitle_(with_dot(title, it.attributedTitle() or
                                                    NSMutableAttributedString.alloc().initWithString_(title),
                                                    color))
                nsmenu.addItem_(it)

        @objc.python_method
        def rebuild(self):
            btn = self.item.button()
            name, title, dimmed = title_for(self.poller.state)
            btn.setImage_(symbol(name, "browser-handler"))
            btn.setTitle_(title)
            try:
                btn.setAppearsDisabled_(dimmed)
            except AttributeError:
                pass

        def menuNeedsUpdate_(self, nsmenu):
            self.menu.removeAllItems()
            self.fill(self.menu, render(menu_model(self.poller.state, self.busy)))


def main():
    if objc is None:
        sys.exit("browser-handler-tray: the icon needs PyObjC (pyobjc-framework-Cocoa), which is missing")
    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)   # no Dock icon
    bar = Bar.alloc().init()  # noqa: F841 (kept alive by the run loop)
    app.run()
    return 0
