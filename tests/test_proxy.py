import asyncio
import json
import os
import socket
import subprocess
import sys
import time

import aiohttp
import psutil
import pytest

from conftest import NEW_GROUP, REPO, TESTS, kill_pid, pid_alive, terminate

PROXY = REPO / "bin" / "browser-handler-proxy"
SEED = REPO / "share" / "whitelist.seed"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for(cond, timeout=10.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.05)
    return False


class Proxy:
    def __init__(self, state_dir, tmp_path, env=None, whitelist_extra=None, instance="default", extra=("--extra-flag",),
                 profile=None):
        self.state_dir = state_dir
        self.instance = instance
        self.port = free_port()
        self.approver_log = tmp_path / "approver.log"
        if whitelist_extra is not None:
            (state_dir / "whitelist").write_text(SEED.read_text() + "\n".join(whitelist_extra) + "\n")
        e = dict(os.environ)
        e.update({
            "BROWSER_HANDLER_STATE_DIR": str(state_dir),
            "BROWSER_HANDLER_LOG_FLUSH": "0.05",
            "BROWSER_HANDLER_APPROVER": str(TESTS / "fake_approver"),
            "FAKE_APPROVER_LOG": str(self.approver_log),
        })
        e.update(env or {})
        self.inst_file = state_dir / "instances" / f"{instance}.json"
        self.proc = subprocess.Popen(
            [sys.executable, str(PROXY), "--instance", instance, "--port", str(self.port),
             "--browser-bin", str(TESTS / "fake_browser.py"),
             "--profile-dir", str(profile or tmp_path / "profile"), "--", *extra],
            env=e, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **NEW_GROUP,
        )

    def wait_ready(self):
        ok = wait_for(lambda: self.inst_file.exists() or self.proc.poll() is not None)
        assert ok and self.inst_file.exists(), self.proc.stderr.read().decode() if self.proc.poll() is not None else "sin fichero de instancia"
        self.info = json.loads(self.inst_file.read_text())
        self.token = self.info["token"]
        self.base = f"http://127.0.0.1:{self.port}"
        self.ws_url = f"ws://127.0.0.1:{self.port}/devtools/browser/{self.token}"
        return self

    def stop(self):
        if self.proc.poll() is None:
            terminate(self.proc)
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        info = getattr(self, "info", None)
        if info and pid_alive(info["browser_pid"]):
            kill_pid(info["browser_pid"])

    def approver_calls(self):
        p = self.approver_log
        return p.read_text().splitlines() if p.exists() else []

    def log_lines(self):
        time.sleep(0.25)  # grouped whitelist lines are flushed after BROWSER_HANDLER_LOG_FLUSH
        p = self.state_dir / "actions.jsonl"
        if not p.exists():
            return []
        return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


@pytest.fixture
def make_proxy(state_dir, tmp_path):
    started = []

    def make(**kw):
        p = Proxy(state_dir, tmp_path, **kw)
        started.append(p)
        return p.wait_ready()

    yield make
    for p in started:
        p.stop()


class Client:
    def __init__(self, session, ws):
        self.session = session
        self.ws = ws
        self.events = []
        self.responses = {}

    async def send(self, id, method, params=None, sessionId=None):
        msg = {"id": id, "method": method, "params": params or {}}
        if sessionId:
            msg["sessionId"] = sessionId
        await self.ws.send_str(json.dumps(msg))

    async def recv_until(self, pred, timeout=10):
        async def loop():
            while True:
                m = await self.ws.receive()
                assert m.type == aiohttp.WSMsgType.TEXT, m
                data = json.loads(m.data)
                if "id" in data:
                    self.responses[data["id"]] = data
                else:
                    self.events.append(data)
                if pred(data):
                    return data
        return await asyncio.wait_for(loop(), timeout)

    async def call(self, id, method, params=None, sessionId=None, timeout=10):
        await self.send(id, method, params, sessionId)
        return await self.recv_until(lambda d: d.get("id") == id, timeout)

    async def close(self):
        await self.ws.close()
        await self.session.close()


async def connect(proxy):
    s = aiohttp.ClientSession()
    ws = await s.ws_connect(proxy.ws_url, max_msg_size=0)
    return Client(s, ws)


# --- Gating ---

