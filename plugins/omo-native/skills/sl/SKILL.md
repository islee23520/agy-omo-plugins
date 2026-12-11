---
name: sl
description: "Configure the live Antigravity statusline quota bar layout, providers, window, width, and fleet sync."
---

# `/sl` — Statusline, Pipeline Graph & Studio Configurator

1. If the user passed arguments (e.g. `mode bars`, `window weekly`, `pipeline graph`, `anim smooth`, `focus <dag:node|clear>`, `dash`, `web --live --open`, `title on`, `toggle state`, `refresh`, `sync --fleet`), run `agy-omo statusline <args>` via `run_command`.
2. If no arguments were given, call `ask_question` to let the user pick a layout/pipeline/animation/window/provider toggle, HTML studio launch, or fleet sync action, then apply it via `agy-omo statusline ...` and report the updated state.
