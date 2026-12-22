---
name: hc-orchestration
description: >-
  Orchestrate persistent interactive coding agents (Codex --no-daemon and Claude
  Code) and cross-machine execution across the user's herdr-core (hc) fleet.
  Keeps Antigravity (agy) strictly as top-level / multi-lane Orchestrator only,
  routing worker, review, and research lanes to Codex and Claude.
---

# `hc` (`herdr-core`) Cross-Harness & Multi-Machine Orchestration

Use this skill whenever launching persistent interactive lanes via `hc`, orchestrating Codex (`codex --no-daemon`) and Claude Code (`claude`) workers/reviewers from Antigravity, or operating across the `hc` fleet.

## 1. Core Policy: AGY-Native-First + Interactive `hc` Transport for External/Remote Lanes

- **AGY-Native-First Default (`agy-native-first`)**: Under the default `agy-native-first` strategy, keep normal delegation on native `agy` (`invoke_subagent`, `teamwork`, `swarm`, `run_workflow`). Whenever `hc` is installed, **`hc` is the default execution transport for *configured cross-harness/remote* lanes** (or for all external categories when `routing_strategy` is set to `"hc-cross-harness"`) via `omo-native_agents` (`run`, `hc_launch`, `hc_wait`, `hc_send`, `hc_kill`) and `omo-native_relay` — **NEVER** `-p` or one-shot `codex exec`. Direct `codex exec` / `claude -p` runs only on hosts lacking `hc` or when `OMO_DISABLE_HC_LANES=1`.
- **Safe MCP Wait Slicing (`<= 150s`)**: `omo-native_agents` `run`, `hc_wait`, and `hc_send(wait=true)` slice waits to `<= 150s` (default `120s`) before Antigravity's 3m0s deadline, returning `pending: true, stillRunning: true, laneAddress` so you can continue waiting with `hc_wait` or check `hc_status` without losing the lane.
- **Default rule**: Do **NOT** launch `agy-orch` or `agy-neon` under `hc` for coding, research, or review sub-tasks. Every subordinate `hc` lane must be **Codex** or **Claude Code** (`external_agents.py` / `hc_lanes.py` enforces this guardrail).
- **Multi-lane `agy` exception**: Only launch `agy-orch` / `agy-neon` when an independent epic, separate repository, or isolated multi-turn workflow genuinely requires its own top-level **Orchestrator** (`allowAgyOrchestrator=true` + `orchestratorReason`). Even then, that `agy` lane delegates its own child tasks to Codex/Claude.

## 2. Example Machine Fleet Topology

`deploy_hc_fleet.py` dynamically discovers all connected `hc` machines via `hc machine ls --json` and adapts templates/settings per OS and Codex model cache:

| Example Role / Alias | OS / Arch | Home / User | `hc` Template Directory (relative to home) | Installed Harnesses & Notes |
| --- | --- | --- | --- | --- |
| `local-mac` (local) | macOS arm64 | `~` | `.config/herdr-core/templates` | `agy`, `claude`, `codex` (cached `sol`/`astra`/`luna`), `omo` |
| `linux-workstation` | Linux x86_64 | `~` | `.config/herdr-core/templates` | `agy`, `claude`, `codex`, `omo` |
| `windows-pc` | Windows x64 | `C:\Users\<user>` | `AppData/Roaming/herdr-core/templates` | `agy`, `claude`, `codex`, `omo` |
| `claude-only-mac` | macOS | `~` | `.config/herdr-core/templates` | `agy`, `claude` (`opus`/`sonnet`/`haiku`), `omo` *(no `codex` -> Claude cross-fallback)* |

> **PATH note on remote Unix machines**: Non-login `hc exec --on <m>` shells may omit `~/.local/bin` and `/opt/homebrew/bin`. Prepend `export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"` before running `agy` or `hc` on remote macOS/Linux hosts.

## 3. Standardized `hc` Template Catalog (14 Templates)

Matches OmO 5.1.101's model-matching guide; `deploy_hc_fleet.py` automatically renders each host's optimal Codex slug (`gpt-6.2-*` vs `gpt-6.1-sol`/`gpt-6-astra`) from `~/.codex/models_cache.json`:

| Template | Command Pattern | OmO Category & Role |
| --- | --- | --- |
| `codex-sol` | `codex --no-daemon --dangerously-bypass-approvals-and-sandbox -m <host sol> -c model_reasoning_effort="medium"` | `deep-low` scoped implementation worker |
| `codex-astra` | `codex --no-daemon --dangerously-bypass-approvals-and-sandbox -m <host astra> -c model_reasoning_effort="high"` | `deep-high` / `ultrabrain` frontier reasoning & implementation |
| `codex-reviewer` | `codex --no-daemon --sandbox read-only -m <host astra> -c model_reasoning_effort="high"` | `gate-reviewer` / `plan-reviewer` read-only audit |
| `codex-quick` | `codex --no-daemon --dangerously-bypass-approvals-and-sandbox -m <host luna> -c model_reasoning_effort="low"` | `quick` / `explore` fast edits & discovery |
| `claude` | `claude --dangerously-skip-permissions` | Default interactive Claude Code session (full permissions) |
| `claude-worker` | `claude --dangerously-skip-permissions --model sonnet` | `unspecified-low` / `writing` (& `deep-low` cross-fallback) |
| `claude-opus` | `claude --dangerously-skip-permissions --model opus` | `unspecified-high` / `visual-engineering` / `artistry` (& `deep-high` cross-fallback) |
| `claude-architect` | `claude --dangerously-skip-permissions --permission-mode plan --model opus` | `architect` / `plan-consultant` read-only design |
| `claude-reviewer` | `claude --dangerously-skip-permissions --permission-mode plan --model opus` | Read-only cross-model gate reviewer |
| `claude-quick` | `claude --dangerously-skip-permissions --model haiku` | Fast Claude Haiku worker/discovery (`quick` cross-fallback on hosts without Codex) |
| `agy` | `agy --dangerously-skip-permissions --model gemini-pro-orchestrator-neon` | Default interactive Antigravity (`agy`) session (`Orchestrator (Neon)`, full permissions) |
| `agy-orch` | `agy --dangerously-skip-permissions --model gemini-pro-orchestrator-neon` | **[MULTI-LANE ORCHESTRATOR ONLY]** Independent epic/repo Orchestrator (`Orchestrator (Neon)`) |
| `agy-carbon` | `agy --dangerously-skip-permissions --model gemini-4-carbon-high` | **[FRONTIER CARBON ESCALATION]** Gemini 4 Carbon (High) frontier escalation lane (OmO Fable/Astra tier) |
| `agy-neon` | `agy --dangerously-skip-permissions --model gemini-4-neon-high` | **[MULTI-LANE ORCHESTRATOR ONLY]** Independent deep Neon High lane |

## 4. Non-Negotiable `hc` Execution Rules

1. **Always run agents with `--bg` and interactively**: Never stream a foreground TUI (`hc run` without `--bg`) and never use one-shot print mode (`-p`) inside `hc` — terminals must stay watchable and steerable. Claude `hc` child lanes ALWAYS include `--dangerously-skip-permissions` (with `--permission-mode plan` added for read-only roles).
2. **Codex MUST use `--no-daemon`**: Without `--no-daemon`, Codex commands execute outside `hc` control.
3. **Pass the initial task in `hc run`**: Templates merge their instructions and your task into the first message. Always inspect `first_message.sent` (`hc get <t>`); if `false`, run `hc read <t>` first before deciding whether to resolve a prompt or resend.
4. **Never use `sleep` or polling loops**: Use `hc wait <t>`, `hc wait <t> --output <pattern>`, or `hc wait --children all` (preferred when waiting on multiple children). **One `hc wait` per tool call** — end the tool call when `hc wait` returns so incoming `hc send` reports arrive.
5. **Enforce scope & parent reporting**: Tell every spawned child its exact file/directory scope, forbid nested subagents/terminals unless explicitly assigned, and instruct it to report completion or blockers with `hc send $HC_TERMINAL_ID`.
6. **Remote files & commands**:
   - `hc exec --on <m> "<cmd>"` runs without creating a persistent terminal.
   - `hc file read|write|edit --on <m> <path>` uses `$HOME`-relative paths on **Unix** (e.g. `.gemini/antigravity-cli/settings.json`), never `~/...`. On **Windows** targets (where `doriface-host` runs under `C:\Windows\System32`), resolve `%USERPROFILE%` first and pass an **absolute** path (`C:\Users\<user>\...`) — `hc_fleet_transport.py` handles this automatically.
7. **Always Auto-Deploy Updates to the `hc` Fleet**:
   - Updating plugins or tools (`install.py`, `omo_sync.py --upgrade`, `tool_updates.py --upgrade`) automatically deploys to all connected `hc` machines (`deploy_hc_fleet.py --hot-reload-lanes`) unless explicitly opted out via `--no-fleet` / `--local-only` (remote legs pass `--no-fleet` / `--local-only` + `OMO_IN_FLEET_DEPLOY=1` to prevent recursion).
8. **Never run `hc server stop` or `hc server restart`** unless the user explicitly asks — it affects all live terminals on that machine.