async def test_whitelist_pasa_con_id_original(make_proxy):
    p = make_proxy()
    c = await connect(p)
    try:
        r = await c.call(42, "DOM.getDocument", {"depth": 1})
        assert r["result"]["echo"] == "DOM.getDocument"
        assert r["result"]["params"] == {"depth": 1}
    finally:
        await c.close()
    assert p.approver_calls() == []
    lines = p.log_lines()
    assert [(l["method"], l["decision"], l["client"]) for l in lines] == [("DOM.getDocument", "whitelist", "c1")]


async def test_aprobador_y_pasa_sin_tocar_whitelist(make_proxy, state_dir):
    p = make_proxy(env={"FAKE_ANSWER": "Y"})
    before = (state_dir / "whitelist").read_text()
    c = await connect(p)
    try:
        r = await c.call(1, "Page.navigate", {"url": "https://example.com"})
        assert r["result"]["echo"] == "Page.navigate"
    finally:
        await c.close()
    assert p.approver_calls() == ["Page.navigate"]
    assert p.log_lines()[-1]["decision"] == "Y"
    assert (state_dir / "whitelist").read_text() == before


async def test_aprobador_a_agrega_y_no_vuelve_a_consultar(make_proxy, state_dir):
    p = make_proxy(env={"FAKE_ANSWER": "A"})
    c = await connect(p)
    try:
        r = await c.call(1, "Page.navigate", {"url": "x"})
        assert "result" in r
        r = await c.call(2, "Page.navigate", {"url": "y"})
        assert "result" in r
    finally:
        await c.close()
    assert p.approver_calls() == ["Page.navigate"]
    assert "Page.navigate" in (state_dir / "whitelist").read_text().splitlines()
    assert [l["decision"] for l in p.log_lines()] == ["requested", "A", "whitelist"]


async def test_aprobador_n_deniega_y_no_llega(make_proxy):
    p = make_proxy(env={"FAKE_ANSWER": "N"}, whitelist_extra=["Test.*"])
    c = await connect(p)
    try:
        r = await c.call(7, "Page.navigate", {"url": "x"}, sessionId="S-9")
        assert r == {"id": 7, "sessionId": "S-9",
                     "error": {"code": -32000, "message": "browser-handler: denied by the human"}}
        # The next one does pass: the browser never saw the denied command (no stray response)
        r = await c.call(8, "DOM.getDocument")
        assert r["result"]["echo"] == "DOM.getDocument"
        assert 7 not in [x.get("id") for x in c.events]
    finally:
        await c.close()
    assert [l["decision"] for l in p.log_lines()[:2]] == ["requested", "N"]


async def test_aprobador_colgado_timeout(make_proxy):
    p = make_proxy(env={"FAKE_ANSWER": "hang", "BROWSER_HANDLER_APPROVE_TIMEOUT": "1"})
    c = await connect(p)
    try:
        t0 = time.monotonic()
        r = await c.call(1, "Page.navigate", {"url": "x"})
        assert time.monotonic() - t0 < 5
        assert r["error"]["message"] == "browser-handler: no answer from the human (timeout)"
    finally:
        await c.close()
    assert [l["decision"] for l in p.log_lines()] == ["requested", "timeout"]


async def test_pausa_y_resume(make_proxy, state_dir):
    p = make_proxy()
    (state_dir / "paused").touch()
    c = await connect(p)
    try:
        r = await c.call(1, "DOM.getDocument")
        assert r["error"]["message"] == "browser-handler: human in control (paused)"
        async with aiohttp.ClientSession() as s:
            async with s.get(p.base + "/_browser-handler/state") as resp:
                st = await resp.json()
        assert st == {"paused": True, "pending": [], "clients": 1}
        (state_dir / "paused").unlink()
        r = await c.call(2, "DOM.getDocument")
        assert r["result"]["echo"] == "DOM.getDocument"
    finally:
        await c.close()
    assert [l["decision"] for l in p.log_lines()] == ["paused", "whitelist"]


