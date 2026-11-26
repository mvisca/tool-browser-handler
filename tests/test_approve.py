import contextlib
import io
import os
import subprocess
import sys
from types import SimpleNamespace
from unittest import mock

from conftest import REPO

APPROVE = REPO / "bin" / "browser-handler-approve"

OLD_SWITCHES = {
    "PYTEST_CURRENT_TEST": "x",
    "BROWSER_HANDLER_TEST_CHALLENGE": "ok",
    "BROWSER_HANDLER_APPROVE_DRYRUN": "1",
    "BROWSER_HANDLER_APPROVE_DRYRUN_ANSWER": "A",
    "BROWSER_HANDLER_APPROVE_DRYRUN_GUARDED": "1",
}


def run(*args, answer="N", guarded=False, challenge="cancel", **env):
    """Run approve.main in-process with the dialog and the challenge replaced; stderr is the AppleScript that
    the dialog would show, so text assertions can read it."""
    from browser_handler import approve
    from browser_handler.osl import dialog

    shown = []

    def ask(head, body, secs, buttons=None, request=None):
        shown.append(dialog.applescript(f"{head}\n{body}", secs, buttons))
        return answer, guarded

    e = {k: v for k, v in os.environ.items() if k != "BROWSER_HANDLER_APPROVE_TIMEOUT"}
    e.update(env)
    out = io.StringIO()
    with mock.patch.dict(os.environ, e, clear=True), mock.patch.object(approve, "ask_dialog", ask), \
            mock.patch.object(approve.security, "run_challenge", lambda *a, **kw: challenge), \
            contextlib.redirect_stdout(out):
        rc = approve.main(list(args))
    return SimpleNamespace(returncode=rc, stdout=out.getvalue(), stderr="\n".join(shown))


def test_old_switches_change_nothing(tmp_path, monkeypatch):
    """No environment variable changes the dialog result or the challenge in shipped code."""
    from browser_handler import approve, security
    from browser_handler.osl import challenge, dialog

    for k, v in OLD_SWITCHES.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("BROWSER_HANDLER_STATE_DIR", str(tmp_path))
    asked = []
    monkeypatch.setattr(dialog, "ask_guarded", lambda *a, **kw: asked.append(1) or ("N", False))
    assert approve.main(["chrome", "Page.navigate", "{}"]) == 0
    assert asked  # the real dialog path was taken, not the dry run
    monkeypatch.setattr(challenge, "ask", lambda *a, **kw: "cancel")
    monkeypatch.setattr(security, "_challenge_guard", lambda: None)
    assert security.confirm("h", "d", env=dict(OLD_SWITCHES, BROWSER_HANDLER_STATE_DIR=str(tmp_path))) == "cancel"
    monkeypatch.setattr(dialog, "ask_guarded", lambda *a, **kw: ("A", True))
    assert approve.main(["chrome", "Page.navigate", "{}"]) == 0


def test_shipped_code_has_no_test_switch():
    import re
    pat = re.compile(r"TEST_CHALLENGE|APPROVE_DRYRUN|PYTEST_CURRENT_TEST")
    for f in (REPO / "lib").rglob("*.py"):
        assert not pat.search(f.read_text(encoding="utf-8")), f


def test_dryrun_default_answer_n():
    r = run("chrome", "Page.navigate", '{"url":"https://x"}')
    assert r.returncode == 0
    assert r.stdout == "N\n"
    assert "display dialog" in r.stderr


def test_dryrun_answer_from_env():
    for a in ("Y", "A", "N"):
        r = run("chrome", "Page.navigate", "{}", answer=a, guarded=True, challenge="ok",
                BROWSER_HANDLER_STATE_DIR=os.devnull + "-unused")
        assert r.stdout == a + "\n"


def test_dryrun_invalid_answer_is_n():
    r = run("chrome", "Page.navigate", "{}", answer="X")
    assert r.stdout == "N\n"


def test_escapes_quotes_and_backslashes():
    r = run("chrome", 'Runtime.evaluate"x', r'{"expression":"a\\b"}')
    assert r.returncode == 0
    assert r'Runtime.evaluate\"x' in r.stderr
    # The JSON is shown as "key: value"; the value's backslash stays escaped.
    assert r'Code: a\\b' in r.stderr


def test_readable_text_and_control_level():
    s = run("chrome", "Page.navigate", '{"url":"https://example.com"}').stderr
    assert "The assistant wants to open a web address" in s
    assert "Address: https://example.com" in s
    assert "Control granted:  ■■□ MEDIUM" in s
    assert "Technical: Page.navigate" in s
    assert "Risk" not in s
    assert "■■■ HIGH" in run("chrome", "Runtime.evaluate", '{"expression":"1"}').stderr
    for m in ("Browser.grantPermissions", "DOM.setFileInputFiles", "Network.getCookies", "Fetch.enable"):
        assert "■■■ HIGH" in run("chrome", m, "{}").stderr, m
    assert "■□□ LOW" in run("chrome", "Page.captureScreenshot", "{}").stderr


