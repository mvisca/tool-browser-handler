"""`doctor --report`: anonymized Markdown diagnosis to paste in a GitHub issue. Never includes environment
variables, tokens or profile contents; every line goes through redact()."""
import getpass
import glob
import json
import os
import platform
import re
import socket
import subprocess
from dataclasses import dataclass, field

from ..osl import browsers as osl_browsers
from .common import REPO
from .status import http_json

TAIL_LINES = 40
TAIL_BYTES = 64 * 1024
TLDS = "com|org|net|io|dev|app|co|edu|gov|local|lan|internal|corp|cloud|ai|xyz|info|me|us|uk|es|de|fr"

URL_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9+.-]*://[^\s'\"<>)\]]*")
LOCAL_URL_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*)://(?:[^/@\s]*@)?(127\.0\.0\.1|localhost)(:\d+)?(?=[/?#]|$)")
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
HOST_RE = re.compile(rf"\b(?:[A-Za-z0-9-]+\.)+(?:{TLDS})\b", re.I)
WIN_HOME_RE = re.compile(r"[A-Za-z]:(?:\\\\|\\|/)+Users(?:\\\\|\\|/)+[^\\/\n\"']+", re.I)
POSIX_HOME_RE = re.compile(r"(?<![\w.])/(?:Users|home)/[^/\s\"']+")
TILDE_RE = re.compile(r"(?<![\w.~])~(?=[/\\]|\s|$|['\")])")


@dataclass
class Ctx:
    home: str = ""
    user: str = ""
    sessions: list = field(default_factory=list)
    titles: list = field(default_factory=list)
    hostnames: list = field(default_factory=list)


def _home_forms(home):
    forms = {home, home.replace("\\", "/"), home.replace("/", "\\"), home.replace("\\", "\\\\")}
    return sorted((f for f in forms if len(f) > 1), key=len, reverse=True)


def redact(text, ctx):
    # Home first (a path may hold the username or session name); local URLs keep only scheme://host:port
    for f in _home_forms(ctx.home):
        text = text.replace(f, "<home>")
    text = WIN_HOME_RE.sub("<home>", text)
    text = POSIX_HOME_RE.sub("<home>", text)
    text = TILDE_RE.sub("<home>", text)
    kept = []

    def url(m):
        mm = LOCAL_URL_RE.match(m.group(0))
        if not mm:
            return "<url>"
        kept.append(f"{mm.group(1)}://{mm.group(2)}{mm.group(3) or ''}")
        return f"\x00{len(kept) - 1}\x00"

    text = URL_RE.sub(url, text)
    text = EMAIL_RE.sub("<email>", text)
    text = HOST_RE.sub("<host>", text)
    for h in sorted(ctx.hostnames, key=len, reverse=True):
        if h:
            text = re.sub(re.escape(h), "<host>", text, flags=re.I)
    if ctx.user:
        text = re.sub(rf"(?<![\w-]){re.escape(ctx.user)}(?![\w-])", "<user>", text, flags=re.I)
    for s in sorted(ctx.sessions, key=len, reverse=True):
        if s:
            text = text.replace(s, "<session>")
    for t in sorted(ctx.titles, key=len, reverse=True):
        if t:
            text = text.replace(t, "<title>")
    return re.sub("\x00(\\d+)\x00", lambda m: kept[int(m.group(1))], text)


def session_names(sessions_dir):
    names = []
    for f in glob.glob(os.path.join(glob.escape(sessions_dir), "*.json")):
        try:
            with open(f) as fh:
                n = json.load(fh).get("name")
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(n, str) and n:
            names.append(n)
    return names


def make_ctx(cfg, name="", home=None):
    home = home or os.path.expanduser("~")
    try:
        user = getpass.getuser()
    except Exception:
        user = ""
    user = user or os.path.basename(home.rstrip("/\\"))
    titles = []
    if name:
        from . import ports_cmd
        port = ports_cmd.port_entry(cfg, name)
        pages = http_json(port, "/json/list", timeout=2) if port else None
        titles = [p["title"] for p in pages or [] if isinstance(p, dict) and isinstance(p.get("title"), str)]
    hosts = {socket.gethostname(), platform.node()}
    hosts |= {h.split(".")[0] for h in hosts if "." in h}
    return Ctx(home=home, user=user, sessions=session_names(cfg.claude_sessions), titles=titles,
               hostnames=[h for h in hosts if len(h) > 2])


def version():
    try:
        with open(os.path.join(REPO, "pyproject.toml")) as f:
            m = re.search(r'^version\s*=\s*"([^"]+)"', f.read(), re.M)
        return m.group(1) if m else "unknown"
    except OSError:
        return "unknown"


def commit():
    try:
        r = subprocess.run(["git", "-C", REPO, "rev-parse", "--short", "HEAD"], capture_output=True, text=True,
                           timeout=5)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def os_version():
    if platform.system() == "Darwin":
        return f"macOS {platform.mac_ver()[0] or platform.release()}"
    return f"{platform.system()} {platform.release()}"


def tail(path, n=TAIL_LINES):
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - TAIL_BYTES))
            data = f.read().decode(errors="replace")
    except OSError:
        return None
    return data.splitlines()[-n:]


def build(cfg, name, doctor_text, ctx=None):
    ctx = ctx or make_ctx(cfg, name)
    sha = commit()
    out = ["# browser-handler report", "", "## Environment", "",
           f"- version: {version()}" + (f" ({sha})" if sha else ""),
           f"- OS: {os_version()}",
           f"- Python: {platform.python_version()}",
           f"- browsers installed: {', '.join(osl_browsers.installed_browsers()) or 'none'}",
           "", "## Doctor", "", "```", doctor_text.rstrip("\n"), "```", "", "## Logs"]
    logs = ([f"{name}.proxy.log", f"{name}.mcp-serve.log", f"{name}.browser.log"] if name else []) \
        + ["reap.log", "bootstrap.log"]
    for fn in logs:
        lines = tail(os.path.join(cfg.state_dir, fn))
        if lines is None:
            continue
        out += ["", f"### {fn} (last {TAIL_LINES} lines)", "", "```"] + lines + ["```"]
    return redact("\n".join(out) + "\n", ctx)
