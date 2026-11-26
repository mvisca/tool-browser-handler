# browser-handler

Development browser for Claude Code to drive over CDP (Chrome DevTools
Protocol), with its own profiles, human approval of every action and
automatic cleanup.

- Browsers: **Chrome, Brave and Chromium**.
- Each instance runs behind a local proxy: the browser does not open its own
  CDP port; the proxy is the only entry point and listens only on `127.0.0.1`.
- Every command from the model goes through the whitelist or a system dialog
  (N/Y/A); everything is logged.
- Deterministic pause: while paused, the proxy rejects every command.
- One ephemeral instance per agent session, with a single MCP server.
- Optional named profiles, each with its own fixed port.
- `doctor`: diagnostics when a tool fails; `doctor --fix` applies the safe repairs.
- macOS, Linux and Windows: same commands and output.
- Tray icon (menu bar on macOS): instances, pause, pending approvals and any
  other debugging port on the machine.
- Profile cleanup when the last Claude Code session closes.

Human control design: `HUMAN-CONTROL.md` (SPEC-001 in feinai).
Diagram: `docs/arquitectura.mmd`.

## Installation

Needs Python ≥ 3.10, Node.js with `npx` (for the MCP server) and Chrome,
Brave or Chromium. What is missing is reported as what is needed.

**macOS and Linux:**

```bash
~/code/setup/tool-browser-handler/install.sh              # install or update
~/code/setup/tool-browser-handler/install.sh --uninstall  # uninstall
```

`install.sh` is a thin wrapper: it creates the repo's `.venv` (uv, else
`python3`), installs `requirements.txt` and runs `browser-handler setup`, which
does the actual install. On Linux the venv is created from the system
`python3` with `--system-site-packages`, so the tray icon can use the
system's PyGObject (GTK); without it `setup` warns and everything else works.