def test_permissions_and_sensitive_details():
    s = run(
        "chrome",
        "Browser.grantPermissions",
        '{"permissions":["videoCapture","audioCapture"],"origin":"https://meet.example.com"}',
    ).stderr
    assert "give a site access to: camera (videoCapture), microphone (audioCapture)" in s
    assert "Site: https://meet.example.com" in s
    assert "■■■ HIGH" in s

    s2 = run(
        "chrome",
        "Browser.setPermission",
        '{"permission":{"name":"geolocation"},"setting":"granted","origin":"https://maps.example.com"}',
    ).stderr
    assert "give a site access to: location (GPS) (geolocation)" in s2

    s3 = run(
        "chrome",
        "Browser.setPermission",
        '{"permission":{"name":"notifications"},"setting":"denied"}',
    ).stderr
    assert "block a site's access to: notifications" in s3

    s4 = run("chrome", "DOM.setFileInputFiles", '{"files":["/tmp/dni.pdf"]}').stderr
    assert "send files from your computer to the page" in s4
    assert "Files: /tmp/dni.pdf" in s4


def test_empty_params_and_truncated_json():
    s = run("chrome", "Audits.enable", "{}").stderr
    assert "{}" not in s.split(" with title")[0]
    s = run("chrome", "Page.navigate", '{"url":"https://exa').stderr
    assert '{\\"url\\":\\"https://exa' in s


def test_buttons_default_n_and_title():
    r = run("chrome.admin", "Input.dispatchMouseEvent", "{}")
    s = r.stderr
    assert '{"N — Deny", "Y — Only this time", "A — For 5 days"}' in s
    assert "default button 1" in s
    assert 'with title "browser-handler"' in s
    assert "with icon caution" in s
    assert "Browser: chrome.admin" in s


def test_no_args_prints_n():
    r = run()
    assert r.returncode == 0
    assert r.stdout == "N\n"


def test_giving_up_default():
    r = run("chrome", "Page.navigate", "{}")
    assert "giving up after 115" in r.stderr


def test_giving_up_respects_timeout():
    r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_TIMEOUT="30")
    assert "giving up after 25" in r.stderr


def test_giving_up_minimum_5():
    r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_TIMEOUT="3")
    assert "giving up after 5" in r.stderr


def test_giving_up_invalid_timeout_uses_default():
    r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_TIMEOUT="abc")
    assert "giving up after 115" in r.stderr


# --- Dialog backends (backend command/GUI mocked) ---

import subprocess as sp  # noqa: E402

import pytest  # noqa: E402

from browser_handler import approve, uncovered  # noqa: E402
from browser_handler.osl import dialog  # noqa: E402


