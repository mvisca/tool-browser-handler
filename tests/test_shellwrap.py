"""Shell wrapper share/shell/claude-wrap.sh (bash and zsh, fake claude on PATH) and its opt-in install by setup
(rc files only through BROWSER_HANDLER_SHELL_RC)."""
import json
import os
import shutil
import subprocess
import sys
import time

import pytest

from browser_handler.cli import setup as S
from conftest import REPO, WIN, write_fake

WRAP = REPO / "share" / "shell" / "claude-wrap.sh"
SID = "0b1c2d3e-4f50-6172-8394-a5b6c7d8e9f0"

pytestmark = pytest.mark.skipif(WIN, reason="the shell wrapper is for zsh/bash (macOS/Linux)")

SHELLS = [
    pytest.param("bash", marks=pytest.mark.skipif(not shutil.which("bash"), reason="bash not installed")),
    pytest.param("zsh", marks=pytest.mark.skipif(not shutil.which("zsh"), reason="zsh not installed")),
]

# Logs argv and BROWSER_HANDLER_WRAPPED; on its first run, plays the restart command: writes FAKE_RECORD as the
# record for the wrapper's shell, ready (FAKE_READY=now), never (never) or after a delay (seconds).
# `claude --help` (logged to FAKE_LOG.help, never to FAKE_LOG) prints HELP; FAKE_HELP=fail exits 1 after
# printing it, hang never ends, empty prints no option.
HELP = """Usage: claude [options] [command] [prompt]

Claude Code - starts an interactive session by default, use -p/--print for
non-interactive output

Arguments:
  prompt                                Your prompt

Options:
  --add-dir <directories...>            Additional directories to allow tool
                                        access to
  --allowedTools, --allowed-tools <tools...>
      Comma or space-separated list of tool names to allow (e.g. "Bash(git *)
      Edit")
  --bg, --background                    Start the session in the background and
                                        return immediately. With
                                        --resume <session-id>, continues that
                                        session in the background under the same
  --cloud [description|session_id|url]  Create a cloud session with the given
                                        description, or attach to an existing
  -c, --continue                        Continue the most recent conversation in
                                        the current directory
  -d, --debug [filter]                  Enable debug mode with optional category
                                        filtering (e.g., "api,hooks" or
                                        "!1p,!file")
  --desktop                             Open in the Claude Desktop app instead
                                        of the terminal (with --continue or
  --fork-session                        When resuming, create a new session ID
  --from-pr [value]                     Resume a session linked to a PR by PR
                                        number/URL, or open interactive picker
  --model <model>                       Model for the current session. Provide
  -n, --name <name>                     Set a display name for this session
  -p, --print                           Print response and exit (useful for
  -r, --resume [value]                  Resume a conversation by session ID, or
  --session-id <uuid>                   Use a specific session ID for the
  --teleport [session]                  Resume a teleport session, optionally
                                        specify session ID
  --verbose                             Override verbose mode setting from
  -w, --worktree [name]                 Create a new git worktree for this
                                        session (optionally specify a name)

Commands:
  doctor                                Check the health of your Claude Code
"""

FAKE_CLAUDE = r"""
import json, os, subprocess, sys, time
log = os.environ["FAKE_LOG"]
if sys.argv[1:] == ["--help"]:
    with open(log + ".help", "a") as f:
        f.write("help\n")
    mode = os.environ.get("FAKE_HELP", "ok")
    if mode == "hang":
        time.sleep(60)
    print("Usage: claude [options]\n\nArguments:\n  prompt  Your prompt" if mode == "empty" else HELP)
    sys.exit(1 if mode == "fail" else 0)
first = not os.path.exists(log)
with open(log, "a") as f:
    f.write(json.dumps({"argv": sys.argv[1:], "wrapped": os.environ.get("BROWSER_HANDLER_WRAPPED")}) + "\n")
rec = os.environ.get("FAKE_RECORD")
if first and rec:
    d = os.path.join(os.environ["BROWSER_HANDLER_STATE_DIR"], "restart")
    os.makedirs(d, exist_ok=True)
    f = os.path.join(d, os.environ["BROWSER_HANDLER_WRAPPED"])
    with open(f, "w") as fh:
        fh.write(rec.replace("NOW", str(int(__import__("time").time()))) + "\n")
    ready = os.environ.get("FAKE_READY", "now")
    if ready == "now":
        os.rename(f, f + ".ready")
    elif ready != "never":
        subprocess.Popen([sys.executable, "-c",
                          "import os, sys, time; time.sleep(float(sys.argv[1])); os.rename(sys.argv[2], sys.argv[2] + '.ready')",
                          ready, f], start_new_session=True)
sys.exit(int(os.environ.get("FAKE_RC", "0")) if first else 0)
"""


