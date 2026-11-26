"""doctor --fix: each repair in isolation on a fake state, idempotency and refusal cases. Never touches the
real state, links, settings or icon (Host with a temp home and fake launchctl/spawn)."""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from browser_handler.cli import doctor, repair
from browser_handler.cli import instances as inst
from browser_handler.cli import ports_cmd
from browser_handler.cli import setup as setup_mod
from browser_handler.cli.common import load_config
from browser_handler.osl import ports as osl_ports


@pytest.fixture
def env(state_dir, data_dir, tmp_path, monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_PORT_BASE", "39320")
    monkeypatch.setenv("BROWSER_HANDLER", "chromium")
    monkeypatch.setenv("BROWSER_HANDLER_INSTALLED", "chromium")
    monkeypatch.setenv("BROWSER_HANDLER_NO_PROC_SCAN", "1")
    monkeypatch.setenv("BROWSER_HANDLER_CLAUDE_SESSIONS", str(tmp_path / "cs"))
    monkeypatch.setenv("BROWSER_HANDLER_CLAUDE_SETTINGS", str(tmp_path / "settings.json"))
    monkeypatch.setenv("BROWSER_HANDLER_CLAUDE_JSON", str(tmp_path / "claude.json"))
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", "")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setattr(osl_ports, "debug_pids", lambda source=None: [])
    return load_config()


@pytest.fixture
def host(tmp_path):
    calls = {"run": [], "spawn": [], "kill": []}
    h = setup_mod.Host(platform="darwin", home=str(tmp_path / "home"), env={}, repo=str(tmp_path / "repo"),
                       run=lambda argv: calls["run"].append(argv) or 0,
                       spawn=lambda argv: calls["spawn"].append(argv),
                       kill=lambda pid: calls["kill"].append(pid), source=FakeSource([]),
                       sleep=lambda s: None)
    h.calls = calls
    (tmp_path / "repo" / "bin").mkdir(parents=True)
    (tmp_path / "repo" / "bin" / "browser-handler").write_text("#!/bin/sh\n")
    (tmp_path / "repo" / "skills" / "browser-handler").mkdir(parents=True)
    return h


class FakeSource:
    def __init__(self, procs):
        self.procs = procs  # [(pid, argv)]

    def pids(self):
        return [p for p, _ in self.procs]

    def cmdline(self, pid):
        return next((a for p, a in self.procs if p == pid), [])


def dead_pid():
    p = subprocess.Popen([sys.executable, "-c", "pass"])
    p.wait()
    return p.pid


def make_session_instance(cfg, name, port=None):
    os.makedirs(os.path.join(cfg.data, name))
    os.makedirs(os.path.dirname(cfg.ports_file), exist_ok=True)
    ports_cmd.ports_file(cfg)
    ports_cmd.append_port(cfg, name, port or 39325)


def test_orphan_dead_owner_closed(env):
    n = f"chromium.s{dead_pid()}"
    make_session_instance(env, n)
    res = repair.repair_orphans(env)
    assert [s for s, _ in res] == [repair.FIXED]
    assert not os.path.exists(os.path.join(env.data, n))
    assert ports_cmd.port_entry(env, n) is None
    assert repair.repair_orphans(env) == []  # idempotent


def test_orphan_owner_not_a_session(env):
    n = f"chromium.s{os.getpid()}"  # alive, but not a Claude Code session
    make_session_instance(env, n)
    assert [s for s, _ in repair.repair_orphans(env)] == [repair.FIXED]
    assert not os.path.exists(os.path.join(env.data, n))


def test_orphan_live_session_untouched(env, monkeypatch):
    n = f"chromium.s{os.getpid()}"
    monkeypatch.setenv("BROWSER_HANDLER_TEST_AGENT", str(os.getpid()))
    make_session_instance(env, n)
    assert repair.repair_orphans(env) == []
    assert os.path.isdir(os.path.join(env.data, n))


def test_orphan_named_profile_never_touched(env):
    os.makedirs(os.path.join(env.data, "chromium.work"))
    os.makedirs(os.path.join(env.data, "chromium"))
    assert repair.repair_orphans(env) == []
    assert os.path.isdir(os.path.join(env.data, "chromium.work"))
    assert os.path.isdir(os.path.join(env.data, "chromium"))


def test_orphan_refused_when_paused(env):
    n = f"chromium.s{dead_pid()}"
    make_session_instance(env, n)
    open(env.paused, "w").close()
    res = repair.repair_orphans(env)
    assert [s for s, _ in res] == [repair.SKIPPED] and "paused" in res[0][1]
    assert os.path.isdir(os.path.join(env.data, n))
    assert os.path.exists(env.paused)  # never resumed


def test_orphan_refused_with_pending_approvals(env, monkeypatch):
    n = f"chromium.s{dead_pid()}"
    make_session_instance(env, n, 39326)
    monkeypatch.setattr(inst, "instances", lambda cfg, read_only=False: [(n, 39326, 1, None)])
    monkeypatch.setattr(repair, "http_json", lambda port, path, timeout=2: {"pending": [{"method": "Page.navigate"}]})
    res = repair.repair_orphans(env)
    assert [s for s, _ in res] == [repair.SKIPPED] and "pending" in res[0][1]
    assert os.path.isdir(os.path.join(env.data, n))


def test_orphan_only_instance(env):
    a, b = f"chromium.s{dead_pid()}", f"chromium.s{dead_pid() + 100000}"
    make_session_instance(env, a, 39325)
    make_session_instance(env, b, 39326)
    assert [s for s, _ in repair.repair_orphans(env, only=a)] == [repair.FIXED]
    assert os.path.isdir(os.path.join(env.data, b))


def test_stale_logs(env):
    os.makedirs(env.state_dir, exist_ok=True)
    old = os.path.join(env.state_dir, "chromium.s1.proxy.log")
    fresh = os.path.join(env.state_dir, "chromium.s2.proxy.log")
    for p in (old, fresh):
        open(p, "w").close()
    t = time.time() - 10 * 86400
    os.utime(old, (t, t))
    assert repair.repair_logs(env)[0] == repair.FIXED
    assert not os.path.exists(old) and os.path.exists(fresh)
    assert repair.repair_logs(env) is None


def test_cli_link_recreated_only_when_missing_or_dangling(env, host):
    assert repair.repair_cli_link(host)[0] == repair.FIXED
    assert os.path.realpath(host.link) == os.path.realpath(host.j(host.repo, "bin", "browser-handler"))
    assert repair.repair_cli_link(host) is None
    os.remove(host.link)
    os.symlink("/nonexistent/target", host.link)
    assert repair.repair_cli_link(host)[0] == repair.FIXED
    assert os.path.exists(host.link)


def test_skill_link(env, host):
    assert repair.repair_skill_link(host)[0] == repair.FIXED
    assert os.path.exists(host.skill_link)
    assert repair.repair_skill_link(host) is None
    os.remove(host.skill_link)
    os.makedirs(host.skill_link)  # the user's own copy: left alone
    assert repair.repair_skill_link(host) is None
    assert not os.path.islink(host.skill_link)


def test_icon_repair_installs_a_missing_launch_agent_then_starts_it(env, host):
    # doctor --fix after an uninstall: the launch agent is gone, so kickstart alone fails (no such service)
    assert repair.repair_icon(host) == (repair.FIXED, "installed the icon autostart and started the icon")
    agents = os.path.join(host.home, "Library", "LaunchAgents", "io.github.mvisca.browser-handler-menubar.plist")
    assert os.path.exists(agents)
    host.calls["run"].clear()
    assert repair.repair_icon(host) == (repair.FIXED, "started the icon")
    assert ["launchctl", "kickstart", "-k"] not in [a[:3] for a in host.calls["run"]]
    host.run = lambda argv: 1
    assert repair.repair_icon(host)[0] == repair.FAILED


def test_icon_repair_linux(env, host):
    host.plat = "linux"
    host.env = {"DISPLAY": ":1", "BROWSER_HANDLER_AUTOSTART_DIR": os.path.join(host.home, "auto")}
    assert repair.repair_icon(host)[0] == repair.FIXED
    assert len(host.calls["spawn"]) == 1
    host.source = FakeSource([(5, host.tray_argv())])
    assert repair.repair_icon(host) is None  # already running: never a second icon
    host.source = FakeSource([])
    host.env = {"BROWSER_HANDLER_AUTOSTART_DIR": host.env["BROWSER_HANDLER_AUTOSTART_DIR"]}
    assert repair.repair_icon(host)[0] == repair.SKIPPED


def test_plugin_mode_never_creates_manual_links(env, host, tmp_path):
    plugins = tmp_path / "installed_plugins.json"
    plugins.write_text(json.dumps({"plugins": {"browser-handler@m": [{}]}}))
    host.env = {"BROWSER_HANDLER_CLAUDE_PLUGINS": str(plugins)}
    assert repair.repair_cli_link(host) is None and repair.repair_skill_link(host) is None
    assert not os.path.lexists(host.link) and not os.path.lexists(host.skill_link)


def test_settings_hooks(env, host, tmp_path):
    path = Path(host.settings)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"theme": "dark", "hooks": {"Stop": [{"hooks": []}]}}))
    assert repair.repair_settings(host)[0] == repair.FIXED
    d = json.loads(path.read_text())
    assert d["theme"] == "dark" and "SessionStart" in d["hooks"] and "Stop" in d["hooks"]
    assert repair.repair_settings(host) is None
    path.write_text("{not json")
    assert repair.repair_settings(host)[0] == repair.FAILED


