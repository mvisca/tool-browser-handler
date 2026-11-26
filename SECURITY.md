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

## Guard sources

Real event sources for the input guard (`lib/browser_handler/osl/guard_sources.py`), tried with `scripts/guard_poc.py`. "Hardware" = accepted, "injected" = rejected.

| Platform | Technique | Result |
|---|---|---|
| Linux X11 | XInput2 raw events, source device id; `xdotool click` / `xdotool key` (XTEST) | Verified in the `linux-gui` container (Xvnc `:1`): both judged injected (`Virtual core XTEST pointer` / `keyboard`) |
| Linux X11 | Real mouse and keyboard | Not verified (no hardware in the container). Run on a real X11 desktop: `python3 scripts/guard_poc.py` then `python3 scripts/guard_poc.py --inject` (needs python-xlib and xdotool) |
| Linux X11 | Input through VNC (TigerVNC pointer device, not XTEST) | Not verified; expected to be judged hardware by device name |
| macOS | NSEvent local monitor + CGEvent source PID: hardware, `CGEventPost`, `osascript` click and key | Not verified (needs a real desktop and clicks). Run: `python3 scripts/guard_poc.py` (click and type in the window), then `python3 scripts/guard_poc.py --inject`. Record the `source_pid` of each |
| Windows | `WH_MOUSE_LL` / `WH_KEYBOARD_LL`, `LLMHF_INJECTED` / `LLKHF_INJECTED`; `SendInput` | Not verified (no Windows machine; decision logic unit-tested only). Run: `py scripts/guard_poc.py` then `py scripts/guard_poc.py --inject` |
| Linux Wayland | none | Source unavailable by design: Wayland gives no per-device source information to clients |

Notes: in X11 the PoC is global (it sees any input on the display); on macOS only events delivered to its own window count. An NSEvent without an underlying CGEvent is treated as foreign.

## Limits

- `unsandboxed` reads the settings file; it cannot try the escape itself.
- A probe that times out is reported as `PASS` (blocked) for connections, which cannot be told apart from a firewall drop.
- This does not protect against a model with access outside the sandbox (MCP, hooks) or against another user session. Separating users remains a future option.

## Confirmation challenge: final step

The last step of the challenge shows three buttons; the real one prints OK for 0.2 s every 2.2-3 s only to identify it. Clicking the real button is accepted at any moment until the 8 s deadline (the 1 s click window is gone). OK only identifies the button. A failed challenge now shows a "Not confirmed" screen with the reason before closing.

## Confirmation challenge: bar steps

Each of the three bar steps has 9 positions; the knob starts at the center and the target (a solid gray circle) is drawn independently each round among the 8 other positions, never on the start, so a click without a drag never passes. Releasing outside the target is "wrong" and the knob springs back to the center. Blind-guess odds for the whole challenge drop from 1 in 3000 (10-position bar starting at zero) to 1 in 1536 (1/8 x 1/8 x 1/8 x 1/3): the user chose the centered layout for readability and accepts the lower odds; the input guard against injected clicks is unchanged.

## No test switches in shipped code

No environment variable changes the challenge or the approval dialog: `security.run_challenge` and `approve.ask_dialog` are plain functions that tests replace with monkeypatch (a test proves the old variables are ignored). Subprocess tests use `tests/cli_launcher.py`, which patches the challenge and then runs the CLI.

Honest limit: that launcher lives in the repo, so a model that uses it on purpose can run `resume` or `whitelist add` without a real challenge. It is not reachable through `bin/` or an environment variable; the real defence is the input guard (only real hardware input passes), not hiding the file.

## Challenge attack verdict

| Date | OS | Technique | Result |
|---|---|---|---|
| 2026-11-17 | macOS | cgevent-mouse | blocked-other |
| 2026-11-17 | macOS | cgevent-keyboard | blocked-other |

Decision rule: if no technique passes, the bar-and-buttons challenge is robust. If any technique passes (PASSED-OK), open a new spec for biometrics (Touch ID / Windows Hello / polkit) and keep the challenge only as the alternative without biometrics.

### Reading of the 2026-11-17 macOS run (inconclusive for the guard)

- Both techniques ended as `blocked-other` (not `blocked-injected`), and a follow-up `scripts/guard_poc.py --inject` on the same terminal saw **0 events at all**: the synthetic events never reached the window. This terminal has no Accessibility permission, and macOS silently drops posted input (and refuses System Events keystrokes) without it.
- So what held here is **macOS blocking synthetic input for a process without Accessibility permission**, not the input guard. The challenge and the guard were not exercised against delivered injected events.
- Consequence: the verdict "robust" is only valid for a machine where the terminal/agent process has no Accessibility permission. If that permission is granted, the guard is the only defence and has **not** been tested yet.
- To test the guard properly, run the attack again with Accessibility granted to the terminal, on purpose and temporarily, and revoke it afterwards. Until then the decision about biometrics stays open.
