"""Listening addresses, port owners and browsers launched with a debugging port."""
from .procs import _src


def format_addr(ip, port):
    """lsof style: 127.0.0.1:9222, [::1]:9222, *:9222 for the wildcard."""
    if ip in ("", "0.0.0.0", "::"):
        return f"*:{port}"
    if ":" in ip:
        return f"[{ip}]:{port}"
    return f"{ip}:{port}"


def is_loopback(addr):
    host = addr.rsplit(":", 1)[0]
    return host.startswith("127.") or host in ("[::1]", "localhost")


def listen_addrs(pid, source=None):
    return [format_addr(ip, port) for ip, port in _src(source).listen(pid)]


def port_owner(port, source=None):
    """pid listening on the TCP port (only processes we can inspect), or None."""
    src = _src(source)
    if hasattr(src, "listeners"):
        return next((pid for pid, _, p in src.listeners() if p == port), None)
    for pid in src.pids():
        if any(p == port for _, p in src.listen(pid)):
            return pid
    return None


def debug_pids(source=None):
    """Main browser processes (no --type= helpers) launched with --remote-debugging-port."""
    src, out = _src(source), []
    for pid in src.pids():
        args = " ".join(src.cmdline(pid))
        if "--remote-debugging-port" in args and "--type=" not in args:
            out.append(pid)
    return out