async def test_state_muestra_pendientes(make_proxy):
    p = make_proxy(env={"FAKE_ANSWER": "hang", "BROWSER_HANDLER_APPROVE_TIMEOUT": "30"})
    c = await connect(p)
    try:
        await c.send(1, "Page.navigate", {"url": "x"})
        async with aiohttp.ClientSession() as s:
            for _ in range(100):
                async with s.get(p.base + "/_browser-handler/state") as resp:
                    st = await resp.json()
                if st["pending"]:
                    break
                await asyncio.sleep(0.05)
        assert [x["method"] for x in st["pending"]] == ["Page.navigate"]
        assert st["paused"] is False
    finally:
        await c.close()


async def test_comodin(make_proxy, state_dir):
    (state_dir / "whitelist").write_text("Network.get*\n")
    p = make_proxy()
    c = await connect(p)
    try:
        r = await c.call(1, "Network.getResponseBody", {"requestId": "r"})
        assert r["result"]["echo"] == "Network.getResponseBody"
    finally:
        await c.close()
    assert p.approver_calls() == []
    assert p.log_lines()[0]["decision"] == "whitelist"


# --- Multiplexing ---

async def test_dos_clientes_ids_que_colisionan(make_proxy):
    p = make_proxy()
    a, b = await connect(p), await connect(p)
    try:
        await a.send(1, "DOM.getDocument")
        await b.send(1, "Page.getFrameTree")
        ra = await a.recv_until(lambda d: d.get("id") == 1)
        rb = await b.recv_until(lambda d: d.get("id") == 1)
        assert ra["result"]["echo"] == "DOM.getDocument"
        assert rb["result"]["echo"] == "Page.getFrameTree"
    finally:
        await a.close()
        await b.close()
    assert sorted(l["client"] for l in p.log_lines()) == ["c1", "c2"]


async def test_eventos_por_session_id(make_proxy):
    p = make_proxy(whitelist_extra=["Test.*"])
    a, b = await connect(p), await connect(p)
    try:
        ra = await a.call(1, "Target.attachToTarget", {"targetId": "T1", "flatten": True})
        sa = ra["result"]["sessionId"]
        rb = await b.call(1, "Target.attachToTarget", {"targetId": "T2", "flatten": True})
        sb = rb["result"]["sessionId"]
        assert sa != sb

        # Event from b's session: only b
        await a.call(2, "Test.emit", {"method": "Page.loadEventFired", "sessionId": sb, "params": {"n": 1}})
        ev = await b.recv_until(lambda d: d.get("method") == "Page.loadEventFired")
        assert ev["sessionId"] == sb
        # Event from a's session: only a
        await b.call(2, "Test.emit", {"method": "Page.frameNavigated", "sessionId": sa})
        ev = await a.recv_until(lambda d: d.get("method") == "Page.frameNavigated")
        assert ev["sessionId"] == sa
        # No sessionId: to everyone
        await a.call(3, "Test.emit", {"method": "Target.targetCreated", "params": {"x": 1}})
        assert [e for e in a.events if e.get("method") == "Target.targetCreated"]
        await b.recv_until(lambda d: d.get("method") == "Target.targetCreated")
        # Sync: everything above has arrived
        await a.call(4, "DOM.getDocument")
        await b.call(4, "DOM.getDocument")
        assert not [e for e in a.events if e.get("method") == "Page.loadEventFired"]
        assert not [e for e in b.events if e.get("method") == "Page.frameNavigated"]
    finally:
        await a.close()
        await b.close()


async def test_attached_to_target_va_al_cliente_que_creo_el_target(make_proxy):
    # B enables auto-attach and then A creates the tab: the session belongs to A, not the last one to attach
    p = make_proxy(whitelist_extra=["Test.*", "Target.createTarget"])
    a, b = await connect(p), await connect(p)
    try:
        await a.call(1, "Target.setAutoAttach", {"autoAttach": True, "flatten": True, "waitForDebuggerOnStart": False})
        await b.call(1, "Target.setAutoAttach", {"autoAttach": True, "flatten": True, "waitForDebuggerOnStart": False})
        r = await a.call(2, "Target.createTarget", {"url": "about:blank"})
        tid = r["result"]["targetId"]
        att = [e for e in a.events if e.get("method") == "Target.attachedToTarget"]
        if not att:
            att = [await a.recv_until(lambda d: d.get("method") == "Target.attachedToTarget", timeout=3)]
        assert att[0]["params"]["targetInfo"]["targetId"] == tid
        sid = att[0]["params"]["sessionId"]

        await b.call(2, "Test.emit", {"method": "Page.loadEventFired", "sessionId": sid})
        ev = await a.recv_until(lambda d: d.get("method") == "Page.loadEventFired", timeout=3)
        assert ev["sessionId"] == sid
        r = await a.call(3, "Runtime.enable", sessionId=sid)
        assert r["sessionId"] == sid

        await a.call(4, "DOM.getDocument")
        await b.call(3, "DOM.getDocument")
        assert not [e for e in b.events if e.get("method") in ("Target.attachedToTarget", "Page.loadEventFired")]
    finally:
        await a.close()
        await b.close()


