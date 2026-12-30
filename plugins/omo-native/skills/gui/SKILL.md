---
name: gui
description: "Connect Antigravity CLI sessions to the Antigravity GUI App or local Web GUI via agy remote-control, managed agy --hub, and antigravity:// handoff."
---

# `/gui` — Antigravity CLI ↔ GUI App Instant Bridge

Connects Antigravity CLI (`agy`) sessions to the Antigravity Desktop GUI App, Web, and Mobile using strictly official Antigravity interfaces:

1. **Live Bidirectional Desktop App Sync (`connect` / `disconnect` / `restart` / `pair` / `unpair`)**: Configures `sharedServer: "auto-start"`, starts/stops/restarts official `agy remote-control` (with active-turn & binary version-skew guards), and wraps official `pair [--no-qr]` / `unpair <n>`.
2. **Instant Local Visual GUI (`hub [start|status|stop] [--port 4400]`)**: Runs managed background `agy --hub` over `~/.gemini/antigravity-cli/` with zero cloud relay, `0600` token hygiene, and `ssh -L` guidance.
3. **Metadata, Settings, Deep Links & Fleet (`sync-meta` / `settings` / `link` / `handoff` / `app` / `fleet`)**: Syncs conversation title/tags via official `ConversationService/UpdateConversation`, manages `agentViewOnStart`/`showHeadlessSessions`/`cliRemoteControlHostname`, builds `antigravity://` + `antigravity.google.com/r/...` links, and audits fleet sync skew.

## Execution Protocol

1. **Instant Execution (`[omo-native /gui instant-applied]`)**: Arguments like `/gui status`, `/gui connect`, `/gui restart`, `/gui hub`, `/gui sync-meta`, `/gui link`, or `/gui handoff` are already applied by `PreInvocation`. Confirm concisely in 1–2 lines without extra tool calls.
2. **Fallback CLI Execution**: Run `agy-omo gui <status|connect|disconnect|restart|pair|unpair|settings|sync-meta|link|fleet|hub|handoff|app> [flags]` via `run_command`.
3. **Interactive Panel (`[omo-native /gui interactive-panel]` or bare `/gui`)**: Call `ask_question` with the live host status and recommended option, then execute the selected `agy-omo gui <choice>` action.
