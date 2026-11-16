"""In-process tests of the Python status and doctor: JSON keys, exit codes, others via osl.ports,
icon check per OS, MCP registration and stale requests."""
import json
import subprocess

import pytest

from browser_handler.cli import doctor, status
from browser_handler.osl import ports as osl_ports


@pytest.fixture
def env(state_dir, data_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_PORT_BASE", "39220")
    monkeypatch.setenv("BROWSER_HANDLER", "chrome")
    monkeypatch.setenv("BROWSER_HANDLER_INSTALLED", "chrome brave")
    monkeypatch.setenv("BROWSER_HANDLER_HABITUAL", "brave")
    monkeypatch.setenv("BROWSER_HANDLER_NO_PROC_SCAN", "1")
    monkeypatch.setenv("BROWSER_HANDLER_CLAUDE_SESSIONS", str(tmp_path / "cs"))
    agents = tmp_path / "la"
    agents.mkdir()
    (agents / "io.github.mvisca.browser-handler-menubar.plist").write_text("")
    monkeypatch.setenv("BROWSER_HANDLER_LAUNCH_AGENTS", str(agents))
    monkeypatch.setattr(osl_ports, "debug_pids", lambda source=None: [])
    return tmp_path


def run_status(capsys, *args):
    rc = status.status(list(args))
    return rc, capsys.readouterr().out


def test_status_json_keys_and_stopped(env, capsys, monkeypatch):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("status must not spawn processes"))
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: pytest.fail("status must not spawn processes"))
    rc, out = run_status(capsys, "--json")
    d = json.loads(out)
    assert rc == 3
    assert list(d) == ["port", "default", "recommended", "habitual", "exposed", "paused", "installed", "instances",
                       "own", "others", "sessions", "profiles", "ports", "problems"]
    assert (d["port"], d["default"], d["recommended"], d["habitual"]) == (39220, "chrome", "chrome", "brave")
    assert d["own"] is None and d["instances"] == [] and d["others"] == []
    assert d["ports"] == {"chrome": 39220, "brave": 39221, "chromium": 39222}
    assert d["problems"] == []


def test_problems_of(tmp_path):
    insts = [("chrome", 1, 1, 1), ("chrome.s42", 2, 2, 2), ("chrome.s43", 3, 3, 3)]
    env = {"BROWSER_HANDLER_LAUNCH_AGENTS": str(tmp_path)}
    assert status.problems_of(insts, {43}, False, plat="linux", env=env) == ["1 orphan instance: chrome.s42"]
    assert status.problems_of(insts, {42, 43}, True, plat="linux", env=env) == [
        "a debugging port is exposed outside loopback"]
    assert status.problems_of([], set(), False, plat="darwin", env=env) == ["icon autostart missing"]
    (tmp_path / "io.github.mvisca.browser-handler-menubar.plist").write_text("")
    assert status.problems_of([], set(), False, plat="darwin", env=env) == []


def test_status_text_stopped(env, capsys, data_dir):
    (data_dir / "chrome").mkdir()
    rc, out = run_status(capsys)
    assert rc == 3
    assert "browser-handler: stopped (default: chrome)" in out
    assert "  ports: chrome:39220 brave:39221 chromium:39222" in out
    assert "Claude Code sessions: 0 · profiles: chrome (0 MB)" in out


def test_status_others_exposed(env, capsys, monkeypatch):
    monkeypatch.setattr(osl_ports, "debug_pids", lambda source=None: [4242])
    monkeypatch.setattr(osl_ports, "listen_addrs", lambda pid, source=None: ["*:9222", "127.0.0.1:9223"])
    monkeypatch.setattr(status, "_proc_name", lambda pid: "Google Chrome")
    rc, out = run_status(capsys, "--json")
    assert rc == 2
    d = json.loads(out)
    assert d["exposed"] is True
    assert d["others"] == [{"pid": 4242, "addr": "*:9222", "name": "Google Chrome", "exposed": True},
                           {"pid": 4242, "addr": "127.0.0.1:9223", "name": "Google Chrome", "exposed": False}]
    rc, out = run_status(capsys)
    assert rc == 2
    assert "⚠ foreign, EXPOSED TO THE NETWORK: pid 4242 (Google Chrome) listening on *:9222" in out
    assert "· foreign: pid 4242 (Google Chrome) listening on 127.0.0.1:9223" in out


def test_mcp_registration(tmp_path):
    cj = tmp_path / "claude.json"
    proj = tmp_path / "p"
    proj.mkdir()
    assert doctor.mcp_registration(str(cj), [str(proj)]) == ("unreadable", None)
    cj.write_text(json.dumps({"projects": {str(proj): {"mcpServers": {"x": {}}}}}))
    assert doctor.mcp_registration(str(cj), [str(proj)]) == ("no", None)
    (proj / ".mcp.json").write_text(json.dumps({"mcpServers": {"browser-handler-brave": {}}}))
    assert doctor.mcp_registration(str(cj), [str(proj)]) == ("ok", "browser-handler-brave")


def test_stale_requests(tmp_path):
    f = tmp_path / "a.jsonl"
    e = {"instance": "chrome", "client": 1, "ts": "t"}
    f.write_text("\n".join(json.dumps(dict(e, decision=d, method=m)) for d, m in [
        ("requested", "A.a"), ("Y", "A.a"), ("requested", "B.b"), ("requested", "C.c")]) + "\nbasura\n")
    assert doctor.stale_requests(str(f), "chrome", {"C.c"}) == [("B.b", "t")]
    assert doctor.stale_requests(str(f), "brave", set()) == []


@pytest.mark.parametrize("plat,autostart,running,want", [
    ("linux", True, True, "OK    icon running"),
    ("linux", True, False, "FAIL  icon stopped"),
    ("linux", False, False, "WARN  icon not installed"),
    ("win32", False, False, "FAIL  icon not installed"),
    ("win32", True, False, "FAIL  icon stopped"),
    ("win32", True, True, "OK    icon running"),
])
def test_icon_check_linux_windows(capsys, plat, autostart, running, want):
    rep = doctor.Report()
    doctor.check_icon(rep, plat=plat, autostart=autostart, running=running)
    out = capsys.readouterr().out
    assert out.startswith(want), out
    assert rep.fails == (1 if want.startswith("FAIL") else 0)


def test_tray_running_from_processes():
    class Src:
        def pids(self):
            return [1, 2]

        def cmdline(self, pid):
            return {1: ["bash"], 2: ["python", "-m", "browser_handler.tray", "browser-handler-tray"]}[pid]

    assert doctor.tray_running(Src())
    assert not doctor.tray_running(type("S", (), {"pids": lambda s: [1], "cmdline": lambda s, p: ["x"]})())


def test_linux_autostart_entry(tmp_path):
    d = tmp_path / "cfg" / "autostart"
    d.mkdir(parents=True)
    assert not doctor.linux_autostart_entry(env={"XDG_CONFIG_HOME": str(tmp_path / "cfg")})
    (d / "browser-handler-tray.desktop").write_text("[Desktop Entry]\n")
    assert doctor.linux_autostart_entry(env={"XDG_CONFIG_HOME": str(tmp_path / "cfg")})
