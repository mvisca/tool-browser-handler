import asyncio
import json
import os

import pytest

from conftest import REPO, TESTS
from browser_handler.gate import ActionLog, Gate, Whitelist

SEED = REPO / "share" / "whitelist.seed"
APPROVER = [str(TESTS / "fake_approver")]


@pytest.fixture
def wl(state_dir):
    return Whitelist(state_dir / "whitelist", SEED)


@pytest.fixture
def log(state_dir):
    return ActionLog(state_dir / "actions.jsonl")


@pytest.fixture
def approver_log(tmp_path, monkeypatch):
    p = tmp_path / "approver.log"
    monkeypatch.setenv("FAKE_APPROVER_LOG", str(p))
    return p


def make_gate(wl, log, state_dir, timeout=120):
    return Gate("default", wl, log, APPROVER, state_dir / "paused", timeout=timeout)


def log_lines(state_dir):
    p = state_dir / "actions.jsonl"
    if not p.exists():
        return []
    return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]


def approver_calls(p):
    return p.read_text().splitlines() if p.exists() else []


# --- Whitelist ---

def test_whitelist_se_crea_desde_semilla(wl, state_dir):
    assert (state_dir / "whitelist").read_text() == SEED.read_text()


def test_whitelist_exacta_y_fuera(wl):
    assert wl.allows("Browser.getVersion")
    assert not wl.allows("Page.navigate")


def test_whitelist_comodin(wl):
    wl.add("Network.get*")
    assert wl.allows("Network.getResponseBody")
    assert not wl.allows("Network.setCookie")


def test_whitelist_ignora_comentarios(state_dir, tmp_path):
    seed = tmp_path / "seed"
    seed.write_text("# Page.navigate\n\n  \nBrowser.getVersion\n")
    w = Whitelist(state_dir / "wl", seed)
    assert not w.allows("Page.navigate")
    assert not w.allows("# Page.navigate")
    assert w.allows("Browser.getVersion")


@pytest.mark.parametrize("bad", ["navigate", "page.navigate", "Page.", "Page.nav igate", "Page.*x", "", "Page.navigate;rm"])
def test_whitelist_metodo_invalido(wl, bad):
    with pytest.raises(ValueError):
        wl.add(bad)


def test_whitelist_add_idempotente(wl, state_dir):
    wl.add("Page.navigate")
    wl.add("Page.navigate")
    lines = (state_dir / "whitelist").read_text().splitlines()
    assert lines.count("Page.navigate") == 1
    assert wl.allows("Page.navigate")


def test_whitelist_relee_tras_edicion_externa(wl, state_dir):
    assert not wl.allows("Page.navigate")
    p = state_dir / "whitelist"
    with open(p, "a") as f:
        f.write("Page.navigate\n")
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
    assert wl.allows("Page.navigate")
    # otra instancia ve lo añadido por esta
    other = Whitelist(p, SEED)
    wl.add("Input.dispatchKeyEvent")
    assert other.allows("Input.dispatchKeyEvent")


