"""Size-capped rotation for a JSONL log: gzip the full file, keep the last weeks, read across files."""
import gzip
import os
import shutil
import time
from datetime import datetime
from pathlib import Path

MAX_BYTES = 50 * 1024 * 1024
KEEP_DAYS = 28


def rotated_files(path):
    """Rotated siblings of `path` ("<name>.<stamp>.gz"), oldest first; subfolders are never looked at."""
    path = Path(path)
    return sorted(p for p in path.parent.glob(path.name + ".*.gz") if p.is_file())


def rotate_if_needed(path, max_bytes=MAX_BYTES, keep_days=KEEP_DAYS, now=time.time):
    """Move `path` to a gzip when it reaches max_bytes, then drop rotated files older than keep_days.

    Returns the new archive path or None. Never raises: logging must not break the proxy.
    """
    path = Path(path)
    ts = now()
    archive = None
    try:
        if path.stat().st_size >= max_bytes:
            stamp = datetime.fromtimestamp(ts).strftime("%Y%m%d-%H%M%S")
            tmp = path.with_name(f"{path.name}.{stamp}.tmp")
            os.replace(path, tmp)  # atomic: writers reopen and create a fresh file
            archive = path.with_name(f"{path.name}.{stamp}.gz")
            with open(tmp, "rb") as src, gzip.open(archive, "wb") as dst:
                shutil.copyfileobj(src, dst)
            tmp.unlink()
    except OSError:
        archive = None
    cutoff = ts - keep_days * 86400
    for p in rotated_files(path):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink()
        except OSError:
            pass
    return archive


def _tail(lines_iter, n):
    from collections import deque
    return list(deque(lines_iter, maxlen=n))


def _lines(p):
    opener = gzip.open if p.suffix == ".gz" else open
    try:
        with opener(p, "rt", errors="replace") as f:
            for line in f:
                yield line.rstrip("\n")
    except (OSError, EOFError):
        return


def read_tail(path, n):
    """Last n lines across the live file and its rotated siblings (oldest to newest order)."""
    path = Path(path)
    if n <= 0:
        return []
    out = _tail(_lines(path), n) if path.is_file() else []
    for p in reversed(rotated_files(path)):
        if len(out) >= n:
            break
        out = _tail(_lines(p), n - len(out)) + out
    return out