**Windows** (PowerShell, from the repo):

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pip install -e .        # creates the browser-handler.exe shim
.venv\Scripts\browser-handler setup              # uninstall: browser-handler uninstall
```

`browser-handler setup` installs:

| Piece | macOS | Linux | Windows |
|---|---|---|---|
| CLI `browser-handler` | link in `~/.local/bin` | link in `~/.local/bin` | `.venv\Scripts\browser-handler.exe` |
| Icon at login | LaunchAgent `io.github.mvisca.browser-handler-menubar` | `~/.config/autostart/browser-handler-tray.desktop` | `HKCU\…\CurrentVersion\Run` value |
| Skill | link at `~/.claude/skills/browser-handler` | same | same (needs permission to create symlinks) |
| `SessionStart` / `SessionEnd` hooks and `allow` / `ask` permissions | `~/.claude/settings.json` | same | same |

The hooks call the installed CLI by absolute path. On install or update it
relaunches the icon, so that it uses the new code. It also migrates older
installs (bash CLI, `chrome-dev`, `browser-dev`).

`browser-handler uninstall` (or `install.sh --uninstall`) removes the link,
the autostart entry, the running icon, the hooks and the permissions; it
keeps the profiles, the state and the `.venv`.

### Browsers searched

In this order of locations; the first installed of Chrome, Brave, Chromium
is listed first.

| OS | Locations |
|---|---|
| macOS | `/Applications`, `~/Applications` (`.app` bundles), then `PATH` |
| Linux | `PATH` (`google-chrome`, `google-chrome-stable`, `brave-browser`, `brave`, `chromium`, `chromium-browser`), `~/.local/bin`, `/snap/bin`, flatpak exports (`/var/lib/flatpak/exports/bin`, `~/.local/share/flatpak/exports/bin`), AppImages in `~/Applications` and `~/.local/bin` |
| Windows | `%ProgramFiles%`, `%ProgramFiles(x86)%`, `%LOCALAPPDATA%` (`Google\Chrome`, `BraveSoftware\Brave-Browser`, `Chromium`) |

The user's habitual browser (avoided when recommending one) comes from
LaunchServices (macOS), `xdg-settings get default-web-browser` (Linux) or the
https UserChoice (Windows).

### Approval dialog and icon per OS

| OS | Dialog | Icon |
|---|---|---|
| macOS | native dialog | menu bar (AppKit): text next to the icon, colored session dots |
| Linux | zenity, else kdialog, else tkinter | tray (pystray, AppIndicator or GTK 3 via PyGObject); optional: without a tray everything else works |
| Windows | tkinter (bundled with Python) | notification area (pystray) |

## Commands

```bash
browser-handler start [browser] [--profile P]     # launches an instance (if already running, shows the status)
browser-handler stop [instance|--all]             # closes it (no name: the only one running)
browser-handler status [--json]                   # instances, pause, pending approvals and other debugging ports
browser-handler pause | resume                    # human in control / the model acts again
browser-handler whitelist [list|add M|rm M] [--site ORIGIN]  # CDP methods approved without asking
browser-handler actions [n]                       # last n actions from the log (20)
browser-handler use [browser]                     # shows or sets the default browser
browser-handler list                              # supported and installed browsers
browser-handler log [n]                           # log of the most recent browser
browser-handler clean [name]                      # deletes that profile, or all of them
browser-handler ports [list|add I P|rm I]         # port registry
browser-handler sessions                          # registered Claude Code sessions
browser-handler mcp [on|off] [dir] [--instance N] # browser MCP in a project
browser-handler doctor [--instance N] [--fix]      # diagnostics (OK/FAIL/WARN); --fix repairs
browser-handler --help                            # full help
```

Default browser: the one the user chose with `use` (or in the icon, "Navegador
por defecto"), as long as it is still installed. With no choice and a single
browser installed, that one is used. With several, the user chooses:
`start`, `mcp-serve` and `doctor` fail with the installed browsers and a
recommended one (one that is not the user's habitual browser, so the
development profile is not mixed up with the personal one), and the
session-start hook tells the agent so it can ask. After choosing, the MCP
server is reconnected with `/mcp` or in the next session. Any Chromium-compatible binary can be
used with `BROWSER_HANDLER_BIN=<path> browser-handler start <name>`.

`status` exits with 0 (some instance active), 3 (stopped) or 2 (some
debugging port exposed outside loopback).

### doctor

`browser-handler doctor [--instance N]` checks an instance and, without
`--fix`, changes nothing: it does not start, stop or delete. It reads the state, the proxy,
the action log, `~/.claude.json` and the cwd's `.mcp.json`; it does not run
`claude`.

- Without `--instance`: the instance of the session invoking it, if running;
  otherwise, the default one.
- One line per check: browser installed, `npx`, proxy alive,
  `/json/version` in ≤ 2 s, pause, pending approvals (with the method),
  `requested` requests without a decision in the log, MCP registered in the
  cwd and icon running.
- `OK` fine · `FAIL … → <action>` what to do · `WARN` informational.
- Exits with 1 if there is any `FAIL`; otherwise, with 0.

`browser-handler doctor --fix` runs the checks, applies the safe, reversible
repairs, and checks again. One line per repair: `FIXED`, `SKIP` (with the
reason) or `FAIL`; exit 0 when no `FAIL` remains. Repairs: close orphan
session instances (owner dead or not a Claude Code session) with no pending
approvals and release their ports, delete stale logs, recreate the CLI and
skill links (manual install only: the plugin ships the skill), reinstall the
icon autostart if it is missing or stale (launchd / XDG autostart / HKCU Run)
and start the icon if it is stopped. It never
resumes a pause, edits the whitelist, removes port entries or cleans named
profiles; those remain the user's. A second run does nothing.

## Reporting problems

`browser-handler doctor --report [--output FILE]` prints (or writes) a Markdown
report for an issue: version/commit, OS, browsers installed, the `doctor`
results and the tail of the relevant logs. It is anonymized: home paths,
usernames, session names, URLs/hostnames and tab titles are redacted. Nothing
is sent anywhere. When `doctor` shows a failure the skill does not cover, or
you suggest an improvement, the agent drafts an issue from the report, searches
open issues first and asks for your approval before running `gh issue create`
on `mvisca-tfs/tool-browser-handler`. Without `gh`, open
<https://github.com/mvisca-tfs/tool-browser-handler/issues/new> and paste the
report.

## Instances and profiles

Instance = browser + profile. `start chrome` uses the `default` profile
(instance `chrome`); `start chrome --profile admin` creates the instance
`chrome.admin` with its own profile. Profiles: lowercase, digits, `_` and `-`.

### Per-session instance

- Each Claude Code agent session has its own instance:
  `<default browser>.s<agent pid>`, e.g. `brave.s4821`. It is started by
  `mcp-serve` without `--instance`.
- It is ephemeral: new profile (no logins) and the lowest free port in
  9225–9231. When the session closes it is stopped, its profile is deleted
  and its port is released.
- Up to 7 sessions at once (minus the ports taken by named profiles).
  Without a free port, `mcp-serve` fails with `no ports left for
  session <pid> …` on stderr and in its log.
- Session instances whose agent is no longer alive (orphans) are collected
  in `mcp-serve`, `start`, `status` and when a session closes. In addition,
  the proxy checks every 5 s that the owning agent is still alive: if it died
  (e.g. `kill -9`), it closes the browser and runs the same cleanup.
- Subagents inherit the parent session's server: they share its instance. A
  child agent in another process (`claude -p`, in the background) does not
  open a browser either: it uses its root agent's instance.
- Tab 1 shows the owning session's name (`/rename`, from
  `~/.claude/sessions/<pid>.json`; if there is none, the folder) in an `h1`.
  The proxy serves it at `/_browser-handler/owner`: it reloads every minute
  and revalidates the name every 5 s. It is hidden from CDP clients (it does
  not appear in `/json/list` or in `Target.getTargets`; closing it or
  attaching to it gives an error). The menu bar shows the same name next to
  the instance and the session.
- The window frame (tab strip and toolbar) takes the session's Claude Code
  color at launch, as a Chrome theme written into the profile. A session
  without `/color` gets a free color (one no other open session browser
  uses), and tab 1 offers a button to copy the `/color <name>` command to
  paste into the session, or shows "Synced with the session" when both match. Chrome cannot
  change the theme while it runs: a later `/color` applies on the next
  browser launch. Verified on Chrome 158 and Brave 158.1.100 (macOS) and
  Chromium 156 (Ubuntu 24.04).
- If `mcp-serve` cannot identify the agent, it uses the browser's default
  instance and notes it in `<instance>.mcp-serve.log`.
- Named profiles (`chrome.admin`) stay the same: they are shared across
  sessions and keep their port.

`start` launches `browser-handler-proxy`, which in turn launches the browser
as a child process with `--remote-debugging-pipe` and serves CDP on
`127.0.0.1:<port>`. Proxy and browser are born and die together; `stop`
closes the proxy and the proxy closes the browser.

## Ports

| Instance | Port |
|---|---|
| `chrome` | 9222 (fixed) |
| `brave` | 9223 (fixed) |
| `chromium` | 9224 (fixed) |
| Named profiles (`chrome.admin`, …) | 9225–9231, fixed |
| Sessions (`brave.s4821`, …) | 9225–9231, released on close |

- Registry: `~/.local/state/browser-handler/ports` (`<instance> <port>`).
- A named profile gets, on its first `start`, the lowest free port in the
  registry and keeps it: `clean` does not release it; only `ports rm` does.
- A session instance takes the lowest free one and releases it on close.
- Port taken by another process → `start` fails. It does not try another
  port.
- Existing profile without an entry in the registry (registry deleted or
  released) → `start` fails and asks to assign it once with
  `ports add <instance> <port>`.

```bash
browser-handler ports                      # registry; marks running instances
browser-handler ports add chrome.admin 9226
browser-handler ports rm chrome.admin      # not the fixed ones nor a running instance
```

## Command approval

Every command from the model to the browser goes through the proxy:

1. **Pause** active → rejected ("human in control (paused)"), including whitelisted
   ones.
2. Method in the **whitelist** (for this site, or an entry without a site) → passes.
   The site is the origin (scheme + host + port) from the command's own `origin`/`url`
   or the current URL of the page it targets.
3. Everything else → system dialog in plain language: what the assistant wants to do,
   what it means, the **control granted** (■□□ LOW looks, ■■□ MEDIUM acts in the page,
   ■■■ HIGH touches your data or computer or runs code), the browser instance and the
   technical method at the bottom:
   - **N — Deny**: the model receives "denied by the human".
   - **Y — Only this time**.
   - **A — For 5 days / 1 day / Until removed**: adds the method to the whitelist for that
     long, **on that site only** (the dialog says "on example.com only" and the button names
     the site; navigating the same tab to another site asks again). Browser-level commands
     with no site are remembered for any site. Permissions, downloads and files are never remembered: no A button.
   - No answer within 120 s: denies (live countdown on macOS and tkinter; a fixed line on
     zenity, kdialog and the AppleScript fallback).
   - Commands without a specific explanation (generic text or unrecognized, shown as HIGH)
     are logged once per method in `~/.local/state/browser-handler/uncovered.md`; add them
     to `lib/browser_handler/catalog.py` and tick them.

Dialogs come up one at a time; repeated requests for the same method wait
for the same answer. Events from the browser to the model do not go through
approval.

### Whitelist

- File: `~/.local/state/browser-handler/whitelist`, one entry per line:
  `Domain.method` (any site) or `Domain.method@origin` (that exact site only, e.g.
  `Runtime.evaluate@https://example.com`). Wildcard only at the end of the method:
  `Network.get*`. Entries without a site (older files, the seed) keep meaning "any site".
  If the site cannot be resolved, only entries without a site match. Editable by
  hand; the proxy rereads it when it changes.