def test_whitelist_ttl_escritura_5d_sensibles_1d_y_criticos_no_persistibles(state_dir, log, approver_log, monkeypatch):
    now = [1_700_000_000]
    w = Whitelist(state_dir / "whitelist", SEED, now_fn=lambda: now[0])

    # Críticos dependientes de parámetro (permisos, archivos, TLS): nunca se persisten
    for m in (
        "Browser.grantPermissions",
        "Browser.setPermission",
        "DOM.setFileInputFiles",
        "Browser.setDownloadBehavior",
        "Security.setIgnoreCertificateErrors",
    ):
        with pytest.raises(ValueError, match="no persistible"):
            w.add(m)
        assert not w.allows(m)

    # En el Gate, responder "A" a un método no persistible aprueba esta llamada pero vuelve a preguntar en la siguiente
    monkeypatch.setenv("FAKE_ANSWER", "A")
    g = make_gate(w, log, state_dir)
    assert asyncio.run(g.check(1, "Browser.grantPermissions", {"permissions": ["notifications"]})) is None
    assert not w.allows("Browser.grantPermissions")
    assert asyncio.run(g.check(1, "Browser.grantPermissions", {"permissions": ["videoCapture"]})) is None
    assert approver_calls(approver_log) == ["Browser.grantPermissions", "Browser.grantPermissions"]

    # Sensibles específicos (TTL estricto: 1 día)
    for m in (
        "Network.getCookies",
        "Fetch.enable",
        "DeviceAccess.enable",
        "Emulation.setGeolocationOverride",
    ):
        w.add(m)
    # Escritura estándar (TTL: 5 días)
    w.add("Page.navigate")
    w.add("Input.dispatch*")
    # Lectura segura / comodín de lectura (sin TTL)
    w.add("Network.get*")
    w.add("DOM.getAttributes")

    # Justo antes de 1 día están activos los de 1d y 5d
    now[0] += 86400 - 1
    assert w.allows("Network.getCookies")
    assert w.allows("Fetch.enable")
    assert w.allows("Page.navigate")

    # Al cumplirse 1 día caducan los sensibles (1d), pero escritura (5d) sigue viva
    now[0] += 1
    for m in (
        "Network.getCookies",
        "Fetch.enable",
        "DeviceAccess.enable",
        "Emulation.setGeolocationOverride",
    ):
        assert not w.allows(m), m
    assert w.allows("Page.navigate")
    assert w.allows("Input.dispatchMouseEvent")
    assert w.allows("Network.getResponseBody")
    assert w.allows("DOM.getAttributes")

    # Justo antes de los 5 días desde el alta siguen activos los de escritura estándar
    now[0] += 4 * 86400 - 1
    assert w.allows("Page.navigate")
    assert w.allows("Input.dispatchMouseEvent")

    # A los 5 días exactos caducan los de escritura, pero lectura y semilla permanecen
    now[0] += 1
    assert not w.allows("Page.navigate")
    assert not w.allows("Input.dispatchMouseEvent")
    assert "Page.navigate" not in (state_dir / "whitelist").read_text().splitlines()
    assert w.allows("Network.getResponseBody")
    assert w.allows("DOM.getAttributes")
    assert w.allows("Page.createIsolatedWorld")


def test_whitelist_ttl_migra_desde_actions_jsonl(state_dir):
    p = state_dir / "whitelist"
    p.write_text(SEED.read_text() + "\nPage.navigate\nRuntime.evaluate\nDOM.getAttributes\n")
    (state_dir / "actions.jsonl").write_text(
        json.dumps({"ts": "2026-10-06T12:00:00+02:00", "method": "Page.navigate", "decision": "A"}) + "\n"
        + json.dumps({"ts": "2026-10-12T12:00:00+02:00", "method": "Runtime.evaluate", "decision": "A"}) + "\n"
    )
    # 2026-10-14T12:00:00+02:00 -> Page.navigate (8 días) caducado; Runtime.evaluate (2 días) sigue vivo
    from datetime import datetime
    now_ts = int(datetime.fromisoformat("2026-10-14T12:00:00+02:00").timestamp())
    w = Whitelist(p, SEED, now_fn=lambda: now_ts)
    assert not w.allows("Page.navigate")
    assert w.allows("Runtime.evaluate")
    assert w.allows("DOM.getAttributes")
    assert "Page.navigate" not in p.read_text().splitlines()


# --- Log ---

def test_actionlog_formato(log, state_dir):
    log.write("default", 1, "Page.navigate", {"url": "x" * 1000}, "Y", 12)
    [e] = log_lines(state_dir)
    assert set(e) == {"ts", "instance", "client", "method", "params", "decision", "ms"}
    assert len(e["params"]) == 300
    assert e["decision"] == "Y" and e["ms"] == 12 and e["client"] == 1
    assert len(e["ts"]) >= 19 and e["ts"][10] == "T"


# --- Gate ---

async def test_gate_whitelist(wl, log, state_dir, approver_log):
    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Browser.getVersion", {}) is None
    assert approver_calls(approver_log) == []
    assert [e["decision"] for e in log_lines(state_dir)] == ["whitelist"]


