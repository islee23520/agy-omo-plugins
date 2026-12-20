---
name: orch
description: "Short alias for `/orchestrator`: switch Antigravity's 2-phase Orchestrator (Planner + Executor), OmO Model Matching presets, routing strategy, and hc fleet sync. Don't use for unrelated coding tasks."
---

# `/orch` — Instant Antigravity Orchestrator Configurator

Follow the first matching case below:

1. **PreInvocation Already Applied (`[omo-native /orchestrator instant-applied]` in context)**:
   - Confirm the applied `planner`, `executor`, `strategy`, and `hc` fleet sync status in 1 concise line without calling extra tools.
2. **Arguments Provided** (e.g., `/orch omo-guide`, `/orch claude-pure`, `/orch carbon-heavy`, `/orch opus-high sonnet-high`, `/orch strategy hc-cross-harness`, `/orch status`, `/orch reset`):
   - Run `agy-omo orch <args>` via `run_command` (fallback: `python3 -X utf8 -I ~/.gemini/config/plugins/omo-native/scripts/orchestrator_ctl.py <args>`).
   - Report the updated Planner, Executor, Strategy, and `hc` fleet sync result concisely.
3. **No Arguments (`/orch` alone)**:
   - If `[omo-native /orchestrator interactive-panel]` is not already in context, run `agy-omo orch status --json` via `run_command` first to read the current `planner`, `executor`, and `strategy`.
   - Call `ask_question` with a single-select menu:
     - `(Recommended) neon-guide — Gemini Neon (High) + Gemini Helium (High)`
     - `neon-heavy — Gemini Neon (XHigh) + Gemini Helium (High)`
     - `omo-guide — Claude Opus 5.5 (High) + Gemini Helium (High)`
     - `claude-pure — Claude Opus 5.5 (High) + Claude Sonnet 5.5 (High) (3P Claude 100%)`
     - `carbon-heavy — Gemini Carbon (High) + Gemini Helium (High)`
     - `neon-pure — Gemini Neon (XHigh) + Gemini Neon (Medium)`
     - `커스텀 모델 직접 조합 (Planner / Executor 개별 선택)` *(if chosen, ask 2 quick `ask_question` prompts for Planner and Executor)*
     - `라우팅 전략 전환 (agy-native-first <-> hc-cross-harness)`
   - Execute `agy-omo orch <choice>` via `run_command` and confirm the updated state.
