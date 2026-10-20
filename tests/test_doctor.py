import asyncio
import json
import os
import subprocess

import aiohttp
import pytest

from conftest import REPO
from test_cli import Env, wait_for

CLI = REPO / "bin" / "browser-handler"
LABEL = "io.github.mvisca.browser-handler-menubar"


class DoctorEnv(Env):
    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.bindir = tmp_path / "bin"
        self.launchctl_log = tmp_path / "launchctl.log"
        self.env["FAKE_LAUNCHCTL_LOG"] = str(self.launchctl_log)
        self.fake("launchctl", 'echo "$*" >> "$FAKE_LAUNCHCTL_LOG"\n'
                  'printf \'{\\n\\t"PID" = 4242;\\n\\t"Label" = "%s";\\n};\\n\' "$2"\nexit 0\n')
        # ~/.claude.json falso con el servidor registrado en el proyecto (scope local)
        self.claude_json = tmp_path / "claude.json"
        self.env["BROWSER_HANDLER_CLAUDE_JSON"] = str(self.claude_json)
        self.register({"browser-handler": {"command": str(CLI), "args": ["mcp-serve"]}})

    def register(self, servers):
        self.claude_json.write_text(json.dumps(
            {"projects": {str(self.project): {"mcpServers": servers}, "/otro": {"mcpServers": {}}}}))

    def fake(self, name, body):
        f = self.bindir / name
        f.write_text("#!/bin/bash\n" + body)
        f.chmod(0o755)

    def doctor(self, *args, env=None):
        r = subprocess.run([str(CLI), "doctor", *args], env=dict(self.env, **(env or {})),
                           capture_output=True, text=True, timeout=60, cwd=str(self.project))
        self.note_pids()
        return r


@pytest.fixture
def cli(tmp_path):
    e = DoctorEnv(tmp_path)
    yield e
    e.cleanup()


def lines(r, kind):
    return [l for l in r.stdout.splitlines() if l.startswith(kind)]


def test_todo_ok(cli):
    cli.run("start", check=True)
    r = cli.doctor()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "chrome" in r.stdout.splitlines()[0]
    assert lines(r, "FALLA") == []
    oks = "\n".join(lines(r, "OK"))
    for que in ("navegador", "npx", "proxy", "/json/version", "pausa", "pendientes", "MCP", "icono"):
        assert que in oks, (que, r.stdout)
    # Sin `claude mcp …`: podría lanzar mcp-serve
    assert not cli.claude_log.exists()
    assert f"list {LABEL}" in cli.launchctl_log.read_text()


def test_proxy_caido_falla_con_accion(cli):
    r = cli.doctor()
    assert r.returncode == 1
    falla = lines(r, "FALLA")
    assert any("proxy" in l and "→" in l and "browser-handler start chrome" in l for l in falla), r.stdout
    # Solo lectura: no deja nada en el estado
    assert list(cli.state.iterdir()) == []


def test_instancia_explicita(cli):
    cli.run("start", "--profile", "admin", check=True)
    r = cli.doctor("--instance", "chrome.admin")
    assert r.returncode == 0, r.stdout
    assert "chrome.admin" in r.stdout.splitlines()[0]
    r = cli.doctor("--instance", "chrome.otro")
    assert r.returncode == 1
    assert any("browser-handler start chrome --profile otro" in l for l in lines(r, "FALLA")), r.stdout
    assert cli.doctor("--instance", "Mal/nombre").returncode != 0


def test_instancia_de_la_sesion(cli):
    # El que invoca (pytest) cuenta como agente: elige <navegador>.s<pid> si está en marcha
    me = os.getpid()
    cli.run("start", "--profile", f"s{me}", check=True)
    r = cli.doctor(env={"BROWSER_HANDLER_TEST_AGENT": str(me)})
    assert r.returncode == 0, r.stdout
    assert f"chrome.s{me}" in r.stdout.splitlines()[0]


def test_pausa_falla(cli):
    cli.run("start", check=True)
    cli.run("pause", check=True)
    r = cli.doctor()
    assert r.returncode == 1
    assert any("pausa" in l and "browser-handler resume" in l for l in lines(r, "FALLA")), r.stdout


def test_pendiente_muestra_el_metodo(cli):
    cli.env["FAKE_ANSWER"] = "hang"
    cli.run("start", check=True)
    info = cli.instances()["chrome"]

    async def main():
        url = f"ws://127.0.0.1:{info['port']}/devtools/browser/{info['token']}"
        async with aiohttp.ClientSession() as s:
            async with s.ws_connect(url) as ws:
                await ws.send_str(json.dumps({"id": 1, "method": "Page.navigate", "params": {}}))
                assert await asyncio.to_thread(
                    wait_for, lambda: "requested" in (cli.state / "actions.jsonl").read_text()
                    if (cli.state / "actions.jsonl").exists() else False, 10)
                return await asyncio.to_thread(cli.doctor)

    r = asyncio.run(main())
    assert r.returncode == 1
    falla = lines(r, "FALLA")
    assert any("Page.navigate" in l and "responder el diálogo de aprobación" in l for l in falla), r.stdout


def test_requested_sin_decision_en_el_log(cli):
    cli.run("start", check=True)
    log = cli.state / "actions.jsonl"
    e = {"ts": "2026-10-20T10:00:00+02:00", "instance": "chrome", "client": 1, "method": "Input.dispatchKeyEvent",
         "params": "", "ms": 0}
    log.write_text("\n".join(json.dumps(dict(e, decision=d, method=m)) for d, m in [
        ("requested", "Page.navigate"), ("Y", "Page.navigate"),
        ("requested", "Input.dispatchKeyEvent"),
    ]) + "\n" + json.dumps(dict(e, instance="chrome.otra", decision="requested", method="Runtime.evaluate")) + "\n")
    r = cli.doctor()
    out = r.stdout
    assert "Input.dispatchKeyEvent" in out
    assert "Runtime.evaluate" not in out
    assert "Page.navigate" not in out


def test_mcp_registro_leido_de_los_ficheros(cli):
    cli.run("start", check=True)
    cli.register({"otro": {}})
    r = cli.doctor()
    assert r.returncode == 1
    assert any("MCP" in l and "browser-handler mcp on" in l for l in lines(r, "FALLA")), r.stdout
    # Servidor con instancia explícita en .mcp.json del proyecto: OK con su nombre
    (cli.project / ".mcp.json").write_text(json.dumps({"mcpServers": {"browser-handler-chrome-admin": {}}}))
    r = cli.doctor()
    assert r.returncode == 0, r.stdout
    assert any("MCP browser-handler-chrome-admin" in l for l in lines(r, "OK")), r.stdout
    (cli.project / ".mcp.json").unlink()
    # ~/.claude.json ausente o ilegible: AVISO, no FALLA
    cli.claude_json.unlink()
    r = cli.doctor()
    assert r.returncode == 0, r.stdout
    assert any("claude.json" in l for l in lines(r, "AVISO")), r.stdout
    cli.claude_json.write_text("{no es json")
    r = cli.doctor()
    assert r.returncode == 0, r.stdout
    assert any("claude.json" in l for l in lines(r, "AVISO")), r.stdout
    assert not cli.claude_log.exists()


def test_icono_caido(cli):
    cli.run("start", check=True)
    cli.fake("launchctl", "exit 113\n")
    r = cli.doctor()
    assert r.returncode == 1
    assert any("icono" in l and "kickstart" in l for l in lines(r, "FALLA")), r.stdout
