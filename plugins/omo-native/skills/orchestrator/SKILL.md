---
name: orchestrator
description: "Configure Antigravity session mode (direct vs 2-phase), model presets (omo-neon, omo-orch, carbon-max), routing strategy, and hc fleet sync."
---

# `/orchestrator` — Native Antigravity Session Mode, Orchestrator & OmO Routing Configurator

Follow the first matching case below:

1. **PreInvocation Already Applied (`[omo-native /orchestrator instant-applied]` in context)**:
   - Confirm the applied `mode`, `direct` / `planner`+`executor`, `strategy`, `floor`, and `hc` fleet sync status in 1 concise line without calling extra tools.
2. **Arguments Provided** (e.g., `/orchestrator omo-neon`, `/orchestrator omo-helium`, `/orchestrator omo-orch`, `/orchestrator omo-orch-helium`, `/orchestrator neon-direct`, `/orchestrator carbon-max`, `/orchestrator carbon-neon`, `/orchestrator neon-guide`, `/orchestrator strategy omo-hybrid`, `/orchestrator status`, `/orchestrator reset`):
   - Run `agy-omo orch <args>` via `run_command` (fallback if `agy-omo` is not on PATH: `python3 -X utf8 -I ~/.gemini/config/plugins/omo-native/scripts/orchestrator_ctl.py <args>`).
   - Report the updated Mode, Model(s), Strategy, Reasoning Floor, and `hc` fleet sync result concisely.
3. **No Arguments (`/orchestrator` alone)**:
   - If `[omo-native /orchestrator interactive-panel]` is not already in context, run `agy-omo orch status --json` via `run_command` first to inspect the active `sessionMode`, `directModel`, `orchestrator`, `strategy`, and `reasoningFloor`.
   - Call `ask_question` with a single-select menu:
     - `(Recommended) omo-neon — Direct Gemini Neon (High) + omo-hybrid hc Codex + Neon floor (Carbon reserved strictly for frontier roles)`
     - `omo-helium — Direct Gemini Neon (High) + omo-hybrid hc Codex + Helium floor (unlocks Gemini Helium XHigh/High/Medium for parallel execution, QA, writing, quick, explore, librarian)`
     - `omo-orch — Neon (High) + Neon (Medium) 2-phase + omo-hybrid hc Codex + Neon floor (No-Helium)`
     - `omo-orch-helium — Neon (High) + Helium (XHigh) 2-phase + omo-hybrid hc Codex + Helium floor`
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
| `/orchestrator omo-helium` *(alias `helium-hybrid`)* | Direct `Gemini Neon (High)` + Helium XHigh/High/Medium subagents | `omo-hybrid` + `floor=helium` |
| `/orchestrator omo-orch` *(alias `neon-orch`)* | `Gemini Neon (High)` + `Gemini Neon (Medium)` | `omo-hybrid` + `floor=neon` |
| `/orchestrator omo-orch-helium` *(alias `neon-helium-orch`)* | `Gemini Neon (High)` + `Gemini Helium (XHigh)` | `omo-hybrid` + `floor=helium` |
| `/orchestrator neon-direct` *(alias `neon-high-direct`)* | Direct `Gemini Neon (High)` | Keeps current strategy |
| `/orchestrator neon-xhigh-direct` | Direct `Gemini Neon (XHigh)` | Keeps current strategy |
| `/orchestrator carbon-max` *(alias `omo-max`, opt-in)* | Direct `Gemini Carbon (High)` | `omo-hybrid` + `floor=neon` |
| `/orchestrator carbon-direct` *(opt-in)* | Direct `Gemini Carbon (High)` | Keeps current strategy |
| `/orchestrator carbon-neon` | `Gemini Carbon (High)` + `Gemini Neon (High)` | Keeps current strategy |
| `/orchestrator carbon-neon-xhigh` | `Gemini Carbon (High)` + `Gemini Neon (XHigh)` | Keeps current strategy |
| `/orchestrator neon-helium-xhigh` | `Gemini Neon (High)` + `Gemini Helium (XHigh)` | Keeps current strategy |
| `/orchestrator neon-guide` | `Gemini Neon (High)` + `Gemini Helium (High)` | Keeps current strategy |
| `/orchestrator carbon-heavy` | `Gemini Carbon (High)` + `Gemini Helium (High)` | Keeps current strategy |
| `/orchestrator claude-pure` | `Claude Opus 5.5 (High)` + `Claude Sonnet 5.5 (High)` | Keeps current strategy |
| `/orchestrator direct <model>` | Direct single-model (`neon-high`, `neon-xhigh`, `carbon-high`, ...) | Sets `session_mode="direct"` |
| `/orchestrator strategy <auto\|omo-hybrid\|agy-native-first\|hc-cross-harness>` | Switch global routing strategy (`auto` enables `omo-hybrid` when `hc` is installed) | Syncs across `hc` fleet |
| `/orchestrator ack-orchestrator` / `unack-orchestrator` | Silence/re-enable the `SessionStart` 2-phase Orchestrator model advisor prompt | Persists in `agy-omo.jsonc` |

