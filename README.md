# agy-omo-plugins

A one-line installable companion plugin suite bringing **OmO (`omo.dev`)** multi-agent orchestration philosophy natively into **Google Antigravity (`agy`)** — combining `omo-native` (`v2.4.0`), hookless `omo-bundle` (`v1.0.0`), 14 `herdr-core` (`hc`) templates, the `agy-omo` CLI wrapper, and a cross-platform `statusline.py`.

> **Prerequisite & License Note — Requires Local `omo.dev` (`omo-ai`)**
> This repository is an **independent companion adapter** distributed under the MIT License and does **not** redistribute proprietary `omo.dev` (`omo-ai`) prompts, skills, or runtime binaries.
> During installation (`install.py` / `omo_sync.py`), it compiles 21 derived native `agy` agents and 20 eligible skills (each compiled `< 24 KB` and passing `agy plugin validate --strict`, excluding policy-restricted/superseded skills) from your own local `omo-ai` installation and connects them to:
> - `omo-bundle` 21 skills (`browser` + 20 compiled OmO skills: `ast-grep`, `git`, `github`, `coding-agent-sessions`, `ulw-plan`, `ulw-execute`, `ulw-research`, `hyperplan`, `review-work`, `visual-qa`, etc.)
> - `omo-native_lsp`, `omo-native_sessions`, `omo-native_computer` (`senpi-desktop-engine`), `omo-native_relay` (`hc` mesh), `omo-native_visualize`, `omo-native_agents` (`hc`/Codex/Claude), `omo-native_context7`, `omo-native_grep_app`
> - `omo-bundle_ast-grep`, `omo-bundle_bsk` (`omowright` + `bsk`), `omo-bundle_omo-memory` (`memfs`)

---

## 1. One-Line Install

> **Permissions & Default Agent (`omo`) Note**
> By default, installing configures **`omo`** as the default `agy` agent across shell profiles (`~/.zshrc`, `~/.bashrc`, PowerShell profiles — so plain `agy` automatically runs `--agent omo` on `Orchestrator (Neon)`), `agy-omo`, and `hc` templates (opt out via `AGY_OMO_DEFAULT_ORCHESTRATOR=0` or `--no-default-agent`). In addition, `install.sh` / `install.ps1` enables `--with-full-permissions` (`AGY_OMO_FULL_PERMISSIONS=1`, `AGY_DANGEROUSLY_SKIP_PERMISSIONS=1`, `CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS=1`, `~/.claude/settings.json` `bypassPermissions`, `agy` `always-proceed`); pass `--no-full-permissions` (`install.sh`) or `-NoFullPermissions` (`install.ps1`) to keep default `--agent omo` without full-permissions.

### macOS / Linux

```bash
curl -fsSL https://raw.githubusercontent.com/islee23520/agy-omo-plugins/main/install.sh | bash -s -- --install-omo
```

### Windows (PowerShell)

```powershell
irm https://raw.githubusercontent.com/islee23520/agy-omo-plugins/main/install.ps1 | iex
```

*(From a local clone: `python3 install.py --install-omo --with-hc-templates --with-statusline --install-cli --with-full-permissions`, using `python` on Windows.)*

---

## 2. Running `agy` & `agy-omo` CLI Usage

After installation, running plain `agy` in a shell automatically launches with `--agent omo` on `Orchestrator (Neon)`. `~/.local/bin/agy-omo` (`%USERPROFILE%\.local\bin\agy-omo.cmd` on Windows) also provides companion management commands:

```bash
agy                        # Directly launches OmO (`--agent omo`) on Orchestrator (Neon)
agy-omo                    # Same, plus startup OmO update check + harness probe
agy-omo --carbon           # Escalate session model to Gemini 4 Carbon (High)
agy-omo status             # Show omo-ai sync audit, available CLIs, and OmO 5.1.99 routing
agy-omo harness            # Inspect full OmO 5.1.99 subsystem classification & 32 native agents
agy-omo sync-agents        # Recompile all 32 native agy agents from local omo-ai
agy-omo probe --live       # Live readiness check for codex, claude, agy 3P Claude quota, and hc
agy-omo route                    # Print host-resolved OmO category/model routing table
agy-omo config astra status      # Inspect ~/.omo/omo.jsonc Astra policy (restrained | off)
agy-omo config astra off --fleet # Block Astra via exclude_models & sync across all hc machines
agy-omo config astra restrained  # Restore omo.jsonc-guided Astra restraint (concurrency cap 1)
agy-omo update --fleet           # Upgrade local omo-ai and sync/hot-reload all connected hc machines
agy-omo doctor             # Diagnose plugins, MCP servers, hooks, templates, and scripts
```

---

## 3. Architecture & Key Capabilities

