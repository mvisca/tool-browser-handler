import asyncio
import json
import re
import os
import signal
import socket
import subprocess
import time

import aiohttp
import pytest

from conftest import REPO, TESTS

CLI = REPO / "bin" / "browser-handler"


def port_free(p):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", p))
        except OSError:
            return False
    return True


def free_base():
    # Rango de 10 puertos libres para BROWSER_HANDLER_PORT_BASE (no pisa 9222-9231 de la máquina)
    for base in range(29220, 40000, 10):
        if all(port_free(p) for p in range(base, base + 10)):
            return base
    raise RuntimeError("sin rango libre")


def proxy_alive(pid):
    out = subprocess.run(["ps", "-p", str(pid), "-ww", "-o", "stat=,command="],
                         capture_output=True, text=True).stdout.strip()
    return bool(out) and not out.startswith("Z") and "browser-handler-proxy" in out


class Env:
    def __init__(self, tmp_path):
        self.home = tmp_path / "home"
        self.state = tmp_path / "state"
        self.data = tmp_path / "data"
        bindir = tmp_path / "bin"
        for d in (self.home, self.state, self.data, bindir):
            d.mkdir()
        self.claude_log = tmp_path / "claude.log"
        claude = bindir / "claude"
        claude.write_text('#!/bin/bash\necho "$*" >> "$FAKE_CLAUDE_LOG"\nexit 0\n')
        claude.chmod(0o755)
        # npx falso: registra argv y sale 0 sin escribir nada en stdout
        self.npx_log = tmp_path / "npx.log"
        npx = bindir / "npx"
        npx.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$FAKE_NPX_LOG"\nexit 0\n')
        npx.chmod(0o755)
        # Agente falso: se declara agente (BROWSER_HANDLER_TEST_AGENT=$$), lanza mcp-serve y queda vivo
        self.agent_bin = bindir / "agente-falso"
        self.agent_bin.write_text(
            '#!/bin/bash\nexport BROWSER_HANDLER_TEST_AGENT=$$\n'
            '"$FAKE_CLI" mcp-serve $FAKE_ARGS 2>"$FAKE_OUT.err"\necho $? >"$FAKE_OUT.rc"\nexec sleep 600\n')
        self.agent_bin.chmod(0o755)
        self.agents = []
        self.tmp = tmp_path
        self.project = tmp_path / "project"
        self.project.mkdir()
        # Aislamiento total: HOME, estado y datos temporales; navegador, aprobador y claude falsos
        self.env = {
            "PATH": f"{bindir}:/usr/bin:/bin:/usr/sbin:/sbin",
            "HOME": str(self.home),
            "BROWSER_HANDLER_STATE_DIR": str(self.state),
            "BROWSER_HANDLER_DATA_DIR": str(self.data),
            "BROWSER_HANDLER_BIN": str(TESTS / "fake_browser.py"),
            "BROWSER_HANDLER_APPROVER": str(TESTS / "fake_approver"),
            "BROWSER_HANDLER": "chrome",
            "BROWSER_HANDLER_INSTALLED": "chrome brave chromium",   # independiente de lo instalado en la Mac
            "BROWSER_HANDLER_HABITUAL": "",
            "FAKE_ANSWER": "N",
            "FAKE_CLAUDE_LOG": str(self.claude_log),
            "BROWSER_HANDLER_NO_PROC_SCAN": "1",
            "FAKE_NPX_LOG": str(self.npx_log),
            # Sin agente identificable salvo el agente falso (no sube hasta el claude real)
            "BROWSER_HANDLER_TEST_AGENT": "",
        }
        self.base = free_base()
        self.env["BROWSER_HANDLER_PORT_BASE"] = str(self.base)
        self.seen_pids = set()

    def run(self, *args, check=False, input=None):
        r = subprocess.run([str(CLI), *args], env=self.env, capture_output=True, text=True, timeout=60,
                           input=input)
        self.note_pids()
        if check:
            assert r.returncode == 0, r.stdout + r.stderr
        return r

    def instances(self):
        d = self.state / "instances"
        out = {}
        if d.exists():
            for f in d.glob("*.json"):
                out[f.stem] = json.loads(f.read_text())
        return out

    def npx_calls(self):
        return self.npx_log.read_text().splitlines() if self.npx_log.exists() else []

    def agent(self, *args):
        """Lanza un agente falso que ejecuta mcp-serve; devuelve (proceso, rc, stderr)."""
        out = self.tmp / f"agent{len(self.agents)}"
        env = dict(self.env, FAKE_CLI=str(CLI), FAKE_OUT=str(out), FAKE_ARGS=" ".join(args))
        p = subprocess.Popen([str(self.agent_bin)], env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.agents.append(p)
        rc = out.with_suffix(".rc")
        assert wait_for(lambda: rc.exists() and rc.read_text().strip() != "", 30)
        return p, int(rc.read_text()), out.with_suffix(".err").read_text()

    def port_entries(self):
        f = self.state / "ports"
        if not f.exists():
            return {}
        return {l.split()[0]: int(l.split()[1]) for l in f.read_text().splitlines()
                if l.strip() and not l.startswith("#")}

    def note_pids(self):
        for i in self.instances().values():
            self.seen_pids.add(i["pid"])

    def cleanup(self):
        for p in self.agents:
            if p.poll() is None:
                p.kill()
                p.wait()
        # El arranque en segundo plano de mcp-serve puede seguir en curso
        for f in self.state.glob("*.mcp-serve.log"):
            name = f.name[:-len(".mcp-serve.log")]
            wait_for(lambda: name in self.instances() or "did not start" in f.read_text()
                     or "in use" in f.read_text() or "no ports left" in f.read_text(), 3)
        self.note_pids()
        self.run("stop", "--all")
        # Solo procesos que arrancó este test (pids leídos del estado aislado) y que siguen siendo el proxy
        for pid in self.seen_pids:
            if proxy_alive(pid):
                os.kill(pid, signal.SIGKILL)


def wait_for(cond, timeout=15):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.1)
    return False


