"""Background status poller: the tray never reads the status on its UI thread."""
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))

from browser_handler import menu  # noqa: E402


def make(read, **kw):
    changes = []
    return menu.StatusWorker(read, on_change=lambda: changes.append(1), interval=0.01, **kw), changes


def test_latest_is_none_before_first_read():
    w, _ = make(lambda: {"a": 1})
    assert w.latest() is None


def test_fetch_keeps_latest_and_calls_back_on_change():
    states = iter([{"n": 1}, {"n": 1}, {"n": 2}])
    w, changes = make(lambda: next(states))
    w.fetch_once()
    assert w.latest() == {"n": 1} and len(changes) == 1
    w.fetch_once()
    assert len(changes) == 1                      # same state: no callback
    w.fetch_once()
    assert w.latest() == {"n": 2} and len(changes) == 2


def test_failed_read_keeps_previous_state_until_fails_max():
    reads = iter([{"n": 1}] + [None] * menu.FAILS_MAX)
    w, changes = make(lambda: next(reads))
    w.fetch_once()
    for _ in range(menu.FAILS_MAX - 1):
        w.fetch_once()
        assert w.latest() == {"n": 1}
    w.fetch_once()
    assert w.latest() is None and len(changes) == 2


def test_at_most_one_fetch_in_flight_and_slow_read_never_blocks_latest():
    gate, started, count = threading.Event(), threading.Event(), []

    def slow():
        count.append(1)
        started.set()
        gate.wait(5)
        return {"n": 1}

    w, _ = make(slow)
    t = threading.Thread(target=w.fetch_once)
    t.start()
    assert started.wait(2)
    t0 = time.monotonic()
    assert w.latest() is None
    assert w.fetch_once() is False                # second fetch refused while one runs
    assert time.monotonic() - t0 < 0.5
    assert len(count) == 1
    gate.set()
    t.join(2)
    assert w.latest() == {"n": 1}


def test_watcher_checks_each_state_without_changing_it():
    seen = []

    class W:
        def check(self, s):
            seen.append(s)

    w, _ = make(lambda: {"n": 1}, watcher=W())
    w.fetch_once()
    assert seen == [{"n": 1}]


def test_read_exception_is_a_failed_read():
    def boom():
        raise OSError("x")

    w, _ = make(boom)
    assert w.fetch_once() is True and w.latest() is None


def test_thread_polls_refresh_wakes_it_and_stop_joins():
    n = []
    w, changes = make(lambda: (n.append(1), {"n": len(n)})[1])
    w.start()
    deadline = time.monotonic() + 2
    while len(changes) < 2 and time.monotonic() < deadline:
        time.sleep(0.005)
    assert len(changes) >= 2
    w.stop()
    assert not w.thread.is_alive()
    k = len(n)
    time.sleep(0.05)
    assert len(n) == k                            # no reads after stop


def test_refresh_triggers_immediate_read_with_long_interval():
    n = []
    w = menu.StatusWorker(lambda: (n.append(1), {"n": len(n)})[1], on_change=lambda: None, interval=60)
    w.start()
    deadline = time.monotonic() + 2
    while not n and time.monotonic() < deadline:
        time.sleep(0.005)
    k = len(n)
    w.refresh()
    deadline = time.monotonic() + 2
    while len(n) == k and time.monotonic() < deadline:
        time.sleep(0.005)
    w.stop()
    assert len(n) == k + 1
