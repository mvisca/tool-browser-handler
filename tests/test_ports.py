import json
import os
import shutil
import socket

import pytest

from test_cli import Env


@pytest.fixture
def cli(tmp_path):
    e = Env(tmp_path)
    yield e
    e.cleanup()


def registry(cli):
    out = {}
    for line in (cli.state / "ports").read_text().splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            name, port = line.split()
            out[name] = int(port)
    return out


def test_registro_inicial(cli):
    out = cli.run("ports", check=True).stdout
    b = cli.base
    assert registry(cli) == {"chrome": b, "brave": b + 1, "chromium": b + 2}
    assert f"chrome {b}" in out and f"brave {b + 1}" in out and f"chromium {b + 2}" in out
    assert cli.run("ports", "list", check=True).stdout == out


def test_orden_de_llegada_no_importa(cli):
    cli.run("start", "--profile", "admin", check=True)
    cli.run("start", check=True)
    inst = cli.instances()
    assert inst["chrome"]["port"] == cli.base
    assert inst["chrome.admin"]["port"] == cli.base + 3
    out = cli.run("ports", check=True).stdout.splitlines()
    assert f"chrome {cli.base} en marcha" in out
    assert f"chrome.admin {cli.base + 3} en marcha" in out
    assert f"brave {cli.base + 1}" in out


def test_puerto_se_conserva_tras_stop_y_clean(cli):
    cli.run("start", "--profile", "admin", check=True)
    cli.run("stop", "chrome.admin", check=True)
    cli.run("start", "--profile", "otro", check=True)
    cli.run("start", "--profile", "admin", check=True)
    assert cli.instances()["chrome.admin"]["port"] == cli.base + 3
    assert cli.instances()["chrome.otro"]["port"] == cli.base + 4
    cli.run("clean", "chrome.admin", check=True)
    assert not (cli.data / "chrome.admin").exists()
    assert registry(cli)["chrome.admin"] == cli.base + 3
    cli.run("start", "--profile", "admin", check=True)
    assert cli.instances()["chrome.admin"]["port"] == cli.base + 3


def test_rm_libera_y_se_reutiliza(cli):
    cli.run("start", "--profile", "a", check=True)
    cli.run("start", "--profile", "b", check=True)
    inst = cli.instances()
    assert inst["chrome.a"]["port"] == cli.base + 3
    assert inst["chrome.b"]["port"] == cli.base + 4
    # En marcha: no se puede liberar
    r = cli.run("ports", "rm", "chrome.a")
    assert r.returncode != 0
    assert "chrome.a" in registry(cli)
    cli.run("stop", "chrome.a", check=True)
    cli.run("clean", "chrome.a", check=True)
    cli.run("ports", "rm", "chrome.a", check=True)
    assert "chrome.a" not in registry(cli)
    cli.run("start", "--profile", "c", check=True)
    assert cli.instances()["chrome.c"]["port"] == cli.base + 3


def test_puerto_ocupado_falla_sin_plan_b(cli):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", cli.base))
        s.listen()
        r = cli.run("start")
        assert r.returncode != 0
        msg = f"browser-handler: puerto {cli.base} de chrome ocupado por "
        assert msg in r.stderr
        assert f"(pid {os.getpid()})" in r.stderr
        assert cli.instances() == {}
        assert not (cli.state / "chrome.proxy.log").exists()
        # Tampoco se mueve a otro puerto
        assert registry(cli)["chrome"] == cli.base


def test_registro_perdido_pide_ports_add(cli):
    cli.run("start", "--profile", "admin", check=True)
    cli.run("stop", "chrome.admin", check=True)
    (cli.state / "ports").unlink()
    r = cli.run("start", "--profile", "admin")
    assert r.returncode != 0
    assert "browser-handler ports add chrome.admin" in r.stderr
    assert cli.instances() == {}
    # Las reservas fijas sí se recrean y la instancia por defecto arranca
    cli.run("start", check=True)
    assert cli.instances()["chrome"]["port"] == cli.base
    # Un reintento no reasigna en silencio
    assert cli.run("start", "--profile", "admin").returncode != 0
    cli.run("ports", "add", "chrome.admin", str(cli.base + 5), check=True)
    cli.run("start", "--profile", "admin", check=True)
    assert cli.instances()["chrome.admin"]["port"] == cli.base + 5