- It is created from `share/whitelist.seed`: enabling domains, targets and
  sessions, and reads (DOM and accessibility trees, network bodies).
  Navigating, input, evaluating JS and screenshots require approval.
- `whitelist list` prints each entry with its site (`any site` when unscoped);
  `whitelist add|rm M --site https://example.com` scopes the entry (without `--site`
  it is the any-site entry). Both validate the method format.

### Action log

`~/.local/state/browser-handler/actions.jsonl`, one line per command with
instance, client, method, site (when known), parameters (summarized) and decision:

| Decision | Meaning |
|---|---|
| `whitelist` | passed through the whitelist |
| `Y` / `A` / `N` | human's answer |
| `timeout` | no answer within 120 s (denied) |
| `paused` | rejected by the pause |
| `requested` | arrived and is waiting for the human (written before the dialog) |
| `cancelled` | the client disconnected while waiting |

`browser-handler actions [n]` shows the latest ones.

## Pause

`browser-handler pause` or "Pause the model" in the icon. While paused,
every command receives "human in control (paused)" and the human uses the browser
window. `resume` (or "Resume the model") lets commands through again. The
pause is global: it affects all instances.

## Icon

macOS (menu bar):

| In the bar | Meaning |
|---|---|
| Dim ladybug | No debugging port open |
| Ladybug + `:9222 :9225` | Active instances (and other debugging ports on loopback) |
| `⏳N` | N pending approvals |
| Pause + `PAUSED` | Model paused |
| Triangle + `EXPOSED` | Some browser (own or foreign) listens outside `127.0.0.1` |