def test_settings_hooks_skipped_when_plugin_installed(env, host, tmp_path):
    path = Path(host.settings)
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"theme": "dark"}))
    plugins = tmp_path / "installed_plugins.json"
    plugins.write_text(json.dumps({"plugins": {"browser-handler@m": [{}]}}))
    host.env = {"BROWSER_HANDLER_CLAUDE_PLUGINS": str(plugins)}
    assert repair.repair_settings(host) is None
    assert json.loads(path.read_text()) == {"theme": "dark"}


def doctor_env(env, host, monkeypatch, icon_fail):
    monkeypatch.setattr(setup_mod, "Host", lambda: host)

    def icon(rep, **k):
        if icon_fail:
            rep.fail("icon stopped", key="icon")
        else:
            rep.ok("icon running")
    monkeypatch.setattr(doctor, "check_icon", icon)


def test_doctor_fix_flow_and_idempotency(env, host, monkeypatch, capsys):
    doctor_env(env, host, monkeypatch, icon_fail=True)
    n = f"chromium.s{dead_pid()}"
    make_session_instance(env, n)
    monkeypatch.setenv("BROWSER_HANDLER_BIN", sys.executable)
    monkeypatch.setattr(doctor.shutil, "which", lambda c: "/bin/" + c)
    rc = doctor.doctor(["--fix"])
    out = capsys.readouterr().out
    assert "FIXED " in out and "closed orphan instance" in out
    assert "recreated CLI link" in out and "the icon" in out
    assert not os.path.exists(os.path.join(env.data, n))
    assert rc == 1  # the proxy is still down: --fix never starts one
    doctor_env(env, host, monkeypatch, icon_fail=False)
    doctor.doctor(["--fix"])
    out = capsys.readouterr().out
    assert "FIXED " not in out and "nothing to repair" in out


def test_doctor_fix_instance_only_repairs_that_instance(env, host, monkeypatch, capsys):
    doctor_env(env, host, monkeypatch, icon_fail=True)
    a, b = f"chromium.s{dead_pid()}", f"chromium.s{dead_pid() + 100000}"
    make_session_instance(env, a, 39325)
    make_session_instance(env, b, 39326)
    doctor.doctor(["--fix", "--instance", a])
    out = capsys.readouterr().out
    assert os.path.isdir(os.path.join(env.data, b)) and not os.path.exists(os.path.join(env.data, a))
    assert "recreated CLI link" not in out and "the icon" not in out
    assert host.calls["run"] == [] and not os.path.lexists(host.link)


def test_doctor_without_fix_is_read_only(env, host, monkeypatch, capsys):
    doctor_env(env, host, monkeypatch, icon_fail=True)
    n = f"chromium.s{dead_pid()}"
    make_session_instance(env, n)
    doctor.doctor([])
    assert os.path.isdir(os.path.join(env.data, n)) and host.calls["run"] == []
