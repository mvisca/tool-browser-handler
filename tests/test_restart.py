"""restart-session (SPEC-014): restartable sessions from the session-start hook, busy/idle from the prompt and stop
hooks, SIGTERM + restart record + color in the transcript, and a pending --when-idle request run by the stop hook.
Fake claude processes are Python; the record is consumed by a Python stand-in of the wrapper or by the real one."""
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time

import psutil
import pytest

from browser_handler.cli import hooks, restart
from browser_handler.cli.common import load_config
from conftest import REPO, WIN, kill_pid, pid_alive, write_fake

SID = "0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0"
CWD = "/tmp/proj x"
posix = pytest.mark.skipif(WIN, reason="restart-session is not supported on Windows (no SIGTERM)")

# Sleeps until SIGTERM (exits 0) or forever when FAKE_IGNORE is set; writes its pid to FAKE_PIDFILE when ready.
FAKE_CLAUDE = r"""
import json, os, signal, sys, time
if sys.argv[1:] == ["--help"]:  # the wrapper learns the options with a value on relaunch
    print("Options:\n  -c, --continue  Continue\n  --model <model>  Model\n  -r, --resume [value]  Resume")
    sys.exit(0)
if os.environ.get("FAKE_IGNORE"):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
else:
    signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))
log = os.environ.get("FAKE_LOG")
if log:
    with open(log, "a") as f:
        f.write(json.dumps(sys.argv[1:]) + "\n")
if log and "--resume" in sys.argv:
    sys.exit(0)
pf = os.environ["FAKE_PIDFILE"]
with open(pf + ".tmp", "w") as f:
    f.write(str(os.getpid()))
os.rename(pf + ".tmp", pf)
while True:
    time.sleep(0.05)
"""


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    for k in ("BROWSER_HANDLER_NO_PROC_SCAN", "BROWSER_HANDLER_TEST_AGENT", "BROWSER_HANDLER_WRAPPED"):
        monkeypatch.delenv(k, raising=False)
    env = {"BROWSER_HANDLER_STATE_DIR": str(tmp_path / "state"), "BROWSER_HANDLER_DATA_DIR": str(tmp_path / "data"),
           "BROWSER_HANDLER_CLAUDE_SESSIONS": str(tmp_path / "home" / ".claude" / "sessions")}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    c = load_config()
    for d in (c.state_dir, c.data, c.claude_sessions, c.sessions):
        os.makedirs(d)
    return c


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def transcript(cfg):
    return os.path.join(os.path.dirname(cfg.claude_sessions), "projects", "-tmp-proj-x", f"{SID}.jsonl")


def register(cfg, pid, shell, frame=None):
    """What claude and the session-start hook leave behind for a wrapped session."""
    write(os.path.join(cfg.claude_sessions, f"{pid}.json"), json.dumps({"sessionId": SID, "cwd": CWD}))
    write(transcript(cfg), '{"type":"user"}\n')
    lines = f"{pid} claude {CWD}\n" + (f"wrapped {shell}\n" if shell else "")
    write(os.path.join(cfg.sessions, SID), lines)
    if frame:
        write(os.path.join(cfg.data, f"chrome.s{pid}", "browser-handler-color"), frame + "\n")


@pytest.fixture
def fake_claude(tmp_path):
    """Starts a fake claude (child of this process, so the test plays the wrapper's shell); a thread reaps it.
    Returns (pid, exited event)."""
    procs = []

    def start(ignore=False):
        fake = write_fake(tmp_path, "claude", FAKE_CLAUDE)
        pf = tmp_path / f"claude{len(procs)}.pid"
        env = dict(os.environ, FAKE_PIDFILE=str(pf))
        if ignore:
            env["FAKE_IGNORE"] = "1"
        p = subprocess.Popen([str(fake)], env=env)
        procs.append(p)
        end = time.monotonic() + 10
        while not pf.exists() and time.monotonic() < end:
            time.sleep(0.02)
        exited = threading.Event()
        threading.Thread(target=lambda: (p.wait(), exited.set()), daemon=True).start()
        return p.pid, exited
    yield start
    for p in procs:
        kill_pid(p.pid)
        p.wait()


