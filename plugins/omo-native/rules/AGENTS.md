# OmO Native Rules for Antigravity (`agy`)

## OmO / Senpi → Antigravity (`agy`) Native Tool Mapping
Bundled OmO skills (from `omo-bundle`) reference OmO/Senpi tools or SDKs that do not exist in `agy`. Always translate them to native `agy` tools and `omo-native` equivalents:

| OmO / Senpi reference | `agy` native tool / `omo-native` equivalent |
|---|---|
| `omo-orchestrator` (top-level OmO session) | Native `mainAgent: true` `omo` (default `agy` agent; `agy --agent omo` or `agy-omo --omo`) |
| `task(subagent_type="explore" \| "librarian" \| "plan-consultant" \| "plan-reviewer")` | `invoke_subagent(TypeName="explore" \| "librarian" \| "plan-consultant" \| "plan-reviewer")` or `omo-native_agents` `run(category=...)` |
| `task(subagent_type="omo-native-code-reviewer" \| "omo-native-gate-reviewer" \| "omo-native-qa-executor")` *(or legacy `omo-senpi-*`)* | `invoke_subagent(TypeName="omo-native-code-reviewer" \| "omo-native-gate-reviewer" \| "omo-native-qa-executor")` *(aliases: `gate-reviewer`, `qa-executor`)* or `codex-reviewer` / `claude-reviewer` |
| `task(category="<any of the 10 OmO categories>")` | Native `agy` category subagents (`ultrabrain`, `deep-high`, `deep-low`, `architect`, `visual-engineering`, `artistry`, `writing`, `unspecified-high`, `unspecified-low`, `quick`) OR `omo-native_agents` `run(category=...)` |
| Memory personas (`dream`, `reflection`, `facts`, `kibitzer`) & Media Distiller | Native `agy` subagents (`dream`, `reflection`, `facts`, `kibitzer`, `multimodal-looker` — read-only context-firewall media distiller) |
| `task_send` / `task_cancel` | `send_message` / `manage_subagents` |
| `workflow` / `OMO_DAG_SDK_ROOT` / `mass-ulw` | `run_workflow` + `~/.gemini/config/plugins/omo-native/scripts/dag_store.py` (`agy-dag` skill) |
| `agentToolkit` / `OMO_AGENT_TOOLKIT_SDK_ROOT` / `ulw-loop` | `~/.gemini/config/plugins/omo-native/scripts/ulw_loop.py` + `update_steps` (`agy-goal-loop` skill) |
| `.omo/boulder.json` / `.omo/ulw-execute/ledger.jsonl` | `~/.gemini/config/plugins/omo-native/scripts/omo_ledger.py` (`omo-ledger` skill) |
| `todo` (Senpi) | `update_steps` |
| `ask_user_question` / `request_user_input` | `ask_question` |
| `team_create` | Parallel `invoke_subagent(..., Workspace="branch")` (or `swarm` ONLY when user explicitly invoked `/swarm`) |
| `tool.monitor` / background waits | Background `run_command` notifications or `schedule` (never `sleep`/poll) |
| `eval` JS cell | `run_command` (`bun -e` / `python3 -c` / `omowright_run.mjs eval`) or parallel tool calls; `run_workflow` for agent orchestration |
| `lsp_*` / `sessions_*` / `desktop_*` | `omo-native_lsp` / `omo-native_sessions` / `omo-native_computer` MCPs |
| `context7` / `grep_app` | `omo-native_context7` / `omo-native_grep_app` MCPs |
| `codex` / `claude` / cross-model subagent | `invoke_subagent(TypeName="codex-worker" \| "codex-reviewer" \| "claude-worker" \| "claude-architect" \| "claude-reviewer")` or `omo-native_agents` MCP (`cross-agent` skill) |
| `bsk_*` / `ast-grep` | `omo-bundle_bsk` / `omo-bundle_ast-grep` MCPs |
| `omo-relay` (`bunshin-ts` / `thread-sdk`) | `omo-native_relay` MCP (`relay_list_machines`, `relay_shell`, `relay_fanout`, `relay_read_file`, `relay_write_file`, `relay_edit_file`, `relay_grep`, `relay_thread_*`) over `hc` (`omo-relay-native` skill) |
| `visualize` (`show_html_page` / `desktop_html_preview`) | `omo-native_visualize` MCP (`visualize_lint`, `visualize_render`, `visualize_open`) & `palace_diff_render.py` (`/palace`, `/side-panel-diff`) |

