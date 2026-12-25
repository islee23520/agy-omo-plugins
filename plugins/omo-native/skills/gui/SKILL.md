---
name: gui
description: "Share and connect Antigravity CLI sessions to the Antigravity GUI App or local Web GUI (`agy remote-control` + `sharedServer`, managed `agy --hub`, and `antigravity://` context handoff)."
---

# `/gui` — Antigravity CLI ↔ GUI App Instant Bridge

Connects Antigravity CLI (`agy`) sessions to the Antigravity Desktop GUI App and local Web GUI using strictly official Antigravity interfaces:

1. **Live Bidirectional Desktop App Sync (`connect` / `disconnect`)**: Configures `sharedServer: "auto-start"` in `~/.gemini/antigravity-cli/settings.json` and runs the official `agy remote-control` daemon (which doubles as the shared local CLI server) so new CLI sessions appear live in Antigravity Desktop App (`v2.43.0+`) sidebar, `antigravity.google.com`, and Antigravity Mobile with real-time bidirectional prompts, diffs, and approvals.
2. **Instant Local Visual GUI (`hub [start|status|stop] [--port 4400]`)**: Runs managed background `agy --hub` (serving Antigravity `2.43+` visual GUI directly over `~/.gemini/antigravity-cli/` with zero cloud relay, `0600` private token hygiene, browser auto-open, and `ssh -L` instructions on SSH hosts).
3. **Current-Session Desktop Handoff (`handoff` / `app`)**: Queries local `ConversationService/GetConversation` + workspace context to open the native Desktop App via the official `antigravity://open?prompt=...` deep link, or focuses Antigravity App and checks sidebar version eligibility (`>= 2.43.0`).

## Execution Protocol

1. **Instant Execution (`[omo-native /gui instant-applied]`)**: Arguments like `/gui status`, `/gui connect`, `/gui hub`, `/gui hub stop`, `/gui handoff`, or `/gui app` are already applied by `PreInvocation`. Confirm concisely in 1–2 lines without extra tool calls.
2. **Fallback CLI Execution**: Run `agy-omo gui <status|connect|disconnect|hub|handoff|app> [flags]` via `run_command`.
3. **Interactive Panel (`[omo-native /gui interactive-panel]` or bare `/gui`)**: Call `ask_question` with the live host status and recommended option, then execute the selected `agy-omo gui <choice>` action.
