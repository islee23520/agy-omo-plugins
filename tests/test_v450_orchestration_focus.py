"""Regression tests for v4.5.0 monotonic orchestration focus envelope (`seq`, `focus_hint`, `activity`) and background-safe `run_workflow` lifecycle."""
from __future__ import annotations

import builtins
import concurrent.futures
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import dag_orchestration  # noqa: E402
import dag_store  # noqa: E402
import dag_swarm_observer  # noqa: E402
import hook_post_tool  # noqa: E402
import hook_state  # noqa: E402
import orchestration_focus  # noqa: E402
import surface_guards  # noqa: E402


def _read_mirror(conv_id: str) -> dict:
    p = dag_orchestration.surface_orchestration_path(conv_id)
    assert p is not None and Path(p).is_file()
    return json.loads(Path(p).read_text(encoding="utf-8"))


def _inp(tool_name: str, conv_id: str, cwd: Path, args: dict, error: str = "") -> surface_guards.HookToolInput:
    return surface_guards.HookToolInput(tool_name=tool_name, args=args, conv_id=conv_id, cwd=str(cwd), transcript_path="", artifact_dir="", error=error, step_idx=0)


def test_workflow_start_mirrors_live_running_node_and_background_post_tool_preserves_running(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    conv_id = "conv-wf-focus-1"

    pre_inp = _inp("run_workflow", conv_id, tmp_path, {"Description": "Parallel Audit Pipeline", "Script": "phase('scan')"})
    surface_guards.track_workflow_start(pre_inp)
    m1 = _read_mirror(conv_id)
    assert m1["kind"] == "dag"
    assert m1["status"] == "running"
    assert m1["seq"] == 1
    assert "wf-parallel-audit-pipeline" in m1["nodes"]
    assert m1["nodes"]["wf-parallel-audit-pipeline"]["status"] == "running"
    assert m1["nodes"]["wf-parallel-audit-pipeline"]["generation"] == 1
    assert m1["focus_hint"]["kind"] == "started"
    assert m1["focus_hint"]["target_node"] == "wf-parallel-audit-pipeline"
    assert m1["focus_hint"]["seq"] == 1
    assert m1["activity"]["tool"] == "run_workflow"

    bg_inp = _inp(
        "run_workflow",
        conv_id,
        tmp_path,
        {"Description": "Parallel Audit Pipeline", "_hook_result": "Workflow is running in the background with task id: conv-wf-focus-1/wf-1"},
    )
    surface_guards.process_post_tool(bg_inp)
    dag_swarm_observer.observe_tool_event(bg_inp)
    m2 = _read_mirror(conv_id)
    assert m2["kind"] == "dag"
    assert m2["status"] == "running"
    assert m2["seq"] == 2
    assert m2["focus_hint"]["kind"] == "running"
    assert m2["focus_hint"]["seq"] == 2
    assert "activity" in m2
    assert m2["nodes"]["wf-parallel-audit-pipeline"]["generation"] == 1
    wf_state = json.loads((tmp_path / "surface" / "_active_workflows.json").read_text(encoding="utf-8"))
    assert conv_id in wf_state["workflows"]

    done_inp = _inp("run_workflow", conv_id, tmp_path, {"Description": "Parallel Audit Pipeline", "_hook_result": "Workflow completed cleanly."})
    surface_guards.process_post_tool(done_inp)
    dag_swarm_observer.observe_tool_event(done_inp)
    m3 = _read_mirror(conv_id)
    assert m3["status"] == "completed"
    assert m3["seq"] == 3
    assert m3["focus_hint"]["kind"] == "completed"
    assert m3["focus_hint"]["seq"] == 3
    assert "activity" not in m3


def test_background_post_tool_without_prior_mirror_creates_running_node_and_activity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    conv_id = "conv-bg-nomirror"

    bg_inp = _inp("run_workflow", conv_id, tmp_path, {"Description": "Nightly Scan", "_hook_result": json.dumps({"pending": True, "status": "running"})})
    dag_swarm_observer.observe_tool_event(bg_inp)
    m1 = _read_mirror(conv_id)
    assert m1["status"] == "running"
    assert m1["kind"] == "dag"
    assert m1["seq"] == 1
    assert m1["nodes"]["wf-nightly-scan"]["status"] == "running"
    assert m1["focus_hint"]["target_node"] == "wf-nightly-scan"
    assert m1["focus_hint"]["kind"] == "running"
    assert m1["activity"]["tool"] == "run_workflow"


def test_swarm_worker_wf_a_not_overwritten_and_post_workflow_activity_tool_updates_to_swarm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    conv_id = "conv-collision-swarm"

    pin_file = tmp_path / "statusline-focus.json"
    pin_file.write_text('{"pinned": "manual-lane"}\n', encoding="utf-8")

    dag_swarm_observer.observe_tool_event(_inp("swarm", conv_id, tmp_path, {"action": "add", "name": "wf-a", "model": "Gemini Neon (High)"}))
    m1 = _read_mirror(conv_id)
    assert m1["kind"] == "swarm"
    assert m1["nodes"]["wf-a"]["source"] == "swarm"
    assert m1["activity"]["tool"] == "swarm"

    surface_guards.track_workflow_start(_inp("run_workflow", conv_id, tmp_path, {"Description": "A"}))
    m2 = _read_mirror(conv_id)
    assert m2["kind"] == "hybrid"
    assert m2["nodes"]["wf-a"]["source"] == "swarm"
    assert m2["nodes"]["wf-a-2"]["source"] == "workflow"
    assert m2["focus_hint"]["target_node"] == "wf-a-2"
    assert m2["activity"]["tool"] == "run_workflow"

    dag_swarm_observer.observe_tool_event(_inp("run_workflow", conv_id, tmp_path, {"Description": "A", "_hook_result": "Workflow completed."}))
    m3 = _read_mirror(conv_id)
    assert m3["status"] == "running"
    assert m3["nodes"]["wf-a"]["status"] == "running"
    assert m3["nodes"]["wf-a-2"]["status"] == "completed"
    assert m3["focus_hint"]["target_node"] == "wf-a"
    assert m3["activity"]["tool"] == "swarm"
    assert pin_file.read_text(encoding="utf-8") == '{"pinned": "manual-lane"}\n'


def test_concurrent_workflows_scoped_completion_preserves_sibling_background_workflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    conv_id = "conv-concurrent-wf"

    surface_guards.track_workflow_start(_inp("run_workflow", conv_id, tmp_path, {"Description": "Workflow A"}))
    surface_guards.track_workflow_start(_inp("run_workflow", conv_id, tmp_path, {"Description": "Workflow B"}))
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", conv_id, tmp_path, {"Description": "Workflow B", "_hook_result": "Workflow finished."}))
    m2 = _read_mirror(conv_id)
    assert m2["status"] == "running"
    assert m2["nodes"]["wf-workflow-b"]["status"] == "completed"
    assert m2["nodes"]["wf-workflow-a"]["status"] == "running"
    assert m2["focus_hint"]["target_node"] == "wf-workflow-a"
    assert m2["activity"]["tool"] == "run_workflow"


def test_errored_post_tool_run_workflow_transitions_mirror_to_failed_and_clears_activity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    conv_id = "conv-wf-errored"

    surface_guards.track_workflow_start(_inp("run_workflow", conv_id, tmp_path, {"Description": "Broken Pipe"}))
    payload = {
        "conversationId": conv_id,
        "cwd": str(tmp_path),
        "toolCall": {"name": "run_workflow", "args": {"Description": "Broken Pipe"}},
        "error": "SyntaxError in workflow script",
    }
    assert hook_post_tool.handle_post_tool(json.dumps(payload)) == {}
    m2 = _read_mirror(conv_id)
    assert m2["status"] == "failed"
    assert m2["seq"] == 2
    assert m2["nodes"]["wf-broken-pipe"]["status"] == "failed"
    assert "SyntaxError" in m2["nodes"]["wf-broken-pipe"]["error"]
    assert m2["focus_hint"]["kind"] == "failed"
    assert m2["focus_hint"]["target_node"] == "wf-broken-pipe"
    assert "activity" not in m2
    wf_state = json.loads((tmp_path / "surface" / "_active_workflows.json").read_text(encoding="utf-8"))
    assert conv_id not in wf_state["workflows"]


def test_dag_cache_save_preserves_live_workflow_node_and_transient_read_error_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    conv_id = "conv-dag-merge-failclosed"

    surface_guards.track_workflow_start(_inp("run_workflow", conv_id, tmp_path, {"Description": "Live Sidecar"}))
    cache = dag_store.DagCache("dag-merge-run", cwd=str(tmp_path), conv_id=conv_id)
    cache.mark_running("step-1", route="deep-low", wave=1)
    m2 = _read_mirror(conv_id)
    assert m2["seq"] >= 2
    assert "step-1" in m2["nodes"] and m2["nodes"]["wf-live-sidecar"]["status"] == "running"

    mirror_path = dag_orchestration.surface_orchestration_path(conv_id)
    assert mirror_path is not None
    prev_seq = m2["seq"]
    real_open = builtins.open

    def _flaky_open(file, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        if str(file) == mirror_path and (not args or "r" in str(args[0])):
            raise PermissionError("transient lock")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _flaky_open)
    res = dag_orchestration.mirror_orchestration({"key": "dag-merge-run", "conv_id": conv_id, "nodes": {}}, merge_existing=True)
    monkeypatch.setattr(builtins, "open", real_open)
    assert res is None
    assert _read_mirror(conv_id)["seq"] == prev_seq

    dag_swarm_observer.observe_tool_event(_inp("run_workflow", conv_id, tmp_path, {"Description": "Live Sidecar", "_hook_result": "Workflow completed."}))
    m4 = _read_mirror(conv_id)
    assert m4["seq"] == prev_seq + 1
    assert m4["status"] == "completed"
    assert m4["nodes"]["step-1"]["status"] == "completed"
    assert m4["nodes"]["wf-live-sidecar"]["status"] == "completed"
    assert "activity" not in m4


def test_is_background_workflow_launch_meta_json_and_terminal_precedence() -> None:
    assert orchestration_focus.is_background_workflow_launch({"_hook_top_meta": json.dumps({"pending": True})}) is True
    assert orchestration_focus.is_background_workflow_launch({"_hook_top_meta": json.dumps({"status": "running"})}) is True
    assert orchestration_focus.is_background_workflow_launch({"_hook_result": json.dumps({"pending": True, "status": "running"})}) is True
    assert orchestration_focus.is_background_workflow_launch({"_hook_result": "Tool is running as a background task with task id: abc"}) is True
    assert orchestration_focus.is_background_workflow_launch({"_hook_top_meta": json.dumps({"background": True}), "_hook_result": "Background task finished with result: ok"}) is False
    assert orchestration_focus.is_background_workflow_launch({"_hook_top_meta": json.dumps({"background": True, "exitCode": 0})}) is False
    assert orchestration_focus.is_background_workflow_launch({"_hook_top_meta": json.dumps({"background": True}), "_hook_result": json.dumps({"status": "completed"})}) is False
    assert orchestration_focus.is_background_workflow_launch({"Description": "plain sync workflow"}) is False


def test_r2_workflow_identity_a2_vs_a_and_unbounded_collision_allocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    conv_id = "conv-r2-identity"

    surface_guards.track_workflow_start(_inp("run_workflow", conv_id, tmp_path, {"Description": "A-2"}))
    surface_guards.track_workflow_start(_inp("run_workflow", conv_id, tmp_path, {"Description": "A"}))
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", conv_id, tmp_path, {"Description": "A", "_hook_result": "Workflow finished."}))
    m = _read_mirror(conv_id)
    assert m["nodes"]["wf-a"]["status"] == "completed"
    assert m["nodes"]["wf-a-2"]["status"] == "running"

    occupied = {"wf-a": {"source": "swarm", "status": "running"}, "wf-a-66": {"source": "swarm", "status": "running"}}
    for i in range(2, 65):
        occupied[f"wf-a-{i}"] = {"source": "swarm", "status": "running"}
    assert orchestration_focus.allocate_workflow_node_id(occupied, "wf-a") not in occupied


def test_r2_journal_isolation_busy_completed_and_bg_without_pretool_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))

    cid1 = "conv-r2-bg-merge"
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid1, tmp_path, {"Description": "Bg Sidecar", "_hook_result": json.dumps({"pending": True})}))
    assert _read_mirror(cid1)["key"] == f"workflow-{cid1[:8]}"
    cache1 = dag_store.DagCache("different-dag", cwd=str(tmp_path), conv_id=cid1)
    cache1.mark_running("d1", route="deep-low", wave=1)
    assert "d1" in _read_mirror(cid1)["nodes"] and "wf-bg-sidecar" in _read_mirror(cid1)["nodes"]

    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid1, tmp_path, {"Description": "Unrelated", "_hook_result": "Workflow finished."}))
    assert _read_mirror(cid1)["nodes"]["d1"]["status"] == "running"
    assert _read_mirror(cid1)["nodes"]["wf-bg-sidecar"]["status"] == "running"

    cache1.set("d1", "fp1", {"ok": True}, status="completed")
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid1, tmp_path, {"Description": "Bg Sidecar", "_hook_result": "Workflow finished."}))
    m_done = _read_mirror(cid1)
    assert m_done["nodes"]["wf-bg-sidecar"]["status"] == "completed"
    assert m_done["status"] == "completed" and "activity" not in m_done

    cid2 = "conv-r2-busy-wf"
    cache2 = dag_store.DagCache("busy-dag", cwd=str(tmp_path), conv_id=cid2)
    cache2.mark_running("d2", route="deep-low", wave=1)
    surface_guards.track_workflow_start(_inp("run_workflow", cid2, tmp_path, {"Description": "Busy Sidecar"}))
    assert dag_orchestration.acquire_lock_dir(cache2._rwlock)
    try:
        dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid2, tmp_path, {"Description": "Busy Sidecar", "_hook_result": "Workflow finished."}))
    finally:
        dag_orchestration.release_lock_dir(cache2._rwlock)
    assert _read_mirror(cid2)["nodes"]["wf-busy-sidecar"]["status"] == "completed"