Linux and Windows (tray): trays show no text next to the icon, so the icon
carries the state and the tooltip the details (state, ports, pending
approvals).

| Icon | Meaning |
|---|---|
| Gray ladybug | No browser open |
| Red ladybug + blue badge with a number | That many browsers open |
| Orange pause badge | Model paused |
| Yellow warning triangle | Some browser listens outside `127.0.0.1` |
| Gray `?` badge | State unreadable |

Session colors show as colored emoji dots in the menu (Windows, and Linux
with a color emoji font); on Linux without one, no dot.

The menu keeps only the essentials at the top: one line per open browser,
named after its Claude Code session (with its color; the project too if the
name does not contain it), with port, tabs and pending approvals, and a submenu
with the tabs (choosing one brings that browser and tab to the front) and Stop;
other browsers with a debugging port, if any; and Pause/Resume the model. The
rest lives under More: Start (per browser), Default browser, Clean profiles
(with confirmation and sizes), View actions, View log and Exit. The menu is
built when it opens, so submenus open without delay.

When the state cannot be read or `status --json` reports problems, a Repair
item appears at the top of the menu: it runs `doctor --fix` and shows the
result.

## MCP

```bash
browser-handler mcp on [dir]                          # registers the MCP in dir (default: cwd); recommended
browser-handler mcp on [dir] --instance chrome.admin  # MCP of a named profile
browser-handler mcp off [dir] [--instance N]          # removes it
browser-handler mcp [dir] [--instance N]              # status
```

