"""cli.sessions / cli.hooks on fake process trees (POSIX and Windows-style claude.exe), with the
instances/ports helpers stubbed."""
import json
import os
import re
import sys
import time
import types

import pytest

import browser_handler.cli as cli_pkg
from browser_handler.cli import hooks, sessions
from browser_handler.cli.common import load_config

ME = os.getpid()


class FakeProcs:
    """pid → (ppid, name, cmdline, cwd). The current process is always alive (ps works)."""

    def __init__(self, table):
        self.t = dict(table)
        self.t.setdefault(ME, (1, "python", ["python"], "/"))

    def pids(self):
        return sorted(self.t)

    def is_alive(self, pid):
        return pid in self.t

    def ppid(self, pid):
        return self.t[pid][0] if pid in self.t else None

    def name(self, pid):
        return self.t[pid][1] if pid in self.t else ""

    def cmdline(self, pid):
        return list(self.t[pid][2]) if pid in self.t else []

    def cwd(self, pid):
        return self.t[pid][3] if pid in self.t else None


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for k in ("BROWSER_HANDLER_NO_PROC_SCAN", "BROWSER_HANDLER_TEST_AGENT"):
        monkeypatch.delenv(k, raising=False)
    env = {"BROWSER_HANDLER_STATE_DIR": str(tmp_path / "state"), "BROWSER_HANDLER_DATA_DIR": str(tmp_path / "data"),
           "BROWSER_HANDLER_CLAUDE_SESSIONS": str(tmp_path / "home" / ".claude" / "sessions")}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    c = load_config()
    for d in (c.state_dir, c.data, c.claude_sessions):
        os.makedirs(d)
    return c


@pytest.fixture
def stubs(monkeypatch):
    """Fake cli.instances and cli.ports_cmd recording the calls."""
    calls = []
    st = types.SimpleNamespace(running={}, ports={}, default="chrome", calls=calls)
    inst = types.ModuleType("browser_handler.cli.instances")
    inst.instances = lambda cfg, read_only=False: [(n, p, 1, 2) for n, p in st.running.items()]
    inst.instance_line = lambda cfg, n: f"{n} {st.running[n]} 1 2" if n in st.running else ""

    def stop_one(cfg, n):
        calls.append(("stop_one", n))
        st.running.pop(n, None)
        print("browser-handler: stopped")
    inst.stop_one = stop_one
    inst.default_browser = lambda cfg: st.default
    inst.choose_msg = lambda cfg: "the development browser has not been chosen: ask the user"
    st.pick = None  # what auto_choose picks when there is no default (None: nothing installed)
    st.notice = ""

    def auto_choose(cfg):
        if not st.default and st.pick:
            st.default, st.notice = st.pick, f"browser-handler picked {st.pick}"
            write(os.path.join(cfg.state_dir, "browser-picked"), st.pick + "\n")
        return st.default or None
    inst.auto_choose = auto_choose

    def take_pick_notice(cfg):
        n, st.notice = st.notice, ""
        return n
    inst.take_pick_notice = take_pick_notice
    inst.stop = lambda args: calls.append(("stop", tuple(args)))
    inst.clean = lambda args: calls.append(("clean", tuple(args)))
    ports = types.ModuleType("browser_handler.cli.ports_cmd")
    ports.port_entries = lambda cfg: list(st.ports.items())

    def release_port(cfg, n):
        calls.append(("release_port", n))
        st.ports.pop(n, None)
    ports.release_port = release_port
    for name, mod in (("instances", inst), ("ports_cmd", ports)):
        monkeypatch.setitem(sys.modules, f"browser_handler.cli.{name}", mod)
        monkeypatch.setattr(cli_pkg, name, mod, raising=False)
    return st


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


# --- live_sessions