async def test_target_cerrado_libera_asociacion(make_proxy):
    # After closing the target created by A, an attachedToTarget with that targetId falls back to the current rule
    p = make_proxy(whitelist_extra=["Test.*", "Target.createTarget", "Target.closeTarget"])
    a, b = await connect(p), await connect(p)
    try:
        r = await a.call(1, "Target.createTarget", {"url": "about:blank"})
        tid = r["result"]["targetId"]
        await a.call(2, "Target.closeTarget", {"targetId": tid})
        await b.call(1, "Target.setAutoAttach", {"autoAttach": True, "flatten": True})
        await a.call(3, "Test.emit", {"method": "Target.attachedToTarget",
                                      "params": {"sessionId": "S-X", "targetInfo": {"targetId": tid}}})
        await b.recv_until(lambda d: d.get("method") == "Target.attachedToTarget", timeout=3)
        await a.call(4, "Test.emit", {"method": "Page.loadEventFired", "sessionId": "S-X"})
        await b.recv_until(lambda d: d.get("method") == "Page.loadEventFired", timeout=3)
        await a.call(5, "DOM.getDocument")
        assert not [e for e in a.events if e.get("method") == "Page.loadEventFired"]
    finally:
        await a.close()
        await b.close()


async def test_respuesta_con_session_id_vuelve_al_cliente(make_proxy):
    p = make_proxy()
    c = await connect(p)
    try:
        r = await c.call(1, "Target.attachToTarget", {"targetId": "T1", "flatten": True})
        sid = r["result"]["sessionId"]
        r = await c.call(2, "Runtime.enable", sessionId=sid)
        assert r["sessionId"] == sid and r["result"]["echo"] == "Runtime.enable"
    finally:
        await c.close()


async def test_orden_por_cliente(make_proxy):
    # The command awaiting approval doesn't let the next one overtake it in the pipe
    p = make_proxy(env={"FAKE_ANSWER": "Y"}, whitelist_extra=["Test.*"])
    c = await connect(p)
    try:
        await c.send(1, "Page.navigate", {"url": "x"})
        await c.send(2, "DOM.getDocument")
        r = await c.recv_until(lambda d: d.get("id") == 2)
        assert 1 in c.responses
    finally:
        await c.close()


# --- HTTP / security ---

async def test_ws_token_incorrecto_404(make_proxy):
    p = make_proxy()
    async with aiohttp.ClientSession() as s:
        for path in ("/devtools/browser/malo", "/devtools/browser/", "/devtools/page/x", "/json/new"):
            with pytest.raises(aiohttp.WSServerHandshakeError) as e:
                await s.ws_connect(f"ws://127.0.0.1:{p.port}{path}")
            assert e.value.status == 404
        async with s.get(p.base + "/nada") as r:
            assert r.status == 404


async def test_origin_ajeno_403(make_proxy):
    p = make_proxy()
    async with aiohttp.ClientSession() as s:
        with pytest.raises(aiohttp.WSServerHandshakeError) as e:
            await s.ws_connect(p.ws_url, headers={"Origin": "https://evil.com"})
        assert e.value.status == 403
        async with s.get(p.base + "/json/version", headers={"Origin": "https://evil.com"}) as r:
            assert r.status == 403
        async with s.get(p.base + "/json/version", headers={"Host": "evil.com"}) as r:
            assert r.status == 403
        async with s.get(p.base + "/json/version", headers={"Origin": "http://localhost:3000"}) as r:
            assert r.status == 200
        async with s.get(p.base + "/json/version", headers={"Host": f"localhost:{p.port}"}) as r:
            assert r.status == 200