def test_r2_failure_detection_raw_hook_envelopes_and_active_workflows_sibling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    conv_id = "conv-r2-hook-fail"

    surface_guards.track_workflow_start(_inp("run_workflow", conv_id, tmp_path, {"Description": "Alpha"}))
    surface_guards.track_workflow_start(_inp("run_workflow", conv_id, tmp_path, {"Description": "Beta"}))
    payload_b_done = {
        "conversationId": conv_id,
        "cwd": str(tmp_path),
        "background": True,
        "done": True,
        "toolCall": {"name": "run_workflow", "args": {"Description": "Beta"}},
        "toolResult": {"pending": True},
        "output": "Workflow finished.",
    }
    assert hook_post_tool.handle_post_tool(json.dumps(payload_b_done)) == {}
    m_mid = _read_mirror(conv_id)
    assert m_mid["nodes"]["wf-beta"]["status"] == "completed" and m_mid["nodes"]["wf-alpha"]["status"] == "running"
    assert conv_id in json.loads((tmp_path / "surface" / "_active_workflows.json").read_text(encoding="utf-8"))["workflows"]

    payload_a_fail = {
        "conversationId": conv_id,
        "cwd": str(tmp_path),
        "toolCall": {"name": "run_workflow", "args": {"Description": "Alpha"}},
        "toolResult": {"exitCode": 1},
        "output": "Workflow failed.",
    }
    assert hook_post_tool.handle_post_tool(json.dumps(payload_a_fail)) == {}
    m_fail = _read_mirror(conv_id)
    assert m_fail["status"] == "failed" and m_fail["nodes"]["wf-alpha"]["status"] == "failed"
    assert m_fail["focus_hint"]["kind"] == "failed" and "activity" not in m_fail
    assert conv_id not in json.loads((tmp_path / "surface" / "_active_workflows.json").read_text(encoding="utf-8"))["workflows"]


