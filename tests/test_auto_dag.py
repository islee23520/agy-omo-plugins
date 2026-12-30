from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "plugins" / "omo-native" / "scripts" / "agy_omo.py"


def cli(tmp: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-IB", str(CLI), "dag", *args], cwd=tmp,
                          capture_output=True, text=True, timeout=15,
                          env=dict(os.environ, HOME=str(tmp), USERPROFILE=str(tmp)))


def test_isolated_cli_roundtrip(tmp_path: Path) -> None:
    task = tmp_path / "sample.py"
    task.write_text("print(1)", encoding="utf8")
    saved = cli(tmp_path, "save", "--name", "audit", "--script", str(task))
    assert saved.returncode == 0, saved.stderr
    assert json.loads(cli(tmp_path, "list").stdout)["dags"][0]["name"] == "audit"
    assert json.loads(cli(tmp_path, "show", "--name", "audit").stdout)["script"] == "print(1)"
    args = ("--key", "job", "--id", "a", "--fingerprint", "abc")
    assert cli(tmp_path, "node-set", *args, "--status", "completed", "--result-json", "42").returncode == 0
    assert json.loads(cli(tmp_path, "node-check", *args).stdout)["result"] == 42
    assert json.loads(cli(tmp_path, "invalidate", "--key", "job", "--nodes", "a").stdout)["removed"] == ["a"]


@pytest.mark.parametrize("deps,error", [(["missing"], "unknown"), (["b"], "cycle")])
def test_bad_graph_never_starts(tmp_path: Path, deps: list[str], error: str) -> None:
    spec = {"key": "bad", "nodes": [
        {"id": "a", "prompt": "read", "dependsOn": deps},
        {"id": "b", "prompt": "join", "dependsOn": ["a"]},
    ]}
    (tmp_path / "g.json").write_text(json.dumps(spec), encoding="utf8")
    r = cli(tmp_path, "run", "--file", "g.json")
    assert r.returncode != 0 and error in r.stderr.lower()
    assert not (tmp_path / ".omo/dags/runs/bad.json").exists()


def test_transport_selects_hc_when_available(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import dag_run

    monkeypatch.delenv("OMO_DISABLE_HC_LANES", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    command = ["agy", "--no-server"]
    assert dag_run.transport(command, tmp_path, 60) == command
    exe = tmp_path / ("hc.exe" if os.name == "nt" else "hc")
    exe.touch(mode=0o755)
    wrapped = dag_run.transport(command, tmp_path, 60)
    assert wrapped[:2] == [str(exe), "exec"] and wrapped[-2:] == command
    monkeypatch.setenv("OMO_DISABLE_HC_LANES", "1")
    assert dag_run.transport(command, tmp_path, 60) == command


@pytest.mark.parametrize("exit_code", [1, 0])
def test_hc_failure_or_missing_receipt_never_replays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exit_code: int
) -> None:
    import agent_routing
    import dag_run
    import harness_probe
    from dag_store import DagStoreError

    monkeypatch.delenv("OMO_DISABLE_HC_LANES", raising=False)
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(tmp_path / "agy.jsonc"))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "omo.jsonc"))
    (tmp_path / "agy.jsonc").write_text('{"routing_strategy":"agy-native-first"}', encoding="utf8")
    (tmp_path / "input.json").write_text('{"key":"once","nodes":[{"id":"a","prompt":"task"}]}', encoding="utf8")
    monkeypatch.setattr(harness_probe, "find_binary", lambda name: name)
    monkeypatch.setattr(agent_routing, "find_binary", lambda name: name)
    monkeypatch.setattr(agent_routing, "probe_harnesses", lambda **kw: {"agy": {"installed": True, "usable": True}})
    monkeypatch.setattr(dag_run.shutil, "which", lambda name: name)
    calls = []

    def failed(cmd, **kwargs):
        calls.append(cmd[:2])
        return subprocess.CompletedProcess(cmd, exit_code, '{"status":"SUCCESS"}', "")

    monkeypatch.setattr(dag_run.subprocess, "run", failed)
    with pytest.raises(DagStoreError, match="workflow failed"):
        dag_run.launch("input.json", str(tmp_path), 60)
    assert calls == [["hc", "exec"]]
    assert not list(tmp_path.glob("agy-graph-*"))
    assert not list((tmp_path / ".omo/dags/runs").glob("*.lock"))


def test_real_wave_handoff_cache_and_failure(tmp_path: Path) -> None:
    from dag_run import Node, execute, waves
    from dag_store import DagCache

    tasks: list[Node] = [{"id": k, "category": "quick", "tier": "flash", "agent": "quick", "prompt": k,
              "dependsOn": ["a", "b"] if k == "join" else []} for k in ("join", "a", "b")]
    cache = DagCache("test", cwd=tmp_path)
    seen = []

    async def child(prompt: str, **kwargs: str) -> str:
        seen.append(prompt)
        await asyncio.sleep(0)
        if "fail" in prompt:
            raise RuntimeError("failed task")
        if "join" in prompt:
            assert "first-result" in prompt and "second-result" in prompt
            return "combined"
        return "first-result" if prompt == "a" else "second-result"

    async def parallel(nodes, fn):
        return list(await asyncio.gather(*(fn(node) for node in nodes)))

    def run() -> None:
        asyncio.run(execute(waves(tasks), cache, child, parallel))

    run()
    assert cache.summary()["nodes"]["join"]["result"] == "combined"
    run()
    assert len(seen) == 3
    tasks[1]["prompt"] = "fail"
    with pytest.raises(RuntimeError, match="failed task"):
        run()
    assert len(seen) == 4
    assert cache.summary()["nodes"]["join"]["status"] == "skipped"


