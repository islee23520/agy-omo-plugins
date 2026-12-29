---
name: cross-agent
description: "Orchestrate auxiliary Codex, Claude Code, and `hc` lanes inside `omo-native` using `default_model_chains.json` category matching and cross-fallback."
---

# cross-agent — `omo-hybrid` & Multi-Harness `hc` Orchestration (`codex` / `claude` / `hc`)

`omo-native` supports three routing strategies in `~/.omo/agy-omo.jsonc` — **`omo-hybrid`** (active interactive `hc` Codex lanes for GPT-frontier reasoning, implementation, and independent cross-model reviews + exact `Model`-pinned AGY Carbon/Neon native subagents with zero Helium downgrade), **`agy-native-first`**, and **`hc-cross-harness`** — alongside both Direct Single-Model (`omo-neon` / `carbon-max` / `carbon-direct` / `neon-direct`) and 2-phase Orchestrator (`omo-orch` / `carbon-neon` / `neon-guide`) session modes.

## 1. Interactive `hc` Child-Lane Transport & Cross-Fallback

- **Interactive `hc` Child Lanes (Never `-p` / `codex exec`)**: When routing selects Codex or Claude (`omo-hybrid` GPT-frontier/review roles, explicit request, `agy-omo.jsonc` override, remote machine, or `routing_strategy="hc-cross-harness"`), `hc` is the default transport — launching interactive child lanes (`hc run --bg` via host `hc templates --json`) through `omo-native_agents` (`run`, `hc_launch`, `hc_wait`, `hc_send`, `hc_kill`) and **NEVER** `-p` or `codex exec` print mode. Blocking MCP calls slice waits to `<= 150s` (default `120s`) and return `pending: true` + `laneAddress` if still running. Direct `codex exec` / `claude -p` runs only on hosts where `hc` is not installed or when `OMO_DISABLE_HC_LANES=1`.
- **Cross-fallback (`fallback="cross"`, default)**: When `codex` is absent on a host (e.g. a Claude-only host), `external_agents.py` falls back across harnesses (`codex -> claude`). When **`claude` CLI is unavailable** (missing binary, disabled in `disabled_harnesses`, or runtime rate-limit/quota/auth/service failure), `external_agents.py` automatically falls back to **`agy` on Antigravity's 3P Claude quota** (`claude-opus-5-5-*` / `claude-sonnet-5-5-*`) — never silently falling back to Gemini quota.
- **`agy` under `hc` gated**: `hc_launch` blocks `agy-orch` / `agy-neon` unless `allowAgyOrchestrator=true` and a concrete `orchestratorReason` are supplied for an independent multi-lane Orchestrator (separate epic/repo/worktree).

### Claude CLI Unavailable → `agy` 3P Claude Quota Mapping

| Claude Tier & Effort | `agy` 3P Claude Quota Model (`agy -p --model ...`) |
|---|---|
| `opus` (`high` / `xhigh` / `max`) | `claude-opus-5-5-high` |
| `opus` (`medium`) | `claude-opus-5-5-medium` |
| `opus` (`low`) | `claude-opus-5-5-low` |
| `sonnet` (`high` / `xhigh` / `max`) | `claude-sonnet-5-5-high` |
| `sonnet` (`medium`) | `claude-sonnet-5-5-medium` |
| `sonnet` (`low`) / `haiku` | `claude-sonnet-5-5-low` |

## 2. Standalone Category → Model-Matching Table (`default_model_chains.json`)

Chains resolve from user overrides in `~/.omo/omo.jsonc` / `~/.omo/agy-omo.jsonc` and fall back to the bundled MIT `default_model_chains.json`. Codex slugs adapt automatically per host from `~/.codex/models_cache.json` (`astra`: `gpt-6.3-astra` → `gpt-6.2-astra`; `sol`: `gpt-6.2-sol` → `gpt-6.1-sol`; `luna`: `gpt-6-luna-fast` / `gpt-6-luna` with optional `-c service_tier="fast"`).

| Category / Role | Primary Harness & Model | Cross-Fallback (`codex ↔ claude`) | `hc` Template (Primary / Fallback) |
|---|---|---|---|
| `ultrabrain` | `codex` `astra` (`max`) | `claude` `fable`/`opus` (`max`) | `codex-astra` / `claude-fable` |
| `deep-high` | `codex` `astra` (`high`) | `claude` `fable`/`opus` (`high`) | `codex-astra` / `claude-opus` |
| `deep` / `deep-low` | `codex` `astra`/`sol` (`medium`) | `claude` `sonnet` (`medium`) | `codex-sol` / `claude-worker` |
| `gate-reviewer` | `codex` `astra` (`high`, read-only) | `claude` `opus` (`high`, `plan`) | `codex-reviewer` / `claude-reviewer` |
| `plan-reviewer` | `codex` `astra` (`xhigh`, read-only) | `claude` `opus` (`high`, `plan`) | `codex-reviewer` / `claude-reviewer` |
| `architect` | `claude` `fable`/`opus` (`high`, `plan`) | `codex` `astra` (`high`, read-only) | `claude-architect` / `codex-astra` |
| `plan-consultant` | `claude` `fable`/`opus` (`max`, `plan`) | `codex` `astra` (`high`, read-only) | `claude-architect` / `codex-astra` |
| `unspecified-high` | `claude` `opus` (`medium`) | `codex` `sol` (`high`) | `claude-opus` / `codex-sol` |
| `visual-engineering` / `artistry` | `claude` `fable`/`opus` (`high`) | `codex` `sol` (`medium`) | `claude-opus` / `codex-sol` |
| `unspecified-low` / `writing` | `claude` `sonnet` (`medium`/`low`) | `codex` `sol` (`medium`/`low`) | `claude-worker` / `codex-sol` |
| `quick` / `explore` / `librarian` | `codex` `luna` (`low`) | `claude` `haiku` (`medium`) | `codex-quick` / `claude-quick` |