@pytest.fixture
def run_wrapped(tmp_path):
    fake = tmp_path / "fakebin"
    fake.mkdir()
    write_fake(fake, "claude", f"HELP = {HELP!r}\n" + FAKE_CLAUDE)
    state = tmp_path / "state"
    log = tmp_path / "claude.log"

    def run(shell, *args, record=None, ready="now", rc=0, prelude="", help="ok", env_extra=None):
        env = {"PATH": f"{fake}{os.pathsep}/usr/bin:/bin", "HOME": str(tmp_path), "FAKE_LOG": str(log),
               "BROWSER_HANDLER_STATE_DIR": str(state), "FAKE_RC": str(rc), "FAKE_READY": ready,
               "FAKE_HELP": help, **(env_extra or {})}
        if record:
            env["FAKE_RECORD"] = record
        script = (f'{prelude}\n. "{WRAP}"\nclaude "$@"\nrc=$?\n'
                  'echo "rc=$rc pid=$$ leaked=${BROWSER_HANDLER_WRAPPED-unset}"')
        argv = [shutil.which(shell), "-f" if shell == "zsh" else "--norc", "-c", script, "wrap", *args]
        p = subprocess.run(argv, env=env, capture_output=True, text=True, timeout=90)
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
        return p, calls, state / "restart"
    return run


def tail(p):
    return dict(kv.split("=", 1) for kv in p.stdout.strip().splitlines()[-1].split())


@pytest.mark.parametrize("shell", SHELLS)
def test_no_record_runs_once_with_args_untouched(run_wrapped, shell):
    args = ["-c", "--model", "opus", "a b  c", "", "*", "$HOME"]
    p, calls, _ = run_wrapped(shell, *args, rc=7)
    t = tail(p)
    assert t["rc"] == "7"
    assert calls == [{"argv": args, "wrapped": t["pid"]}]
    assert t["leaked"] == "unset"  # only the claude child gets it
    assert p.stderr == "" and p.stdout.count("\n") == 1


@pytest.mark.parametrize("shell", SHELLS)
def test_fresh_ready_record_relaunches_with_resume_and_filtered_args(run_wrapped, shell):
    args = ["--model", "opus", "-c", "--continue", "-r", "old", "--resume", "old2", "--resume=old3",
            "-p", "--print", "--verbose", "-r", "--debug"]
    p, calls, restart = run_wrapped(shell, *args, record=f"{SID} orange NOW", rc=3)
    t = tail(p)
    assert len(calls) == 2
    assert calls[0]["argv"] == args
    assert calls[1]["argv"] == ["--resume", SID, "--model", "opus", "--verbose", "--debug"]
    assert calls[1]["wrapped"] == t["pid"]
    assert t["rc"] == "0"  # the relaunched claude's exit code
    assert p.stderr.strip() == "browser-handler: resuming with orange"
    assert not restart.exists() or os.listdir(restart) == []
    assert t["leaked"] == "unset"