def test_superset_hybrid_modes_mirror_cache_board_fork_and_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    from dag_run import Node, execute, waves
    from dag_store import DagCache, DagStoreError

    surf = tmp_path / "surface"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    cid = "conv-superset-1"
    tasks: list[Node] = [
        {"id": "api", "category": "explore", "mode": "agent", "tier": "flash", "agent": "explore", "prompt": "map api"},
        {"id": "ui", "category": "visual-engineering", "mode": "swarm", "channel": "#ui", "members": 2, "verifier": True, "tier": "pro", "agent": "visual-engineering", "prompt": "audit ui"},
        {"id": "gate", "category": "gate-reviewer", "mode": "hc_lane", "deps": ["api", "ui"], "tier": "pro", "agent": "codex-reviewer", "prompt": "verify all", "verifier_for": ["api", "ui"]},
    ]
    graph = waves(tasks)
    assert len(graph) == 2
    assert graph[0][1]["mode"] == "swarm_group"

    cache = DagCache("superset-job", cwd=str(tmp_path), conv_id=cid, budget={"max_tokens": 5000, "max_seconds": 120})
    calls: list[str] = []

    async def child(prompt: str, **kwargs: str) -> str:
        role = str(kwargs.get("role") or "")
        calls.append(role)
        await asyncio.sleep(0)
        return f"ok:{role}"

    async def parallel(nodes, fn):
        return list(await asyncio.gather(*(fn(node) for node in nodes)))

    asyncio.run(execute(graph, cache, child, parallel))
    summary = cache.summary()
    assert summary["schemaVersion"] == 1
    assert summary["kind"] == "hybrid"
    assert summary["status"] == "completed"
    assert summary["phase"] == "Completed"
    assert summary["nodes"]["ui"]["mode"] == "swarm_group"
    assert summary["nodes"]["ui"]["channel"] == "#ui"
    assert summary["nodes"]["gate"]["mode"] == "hc_lane"
    assert summary["nodes"]["gate"]["cached"] is False
    assert any(ev["sender"] == "ui" and ev["channel"] == "#ui" for ev in summary["board_tail"])

    mirror = surf / hashlib.sha256(cid.encode("utf-8")).hexdigest()[:24] / "orchestration.json"
    assert mirror.is_file()
    mirrored = json.loads(mirror.read_text(encoding="utf-8"))
    assert mirrored["key"] == "superset-job" and mirrored["kind"] == "hybrid" and mirrored["counts"]["completed"] == 3

    # Second run hits DagCache and marks cached=True on nodes
    asyncio.run(execute(graph, cache, child, parallel))
    assert len(calls) == 3
    assert cache.summary()["nodes"]["api"]["cached"] is True

    # Dynamic fork & board via CLI + cap at 30 board_tail entries
    forked = cli(tmp_path, "fork", "--key", "superset-job", "--source", "ui", "--id", "ui-mobile", "--channel", "#mobile")
    assert forked.returncode == 0, forked.stderr
    fork_doc = json.loads(forked.stdout)
    assert fork_doc["entry"]["fork_of"] == "ui" and fork_doc["entry"]["dynamic"] is True and fork_doc["entry"]["channel"] == "#mobile"

    board_res = cli(tmp_path, "board", "--key", "superset-job", "--sender", "verifier", "--channel", "#verify", "--kind", "verifier", "--text", "all checks green")
    assert board_res.returncode == 0, board_res.stderr
    for idx in range(35):
        cache.append_board_event("worker", f"msg-{idx} " + ("x" * 320))
    tail = cache.summary()["board_tail"]
    assert len(tail) == 30 and len(tail[-1]["text"]) <= 280

    # Budget gate blocks wave execution cleanly
    budget_cache = DagCache("budget-job", cwd=str(tmp_path), conv_id=cid, budget={"max_tokens": 100})
    budget_cache.update_budget(tokens_delta=250)
    with pytest.raises(DagStoreError, match="budget exceeded"):
        asyncio.run(execute(waves([{"id": "step1", "category": "quick", "tier": "flash", "agent": "quick", "prompt": "work"}]), budget_cache, child, parallel))
    assert budget_cache.summary()["nodes"]["step1"]["status"] == "skipped"


