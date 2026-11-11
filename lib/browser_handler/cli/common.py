"""Shared by every command: output helpers, constants and the env-derived configuration."""
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from ..osl import paths

REPO = str(Path(__file__).resolve().parents[3])
BROWSERS = ("chrome", "brave", "chromium")
METHOD_RE = re.compile(r"[A-Z][A-Za-z]+\.[A-Za-z]+\*?")  # same as gate.py
PROFILE_RE = re.compile(r"[a-z0-9][a-z0-9_-]*")
INST_RE = re.compile(r"(chrome|brave|chromium)(\.[a-z0-9][a-z0-9_-]*)?")
SESSION_RE = re.compile(r"(chrome|brave|chromium)\.s[0-9]+")  # ephemeral instance of an agent session
REAP_GRACE = 5  # s to wait after the last session (covers a quick restart)
LOG_DAYS = 3  # logs of stopped instances are deleted after this many days
MENUBAR_LABEL = "io.github.mvisca.browser-handler-menubar"
CDM_DEFAULT = "1.11.0"


def matches(regex, s):
    """Whole-string match (the bash `grep -Eq '^…$'` checks, without its per-line leniency)."""
    return regex.fullmatch(s or "") is not None


def say(msg):
    print(f"browser-handler: {msg}", flush=True)


def die(msg, code=1):
    sys.stdout.flush()
    print(f"browser-handler: {msg}", file=sys.stderr, flush=True)
    sys.exit(code)


def json_str(s):
    """Quoted string escaping only \\ and " (same output as the bash version)."""
    return '"' + (s or "").replace("\\", "\\\\").replace('"', '\\"') + '"'


def env_get(name, default="", env=None):
    """Value of the variable; unset or empty → default (bash ${VAR:-default})."""
    return (os.environ if env is None else env).get(name) or default


@dataclass
class Config:
    port_base: int
    port: int  # chrome; brave +1, chromium +2
    extra_first: int  # extra instances
    port_last: int
    data: str
    state_dir: str
    inst_dir: str  # <name>.json, written by the proxy when ready
    pidfile: str  # previous version: "<pid> <browser>" (only for migration)
    default_file: str
    log: str  # previous version
    paused: str
    whitelist: str
    ports_file: str  # "<instance> <port>" per line
    actions: str
    sessions: str  # one file per Claude Code session: "<claude pid> <type> <cwd>"
    claude_json: str
    claude_sessions: str
    cdm_version: str
    repo: str = REPO


def load_config(env=None):
    env = os.environ if env is None else env
    base = env_get("BROWSER_HANDLER_PORT_BASE", "9222", env)
    if not base.isdigit() or not base.isascii():
        die("invalid BROWSER_HANDLER_PORT_BASE")
    base = int(base)
    st = paths.state_dir(env=env)
    j = os.path.join
    return Config(
        port_base=base, port=base, extra_first=base + 3, port_last=base + 9,
        data=paths.data_dir(env=env), state_dir=st, inst_dir=j(st, "instances"), pidfile=j(st, "pid"),
        default_file=j(st, "browser"), log=j(st, "browser.log"), paused=j(st, "paused"),
        whitelist=j(st, "whitelist"), ports_file=j(st, "ports"), actions=j(st, "actions.jsonl"),
        sessions=j(st, "sessions"), claude_json=paths.claude_json(env=env),
        claude_sessions=paths.claude_sessions(env=env),
        cdm_version=env_get("BROWSER_HANDLER_MCP_VERSION", CDM_DEFAULT, env),
    )


def fixed_port(name, cfg):
    """Fixed reservation of a default instance (chrome/brave/chromium), else None."""
    return cfg.port_base + BROWSERS.index(name) if name in BROWSERS else None


def inst_browser(name):
    return name.split(".", 1)[0]


def inst_profile(name):
    return name.split(".", 1)[1] if "." in name else "default"
