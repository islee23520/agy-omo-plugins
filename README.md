# agy-omo-plugins (Archived — Migrated to Gild)

> [!IMPORTANT]
> **This repository is now archived (open-source read-only archive).**
>
> As of **v5.0.0**, the entire standalone MIT Antigravity plugin suite (`omo-native`, `omo-bundle`, `crates/agy-omo-core`, `statusline/`, `templates/herdr-core/`, and `install.py`) has been **embedded directly into the unified [Gild](https://github.com/islee23520/gild) monorepo under [`agent/`](https://github.com/islee23520/gild/tree/main/agent)** — alongside the Gild desktop client, mobile/iPad apps, E2EE v2 relay server, and Rust `gildd` daemon.
>
> ### How to Migrate / Reinstall
>
> ```bash
> git clone https://github.com/islee23520/gild.git
> cd gild
> python3 -B agent/install.py --with-hc-templates --with-statusline --install-cli
> ```
>
> - **Automatic migration for existing `<= v4.9.0` users**: `v4.9.1` is a zero-touch migration bridge — existing auto-updaters (`agy-omo self-update`) and `install.sh`/`install.ps1` automatically pull `islee23520/gild` into `~/.gild-agent` and upgrade to `gild/agent` (`v5.0.1+`, `gild` CLI).
> - Primary CLI is now **`gild`** (legacy `agy-omo` shim removed after migration).
> - All plugin IDs (`omo-native`, `omo-bundle`), MCP server names, and `~/.omo/` data paths remain compatible.
> - External `@google/gemini-cli` harness templates/routes were retired in favor of Antigravity (`agy`) native Gemini support.
> - All future releases (`agent-v*`, `desktop-v*`, `v*`), issues, and PRs live at **[islee23520/gild](https://github.com/islee23520/gild)**.

---

# Legacy Documentation (v4.9.0)

A **100% standalone MIT** companion plugin suite bringing multi-agent orchestration discipline natively into **Google Antigravity (`agy`)** — **Standalone `v4.9.0`**, with **zero external `omo-ai` or `bun` dependency required**. It enhances Antigravity's built-in harness without bypassing or restricting native capabilities, combining `omo-native` (`v4.9.0`, 9 MCP servers), hookless `omo-bundle` (`v4.9.0`, 3 MCPs), a Rust native multicall hot-path binary (`crates/agy-omo-core` `v4.9.0`: `pre-tool`, `post-tool`, `stop`, `statusline` with `model.quota_bucket` parity), 31 tracked clean-room MIT subagents, 63 skills (40 native + 23 tracked MIT bundle skills), 21 `herdr-core` (`hc`) templates, **monotonic Orchestration Focus Envelope (`orchestration_focus`: `seq`, advisory `focus_hint`, running-only `activity`, background-safe `run_workflow`)**, **transcript Context Breakdown (`agy-omo metrics context`)**, **crash-only Failure Envelope & `git cherry` patch-equivalence Worktree Hygiene (`agy-omo wt-prune`)**, **optimistic `expected_sha256` memory concurrency & monotonic DAG `generation`**, **unified pre-driver Stop arbiter & Organic Auto-Goal enforcement**, **Hierarchical Nested `AGENTS.md` lazy context injection**, **advisory Doom-Loop Breaker & fast Post-Edit Syntax Diagnostics**, **zero-nag subagent startup diet & slimmed customization budget (`<= 9,500` est. tok)**, standalone MIT OSS engines (`agent-lsp`, `cua-driver`, `bsk`, `ast-grep`, `gh`, DuckDB), pure-Python git-backed `omo-memory` & `sessions`, the `agy-omo` CLI wrapper, and a cross-platform `statusline`.

> **100% Standalone MIT Architecture (`v4.9.0`)**
> All 31 agents, 40 native skills, 23 bundle skills, hooks, MCP servers, `default_model_chains.json`, Rust hot-path core, and the AST quality gate (`tests/quality_ast_gate.py`) are authored clean-room under the MIT License and tracked directly in this repository — **no external `omo-ai` installation or compilation step is required**.
> Install once with `--profile standalone` (default: `omo-native` + `omo-bundle`), `--profile lite` (`--lite`: minimal `omo-native` only), or `--target-home <dir>` for isolated hermetic installs across all 12 local/remote MCP servers.

## Contents

- [1. Philosophy: Standalone Native-First Orchestration](#1-philosophy-standalone-native-first-orchestration)
- [2. One-Line Install & Profiles](#2-one-line-install--profiles)
- [3. Usage Guide & Day-to-Day Workflows](#3-usage-guide--day-to-day-workflows)
- [4. Prompt Keywords, Rainbow Modes & Slash Commands](#4-prompt-keywords-rainbow-modes--slash-commands)
- [5. Skills Catalog (63 Skills)](#5-skills-catalog-63-skills)
- [6. Agents & Cognitive Tiering (31 Native Subagents)](#6-agents--cognitive-tiering-31-native-subagents)
- [7. Standalone MIT MCP Servers & Core Subsystems](#7-standalone-mit-mcp-servers--core-subsystems)
- [8. Repository Structure](#8-repository-structure)
- [9. Testing & Validation](#9-testing--validation)

---

## 1. Philosophy: Standalone Native-First Orchestration

### Core Thesis — Thin Native Fabric, Standalone MIT OSS Stack

`agy-omo-plugins` `v4.9.0` enhances Antigravity's native harness across macOS, Linux, and Windows with zero proprietary runtime coupling and a slimmed static customization budget (`<= 9,500` est. tokens).

| Layer | Implementation | Contract |
|---|---|---|
| `agy` lifecycle hooks, Rust hot path & guardrails | `crates/agy-omo-core` (`v4.9.0`), `SubagentModelTierGuard`, `auto_goal_enforcer.py`, `nested_agents_md.py`, `doom_loop_guard.py`, `post_edit_syntax.py`, `claim_receipt.py` | Owned locally; enforces cognitive tiering, unified refusal/approval Stop arbiter, normalized edit-error recovery & outcome-aware `agent-lsp` receipts, 3-strike doom-loop advisory, `<50ms` in-process syntax checks, and `claim-receipt` verification |
| Config & model chains (OD-3 precedence) | `omo_config.py`, `omo_effective_models.py`, tracked MIT `default_model_chains.json` | Explicit path > project `.omo/agy-omo.jsonc` > project `.omo/omo.jsonc` > global `~/.omo/agy-omo.jsonc` > optional read-only `~/.omo/omo.jsonc` > repo defaults |
| Path isolation (`python3 -I`) | Byte-identical `omo_paths.py` in `omo-native` & `omo-bundle` | Zero cross-plugin imports; works identically on macOS, Linux, and Windows without Bun |
| Pure-Python memory & sessions | `omo-bundle_omo-memory` (`memfs`) + `omo-native_sessions` (`sessions_reader.py` / `sessions_cli.py`) | Local git-backed memory with `RepoWriteLock` and read-only SQLite/JSONL session scanning across 6 harnesses (`agy`, `codex`, `claude`, `opencode`, `hc`, `fap-drivers`) |
| Standalone MIT OSS engines | `blackwell-systems/agent-lsp` (`v0.30.1`), `trycua/cua` Driver (`cua-driver-rs-v0.88.0`, MIT Driver only), `Tencent/BrowserSkill` (`bsk`), `ast-grep`, `gh`, DuckDB | Persistent fallback `*_status` MCP registration in `standalone` profile; SHA-256 verified installers (`agy-omo lsp`, `agy-omo desktop`, `agy-omo browser doctor`) |
| Cross-OS orchestration spine & statusline | `hc` / `omo-native_relay` + `statusline/` + Rust `agy-omo-core statusline` | Works across macOS, Linux, and Windows; canonical unfiltered source fleet deploy with target-side profile rendering |
| Optional POSIX child threads | `sisyphuslabs/fap-drivers` (`bun >= 1.5.0`) + `sisyphuslabs/omo-skills` | Strictly opt-in on POSIX; Windows refuses local install cleanly and routes via `omo-native_relay` over `hc` |

Five principles govern every hook, skill, and routing decision:

1. **Native-First Harness Enhancement (Never Bypass or Restrict Built-ins)**
   - Plain `agy` (and `agy-omo`) launches **Antigravity's native built-in harness** — keeping 100% of native tools (`swarm`, `exit_plan_mode`, `run_workflow`, `schedule`), built-in subagents (`self`, `research`, `image-generator`, `teamwork`), and native slash commands (`/teamwork`, `/swarm`, `/boost`, `/goal`, `/plan`, `/grill-me`, `/run-workflow`, `/browser`, `/automation`, `/generative_ui`, `/diff`, `/tasks`) completely intact, while `omo-native` + `omo-bundle` enhance it with rules, 31 tracked MIT subagents, 63 skills, 5 lifecycle hooks, local git-backed `memfs`, and 12 local/remote MCP servers.
   - **Automatic Native Substrate Attachment**: Whenever a skill is invoked (via `/<skill>`, `$<skill>`, natural keyword, or `<skills>`), `native_substrate.py`, `skill_resolver.py`, and `prompt_router.py` automatically co-mount the paired Antigravity native harness (`teammode`/`hyperplan`/`refactor` → `teamwork` + `swarm`; `agy-dag`/`init-deep` → `run-workflow`; `frontend`/`visualize` → `generative_ui`; `coding-agent-sessions` → `conversations`; `ulw`/`ulw-loop` → `/goal` + `auto-goal`; `ulw-plan` → `/plan` + `/grill-me`; `debugging` → `/boost`; `browser`/`visual-qa` → `/browser`). *(Zero custom `mainAgent` overrides exist.)*

2. **Organic Auto-Goal & Hierarchical Nested `AGENTS.md`**
   - **Organic Auto-Goal & Premature-Stop Enforcer (`auto_goal_enforcer.py`)**: Even in normal sessions without explicit `ulw` or `/goal`, premature stops caused by unquoted routine deferrals or unverified code edits are automatically promoted into `.omo/ulw-loop/<convId>/goals.json` (`origin: "auto_goal"`), synced with `update_steps` and the Rust `statusline` `GOAL` badge, and auto-completed cleanly once confirmed terminal verification (`exit_code == 0`) succeeds. Pure Q&A, pending approval questions, refusals, interrupts, and non-interactive/subagent sessions are safely skipped.
   - **Hierarchical Nested `AGENTS.md` Lazy Context Injector (`nested_agents_md.py`)**: When reading or editing nested files inside a monorepo or multi-subsystem repository, both Python `hook_post_tool.py` and Rust `crates/agy-omo-core/src/post_tool.rs` atomically queue ancestor subdirectory `AGENTS.md` files (`nested_q/<key>.json`, keyed by canonical root + relative path). `hook_pre_invoke.py` delivers each nested `AGENTS.md` once per conversation via `injectSteps` strictly after `stale_restart_guard` (never leaking root `AGENTS.md` or symlinks outside the workspace).

3. **Cognitive Tiering & Cross-Harness Model Matching (`omo-hybrid`)**
   - Expensive frontier intelligence is spent *only* where judgment matters, backed by tracked MIT `default_model_chains.json` and `~/.omo/agy-omo.jsonc`:
     - **Hydrogen (`flash` / `flash_lite`)**: High-speed discovery, documentation lookup, transcript extraction, and fact capture (`explore`, `librarian`, `facts`, `kibitzer`).
     - **Neon (`inherit`)**: Fast, balanced everyday orchestration, scoped coding, writing, QA execution, and memory consolidation (`omo-neon` direct `Gemini Neon (High)` default with `reasoning_floor: "neon"`).
     - **Carbon (`pro`)**: Frontier architecture, planning, visual engineering, and fallback review (`architect`, `visual-engineering`, `plan-consultant`, `artistry`, plus Codex-unavailable fallbacks), guarded by `SubagentModelTierGuard`.
   - **Auto-`hc` Cross-Harness (`routing_strategy: "auto"`)**: Automatically enables `omo-hybrid` (interactive `hc` Codex lanes for GPT-frontier & independent cross-model reviews + exact AGY Carbon/Neon subagents) whenever `hc` is installed, falling back cleanly to `agy-native-first` when `hc` is absent or `OMO_DISABLE_HC_LANES=1`. Switch anytime via `agy-omo orch strategy <auto|omo-hybrid|agy-native-first|hc-cross-harness>`.
   - Subordinate `agy` lanes under `hc` are blocked by policy for routine worker tasks and allowed only when an independent repository/epic genuinely requires its own multi-turn orchestrator (`allowAgyOrchestrator=true` + `orchestratorReason`).

4. **Evidence-First Verification, Discipline Guards & Zero-Nag Hygiene**
   - Every changed behavior must be verified on its real surface before claiming completion.
   - `surface_guards.py` and Rust `post_tool.rs` normalize nested tool-failure envelopes (preventing false edit receipts on failed edits, emitting deduped `[omo-native edit-recovery]` cleared on read/edit), classify only actual disk-mutating `agent-lsp` tools, while `doom_loop_guard.py` emits an advisory pivot after 3 equivalent failures without intervening progress and `post_edit_syntax.py` catches broken `.py`/`.json`/`.jsonc` edits in-process (`<= 50ms`, never satisfying `claim-receipt`).
   - `omo_comment_checker.py` scans diff-added lines only (caching clean + hit hashes), `omo_memory_bridge.py` defaults interactive-root memory lifecycles ON (`memory.enabled: false` and `memory.auto_nudges: false` opt out), and `dori_handshake.is_subagent_session` keeps child subagents and non-interactive sessions free of parent startup clutter and background nudges.

5. **Local-First, Privacy-Safe & ToS-Compliant**
   - All memory (`memfs` git repos), HTML visualization (`/palace`, `/side-panel-diff`), session reading, and multi-machine relay (`hc` mesh) run locally without proprietary cloud services.
   - `/ultimate-browser` and `/ultimate-browsing` redirect strictly to permitted `browser` (`focused: false` + `bsk_assist`) or `web-reader` workflows. Access denials and anti-bot gates stop automation immediately for human handoff.

---

## 2. One-Line Install & Profiles

`install.py`, `install.sh`, and `install.ps1` require **only Python 3.8+** (zero `omo-ai` or `bun` prerequisites).

### Install Profiles
- **`--profile standalone` (default; aliases `standard`, `full`)**: Installs BOTH `omo-native` and `omo-bundle` (all 31 tracked MIT agents, 63 skills, 12 local/remote MCP servers with persistent `lsp`/`computer`/`ast-grep`/`bsk` status fallbacks, `statusline`, `agy-omo` CLI, and `hc` templates).
- **`--profile lite` (or `--lite`)**: Installs minimal `omo-native` only (without `omo-bundle`), verified by profile-aware `agy-omo doctor`.
- **`--target-home <dir>`**: Performs a hermetic, isolated install into `<dir>` without touching the host `~/.gemini` or `~/.omo` directories.

> **Permissions & Native Harness Note**
> Installing enables built-in `swarm` alongside `omo-native` (and `omo-bundle` in `standalone`) with zero custom `mainAgent` overrides. `install.sh` / `install.ps1` enable `--with-full-permissions` by default; pass `--no-full-permissions` (`install.sh`) or `-NoFullPermissions` (`install.ps1`) to opt out.

### Optional `omo` CLI Status Checks & Opt-In Companion Install
- **Status Checks Everywhere**: `agy-omo status`, `agy-omo doctor` (`omo_cli`), `install.py --check`, `install.sh --check`, `install.ps1 -Check`, and `SessionStart` (`[omo-native tool-versions]`) check `omo` alongside `claude` and `codex` (prerelease-aware via `https://get.omo.dev/channels/latest`).
- **Opt-In Auto-Install Precedence**: `--no-omo` / `-NoOmo` > `--with-omo` / `-WithOmo` > `AGY_OMO_WITH_OMO=1|0` > `"install": {"with_omo": true}` in `~/.omo/agy-omo.jsonc` (default `false`, preserving zero-`omo` standalone installs).
- **CLI & Fleet Controls**:
  - `agy-omo omo status [--refresh]` — inspect installed vs latest `omo` version and opt-in state.
  - `agy-omo omo enable [--local-only]` / `agy-omo omo disable [--local-only]` — toggle `install.with_omo` locally and merge only that key on connected `hc` hosts.
  - `agy-omo omo install|update [--fleet | --local-only | --only <host...>]` — install via official `get.omo.dev/install.sh` / `install.ps1` or upgrade (`omo update` / `bun` / `npm`) locally and across connected `hc` fleet hosts.

### macOS / Linux

```bash
curl -fsSL https://raw.githubusercontent.com/islee23520/agy-omo-plugins/main/install.sh | bash
```

### Windows (PowerShell)

```powershell
irm https://raw.githubusercontent.com/islee23520/agy-omo-plugins/main/install.ps1 | iex
```

*(From a local clone: `python3 install.py --profile standalone --with-hc-templates --with-statusline --install-cli --with-full-permissions`, using `python` on Windows. Add `--lite` for minimal `omo-native`, `--target-home /tmp/agy-test` for isolated installs, or `--no-fleet` / `--local-only` to skip automatic `hc` fleet deployment.)*

---

## 3. Usage Guide & Day-to-Day Workflows

### Starting a Session

After installation, run `agy` or `agy-omo` — Antigravity's native harness runs with all `omo-native` + `omo-bundle` rules, hooks, 31 MIT subagents, 63 skills, and 12 local/remote MCP servers active:

```bash
agy                        # Native agy harness enhanced by standalone v4.8.0 plugins
agy-omo                    # Same, plus startup CLI tool check & harness readiness banner
agy-omo --carbon           # Escalate session model to Gemini 4 Carbon (High)
agy-omo --safe             # Launch without --dangerously-skip-permissions
```

### Common Prompt Workflows

Just type naturally — `omo-native`'s `PreInvocation` hook detects workflow keywords, `/commands`, and `/<skill>` / `$<skill>` references, mounts the required skill instructions, injects queued nested `AGENTS.md` context, arms rainbow statusline badges, and drives continuation via the `Stop` hook (including Organic Auto-Goal promotion on premature stops).

| Goal | Example Prompt | What Happens |
|---|---|---|
| **Autonomous end-to-end work** | `ulw migrate auth middleware and verify all tests` *(or `/goal`)* | Complements native `/goal` with durable `.omo/ulw-loop/<session>/` checkpoints, parallel specialists, and `Stop` continuation across restarts/compactions |
| **Plan first, then execute** | `ulw-plan add webhook retry queue` *(or `/plan` / `/grill-me`)* → `ulw-execute` | Complements native `/plan` & `/grill-me` with `plan-consultant`/`plan-reviewer`, `.omo/plans/*.md`, and Boulder progress tracking |
| **High-stakes adversarial plan** | `hyperplan redesign multi-tenant billing ledger` | Runs an adversarial cross-critique team (via native `swarm` or parallel subagents) before formalizing surviving decisions |
| **Deep cited research** | `ulw-research compare CRDT engines for collaborative editors` | Fans out `research`, `explore`, `librarian`, and `web-reader` with claim-graph verification and cited synthesis |
| **Dependency-ordered DAG** | `massulw build API, web client, then QA` (`mass-ulw`, `mulw`, `/dag`, `/run-workflow`) | Enhances native `run_workflow` with `DagCache` fingerprint resume and category routing |
| **Team Mode (Native Teamwork / Swarm)** | `teammode refactor parser, CLI, and docs` *(or `팀모드로 ...`, `/teamwork`, `/swarm`)* | Routes natively through Antigravity's `teamwork` + live `swarm` board (`@verifier`) or branch-isolated specialists + Codex/Claude `hc` lanes |
| **Manual QA + gate review** | `review-work` or `visual-qa check dashboard light/dark` | Runs real-surface QA (CLI/HTTP or `bsk` light/dark screenshots via `multimodal-looker`), then launches ONE skeptical `gate-reviewer` |
| **Cross-model delegation** | `have codex review this diff` / `claude로 아키텍처 검토해줘` | Routes via `omo-native_agents` (`hc` interactive child lanes when `hc` is installed) |
| **Browser & web reading** | `bsk check my logged-in PR page` / `web-reader summarize <url>` | Uses attached Chrome via MIT `Tencent/BrowserSkill` (`omo-bundle_bsk`, `focused: false` + `bsk_assist` human handoff) or layered public API/`yt-dlp`/Jina reading |
| **Memory & offline previews** | `/remember always use pnpm` · `/dream` · `/palace` · `/side-panel-diff` | Commits facts to local git `memfs`, consolidates memory via personas, or renders self-contained offline HTML views |
| **Live hot-reload** | `/reload` · `/reload lanes` · `/reload fleet` | Reloads updated rules, skills, agents, and `.omo/` state in-place without restarting `agy` |

### Companion CLI Reference (`agy-omo`)

`~/.local/bin/agy-omo` (`%USERPROFILE%\.local\bin\agy-omo.cmd` on Windows) exposes standalone management, MIT engine installers, routing, and fleet commands:

```bash
agy-omo status                    # Show 31-agent audit, tool versions, usable CLIs, and category routing
agy-omo harness                   # Inspect standalone v4.1 subsystem catalog & 31 MIT subagent audit
agy-omo probe --live              # Live readiness check for codex, claude, agy 3P Claude, and hc
agy-omo route                     # Print host-resolved category/model routing table
agy-omo lsp install|doctor        # Install/verify pinned MIT blackwell-systems/agent-lsp (v0.30.1, SHA-256)
agy-omo desktop install|doctor    # Install/verify pinned MIT trycua/cua Driver (cua-driver-rs-v0.88.0)
agy-omo permissions status|grant  # Official macOS TCC Accessibility/Screen Recording status & guided setup
agy-omo browser doctor            # Verify official MIT Tencent/BrowserSkill (`bsk`) readiness
agy-omo gh <cmd>                  # Standalone MIT `gh` wrapper (pr-wait, run-wait, pr-merge --match-head-sha, api rest)
agy-omo query <sql|file>          # Standalone DuckDB / `uv run --with duckdb` CSV/JSON/Parquet queries
agy-omo sessions <cmd>            # Pure-Python cross-harness session list/search/read (6 harnesses, zero bun)
agy-omo fap status|install        # Optional POSIX FAP (`fap-drivers`) status, install, harnesses & eval
agy-omo dag run --file graph.json # hc exec when on PATH, otherwise native agy (`run_workflow` + DagCache)
agy-omo orch status|strategy <m>  # Configure session mode (omo-neon, omo-orch, carbon-max) & routing strategy
agy-omo config agy status         # Inspect ~/.omo/agy-omo.jsonc model matching & concurrency config
agy-omo update                    # Refresh plugins & auto-deploy across connected hc fleet (--no-fleet to opt out)
agy-omo gui status|connect|hub    # Official 3-tier CLI<->GUI sync (`remote-control`, `agy --hub`, `antigravity://`)
agy-omo sl dedupe apply           # Delegate ctx/quota/reset to native settings & configure statusline
agy-omo upstream status|diff|adapt # Inspect & selectively adapt live `omo` personas, refs, memfs & changelog updates
agy-omo metrics status|recommend  # Local redacted error/slow-path p95, skill usage & orchestrator recommendations
agy-omo lanes status|prune        # Inspect or prune orphan/finished `omo-native` `hc` child lanes (3-layer zombie guard)
agy-omo doctor                    # Profile-aware diagnostics for plugins, MCPs, hooks, templates, and scripts
```

Use the [DAG example](plugins/omo-native/skills/agy-dag/SKILL.md) for `graph.json`. Both paths use real `run_workflow` agents with the configured orchestrator. `OMO_DISABLE_HC_LANES=1` explicitly selects local execution. `--timeout` accepts 1–570 seconds (default 540).

---

## 4. Prompt Keywords, Rainbow Modes & Slash Commands

### Mode & Workflow Keywords

Including any workflow trigger word (hyphenated, spaced, compact, or with Korean particles such as `massulw로`, `ulw로`, `팀모드로`) automatically injects native routing guidance (`prompt_router.py`). Code blocks, inline code, quotes, URLs, paths, and negation clauses (`don't use ulw`, `without massulw`, `avoid mulw`) are sanitized before matching. Active mode keywords display a **24-bit ANSI rainbow highlight** in `statusline.py` (and active Auto-Goal / Goal Loop sessions surface a live `GOAL` badge in Rust `agy-omo-core statusline`).

| Keyword(s) & Aliases | Statusline Rainbow Badge | Routed Workflow / Subsystem |
|---|---|---|
| `ulw`, `ultrawork` *(e.g. `ulw로`)* | `ULW` / `ULTRAWORK` | `ultrawork` directive + `agy-goal-loop` (`ulw_loop.py` + `Stop` continuation) |
| `massulw`, `mass-ulw`, `mass ulw`, `ulw-mass`, `ulw mass`, `ulwmass`, `mulw`, `meth` | `MASS-ULW` | Native `agy-dag` (`run_workflow` + `dag_store.py` fingerprint cache); combines with `research`/`plan`/`loop` |
| `ulw-loop`, `ulw loop`, `ulwloop`, `mass ulw loop` | `ULW-LOOP` | Native `agy-goal-loop` session checkpointing & multi-turn driver |
| `ulw-plan`, `ulw plan`, `ulwplan`, `mass ulw plan` | `ULW-PLAN` | Tracked MIT `ulw-plan` with `plan-consultant` / `plan-reviewer` (`pro`) + `ask_question` |
| `ulw-execute`, `ulw execute`, `ulwexecute`, `ulw-exec`, `ulw exec` | `ULW-EXECUTE` | Tracked MIT `ulw-execute` with `omo_ledger.py` Boulder tracking & `Workspace="branch"` |
| `ulw-research`, `ulw research`, `ulwresearch`, `mass-ulw research`, `massulw research`, `mulw research` | `ULW-RESEARCH` | Tracked MIT `ulw-research` team fan-out (`explore` / `librarian`) + `web-reader` |
| `hyperplan`, `hyper-plan`, `hyper plan` | `HYPERPLAN` | Adversarial cross-critique planning + `plan-consultant` (`pro`) handoff |
| `teammode`, `team-mode`, `team mode`, `팀모드`, `팀 모드`, `팀워크` | `TEAMMODE` | Native `agy` `teamwork` + live `swarm` board + parallel `Workspace="branch"` & Codex/Claude `hc` lanes |
| `review-work`, `review work`, `reviewwork` | `REVIEW-WORK` | Real-surface manual QA followed by ONE `gate-reviewer` (`pro`) |
| `visual-qa`, `visual qa`, `visualqa` | `VISUAL-QA` | Light/dark & mobile/desktop visual QA (`omo-bundle_bsk`, native `/browser`, `multimodal-looker`) |
| `web-reader`, `web reader`, `webreader` | `WEB-READER` | Layered ToS-safe public web, API, and media reading workflow |
| `memory-palace`, `memory palace`, `메모리 팰리스` | `PALACE` | Renders self-contained offline HTML Memory Palace (`palace_diff_render.py --mode palace --open`) |
| `browserskill`, `browser-skill`, `browser skill`, `bsk`, `브라우저 스킬` | `BSK` | Attached Chrome via MIT `Tencent/BrowserSkill` (`omo-bundle_bsk`, `focused: false`, `bsk_assist`) |
| `omo-relay`, `omo relay`, `omorelay`, `bunshin`, `my fleet`, `fleet machines`, `machine mesh`, `my other machines` | `OMO-RELAY` | Multi-machine fleet execution & threads via `omo-native_relay` over `hc` |
| `visualize`, `show_html_page`, `desktop_html_preview` | `VISUALIZE` | Self-contained offline HTML lint/render/preview via `omo-native_visualize` |
| `cross-agent`, `cross agent`, `codex`, `claude`, `codex-worker`, `codex-reviewer`, `claude-worker`, `claude-architect`, `claude-reviewer`, `코덱스`, `클로드` | — | Auxiliary Codex/Claude routing via `omo-native_agents` (interactive `hc` child lanes when `hc` is present) |

### Slash Commands

| Category | Slash Commands | Behavior |
|---|---|---|
| **Memory (`memfs`)** | `/memory`, `/remember`, `/memfs`, `/memory-repository`, `/memory-doctor`, `/people`, `/agreements`, `/init` | Read, search, diagnose, initialize, or commit durable facts/people/agreements to `~/.omo/memory/agents/<agentId>/repo/` via pure-Python `omo-bundle_omo-memory` |
| **Memory Personas** | `/dream`, `/reflect`, `/sleeptime`, `/facts`, `/kibitzer`, `/recompile` | Materializes persona run context (`omo_memory_prepare_run`) and runs the matching native persona agent (`dream`, `reflection`, `facts`, or read-only `kibitzer`) |
| **Execution & Fleet** | `/dag`, `/tasks`, `/task-kill`, `/remote`, `/computer`, `/search`, `/orchestrator`, `/orch` | Drives `agy-dag` workflows, complements native `/tasks` & `/codesearch`, runs cross-machine `hc` relay commands, controls native desktop (`omo-native_computer`), or switches session/routing presets |
| **Native `agy` Harness (Enhanced)** | `/teamwork`, `/swarm`, `/goal`, `/plan`, `/grill-me`, `/boost`, `/run-workflow`, `/browser` | Run Antigravity's native built-in commands unobstructed while `PreInvocation` adds complementary discipline, cognitive tiering, and evidence hints |
| **Visualization** | `/palace`, `/side-panel-diff` | Generates and opens self-contained offline HTML Memory Palace or git diff side-panel views via `palace_diff_render.py` + `omo-native_visualize` |
| **Operations & Reload** | `/gui`, `/sl`, `/logs`, `/report-issue`, `/reload`, `/reload lanes`, `/reload fleet`, `/doctor`, `/onboarding`, `/give-me-tips` | CLI↔GUI bridge, statusline & native dedupe, fleet log collection & redacted issue reporting, live hot-reload, and diagnostics |

### Universal Skill Mounting (`/<skill>`, `/skill:<name>` & `$<skill>`)

Mentioning `/<skill-name>`, `/skill:<skill-name>`, or `$<skill-name>` anywhere outside code fences (optionally namespaced as `/omo-native:<skill>`, `/omo-bundle:<skill>`, `/workspace:<skill>`, or `/builtin:<skill>`) resolves and mounts up to 4 skills per turn (`skill_resolver.py`), including aliases (`/mass-ulw`, `/massulw`, `/mulw`, `/meth` → `agy-dag`; `/ulw-loop` → `agy-goal-loop`; `/omo-relay`, `/bunshin` → `omo-relay-native`; `/team-mode` → `teammode`):

- **Resolution precedence**: workspace (`.agents/skills`, `.agent/skills`, `.gemini/skills`) → global (`~/.gemini/config/skills`, `~/.agents/skills`) → `omo-native` → `omo-bundle` → `builtin`.
- **Progressive context budget**: Skills `<= 4 KB` mount inline (up to `6 KB` per turn); larger skills mount as a structured preview pointer with exact `read_file` path.
- **Browser compatibility aliases**: `/ultimate-browser`, `/ultimate-browsing`, and their `$` / namespaced forms redirect before filesystem lookup to the permitted `browser` / `web-reader` workflow. Neither AGY nor `hc` workers may run bypass or stealth workflows.

---

## 5. Skills Catalog (63 Skills)

### `omo-native` Native Skills (40 Tracked in Repo)

| Group | Skills | Summary & Key Tools |
|---|---|---|
| **Orchestration, DAG, Loop & Fleet (11)** | `agy-dag`, `agy-goal-loop`, `teammode`, `ulw-cheat`, `omo-ledger`, `cross-agent`, `hc-orchestration`, `omo-relay-native`, `fap`, `orchestrator`, `orch` | Dependency DAGs (`run_workflow`, `dag_store.py`), durable Goal Loop + Auto-Goal (`ulw_loop.py`, `auto_goal_enforcer.py`), unified Team Mode, Boulder ledger, Codex/Claude `hc` lanes, `omo-native_relay` mesh, optional POSIX `fap-drivers`, and session/routing presets |
| **Git-Backed Memory & Personas (14)** | `memory`, `remember`, `memfs`, `memory-repository`, `memory-doctor`, `recompile`, `people`, `agreements`, `dream`, `reflect`, `sleeptime`, `facts`, `kibitzer`, `palace` | Pure-Python `omo-bundle_omo-memory` management, health checks, remote mirror sync, cache busting, people cards, standing agreements, persona runs, and offline HTML Memory Palace |
| **Desktop, Web, Code & PR Workflows (8)** | `computer-use`, `web-reader`, `side-panel-diff`, `github-triage`, `work-with-pr`, `remove-deadcode`, `tech-debt-audit`, `get-unpublished-changes` | MIT `cua-driver` desktop control, ToS-safe web reading, offline HTML git diff viewer, standalone `agy-omo gh` triage & PR workflows, `agent-lsp`/`ast-grep` dead-code & tech-debt audits, and pre-handoff git audits |
| **CLI, GUI & Operations (7)** | `gui`, `sl`, `reload`, `logs`, `report-issue`, `onboarding`, `give-me-tips` | Official 3-tier CLI↔GUI bridge, dynamic weekly-first statusline & native dedupe, live `/reload`, fleet debug log collector, redacted issue reporter, onboarding, and live feature help |

### `omo-bundle` Tracked MIT Skills (23 Tracked in Repo)

All 23 skills are authored clean-room under the MIT License, tracked directly in `plugins/omo-bundle/skills/`, kept under `22.8 KB`, and pass `agy plugin validate --strict`:

| Group | Skills | Summary |
|---|---|---|
| **Planning & Autonomous Execution (5)** | `ultrawork`, `ulw-plan`, `ulw-execute`, `ulw-research`, `hyperplan` | Binding ultrawork directive, explore-first work plans, Boulder-tracked parallel execution, team saturation research, and adversarial cross-critique planning |
| **Code Quality, Testing & Debugging (6)** | `programming`, `debugging`, `refactor`, `remove-ai-slops`, `review-work`, `eval-integrity` | Strict typed/test-gated coding across Python/Rust/TS/JS/Go, hypothesis-driven debugging, clean decomposition, AI-slop & junk-test pruning, single-gate post-implementation review, and benchmark integrity audits |
| **Code Intelligence & Git/GitHub (5)** | `ast-grep`, `lsp-setup`, `git`, `github`, `init-deep` | Structural MIT `ast-grep` search/codemods, MIT `agent-lsp` wiring, local git discipline, standalone `agy-omo gh` PR/CI/issue automation, and hierarchical `AGENTS.md` generation |
| **Browser, UI, Data & Sessions (5)** | `browser`, `frontend`, `visual-qa`, `data-scientist`, `coding-agent-sessions` | Attached Chrome (`Tencent/BrowserSkill` `bsk` `focused: false` + `bsk_assist` handoff), HTML/CSS/SVG design & reports, Apple HIG light/dark visual QA, DuckDB/Polars analysis (`agy-omo query`), and pure-Python multi-harness session reconstruction |

---

## 6. Agents & Cognitive Tiering (31 Native Subagents)

`omo-native` ships **31 tracked clean-room MIT subagents** directly in `plugins/omo-native/agents/` (zero custom `mainAgent` overrides, all audited by `agent_frontmatter.py` and `agy plugin validate --strict`):

| Cognitive Tier | Native `agy` Model | Agents / Categories | Auxiliary Cross-Harness (`omo-native_agents`) |
|---|---|---|---|
| **Recommended Direct Mode** | `Gemini Neon (High)` (`omo-neon`) | Native `agy` harness *(zero custom `mainAgent`)* | Default `omo-hybrid` + `reasoning_floor: "neon"`; switch anytime via `/orchestrator` / `agy-omo orch <omo-neon\|omo-orch\|carbon-max\|...>` |
| **Frontier (`pro` / Carbon)** | `Gemini Carbon (High)` | `architect`, `visual-engineering`, `plan-consultant`, `artistry` *(plus Codex-unavailable fallbacks: `ultrabrain`, `deep-high`, `plan-reviewer`, `gate-reviewer`, `omo-native-code-reviewer`, `omo-native-gate-reviewer`)* | Under `omo-hybrid`, GPT-frontier & independent cross-model review roles route to interactive `hc` Codex lanes (`gpt-6.3-astra` / `gpt-6.2-sol`); guarded by `SubagentModelTierGuard` |
| **Balanced Everyday (`inherit` / Neon)** | `Gemini Neon (High)` / `XHigh` | `deep-low`, `deep-worker`, `unspecified-high`, `unspecified-low`, `writing`, `multimodal-looker`, `omo-native-qa-executor`, `qa-executor`, `dream` | Native `agy` Neon (`reasoning_floor: "neon"` prevents weak Helium/Hydrogen coding downgrades) |
| **Agile (`flash` / Neon-Medium & Hydrogen)** | `Gemini Neon (Medium)` / `Gemini Hydrogen (High)` | `quick`, `quick-worker`, `reflection`, `librarian` | Fast scoped tasks and documentation discovery |
| **Light Discovery (`flash_lite` / Hydrogen-Low)** | `Gemini Hydrogen (Low)` | `explore`, `facts`, `kibitzer` *(strictly read-only, no shell on `facts`/`kibitzer`/`multimodal-looker`)* | High-speed read-only codebase/memory inspection |
| **Cross-Harness Wrappers** | Delegated via `omo-native_agents` | `codex-worker`, `codex-reviewer`, `claude-worker`, `claude-architect`, `claude-reviewer` | Interactive `hc` child lanes (`hc run --bg`) when `hc` is installed, with automatic cross-fallback (`codex ↔ claude ↔ agy 3P Claude`) |

---

## 7. Standalone MIT MCP Servers & Core Subsystems

All Python stdio MCP servers enforce UTF-8 stdio (`configure_stdio()` + `-X utf8 -I`) and UTF-8 subprocess decoding so Windows (`cp949` / `cp1252`), macOS, and Linux behave identically. In `--profile standalone`, `lsp`, `computer`, `ast-grep`, and `bsk` remain persistently registered even before optional binaries are installed so `*_status` tools guide one-command setup.

| Plugin | MCP Server | Standalone MIT Backend & Capabilities |
|---|---|---|
| `omo-native` | `omo-native_agents` | `discover`, `probe`, `route`, `run`, `hc_launch`, `hc_wait`, `hc_send`, `hc_kill`, `hc_status`, `harness_catalog` (backed by `default_model_chains.json`) |
| `omo-native` | `omo-native_relay` | Multi-machine `hc` mesh: `relay_list_machines`, `relay_shell`, `relay_fanout`, `relay_read/write/edit_file`, `relay_grep`, `relay_thread_*` |
| `omo-native` | `omo-native_fap` | Optional POSIX FAP (`fap-drivers`, `bun >= 1.5.0`) stdio MCP with graceful `fap_status` fallback on Windows/non-Bun hosts |
| `omo-native` | `omo-native_visualize` | Offline HTML validation & preview: `visualize_lint`, `visualize_render`, `visualize_open` (plus `/palace` & `/side-panel-diff`) |
| `omo-native` | `omo-native_computer` | Pinned MIT `trycua/cua` Driver (`cua-driver-rs-v0.88.0`, MIT Driver only) + `AGY_DESKTOP_MCP_BIN` override (`agy-omo desktop install\|doctor`, `computer_status` fallback) |
| `omo-native` | `omo-native_lsp` | Pinned MIT `blackwell-systems/agent-lsp` (`v0.30.1`, Go static binary, 36 languages, 66 tools; `agy-omo lsp install\|doctor`, `lsp_status` fallback) |
| `omo-native` | `omo-native_sessions` | Pure-Python read-only (`?mode=ro`) cross-harness session discovery & reading (`sources_list`, `sessions_list`, `sessions_search`, `sessions_get`, `transcript_read` across `agy`, `codex`, `claude`, `opencode`, `hc`, `fap-drivers`) |
| `omo-native` | `omo-native_context7` | Remote official library documentation lookup (`resolve-library-id`, `query-docs`) |
| `omo-native` | `omo-native_grep_app` | Remote public GitHub code search (`searchGitHub`) |
| `omo-bundle` | `omo-bundle_bsk` | Official MIT `Tencent/BrowserSkill` (`bsk`, 11 tools incl. `bsk_session`, `bsk_page`, `bsk_inspect`, `bsk_interact`, `bsk_tabs`, `bsk_assist`, `bsk_plan`, `agy-omo browser doctor`) |
| `omo-bundle` | `omo-bundle_ast-grep` | Pure-Python MIT `ast-grep` MCP (`search`, `rewrite`, `scan`; probes `ast-grep` before `sg` to avoid Linux `shadow-utils` collision) |
| `omo-bundle` | `omo-bundle_omo-memory` | Pure-Python git-backed `memfs` (`omo_memory`, `omo_memory_read`, `omo_memory_search`, `omo_memory_people`, `omo_memory_status`, `omo_memory_record_fact`, `omo_memory_record_agreement`, `omo_memory_nudge`, `omo_memory_prepare_run`) |

### Additional Runtime Capabilities

- **Rust Native Multicall Hot-Path Binary (`crates/agy-omo-core` `v4.9.0`)**: Minimal-dependency Rust binary (`serde`, `serde_json`, `thiserror`, `unsafe_code = "forbid"`) accelerating `pre-tool`, `post-tool` (normalized edit-error clear + outcome-aware `agent-lsp` receipts + atomic `nested_q/` queue), `stop` (provably fail-closed fast-path + inherited-stdout delegation), and `statusline` (`model.quota_bucket` native dedupe + `GOAL` badge + rainbow modes) with automatic Python fallback on version mismatch.
- **Pure-Python Git-Backed Memory (`memfs`)**: Automatically initializes and projects `~/.omo/memory/agents/<agentId>/repo/` (`<self>`, `<memory>`, `<external_projection>`) in `PreInvocation` under `python3 -I` with `RepoWriteLock` and secret scanning.
- **Zero-Delay Startup Diagnostics & Always-Latest Auto-Update (`agy-omo self-update`)**: `SessionStart` injects `[omo-native agent-matrix]`, `[omo-native agy-model-policy]`, `[omo-native dispatch]`, `init_deep_drift` (`AGENTS.md` coverage advisor), cached tool checks, and always-latest upstream `agy-omo-plugins` self-update (`plugin_self_update.py` + `plugin_update_ctl.py`: cache-busted raw + Releases/Tags fallback, periodic non-blocking `PreInvocation` refresh, dead-PID recovery, offline `doctor` summary & Rust/Python statusline chip; opt-out via `agy-omo self-update disable` or `OMO_DISABLE_AUTO_UPDATE=1`).
- **Dynamic Weekly-First Statusline & Native Dedupe (`agy-omo sl` / `/sl`)**: Defaults providers to weekly (`7d`) limits with zero-subprocess cross-machine fallback, official unmodified quota telemetry (`agy usage --json`, `codex app-server`, Claude `statusLine` bridge), live `statusline-prefs.json` reconfiguration, and `hc` fleet sync.

---

## 8. Repository Structure

| Path | Description |
|---|---|
| `install.sh` / `install.ps1` | Zero-prereq macOS/Linux & Windows one-line standalone bootstrap installers |
| `install.py` | Core standalone/lite installer: `--profile standalone\|lite`, `--target-home <dir>`, conflict preflight auto-fix, canonical-payload `hc` fleet deploy, templates, `statusline`, `agy-omo` CLI, and permissions |
| `crates/agy-omo-core/` (`v4.9.0`) | Rust multicall hot-path binary (`pre-tool`, `post-tool`, `stop`, `statusline` with `model.quota_bucket` parity & `conv_dir_readonly`; lockstepped with `native_core_bin.py`) |
| `plugins/omo-native/` (`v4.9.0`) | 31 tracked MIT subagents (zero custom `mainAgent`), 40 native skills, 9 MCP servers, 5 lifecycle hooks, 143 Python modules + `default_model_chains.json` (unified Stop arbiter, Auto-Goal enforcer, heading-aware Nested `AGENTS.md`, `orchestration_focus` monotonic `seq`/`focus_hint`/running-only `activity` & background-safe `run_workflow` lifecycle, `capability_routing` + `runtime_capability_discovery` strict v1 local external MCP pre-decision hook, `context_breakdown` transcript context consumer analyzer (`agy-omo metrics context`), `failure_envelope` crash-only taxonomy, `worktree_hygiene` `git cherry` patch-equivalence pruner (`agy-omo wt-prune`) & CWD-death guard, monotonic DAG attempt `generation`, `doom_loop_guard`, `post_edit_syntax`, `hc_lifecycle` 3-layer zombie guard, `omo_upstream_adapter` selective live `omo` adapter, `agy_render_policy` fullscreen default & external companion override, `context_efficiency` post-compaction epoch budget guard & stale MCP cache pruner, `orchestrator_metrics` + `orchestrator_telemetry` read-only local telemetry, `plugin_update_ctl` always-latest auto-updater (`agy-omo self-update`), `agent-lsp`/`cua-driver` installers, `macos_permissions` helper, pure-Python `sessions`, `gh`/`query` shortcuts, 3-tier CLI↔GUI bridge, `SubagentModelTierGuard`, and canonical-payload `hc` fleet deployer) |
| `plugins/omo-bundle/` (`v4.9.0`) | Hookless (`hooks.json: {}`) standalone container: 23 tracked clean-room MIT skills, 18 pure-Python modules (including `expected_sha256` optimistic concurrency on `omo-memory`), plus `bsk` (`Tencent/BrowserSkill`), `ast-grep`, and `omo-memory` MCP servers (3 MCPs) |
| `templates/herdr-core/` | 21 persistent `hc` interactive templates (`agy*`, `codex-*`, `codex-sol-fast`, `codex-quick-fast`, `claude*`, `claude-fable`, `grok*`, `gemini*`) |
| `statusline/` | Cross-platform Antigravity CLI status line (`24` `.py` + `1` `.sh`, `Python 3.8+`, `model.quota_bucket` parity, no `jq` required) |
| `tests/` | `92` pytest suites + standalone MIT `quality_ast_gate.py` (Py3.8+ AST, `<= 250` pure-LOC ceiling, privacy gate, customization token budget & DO-NOT-TAKE guards, strict plugin validation) |

---

## 9. Testing & Validation

```bash
env -u OMO_AI_ROOT OMO_AI_ROOT=/nonexistent pytest -q
agy plugin validate plugins/omo-native --strict --json
agy plugin validate plugins/omo-bundle --strict --json
cd crates/agy-omo-core && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test
```