def test_live_sessions_files_and_proc_scan(cfg):
    src = FakeProcs({
        100: (1, "claude", ["claude"], "/p/a"),                              # registered session
        200: (1, "claude", ["claude", "daemon", "run"], "/"),                # daemon: not a session
        300: (1, "claude", ["claude", "--bg-pty-host", "x"], "/"),           # helper
        400: (1, "claude", ["claude", "--bg-spare", "a.sock"], "/p/spare"),  # unclaimed spare
        500: (1, "claude", ["claude", "--bg-spare", "b.sock"], "/p/job"),    # claimed spare
        600: (1, "claude.exe", [r"C:\Users\u\.local\bin\claude.exe"], r"C:\p"),  # Windows session
        700: (1, "bash", ["bash"], "/"),
    })
    write(os.path.join(cfg.claude_sessions, "500.json"), "{}")
    s = cfg.sessions
    write(os.path.join(s, "sess-a"), "100 claude /p/a\n")
    write(os.path.join(s, "dead"), "999999 claude /p\n")
    write(os.path.join(s, "daemon"), "200 claude /\n")
    write(os.path.join(s, "empty"), "")
    rows = sessions.live_sessions(cfg, source=src, env={})
    by_pid = {r[1]: r for r in rows}
    assert set(by_pid) == {100, 500, 600}
    assert by_pid[100] == ("sess-a", 100, "claude", "/p/a")
    assert by_pid[600] == ("claude-600", 600, "claude", r"C:\p")
    assert sorted(os.listdir(s)) == ["claude-500", "claude-600", "sess-a"]
    # Second pass: the scanned files are reused, no duplicates
    assert sorted(r[1] for r in sessions.live_sessions(cfg, source=src, env={})) == [100, 500, 600]


def test_live_sessions_dedupes_scan_file_when_hook_file_exists(cfg):
    src = FakeProcs({100: (1, "claude", ["claude"], "/p")})
    write(os.path.join(cfg.sessions, "claude-100"), "100 claude /p\n")
    write(os.path.join(cfg.sessions, "zz-hook"), "100 claude /p\n")
    rows = sessions.live_sessions(cfg, source=src, env={})
    assert [r[0] for r in rows] == ["zz-hook"]
    assert os.listdir(cfg.sessions) == ["zz-hook"]


def test_live_sessions_no_proc_scan_trusts_file_and_old_format(cfg):
    src = FakeProcs({100: (1, "python", ["python"], "/"), 200: (1, "claude", ["claude"], "/x")})
    write(os.path.join(cfg.sessions, "new"), "100 claude /p/with space\n")
    write(os.path.join(cfg.sessions, "old"), "100 /p/old\n")
    rows = sessions.live_sessions(cfg, source=src, env={"BROWSER_HANDLER_NO_PROC_SCAN": "1"})
    assert rows == [("new", 100, "claude", "/p/with space")]
    assert sorted(os.listdir(cfg.sessions)) == ["new"]


def test_sessions_command_output(cfg, capsys, monkeypatch):
    monkeypatch.setattr(sessions, "live_sessions", lambda c: [("claude-test-id", 42, "claude", "/p q")])
    sessions.sessions([])
    assert capsys.readouterr().out == "  claude-t · pid 42 · /p q\n"
    monkeypatch.setattr(sessions, "live_sessions", lambda c: [])
    sessions.sessions([])
    assert capsys.readouterr().out == "  none\n"


# --- name and color

def test_session_name_and_color(cfg):
    assert (sessions.session_name_of(cfg, 4242), sessions.session_color_of(cfg, 4242)) == ("", "")
    write(os.path.join(cfg.claude_sessions, "42.json"),
          json.dumps({"pid": 42, "sessionId": "sid-1", "cwd": "/p/x y", "name": "mi-sesion"}))
    assert sessions.session_name_of(cfg, 42) == "mi-sesion"
    assert sessions.session_color_of(cfg, 42) == ""  # no transcript
    proj = os.path.join(os.path.dirname(cfg.claude_sessions), "projects", re.sub(r"[^A-Za-z0-9]", "-", "/p/x y"))
    write(os.path.join(proj, "sid-1.jsonl"), '{"type":"agent-color","agentColor":"blue"}\n{"type":"user"}\n'
          '{"type":"agent-color","agentColor":"green"}\n')
    assert sessions.session_color_of(cfg, 42) == "green"


def test_session_color_reads_only_the_tail(cfg, monkeypatch):
    write(os.path.join(cfg.claude_sessions, "42.json"), json.dumps({"sessionId": "s", "cwd": "/p"}))
    proj = os.path.join(os.path.dirname(cfg.claude_sessions), "projects", "-p")
    write(os.path.join(proj, "s.jsonl"), '{"agentColor":"red"}\n' + "x" * 200)
    monkeypatch.setattr(sessions, "TRANSCRIPT_TAIL", 100)
    assert sessions.session_color_of(cfg, 42) == ""