def test_r3_korean_identity_redaction_list_exitcode_cross_key_merge_and_active_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))

    cid_kr = "conv-r3-korean"
    surface_guards.track_workflow_start(_inp("run_workflow", cid_kr, tmp_path, {"Description": "감사"}))
    surface_guards.track_workflow_start(_inp("run_workflow", cid_kr, tmp_path, {"Description": "배포"}))
    wf_ids = [k for k, v in _read_mirror(cid_kr)["nodes"].items() if v.get("source") == "workflow"]
    assert len(wf_ids) == 2 and len(set(wf_ids)) == 2
    assert hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_kr, "cwd": str(tmp_path), "toolCall": {"name": "run_workflow", "args": {"Description": "배포"}}, "output": "Workflow finished."})) == {}
    wf_reg = json.loads((tmp_path / "surface" / "_active_workflows.json").read_text(encoding="utf-8"))
    assert wf_reg["workflows"][cid_kr]["name"] == "감사"

    payload_kr_fail = {
        "conversationId": cid_kr,
        "cwd": str(tmp_path),
        "toolCall": {"name": "run_workflow", "args": {"Description": "감사"}},
        "toolResult": {"pending": True},
        "output": [{"text": "still running", "exitCode": 1, "stderr": "Authorization: Bearer sk-secret-token-99999"}],
    }
    assert hook_post_tool.handle_post_tool(json.dumps(payload_kr_fail)) == {}
    m_kr3 = _read_mirror(cid_kr)
    assert m_kr3["status"] == "failed" and "sk-secret-token-99999" not in json.dumps(m_kr3)
    assert any("redacted" in str(v.get("error") or "").lower() for v in m_kr3["nodes"].values())

    cache_ok = dag_store.DagCache("clean-dag", cwd=str(tmp_path), conv_id=cid_kr)
    cache_ok.set("ok-step", "fp-ok", {"ok": True}, status="completed")
    assert _read_mirror(cid_kr)["status"] == "completed"

    cid_col = "conv-r3-dag-collide"
    surface_guards.track_workflow_start(_inp("run_workflow", cid_col, tmp_path, {"Description": "Coll"}))
    cache_col = dag_store.DagCache("coll-dag", cwd=str(tmp_path), conv_id=cid_col)
    cache_col.mark_running("wf-coll", route="deep-low", wave=1)
    assert any(v.get("source") == "workflow" and v.get("status") == "running" for v in _read_mirror(cid_col)["nodes"].values())

    cid_stray = "conv-r3-stray"
    cache_s = dag_store.DagCache("stray-dag", cwd=str(tmp_path), conv_id=cid_stray)
    cache_s.mark_running("step-live", route="deep-low", wave=1)
    surface_guards.track_workflow_start(_inp("run_workflow", cid_stray, tmp_path, {"Description": "Finished First"}))
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_stray, tmp_path, {"Description": "Finished First", "_hook_result": "Workflow finished."}))
    cache_s.mark_running("step-next", route="deep-low", wave=2)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_stray, tmp_path, {"Description": "Stray Unrelated", "_hook_result": "Workflow finished."}))
    assert _read_mirror(cid_stray)["nodes"]["step-next"]["status"] == "running"

    term_occupied = {"wf-a": {"source": "workflow", "status": "completed", "workflow_base": "wf-a"}}
    assert orchestration_focus.allocate_workflow_node_id(term_occupied, "wf-a") not in term_occupied


