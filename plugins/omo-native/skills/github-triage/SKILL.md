---
name: github-triage
description: >-
  Triage GitHub issues and failing CI workflows using OmO's github Bun SDK,
  deduplicating root causes and producing actionable reproduction summaries.
---

# GitHub Triage

Triage open issues, PR failures, and Actions workflow errors systematically via OmO's `github` skill.

## Workflow
1. **Query Live State via `agy-omo gh` (`github` skill)**:
   - Use short typed commands (`agy-omo gh issue list --repo o/n`, `agy-omo gh run logs`, or `agy-omo gh eval <<'EOF'`) following `~/.gemini/config/plugins/omo-bundle/skills/github/SKILL.md` (never raw `gh` CLI or long `bun -e 'import("/.../omo-ai/...")'` commands).
   - List open issues, labels, recent Actions runs, and fetch failed-job logs directly.
2. **Reproduce & Deduplicate Locally**:
   - Search existing issues/commits (`git log -S`, `omo-bundle_ast-grep`) to separate duplicates, regressions, and environment-only flakes.
   - Delegate heavy log/trace reading to `explore` or visual screenshots in issue threads to `multimodal-looker`.
3. **Produce Decision-Complete Triage Output**:
   - For each item, report: category (`bug`, `regression`, `ci-flake`, `docs`, `duplicate`), root-cause hypothesis with verified `file:line`, local reproduction status, and recommended next action.
   - Never modify production labels, close issues, or post external comments unless requested by the user.