Additional lightweight Helium presets: `omo-guide`, `neon-heavy`, `neon-pure`. `install.py` and `deploy_hc_fleet.py` preserve `session_mode: "direct"` models in `settings.json` and align `.dori/config.json` `defaultModel` when present.

## Evidence-Backed Role Matrix (`omo-helium` / `reasoning_floor: "helium"`)

Grounded in official Antigravity benchmark releases (Nov–Dec 2026):

| Model Tier | Benchmark Grounding | Assigned Roles (`omo-helium` / `floor=helium`) |
|---|---|---|
| **Gemini 4 Carbon (High)** | #1 CursorBench 4.0 & WANDR; deepest long-horizon architecture, security & visual-engineering | `architect`, `plan-consultant`, `visual-engineering`, `artistry` (+ Codex-unavailable frontier fallbacks) |
| **Gemini 4 Neon (High / XHigh)** | #1 AA Coding Agent Index (58.6), #1 Zapier AutomationBench (56.3%), AA Intelligence Index 61 (XHigh), lowest fabrication, 32% lower cost than Carbon | Direct main orchestrator/planner (`Gemini Neon (High)`), `unspecified-high`, `multimodal-looker`, `dream` |
| **Gemini Helium (XHigh / High / Medium)** | #1 efficiency class on AA Intelligence Index v5.1 (**55 at XHigh** — 90% of Neon), >40% fewer output tokens vs Hydrogen at High, **2x faster** coding turns, **SWE-sweep 18.9%** (vs Hydrogen 13.5%), **54% fewer repeat file reads**, flags unverified assumptions & clean parallel tool batching | `deep-worker` (AGY fallback) & `qa-executor` / `omo-native-qa-executor` (`Helium XHigh`); `unspecified-low`, `writing`, `quick`, `quick-worker`, `librarian`, `reflection` (`Helium High`); `explore` (`Helium Medium`) |
| **Gemini 4 Hydrogen (Low)** | Superseded by Helium for coding/mapping (13.5% SWE-sweep, +40% output tokens); reserved strictly for ultra-lightweight extraction | `facts`, `kibitzer` (`Hydrogen Low`); blocked by `SubagentModelTierGuard` on coding/QA workers |
| **Codex `gpt-6.3-astra` / `gpt-6.2-sol`** | Independent cross-model frontier reasoning & adversarial verification over interactive `hc` lanes | `ultrabrain`, `deep`, `deep-high`, `deep-low`, `plan-reviewer`, `gate-reviewer`, `omo-native-gate-reviewer`, `omo-native-code-reviewer` |

## Routing Strategies & Live Hot-Reload (`~/.omo/agy-omo.jsonc`)

- **`auto` (default)**: Auto-enables `omo-hybrid` (`hc` cross-harness ON) whenever `hc` is installed, else `agy-native-first`.
- **`omo-hybrid`**: Routes GPT-frontier & independent cross-model review roles (`ultrabrain`, `deep`, `deep-high`, `deep-low`, `deep-worker`, `plan-reviewer`, `gate-reviewer`, `omo-native-gate-reviewer`, `omo-native-code-reviewer`) to interactive `hc` Codex lanes (`gpt-6.3-astra` / `gpt-6.2-sol` via `omo-native_agents.run`, never `-p`/`codex exec`), while keeping `architect`, `plan-consultant`, `artistry`, `visual-engineering`, `multimodal-looker`, `writing`, `unspecified-*`, `qa-executor`, `dream`, `reflection`, `quick`, `explore`, `librarian`, `facts`, `kibitzer` on native `agy` with exact `Model` enum labels and `reasoning_floor: "neon"` (upgrading Helium/Hydrogen coding/QA workers to `Gemini Neon`). Automatically falls back to native `agy` Carbon/Neon on hosts without Codex.
- **`agy-native-first`**: Routes default categories on native `agy` (`invoke_subagent` / `swarm` / `run_workflow`), honoring explicit Codex overrides in `agy-omo.jsonc`.
- **`hc-cross-harness`**: Routes all external categories to interactive `hc` lanes (`codex` / `claude`) per `default_model_chains.json` and user overrides in `~/.omo/omo.jsonc`.
- **Live Config Hot-Reload (`hook_pre_invoke.py`)**: Tracks `lastConfigDigest` (`~/.omo/agy-omo.jsonc`, `~/.omo/omo.jsonc`, `settings.json`) and injects a refreshed `[omo-native agy-model-policy]` + `[omo-native dispatch]` block on the next turn whenever config or plugin files change.
- **Startup Model-Mode Advisor**: `SessionStart` uses `dori_handshake.py` to suppress interactive `ask_question` nags in `DORI_LANE`, `agy acp`, `fap-drivers`, subagent, and `-p` runs. In interactive sessions on 2-phase `Orchestrator` or below-Neon direct models, `[omo-native model-mode-advisor]` prompts via `ask_question` to switch to `(Recommended) omo-neon`, `omo-orch`, `carbon-max`, or silence with `agy-omo orch ack-orchestrator`.
