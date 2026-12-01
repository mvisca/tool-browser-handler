---
description: Choose the development browser browser-handler uses (Chrome, Brave or Chromium); without an argument, list the installed ones
argument-hint: "[chrome|brave|chromium]"
allowed-tools: Bash(browser-handler use:*), Bash("${CLAUDE_PLUGIN_ROOT}/bin/browser-handler" use:*)
---

Run exactly this command with the Bash tool, once, and nothing else:

```
"${CLAUDE_PLUGIN_ROOT}/bin/browser-handler" use $ARGUMENTS
```

If that path does not exist, run `browser-handler use $ARGUMENTS` instead.

Then tell the user, in one or two lines, what the command printed:
- Without an argument: the current development browser, the installed ones and the recommended one (not the
  user's usual browser), and that `/browser-handler:use <browser>` changes it.
- With a browser: the new default. The browser already attached to this session stays; new sessions (or
  `/mcp` reconnect) use the new one.
- If it refused (not installed or not supported): its reason and the installed browsers.
