---
name: logs
description: "Collect, deduplicate, triage, and report `agy-omo-plugins` error & slow-execution debug logs across local and connected `hc` fleet machines (Windows, macOS, Linux)."
---

# Fleet Plugin Error & Debug Logs (`/logs` / `agy-omo logs`)

Use this skill whenever diagnosing hook crashes, slow hooks, statusline failures, MCP errors, or Windows/macOS/Linux cross-machine issues across `agy-omo-plugins`.

## Quick Commands

| Command | Action |
|---|---|
| `agy-omo logs collect` | Collect `~/.omo/logs/agy-omo-errors.jsonl` + Antigravity CLI `cli-*.log` plugin/statusline/MCP errors from local and ALL connected `hc` machines, deduplicated by fingerprint |
| `agy-omo logs collect --machine <name> --hours 24` | Collect from one specific fleet machine over the last 24 hours |
| `agy-omo logs summary` | Show local + last collected fleet triage summary (`~/.omo/logs/fleet-inbox/latest.json`) |
| `agy-omo logs tail -n 30` | Inspect latest local redacted plugin errors & slow-execution alerts |
| `agy-omo logs report --fingerprint <fp> [--dry-run]` | Forward a deduplicated, secret-redacted, host-anonymized error signature to `agy-omo report-issue` |
| `agy-omo logs clear [--all-fleet]` | Clear local (or all connected fleet) `agy-omo-errors.jsonl` logs after fixing |

## Privacy & Safety Guarantees
- Every log record automatically redacts tokens (`#t=`, `ghp_`, `sk-`, `Bearer`, `AIza`, CSRF tokens, API keys) and normalizes home-directory paths to `~`.
- Log files rotate automatically at `2 MB` (`agy-omo-errors.jsonl.1`) and never crash hooks, MCP servers, or statusline renders.
- Public issue exports via `agy-omo logs report` anonymize hosts (`host-<8hex>`) by default.