# Timing: the waits are counted sleeps, so load only makes them longer. Tests assert lower bounds only (the
# upper bound is the subprocess timeout) and widen the wait through BROWSER_HANDLER_WRAP_READY_WAIT (tenths of a
# second) where a slow writer must still be caught.
@pytest.mark.parametrize("shell", SHELLS)
def test_ready_arriving_late_still_relaunches(run_wrapped, shell):
    p, calls, _ = run_wrapped(shell, record=f"{SID} blue NOW", ready="1",
                              env_extra={"BROWSER_HANDLER_WRAP_READY_WAIT": "150"})
    assert [c["argv"] for c in calls] == [[], ["--resume", SID]]


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("record", [
    f"{SID} orange {int(time.time()) - 120}",  # stale
    "not-a-session-id orange NOW",
    f"{SID.upper()} orange NOW",
    f"{SID}x orange NOW",
    f"{SID} orange",
    f"{SID} orange soon",
    f"{SID} ora;nge NOW",
    "",
])
def test_bad_record_never_relaunches(run_wrapped, shell, record):
    p, calls, restart = run_wrapped(shell, "--model", "opus", record=record or " ", rc=5)
    assert len(calls) == 1 and tail(p)["rc"] == "5"
    assert p.stderr == ""
    assert not restart.exists() or os.listdir(restart) == []


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("wait", [None, "x1"])  # default, and a bad override falls back to the default
def test_never_ready_gives_up_after_3s(run_wrapped, shell, wait):
    t0 = time.monotonic()
    p, calls, restart = run_wrapped(shell, record=f"{SID} orange NOW", ready="never", rc=2,
                                    env_extra={"BROWSER_HANDLER_WRAP_READY_WAIT": wait} if wait else None)
    assert time.monotonic() - t0 >= 3
    assert len(calls) == 1 and tail(p)["rc"] == "2"
    assert p.stderr == ""
    assert os.listdir(restart) == []


@pytest.mark.parametrize("shell", SHELLS)
def test_ready_wait_override_shortens_the_wait(run_wrapped, shell):
    p, calls, restart = run_wrapped(shell, record=f"{SID} orange NOW", ready="never",
                                    env_extra={"BROWSER_HANDLER_WRAP_READY_WAIT": "2"})
    assert len(calls) == 1 and p.stderr == "" and os.listdir(restart) == []


# --- relaunch never resends a prompt (options learnt from `claude --help`) ----------------------------

@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("args, kept", [
    (["do X"], []),
    (["--model", "opus", "do X"], ["--model", "opus"]),
    (["do X", "--verbose"], ["--verbose"]),
    (["-n", "my name", "do X", "--model", "opus", "and Y"], ["-n", "my name", "--model", "opus"]),
    (["--name", "-dash value", "do X"], ["--name", "-dash value"]),  # a required value is taken as is
    (["--model=opus", "do X"], ["--model=opus"]),
    (["-d", "api", "do X"], ["-d", "api"]),  # optional value taken when it is not an option
    (["--debug", "--verbose", "do X"], ["--debug", "--verbose"]),
    (["--allowed-tools", "Bash", "do X"], ["--allowed-tools", "Bash"]),
    (["--add-dir", "/a", "do X"], ["--add-dir", "/a"]),
    (["--frobnicate", "do X"], ["--frobnicate"]),  # unknown option: no value assumed
    (["-", "do X"], []),
    (["--verbose", "--", "--model", "opus", "do X"], ["--verbose"]),
    (["--", "-do X"], []),
    (["-r", "old", "--session-id", SID, "--fork-session", "--session-id=x", "do X"], []),
    # options that change where or how the session runs: dropped with their value, per --help
    (["-w", "--verbose", "do X"], ["--verbose"]),
    (["-w", "wt", "--verbose", "do X"], ["--verbose"]),
    (["--worktree", "wt", "--model", "opus"], ["--model", "opus"]),
    (["--worktree=wt", "--verbose"], ["--verbose"]),
    (["--bg", "--verbose", "do X"], ["--verbose"]),
    (["--background", "--verbose"], ["--verbose"]),
    (["--teleport", "s1", "--verbose"], ["--verbose"]),
    (["--teleport", "--verbose"], ["--verbose"]),
    (["--from-pr", "123", "--verbose"], ["--verbose"]),
    (["--from-pr=123", "--verbose"], ["--verbose"]),
    (["--cloud", "fix it", "--verbose"], ["--verbose"]),
    (["--cloud", "--verbose"], ["--verbose"]),
    (["--desktop", "--verbose", "do X"], ["--verbose"]),
])
def test_relaunch_drops_positional_prompt(run_wrapped, shell, args, kept, tmp_path):
    p, calls, _ = run_wrapped(shell, *args, record=f"{SID} orange NOW")
    assert calls[0]["argv"] == args
    assert calls[1]["argv"] == ["--resume", SID, *kept]
    assert p.stderr.strip() == "browser-handler: resuming with orange"
    assert (tmp_path / "claude.log.help").read_text() == "help\n"  # learnt once, on relaunch only


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("help", ["fail", "empty", "hang"])
def test_unusable_help_relaunches_with_only_resume(run_wrapped, shell, help):
    env = {"BROWSER_HANDLER_WRAP_HELP_WAIT": "5"} if help == "hang" else None
    p, calls, _ = run_wrapped(shell, "--model", "opus", "do X", record=f"{SID} orange NOW", help=help,
                              env_extra=env)
    assert [c["argv"] for c in calls] == [["--model", "opus", "do X"], ["--resume", SID]]
    assert p.stderr.strip() == "browser-handler: resuming with orange"


