"""Port registry ($STATE/ports: "<instance> <port>" per line, # comments) and the `ports` command."""
import contextlib
import os
import shutil
import sys
import time
from datetime import datetime

from .common import BROWSERS, INST_RE, die, fixed_port, matches, say

HEADER = "# <instance> <port> (browser-handler ports); clean does not free entries\n"


def port_entries(cfg):
    """[(instance, port)] in file order; comments and short lines skipped."""
    try:
        with open(cfg.ports_file) as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    out = []
    for line in lines:
        if line.lstrip().startswith("#"):
            continue
        fields = line.split()
        if len(fields) >= 2 and fields[1].isdigit():
            out.append((fields[0], int(fields[1])))
    return out


def port_entry(cfg, name):
    return next((p for n, p in port_entries(cfg) if n == name), None)


def append_port(cfg, name, port):
    with open(cfg.ports_file, "a+") as f:
        f.seek(0, os.SEEK_END)
        if f.tell() > 0:
            f.seek(f.tell() - 1)
            if f.read(1) != "\n":
                f.write("\n")
        f.write(f"{name} {port}\n")


def ports_file(cfg):
    """Creates the registry if missing and adds the absent fixed reservations."""
    os.makedirs(cfg.state_dir, exist_ok=True)
    if not os.path.isfile(cfg.ports_file):
        with open(cfg.ports_file, "w") as f:
            f.write(HEADER)
    for b in BROWSERS:
        if port_entry(cfg, b) is None:
            append_port(cfg, b, fixed_port(b, cfg))


def free_extra_ports(cfg):
    used = {p for _, p in port_entries(cfg)}
    return [p for p in range(cfg.extra_first, cfg.port_last + 1) if p not in used]


@contextlib.contextmanager
def ports_lock(cfg):
    """Mutual exclusion between simultaneous starts (mkdir is atomic); an orphan lock is taken over after 5 s."""
    os.makedirs(cfg.state_dir, exist_ok=True)
    lock = os.path.join(cfg.state_dir, "ports.lock")
    for _ in range(50):
        try:
            os.mkdir(lock)
            break
        except FileExistsError:
            time.sleep(0.1)
    else:
        shutil.rmtree(lock, ignore_errors=True)
        with contextlib.suppress(OSError):
            os.mkdir(lock)
    try:
        yield
    finally:
        with contextlib.suppress(OSError):
            os.rmdir(lock)


def _free_str(cfg):
    return " ".join(str(p) for p in free_extra_ports(cfg))


def assign_port(cfg, name):
    """Port of an instance; the first time, an extra one gets the lowest free in the registry."""
    with ports_lock(cfg):
        ports_file(cfg)
        p = port_entry(cfg, name)
        if p is None:
            # Existing profile without entry: the registry was lost or released; don't reassign silently
            if os.path.isdir(os.path.join(cfg.data, name)):
                die(f"{name} has no port in the registry ({cfg.ports_file}) but its profile exists: assign one "
                    f"with browser-handler ports add {name} <port> (free: {_free_str(cfg)})")
            free = free_extra_ports(cfg)
            if not free:
                die(f"no free ports left for {name} in {cfg.extra_first}-{cfg.port_last} "
                    "(free one with browser-handler ports rm <instance>)")
            p = free[0]
            append_port(cfg, name, p)
        return p


def _remove_entry(cfg, name):
    tmp = f"{cfg.ports_file}.tmp{os.getpid()}"
    with open(cfg.ports_file) as f:
        lines = f.read().splitlines(keepends=True)
    with open(tmp, "w") as f:
        for line in lines:
            fields = line.split()
            if line.lstrip().startswith("#") or not fields or fields[0] != name:
                f.write(line)
    os.replace(tmp, cfg.ports_file)


def release_port(cfg, name):
    """Removes the entry (without checking whether it is running: the caller already stopped it)."""
    if not os.path.isfile(cfg.ports_file):
        return
    with ports_lock(cfg):
        _remove_entry(cfg, name)


def session_port(cfg, name, apid, log):
    """Port of a session instance: the lowest free one; with none, the error also goes to `log` and exits 1."""
    with ports_lock(cfg):
        ports_file(cfg)
        p = port_entry(cfg, name)
        if p is None:
            free = free_extra_ports(cfg)
            if not free:
                used = sorted((p, n) for n, p in port_entries(cfg) if cfg.extra_first <= p <= cfg.port_last)
                used_s = " ".join(f"{n}:{p}" for p, n in used)
                msg = (f"browser-handler: no ports left for session {apid} ({cfg.extra_first}-{cfg.port_last} "
                       f"in use: {used_s}); close sessions or free one with browser-handler ports rm")
                with open(log, "a") as f:
                    f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
                print(msg, file=sys.stderr, flush=True)
                sys.exit(1)
            p = free[0]
            append_port(cfg, name, p)
        return p


USAGE = "usage: browser-handler ports [list|add <instance> <port>|rm <instance>]"


def ports(args):
    from .common import load_config
    from .instances import instance_line, instances

    cfg = load_config()
    action = args[0] if args and args[0] else "list"
    if action == "list":
        if len(args) > 1:
            die(USAGE)
        ports_file(cfg)
        running = {i[0] for i in instances(cfg)}
        for n, p in port_entries(cfg):
            print(f"{n} {p} running" if n in running else f"{n} {p}")
    elif action == "add":
        if len(args) != 3:
            die("usage: browser-handler ports add <instance> <port>")
        name, port = args[1], args[2]
        if not matches(INST_RE, name):
            die(f"invalid instance: {name} (browser.profile)")
        if fixed_port(name, cfg) is not None:
            die(f"{name} is a fixed reservation ({fixed_port(name, cfg)})")
        if not (port.isascii() and port.isdigit()):
            die(f"invalid port: {port}")
        if not cfg.extra_first <= int(port) <= cfg.port_last:
            die(f"port out of range: {port} ({cfg.extra_first}-{cfg.port_last})")
        port = int(port)
        with ports_lock(cfg):
            ports_file(cfg)
            p = port_entry(cfg, name)
            if p is not None:
                die(f"{name} already has port {p} (browser-handler ports rm {name} first)")
            owner = next((n for n, q in port_entries(cfg) if q == port), None)
            if owner:
                die(f"port {port} already belongs to {owner}")
            append_port(cfg, name, port)
        say(f"{name} → {port}")
    elif action == "rm":
        if len(args) != 2:
            die("usage: browser-handler ports rm <instance>")
        name = args[1]
        if fixed_port(name, cfg) is not None:
            die(f"{name} is a fixed reservation: it cannot be freed")
        with ports_lock(cfg):
            ports_file(cfg)
            p = port_entry(cfg, name)
            if p is None:
                die(f"{name} is not in the registry")
            if instance_line(cfg, name):
                die(f"{name} is running (browser-handler stop {name} first)")
            _remove_entry(cfg, name)
        say(f"{name}: port {p} freed")
    else:
        die(USAGE)
    return 0
