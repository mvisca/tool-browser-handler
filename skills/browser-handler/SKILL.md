---
name: browser-handler
description: Drive the browser-handler development browser (isolated Chrome/Brave/Chromium, behind a proxy with human approval) via the mcp__browser-handler*__ tools. Use when you need to open, test, debug or measure a website in a development browser (localhost, performance, network, console, emulation), when the mcp__browser-handler__* tools are missing, when a browser tool returns an error or timeout, or when splitting browser work across subagents. Do not use to act on the user's real accounts (that is Claude in Chrome).
---

# browser-handler

Development browser with its own profile (without the user's accounts or passwords). Every CDP command goes through a proxy: whitelisted reads pass on their own; actions (navigating, clicking, typing, JS, screenshots…) open an OS dialog where the human answers N/Y/A. Everything is logged. Repo and README: `~/code/setup/tool-browser-handler`.

## 1. Check availability

- A single server: `browser-handler`, tools `mcp__browser-handler__*`. Are they in this session? → use them (step 3).
- Each agent session has its own instance: `<default browser>.s<agent pid>` (e.g. `brave.s4821`). It starts on its own when the session starts; no need for `browser-handler start`.
- The session instance is ephemeral: new profile, free port in 9225–9231. When the session closes, the profile and the port are deleted. Other sessions do not see it. Tab 1 (session name) belongs to the proxy and does not appear in `list_pages`: do not look for it or close it.
- If there are no `mcp__browser-handler__*` tools:
  1. `browser-handler mcp on <project root>`, without `--instance` (the recommended way). It asks for permission: it is `ask`.
  2. Tell the user: the server is loaded in the next Claude Code session in that project (or try `/mcp` to reconnect). There is no way to load it in the current session without that.
- **Browser picked automatically:** on the first run, with no browser chosen, browser-handler takes the recommended one (installed, not the user's habitual browser) and the context says "no development browser was chosen, so it picked …". Tell the user once which one and that `/browser-handler:use <browser>` changes it (`/browser-handler:use` alone lists the installed ones).
- **No browser chosen:** if the session-start context, `doctor` or an error says "the development browser has not been chosen" (e.g. the chosen one was uninstalled), ask the user which one to use, listing the installed ones and the recommended one from that message (it avoids the user's habitual browser). Then `/browser-handler:use <browser>` (or `browser-handler use <browser>` with a manual install) and ask the user to reconnect the server with `/mcp` (or open a new session). With no Chromium-based browser installed, tell the user that Chrome, Brave or Chromium is needed and offer to install one in the way that fits their OS; do not install without asking.
- Status: `browser-handler status` (instances, ports, pause, pending approvals). Diagnostics: `browser-handler doctor` (section 4).

## 2. Choose the mode

**Solo (one agent)** — the usual case. Use the tools directly. The session is already isolated from the others.

**Several subagents, same instance** — subagents inherit the parent session's MCP server, so they share its instance and its profile (cookies, sessions).
- Each subagent opens its own tab (`new_page`) and works only in it (`select_page` with its id before each block of actions); never close other agents' tabs.
- Approval dialogs come one at a time for everyone: more agents = approval queue. Batch actions and avoid unnecessary steps.

**Shared named profiles** — optional. No longer needed to isolate sessions. Useful when several agents need different, fixed profiles (e.g. normal user vs admin).
1. Per profile: `browser-handler start <browser> --profile <name>` (instance `chrome.<name>`; gets a port in 9225–9231 the first time and keeps it).
2. `browser-handler mcp on <project> --instance chrome.<name>` → server `browser-handler-chrome-<name>`, tools `mcp__browser-handler-chrome-<name>__*`.
3. One agent per profile in `.claude/agents/<name>.md` with `tools:` limited to the tools of ITS server (list them one by one), so that Claude Code enforces the isolation.
4. Reload the session (new servers are loaded at startup). Cost: each server adds its tool definitions to the context.
- Ports: `browser-handler ports`. Named profiles take ports away from sessions (7 in total, shared).

## 3. Working with the proxy

- Reads (`list_pages`, `take_snapshot`, network, console…) usually pass without a dialog. Prefer `take_snapshot` to screenshots.
- **Timeouts:** actions that may require approval (navigating, clicking, keys, JS, screenshots) are called with timeout ≥ 130000 ms when the tool supports it (e.g. `timeout: 130000` in `navigate_page` or `wait_for`). The dialog waits up to 120 s; with a shorter timeout the tool fails before the human answers.
- Before an action that will open a dialog, say in one line what you are going to do, so the human knows what they are approving.
- **Login:** the session profile is ephemeral and starts with no signed-in sessions. For a site with login, ask the human to sign in in the instance's window and wait for them to confirm. Never ask for, type or fill in credentials.
- Proxy errors (they come as a tool error, `browser-handler: <reason>`):
  - `denied by the human` → do not retry; ask or change approach.
  - `human in control (paused)` → stop and wait for the user to resume. Do not run `resume`.
  - `no answer from the human (timeout)` → tell the user before retrying.
- Decision history: `browser-handler actions [n]`.

## 4. If something fails

On any tool error or timeout that is not one of the three above, run `browser-handler doctor` **before retrying**. Do not retry blindly.

- Without `--instance` it checks this session's instance (if running; otherwise, the default one). With `--instance N`, that one.
- It prints one line per check: browser installed, `npx`, proxy alive, `/json/version` in ≤ 2 s, pause, pending approvals (with the method), requests without a decision in the log, MCP registered in the cwd and icon.
  - `OK` → fine.
  - `FAIL … → <action>` → follow that action. If the action is the human's (answer the dialog, lift the pause, reopen the session), tell them and wait.
  - `WARN` → informational; does not block.
- Exits with 1 if there is any `FAIL`, with 0 otherwise.
- `browser-handler doctor --fix`: after reading the `FAIL` lines, applies the safe repairs and prints one line each (`FIXED` / `SKIP` with the reason / `FAIL`), then re-checks; exits 0 when no `FAIL` remains. It closes orphan instances (owner dead or not a Claude Code session) that have no pending approvals, releases their ports, deletes stale logs, recreates the CLI and skill links (manual install only), reinstalls the icon autostart if missing and starts the icon if stopped. It never resumes a pause, edits the whitelist, runs `ports rm` or `clean`, or touches named profiles: those stay *(user)*. A `SKIP` is not an error; relay its reason to the user.
- If everything is `OK` and the tool kept failing, tell the user the error and the `doctor` output.
- Logs: `browser-handler log`; if the instance did not start, `<state>/<instance>.mcp-serve.log` (it also notes there if the agent was not identified and the default instance was used). `<state>` is in the table of section 5.

## 5. Maintenance: symptom → action → expected

Use this before improvising. Actions marked *(user)* are the user's: explain and wait.

Paths per OS (`BROWSER_HANDLER_STATE_DIR` / `BROWSER_HANDLER_DATA_DIR` override them):

| | macOS | Linux | Windows |
|---|---|---|---|
| `<state>` (logs, whitelist, ports, actions) | `~/.local/state/browser-handler` | `$XDG_STATE_HOME/browser-handler` or `~/.local/state/browser-handler` | `%LOCALAPPDATA%\browser-handler\state` |
| `<data>` (profiles) | `~/.local/share/browser-handler` | `$XDG_DATA_HOME/browser-handler` or `~/.local/share/browser-handler` | `%LOCALAPPDATA%\browser-handler\data` |
| Icon at login | LaunchAgent `io.github.mvisca.browser-handler-menubar` | `~/.config/autostart/browser-handler-tray.desktop` | `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` |
| Reinstall / update | `install.sh` | `install.sh` | `browser-handler setup` |

| Symptom | Action | Expected |
|---|---|---|
| No `mcp__browser-handler__*` tools | Section 1: `browser-handler mcp on <project root>`, then `/mcp` *(user)* | Tools appear after reconnecting or in the next session |
| "the development browser has not been chosen" (session start, `doctor`, tool error) | Ask the user, offering the installed browsers and the recommended one from the message; `/browser-handler:use <browser>` (or `browser-handler use <browser>`); `/mcp` *(user)* | `browser-handler use` shows it as default; tools work after reconnecting |
| No Chromium-based browser installed | Tell the user Chrome, Brave or Chromium is needed; offer to install one the way their OS does it (package manager, official installer); never install without asking | `browser-handler use` lists it as installed |
| `npx` missing | Tell the user Node.js (with `npx`) is needed; offer to install it the way their OS does it | `doctor`: `OK npx available` |
| Tool timeout or connection error | `browser-handler doctor`, then follow its `FAIL … →` action; if a safe repair applies, `browser-handler doctor --fix` | All `OK` |
| Orphan instances (session gone, or owned by a process that is not a session), dangling `browser-handler` link or skill link, stale logs | `browser-handler doctor --fix` | `FIXED` lines; a second run prints nothing; `doctor` all `OK` |
| `/json/version does not respond` (instance stuck) | `browser-handler doctor --fix` if it is an orphan; otherwise stop from the icon or `browser-handler stop <instance>` *(user)*, then `/mcp` or a new session | A new instance starts with the session |
| "no ports left for session" | `browser-handler ports` to see who holds them; ask the user to close idle sessions or free a port (`ports rm` is *(user)*) | `doctor` shows a port assigned |
| Icon shows `?` and does not recover within ~10 s | `browser-handler status --json`: it must print valid JSON in a couple of seconds; then `browser-handler doctor --fix` (the user can also click Repair at the top of the icon menu) | If it fails or is slow, report its output and timing to the user (it is a bug) |
| Icon menu missing, stopped or frozen | `doctor` (last line checks the icon); if stopped, `browser-handler doctor --fix` relaunches it | `OK icon running` |
| Linux: no icon, `menubar.log` says no tray / bare X backend | Tell the user what the log says is needed (a tray in the desktop, PyGObject visible to the venv); the icon is optional | Everything else works without it |
| Session tab shows `pid N` instead of the session name, or no color | Harmless: the instance belongs to a process that is not a Claude Code session (e.g. opened before an update) or the session has no `/color` | A new session (or `/mcp` after stopping the instance) gets name and color |
| Changes to browser-handler do not show up | Running proxies keep the code they started with; the icon is relaunched by `install.sh` / `browser-handler setup` *(user)* | New instances use the new code |
| Profiles use a lot of disk | Icon › More › Clean profiles, or `browser-handler clean <name>` *(user)* | Size drops in the icon |

Handled automatically (no action): instances whose session died are collected by `status`, `start` and `mcp-serve`; logs of stopped instances are deleted after 3 days; after the last session closes, all instances stop and their profiles are deleted.

## 5b. Reporting a problem or improvement

Draft an issue when: a `doctor` FAIL is not covered by the table above, the same failure persists after `doctor --fix`, or the user suggests an improvement. Publishing is outward-facing: never run `gh issue create` without the user's explicit OK.

1. `browser-handler doctor --report --output <file>`: anonymized Markdown (no home paths, session names, URLs/hostnames, usernames or tab titles). Check it before showing it.
2. `gh issue list --repo mvisca-tfs/tool-browser-handler --search '<key words>'`: if an open issue matches, point the user to it instead of creating one.
3. Show the user the draft (title + body from the report) and ask whether to publish.
4. Only if they agree: `gh issue create --repo mvisca-tfs/tool-browser-handler --title '<title>' --body-file <file>`.

Without `gh` or access to the repo: show the report and give https://github.com/mvisca-tfs/tool-browser-handler/issues/new for the user to open manually.

## 6. Limits (non-negotiable)

- Never bypass the proxy: do not edit `<state>/*` (paused, whitelist, ports, instances), do not kill the proxy or the browser with `kill`, do not launch browsers with `--remote-debugging-port`, do not speak CDP directly, do not use osascript on the dialog.
- `resume`, `whitelist`, `clean`, `ports` and `mcp` only at the user's request (they are `ask`).
- `doctor` is read-only: it does not start, stop or delete anything. It can be used whenever needed. `doctor --fix` changes state, but only with the safe repairs listed in section 4; it never relaxes human control. It is not in the `allow` permissions that `browser-handler setup` adds, so Claude Code may ask the user to approve it.
- To act on the user's real accounts use Claude in Chrome, not this (see the repo's `BACKENDS.md`).
