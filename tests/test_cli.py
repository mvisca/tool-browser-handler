import asyncio
import json
import re
import os
import socket
import subprocess
import time

import sys

import aiohttp
import psutil
import pytest

from conftest import REPO, TESTS, WIN, cli_argv, fake_argv, isolated_env, kill_pid, write_fake

CLI = REPO / "bin" / "browser-handler"
LAUNCHER = TESTS / "cli_launcher.py"

# Fake agent: declares itself an agent (BROWSER_HANDLER_TEST_AGENT=<its pid>), runs mcp-serve and stays alive
FAKE_AGENT = '''import os, subprocess, sys, time
os.environ["BROWSER_HANDLER_TEST_AGENT"] = str(os.getpid())
cli = os.environ["FAKE_CLI"]
# On Windows a venv's python.exe is a launcher: Popen.pid is not the interpreter's own pid, so report it
with open(os.environ["FAKE_OUT"] + ".pid", "w") as f:
    f.write("%d" % os.getpid())
argv = ([sys.executable, cli] if sys.platform == "win32" else [cli]) + ["mcp-serve", *os.environ.get("FAKE_ARGS", "").split()]
out = os.environ["FAKE_OUT"]
with open(out + ".err", "w") as err:
    rc = subprocess.call(argv, stderr=err)
with open(out + ".rc", "w") as f:
    f.write(f"{rc}\\n")
time.sleep(600)
'''


def fake_logger(bindir, name, log_var):
    """Python fake: appends its arguments to the file in $log_var and exits 0."""
    return write_fake(bindir, name, "import os, sys\n"
                      f"with open(os.environ[{log_var!r}], 'a') as f:\n"
                      "    f.write(' '.join(sys.argv[1:]) + '\\n')\n")


def system_path(bindir):
    dirs = [str(bindir)]
    if WIN:
        root = os.environ.get("SystemRoot", r"C:\\Windows")
        dirs += [os.path.join(root, "System32"), root]
    else:
        dirs += ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    return os.pathsep.join(dirs)


def port_free(p):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", p))
        except OSError:
            return False
    return True


def free_base():
    # Range of 10 free ports for BROWSER_HANDLER_PORT_BASE (doesn't clash with the machine's 9222-9231)
    for base in range(29220, 40000, 10):
        if all(port_free(p) for p in range(base, base + 10)):
            return base
    raise RuntimeError("sin rango libre")


def proxy_alive(pid):
    try:
        p = psutil.Process(pid)
        return p.status() != psutil.STATUS_ZOMBIE and "browser-handler-proxy" in " ".join(p.cmdline())
    except psutil.Error:
        return False


