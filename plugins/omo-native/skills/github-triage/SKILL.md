---
name: github-triage
description: >-
  Triage GitHub issues and failing CI workflows using the standalone MIT
  `agy-omo gh` wrapper, deduplicating root causes and producing actionable
  reproduction summaries.
---

# GitHub Triage

Triage open issues, PR failures, and Actions workflow errors systematically via the standalone MIT `github` skill (`agy-omo gh`).

## Workflow
1. **Query Live State via `agy-omo gh` (`github` skill)**:
   - Use short typed commands (`agy-omo gh issue list -R o/n --state open`, `agy-omo gh run list -R o/n --limit 10`, `agy-omo gh run view <id> -R o/n --log-failed`, or `agy-omo gh api rest GET repos/o/n/issues`) following `plugins/omo-bundle/skills/github/SKILL.md` (`agy-omo gh` automatically redacts tokens and avoids interactive pagers).
   - List open issues, labels, recent Actions runs, and fetch failed-job logs directly.
2. **Reproduce & Deduplicate Locally**:
   - Search existing issues/commits (`git log -S`, `omo-bundle_ast-grep`) to separate duplicates, regressions, and environment-only flakes.
   - Delegate heavy log/trace reading to `explore` or visual screenshots in issue threads to `multimodal-looker`.
3. **Produce Decision-Complete Triage Output**:
   - For each item, report: category (`bug`, `regression`, `ci-flake`, `docs`, `duplicate`), root-cause hypothesis with verified `file:line`, local reproduction status, and recommended next action.
   - Never modify production labels, close issues, or post external comments unless requested by the user.