@pytest.mark.parametrize("shell", SHELLS)
def test_hanging_help_is_killed_after_3s(run_wrapped, shell):
    t0 = time.monotonic()
    p, calls, _ = run_wrapped(shell, "do X", record=f"{SID} orange NOW", help="hang")
    assert time.monotonic() - t0 >= 3
    assert [c["argv"] for c in calls] == [["do X"], ["--resume", SID]]
    assert p.stderr.strip() == "browser-handler: resuming with orange"


@pytest.mark.parametrize("shell", SHELLS)
def test_help_never_asked_without_a_record(run_wrapped, shell, tmp_path):
    run_wrapped(shell, "do X", record=f"{SID} orange NOW", ready="never",
                env_extra={"BROWSER_HANDLER_WRAP_READY_WAIT": "2"})
    run_wrapped(shell, "do X")
    assert not (tmp_path / "claude.log.help").exists()


@pytest.mark.parametrize("shell", SHELLS)
def test_works_under_nounset_and_without_browser_handler(run_wrapped, shell, tmp_path):
    # PATH has only the fake claude and the system: no browser-handler anywhere.
    p, calls, _ = run_wrapped(shell, prelude="set -u")
    assert len(calls) == 1 and tail(p)["rc"] == "0" and p.stderr == ""
    (tmp_path / "claude.log").unlink()
    p, calls, _ = run_wrapped(shell, "--resume", "x", record=f"{SID} red NOW", prelude="set -u")
    assert [c["argv"] for c in calls][-1] == ["--resume", SID]


@pytest.mark.parametrize("shell", SHELLS)
def test_missing_claude_behaves_like_no_wrapper(tmp_path, shell):
    script = f'. "{WRAP}"\nclaude --help\necho "rc=$?"'
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "BROWSER_HANDLER_STATE_DIR": str(tmp_path)}
    p = subprocess.run([shutil.which(shell), "-c", script], env=env, capture_output=True, text=True, timeout=30)
    assert p.stdout.strip() == "rc=127"


def test_wrapper_is_bash_and_zsh_syntax():
    assert subprocess.run(["bash", "-n", str(WRAP)]).returncode == 0
    if shutil.which("zsh"):
        assert subprocess.run(["zsh", "-n", str(WRAP)]).returncode == 0


# --- setup opt-in ------------------------------------------------------------------------------------