def test_hook_post_tool_projects_native_swarm_into_orchestration_mirror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    import hook_post_tool
    import hook_state

    surf = tmp_path / "surface"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    cid = "conv-live-swarm-1"

    def _post(tool_name: str, args: dict[str, object]) -> None:
        raw = json.dumps({"conversationId": cid, "cwd": str(tmp_path), "toolCall": {"name": tool_name, "args": args}})
        assert hook_post_tool.handle_post_tool(raw) == {}

    _post("swarm", {"action": "title", "title": "Feature Swarm"})
    _post("swarm", {"action": "add", "name": "worker", "n": 2, "model": "Gemini Neon (High)"})
    _post("swarm", {"action": "add", "name": "verifier", "fork": "worker-1", "model": "Gemini Carbon (High)"})
    _post("post_message", {"channel": "#review", "message": "@verifier please check worker-1 diff"})
    _post("swarm", {"action": "kill", "name": "worker-1"})

    mirror = surf / hashlib.sha256(cid.encode("utf-8")).hexdigest()[:24] / "orchestration.json"
    assert mirror.is_file()
    doc = json.loads(mirror.read_text(encoding="utf-8"))
    assert doc["schemaVersion"] == 1 and doc["kind"] == "swarm" and doc["name"] == "Feature Swarm"
    assert doc["nodes"]["worker-1"]["status"] == "completed"
    assert doc["nodes"]["worker-2"]["status"] == "running"
    assert doc["nodes"]["verifier"]["fork_of"] == "worker-1"
    assert "worker-1" in doc["nodes"]["verifier"]["verifier_for"]
    assert any(e["kind"] == "mention" and e["channel"] == "#review" for e in doc["board_tail"])


