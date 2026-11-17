import gzip
import os

from browser_handler import logrotate


def test_no_rotation_below_cap(tmp_path):
    p = tmp_path / "actions.jsonl"
    p.write_text("a\n")
    assert logrotate.rotate_if_needed(p, max_bytes=100) is None
    assert p.read_text() == "a\n"


def test_rotates_and_compresses_at_cap(tmp_path):
    p = tmp_path / "actions.jsonl"
    p.write_text("x" * 50 + "\n")
    arc = logrotate.rotate_if_needed(p, max_bytes=40, now=lambda: 1_700_000_000)
    assert not p.exists()
    assert arc.suffix == ".gz" and arc.name.startswith("actions.jsonl.")
    assert gzip.open(arc, "rt").read() == "x" * 50 + "\n"
    assert not list(tmp_path.glob("*.tmp"))


def test_prunes_older_than_four_weeks_only_siblings(tmp_path):
    p = tmp_path / "actions.jsonl"
    now = 1_700_000_000
    old = tmp_path / "actions.jsonl.20200101-000000.gz"
    new = tmp_path / "actions.jsonl.20231110-000000.gz"
    other = tmp_path / "archive"
    other.mkdir()
    keep = other / "actions.jsonl.20200101-000000.gz"
    for f, age in ((old, 29), (new, 27), (keep, 90)):
        f.write_bytes(gzip.compress(b"l\n"))
        os.utime(f, (now - age * 86400,) * 2)
    logrotate.rotate_if_needed(p, now=lambda: now)
    assert not old.exists() and new.exists() and keep.exists()


def test_read_tail_across_rotation(tmp_path):
    p = tmp_path / "actions.jsonl"
    with gzip.open(tmp_path / "actions.jsonl.20231101-000000.gz", "wt") as f:
        f.write("1\n2\n")
    with gzip.open(tmp_path / "actions.jsonl.20231102-000000.gz", "wt") as f:
        f.write("3\n4\n")
    p.write_text("5\n")
    assert logrotate.read_tail(p, 4) == ["2", "3", "4", "5"]
    assert logrotate.read_tail(p, 10) == ["1", "2", "3", "4", "5"]
    assert logrotate.read_tail(p, 0) == []


def test_read_tail_without_live_file(tmp_path):
    with gzip.open(tmp_path / "actions.jsonl.20231101-000000.gz", "wt") as f:
        f.write("1\n")
    assert logrotate.read_tail(tmp_path / "actions.jsonl", 5) == ["1"]