def test_r4_dag_switch_redactor_fail_closed_desc_redaction_two_pass_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))

    cid_sw = "conv-r4-dag-switch"
    c1 = dag_store.DagCache("dag-one", cwd=str(tmp_path), conv_id=cid_sw)
    c1.mark_running("d1", route="deep-low", wave=1)
    surface_guards.track_workflow_start(_inp("run_workflow", cid_sw, tmp_path, {"Description": "Live Side"}))
    c2 = dag_store.DagCache("dag-two", cwd=str(tmp_path), conv_id=cid_sw)
    c2.mark_running("d2", route="deep-low", wave=1)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_sw, tmp_path, {"Description": "Live Side", "_hook_result": "Workflow finished."}))
    m_sw2 = _read_mirror(cid_sw)
    assert "wf-live-side" not in m_sw2["nodes"]
    assert m_sw2["nodes"]["d2"]["status"] == "running" and c2.summary()["nodes"]["d2"]["status"] == "running"

    cid_red = "conv-r4-redact"
    surface_guards.track_workflow_start(_inp("run_workflow", cid_red, tmp_path, {"Description": "Deploy token=CANARY_SECRET_42"}))
    assert "CANARY_SECRET_42" not in json.dumps(_read_mirror(cid_red))

    import log_redactor  # noqa: PLC0415

    monkeypatch.setattr(log_redactor, "redact_text", lambda _s: (_ for _ in ()).throw(RuntimeError("boom")))
    assert orchestration_focus._redact_text("Authorization: Bearer CANARY", fallback="redacted") == "redacted"
    monkeypatch.undo()

    prev_nodes = {
        "wf-a": {"source": "workflow", "status": "running", "workflow_base": "id-a"},
        "wf-a-2": {"source": "workflow", "status": "running", "workflow_base": "id-a2"},
    }
    mnodes = {"wf-a": {"source": "", "status": "running"}}
    orchestration_focus.merge_prev_live_nodes(prev_nodes, mnodes, {}, same_key=False)
    assert "wf-a-2" in mnodes and mnodes["wf-a-2"]["workflow_base"] == "id-a2"
    assert "wf-a-3" in mnodes and mnodes["wf-a-3"]["workflow_base"] == "id-a"