def wrapper_standin(cfg, shell, exited):
    """Like claude-wrap.sh after claude exits: waits up to 3 s for <shell>.ready; returns its content or None."""
    out = {}

    def run():
        exited.wait(15)
        f = os.path.join(cfg.state_dir, "restart", str(shell))
        end = time.monotonic() + 3
        while time.monotonic() < end:
            if os.path.isfile(f + ".ready"):
                with open(f + ".ready") as fh:
                    out["record"] = fh.read()
                os.remove(f + ".ready")
                return
            time.sleep(0.05)
        out["record"] = None
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, out


# --- refusals

def test_refuses_on_windows(cfg, capsys, monkeypatch):
    monkeypatch.setattr(restart, "_windows", lambda: True)
    assert restart.restart_session(["--pid", "123", "--color", "red"], cfg=cfg) == 1
    assert "not supported on Windows" in capsys.readouterr().err


@posix
def test_refuses_non_restartable_session(cfg, fake_claude, capsys):
    pid, exited = fake_claude()
    register(cfg, pid, shell=None, frame="green")
    assert restart.restart_session(["--pid", str(pid)], cfg=cfg) == 1
    assert "not restartable" in capsys.readouterr().err
    assert pid_alive(pid) and not os.path.exists(os.path.join(cfg.state_dir, "restart"))


@posix
def test_refuses_when_wrapped_shell_is_not_the_parent(cfg, fake_claude, capsys):
    pid, _ = fake_claude()
    register(cfg, pid, shell=1, frame="green")  # a nested claude inheriting another shell's variable
    assert restart.restart_session(["--pid", str(pid)], cfg=cfg) == 1
    assert "not restartable" in capsys.readouterr().err and pid_alive(pid)


@posix
def test_refuses_without_color(cfg, fake_claude, capsys):
    pid, _ = fake_claude()
    register(cfg, pid, shell=os.getpid())
    assert restart.restart_session(["--pid", str(pid)], cfg=cfg) == 1
    assert "no color" in capsys.readouterr().err and pid_alive(pid)
    assert restart.restart_session(["--pid", str(pid), "--color", "mauve"], cfg=cfg) == 1
    assert "unknown color" in capsys.readouterr().err and pid_alive(pid)


@posix
def test_refuses_without_transcript(cfg, fake_claude, capsys):
    pid, _ = fake_claude()
    register(cfg, pid, shell=os.getpid())
    os.remove(transcript(cfg))
    assert restart.restart_session(["--pid", str(pid), "--color", "red"], cfg=cfg) == 1
    err = capsys.readouterr().err
    assert "transcript" in err and "--when-idle" in err and pid_alive(pid)
    assert not os.path.exists(os.path.join(cfg.state_dir, "restart-pending", str(pid)))


@posix
def test_when_idle_without_transcript_defers_to_first_turn(cfg, fake_claude, monkeypatch, capsys):
    # browser opened at MCP start: no message yet, so no transcript; the session counts as idle
    pid, _ = fake_claude()
    register(cfg, pid, shell=os.getpid(), frame="green")
    os.remove(transcript(cfg))
    restart.set_activity(cfg, pid, "idle")
    assert restart.restart_session(["--pid", str(pid), "--when-idle"], cfg=cfg) == 0
    assert "first turn" in capsys.readouterr().out
    assert pid_alive(pid) and not os.path.exists(os.path.join(cfg.state_dir, "restart", str(os.getpid())))
    spawned = []
    monkeypatch.setattr(hooks, "_agent", lambda c, source=None: (pid, "claude"))
    hooks.turn_end([], cfg=cfg, stdin=json.dumps({"session_id": SID}), spawn=lambda c, a: spawned.append(a))
    assert spawned == [["restart-session", "--pid", str(pid), "--color", "green"]]


