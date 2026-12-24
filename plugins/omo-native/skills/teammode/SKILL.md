---
name: teammode
description: >-
  Unified Team Mode for Antigravity (agy): routes teammode / 팀모드 / team_create
  natively through Antigravity's built-in teamwork subagent and live swarm board,
  complemented by OmO cognitive-tier specialists, branch-isolated subagents,
  auxiliary Codex/Claude hc lanes, and independent final gate verification.
---

# Team Mode (Native `agy` Teamwork + Swarm Enhanced by OmO)

> **Attached Native Substrate (Always Run On Top Of)**: Antigravity's native **`teamwork`** (`invoke_subagent(TypeName="teamwork")`) + native **`swarm`** board (`~/.gemini/antigravity-cli/builtin/skills/native_swarm_coordination/SKILL.md` & `swarm_pane/SKILL.md`).

Run `teammode` / `팀모드` / `team_create` directly on **Antigravity's native multi-agent harness** rather than bypassing built-ins, enhanced with OmO's cognitive tiering, real-surface verification, and cross-model gate discipline.

## 1. Native-First Team Ladder (Choose by Work Shape — Zero Artificial Restrictions)

1. **Multi-milestone, repository-scale, or full adversarial team (Primary `teammode` / `팀모드` -> Native `teamwork`)**:
   - Dispatch Antigravity's built-in **`teamwork`** orchestrator directly:
     `invoke_subagent(TypeName="teamwork", Role="Teamwork Coordinator", Prompt="<goal, scope, constraints, acceptance criteria>")`
     *(or run `/teamwork <goal>` directly)*.
   - Brings Antigravity's full native team architecture: scoping & milestones (`Sentinel` + `Project Orchestrator`), read-only `Explorers`, exclusive-ownership `Workers`, and independent adversarial gates (`Critic`, `Challenger`, `Auditor`, `Success Auditor`).
   - Enhance with OmO discipline: keep `.omo/` ledger/plan continuity if active and optionally add an orthogonal cross-model check (`codex-reviewer`/`claude-reviewer`) on critical changes.

2. **Broad parallel file/package slices with live peer handoffs (Native `swarm` Board)**:
   - Use Antigravity's native **`swarm`** tool (`swarm{action:"title"|"add"|"status"|"model"|"kill"}`, `post_message`, `read_board`, `swarm_wait`, `/swarm board` TUI) directly whenever parallel workers + a `@verifier` benefit from a shared message board — **available on every `teammode` or `team_create` run without requiring `/swarm`**.
   - Follow `~/.gemini/antigravity-cli/builtin/skills/native_swarm_coordination/SKILL.md`: lean sizing (`2–5` vertical slices), strict file ownership (`workspace:"share"` or `"branch"` for overlapping builds/edits), warm-worker reuse, and `@verifier` on `3+` workers.

3. **Swarm × Dynamic Workflow Superset (Dependency Waves + Hybrid `swarm_group` / `hc_lane` + `DagCache`)**:
   - When tasks combine upstream/downstream dependencies, fingerprint resume (`DagCache`), budget caps, `hc` cross-harness lanes, and live swarm board/fork/verifier events, use the unified `agy-dag` superset (`agy-omo dag run --file graph.json` with `mode: "agent" | "hc_lane" | "swarm_group"`, `agy-omo dag board`, `agy-omo dag fork`). Both native `swarm` calls and `DagCache` runs project live into `$TMPDIR/omo-native-surface/<sha256(convId)[:24]>/orchestration.json`.

4. **Scoped OmO category-specialized or cross-harness (`codex`/`claude`/`hc`) teams**:
   - Complement native `teamwork`/`swarm` with parallel `invoke_subagent(TypeName="<category-or-specialist>", Workspace="branch"|"share")` — and selective interactive `hc` Codex/Claude child lanes (per `routing_strategy`) via `omo-native_agents` (`run` / `hc_launch`) — followed by ONE independent `gate-reviewer` (or `codex-reviewer` / `claude-reviewer` `hc` lane).

## 2. OmO Cognitive Tiering for Specialist Roles
- **Default Orchestrator**: Native `agy` on **`Orchestrator (Neon)`** (`gemini-pro-orchestrator-neon`) — escalate `--carbon` only for frontier planning sessions.
- **Discovery & Research**: Built-in `research` (sandboxed survey), `explore` (`flash_lite`), `librarian` (`flash`).
- **Selective Frontier Escalation (`pro` → Carbon High)**: `visual-engineering` (AGY guide-first), `ultrabrain`, `deep-high`, `architect`, `plan-consultant`, `plan-reviewer`, `omo-native-gate-reviewer` / `gate-reviewer`.
- **Media Firewall & Everyday Balanced**: `multimodal-looker` (`flash`/Neon), `deep-low` / `unspecified-low` / `unspecified-high` / `artistry` / `deep-worker` (`inherit`/Neon).
- **Agile / QA / Writing**: `writing`, `quick`, `omo-native-qa-executor` / `qa-executor` (`flash`/Hydrogen).
- **Auxiliary Cross-Model / Remote `hc` Specialists**: Optional `codex-worker`, `claude-worker`, `codex-reviewer`, `claude-reviewer` honoring `~/.omo/omo.jsonc` Astra policy (never a reviewer panel).

## 3. Verification & Safety Discipline
- Never launch `agy`/`agy-orch`/`agy-neon` under `hc` as routine workers.
- Land isolated `share`/`branch` edits cleanly before cleanup, verify modified files and real command outputs on disk, and record `.omo/` ledger evidence when running under an active `ulw` / `ulw-execute` plan.