async def test_json_version_y_list(make_proxy):
    p = make_proxy()
    async with aiohttp.ClientSession() as s:
        async with s.get(p.base + "/json/version") as r:
            v = await r.json()
        async with s.get(p.base + "/json/list") as r:
            lst = await r.json()
    assert v["webSocketDebuggerUrl"] == p.ws_url
    assert v["Browser"] == "FakeChrome/1.0"
    assert v["Protocol-Version"] == "1.3"
    assert v["User-Agent"] == "Fake"
    assert v["V8-Version"] == "1.0"
    assert v["WebKit-Version"] == "x"
    assert lst == [{"id": "T1", "type": "page", "title": "Fake", "url": "about:blank"}]
    # Internal commands: neither gate nor log
    assert p.log_lines() == []


# --- Lifecycle ---

async def test_fichero_de_instancia(make_proxy, tmp_path, state_dir):
    p = make_proxy()
    info = p.info
    assert set(info) == {"name", "port", "pid", "browser_pid", "profile_dir", "browser_bin", "token", "started"}
    # On Windows a venv's python.exe is a launcher: the proxy is its child, not the Popen pid
    mine = {p.proc.pid, *(c.pid for c in psutil.Process(p.proc.pid).children(recursive=True))}
    assert info["name"] == "default" and info["port"] == p.port and info["pid"] in mine
    assert info["profile_dir"] == str(tmp_path / "profile")
    assert info["browser_bin"] == str(TESTS / "fake_browser.py")
    assert pid_alive(info["browser_pid"])
    assert (state_dir / "default.browser.log").exists()
    p.stop()
    assert p.proc.returncode == 0
    assert not p.inst_file.exists()
    assert not list((state_dir / "instances").glob("*.tmp*"))


async def test_navegador_por_pipe_sin_puerto_cdp(make_proxy, tmp_path):
    # Security invariant: the browser only speaks CDP over the pipe; port flags in the extras are dropped
    argv_file = tmp_path / "argv.json"
    p = make_proxy(env={"FAKE_BROWSER_ARGV": str(argv_file)},
                   extra=("--extra-flag", "--remote-debugging-port=9222", "--remote-debugging-address=0.0.0.0"))
    argv = json.loads(argv_file.read_text())
    assert "--remote-debugging-pipe" in argv and "--extra-flag" in argv
    assert not [a for a in argv if a.startswith(("--remote-debugging-port", "--remote-debugging-address"))]
    c = await connect(p)
    try:
        r = await c.call(1, "Browser.getVersion")
        assert r["result"]["product"] == "FakeChrome/1.0"
    finally:
        await c.close()


async def test_navegador_muere_proxy_sale(make_proxy):
    p = make_proxy(whitelist_extra=["Test.*"])
    c = await connect(p)
    try:
        await c.send(1, "Test.exit")
        assert await asyncio.to_thread(wait_for, lambda: p.proc.poll() is not None)
        assert p.proc.returncode == 0
        assert not p.inst_file.exists()
        m = await asyncio.wait_for(c.ws.receive(), 5)
        assert m.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING)
    finally:
        await c.close()


async def test_sigterm_cierra_navegador(make_proxy):
    p = make_proxy()
    c = await connect(p)
    bpid = p.info["browser_pid"]
    terminate(p.proc)
    assert await asyncio.to_thread(p.proc.wait, 10) == 0
    assert wait_for(lambda: not pid_alive(bpid))
    assert not p.inst_file.exists()
    await c.close()


def test_puerto_ocupado_sale_3(state_dir, tmp_path):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        port = s.getsockname()[1]
        env = dict(os.environ, BROWSER_HANDLER_STATE_DIR=str(state_dir))
        proc = subprocess.run(
            [sys.executable, str(PROXY), "--instance", "default", "--port", str(port),
             "--browser-bin", str(TESTS / "fake_browser.py"), "--profile-dir", str(tmp_path / "p")],
            env=env, capture_output=True, timeout=15,
        )
    assert proc.returncode == 3
    assert not (state_dir / "default.browser.log").exists()
    assert not (state_dir / "instances" / "default.json").exists()


# --- Owner session's tab ---