@pytest.fixture
def cli(tmp_path):
    e = Env(tmp_path)
    yield e
    e.cleanup()


def test_start_dos_instancias_y_stop(cli):
    cli.run("start", "--profile", "admin", check=True)
    cli.run("start", check=True)
    inst = cli.instances()
    assert set(inst) == {"chrome", "chrome.admin"}
    # Puerto por nombre, no por orden de llegada
    assert inst["chrome"]["port"] == cli.base
    assert inst["chrome.admin"]["port"] == cli.base + 3
    assert inst["chrome.admin"]["profile_dir"] == str(cli.data / "chrome.admin")
    assert inst["chrome"]["profile_dir"] == str(cli.data / "chrome")
    assert (cli.data / "chrome.admin").is_dir() and (cli.data / "chrome").is_dir()

    # Ya en marcha: no lanza otra
    cli.run("start", "--profile", "admin", check=True)
    assert cli.instances()["chrome.admin"]["pid"] == inst["chrome.admin"]["pid"]

    # Sin nombre y con dos instancias: error
    r = cli.run("stop")
    assert r.returncode != 0
    assert set(cli.instances()) == {"chrome", "chrome.admin"}

    cli.run("stop", "chrome.admin", check=True)
    assert set(cli.instances()) == {"chrome"}
    assert not proxy_alive(inst["chrome.admin"]["pid"])
    assert proxy_alive(inst["chrome"]["pid"])

    cli.run("start", "--profile", "x2", check=True)
    cli.run("stop", "--all", check=True)
    assert cli.instances() == {}
    assert not proxy_alive(inst["chrome"]["pid"])


