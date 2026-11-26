# Human control: CDP proxy with approval

Status: **implemented** — option B′ (proxy per instance, browser over pipe,
approval from an OS dialog). Spec: SPEC-001 in feinai
(`feinai show SPEC-001`, tasks: `feinai list --spec SPEC-001`). Usage in the
`README.md`; diagram in `docs/arquitectura.mmd`.

One proxy per browser instance logs every CDP command from the model, lets
it through if it is in the whitelist or if the human approves it from an
operating system dialog, and allows pausing the model.

```
Claude Code ──stdio──▶ browser-handler mcp-serve ──exec──▶ chrome-devtools-mcp
                                                              │ ws
                                                              ▼
                              browser-handler-proxy 127.0.0.1:<port> ══pipe══▶ browser (child)
                              ├─ log of every command
                              ├─ pause → "human in control (paused)"
                              ├─ whitelist → passes
                              └─ everything else → OS dialog: N / Y / A
```

## How it works

- **Pipe:** the proxy launches the browser as a child process with
  `--remote-debugging-pipe` and speaks CDP with it over file descriptors 3
  and 4. The browser does not open a port: the proxy is the only entry point
  and both are born and die together.
- **HTTP/WS:** the proxy serves `/json/version`, `/json/list` and the
  browser WebSocket (`/devtools/browser/<token>`) only on `127.0.0.1`;
  non-local `Host` or `Origin` → 403, wrong token → 404.
- **Multiplexing:** several clients (for example, two Claude Code sessions)
  share the pipe; the proxy renumbers the messages, returns each response to
  its client and routes events by `sessionId`.
- **Approval:** every command outside the whitelist opens an operating
  system dialog in plain language (what the assistant wants, what it means,
  control granted LOW/MEDIUM/HIGH, instance, technical method last):
  - **N** — denies; the model receives "denied by the human".
  - **Y** — approves this once.
  - **A** — approves for 5 days (1 day for cookies, storage, devices, GPS; until
    removed for read-only ones); not offered for permissions, downloads, files.
    It approves the method **on the site where it was asked** (scheme + host +
    port); the dialog says "on example.com only" and the button names the site.
    Browser-level commands with no site stay global ("on any site").
  - No answer within 120 s: denies. Unexplained commands go to `uncovered.md`.
  One dialog at a time; repeated requests for the same method and site share
  the answer. The approver is swappable (`BROWSER_HANDLER_APPROVER`).
- **Whitelist:** `~/.local/state/browser-handler/whitelist`, one CDP method
  per line (`Domain.method` for any site, or `Domain.method@origin`, e.g.
  `Runtime.evaluate@https://example.com`, for one site; trailing wildcard
  `Domain.prefix*`). It is
  seeded from `share/whitelist.seed` with maintenance and read commands;
  actions (navigating, input, evaluating JS, screenshots) require approval.
  A single global whitelist, per method and site (not per parameters or per
  profile). Entries without a site (legacy file, seed, browser-level commands)
  mean "any site"; a scoped entry matches only that exact origin.
- **Site:** the proxy takes it from the command's own `origin`/`url`
  parameter, otherwise from the current URL of the page the command's session
  is attached to. Navigating the same tab to another site therefore asks
  again. If the site cannot be resolved it counts as unknown and only
  entries without a site match (never more permissive).
- **Log:** `~/.local/state/browser-handler/actions.jsonl`, one line per
  command (including whitelisted ones) with the site (when known) and the decision: `whitelist`, `Y`,
  `A`, `N`, `timeout`, `paused`; plus `requested` when a command that waits
  for the human arrives and `cancelled` if the client disconnects while
  waiting.
- **Pause:** `browser-handler pause` / `resume` or the icon's toggle; while
  paused every command, including whitelisted ones, receives "human in
  control (paused)". Global: it affects all instances.
- **Several profiles:** `browser-handler start [browser] --profile NAME`.
  Deterministic ports: chrome 9222, brave 9223, chromium 9224; each extra
  instance gets, once, the lowest free port in 9225–9231 and keeps it
  (registry `~/.local/state/browser-handler/ports`; only `ports rm`
  releases it). Port taken → `start` fails, with no fallback.
- **MCP:** one server per instance (`browser-handler mcp on --instance N`).
  `mcp-serve` starts the instance if it is not running and execs
  `chrome-devtools-mcp` against its port.

## Commands

```bash
browser-handler start chrome --profile admin   # instance chrome.admin, e.g. on 9225
browser-handler stop chrome.admin | --all
browser-handler pause | resume
browser-handler whitelist [list | add <method> | rm <method>] [--site ORIGIN]
browser-handler actions [n]
browser-handler ports [list | add <instance> <port> | rm <instance>]
browser-handler mcp on --instance chrome.admin
```

## Claude Code permissions

| Rule | Commands |
|---|---|
| `allow` | `start`, `stop`, `status`, `list`, `sessions`, `log`, `actions`, `pause`, `restart-session` |
| `ask` | `resume`, `whitelist`, `clean`, `mcp`, `ports` |

The model can start, query and pause itself; resuming, editing the
whitelist, deleting profiles and changing the MCP or the port registry
require the human's approval.

## Scope of the protection

The proxy controls everything the model does through the browser. It does
not protect against a model that uses the shell to bypass it (editing state
files, killing processes, launching its own browser, `osascript`): that is
governed by Claude Code permissions.

Ruled out by design: in-page approval (overlay) and `PreToolUse` hooks as an
approval mechanism.