def test_superset_gate_regressions_hooks_legacy_fp_budget_merge_and_abi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib
    import dag_orchestration as orch
    import hook_post_tool
    import hook_state
    from dag_run import Node, execute, waves
    from dag_store import DagCache, DagStoreError

    # 1. hooks.json registers swarm & post_message in PostToolUse
    hooks_cfg = json.loads((ROOT / "plugins" / "omo-native" / "hooks.json").read_text(encoding="utf-8"))
    post_matcher = hooks_cfg["omo-native-post-tool"]["PostToolUse"][0]["matcher"]
    assert "swarm" in post_matcher and "post_message" in post_matcher

    # 2. Parent -> child ownership & budget persist across reload and mirror to child conv_id
    surf = tmp_path / "surface"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    parent = DagCache("shared-key", cwd=str(tmp_path))
    assert parent.summary()["counts"]["other"] == 0
    child_cid = "conv-child-owned"
    child_cache = DagCache("shared-key", cwd=str(tmp_path), conv_id=child_cid, budget={"max_tokens": 500})
    child_cache.set_phase("Wave 1/1")
    mirror = surf / hashlib.sha256(child_cid.encode("utf-8")).hexdigest()[:24] / "orchestration.json"
    assert mirror.is_file()
    mdoc = json.loads(mirror.read_text(encoding="utf-8"))
    assert mdoc["conv_id"] == child_cid and mdoc["budget"]["max_tokens"] == 500

    # 3. Legacy default node fingerprint is preserved (no replay of legacy completed entry)
    leg_node: Node = {"id": "n1", "category": "quick", "tier": "flash", "agent": "quick", "prompt": "legacy-task"}
    leg_fp = DagCache.fingerprint("legacy-task", "quick", "flash", [[], "inherit", None, "quick"])
    leg_cache = DagCache("legacy-fp", cwd=str(tmp_path), conv_id=child_cid)
    leg_cache.set("n1", leg_fp, "cached-val")
    ran: list[str] = []

    async def _agent(prompt: str, **kw: str) -> str:
        ran.append(prompt)
        return "fresh"

    async def _par(nodes, fn):
        return list(await asyncio.gather(*(fn(n) for n in nodes)))

    asyncio.run(execute(waves([leg_node]), leg_cache, _agent, _par))
    assert ran == [] and leg_cache.summary()["nodes"]["n1"]["cached"] is True

    # 4. Concurrent live swarm events survive DagCache._save(); standalone run_workflow stays dag/completed
    def _post(cid: str, tool_name: str, args: dict[str, object]) -> None:
        raw = json.dumps({"conversationId": cid, "cwd": str(tmp_path), "toolCall": {"name": tool_name, "args": args}})
        assert hook_post_tool.handle_post_tool(raw) == {}

    _post(child_cid, "post_message", {"text": "native text field message", "channel": "#ops"})
    _post(child_cid, "swarm", {"action": "add", "name": "shard", "tasks": ["t1", "t2", "t3"]})
    leg_cache.set_phase("Still Running")
    merged = json.loads(mirror.read_text(encoding="utf-8"))
    assert "shard-3" in merged["nodes"] and any(e["text"] == "native text field message" for e in merged["board_tail"])
    _post(child_cid, "swarm", {"action": "kill", "name": "shard"})
    killed = json.loads(mirror.read_text(encoding="utf-8"))
    assert killed["nodes"]["shard-1"]["status"] == "completed" and killed["nodes"]["shard-3"]["status"] == "completed"

    wf_cid = "conv-standalone-wf"
    _post(wf_cid, "run_workflow", {"Description": "Pure Audit"})
    wf_doc = json.loads((surf / hashlib.sha256(wf_cid.encode("utf-8")).hexdigest()[:24] / "orchestration.json").read_text(encoding="utf-8"))
    assert wf_doc["kind"] == "dag" and wf_doc["status"] == "completed"

    # 5. Self-fork / duplicate fork rejected; budget-aborted graph status is failed (not completed)
    with pytest.raises(orch.OrchestrationError):
        leg_cache.fork_node("n1", "n1")
    leg_cache.fork_node("n1", "n1-fork")
    with pytest.raises(orch.OrchestrationError):
        leg_cache.fork_node("n1", "n1-fork")

    class _TokChild:
        tokens_used = 999

        def __await__(self):
            async def _coro() -> str:
                return "done"
            return _coro().__await__()

    b_cache = DagCache("post-budget", cwd=str(tmp_path), conv_id=child_cid, budget={"max_tokens": 100})
    with pytest.raises(DagStoreError, match="budget exceeded"):
        asyncio.run(execute(waves([{"id": "w1", "category": "quick", "tier": "flash", "agent": "quick", "prompt": "p"}]), b_cache, lambda *_a, **_kw: _TokChild(), _par, tokens_fn=lambda _c: {"total_tokens": 999}))
    assert b_cache.summary()["status"] == "failed" and b_cache.summary()["budget"]["tokens_used"] == 999

    # 6. Retrying after raising budget clears budget_exceeded -> status="completed"; read-only status does not steal conv_id
    b_cache.update_budget(max_tokens=2000)
    asyncio.run(execute(waves([{"id": "w1", "category": "quick", "tier": "flash", "agent": "quick", "prompt": "p"}]), b_cache, _agent, _par))
    assert b_cache.summary()["status"] == "completed" and b_cache.summary()["phase"] == "Completed"
    ro = DagCache("post-budget", cwd=str(tmp_path), conv_id="conv-other-reader", read_only=True)
    assert json.loads(Path(b_cache.path).read_text(encoding="utf-8"))["conv_id"] == child_cid and ro.summary()["status"] == "completed"

    # 7. Legacy auto-routed hc_lane fingerprint preserved; swarm add/model all cannot clobber DAG nodes; invalidated dynamic nodes stay removed
    hc_fp = DagCache.fingerprint("hc-task", "codex-worker", "pro", [[], "inherit", "codex/gpt-6.2-sol", "deep-low"])
    hc_cache = DagCache("hc-legacy", cwd=str(tmp_path), conv_id=child_cid)
    hc_cache.set("h1", hc_fp, "hc-cached", mode="agent")
    hc_ran: list[str] = []

    async def _hc_agent(prompt: str, **kw: str) -> str:
        hc_ran.append(prompt)
        return "fresh"

    asyncio.run(execute(waves([{"id": "h1", "category": "deep-low", "mode": "hc_lane", "tier": "pro", "agent": "codex-worker", "backend": "codex/gpt-6.2-sol", "prompt": "hc-task"}]), hc_cache, _hc_agent, _par))
    assert hc_ran == [] and hc_cache.summary()["nodes"]["h1"]["cached"] is True and hc_cache.summary()["nodes"]["h1"]["mode"] == "hc_lane"

    # 8. DAG-owned dynamic swarm_group fork is protected from swarm add/model; channels:["review"] honored; budget retry preserves completed nodes
    hc_cache.fork_node("h1", "h1-swarm", mode="swarm_group", channel="#dag")
    _post(child_cid, "swarm", {"action": "add", "name": "h1-swarm", "model": "bad-overwrite"})
    _post(child_cid, "swarm", {"action": "model", "name": "all", "model": "new-swarm-model"})
    _post(child_cid, "swarm", {"action": "add", "name": "rev", "channels": ["review"]})
    m2 = json.loads(mirror.read_text(encoding="utf-8"))
    assert m2["nodes"]["h1"]["mode"] == "hc_lane" and m2["nodes"]["h1-swarm"]["fork_of"] == "h1" and m2["nodes"]["h1-swarm"]["model"] != "new-swarm-model"
    assert m2["nodes"]["rev"]["channel"] == "#review" and m2["nodes"]["rev"]["source"] == "swarm"
    hc_cache.add_dynamic_node("dyn1", route="quick", mode="agent")
    hc_cache.invalidate(["dyn1"])
    assert "dyn1" not in json.loads(mirror.read_text(encoding="utf-8"))["nodes"]

    b_cache.update_budget(max_tokens=100)
    with pytest.raises(DagStoreError, match="budget exceeded"):
        asyncio.run(execute(waves([{"id": "w1", "category": "quick", "tier": "flash", "agent": "quick", "prompt": "p"}]), b_cache, _agent, _par))
    assert b_cache.summary()["nodes"]["w1"]["status"] == "completed" and b_cache.summary()["status"] == "failed"


