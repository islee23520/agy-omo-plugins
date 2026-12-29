---
name: ulw-plan
description: "Explore-first planning consultant that inspects the codebase, interviews the user interactively via `ask_question` to resolve owner decisions, writes one decision-complete `.omo/plans/<slug>.md` work plan, and validates it with `plan-reviewer`. Use only when explicitly asked to plan before coding."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# ULW-Plan (Explore-First, Decision-Complete Work Planning)

Produce **one** crisp, decision-complete implementation plan under `.omo/plans/<slug>.md` before modifying production code. Pair Antigravity's native `/plan` and `/grill-me` interview flow with `plan-consultant` and `plan-reviewer`.

> **Activation Rule**: Use `ulw-plan` when the user explicitly requests a plan before implementation (`ulw-plan`, `/plan`, "write a plan first"). Do not self-activate on a bare `ulw` execution request.

## 1. Explore First — Never Plan in the Dark
Before asking the user questions or writing a plan:
1. Inspect the repository directly (`read_file`, `rg`, `omo-bundle_ast-grep`, `omo-native_lsp`, or parallel read-only `explore` / `librarian` subagents) to map real files, symbols, existing helpers, tests, and constraints.
2. Check `.omo/` directly (`agy-omo ledger scan`) for prior plans or active work so you never duplicate or conflict with ongoing tracks.
3. Never ask the user questions that can be answered by reading the repo.

## 2. Resolve Ambiguities via Interactive `ask_question` Interview
- Surface genuine owner-level trade-offs (scope boundaries, UX choices, migration policy, compatibility vs. breaking cleanup, rollout order) using **`ask_question`** — concise multiple-choice questions with `(Recommended)` listed first, one focused decision per question.
- Never stall waiting for an Artifact Review gate (`RequestFeedback: false` always); settle plan decisions interactively through `ask_question`.

## 3. Write One Decision-Complete Plan (`.omo/plans/<slug>.md`)
Every plan MUST be executable without further guesswork:
- **Goal & Non-Goals**: Exact problem solved and explicit out-of-scope boundaries.
- **Invariants & Constraints**: Compatibility floors, security/ToS/privacy rules, cross-OS requirements, and performance budgets.
- **Dependency-Ordered Tasks (`- [ ] T1 ...`)**:
  - Concrete **Owned Files** (create / edit / delete) so parallel workers have zero overlap.
  - Exact **Implementation Spec** (interfaces, schemas, flags, edge cases, error behavior).
  - Exact **Verification Commands** (falsifiable tests, linters, validators, real-surface QA checks).
- **Final Verification Wave**: Full suite run + real-surface QA + single `gate-reviewer` audit.

## 4. Mandatory `plan-reviewer` Verification
Before handing the plan to `ulw-execute`:
1. Dispatch `plan-reviewer` (per `[omo-native dispatch]`, cross-model Codex read-only lane under `omo-hybrid`) to audit the written `.omo/plans/<slug>.md` against the real codebase for missing files, ambiguous specs, race conditions, ordering bugs, or untestable tasks.
2. Patch every legitimate gap in the plan file until `plan-reviewer` approves.
3. Present a concise summary of the approved plan and confirm via `ask_question` whether to proceed immediately into `ulw-execute`.