def test_stop_sin_nombre_con_una(cli):
    cli.run("start", check=True)
    pid = cli.instances()["chrome"]["pid"]
    cli.run("stop", check=True)
    assert cli.instances() == {}
    assert not proxy_alive(pid)


def test_perfil_invalido(cli):
    r = cli.run("start", "--profile", "Mal/perfil")
    assert r.returncode != 0
    assert cli.instances() == {}


def test_huerfano_se_borra(cli):
    d = cli.state / "instances"
    d.mkdir()
    (d / "chrome.json").write_text(json.dumps({"name": "chrome", "port": 9222, "pid": 999999, "browser_pid": 999998,
                                               "profile_dir": "x", "browser_bin": "x", "token": "t", "started": "x"}))
    r = cli.run("status", "--json")
    assert json.loads(r.stdout)["instances"] == []
    assert not (d / "chrome.json").exists()


def test_pause_resume(cli):
    cli.run("pause", check=True)
    assert (cli.state / "paused").exists()
    assert "PAUSED (human in control)" in cli.run("status").stdout
    assert json.loads(cli.run("status", "--json").stdout)["paused"] is True
    cli.run("resume", check=True)
    assert not (cli.state / "paused").exists()
    assert "PAUSADO" not in cli.run("status").stdout
    assert json.loads(cli.run("status", "--json").stdout)["paused"] is False


def test_whitelist(cli):
    wl = cli.state / "whitelist"
    out = cli.run("whitelist", check=True).stdout
    assert wl.exists()
    assert "Page.enable" in out.split()
    cli.run("whitelist", "add", "Page.navigate", check=True)
    assert "Page.navigate" in wl.read_text().splitlines()
    assert "Page.navigate" in cli.run("whitelist", "list", check=True).stdout.split()
    cli.run("whitelist", "add", "Network.get*", check=True)
    assert "Network.get*" in wl.read_text().splitlines()
    for bad in ("foo", "Page.navigate;rm", "page.navigate", ""):
        assert cli.run("whitelist", "add", bad).returncode != 0
    cli.run("whitelist", "rm", "Page.navigate", check=True)
    assert "Page.navigate" not in wl.read_text().splitlines()
    assert "Page.enable" in wl.read_text().splitlines()
    assert cli.run("whitelist", "rm", "Page.navigate").returncode != 0


def test_status_json(cli):
    r = cli.run("status", "--json")
    assert r.returncode == 3
    d = json.loads(r.stdout)
    for k in ("port", "default", "exposed", "installed", "own", "others", "sessions", "profiles",
              "paused", "instances"):
        assert k in d
    assert d["own"] is None and d["instances"] == []

    cli.run("start", check=True)
    cli.run("start", "--profile", "admin", check=True)
    inst = cli.instances()
    r = cli.run("status", "--json")
    assert r.returncode == 0, r.stdout
    d = json.loads(r.stdout)
    assert d["paused"] is False
    by = {i["name"]: i for i in d["instances"]}
    assert set(by) == {"chrome", "chrome.admin"}
    a = by["chrome.admin"]
    assert a["browser"] == "chrome" and a["profile"] == "admin"
    assert a["port"] == inst["chrome.admin"]["port"]
    assert a["pid"] == inst["chrome.admin"]["pid"]
    assert a["browser_pid"] == inst["chrome.admin"]["browser_pid"]
    assert a["tabs"] == 1 and [x["type"] for x in a["pages"]] == ["page"]
    assert a["pending"] == []
    assert by["chrome"]["profile"] == "default"
    own = d["own"]
    assert own["pid"] == inst["chrome"]["browser_pid"]
    assert own["name"] == "chrome"
    assert own["addrs"] == [f"127.0.0.1:{inst['chrome']['port']}"]
    assert own["tabs"] == 1

    assert d["ports"] == {"chrome": cli.base, "brave": cli.base + 1, "chromium": cli.base + 2,
                          "chrome.admin": cli.base + 3}

    txt = cli.run("status").stdout
    assert f"chrome.admin:{a['port']}" in txt and f"chrome:{cli.base}" in txt


