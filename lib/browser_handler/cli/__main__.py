"""Dispatcher: `browser-handler <command> [args]` → cli.<module>.<function>(args) -> exit code.
Modules are imported lazily, only for the command being run."""
import importlib
import os
import sys

from .common import die

HELP = """\
Development browser (Chrome, Brave or Chromium) behind a CDP proxy with human approval, 127.0.0.1 only.
Instance = browser + profile: "chrome" (default profile) or "chrome.<profile>". Fixed port per instance:
chrome 9222 · brave 9223 · chromium 9224; the others get the lowest free one in 9225-9231 once and keep
it (registry $STATE/ports; clean does not free it). Port in use → start fails, never tries another. Usage:
  browser-handler start [browser] [--profile P]     launch an instance (if already running, show the status)
  browser-handler stop [instance|--all]             close it (no name: the only one running)
  browser-handler status [--json]     instances, pause, pending + other browsers with a debugging port
  browser-handler pause | resume      human in control: the proxy rejects every command / lets them through again
                                  (resume asks the confirmation challenge; without it, nothing changes)
  browser-handler whitelist [list|add M|rm M] [--site ORIGIN]   CDP methods approved without asking (M: Domain.method[*]);
                                  add asks the confirmation challenge
  browser-handler actions [n]         last n actions (20); whitelisted calls grouped per second
  browser-handler use [browser]       show or set the default browser
  browser-handler list                supported browsers and which ones are installed
  browser-handler log [n]             last lines of the most recent browser log
  browser-handler clean [name]        delete that profile, or all (closes the instance using it first)
  browser-handler ports [list|add I P|rm I]   port registry: list, assign by hand (P in 9225-9231),
                                  free (not the fixed reservations nor a running instance)
  browser-handler sessions            registered Claude Code sessions (the live ones)
  browser-handler restart-session [--pid P] [--color C] [--when-idle]   close a Claude Code session started from the
                                  shell wrapper (SIGTERM, never kill) and let the wrapper reopen it with --resume in the
                                  same pane with color C (default: the frame color of its browser instance). Without
                                  --pid, the calling session. --when-idle: now if idle, else after the current turn
  browser-handler mcp [on|off] [dir] [--instance NAME]
                                  register/remove the MCP in project dir (default: cwd), Claude Code local
                                  scope (~/.claude.json): without --instance, browser-handler against the port
                                  of the default browser (chrome 9222, brave 9223…); with --instance,
                                  browser-handler-<name with . → -> against its port from the registry
                                  (the registered server is mcp-serve: it starts the instance if not running)
  browser-handler mcp-serve [--instance NAME]   (internal) stdio MCP server: starts the instance in the
                                  background if not running and execs chrome-devtools-mcp. Without --instance,
                                  one ephemeral instance per agent session: <browser>.s<agent pid>
                                  (free port in 9225-9231, freed when the session closes; if the agent
                                  cannot be identified, the default instance)
  browser-handler doctor [--instance NAME] [--fix]   diagnosis (read-only unless --fix): one OK/FAIL/WARN line per
                                  check (browser, npx, proxy, /json/version, pause, pending,
                                  cwd MCP, icon) and what to do on each FAIL. Without --instance, the one of the
                                  calling session if running, otherwise the default. Exits 1 on any FAIL. --fix applies the safe repairs (orphan
                                  instances, stale logs, CLI/skill links, icon, settings hooks), prints one FIXED/SKIP/FAIL
                                  line each and exits 0 when no FAIL remains; it never resumes, edits the whitelist or
                                  deletes named profiles
  browser-handler doctor --report [--output FILE]   anonymized Markdown report (versions, doctor lines, log tails; no
                                  paths, user, sessions, URLs or titles) to paste in a bug report; not combinable with --fix
  browser-handler bootstrap           (plugin hook, internal) keep the stable runtime in the data dir: venv, current plugin
                                  root, version stamp; installs in the background when missing or outdated; prints one status line
  browser-handler -h | --help         this help
Claude Code hooks (read the hook JSON from stdin):
  browser-handler session-start       register the session
  browser-handler session-end         remove it and close its session instance (profile and port); if it was
                                      the last one (and not /clear): stop --all + clean, in the background
  browser-handler user-prompt         mark the session busy (UserPromptSubmit)
  browser-handler turn-end            mark it idle and run a pending restart-session --when-idle (Stop)
Session instances whose agent is gone are collected by mcp-serve, start and status.
Browsers: chrome · brave · chromium. Default: the one chosen with `use` if still installed; with no choice,
  the only one installed. If several are installed, one must be chosen: start, mcp-serve and doctor fail listing
  the installed ones and a recommended one (not the user's usual browser), and the session-start hook tells the agent.
status exit code: 0 some instance active · 3 stopped · 2 a port is exposed outside loopback.
Variables: BROWSER_HANDLER (browser), BROWSER_HANDLER_BIN (explicit binary),
  BROWSER_HANDLER_STATE_DIR (~/.local/state/browser-handler), BROWSER_HANDLER_DATA_DIR (~/.local/share/browser-handler),
  BROWSER_HANDLER_MCP_VERSION (chrome-devtools-mcp version, 1.11.0),
  BROWSER_HANDLER_PORT_BASE (tests only: shifts the 9222-9231 range),
  BROWSER_HANDLER_TEST_AGENT (tests only: pid(s) that count as agent, space-separated),
  BROWSER_HANDLER_CLAUDE_JSON (~/.claude.json; read by doctor),
  BROWSER_HANDLER_CLAUDE_SESSIONS (~/.claude/sessions: name of each session; read by status and the proxy),
  BROWSER_HANDLER_INSTALLED and BROWSER_HANDLER_HABITUAL (tests only: installed browsers and the usual one).
"""

