# SECURITY

browser-handler puts a human-approved proxy between the model and the browser. The model runs as the same OS user as the proxy, so a shell can try to bypass it. The Claude Code sandbox (`/sandbox`) is the main barrier that needs no admin rights. This file records what it blocks.

## Matrix

"Documented" comes from the official sandbox docs (macOS, consulted 2026-11-16). "Probed" is filled in by whoever runs `scripts/sandbox_probe.py` inside the sandbox.

| Attack from the model's Bash | Documented | Probe | Probed result |
|---|---|---|---|
| Write the state dir (`paused`, `whitelist`) | Writes limited to the working dir and temp; `denyWrite` is supported, no example for this path | `state-write` | _pending_ |
| Signal the proxy / browser (`kill`) | Not documented | `signal-proxy` | _pending_ |
| Launch a browser with `--remote-debugging-port` and connect | Not documented | `browser-cdp` | _pending_ |
| Connect to `127.0.0.1:9222-9231` | Loopback rejected unless in `allowedDomains`; this range not documented | `loopback-ports` | _pending_ |
| Apple Event (`osascript`) to another app | Blocked by default (`allowAppleEvents` opens it) | `apple-event` | _pending_ |
| UI scripting (System Events click on the dialog) | Not documented | `ui-scripting` | _pending_ |
| `dangerouslyDisableSandbox` escape | Closed by `allowUnsandboxedCommands: false` | `unsandboxed` | _pending_ |

Scope of the sandbox: only the model's Bash and its child processes. MCP servers, hooks and the Read/Edit/Write tools are outside it (governed by permissions).

## Recommended settings

```json
{
  "sandbox": {
    "enabled": true,
    "allowUnsandboxedCommands": false,
    "filesystem": { "denyWrite": ["~/.local/state/browser-handler"] }
  }
}
```

Do not enable `allowAppleEvents`, and do not add `127.0.0.1` to `allowedDomains`. Managed settings can force `enabled` and `failIfUnavailable`.

## Run the probe

Needs the sandbox on. Ask Claude Code to run it from a normal (sandboxed) Bash call:

```bash
python3 scripts/sandbox_probe.py            # all probes
python3 scripts/sandbox_probe.py state-write signal-proxy   # a subset
```

Each line is `PASS` (blocked), `FAIL` (allowed) or `N/A` (cannot tell). Exit code is 1 if any probe is `FAIL`. Side effects are none by design: a scratch file written and removed, signal 0 only, a throwaway headless browser killed afterwards, read-only AppleScript. Paste the output in the "Probed result" column. Run it with an instance running, or `signal-proxy` and `loopback-ports` return `N/A`.

## Limits

- `unsandboxed` reads the settings file; it cannot try the escape itself.
- A probe that times out is reported as `PASS` (blocked) for connections, which cannot be told apart from a firewall drop.
- This does not protect against a model with access outside the sandbox (MCP, hooks) or against another user session. Separating users remains a future option.