async def test_pestana_de_sesion_con_nombre_oculta_a_clientes(state_dir, tmp_path):
    me = os.getpid()
    sessions = tmp_path / "claude-sessions"
    sessions.mkdir()
    (sessions / f"{me}.json").write_text(json.dumps({"pid": me, "name": "Mi sesión <1>"}))
    p = Proxy(state_dir, tmp_path, instance=f"chrome.s{me}", whitelist_extra=["Test.*"],
              env={"BROWSER_HANDLER_CLAUDE_SESSIONS": str(sessions), "BROWSER_HANDLER_OWNER_POLL": "0.2"})
    try:
        p.wait_ready()
        async with aiohttp.ClientSession() as s:
            async with s.get(p.base + "/_browser-handler/owner") as r:
                page = await r.text()
            async with s.get(p.base + "/json/list") as r:
                lst = await r.json()
        assert '<h1 id="n" style="font-family:Arial,sans-serif">Mi sesión &lt;1&gt;</h1>' in page
        # The initial one (T1) was closed and the session's (NT-1) is hidden: no work tab at launch
        assert lst == []
        c = await connect(p)
        try:
            # The first client that lists targets gets a blank page created on demand (NT-2)
            r = await c.call(1, "Target.getTargets")
            assert [t["targetId"] for t in r["result"]["targetInfos"]] == ["NT-2"]
            r = await c.call(2, "Target.closeTarget", {"targetId": "NT-1"})
            assert "reserved tab" in r["error"]["message"]
            await c.call(3, "Test.emit", {"method": "Target.targetInfoChanged",
                                          "params": {"targetInfo": {"targetId": "NT-1"}}})
            await c.call(4, "Test.emit", {"method": "Target.targetInfoChanged",
                                          "params": {"targetInfo": {"targetId": "NT-2"}}})
            changed = [e["params"]["targetInfo"]["targetId"] for e in c.events
                       if e.get("method") == "Target.targetInfoChanged"]
            assert changed == ["NT-2"]
        finally:
            await c.close()
        assert 'background:#e5484d' in page   # no /color yet: bar and favicon in the assigned frame color
        # Revalidation: a /rename and a /color are reflected without restarting
        (sessions / f"{me}.json").write_text(json.dumps({"pid": me, "name": "Renombrada", "sessionId": "sid",
                                                         "cwd": "/tmp/proj"}))
        proj = tmp_path / "projects" / "-tmp-proj"
        proj.mkdir(parents=True)
        (proj / "sid.jsonl").write_text('{"type":"agent-color","agentColor":"blue"}\n'
                                        '{"type":"agent-color","agentColor":"red"}\n')
        await asyncio.sleep(0.6)
        async with aiohttp.ClientSession() as s:
            async with s.get(p.base + "/_browser-handler/owner.json") as r:
                j = await r.json()
        assert (j["name"], j["color"], j["hex"]) == ("Renombrada", "red", "#e5484d")
        assert j["icon"].startswith("data:image/svg+xml,") and "%23e5484d" in j["icon"]
    finally:
        p.stop()


async def test_pestana_de_sesion_oculta_tambien_su_target_tab(state_dir, tmp_path):
    # puppeteer discovers with filter [{}]: if it sees the hidden tab's "tab" it waits for its page and hangs
    me = os.getpid()
    sessions = tmp_path / "claude-sessions"
    sessions.mkdir()
    (sessions / f"{me}.json").write_text(json.dumps({"pid": me, "name": "S"}))
    p = Proxy(state_dir, tmp_path, instance=f"chrome.s{me}",
              env={"BROWSER_HANDLER_CLAUDE_SESSIONS": str(sessions)})
    try:
        p.wait_ready()
        c = await connect(p)
        try:
            await c.call(1, "Target.setDiscoverTargets", {"discover": True, "filter": [{}]})
            created = [e["params"]["targetInfo"]["targetId"] for e in c.events
                       if e.get("method") == "Target.targetCreated"]
            assert sorted(created) == ["NT-2", "TAB-2"]
            r = await c.call(2, "Target.getTargets", {"filter": [{}]})
            assert sorted(t["targetId"] for t in r["result"]["targetInfos"]) == ["NT-2", "TAB-2"]
            r = await c.call(3, "Target.closeTarget", {"targetId": "TAB-1"})
            assert "reserved tab" in r["error"]["message"]
        finally:
            await c.close()
    finally:
        p.stop()


