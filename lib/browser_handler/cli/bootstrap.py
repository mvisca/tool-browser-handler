"""`browser-handler bootstrap`: keeps a stable runtime (venv, current plugin root, version stamp) in the data dir.
Runs from the plugin's SessionStart hook before any venv exists, so it imports only the stdlib and
browser_handler.osl.{paths,browsers} (no psutil). Prints exactly one status line for the agent."""
import hashlib
import ntpath
import os
import posixpath
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, Optional

from ..osl import browsers, paths, platform_key

LOCK_STALE = 600  # s: a lock older than this belongs to a dead job
ICON_LOCK_STALE = 60  # s: same for the icon check
USAGE = "usage: browser-handler bootstrap"
INSTALLING = ("browser-handler: installing dependencies in the background (first run or update); "
              "browser tools work after /mcp or in the next session")


def _run(argv, log):
    """Runs argv, appending its output to the log file. Returns the exit code."""
    with open(log, "ab") as f:
        try:
            return subprocess.call(argv, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
        except OSError as e:
            f.write(f"{e}\n".encode())
            return 1


def _spawn(argv, log):
    """Detached background process (survives the hook that started it)."""
    f = open(log, "ab")
    kw = {"stdin": subprocess.DEVNULL, "stdout": f, "stderr": subprocess.STDOUT}
    if os.name == "nt":
        kw["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    try:
        subprocess.Popen(argv, **kw)
    finally:
        f.close()


@dataclass
class Deps:
    """What bootstrap touches outside the plugin root. Defaults are the real system."""
    env: Optional[dict] = None
    platform: Optional[str] = None
    home: Optional[str] = None
    root: str = ""  # plugin root in use (the running launcher's repo)
    run: Callable = _run  # (argv, log) -> exit code
    spawn: Callable = _spawn  # (argv, log) -> None
    which: Optional[Callable] = None
    pyver: tuple = field(default_factory=lambda: tuple(sys.version_info[:2]))
    now: Callable = time.time
    python: str = ""
    host: Optional[Callable] = None  # () -> setup.Host for this root (runs inside the venv)

    def __post_init__(self):
        import shutil
        self.env = os.environ if self.env is None else self.env
        self.plat = platform_key(self.platform)
        self.path = ntpath if self.plat == "windows" else posixpath
        if not self.root:
            from .common import REPO
            self.root = REPO
        self.python = self.python or sys.executable
        if self.which is None:
            self.which = lambda c: shutil.which(c, path=self.env.get("PATH"))

    def j(self, *a):
        return self.path.join(*a)

    @property
    def runtime(self):
        return paths.runtime_dir(self.env, self.plat, self.home)

    @property
    def venv(self):
        return self.j(self.runtime, "venv")

    @property
    def venv_python(self):
        sub = ("Scripts", "python.exe") if self.plat == "windows" else ("bin", "python")
        return self.j(self.venv, *sub)

    @property
    def lock(self):
        return self.j(self.runtime, "bootstrap.lock")

    @property
    def log(self):
        return self.j(paths.state_dir(self.env, self.plat, self.home), "bootstrap.log")

    def launcher(self):
        return os.path.join(self.root, "bin", "browser-handler")

    def make_host(self):
        if self.host:
            return self.host()
        from .setup import Host
        return Host(platform=self.platform, home=self.home, env=self.env, repo=self.root)


def compute_version(root):
    """pyproject version + hash of requirements.txt: a change in either means the venv is stale."""
    ver = "0"
    try:
        with open(os.path.join(root, "pyproject.toml"), encoding="utf-8") as f:
            m = re.search(r'^version\s*=\s*"([^"]+)"', f.read(), re.M)
        ver = m.group(1) if m else ver
    except OSError:
        pass
    try:
        with open(os.path.join(root, "requirements.txt"), "rb") as f:
            h = hashlib.sha256(f.read()).hexdigest()[:12]
    except OSError:
        h = "none"
    return f"{ver}+{h}"


def _read(p):
    try:
        with open(p, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return None


def _write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


def missing_prerequisites(d):
    """What is needed, as what it is (never how to install it)."""
    need = []
    if tuple(d.pyver) < (3, 10):
        need.append(f"Python ≥ 3.10 (running {d.pyver[0]}.{d.pyver[1]})")
    if not d.which("npx"):
        need.append("Node.js with npx on PATH")
    if not browsers.installed_browsers(env=d.env, platform=d.plat, home=d.home):
        need.append("a Chromium-based browser (Chrome, Brave or Chromium)")
    return need


def _acquire(d, lock=None, stale=LOCK_STALE):
    """mkdir is atomic: only one session wins. A lock older than `stale` seconds is removed first."""
    lock = lock or d.lock
    os.makedirs(d.runtime, exist_ok=True)
    for _ in range(2):
        try:
            os.mkdir(lock)
            return True
        except FileExistsError:
            try:
                age = d.now() - os.stat(lock).st_mtime
            except OSError:
                continue
            if age < stale:
                return False
            try:
                os.rmdir(lock)
            except OSError:
                return False
    return False


def _release(d, lock=None):
    try:
        os.rmdir(lock or d.lock)
    except OSError:
        pass


def _job(d):
    """Background worker: venv (if missing or stale), pip, finish step (links, tray) and version stamp."""
    version = compute_version(d.root)
    ok = False
    try:
        os.makedirs(os.path.dirname(d.log), exist_ok=True)
        if _read(d.j(d.runtime, "version")) != version or not os.path.exists(d.venv_python):
            cmd = [d.python, "-m", "venv"] + (["--system-site-packages"] if d.plat == "linux" else []) + [d.venv]
            if d.run(cmd, d.log) != 0:
                return 1
            req = os.path.join(d.root, "requirements.txt")
            if d.run([d.venv_python, "-m", "pip", "install", "-q", "-r", req], d.log) != 0:
                return 1
        if d.run([d.venv_python, d.launcher(), "bootstrap", "--finish"], d.log) != 0:
            return 1
        _write(d.j(d.runtime, "version"), version)
        ok = True
        return 0
    finally:
        _release(d)
        if not ok:
            try:
                with open(d.log, "a", encoding="utf-8") as f:
                    f.write("bootstrap: job failed\n")
            except OSError:
                pass


def _finish(d):
    """Runs inside the venv: CLI link to the current plugin root and tray autostart + relaunch."""
    from .setup import install_autostart, link_cli
    host = d.make_host()
    os.makedirs(host.state, exist_ok=True)
    link_cli(host)
    install_autostart(host)
    return 0


def _icon(d):
    """Background, inside the venv: the icon autostart points to this plugin root and the icon runs (one only).
    The lock keeps two sessions starting at once from each launching an icon."""
    lock = d.j(d.runtime, "icon.lock")
    if not _acquire(d, lock, ICON_LOCK_STALE):
        return 0
    try:
        from .setup import ensure_icon
        what = ensure_icon(d.make_host())
        if what in ("installed", "started", "failed"):
            print(f"bootstrap: icon {what}", flush=True)
        return 0
    finally:
        _release(d, lock)


def bootstrap(args, deps=None, out=print):
    d = deps or Deps()
    if args == ["--job"]:
        return _job(d)
    if args == ["--finish"]:
        return _finish(d)
    if args == ["--icon"]:
        return _icon(d)
    if args:
        print(USAGE, file=sys.stderr)
        return 2
    version = compute_version(d.root)
    current = _read(d.j(d.runtime, "current"))
    venv_ok = os.path.exists(d.venv_python)
    stamped = _read(d.j(d.runtime, "version")) == version
    if stamped and venv_ok and current == d.root:
        try:  # detached: the hook never waits for launchd or the process scan
            os.makedirs(os.path.dirname(d.log), exist_ok=True)
            d.spawn([d.venv_python, d.launcher(), "bootstrap", "--icon"], d.log)
        except OSError:
            pass
        out("browser-handler: ready")
        return 0
    need = missing_prerequisites(d)
    if need:
        out("browser-handler: needs " + "; ".join(need) + "; not found")
        return 0
    if not _acquire(d):
        out(INSTALLING if not (stamped and venv_ok) else "browser-handler: ready")
        return 0
    try:
        _write(d.j(d.runtime, "current"), d.root)
        d.spawn([d.python, d.launcher(), "bootstrap", "--job"], d.log)
    except OSError:
        _release(d)
        raise
    out("browser-handler: ready" if stamped and venv_ok else INSTALLING)
    return 0
