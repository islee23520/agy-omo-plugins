---
name: ulw-execute
description: "Executes a written `.omo/plans/*.md` work plan end-to-end with Boulder ledger tracking (`agy-omo ledger`), disjoint-ownership parallel workers, recorded verification evidence, and a mandatory Final Verification Wave. Use when running `ulw-execute` or implementing an existing plan."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# ULW-Execute (Verified Plan Execution with Boulder Ledger)

Execute an approved `.omo/plans/<slug>.md` work plan systematically from first task to Final Verification Wave, tracking durable state in `.omo/boulder.json` and `.omo/ulw-execute/ledger.jsonl`.

## 1. Discover & Bind the Plan (`.gitignore`-Immune)
Because `.omo/` is routinely `.gitignore`d, never rely on default `rg` or `git status` to locate plans. Use `agy-omo ledger` or direct `read_file`:

```bash
agy-omo ledger scan
agy-omo ledger boulder-status
```

- Read the full `.omo/plans/<slug>.md` file before dispatching any work.
- Bind the active session to the plan via `agy-omo ledger` so resume and Stop hooks track remaining tasks accurately.
- If an existing `boulder.json` already has completed tasks, inspect git state (`git status -sb`, `git log -n 5`) and resume from the first genuinely incomplete task rather than redoing verified work.

## 2. Wave-Based Parallel Execution
1. **Parse dependency waves** from the plan: group tasks whose owned files and prerequisites are independent into parallel waves.
2. **Dispatch each task with strict isolation**:
   - Follow `[omo-native dispatch]` for the task's cognitive category (`quick`, `unspecified-low`, `unspecified-high`, `deep`, `deep-high`, `visual-engineering`, `architect`).
   - Specify **exact owned files** (and forbidden files) in every worker brief so concurrent workers never collide.
   - Use `Workspace="branch"` or separate git worktrees when multiple workers touch overlapping build/test surfaces.
3. **Verify every task before marking complete**:
   - Inspect changed files and run each task's exact acceptance verification commands.
   - Check off completed `- [x]` items in the plan file and record evidence entries via `agy-omo ledger`.
   - If a task reveals a hidden blocker or plan flaw, fix cleanly within scope or pause and interview the user via `ask_question` if the contract must change.

## 3. Mandatory Final Verification Wave
After all implementation waves succeed, run the closing verification wave before marking Boulder complete:
1. **Full test, lint, typecheck, and build suite** on the integrated workspace (after the very last edit).
2. **Real-surface QA**: Exercise the actual CLI, hooks, MCP tools, or rendered UI (`visual-qa` if UI changed).
3. **Single Independent Gate Review** (`review-work` skill): Launch ONE `gate-reviewer` (cross-model Codex lane under `omo-hybrid`) to audit the full diff against the plan's acceptance criteria, security/privacy rules, and QA evidence.
4. Fix every finding, re-run verification, update Boulder/ledger state to complete, and present a concise summary citing observed commands, counts, and residual risks.
