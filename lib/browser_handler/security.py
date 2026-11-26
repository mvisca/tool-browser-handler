"""Security events around the human-confirmation controls: challenge runs, the security log, the pending
notice and the system notification.

State files (in the state dir): `security-events.jsonl` (one line per event: ts, kind, detail) and `notice`
(JSON: ts, kind, code), which the next challenge shows and an "ok" challenge removes.
"""
import json
import os
import secrets
import sys
from datetime import datetime

from browser_handler.osl import challenge, dialog, paths
from browser_handler.osl import notify as _notify
from browser_handler.osl.guard_sources import make_source
from browser_handler.osl.inputguard import Guard

RESULTS = ("ok", "wrong", "cancel", "timeout", "injected")
CHALLENGE_SECS = 60


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _state(env=None):
    return paths.state_dir(env)


def log_event(kind, detail, env=None):
    try:
        d = _state(env)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "security-events.jsonl"), "a") as f:
            f.write(json.dumps({"ts": _now(), "kind": kind, "detail": detail}, ensure_ascii=False) + "\n")
    except OSError:
        pass


def write_notice(kind, env=None):
    code = f"{secrets.randbelow(1000):03d}"
    try:
        d = _state(env)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "notice"), "w") as f:
            json.dump({"ts": _now(), "kind": kind, "code": code}, f)
    except OSError:
        pass


def read_notice(env=None):
    try:
        with open(os.path.join(_state(env), "notice")) as f:
            n = json.load(f)
        return n if isinstance(n, dict) else None
    except (OSError, ValueError):
        return None


def clear_notice(env=None):
    try:
        os.remove(os.path.join(_state(env), "notice"))
    except OSError:
        pass


def notice_text(env=None):
    """Text for the pending notice, with its code inside; None when there is none."""
    n = read_notice(env)
    if not n:
        return None
    what = "an injected click or key" if n.get("kind") == "injected" else "a failed confirmation"
    return f"Warning: {what} was blocked at {n.get('ts', '?')}. Code {n.get('code', '?')}"


def report(kind, detail, env=None, notifier=_notify.notify):
    """Record a failed confirmation. An injected one also leaves the pending notice and notifies the system."""
    log_event(kind, detail, env)
    if kind == "injected":
        write_notice(kind, env)
        notifier("browser-handler", f"Blocked an injected approval: {detail}")


def _challenge_guard():
    """Guard for the challenge window itself, or None when this system cannot tell real input apart."""
    g = dialog.make_guard("appkit" if sys.platform == "darwin" else "tkinter")
    return dialog.ClickGuard(g) if g is not None else None


def run_challenge(headline, detail, secs, notice, session=None, color=None):
    """Open the challenge window with its input guard (the single call tests replace); `session`/`color` name
    who asked, as in the approval dialog."""
    guard = _challenge_guard()
    if guard is not None:
        guard.source.start()
    try:
        return challenge.ask(headline, detail, secs, guard=guard, notice=notice, session=session, color=color)
    finally:
        if guard is not None:
            guard.source.stop()


def confirm(headline, detail, secs=CHALLENGE_SECS, env=None, notifier=_notify.notify, session=None, color=None):
    """Run the confirmation challenge and return its result; failures are reported, an "ok" clears the notice."""
    result = run_challenge(headline, detail, secs, notice_text(env), session=session, color=color)
    if result == "ok":
        clear_notice(env)
    elif result in ("wrong", "injected"):
        report(result, detail, env, notifier)
    return result