async def ws_commands(info, cmds):
    url = f"ws://127.0.0.1:{info['port']}/devtools/browser/{info['token']}"
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(url) as ws:
            for i, m in enumerate(cmds, 1):
                await ws.send_str(json.dumps({"id": i, "method": m, "params": {}}))
                while True:
                    msg = json.loads((await asyncio.wait_for(ws.receive(), 10)).data)
                    if msg.get("id") == i:
                        break


def test_actions(cli):
    cli.run("start", check=True)
    info = cli.instances()["chrome"]
    asyncio.run(ws_commands(info, ["DOM.getDocument", "Page.navigate"]))
    out = cli.run("actions", check=True).stdout.splitlines()
    assert len(out) == 3
    assert out[0].split()[1:] == ["chrome", "whitelist", "DOM.getDocument"]
    assert out[1].split()[1:] == ["chrome", "requested", "Page.navigate"]
    assert out[2].split()[1:] == ["chrome", "N", "Page.navigate"]
    assert cli.run("actions", "1", check=True).stdout.splitlines() == out[2:]


def test_mcp_instancia(cli):
    # Sin entrada en el registro: error
    r = cli.run("mcp", "on", str(cli.project), "--instance", "chrome.admin")
    assert r.returncode != 0
    assert "add-json" not in (cli.claude_log.read_text() if cli.claude_log.exists() else "")

    cli.run("start", "--profile", "admin", check=True)
    port = cli.instances()["chrome.admin"]["port"]
    assert port == cli.base + 3
    cli.run("mcp", "on", str(cli.project), "--instance", "chrome.admin", check=True)
    lines = cli.claude_log.read_text().splitlines()
    add = [l for l in lines if l.startswith("mcp add-json")]
    assert len(add) == 1
    prefix = "mcp add-json -s local browser-handler-chrome-admin "
    assert add[0].startswith(prefix)
    cfg = json.loads(add[0][len(prefix):])
    assert cfg["command"] == str(CLI)
    assert cfg["args"] == ["mcp-serve", "--instance", "chrome.admin"]

    cli.run("mcp", "off", "--instance", "chrome.admin", str(cli.project), check=True)
    assert "mcp remove -s local browser-handler-chrome-admin" in cli.claude_log.read_text()


def test_mcp_por_defecto(cli):
    cli.run("mcp", "on", str(cli.project), check=True)
    add = [l for l in cli.claude_log.read_text().splitlines() if l.startswith("mcp add-json")]
    prefix = "mcp add-json -s local browser-handler "
    assert len(add) == 1 and add[0].startswith(prefix)
    assert json.loads(add[0][len(prefix):]) == {"command": str(CLI), "args": ["mcp-serve"]}


def test_sessions_cli(cli):
    sess_dir = cli.state / "sessions"
    sess_dir.mkdir(parents=True, exist_ok=True)
    my_pid = os.getpid()
    (sess_dir / "claude-test-id").write_text(f"{my_pid} claude {cli.project}\n")
    (sess_dir / "dead-test-id").write_text(f"9999999 claude {cli.project}\n")
    # Nombre y color de la sesión: ~/.claude/sessions/<pid>.json y el último agent-color de su transcript
    cs = cli.home / ".claude" / "sessions"
    cs.mkdir(parents=True)
    (cs / f"{my_pid}.json").write_text(json.dumps({"pid": my_pid, "sessionId": "sid-1", "cwd": str(cli.project),
                                                   "name": "mi-sesion"}))
    proj = cli.home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(cli.project))
    proj.mkdir(parents=True)
    (proj / "sid-1.jsonl").write_text('{"type":"agent-color","agentColor":"blue"}\n{"type":"user"}\n'
                                      '{"type":"agent-color","agentColor":"green"}\n')

    assert "Claude Code sessions: 1" in cli.run("status").stdout
    data = json.loads(cli.run("status", "--json").stdout)
    sessions = {s["id"]: s for s in data["sessions"]}
    assert set(sessions) == {"claude-test-id"}
    s = sessions["claude-test-id"]
    assert (s["pid"], s["cwd"], s["name"], s["color"]) == (my_pid, str(cli.project), "mi-sesion", "green")
    assert f"claude-t · pid {my_pid} · {cli.project}" in cli.run("sessions").stdout


