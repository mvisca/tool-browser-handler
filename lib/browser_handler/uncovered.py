"""`uncovered.md`: approval requests shown without a specific explanation, one row per method, for manual
follow-up (add them to browser_handler.catalog.KNOWN, then tick them). Never raises: it must not break approval."""
import os
import re
from datetime import datetime

from browser_handler.osl import paths

HEADER = """# Uncovered approval requests

Commands the approval dialog showed without a specific explanation (generic text or unrecognized).
To cover one: add it to `KNOWN` in `lib/browser_handler/catalog.py`, then tick the box.

| Done | Method | Shown as | Level | Times | Last seen | Browser | Example params |
|---|---|---|---|---|---|---|---|
"""
ROW = re.compile(r"^\| \[( |x)\] \| `([^`]+)` \| (.*) \|$")


def _cell(s, n=100):
    s = " ".join(str(s).split()).replace("|", "∣").replace("`", "'")
    return s[:n] + ("…" if len(s) > n else "")


def record(method, inst, raw, shown, level, recognized, path=None, now=None):
    try:
        path = path or os.path.join(paths.state_dir(), "uncovered.md")
        rows = {}
        if os.path.exists(path):
            for line in open(path, encoding="utf-8").read().splitlines():
                m = ROW.match(line)
                if m:
                    rows[m.group(2)] = [m.group(1)] + m.group(3).split(" | ")
        stamp = (now or datetime.now()).strftime("%Y-%m-%d %H:%M")
        shown_level = level if recognized else f"{level} (unrecognized)"
        old = rows.get(method)
        times = int(old[3]) + 1 if old and len(old) > 3 and old[3].isdigit() else 1
        rows[method] = [old[0] if old else " ", _cell(shown, 80), shown_level, str(times), stamp, _cell(inst, 30),
                        f"`{_cell(raw, 100)}`" if raw and raw != "{}" else "—"]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        body = "".join(f"| [{r[0]}] | `{m}` | {' | '.join(r[1:])} |\n" for m, r in sorted(rows.items()))
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(HEADER + body)
        os.replace(tmp, path)
    except Exception:
        pass