def test_r5_named_workflow_dag_prefix_scriptpath_redaction_merged_registry_and_cross_conv_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))

    cid_w = "conv-r5-wfprefix"
    cw1 = dag_store.DagCache("workflow-one", cwd=str(tmp_path), conv_id=cid_w)
    cw1.mark_running("w1", route="deep-low", wave=1)
    surface_guards.track_workflow_start(_inp("run_workflow", cid_w, tmp_path, {"Description": "Owned By WF One"}))
    cw2 = dag_store.DagCache("dag-two", cwd=str(tmp_path), conv_id=cid_w)
    cw2.mark_running("w2", route="deep-low", wave=1)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_w, tmp_path, {"Description": "Owned By WF One", "_hook_result": "Workflow finished."}))
    assert cw2.summary()["nodes"]["w2"]["status"] == "running"

    cid_sp = "conv-r5-scriptpath"
    surface_guards.track_workflow_start(_inp("run_workflow", cid_sp, tmp_path, {"ScriptPath": "/tmp/run_token=CANARY_SP_99.py"}))
    assert "CANARY_SP_99" not in json.dumps(_read_mirror(cid_sp))
    assert "CANARY_SP_99" not in (tmp_path / "surface" / "_active_workflows.json").read_text(encoding="utf-8")

    cid_sib = "conv-r5-sib-journal"
    cs = dag_store.DagCache("sib-dag", cwd=str(tmp_path), conv_id=cid_sib)
    cs.mark_running("j1", route="deep-low", wave=1)
    surface_guards.track_workflow_start(_inp("run_workflow", cid_sib, tmp_path, {"Description": "Sibling A"}))
    surface_guards.track_workflow_start(_inp("run_workflow", cid_sib, tmp_path, {"Description": "Sibling B"}))
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_sib, tmp_path, {"Description": "Sibling B", "_hook_result": "Workflow finished."}))
    wf_reg2 = json.loads((tmp_path / "surface" / "_active_workflows.json").read_text(encoding="utf-8"))
    assert cid_sib in wf_reg2["workflows"] and wf_reg2["workflows"][cid_sib]["name"] == "Sibling A"

    c_a, c_b = "conv-r5-par-a", "conv-r5-par-b"
    surface_guards.track_workflow_start(_inp("run_workflow", c_a, tmp_path, {"Description": "Par A"}))
    surface_guards.track_workflow_start(_inp("run_workflow", c_b, tmp_path, {"Description": "Par B"}))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(dag_swarm_observer.observe_tool_event, _inp("run_workflow", c_a, tmp_path, {"Description": "Par A", "_hook_result": "Workflow finished."}))
        f2 = pool.submit(dag_swarm_observer.observe_tool_event, _inp("run_workflow", c_b, tmp_path, {"Description": "Par B", "_hook_result": "Workflow finished."}))
        f1.result()
        f2.result()
    wf_reg3 = json.loads((tmp_path / "surface" / "_active_workflows.json").read_text(encoding="utf-8"))
    assert c_a not in wf_reg3["workflows"] and c_b not in wf_reg3["workflows"]


