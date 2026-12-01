"""The tray icon is single-instance: an exclusive lock on <state>/menubar.lock held for the life of the process."""
import os
import subprocess
import sys
import time

import pytest

from conftest import REPO, isolated_env, kill_pid

from browser_handler.osl import single_instance

HOLDER = """
import sys, time
sys.path.insert(0, sys.argv[1])
from browser_handler.osl import single_instance
lock = single_instance.acquire(sys.argv[2])
print("held" if lock else "busy", flush=True)
time.sleep(60)
"""


class FakeFcntl:
    LOCK_EX, LOCK_NB = 2, 4

    def __init__(self, busy):
        self.busy, self.calls = busy, []

    def flock(self, fd, op):
        self.calls.append(op)
        if self.busy:
            raise BlockingIOError(11, "busy")


class FakeMsvcrt:
    LK_NBLCK = 2

    def __init__(self, busy):
        self.busy, self.calls = busy, []

    def locking(self, fd, mode, nbytes):
        self.calls.append((mode, nbytes))
        if self.busy:
            raise PermissionError(13, "busy")


@pytest.mark.parametrize("plat", ["darwin", "linux"])
def test_posix_uses_flock(tmp_path, plat):
    fc = FakeFcntl(busy=False)
    lock = single_instance.acquire(str(tmp_path / "a.lock"), platform=plat, fcntl_mod=fc)
    assert lock is not None and fc.calls == [FakeFcntl.LOCK_EX | FakeFcntl.LOCK_NB]
    lock.close()
    assert single_instance.acquire(str(tmp_path / "a.lock"), platform=plat, fcntl_mod=FakeFcntl(busy=True)) is None


def test_windows_uses_msvcrt(tmp_path):
    ms = FakeMsvcrt(busy=False)
    lock = single_instance.acquire(str(tmp_path / "w.lock"), platform="win32", msvcrt_mod=ms)
    assert lock is not None and ms.calls == [(FakeMsvcrt.LK_NBLCK, 1)]
    lock.close()
    assert single_instance.acquire(str(tmp_path / "w.lock"), platform="win32", msvcrt_mod=FakeMsvcrt(busy=True)) is None


def test_creates_missing_dir(tmp_path):
    lock = single_instance.acquire(str(tmp_path / "new" / "m.lock"))
    assert lock is not None and (tmp_path / "new" / "m.lock").exists()
    lock.close()


def test_tray_main_exits_quietly_when_held(tmp_path, monkeypatch):
    from browser_handler import tray
    monkeypatch.setenv("BROWSER_HANDLER_STATE_DIR", str(tmp_path))
    ran = []
    monkeypatch.setattr(tray, "_run_frontend", lambda: ran.append(1) or 0)
    held = single_instance.acquire(str(tmp_path / "menubar.lock"))
    try:
        monkeypatch.setattr(single_instance, "acquire", lambda path: None)
        assert tray.main() == 0 and ran == []
        assert "already running" in (tmp_path / "menubar.log").read_text()
    finally:
        held.close()


def test_tray_main_runs_ui_when_free(tmp_path, monkeypatch):
    from browser_handler import tray
    monkeypatch.setenv("BROWSER_HANDLER_STATE_DIR", str(tmp_path / "st"))
    ran = []
    monkeypatch.setattr(tray, "_run_frontend", lambda: ran.append(1) or 0)
    assert tray.main() == 0 and ran == [1]
    assert not (tmp_path / "st" / "menubar.log").exists()


def _start_holder(lock):
    p = subprocess.Popen([sys.executable, "-c", HOLDER, str(REPO / "lib"), str(lock)],
                         stdout=subprocess.PIPE, text=True)
    return p, p.stdout.readline().strip()


def test_two_real_processes(tmp_path):
    """A real holder keeps the lock; the real tray entry point then exits 0 without starting the UI."""
    lock = tmp_path / "menubar.lock"
    first, state = _start_holder(lock)
    try:
        assert state == "held"
        second, state2 = _start_holder(lock)
        kill_pid(second.pid)
        second.wait(10)
        assert state2 == "busy"
        env = isolated_env({"BROWSER_HANDLER_STATE_DIR": str(tmp_path), "PATH": os.environ.get("PATH", ""),
                            "HOME": str(tmp_path)})
        t0 = time.monotonic()
        r = subprocess.run([sys.executable, str(REPO / "bin" / "browser-handler-menubar")], env=env,
                           capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stderr
        assert time.monotonic() - t0 < 20
        log = (tmp_path / "menubar.log").read_text()
        assert log.count("\n") == 1 and "already running" in log
    finally:
        kill_pid(first.pid)
        first.wait(10)
    # the lock dies with its holder: no stale state
    third, state3 = _start_holder(lock)
    kill_pid(third.pid)
    third.wait(10)
    assert state3 == "held"
