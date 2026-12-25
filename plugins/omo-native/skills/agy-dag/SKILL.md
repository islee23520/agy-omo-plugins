---
name: agy-dag
description: "Swarm x Dynamic Workflow superset for Antigravity: drives dependency-ordered waves (`run_workflow`), hybrid nodes (`agent`, `hc_lane`, `swarm_group`), live peer board/fork/verifier journaling (`orchestration.json`), `DagCache` SHA-256 fingerprint resume/retry, budget caps, saved workflow library, and `schedule` integration."
---

# agy-dag (Swarm × Dynamic Workflow Superset)

> **Attached Native Substrate (Always Run On Top Of)**: Antigravity's native **`run_workflow`** (`~/.gemini/antigravity-cli/builtin/skills/run-workflow/SKILL.md`) + native **`swarm`** (`~/.gemini/antigravity-cli/builtin/skills/native_swarm_coordination/SKILL.md`) + **`schedule` / `/automation`**.

`agy-dag` unifies **Antigravity `swarm`** (dynamic peer board, `#channel`/`@mention`, `@verifier`, runtime `add`/`fork`/`kill`) and **OmO `run_workflow` DAGs** (`dependsOn` topological waves, `DagCache` SHA-256 fingerprint resume/retry, `budget` token/wall-clock caps, `.omo/dags/library`, and `hc` Codex/Claude cross-harness routing) into a single backward-compatible superset runtime and schema (`schemaVersion: 1`, mirrored atomically to `$TMPDIR/omo-native-surface/<sha256(convId)[:24]>/orchestration.json`).

Read the built-in `run-workflow` skill before writing custom workflow scripts if its primitives are not in context.

## 1. Automatic Execution & Hybrid Modes (Default)

Write a JSON graph spec with a unique `key`, optional `kind` (`"dag" | "swarm" | "hybrid"`), optional `budget` (`{"max_tokens": ..., "max_seconds": ...}`), and `nodes`, then run `agy-omo dag run --file graph.json` once. Each node supports `mode`:
- `"agent"` *(default)*: native `run_workflow` subagent with `workspace: "inherit" | "branch" | "share"`.
- `"hc_lane"`: interactive `hc` Codex/Claude cross-harness worker/reviewer via `omo-native_agents.run`.
- `"swarm_group"`: coordinated swarm slice with `#channel`, optional `members` (`1..16`), and optional `verifier: true` (`@verifier` peer gate).

If already executing the coordinator's provided `ScriptPath`, call `run_workflow` directly — **never start another coordinator**.

```json
{
  "key": "hybrid-audit",
  "kind": "hybrid",
  "budget": {"max_seconds": 480},
  "nodes": [
    {"id": "api", "category": "explore", "mode": "agent", "prompt": "Read only. Identify API changes."},
    {"id": "ui", "category": "visual-engineering", "mode": "swarm_group", "channel": "#ui", "members": 2, "verifier": true, "prompt": "Audit UI consumers."},
    {"id": "gate", "category": "gate-reviewer", "mode": "hc_lane", "dependsOn": ["api", "ui"], "prompt": "Independent cross-model compatibility audit."}
  ]
}
```

Inspect live state anytime with `agy-omo dag status --key hybrid-audit`, post board events with `agy-omo dag board --key hybrid-audit --sender coordinator --channel #ui --text "..."`, or dynamically fork a node with `agy-omo dag fork --key hybrid-audit --source ui --id ui-mobile`.

### Active-Model Optimization & Disabled-Harness Rule (Mandatory)

- **Optimize every DAG / Swarm around the user's currently active model** (`AGY_MODEL` / `~/.gemini/antigravity-cli/settings.json["model"]`) and the host's live usable harnesses (`[omo-native dispatch]`).
- **NEVER spawn or wait for a disabled or uninstalled harness** (e.g., `claude-reviewer` / `claude-worker` / `claude-architect` when `claude` is in `cross_harness.disabled_harnesses` or absent). `dag_run.py` and `PreToolUse` (`SwarmHarnessGuard` / `SubagentHarnessGuard`) automatically reroute/block disabled targets to the optimal active reviewer (`codex-reviewer` via `omo-native_agents` when Codex is usable, or native `omo-native-gate-reviewer` / swarm `@verifier` on the optimal active Gemini model).

### Category reference for hand-written workflows

Keep the configured native orchestrator. Use the session's effective dispatch for actual model selection. Cross-harness wrappers are for configured external routes with `hc`; without it, prefer the native specialist and respect provider restrictions.

