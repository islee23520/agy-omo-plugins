---
name: give-me-tips
description: "Explain any Antigravity or OmO feature, hook, statusline badge, or workflow mechanism from live plugin files and settings."
---

# `/give-me-tips` — Deep Mechanism and Feature Explainer

Explain Antigravity (`agy`) + `omo-native` features by reading the real implementation instead of guessing:

1. Inspect live config and diagnostics (`agy-omo doctor`, `~/.omo/agy-omo.jsonc`, `~/.omo/omo.jsonc`, `~/.gemini/antigravity-cli/settings.json`, `~/.gemini/antigravity-cli/statusline-prefs.json`).
2. Read the exact backing implementation under `~/.gemini/config/plugins/omo-native/scripts/` or `~/.gemini/config/plugins/omo-bundle/scripts/` for the feature the user asked about.
3. Answer in the user's language with concrete file paths, config keys, and exact thresholds/conditions observed.

## Standalone v4.1 MIT Architecture & Service Boundary Reference

Every capability in `agy-omo-plugins` (`agy-omo harness` / `harness_catalog`) falls into 3 tiers:
1. **`native_direct`**: Native `agy` harness enhanced by 31 `omo-native` subagents (zero custom `mainAgent`), 40 native + 21 bundle MIT skills, `omo-native_lsp` (`agent-lsp`), `omo-native_computer` (`cua-driver`), `omo-native_sessions`, `omo-bundle_bsk` (`Tencent/BrowserSkill`), `omo-bundle_ast-grep`, `omo-bundle_omo-memory`, `auto-goal` + `ulw_loop.py`, `nested-agents-md` + `init_deep_advisor.py`, `doom_loop_guard.py`, `post_edit_syntax.py`, `dag_store.py`, `omo_ledger.py`, `claim_receipt.py`, `native_substrate.py`, `surface_guards.py`, `prompt_router.py`, `skill_resolver.py`, `gui_bridge.py`, `gui_hub_ctl.py`, `plugin_error_log.py`, `fleet_log_collector.py`.
2. **`service_reimplemented`**: Cross-machine execution & threads → `omo-native_relay` MCP over `hc`; offline HTML reports & visual diffs → native `generative_ui` / `/diff` + `omo-native_visualize` MCP + `palace_diff_render.py` locally (zero proprietary cloud/desktop RPCs).
3. **`policy_restricted`**: `ultimate-browsing` / `ultimate-browser` (WAF/CAPTCHA bypass prohibited; redirected strictly to permitted `browser` / `web-reader`).

## Native Substrate Attachment (`native_substrate.py`) & Workflow Map

- **Substrate Co-Mounting**: `teammode`/`hyperplan`/`refactor` → `teamwork`+`swarm`; `agy-dag`/`init-deep` → `run-workflow`; `frontend`/`visualize` → `generative_ui`; `coding-agent-sessions` → `conversations`; `ulw`/`ulw-loop` → `/goal` + `auto-goal`; `ulw-plan` → `/plan`+`/grill-me`; `debugging` → `/boost`; `browser`/`visual-qa` → `/browser`.
- **Memory & Admin Skills**: `/memory`, `/remember`, `/memfs`, `/memory-repository`, `/memory-doctor`, `/recompile`, `/people`, `/agreements`, `/dream`, `/reflect`, `/sleeptime`, `/facts`, `/kibitzer`, `/palace`, `/side-panel-diff`, `/sl`, `/gui`, `/give-me-tips`, `/onboarding` backed by `omo-bundle_omo-memory` & `agy-omo memory`.
- **Core Workflows & Primitives**:
  - `teammode` / `팀모드` / `team_create` → native `teamwork` / `swarm` / parallel `invoke_subagent(..., Workspace="branch"|"share")` + `hc` Codex/Claude lanes + ONE `gate-reviewer`.
  - `agy-dag` → `agy-omo dag run --file graph.json` (`hc exec` when installed else direct `agy`, native `run_workflow`; never recursively launch from workers).
  - `ulw` / `ulw-loop` / `auto-goal` → `.omo/ulw-loop/<session>/` (`agy-omo loop`) + `Stop` continuation + `claim-receipt`.
  - `ulw-plan` / `hyperplan` / Boulder → `/plan` & `/grill-me` (`ask_question`) + `plan-consultant`/`plan-reviewer` + `agy-omo ledger`.
  - Background waits & recurring jobs → background `run_command`, native `/schedule`, `/automation` (never `sleep`/poll loops).
  - GitHub & data → `agy-omo gh <cmd>` (`pr-wait`, `run-wait`, `pr-merge --match-head-sha`, `api rest`) and `agy-omo query` (DuckDB).
  - Optional POSIX FAP threads → `omo-native_fap` + `agy-omo fap` (opt-in POSIX + `bun >= 1.5.0`; Windows falls back to `omo-native_relay`).