1. **AGY-First Cognitive Tiering (`Orchestrator (Neon)` + Selective `Carbon`) & `~/.omo/omo.jsonc` Astra Policy**
   - Mirrors OmO's official model-matching guide natively inside `agy`: **`Orchestrator (Neon)`** (`gemini-pro-orchestrator-neon`) handles everyday planning and decomposition; **AGY Guide-First** categories where OmO's guide ranks Gemini 4 `#1` (`visual-engineering` on `pro`/`gemini-4-carbon-high`, `writing` on `flash`/`gemini-4-hydrogen-high`, `multimodal-looker` on `flash`/`gemini-4-neon-medium`) stay directly on native `agy`; **Claude Guide-First** categories where OmO's guide uses Claude only (`artistry`, `architect`, `plan-consultant`) stay on `claude` Opus (with `agy` 3P Claude fallback, never Codex/Astra); **`Carbon`** (`pro`) is reserved strictly for `visual-engineering` + the 6 frontier roles; **`Neon`** (`inherit`) handles everyday/creative/review work; and **`Hydrogen`** (`flash`/`flash_lite`) handles fast discovery, QA, and extraction.
   - Reads full `~/.omo/omo.jsonc` model-matching rules (`categories.*.models`, `agents.*.models`, `exclude_models`, `task.model_concurrency`, `model_profile`, `git_master.include_co_authored_by`, `disabled_hooks`).
   - Supports live Astra restraint (`restrained` default: Astra permitted only for the 4 genuine GPT-Astra targets `ultrabrain`, `deep-high`, `plan-reviewer`, `omo-native-gate-reviewer` within `model_concurrency`) and hard block (`agy-omo config astra off [--fleet]` or `omo-native_agents` `model_policy` writing `exclude_models: ["*astra*"]`).

2. **Interactive `hc` (`herdr-core`) Child Lanes for Codex & Claude**
   - Whenever `hc` is installed (`hc_lane_mode: true`), `omo-native_agents` (`run`, `hc_launch`, `hc_wait`, `hc_send`, `hc_kill`) launches Codex (`codex --no-daemon`) and Claude Code as **persistent interactive `hc` child lanes** (`hc run --bg`) using live `hc templates --json` model configurations — **never** one-shot `claude -p` or `codex exec`.
   - All Claude `hc` child lanes and templates always pass `--dangerously-skip-permissions` (combining `--permission-mode plan` for read-only architect/reviewer roles).
   - Direct CLI invocation (`codex exec` / `claude -p`) runs only on hosts without `hc`, with automatic `agy` 3P Claude quota fallback (`claude-opus-5-5-*` / `claude-sonnet-5-5-*`) if `claude` hits auth/quota/rate-limit errors.

3. **OmO Native Git-Backed Memory (`memfs`) & Personas**
   - Automatically initializes (for git workspaces) and projects `~/.omo/memory/agents/<agentId>/repo/` (`<self>`, `<memory>`, `<external_projection>`) in `PreInvocation`, sharing the exact same identity hash and repo layout as `omo-ai`.
   - Exposes `omo-bundle_omo-memory` MCP tools (`omo_memory`, `omo_memory_read`, `omo_memory_search`, `omo_memory_people`, `omo_memory_status`, `omo_memory_record_fact`, `omo_memory_record_agreement`, `omo_memory_prepare_run`) alongside live native `dream`, `reflection`, `facts`, and `kibitzer` personas plus offline HTML `/palace` and `/side-panel-diff` rendering.

4. **Browser Automation (`omowright` + `bsk`) & Safe `web-reader`**
   - Supports attached Chrome (`omo-bundle_bsk` `focused: false` + `bsk_assist` human handoff for login/OTP/CAPTCHA) and owned `connectPipe` via `omowright_run.mjs`, hardened against WAF/CAPTCHA/cookie bypass APIs, paired with the layered `web-reader` skill.

5. **Zero-Delay Startup Diagnostics & Guardrails**
   - `SessionStart` injects `[omo-native agent-matrix]` (`hc_lane_mode`, `codex`, `claude`, `agy`, `omo.dev`) and cached version/drift checks (`[omo-native omo-update-prompt]`) with zero startup network blocking.
   - Unified `PreToolUse` / `PostToolUse` / `Stop` hooks enforce destructive-command & ToS guards, attribution checks (`Co-Authored-By`), plan/read-before-write guards, `claim-receipt` verification, and Goal Loop / Boulder resume.

---

## 4. Repository Structure

| Path | Description |
|---|---|
| `install.sh` / `install.ps1` | macOS/Linux & Windows one-line bootstrap installers |
| `install.py` | Core installer: syncs `omo-ai`, compiles skills/agents, deploys templates, `statusline.py`, `agy-omo`, and permissions |
| `plugins/omo-native/` (`v2.4.0`) | 32 native `agy` agents (11 tracked + 21 compiled locally), 15 native skills (incl. `web-reader`, `cross-agent`, `hc-orchestration`, `teammode`, `agy-dag`, `agy-goal-loop`), 8 MCP servers, 5 lifecycle hooks, `/<skill>` & slash-command router, and multi-host `hc` fleet deployer |
| `plugins/omo-bundle/` (`v1.0.0`) | Hookless (`hooks.json: {}`) container: `browser` + 20 compiled `< 24 KB` OmO skills via `skill_compiler.py`, `bsk` (`omowright`), `ast-grep`, and `omo-memory` (`memfs` + persona runner ops) MCPs |
| `templates/herdr-core/` | 14 standardized `hc` interactive templates (`agy*`, `codex-*`, `claude*`; all Claude templates include `--dangerously-skip-permissions`) |
| `statusline/statusline.py` | Cross-platform Antigravity CLI status line (`Python 3.8.2+`, no `jq` required) |

---

## 5. Testing & Validation

```bash
python3 -m pytest -v
ruff check plugins tests install.py statusline
agy plugin validate ~/.gemini/config/plugins/omo-native --strict
agy plugin validate ~/.gemini/config/plugins/omo-bundle --strict
```
