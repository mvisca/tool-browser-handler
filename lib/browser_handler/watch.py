"""Alert watcher: compares consecutive snapshots of the state and reports what changed outside the CLI/icon.

Alerts: proxy gone without `stop`, new debugging port from a foreign process, whitelist differing from the
signature the gate/CLI left (`whitelist.sig`), pause flag removed without a `resume` marker (`resumed`).
Sampling is cheap by design: the status the icon already read, a few stat() calls, and file reads only
when a stamp changed. `diff` is pure.
"""
import hashlib
import os
import time

STOP_WINDOW = 120    # s a stop marker excuses a vanished proxy (status reads can be slow)
STOPS_MAX = 50       # lines kept in the stops file


def rules_digest(text):
    """Digest of the effective whitelist rules (TTL comments, blank lines and order do not count)."""
    rules = sorted({ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith("#")})
    return hashlib.sha256("\n".join(rules).encode()).hexdigest()


def _sig_path(whitelist):
    return os.path.join(os.path.dirname(os.fspath(whitelist)), "whitelist.sig")


def _read(path):
    try:
        with open(path, errors="replace") as f:
            return f.read()
    except OSError:
        return None


def sign_whitelist(whitelist, text=None):
    """Record the current rules as the legitimate ones (after a CLI/gate/icon change)."""
    text = _read(whitelist) if text is None else text
    if text is None:
        return
    try:
        with open(_sig_path(whitelist), "w") as f:
            f.write(rules_digest(text))
    except OSError:
        pass


def whitelist_tampered(whitelist, text=None):
    """Digest of the current rules if they differ from the signature, else None (also when there is no signature)."""
    sig = _read(_sig_path(whitelist))
    text = _read(whitelist) if text is None else text
    if sig is None or text is None:
        return None
    digest = rules_digest(text)
    return digest if digest != sig.strip() else None


def sign_if_clean(whitelist, old_text, new_text):
    """Gate rewrites (TTL expiry): carry the signature over only if the old content was legitimate."""
    if whitelist_tampered(whitelist, old_text) is None:
        sign_whitelist(whitelist, new_text)


def mark_stop(state, name):
    """A legitimate stop (CLI, icon, session reaping): the vanished proxy must not alert."""
    path = os.path.join(os.fspath(state), "stops")
    lines = (_read(path) or "").splitlines()[-(STOPS_MAX - 1):] + [f"{name} {int(time.time())}"]
    try:
        os.makedirs(state, exist_ok=True)
        with open(path, "w") as f:
            f.write("\n".join(lines) + "\n")
    except OSError:
        pass


def mark_resume(state):
    """A legitimate resume: the pause flag removal must not alert."""
    try:
        os.makedirs(state, exist_ok=True)
        with open(os.path.join(os.fspath(state), "resumed"), "w") as f:
            f.write(str(time.time_ns()))
    except OSError:
        pass


def _stamp(path):
    try:
        st = os.stat(path)
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


class Sampler:
    """Builds snapshots from a status dict plus the state dir, re-reading files only when their stamp changes."""

    def __init__(self, state, now=time.time):
        self.state, self.now = os.fspath(state), now
        self._wl_key, self._wl = None, None
        self._stops_key, self._stops = None, []

    def _whitelist(self):
        wl = os.path.join(self.state, "whitelist")
        key = (_stamp(wl), _stamp(_sig_path(wl)))
        if key != self._wl_key:
            self._wl_key, self._wl = key, whitelist_tampered(wl)
        return self._wl

    def _stopped(self):
        path = os.path.join(self.state, "stops")
        key = _stamp(path)
        if key != self._stops_key:
            self._stops_key, self._stops = key, []
            for ln in (_read(path) or "").splitlines():
                name, _, ts = ln.rpartition(" ")
                if name and ts.isdigit():
                    self._stops.append((name, int(ts)))
        cutoff = self.now() - STOP_WINDOW
        return frozenset(n for n, ts in self._stops if ts >= cutoff)

    def sample(self, status):
        return {
            "instances": frozenset(i["name"] for i in status.get("instances", [])),
            "stopped": self._stopped(),
            "others": frozenset((o["pid"], o["addr"]) for o in status.get("others", [])),
            "paused": bool(status.get("paused")),
            "resume": _stamp(os.path.join(self.state, "resumed")),
            "whitelist": self._whitelist(),
        }


def diff(prev, cur):
    """[(kind, detail)] for what changed between two snapshots without a legitimate marker."""
    alerts = []
    if cur["whitelist"] is not None and (prev is None or cur["whitelist"] != prev["whitelist"]):
        alerts.append(("whitelist-changed", "the whitelist differs from what the CLI or the gate wrote"))
    if prev is None:
        return alerts
    for name in sorted(prev["instances"] - cur["instances"] - cur["stopped"]):
        alerts.append(("proxy-died", f"the proxy of {name} ended without a stop"))
    for pid, addr in sorted(cur["others"] - prev["others"]):
        alerts.append(("foreign-port", f"a foreign process (pid {pid}) opened a debugging port at {addr}"))
    if prev["paused"] and not cur["paused"] and cur["resume"] == prev["resume"]:
        alerts.append(("pause-removed", "the pause flag was removed without a resume"))
    return alerts
