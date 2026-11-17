"""CDP command gating: whitelist, human approval and action log."""
import asyncio
import json
import os
import re
import atexit
import shutil
import signal
import threading
import time
from datetime import datetime
from pathlib import Path

import psutil

from . import logrotate, watch

METHOD_RE = re.compile(r"^[A-Z][A-Za-z]+\.[A-Za-z]+\*?(@\S+)?$")
TTL_RE = re.compile(r"^#\s*ttl\s+(\S+)\s+(\d+)\s*$")
WRITE_TTL = 5 * 86400   # 5 days: writes and general interaction
STRICT_TTL = 1 * 86400  # 1 day: cookies/storage, Fetch interception, devices, GPS

NEVER_WHITELIST = {
    "Browser.grantPermissions",
    "Browser.setPermission",
    "Browser.setDownloadBehavior",
    "Page.setDownloadBehavior",
    "Page.handleFileChooser",
    "DOM.setFileInputFiles",
    "Security.setIgnoreCertificateErrors",
    "Security.setOverrideCertificateErrors",
    "Security.handleCertificateError",
}
NEVER_KEYWORDS = ("Permission", "Certificate", "Download", "FileInput", "FileChooser")

STRICT_DOMAINS = {
    "DeviceAccess", "BluetoothEmulation", "WebAuthn", "FedCm",
    "Fetch", "Storage", "DOMStorage", "IndexedDB",
}
STRICT_METHODS = {
    "Emulation.setGeolocationOverride",
}
STRICT_KEYWORDS = ("Cookie", "Credential", "Geolocation")

PAUSED = "human in control (paused)"
DENIED = "denied by the human"
TIMEOUT = "no answer from the human (timeout)"
REASONS = {"paused": PAUSED, "N": DENIED, "timeout": TIMEOUT, "wrong": DENIED, "injected": DENIED}
FAILED_CHALLENGE = ("wrong", "injected")


def make_key(method, site=None):
    return f"{method}@{site}" if site else method


def split_key(key):
    method, _, site = key.partition("@")
    return method, (site or None)


def summary(params):
    return json.dumps(params, ensure_ascii=False)[:300]


def method_ttl(method, seed=(), write_ttl=WRITE_TTL, strict_ttl=STRICT_TTL):
    if method in seed:
        return None
    dom, _, name = method.rstrip("*").partition(".")
    if (
        method in NEVER_WHITELIST
        or (name != "resetPermissions" and any(k in name for k in NEVER_KEYWORDS))
    ):
        return 0
    if dom in STRICT_DOMAINS or method in STRICT_METHODS or any(k in name for k in STRICT_KEYWORDS):
        return strict_ttl
    if name in ("enable", "disable") or name.startswith(("get", "query", "describe", "resolve")):
        return None
    return write_ttl


def is_write_method(method, seed=()):
    return method_ttl(method, seed) is not None