class FakeRun:
    """subprocess.run stand-in: records commands, answers (returncode, stdout) or raises TimeoutExpired."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def __call__(self, cmd, **kw):
        self.calls.append((cmd, kw))
        a = self.answers.pop(0)
        if a == "timeout":
            raise sp.TimeoutExpired(cmd, kw.get("timeout"))
        if isinstance(a, Exception):
            raise a
        rc, out = a
        return sp.CompletedProcess(cmd, rc, out, "")


@pytest.mark.parametrize("answer,letter", [
    ((0, ""), "Y"),
    ((1, ""), "N"),            # Cancel / window closed
    ((1, "A — always\n"), "A"),  # extra button
    ((5, ""), "N"),            # zenity's own timeout
    ((1, "garbage"), "N"),
    ("timeout", "N"),
])
def test_zenity_maps_answers(answer, letter):
    run = FakeRun(answer)
    assert dialog.zenity("Open <x> & y", "Risk medium · chrome", 25, run=run) == letter
    cmd, kw = run.calls[0]
    assert cmd[0] == "zenity" and "--question" in cmd
    assert "--timeout=25" in cmd
    assert "--ok-label=Y — this time" in cmd and "--cancel-label=N — deny" in cmd
    assert "--extra-button=A — always" in cmd
    assert "--text=Open &lt;x> &amp; y\nRisk medium · chrome\n\nNo answer in 25 s = denied" in cmd
    assert kw["timeout"] > 25


@pytest.mark.parametrize("answer,letter", [
    ((0, ""), "Y"),
    ((1, ""), "A"),
    ((2, ""), "N"),   # Cancel / Escape
    ((3, ""), "N"),
    ("timeout", "N"),  # kdialog has no timeout of its own: killed at the deadline
])
def test_kdialog_maps_answers(answer, letter):
    run = FakeRun(answer)
    assert dialog.kdialog("Open x", "Risk medium · chrome", 25, run=run) == letter
    cmd, kw = run.calls[0]
    assert cmd[0] == "kdialog" and "--warningyesnocancel" in cmd
    assert cmd[cmd.index("--yes-label") + 1] == "Y — this time"
    assert cmd[cmd.index("--no-label") + 1] == "A — always"
    assert cmd[cmd.index("--cancel-label") + 1] == "N — deny"
    assert kw["timeout"] == 25


class FakeTk:
    """Minimal tkinter stand-in. `action` runs inside mainloop: ('button', label), ('key', char),
    ('escape',), ('close',) or ('timeout',)."""

    def __init__(self, action):
        self.action = action
        self.mod = self
        self.buttons = {}
        self.binds = {}
        self.after_calls = []
        self.destroyed = False
        self.texts = []
        self.widgets = []
        fake = self

        class Widget:
            def __init__(self, parent=None, text=None, command=None, **kw):
                self.text = text
                fake.widgets.append(self)
                if text is not None:
                    fake.texts.append(text)
                if command is not None:
                    fake.buttons[text] = command

            def pack(self, *a, **kw):
                pass

            def grid(self, *a, **kw):
                pass

            def config(self, text=None, **kw):
                self.text = text

        self.Label = self.Button = self.Frame = Widget

    def Tk(self):
        return self

    def title(self, t):
        self.window_title = t

    def attributes(self, *a):
        pass

    def resizable(self, *a):
        pass

    def bind(self, seq, fn):
        self.binds[seq] = fn

    def protocol(self, name, fn):
        self.binds[name] = fn

    def after(self, ms, fn):
        self.after_calls.append((ms, fn))

    def bell(self):
        pass

    def lift(self):
        pass

    def focus_force(self):
        pass

    def destroy(self):
        self.destroyed = True

    def mainloop(self):
        kind = self.action[0]
        ev = type("Ev", (), {})()
        if kind == "button":
            self.buttons[self.action[1]]()
        elif kind == "key":
            ev.char = self.action[1]
            self.binds["<Key>"](ev)
        elif kind == "escape":
            self.binds["<Escape>"](ev)
        elif kind == "close":
            self.binds["WM_DELETE_WINDOW"]()
        elif kind == "timeout":
            self.after_calls[0][1]()


@pytest.mark.parametrize("action,letter", [
    (("button", "N — deny"), "N"),
    (("button", "Y — this time"), "Y"),
    (("button", "A — always"), "A"),
    (("key", "y"), "Y"),
    (("key", "A"), "A"),
    (("key", "n"), "N"),
    (("escape",), "N"),
    (("close",), "N"),
    (("timeout",), "N"),
])
def test_tk_maps_answers(action, letter):
    tk = FakeTk(action)
    assert dialog.tk("Open x", "Risk medium · chrome", 25, tkmod=tk) == letter
    assert tk.destroyed
    assert tk.window_title == "browser-handler"
    assert tk.after_calls[0][0] == 25000
    assert "Open x" in tk.texts and "Risk medium · chrome" in tk.texts


def test_tk_other_key_is_ignored():
    tk = FakeTk(("key", "x"))
    tk.after_calls = []
    # Pressing another key does not answer: the timeout still decides (N).
    real_mainloop = tk.mainloop

    def mainloop():
        real_mainloop()
        assert not tk.destroyed
        tk.after_calls[0][1]()

    tk.mainloop = mainloop
    assert dialog.tk("Open x", "", 25, tkmod=tk) == "N"


def test_tk_unavailable_is_n():
    class Broken:
        def Tk(self):
            raise RuntimeError("no display")

    assert dialog.tk("Open x", "", 25, tkmod=Broken()) == "N"


def which_of(*present):
    return lambda name: f"/usr/bin/{name}" if name in present else None


def test_linux_fallback_order():
    assert dialog.linux_backends(which_of("zenity", "kdialog")) == ["zenity", "kdialog", "tk"]
    assert dialog.linux_backends(which_of("kdialog")) == ["kdialog", "tk"]
    assert dialog.linux_backends(which_of()) == ["tk"]


def test_ask_linux_uses_zenity_first():
    run = FakeRun((0, ""))
    assert dialog.ask("Open x", "body", 25, platform="linux", which=which_of("zenity", "kdialog"), run=run) == "Y"
    assert run.calls[0][0][0] == "zenity"


def test_ask_linux_kdialog_when_no_zenity():
    run = FakeRun((1, ""))
    assert dialog.ask("Open x", "body", 25, platform="linux", which=which_of("kdialog"), run=run) == "A"
    assert run.calls[0][0][0] == "kdialog"


def test_ask_linux_falls_back_when_backend_cannot_start():
    run = FakeRun(FileNotFoundError("zenity"), (0, ""))
    assert dialog.ask("Open x", "body", 25, platform="linux", which=which_of("zenity", "kdialog"), run=run) == "Y"
    assert [c[0][0] for c in run.calls] == ["zenity", "kdialog"]


def test_ask_linux_tk_when_nothing_else():
    tk = FakeTk(("key", "y"))
    # no real input guard (a desktop session would otherwise provide one)
    ans, _ = dialog.ask_guarded("Open x", "body", 25, platform="linux", which=which_of(), run=FakeRun(), tkmod=tk,
                                make_guard=lambda backend: None)
    assert ans == "Y"


def test_ask_windows_uses_tk():
    tk = FakeTk(("button", "A — always"))
    # no real input guard: the host's own event source must not decide the answer
    ans, _ = dialog.ask_guarded("Open x", "body", 25, platform="win32", which=which_of("zenity"), run=FakeRun(), tkmod=tk,
                                make_guard=lambda backend: None)
    assert ans == "A"


def test_ask_macos_native_dialog():
    run = FakeRun((0, "Y\n"))
    assert dialog.ask("Open x", "body", 25, platform="darwin", run=run, sound=False) == "Y"
    cmd, kw = run.calls[0]
    assert cmd[-3:] == ["Open x", "body", "25"]
    assert "browser_handler.osl.dialog" in cmd


def test_ask_macos_falls_back_to_osascript():
    run = FakeRun((1, ""), (0, "A\n"))
    assert dialog.ask("Open x", "body", 25, platform="darwin", run=run, sound=False) == "A"
    cmd = run.calls[1][0]
    assert cmd[:2] == ["osascript", "-e"]
    assert "giving up after 25" in cmd[2]


def test_ask_macos_osascript_failure_is_n():
    run = FakeRun((1, ""), (1, ""))
    assert dialog.ask("Open x", "body", 25, platform="darwin", run=run, sound=False) == "N"


def test_ask_macos_native_timeout_is_n_without_second_dialog():
    run = FakeRun("timeout")
    assert dialog.ask("Open x", "body", 25, platform="darwin", run=run, sound=False) == "N"
    assert len(run.calls) == 1


def test_main_uses_dialog_with_give_up(monkeypatch, capsys):
    seen = []
    monkeypatch.setenv("BROWSER_HANDLER_APPROVE_TIMEOUT", "30")
    monkeypatch.setattr(dialog, "ask_guarded", lambda h, b, s, **kw: seen.append((h, b, s, kw)) or ("A", True))
    monkeypatch.setattr(approve.security, "confirm", lambda *a, **kw: "ok")
    assert approve.main(["chrome", "Page.navigate", '{"url":"https://example.com"}']) == 0
    assert capsys.readouterr().out == "A\n"
    h, b, s, kw = seen[0]
    assert h == "The assistant wants to open a web address"
    assert "Control granted:  ■■□ MEDIUM" in b and b.endswith("Technical: Page.navigate")
    assert s == 25
    assert kw["buttons"] == ("N — Deny", "Y — Only this time", "A — For 5 days")


def test_main_dialog_error_or_garbage_is_n(monkeypatch, capsys):

    def boom(*a, **kw):
        raise RuntimeError("x")

    monkeypatch.setattr(dialog, "ask_guarded", boom)
    assert approve.main(["chrome", "Page.navigate", "{}"]) == 0
    monkeypatch.setattr(dialog, "ask_guarded", lambda *a, **kw: ("maybe", True))
    assert approve.main(["chrome", "Page.navigate", "{}"]) == 0
    assert capsys.readouterr().out == "N\nN\n"


# --- duration of "always", missing-explanation log, live countdown ---

def test_always_button_states_its_real_duration():
    assert approve.buttons_for("Runtime.evaluate")[2] == "A — For 5 days"
    assert approve.buttons_for("Network.getAllCookies")[2] == "A — For 1 day"
    assert approve.buttons_for("DOM.getSomething")[2] == "A — Until removed"
    assert approve.buttons_for("Browser.grantPermissions") == ("N — Deny", "Y — Only this time")
    body = approve.describe("chrome", "Browser.grantPermissions", "{}")[1]
    assert "never remembered" in body
    assert '"A" keeps this approved for 5 days, on any site.' in approve.describe("chrome", "Page.navigate", "{}")[1]


def test_uncovered_records_generic_and_unknown_once_per_method(tmp_path):
    env = {"BROWSER_HANDLER_STATE_DIR": str(tmp_path)}
    run("chrome", "Overlay.highlightNode", '{"nodeId":3}', **env)
    run("chrome", "Overlay.highlightNode", '{"nodeId":3}', **env)
    run("chrome", "DOM.getSomething", "{}", **env)  # generic text only
    run("chrome", "Page.navigate", "{}", **env)      # specific: not recorded
    md = (tmp_path / "uncovered.md").read_text()
    assert "# Uncovered approval requests" in md
    assert "| [ ] | `Overlay.highlightNode` |" in md and "HIGH (unrecognized) | 2 |" in md
    assert "`DOM.getSomething`" in md and "| LOW | 1 |" in md
    assert "Page.navigate" not in md
    assert md.count("Overlay.highlightNode") == 1


def test_uncovered_keeps_ticked_rows(tmp_path):
    path = tmp_path / "uncovered.md"
    uncovered.record("Foo.bar", "chrome", "{}", "x", "LOW", True, path=str(path))
    path.write_text(path.read_text().replace("| [ ] |", "| [x] |"))
    uncovered.record("Foo.bar", "chrome", "{}", "x", "LOW", True, path=str(path))
    assert "| [x] | `Foo.bar` |" in path.read_text() and "| 2 |" in path.read_text()


def test_uncovered_failure_never_breaks(tmp_path):
    uncovered.record("Foo.bar", "chrome", "{}", "x", "LOW", True, path=str(tmp_path))  # a directory: cannot write


def test_dialog_time_helpers():
    assert dialog.timeout_text(115) == "No answer in 2 min = denied"
    assert dialog.timeout_text(30) == "No answer in 30 s = denied"
    assert dialog.countdown_text(95) == "Auto-deny in 1:35"
    assert dialog.countdown_text(0.2) == "Auto-deny in 0:01"
    assert dialog.progress_bar(12, 24, 24) == "█" * 12 + "░" * 12
    assert dialog.progress_bar(0, 24, 24) == "░" * 24


TWO = ("N — Deny", "Y — Only this time")


def test_zenity_without_always_has_no_extra_button():
    run_ = FakeRun((0, ""))
    assert dialog.zenity("h", "b", 25, run=run_, buttons=TWO) == "Y"
    cmd, _ = run_.calls[0]
    assert not any(a.startswith("--extra-button") for a in cmd)
    assert "--ok-label=Y — Only this time" in cmd


def test_zenity_custom_always_label():
    labels = TWO + ("A — For 5 days",)
    run_ = FakeRun((1, "A — For 5 days\n"))
    assert dialog.zenity("h", "b", 25, run=run_, buttons=labels) == "A"
    assert "--extra-button=A — For 5 days" in run_.calls[0][0]


def test_kdialog_without_always_is_yes_no():
    run_ = FakeRun((1, ""))
    assert dialog.kdialog("h", "b", 25, run=run_, buttons=TWO) == "N"
    cmd, _ = run_.calls[0]
    assert "--warningyesno" in cmd and "--warningyesnocancel" not in cmd
    assert dialog.kdialog("h", "b", 25, run=FakeRun((0, "")), buttons=TWO) == "Y"


def test_tk_without_always_ignores_a():
    tk = FakeTk(("key", "a"))
    assert dialog.tk("h", "b", 25, tkmod=tk, buttons=TWO) == "N"  # the key does nothing: the timeout decides
    assert "A — always" not in tk.buttons and "A — For 5 days" not in tk.buttons
    assert set(tk.buttons) == set(TWO)


def test_tk_shows_a_live_countdown():
    tk = FakeTk(("button", "N — deny"))
    dialog.tk("h", "b", 25, tkmod=tk)
    clock = [w for w in tk.widgets if (w.text or "").startswith("Auto-deny in 0:25")][0]
    assert tk.after_calls[1][0] == 1000
    tk.after_calls[1][1]()  # a tick refreshes the label and schedules the next one
    assert clock.text.startswith("Auto-deny in 0:") and "█" in clock.text
    assert len(tk.after_calls) == 3


def test_applescript_fallback_states_the_timeout():
    s = dialog.applescript("Open x", 115, TWO)
    assert "No answer in 2 min = denied" in s and '{"N — Deny", "Y — Only this time"}' in s


def test_site_scoped_text_and_label():
    body = approve.describe("chrome", "Runtime.evaluate", '{"expression":"1"}', "https://example.com")[1]
    assert "Site: https://example.com" in body
    assert '"A" keeps this approved for 5 days, on example.com only.' in body
    assert approve.buttons_for("Runtime.evaluate", "https://example.com")[2] == "A — For 5 days on example.com"
    assert approve.buttons_for("DOM.getSomething", "https://a.io:8443")[2] == "A — Until removed on a.io:8443"
    assert approve.buttons_for("Browser.grantPermissions", "https://a.io") == ("N — Deny", "Y — Only this time")
    never = approve.describe("chrome", "Browser.grantPermissions", "{}", "https://a.io")[1]
    assert "never remembered" in never and "only" not in never.split("Technical")[0].split("Asked")[1]


def test_unscoped_keeps_any_site():
    body = approve.describe("chrome", "Runtime.evaluate", "{}")[1]
    assert "on any site." in body and "Site:" not in body
    assert approve.buttons_for("Runtime.evaluate")[2] == "A — For 5 days"


def test_approver_three_and_four_arguments():
    three = run("chrome", "Runtime.evaluate", "{}").stderr
    four = run("chrome", "Runtime.evaluate", "{}", "https://example.com").stderr
    assert "on any site" in three and "Site:" not in three
    assert "Site: https://example.com" in four and "on example.com only" in four
    assert "A — For 5 days on example.com" in four


# --- Guard, challenge, security log (TASK-002-D) ---

import json  # noqa: E402
import sys  # noqa: E402

from conftest import WIN, write_fake  # noqa: E402
from browser_handler import security  # noqa: E402
from browser_handler.osl import guard_sources, inputguard, notify  # noqa: E402


def linux_guard(src):
    return inputguard.Guard(platform="linux", env={"DISPLAY": ":0"}, backend="tkinter", source=src)


def hw_click():
    return inputguard.Event("click", "linux", device="Logitech mouse")


def hw_key():
    return inputguard.Event("key", "linux", device="AT keyboard")


def fake_xtest(kind):
    return inputguard.Event(kind, "linux", device="Virtual core XTEST pointer")


def test_tk_guard_real_click_passes():
    src = guard_sources.Source()
    src.platform = "linux"
    src.record(hw_click())
    tk = FakeTk(("button", "Y — this time"))
    assert dialog.tk("h", "b", 25, tkmod=tk, guard=linux_guard(src)) == "Y"


def test_tk_guard_click_without_mouse_event_is_injected():
    src = guard_sources.Source()
    src.platform = "linux"
    tk = FakeTk(("button", "A — always"))
    assert dialog.tk("h", "b", 25, tkmod=tk, guard=linux_guard(src)) == "injected"


def test_tk_guard_xtest_click_is_injected():
    src = guard_sources.Source()
    src.platform = "linux"
    src.record(fake_xtest("click"))
    tk = FakeTk(("button", "Y — this time"))
    assert dialog.tk("h", "b", 25, tkmod=tk, guard=linux_guard(src)) == "injected"


@pytest.mark.parametrize("key,ev,expect", [
    ("y", hw_key(), "Y"), ("a", hw_key(), "A"), ("y", fake_xtest("key"), "injected"), ("a", None, "injected"),
])
def test_tk_guard_keys(key, ev, expect):
    src = guard_sources.Source()
    src.platform = "linux"
    if ev:
        src.record(ev)
    tk = FakeTk(("key", key))
    assert dialog.tk("h", "b", 25, tkmod=tk, guard=linux_guard(src)) == expect


def test_tk_guard_never_blocks_n():
    src = guard_sources.Source()
    src.platform = "linux"
    for action in (("button", "N — deny"), ("key", "n"), ("escape",)):
        assert dialog.tk("h", "b", 25, tkmod=FakeTk(action), guard=linux_guard(src)) == "N"


def test_tk_starts_and_stops_the_source():
    calls = []

    class Src(guard_sources.Source):
        platform = "linux"

        def start(self):
            calls.append("start")

        def stop(self):
            calls.append("stop")

    dialog.tk("h", "b", 25, tkmod=FakeTk(("escape",)), guard=linux_guard(Src()))
    assert calls == ["start", "stop"]


def which_zenity(name):
    return "/bin/zenity" if name == "zenity" else None


def test_ask_guarded_linux_prefers_tk_when_guard_works():
    src = guard_sources.Source()
    src.platform = "linux"
    src.record(hw_click())
    run = FakeRun((0, ""))
    got = dialog.ask_guarded("h", "b", 25, platform="linux", which=which_zenity, run=run, tkmod=FakeTk(("button", "Y — this time")),
                             make_guard=lambda backend: linux_guard(src))
    assert got == ("Y", True)
    assert run.calls == []


def test_ask_guarded_linux_without_guard_uses_zenity_unguarded():
    run = FakeRun((0, ""))
    got = dialog.ask_guarded("h", "b", 25, platform="linux", which=which_zenity, run=run, tkmod=FakeTk(("escape",)),
                             make_guard=lambda backend: None)
    assert got == ("Y", False)


def test_ask_guarded_windows_uses_guarded_tk():
    src = guard_sources.Source()
    src.platform = "linux"
    got = dialog.ask_guarded("h", "b", 25, platform="win32", tkmod=FakeTk(("button", "Y — this time")),
                             make_guard=lambda backend: linux_guard(src))
    assert got == ("injected", True)


def test_ask_guarded_macos_reads_the_subprocess_marker():
    assert dialog.ask_guarded("h", "b", 25, platform="darwin", run=FakeRun((0, "Y guarded\n")), sound=False) == ("Y", True)
    assert dialog.ask_guarded("h", "b", 25, platform="darwin", run=FakeRun((0, "A\n")), sound=False) == ("A", False)
    assert dialog.ask_guarded("h", "b", 25, platform="darwin", run=FakeRun((0, "injected\n")), sound=False)[0] == "injected"


def test_ask_still_returns_a_letter_for_injected():
    assert dialog.ask("h", "b", 25, platform="darwin", run=FakeRun((0, "injected\n")), sound=False) == "N"


def test_make_guard_none_when_unavailable():
    assert dialog.make_guard("tkinter", platform="linux", env={"WAYLAND_DISPLAY": "w"}) is None


# notify

class Rec:
    def __init__(self, exc=None):
        self.calls, self.exc = [], exc

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if self.exc:
            raise self.exc
        return sp.CompletedProcess(cmd, 0, "", "")


@pytest.mark.parametrize("platform,first", [("darwin", "osascript"), ("linux", "notify-send"), ("win32", "powershell")])
def test_notify_uses_the_system_tool(platform, first):
    r = Rec()
    notify.notify("Title", "Body \"x\"", platform=platform, run=r)
    assert r.calls[0][0] == first
    assert any("Body" in str(a) for a in r.calls[0])


@pytest.mark.parametrize("exc", [OSError("no tool"), sp.TimeoutExpired("x", 1), RuntimeError("boom")])
def test_notify_never_raises(exc):
    notify.notify("T", "B", platform="linux", run=Rec(exc))


# security helpers

@pytest.fixture
def sec_env(tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_STATE_DIR", str(tmp_path))
    return tmp_path


def test_report_injected_writes_event_notice_and_notifies(sec_env):
    sent = []
    security.report("injected", "Y on Page.navigate", env=os.environ, notifier=lambda t, m: sent.append((t, m)))
    ev = [json.loads(l) for l in (sec_env / "security-events.jsonl").read_text().splitlines()]
    assert ev[0]["kind"] == "injected" and ev[0]["detail"] == "Y on Page.navigate" and ev[0]["ts"]
    notice = json.loads((sec_env / "notice").read_text())
    assert notice["kind"] == "injected" and len(notice["code"]) == 3 and notice["code"].isdigit() and notice["ts"]
    assert len(sent) == 1


def test_report_wrong_only_logs(sec_env):
    sent = []
    security.report("wrong", "A on Page.navigate", notifier=lambda t, m: sent.append(1))
    assert (sec_env / "security-events.jsonl").exists()
    assert not (sec_env / "notice").exists() and not sent


def test_notice_text_contains_the_code(sec_env):
    security.report("injected", "d", notifier=lambda *a: None)
    code = json.loads((sec_env / "notice").read_text())["code"]
    assert code in security.notice_text()
    assert security.notice_text() != ""


def test_no_notice_no_text(sec_env):
    assert security.notice_text() is None


def fake_challenge(monkeypatch, result):
    monkeypatch.setattr(security, "run_challenge", lambda *a, **kw: result)


def test_confirm_clears_notice_on_ok(sec_env, monkeypatch):
    fake_challenge(monkeypatch, "ok")
    (sec_env / "notice").write_text("{}")
    assert security.confirm("What", "Detail") == "ok"
    assert not (sec_env / "notice").exists()


def test_confirm_failures_are_reported(sec_env, monkeypatch):
    fake_challenge(monkeypatch, "injected")
    assert security.confirm("What", "Detail", notifier=lambda *a: None) == "injected"
    assert json.loads((sec_env / "notice").read_text())["kind"] == "injected"
    fake_challenge(monkeypatch, "cancel")
    (sec_env / "notice").unlink()
    assert security.confirm("What", "Detail") == "cancel"
    assert not (sec_env / "notice").exists()


def test_confirm_passes_the_pending_notice_to_the_challenge(sec_env, monkeypatch):
    security.report("injected", "d", notifier=lambda *a: None)
    seen = {}
    monkeypatch.setattr(security.challenge, "ask", lambda h, d, s, **kw: seen.update(kw) or "cancel")
    monkeypatch.setattr(security, "_challenge_guard", lambda: None)
    security.confirm("What", "Detail", env={"BROWSER_HANDLER_STATE_DIR": str(sec_env)})
    assert security.notice_text() in seen["notice"]


def test_confirm_passes_the_session_identity_to_the_challenge(sec_env, monkeypatch):
    seen = {}
    monkeypatch.setattr(security.challenge, "ask", lambda h, d, s, **kw: seen.update(kw) or "cancel")
    monkeypatch.setattr(security, "_challenge_guard", lambda: None)
    security.confirm("What", "Detail", session="api", color="#0090ff")
    assert (seen["session"], seen["color"]) == ("api", "#0090ff")
    security.confirm("What", "Detail")
    assert (seen["session"], seen["color"]) == (None, None)


def test_verify_passes_the_requester_identity_to_the_challenge(monkeypatch):
    from browser_handler import approve
    seen = {}
    monkeypatch.setattr(approve.security, "confirm", lambda *a, **kw: seen.update(kw) or "ok")
    req = {"session": "api", "color": "#0090ff"}
    assert approve._verify("A", True, "chrome", "Page.navigate", 60, req) == "A"
    assert (seen["session"], seen["color"]) == ("api", "#0090ff")
    seen.clear()
    assert approve._verify("Y", False, "chrome", "Page.navigate", 60, None) == "Y"
    assert (seen["session"], seen["color"]) == (None, None)


# approver end to end (dialog and challenge replaced in-process)

def sec_run(tmp_path, answer, challenge=None, guarded=False, **extra):
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    if not (bindir / "marker").exists():
        (bindir / "marker").write_text("")
        code = "import os, sys\nopen(os.environ['NOTIFY_LOG'], 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        for tool in ("osascript", "notify-send", "powershell"):
            write_fake(bindir, tool, code)
    env = {"BROWSER_HANDLER_STATE_DIR": str(tmp_path / "state"),
           "PATH": str(bindir) + os.pathsep + os.environ["PATH"], "NOTIFY_LOG": str(tmp_path / "notify.log")}
    env.update(extra)
    # CreateProcess does not run a .cmd shim for "powershell": on Windows the notification tool is faked in-process
    log = env["NOTIFY_LOG"]
    patch = (mock.patch.object(notify.subprocess, "run", lambda argv, **kw: open(log, "a").write(" ".join(argv[1:]) + "\n"))
             if sys.platform == "win32" else contextlib.nullcontext())
    with patch:
        return run("chrome", "Page.navigate", "{}", answer=answer, guarded=guarded,
                   challenge=challenge or "cancel", **env)


@pytest.mark.parametrize("answer,challenge,guarded,out", [
    ("A", "ok", True, "A"), ("A", "wrong", True, "N wrong"), ("A", "injected", True, "N injected"),
    ("A", "cancel", True, "N"), ("A", "timeout", True, "N"), ("A", None, True, "N"),
    ("Y", None, True, "Y"),                               # guard works: Y needs no challenge
    ("Y", "ok", False, "Y"), ("Y", "wrong", False, "N wrong"), ("Y", None, False, "N"),  # no guard: Y needs it
    ("N", "wrong", False, "N"), ("N", None, True, "N"),
    ("injected", None, True, "N injected"),               # the guard rejected the click in the dialog
])
def test_approver_guard_and_challenge_matrix(tmp_path, answer, challenge, guarded, out):
    assert sec_run(tmp_path, answer, challenge, guarded).stdout == out + "\n"


def test_approver_injected_leaves_log_notice_and_notification(tmp_path):
    sec_run(tmp_path, "injected", guarded=True)
    state = tmp_path / "state"
    assert json.loads((state / "security-events.jsonl").read_text().splitlines()[0])["kind"] == "injected"
    assert json.loads((state / "notice").read_text())["kind"] == "injected"
    assert (tmp_path / "notify.log").exists()


def test_approver_failed_challenge_on_a_is_logged(tmp_path):
    sec_run(tmp_path, "A", "wrong", guarded=True)
    assert json.loads((tmp_path / "state" / "security-events.jsonl").read_text().splitlines()[0])["kind"] == "wrong"


def test_approver_ok_challenge_clears_notice(tmp_path):
    state = tmp_path / "state"
    state.mkdir()
    (state / "notice").write_text(json.dumps({"ts": "t", "kind": "injected", "code": "123"}))
    assert sec_run(tmp_path, "A", "ok", guarded=True).stdout == "A\n"
    assert not (state / "notice").exists()


# --- Structured request for the refined dialog (SPEC-015) ---

from browser_handler.colors import NO_COLOR, PALETTE  # noqa: E402


@pytest.fixture
def session_env(tmp_path):
    """A live-session layout: ~/.claude/sessions/<pid>.json, its transcript, and the instances' data dir."""
    claude = tmp_path / "claude"
    (claude / "sessions").mkdir(parents=True)
    env = {"BROWSER_HANDLER_CLAUDE_SESSIONS": str(claude / "sessions"),
           "BROWSER_HANDLER_DATA_DIR": str(tmp_path / "data"), "BROWSER_HANDLER_STATE_DIR": str(tmp_path / "state")}

    def add(pid, name="", color="", frame=""):
        (claude / "sessions" / f"{pid}.json").write_text(json.dumps(
            {"sessionId": f"sid{pid}", "cwd": "/w/p", "name": name}))
        proj = claude / "projects" / "-w-p"
        proj.mkdir(parents=True, exist_ok=True)
        (proj / f"sid{pid}.jsonl").write_text(f'{{"agentColor":"{color}"}}\n' if color else "{}\n")
        if frame:
            prof = tmp_path / "data" / f"chrome.s{pid}"
            prof.mkdir(parents=True, exist_ok=True)
            (prof / "browser-handler-color").write_text(frame + "\n")
    env["add"] = add
    return env


