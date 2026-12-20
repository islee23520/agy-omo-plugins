---
name: orchestrator
description: "Configure Antigravity's 2-phase Orchestrator (Planner + Executor), OmO Model Matching presets, routing strategy, and hc fleet sync via `/orchestrator` or `/orch`. Don't use for unrelated model questions or general coding."
---

# `/orchestrator` — Native Antigravity Orchestrator & Model Matching Configurator

Follow the first matching case below:

1. **PreInvocation Already Applied (`[omo-native /orchestrator instant-applied]` in context)**:
   - Confirm the applied `planner`, `executor`, `strategy`, and `hc` fleet sync status in 1 concise line without calling extra tools.
2. **Arguments Provided** (e.g., `/orchestrator omo-guide`, `/orchestrator claude-pure`, `/orchestrator opus-high sonnet-high`, `/orchestrator strategy hc-cross-harness`, `/orchestrator status`, `/orchestrator reset`):
   - Run `agy-omo orch <args>` via `run_command` (fallback if `agy-omo` is not on PATH: `python3 -X utf8 -I ~/.gemini/config/plugins/omo-native/scripts/orchestrator_ctl.py <args>`).
   - Report the updated Planner, Executor, Strategy, and `hc` fleet sync result concisely.
3. **No Arguments (`/orchestrator` alone)**:
   - If `[omo-native /orchestrator interactive-panel]` is not already in context, run `agy-omo orch status --json` via `run_command` first to inspect the active `planner`, `executor`, and `strategy`.
   - Call `ask_question` with a single-select menu:
     - `(Recommended) neon-guide — Gemini Neon (High) + Gemini Helium (High)`
     - `neon-heavy — Gemini Neon (XHigh) + Gemini Helium (High)`
     - `omo-guide — Claude Opus 5.5 (High) + Gemini Helium (High)`
     - `claude-pure — Claude Opus 5.5 (High) + Claude Sonnet 5.5 (High) (3P Claude 100%)`
     - `carbon-heavy — Gemini Carbon (High) + Gemini Helium (High)`
     - `neon-pure — Gemini Neon (XHigh) + Gemini Neon (Medium)`
     - `커스텀 모델 직접 조합 (Planner / Executor 개별 선택)` *(if chosen, ask 2 quick `ask_question` prompts to choose Planner and Executor)*
     - `라우팅 전략 전환 (agy-native-first <-> hc-cross-harness)`
   - Execute `agy-omo orch <choice>` via `run_command` and confirm the applied settings and fleet sync count.

## Presets & Shorthands

| Command | Planner | Executor |
|---|---|---|
| `/orchestrator neon-guide` *(default)* | `Gemini Neon (High)` | `Gemini Helium (High)` |
| `/orchestrator neon-heavy` | `Gemini Neon (XHigh)` | `Gemini Helium (High)` |
| `/orchestrator omo-guide` | `Claude Opus 5.5 (High)` | `Gemini Helium (High)` |
| `/orchestrator claude-pure` | `Claude Opus 5.5 (High)` | `Claude Sonnet 5.5 (High)` |
| `/orchestrator carbon-heavy` | `Gemini Carbon (High)` | `Gemini Helium (High)` |
| `/orchestrator neon-pure` | `Gemini Neon (XHigh)` | `Gemini Neon (Medium)` |
| `/orchestrator opus-high sonnet-high` | Shorthand aliases (`opus`, `carbon`, `neon`, `helium`, `sonnet`, `hydrogen` + `-low/-medium/-high/-xhigh`) | |
| `/orchestrator strategy <agy-native-first\|hc-cross-harness>` | Switch global routing strategy | |
