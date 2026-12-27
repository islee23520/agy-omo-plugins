---
name: sl
description: "Configure the live Antigravity statusline quota bar layout, providers, window, width, and fleet sync."
---

# `/sl` — Instant In-AGY Statusline, Pipeline Graph & TUI Cockpit Configurator

1. **Instant Execution (`[omo-native /sl instant-applied]`)**: Arguments like `/sl graph`, `/sl anim smooth`, `/sl dedupe apply`, `/sl native on`, `/sl focus <dag:node|clear>`, `/sl dash`, `/sl title on`, or `/sl retry <dag:node>` are already applied directly by `PreInvocation` before your turn. Confirm the applied change in 1 concise line without running extra shell commands.
2. **Fallback CLI Execution**: If `PreInvocation` did not pre-apply arguments (e.g. non-slash invocation with explicit args), run `agy-omo statusline <args>` via `run_command` (use `dash` for the pure interactive TUI cockpit).
3. **Interactive Panel (`[omo-native /sl interactive-panel]` or no arguments)**: Call `ask_question` with live session options (including active DAG nodes / `hc` lanes if present), then apply the user's choice via `agy-omo statusline ...` and report the updated state.
