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


def test_instalacion_relanza_el_icono(tmp_path, home, settings):
    # Instalación completa con HOME falso y launchctl/uv/uname falsos en el PATH: nada toca el sistema real.
    fake = tmp_path / "fakebin"
    fake.mkdir()
    log = tmp_path / "launchctl.log"
    for name, body in (
        ("launchctl", f'printf "%s\\n" "$*" >> "{log}"\nexit 0'),
        ("uv", "exit 0"),
        ("uname", "echo Darwin"),
    ):
        p = fake / name
        p.write_text(f"#!/bin/bash\n{body}\n")
        p.chmod(0o755)
    env = dict(os.environ, HOME=str(home), BROWSER_HANDLER_CLAUDE_SETTINGS=str(settings),
               PATH=f"{fake}:{os.environ['PATH']}")
    subprocess.run([str(REPO / "install.sh")], env=env, check=True, capture_output=True)
    calls = log.read_text().splitlines()
    target = f"gui/{os.getuid()}/io.github.mvisca.browser-handler-menubar"
    assert f"kickstart -k {target}" in calls
    # El kickstart va después de cargar el LaunchAgent.
    boot = next(i for i, c in enumerate(calls) if c.startswith("bootstrap "))
    assert calls.index(f"kickstart -k {target}") > boot
