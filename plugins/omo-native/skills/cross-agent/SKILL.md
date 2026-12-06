---
name: cross-agent
description: "Auxiliary Codex, Claude Code, and remote/local `hc` orchestration inside `omo-native` (`ulw`, `agy-dag`, `ulw-execute`, `review-work`). Keeps `Orchestrator (Neon)` + selective `Carbon` frontier and native `agy` subagents primary, while routing auxiliary cross-model/remote tasks via OmO 5.1.99 category matching."
---

# cross-agent — Auxiliary Multi-Harness Orchestration (`codex` / `claude` / `hc`)

`omo-native` uses **Antigravity (`agy` — `Orchestrator (Neon)` default + selective `Carbon` frontier escalation + native subagents)** as the **primary** environment, and provides `codex` (`codex exec`), `claude` (`claude -p`), and `hc` as **auxiliary specialists** for orthogonal cross-model gate reviews, remote machine execution, long-lived background terminals, and quota offloading. (Pass `harness="agy"` to `omo-native_agents run` to allocate `gemini-4-carbon-high` on frontier categories directly on `agy`.)

## 1. AGY-First Guardrail (`agy` Primary & Orchestrator, Codex/Claude Auxiliary)

- **Auxiliary Subagents & `hc` workers**: When delegating outside native `agy` subagents or launching persistent `hc` terminals, use **Codex** and **Claude Code** (`codex-worker`, `codex-reviewer`, `claude-worker`, `claude-architect`, `claude-reviewer`, or `omo-native_agents` `run`/`hc_launch`).
- **Cross-fallback (`fallback="cross"`, default)**: When `codex` is absent on a host (e.g. a Claude-only host), `external_agents.py` falls back across harnesses (`codex -> claude`). When **`claude` CLI is unavailable** (missing binary OR runtime rate-limit/quota/auth/service failure), `external_agents.py` automatically falls back to **`agy -p` on Antigravity's 3P Claude quota** (`claude-opus-5-5-*` / `claude-sonnet-5-5-*`) — never silently falling back to Gemini quota.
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

## 2. OmO 5.1.99 Category → Model-Matching Table

Codex slugs adapt automatically per host from `~/.codex/models_cache.json` (`astra`: `gpt-6.2-astra` → `gpt-6-astra`; `sol`: `gpt-6.2-sol` → `gpt-6.1-sol` → `gpt-6-sol`; `luna`: `gpt-6-luna-fast` → `gpt-6-luna`).

| OmO Category / Role | Primary Harness & Model | Cross-Fallback (`codex ↔ claude`) | `hc` Template (Primary / Fallback) |
|---|---|---|---|
| `ultrabrain` | `codex` `astra` (`max`) | `claude` `opus` (`max`) | `codex-astra` / `claude-opus` |
| `deep-high` | `codex` `astra` (`high`) | `claude` `opus` (`high`) | `codex-astra` / `claude-opus` |
| `deep-low` | `codex` `sol` (`medium`) | `claude` `sonnet` (`medium`) | `codex-sol` / `claude-worker` |
| `gate-reviewer` | `codex` `astra` (`high`, read-only) | `claude` `opus` (`high`, `plan`) | `codex-reviewer` / `claude-reviewer` |
| `plan-reviewer` | `codex` `astra` (`xhigh`, read-only) | `claude` `opus` (`high`, `plan`) | `codex-reviewer` / `claude-reviewer` |
| `architect` | `claude` `opus` (`high`, `plan`) | `codex` `astra` (`high`, read-only) | `claude-architect` / `codex-astra` |
| `plan-consultant` | `claude` `opus` (`high`, `plan`) | `codex` `astra` (`high`, read-only) | `claude-architect` / `codex-astra` |
| `unspecified-high` | `claude` `opus` (`medium`) | `codex` `sol` (`high`) | `claude-opus` / `codex-sol` |
| `visual-engineering` / `artistry` | `claude` `opus` (`high`) | `codex` `sol` (`medium`) | `claude-opus` / `codex-sol` |
| `unspecified-low` / `writing` | `claude` `sonnet` (`medium`/`low`) | `codex` `sol` (`medium`/`low`) | `claude-worker` / `codex-sol` |
| `quick` / `explore` / `librarian` | `codex` `luna` (`low`) | `claude` `haiku` (`medium`) | `codex-quick` / `claude-quick` |

## 3. Invocation Surfaces

| Need | How to Invoke |
|---|---|
| **Subagent inside `ulw` / `ulw-execute` / `review-work`** | `invoke_subagent(TypeName="codex-worker" \| "codex-reviewer" \| "claude-worker" \| "claude-architect" \| "claude-reviewer", Workspace="branch")` |
| **Inspect host-resolved routing** | `omo-native_agents` `route` (or `python3 -I ~/.gemini/config/plugins/omo-native/scripts/external_agents.py route --all`) |
| **Direct MCP call (or `call_tool` inside `run_workflow`)** | `omo-native_agents` `run(category="deep-low", prompt=..., cwd=..., fallback="cross")` |
| **Long-lived interactive worker lane (`hc`)** | `omo-native_agents` `hc_launch` (`codex-sol`, `codex-astra`, `codex-reviewer`, `codex-quick`, `claude-worker`, `claude-opus`, `claude-architect`, `claude-reviewer`, `claude-quick`) |

## 4. Discovery & Sandboxing

- Run `omo-native_agents` `discover(includeRemote=true)` to inspect Codex/Claude availability across all connected `hc` machines.
- Read-only roles (`reviewer`, `architect`, `researcher`) enforce `codex exec --sandbox read-only` or `claude -p --permission-mode plan --tools Read,Grep,Glob`.
- Write roles (`implementer`, `quick`) use `codex exec --full-auto` or `claude -p --permission-mode acceptEdits`; isolate concurrent writers with `Workspace="branch"` or separate git worktrees.
- Pass `machine="<hc-machine-name>"` to `run` or `hc_launch` to execute on a capable remote host (`linux-box`, `windows-pc`, `mac-workstation`).