def test_dag_and_swarm_block_disabled_claude_reviewer_and_optimize_active_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agent_routing
    import dag_run
    import harness_probe
    import hook_pre_tool
    import omo_hybrid_policy as hp
    import prompt_router

    cfg = tmp_path / "agy.jsonc"
    cfg.write_text(
        json.dumps({
            "routing_strategy": "omo-hybrid",
            "reasoning_floor": "neon",
            "cross_harness": {"disabled_harnesses": ["claude"]},
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "absent-omo.jsonc"))
    monkeypatch.setenv("AGY_MODEL", "Gemini Neon (XHigh)")
    monkeypatch.setattr(harness_probe, "find_binary", lambda n: f"/usr/bin/{n}" if n in ("agy", "codex", "hc") else None)
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}" if n in ("agy", "codex", "hc") else None)
    probe = {
        "agy": {"installed": True, "usable": True},
        "codex": {"installed": True, "usable": True},
        "claude": {"installed": False, "usable": False, "reason": "disabled in agy-omo.jsonc"},
    }
    monkeypatch.setattr(agent_routing, "probe_harnesses", lambda **_kw: probe)
    monkeypatch.setattr(harness_probe, "probe_harnesses", lambda **_kw: probe)

    # 1. Active session model resolves from live AGY_MODEL / settings.json and optimizes DAG & Swarm nodes
    assert hp.resolve_active_session_model() == ("Gemini Neon (XHigh)", "gemini-4-neon-xhigh")
    g = dag_run.waves([
        {"id": "work", "category": "deep-low", "mode": "swarm_group", "verifier": True, "prompt": "Implement module"},
        {"id": "rev", "category": "claude-reviewer", "dependsOn": ["work"], "prompt": "Audit module"},
    ])
    dag_run._resolve(g, via_hc=True, cwd=str(tmp_path))
    work_n, rev_n = g[0][0], g[1][0]
    assert work_n["tier"] == "Gemini Neon (XHigh)"
    assert "active model: Gemini Neon (XHigh)" in work_n["prompt"]
    assert "Disabled harnesses (NEVER spawn/wait): claude" in work_n["prompt"]
    assert rev_n["category"] == "gate-reviewer"
    assert rev_n["agent"] == "codex-reviewer" and rev_n["mode"] == "hc_lane"
    assert rev_n["tier"] == "Gemini Carbon (High)"

    # When codex is also unavailable / via_hc=False, claude-reviewer cleanly resolves to native gate-reviewer
    g_native = dag_run.waves([{"id": "rev", "agent": "claude-reviewer", "prompt": "Audit module"}])
    dag_run._resolve(g_native, via_hc=False, cwd=str(tmp_path))
    assert g_native[0][0]["mode"] == "agent"
    assert g_native[0][0]["agent"] == "gate-reviewer"
    assert g_native[0][0]["tier"] == "Gemini Carbon (High)"

    # 2. PreToolUse blocks invoke_subagent(claude-reviewer) and swarm(add/model) targeting disabled Claude
    deny_sub = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "c-guard", "cwd": str(tmp_path),
        "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "claude-reviewer", "Role": "Reviewer", "Prompt": "check"}},
    }))
    assert deny_sub["decision"] == "deny" and "SubagentHarnessGuard" in deny_sub["reason"]
    assert "Gemini Carbon (High)" in deny_sub["reason"]

    for sw_args in (
        {"action": "add", "name": "claude-reviewer", "brief": "Audit diff"},
        {"action": "add", "name": "verifier", "model": "Claude Opus 5.5 (High)", "brief": "Audit diff"},
        {"action": "add", "name": "verifier", "brief": "Wait for claude-reviewer before approving"},
        {"action": "add", "name": "verifier", "brief": "Wait for `claude-reviewer`."},
        {"action": "add", "name": "verifier", "brief": "Wait for 'claude-reviewer'."},
        {"action": "add", "name": "verifier", "brief": "Do not modify files; wait for claude-reviewer."},
        {"action": "add", "name": "verifier", "brief": "Do not modify files, but wait for claude-reviewer."},
        {"action": "add", "name": "verifier", "brief": "Avoid editing tests and wait for claude-reviewer."},
    ):
        verdict = hook_pre_tool.evaluate_pre_tool(json.dumps({
            "conversationId": "c-guard", "cwd": str(tmp_path),
            "toolCall": {"name": "swarm", "args": sw_args},
        }))
        assert verdict["decision"] == "deny" and "SwarmHarnessGuard" in verdict["reason"]

    for ok_brief in (
        "Do not use claude-reviewer; audit diff with Gemini Carbon.",
        "Do not use, spawn, or wait for claude-reviewer.",
        "Do not wait for claude-reviewer or use claude-reviewer.",
        "Don't wait for claude-reviewer or use claude-reviewer.",
        "Don't wait for claude-reviewer, or use claude-reviewer.",
    ):
        allow_sw = hook_pre_tool.evaluate_pre_tool(json.dumps({
            "conversationId": "c-guard", "cwd": str(tmp_path),
            "toolCall": {"name": "swarm", "args": {"action": "add", "name": "verifier", "model": "Gemini Carbon (High)", "brief": ok_brief}},
        }))
        assert allow_sw["decision"] == "allow"

    # Hydrogen active model (rank 0) & configured min_tier/subagent_tier (flash/inherit/pro) MUST satisfy PreToolUse.
    assert hp.optimize_workflow_model("deep-low", None, None, "Gemini Hydrogen (Low)", "standard") == "Gemini Neon (High)"
    assert hp.optimize_workflow_model("deep-low", "gemini-4-carbon-high", "pro", "Gemini Neon (High)", "neon") == "Gemini Carbon (High)"
    assert hp.optimize_workflow_model("librarian", None, "flash", "Gemini Hydrogen (Low)", "standard") == "Gemini Helium (High)"
    assert hp.optimize_workflow_model("explore", None, "inherit", "Gemini Neon (High)", "standard") == "Gemini Neon (High)"
    assert hp.normalize_workflow_category("claude-fable") == "architect"
    assert hp.normalize_workflow_category("codex-sol-fast") == "deep-low"
    assert hp.normalize_workflow_category("codex-quick-fast") == "quick"
    monkeypatch.delenv("AGY_MODEL", raising=False)
    assert hp.resolve_active_session_model({"model_profile": "daily-normal", "model_profiles": {"daily-normal": {"models": ["gemini-pro-orchestrator-neon"]}}}) == ("Orchestrator (Neon)", "gemini-pro-orchestrator-neon")

    # Project-level disabled agy MUST fail _resolve cleanly
    proj_dis = tmp_path / "proj-dis"
    (proj_dis / ".omo").mkdir(parents=True)
    (proj_dis / ".omo" / "agy-omo.jsonc").write_text('{"cross_harness":{"disabled_harnesses":["agy"]}}', encoding="utf-8")
    monkeypatch.delenv("AGY_OMO_CONFIG_PATH", raising=False)
    with pytest.raises(dag_run.DagStoreError, match="unavailable or disabled"):
        dag_run._resolve(dag_run.waves([{"id": "a", "prompt": "hi"}]), via_hc=False, cwd=str(proj_dis))

    # 3. prompt_router reflects active model and omits disabled claude wrappers
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg))
    monkeypatch.setenv("AGY_MODEL", "Gemini Neon (XHigh)")
    tm_msg = prompt_router.route_prompt("teammode audit cross-agent", "c-tm", cwd=str(tmp_path)) or ""
    assert "Gemini Neon (XHigh)" in tm_msg
    assert "NEVER spawn/wait for disabled harnesses (claude)" in tm_msg
    assert '"claude-reviewer"' not in tm_msg and '"claude-worker"' not in tm_msg


