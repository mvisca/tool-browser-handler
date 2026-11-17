import asyncio
import json
import os
import sys
import time

import psutil
import pytest

from conftest import REPO, TESTS
from browser_handler.gate import ActionLog, Gate, Whitelist

SEED = REPO / "share" / "whitelist.seed"
APPROVER = [sys.executable, str(TESTS / "fake_approver")]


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
    # another instance sees what this one added
    other = Whitelist(p, SEED)
    wl.add("Input.dispatchKeyEvent")
    assert other.allows("Input.dispatchKeyEvent")


def test_whitelist_ttl_escritura_5d_sensibles_1d_y_criticos_no_persistibles(state_dir, log, approver_log, monkeypatch):
    now = [1_700_000_000]
    w = Whitelist(state_dir / "whitelist", SEED, now_fn=lambda: now[0])

    # Parameter-dependent critical ones (permissions, files, TLS): never persisted
    for m in (
        "Browser.grantPermissions",
        "Browser.setPermission",
        "DOM.setFileInputFiles",
        "Browser.setDownloadBehavior",
        "Security.setIgnoreCertificateErrors",
    ):
        with pytest.raises(ValueError, match="cannot be persisted"):
            w.add(m)
        assert not w.allows(m)

    # In the Gate, answering "A" to a non-persistable method approves this call but asks again on the next one
    monkeypatch.setenv("FAKE_ANSWER", "A")
    g = make_gate(w, log, state_dir)
    assert asyncio.run(g.check(1, "Browser.grantPermissions", {"permissions": ["notifications"]})) is None
    assert not w.allows("Browser.grantPermissions")
    assert asyncio.run(g.check(1, "Browser.grantPermissions", {"permissions": ["videoCapture"]})) is None
    assert approver_calls(approver_log) == ["Browser.grantPermissions", "Browser.grantPermissions"]

    # Specific sensitive ones (strict TTL: 1 day)
    for m in (
        "Network.getCookies",
        "Fetch.enable",
        "DeviceAccess.enable",
        "Emulation.setGeolocationOverride",
    ):
        w.add(m)
    # Standard write (TTL: 5 days)
    w.add("Page.navigate")
    w.add("Input.dispatch*")
    # Safe read / read wildcard (no TTL)
    w.add("Network.get*")
    w.add("DOM.getAttributes")

    # Just before 1 day, the 1d and 5d ones are active
    now[0] += 86400 - 1
    assert w.allows("Network.getCookies")
    assert w.allows("Fetch.enable")
    assert w.allows("Page.navigate")

    # At 1 day the sensitive ones (1d) expire, but write (5d) stays alive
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

    # Just before 5 days since being added, standard write ones are still active
    now[0] += 4 * 86400 - 1
    assert w.allows("Page.navigate")
    assert w.allows("Input.dispatchMouseEvent")

    # At exactly 5 days write ones expire, but read and seed remain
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
    # 2026-10-14T12:00:00+02:00 -> Page.navigate (8 days) expired; Runtime.evaluate (2 days) still alive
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
    log.flush()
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
    log.flush()
    assert [e["decision"] for e in log_lines(state_dir)] == ["requested", "A", "whitelist"]


async def test_gate_n(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "N")
    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Page.navigate", {}) == "denied by the human"
    assert log_lines(state_dir)[-1]["decision"] == "N"


@pytest.mark.parametrize("answer,decision", [("N wrong", "wrong"), ("N injected", "injected")])
async def test_gate_failed_challenge_is_logged_and_denied(wl, log, state_dir, approver_log, monkeypatch, answer,
                                                          decision):
    monkeypatch.setenv("FAKE_ANSWER", answer)
    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Page.navigate", {}) == "denied by the human"
    assert [e["decision"] for e in log_lines(state_dir)] == ["requested", decision]
    assert not wl.allows("Page.navigate")


async def test_gate_unknown_n_suffix_is_plain_n(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "N whatever")
    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Page.navigate", {}) == "denied by the human"
    assert log_lines(state_dir)[-1]["decision"] == "N"


async def test_gate_respuesta_rara_deniega(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "quizas")
    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Page.navigate", {}) == "denied by the human"
    assert log_lines(state_dir)[-1]["decision"] == "N"


async def test_gate_aprobador_inexistente_deniega(wl, log, state_dir):
    g = Gate("default", wl, log, ["/no/existe/aprobador"], state_dir / "paused")
    assert await g.check(1, "Page.navigate", {}) == "denied by the human"
    assert log_lines(state_dir)[-1]["decision"] == "N"


async def test_gate_timeout(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "hang")
    g = make_gate(wl, log, state_dir, timeout=1)
    assert await g.check(1, "Page.navigate", {}) == "no answer from the human (timeout)"
    e = log_lines(state_dir)[-1]
    assert e["decision"] == "timeout" and e["ms"] >= 900
    assert g.pending == []


