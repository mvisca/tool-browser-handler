"""CDP command gating: whitelist, human approval and action log."""
import asyncio
import json
import os
import re
import shutil
import signal
import time
from datetime import datetime
from pathlib import Path

import psutil

METHOD_RE = re.compile(r"^[A-Z][A-Za-z]+\.[A-Za-z]+\*?$")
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
REASONS = {"paused": PAUSED, "N": DENIED, "timeout": TIMEOUT}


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
        self._stamp = None
        self._exact = set()
        self._prefixes = []
        self._expires = {}
        self._reload()

    def _ttl_for(self, method):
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
                    times[e["method"]] = int(datetime.fromisoformat(e["ts"]).timestamp())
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
        raw_lines = self.path.read_text().splitlines()
        ttls, body = {}, []
        for raw in raw_lines:
            m_ttl = TTL_RE.match(raw.strip())
            if m_ttl:
                ttls[m_ttl.group(1)] = int(m_ttl.group(2))
            else:
                body.append(raw)

        approvals = None
        exact, prefixes, expires, out_lines = set(), [], {}, []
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
            if line.endswith("*"):
                prefixes.append(line[:-1])
            else:
                exact.add(line)

        if ttls != expires:
            dirty = True
        if dirty:
            self.path.write_text("\n".join(out_lines) + ("\n" if out_lines else ""))
            st = self.path.stat()
            stamp = (st.st_mtime_ns, st.st_size)
        self._exact, self._prefixes, self._expires, self._stamp = exact, prefixes, expires, stamp

    def allows(self, method):
        self._reload()
        ttl = self._ttl_for(method)
        if ttl == 0:
            return False
        if method in self._exact:
            return True
        strict = ttl == self.strict_ttl
        return any(
            method.startswith(p) and (not strict or self._ttl_for(p + "*") == self.strict_ttl)
            for p in self._prefixes
        )

    def list(self):
        self._reload()
        return [l.strip() for l in self.path.read_text().splitlines() if l.strip() and not l.strip().startswith("#")]

    def add(self, method):
        if not METHOD_RE.match(method or ""):
            raise ValueError(f"invalid method: {method!r}")
        ttl = self._ttl_for(method)
        if ttl == 0:
            raise ValueError(f"method cannot be persisted for security reasons: {method!r}")
        self._reload()
        if method in self._exact or (method.endswith("*") and method[:-1] in self._prefixes):
            return False
        text = self.path.read_text()
        now = int(self._now())
        with open(self.path, "a") as f:
            if text and not text.endswith("\n"):
                f.write("\n")
            if ttl is not None:
                f.write(f"# ttl {method} {int(now + ttl)}\n")
            f.write(method + "\n")
        self._reload()
        return True

    def remove(self, method):
        if not METHOD_RE.match(method or ""):
            raise ValueError(f"invalid method: {method!r}")
        self._reload()
        if method not in self._exact and not (method.endswith("*") and method[:-1] in self._prefixes):
            return False
        out = []
        for raw in self.path.read_text().splitlines():
            s = raw.strip()
            m_ttl = TTL_RE.match(s)
            if s == method or (m_ttl and m_ttl.group(1) == method):
                continue
            out.append(raw)
        self.path.write_text("\n".join(out) + ("\n" if out else ""))
        self._reload()
        return True


class ActionLog:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, instance, client, method, params, decision, ms):
        entry = {
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "instance": instance,
            "client": client,
            "method": method,
            "params": summary(params),
            "decision": decision,
            "ms": ms,
        }
        with open(self.path, "a") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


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
        return [{"method": m, "since": since} for m, (_, since) in self._open.items()]

    async def check(self, client, method, params):
        t0 = time.monotonic()
        if self.paused_path.exists():
            decision = "paused"
        elif self.whitelist.allows(method):
            decision = "whitelist"
        else:
            # Log on arrival: if the client leaves while waiting, it stays "cancelled"
            self.log.write(self.instance, client, method, params, "requested", 0)
            try:
                decision = await self._ask(method, params)
            except asyncio.CancelledError:
                ms = int((time.monotonic() - t0) * 1000)
                self.log.write(self.instance, client, method, params, "cancelled", ms)
                raise
        ms = int((time.monotonic() - t0) * 1000)
        self.log.write(self.instance, client, method, params, decision, ms)
        return REASONS.get(decision)

    async def _ask(self, method, params):
        # If a prompt is already open for this method, share its answer
        if method in self._open:
            return await asyncio.shield(self._open[method][0])
        fut = asyncio.get_running_loop().create_future()
        self._open[method] = (fut, datetime.now().astimezone().isoformat(timespec="seconds"))
        try:
            async with self._lock:
                # An earlier A may have added it to the whitelist while we waited our turn
                if self.whitelist.allows(method):
                    decision = "whitelist"
                else:
                    decision = await self._run_approver(method, params)
            fut.set_result(decision)
            return decision
        except BaseException:
            if not fut.done():
                fut.set_result("N")
            raise
        finally:
            self._open.pop(method, None)

    async def _run_approver(self, method, params):
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.approver_cmd, self.instance, method, summary(params),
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
        if proc.returncode != 0 or answer not in ("Y", "A"):
            return "N"
        if answer == "A":
            try:
                self.whitelist.add(method)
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