def test_rango_agotado(cli):
    for i in range(7):
        cli.run("ports", "add", f"chrome.p{i}", str(cli.base + 3 + i), check=True)
    r = cli.run("start", "--profile", "nuevo")
    assert r.returncode != 0
    assert "no quedan puertos" in r.stderr
    assert "chrome.nuevo" not in registry(cli)


def test_ports_add_rm_validaciones(cli):
    b = cli.base
    cli.run("ports", "add", "brave.work", str(b + 6), check=True)
    assert registry(cli)["brave.work"] == b + 6
    bad = [
        ("brave.work", str(b + 7)),      # ya tiene puerto
        ("chrome.x", str(b + 6)),        # puerto duplicado
        ("chrome.x", str(b)),            # fuera del rango de extras
        ("chrome.x", str(b + 10)),
        ("chrome.x", "abc"),
        ("Chrome.X", str(b + 7)),        # nombre inválido
        ("firefox.x", str(b + 7)),
        ("chrome", str(b + 7)),          # reserva fija
        ("chrome.x", ""),
    ]
    for name, port in bad:
        assert cli.run("ports", "add", name, port).returncode != 0, (name, port)
    assert "chrome.x" not in registry(cli)
    for fixed in ("chrome", "brave", "chromium"):
        assert cli.run("ports", "rm", fixed).returncode != 0
        assert fixed in registry(cli)
    assert cli.run("ports", "rm", "chrome.nada").returncode != 0
    cli.run("ports", "rm", "brave.work", check=True)
    assert "brave.work" not in registry(cli)
    assert cli.run("ports", "foo").returncode != 0


def test_registro_con_comentarios(cli):
    b = cli.base
    (cli.state / "ports").write_text(f"# registro\nchrome {b}\n\n# extra\nchrome.admin {b + 6}\n")
    cli.run("start", "--profile", "admin", check=True)
    assert cli.instances()["chrome.admin"]["port"] == b + 6
    # Las reservas que falten se añaden
    assert registry(cli)["brave"] == b + 1


def mcp_adds(cli):
    lines = cli.claude_log.read_text().splitlines() if cli.claude_log.exists() else []
    return [l for l in lines if l.startswith("mcp add-json")]


def test_mcp_instancia_sin_arrancar(cli):
    cli.run("ports", "add", "chrome.admin", str(cli.base + 3), check=True)
    cli.run("mcp", "on", str(cli.project), "--instance", "chrome.admin", check=True)
    assert cli.instances() == {}
    prefix = "mcp add-json -s local browser-handler-chrome-admin "
    add = mcp_adds(cli)
    assert len(add) == 1 and add[0].startswith(prefix)
    assert json.loads(add[0][len(prefix):])["args"] == ["mcp-serve", "--instance", "chrome.admin"]


def test_mcp_por_defecto_sigue_a_use(cli):
    cli.env.pop("BROWSER_HANDLER")
    (cli.state / "browser").write_text("brave\n")
    cli.run("mcp", "on", str(cli.project), check=True)
    prefix = "mcp add-json -s local browser-handler "
    add = mcp_adds(cli)
    assert len(add) == 1 and add[0].startswith(prefix)
    # El navegador por defecto (brave) se resuelve al servir; el registro conserva su puerto
    assert json.loads(add[0][len(prefix):])["args"] == ["mcp-serve"]


def test_ayuda_menciona_ports(cli):
    out = cli.run("--help", check=True).stdout
    assert "browser-handler ports" in out