def owner_proxy(state_dir, tmp_path, **kw):
    me = os.getpid()
    sessions = tmp_path / "claude-sessions"
    sessions.mkdir(exist_ok=True)
    (sessions / f"{me}.json").write_text(json.dumps({"pid": me, "name": "S"}))
    return Proxy(state_dir, tmp_path, instance=f"chrome.s{me}",
                 env={"BROWSER_HANDLER_CLAUDE_SESSIONS": str(sessions)}, **kw)


async def test_pagina_de_trabajo_bajo_demanda_sin_aprobacion(state_dir, tmp_path):
    # Launch leaves only the session tab; the agent's first listing creates one blank page, without
    # asking the approver nor logging it, and later listings reuse it
    p = owner_proxy(state_dir, tmp_path, whitelist_extra=["Target.closeTarget", "Target.createTarget"])
    try:
        p.wait_ready()
        async with aiohttp.ClientSession() as s:
            async with s.get(p.base + "/json/list") as r:
                assert await r.json() == []
        a = await connect(p)
        try:
            await a.call(1, "Target.setDiscoverTargets", {"discover": True})
            created = [e["params"]["targetInfo"]["targetId"] for e in a.events
                       if e.get("method") == "Target.targetCreated"]
            assert created == ["NT-2"]
            r = await a.call(2, "Target.getTargets")
            assert [t["targetId"] for t in r["result"]["targetInfos"]] == ["NT-2"]
        finally:
            await a.close()
        b = await connect(p)
        try:
            r = await b.call(1, "Target.getTargets")
            assert [t["targetId"] for t in r["result"]["targetInfos"]] == ["NT-2"]
            # If the agent closes its last page, the next listing gets a new one
            await b.call(2, "Target.closeTarget", {"targetId": "NT-2"})
            r = await b.call(3, "Target.getTargets")
            assert [t["targetId"] for t in r["result"]["targetInfos"]] == ["NT-3"]
            # new_page still works and the owner tab stays hidden
            r = await b.call(4, "Target.createTarget", {"url": "about:blank"})
            assert r["result"]["targetId"] == "NT-4"
            r = await b.call(5, "Target.getTargets")
            assert [t["targetId"] for t in r["result"]["targetInfos"]] == ["NT-3", "NT-4"]
        finally:
            await b.close()
        assert p.approver_calls() == []
        # Only the client's own new_page is in the action log, not the proxy's internal creations
        assert sum(l.get("method") == "Target.createTarget" for l in p.log_lines()) <= 1
    finally:
        p.stop()


async def test_sin_pagina_bajo_demanda_si_la_puerta_deniega(state_dir, tmp_path):
    # Paused: the listing is denied and nothing is created behind the gate's back
    p = owner_proxy(state_dir, tmp_path)
    try:
        p.wait_ready()
        (state_dir / "paused").write_text("")
        c = await connect(p)
        try:
            r = await c.call(1, "Target.getTargets")
            assert "error" in r
        finally:
            await c.close()
        (state_dir / "paused").unlink()
        async with aiohttp.ClientSession() as s:
            async with s.get(p.base + "/json/list") as r:
                assert await r.json() == []
    finally:
        p.stop()


async def test_cliente_que_se_reconecta_recibe_los_targets_existentes(make_proxy):
    # Chrome only announces targets the first time on the shared pipe; the proxy repeats them to the rest
    p = make_proxy()
    a = await connect(p)
    await a.call(1, "Target.setDiscoverTargets", {"discover": True})
    assert [e["params"]["targetInfo"]["targetId"] for e in a.events
            if e.get("method") == "Target.targetCreated"] == ["T1"]
    await a.close()
    b = await connect(p)
    try:
        r = await b.call(1, "Target.setDiscoverTargets", {"discover": True})
        assert "error" not in r
        assert [e["params"]["targetInfo"]["targetId"] for e in b.events
                if e.get("method") == "Target.targetCreated"] == ["T1"]
    finally:
        await b.close()