## 3. Invocation Surfaces

| Need | How to Invoke |
|---|---|
| **Subagent inside `ulw` / `ulw-execute` / `review-work`** | `invoke_subagent(TypeName="codex-worker" \| "codex-reviewer" \| "claude-worker" \| "claude-architect" \| "claude-reviewer", Workspace="branch")` |
| **Inspect host-resolved routing & `hc templates --json`** | `omo-native_agents` `discover` / `route` (or `agy-omo doctor`) |
| **Interactive `hc` child lane (preferred when `hc` is installed)** | `omo-native_agents` `run(category="deep-low", prompt=..., cwd=..., fallback="cross")` (auto `hc-lane`) or `hc_launch` + `hc_wait` + `hc_send` + `hc_kill` |

## 4. Discovery & Sandboxing

- Run `omo-native_agents` `discover(includeRemote=true)` (or `hc templates --json`) to inspect `hc_lane_mode`, template models, and remote `hc` machines.
- Read-only roles (`reviewer`, `architect`, `researcher`) enforce `--sandbox read-only` (Codex) or `--permission-mode plan` (Claude) inside `hc` (or direct CLI fallback on non-`hc` hosts).
- Write roles (`implementer`, `quick`) isolate concurrent writers with `Workspace="branch"` or separate git worktrees; clean up finished lanes with `hc_kill`.
- Pass `machine="<hc-machine-name>"` to `run` or `hc_launch` to execute on a capable remote host (`hc run --bg --on <machine>`).

## 5. Concurrency, Fast Tier, Quota Policy & Cognitive Tier Guard

- **Unrestricted External Concurrency (`task.model_concurrency`)**: External GPT/Codex lanes (`gpt-6.3-astra`, `gpt-6.2-sol`, `gpt-6-luna-fast`) are uncapped by default (`DEFAULT_MODEL_CONCURRENCY = {}`). Positive `task.model_concurrency` limits apply only when explicitly configured (setting `"gpt-6.3-astra": 0` or `"astra": 0` in `~/.omo/agy-omo.jsonc` overrides provider-prefixed caps from `~/.omo/omo.jsonc`). When a cap is reached, `hc_launch("codex-astra")` / `harness="codex"` enforces it while `run(category=...)` (`harness="auto"`) overflows onto `codex-sol` (`gpt-6.2-sol:high`); read-only non-template Codex `hc` launches pass `[PROMPT]` directly.
- **On-Demand Codex Fast Tier**: Pass `serviceTier="fast"` (or `priority`) to `omo-native_agents` `run`, `--fast` / `--service-tier fast` on CLI, or `hc_launch(template="codex-sol-fast" | "codex-quick-fast")`, or set `cross_harness.codex_service_tier: "fast"` in `~/.omo/agy-omo.jsonc`.
- **Quota-Aware Allocation**: Disabled (`"quota_balance": false`) so categories stay strictly on their configured models; even if enabled, AGY-first, Claude-first, and `DEFAULT_ASTRA_TARGETS` remain pinned.
- **Cognitive Tiering & `SubagentModelTierGuard` (`PreToolUse`)**:
  - `pro` → Carbon-Essential Frontier & Codex-Unavailable Fallbacks (`architect`, `visual-engineering`, `plan-consultant`, `artistry`, plus Codex fallbacks `ultrabrain`, `deep-high`, `plan-reviewer`, `gate-reviewer`, `omo-native-gate-reviewer`, `omo-native-code-reviewer`).
  - `inherit` → Everyday Neon Balanced (`deep`, `deep-low`, `deep-worker`, `unspecified-high`, `unspecified-low`, `writing`, `multimodal-looker`, `omo-native-qa-executor`, `qa-executor`, `dream`).
  - `flash` / `flash_lite` → Agile Neon/Hydrogen Discovery (`quick`, `quick-worker`, `reflection`, `librarian`, `explore`, `facts`, `kibitzer`).
  - Ranks all 21 valid `invoke_subagent` `Model` enum values, enforces `min_tier` and `reasoning_floor` (`"neon"` blocks weak Helium/Hydrogen/`flash` on coding & QA subagents), and prevents accidental `inherit`→Helium downgrades.