async def test_gate_timeout_mata_el_arbol_del_approver(wl, log, state_dir, approver_log, tmp_path, monkeypatch):
    child = tmp_path / "child.pid"
    monkeypatch.setenv("FAKE_ANSWER", "hang")
    monkeypatch.setenv("FAKE_APPROVER_CHILD", str(child))
    g = make_gate(wl, log, state_dir, timeout=1)
    assert await g.check(1, "Page.navigate", {}) == "no answer from the human (timeout)"
    pid = int(child.read_text())
    for _ in range(50):
        if not psutil.pid_exists(pid) or psutil.Process(pid).status() == psutil.STATUS_ZOMBIE:
            break
        time.sleep(0.05)
    else:
        raise AssertionError("the approver's child survived")


async def test_gate_pausa(wl, log, state_dir, approver_log):
    (state_dir / "paused").touch()
    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Page.navigate", {}) == "human in control (paused)"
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
    assert r == ["denied by the human"] * 2
    assert sorted(approver_calls(approver_log)) == ["Input.dispatchKeyEvent", "Page.navigate"]


# --- Method and site ---

A_SITE, B_SITE = "https://a.example", "https://b.example"


def _site(v):
    async def f():
        return v
    return f


def test_scoped_entry_allows_only_its_site(wl):
    assert wl.add("Runtime.evaluate", A_SITE)
    assert not wl.add("Runtime.evaluate", A_SITE)
    assert wl.allows("Runtime.evaluate", A_SITE)
    assert not wl.allows("Runtime.evaluate", B_SITE)
    assert not wl.allows("Runtime.evaluate")
    assert not wl.allows("Runtime.evaluate", None)
    assert f"Runtime.evaluate@{A_SITE}" in wl.list()


def test_unscoped_entry_allows_any_site(wl):
    wl.add("Runtime.evaluate")
    assert wl.allows("Runtime.evaluate", A_SITE) and wl.allows("Runtime.evaluate", B_SITE)
    assert wl.allows("Runtime.evaluate")


def test_scoped_prefix(wl):
    wl.add("Input.dispatch*", A_SITE)
    assert wl.allows("Input.dispatchMouseEvent", A_SITE)
    assert not wl.allows("Input.dispatchMouseEvent", B_SITE)
    assert not wl.allows("Input.dispatchMouseEvent")


def test_scoped_ttl_reload_and_remove(state_dir):
    t = [1_000_000]
    w = Whitelist(state_dir / "whitelist", SEED, now_fn=lambda: t[0])
    w.add("Runtime.evaluate", A_SITE)
    w.add("Network.getCookies", A_SITE)
    text = (state_dir / "whitelist").read_text()
    assert f"# ttl Runtime.evaluate@{A_SITE} {t[0] + 5 * 86400}" in text
    assert f"# ttl Network.getCookies@{A_SITE} {t[0] + 86400}" in text
    w2 = Whitelist(state_dir / "whitelist", SEED, now_fn=lambda: t[0])
    assert w2.allows("Runtime.evaluate", A_SITE)
    t[0] += 86400 + 1
    assert not w.allows("Network.getCookies", A_SITE)
    assert w.allows("Runtime.evaluate", A_SITE)
    assert w.remove("Runtime.evaluate", A_SITE)
    assert not w.remove("Runtime.evaluate", A_SITE)
    assert not w.allows("Runtime.evaluate", A_SITE)
    assert "Runtime.evaluate" not in (state_dir / "whitelist").read_text()
    t[0] += 5 * 86400
    assert not w.allows("Runtime.evaluate", A_SITE)


def test_remove_scoped_leaves_unscoped(wl):
    wl.add("Runtime.evaluate")
    wl.add("Runtime.evaluate", A_SITE)
    assert wl.remove("Runtime.evaluate", A_SITE)
    assert wl.allows("Runtime.evaluate", B_SITE)


def test_legacy_file_loads_unchanged(state_dir):
    now = int(time.time())
    (state_dir / "whitelist").write_text(f"Browser.getVersion\n# ttl Page.navigate {now + 100}\nPage.navigate\n")
    w = Whitelist(state_dir / "whitelist", SEED)
    assert w.allows("Page.navigate", A_SITE) and w.allows("Page.navigate")
    assert w.list() == ["Browser.getVersion", "Page.navigate"]


def test_invalid_site_rejected(wl):
    with pytest.raises(ValueError):
        wl.add("Runtime.evaluate", "https://a b")
    with pytest.raises(ValueError):
        wl.add("Browser.setPermission", A_SITE)


def test_actionlog_site(log, state_dir):
    log.write("default", 1, "Page.navigate", {}, "Y", 1, site=A_SITE)
    log.write("default", 1, "Page.navigate", {}, "Y", 1)
    a, b = log_lines(state_dir)
    assert a["site"] == A_SITE and "site" not in b


async def test_gate_a_scoped_then_other_site_asks(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "A")
    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Runtime.evaluate", {}, _site(A_SITE)) is None
    assert f"Runtime.evaluate@{A_SITE}" in wl.list() and "Runtime.evaluate" not in wl.list()
    assert await g.check(1, "Runtime.evaluate", {}, _site(A_SITE)) is None
    assert approver_calls(approver_log) == ["Runtime.evaluate"]
    assert await g.check(1, "Runtime.evaluate", {}, _site(B_SITE)) is None
    assert approver_calls(approver_log) == ["Runtime.evaluate"] * 2
    lines = log_lines(state_dir)
    assert [(e["decision"], e.get("site")) for e in lines] == [
        ("requested", A_SITE), ("A", A_SITE), ("whitelist", A_SITE),
        ("requested", B_SITE), ("A", B_SITE),
    ]


