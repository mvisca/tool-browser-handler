import json
import os
import subprocess

import pytest

from conftest import REPO

ALLOW = [f"Bash(browser-handler {c}*)" for c in
         ("start", "stop", "status", "list", "sessions", "log", "actions", "pause")]
ASK = [f"Bash(browser-handler {c}*)" for c in ("resume", "whitelist", "clean", "mcp", "ports")]
GH_ASK = "Bash(gh pr merge*)"


@pytest.fixture
def home(tmp_path):
    h = tmp_path / "home"
    h.mkdir()
    return h


@pytest.fixture
def settings(tmp_path, home):
    # Ejemplo con un hook ajeno y un ask de gh; se escribe tal como lo dejaría el instalador.
    p = tmp_path / "settings.json"
    d = {
        "model": "opus",
        "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "say listo"}]}]},
        "permissions": {"ask": [GH_ASK]},
    }
    p.write_text(json.dumps(d, indent=2) + "\n")
    return p


def run(mode, settings, home):
    env = dict(os.environ, HOME=str(home), BROWSER_HANDLER_CLAUDE_SETTINGS=str(settings))
    subprocess.run([str(REPO / "install.sh"), "--settings-only", mode], env=env, check=True)
    return json.loads(settings.read_text())


def hook_cmds(d, event):
    return [h["command"] for g in d.get("hooks", {}).get(event, []) for h in g["hooks"]]


def test_add_migra_browser_dev(settings, home):
    d = json.loads(settings.read_text())
    old = str(home / ".local/bin/browser-dev")
    for event, arg in (("SessionStart", "session-start"), ("SessionEnd", "session-end")):
        d["hooks"][event] = [{"hooks": [{"type": "command", "command": f"{old} {arg}"}]}]
    d["permissions"]["allow"] = ["Bash(browser-dev *)", "Bash(browser-handler *)"]
    settings.write_text(json.dumps(d, indent=2) + "\n")

    d = run("add", settings, home)
    link = str(home / ".local/bin/browser-handler")
    assert hook_cmds(d, "SessionStart") == [f"{link} session-start"]
    assert hook_cmds(d, "SessionEnd") == [f"{link} session-end"]
    assert "Bash(browser-dev *)" not in d["permissions"]["allow"]
    assert "Bash(browser-handler *)" not in d["permissions"]["allow"]


def test_add_idempotente(settings, home):
    run("add", settings, home)
    d = run("add", settings, home)
    link = str(home / ".local/bin/browser-handler")
    assert hook_cmds(d, "SessionStart") == [f"{link} session-start"]
    assert hook_cmds(d, "SessionEnd") == [f"{link} session-end"]
    assert hook_cmds(d, "Stop") == ["say listo"]
    assert d["permissions"]["allow"] == ALLOW
    assert d["permissions"]["ask"] == [GH_ASK] + ASK
    assert "Bash(browser-handler *)" not in d["permissions"]["allow"]


def test_remove_restaura(settings, home):
    original = settings.read_text()
    run("add", settings, home)
    run("add", settings, home)
    run("remove", settings, home)
    assert settings.read_text() == original
