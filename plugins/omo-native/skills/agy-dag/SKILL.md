---
name: agy-dag
description: "Drives dependency-ordered child work through Antigravity's native `run_workflow` tool: parallel/staged/diamond DAGs with `DagCache` fingerprint resume/retry, category-routed subagents, a saved workflow library, and `schedule` integration. Use when the user asks for mass-ulw, agy-dag, a DAG of tasks, staged fan-out where downstream tasks depend on upstream results, saving/re-running a DAG, or scheduling a recurring graph."
---

# agy-dag (Native Antigravity `run_workflow` DAG)

Use this skill when the user asks for `mass-ulw`, `agy-dag`, a task DAG, staged fan-out, or any multi-agent job with real dependencies (task C needs A and B finished first). For fully independent workers with no ordering, plain parallel `invoke_subagent` calls are simpler.

Read the built-in `run-workflow` skill (`~/.gemini/antigravity-cli/builtin/skills/run-workflow/SKILL.md`) before writing your first workflow script if its primitives are not in context.

## 1. Category → `omo-native` Agent Routing Table (Codex + Claude First)

Route every DAG node to Codex or Claude (`fallback="cross"`), keeping Antigravity as the DAG Orchestrator. Inside `run_workflow`, you can either spawn an `omo-native` cross-harness subagent via `agent(...)` or call `omo-native_agents` `run` directly via `call_tool`:

| OmO Category | Primary Subagent / `omo-native_agents` Route | Cross-Fallback (`codex ↔ claude`) | When to use & `workspace` |
|---|---|---|---|
| `explore` / `librarian` | `"explore"` / `"librarian"` (`flash_lite`/`flash`) or `codex-quick` | `claude-quick` (`haiku`) | Fast read-only codebase/docs search (`workspace="inherit"`) |
| `quick` | `"codex-worker"` (`category="quick"`, `luna/low`) | `claude-quick` (`haiku`) | Small single-file edits, config updates (`workspace="branch"` if concurrent) |
| `unspecified-low` / `writing` | `"claude-worker"` (`category="unspecified-low"`, `sonnet`) | `codex-sol` (`medium`/`low`) | General scoped edits, docs (`workspace="branch"` if concurrent) |
| `deep-low` | `"codex-worker"` (`category="deep-low"`, `sol/medium`) | `claude-worker` (`sonnet`) | Scoped implementation & bugfixes (`workspace="branch"` for parallel writers) |
| `deep-high` / `ultrabrain` | `"codex-worker"` (`category="deep-high"`/`"ultrabrain"`, `astra`) | `claude-worker` (`opus`) | Complex multi-file logic & hard debugging (`workspace="branch"`) |
| `unspecified-high` / `visual-engineering` / `artistry` | `"claude-worker"` (`category="unspecified-high"`/`"visual-engineering"`, `opus`) | `codex-sol` (`high`/`medium`) | UI/frontend & broad multi-file tasks (`workspace="branch"`) |
| `architect` / `plan-consultant` | `"claude-architect"` (`category="architect"`, `opus/plan`) | `codex-astra` (`high`, read-only) | Read-only architecture & pre-planning design (`workspace="inherit"`) |
| `qa` | `"qa-executor"` (`flash`) | — | Real-surface manual QA & MCP browser/desktop probes (`workspace="inherit"`) |
| `gate-reviewer` / `plan-reviewer` | `"codex-reviewer"` (`astra/high`, read-only) | `"claude-reviewer"` (`opus/plan`) | Independent cross-model final audit (`APPROVE` / `REJECT`, `workspace="inherit"`) |

## 2. Caching, Retry & Amend via `DagCache`

Import `DagCache` from `~/.gemini/config/plugins/omo-native/scripts/dag_store.py` inside your `run_workflow` Python script so completed nodes are cached under `<cwd>/.omo/dags/runs/<key>.json` by SHA-256 fingerprint:

- **Idempotent resume / `amend`**: Changing one node's prompt or its upstream dependency output automatically changes its `DagCache.fingerprint(...)` (and transitive dependents), while unchanged completed nodes return cached results immediately without re-running an agent.
- **`retry` failed nodes**: Run `dag_store.py invalidate --key <key> --failed-only` (or `--nodes id1,id2`), then re-run `run_workflow`.
- **Save & re-run named DAGs**: Save scripts to `<cwd>/.omo/dags/library/` with `dag_store.py save`, list with `list`, load with `show`, and schedule recurring runs with `agy`'s native `schedule` tool (`CronExpression`).

```sh
python3 -I ~/.gemini/config/plugins/omo-native/scripts/dag_store.py save --name nightly-audit --script .omo/dags/nightly.py --description "Audit and verify repo"
python3 -I ~/.gemini/config/plugins/omo-native/scripts/dag_store.py list
python3 -I ~/.gemini/config/plugins/omo-native/scripts/dag_store.py invalidate --key docs-refresh --failed-only
```

## 3. Diamond DAG Pattern in `run_workflow`

```python
import asyncio, os, sys
sys.path.insert(0, os.path.expanduser("~/.gemini/config/plugins/omo-native/scripts"))
from dag_store import DagCache

cache = DagCache(key="feature-x-phase1", cwd=WORKSPACES[0] if WORKSPACES else os.getcwd(), name="Feature X")

async def cached_node(node_id, prompt, type_name, model="inherit", deps=None, workspace="inherit", schema=None):
    fp = DagCache.fingerprint(prompt, type_name=type_name, model=model, deps=deps)
    hit, cached = cache.get(node_id, fp)
    if hit:
        log(f"[cache hit] {node_id}")
        return cached
    try:
        res = await agent(
            prompt,
            schema=schema or {"type": "string"},
            role=node_id,
            type_name=type_name,
            model=model,
            workspace=workspace,
        )
        cache.set(node_id, fp, res, status="completed")
        return res
    except Exception as exc:
        cache.set(node_id, fp, None, status="failed", error=str(exc))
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
qa = await cached_node("qa", f"Run real-surface QA for:\n{impl}", "qa-executor", model="flash", deps=[impl])
print(qa)
```

> **Windows note**: `os.path.expanduser("~")` works on macOS, Linux, and Windows alike.
> **Cross-harness DAGs**: Replace `type_name` with `"codex-worker"`, `"codex-reviewer"`, or `"claude-worker"` (or call `call_tool("omo-native_agents_run", ...)` directly) to mix Codex, Claude Code, and Antigravity nodes inside one `DagCache`-backed `run_workflow` graph.

## 4. Done Means Checked

- **Size the graph to the request**: Scout inline first; small is the default. One `run_workflow` run covers one phase or checkpoint.
- **Parallel writers must isolate**: Whenever two concurrent nodes can edit files, pass `workspace="branch"` (or `"share"`) and integrate their verified work explicitly.
- **Verify on the real surface**: Confirm the final deliverable yourself (tests, build, CLI/HTTP/browser check) before reporting done.
- **Ask owner decisions upfront**: Use `ask_question` before starting a run that requires irreversible, destructive, or spend approval — never inside a `run_workflow` script.
