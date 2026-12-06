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

## Role Assignment (OmO 5.1.99 Native Agents)
- **Codebase & Docs**: `explore` (`flash_lite`), `librarian` (`flash`)
- **Design & Planning**: `architect` (`pro`), `plan-consultant` (`pro`), `plan-reviewer` (`pro`)
- **Media Context Firewall**: `multimodal-looker` (`flash`) for screenshots/PDFs/video
- **Implementation**: `deep-low`, `deep-high`, `ultrabrain`, `visual-engineering`, `writing`, `codex-worker`, `claude-worker`
- **Verification**: `omo-native-qa-executor` / `qa-executor`, then ONE independent `omo-native-gate-reviewer` / `gate-reviewer` (never a panel).

## Rules
- Never launch `agy-orch`/`agy-neon` under `hc` as routine workers.
- Merge/integrate `Workspace="branch"` edits cleanly, run checks on disk, and verify reports directly before closing.
