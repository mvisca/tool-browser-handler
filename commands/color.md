---
description: Give this Claude Code session the color of its browser window (restarts the session in place after this turn)
allowed-tools: Bash(browser-handler restart-session:*), Bash("${CLAUDE_PLUGIN_ROOT}/bin/browser-handler" restart-session:*)
---

Run exactly this command with the Bash tool, once, and nothing else:

```
"${CLAUDE_PLUGIN_ROOT}/bin/browser-handler" restart-session --when-idle
```

If that path does not exist, run `browser-handler restart-session --when-idle` instead.

Then tell the user, in one or two lines, what the command printed:
- If it succeeded: this Claude Code session closes after the current turn and reopens in the same terminal pane
  with the color of its browser window. Do not start any other work in this turn.
- If it refused or failed: give its reason; the session keeps running untouched. If the session is not
  restartable, tell the user they can set the color by hand with `/color <name>` (the session tab of the
  browser has a Copy /color button) or start Claude Code from a shell with the browser-handler wrapper
  (`browser-handler setup` offers it).
