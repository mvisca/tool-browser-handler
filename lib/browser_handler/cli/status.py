"""`status [--json]`: instances, pause, pending approvals, sessions, profiles, ports and the other
browsers with a debugging port. Exit code: 0 some instance active · 3 stopped · 2 a port exposed
outside loopback. Without subprocesses: processes and ports via psutil, HTTP to the proxies in parallel."""
import json
import os
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from .. import colors
from ..osl import ports as osl_ports
from ..osl import autostart as osl_autostart
from ..osl import platform_key, procs
from . import instances as inst
from .common import SESSION_RE, inst_browser, inst_profile, load_config, matches, say
from .ports_cmd import port_entries, ports_file
from .sessions import live_sessions, session_color_of, session_name_of

# 127.0.0.1 never goes through a proxy configured in the environment
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def http_get(port, path, timeout=1.0):
    """Body of http://127.0.0.1:<port><path>, or None on error/timeout."""
    try:
        with _OPENER.open(f"http://127.0.0.1:{port}{path}", timeout=timeout) as r:
            if r.status != 200:
                return None
            return r.read().decode("utf-8", errors="replace")
    except Exception:
        return None


def http_json(port, path, timeout=1.0):
    body = http_get(port, path, timeout)
    if body is None:
        return None
    try:
        return json.loads(body)
    except ValueError:
        return None


def inst_pages(port):
    d = http_json(port, "/json/list")
    return d if isinstance(d, list) else []


def pages_count(pages):
    return sum(1 for p in pages if isinstance(p, dict) and p.get("type") == "page")


def inst_pending(port):
    d = http_json(port, "/_browser-handler/state")
    p = d.get("pending") if isinstance(d, dict) else None
    return p if isinstance(p, list) else []


def browser_version(port, timeout=1.0):
    d = http_json(port, "/json/version", timeout)
    v = d.get("Browser") if isinstance(d, dict) else None
    return v if isinstance(v, str) else ""


def _proc_name(pid):
    return os.path.basename(procs.exe_name(pid).replace("\\", "/"))


def problems_of(insts, session_pids, exposed, plat=None, env=None):
    """Short strings for what `doctor --fix` may repair. Cheap checks only: no subprocess, no HTTP."""
    out = []
    orphans = [n for n, *_ in insts if matches(SESSION_RE, n) and int(n.rsplit(".s", 1)[1]) not in session_pids]
    if orphans:
        out.append(f"{len(orphans)} orphan instance{'' if len(orphans) == 1 else 's'}: {', '.join(orphans)}")
    if exposed:
        out.append("a debugging port is exposed outside loopback")
    if platform_key(plat) == "darwin":
        plist = os.path.join(osl_autostart.launch_agents_dir(env), osl_autostart.LABEL + ".plist")
        if not os.path.isfile(plist):
            out.append("icon autostart missing")
    return out


