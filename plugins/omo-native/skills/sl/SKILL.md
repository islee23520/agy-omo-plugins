---
name: sl
description: "Configure the live Antigravity statusline quota bar layout, providers, window, width, and fleet sync."
---

# `/sl` — Statusline Quota Bar Configurator

1. If the user passed arguments (e.g. `mode bars`, `window weekly`, `toggle claude`, `refresh`, `sync --fleet`), run `agy-omo statusline <args>` via `run_command`.
2. If no arguments were given, call `ask_question` to let the user pick a layout/window/provider toggle or fleet sync action, then apply it via `agy-omo statusline ...` and report the updated state.
