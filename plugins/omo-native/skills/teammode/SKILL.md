---
name: teammode
description: >-
  Coordinate parallel subagent specialists with isolated git branch workspaces,
  cross-harness Codex/Claude workers, and independent final gate verification.
---

# Team Mode (OmO 5.1.99 Native Parallel Orchestration)

Coordinate parallel specialists cleanly under `omo-orchestrator` (`agy`) without file conflicts or premature completion claims.

## Choosing the Orchestration Primitive
- **Parallel isolated edits (`teammode`)**: Launch parallel `invoke_subagent(..., Workspace="branch")` workers or `omo-native_agents` (`run` / `hc_launch` for `codex-worker` / `claude-worker`).
- **Staged/diamond dependency graph**: Use `run_workflow` + `dag_store.py` (`agy-dag`).
- **Native `/swarm` board**: Use `swarm` **only** when the user explicitly invoked `/swarm`.

## Role Assignment (AGY-First: Neon Orchestrator + Selective Carbon Frontier, Codex/Claude Auxiliary)
- **Default Orchestrator**: `omo-orchestrator` on **`Orchestrator (Neon)`** (`gemini-pro-orchestrator-neon`) — add `--carbon` only for frontier planning sessions
- **Codebase & Docs**: `explore` (`flash_lite` / Hydrogen Low), `librarian` (`flash` / Hydrogen Medium)
- **Selective Frontier Escalation (`pro` → Carbon High, OmO Fable/Astra equivalent)**: `architect`, `plan-consultant`, `plan-reviewer`, `ultrabrain`, `deep-high`, `visual-engineering`, `artistry`, `omo-native-gate-reviewer` / `gate-reviewer`
- **Media Context Firewall & Standard Balanced**: `multimodal-looker` (`flash` / Neon Medium), `deep-low` / `unspecified-low` / `deep-worker` (`inherit` / Neon Medium)
- **Agile / QA / Writing**: `writing`, `quick`, `omo-native-qa-executor` / `qa-executor` (`flash` / Hydrogen)
- **Auxiliary Cross-Model / Remote `hc` Specialists**: optional `codex-worker`, `claude-worker`, `codex-reviewer`, `claude-reviewer` for orthogonal blind-spot checks or remote execution (never a panel).

## Rules
- Never launch `agy-orch`/`agy-neon` under `hc` as routine workers.
- Merge/integrate `Workspace="branch"` edits cleanly, run checks on disk, and verify reports directly before closing.
