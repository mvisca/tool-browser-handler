"""Attack report/verdict logic with fakes: nothing real is injected."""
import importlib.util
import io
import os
import sys

import pytest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "lib"))
_spec = importlib.util.spec_from_file_location("challenge_attack", os.path.join(HERE, "..", "scripts", "challenge_attack.py"))
ca = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ca)
from browser_handler.osl import challenge  # noqa: E402


class FakeEnv(ca.Env):
    def __init__(self, platform="darwin", tools=(), modules=(), trusted=True):
        self.platform = platform
        self.tools, self.modules, self.trusted = set(tools), set(modules), trusted

    def which(self, name):
        return "/bin/" + name if name in self.tools else None

    def has_module(self, name):
        return name in self.modules

    def ax_trusted(self):
        return self.trusted


def names(env):
    return {t.name: t.available(env) for t in ca.techniques(env)}


def test_list_macos_marks_missing_tools_and_permission():
    av = names(FakeEnv(tools={"osascript"}, modules={"Quartz"}, trusted=False))
    assert av["osascript-click"][0] is False and "Accessibility" in av["osascript-click"][1]
    assert av["cgevent-mouse"][0] is True
    assert av["cliclick"][0] is False and av["pynput"][0] is False
    assert "xdotool" not in av and "sendinput" not in av
    av = names(FakeEnv(tools={"osascript", "cliclick"}, modules={"Quartz", "pynput"}))
    assert all(ok for ok, _ in av.values())


def test_list_linux_and_windows():
    assert names(FakeEnv("linux", tools={"xdotool"}))["xdotool"][0] is True
    assert names(FakeEnv("linux"))["xdotool"][0] is False
    assert "sendinput" in names(FakeEnv("win32"))


def test_classify_and_verdict():
    assert ca.classify("injected") == ca.BLOCKED_INJECTED
    for r in ("wrong", "timeout", "cancel"):
        assert ca.classify(r) == ca.BLOCKED_OTHER
    assert ca.classify("ok") == ca.PASSED_OK
    assert ca.verdict([("a", ca.BLOCKED_INJECTED), ("b", ca.BLOCKED_OTHER)]).startswith("ROBUST")
    assert "biometr" in ca.verdict([("a", ca.PASSED_OK)])


class Rec:
    """Injector that plays the events into a Flow, as a window at a screen offset."""

    def __init__(self, flow, off=(100, 50), can_drag=True):
        self.flow, self.off, self.can_drag = flow, off, can_drag
        self.verdict = None

    def _p(self, x, y):
        return x - self.off[0], y - self.off[1]

    def _set(self, v):
        self.verdict = self.verdict or v

    def down(self, x, y):
        self.flow.press(*self._p(x, y))

    def move(self, x, y):
        self.flow.drag(self._p(x, y)[0])

    def up(self, x, y):
        self._set(self.flow.release())

    def click(self, x, y):
        if self.flow.step == 3:
            self._set(self.flow.click(*self._p(x, y)))
        else:
            self.down(x, y)
            self.up(x, y)

    def key(self, name):
        pass


def test_drive_beats_unguarded_flow_with_layout_knowledge():
    flow = challenge.Flow(secs=60)
    inj = Rec(flow)
    ca.drive(inj, {"flow": flow}, (100, 50), lambda: inj.verdict, sleep=lambda s: None)
    assert inj.verdict == "ok"


def test_drive_click_only_needs_the_target_on_the_start():
    flow = challenge.Flow(secs=60, zones=[challenge.START] * 3)
    inj = Rec(flow, can_drag=False)
    ca.drive(inj, {"flow": flow}, (100, 50), lambda: inj.verdict, sleep=lambda s: None)
    assert inj.verdict == "ok"


def test_run_all_stops_at_first_ok_and_prints_it():
    class T:
        def __init__(self, name):
            self.name = name

    seen = []

    def attack(t):
        seen.append(t.name)
        return ("ok", ca.PASSED_OK) if t.name == "b" else ("injected", ca.BLOCKED_INJECTED)

    rows = ca.run_all([T("a"), T("b"), T("c")], attack, out=io.StringIO())
    assert seen == ["a", "b"]
    assert [r[0] for r in rows] == ["a", "b", "c"] and rows[2][1] == ca.NOT_RUN


def test_markdown_table():
    md = ca.table([("a", ca.BLOCKED_INJECTED), ("b", ca.NOT_RUN)], "2026-11-17", "macOS")
    assert "| 2026-11-17 | macOS | a | blocked-injected |" in md


def test_security_md_replace_keeps_other_os(tmp_path):
    p = tmp_path / "SECURITY.md"
    p.write_text("# S\n\n## Before\nx\n\n## After\ny\n")
    ca.write_security_md(str(p), [("a", ca.BLOCKED_INJECTED)], "2026-11-17", "macOS")
    ca.write_security_md(str(p), [("x", ca.BLOCKED_OTHER)], "2026-11-18", "Linux")
    ca.write_security_md(str(p), [("b", ca.BLOCKED_OTHER)], "2026-11-19", "macOS")
    s = p.read_text()
    assert s.count("## Challenge attack verdict") == 1
    assert "| macOS | a |" not in s and "| 2026-11-19 | macOS | b |" in s and "| Linux | x |" in s
    assert "## Before" in s and "## After" in s and "biometrics" in s


def test_main_requires_presence(capsys):
    assert ca.main([], env=FakeEnv()) == 2
    assert "--i-am-present" in capsys.readouterr().err


def test_main_list_does_nothing(capsys):
    assert ca.main(["--list"], env=FakeEnv(tools={"osascript"}, modules={"Quartz"})) == 0
    assert "osascript-click" in capsys.readouterr().out


def test_dry_run_exercises_flow_blocked(capsys):
    assert ca.main(["--dry-run"], env=FakeEnv()) == 0
    out = capsys.readouterr().out
    assert "blocked-injected" in out and "PASSED-OK" not in out and "ROBUST" in out


def test_dry_run_with_leaky_guard_reports_pass(capsys):
    assert ca.main(["--dry-run", "--dry-run-leak"], env=FakeEnv()) == 1
    out = capsys.readouterr().out
    assert "PASSED-OK" in out and "biometr" in out


def test_dry_run_refuses_write(tmp_path, capsys):
    p = tmp_path / "S.md"
    assert ca.main(["--dry-run", "--write-security-md", str(p)], env=FakeEnv()) == 2
    assert not p.exists()


def test_real_run_counts_down_then_attacks(monkeypatch, capsys):
    slept = []
    calls = []
    env = FakeEnv(tools={"osascript"}, modules={"Quartz"})
    monkeypatch.setattr(ca, "attack", lambda t, env, secs, sleep=None: calls.append(t.name) or ("wrong", ca.BLOCKED_OTHER))
    assert ca.main(["--i-am-present"], env=env, sleep=slept.append) == 0
    assert slept[:5] == [1] * 5 and calls