def test_bad_arguments(cfg, capsys):
    assert restart.restart_session(["--pid", "x"], cfg=cfg) == 2
    assert restart.restart_session(["--bogus"], cfg=cfg) == 2
    assert "usage" in capsys.readouterr().err


# --- restart

@posix
def test_restart_writes_record_signals_appends_color_and_marks_ready(cfg, fake_claude, capsys):
    pid, exited = fake_claude()
    register(cfg, pid, shell=os.getpid(), frame="cyan")
    t, out = wrapper_standin(cfg, os.getpid(), exited)
    before = int(time.time())
    assert restart.restart_session(["--pid", str(pid)], cfg=cfg) == 0
    t.join(5)
    sid, color, ts = out["record"].split()
    assert (sid, color) == (SID, "cyan") and before <= int(ts) <= time.time()
    with open(transcript(cfg)) as f:
        last = f.read().splitlines()[-1]
    assert json.loads(last) == {"type": "agent-color", "agentColor": "cyan", "sessionId": SID}
    assert '"agentColor":"cyan"' in last  # the form session_color_of reads
    assert "restarting" in capsys.readouterr().out
    assert os.listdir(os.path.join(cfg.state_dir, "restart")) == []


@posix
def test_explicit_color_wins_and_transcript_without_final_newline(cfg, fake_claude):
    pid, exited = fake_claude()
    register(cfg, pid, shell=os.getpid(), frame="cyan")
    write(transcript(cfg), '{"type":"user"}')
    t, out = wrapper_standin(cfg, os.getpid(), exited)
    assert restart.restart_session(["--pid", str(pid), "--color", "pink"], cfg=cfg) == 0
    t.join(5)
    assert out["record"].split()[1] == "pink"
    with open(transcript(cfg)) as f:
        lines = f.read().splitlines()
    assert lines[0] == '{"type":"user"}' and json.loads(lines[1])["agentColor"] == "pink"


@posix
def test_ignored_sigterm_removes_record_and_reports_failure_without_kill(cfg, fake_claude, capsys):
    pid, _ = fake_claude(ignore=True)
    register(cfg, pid, shell=os.getpid(), frame="red")
    sent = []
    real_kill = os.kill
    assert restart.restart_session(["--pid", str(pid)], cfg=cfg, wait=1,
                                   kill=lambda p, s: (sent.append(s), real_kill(p, s))) == 1
    assert sent == [signal.SIGTERM]
    assert "did not exit" in capsys.readouterr().err
    assert pid_alive(pid) and os.listdir(os.path.join(cfg.state_dir, "restart")) == []
    with open(transcript(cfg)) as f:
        assert "agent-color" not in f.read()


@posix
def test_wrapper_gave_up_is_reported(cfg, fake_claude, capsys):
    pid, exited = fake_claude()
    register(cfg, pid, shell=os.getpid(), frame="red")
    rec = os.path.join(cfg.state_dir, "restart", str(os.getpid()))

    def give_up():  # the wrapper deletes the record when it stops waiting
        exited.wait(10)
        while not os.path.exists(rec):
            time.sleep(0.01)
        os.remove(rec)
    threading.Thread(target=give_up, daemon=True).start()
    orig = restart._append_color
    restart_ok = restart.restart_session(["--pid", str(pid)], cfg=cfg,
                                         append=lambda *a: (time.sleep(0.3), orig(*a)))
    assert restart_ok == 1 and "gave up" in capsys.readouterr().err


@posix
def test_caller_inside_the_session_detaches(cfg, monkeypatch, capsys):
    spawned = []
    monkeypatch.setattr(restart, "_target_ok", lambda *a, **k: (os.getppid(), SID, transcript(cfg)))
    rc = restart.restart_session(["--pid", str(os.getppid()), "--color", "red"], cfg=cfg,
                                 spawn=lambda c, args: spawned.append(args))
    assert rc == 0 and spawned == [["restart-session", "--pid", str(os.getppid()), "--color", "red"]]


