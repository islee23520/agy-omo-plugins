# agy-omo-plugins

A one-line installable companion plugin suite bringing **OmO (`omo.dev` `5.1.164`)** multi-agent orchestration philosophy natively into **Google Antigravity (`agy`)** — Thin Native Fabric `v3.0.0`, enhancing Antigravity's built-in harness without bypassing or restricting native capabilities, combining `omo-native` (`v3.0.0`), hookless `omo-bundle` (`v3.0.0`), 17 `herdr-core` (`hc`) templates (`claude-fable`, `gpt-6.3-astra` `xhigh`, `gpt-6.2-sol`, `Orchestrator (Carbon)`), auto-enabled `hc` cross-harness (`routing_strategy: "auto"` -> `omo-hybrid` whenever `hc` is installed), interactive `SessionStart` Direct Frontier model advisor (`omo-max` / `carbon-direct`, silenceable via `ack-orchestrator`), first-class `agy-omo omo-skills` management (`--with-omo-skills`), unified `child_fabric.py` policy/FAP/`hc` seam, anonymized Dori receipt handshake (`dori-receipt.json`), `agy acp` stdio hygiene, `task.model_concurrency` Astra lane cap (`1`) & auto-overflow, on-demand Codex fast-tier support (`service_tier="fast"`), the `agy-omo` CLI wrapper, and a cross-platform `statusline.py`.

> **Prerequisite & License Note — Requires Local `omo.dev` (`omo-ai`)**
> This repository is an **independent companion adapter** distributed under the MIT License and does **not** redistribute proprietary `omo.dev` (`omo-ai`) prompts, skills, or runtime binaries.
> During installation (`install.py` / `omo_sync.py`), it compiles 21 derived native `agy` agents and 20 eligible skills (each `< 24 KB` and passing `agy plugin validate --strict`, excluding direct-in-AGY policy-restricted or superseded skills) from your own local `omo-ai` installation and connects them to 12 local/remote MCP servers.

## Contents

