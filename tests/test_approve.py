import os
import subprocess

from conftest import REPO

APPROVE = REPO / "bin" / "browser-handler-approve"


def run(*args, **env):
    e = dict(os.environ)
    e.pop("BROWSER_HANDLER_APPROVE_TIMEOUT", None)
    e.pop("BROWSER_HANDLER_APPROVE_DRYRUN_ANSWER", None)
    e["BROWSER_HANDLER_APPROVE_DRYRUN"] = "1"
    e.update(env)
    return subprocess.run([str(APPROVE), *args], capture_output=True, text=True, env=e, timeout=10)


def test_dryrun_default_answer_n():
    r = run("chrome", "Page.navigate", '{"url":"https://x"}')
    assert r.returncode == 0
    assert r.stdout == "N\n"
    assert "display dialog" in r.stderr


def test_dryrun_answer_from_env():
    for a in ("Y", "A", "N"):
        r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_DRYRUN_ANSWER=a)
        assert r.stdout == a + "\n"


def test_dryrun_invalid_answer_is_n():
    r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_DRYRUN_ANSWER="X")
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


def test_no_args_without_dryrun_prints_n():
    r = run(BROWSER_HANDLER_APPROVE_DRYRUN="0")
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
    assert dialog.ask("Open x", "body", 25, platform="linux", which=which_of(), run=FakeRun(), tkmod=tk) == "Y"


def test_ask_windows_uses_tk():
    tk = FakeTk(("button", "A — always"))
    assert dialog.ask("Open x", "body", 25, platform="win32", which=which_of("zenity"), run=FakeRun(), tkmod=tk) == "A"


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
    monkeypatch.delenv("BROWSER_HANDLER_APPROVE_DRYRUN", raising=False)
    monkeypatch.setenv("BROWSER_HANDLER_APPROVE_TIMEOUT", "30")
    monkeypatch.setattr(dialog, "ask", lambda h, b, s, **kw: seen.append((h, b, s, kw)) or "A")
    assert approve.main(["chrome", "Page.navigate", '{"url":"https://example.com"}']) == 0
    assert capsys.readouterr().out == "A\n"
    h, b, s, kw = seen[0]
    assert h == "The assistant wants to open a web address"
    assert "Control granted:  ■■□ MEDIUM" in b and b.endswith("Technical: Page.navigate")
    assert s == 25
    assert kw["buttons"] == ("N — Deny", "Y — Only this time", "A — For 5 days")


def test_main_dialog_error_or_garbage_is_n(monkeypatch, capsys):
    monkeypatch.delenv("BROWSER_HANDLER_APPROVE_DRYRUN", raising=False)

    def boom(*a, **kw):
        raise RuntimeError("x")

    monkeypatch.setattr(dialog, "ask", boom)
    assert approve.main(["chrome", "Page.navigate", "{}"]) == 0
    monkeypatch.setattr(dialog, "ask", lambda *a, **kw: "maybe")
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