- Registers with Claude Code local scope (`~/.claude.json`, per project) the
  server `<repo>/bin/browser-handler mcp-serve [--instance N]`, based on
  `mcp/browser-handler.mcp.json`. It does not create files in the project.
- Server name: `browser-handler` without `--instance`;
  `browser-handler-<instance with . → ->` with it (e.g.
  `browser-handler-chrome-admin`). Tools: `mcp__<server>__*` after reopening
  Claude Code.
- `mcp-serve` starts the instance in the background if it is not running and
  execs `chrome-devtools-mcp` against its port: no manual `start` needed.
  Startup errors: `~/.local/state/browser-handler/<instance>.mcp-serve.log`.
- Without `--instance` (the recommended way): a single `browser-handler`
  server and one instance per session (see «Per-session instance»). The
  browser is resolved when the server starts (it follows `use`).
- Pinned version: `npx -y chrome-devtools-mcp@1.11.0`. Another version with
  `BROWSER_HANDLER_MCP_VERSION=<version>`.
- `mcp on --instance` requires the instance to have a port in the registry:
  `start` once or `ports add`.
- Projects registered with the previous definition (`chrome-devtools-mcp`
  directly against 9222): repeat `mcp on`.

### Several agents with separate profiles

- Different sessions no longer share a browser: each one has its instance.
- Subagents share the main session's MCP servers: by default, they all use
  that session's instance. Each one in its own tab.
- One named profile per agent (optional): one MCP per instance (`mcp on --instance chrome.qa`,
  `mcp on --instance chrome.admin`) and each custom agent
  (`.claude/agents/*.md`) restricted in `tools` to those of its server
  (`mcp__browser-handler-chrome-qa__navigate_page`, …). An agent without
  `tools` inherits all of them, including those of the other servers.
- Dialogs, whitelist and pause are global: the dialog states the instance,
  but `A` and `pause` affect all of them (`A` stays limited to the site it was asked on).
- Several clients on one instance: the proxy delivers the `attachedToTarget`
  and the events of a new tab to the client that created it. This way a
  client does not miss the load events of its own navigation.

## Claude Code permissions

`browser-handler setup` adds to `~/.claude/settings.json`:

| Rule | Commands `Bash(browser-handler <cmd>*)` |
|---|---|
| `allow` | `start`, `stop`, `status`, `list`, `sessions`, `log`, `actions`, `pause`, `restart-session` |
| `ask` | `resume`, `whitelist`, `clean`, `mcp`, `ports` |