def test_r6_exact_synthetic_ownership_phase_role_redaction_surface_env_and_registry_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = tmp_path / "env-surface"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))

    cid_exact = "abcd1234-xyz"
    c1 = dag_store.DagCache("workflow-abcd1234", cwd=str(tmp_path), conv_id=cid_exact)
    c1.mark_running("a1", route="deep-low", wave=1)
    surface_guards.track_workflow_start(_inp("run_workflow", cid_exact, tmp_path, {"Description": "Owned Exact"}))
    c2 = dag_store.DagCache("second-dag", cwd=str(tmp_path), conv_id=cid_exact)
    c2.mark_running("b2", route="deep-low", wave=1)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_exact, tmp_path, {"Description": "Owned Exact", "_hook_result": "Workflow finished."}))
    assert c2.summary()["nodes"]["b2"]["status"] == "running"

    cid_ph = "conv-r6-phases"
    script_src = 'phase("token=CANARY_PHASE_1"); agent(role="token=CANARY_ROLE_2")'
    surface_guards.track_workflow_start(_inp("run_workflow", cid_ph, tmp_path, {"Description": "Safe", "Script": script_src}))
    reg_path = surf / "_active_workflows.json"
    raw_reg = reg_path.read_text(encoding="utf-8")
    assert "CANARY_PHASE_1" not in raw_reg and "CANARY_ROLE_2" not in raw_reg and cid_ph in json.loads(raw_reg)["workflows"]

    cid_other = "conv-r6-other"
    surface_guards.track_workflow_start(_inp("run_workflow", cid_other, tmp_path, {"Description": "Other"}))
    real_open = builtins.open

    def _flaky_reg_open(file, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003, ANN202
        if str(file) == str(reg_path) and (not args or "r" in str(args[0])):
            raise PermissionError("transient registry read")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr(builtins, "open", _flaky_reg_open)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_other, tmp_path, {"Description": "Other", "_hook_result": "Workflow finished."}))
    monkeypatch.setattr(builtins, "open", real_open)
    assert cid_ph in json.loads(reg_path.read_text(encoding="utf-8"))["workflows"]