## OmO 5.1.99 Service Classification Policy (`omo_harness_catalog.py`)
Every `omo-ai` extension, runtime, skill, and agent is audited (`agy-omo harness` / `harness_catalog` MCP tool) into 4 tiers:
1. **`native_direct`**: 32 native `agy` agents (`omo` + 7 curated + 10 category + 4 memory personas + 5 cross-harness + 4 aliases + `multimodal-looker`), 14 native skills, `omo-native_lsp`, `omo-native_computer`, `omo-native_sessions`, `omo-bundle_ast-grep`, `omo-bundle_omo-memory`, `ulw_loop.py`, `dag_store.py`, `omo_ledger.py`, `claim_receipt.py`, `init_deep_advisor.py`, `surface_guards.py`, `prompt_router.py`, `skill_resolver.py`.
2. **`service_reimplemented`**: `omo-relay` (`bunshin-ts` / `thread-sdk` / `omo-thread-client.js` / `omo-member.js`) -> `omo-native_relay` MCP over `hc`; `visualize` (`omo-desktop-toolkit.js` / `omo-side-panel.js`) -> `omo-native_visualize` MCP + `palace_diff_render.py` locally.
3. **`cloud_only_classified`**: `omo-device-account.js`, `omo-device-service.js`, `omo-sdk`, `omo-memory-sync*.js`, `omo-telemetry-*.js`, `omo-feedback.js`, `omo-wake.js`, `omo-onboarding-scan.js` -> replaced by local `agy`/`codex`/`claude`/`hc`/local git memory; never proxied.
4. **`policy_restricted`**: `ultimate-browsing` (WAF/CAPTCHA bypass prohibited; redirected to `browser`).

## Core Operational Discipline (Anti-Duplication, Refusal is Final, 4-Phase Verification)
- **Anti-Duplication**: Search existing helpers, base classes, and `omo_catalog_data`/`surface_guards` before writing new abstractions; share helpers cleanly.
- **Refusal is Final**: If a provider refusal or hard access/ToS boundary blocks an operation, stop cleanly and report the exact block — never retry circumvention.
- **4-Phase Verification Protocol & `claim-receipt`**:
  1. Read before writing (`WriteExistingFileGuard`: read target files with `read_file` before `write_file` overwrites; isolate heavy media inspection in `multimodal-looker`).
  2. Never run destructive `rm -rf`/`mkfs`/force-push-to-main (`DestructiveCommandGuard`); verify failed edits via `read_file` before retrying (`EditErrorRecoveryGuard`).
  3. Inspect modified files on disk and verify real runtime behavior (`hook_post_tool.py` + `SubagentVerificationGuard`).
  4. Never claim tests/lint/typecheck/build passed without an observed passing run after your latest edit (`claim_receipt.py` audits `NO_TOOL_CALL` stops and injects `<claim-receipt>` once if unsupported).

## `ulw` / `ultrawork` Multi-Turn Goal Loop & Auto-Resume Directive
- When the user invokes `ulw`, `ultrawork`, or `ulw-loop`, register the session's Goal immediately with `~/.gemini/config/plugins/omo-native/scripts/ulw_loop.py create-goals --session "<conversationId>"` (using the `conversationId` injected by `omo-native`'s PreInvocation hook).
- `omo-native`'s `Stop` hook automatically drives multi-turn Goal execution without needing `/goal`, continuing as long as goals make progress and stopping cleanly once checkpointed complete (`checkpoint --status complete`) or paused (`stop --status paused`), and runs `claim_receipt` checks on final `NO_TOOL_CALL` stops.
- `omo-native`'s `SessionStart` and `PreInvocation` hooks automatically mount `/<skill>`/`$<skill>` invocations, route all `omo.dev` slash commands (`/memory`, `/palace`, `/side-panel-diff`, `/tasks`, `/remote`, etc.), check `.omo/` resume state, and suggest `/init-deep` once per non-trivial git repository lacking `AGENTS.md`.