The model can start, query and pause itself; resuming, editing the
whitelist, deleting profiles and touching the MCP or the port registry
require the human's approval. `doctor` is in neither list: Claude Code asks
for permission according to its default configuration.

## Sessions and cleanup

- `SessionStart` registers each Claude Code session with its process PID.
- `SessionEnd` removes it and, in the background, closes its session
  instance (profile and port). When the last session closes, it also closes
  all instances and deletes all profiles (the port registry of named
  profiles is kept).
- Cleanup waits until no session is registered and no `claude` process is
  left; a `/clear` keeps browser and profiles.
- Sessions of terminated processes are pruned automatically.
- Cleanup log: `~/.local/state/browser-handler/reap.log`.

## Security

- The browser does not open a port: it speaks CDP over a pipe only with its
  proxy.
- The proxy listens only on `127.0.0.1`; it rejects a `Host` other than
  `127.0.0.1`/`localhost` and a non-local `Origin` (403). The WS endpoint
  carries a per-launch token (without token: 404), published in
  `/json/version`.
- `stop` closes by PID, validating that the browser uses the instance's
  profile.
- Profiles with a mock keychain (`--use-mock-keychain`) and their own
  `--user-data-dir`, separate from the browser's personal profile.
- **Limit:** the proxy does not protect against a model that uses the shell
  to bypass it (editing the state, killing processes, launching another
  browser, `osascript`). That is covered by Claude Code permissions.
- Windows: the browser speaks CDP over `--remote-debugging-io-pipes` with
  handles inherited from the proxy; no port either.

## State and data

| Path | Contents |
|---|---|
| `~/.local/share/browser-handler/<instance>/` | Profiles (`chrome`, `chrome.admin`, `brave.s4821`, …) |
| `~/.local/state/browser-handler/instances/` | One JSON record per running instance (written by the proxy) |
| `~/.local/state/browser-handler/ports` | Port registry |
| `~/.local/state/browser-handler/whitelist` | Whitelist |
| `~/.local/state/browser-handler/actions.jsonl` | Action log |
| `~/.local/state/browser-handler/paused` | Exists while the pause lasts |
| `~/.local/state/browser-handler/<instance>.{proxy,browser,mcp-serve}.log` | Per-instance logs |
| `~/.local/state/browser-handler/` | Also: default browser, sessions, `reap.log`, `menubar.log` |

Paths above are the macOS/Linux defaults (on Linux `XDG_STATE_HOME` and
`XDG_DATA_HOME` are honored). Windows: `%LOCALAPPDATA%\browser-handler\state`
and `%LOCALAPPDATA%\browser-handler\data`.

Variables: `BROWSER_HANDLER_STATE_DIR`, `BROWSER_HANDLER_DATA_DIR`,
`BROWSER_HANDLER_BIN`, `BROWSER_HANDLER_APPROVER` (alternative approver),
`BROWSER_HANDLER_APPROVE_TIMEOUT` (120 s), `BROWSER_HANDLER_MCP_VERSION`
(chrome-devtools-mcp version, 1.11.0), `BROWSER_HANDLER_CLAUDE_JSON`
(`~/.claude.json` read by `doctor`). Tests only:
`BROWSER_HANDLER_PORT_BASE` and `BROWSER_HANDLER_TEST_AGENT`.

## Skill

`skills/browser-handler/SKILL.md`, linked as a global skill at
`~/.claude/skills/browser-handler` by `browser-handler setup`. It tells Claude how to
check and enable the MCP, choose a mode (solo, several subagents on one
instance, named profiles), which timeout to use, how to ask the human to log
in, react to denials, pause and timeouts, use `doctor` on a failure and what
not to do so as not to bypass the proxy.

## More

- `BACKENDS.md`: when to use CDP and when to use Claude in Chrome.
- `HUMAN-CONTROL.md`: design of the proxy with human approval.
- `docs/arquitectura.mmd`: architecture diagram.