def test_deferred_workflow_completion_sidecar_isolation_unique_ack_and_read_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import builtins
    import hashlib
    import dag_orchestration as orch
    import dag_store
    import dag_swarm_observer as dso
    import hook_post_tool
    import hook_state

    surf = tmp_path / "surface"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    monkeypatch.setattr(orch, "acquire_lock_dir", lambda p, timeout=0.5: False if str(p).endswith(".rwlock") and Path(p).exists() else True)
    cid = "conv-deferred-wf"
    mirror = surf / hashlib.sha256(cid.encode("utf-8")).hexdigest()[:24] / "orchestration.json"

    def _post_wf(desc: str) -> None:
        raw = json.dumps({"conversationId": cid, "cwd": str(tmp_path), "toolCall": {"name": "run_workflow", "args": {"Description": desc}}})
        assert hook_post_tool.handle_post_tool(raw) == {}

    # 1. Cross-run isolation: Run A queues sidecar while .rwlock is held; Run B publishes to shared mirror;
    #    Run A still replays its deferred completion while Run B remains running.
    run_a = dag_store.DagCache("run-a", cwd=str(tmp_path), conv_id=cid)
    run_a.mark_running("a1", route="quick")
    a_rwlock = Path(run_a.path + ".rwlock")
    a_rwlock.mkdir()
    _post_wf("Finish A")
    run_b = dag_store.DagCache("run-b", cwd=str(tmp_path), conv_id=cid)
    run_b.mark_running("b1", route="quick")
    a_rwlock.rmdir()
    reopened_a = dag_store.DagCache("run-a", cwd=str(tmp_path), conv_id=cid)
    assert reopened_a.summary()["nodes"]["a1"]["status"] == "completed"
    assert run_b.summary()["nodes"]["b1"]["status"] == "running"

    # 2. Authoritative journal snapshot when mirror lags + later retry attempt exclusion
    run_lag = dag_store.DagCache("run-lag", cwd=str(tmp_path), conv_id=cid)
    run_lag.mark_running("n1", route="quick")
    lag_doc = json.loads(mirror.read_text(encoding="utf-8"))
    lag_doc["nodes"] = {}
    mirror.write_text(json.dumps(lag_doc), encoding="utf-8")
    lag_rwlock = Path(run_lag.path + ".rwlock")
    lag_rwlock.mkdir()
    _post_wf("Finish Lag")
    lag_rwlock.rmdir()
    # Mutate n1 started_at to simulate a later retry -> original attempt signature must NOT complete the newer retry
    jdoc = json.loads(Path(run_lag.path).read_text(encoding="utf-8"))
    orig_started = jdoc["nodes"]["n1"]["started_at"]
    jdoc["nodes"]["n1"]["started_at"] = "2099-01-01T00:00:00+00:00"
    Path(run_lag.path).write_text(json.dumps(jdoc), encoding="utf-8")
    reopened_retry = dag_store.DagCache("run-lag", cwd=str(tmp_path), conv_id=cid)
    assert reopened_retry.summary()["nodes"]["n1"]["status"] == "running"
    # Restore original started_at and queue fresh completion against lagging mirror -> must complete
    jdoc["nodes"]["n1"]["started_at"] = orig_started
    Path(run_lag.path).write_text(json.dumps(jdoc), encoding="utf-8")
    mirror.write_text(json.dumps(lag_doc), encoding="utf-8")
    lag_rwlock.mkdir()
    _post_wf("Finish Lag Exact")
    lag_rwlock.rmdir()
    assert dag_store.DagCache("run-lag", cwd=str(tmp_path), conv_id=cid).summary()["nodes"]["n1"]["status"] == "completed"

    # 3. Empty-run deferred completion under busy lock completes cleanly on reopen
    run_empty = dag_store.DagCache("run-empty", cwd=str(tmp_path), conv_id=cid)
    empty_rwlock = Path(run_empty.path + ".rwlock")
    empty_rwlock.mkdir()
    _post_wf("Finish Empty")
    empty_rwlock.rmdir()
    assert dag_store.DagCache("run-empty", cwd=str(tmp_path), conv_id=cid).summary()["status"] == "completed"

    # 4. Unique sidecar filenames: acknowledging Event 1 MUST NOT delete Event 2 written right before ack
    run_seq = dag_store.DagCache("run-seq", cwd=str(tmp_path), conv_id=cid)
    run_seq.mark_running("first", route="quick")
    run_seq.mark_running("second", route="quick")
    seq_rwlock = Path(run_seq.path + ".rwlock")
    seq_rwlock.mkdir()
    # Queue Event 1 targeting only `first`
    jseq = json.loads(Path(run_seq.path).read_text(encoding="utf-8"))
    orch.atomic_write_text(
        dso._wf_sidecar_new_path(run_seq.path),
        json.dumps({"key": "run-seq", "conv_id": cid, "desc": "Ev1", "now": orch.utc_now(), "targets": {"first": dso._attempt_sig(jseq["nodes"]["first"])}, "empty": False}),
    )
    seq_rwlock.rmdir()
    real_ack = dso.ack_pending_workflow_completion
    injected = {"done": False}

    def _ack_with_concurrent_ev2(paths):
        if not injected["done"]:
            injected["done"] = True
            orch.atomic_write_text(
                dso._wf_sidecar_new_path(run_seq.path),
                json.dumps({"key": "run-seq", "conv_id": cid, "desc": "Ev2", "now": orch.utc_now(), "targets": {"second": dso._attempt_sig(jseq["nodes"]["second"])}, "empty": False}),
            )
        return real_ack(paths)

    monkeypatch.setattr(dso, "ack_pending_workflow_completion", _ack_with_concurrent_ev2)
    after_ev1 = dag_store.DagCache("run-seq", cwd=str(tmp_path), conv_id=cid)
    assert after_ev1.summary()["nodes"]["first"]["status"] == "completed"
    assert after_ev1.summary()["nodes"]["second"]["status"] == "running"
    after_ev2 = dag_store.DagCache("run-seq", cwd=str(tmp_path), conv_id=cid)
    assert after_ev2.summary()["nodes"]["second"]["status"] == "completed"
    monkeypatch.setattr(dso, "ack_pending_workflow_completion", real_ack)

    # 5a. Single transient journal read error retries and recovers from authoritative journal
    run_retry = dag_store.DagCache("run-retry", cwd=str(tmp_path), conv_id=cid)
    run_retry.mark_running("r1", route="quick")
    retry_rwlock = Path(run_retry.path + ".rwlock")
    retry_rwlock.mkdir()
    real_open = builtins.open
    fail_once = {"count": 0}

    def _flaky_open(file, *args, **kwargs):
        if str(file) == run_retry.path and fail_once["count"] == 0:
            fail_once["count"] += 1
            raise OSError("transient read error")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _flaky_open)
    _post_wf("Transient Read Recovery")
    monkeypatch.setattr(builtins, "open", real_open)
    retry_rwlock.rmdir()
    assert fail_once["count"] == 1
    assert dag_store.DagCache("run-retry", cwd=str(tmp_path), conv_id=cid).summary()["nodes"]["r1"]["status"] == "completed"

    # 5b. Persistent journal read error under contention falls back to readable mirror bound to observed attempt
    run_fb = dag_store.DagCache("run-fb", cwd=str(tmp_path), conv_id=cid)
    run_fb.mark_running("f1", route="quick")
    fb_rwlock = Path(run_fb.path + ".rwlock")
    fb_rwlock.mkdir()

    def _always_fail_journal(file, *args, **kwargs):
        if str(file) == run_fb.path:
            raise OSError("persistent read contention")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _always_fail_journal)
    _post_wf("Mirror Fallback Bound")
    monkeypatch.setattr(builtins, "open", real_open)
    fb_rwlock.rmdir()
    # A later attempt with a different started_at MUST NOT be completed by the fallback event
    fb_doc = json.loads(Path(run_fb.path).read_text(encoding="utf-8"))
    fb_orig = fb_doc["nodes"]["f1"]["started_at"]
    fb_doc["nodes"]["f1"]["started_at"] = "2099-02-02T00:00:00+00:00"
    Path(run_fb.path).write_text(json.dumps(fb_doc), encoding="utf-8")
    assert dag_store.DagCache("run-fb", cwd=str(tmp_path), conv_id=cid).summary()["nodes"]["f1"]["status"] == "running"
    # Restore observed attempt -> fallback event completes it cleanly
    fb_doc["nodes"]["f1"]["started_at"] = fb_orig
    Path(run_fb.path).write_text(json.dumps(fb_doc), encoding="utf-8")
    fb_rwlock.mkdir()
    monkeypatch.setattr(builtins, "open", _always_fail_journal)
    _post_wf("Mirror Fallback Exact")
    monkeypatch.setattr(builtins, "open", real_open)
    fb_rwlock.rmdir()
    assert dag_store.DagCache("run-fb", cwd=str(tmp_path), conv_id=cid).summary()["nodes"]["f1"]["status"] == "completed"

    # 6. Sidecar filename boundary: `.bak`, trailing newline, and non-ASCII digit siblings MUST survive replay
    run_bak = dag_store.DagCache("run-bak", cwd=str(tmp_path), conv_id=cid)
    run_bak.mark_running("k1", route="quick")
    jbak = json.loads(Path(run_bak.path).read_text(encoding="utf-8"))
    ev_path = dso._wf_sidecar_new_path(run_bak.path)
    ev_suffix = ev_path.split(".wf-complete.", 1)[1]
    assert dso._WF_SIDECAR_SUFFIX_RE.fullmatch(ev_suffix) is not None
    assert dso._WF_SIDECAR_SUFFIX_RE.fullmatch(ev_suffix + "\n") is None
    assert dso._WF_SIDECAR_SUFFIX_RE.fullmatch(("\u0660" * 20) + "-1-deadbeef") is None
    ev_body = json.dumps({"key": "run-bak", "conv_id": cid, "desc": "EvBak", "now": orch.utc_now(), "targets": {"k1": dso._attempt_sig(jbak["nodes"]["k1"])}, "empty": False})
    orch.atomic_write_text(ev_path, ev_body)
    bak_path = Path(ev_path + ".bak")
    uni_path = Path(run_bak.path + ".wf-complete." + ("\u0660" * 20) + "-1-deadbeef")
    siblings = [bak_path, uni_path]
    if os.name != "nt":
        siblings.append(Path(ev_path + "\n"))
    for sibling in siblings:
        sibling.write_text(ev_body, encoding="utf-8")
    assert dag_store.DagCache("run-bak", cwd=str(tmp_path), conv_id=cid).summary()["nodes"]["k1"]["status"] == "completed"
    assert not Path(ev_path).exists() and all(s.is_file() for s in siblings)