def test_nombre_y_color_de_sesion_sin_fichero_de_sesion(cli):
    """Sin <pid>.json de la sesión, nombre y color salen vacíos sin abortar (set -e cortaba el JSON de
    status a medias y el icono mostraba «?»)."""
    funcs = 'source <(sed -n "/^jstr()/p; /^session_name_of()/,/^}/p; /^session_color_of()/,/^}/p" "$1")'
    r = subprocess.run(["bash", "-c", f'set -euo pipefail; {funcs}; CLAUDE_SESSIONS="$2"; '
                        'echo "[$(session_name_of 4242)][$(session_color_of 4242)]"', "_", str(CLI),
                        str(cli.home / "no-existe")], capture_output=True, text=True)
    assert (r.returncode, r.stdout.strip()) == (0, "[][]"), r.stderr


def test_sessions_ignora_daemon_y_procesos_de_reserva(cli, tmp_path):
    """El daemon de Claude Code y sus procesos auxiliares no son sesiones; un proceso de reserva solo
    cuenta cuando Claude Code le asignó una sesión (su <pid>.json)."""
    claude = tmp_path / "bin" / "claude"
    claude.unlink()
    claude.symlink_to("/bin/bash")   # comm «claude» y argv intacto (yes lo reescribe)
    procs = {k: subprocess.Popen([str(claude), "-c", "sleep 30; :", *a], cwd=str(cli.project))
             for k, a in {"daemon": ["daemon", "run"], "pty": ["bg-pty-host", "--bg-pty-host", "x.sock"],
                          "spare": ["bg-spare", "--bg-spare", "a.sock"], "job": ["bg-spare", "--bg-spare", "b.sock"],
                          "cli": []}.items()}
    try:
        cs = cli.home / ".claude" / "sessions"
        cs.mkdir(parents=True)
        (cs / f"{procs['job'].pid}.json").write_text(json.dumps({"pid": procs["job"].pid, "name": "job"}))
        env = dict(cli.env)
        env.pop("BROWSER_HANDLER_NO_PROC_SCAN", None)
        r = subprocess.run([str(CLI), "status", "--json"], env=env, capture_output=True, text=True, timeout=30)
        pids = {s["pid"] for s in json.loads(r.stdout)["sessions"]}
        assert {procs["job"].pid, procs["cli"].pid} <= pids
        assert not pids & {procs["daemon"].pid, procs["pty"].pid, procs["spare"].pid}
    finally:
        for p in procs.values():
            p.terminate()
            p.wait(timeout=5)


def test_logs_viejos_de_instancias_paradas_se_borran(cli):
    import time as _t
    cli.state.mkdir(exist_ok=True)
    viejo = _t.time() - 4 * 86400
    for n in ("chrome.s1.proxy.log", "chrome.s1.browser.log", "brave.mcp-serve.log", "menubar.log"):
        f = cli.state / n
        f.write_text("x")
        os.utime(f, (viejo, viejo))
    (cli.state / "chrome.s2.proxy.log").write_text("reciente")
    env = dict(cli.env, BROWSER_HANDLER_TEST_AGENT=str(os.getpid()))
    subprocess.run([str(CLI), "session-start"], env=env, input='{"session_id": "abc", "cwd": "/tmp"}',
                   capture_output=True, text=True, timeout=30)
    assert sorted(f.name for f in cli.state.glob("*.log")) == ["chrome.s2.proxy.log", "menubar.log"]


