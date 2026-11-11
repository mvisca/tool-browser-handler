import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TESTS = REPO / "tests"
sys.path.insert(0, str(REPO / "lib"))

# BROWSER_HANDLER_TEST_IMPL=py runs the CLI tests against the Python CLI (bin/browser-handler-py)
CLI = REPO / "bin" / ("browser-handler-py" if os.environ.get("BROWSER_HANDLER_TEST_IMPL") == "py" else "browser-handler")


def pytest_collection_modifyitems(items):
    """Test modules define CLI = bin/browser-handler: point them at the selected implementation."""
    for mod in {item.module for item in items if getattr(item, "module", None)}:
        if isinstance(getattr(mod, "CLI", None), Path) and mod.CLI.name == "browser-handler":
            mod.CLI = CLI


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