def status(args):
    cfg = load_config()
    fmt = "json" if args and args[0] == "--json" else "text"
    ports_file(cfg)
    inst.gc_sessions_safe(cfg)
    insts = inst.instances(cfg)
    default = inst.default_browser(cfg) or ""
    exposed = own_exposed = False
    ours, own = set(), None
    for name, port, pid, bpid in insts:
        ours.update(p for p in (pid, bpid) if p)
        if pid and not all(osl_ports.is_loopback(a) for a in osl_ports.listen_addrs(pid)):
            exposed = own_exposed = True
        if name == default:
            own = (name, port, pid, bpid)
    others = []  # (pid, exposed, addr, process name)
    for pid in osl_ports.debug_pids():
        if pid in ours:
            continue
        for a in osl_ports.listen_addrs(pid):
            lo = osl_ports.is_loopback(a)
            exposed = exposed or not lo
            others.append((pid, not lo, a, _proc_name(pid)))

    # HTTP to every proxy at once: pages, pending and (for own) the version
    with ThreadPoolExecutor(max_workers=max(1, min(16, 2 * len(insts) + 1))) as ex:
        pages_f = {n: ex.submit(inst_pages, p) for n, p, _, _ in insts}
        pend_f = {n: ex.submit(inst_pending, p) for n, p, _, _ in insts}
        ver_f = ex.submit(browser_version, own[1]) if own and fmt == "json" else None
        pages = {n: f.result() for n, f in pages_f.items()}
        pending = {n: f.result() for n, f in pend_f.items()}
        ver = ver_f.result() if ver_f else ""

    paused = os.path.isfile(cfg.paused)
    if fmt == "json":
        sessions = live_sessions(cfg)
        rows = []
        for name, port, pid, bpid in insts:
            sname = scolor = fcolor = ""
            if matches(SESSION_RE, name):
                spid = name.rsplit(".s", 1)[1]
                sname, scolor = session_name_of(cfg, spid), session_color_of(cfg, spid)
                fcolor = colors.read_frame_color(inst.profile_of(cfg, name))
            rows.append({"name": name, "browser": inst_browser(name), "profile": inst_profile(name), "port": port,
                         "pid": pid, "browser_pid": bpid, "tabs": pages_count(pages[name]), "pages": pages[name],
                         "pending": pending[name], "session": sname, "color": scolor,
                         "frame_color": fcolor})
        own_d = None
        if own:
            name, port, pid, bpid = own
            # own: the default instance in the previous format (used by the icon)
            own_d = {"pid": bpid or pid, "name": name, "profile": inst.profile_of(cfg, name),
                     "addrs": [f"127.0.0.1:{port}"], "browser": ver, "tabs": pages_count(pages[name])}
        out = {
            "port": cfg.port, "default": default, "recommended": inst.recommended_browser(cfg),
            "habitual": inst.habitual_browser(cfg), "exposed": exposed, "paused": paused,
            "installed": list(inst.installed(cfg)), "instances": rows, "own": own_d,
            "others": [{"pid": p, "addr": a, "name": n, "exposed": e} for p, e, a, n in others],
            "sessions": [{"id": sid, "pid": pid, "agent": agent, "cwd": cwd, "name": session_name_of(cfg, pid),
                          "color": session_color_of(cfg, pid)} for sid, pid, agent, cwd in sessions],
            "profiles": [{"name": n, "kb": kb} for n, kb in inst.profiles(cfg)],
            "ports": dict(port_entries(cfg)),
            "problems": problems_of(insts, {int(x[1]) for x in sessions}, exposed),
        }
        print(json.dumps(out, ensure_ascii=False, separators=(",", ":")), flush=True)
    else:
        if insts:
            for name, port, pid, _ in insts:
                methods = [p.get("method") for p in pending[name] if isinstance(p, dict) and "method" in p]
                n = pages_count(pages[name])
                say(f"active · {name}:{port} · pid {pid} · {n} tab{'' if n == 1 else 's'} · {len(methods)} pending")
                for m in methods:
                    print(f"    waiting for approval: {m}")
        else:
            say(f"stopped (default: {default or 'not chosen'})")
        if paused:
            print("  PAUSED (human in control)")
        for pid, exp, a, n in others:
            if exp:
                print(f"  ⚠ foreign, EXPOSED TO THE NETWORK: pid {pid} ({n}) listening on {a}")
            else:
                print(f"  · foreign: pid {pid} ({n}) listening on {a}")
        if own_exposed:
            print("  ⚠ one of our proxies is listening outside loopback")
        print("  ports: " + " ".join(f"{n}:{p}" for n, p in port_entries(cfg)))
        profs = ", ".join(f"{n} ({kb // 1024} MB)" for n, kb in inst.profiles(cfg)) or "none"
        print(f"  Claude Code sessions: {len(live_sessions(cfg))} · profiles: {profs}", flush=True)
    if exposed:
        return 2
    return 0 if insts else 3