def session_instance(cli, p):
    name = f"chrome.s{p.pid}"
    assert wait_for(lambda: name in cli.instances(), 20), name
    cli.note_pids()
    return name


def test_session_end_libera_solo_su_instancia(cli):
    a, rc, err = cli.agent()
    assert rc == 0, err
    b, rc, err = cli.agent()
    assert rc == 0, err
    na, nb = session_instance(cli, a), session_instance(cli, b)
    sess = cli.state / "sessions"
    sess.mkdir(exist_ok=True)
    (sess / "sess-a").write_text(f"{a.pid} claude {cli.project}\n")
    (sess / "sess-b").write_text(f"{b.pid} claude {cli.project}\n")
    pa = cli.instances()[na]["pid"]
    a.kill()
    a.wait()
    cli.run("session-end", input=json.dumps({"session_id": "sess-a", "reason": "other"}), check=True)
    assert wait_for(lambda: na not in cli.instances() and not (cli.data / na).exists()
                    and na not in cli.port_entries(), 30)
    assert not proxy_alive(pa)
    # La otra sesión sigue viva: conserva instancia, perfil y puerto
    assert nb in cli.instances()
    assert (cli.data / nb).is_dir()
    assert nb in cli.port_entries()


def test_status_recoge_huerfanas(cli):
    a, rc, err = cli.agent()
    assert rc == 0, err
    na = session_instance(cli, a)
    pa = cli.instances()[na]["pid"]
    assert na in cli.port_entries()
    a.kill()
    a.wait()
    r = cli.run("status", "--json")
    d = json.loads(r.stdout)
    assert d["instances"] == []
    assert na not in cli.instances()
    assert not (cli.data / na).exists()
    assert na not in cli.port_entries()
    assert not proxy_alive(pa)


def test_status_recoge_perfil_y_puerto_sin_instancia(cli):
    (cli.data / "chrome.s999999").mkdir()
    cli.run("ports", "add", "chrome.s999999", str(cli.base + 5), check=True)
    cli.run("status")
    assert not (cli.data / "chrome.s999999").exists()
    assert "chrome.s999999" not in cli.port_entries()



def test_eleccion_de_navegador(cli):
    """Sin elección y con varios instalados se pide elegir (recomendando uno que no sea el habitual);
    con uno solo se usa ese; una elección que ya no está instalada vuelve a pedir elegir."""
    cli.env.pop("BROWSER_HANDLER")
    cli.env.update(BROWSER_HANDLER_INSTALLED="chrome brave", BROWSER_HANDLER_HABITUAL="chrome")
    r = cli.run("start")
    assert r.returncode == 1 and "the development browser has not been chosen" in r.stderr
    assert "recommended: brave (chrome is the user's usual browser" in r.stderr
    d = json.loads(cli.run("status", "--json").stdout)
    assert (d["default"], d["recommended"], d["habitual"], d["installed"]) == ("", "brave", "chrome", ["chrome", "brave"])
    env = dict(cli.env, BROWSER_HANDLER_TEST_AGENT=str(os.getpid()))
    out = subprocess.run([str(CLI), "session-start"], env=env, input='{"session_id": "abc", "cwd": "/tmp"}',
                         capture_output=True, text=True, timeout=30).stdout
    assert "the development browser has not been chosen" in out
    assert "doctor" in cli.run("doctor").stdout and "FAIL  the development browser has not been chosen" in cli.run("doctor").stdout

    assert "is not installed" in cli.run("use", "chromium").stderr
    cli.run("use", "brave", check=True)
    assert "default: brave" in cli.run("use").stdout
    cli.env["BROWSER_HANDLER_INSTALLED"] = "chrome"
    assert "brave is no longer installed" in cli.run("start").stderr

    (cli.state / "browser").unlink()
    assert json.loads(cli.run("status", "--json").stdout)["default"] == "chrome"
