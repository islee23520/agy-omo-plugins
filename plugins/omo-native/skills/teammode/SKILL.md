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

## Role Assignment (AGY-First Native Primary, Codex/Claude Auxiliary)
- **Planner / Orchestrator**: `omo-orchestrator` on **`Orchestrator (Carbon)`** (`gemini-pro-orchestrator`)
- **Codebase & Docs**: `explore` (`flash_lite`), `librarian` (`flash`)
- **Design & Planning**: `architect` (`pro` / Carbon High), `plan-consultant` (`pro` / Carbon High), `plan-reviewer` (`pro` / Neon High)
- **Media Context Firewall**: `multimodal-looker` (`flash` / Carbon Medium) for screenshots/PDFs/video
- **Primary Native Implementation**: `deep-low` / `unspecified-low` / `deep-worker` (`inherit` Carbon), `deep-high` / `ultrabrain` (`pro` Neon), `visual-engineering` / `artistry` (`pro` Carbon), `writing` / `quick` (`flash` Hydrogen)
- **Verification**: `omo-native-qa-executor` / `qa-executor` (`flash`), then ONE independent `omo-native-gate-reviewer` / `gate-reviewer` (`pro` Neon)
- **Auxiliary Cross-Model / Remote `hc` Specialists**: optional `codex-worker`, `claude-worker`, `codex-reviewer`, `claude-reviewer` for orthogonal blind-spot checks or remote execution (never a panel).

## Rules
- Never launch `agy-orch`/`agy-neon` under `hc` as routine workers.
- Merge/integrate `Workspace="branch"` edits cleanly, run checks on disk, and verify reports directly before closing.