| OmO Category | Primary Native `agy` Subagent (`tier` / CLI model) | Auxiliary Cross-Harness (`codex ↔ claude`) | When to use & `workspace` |
|---|---|---|---|
| `explore` / `librarian` | `"explore"` (`flash_lite` / `hydrogen-low`) / `"librarian"` (`flash` / `hydrogen-medium`) | `codex-quick` / `claude-quick` | Fast read-only codebase/docs search (`workspace="inherit"`) |
| `quick` / `writing` | `"quick"` (`flash` / `hydrogen-medium`) / `"writing"` (`flash` / `hydrogen-high`) | `claude-quick` / `claude-worker` | Small focused edits, configs, docs (`workspace="branch"` if concurrent) |
| `deep-low` / `unspecified-low` | `"deep-low"` / `"unspecified-low"` (`inherit` -> `neon-medium`) | `codex-worker` (`sol`) / `claude-worker` (`sonnet`) | Balanced scoped implementation & bugfixes (`workspace="branch"` for parallel writers) |
| `deep-high` / `ultrabrain` | `"deep-high"` / `"ultrabrain"` (`pro` / **`carbon-high`** — Fable/Astra tier) | `codex-worker` (`astra`) / `claude-worker` (`opus`) | Complex multi-file logic & hard debugging (`workspace="branch"`) |
| `visual-engineering` / `artistry` | `"visual-engineering"` / `"artistry"` (`pro` / **`carbon-high`**) | `claude-worker` (`opus`) / `codex-sol` | High-craft UI/frontend & creative design (`workspace="branch"`) |
| `unspecified-high` | `"unspecified-high"` (`pro` / **`carbon-medium`**) | `claude-opus` / `codex-sol` | High-effort uncategorized work (`workspace="branch"`) |
| `architect` / `plan-consultant` | `"architect"` / `"plan-consultant"` (`pro` / **`carbon-high`**) | `claude-architect` (`opus/plan`) / `codex-astra` | Read-only architecture & pre-planning design (`workspace="inherit"`) |
| `qa` / `multimodal-looker` | `"omo-native-qa-executor"` / `"qa-executor"` (`flash` / `hydrogen-high`), `"multimodal-looker"` (`flash` / `neon-medium`) | — | Real-surface manual QA & isolated media analysis (`workspace="inherit"`) |
| `gate-reviewer` / `plan-reviewer` | `"omo-native-gate-reviewer"` / `"plan-reviewer"` (`pro` / **`carbon-high`**) | `"codex-reviewer"` / `"claude-reviewer"` | Independent frontier audit (`APPROVE` / `REJECT`, `workspace="inherit"`) |

## 2. Caching, Dynamic Forking, Board Events & Library (`DagCache`)

Import `DagCache` from `~/.gemini/config/plugins/omo-native/scripts/dag_store.py`:
- **SHA-256 fingerprint resume (`cached: true`)**: Changing one node's prompt/mode/deps invalidates only that node and its transitive dependents; unchanged completed nodes return cached results immediately and record `cached: true`.
- **Dynamic runtime mutations**: Call `cache.add_dynamic_node(...)`, `cache.fork_node(source_id, new_id)`, `cache.append_board_event(...)`, `cache.set_phase(...)`, or `cache.update_budget(...)` mid-run — all mirrored atomically to `orchestration.json` alongside live native `swarm` / `post_message` events.
- **Retry & saved library**:

```sh
agy-omo dag save --name nightly-audit --script .omo/dags/nightly.py --description "Audit and verify repo"
agy-omo dag list
agy-omo dag invalidate --key docs-refresh --failed-only
agy-omo dag board --key hybrid-audit --sender verifier --channel #verify --kind verifier --text "API contract verified"
agy-omo dag fork --key hybrid-audit --source ui --id ui-mobile --channel #mobile
```

## 3. Diamond & Hybrid Pattern in `run_workflow`

```python
import asyncio, os, sys
sys.path.insert(0, os.path.expanduser("~/.gemini/config/plugins/omo-native/scripts"))
from dag_store import DagCache

cache = DagCache(key="feature-x", cwd=WORKSPACES[0] if WORKSPACES else os.getcwd(), name="Feature X", kind="hybrid", budget={"max_seconds": 480})

async def cached_node(node_id, prompt, type_name, model="inherit", deps=None, workspace="inherit", mode="agent", channel="", wave=None):
    fp = DagCache.fingerprint(prompt, type_name=type_name, model=model, deps=[deps or [], mode, channel])
    hit, cached = cache.get(node_id, fp)
    if hit:
        cache.mark_cached(node_id)
        return cached
    cache.mark_running(node_id, route=type_name, model=model, wave=wave, deps=deps, mode=mode, channel=channel)
    try:
        res = await agent(prompt, schema={"type": "string"}, role=node_id, type_name=type_name, model=model, workspace=workspace)
        cache.set(node_id, fp, res, status="completed", route=type_name, model=model, wave=wave, mode=mode, cached=False, channel=channel)
        return res
    except Exception as exc:
        cache.set(node_id, fp, None, status="failed", error=str(exc), route=type_name, model=model, wave=wave, mode=mode, channel=channel)
        raise
```

## 4. Done Means Checked

- **Size the graph to the request**: Scout inline first; small is the default.
- **Parallel writers must isolate**: Pass `workspace="branch"` (or `"share"`) for concurrent writers and integrate verified work explicitly.
- **Verify on the real surface**: Confirm modified files, tests, and live behavior before claiming done.
- **Ask owner decisions upfront**: Use `ask_question` before irreversible/spend actions — never inside a `run_workflow` script.
