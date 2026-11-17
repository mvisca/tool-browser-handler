"""Process tree, liveness and Claude Code agent detection (psutil). Functions take a `source`
(PsutilSource by default; tests pass a fake with the same methods)."""
import os
import shlex
import sys

import psutil

_GONE = (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess, OSError)


class PsutilSource:
    def pids(self):
        return psutil.pids()

    def is_alive(self, pid):
        return pid > 0 and psutil.pid_exists(pid)

    def ppid(self, pid):
        try:
            return psutil.Process(pid).ppid()
        except _GONE:
            return None

    def name(self, pid):
        try:
            return psutil.Process(pid).name()
        except _GONE:
            return ""

    def cmdline(self, pid):
        try:
            return psutil.Process(pid).cmdline()
        except _GONE:
            return []

    def cwd(self, pid):
        try:
            return psutil.Process(pid).cwd()
        except _GONE:
            return None

    def listen(self, pid):
        """[(ip, port)] of the pid's listening TCP sockets."""
        try:
            proc = psutil.Process(pid)
            # net_connections arrived in psutil 6.0; older versions only have connections().
            fn = getattr(proc, "net_connections", None) or proc.connections
            conns = fn(kind="tcp")
        except _GONE:
            return []
        return [(c.laddr.ip, c.laddr.port) for c in conns if c.status == psutil.CONN_LISTEN and c.laddr]

    def listeners(self):
        """[(pid, ip, port)] of every listening TCP socket we can see."""
        try:
            conns = psutil.net_connections(kind="tcp")
        except _GONE:  # macOS without root: per process
            return [(pid, ip, port) for pid in self.pids() for ip, port in self.listen(pid)]
        return [(c.pid, c.laddr.ip, c.laddr.port) for c in conns
                if c.status == psutil.CONN_LISTEN and c.laddr and c.pid]


_default = None


def default_source():
    global _default
    if _default is None:
        _default = PsutilSource()
    return _default


def _src(source):
    return source if source is not None else default_source()


def is_alive(pid, source=None):
    return _src(source).is_alive(pid)


def parent_pid(pid, source=None):
    return _src(source).ppid(pid)


def cmdline(pid, source=None):
    return _src(source).cmdline(pid)


def args_str(pid, source=None):
    """Command line as one string (like `ps -o args=`)."""
    return " ".join(_src(source).cmdline(pid))


def exe_name(pid, source=None):
    return _src(source).name(pid)


def cwd(pid, source=None):
    return _src(source).cwd(pid)


def parent_chain(pid, max_depth=24, source=None):
    """pid and its ancestors, nearest first; stops before pid <= 1 and on cycles."""
    src, out = _src(source), []
    p = pid
    while p and p > 1 and p not in out and len(out) < max_depth:
        out.append(p)
        p = src.ppid(p)
    return out


_DIRECT_EXT = (".exe", ".cmd", ".bat", ".com")


def script_argv(path, *args, platform=None, python=None):
    """argv that runs one of our Python scripts. Windows cannot execute a .py (or an extensionless script)
    directly (WinError 193), so there it goes through the interpreter."""
    path = str(path)
    if (platform or sys.platform) == "win32" and not path.lower().endswith(_DIRECT_EXT):
        return [python or sys.executable, path, *args]
    return [path, *args]


def split_command(cmd, platform=None, isfile=os.path.isfile, python=None):
    """Splits a configured command line (BROWSER_HANDLER_APPROVER). On Windows backslashes stay literal
    and, when the program is one of our scripts (an existing file that is not an .exe/.cmd), the
    interpreter is put in front."""
    if (platform or sys.platform) != "win32":
        return shlex.split(cmd)
    argv = [a[1:-1] if len(a) > 1 and a[0] == a[-1] and a[0] in "\"'" else a
            for a in shlex.split(cmd, posix=False)]
    if argv and isfile(argv[0]):
        return script_argv(argv[0], *argv[1:], platform="win32", python=python)
    return argv


def _basename(path):
    return path.replace("\\", "/").rsplit("/", 1)[-1]


_NOT_AGENT = ("--chrome-native-host", "mcp-serve", " mcp ", "--version", "--help", " daemon ", "--bg-pty-host")


def agent_type_of_cmd(comm, args=""):
    """'claude' for a Claude Code session process; '' for helpers, daemons or anything else."""
    if _basename(comm).lower() not in ("claude", "claude.exe"):
        return ""
    if any(s in args for s in _NOT_AGENT):
        return ""
    return "claude"


def agent_type_of_pid(pid, sessions_dir, source=None):
    """'claude' if the pid is a running session. A --bg-spare only counts with <sessions_dir>/<pid>.json."""
    src = _src(source)
    argv = src.cmdline(pid)
    args = " ".join(argv)
    if not args:
        return ""
    atype = agent_type_of_cmd(argv[0], args)
    if not atype:
        comm = src.name(pid)
        if comm:
            atype = agent_type_of_cmd(comm, args)
    if "--bg-spare" in args and not os.path.isfile(os.path.join(sessions_dir, f"{pid}.json")):
        atype = ""
    return atype


def agent_pid(start, root=False, *, env=None, sessions_dir, source=None):
    """(pid, 'claude') of the agent the caller hangs from, climbing from `start` (normally the parent pid).
    root=True keeps climbing and returns the outermost agent. None if no agent.
    BROWSER_HANDLER_TEST_AGENT (set, even empty) replaces the detection by that pid list."""
    env = os.environ if env is None else env
    src = _src(source)
    test = env.get("BROWSER_HANDLER_TEST_AGENT")
    test_pids = set(test.split()) if test is not None else None
    found = None
    for p in parent_chain(start, max_depth=24 if root else 8, source=src):
        if test_pids is not None:
            atype = "claude" if str(p) in test_pids else ""
        else:
            atype = agent_type_of_pid(p, sessions_dir, source=src)
        if atype:
            found = (p, atype)
            if not root:
                break
    return found