def test_r7_r8_synthetic_bind_untruncated_redaction_board_corrupt_registry_replay_late_fail_and_meta(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = tmp_path / "r78-surface"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))

    # 1. Synthetic workflow started BEFORE dag-one binds to dag-one, preserves bg metadata, and stays isolated from dag-two
    cid_bind = "conv-r7-bind"
    wf_args = {"Description": "Early WF", "Script": 'phase("Map")\nagent(role="explore")'}
    surface_guards.track_workflow_start(_inp("run_workflow", cid_bind, tmp_path, wf_args))
    reg_before = json.loads((surf / "_active_workflows.json").read_text(encoding="utf-8"))["workflows"][cid_bind]
    d1 = dag_store.DagCache("dag-one", cwd=str(tmp_path), conv_id=cid_bind)
    d1.mark_running("a1", route="deep-low", wave=1)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_bind, tmp_path, {**wf_args, "_hook_result": "Workflow is running in the background"}))
    reg_bg = json.loads((surf / "_active_workflows.json").read_text(encoding="utf-8"))["workflows"][cid_bind]
    assert reg_bg["phases"] == reg_before["phases"] == ["Map"]
    assert reg_bg["phase_meta"] == reg_before["phase_meta"] and reg_bg["started_at"] == reg_before["started_at"]
    d2 = dag_store.DagCache("dag-two", cwd=str(tmp_path), conv_id=cid_bind)
    d2.mark_running("b2", route="deep-low", wave=1)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_bind, tmp_path, {**wf_args, "_hook_result": "Workflow finished."}))
    assert d2.summary()["nodes"]["b2"]["status"] == "running"

    # 2. Failure text with GitHub token past char 235 is redacted BEFORE truncation
    cid_tok = "conv-r7-longfail"
    surface_guards.track_workflow_start(_inp("run_workflow", cid_tok, tmp_path, {"Description": "Long Fail"}))
    long_fail = "Workflow failed: " + ("x" * 220) + " ghp_CANARY1234567890ABCDEFGHIJKLMNOPQRSTUV"
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_tok, tmp_path, {"Description": "Long Fail", "_hook_result": long_fail}))
    m_tok = _read_mirror(cid_tok)
    assert m_tok["status"] == "failed" and "ghp_CANARY" not in json.dumps(m_tok)

    # 3. Real DAG named `workflow-abcd1234` or `swarm-abcd1234` does NOT leak board_tail into next DAG
    for real_name, cid_bd in (("workflow-abcd1234", "abcd1234-bd"), ("swarm-abcd1234", "abcd1234-sw")):
        bd1 = dag_store.DagCache(real_name, cwd=str(tmp_path), conv_id=cid_bd)
        bd1.append_board_event("coordinator", f"secret-{real_name}-note")
        bd2 = dag_store.DagCache(f"unrelated-{cid_bd}", cwd=str(tmp_path), conv_id=cid_bd)
        bd2.mark_running("u1", route="deep-low", wave=1)
        assert f"secret-{real_name}-note" not in json.dumps(_read_mirror(cid_bd).get("board_tail") or [])

    # 4. Corrupt/truncated _active_workflows.json fails closed on active workflow completion
    cid_cor = "conv-r7-corrupt"
    surface_guards.track_workflow_start(_inp("run_workflow", cid_cor, tmp_path, {"Description": "Corrupt Probe"}))
    reg_file = surf / "_active_workflows.json"
    reg_file.write_text('{"workflows": {"alive": {"name": "keep"', encoding="utf-8")
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_cor, tmp_path, {"Description": "Corrupt Probe", "_hook_result": "Workflow finished."}))
    assert reg_file.read_text(encoding="utf-8") == '{"workflows": {"alive": {"name": "keep"'
    reg_file.unlink()

    # 5. Replaying completed workflow after DAG switch does NOT complete new DAG's running node
    cid_rep = "conv-r8-replay"
    c1 = dag_store.DagCache("dag-a", cwd=str(tmp_path), conv_id=cid_rep)
    c1.mark_running("a1", route="deep-low", wave=1)
    surface_guards.track_workflow_start(_inp("run_workflow", cid_rep, tmp_path, {"Description": "Old WF"}))
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_rep, tmp_path, {"Description": "Old WF", "_hook_result": "Workflow finished."}))
    c2 = dag_store.DagCache("dag-b", cwd=str(tmp_path), conv_id=cid_rep)
    c2.mark_running("b1", route="deep-low", wave=1)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_rep, tmp_path, {"Description": "Old WF", "_hook_result": "Workflow finished."}))
    assert c2.summary()["nodes"]["b1"]["status"] == "running"

    # 6. Late failure from DAG-one does NOT contaminate DAG-two's mirror status or board_tail
    cid_lf = "conv-r8-latefail"
    lf1 = dag_store.DagCache("lf-dag-one", cwd=str(tmp_path), conv_id=cid_lf)
    lf1.mark_running("n1", route="deep-low", wave=1)
    surface_guards.track_workflow_start(_inp("run_workflow", cid_lf, tmp_path, {"Description": "D1 WF"}))
    lf2 = dag_store.DagCache("lf-dag-two", cwd=str(tmp_path), conv_id=cid_lf)
    lf2.mark_running("n2", route="deep-low", wave=1)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_lf, tmp_path, {"Description": "D1 WF", "_hook_result": "Workflow failed."}))
    lf2.set("n2", "fp2", {"ok": True}, status="completed")
    m_lf = _read_mirror(cid_lf)
    assert m_lf["status"] == "completed" and "workflow failed" not in json.dumps(m_lf.get("board_tail") or []).lower()

    # 7. Synthetic swarm surface binds subsequent workflow to first real DAG
    cid_syn = "conv-r8-synswarm"
    dag_swarm_observer.observe_tool_event(_inp("swarm", cid_syn, tmp_path, {"action": "add", "name": "w1"}))
    surface_guards.track_workflow_start(_inp("run_workflow", cid_syn, tmp_path, {"Description": "Swarm WF"}))
    syn_d = dag_store.DagCache("first-real", cwd=str(tmp_path), conv_id=cid_syn)
    syn_d.mark_running("r1", route="deep-low", wave=1)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_syn, tmp_path, {"Description": "Swarm WF", "_hook_result": "Workflow finished."}))
    assert syn_d.summary()["nodes"]["r1"]["status"] == "completed"

    # 8. Completing Beta restores Alpha's exact phases, phase_meta, and started_at in _active_workflows.json
    cid_meta = "conv-r8-meta"
    surface_guards.track_workflow_start(_inp("run_workflow", cid_meta, tmp_path, {"Description": "Alpha", "Script": 'phase("AlphaPhase")\nagent(role="explore")'}))
    alpha_reg = json.loads((surf / "_active_workflows.json").read_text(encoding="utf-8"))["workflows"][cid_meta]
    surface_guards.track_workflow_start(_inp("run_workflow", cid_meta, tmp_path, {"Description": "Beta", "Script": 'phase("BetaPhase")\nagent(role="deep")'}))
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_meta, tmp_path, {"Description": "Beta", "_hook_result": "Workflow finished."}))
    restored = json.loads((surf / "_active_workflows.json").read_text(encoding="utf-8"))["workflows"][cid_meta]
    assert restored["name"] == "Alpha" and restored["phases"] == ["AlphaPhase"]
    assert restored["phase_meta"] == alpha_reg["phase_meta"] and restored["started_at"] == alpha_reg["started_at"]


