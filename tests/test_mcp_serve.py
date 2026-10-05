import json
import time

import pytest

from conftest import REPO
from test_cli import Env

CLI = REPO / "bin" / "browser-handler"


class McpEnv(Env):
    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        # npx falso: registra argv y sale 0 sin escribir nada en stdout
        self.npx_log = tmp_path / "npx.log"
        npx = tmp_path / "bin" / "npx"
        npx.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$FAKE_NPX_LOG"\nexit 0\n')
        npx.chmod(0o755)
        self.env["FAKE_NPX_LOG"] = str(self.npx_log)

    def npx_calls(self):
        return self.npx_log.read_text().splitlines() if self.npx_log.exists() else []

    def wait_instance(self, name, timeout=15):
        end = time.time() + timeout
        while time.time() < end:
            if name in self.instances():
                self.note_pids()
                return self.instances()[name]
            time.sleep(0.1)
        return None

    def cleanup(self):
        # El arranque en segundo plano puede seguir en curso: esperar a que deje la instancia
        # (o a que muera) antes de pararla
        log_files = list(self.state.glob("*.mcp-serve.log"))
        if log_files:
            end = time.time() + 15
            while time.time() < end and not self.instances():
                if any("no arrancó" in f.read_text() or "ocupado" in f.read_text() for f in log_files):
                    break
                time.sleep(0.1)
            time.sleep(0.5)
        self.note_pids()
        super().cleanup()


@pytest.fixture
def cli(tmp_path):
    e = McpEnv(tmp_path)
    yield e
    e.cleanup()


def url(port):
    return f"-y chrome-devtools-mcp@latest --browserUrl http://127.0.0.1:{port}"


def test_arranca_en_segundo_plano_y_exec_npx(cli):
    r = cli.run("mcp-serve")
    assert r.returncode == 0, r.stderr
    assert r.stdout == ""
    assert cli.npx_calls() == [url(cli.base)]
    inst = cli.wait_instance("chrome")
    assert inst is not None and inst["port"] == cli.base
    assert (cli.state / "chrome.mcp-serve.log").exists()


def test_instancia_con_perfil(cli):
    cli.run("ports", "add", "chrome.admin", str(cli.base + 4), check=True)
    r = cli.run("mcp-serve", "--instance", "chrome.admin")
    assert r.returncode == 0, r.stderr
    assert r.stdout == ""
    assert cli.npx_calls() == [url(cli.base + 4)]
    inst = cli.wait_instance("chrome.admin")
    assert inst is not None and inst["port"] == cli.base + 4
    assert inst["profile_dir"] == str(cli.data / "chrome.admin")


def test_ya_corriendo_no_arranca_otra(cli):
    cli.run("start", check=True)
    pid = cli.instances()["chrome"]["pid"]
    r = cli.run("mcp-serve")
    assert r.returncode == 0, r.stderr
    assert r.stdout == ""
    assert cli.npx_calls() == [url(cli.base)]
    assert not (cli.state / "chrome.mcp-serve.log").exists()
    time.sleep(0.5)
    assert cli.instances()["chrome"]["pid"] == pid


def test_instancia_sin_registro(cli):
    r = cli.run("mcp-serve", "--instance", "chrome.nada")
    assert r.returncode != 0
    assert r.stdout == ""
    assert "chrome.nada" in r.stderr
    assert cli.npx_calls() == []
    assert cli.instances() == {}
    assert not (cli.state / "chrome.nada.mcp-serve.log").exists()


def test_instancia_invalida(cli):
    r = cli.run("mcp-serve", "--instance", "firefox")
    assert r.returncode != 0 and r.stdout == ""
    assert cli.npx_calls() == []


def test_sin_npx(cli):
    (cli.home.parent / "bin" / "npx").unlink()
    r = cli.run("mcp-serve")
    assert r.returncode != 0
    assert r.stdout == ""
    assert "npx" in r.stderr
    assert cli.instances() == {}


def mcp_add(cli, server):
    prefix = f"mcp add-json -s local {server} "
    add = [l for l in cli.claude_log.read_text().splitlines() if l.startswith("mcp add-json")]
    assert len(add) == 1 and add[0].startswith(prefix)
    return json.loads(add[0][len(prefix):])


def test_mcp_on_registra_mcp_serve(cli):
    cli.run("mcp", "on", str(cli.project), check=True)
    cfg = mcp_add(cli, "browser-handler")
    assert cfg["command"] == str(CLI)
    assert cfg["args"] == ["mcp-serve"]


def test_mcp_on_instancia_registra_mcp_serve(cli):
    cli.run("ports", "add", "chrome.x", str(cli.base + 3), check=True)
    cli.run("mcp", "on", str(cli.project), "--instance", "chrome.x", check=True)
    cfg = mcp_add(cli, "browser-handler-chrome-x")
    assert cfg["command"] == str(CLI)
    assert cfg["args"] == ["mcp-serve", "--instance", "chrome.x"]
    assert cli.instances() == {}


def test_plantilla():
    s = json.loads((REPO / "mcp" / "browser-handler.mcp.json").read_text())["mcpServers"]["browser-handler"]
    assert s == {"command": "browser-handler", "args": ["mcp-serve"]}


def test_ayuda_menciona_mcp_serve(cli):
    assert "mcp-serve" in cli.run("--help", check=True).stdout
