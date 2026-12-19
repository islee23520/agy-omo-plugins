---
name: agy-dag
description: "Drives dependency-ordered child work through Antigravity's native `run_workflow` tool: parallel/staged/diamond DAGs with `DagCache` fingerprint resume/retry, category-routed subagents, a saved workflow library, and `schedule` integration. Use when the user asks for mass-ulw, agy-dag, a DAG of tasks, staged fan-out where downstream tasks depend on upstream results, saving/re-running a DAG, or scheduling a recurring graph."
---

# agy-dag (Native Antigravity `run_workflow` DAG)

> **Attached Native Substrate (Always Run On Top Of)**: Antigravity's native **`run_workflow`** (`~/.gemini/antigravity-cli/builtin/skills/run-workflow/SKILL.md`) + **`schedule` / `/automation`** (`~/.gemini/antigravity-cli/builtin/skills/automation/SKILL.md`).

Use this skill when the user asks for `mass-ulw`, `agy-dag`, a task DAG, staged fan-out, or any multi-agent job with real dependencies (task C needs A and B finished first). It enhances Antigravity's native `/run-workflow` (`run_workflow` tool) with `DagCache` SHA-256 fingerprint resume and OmO category routing. For broad independent parallel slices with peer handoffs, prefer native `swarm` (`teammode`); for multi-milestone repo-scale projects, use native `teamwork` (`invoke_subagent(TypeName="teamwork")`).

Read the built-in `run-workflow` skill (`~/.gemini/antigravity-cli/builtin/skills/run-workflow/SKILL.md`) before writing your first workflow script if its primitives are not in context.

## 1. Automatic execution (default)

For a dependency graph, write a JSON file with a unique `key` and `nodes`, then run `agy-omo dag run --file graph.json` once. If already executing the coordinator's provided `ScriptPath`, use `run_workflow` directly, **never start another coordinator**. The CLI uses `hc exec` when `hc` is on PATH, otherwise local `agy` with native workflow agents. Do not require `hc`, Codex or Claude as prerequisites. An installed but failing `hc` is an error: inspect the journal, never repeat side effects automatically.

```json
{"key":"audit","nodes":[
  {"id":"api","category":"explore","prompt":"Read only. Identify API changes."},
  {"id":"ui","category":"explore","prompt":"Read only. Identify affected consumers."},
  {"id":"review","category":"architect","dependsOn":["api","ui"],"prompt":"Review the upstream results for incompatibilities. Do not edit."}
]}
```

The runner validates the whole graph, executes independent nodes with native `parallel`, feeds actual results into downstream prompts, and returns the journal and conversation IDs. Inspect with `agy-omo dag status --key audit`. Use `workspace: "branch"` for concurrent writers and return patches; `inherit` is for read-only or disjoint work. The CLI loads the configured orchestrator and category tiers; effective routes supersede the illustrative model table below.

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

## 2. Caching, Retry & Amend via `DagCache`

Import `DagCache` from `~/.gemini/config/plugins/omo-native/scripts/dag_store.py` inside your `run_workflow` Python script so completed nodes are cached under `<cwd>/.omo/dags/runs/<key>.json` by SHA-256 fingerprint:

- **Idempotent resume / `amend`**: Changing one node's prompt or its upstream dependency output automatically changes its `DagCache.fingerprint(...)` (and transitive dependents), while unchanged completed nodes return cached results immediately without re-running an agent.
- **`retry` failed nodes**: Run `agy-omo dag invalidate --key <key> --failed-only` (or `--nodes id1,id2`), then re-run `run_workflow`.
- **Save & re-run named DAGs**: Save scripts to `<cwd>/.omo/dags/library/` with `agy-omo dag save`, list with `list`, load with `show`, and schedule recurring runs with `agy`'s native `schedule` tool (`/schedule` for in-conversation cron) or `/automation` (persistent background cron sidecar).

```sh
agy-omo dag save --name nightly-audit --script .omo/dags/nightly.py --description "Audit and verify repo"
agy-omo dag list
agy-omo dag invalidate --key docs-refresh --failed-only
```

## 3. Diamond DAG Pattern in `run_workflow`

```python
import asyncio, os, sys
sys.path.insert(0, os.path.expanduser("~/.gemini/config/plugins/omo-native/scripts"))
from dag_store import DagCache

cache = DagCache(key="feature-x-phase1", cwd=WORKSPACES[0] if WORKSPACES else os.getcwd(), name="Feature X")

async def cached_node(node_id, prompt, type_name, model="inherit", deps=None, workspace="inherit", schema=None, wave=None):
    fp = DagCache.fingerprint(prompt, type_name=type_name, model=model, deps=deps)
    hit, cached = cache.get(node_id, fp)
    if hit:
        log(f"[cache hit] {node_id}")
        return cached
    cache.mark_running(node_id, route=type_name, model=model, wave=wave)
    try:
        res = await agent(
            prompt,
            schema=schema or {"type": "string"},
            role=node_id,
            type_name=type_name,
            model=model,
            workspace=workspace,
        )
        cache.set(node_id, fp, res, status="completed", route=type_name, model=model, wave=wave)
        return res
    except Exception as exc:
        cache.set(node_id, fp, None, status="failed", error=str(exc), route=type_name, model=model, wave=wave)
        raise

phase("Discover (parallel)")
api_map, ui_map = await asyncio.gather(
    cached_node("api-map", "Map API routes in src/api/. Read-only.", "explore", model="flash_lite"),
    cached_node("ui-map", "Map UI callers in src/ui/. Read-only.", "explore", model="flash_lite"),
)

phase("Design & Implement")
plan = await cached_node("design", f"Propose minimal interface.\nAPI: {api_map}\nUI: {ui_map}", "architect", model="pro", deps=[api_map, ui_map])
impl = await cached_node("implement", f"Implement plan in src/:\n{plan}", "deep-worker", model="inherit", deps=[plan], workspace="branch")

phase("Verify")
qa = await cached_node("qa", f"Run real-surface QA for:\n{impl}", "qa-executor", model="inherit", deps=[impl])
print(qa)
```

> **Windows note**: `os.path.expanduser("~")` works on macOS, Linux, and Windows alike.
> **Cross-harness DAGs**: Replace `type_name` with `"codex-worker"`, `"codex-reviewer"`, or `"claude-worker"` (or call `call_tool("omo-native_agents_run", ...)` directly) to mix Codex, Claude Code, and Antigravity nodes inside one `DagCache`-backed `run_workflow` graph.

## 4. Done Means Checked

- **Size the graph to the request**: Scout inline first; small is the default. One `run_workflow` run covers one phase or checkpoint.
- **Parallel writers must isolate**: Whenever two concurrent nodes can edit files, pass `workspace="branch"` (or `"share"`) and integrate their verified work explicitly.
- **Verify on the real surface**: Confirm the final deliverable yourself (tests, build, CLI/HTTP/browser check) before reporting done.
- **Ask owner decisions upfront**: Use `ask_question` before starting a run that requires irreversible, destructive, or spend approval — never inside a `run_workflow` script.