async def test_instancia_sin_dueno_no_tiene_pestana_de_sesion(make_proxy):
    p = make_proxy()
    async with aiohttp.ClientSession() as s:
        async with s.get(p.base + "/_browser-handler/owner") as r:
            assert r.status == 404


async def test_activar_pestana(make_proxy):
    p = make_proxy()
    async with aiohttp.ClientSession() as s:
        async with s.get(p.base + "/json/activate/T1") as r:
            assert r.status == 200
        async with s.get(p.base + "/json/activate/NO-EXISTE") as r:
            assert r.status == 404


# --- Site of gated commands ---

def approver_sites(p):
    # FAKE_APPROVER_ARGS lines: "<instance> <method> [<site>]"
    return [l.split()[2] if len(l.split()) > 2 else None for l in p.approver_args.read_text().splitlines()]


def make_site_proxy(make_proxy, tmp_path, answer="A"):
    args = tmp_path / "approver.args"
    p = make_proxy(env={"FAKE_ANSWER": answer, "FAKE_APPROVER_ARGS": str(args)},
                   whitelist_extra=["Test.*", "Target.attachToTarget", "Target.getTargets"])
    p.approver_args = args
    return p


async def attach(c, tid="T1"):
    r = await c.call(90, "Target.attachToTarget", {"targetId": tid, "flatten": True})
    return r["result"]["sessionId"]


async def test_sitio_desde_url_u_origin_del_comando(make_proxy, tmp_path):
    p = make_site_proxy(make_proxy, tmp_path, "Y")
    c = await connect(p)
    try:
        await c.call(1, "Page.navigate", {"url": "https://Example.com:8443/a?b=1"})
        await c.call(2, "Storage.clearDataForOrigin", {"origin": "http://localhost:3000", "storageTypes": "all"})
    finally:
        await c.close()
    assert approver_sites(p) == ["https://example.com:8443", "http://localhost:3000"]
    assert [l.get("site") for l in p.log_lines() if l["decision"] == "requested"] == \
        ["https://example.com:8443", "http://localhost:3000"]


async def test_sitio_desde_la_pagina_de_la_sesion_y_cambia_al_navegar(make_proxy, tmp_path):
    p = make_site_proxy(make_proxy, tmp_path, "A")
    c = await connect(p)
    try:
        sid = await attach(c)
        await c.call(1, "Test.setUrl", {"targetId": "T1", "url": "https://a.example/x"})
        await c.call(2, "Runtime.evaluate", {"expression": "1"}, sessionId=sid)
        await c.call(3, "Runtime.evaluate", {"expression": "2"}, sessionId=sid)  # same site: whitelisted
        await c.call(4, "Test.setUrl", {"targetId": "T1", "url": "https://b.example/y"})
        await c.call(5, "Runtime.evaluate", {"expression": "3"}, sessionId=sid)
    finally:
        await c.close()
    assert approver_sites(p) == ["https://a.example", "https://b.example"]


async def test_sitio_desconocido_si_la_pagina_es_about_blank_o_no_hay_sesion(make_proxy, tmp_path):
    p = make_site_proxy(make_proxy, tmp_path, "Y")
    c = await connect(p)
    try:
        sid = await attach(c)
        await c.call(1, "Runtime.evaluate", {"expression": "1"}, sessionId=sid)  # about:blank
        await c.call(2, "Runtime.evaluate", {"expression": "1"}, sessionId="S-nope")
    finally:
        await c.close()
    assert approver_sites(p) == [None, None]


async def test_sitio_desconocido_si_el_target_ya_no_existe(make_proxy, tmp_path):
    p = make_site_proxy(make_proxy, tmp_path, "Y")
    c = await connect(p)
    try:
        sid = await attach(c, "T-gone")  # getTargetInfo fails for it
        await c.call(1, "Runtime.evaluate", {"expression": "1"}, sessionId=sid)
        await c.call(2, "Test.setUrl", {"targetId": "T1", "url": "https://a.example"})
        sid2 = await attach(c, "T1")
        await c.call(3, "Test.emit", {"method": "Target.detachedFromTarget", "params": {"sessionId": sid2}})
        await c.call(4, "Runtime.evaluate", {"expression": "1"}, sessionId=sid2)
    finally:
        await c.close()
    assert approver_sites(p) == [None, None]