def test_r9_bg_seen_preservation_post_only_replay_lru_recency_board_pending_and_corrupt_registry_schema(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = tmp_path / "r9-surface"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))

    # 1. Background PostToolUse without PreToolUse preserves prior seen_wf_ids so older replay cannot complete next DAG
    cid_bg = "conv-r9-bgseen"
    surface_guards.track_workflow_start(_inp("run_workflow", cid_bg, tmp_path, {"Description": "Old Done"}))
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_bg, tmp_path, {"Description": "Old Done", "_hook_result": "Workflow finished."}))
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_bg, tmp_path, {"Description": "Fresh Bg", "_hook_result": json.dumps({"pending": True})}))
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_bg, tmp_path, {"Description": "Fresh Bg", "_hook_result": "Workflow finished."}))
    c_bg = dag_store.DagCache("bg-next", cwd=str(tmp_path), conv_id=cid_bg)
    c_bg.mark_running("n1", route="deep-low", wave=1)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_bg, tmp_path, {"Description": "Old Done", "_hook_result": "Workflow finished."}))
    assert c_bg.summary()["nodes"]["n1"]["status"] == "running"

    # 2. PostToolUse-only completion records workflow identity so replaying it does NOT complete a subsequent DAG
    cid_po = "conv-r9-postonly"
    po1 = dag_store.DagCache("po-one", cwd=str(tmp_path), conv_id=cid_po)
    po1.mark_running("p1", route="deep-low", wave=1)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_po, tmp_path, {"Description": "Post Only", "_hook_result": "Workflow finished."}))
    assert po1.summary()["nodes"]["p1"]["status"] == "completed"
    po2 = dag_store.DagCache("po-two", cwd=str(tmp_path), conv_id=cid_po)
    po2.mark_running("p2", route="deep-low", wave=1)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_po, tmp_path, {"Description": "Post Only", "_hook_result": "Workflow finished."}))
    assert po2.summary()["nodes"]["p2"]["status"] == "running"

    # 3. LRU recency deduplication: [0..31] + [0, 32] retains 0 and 32, evicting 1
    merged = dag_orchestration._merge_concurrent_mirror(
        {"key": "k1", "seen_wf_ids": [f"id-{i}" for i in range(32)]},
        {"key": "k2", "nodes": {}, "seen_wf_ids": ["id-0", "id-32"]},
        "cid-lru",
    )
    assert "id-0" in merged["seen_wf_ids"] and "id-32" in merged["seen_wf_ids"] and "id-1" not in merged["seen_wf_ids"]

    # 4. Late success does NOT leak prev DAG desc into active DAG board_tail; late fail on empty successor returns pending without activity
    cid_ls = "conv-r9-latesucc"
    ls1 = dag_store.DagCache("ls-one", cwd=str(tmp_path), conv_id=cid_ls)
    ls1.mark_running("a", route="deep-low", wave=1)
    surface_guards.track_workflow_start(_inp("run_workflow", cid_ls, tmp_path, {"Description": "PrevDAG WF"}))
    ls2 = dag_store.DagCache("ls-two", cwd=str(tmp_path), conv_id=cid_ls)
    ls2.mark_running("b", route="deep-low", wave=1)
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_ls, tmp_path, {"Description": "PrevDAG WF", "_hook_result": "Workflow finished."}))
    assert "PrevDAG WF" not in json.dumps(_read_mirror(cid_ls).get("board_tail") or [])

    cid_ep = "conv-r9-emptypend"
    ep1 = dag_store.DagCache("ep-one", cwd=str(tmp_path), conv_id=cid_ep)
    ep1.mark_running("x", route="deep-low", wave=1)
    surface_guards.track_workflow_start(_inp("run_workflow", cid_ep, tmp_path, {"Description": "EP WF"}))
    ep2 = dag_store.DagCache("ep-two", cwd=str(tmp_path), conv_id=cid_ep)
    ep2.set_phase("waiting")
    dag_swarm_observer.observe_tool_event(_inp("run_workflow", cid_ep, tmp_path, {"Description": "EP WF", "_hook_result": "Workflow finished."}))
    m_ep = _read_mirror(cid_ep)
    assert m_ep["status"] == "pending" and "activity" not in m_ep

    # 5. Structurally corrupt _active_workflows.json (missing workflows, bad/null/empty/huge ts) fails closed
    reg_file = surf / "_active_workflows.json"
    huge_int = "9" * 401
    for bad_payload in (
        "{}",
        '{"workflows": "corrupt"}',
        '{"workflows": {"alive": {}}}',
        '{"workflows": {"alive": {"ts": null}}}',
        '{"workflows": {"alive": {"ts": ""}}}',
        '{"workflows": {"alive": {"ts": []}}}',
        '{"workflows": {"alive": {"ts": "not-a-float"}}}',
        f'{{"workflows": {{"alive": {{"ts": {huge_int}}}}}}}',
    ):
        reg_file.write_text(bad_payload, encoding="utf-8")
        omo_ws = __import__("omo_workspace_scan")
        omo_ws.update_workflow_state(str(surf), "conv-r9-probe", "Probe", status="running")
        assert reg_file.read_text(encoding="utf-8") == bad_payload
