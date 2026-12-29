---
name: hyperplan
description: "Runs adversarial multi-agent planning (5-member, 3-round cross-critique: `skeptic`, `validator`, `researcher`, `architect`, `creative`) before formalizing a high-stakes design into a decision-complete plan. Use when a plan carries high architectural risk or when the user explicitly requests `hyperplan` or adversarial cross-critique."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Hyperplan (5-Member, 3-Round Adversarial Cross-Critique Planning)

Use `hyperplan` for high-stakes architectural, security, migration, or multi-system plans where blind spots are expensive. Pair Antigravity's native `teamwork` / `swarm` primitives and `[omo-native dispatch]` specialist lanes to stress-test assumptions before handing the hardened brief to the planner (`ulw-plan`).

## When to Use
- Only when explicitly requested (`hyperplan`, adversarial planning, cross-critique) or when a decision has irreversible blast radius (schema migrations, security boundaries, cross-OS architecture, major rewrites).
- For routine features, use `ulw-plan` directly without the overhead of 3 critique rounds.

## The 5 Adversarial Roles

| Role | Mandate | Suggested Dispatch |
|---|---|---|
| **1. Architect** | Propose clean system boundaries, interfaces, invariants, and minimal coupling. | `architect` (`Gemini Carbon (High)`) |
| **2. Researcher** | Ground every claim in actual codebase facts, live APIs, OS limits, and official docs (`explore` / `librarian` / `context7`). | `explore` / `librarian` |
| **3. Skeptic** | Attack hidden assumptions, failure modes, race conditions, security holes, migration hazards, and operational toil. | `ultrabrain` / `plan-reviewer` (cross-model Codex lane via `omo-native_agents.run`) |
| **4. Validator** | Demand concrete acceptance criteria, falsifiable tests, rollback paths, and measurable completion checks for every requirement. | `deep-high` / `omo-native-qa-executor` |
| **5. Creative** | Challenge framing constraints; propose simpler, radically cleaner, or higher-leverage alternative architectures. | `artistry` (`Gemini Carbon (High)`) |

## Three-Round Protocol

### Round 1 — Independent Divergent Positions (Parallel)
- Ground the workspace first (read relevant repo files and constraints).
- Spawn all 5 roles in parallel (via native `swarm` board or parallel `invoke_subagent` + `omo-native_agents.run`) with the exact problem statement and workspace facts.
- Each member writes a concise, structured brief from their mandate without seeing the other members' drafts yet.

### Round 2 — Hostile Cross-Critique (Parallel)
- Feed the anonymized/collated Round 1 briefs back to the panel.
- Every member must identify:
  1. Fatal flaws or unverified assumptions in at least two other briefs.
  2. Concrete counterexamples or failure scenarios (`file:line` or state trace).
  3. Which competing ideas should be adopted, merged, or killed.

### Round 3 — Convergence & Dissent Resolution
- Synthesize a single **Hardened Architecture Brief** containing:
  - Resolved design decisions and explicit rationale.
  - Trade-offs still requiring owner judgment (flag these for `ask_question` interview — never silently guess).
  - Non-negotiable invariants, rollback plan, and verification matrix.
  - Explicit "Killed Alternatives" section so implementers never reintroduce rejected dead ends.

## Mandatory Planner Handoff
1. Interview the user via `ask_question` on any remaining owner-level trade-offs (concise multiple-choice with `(Recommended)` first).
2. Hand the hardened brief into `ulw-plan` to produce one decision-complete `.omo/plans/<slug>.md` with concrete tasks, file ownership, and acceptance commands, verified by `plan-reviewer`.
3. Do **not** begin production code edits until the finalized plan is accepted.
