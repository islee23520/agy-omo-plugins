---
name: orchestrator
description: "Configure Antigravity's 2-phase Orchestrator (Planner + Executor), OmO Model Matching presets, routing strategy, and hc fleet sync via `/orchestrator` (`/orch`) or `agy-omo orch`."
---

# `/orchestrator` (`/orch`) — Instant Orchestrator & Model Matching Configurator

1. **Instant Execution (`[omo-native /orchestrator instant-applied]`)**: Arguments like `/orch omo-guide`, `/orch claude-pure`, `/orch carbon-heavy`, `/orch daily-normal`, `/orch opus-high helium-high`, `/orch strategy hc-cross-harness`, or `/orch reset` are already applied directly by `PreInvocation` before your turn (with background `hc` fleet sync). Confirm the applied change in 1 concise line without running extra tools.
2. **Fallback CLI Execution**: If `PreInvocation` did not pre-apply arguments, run `agy-omo orch <args>` via `run_command`.
3. **Interactive Panel (`[omo-native /orchestrator interactive-panel]` or no arguments)**: Call `ask_question` with the live presets and routing strategy toggle, then apply the user's choice via `agy-omo orch <choice>` and confirm the updated state.

## Presets & Shorthands

| Command | Planner | Executor |
|---|---|---|
| `/orch omo-guide` *(default)* | `Claude Opus 5.5 (High)` | `Gemini Helium (High)` |
| `/orch claude-pure` | `Claude Opus 5.5 (High)` | `Claude Sonnet 5.5 (High)` |
| `/orch carbon-heavy` | `Gemini Carbon (High)` | `Gemini Helium (High)` |
| `/orch daily-normal` | `Gemini Neon (High)` | `Gemini Helium (High)` |
| `/orch neon-pure` | `Gemini Neon (XHigh)` | `Gemini Neon (Medium)` |
| `/orch opus-high sonnet-high` | Custom shorthand pair (`opus`, `carbon`, `neon`, `helium`, `sonnet`, `hydrogen` + `-low/-medium/-high/-xhigh`) | |
| `/orch strategy <agy-native-first\|hc-cross-harness>` | Switch global routing strategy | |