def _req(session_env, *args):
    env = {k: v for k, v in session_env.items() if k != "add"}
    return approve.request(*args, env=env)


def test_request_fields_from_explain(session_env):
    r = _req(session_env, "chrome", "Runtime.evaluate", '{"expression":"1+1"}', "https://localhost:3000")
    assert r["head"] == "The assistant wants to run code inside the page"
    assert r["effect"] == approve.catalog.PAGE_CODE
    assert r["level"] == "HIGH" and r["level_text"] == "■■■ High control"
    assert r["always"] == "5 days" and "duration_text" not in r
    assert r["browser"] == "Chrome" and r["site"] == "localhost:3000" and r["method"] == "Runtime.evaluate"
    assert r["details"] == ["Code: 1+1"]
    assert r["session"] == "chrome" and r["color"] == NO_COLOR


def test_request_duration_variants(session_env):
    anysite = _req(session_env, "brave", "Runtime.evaluate", "{}")
    assert anysite["always"] == "5 days" and anysite["site"] == ""
    assert _req(session_env, "chrome", "Browser.grantPermissions", "{}")["always"] is None
    assert _req(session_env, "chromium.work", "DOM.getSomething", "{}")["always"] == "until removed"
    assert _req(session_env, "chromium.work", "DOM.getSomething", "{}")["browser"] == "Chromium"
    unk = _req(session_env, "chrome", "Foo.bar", "{}")
    assert unk["level_text"].endswith("control (unrecognized)")


