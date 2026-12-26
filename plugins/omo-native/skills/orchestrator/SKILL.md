---
name: orchestrator
description: "Configure Antigravity's session mode (Direct Single-Model vs 2-phase Orchestrator), OmO Model Matching presets (`omo-neon`, `omo-orch`, `neon-direct`, `carbon-max`, `carbon-direct`, `carbon-neon`, `neon-guide`), routing strategy (`omo-hybrid`, `agy-native-first`, `hc-cross-harness`), reasoning floor, and hc fleet sync via `/orchestrator` or `/orch`. Don't use for unrelated model questions or general coding."
---

# `/orchestrator` — Native Antigravity Session Mode, Orchestrator & OmO Routing Configurator

Follow the first matching case below:

1. **PreInvocation Already Applied (`[omo-native /orchestrator instant-applied]` in context)**:
   - Confirm the applied `mode`, `direct` / `planner`+`executor`, `strategy`, `floor`, and `hc` fleet sync status in 1 concise line without calling extra tools.
2. **Arguments Provided** (e.g., `/orchestrator omo-neon`, `/orchestrator omo-orch`, `/orchestrator neon-direct`, `/orchestrator carbon-max`, `/orchestrator carbon-neon`, `/orchestrator neon-guide`, `/orchestrator strategy omo-hybrid`, `/orchestrator status`, `/orchestrator reset`):
   - Run `agy-omo orch <args>` via `run_command` (fallback if `agy-omo` is not on PATH: `python3 -X utf8 -I ~/.gemini/config/plugins/omo-native/scripts/orchestrator_ctl.py <args>`).
   - Report the updated Mode, Model(s), Strategy, Reasoning Floor, and `hc` fleet sync result concisely.
3. **No Arguments (`/orchestrator` alone)**:
   - If `[omo-native /orchestrator interactive-panel]` is not already in context, run `agy-omo orch status --json` via `run_command` first to inspect the active `sessionMode`, `directModel`, `orchestrator`, `strategy`, and `reasoningFloor`.
   - Call `ask_question` with a single-select menu:
     - `(Recommended) omo-neon — Direct Gemini Neon (High) + omo-hybrid hc Codex + Neon floor (Carbon reserved strictly for frontier roles)`
     - `omo-orch — Neon (High) + Neon (Medium) 2-phase + omo-hybrid hc Codex + Neon floor (No-Helium)`
     - `neon-direct — Direct Gemini Neon (High) single-model (zero Helium handoff)`
     - `carbon-max — Direct Gemini Carbon (High) + omo-hybrid hc Codex (explicit Carbon opt-in)`
     - `carbon-neon — Gemini Carbon (High) + Gemini Neon (High) 2-phase (No-Helium)`
     - `neon-guide — Gemini Neon (High) + Gemini Helium (High)`
     - `claude-pure — Claude Opus 5.5 (High) + Claude Sonnet 5.5 (High) (3P Claude 100%)`
     - `라우팅 전략 전환 (omo-hybrid / agy-native-first / hc-cross-harness)`
   - Execute `agy-omo orch <choice>` via `run_command` and confirm the applied settings and fleet sync count.

## Presets & Shorthands

| Command | Mode / Models | Routing & Floor |
|---|---|---|
| `/orchestrator omo-neon` *(alias `omo-philosophy`, Recommended)* | Direct `Gemini Neon (High)` (Carbon reserved for frontier roles) | `omo-hybrid` + `floor=neon` |
| `/orchestrator omo-orch` *(alias `neon-orch`)* | `Gemini Neon (High)` + `Gemini Neon (Medium)` | `omo-hybrid` + `floor=neon` |
| `/orchestrator neon-direct` *(alias `neon-high-direct`)* | Direct `Gemini Neon (High)` | Keeps current strategy |
| `/orchestrator neon-xhigh-direct` | Direct `Gemini Neon (XHigh)` | Keeps current strategy |
| `/orchestrator carbon-max` *(alias `omo-max`, opt-in)* | Direct `Gemini Carbon (High)` | `omo-hybrid` + `floor=neon` |
| `/orchestrator carbon-direct` *(opt-in)* | Direct `Gemini Carbon (High)` | Keeps current strategy |
| `/orchestrator carbon-neon` | `Gemini Carbon (High)` + `Gemini Neon (High)` | Keeps current strategy |
| `/orchestrator carbon-neon-xhigh` | `Gemini Carbon (High)` + `Gemini Neon (XHigh)` | Keeps current strategy |
| `/orchestrator neon-guide` | `Gemini Neon (High)` + `Gemini Helium (High)` | Keeps current strategy |
| `/orchestrator carbon-heavy` | `Gemini Carbon (High)` + `Gemini Helium (High)` | Keeps current strategy |
| `/orchestrator claude-pure` | `Claude Opus 5.5 (High)` + `Claude Sonnet 5.5 (High)` | Keeps current strategy |
| `/orchestrator direct <model>` | Direct single-model (`neon-high`, `neon-xhigh`, `carbon-high`, ...) | Sets `session_mode="direct"` |
| `/orchestrator strategy <auto\|omo-hybrid\|agy-native-first\|hc-cross-harness>` | Switch global routing strategy (`auto` enables `omo-hybrid` when `hc` is installed) | Syncs across `hc` fleet |
| `/orchestrator ack-orchestrator` / `unack-orchestrator` | Silence/re-enable the `SessionStart` 2-phase Orchestrator model advisor prompt | Persists in `agy-omo.jsonc` |
