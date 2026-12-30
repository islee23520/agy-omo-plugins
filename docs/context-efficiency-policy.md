# Context Efficiency & Continuous Session Memory Policy (`agy` + Gemini Neon + `omo-native`)

## 1. Why Sessions Hit 100% Context (Empirical Root-Cause Audit)

1. **`agy` `ctx %` Tracks the Auto-Compaction Ceiling, Not Raw 1M Tokens**:
   Official Antigravity CLI docs (`usageIndicators: ["context"]`) define the `ctx %` indicator as a rounded percentage aligned with the model's **auto-compaction ceiling** (typically ~200K–250K effective tokens on Gemini Neon, well below the raw 1M physical window). Waiting for `100%` triggers reactive mid-turn auto-compaction.
2. **Unfiltered Per-Turn `PreInvocation` Memory Hooks**:
   External global `PreInvocation` hooks (e.g., querying a single cross-project memory bank on every turn without per-session deduplication) inject 2,000–3,000 tokens of unrelated memories into **every single model call**, burning 80K–180K tokens over a 50-turn session and degrading KV-cache prefix stability.
3. **Stale Duplicate MCP Schema Caches & Unbounded Tool Outputs**:
   Legacy renamed MCP directories under `~/.gemini/antigravity-cli/mcp/` (e.g., `omo-bundle_omo-bundle-bsk`, `omo-bundle_context7`) plus unbounded `run_command` logs and full-file `read_file` dumps fill the working window rapidly.

---

## 2. How OmO Continuously Improves Across Sessions Without Context Bloat

OmO (`oh-my-openagent`) separates **hot working context** from **durable learned memory**:

| Layer | Mechanism | Context Impact |
|---|---|---|
| **Hot System Projection** | `system/*.md` (`persona`, `human`, `boundaries`, `self-aware`), hard-capped `<= 4,000` tokens | Immutable prefix during a session -> high **KV-cache** hit rate |
| **Cold External Projection** | `notes/`, `reference/`, `people/`, `skills/` projected only as `path: description` index lines | Near-zero baseline cost; full body read on-demand via `omo_memory_read` |
| **Active Sidecar (`Kibitzer`)** | Read-only sidecar surfacing at most 1–2 project-scoped observations, tracked in `surfaced.json` | **Zero duplicate re-injection** within a session |
| **Offline Sleeptime (`/facts` -> `/reflect` -> `/dream`)** | Extracts atomic facts from transcripts, promotes verified corrections to `system/self-aware.md`, merges/prunes stale notes offline | Transforms *raw context* into compact *learned context* between sessions |

---

## 3. Research & Harnessing Synthesis (arXiv / X / GitHub / Official Antigravity)

- **Sleep-Time Compute** (Letta / UC Berkeley, arXiv:2504.13171): Move memory synthesis, deduplication, and reasoning consolidation into offline/idle passes (`/reflect`, `/dream`) so active sessions start with dense learned context rather than raw transcripts.
- **Context Rot & Lost in the Middle** (Chroma Research; Liu et al.): Retrieval and constraint-following degrade sharply well before `100%` utilization. The high-signal sweet spot is **<= 65–70%** of the compaction ceiling.
- **Effective Context Engineering & KV-Cache Discipline** (Anthropic; Manus): Treat context as a finite attention budget; keep prompt prefixes append-only and deterministic (no per-turn shifting headers), offload bulky tool results to disk (observation masking), and keep tool sets static.
- **Context-Folding & Compaction Cliff** (arXiv 2025–2026): Branch heavy exploration/log sweeps into isolated subagent trajectories (`explore`, `librarian`, `multimodal-looker`) that fold back concise summaries; triage permanent rules (`AGENTS.md`/`system/`) separately from ephemeral logs so compaction never washes out core constraints.
- **Official Antigravity (`agy`) + Gemini Neon Practices**: Run `/compact <next focus>` proactively at milestone boundaries, use `/clear` + `.omo/` handoff files between major phases, `/rewind` immediately on dead ends, `/btw` for side queries, and `/context` to inspect per-category token share.

---

## 4. Operational 6-Rule Context Efficiency Policy

1. **Operate in the 40–70% Band**: At **70%** (`warn`) prepare a milestone checkpoint; at **82%** (`critical`) run `/compact <next focus>` immediately — never coast into reactive `100%` mid-turn auto-compaction.
2. **Fold Heavy Work into Subagents**: Delegate broad codebase sweeps (`explore`), docs/web research (`librarian`), large media/PDF/screenshot analysis (`multimodal-looker`), and parallel edits (`deep-worker`) so root context receives only distilled findings.
3. **Bound Tool Outputs**: Always specify `StartLine`/`EndLine` on `read_file` for large files; redirect verbose test/build logs to `.omo/evidence/` or `scratch/` and inspect only failure slices.
4. **Preserve KV-Cache Prefix Stability**: Keep `rules/AGENTS.md` + static customization budget `<= 42,000` chars (`~10,500` tok) and `memfs` `system/` `<= 4,000` tok. Scope external memory hooks to `SessionStart` or project-filtered deduped recalls (never unfiltered global dumps on every `PreInvocation`).
5. **Run the Sleeptime Loop**: Periodically run `/facts`, `/reflect`, and `/dream` (or `agy-omo metrics` to check overdue dream state) so repeated corrections graduate into compact `system/self-aware.md` rules instead of repeating in chat.
6. **Keep MCP Caches Clean**: Run `agy-omo context audit` and `agy-omo context prune-stale-mcp` (auto-run during install/upgrade) to remove legacy duplicate `omo-bundle_*` MCP cache directories.

---

## 5. Dynamic Rendering Mode Contract (`~/.omo/agy-render.json`)

When `omo-native` is installed, Antigravity CLI's official rendering mode (`altScreenMode` in `~/.gemini/antigravity-cli/settings.json`) defaults to **`"always"` (fullscreen)** instead of reverting to inline mode on updates.

- **Policy file**: `~/.omo/agy-render.json`
  ```json
  {
    "version": 1,
    "altScreenMode": "always",
    "source": "plugin-default",
    "updatedAt": "2026-12-30T03:00:00+00:00"
  }
  ```
- **Valid values** (official `https://antigravity.google/schemas/v1/settings.json`): `"always"` (fullscreen, alias `fullscreen`), `"default"` (inline + alt-screen modals, aliases `inline`/`auto`), `"never"` (strict inline).
- **Dynamic override from users or external companion apps**: Write `~/.omo/agy-render.json` with `"source": "external"` (or any lowercase external app identifier) or run `agy-omo render set <fullscreen|default|never> --source external`.
- **Automatic reconciliation**: Runs on every `SessionStart` (`hook_session_start.py`), `install.py`, `plugin_self_update.py`, and `deploy_hc_fleet.py` (fleet deploy preserves per-machine external/user overrides while enforcing `"always"` on hosts using the plugin default).

---

## 6. Runtime Local Capability Discovery (`runtime_capability_discovery.py`)

Public plugins never hardcode private repositories, private MCP servers, or internal tooling. Instead, `PreInvocation` inspects the local machine's active Antigravity MCP schema cache (`~/.gemini/antigravity-cli/mcp/`) and MCP configs (`~/.gemini/config/mcp_config.json`) at runtime, classifies external servers generically by tool role (`skill_catalog`, `knowledge_base`, `design_audit`, `secrets_vault`, `image_gen`), and emits a compact, deduplicated `[omo-native runtime-capabilities]` hint before tool selection. Users can optionally add git-untracked local routing rules in `~/.omo/capability-routing.json` and inspect discovery via `agy-omo capabilities [status|route --prompt "..."]`.