def test_request_session_real_color_and_name(session_env):
    session_env["add"](4242, name="browser-handler", color="green", frame="red")
    r = _req(session_env, "chrome.s4242", "Page.navigate", "{}")
    assert r["session"] == "browser-handler" and r["color"] == PALETTE["green"]


def test_request_session_frame_color_when_no_real_one(session_env):
    session_env["add"](4243, name="", color="", frame="purple")
    r = _req(session_env, "chrome.s4243", "Page.navigate", "{}")
    assert r["session"] == "chrome.s4243" and r["color"] == PALETTE["purple"]


def test_request_session_without_any_color_is_gray(session_env):
    r = _req(session_env, "brave.s999", "Page.navigate", "{}")
    assert r["session"] == "brave.s999" and r["color"] == NO_COLOR and r["browser"] == "Brave"


def test_request_non_session_ignores_frame_record(session_env, tmp_path):
    prof = tmp_path / "data" / "chrome"
    prof.mkdir(parents=True)
    (prof / "browser-handler-color").write_text("red\n")
    assert _req(session_env, "chrome", "Page.navigate", "{}")["color"] == NO_COLOR


def test_main_passes_the_request_and_keeps_head_body(monkeypatch, capsys, session_env):
    for k, v in session_env.items():
        if k != "add":
            monkeypatch.setenv(k, v)
    session_env["add"](77, name="sess", color="cyan")
    seen = []
    monkeypatch.setattr(dialog, "ask_guarded", lambda h, b, s, **kw: seen.append((h, b, kw)) or ("N", True))
    assert approve.main(["chrome.s77", "Page.navigate", '{"url":"https://example.com"}', "https://example.com"]) == 0
    h, b, kw = seen[0]
    assert h == "The assistant wants to open a web address"
    assert "Control granted:" in b and b.endswith("Technical: Page.navigate")
    r = kw["request"]
    assert r["session"] == "sess" and r["color"] == PALETTE["cyan"] and r["site"] == "example.com"
    assert r["details"] == ["Address: https://example.com"]


def test_main_request_failure_still_asks_without_it(monkeypatch, capsys):
    monkeypatch.setattr(approve, "request", lambda *a, **kw: 1 / 0)
    seen = []
    monkeypatch.setattr(dialog, "ask_guarded", lambda h, b, s, **kw: seen.append(kw) or ("N", True))
    assert approve.main(["chrome", "Page.navigate", "{}"]) == 0
    assert seen[0]["request"] is None and seen[0]["buttons"]


def test_ask_guarded_accepts_the_request():
    run = FakeRun("timeout")
    assert dialog.ask_guarded("h", "b", 5, platform="darwin", run=run, sound=False, request={"head": "h"})[0] == "N"
