"""Entry point of the tray icon (browser-handler-tray): AppKit on macOS, pystray on Linux and Windows.
BROWSER_HANDLER_TRAY=pystray forces pystray on macOS (for trying it out)."""
import os

from .osl import platform_key


def frontend(platform=None, env=None):
    env = os.environ if env is None else env
    if platform_key(platform) == "darwin" and env.get("BROWSER_HANDLER_TRAY") != "pystray":
        return "appkit"
    return "pystray"


def main():
    if frontend() == "appkit":
        from .tray_appkit import main as run
    else:
        from .tray_pystray import main as run
    return run()


if __name__ == "__main__":
    raise SystemExit(main())
