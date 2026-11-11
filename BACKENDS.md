# Browser backends: CDP and Claude in Chrome

| | browser-handler (CDP + chrome-devtools-mcp) | Claude in Chrome |
|---|---|---|
| Browser | Chrome, Brave or Chromium with a development profile | Your Chrome with your profile |
| Page reading | `take_snapshot` (accessibility tree with `uid`) | `read_page`, `find`, `get_page_text` |
| Debugging | Network with bodies, console with stack traces and sourcemaps, performance traces, emulation | Console and network |
| Sessions | The development profile's own logins | Your already signed-in sessions |
| Collaboration | Visible window; DevTools open in parallel | Visible window; GIFs of flows |

## When to use each

**browser-handler** — "why is it slow or failing?"
- Performance traces (LCP, CLS, long tasks).
- CPU and network throttling, geolocation, dark mode, device emulation.
- Request and response bodies.
- Console with stack traces and sourcemaps.
- Third-party audit (domains, scripts, weight).
- Reproducible measurements with a clean profile.

**Claude in Chrome** — "do this in my account" / "show me the flow"
- Sites where there is already a session (email, dashboards, intranets).
- Research across several tabs.
- GIF recording.
- Tests with real data and user.

**Either one:** navigating, clicking, filling, reading text and
screenshots on `localhost`.

## Good practices

- Snapshot (text) before screenshot (image): much less context.
- CDP flow: `take_snapshot` → `uid` → `click` / `fill`; new snapshot after
  each navigation.
- Close browser dialogs (`alert`, `confirm`) before continuing: use
  `console.log` and console reading for debugging.
- Anti-bot challenges and CAPTCHAs: the human solves them in the visible
  window; the model continues with the already validated session.

## Test identities

| Need | Tool |
|---|---|
| Several disposable identities at once (admin and user) | Isolated contexts of one instance (`new_page` with `isolatedContext`) |
| Logins reusable across runs | Playwright `storageState` |
| Persistent logins, extensions or custom settings per identity | Separate profiles (several instances, SPEC-001) |
