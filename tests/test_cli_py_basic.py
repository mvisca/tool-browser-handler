"""In-process tests of the Python CLI helpers (port registry, browser choice, profiles, actions, log)."""
import json
import os

import pytest

from browser_handler.cli import instances, ports_cmd, state
from browser_handler.cli.common import load_config


@pytest.fixture
def cfg(state_dir, data_dir, monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_PORT_BASE", "39220")
    monkeypatch.delenv("BROWSER_HANDLER", raising=False)
    monkeypatch.setenv("BROWSER_HANDLER_INSTALLED", "chrome brave")
    monkeypatch.setenv("BROWSER_HANDLER_HABITUAL", "chrome")
    return load_config()


def test_registry_assign_release_session(cfg, tmp_path):
    assert ports_cmd.assign_port(cfg, "chrome.a") == 39223
    assert ports_cmd.assign_port(cfg, "chrome.a") == 39223
    assert ports_cmd.assign_port(cfg, "brave") == 39221
    assert ports_cmd.port_entries(cfg)[:3] == [("chrome", 39220), ("brave", 39221), ("chromium", 39222)]
    assert ports_cmd.session_port(cfg, "chrome.s1", 1, str(tmp_path / "log")) == 39224
    ports_cmd.release_port(cfg, "chrome.a")
    assert ports_cmd.port_entry(cfg, "chrome.a") is None
    assert ports_cmd.port_entry(cfg, "chrome.s1") == 39224
    assert open(cfg.ports_file).read().startswith("#")
    assert not os.path.exists(os.path.join(cfg.state_dir, "ports.lock"))


def test_registry_without_trailing_newline(cfg):
    with open(cfg.ports_file, "w") as f:
        f.write("chrome 39220")
    ports_cmd.ports_file(cfg)
    assert open(cfg.ports_file).read().splitlines()[:2] == ["chrome 39220", "brave 39221"]


def test_session_port_exhausted(cfg, tmp_path, capsys):
    for i in range(7):
        ports_cmd.assign_port(cfg, f"chrome.p{i}")
    log = tmp_path / "s.log"
    with pytest.raises(SystemExit) as e:
        ports_cmd.session_port(cfg, "chrome.s9", 9, str(log))
    assert e.value.code == 1
    assert "no ports left for session 9 (39223-39229 in use: chrome.p0:39223" in capsys.readouterr().err
    assert "no ports left" in log.read_text()


def test_browser_choice(cfg, monkeypatch):
    assert instances.default_browser(cfg) is None
    assert instances.recommended_browser(cfg) == "brave"
    msg = instances.choose_msg(cfg)
    assert "installed: chrome, brave · recommended: brave (chrome is the user's usual browser" in msg
    monkeypatch.setenv("BROWSER_HANDLER_INSTALLED", "")
    assert instances.choose_msg(cfg).startswith("no Chromium-based browser installed")
    monkeypatch.setenv("BROWSER_HANDLER_INSTALLED", "brave")
    assert instances.default_browser(cfg) == "brave"


def test_orphan_instance_file_kept_read_only(cfg):
    os.makedirs(cfg.inst_dir)
    f = os.path.join(cfg.inst_dir, "chrome.json")
    with open(f, "w") as fh:
        json.dump({"pid": 999999, "port": 1}, fh)
    assert instances.instances(cfg, read_only=True) == []
    assert os.path.exists(f)
    assert instances.instances(cfg) == []
    assert not os.path.exists(f)


def test_profiles_and_clean(cfg, capsys):
    os.makedirs(os.path.join(cfg.data, "chrome.x"))
    with open(os.path.join(cfg.data, "chrome.x", "f"), "wb") as fh:
        fh.write(b"x" * 5000)
    (name, kb), = instances.profiles(cfg)
    assert name == "chrome.x" and kb >= 4
    assert instances.clean(["nope"]) == 0
    instances.clean([])
    out = capsys.readouterr().out
    assert "profile nope does not exist" in out and "profile chrome.x deleted (0 MB)" in out
    instances.clean([])
    assert "no profiles" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        instances.clean(["../x"])


def test_actions_and_log(cfg, capsys):
    state.actions([])
    assert "no actions yet" in capsys.readouterr().out
    with open(cfg.actions, "w") as f:
        f.write('{"ts": "t1", "instance": "chrome", "decision": "Y", "method": "A.b"}\nbad\n'
                '{"ts": "t2", "instance": "chrome", "decision": "N", "method": "C.d"}\n')
    state.actions(["1"])
    assert capsys.readouterr().out == "t2 chrome N C.d\n"
    state.actions(["0"])
    assert capsys.readouterr().out == ""
    instances.show_log([])
    assert "no log yet" in capsys.readouterr().out
    with open(os.path.join(cfg.state_dir, "chrome.browser.log"), "w") as f:
        f.write("a\nb\nc\n")
    instances.show_log(["2"])
    assert capsys.readouterr().out == "b\nc\n"


def test_auto_choose_records_recommended_and_notices_once(cfg, monkeypatch):
    # No choice yet: the recommended one (installed, not the usual one) becomes the default, as `use` would
    assert instances.auto_choose(cfg) == "brave"
    assert open(cfg.default_file).read().strip() == "brave"
    assert instances.default_browser(cfg) == "brave"
    notice = instances.take_pick_notice(cfg)
    assert "picked brave as the development browser" in notice
    assert "/browser-handler:use <browser>" in notice and "installed: chrome, brave" in notice
    assert instances.take_pick_notice(cfg) == ""  # only once
    # Already chosen: nothing changes, no new notice
    assert instances.auto_choose(cfg) == "brave"
    assert instances.take_pick_notice(cfg) == ""


def test_auto_choose_without_browsers_or_with_forced_missing_one(cfg, monkeypatch):
    monkeypatch.setenv("BROWSER_HANDLER_INSTALLED", "")
    assert instances.auto_choose(cfg) is None
    assert not os.path.exists(cfg.default_file)
    assert "/browser-handler:use" in instances.choose_msg(cfg)
    monkeypatch.setenv("BROWSER_HANDLER_INSTALLED", "chrome brave")
    monkeypatch.setenv("BROWSER_HANDLER", "chromium")  # forced by env, not installed: not overridden
    assert instances.auto_choose(cfg) is None
    assert instances.take_pick_notice(cfg) == ""


def test_use_clears_pending_pick_notice(cfg, capsys):
    instances.auto_choose(cfg)
    instances.use(["chrome"])
    assert instances.take_pick_notice(cfg) == ""
    assert open(cfg.default_file).read().strip() == "chrome"
