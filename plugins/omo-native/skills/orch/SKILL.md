---
name: orch
description: "Short alias for `/orchestrator`: switch Antigravity's session mode (Direct Single-Model vs 2-phase Orchestrator), OmO Model Matching presets (`omo-neon`, `omo-orch`, `neon-direct`, `carbon-max`, `carbon-neon`), routing strategy (`omo-hybrid`, `agy-native-first`, `hc-cross-harness`), and hc fleet sync. Don't use for unrelated coding tasks."
---

# `/orch` — Instant Antigravity Session Mode & OmO Routing Configurator

Follow the first matching case below:

1. **PreInvocation Already Applied (`[omo-native /orchestrator instant-applied]` in context)**:
   - Confirm the applied `mode`, `direct` / `planner`+`executor`, `strategy`, `floor`, and `hc` fleet sync status in 1 concise line without calling extra tools.
2. **Arguments Provided** (e.g., `/orch omo-neon`, `/orch omo-orch`, `/orch neon-direct`, `/orch carbon-max`, `/orch carbon-neon`, `/orch neon-guide`, `/orch strategy omo-hybrid`, `/orch status`, `/orch reset`):
   - Run `agy-omo orch <args>` via `run_command` (fallback: `python3 -X utf8 -I ~/.gemini/config/plugins/omo-native/scripts/orchestrator_ctl.py <args>`).
   - Report the updated Mode, Model(s), Strategy, Floor, and `hc` fleet sync result concisely.
3. **No Arguments (`/orch` alone)**:
   - If `[omo-native /orchestrator interactive-panel]` is not already in context, run `agy-omo orch status --json` via `run_command` first to read the current `sessionMode`, `directModel`, `orchestrator`, and `strategy`.
   - Call `ask_question` with a single-select menu:
     - `(Recommended) omo-neon — Direct Gemini Neon (High) + omo-hybrid hc Codex + Neon floor (Carbon reserved strictly for frontier roles)`
     - `omo-orch — Neon (High) + Neon (Medium) 2-phase + omo-hybrid hc Codex + Neon floor (No-Helium)`
     - `neon-direct — Direct Gemini Neon (High) single-model (zero Helium handoff)`
     - `carbon-max — Direct Gemini Carbon (High) + omo-hybrid hc Codex (explicit Carbon opt-in)`
     - `carbon-neon — Gemini Carbon (High) + Gemini Neon (High) 2-phase (No-Helium)`
     - `neon-guide — Gemini Neon (High) + Gemini Helium (High)`
     - `claude-pure — Claude Opus 5.5 (High) + Claude Sonnet 5.5 (High) (3P Claude 100%)`
     - `라우팅 전략 전환 (auto / omo-hybrid / agy-native-first / hc-cross-harness)`
   - Execute `agy-omo orch <choice>` via `run_command` and confirm the updated state.

Note: `"routing_strategy": "auto"` (default) automatically enables `omo-hybrid` (`hc` cross-harness + exact AGY Carbon/Neon subagents) whenever `hc` is installed, with `Gemini Neon (High)` as the default main orchestrator and `Gemini Carbon (High)` reserved strictly for frontier roles (`architect`, `visual-engineering`, `plan-consultant`, `artistry`, plus Codex-unavailable fallbacks). Run `agy-omo orch ack-orchestrator` to silence the `SessionStart` 2-phase Orchestrator advisor prompt.
