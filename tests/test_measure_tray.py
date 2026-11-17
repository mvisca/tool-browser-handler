"""Timing helpers of scripts/measure_tray.py: injected clock, no real processes beyond one trivial subprocess."""
import importlib.util
import os
import sys

_spec = importlib.util.spec_from_file_location(
    "measure_tray", os.path.join(os.path.dirname(__file__), "..", "scripts", "measure_tray.py"))
mt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mt)


class Clock:
    """Each call to the measured fn advances the clock by the next step."""

    def __init__(self, steps):
        self.t, self.steps = 0.0, iter(steps)

    def __call__(self):
        return self.t

    def fn(self):
        self.t += next(self.steps)


def test_summarize_median_p95_max():
    s = mt.summarize([0.001 * i for i in range(1, 101)])
    assert s["n"] == 100
    assert abs(s["median"] - 0.0505) < 1e-9
    assert abs(s["p95"] - 0.095) < 1e-3
    assert s["max"] == 0.1


def test_summarize_single_and_empty():
    assert mt.summarize([0.5]) == {"n": 1, "median": 0.5, "p95": 0.5, "max": 0.5}
    assert mt.summarize([])["n"] == 0


def test_time_calls_uses_injected_clock():
    c = Clock([0.1, 0.2, 0.3])
    assert [round(x, 6) for x in mt.time_calls(c.fn, 3, clock=c)] == [0.1, 0.2, 0.3]


def test_fmt_ms():
    assert mt.fmt_ms(0.0123) == "12.3 ms"
    assert mt.fmt_ms(0.0000042) == "0.0 ms"
    assert mt.fmt_ms(1.5) == "1500.0 ms"


def test_human_size():
    assert mt.human_size(512) == "512 B"
    assert mt.human_size(2048) == "2.0 KB"
    assert mt.human_size(5 * 1024 ** 2) == "5.0 MB"
    assert mt.human_size(7 * 1024 ** 3) == "7.0 GB"


def test_table_markdown():
    rows = [("status real", mt.summarize([0.1, 0.2, 0.3]))]
    lines = mt.table(rows).splitlines()
    assert lines[0].startswith("| step | n | median | p95 | max |")
    assert lines[1].startswith("|---")
    assert lines[2].startswith("| status real | 3 | 200.0 ms |")


def test_finding_supports_suspect_when_status_is_slow():
    rows = {"status real": mt.summarize([0.4] * 5), "menu_model": mt.summarize([0.0001] * 5)}
    line = mt.finding(rows)
    assert "400.0 ms" in line and "main thread" in line and "supports" in line


def test_finding_does_not_support_when_status_is_fast():
    rows = {"status real": mt.summarize([0.01] * 5), "menu_model": mt.summarize([0.0001] * 5)}
    assert "does not support" in mt.finding(rows)


def test_file_sizes_missing_is_none(tmp_path):
    (tmp_path / "a").write_bytes(b"x" * 10)
    sizes = mt.file_sizes({"a": tmp_path / "a", "b": tmp_path / "b"})
    assert sizes == {"a": 10, "b": None}


def test_dir_size_counts_files(tmp_path):
    (tmp_path / "s1").write_bytes(b"x" * 3)
    (tmp_path / "s2").write_bytes(b"x" * 4)
    assert mt.dir_size(tmp_path) == (2, 7)
    assert mt.dir_size(tmp_path / "nope") == (0, 0)


def test_time_subprocess_trivial():
    s = mt.time_calls(lambda: mt.run([sys.executable, "-c", "pass"]), 1)
    assert len(s) == 1 and s[0] > 0