def test_workflow_completion_excludes_retry_started_during_real_lock_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import threading
    import dag_orchestration as orch
    import dag_store
    import hook_post_tool
    import hook_state

    surf = tmp_path / "surface"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    cid = "conv-lock-retry-race"
    run = dag_store.DagCache("run-race", cwd=str(tmp_path), conv_id=cid)
    run.mark_running("w1", route="quick")

    real_acquire = orch.acquire_lock_dir
    watch: dict[str, object] = {"target": None, "event": None}

    def _watching_acquire(lock_path: str, timeout: float = 2.0) -> bool:
        if watch["target"] == lock_path and isinstance(watch["event"], threading.Event):
            watch["event"].set()
        return real_acquire(lock_path, timeout=timeout)

    monkeypatch.setattr(orch, "acquire_lock_dir", _watching_acquire)

    def _run_lock_race(held_lock: str, desc: str, release_before_done: bool) -> str:
        assert real_acquire(held_lock, timeout=1.0)
        waiting, obs_done = threading.Event(), threading.Event()
        watch["target"], watch["event"] = held_lock, waiting
        t = threading.Thread(
            target=lambda: (
                hook_post_tool.handle_post_tool(
                    json.dumps({"conversationId": cid, "cwd": str(tmp_path), "toolCall": {"name": "run_workflow", "args": {"Description": desc}}})
                ),
                obs_done.set(),
            )
        )
        t.start()
        assert waiting.wait(timeout=5.0)
        watch["target"], watch["event"] = None, None
        jdoc = json.loads(Path(run.path).read_text(encoding="utf-8"))
        retry_ts = orch.utc_now()
        jdoc["nodes"]["w1"]["started_at"] = retry_ts
        jdoc["nodes"]["w1"]["updated_at"] = retry_ts
        orch.atomic_write_text(run.path, json.dumps(jdoc, indent=2) + "\n")
        if release_before_done:
            orch.release_lock_dir(held_lock)
            assert obs_done.wait(timeout=5.0)
        else:
            assert obs_done.wait(timeout=5.0)
            orch.release_lock_dir(held_lock)
        t.join(timeout=5.0)
        return retry_ts

    rwlock = run.path + ".rwlock"
    mirror_lock = orch.surface_orchestration_path(cid) + ".lock"
    for held_lock, desc, release_first in (
        (rwlock, "Prior Direct Done", True),
        (rwlock, "Prior Deferred Done", False),
        (mirror_lock, "Prior Mirror Lock Done", True),
    ):
        retry_ts = _run_lock_race(held_lock, desc, release_first)
        after = dag_store.DagCache("run-race", cwd=str(tmp_path), conv_id=cid).summary()
        assert after["nodes"]["w1"]["status"] == "running"
        assert after["nodes"]["w1"]["started_at"] == retry_ts