# --- idle

def test_prompt_and_stop_hooks_record_busy_idle(cfg, monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", str(os.getppid()))
    stdin = json.dumps({"session_id": SID})
    hooks.user_prompt([], cfg=cfg, stdin=stdin)
    assert restart.activity(cfg, os.getppid()) == "busy"
    hooks.turn_end([], cfg=cfg, stdin=stdin, spawn=lambda c, a: None)
    assert restart.activity(cfg, os.getppid()) == "idle"


@posix
def test_when_idle_busy_session_defers_and_stop_hook_runs_it(cfg, fake_claude, monkeypatch, capsys):
    pid, _ = fake_claude()
    register(cfg, pid, shell=os.getpid(), frame="blue")
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", str(pid))
    restart.set_activity(cfg, pid, "busy")
    assert restart.restart_session(["--pid", str(pid), "--when-idle"], cfg=cfg) == 0
    assert "after the current turn" in capsys.readouterr().out
    assert pid_alive(pid) and not os.path.exists(os.path.join(cfg.state_dir, "restart", str(os.getpid())))
    spawned = []
    monkeypatch.setattr(hooks, "_agent", lambda c, source=None: (pid, "claude"))
    hooks.turn_end([], cfg=cfg, stdin=json.dumps({"session_id": SID}), spawn=lambda c, a: spawned.append(a))
    assert spawned == [["restart-session", "--pid", str(pid), "--color", "blue"]]
    assert restart.activity(cfg, pid) == "idle"
    # consumed: a second stop does nothing
    hooks.turn_end([], cfg=cfg, stdin=json.dumps({"session_id": SID}), spawn=lambda c, a: spawned.append(a))
    assert len(spawned) == 1


@posix
def test_when_idle_refusal_is_immediate(cfg, fake_claude, capsys):
    pid, _ = fake_claude()
    register(cfg, pid, shell=None, frame="blue")
    restart.set_activity(cfg, pid, "busy")
    assert restart.restart_session(["--pid", str(pid), "--when-idle"], cfg=cfg) == 1
    assert "not restartable" in capsys.readouterr().err
    assert not os.path.exists(os.path.join(cfg.state_dir, "restart-pending", str(pid)))


@posix
def test_when_idle_unknown_activity_counts_as_busy(cfg, fake_claude):
    pid, _ = fake_claude()
    register(cfg, pid, shell=os.getpid(), frame="blue")
    assert restart.restart_session(["--pid", str(pid), "--when-idle"], cfg=cfg) == 0
    assert pid_alive(pid) and os.path.exists(os.path.join(cfg.state_dir, "restart-pending", str(pid)))


@posix
def test_when_idle_idle_session_restarts_now(cfg, fake_claude):
    pid, exited = fake_claude()
    register(cfg, pid, shell=os.getpid(), frame="yellow")
    restart.set_activity(cfg, pid, "idle")
    t, out = wrapper_standin(cfg, os.getpid(), exited)
    assert restart.restart_session(["--pid", str(pid), "--when-idle"], cfg=cfg) == 0
    t.join(5)
    assert out["record"].split()[:2] == [SID, "yellow"]


# --- hooks: restartable, cleanup

def test_session_start_records_restartable(cfg, monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", str(os.getppid()))
    shell = psutil.Process(os.getppid()).ppid()
    monkeypatch.setenv("BROWSER_HANDLER_WRAPPED", str(shell))
    monkeypatch.setattr(hooks, "_no_default", lambda c: False)
    hooks.session_start([], cfg=cfg, stdin=json.dumps({"session_id": SID, "cwd": "/p"}))
    with open(os.path.join(cfg.sessions, SID)) as f:
        assert f.read() == f"{os.getppid()} claude /p\nwrapped {shell}\n"
    assert restart.wrapped_shell(cfg, os.getppid()) == shell
    assert restart.activity(cfg, os.getppid()) == "idle"


def test_session_start_ignores_foreign_or_bad_wrapped(cfg, monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", str(os.getppid()))
    monkeypatch.setattr(hooks, "_no_default", lambda c: False)
    for bad in ("1", "abc", ""):
        monkeypatch.setenv("BROWSER_HANDLER_WRAPPED", bad)
        hooks.session_start([], cfg=cfg, stdin=json.dumps({"session_id": SID, "cwd": "/p"}))
        with open(os.path.join(cfg.sessions, SID)) as f:
            assert f.read() == f"{os.getppid()} claude /p\n"
        os.remove(os.path.join(cfg.sessions, SID))
        assert restart.wrapped_shell(cfg, os.getppid()) is None


def test_session_end_drops_activity_and_pending(cfg):
    write(os.path.join(cfg.sessions, SID), "4242 claude /p\nwrapped 77\n")
    restart.set_activity(cfg, 4242, "busy")
    write(os.path.join(cfg.state_dir, "restart-pending", "4242"), "red\n")
    hooks.session_end([], cfg=cfg, stdin=json.dumps({"session_id": SID, "reason": "other"}),
                      spawn=lambda c, a: None)
    assert restart.activity(cfg, 4242) == ""
    assert not os.path.exists(os.path.join(cfg.state_dir, "restart-pending", "4242"))


# --- end to end with the real wrapper

@posix
@pytest.mark.skipif(not shutil.which("bash"), reason="bash not installed")
def test_end_to_end_with_shell_wrapper(cfg, tmp_path):
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    write_fake(fakebin, "claude", FAKE_CLAUDE)
    pf, log = tmp_path / "claude.pid", tmp_path / "claude.log"
    env = dict(os.environ, PATH=f"{fakebin}{os.pathsep}/usr/bin:/bin", FAKE_PIDFILE=str(pf), FAKE_LOG=str(log))
    wrap = REPO / "share" / "shell" / "claude-wrap.sh"
    sh = subprocess.Popen(["bash", "--norc", "-c", f'. "{wrap}"; claude --model opus -c; echo "rc=$?"'],
                          env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        end = time.monotonic() + 10
        while not pf.exists() and time.monotonic() < end:
            time.sleep(0.02)
        pid = int(pf.read_text())
        register(cfg, pid, shell=sh.pid, frame="purple")
        assert restart.restart_session(["--pid", str(pid)], cfg=cfg) == 0
        out, err = sh.communicate(timeout=15)
    finally:
        kill_pid(sh.pid)
    calls = [json.loads(line) for line in log.read_text().splitlines()]
    assert calls == [["--model", "opus", "-c"], ["--resume", SID, "--model", "opus"]]
    assert "resuming with purple" in err and out.strip().endswith("rc=0")
    with open(transcript(cfg)) as f:
        assert json.loads(f.read().splitlines()[-1])["agentColor"] == "purple"


@posix
def test_stop_hook_runs_pending_restart_detached(cfg, fake_claude, monkeypatch):
    pid, exited = fake_claude()
    register(cfg, pid, shell=os.getpid(), frame="orange")
    restart.set_activity(cfg, pid, "busy")
    assert restart.restart_session(["--pid", str(pid), "--when-idle"], cfg=cfg) == 0
    t, out = wrapper_standin(cfg, os.getpid(), exited)
    monkeypatch.setattr(hooks, "_agent", lambda c, source=None: (pid, "claude"))
    start = time.monotonic()
    assert hooks.turn_end([], cfg=cfg, stdin="{}") == 0
    assert time.monotonic() - start < 1  # the hook does not wait for the restart
    t.join(15)
    assert out["record"] and out["record"].split()[:2] == [SID, "orange"], \
        open(os.path.join(cfg.state_dir, "restart.log")).read()