- [1. Philosophy: AGY-First OmO Orchestration](#1-philosophy-agy-first-omo-orchestration)
- [2. One-Line Install](#2-one-line-install)
- [3. Usage Guide & Day-to-Day Workflows](#3-usage-guide--day-to-day-workflows)
- [4. Prompt Keywords, Rainbow Modes & Slash Commands](#4-prompt-keywords-rainbow-modes--slash-commands)
- [5. Skills Catalog (60 Skills)](#5-skills-catalog-60-skills)
- [6. Agents & Cognitive Tiering (31 Native Subagents)](#6-agents--cognitive-tiering-31-native-subagents)
- [7. MCP Servers & Core Subsystems](#7-mcp-servers--core-subsystems)
- [8. Repository Structure](#8-repository-structure)
- [9. Testing & Validation](#9-testing--validation)

---

## 1. Philosophy: AGY-First OmO Orchestration

### Core Thesis — Thin Native Fabric, Delegate Upstream

`agy-omo-plugins` enhances Antigravity's native harness across macOS, Linux, and Windows without becoming a fourth orchestration silo or forking upstream Sisyphus Labs repositories.

| Layer | Owner | Contract |
|---|---|---|
| `agy` lifecycle hooks, `SubagentModelTierGuard`, Astra cap, `disabled_harnesses`, ToS sanitization, `claim-receipt` | `agy-omo-plugins` | Owned locally; enforced uniformly before delegation and stops |
| Single-source path/runtime resolver (`omo_paths.py`, byte-identical in `omo-native` & `omo-bundle`) | `agy-omo-plugins` | `python3 -I` isolated; `OMO_AI_ROOT` > `install.json` standalone > Bun global > fallback `binary-runtime/*` scan > `PATH` |
| Cross-OS orchestration spine (`hc` / `omo-native_relay`) & `statusline/` | `agy-omo-plugins` | Works identically across macOS, Linux, and Windows without Bun |
| Materialized disk-compiled `agy` skills (`link_omo_skills.py` + `skill_compiler.py`) | `agy-omo-plugins` | Required for Antigravity static `<plugin>/skills/<name>/SKILL.md` discovery |
| Core skills, runtimes, `OMO_HOME` & standalone/Bun layouts | Upstream `omo-ai` (`5.1.164`) | Consumed live via `omo_paths.py`; `skills-conditional/` and `omowright_entry` audited |
| Optional multi-harness child threads (`sisyphuslabs/fap-drivers` PR #114) | Upstream (opt-in) | Strictly POSIX + `bun >= 1.5.0`; Windows refuses local install and points to `omo-native_relay` via `fap_status` |
| Optional non-OmO child skill/memory handover (`sisyphuslabs/omo-skills`) | Upstream (opt-in) | Kept strictly outside `agy` itself; never bridges raw `FAP_DRIVERS_SKILL_ROOTS`/`MEMORY_ROOT` |

`agy-omo-plugins` adapts OmO's multi-agent discipline to Antigravity's native primitives rather than wrapping `agy` inside an opaque shell. Five principles govern every hook, skill, and routing decision:

1. **Native-First Harness Enhancement (Never Bypass or Restrict Built-ins)**
   - Plain `agy` (and `agy-omo`) launches **Antigravity's native built-in harness** on **`Orchestrator (Carbon)`** (`gemini-pro-orchestrator`) — keeping 100% of native tools (`swarm`, `exit_plan_mode`, `run_workflow`, `schedule`), built-in subagents (`self`, `research`, `image-generator`, hidden `teamwork`), and native slash commands (`/teamwork`, `/swarm`, `/boost`, `/goal`, `/plan`, `/grill-me`, `/run-workflow`, `/browser`, `/automation`, `/generative_ui`, `/diff`, `/tasks`) completely intact, while `omo-native` + `omo-bundle` enhance it with OmO rules, 31 specialized subagents, compiled skills, lifecycle hooks, `memfs`, and 12 MCP servers.
   - **Automatic Native Substrate Attachment**: Whenever an OmO skill is invoked (via `/<skill>`, `$<skill>`, natural keyword, or `<skills>`), `native_substrate.py`, `skill_resolver.py`, `prompt_router.py`, and `skill_compiler.py` (`v2.5.0`) automatically attach and co-mount the paired Antigravity native harness & builtin skill (`~/.gemini/antigravity-cli/builtin/.../SKILL.md`) — so `teammode`/`hyperplan`/`refactor` attach onto `teamwork` + `native_swarm_coordination`, `mass-ulw`/`agy-dag`/`init-deep` attach onto `run-workflow`, `frontend`/`visualize` attach onto `generative_ui` + `document_deliverables`, `coding-agent-sessions` attaches onto `conversations`, `ulw`/`ulw-loop` attach onto `/goal`, `ulw-plan` attaches onto `/plan` & `/grill-me`, `debugging` attaches onto `/boost`, and `browser`/`visual-qa` attach onto `/browser`. *(Zero custom `mainAgent` overrides exist, eliminating any conflict with native built-ins.)*

2. **Cognitive Tiering & Model-Matching Discipline**
   - Expensive frontier intelligence is spent *only* where judgment actually matters, mirroring OmO's official model-matching guide and your `~/.omo/omo.jsonc`:
     - **Hydrogen (`flash` / `flash_lite`)**: High-speed discovery, documentation lookup, transcript extraction, and trivial edits.
     - **Neon (`inherit`)**: Balanced everyday orchestration, scoped coding, QA execution, and memory consolidation.
     - **Carbon (`pro`)**: Frontier reasoning, architecture, visual engineering, and code/gate review (`visual-engineering`, `ultrabrain`, `deep-high`, `architect`, `plan-consultant`, `plan-reviewer`, `artistry`, `unspecified-high`, `omo-native-code-reviewer`, `gate-reviewer`, `omo-native-gate-reviewer`), guarded by `SubagentModelTierGuard` against accidental Hydrogen/`inherit` downgrades.
   - **Auto-`hc` Cross-Harness & Capped Astra (`~/.omo/agy-omo.jsonc` + `~/.omo/omo.jsonc`)**:
     - *Primary (`~/.omo/agy-omo.jsonc`, `routing_strategy: "auto"`)*: Automatically enables `omo-hybrid` (`hc` cross-harness ON — interactive `hc` Codex lanes for GPT-frontier & cross-model gates + exact AGY Carbon/Neon subagents) whenever `hc` is installed, and falls back to `agy-native-first` when `hc` is absent or `OMO_DISABLE_HC_LANES=1`. Switch anytime via `agy-omo orch strategy <auto|omo-hybrid|agy-native-first|hc-cross-harness>`.
     - *Cross-Harness (`~/.omo/omo.jsonc`)*: Codex/Claude `hc` lanes follow OmO's effective model chain — `~/.omo/omo.jsonc` `categories`/`agents` overrides when set, otherwise omo-ai's built-in chains read from `omo-task.js` — with exact slugs passed to `codex -m` and active Astra lane concurrency capped at `1` (auto-overflow to `gpt-6.2-sol:high` on `harness="auto"`). Supports on-demand Codex Fast tier (`serviceTier="fast"`, `codex-sol-fast`, `codex-quick-fast`).

3. **Automatic dispatch from the native Orchestrator**
   - `SessionStart` supplies `[omo-native dispatch]` from the same resolver as `agy-omo route` and MCP `route`. The orchestrator chooses a category per task. For example, `agy-omo route --category deep` normally selects the installed `deep-high` agent with `Model="pro"`. Native `Model` selects a tier; `resolvedModel` is a routing target, not proof of the backend used by `invoke_subagent`.
   - A configured external choice, e.g. Codex for `artistry`, uses `omo-native_agents.run(category="artistry", prompt=...)` and an interactive `hc` lane when available. Installing `hc` does not displace native routes. After a config change refresh `route` or start a new session. A refused route has no runnable dispatch.
   - Subordinate `agy` lanes under `hc` (`agy-orch`, `agy-neon`, etc.) are blocked by policy for routine worker tasks and allowed only when an independent repository/epic genuinely requires its own multi-turn orchestrator (`allowAgyOrchestrator=true` + `orchestratorReason`).

4. **Evidence-First Verification & Safety Rails**
   - Every changed behavior must be proved on its real surface (CLI, API, test suite, browser, or rendered output) before claiming completion.
   - Lifecycle hooks enforce read-before-write guards, destructive-command protection, commit attribution rules (`git_master.include_co_authored_by: false`), and a `claim-receipt` Stop gate that challenges unverified "tests/build passed" claims.

5. **Local-First & ToS-Compliant**
   - All memory (`memfs` git repos), HTML visualization (`/palace`, `/side-panel-diff`), and multi-machine relay (`hc` mesh) run locally without proxying proprietary cloud services.
   - `/ultimate-browser` and `/ultimate-browsing` redirect to `browser` (`focused: false` + `bsk_assist`) or `web-reader` for permitted access. Original upstream execution is disabled in both AGY and delegated workers. Access denials and anti-bot gates stop automation; login/OTP/CAPTCHA needs human handoff. This routing does not certify compliance with every target site's terms.

---

## 2. One-Line Install

> **Permissions & Native Harness Note**
> Installing configures **`Orchestrator (Carbon)`** in Antigravity `settings.json`, enables built-in `swarm` alongside `omo-native` and `omo-bundle`, and runs plain `agy`, `agy-omo`, and `hc` templates directly on **Antigravity's native built-in harness** with zero custom `mainAgent` overrides (preserving `swarm`, `exit_plan_mode`, `self`, `research`, `image-generator`, and `teamwork` while loading all OmO rules, hooks, 31 subagents, skills, and 12 MCP servers). In addition, `install.sh` / `install.ps1` enables `--with-full-permissions` (`AGY_OMO_FULL_PERMISSIONS=1`, `AGY_DANGEROUSLY_SKIP_PERMISSIONS=1`, `CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS=1`, `~/.claude/settings.json` `bypassPermissions`, `agy` `always-proceed`); pass `--no-full-permissions` (`install.sh`) or `-NoFullPermissions` (`install.ps1`) to configure the default native model/profile without full-permissions.

### macOS / Linux

```bash
curl -fsSL https://raw.githubusercontent.com/islee23520/agy-omo-plugins/main/install.sh | bash -s -- --install-omo
```

### Windows (PowerShell)

```powershell
irm https://raw.githubusercontent.com/islee23520/agy-omo-plugins/main/install.ps1 | iex
```

*(From a local clone: `python3 install.py --install-omo --with-hc-templates --with-statusline --install-cli --with-full-permissions`, using `python` on Windows. When `hc` is installed, `install.py`, `omo_sync.py --upgrade`, and `tool_updates.py --upgrade` automatically deploy/sync across all connected `hc` fleet hosts by default; pass `--no-fleet` or `--local-only` to opt out.)*

---

## 3. Usage Guide & Day-to-Day Workflows

### Starting a Session

After installation, just run `agy` as usual — Antigravity's native harness runs on `Orchestrator (Carbon)` with all `omo-native` + `omo-bundle` rules, hooks, subagents, skills, and MCP servers active:

```bash
agy                        # Native agy harness on Orchestrator (Carbon) enhanced by OmO
agy-omo                    # Same, plus startup OmO update check + harness probe
agy-omo --carbon           # Escalate session model to Gemini 4 Carbon (High)
agy-omo --safe             # Launch without --dangerously-skip-permissions
```

### Common Prompt Workflows

Just type naturally — `omo-native`'s `PreInvocation` hook detects OmO keywords, `/commands`, and `/<skill>` / `$<skill>` references, mounts the required skill instructions, arms rainbow mode indicators, and drives continuation via the `Stop` hook.

| Goal | Example Prompt | What Happens |
|---|---|---|
| **Autonomous end-to-end work** | `ulw migrate auth middleware and verify all tests` *(or pair with `/goal`)* | Complements native `/goal` with durable `.omo/ulw-loop/<session>/` checkpoints, parallel specialists, and `Stop` continuation across restarts/compactions |
| **Plan first, then execute** | `ulw-plan add webhook retry queue` *(or `/plan` / `/grill-me`)* → then `ulw-execute` | Complements native `/plan` & `/grill-me` with `plan-consultant`/`plan-reviewer`, `.omo/plans/*.md`, and Boulder progress tracking |
| **High-stakes adversarial plan** | `hyperplan redesign multi-tenant billing ledger` | Runs an adversarial cross-critique team (via native `swarm` or parallel subagents) before formalizing surviving decisions |
| **Deep cited research** | `ulw-research compare CRDT engines for collaborative editors` | Fans out `research`, `explore`, `librarian`, and `web-reader` with claim-graph verification and cited synthesis |
| **Dependency-ordered DAG** | `massulw build API, web client, then QA` (`mass-ulw`, `mass ulw`, `mulw`, `/dag`, `/run-workflow`) | Enhances native `run_workflow` with `DagCache` fingerprint resume and OmO category routing; compound prompts like `massulw research` or `mass ulw plan` arm both workflows |
| **Team Mode (Native Teamwork / Swarm)** | `teammode refactor parser, CLI, and docs` *(or `팀모드로 ...`, `/teamwork`, `/swarm`)* | Routes natively through Antigravity's `teamwork` (`invoke_subagent(TypeName="teamwork")`) for multi-milestone adversarial teams, native `swarm` board (`@verifier`) for broad parallel slices, or branch-isolated OmO + Codex/Claude `hc` lanes |
| **Manual QA + gate review** | `review-work` or `visual-qa check dashboard light/dark` | Runs real-surface QA (CLI/HTTP or `bsk` light/dark screenshots via `multimodal-looker`), then launches ONE skeptical `gate-reviewer` |
| **Cross-model delegation** | `have codex review this diff` / `claude로 아키텍처 검토해줘` | Routes via `omo-native_agents` (`hc` interactive child lanes when `hc` is installed, respecting `~/.omo/omo.jsonc` Astra policy) |
| **Browser compatibility aliases** | `/ultimate-browser read <url>` or `/ultimate-browsing read <url>` | Uses permitted `browser` / `web-reader` access; stops at access denials and uses human handoff for challenges. Original upstream execution and bypass delegation are disabled |
| **Browser & web reading** | `omowright check my logged-in PR page` / `web-reader summarize <url>` | Uses attached Chrome (`bsk` `focused: false` + `bsk_assist` human handoff for login/OTP/CAPTCHA) or layered public API/`yt-dlp`/Jina reading |
| **Memory & offline previews** | `/remember always use pnpm` · `/dream` · `/palace` · `/side-panel-diff` | Commits facts to local git `memfs`, consolidates memory via personas, or renders self-contained offline HTML views |
| **Live hot-reload** | `/reload` · `/reload lanes` · `/reload fleet` | Reloads updated rules, skills, agents, and `.omo/` state in-place without restarting `agy` |

### Companion CLI Reference (`agy-omo`)

`~/.local/bin/agy-omo` (`%USERPROFILE%\.local\bin\agy-omo.cmd` on Windows) exposes management, routing, and fleet commands:

```bash
agy-omo status                    # Show omo-ai sync audit, usable CLIs, and category routing
agy-omo harness                   # Inspect OmO subsystem classification & 31 native subagents audit
agy-omo sync-agents               # Recompile all 21 OmO-derived native agy subagents from local omo-ai
agy-omo probe --live              # Live readiness check for codex, claude, agy 3P Claude, and hc
agy-omo route                     # Print host-resolved OmO category/model routing table
agy-omo fap status                # Inspect FAP (`fap-drivers`) install, Bun, links, defaults.json
agy-omo fap install               # Clone sisyphuslabs/fap-drivers & link ~/.agents/skills/fap-drivers
agy-omo fap harnesses             # List available FAP drivers on this machine
agy-omo fap eval 'return connect().harnesses()'  # Run typed Bun snippet against fap-drivers SDK
agy-omo dag run --file graph.json # hc exec when on PATH, otherwise native agy; no replay after hc errors
agy-omo dag status --key audit    # Inspect results, dependencies and node timestamps
agy-omo omo-skills status         # Inspect opt-in POSIX `omo-skills` & FAP `defaults.json` handover bridge
agy-omo orch status               # Inspect session mode, direct/orchestrator model, strategy & floor
agy-omo orch strategy <m>         # Switch auto|omo-hybrid|agy-native-first|hc-cross-harness & sync fleet
agy-omo config agy status         # Inspect ~/.omo/agy-omo.jsonc model matching & concurrency config
agy-omo update                    # Upgrade local omo-ai & auto-deploy/hot-reload all connected hc machines (use --no-fleet / --local-only to skip fleet)
agy-omo gui status                # Inspect Desktop App v2.43+ sidebar readiness, Remote Control, sharedServer & local Hub
agy-omo gui connect               # Enable persistent CLI<->GUI sync (`sharedServer=auto-start` + `agy remote-control start`)
agy-omo gui hub                   # Start/reuse managed local Antigravity Web GUI (`agy --hub`, `0600` token hygiene)
agy-omo gui handoff               # Hand off active standalone CLI session context via `antigravity://open?prompt=...`
agy-omo sl dedupe apply           # Delegate ctx/quota/reset to native Antigravity `settings.json` and suppress statusline duplicates
agy-omo doctor                    # Diagnose plugins, MCP servers, hooks, templates, and scripts
```

Use the [DAG example](plugins/omo-native/skills/agy-dag/SKILL.md) for `graph.json`. Both paths use real `run_workflow` agents with the configured orchestrator. `OMO_DISABLE_HC_LANES=1` explicitly selects local execution. Use trusted task files only: running a graph consumes model quota, and results are persisted in `.omo/dags/runs/`. Change the key or invalidate nodes to force fresh work. `--timeout` accepts 1–570 seconds (default 540).

---

## 4. Prompt Keywords, Rainbow Modes & Slash Commands

### Mode & Workflow Keywords (`omo.dev`-Compatible)

Including any `omo.dev` trigger word (hyphenated, spaced, compact, or with Korean particles such as `massulw로`, `ulw로`, `팀모드로`) automatically injects native routing guidance (`prompt_router.py`). Code blocks, inline code, quotes, URLs, paths, and negation clauses (`don't use ulw`, `without massulw`, `avoid mulw`) are sanitized before matching — matching `omo.dev` (`omo.js`) behavior. Active mode keywords also display a **24-bit ANSI rainbow highlight** in `statusline.py` (30-minute TTL or active while a Goal Loop is running).

| Keyword(s) & Aliases | Statusline Rainbow Badge | Routed Workflow / Subsystem |
|---|---|---|
| `ulw`, `ultrawork` *(e.g. `ulw로`)* | `ULW` / `ULTRAWORK` | `ultrawork` directive + `agy-goal-loop` (`ulw_loop.py` + `Stop` continuation) |
| `massulw`, `mass-ulw`, `mass ulw`, `ulw-mass`, `ulw mass`, `ulwmass`, `mulw`, `meth` | `MASS-ULW` | Native `agy-dag` (`run_workflow` + `dag_store.py` fingerprint cache); combines with `research`/`plan`/`loop` (e.g. `massulw research`, `mass ulw plan`, `mulw research`) |
| `ulw-loop`, `ulw loop`, `ulwloop`, `mass ulw loop` | `ULW-LOOP` | Native `agy-goal-loop` session checkpointing & multi-turn driver |
| `ulw-plan`, `ulw plan`, `ulwplan`, `mass ulw plan` | `ULW-PLAN` | Compiled `ulw-plan` with `plan-consultant` / `plan-reviewer` (`pro`) + `ask_question` |
| `ulw-execute`, `ulw execute`, `ulwexecute`, `ulw-exec`, `ulw exec` | `ULW-EXECUTE` | Compiled `ulw-execute` with `omo_ledger.py` Boulder tracking & `Workspace="branch"` |
| `ulw-research`, `ulw research`, `ulwresearch`, `mass-ulw research`, `mass ulw research`, `massulw research`, `mulw research` | `ULW-RESEARCH` | Compiled `ulw-research` team fan-out (`explore` / `librarian`) + `web-reader` |
| `hyperplan`, `hyper-plan`, `hyper plan` | `HYPERPLAN` | Adversarial cross-critique planning + `plan-consultant` (`pro`) handoff |
| `teammode`, `team-mode`, `team mode`, `팀모드`, `팀 모드`, `팀워크` | `TEAMMODE` | Native `agy` `teamwork` (`invoke_subagent(TypeName="teamwork")`) + live `swarm` board + parallel `Workspace="branch"` & Codex/Claude `hc` lanes |
| `review-work`, `review work`, `reviewwork` | `REVIEW-WORK` | Real-surface manual QA followed by ONE `gate-reviewer` (`pro`) |
| `visual-qa`, `visual qa`, `visualqa` | `VISUAL-QA` | Light/dark & mobile/desktop visual QA (`omo-bundle_bsk`, `omowright`, `multimodal-looker`) |
| `web-reader`, `web reader`, `webreader` | `WEB-READER` | Layered ToS-safe public web, API, and media reading workflow |
| `memory-palace`, `memory palace`, `메모리 팰리스` | `PALACE` | Renders self-contained offline HTML Memory Palace (`palace_diff_render.py --mode palace --open`) |
| `omowright`, `browserskill`, `browser-skill`, `browser skill`, `bsk`, `오모라이트`, `브라우저 스킬` | `OMOWRIGHT` | Attached Chrome (`omo-bundle_bsk`, `focused: false`, `bsk_assist`) or `omowright_run.mjs` (`connectPipe`) |
| `omo-relay`, `omo relay`, `omorelay`, `bunshin`, `my fleet`, `fleet machines`, `machine mesh`, `my other machines` | `OMO-RELAY` | Multi-machine fleet execution & threads via `omo-native_relay` over `hc` |
| `visualize`, `show_html_page`, `desktop_html_preview` | `VISUALIZE` | Self-contained offline HTML lint/render/preview via `omo-native_visualize` |
| `cross-agent`, `cross agent`, `codex`, `claude`, `codex-worker`, `codex-reviewer`, `claude-worker`, `claude-architect`, `claude-reviewer`, `코덱스`, `클로드` | — | Auxiliary Codex/Claude routing via `omo-native_agents` (interactive `hc` child lanes when `hc` is present) |

### Slash Commands

Start a prompt with any slash command below to invoke its native route directly:

| Category | Slash Commands | Behavior |
|---|---|---|
| **Memory (`memfs`)** | `/memory`, `/remember`, `/memfs`, `/memory-repository`, `/people`, `/agreements`, `/init` | Read, search, initialize, or commit durable facts/people/agreements to `~/.omo/memory/agents/<agentId>/repo/` via `omo-bundle_omo-memory` |
| **Memory Personas** | `/dream`, `/reflect`, `/sleeptime`, `/facts`, `/kibitzer`, `/recompile` | Materializes persona run context (`omo_memory_prepare_run`) and runs the matching native persona agent (`dream`, `reflection`, `facts`, or read-only `kibitzer`) |
| **Execution & Fleet** | `/dag`, `/tasks`, `/task-kill`, `/remote`, `/computer`, `/search` | Drives `agy-dag` workflows, complements native `/tasks` & `/codesearch` with `.omo/` ledgers/sessions/AST, runs cross-machine `hc` relay commands, or controls native desktop (`omo-native_computer`) |
| **Native `agy` Harness (Enhanced)** | `/teamwork`, `/swarm`, `/goal`, `/plan`, `/grill-me`, `/boost`, `/run-workflow`, `/browser` | Run Antigravity's native built-in commands unobstructed while `PreInvocation` adds complementary OmO discipline, cognitive tiering, and evidence hints |
| **Visualization** | `/palace`, `/side-panel-diff` | Generates and opens self-contained offline HTML Memory Palace or git diff side-panel views via `palace_diff_render.py` + `omo-native_visualize` |
| **Operations & Reload** | `/gui`, `/sl`, `/reload`, `/reload lanes`, `/reload fleet`, `/doctor`, `/feedback`, `/bug` | Connect CLI sessions to Antigravity GUI App (`remote-control` / `agy --hub` / `antigravity://`), configure statusline & native dedupe, live hot-reload rules/skills/agents, and run local diagnostics |

### Universal Skill Mounting (`/<skill>`, `/skill:<name>` & `$<skill>`)

Mentioning `/<skill-name>`, `/skill:<skill-name>`, or `$<skill-name>` anywhere outside code fences (optionally namespaced as `/omo-native:<skill>`, `/omo-bundle:<skill>`, `/workspace:<skill>`, or `/builtin:<skill>`) resolves and mounts up to 4 skills per turn (`skill_resolver.py`), including OmO aliases (`/mass-ulw`, `/massulw`, `/mulw`, `/meth` → `agy-dag`; `/ulw-loop` → `agy-goal-loop`; `/omo-relay`, `/bunshin` → `omo-relay-native`; `/team-mode` → `teammode`):

- **Resolution precedence**: workspace (`.agents/skills`, `.agent/skills`, `.gemini/skills`) → global (`~/.gemini/config/skills`, `~/.agents/skills`) → `omo-native` → `omo-bundle` → `builtin`.
- **Progressive context budget**: Skills `<= 4 KB` mount inline (up to `6 KB` per turn); larger skills mount as a structured preview pointer with exact `read_file` path.
- **Browser compatibility aliases**: `/ultimate-browser`, `/ultimate-browsing`, and their `$` / namespaced forms redirect before filesystem lookup to the supported `browser` / `web-reader` workflow. The upstream skill is excluded from sync, and the previous `ultimate_browser.py` dispatcher has been removed. Neither AGY nor `hc` workers may run the original bypass workflow. Site permissions still apply; stop at access denials and use `bsk_assist` for human login/OTP/CAPTCHA handling.

---

## 5. Skills Catalog (60 Skills)

### `omo-native` Native Skills (39 Tracked in Repo)

| Skill | Purpose & When to Use | Key Tools / Scripts |
|---|---|---|
| `agy-dag` | Parallel, staged, and diamond dependency DAGs with `DagCache` fingerprint resume/retry and `schedule` integration | `run_workflow`, `dag_store.py` |
| `agy-goal-loop` | OmO-compatible multi-turn Goal Loop for `ulw` / `ultrawork` / `ulw-loop` persisted under `.omo/ulw-loop/` | `ulw_loop.py`, `Stop` hook, `update_steps` |
| `computer-use` | Native OS desktop observation, screenshots, accessibility tree, menus, clipboard, mouse, and keyboard control | `omo-native_computer` (`senpi-desktop-engine`) |
| `cross-agent` | Auxiliary Codex, Claude Code, and `hc` cross-harness orchestration honoring `~/.omo/omo.jsonc` model matching | `omo-native_agents`, `codex-*`/`claude-*` agents |
| `get-unpublished-changes` | Deterministic pre-handoff audit of unpushed commits, dirty worktrees, untracked files, and stashes | `unpublished_changes.py` |
| `github-triage` | Triage GitHub issues and failing CI workflows with deduplicated root causes and repro summaries | OmO `github` Bun SDK |
| `gui` | Official 3-tier Antigravity CLI↔GUI bridge (`agy remote-control` + `sharedServer`, managed `agy --hub` with `0600` token hygiene, `ConversationService` + `antigravity://` handoff) | `gui_bridge.py`, `gui_handoff.py`, `gui_hub_ctl.py` |
| `hc-orchestration` | Manage persistent interactive Codex/Claude `hc` lanes and cross-machine execution (keeps `agy` orchestrator-only) | `hc`, `omo-native_agents` (`hc_*`) |
| `omo-ledger` | Read, inspect, bind, and append `.omo/boulder.json` (v1/v2), `.omo/ulw-execute/ledger.jsonl`, and `.omo/ulw-loop/*` | `omo_ledger.py` |
| `omo-relay-native` | Native `omo-relay` replacement for remote shell, fan-out, file read/write/edit/grep, and persistent `hc` threads | `omo-native_relay` MCP |
| `fap` | Structured background agent threads locally or across Doriterm/`hc` mesh via FAP (`islee23520/fap`, `sisyphuslabs/fap-drivers`) with `omo-skills` handover | `omo-native_fap` MCP, `agy-omo fap`, `fap_installer.py` |
| `reload` | Live hot-reload of rules, skills, agents, and `.omo/` state locally (`/reload`), across sibling lanes, or fleet-wide | `hook_pre_invoke.py`, `hot_reload_lanes.py` |
| `remove-deadcode` | Safely detect and remove unused exports, orphan files, dead branches, and obsolete tests | `omo-native_lsp`, `omo-bundle_ast-grep` |
| `teammode` | Unified Team Mode: dispatches native `agy` `teamwork` + live `swarm` board complemented by branch-isolated OmO specialists, Codex/Claude workers, and gate review | `teamwork`, `swarm`, `invoke_subagent(..., Workspace="branch")`, `gate-reviewer` |
| `tech-debt-audit` | Multi-angle technical debt audit combining AST search, LSP references, coupling checks, and prioritized fixes | `omo-bundle_ast-grep`, `omo-native_lsp` |
| `ulw-cheat` | Modular core-philosophy + reference-adaptive `ulwcheat` ("마법프롬트") skill: progressive `references/` for ideal-state/gap audits, reference distillation, parallel `quick` execution, verification harnesses, Before/After PRs, and UI/HIG Visual QA (`/ulw-cheat`, `/ulwcheat`, `마법프롬트`) | `prompt_router.py`, `references/core-philosophy.md` |
| `web-reader` | Layered, ToS-compliant public web, JSON/REST API, and media reading (`search_web` → public APIs/`yt-dlp`/Jina → `browser`) | `search_web`, `yt-dlp`, `omo-bundle_bsk` |
| `work-with-pr` | End-to-end PR workflow: inspect diffs/checks, address review feedback with tests, and verify CI | OmO `github` Bun SDK |

### `omo-bundle` Skills (21 Total: `browser` + 20 Compiled from Local `omo-ai`)

All 20 compiled skills carry Antigravity native tool-adapter bindings and stay under `24 KB` (`skill_compiler.py`):

| Group | Skills | Summary |
|---|---|---|
| **Planning & Autonomous Execution** | `ultrawork`, `ulw-plan`, `ulw-execute`, `ulw-research`, `hyperplan` | Binding ultrawork directive, explore-first work plans, Boulder-tracked parallel execution, team saturation research, and adversarial cross-critique planning |
| **Code Quality, Testing & Debugging** | `programming`, `debugging`, `refactor`, `remove-ai-slops`, `review-work`, `eval-integrity` | Strict typed/test-gated coding across Python/Rust/TS/JS/Go, hypothesis-driven debugging, clean decomposition, AI-slop & junk-test pruning, single-gate post-implementation review, and benchmark/metric integrity audits |
| **Code Intelligence & Git/GitHub** | `ast-grep`, `lsp-setup`, `git`, `github`, `init-deep` | Structural AST search/codemods (25 languages), LSP wiring, local git discipline, typed GitHub PR/CI/issue automation, and hierarchical `AGENTS.md` generation |
| **Browser, UI, Data & Sessions** | `browser`, `frontend`, `visual-qa`, `data-scientist`, `coding-agent-sessions` | Attached Chrome (`omowright` + `bsk` `focused: false` + `bsk_assist` handoff), HTML/CSS/SVG design & reports, Apple HIG light/dark visual QA, DuckDB/Polars analysis, and multi-harness transcript reconstruction |

---

## 6. Agents & Cognitive Tiering (31 Native Subagents)

`omo-native` ships **10 tracked subagents** and compiles **21 OmO subagents** locally from `omo-ai` (31 pure subagents total, zero custom `mainAgent` overrides, all audited by `agy-omo harness`):

| Cognitive Tier | Native `agy` Model | Agents / Categories | Auxiliary Cross-Harness Primary (`omo-native_agents`) |
|---|---|---|---|
| **Default Orchestrator** | `Orchestrator (Carbon)` (`planner: Claude Opus 5.5 (High)`, `executor: Gemini Helium (High)`) | Native `agy` harness *(zero custom `mainAgent`)* | Top-level 2-phase coordinator aligned to OmO's Model Matching Guide (`/orchestrator` / `/orch` or `agy-omo orch <omo-guide\|claude-pure\|carbon-heavy\|daily-normal\|neon-pure>`) |
| **Frontier (`pro` / Carbon)** | `gemini-4-carbon-high` | `visual-engineering`, `ultrabrain`, `deep`, `deep-high`, `architect`, `plan-consultant`, `plan-reviewer`, `artistry`, `unspecified-high`, `omo-native-code-reviewer`, `gate-reviewer`, `omo-native-gate-reviewer` | Under `agy-native-first`, routes on native `agy` (`gemini-4-carbon-*` / `claude-opus-5-5-high`); under `hc-cross-harness`, `ultrabrain`/`deep`/`deep-high`/`plan-reviewer`/`gate-reviewer` → `codex` Astra (`task.model_concurrency` cap=1) |
| **Balanced Everyday (`inherit` / Neon)** | `gemini-4-neon-medium` | `deep-low`, `deep-worker`, `unspecified-low`, `omo-native-qa-executor`, `qa-executor`, `dream` | `dream` → `claude` Opus; `deep-low`/`qa-executor`/`unspecified-low` → `codex` Sol (`claude` Sonnet fallback) |
| **Writing / media** | Configured native tiers (`pro` / `inherit` by default in `agy-omo.jsonc`) | `writing`, `multimodal-looker` | Native `agy` unless overridden |
| **Agile (`flash` / Hydrogen)** | `gemini-4-hydrogen-high` / `medium` | `quick`, `quick-worker`, `librarian`, `reflection` | `quick`/`librarian` → `codex` Luna (`claude` Haiku); `reflection` → `claude` Sonnet |
| **Light Discovery (`flash_lite` / Hydrogen-Low)** | `gemini-4-hydrogen-low` | `explore`, `facts`, `kibitzer` *(strictly read-only, no shell)* | `codex` Luna (`claude` Haiku fallback) |
| **Cross-Harness Wrappers** | Delegated via `omo-native_agents` | `codex-worker`, `codex-reviewer`, `claude-worker`, `claude-architect`, `claude-reviewer` | Interactive `hc` child lanes (`hc run --bg`) when `hc` is installed, with automatic cross-fallback (`codex ↔ claude ↔ agy 3P Claude`) |

---

## 7. MCP Servers & Core Subsystems

All Python stdio MCP servers enforce UTF-8 stdio (`configure_stdio()` + `-X utf8 -I`) and UTF-8 subprocess decoding so Windows (`cp949` / `cp1252`), macOS, and Linux behave identically.

| Plugin | MCP Server | Capabilities |
|---|---|---|
| `omo-native` | `omo-native_agents` | `discover`, `probe`, `route`, `run`, `hc_launch`, `hc_wait`, `hc_send`, `hc_kill`, `hc_status`, `harness_catalog` |
| `omo-native` | `omo-native_relay` | Multi-machine `hc` mesh: `relay_list_machines`, `relay_shell`, `relay_fanout`, `relay_read/write/edit_file`, `relay_grep`, `relay_thread_*` |
| `omo-native` | `omo-native_fap` | FAP (`islee23520/fap` + `sisyphuslabs/fap-drivers`) stdio MCP: `harnesses`, `models`, `fleet`, `devices`, `thread_*`, `lane_*`, `request_answer`, `sessions` (with graceful `fap_status` fallback) |
| `omo-native` | `omo-native_visualize` | Offline HTML validation & preview: `visualize_lint`, `visualize_render`, `visualize_open` (plus `/palace` & `/side-panel-diff`) |
| `omo-native` | `omo-native_computer` | Native desktop automation via OmO's `senpi-desktop-engine` (windows, screenshots, OS AX tree, menus, input, user-only stop path) |
| `omo-native` | `omo-native_lsp` | OmO bundled LSP daemon (diagnostics, definition, references, symbols, rename) |
| `omo-native` | `omo-native_sessions` | Cross-harness transcript discovery & reading (`sources_list`, `sessions_list`, `sessions_search`, `sessions_get`, `transcript_read`) |
| `omo-native` | `omo-native_context7` | Remote official library documentation lookup (`resolve-library-id`, `query-docs`) |
| `omo-native` | `omo-native_grep_app` | Remote public GitHub code search (`searchGitHub`) |
| `omo-bundle` | `omo-bundle_bsk` | Attached Chrome BrowserSkill (`bsk_session`, `bsk_page`, `bsk_inspect`, `bsk_interact`, `bsk_tabs`, `bsk_assist`, `bsk_plan`, etc.) |
| `omo-bundle` | `omo-bundle_ast-grep` | Structural AST search, rewrite, and rule scanning across 25 languages |
| `omo-bundle` | `omo-bundle_omo-memory` | Git-backed `memfs` (`omo_memory`, `omo_memory_read`, `omo_memory_search`, `omo_memory_people`, `omo_memory_status`, `omo_memory_record_fact`, `omo_memory_record_agreement`, `omo_memory_prepare_run`) |

### Additional Runtime Capabilities

- **OmO Native Git-Backed Memory (`memfs`)**: Automatically initializes and projects `~/.omo/memory/agents/<agentId>/repo/` (`<self>`, `<memory>`, `<external_projection>`) in `PreInvocation`, sharing the exact identity hash and layout as `omo-ai`.
- **Zero-Delay Startup Diagnostics, Full OmO Hook Parity & Auto-Update**: `SessionStart` injects `[omo-native agent-matrix]`, `[omo-native model-policy]`, `init_deep_drift` (`AGENTS.md` coverage/staleness advisor), cached tool checks, and automatic upstream `agy-omo-plugins` self-update (`plugin_self_update.py`, opt-out `OMO_DISABLE_AUTO_UPDATE=1`) without blocking startup; `PreToolUse` / `PostToolUse` / `Stop` enforce destructive-command guards, read-before-write checks, real `comment-checker` binary protocol, `claim-receipt` verification (Korean/short/lookup parity), global+project `.omo/omo.jsonc` overlay (`disabled_hooks`), and Goal Loop / Boulder continuation.
- **Dynamic Weekly-First Statusline & Official Unmodified Quota Bridges (`agy-omo sl` / `agy-omo config statusline` / `/sl`)**: Defaults all providers (Gemini, 3P, Codex, Claude) to weekly (`7d`) limits with zero-subprocess cross-machine fallback, official unmodified quota telemetry (`agy usage --json`, `codex app-server` `account/rateLimits/read`, Claude `statusLine` `rate_limits` bridge, plus installed extra agents `copilot`/`gemini`/`cursor-agent`/`opencode`/`amp`), live `statusline-prefs.json` reconfiguration (`window`, `mode`, `bar_width`, per-provider toggles, `refresh`), Windows hot-deploy race hardening, and automatic `hc` fleet sync.

---

## 8. Repository Structure

| Path | Description |
|---|---|
| `install.sh` / `install.ps1` | macOS/Linux & Windows one-line bootstrap installers |
| `install.py` | Core installer: syncs `omo-ai`, compiles skills/agents, deploys templates, `statusline.py`, `agy-omo`, and permissions |
| `plugins/omo-native/` (`v3.3.0`) | 31 pure native `agy` subagents (10 tracked + 21 compiled locally; zero custom `mainAgent`), 39 native skills, 9 MCP servers, 5 lifecycle hooks (incl. `/gui` + `/sl` instant hooks, `SubagentModelTierGuard`, `SessionStart` model-mode advisor, `agy acp` / headless suppression, & live config-digest hot-reload), official 3-tier CLI↔GUI bridge (`gui_bridge.py` / `gui_handoff.py` / `gui_hub_ctl.py`), unified `child_fabric.py` policy/FAP/`hc` seam, `dori_handshake.py` receipt emitter, `omo_skills_installer.py`, `fabric_subsystems.py`, `~/.omo/agy-omo.jsonc` (`auto` -> `omo-hybrid` when `hc` is installed), automated fleet issue channel, and multi-host `hc` fleet deployer |
| `plugins/omo-bundle/` (`v3.3.0`) | Hookless (`hooks.json: {}`) container: `browser` + 20 compiled `< 24 KB` OmO skills via `skill_compiler.py`, shared `bundle_mcp_stdio.py` framing, `OMO_MEMORY_DIR` support, plus `bsk` (`omowright`), `ast-grep`, and `omo-memory` MCP servers (3 MCPs) |
| `templates/herdr-core/` | 17 standardized `hc` interactive templates (`agy*`, `codex-*`, `codex-sol-fast`, `codex-quick-fast`, `claude*`, `claude-fable`; all Claude templates include `--dangerously-skip-permissions`) |
| `statusline/statusline.py` | Cross-platform Antigravity CLI status line with 24-bit ANSI rainbow mode highlight (`Python 3.8.2+`, no `jq` required) |

---

## 9. Testing & Validation

```bash
python3 -m pytest -v
ruff check plugins tests install.py statusline
agy plugin validate ~/.gemini/config/plugins/omo-native --strict
agy plugin validate ~/.gemini/config/plugins/omo-bundle --strict
```