async def test_gate_y(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "Y")
    g = make_gate(wl, log, state_dir)
    before = (state_dir / "whitelist").read_text()
    assert await g.check(1, "Page.navigate", {"url": "https://a"}) is None
    assert approver_calls(approver_log) == ["Page.navigate"]
    assert (state_dir / "whitelist").read_text() == before
    req, e = log_lines(state_dir)
    assert req["decision"] == "requested" and req["ms"] == 0 and req["method"] == "Page.navigate"
    assert e["decision"] == "Y" and e["method"] == "Page.navigate" and e["instance"] == "default"


async def test_gate_a(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "A")
    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Page.navigate", {}) is None
    assert wl.allows("Page.navigate")
    assert await g.check(1, "Page.navigate", {}) is None
    assert approver_calls(approver_log) == ["Page.navigate"]
    assert [e["decision"] for e in log_lines(state_dir)] == ["requested", "A", "whitelist"]


async def test_gate_n(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "N")
    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Page.navigate", {}) == "denegado por el humano"
    assert log_lines(state_dir)[-1]["decision"] == "N"


async def test_gate_respuesta_rara_deniega(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "quizas")
    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Page.navigate", {}) == "denegado por el humano"
    assert log_lines(state_dir)[-1]["decision"] == "N"


async def test_gate_aprobador_inexistente_deniega(wl, log, state_dir):
    g = Gate("default", wl, log, ["/no/existe/aprobador"], state_dir / "paused")
    assert await g.check(1, "Page.navigate", {}) == "denegado por el humano"
    assert log_lines(state_dir)[-1]["decision"] == "N"


async def test_gate_timeout(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "hang")
    g = make_gate(wl, log, state_dir, timeout=1)
    assert await g.check(1, "Page.navigate", {}) == "sin respuesta del humano (timeout)"
    e = log_lines(state_dir)[-1]
    assert e["decision"] == "timeout" and e["ms"] >= 900
    assert g.pending == []


async def test_gate_pausa(wl, log, state_dir, approver_log):
    (state_dir / "paused").touch()
    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Page.navigate", {}) == "humano al control (pausa)"
    assert [e["decision"] for e in log_lines(state_dir)] == ["paused"]
    assert approver_calls(approver_log) == []
    (state_dir / "paused").unlink()
    assert await g.check(1, "Browser.getVersion", {}) is None


async def test_gate_concurrentes_mismo_metodo(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "Y")
    g = make_gate(wl, log, state_dir)
    t1 = asyncio.create_task(g.check(1, "Page.navigate", {"n": 1}))
    t2 = asyncio.create_task(g.check(2, "Page.navigate", {"n": 2}))
    await asyncio.sleep(0)
    assert [p["method"] for p in g.pending] == ["Page.navigate"]
    assert await t1 is None and await t2 is None
    assert approver_calls(approver_log) == ["Page.navigate"]
    lines = log_lines(state_dir)
    req = [e["client"] for e in lines if e["decision"] == "requested"]
    dec = [e["client"] for e in lines if e["decision"] == "Y"]
    assert sorted(req) == [1, 2] and sorted(dec) == [1, 2] and len(lines) == 4
    assert g.pending == []


async def test_gate_cancelado_mientras_espera(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "hang")
    g = make_gate(wl, log, state_dir)
    t = asyncio.create_task(g.check(7, "Page.navigate", {}))
    for _ in range(50):
        await asyncio.sleep(0.02)
        if approver_calls(approver_log):
            break
    t.cancel()
    with pytest.raises(asyncio.CancelledError):
        await t
    lines = log_lines(state_dir)
    assert [(e["decision"], e["client"]) for e in lines] == [("requested", 7), ("cancelled", 7)]
    assert lines[1]["ms"] >= 0
    assert g.pending == []


async def test_gate_serializa_metodos_distintos(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "N")
    g = make_gate(wl, log, state_dir)
    r = await asyncio.gather(g.check(1, "Page.navigate", {}), g.check(1, "Input.dispatchKeyEvent", {}))
    assert r == ["denegado por el humano"] * 2
    assert sorted(approver_calls(approver_log)) == ["Input.dispatchKeyEvent", "Page.navigate"]
