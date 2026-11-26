"""Safe, reversible repairs for `doctor --fix`. Each returns (status, message) with status FIXED, SKIPPED or
FAILED, or None when there is nothing to do (so a second run prints nothing). Never resumes a pause, edits the
whitelist, removes port entries by hand or touches named profiles."""
import copy
import json
import os
import subprocess

from ..osl import procs
from . import instances as inst
from . import ports_cmd, sessions
from . import setup as setup_mod
from .common import SESSION_RE, matches
from .status import http_json

FIXED, SKIPPED, FAILED = "FIXED", "SKIPPED", "FAILED"
LABELS = {FIXED: "FIXED ", SKIPPED: "SKIP  ", FAILED: "FAIL  "}


def line(status, msg):
    return f"{LABELS[status]} {msg}"


# --- orphan session instances

def is_agent(cfg, pid, source=None, env=None):
    """Whether the pid is a live Claude Code session (BROWSER_HANDLER_TEST_AGENT replaces the detection)."""
    env = os.environ if env is None else env
    src = source if source is not None else procs.default_source()
    test = env.get("BROWSER_HANDLER_TEST_AGENT")
    if test is not None:
        return str(pid) in test.split()
    if not src.is_alive(pid):
        return False
    return bool(procs.agent_type_of_pid(pid, cfg.claude_sessions, source=src))


def session_names(cfg):
    """Ephemeral instances (<browser>.s<pid>) that are running or still have a profile or a port."""
    names = {n for n, *_ in inst.instances(cfg, read_only=True)} | {n for n, _ in ports_cmd.port_entries(cfg)}
    try:
        names |= set(os.listdir(cfg.data))
    except OSError:
        pass
    return sorted(n for n in names if matches(SESSION_RE, n))


def orphans(cfg, only=None, source=None, env=None):
    out = []
    for n in session_names(cfg):
        if only and n != only:
            continue
        if not is_agent(cfg, int(n.rsplit(".s", 1)[1]), source, env):
            out.append(n)
    return out


def repair_orphan(cfg, name):
    line_ = next((i for i in inst.instances(cfg, read_only=True) if i[0] == name), None)
    if os.path.isfile(cfg.paused):
        return SKIPPED, f"{name}: orphan instance left open (the human paused the model)"
    if line_ and line_[1]:
        st = http_json(line_[1], "/_browser-handler/state", timeout=2)
        pend = st.get("pending") if isinstance(st, dict) else None
        if isinstance(pend, list) and pend:
            return SKIPPED, f"{name}: orphan instance left open ({len(pend)} approval(s) pending)"
    try:
        sessions.drop_session(cfg, name)
    except Exception as e:
        return FAILED, f"{name}: could not close the orphan instance ({e})"
    return FIXED, f"{name}: closed orphan instance (owner is not a live Claude Code session)"


def repair_orphans(cfg, only=None, source=None, env=None):
    return [repair_orphan(cfg, n) for n in orphans(cfg, only, source, env)]


# --- logs, links, icon, settings

def repair_logs(cfg):
    def logs():
        try:
            return {f for f in os.listdir(cfg.state_dir) if f.endswith(sessions.LOG_SUFFIXES)}
        except OSError:
            return set()
    before = logs()
    try:
        sessions.prune_logs(cfg)
    except Exception as e:
        return FAILED, f"stale logs not deleted ({e})"
    gone = before - logs()
    return (FIXED, f"deleted {len(gone)} stale log(s)") if gone else None


def repair_cli_link(host):
    """Manual install only: in plugin mode the bootstrap owns the CLI link."""
    if host.plat == "windows" or os.path.exists(host.link) or setup_mod.plugin_installed(host.env, host.home):
        return None
    try:
        setup_mod.link_cli(host)
    except OSError as e:
        return FAILED, f"CLI link {host.link} not recreated ({e})"
    return FIXED, f"recreated CLI link {host.link}"


def repair_skill_link(host):
    """Manual install only: the plugin ships the skill, a link would load it twice."""
    dst = host.skill_link
    if os.path.exists(dst) or (os.path.lexists(dst) and not os.path.islink(dst)):
        return None
    if setup_mod.plugin_installed(host.env, host.home):
        return None
    try:
        setup_mod.link_skill(host)
    except OSError as e:
        return FAILED, f"skill link {dst} not recreated ({e})"
    if not os.path.exists(dst):
        return FAILED, f"skill link {dst} not recreated"
    return FIXED, f"recreated skill link {dst}"


def repair_icon(host):
    """Only called when doctor's icon check failed: autostart entry rewritten if missing or stale (the same
    one setup or the plugin bootstrap writes), else the icon started if it is not running."""
    try:
        what = setup_mod.ensure_icon(host)
    except (OSError, subprocess.SubprocessError) as e:
        return FAILED, f"icon not started ({e})"
    if what == "installed":
        return FIXED, "installed the icon autostart and started the icon"
    if what == "started":
        return FIXED, "started the icon"
    if what == "failed":
        return FAILED, "icon not started (launchctl refused the job)"
    if what == "no-gui":
        return SKIPPED, "icon not started (no display)"
    return None


def settings_missing(host):
    """True if the settings file lacks our hooks or permission rules (None if unreadable)."""
    try:
        with open(host.settings, encoding="utf-8") as f:
            cur = json.load(f)
    except FileNotFoundError:
        cur = {}
    except (OSError, ValueError):
        return None
    if not isinstance(cur, dict):
        return None
    want = setup_mod.edit_settings(copy.deepcopy(cur), "add", host.entry_point(), host.plat)
    try:
        for event, groups in want.get("hooks", {}).items():
            have = [h.get("command") for g in cur.get("hooks", {}).get(event, []) for h in g.get("hooks", [])]
            for g in groups:
                if any(h.get("command") not in have for h in g.get("hooks", [])):
                    return True
        for kind, rules in want.get("permissions", {}).items():
            if any(r not in cur.get("permissions", {}).get(kind, []) for r in rules):
                return True
    except (AttributeError, TypeError):
        return None
    return False


def repair_settings(host):
    if setup_mod.plugin_installed(host.env, host.home):
        return None  # the plugin provides the hooks; setup removes any duplicate
    miss = settings_missing(host)
    if miss is None:
        return FAILED, f"cannot read {host.settings}: hooks not checked"
    if not miss:
        return None
    try:
        setup_mod.claude_settings("add", host)
    except (OSError, ValueError) as e:
        return FAILED, f"settings hooks not added ({e})"
    return FIXED, f"added browser-handler hooks to {host.settings}"


def run(cfg, rep, instance=None, host=None, source=None, env=None):
    """Applies the repairs that apply, in order; with `instance`, only that instance's orphan repair.
    `rep` is the doctor Report of the first pass (rep.keys: failed checks by key)."""
    results = list(repair_orphans(cfg, instance, source, env))
    if not instance:
        host = host or setup_mod.Host()
        results.append(repair_logs(cfg))
        results.append(repair_cli_link(host))
        results.append(repair_skill_link(host))
        if "icon" in rep.keys:
            results.append(repair_icon(host))
        results.append(repair_settings(host))
    return [r for r in results if r]
