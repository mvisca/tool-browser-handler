import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TESTS = REPO / "tests"
sys.path.insert(0, str(REPO / "lib"))

CLI = REPO / "bin" / "browser-handler"
WIN = sys.platform == "win32"


def cli_argv(*args, cli=CLI):
    """argv to run the CLI: on Windows a .py is not executable, so it goes through the tests' python."""
    return [sys.executable, str(cli), *args] if WIN else [str(cli), *args]


def write_fake(bindir, name, code):
    """Fake command `name` in bindir written in Python (no bash). On win32, name.py + name.cmd shim.
    Returns the path to invoke."""
    bindir = Path(bindir)
    if WIN:
        script = bindir / f"{name}.py"
        script.write_text(code, encoding="utf-8")
        shim = bindir / f"{name}.cmd"
        shim.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return shim
    script = bindir / name
    script.write_text(f"#!{sys.executable}\n{code}", encoding="utf-8")
    script.chmod(0o755)
    return script


def fake_argv(fake, *args):
    """argv to launch a fake directly (on win32 the .py via python, so the pid is the fake's, not cmd.exe's)."""
    fake = Path(fake)
    return [sys.executable, str(fake.with_suffix(".py")), *args] if WIN else [str(fake), *args]


@pytest.fixture
def state_dir(tmp_path, monkeypatch):
    d = tmp_path / "state"
    d.mkdir()
    monkeypatch.setenv("BROWSER_HANDLER_STATE_DIR", str(d))
    return d


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "data"
    d.mkdir()
    monkeypatch.setenv("BROWSER_HANDLER_DATA_DIR", str(d))
    return d
