import json
import os
import subprocess
import sys

import pytest

from browser_handler.osl.procs import script_argv
from conftest import TESTS, WIN, isolated_env


def _read_msg(fd):
    buf = b""
    while b"\0" not in buf:
        chunk = os.read(fd, 65536)
        assert chunk, "EOF inesperado"
        buf += chunk
    return json.loads(buf.split(b"\0", 1)[0])


@pytest.mark.skipif(WIN, reason="needs fds 3/4 via preexec_fn (POSIX); the Windows handle pipe is covered in test_proxy_lifecycle")
def test_fake_browser_get_version():
    # Pipes: the child reads from its fd 3 and writes to its fd 4
    to_r, to_w = os.pipe()
    from_r, from_w = os.pipe()
    def _fds():
        os.dup2(to_r, 3)
        os.dup2(from_w, 4)

    proc = subprocess.Popen(
        [sys.executable, str(TESTS / "fake_browser.py"), "--user-data-dir=/x"],
        pass_fds=(3, 4), preexec_fn=_fds,
    )
    os.close(to_r)
    os.close(from_w)
    try:
        os.write(to_w, json.dumps({"id": 1, "method": "Browser.getVersion"}).encode() + b"\0")
        resp = _read_msg(from_r)
        assert resp["id"] == 1
        assert resp["result"]["product"] == "FakeChrome/1.0"
        os.close(to_w)
        assert proc.wait(timeout=5) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
        os.close(from_r)


def test_fake_approver_yes(tmp_path):
    log = tmp_path / "log"
    env = dict(os.environ, FAKE_ANSWER="Y", FAKE_APPROVER_LOG=str(log))
    out = subprocess.run(
        script_argv(TESTS / "fake_approver", "inst", "Page.navigate", "{}"),
        env=env, capture_output=True, text=True, timeout=5,
    )
    assert out.returncode == 0
    assert out.stdout.strip() == "Y"
    assert log.read_text().splitlines() == ["Page.navigate"]


def test_state_dir_fixture(state_dir, data_dir):
    assert os.environ["BROWSER_HANDLER_STATE_DIR"] == str(state_dir)
    assert os.environ["BROWSER_HANDLER_DATA_DIR"] == str(data_dir)


def test_isolated_env_adds_windows_essentials_only_on_win32():
    base = {"HOME": "/h"}
    host = {"SystemRoot": r"C:\Windows", "UserProfile": r"C:\Users\u", "Secret": "x"}
    assert isolated_env(base, platform="linux", environ=host) == base
    out = isolated_env(base, platform="win32", environ=host)
    assert out["SYSTEMROOT"] == r"C:\Windows" and out["USERPROFILE"] == r"C:\Users\u" and "Secret" not in out
    out = isolated_env(base, home=r"D:\t\home", platform="win32", environ={})
    assert (out["USERPROFILE"], out["HOMEDRIVE"], out["HOMEPATH"]) == (r"D:\t\home", "D:", r"\t\home")
    assert out["HOME"] == "/h" and base == {"HOME": "/h"}
