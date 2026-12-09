---
name: get-unpublished-changes
description: >-
  Audit all unpublished local work across branches, worktrees, uncommitted edits,
  untracked files, and stashes using a deterministic script before handoff.
---

# Get Unpublished Changes

Inventory every piece of unpushed or uncommitted local work across git worktrees before switching tasks, cleaning up, or shutting down a machine.

## Deterministic Inventory Command
Run the bundled short CLI wrapper via `run_command`:

```sh
agy-omo unpublished --cwd .
```

## What It Inspects
- Current worktree staged, unstaged, and untracked changes (`git status --porcelain`).
- All git worktrees (`git worktree list --porcelain`) and any dirty files inside each.
- Local commits not yet pushed to upstream or origin (`git log --branches --not --remotes` + upstream divergence).
- Local `git stash list` entries that could be forgotten.

Summarize clearly what is safe vs at-risk, and never discard or push changes unless the user asks.
