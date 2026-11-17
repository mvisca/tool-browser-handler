"""Human control: pause, resume, whitelist and the actions log."""
import json
import os

from .. import logrotate, security, watch
from ..gate import Whitelist, split_key
from .common import METHOD_RE, die, load_config, matches, say


def pause(args):
    cfg = load_config()
    os.makedirs(cfg.state_dir, exist_ok=True)
    open(cfg.paused, "a").close()
    say("PAUSED: the proxy rejects every command (browser-handler resume to continue)")
    return 0


def require_challenge(what):
    """Exit 1 unless the human passes the confirmation challenge (no GUI: refused)."""
    result = security.confirm("Confirm it is you", what)
    if result != "ok":
        die(f"{what} needs the confirmation challenge ({result}); nothing changed")


def resume(args):
    cfg = load_config()
    if os.path.exists(cfg.paused):
        require_challenge("resume")
    watch.mark_resume(cfg.state_dir)
    try:
        os.remove(cfg.paused)
    except FileNotFoundError:
        pass
    say("resumed")
    return 0


def whitelist(args):
    cfg = load_config()
    args = list(args)
    site = None
    if "--site" in args:
        i = args.index("--site")
        if i + 1 >= len(args) or not args[i + 1]:
            die("--site needs an origin (e.g. https://example.com)")
        site = args[i + 1]
        del args[i:i + 2]
    action = args[0] if args and args[0] else "list"
    m = args[1] if len(args) > 1 else ""
    seed = os.path.join(cfg.repo, "share", "whitelist.seed")
    if action == "list":
        for x in Whitelist(cfg.whitelist, seed).list():
            method, s = split_key(x)
            print(f"{method}\t{s or 'any site'}")
    elif action in ("add", "rm"):
        if not matches(METHOD_RE, m):
            die(f"invalid method: '{m}' (format Domain.method, wildcard * only at the end)")
        wl = Whitelist(cfg.whitelist, seed)
        label = f"{m} on {site}" if site else m
        if action == "add":
            require_challenge(f"whitelist add {label}")
            try:
                added = wl.add(m, site)
            except ValueError as e:
                die(str(e))
            print(f"{label} added" if added else f"{label} already present")
        else:
            try:
                removed = wl.remove(m, site)
            except ValueError as e:
                die(str(e))
            if not removed:
                die(f"{label} is not in the whitelist")
            print(f"{label} removed")
    else:
        die("usage: browser-handler whitelist [list|add <method> [--site ORIGIN]|rm <method> [--site ORIGIN]]")
    return 0


def actions(args):
    cfg = load_config()
    n = args[0] if args and args[0] else "20"
    if not (n.isascii() and n.isdigit()):
        die("usage: browser-handler actions [n]")
    if not os.path.isfile(cfg.actions) and not logrotate.rotated_files(cfg.actions):
        say("no actions yet")
        return 0
    for line in logrotate.read_tail(cfg.actions, int(n)):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if isinstance(e, dict):
            count = f" x{e['count']}" if e.get("count", 1) != 1 else ""
            print(e.get("ts", "?"), e.get("instance", "?"), e.get("decision", "?"), e.get("method", "?") + count)
    return 0