class Whitelist:
    def __init__(self, path, seed_path, ttl=WRITE_TTL, strict_ttl=STRICT_TTL, now_fn=time.time):
        self.path = Path(path)
        self.seed_path = Path(seed_path)
        self.ttl = ttl
        self.strict_ttl = strict_ttl
        self._now = now_fn
        self._seed = {
            l.strip() for l in self.seed_path.read_text().splitlines()
            if l.strip() and not l.strip().startswith("#")
        }
        if not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.seed_path, self.path)
            watch.sign_whitelist(self.path)
        self._stamp = None
        self._exact = set()
        self._prefixes = set()  # (prefix, site)
        self._expires = {}
        self._reload()

    def _ttl_for(self, key):
        method = split_key(key)[0]
        return method_ttl(method, self._seed, write_ttl=self.ttl, strict_ttl=self.strict_ttl)

    def _approval_times(self):
        actions = self.path.parent / "actions.jsonl"
        if not actions.exists():
            return {}
        times = {}
        try:
            for line in actions.read_text().splitlines():
                if '"A"' not in line:
                    continue
                e = json.loads(line)
                if e.get("decision") == "A" and "method" in e and "ts" in e:
                    times[make_key(e["method"], e.get("site"))] = int(datetime.fromisoformat(e["ts"]).timestamp())
        except Exception:
            pass
        return times

    def _reload(self):
        # Reload if it changed on disk or a TTL method expired
        now = int(self._now())
        st = self.path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        if stamp == self._stamp and not any(exp <= now for exp in self._expires.values()):
            return
        old_text = self.path.read_text()
        raw_lines = old_text.splitlines()
        ttls, body = {}, []
        for raw in raw_lines:
            m_ttl = TTL_RE.match(raw.strip())
            if m_ttl:
                ttls[m_ttl.group(1)] = int(m_ttl.group(2))
            else:
                body.append(raw)

        approvals = None
        exact, prefixes, expires, out_lines = set(), set(), {}, []
        dirty = False
        for raw in body:
            line = raw.strip()
            if not line or line.startswith("#"):
                out_lines.append(raw)
                continue
            ttl = self._ttl_for(line)
            if ttl == 0:
                dirty = True
                continue
            if ttl is not None:
                exp = ttls.get(line)
                max_exp = int(now + ttl)
                if exp is None:
                    if approvals is None:
                        approvals = self._approval_times()
                    exp = int(approvals.get(line, now) + ttl)
                    dirty = True
                elif exp > max_exp:
                    exp = max_exp
                    dirty = True
                if exp <= now:
                    dirty = True
                    continue
                expires[line] = exp
                out_lines.append(f"# ttl {line} {exp}")
            out_lines.append(line)
            method, site = split_key(line)
            if method.endswith("*"):
                prefixes.add((method[:-1], site))
            else:
                exact.add(line)

        if ttls != expires:
            dirty = True
        if dirty:
            new_text = "\n".join(out_lines) + ("\n" if out_lines else "")
            self.path.write_text(new_text)
            watch.sign_if_clean(self.path, old_text, new_text)
            st = self.path.stat()
            stamp = (st.st_mtime_ns, st.st_size)
        self._exact, self._prefixes, self._expires, self._stamp = exact, prefixes, expires, stamp

    def allows(self, method, site=None):
        self._reload()
        ttl = self._ttl_for(method)
        if ttl == 0:
            return False
        if method in self._exact or (site and make_key(method, site) in self._exact):
            return True
        strict = ttl == self.strict_ttl
        return any(
            method.startswith(p) and (ps is None or ps == site)
            and (not strict or self._ttl_for(p + "*") == self.strict_ttl)
            for p, ps in self._prefixes
        )

    def list(self):
        self._reload()
        return [l.strip() for l in self.path.read_text().splitlines() if l.strip() and not l.strip().startswith("#")]

    def _has(self, key):
        method, site = split_key(key)
        if method.endswith("*"):
            return (method[:-1], site) in self._prefixes
        return key in self._exact

    def add(self, method, site=None):
        key = make_key(method, site)
        if not METHOD_RE.match(method or "") or not METHOD_RE.match(key) or (site and "@" in site):
            raise ValueError(f"invalid method: {key!r}")
        ttl = self._ttl_for(key)
        if ttl == 0:
            raise ValueError(f"method cannot be persisted for security reasons: {method!r}")
        self._reload()
        if self._has(key):
            return False
        text = self.path.read_text()
        now = int(self._now())
        with open(self.path, "a") as f:
            if text and not text.endswith("\n"):
                f.write("\n")
            if ttl is not None:
                f.write(f"# ttl {key} {int(now + ttl)}\n")
            f.write(key + "\n")
        watch.sign_whitelist(self.path)
        self._reload()
        return True

    def remove(self, method, site=None):
        key = make_key(method, site)
        if not METHOD_RE.match(method or "") or not METHOD_RE.match(key) or (site and "@" in site):
            raise ValueError(f"invalid method: {key!r}")
        self._reload()
        if not self._has(key):
            return False
        out = []
        for raw in self.path.read_text().splitlines():
            s = raw.strip()
            m_ttl = TTL_RE.match(s)
            if s == key or (m_ttl and m_ttl.group(1) == key):
                continue
            out.append(raw)
        self.path.write_text("\n".join(out) + ("\n" if out else ""))
        watch.sign_whitelist(self.path)
        self._reload()
        return True


class ActionLog:
    """Full lines for human decisions; whitelisted calls are counted per second and method, without params."""
    FLUSH_AFTER = float(os.environ.get("BROWSER_HANDLER_LOG_FLUSH", "1.2"))  # seconds; tests shorten it

    def __init__(self, path, max_bytes=logrotate.MAX_BYTES, keep_days=logrotate.KEEP_DAYS):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max_bytes
        self.keep_days = keep_days
        self._lock = threading.RLock()
        self._pending = {}  # (second, instance, client, method, site) -> count
        self._timer = None
        atexit.register(self.flush)

    def _append(self, entries):
        logrotate.rotate_if_needed(self.path, self.max_bytes, self.keep_days)
        with open(self.path, "a") as f:
            for e in entries:
                f.write(json.dumps(e, ensure_ascii=False) + "\n")

    @staticmethod
    def _now():
        return datetime.now().astimezone().isoformat(timespec="seconds")

    def _drain(self, below=None):
        keys = [k for k in self._pending if below is None or k[0] < below]
        out = []
        for k in sorted(keys):
            ts, instance, client, method, site = k
            e = {"ts": ts, "instance": instance, "client": client, "method": method,
                 "decision": "whitelist", "count": self._pending.pop(k)}
            if site:
                e["site"] = site
            out.append(e)
        return out

    def flush(self):
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            out = self._drain()
            if out:
                self._append(out)

    def _timed_flush(self):
        with self._lock:
            self._timer = None
        self.flush()

    def write_whitelisted(self, instance, client, method, site=None):
        ts = self._now()
        with self._lock:
            out = self._drain(below=ts)
            if out:
                self._append(out)
            key = (ts, instance, client, method, site)
            self._pending[key] = self._pending.get(key, 0) + 1
            if self._timer is None:
                self._timer = threading.Timer(self.FLUSH_AFTER, self._timed_flush)
                self._timer.daemon = True
                self._timer.start()

    def write(self, instance, client, method, params, decision, ms, site=None):
        entry = {
            "ts": self._now(),
            "instance": instance,
            "client": client,
            "method": method,
            "params": summary(params),
            "decision": decision,
            "ms": ms,
        }
        if site:
            entry["site"] = site
        with self._lock:
            out = self._drain()  # keep the order: pending counts go before this line
            self._append(out + [entry])


