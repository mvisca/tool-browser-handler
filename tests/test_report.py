"""doctor --report: redaction rules on sample lines and a stable report structure, on a fake state."""
import json
import os
import re
from pathlib import Path

import pytest

from browser_handler.cli import doctor, report
from browser_handler.cli.common import load_config
from browser_handler.osl import ports as osl_ports

VERSION = re.search(r'^version = "([^"]+)"', (Path(__file__).parent.parent / "pyproject.toml").read_text(), re.M).group(1)


def ctx(**kw):
    base = dict(home="/Users/jane", user="jane", sessions=[], titles=[], hostnames=[])
    base.update(kw)
    return report.Ctx(**base)


def test_home_posix_and_tilde():
    r = report.redact("open /Users/jane/code/x and ~/code/y and ~", ctx())
    assert "jane" not in r and "<home>/code/x" in r and "<home>/code/y" in r


def test_home_linux_unknown_home():
    assert "bob" not in report.redact("/home/bob/.config/x", ctx())


@pytest.mark.parametrize("line", [
    r"C:\Users\Jane Doe\AppData\Local\bh\state.json",
    "C:/Users/Jane Doe/AppData/Local/bh/state.json",
    r"C:\\Users\\Jane Doe\\AppData\\x",
])
def test_home_windows_forms(line):
    r = report.redact(line, ctx(home=r"C:\Users\Jane Doe", user="Jane Doe"))
    assert "Jane" not in r and "<home>" in r


def test_windows_home_generic_without_ctx_home():
    r = report.redact(r"error at D:\Users\mvisca\proj\a.py", ctx(home="/nowhere", user="zzz"))
    assert "mvisca" not in r


def test_username_outside_paths():
    r = report.redact("owner=jane group=staff Jane", ctx())
    assert "jane" not in r.lower()


def test_session_names():
    r = report.redact("session 'billing refactor' started; billing refactor ok", ctx(sessions=["billing refactor"]))
    assert "billing" not in r and "<session>" in r


def test_tab_titles():
    r = report.redact('page "Inbox (3) - me" attached', ctx(titles=["Inbox (3) - me"]))
    assert "Inbox" not in r and "<title>" in r


def test_urls_keep_local_port_only():
    r = report.redact("GET http://127.0.0.1:9222/json/list and http://localhost:9223/x", ctx())
    assert "http://127.0.0.1:9222" in r and "/json" not in r and "http://localhost:9223" in r
    r = report.redact("nav https://app.example.com/a/b?token=abc and file:///Users/jane/a.html", ctx())
    assert "example" not in r and "token" not in r and "jane" not in r and r.count("<url>") == 2


def test_hostnames_and_emails():
    r = report.redact("host build-01.corp.example.com mail a.b@corp.io via mac-jane", ctx(hostnames=["mac-jane"]))
    assert "corp" not in r and "mac-jane" not in r and "<email>" in r and "<host>" in r


def test_innocuous_text_survives():
    s = "OK    proxy alive (pid 123) mcp-serve.log reap.log 1.11.0"
    assert report.redact(s, ctx()) == s


# --- full report

@pytest.fixture
def env(state_dir, data_dir, tmp_path, monkeypatch):
    home = tmp_path / "home" / "jane"
    (tmp_path / "cs").mkdir()
    (tmp_path / "cs" / "1.json").write_text(json.dumps({"name": "secret-project-name"}))
    for k, v in {"BROWSER_HANDLER_PORT_BASE": "39340", "BROWSER_HANDLER": "chromium",
                 "BROWSER_HANDLER_INSTALLED": "chromium", "BROWSER_HANDLER_NO_PROC_SCAN": "1",
                 "BROWSER_HANDLER_CLAUDE_SESSIONS": str(tmp_path / "cs"),
                 "BROWSER_HANDLER_CLAUDE_JSON": str(tmp_path / "claude.json"),
                 "BROWSER_HANDLER_TEST_AGENT": "", "HOME": str(home), "USER": "jane",
                 "SECRET_TOKEN": "tok-123"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(osl_ports, "debug_pids", lambda source=None: [])
    home.mkdir(parents=True)
    return load_config()


def test_report_structure_and_redaction(env, tmp_path):
    st = env.state_dir
    os.makedirs(st, exist_ok=True)
    lines = [f"l{i} /Users/jane/x secret-project-name" for i in range(100)]
    with open(os.path.join(st, "chromium.proxy.log"), "w") as f:
        f.write("\n".join(lines) + "\n")
    with open(os.path.join(st, "reap.log"), "w") as f:
        f.write("reaped https://evil.example.org/p\n")
    home = str(tmp_path / "home" / "jane")
    text = report.build(env, "chromium", f"OK    ok {home}/a\nFAIL  bad\n", ctx=report.make_ctx(env, home=home))
    heads = [ln for ln in text.splitlines() if ln.startswith("## ")]
    assert heads == ["## Environment", "## Doctor", "## Logs"]
    assert text.startswith("# browser-handler report")
    assert f"version: {VERSION}" in text and "Python" in text and "chromium" in text
    assert "l99 " in text and "l59 " not in text and "l60 " in text  # last 40 lines
    assert "reap.log" in text and "bootstrap.log" not in text
    for leak in ("jane", "secret-project-name", "example.org", "tok-123", "SECRET_TOKEN", str(tmp_path)):
        assert leak not in text


def test_doctor_report_flag(env, capsys, tmp_path):
    out = tmp_path / "r.md"
    doctor.doctor(["--report", "--output", str(out)])
    body = out.read_text(encoding="utf-8")
    assert body.startswith("# browser-handler report") and "jane" not in body
    capsys.readouterr()
    doctor.doctor(["--report"])
    assert capsys.readouterr().out.startswith("# browser-handler report")


def test_output_requires_report(env):
    with pytest.raises(SystemExit):
        doctor.doctor(["--output", "x"])
