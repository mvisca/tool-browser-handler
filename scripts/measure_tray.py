#!/usr/bin/env python3
"""Measure where the tray menu lag could come from. Measures only; changes no behaviour.

    .venv/bin/python scripts/measure_tray.py [-n 20] [--log-mb 50] [--sessions 300] [--skip-synthetic]

Measured N times each, printed as a Markdown table (median, p95, max):
  1. cold `browser-handler status --json` (what the icon runs every POLL seconds): against the real state
     (read-only use of the CLI) and against a synthetic big state in a temp BROWSER_HANDLER_STATE_DIR
     (3 instances, hundreds of registered sessions, a large actions log);
  2. menu.menu_model(state, busy) and menu.title_for(state) build time;
  3. menu.Watcher.check on the same state;
  4. size of the state files the CLI reads (actions log, sessions registry, whitelist).

Click-to-appear time cannot be measured from a script. Manual measurement: while the icon is running, open
a terminal, run `sample <tray pid> 5` and click the icon during those 5 seconds. The main-thread stack
shows what blocks: a frame in subprocess/read_status means the poll runs on the main thread (tray_appkit tick_).
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

SUSPECT_MS = 100   # a main-thread block longer than this is perceptible as a click lag


def summarize(samples):
    s = sorted(samples)
    if not s:
        return {"n": 0, "median": 0.0, "p95": 0.0, "max": 0.0}
    p95 = s[min(len(s) - 1, int(round(0.95 * (len(s) - 1))))]
    return {"n": len(s), "median": statistics.median(s), "p95": p95, "max": s[-1]}


def time_calls(fn, n, clock=time.perf_counter):
    out = []
    for _ in range(n):
        t0 = clock()
        fn()
        out.append(clock() - t0)
    return out


def fmt_ms(seconds):
    return f"{seconds * 1000:.1f} ms"


def human_size(n):
    if n < 1024:
        return f"{n} B"
    for unit in ("KB", "MB", "GB"):
        n /= 1024
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"


def table(rows):
    lines = ["| step | n | median | p95 | max |", "|---|---|---|---|---|"]
    for name, s in rows:
        lines.append(f"| {name} | {s['n']} | {fmt_ms(s['median'])} | {fmt_ms(s['p95'])} | {fmt_ms(s['max'])} |")
    return "\n".join(lines)


def finding(rows):
    """One line: does the status subprocess time support the main-thread suspect?"""
    status = rows.get("status real") or rows.get("status synthetic")
    menu = rows.get("menu_model")
    med = status["median"] if status else 0.0
    build = fmt_ms(menu["median"]) if menu else "n/a"
    if med * 1000 > SUSPECT_MS:
        return (f"Finding: status --json takes {fmt_ms(med)} (median) vs {build} for menu_model; read_status on the "
                f"main thread would block the menu that long every poll: supports the suspect.")
    return (f"Finding: status --json takes {fmt_ms(med)} (median) vs {build} for menu_model; "
            f"it does not support the main-thread suspect by itself (limit {SUSPECT_MS} ms).")


def file_sizes(paths):
    out = {}
    for name, p in paths.items():
        try:
            out[name] = os.path.getsize(p)
        except OSError:
            out[name] = None
    return out


def dir_size(path):
    try:
        files = [f for f in Path(path).iterdir() if f.is_file()]
    except OSError:
        return 0, 0
    return len(files), sum(f.stat().st_size for f in files)


def run(argv, env=None):
    return subprocess.run(argv, capture_output=True, text=True, timeout=60, env=env).stdout


# --- synthetic state

BROWSERS = ("brave", "chrome", "chromium")


def instance_name(i):
    """Session instances are named <browser>.s<owner agent pid>; this script plays the agent."""
    return f"{BROWSERS[i]}.s{os.getpid()}"


def build_synthetic(state, procs, sessions, log_mb):
    """Temp state: 3 instances backed by dummy processes whose argv looks like a proxy, many session files
    (all owned by this process; the env makes it count as an agent) and a big actions log."""
    state = Path(state)
    (state / "instances").mkdir(parents=True)
    (state / "sessions").mkdir()
    for i in range(3):
        name = instance_name(i)
        (state / "instances" / f"{name}.json").write_text(json.dumps(
            {"name": name, "port": 9300 + i, "pid": procs[i].pid, "browser_pid": None, "token": "x",
             "started": "2026-11-17T10:00:00+01:00"}))
    for i in range(sessions):
        (state / "sessions" / f"sess-{i:04d}").write_text(f"{os.getpid()} claude /tmp/project-{i}\n")
    line = json.dumps({"ts": "2026-11-17T10:00:00+01:00", "instance": "brave.s1", "client": "c1",
                       "method": "Runtime.evaluate", "params": "x" * 300}) + "\n"
    with open(state / "actions.jsonl", "w") as f:
        chunk = line * 10000
        for _ in range(max(1, int(log_mb * 1024 * 1024 // len(chunk)))):
            f.write(chunk)
    (state / "whitelist").write_text("\n".join(f"allow example{i}.test" for i in range(50)) + "\n")


def spawn_dummies():
    ps = []
    for i in range(3):
        name = instance_name(i)
        ps.append(subprocess.Popen([sys.executable, "-c", "import time; time.sleep(3600)",
                                    "browser-handler-proxy", "--instance", name]))
    return ps


def measure_status(env, n):
    base = {**os.environ, **env}
    from browser_handler import menu
    state = json.loads(run([*menu.cli_cmd(), "status", "--json"], env=base) or "null")
    return state, summarize(time_calls(lambda: run([*menu.cli_cmd(), "status", "--json"], env=base), n))


def measure_menu(state, n):
    from browser_handler import menu
    return (summarize(time_calls(lambda: menu.menu_model(state, False), n)),
            summarize(time_calls(lambda: menu.title_for(state), n)))


def measure_watcher(state, state_dir, n):
    from browser_handler import menu
    w = menu.Watcher(state=state_dir, notify=lambda *a: None, log=lambda *a: None, spawn=lambda fn: None)
    return summarize(time_calls(lambda: w.check(state), n))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("-n", type=int, default=20)
    ap.add_argument("--log-mb", type=int, default=50, help="size of the synthetic actions log")
    ap.add_argument("--sessions", type=int, default=300)
    ap.add_argument("--skip-synthetic", action="store_true")
    ap.add_argument("--skip-real", action="store_true")
    a = ap.parse_args(argv)

    from browser_handler import menu
    rows, sizes = [], {}
    states = {}
    if not a.skip_real:
        real = os.environ.get("BROWSER_HANDLER_STATE_DIR") or str(menu.state_dir())
        states["real"] = ({}, real)
    tmp = procs = None
    try:
        if not a.skip_synthetic:
            tmp = tempfile.TemporaryDirectory(prefix="bh-measure-")
            procs = spawn_dummies()
            sdir = Path(tmp.name) / "state"
            build_synthetic(sdir, procs, a.sessions, a.log_mb)
            states["synthetic"] = ({
                "BROWSER_HANDLER_STATE_DIR": str(sdir),
                "BROWSER_HANDLER_DATA_DIR": str(Path(tmp.name) / "data"),
                "BROWSER_HANDLER_CLAUDE_SESSIONS": str(Path(tmp.name) / "claude-sessions"),
                "BROWSER_HANDLER_CLAUDE_JSON": str(Path(tmp.name) / "claude.json"),
                "BROWSER_HANDLER_NO_PROC_SCAN": "1",
                "BROWSER_HANDLER_TEST_AGENT": str(os.getpid()),
            }, str(sdir))
        parsed = {}
        for label, (env, sdir) in states.items():
            parsed[label], s = measure_status(env, a.n)
            rows.append((f"status {label}", s))
            sizes[label] = {
                "actions.jsonl": os.path.join(sdir, "actions.jsonl"),
                "whitelist": os.path.join(sdir, "whitelist"),
            }
            sizes[label] = (file_sizes(sizes[label]), dir_size(os.path.join(sdir, "sessions")),
                            dir_size(os.path.join(sdir, "instances")))
        ref = parsed.get("synthetic") or parsed.get("real")
        if ref is None:
            print("status --json returned no state; menu measurements skipped", file=sys.stderr)
        else:
            m, t = measure_menu(ref, a.n)
            rows += [("menu_model", m), ("title_for", t)]
            label = "synthetic" if "synthetic" in parsed else "real"
            rows.append(("Watcher.check", measure_watcher(ref, states[label][1], a.n)))
    finally:
        for p in procs or []:
            p.kill()
        if tmp:
            tmp.cleanup()

    print(table(rows))
    print()
    print("| state | actions.jsonl | whitelist | sessions registry | instances |")
    print("|---|---|---|---|---|")
    for label, (files, (ns, bs), (ni, bi)) in sizes.items():
        f = {k: (human_size(v) if v is not None else "missing") for k, v in files.items()}
        print(f"| {label} | {f['actions.jsonl']} | {f['whitelist']} | {ns} files, {human_size(bs)} "
              f"| {ni} files, {human_size(bi)} |")
    print()
    print(finding(dict(rows)))
    for label, st in parsed.items() if rows else []:
        if st:
            print(f"({label} state read: {len(st.get('instances', []))} instances, {len(st.get('sessions', []))} sessions)")


if __name__ == "__main__":
    main()