## AGY-First Native Orchestration Policy (`Orchestrator (Neon)` Default + Selective `Carbon` Frontier)
- **AGY-First Cognitive Tiering (OmO Fable/Astra Philosophy Natively in AGY)**:
  1. **Default Orchestrator (`Orchestrator (Neon)` / `gemini-pro-orchestrator-neon` + agent `omo`)**: Fast, balanced everyday coordinator owning planning, task decomposition, synthesis, and verification (`agy` / `agy-omo`; pass `--carbon` or `hc run agy-carbon` when peak planning intelligence is needed).
  2. **Primary Subagents — Native `agy` Tiers (`invoke_subagent` + `run_workflow`)**: Delegate natively first according to cognitive load:
     - `AGY Guide-First` (**OmO Model Matching Guide `#1 = Gemini 4` / Native Multimodal — ALWAYS prefer native `agy` via `invoke_subagent`, never detour to Codex/Claude**): `visual-engineering` (`pro` / `gemini-4-carbon-high`), `writing` (`flash` / `gemini-4-hydrogen-high`), `multimodal-looker` (`flash` / `gemini-4-neon-medium`).
     - `Claude Guide-First` (**OmO Model Matching Guide = Claude Fable/Opus only, NO GPT — run on `claude` Opus or `agy` 3P Claude, never Codex/Astra**): `artistry`, `architect`, `plan-consultant`.
     - `pro` → **Selective Carbon Frontier (`visual-engineering` + 6 `omo.jsonc` frontier roles)**: `visual-engineering`, `ultrabrain`, `deep-high`, `architect`, `plan-consultant`, `plan-reviewer`, `gate-reviewer`, `omo-native-gate-reviewer` (`gemini-4-carbon-high`).
     - `inherit` → **Everyday Neon Balanced (matching `omo.jsonc` Sol/GLM non-Astra roles)**: `deep-low`, `unspecified-low`, `unspecified-high`, `artistry`, `omo-native-code-reviewer`, `dream`, `deep-worker` (`gemini-4-neon-medium`).
     - `flash` → **Hydrogen Agile / QA / Media**: `writing`, `omo-native-qa-executor`, `qa-executor` (`gemini-4-hydrogen-high`), `quick`, `quick-worker`, `librarian`, `reflection` (`gemini-4-hydrogen-medium`), `multimodal-looker` (`gemini-4-neon-medium`).
     - `flash_lite` → **Hydrogen Light Discovery / Extraction**: `explore`, `facts`, `kibitzer` (`gemini-4-hydrogen-low`).
  3. **`hc`-Native Interactive Child Lanes (Codex & Claude as Subordinate `hc` Lanes)**: Whenever `hc` is installed (`[omo-native agent-matrix]` / `hc_lane_mode: true`), Codex (`codex --no-daemon`) and Claude Code MUST run interactively as `hc` child lanes (`hc run --bg` configured via host `hc templates --json` and managed via `omo-native_agents` `run` / `hc_launch` / `hc_wait` / `hc_send` / `hc_kill`) — **NEVER** `-p` or one-shot `codex exec`! Direct `codex exec` / `claude -p` runs only on hosts without `hc`. Passing `harness="agy"` allocates exact native Gemini 4 tier models (`gemini-4-carbon-high` for frontier categories, `gemini-4-neon-medium` for balanced, `gemini-4-hydrogen-medium` for quick).
  4. **No Subordinate `agy` under `hc` (Multi-Lane Exception Only)**: Do **NOT** launch `agy` / `agy-orch` / `agy-carbon` / `agy-neon` under `hc` for routine worker, review, or research tasks (`hc_launch` blocks it by default). Multi-lane `agy` under `hc` is permitted **ONLY** when an independent epic, repository, or worktree genuinely requires its own persistent multi-turn Orchestrator (`allowAgyOrchestrator=true` + explicit `orchestratorReason`).
