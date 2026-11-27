"""Exclusive, non-blocking lock file held for the life of a process (fcntl.flock on macOS/Linux,
msvcrt.locking on Windows). The OS releases it when the process dies, so it never goes stale.
fcntl/msvcrt are injectable so all three OS are testable on any host."""
import os

from . import platform_key


def acquire(path, platform=None, fcntl_mod=None, msvcrt_mod=None):
    """The open lock file (keep a reference to it while running), or None if another process holds it."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    f = open(path, "a+b")
    try:
        if platform_key(platform) == "windows":
            ms = msvcrt_mod
            if ms is None:
                import msvcrt as ms
            f.seek(0)
            ms.locking(f.fileno(), ms.LK_NBLCK, 1)
        else:
            fc = fcntl_mod
            if fc is None:
                import fcntl as fc
            fc.flock(f.fileno(), fc.LOCK_EX | fc.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f