# --- gc and logs

def test_gc_sessions_drops_only_dead_agents(cfg, stubs, capsys):
    src = FakeProcs({100: (1, "claude", ["claude"], "/")})
    stubs.running = {"chrome.s100": 9225, "chrome.s999991": 9226, "brave": 9223}
    stubs.ports = {"chrome.s100": 9225, "chrome.s999991": 9226, "brave.s999992": 9227, "brave.work": 9228}
    for d in ("chrome.s100", "chrome.s999991", "brave.s999992", "chromium.s999993", "chrome"):
        os.makedirs(os.path.join(cfg.data, d))
    sessions.gc_sessions(cfg, source=src)
    assert sorted(os.listdir(cfg.data)) == ["chrome", "chrome.s100"]
    assert set(stubs.ports) == {"chrome.s100", "brave.work"}
    assert set(stubs.running) == {"chrome.s100", "brave"}
    assert ("stop_one", "chrome.s999991") in stubs.calls
    assert capsys.readouterr().out == ""  # stop_one's output is silenced


def test_prune_logs(cfg, stubs):
    stubs.running = {"chrome.s1": 9225}
    old = time.time() - 4 * 86400
    names = ("chrome.s1.proxy.log", "chrome.s3.browser.log", "brave.mcp-serve.log", "menubar.log",
             "chrome.s4.proxy.log")
    for n in names:
        write(os.path.join(cfg.state_dir, n), "x")
        os.utime(os.path.join(cfg.state_dir, n), (old, old))
    write(os.path.join(cfg.state_dir, "chrome.s2.proxy.log"), "recent")
    three_and_half = time.time() - 3.5 * 86400  # find -mtime +3: not yet
    os.utime(os.path.join(cfg.state_dir, "chrome.s4.proxy.log"), (three_and_half, three_and_half))
    sessions.prune_logs(cfg)
    assert sorted(f for f in os.listdir(cfg.state_dir) if f.endswith(".log")) == [
        "chrome.s1.proxy.log", "chrome.s2.proxy.log", "chrome.s4.proxy.log", "menubar.log"]


# --- hooks

def test_hook_field():
    assert hooks.hook_field("session_id", '{"session_id": "abc", "cwd": "/t"}') == "abc"
    assert hooks.hook_field("cwd", '{"session_id": "abc"') == ""
    assert hooks.hook_field("session_id", 'junk "session_id" : "x-1" junk') == "x-1"