async def test_gate_a_without_site_stores_plain_method(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "A")
    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Runtime.evaluate", {}, _site(None)) is None
    assert "Runtime.evaluate" in wl.list()


async def test_gate_site_of_not_awaited_when_allowed(wl, log, state_dir, approver_log):
    calls = []

    async def site_of():
        calls.append(1)
        return A_SITE

    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Browser.getVersion", {}, site_of) is None
    assert calls == []


async def test_gate_site_of_failure_is_unknown_site(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "Y")
    wl.add("Runtime.evaluate", A_SITE)

    async def boom():
        raise RuntimeError("target gone")

    g = make_gate(wl, log, state_dir)
    assert await g.check(1, "Runtime.evaluate", {}, boom) is None
    assert approver_calls(approver_log) == ["Runtime.evaluate"]


async def test_gate_approver_argv_with_and_without_site(wl, log, state_dir, approver_log, tmp_path, monkeypatch):
    args = tmp_path / "args.log"
    monkeypatch.setenv("FAKE_APPROVER_ARGS", str(args))
    monkeypatch.setenv("FAKE_ANSWER", "Y")
    g = make_gate(wl, log, state_dir)
    await g.check(1, "Page.navigate", {}, _site(A_SITE))
    await g.check(1, "Page.navigate", {})
    assert args.read_text().splitlines() == [f"default Page.navigate {A_SITE}", "default Page.navigate"]


async def test_gate_concurrent_different_sites_ask_separately(wl, log, state_dir, approver_log, monkeypatch):
    monkeypatch.setenv("FAKE_ANSWER", "Y")
    g = make_gate(wl, log, state_dir)
    t1 = asyncio.create_task(g.check(1, "Page.navigate", {}, _site(A_SITE)))
    t2 = asyncio.create_task(g.check(2, "Page.navigate", {}, _site(B_SITE)))
    assert await t1 is None and await t2 is None
    assert approver_calls(approver_log) == ["Page.navigate"] * 2


# --- action log: grouping and rotation ---

def test_whitelisted_sin_params_y_agrupadas(wl, log, state_dir):
    g = make_gate(wl, log, state_dir)

    async def go():
        for _ in range(3):
            await g.check("c", "Browser.getVersion", {"secret": "x" * 500})
        await g.check("c", "Page.navigate", {"url": "u"})
    asyncio.run(go())
    lines = log_lines(state_dir)
    wl_lines = [l for l in lines if l["decision"] == "whitelist"]
    assert sum(l["count"] for l in wl_lines) == 3
    assert all("params" not in l for l in wl_lines)
    assert "secret" not in (state_dir / "actions.jsonl").read_text().split("requested")[0]
    # full lines for the human decision, after the counted calls
    assert [l["decision"] for l in lines][-2:] == ["requested", "N"]
    assert lines[-2]["params"] and lines[-1]["params"]


def test_whitelisted_se_vuelcan_solas_tras_un_segundo(wl, log, state_dir, monkeypatch):
    monkeypatch.setattr(ActionLog, "FLUSH_AFTER", 0.05)
    g = make_gate(wl, log, state_dir)
    asyncio.run(g.check("c", "Browser.getVersion", {}))
    deadline = time.time() + 3
    while not log_lines(state_dir) and time.time() < deadline:
        time.sleep(0.05)
    assert log_lines(state_dir)[0]["count"] == 1


def test_whitelisted_otro_segundo_otra_linea(log, state_dir):
    ticks = iter(["2026-01-01T00:00:00+00:00"] * 2 + ["2026-01-01T00:00:01+00:00"] * 2)
    log._now = lambda: next(ticks)
    for _ in range(2):
        log.write_whitelisted("i", "c", "DOM.getDocument")
    log.write_whitelisted("i", "c", "DOM.getDocument")
    log.flush()
    assert [(l["ts"][-14:-6], l["count"]) for l in log_lines(state_dir)] == [("00:00:00", 2), ("00:00:01", 1)]


@pytest.mark.parametrize("decision", ["requested", "Y", "A", "N", "wrong", "injected", "paused"])
def test_decisiones_humanas_conservan_params(log, state_dir, decision):
    log.write_whitelisted("i", "c", "DOM.getDocument")
    log.write("i", "c", "Page.navigate", {"url": "u"}, decision, 5)
    lines = log_lines(state_dir)
    assert lines[0]["decision"] == "whitelist"
    assert json.loads(lines[1]["params"]) == {"url": "u"}


def test_actionlog_rota_al_tope(state_dir):
    log = ActionLog(state_dir / "actions.jsonl", max_bytes=300)
    for i in range(20):
        log.write("i", "c", "Page.navigate", {"i": i}, "N", 1)
    arcs = list(state_dir.glob("actions.jsonl.*.gz"))
    assert arcs
    assert (state_dir / "actions.jsonl").stat().st_size < 600
