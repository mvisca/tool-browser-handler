"""Gating de comandos CDP: whitelist, aprobación humana y log de acciones."""
import asyncio
import json
import os
import re
import shutil
import signal
import time
from datetime import datetime
from pathlib import Path

METHOD_RE = re.compile(r"^[A-Z][A-Za-z]+\.[A-Za-z]+\*?$")

PAUSED = "humano al control (pausa)"
DENIED = "denegado por el humano"
TIMEOUT = "sin respuesta del humano (timeout)"
REASONS = {"paused": PAUSED, "N": DENIED, "timeout": TIMEOUT}


def summary(params):
    return json.dumps(params, ensure_ascii=False)[:300]


class Whitelist:
    def __init__(self, path, seed_path):
        self.path = Path(path)
        if not self.path.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(seed_path, self.path)
        self._stamp = None
        self._exact = set()
        self._prefixes = []
        self._reload()

    def _reload(self):
        # Relee solo si cambió (mtime + tamaño): la CLI u otras instancias lo editan
        st = self.path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        if stamp == self._stamp:
            return
        exact, prefixes = set(), []
        for line in self.path.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.endswith("*"):
                prefixes.append(line[:-1])
            else:
                exact.add(line)
        self._exact, self._prefixes, self._stamp = exact, prefixes, stamp

    def allows(self, method):
        self._reload()
        return method in self._exact or any(method.startswith(p) for p in self._prefixes)

    def add(self, method):
        if not METHOD_RE.match(method or ""):
            raise ValueError(f"método inválido: {method!r}")
        self._reload()
        if method in self._exact or (method.endswith("*") and method[:-1] in self._prefixes):
            return
        text = self.path.read_text()
        with open(self.path, "a") as f:
            if text and not text.endswith("\n"):
                f.write("\n")
            f.write(method + "\n")
        self._reload()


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
        self._open = {}  # método -> (Future, desde)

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
            # Deja rastro al llegar: si el cliente se va mientras espera, queda "cancelled"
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
        # Si ya hay consulta abierta para este método, comparte su respuesta
        if method in self._open:
            return await asyncio.shield(self._open[method][0])
        fut = asyncio.get_running_loop().create_future()
        self._open[method] = (fut, datetime.now().astimezone().isoformat(timespec="seconds"))
        try:
            async with self._lock:
                # Un A anterior pudo meterlo en la whitelist mientras esperábamos turno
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
                pass  # nombre de método raro: se aprueba esta vez, no se persiste
        return answer

    @staticmethod
    def _kill(proc):
        # Mata el grupo entero: el aprobador puede tener hijos (osascript, sleep)
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