def test_session_start_registers_and_replaces_same_agent(cfg, stubs, capsys, monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", str(os.getppid()))
    write(os.path.join(cfg.sessions, "older"), f"{os.getppid()} claude /old\n")
    write(os.path.join(cfg.sessions, "other"), "1234 claude /o\n")
    assert hooks.session_start([], cfg=cfg, stdin='{"session_id": "abc-1", "cwd": "/tmp/p"}') == 0
    assert sorted(os.listdir(cfg.sessions)) == ["abc-1", "other"]
    with open(os.path.join(cfg.sessions, "abc-1")) as f:
        assert f.read() == f"{os.getppid()} claude /tmp/p\n"
    assert capsys.readouterr().out == ""
    stubs.default = ""
    hooks.session_start([], cfg=cfg, stdin='{"session_id": "abc-2"}')
    assert "the development browser has not been chosen" in capsys.readouterr().out
    with open(os.path.join(cfg.sessions, "abc-2")) as f:
        assert f.read() == f"{os.getppid()} claude {os.getcwd()}\n"


def test_session_start_picks_recommended_and_says_so_once(cfg, stubs, capsys, monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", str(os.getppid()))
    stubs.default, stubs.pick = "", "brave"
    hooks.session_start([], cfg=cfg, stdin='{"session_id": "pick-1"}')
    out = capsys.readouterr().out
    assert "browser-handler picked brave" in out and "has not been chosen" not in out
    hooks.session_start([], cfg=cfg, stdin='{"session_id": "pick-2"}')
    assert capsys.readouterr().out == ""


def test_user_prompt_relays_a_pick_made_by_mcp_serve(cfg, stubs, capsys, monkeypatch):
    # mcp-serve picked the browser after the session-start hook ran: the first prompt carries the notice
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", "")
    hooks.user_prompt([], cfg=cfg, stdin="{}")
    assert capsys.readouterr().out == ""
    with open(os.path.join(cfg.state_dir, "browser-picked"), "w") as f:
        f.write("brave\n")
    stubs.notice = "browser-handler picked brave"
    hooks.user_prompt([], cfg=cfg, stdin="{}")
    assert "browser-handler picked brave" in capsys.readouterr().out
    hooks.user_prompt([], cfg=cfg, stdin="{}")
    assert capsys.readouterr().out == ""


def test_session_start_ignores_bad_id_and_no_agent(cfg, stubs, monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", str(os.getppid()))
    hooks.session_start([], cfg=cfg, stdin='{"session_id": "../x"}')
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", "")
    hooks.session_start([], cfg=cfg, stdin='{"session_id": "abc"}')
    assert not os.path.exists(cfg.sessions) or os.listdir(cfg.sessions) == []


def test_session_end(cfg, stubs, monkeypatch):
    spawned = []
    spawn = lambda c, apid: spawned.append(apid)  # noqa: E731
    write(os.path.join(cfg.sessions, "sess-a"), "4242 claude /p\n")
    write(os.path.join(cfg.sessions, "sess-c"), "4343 claude /p\n")
    hooks.session_end([], cfg=cfg, stdin='{"session_id": "sess-a", "reason": "other"}', spawn=spawn)
    assert spawned == ["4242"] and not os.path.exists(os.path.join(cfg.sessions, "sess-a"))
    # /clear: removes the registration, does not reap (another session opens in the same process)
    hooks.session_end([], cfg=cfg, stdin='{"session_id": "sess-c", "reason": "clear"}', spawn=spawn)
    assert spawned == ["4242"] and os.listdir(cfg.sessions) == []
    # Unknown session: falls back to the agent the hook hangs from
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", str(os.getppid()))
    hooks.session_end([], cfg=cfg, stdin='{"session_id": "nope"}', spawn=spawn)
    assert spawned == ["4242", str(os.getppid())]


def test_reap_last_session_stops_all(cfg, stubs, capsys):
    src = FakeProcs({})
    stubs.ports = {"chrome.s999991": 9225}
    hooks.reap(["999991"], cfg=cfg, source=src, sleep=lambda s: None)
    assert stubs.calls == [("release_port", "chrome.s999991"), ("stop", ("--all",)), ("clean", ())]
    assert "last session closed: stop --all + clean" in capsys.readouterr().out


def test_reap_keeps_everything_while_a_session_lives(cfg, stubs):
    src = FakeProcs({100: (1, "claude", ["claude"], "/p")})
    hooks.reap([""], cfg=cfg, source=src, sleep=lambda s: None)
    assert stubs.calls == []


def test_reap_waits_for_the_ending_agent(cfg, stubs):
    src = FakeProcs({4242: (1, "claude", ["claude"], "/p")})
    slept = []

    def sleep(s):
        slept.append(s)
        if len(slept) == 3:
            del src.t[4242]
    hooks.reap(["4242"], cfg=cfg, source=src, sleep=sleep)
    assert slept == [0.5, 0.5, 0.5, hooks.REAP_GRACE]
    assert ("stop", ("--all",)) in stubs.calls


def test_double_session_start_same_id_is_a_noop(cfg, stubs, capsys, monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", str(os.getppid()))
    stubs.default = ""
    stdin = '{"session_id": "dup-1", "cwd": "/tmp/p"}'
    hooks.session_start([], cfg=cfg, stdin=stdin)
    assert "has not been chosen" in capsys.readouterr().out
    path = os.path.join(cfg.sessions, "dup-1")
    mtime = os.stat(path).st_mtime_ns
    hooks.session_start([], cfg=cfg, stdin=stdin)
    assert capsys.readouterr().out == "" and os.listdir(cfg.sessions) == ["dup-1"]
    assert os.stat(path).st_mtime_ns == mtime


def test_double_session_end_same_id_spawns_reap_once(cfg, stubs):
    spawned = []
    spawn = lambda c, apid: spawned.append(apid)  # noqa: E731
    write(os.path.join(cfg.sessions, "sess-d"), "4242 claude /p\n")
    stdin = '{"session_id": "sess-d", "reason": "other"}'
    hooks.session_end([], cfg=cfg, stdin=stdin, spawn=spawn)
    hooks.session_end([], cfg=cfg, stdin=stdin, spawn=spawn)
    assert spawned == ["4242"]