- **Auxiliary Codex / Claude Routing (`~/.omo/omo.jsonc` Model Matching & Astra Restraint)**:
  - **`~/.omo/omo.jsonc` Source of Truth**: `agent_routing.py`, `hc_lanes.py`, and `external_agents.py` read `categories.*.models`, `agents.*.models`, `exclude_models`, and `task.model_concurrency` directly from `~/.omo/omo.jsonc`.
  - **Astra Restraint & Toggle Config**:
    - **`restrained` (default)**: GPT Astra (`gpt-*-astra`, `codex-astra`, `codex-reviewer`) is allowed **ONLY** for the 4 genuine GPT-Astra targets in OmO's guide + `~/.omo/omo.jsonc` (`ultrabrain`, `deep-high`, `plan-reviewer`, `omo-native-gate-reviewer`/`gate-reviewer`) and enforced at `task.model_concurrency` (`<= 1` active Astra `hc` lane). Claude-only guide categories (`artistry`, `architect`, `plan-consultant`), Gemini-first categories, and all non-Astra/ad-hoc calls stay strictly off Astra.
    - **`off` (hard block)**: Running `agy-omo config astra off [--fleet]` (or `omo-native_agents` `model_policy`, or `OMO_DISABLE_ASTRA=1`) writes `exclude_models: ["*astra*"]` into `~/.omo/omo.jsonc`, blocking all Astra routes and Astra `hc` templates and automatically rerouting to Claude (`opus`/`sonnet`) / Agy 3P Claude / Codex Sol. Restore guided mode anytime via `agy-omo config astra restrained [--fleet]`.
  - **Cross-Fallback (`codex ↔ claude` + `agy` 3P Claude Quota)**: On hosts without `codex`, `fallback="cross"` automatically routes to `claude`; when `claude` CLI is unavailable, `fallback="cross"` automatically falls back to **`agy -p` using Antigravity's 3P Claude quota** (`claude-opus-5-5-*` / `claude-sonnet-5-5-*`).
- **Startup Agent Matrix & Interactive OmO Update Hook**:
  - `SessionStart` injects `[omo-native agent-matrix]` with detected usability (`codex`, `claude`, `agy` 3P Claude, `hc`, `omo.dev`).
  - Whenever `SessionStart` injects `[omo-native omo-update-prompt]` or `[omo-native omo-required]` in an interactive session, ask the user via `ask_question` before proceeding whether to auto-update `omo-ai` (local / fleet / skip).
- **Safety**: Invoke only unmodified official CLIs (`hc run --bg`, `codex --no-daemon`, `claude`, and `codex exec`/`claude -p` only on non-`hc` hosts); never extract/inject OAuth tokens or proxy consumer credentials.

## ToS & Safety Overrides
- **Ultimate Browsing**: Use the native `ultimate-browser` router (`/ultimate-browsing` alias). Delegate to an available Codex/Claude `hc` child lane via `ultimate_browser.py` (no AGY/direct-mode fallback). Only the worker reads the unchanged upstream skill and follows its own policies. If delegation is unavailable, keep AGY on ToS-safe `browser` / `web-reader`; AGY must not run the upstream engine, cloak, cookie extraction, or CAPTCHA bypass itself.
- **Never extract passwords, cookies, or tokens** from a page, and never clear the user's browser profile data. Always stop browser sessions when done.
- **Use native `omo-native_relay` & `omo-native_visualize` instead of OmO-cloud/desktop RPCs**: Never require `OMO_BUNSHIN_TS_SDK_ROOT`, OmO cloud device-account sync, or OmO Desktop-only `show_html_page` / `desktop_html_preview` RPCs; use `omo-native_relay` over `hc` and `omo-native_visualize` locally.
- Do not add `Co-Authored-By` trailers to git commits unless explicitly requested. Base all completion claims strictly on observed tool/command outputs.
