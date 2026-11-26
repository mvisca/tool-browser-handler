import json
import os
import shutil
import subprocess
import sys
import time

import psutil
import pytest

from conftest import REPO, fake_argv, kill_pid, write_fake
from test_cli import FAKE_AGENT, Env

CLI = REPO / "bin" / "browser-handler"


class McpEnv(Env):
    def wait_instance(self, name, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            if name in self.instances():
                self.note_pids()
                return self.instances()[name]
            time.sleep(0.1)
        return None

    def cleanup(self):
        # The background startup may still be running: wait for it to leave the instance
        # (or to die) before stopping it
        log_files = list(self.state.glob("*.mcp-serve.log"))
        if log_files:
            end = time.time() + 15
            while time.time() < end and not self.instances():
                if any("did not start" in f.read_text() or "in use" in f.read_text() for f in log_files):
                    break
                time.sleep(0.1)
            time.sleep(0.5)
        self.note_pids()
        super().cleanup()


@pytest.fixture
def cli(tmp_path):
    e = McpEnv(tmp_path)
    yield e
    e.cleanup()


def url(port, version="1.11.0"):
    return f"-y chrome-devtools-mcp@{version} --browserUrl http://127.0.0.1:{port}"


def test_arranca_en_segundo_plano_y_exec_npx(cli):
    # No identifiable agent: default instance, noted in the log
    r = cli.run("mcp-serve")
    assert r.returncode == 0, r.stderr
    assert r.stdout == ""
    assert cli.npx_calls() == [url(cli.base)]
    inst = cli.wait_instance("chrome")
    assert inst is not None and inst["port"] == cli.base
    assert "agent not identified" in (cli.state / "chrome.mcp-serve.log").read_text()


def test_without_a_choice_picks_the_recommended_browser(cli):
    # Plugin-only first run: nothing chosen, several installed -> recommended one, recorded and logged
    cli.env.pop("BROWSER_HANDLER")
    cli.env.update(BROWSER_HANDLER_INSTALLED="chrome brave", BROWSER_HANDLER_HABITUAL="chrome")
    r = cli.run("mcp-serve")
    assert r.returncode == 0, r.stderr
    assert r.stdout == ""
    assert (cli.state / "browser").read_text().strip() == "brave"
    assert cli.npx_calls() == [url(cli.base + 1)]
    assert cli.wait_instance("brave") is not None
    log = (cli.state / "mcp-serve.log").read_text()
    assert "picked brave as the development browser" in log and "/browser-handler:use" in log
    assert "picked brave" in r.stderr
    assert (cli.state / "browser-picked").exists()  # the next hook line tells the agent


def test_without_any_browser_fails_naming_what_to_install(cli):
    cli.env.pop("BROWSER_HANDLER")
    cli.env["BROWSER_HANDLER_INSTALLED"] = ""
    r = cli.run("mcp-serve")
    assert r.returncode != 0 and r.stdout == ""
    assert "no Chromium-based browser installed (Chrome, Brave or Chromium)" in r.stderr
    assert cli.npx_calls() == []


def test_version_sobreescribible(cli):
    cli.env["BROWSER_HANDLER_MCP_VERSION"] = "9.9.9"
    cli.run("start", check=True)
    assert cli.run("mcp-serve").returncode == 0
    assert cli.npx_calls() == [url(cli.base, "9.9.9")]


def test_sesion_instancia_propia(cli):
    p, rc, err = cli.agent()
    assert rc == 0, err
    name = f"chrome.s{p.agent_pid}"
    calls = cli.npx_calls()
    assert len(calls) == 1
    port = int(calls[0].rsplit(":", 1)[1])
    assert cli.base + 3 <= port <= cli.base + 9
    assert calls == [url(port)]
    inst = cli.wait_instance(name)
    assert inst is not None and inst["port"] == port
    assert inst["profile_dir"] == str(cli.data / name)
    assert "chrome" not in cli.instances()


def test_dos_sesiones_instancias_distintas(cli):
    a, rc, err = cli.agent()
    assert rc == 0, err
    b, rc, err = cli.agent()
    assert rc == 0, err
    ia = cli.wait_instance(f"chrome.s{a.agent_pid}")
    ib = cli.wait_instance(f"chrome.s{b.agent_pid}")
    assert ia and ib and ia["port"] != ib["port"]
    assert [int(c.rsplit(":", 1)[1]) for c in cli.npx_calls()] == [ia["port"], ib["port"]]


def test_sesion_sin_puertos(cli):
    for i in range(7):
        cli.run("ports", "add", f"chrome.p{i}", str(cli.base + 3 + i), check=True)
    p, rc, err = cli.agent()
    assert rc != 0
    used = " ".join(f"chrome.p{i}:{cli.base + 3 + i}" for i in range(7))
    msg = (f"browser-handler: no ports left for session {p.agent_pid} ({cli.base + 3}-{cli.base + 9} "
           f"in use: {used}); close sessions or free one with browser-handler ports rm")
    assert msg in err
    assert msg in (cli.state / f"chrome.s{p.agent_pid}.mcp-serve.log").read_text()
    assert cli.npx_calls() == []
    assert f"chrome.s{p.agent_pid}" not in cli.port_entries()


def test_sesion_con_instance_explicita(cli):
    cli.run("ports", "add", "chrome.admin", str(cli.base + 4), check=True)
    p, rc, err = cli.agent("--instance", "chrome.admin")
    assert rc == 0, err
    assert cli.npx_calls() == [url(cli.base + 4)]
    assert cli.wait_instance("chrome.admin") is not None
    assert f"chrome.s{p.agent_pid}" not in cli.port_entries()


def test_instancia_con_perfil(cli):
    cli.run("ports", "add", "chrome.admin", str(cli.base + 4), check=True)
    r = cli.run("mcp-serve", "--instance", "chrome.admin")
    assert r.returncode == 0, r.stderr
    assert r.stdout == ""
    assert cli.npx_calls() == [url(cli.base + 4)]
    inst = cli.wait_instance("chrome.admin")
    assert inst is not None and inst["port"] == cli.base + 4
    assert inst["profile_dir"] == str(cli.data / "chrome.admin")


def test_ya_corriendo_no_arranca_otra(cli):
    cli.run("start", check=True)
    pid = cli.instances()["chrome"]["pid"]
    r = cli.run("mcp-serve")
    assert r.returncode == 0, r.stderr
    assert r.stdout == ""
    assert cli.npx_calls() == [url(cli.base)]
    assert "active" not in (cli.state / "chrome.mcp-serve.log").read_text()
    time.sleep(0.5)
    assert cli.instances()["chrome"]["pid"] == pid


def test_instancia_sin_registro(cli):
    r = cli.run("mcp-serve", "--instance", "chrome.nada")
    assert r.returncode != 0
    assert r.stdout == ""
    assert "chrome.nada" in r.stderr
    assert cli.npx_calls() == []
    assert cli.instances() == {}
    assert not (cli.state / "chrome.nada.mcp-serve.log").exists()


def test_instancia_invalida(cli):
    r = cli.run("mcp-serve", "--instance", "firefox")
    assert r.returncode != 0 and r.stdout == ""
    assert cli.npx_calls() == []


def test_sin_npx(cli):
    for ext in ("", ".cmd", ".py"):  # write_fake leaves npx.py + npx.cmd on Windows
        (cli.home.parent / "bin" / f"npx{ext}").unlink(missing_ok=True)
    # The system dirs of PATH may have a real npx (/usr/bin/npx on Linux): leave out any dir that has one,
    # keeping a python3 for the launcher's shebang (it lives next to npx there)
    py = cli.tmp / "py"
    py.mkdir()
    if os.name != "nt":
        (py / "python3").symlink_to(sys.executable)
    cli.env["PATH"] = os.pathsep.join([str(py)] + [d for d in cli.env["PATH"].split(os.pathsep)
                                      if not (shutil.which("npx", path=d) or shutil.which("npx.cmd", path=d))])
    r = cli.run("mcp-serve")
    assert r.returncode != 0
    assert r.stdout == ""
    assert "npx" in r.stderr
    assert cli.instances() == {}


def mcp_add(cli, server):
    prefix = f"mcp add-json -s local {server} "
    add = [l for l in cli.claude_log.read_text().splitlines() if l.startswith("mcp add-json")]
    assert len(add) == 1 and add[0].startswith(prefix)
    return json.loads(add[0][len(prefix):])


def test_mcp_on_registra_mcp_serve(cli):
    cli.run("mcp", "on", str(cli.project), check=True)
    cfg = mcp_add(cli, "browser-handler")
    assert cfg["command"] == str(CLI)
    assert cfg["args"] == ["mcp-serve"]


def test_mcp_on_instancia_registra_mcp_serve(cli):
    cli.run("ports", "add", "chrome.x", str(cli.base + 3), check=True)
    cli.run("mcp", "on", str(cli.project), "--instance", "chrome.x", check=True)
    cfg = mcp_add(cli, "browser-handler-chrome-x")
    assert cfg["command"] == str(CLI)
    assert cfg["args"] == ["mcp-serve", "--instance", "chrome.x"]
    assert cli.instances() == {}


def test_plantilla():
    s = json.loads((REPO / "mcp" / "browser-handler.mcp.json").read_text())["mcpServers"]["browser-handler"]
    assert s == {"command": "browser-handler", "args": ["mcp-serve"]}


def test_ayuda_menciona_mcp_serve(cli):
    assert "mcp-serve" in cli.run("--help", check=True).stdout


def test_agente_hijo_comparte_la_instancia_del_raiz(cli):
    # A child agent (separate process under another agent) opens no browser: uses the root ancestor's instance
    inner = write_fake(cli.tmp, "hijo", FAKE_AGENT.replace(
        'str(os.getpid())', 'os.environ["OUTER"] + " " + str(os.getpid())'))
    write_fake(cli.bindir, "agente-falso", "import json, os, subprocess, time\n"
               "os.environ['OUTER'] = str(os.getpid())\n"
               "open(os.environ['FAKE_OUT'] + '.outer', 'w').write(os.environ['OUTER'])\n"
               "subprocess.Popen(json.loads(os.environ['FAKE_INNER']))\n"
               "time.sleep(600)\n")
    out = cli.tmp / "agent0"
    env = dict(cli.env, FAKE_CLI=str(CLI), FAKE_OUT=str(out), FAKE_INNER=json.dumps(fake_argv(inner)))
    p = subprocess.Popen(fake_argv(cli.agent_bin), env=env, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    cli.agents.append(p)
    rc = out.with_suffix(".rc")
    end = time.time() + 30
    while time.time() < end and not (rc.exists() and rc.read_text().strip()):
        time.sleep(0.1)
    try:
        assert rc.read_text().strip() == "0", out.with_suffix(".err").read_text()
        outer = out.with_suffix(".outer").read_text()  # the interpreter's own pid (Popen's is a launcher on Windows)
        assert cli.wait_instance(f"chrome.s{outer}") is not None
        assert len([n for n in cli.instances() if ".s" in n]) == 1
    finally:
        for c in psutil.Process(p.pid).children(recursive=True):
            c.kill()
        kill_pid(int(out.with_suffix(".outer").read_text()))


def test_proxy_se_cierra_solo_si_muere_el_agente(cli):
    # kill -9 of the agent: without SessionEnd or menu bar, the proxy detects the dead owner and cleans up
    cli.env["BROWSER_HANDLER_OWNER_POLL"] = "0.3"
    p, rc, err = cli.agent()
    assert rc == 0, err
    name = f"chrome.s{p.agent_pid}"
    assert cli.wait_instance(name) is not None
    assert (cli.data / name).exists()
    cli.kill_agent(p)
    end = time.time() + 30
    while time.time() < end and (name in cli.instances() or (cli.data / name).exists()
                                 or name in cli.port_entries()):
        time.sleep(0.2)
    assert name not in cli.instances()
    assert not (cli.data / name).exists()
    assert name not in cli.port_entries()


def test_status_muestra_el_nombre_de_la_sesion(cli):
    p, rc, err = cli.agent()
    assert rc == 0, err
    sessions = cli.home / ".claude" / "sessions"
    sessions.mkdir(parents=True)
    (sessions / f"{p.agent_pid}.json").write_text(json.dumps({"pid": p.agent_pid, "name": "Mi sesión"}, ensure_ascii=False),
                                                  encoding="utf-8")
    assert cli.wait_instance(f"chrome.s{p.agent_pid}") is not None
    st = json.loads(cli.run("status", "--json").stdout)
    assert [i["session"] for i in st["instances"]] == ["Mi sesión"]
    # The session's tab doesn't count, and the work page only appears when the agent lists pages
    assert [i["tabs"] for i in st["instances"]] == [0]
