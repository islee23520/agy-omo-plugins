---
name: agy-goal-loop
description: "OmO-compatible durable Goal Loop driver for `ulw`, `ultrawork`, and `ulw-loop` on Antigravity (`agy`). Complements native `/goal` by persisting `.omo/ulw-loop/<session>/` (`brief.md`, `goals.json`, `ledger.jsonl`, `revisions/`), artifact-verified evidence, `treeSha` staleness checks, and `Stop` continuation across restarts and compactions."
---

# agy-goal-loop (`ulw` / `ulw-loop` Durable Goal Driver — Complements Native `/goal`)

> **Attached Native Substrate (Always Run On Top Of)**: Antigravity's native **`/goal`** continuation semantics + native **`teamwork`/`swarm`/`run_workflow`** (`~/.gemini/antigravity-cli/builtin/skills/native_swarm_coordination/SKILL.md`, `run-workflow/SKILL.md`).

Use this skill whenever running `ulw`, `ultrawork`, `ulw-loop`, or any durable multi-turn goal loop in `agy` — standalone or paired directly with Antigravity's native `/goal`. It writes the exact `.omo/ulw-loop/<session>/` layout used by OmO (`brief.md`, `goals.json`, `ledger.jsonl`, `revisions/<rev>.json`) via `~/.gemini/config/plugins/omo-native/scripts/ulw_loop.py` and pairs with `omo-native`'s `Stop` hook (`hook_stop.py`) and `claim-receipt` to drive verifiable progress across restarts, `agy -r`, and compactions.

## 1. Run Contract

1. **Initialize Goals upfront** using the `conversationId` injected by `omo-native`'s PreInvocation hook:
   ```sh
   python3 -I ~/.gemini/config/plugins/omo-native/scripts/ulw_loop.py create-goals \
     --session "<conversationId>" \
     --brief "<deliverable & scope>" \
     --when-to-stop "All essential criteria pass with real-surface evidence and cleanup receipts." \
     --goals-json '[{"id":"G001","title":"Phase 1","objective":"...","successCriteria":[{"id":"C001","scenario":"...","expectedEvidence":"...","essential":true}]}]'
   ```
   *(On Windows, use `python -I "%USERPROFILE%\.gemini\config\plugins\omo-native\scripts\ulw_loop.py" ...`.)*
2. **Mirror atomic steps in `update_steps`**: mark the current step `in_progress` and transition each step to `done` immediately.
3. **Execute & delegate**:
   - Independent parallel tasks → native `swarm` board (`swarm` + `@verifier`) or `invoke_subagent` (`Workspace="branch"` when multiple writers edit files concurrently); multi-milestone campaigns → native `teamwork` (`invoke_subagent(TypeName="teamwork")`).
   - Dependency-ordered waves → native `run_workflow` following the `agy-dag` skill.
4. **Prove every criterion on its real surface**, then record evidence:
   ```sh
   python3 -I ~/.gemini/config/plugins/omo-native/scripts/ulw_loop.py record-evidence \
     --session "<conversationId>" --goal-id G001 --criterion-id C001 --status pass \
     --evidence "<observed command/output>" --artifacts path/to/evidence.log
   ```
   Every listed artifact path must exist on disk (`ULW_LOOP_EVIDENCE_ARTIFACT_MISSING` otherwise), and each mutation increments `revision`, writes `revisions/<rev:08d>.json`, and appends an OmO-compatible entry to `ledger.jsonl`.
5. **Checkpoint the goal**:
   ```sh
   python3 -I ~/.gemini/config/plugins/omo-native/scripts/ulw_loop.py checkpoint \
     --session "<conversationId>" --goal-id G001 --status complete --evidence "<phase summary>"
   ```
   `checkpoint --status complete` refuses with `ULW_LOOP_CRITERIA_UNMET` until every `essential` criterion has `status == "pass"`. Once all goals are `complete`, `driverStatus` becomes `"completed"` and `hook_stop.py` stops continuing.

## 2. Continuing, Steering & Stopping Cleanly

- **Multi-turn continuation & `/goal` synergy**: While `driverStatus == "active"` and goals remain `pending`/`in_progress`, `hook_stop.py` automatically returns `{"decision": "continue", ...}` whenever `revision` / remaining counts advance (with a 2-stagnant-stop anti-spin guard). When combined with native `/goal`, checkpoint all `.omo/ulw-loop/` goals complete first and then emit `<!-- GOAL_COMPLETE -->` so both drivers close cleanly together.
- **Automatic SessionStart / `agy -r` / Compaction Resume**: On session startup, `agy -r` resume, or after context compaction, `hook_session_start.py` and `hook_pre_invoke.py` automatically inject your active goal, criteria summary, recent ledger entries, and any `treeSha` staleness warning (`[omo-native auto-resume]` / `[omo-native state-resume]`). Resume from that checkpoint instead of re-planning.
- **Check state & tree staleness**: `ulw_loop.py status --session "<conversationId>"` reports `staleEvidence` if tracked files changed (`currentTreeSha != treeSha`) after a pass.
- **Revise or add criteria**: `ulw_loop.py steer --session "<conversationId>" --kind revise_criterion|add_criterion|note --goal-id G001 --evidence "..." --rationale "..."`
- **Pause or abort cleanly**: If genuinely blocked on user input or an external failure, run `ulw_loop.py stop --session "<conversationId>" --status paused --reason "..."` so `hook_stop.py` releases the turn.