class Gate:
    def __init__(self, instance, whitelist, log, approver_cmd, paused_path, timeout=120):
        self.instance = instance
        self.whitelist = whitelist
        self.log = log
        self.approver_cmd = list(approver_cmd)
        self.paused_path = Path(paused_path)
        self.timeout = timeout
        self._lock = asyncio.Lock()
        self._open = {}  # method -> (Future, since)

    @property
    def pending(self):
        return [{"method": split_key(k)[0], "since": since} for k, (_, since) in self._open.items()]

    async def check(self, client, method, params, site_of=None):
        t0 = time.monotonic()
        site = None
        asked = False  # a human was (or could have been) asked: that call keeps its full line
        if self.paused_path.exists():
            decision = "paused"
        elif self.whitelist.allows(method):
            decision = "whitelist"
        else:
            if site_of is not None:
                try:
                    site = await site_of() or None
                except Exception:
                    site = None  # unknown site: never more permissive
            if site is not None and self.whitelist.allows(method, site):
                decision = "whitelist"
            else:
                # Log on arrival: if the client leaves while waiting, it stays "cancelled"
                asked = True
                self.log.write(self.instance, client, method, params, "requested", 0, site=site)
                try:
                    decision = await self._ask(method, params, site)
                except asyncio.CancelledError:
                    ms = int((time.monotonic() - t0) * 1000)
                    self.log.write(self.instance, client, method, params, "cancelled", ms, site=site)
                    raise
        if decision == "whitelist" and not asked:
            self.log.write_whitelisted(self.instance, client, method, site=site)
            return None
        ms = int((time.monotonic() - t0) * 1000)
        self.log.write(self.instance, client, method, params, decision, ms, site=site)
        return REASONS.get(decision)

    async def _ask(self, method, params, site=None):
        # If a prompt is already open for this method and site, share its answer
        key = make_key(method, site)
        if key in self._open:
            return await asyncio.shield(self._open[key][0])
        fut = asyncio.get_running_loop().create_future()
        self._open[key] = (fut, datetime.now().astimezone().isoformat(timespec="seconds"))
        try:
            async with self._lock:
                # An earlier A may have added it to the whitelist while we waited our turn
                if self.whitelist.allows(method, site):
                    decision = "whitelist"
                else:
                    decision = await self._run_approver(method, params, site)
            fut.set_result(decision)
            return decision
        except BaseException:
            if not fut.done():
                fut.set_result("N")
            raise
        finally:
            self._open.pop(key, None)

    async def _run_approver(self, method, params, site=None):
        argv = [*self.approver_cmd, self.instance, method, summary(params)]
        if site:
            argv.append(site)
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True,
            )
        except OSError:
            return "N"
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), self.timeout)
        except asyncio.TimeoutError:
            self._kill(proc)
            await proc.wait()
            return "timeout"
        except BaseException:
            self._kill(proc)
            raise
        answer = out.decode(errors="replace").strip().upper()
        if proc.returncode == 0 and answer.startswith("N ") and answer[2:].strip().lower() in FAILED_CHALLENGE:
            return answer[2:].strip().lower()  # "N wrong" / "N injected": the confirmation failed
        if proc.returncode != 0 or answer not in ("Y", "A"):
            return "N"
        if answer == "A":
            try:
                self.whitelist.add(method, site)
            except ValueError:
                pass  # odd method name: approved this time, not persisted
        return answer

    @staticmethod
    def _kill(proc):
        # Kill the approver's whole tree: it may have children (dialog, osascript, zenity)
        try:
            root = psutil.Process(proc.pid)
            tree = root.children(recursive=True) + [root]
        except psutil.Error:
            tree = []
        for p in tree:
            try:
                p.kill()
            except psutil.Error:
                pass
        # POSIX: also the session group, for children already detached from the tree
        if hasattr(os, "killpg"):
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                pass