@pytest.fixture
def rc_host(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    zshrc, bashrc = tmp_path / "zshrc", tmp_path / "bashrc"
    asked = []

    def make(answer=True, platform="darwin", shell="/bin/zsh"):
        env = {"BROWSER_HANDLER_SHELL_RC": os.pathsep.join([str(zshrc), str(bashrc)]), "SHELL": shell,
               "BROWSER_HANDLER_STATE_DIR": str(tmp_path / "state")}

        def ask(q):
            asked.append(q)
            return answer
        return S.Host(platform=platform, home=home.as_posix(), env=env, ask=ask)
    return make, zshrc, bashrc, asked


def wrap_lines(p):
    return [line for line in p.read_text().splitlines() if S.SHELL_MARK in line] if p.exists() else []


def test_shell_rc_default_paths_put_user_shell_first(tmp_path):
    h = S.Host(platform="linux", home="/h", env={"SHELL": "/usr/bin/bash"})
    assert S.shell_rc_files(h) == ["/h/.bashrc", "/h/.zshrc"]
    h = S.Host(platform="darwin", home="/h", env={"SHELL": "/bin/zsh"})
    assert S.shell_rc_files(h) == ["/h/.zshrc", "/h/.bashrc"]


def test_optin_yes_adds_one_marked_line_to_existing_rc_files(rc_host):
    make, zshrc, bashrc, asked = rc_host
    zshrc.write_text("export A=1\n")
    bashrc.write_text("export B=2")  # no trailing newline
    S.shell_wrapper("add", make(True))
    assert len(asked) == 1
    for p in (zshrc, bashrc):
        lines = wrap_lines(p)
        assert len(lines) == 1 and str(WRAP) in lines[0]
    assert zshrc.read_text().startswith("export A=1\n") and bashrc.read_text().startswith("export B=2\n")
    # The line sources the wrapper in a real shell and survives a missing wrapper file
    out = subprocess.run(["bash", "-c", f'. "{bashrc}"; type claude | head -1'], capture_output=True, text=True)
    assert "function" in out.stdout
    missing = wrap_lines(bashrc)[0].replace(str(WRAP), "/nonexistent/claude-wrap.sh")
    assert subprocess.run(["bash", "-c", missing + "\necho ok"], capture_output=True, text=True).stdout == "ok\n"


def test_optin_no_touches_nothing(rc_host):
    make, zshrc, bashrc, asked = rc_host
    zshrc.write_text("export A=1\n")
    S.shell_wrapper("add", make(False))
    assert asked and zshrc.read_text() == "export A=1\n" and not bashrc.exists()


def test_optin_idempotent_without_asking_again(rc_host):
    make, zshrc, bashrc, asked = rc_host
    zshrc.write_text("x\n")
    S.shell_wrapper("add", make(True))
    before, mtime = zshrc.read_text(), zshrc.stat().st_mtime_ns
    S.shell_wrapper("add", make(False))
    assert len(asked) == 1
    assert zshrc.read_text() == before and zshrc.stat().st_mtime_ns == mtime


def test_optin_no_rc_files_creates_the_users_shell_one(rc_host):
    make, zshrc, bashrc, asked = rc_host
    S.shell_wrapper("add", make(True, shell="/bin/bash"))
    assert len(wrap_lines(bashrc)) == 1 and not zshrc.exists()


def test_uninstall_removes_the_line_only(rc_host):
    make, zshrc, bashrc, asked = rc_host
    zshrc.write_text("a\n")
    bashrc.write_text("b\n")
    S.shell_wrapper("add", make(True))
    S.shell_wrapper("remove", make(True))
    assert zshrc.read_text() == "a\n" and bashrc.read_text() == "b\n"
    assert len(asked) == 1


def test_not_interactive_default_never_asks(rc_host, monkeypatch):
    make, zshrc, bashrc, _ = rc_host
    zshrc.write_text("a\n")
    h = make()
    h.ask = S._ask_tty
    monkeypatch.setattr(sys, "stdin", open(os.devnull))
    S.shell_wrapper("add", h)
    assert zshrc.read_text() == "a\n"


def test_windows_skips_the_wrapper(rc_host):
    make, zshrc, bashrc, asked = rc_host
    S.shell_wrapper("add", make(True, platform="win32"))
    assert not asked and not zshrc.exists()
