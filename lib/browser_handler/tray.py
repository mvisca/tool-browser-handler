"""Entry point of the tray icon (browser-handler-tray): AppKit on macOS, pystray on Linux and Windows.
BROWSER_HANDLER_TRAY=pystray forces pystray on macOS (for trying it out).
Single instance: a second icon (autostart plus one started by hand) exits 0 at once."""
import os
import time

from .osl import paths, platform_key, single_instance


def frontend(platform=None, env=None):
    env = os.environ if env is None else env
    if platform_key(platform) == "darwin" and env.get("BROWSER_HANDLER_TRAY") != "pystray":
        return "appkit"
    return "pystray"


def _run_frontend():
    if frontend() == "appkit":
        from .tray_appkit import main as run
    else:
        from .tray_pystray import main as run
    return run()


def main():
    state = paths.state_dir()
    lock = single_instance.acquire(os.path.join(state, "menubar.lock"))
    if lock is None:
        try:
            with open(os.path.join(state, "menubar.log"), "a", encoding="utf-8") as log:
                log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} browser-handler-tray: another icon is "
                          f"already running; exiting (pid {os.getpid()})\n")
        except OSError:
            pass
        return 0
    try:
        return _run_frontend()
    finally:
        lock.close()


if __name__ == "__main__":
    raise SystemExit(main())
