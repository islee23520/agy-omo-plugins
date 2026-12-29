---
name: git
description: "Local git discipline: safe inspection, atomic commits (without `Co-Authored-By` trailers), branching, worktrees, rebasing/squashing, pushing, and history forensics (`blame`, `bisect`, `log -S`, `reflog`). Use for all local repository operations; use the `github` skill for GitHub PRs, CI, and issues."
---
<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->

# Local Git Discipline

Follow safe, auditable, non-destructive local git practices. For GitHub PRs, Actions checks, issues, and releases, use the `github` skill (`agy-omo gh`).

## 1. Non-Negotiable Safety Rules
- **Never add `Co-Authored-By` trailers** to commit messages unless the user explicitly asks for them.
- **Never run destructive history/worktree commands** (`git reset --hard`, `git clean -fd`, `git checkout -- .`, `git push --force` to `main`/`master`) unless explicitly requested by the user after confirming what will be lost.
- **Never skip hooks (`--no-verify`)** to bypass failing lint/test gates; fix the underlying failure instead.
- **Never stage secrets or local junk** (`.env`, API keys, private keys, build caches, `.omo/` local state unless intentionally tracked). Always inspect `git status` and `git diff --cached` before committing.

## 2. Clean Atomic Commits
1. Inspect workspace state:
   ```bash
   git status -sb
   git diff --stat
   ```
2. Stage specific files explicitly (`git add path/a path/b` or `git add -p`) rather than blind `git add -A` when unrelated edits or untracked scratch files exist.
3. Verify the staged patch (`git diff --cached`) and confirm tests/linters pass on the exact staged state.
4. Write a concise, imperative commit message explaining *why* (not just listing filenames):
   - Subject line `<= 72` chars, e.g. `feat(lsp): add SHA-256 verification for agent-lsp installs` or `fix(hooks): prevent duplicate stop continuation`.
   - Pass multi-line messages cleanly with `-m` or `-F` (avoid shell-escaping glitches).

## 3. Branches, Worktrees & Rebasing
- **Parallel isolated work**: Prefer `git worktree add ../repo-<slug> -b <branch> <base>` over stashing when running concurrent implementation or review lanes. Clean up merged worktrees with `git worktree remove <path>` and `git worktree prune`.
- **Sync with base**: Fetch first (`git fetch origin`), inspect divergence (`git log --oneline --left-right --cherry-pick HEAD...origin/main`), then rebase (`git rebase origin/main`) or merge per repo convention.
- **Safe force push on feature branches only**: When updating a rebased personal feature branch, always use `git push --force-with-lease` (never bare `--force`), and never force-push shared/protected branches without explicit user approval.

## 4. History Forensics
- **Who/why a line changed**: `git log -L <start>,<end>:<file>` or `git blame -w -C -C <file>`.
- **When a symbol or string was added/removed**: `git log -S "<needle>" --oneline` (pickaxe) or `git log -G "<regex>" --oneline`.
- **Find exact regression commit**:
  ```bash
  git bisect start
  git bisect bad HEAD
  git bisect good <known-good-sha>
  git bisect run <deterministic-test-cmd>
  git bisect reset
  ```
- **Recover lost commits/branches**: Inspect `git reflog` before assuming work is gone.

## 5. Pre-Handoff Check
Run `git status -sb`, `git log -n 5 --oneline`, and `git diff` (or the `get-unpublished-changes` skill) to confirm no unintended edits, untracked leftovers, or unpushed commits remain.