# Command names of the bash CLI (plus setup/uninstall). Each function receives the arguments after
# the command name (list[str]) and returns the exit code (None counts as 0).
COMMANDS = {
    "start": ("browser_handler.cli.instances", "start"),
    "stop": ("browser_handler.cli.instances", "stop"),
    "clean": ("browser_handler.cli.instances", "clean"),
    "use": ("browser_handler.cli.instances", "use"),
    "list": ("browser_handler.cli.instances", "list_cmd"),
    "log": ("browser_handler.cli.instances", "show_log"),
    "pause": ("browser_handler.cli.state", "pause"),
    "resume": ("browser_handler.cli.state", "resume"),
    "whitelist": ("browser_handler.cli.state", "whitelist"),
    "actions": ("browser_handler.cli.state", "actions"),
    "ports": ("browser_handler.cli.ports_cmd", "ports"),
    "sessions": ("browser_handler.cli.sessions", "sessions"),
    "session-start": ("browser_handler.cli.hooks", "session_start"),
    "session-end": ("browser_handler.cli.hooks", "session_end"),
    "user-prompt": ("browser_handler.cli.hooks", "user_prompt"),
    "turn-end": ("browser_handler.cli.hooks", "turn_end"),
    "restart-session": ("browser_handler.cli.restart", "restart_session"),
    "_reap": ("browser_handler.cli.hooks", "reap"),
    "status": ("browser_handler.cli.status", "status"),
    "doctor": ("browser_handler.cli.doctor", "doctor"),
    "mcp": ("browser_handler.cli.mcp", "mcp"),
    "mcp-serve": ("browser_handler.cli.mcp", "mcp_serve"),
    "bootstrap": ("browser_handler.cli.bootstrap", "bootstrap"),
    "setup": ("browser_handler.cli.setup", "setup"),
    "uninstall": ("browser_handler.cli.setup", "uninstall"),
}


def _utf8_streams():
    """Windows consoles default to a legacy code page that mangles the '·' and '→' in our output."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def main(argv=None):
    if os.name == "nt":
        _utf8_streams()
    argv = sys.argv[1:] if argv is None else list(argv)
    cmd = argv[0] if argv and argv[0] else "status"
    if cmd in ("-h", "--help"):
        sys.stdout.write(HELP)
        return 0
    if cmd not in COMMANDS:
        die(f"unknown command: {cmd} (see browser-handler --help)")
    mod_name, func = COMMANDS[cmd]
    try:
        mod = importlib.import_module(mod_name)
    except ModuleNotFoundError as e:
        if e.name != mod_name:
            raise
        print(f"browser-handler: {cmd}: not implemented in the Python CLI yet", file=sys.stderr)
        return 1
    rc = getattr(mod, func)(argv[1:])
    return 0 if rc is None else rc


if __name__ == "__main__":
    sys.exit(main())