class Env:
    def __init__(self, tmp_path):
        self.home = tmp_path / "home"
        self.state = tmp_path / "state"
        self.data = tmp_path / "data"
        bindir = tmp_path / "bin"
        for d in (self.home, self.state, self.data, bindir):
            d.mkdir()
        self.claude_log = tmp_path / "claude.log"
        fake_logger(bindir, "claude", "FAKE_CLAUDE_LOG")
        # Fake npx: logs argv and exits 0 without writing to stdout
        self.npx_log = tmp_path / "npx.log"
        fake_logger(bindir, "npx", "FAKE_NPX_LOG")
        self.bindir = bindir
        self.agent_bin = write_fake(bindir, "agente-falso", FAKE_AGENT)
        self.agents = []
        self.tmp = tmp_path
        self.project = tmp_path / "project"
        self.project.mkdir()
        # Full isolation: temporary HOME, state and data; fake browser, approver and claude
        self.env = {
            "PATH": system_path(bindir),
            "HOME": str(self.home),
            "BROWSER_HANDLER_STATE_DIR": str(self.state),
            "BROWSER_HANDLER_DATA_DIR": str(self.data),
            "BROWSER_HANDLER_BIN": str(TESTS / "fake_browser.py"),
            "BROWSER_HANDLER_APPROVER": str(TESTS / "fake_approver"),
            "BROWSER_HANDLER": "chrome",
            "BROWSER_HANDLER_INSTALLED": "chrome brave chromium",   # independent of what's installed on the Mac
            "BROWSER_HANDLER_HABITUAL": "",
            "FAKE_ANSWER": "N",
            "FAKE_CLAUDE_LOG": str(self.claude_log),
            "BROWSER_HANDLER_NO_PROC_SCAN": "1",
            "FAKE_NPX_LOG": str(self.npx_log),
            # No identifiable agent except the fake one (doesn't walk up to the real claude)
            "BROWSER_HANDLER_TEST_AGENT": "",
            # Read only by tests/cli_launcher.py: resume / whitelist add never open a window
            "FAKE_CHALLENGE": "ok",
        }
        self.base = free_base()
        self.env["BROWSER_HANDLER_PORT_BASE"] = str(self.base)
        self.env = isolated_env(self.env, home=self.home)
        self.seen_pids = set()

    def run(self, *args, check=False, input=None):
        r = subprocess.run([sys.executable, str(LAUNCHER), *args], env=self.env, capture_output=True, encoding="utf-8", errors="replace",
                           timeout=60, input=input)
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
        """Launches a fake agent that runs mcp-serve; returns (process, rc, stderr)."""
        out = self.tmp / f"agent{len(self.agents)}"
        env = dict(self.env, FAKE_CLI=str(CLI), FAKE_OUT=str(out), FAKE_ARGS=" ".join(args))
        p = subprocess.Popen(fake_argv(self.agent_bin), env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.agents.append(p)
        rc = out.with_suffix(".rc")
        assert wait_for(lambda: rc.exists() and rc.read_text().strip() != "", 30)
        p.agent_pid = int(out.with_suffix(".pid").read_text())
        return p, int(rc.read_text()), out.with_suffix(".err").read_text()

    def kill_agent(self, p):
        kill_pid(p.agent_pid)
        p.kill()
        p.wait()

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
            if getattr(p, "agent_pid", 0):
                kill_pid(p.agent_pid)
            if p.poll() is None:
                p.kill()
                p.wait()
        # mcp-serve's background startup may still be running
        for f in self.state.glob("*.mcp-serve.log"):
            name = f.name[:-len(".mcp-serve.log")]
            wait_for(lambda: name in self.instances() or "did not start" in f.read_text()
                     or "in use" in f.read_text() or "no ports left" in f.read_text(), 3)
        self.note_pids()
        self.run("stop", "--all")
        # Only processes started by this test (pids read from the isolated state) that are still the proxy
        for pid in self.seen_pids:
            if proxy_alive(pid):
                kill_pid(pid)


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
    # Port by name, not by arrival order
    assert inst["chrome"]["port"] == cli.base
    assert inst["chrome.admin"]["port"] == cli.base + 3
    assert inst["chrome.admin"]["profile_dir"] == str(cli.data / "chrome.admin")
    assert inst["chrome"]["profile_dir"] == str(cli.data / "chrome")
    assert (cli.data / "chrome.admin").is_dir() and (cli.data / "chrome").is_dir()

    # Already running: doesn't launch another
    cli.run("start", "--profile", "admin", check=True)
    assert cli.instances()["chrome.admin"]["pid"] == inst["chrome.admin"]["pid"]

    # No name and two instances: error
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


@pytest.mark.parametrize("result", ["wrong", "cancel", "timeout", "injected"])
def test_resume_without_ok_challenge_changes_nothing(cli, result):
    cli.run("pause", check=True)
    cli.env["FAKE_CHALLENGE"] = result
    r = cli.run("resume")
    assert r.returncode == 1
    assert "challenge" in r.stderr
    assert (cli.state / "paused").exists()


def test_resume_when_not_paused_needs_no_challenge(cli):
    cli.env["FAKE_CHALLENGE"] = "cancel"
    assert cli.run("resume").returncode == 0


@pytest.mark.parametrize("result", ["wrong", "cancel", "timeout", "injected"])
def test_whitelist_add_without_ok_challenge_changes_nothing(cli, result):
    cli.run("whitelist", check=True)
    before = (cli.state / "whitelist").read_text()
    cli.env["FAKE_CHALLENGE"] = result
    r = cli.run("whitelist", "add", "Page.navigate")
    assert r.returncode == 1
    assert "challenge" in r.stderr
    assert (cli.state / "whitelist").read_text() == before


def test_whitelist_rm_and_list_need_no_challenge(cli):
    cli.run("whitelist", "add", "Page.navigate", check=True)
    cli.env["FAKE_CHALLENGE"] = "cancel"
    cli.run("whitelist", "list", check=True)
    cli.run("whitelist", "rm", "Page.navigate", check=True)


def test_ok_challenge_clears_pending_notice(cli):
    (cli.state / "notice").write_text(json.dumps({"ts": "x", "kind": "injected", "code": "123"}))
    cli.run("pause", check=True)
    cli.run("resume", check=True)
    assert not (cli.state / "notice").exists()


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


def test_whitelist_site(cli):
    wl = cli.state / "whitelist"
    site = "https://example.com"
    cli.run("whitelist", "add", "Input.dispatchMouseEvent", "--site", site, check=True)
    assert f"Input.dispatchMouseEvent@{site}" in wl.read_text().splitlines()
    cli.run("whitelist", "add", "Page.navigate", check=True)
    lines = cli.run("whitelist", "list", check=True).stdout.splitlines()
    scoped = [l for l in lines if l.startswith("Input.dispatchMouseEvent")]
    assert scoped and site in scoped[0] and "any site" not in scoped[0]
    assert "any site" in [l for l in lines if l.startswith("Page.enable")][0]
    assert cli.run("whitelist", "rm", "Input.dispatchMouseEvent", check=False).returncode != 0
    cli.run("whitelist", "rm", "Input.dispatchMouseEvent", "--site", site, check=True)
    assert f"Input.dispatchMouseEvent@{site}" not in wl.read_text()
    assert cli.run("whitelist", "add", "Page.navigate", "--site").returncode != 0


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


def test_actions_lee_a_traves_de_la_rotacion(cli):
    import gzip
    import json as _json
    st = cli.state
    def line(m):
        return _json.dumps({"ts": "t", "instance": "chrome", "decision": "N", "method": m}) + "\n"
    with gzip.open(st / "actions.jsonl.20231101-000000.gz", "wt") as f:
        f.write(line("A.one") + line("A.two"))
    (st / "actions.jsonl").write_text(line("A.three") + _json.dumps(
        {"ts": "t", "instance": "chrome", "decision": "whitelist", "method": "DOM.getDocument", "count": 7}) + "\n")
    out = cli.run("actions", "3", check=True).stdout.splitlines()
    assert [o.split()[-1] for o in out] == ["A.two", "A.three", "x7"]
    assert out[-1].split()[-2] == "DOM.getDocument"


def test_mcp_instancia(cli):
    # No registry entry: error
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
    # Session name and color: ~/.claude/sessions/<pid>.json and the last agent-color in its transcript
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
    """Without the session's <pid>.json, name and color come out empty without aborting (set -e cut
    status's JSON halfway and the icon showed "?")."""
    from browser_handler.cli import sessions
    from browser_handler.cli.common import load_config
    cfg = load_config(env=dict(cli.env, BROWSER_HANDLER_CLAUDE_SESSIONS=str(cli.home / "no-existe")))
    assert (sessions.session_name_of(cfg, 4242), sessions.session_color_of(cfg, 4242)) == ("", "")


def test_sessions_ignora_daemon_y_procesos_de_reserva(cli, tmp_path):
    """The Claude Code daemon and its helper processes are not sessions; a standby process only
    counts once Claude Code has assigned it a session (its <pid>.json)."""
    # Python processes with argv[0] = <bin>/claude (real executable=): that is what cmdline detection sees
    claude = str(tmp_path / "bin" / "claude")
    code = "import time; time.sleep(30)"
    procs = {k: subprocess.Popen([claude, "-c", code, *a], executable=sys.executable, cwd=str(cli.project))
             for k, a in {"daemon": ["daemon", "run"], "pty": ["bg-pty-host", "--bg-pty-host", "x.sock"],
                          "spare": ["bg-spare", "--bg-spare", "a.sock"], "job": ["bg-spare", "--bg-spare", "b.sock"],
                          "cli": []}.items()}
    try:
        cs = cli.home / ".claude" / "sessions"
        cs.mkdir(parents=True)
        (cs / f"{procs['job'].pid}.json").write_text(json.dumps({"pid": procs["job"].pid, "name": "job"}))
        env = dict(cli.env)
        env.pop("BROWSER_HANDLER_NO_PROC_SCAN", None)
        r = subprocess.run(cli_argv("status", "--json"), env=env, capture_output=True, encoding="utf-8", errors="replace", timeout=30)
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
    subprocess.run(cli_argv("session-start"), env=env, input='{"session_id": "abc", "cwd": "/tmp"}',
                   capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    assert sorted(f.name for f in cli.state.glob("*.log")) == ["chrome.s2.proxy.log", "menubar.log"]


def session_instance(cli, p):
    name = f"chrome.s{p.agent_pid}"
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
    (sess / "sess-a").write_text(f"{a.agent_pid} claude {cli.project}\n")
    (sess / "sess-b").write_text(f"{b.agent_pid} claude {cli.project}\n")
    pa = cli.instances()[na]["pid"]
    cli.kill_agent(a)
    cli.run("session-end", input=json.dumps({"session_id": "sess-a", "reason": "other"}), check=True)
    assert wait_for(lambda: na not in cli.instances() and not (cli.data / na).exists()
                    and na not in cli.port_entries(), 30)
    assert not proxy_alive(pa)
    # The other session is still alive: keeps instance, profile and port
    assert nb in cli.instances()
    assert (cli.data / nb).is_dir()
    assert nb in cli.port_entries()


def test_status_recoge_huerfanas(cli):
    a, rc, err = cli.agent()
    assert rc == 0, err
    na = session_instance(cli, a)
    pa = cli.instances()[na]["pid"]
    assert na in cli.port_entries()
    cli.kill_agent(a)
    r = cli.run("status", "--json")
    d = json.loads(r.stdout)
    assert d["instances"] == []
    assert na not in cli.instances()
    assert not (cli.data / na).exists()
    assert na not in cli.port_entries()
    assert wait_for(lambda: not proxy_alive(pa), 15)  # the proxy exits on its own after SIGTERM


def test_status_recoge_perfil_y_puerto_sin_instancia(cli):
    (cli.data / "chrome.s999999").mkdir()
    cli.run("ports", "add", "chrome.s999999", str(cli.base + 5), check=True)
    cli.run("status")
    assert not (cli.data / "chrome.s999999").exists()
    assert "chrome.s999999" not in cli.port_entries()



def test_eleccion_de_navegador(cli):
    """With no choice and several installed, asks to choose (recommending one that isn't the usual one);
    with only one, that one is used; a choice that is no longer installed asks again."""
    cli.env.pop("BROWSER_HANDLER")
    cli.env.update(BROWSER_HANDLER_INSTALLED="chrome brave", BROWSER_HANDLER_HABITUAL="chrome")
    r = cli.run("start")
    assert r.returncode == 1 and "the development browser has not been chosen" in r.stderr
    assert "recommended: brave (chrome is the user's usual browser" in r.stderr
    d = json.loads(cli.run("status", "--json").stdout)
    assert (d["default"], d["recommended"], d["habitual"], d["installed"]) == ("", "brave", "chrome", ["chrome", "brave"])
    assert "doctor" in cli.run("doctor").stdout and "FAIL  the development browser has not been chosen" in cli.run("doctor").stdout
    # The session-start hook picks the recommended one and tells the agent once how to change it
    env = dict(cli.env, BROWSER_HANDLER_TEST_AGENT=str(os.getpid()))
    hook = lambda sid: subprocess.run(cli_argv("session-start"), env=env,  # noqa: E731
                                      input=f'{{"session_id": "{sid}", "cwd": "/tmp"}}', capture_output=True,
                                      encoding="utf-8", errors="replace", timeout=30).stdout
    out = hook("abc")
    assert "picked brave as the development browser" in out and "/browser-handler:use" in out
    assert "picked" not in hook("abd")
    assert "default: brave" in cli.run("use").stdout

    assert "is not installed" in cli.run("use", "chromium").stderr
    cli.run("use", "brave", check=True)
    assert "default: brave" in cli.run("use").stdout
    cli.env["BROWSER_HANDLER_INSTALLED"] = "chrome"
    assert "brave is no longer installed" in cli.run("start").stderr

    (cli.state / "browser").unlink()
    assert json.loads(cli.run("status", "--json").stdout)["default"] == "chrome"
