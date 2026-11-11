"""Partes de cli/mcp.py que dependen del SO (Windows simulado): resolución de npx y traspaso sin exec."""
import os
import sys

from browser_handler.cli import mcp


def test_npx_cmd_en_windows(monkeypatch):
    seen = []
    monkeypatch.setattr(mcp.os, "name", "nt")
    monkeypatch.setattr(mcp.shutil, "which", lambda n: seen.append(n) or (r"C:\node\npx.cmd" if n == "npx.cmd" else None))
    assert mcp.which_npx() == r"C:\node\npx.cmd"
    assert seen[0] == "npx.cmd"


def test_windows_npx_hijo_y_codigo_de_salida(monkeypatch):
    calls = []

    class FakeProc:
        def __init__(self, argv):
            calls.append(argv)

        def wait(self):
            return 7

    monkeypatch.setattr(mcp.os, "name", "nt")
    monkeypatch.setattr(mcp.os, "execv", lambda *a: (_ for _ in ()).throw(AssertionError("exec en Windows")))
    monkeypatch.setattr(mcp.subprocess, "Popen", FakeProc)
    saved = os.dup(1)
    try:
        rc = mcp.hand_over(r"C:\node\npx.cmd", ["-y", "x@1"], os.dup(1))
    finally:
        os.dup2(saved, 1)
        os.close(saved)
    assert rc == 7
    assert calls == [[r"C:\node\npx.cmd", "-y", "x@1"]]


def test_self_cmd_usa_el_lanzador(monkeypatch, tmp_path):
    exe = tmp_path / "browser-handler.exe"
    exe.write_text("")
    monkeypatch.setattr(sys, "argv", [str(tmp_path / "browser-handler")])
    assert mcp.self_cmd() == str(exe)


def test_server_json_con_instancia():
    import json
    s = json.loads(mcp.server_json("chrome.x", "/abs/browser-handler"))
    assert s == {"command": "/abs/browser-handler", "args": ["mcp-serve", "--instance", "chrome.x"]}
