"""Tests for Antigravity fullscreen render policy (external companion override) & context efficiency guard."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_render_policy as arp  # noqa: E402
import context_efficiency as ce  # noqa: E402
import hc_fleet_config  # noqa: E402
import hc_fleet_transport  # noqa: E402
import hook_session_start  # noqa: E402
import orchestrator_metrics  # noqa: E402


def test_render_policy_defaults_to_fullscreen_and_repairs_drift(tmp_path: Path) -> None:
    settings_p = tmp_path / ".gemini" / "antigravity-cli" / "settings.json"
    settings_p.parent.mkdir(parents=True)
    settings_p.write_text(json.dumps({"model": "Orchestrator (Neon)", "altScreenMode": "default"}), encoding="utf-8")

    rec = arp.reconcile_agy_settings(home=str(tmp_path))
    assert rec["ok"] is True
    assert rec["changed"] is True
    assert rec["altScreenMode"] == "always"
    assert rec["policy_created"] is True
    saved = json.loads(settings_p.read_text(encoding="utf-8"))
    assert saved["altScreenMode"] == "always"
    assert saved["model"] == "Orchestrator (Neon)"

    # Second reconcile is an idempotent no-op
    rec2 = arp.reconcile_agy_settings(home=str(tmp_path))
    assert rec2["ok"] is True and rec2["changed"] is False


def test_external_dynamic_override_is_respected_locally_and_across_fleet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_p = tmp_path / ".gemini" / "antigravity-cli" / "settings.json"
    settings_p.parent.mkdir(parents=True)
    settings_p.write_text(json.dumps({"altScreenMode": "always"}), encoding="utf-8")

    res = arp.save_render_policy("inline", source="companion-app", home=str(tmp_path))
    assert res["ok"] is True
    assert res["altScreenMode"] == "default"
    assert res["source"] == "companion-app"
    assert json.loads(settings_p.read_text(encoding="utf-8"))["altScreenMode"] == "default"

    # Simulated update reset back to always -> reconcile restores external companion override
    settings_p.write_text(json.dumps({"altScreenMode": "always"}), encoding="utf-8")
    rec = arp.reconcile_agy_settings(home=str(tmp_path))
    assert rec["changed"] is True and rec["altScreenMode"] == "default"

    # Fleet deploy must preserve remote machine's own external override while defaulting other hosts to always
    remote_files: dict[str, bytes] = {
        ".gemini/antigravity-cli/settings.json": json.dumps({"altScreenMode": "always"}).encode("utf-8"),
        ".gemini/config/config.json": b"{}\n",
        ".omo/agy-render.json": json.dumps({"version": 1, "altScreenMode": "never", "source": "external"}).encode("utf-8"),
    }
    monkeypatch.setattr(hc_fleet_transport, "remote_read", lambda _m, rel: remote_files.get(rel))
    monkeypatch.setattr(hc_fleet_transport, "remote_write", lambda _m, rel, data: remote_files.__setitem__(rel, data))
    monkeypatch.setenv("AGY_RENDER_CONFIG_PATH", str(tmp_path / "absent-local-render.json"))
    hc_fleet_config.merge_agy_configs("remote-a", None, local_settings_path=None, preserve_permissions=True)
    assert json.loads(remote_files[".gemini/antigravity-cli/settings.json"])["altScreenMode"] == "never"


def test_session_start_auto_reconciles_render_mode_and_cli_works(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings_p = tmp_path / ".gemini" / "antigravity-cli" / "settings.json"
    settings_p.parent.mkdir(parents=True)
    settings_p.write_text(json.dumps({"model": "Orchestrator (Neon)"}), encoding="utf-8")
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(settings_p))
    monkeypatch.setenv("AGY_RENDER_CONFIG_PATH", str(tmp_path / ".omo" / "agy-render.json"))

    assert arp.main(["status"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["in_sync"] is False and st["policy"]["altScreenMode"] == "always"

    assert arp.main(["reconcile"]) == 0
    rec = json.loads(capsys.readouterr().out)
    assert rec["ok"] is True and rec["changed"] is True
    assert json.loads(settings_p.read_text(encoding="utf-8"))["altScreenMode"] == "always"

    # CLI alias fullscreen / external companion source
    assert arp.main(["set", "inline", "--source", "external"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["altScreenMode"] == "default" and out["source"] == "external"

    # Verify SessionStart reconciles drift automatically
    settings_p.write_text(json.dumps({"altScreenMode": "always"}), encoding="utf-8")
    monkeypatch.setattr(hook_session_start.omo_config, "is_hook_disabled", lambda name, *_a, **_kw: name != "render-policy")
    monkeypatch.setattr(hook_session_start.resume, "save_hook_state", lambda *_a, **_kw: None)
    monkeypatch.setattr(hook_session_start.sys, "stdin", __import__("io").StringIO(json.dumps({"conversationId": "c-render", "cwd": str(tmp_path)})))
    hook_session_start._run_session_start(time.monotonic())
    capsys.readouterr()
    assert json.loads(settings_p.read_text(encoding="utf-8"))["altScreenMode"] == "default"

    # Bogus t0=0.0 or negative t0 must re-anchor and never emit host-uptime slow logs
    bogus_log = tmp_path / "bogus-slow.jsonl"
    monkeypatch.setenv("AGY_OMO_ERROR_LOG_PATH", str(bogus_log))
    monkeypatch.setattr(hook_session_start.sys, "stdin", __import__("io").StringIO(json.dumps({"conversationId": "c-t0", "cwd": str(tmp_path)})))
    hook_session_start._run_session_start(0.0)
    capsys.readouterr()
    assert not bogus_log.exists() or bogus_log.read_text(encoding="utf-8").strip() == ""


def test_context_efficiency_bands_advisory_stale_mcp_pruner_and_metrics(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert ce.classify_context_band(42) == "optimal"
    assert ce.classify_context_band(65) == "watch"
    assert ce.classify_context_band(74) == "compact_recommended"
    assert ce.classify_context_band(88) == "critical"

    # Stale legacy MCP caches pruned while active MCP cache stays intact
    mcp_dir = tmp_path / ".gemini" / "antigravity-cli" / "mcp"
    stale_dir = mcp_dir / "omo-bundle_omo-bundle-bsk"
    active_dir = mcp_dir / "omo-bundle_bsk"
    stale_dir.mkdir(parents=True)
    active_dir.mkdir(parents=True)
    (stale_dir / "bsk_page.json").write_text('{"stale": true}', encoding="utf-8")
    (active_dir / "bsk_page.json").write_text('{"active": true}', encoding="utf-8")

    # External PreInvocation hook detection
    ext_hooks = tmp_path / ".gemini" / "config" / "hooks.json"
    ext_hooks.parent.mkdir(parents=True)
    ext_hooks.write_text(json.dumps({"custom-rag": {"PreInvocation": [{"type": "command", "command": "echo hi"}]}}), encoding="utf-8")

    # Live statusline snapshot for context advisory
    snap = tmp_path / ".gemini" / "antigravity-cli" / "statusline-last.json"
    snap.write_text(json.dumps({"conversation_id": "conv-ctx", "context_window": {"used_percentage": 76}}), encoding="utf-8")

    audit = ce.audit_context_health(home=str(tmp_path), cwd=str(tmp_path))
    assert audit["context_pct"] == 76 and audit["band"] == "compact_recommended"
    assert audit["stale_mcp_cache_count"] == 1
    assert audit["external_pre_invoke_hooks"] == ["custom-rag"]
    assert any("prune-stale-mcp" in r for r in audit["recommendations"])
    assert any("External PreInvocation" in r for r in audit["recommendations"])

    # One-shot per tier, escalates on critical, resets on compaction
    state: dict[str, object] = {}
    adv1 = ce.maybe_format_context_advisory("conv-ctx", state, home=str(tmp_path))
    assert adv1 is not None and "76%" in adv1
    assert ce.maybe_format_context_advisory("conv-ctx", state, home=str(tmp_path)) is None

    snap.write_text(json.dumps({"conversation_id": "conv-ctx", "context_window": {"used_percentage": 86}}), encoding="utf-8")
    adv2 = ce.maybe_format_context_advisory("conv-ctx", state, home=str(tmp_path))
    assert adv2 is not None and "86%" in adv2 and "/compact" in adv2
    assert ce.maybe_format_context_advisory("conv-ctx", state, home=str(tmp_path)) is None

    # Compaction records epoch, suppresses stale pre-compaction 100% across throttled turns, then re-arms on fresh snapshot
    snap.write_text(json.dumps({"conversation_id": "conv-ctx", "context_window": {"used_percentage": 100}}), encoding="utf-8")
    stale_t = time.time() - 2.0
    os.utime(snap, (stale_t, stale_t))
    assert ce.maybe_format_context_advisory("conv-ctx", state, home=str(tmp_path), compacted=True) is None
    assert state["compactionEpoch"] == 1 and isinstance(state["lastCompactionTs"], float)
    # Consecutive turns while statusline throttle holds stale snapshot stay quiet
    assert ce.maybe_format_context_advisory("conv-ctx", state, home=str(tmp_path)) is None
    assert ce.maybe_format_context_advisory("conv-ctx", state, home=str(tmp_path)) is None
    # Fresh post-compaction snapshot re-arms cleanly
    snap.write_text(json.dumps({"conversation_id": "conv-ctx", "context_window": {"used_percentage": 72}}), encoding="utf-8")
    fresh_t = float(state["lastCompactionTs"]) + 16.0
    os.utime(snap, (fresh_t, fresh_t))
    adv3 = ce.maybe_format_context_advisory("conv-ctx", state, home=str(tmp_path))
    assert adv3 is not None and "72%" in adv3
    # Oversized lastCompactionTs (10**320) must not raise OverflowError
    assert ce.maybe_format_context_advisory("conv-ctx", {"lastCompactionTs": 10 ** 320}, home=str(tmp_path)) is not None

    # Prune removes only stale dir
    pruned = ce.prune_stale_mcp_caches(home=str(tmp_path))
    assert pruned["ok"] is True and pruned["removed"] == ["omo-bundle_omo-bundle-bsk"]
    assert not stale_dir.exists() and active_dir.is_dir()

    # CLI policy & orchestrator_metrics integration
    assert ce.main(["policy"]) == 0
    pol_out = json.loads(capsys.readouterr().out)
    assert pol_out["ok"] is True and len(pol_out["policy"]["rules"]) >= 5

    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(snap))
    m = orchestrator_metrics.collect_metrics(cwd=str(REPO_ROOT), log_path=str(tmp_path / "none.jsonl"))
    assert "context_health" in m and m["context_health"]["ok"] is True


def test_gate_review_hardening_symlinks_errors_compaction_and_surfaced_ledger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import hook_pre_invoke

    # 1. Ancestor symlinked mcp dir must NEVER be recursively deleted
    ext_target = tmp_path / "outside"
    (ext_target / "omo-bundle_omo-bundle-bsk").mkdir(parents=True)
    (ext_target / "omo-bundle_omo-bundle-bsk" / "keep.json").write_text("{}", encoding="utf-8")
    sym_home = tmp_path / "sym_home"
    (sym_home / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (sym_home / ".gemini" / "antigravity-cli" / "mcp").symlink_to(ext_target)
    res_sym = ce.prune_stale_mcp_caches(home=str(sym_home))
    assert res_sym["removed"] == []
    assert (ext_target / "omo-bundle_omo-bundle-bsk" / "keep.json").is_file()

    # 2. Corrupt local render policy fails closed without clobbering policy or settings.json
    bad_home = tmp_path / "bad_home"
    (bad_home / ".omo").mkdir(parents=True)
    (bad_home / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (bad_home / ".omo" / "agy-render.json").write_text("{corrupt", encoding="utf-8")
    (bad_home / ".gemini" / "antigravity-cli" / "settings.json").write_text(json.dumps({"altScreenMode": "never"}), encoding="utf-8")
    rec_bad = arp.reconcile_agy_settings(home=str(bad_home))
    assert rec_bad["ok"] is False and rec_bad["changed"] is False
    assert (bad_home / ".omo" / "agy-render.json").read_text(encoding="utf-8") == "{corrupt"
    assert json.loads((bad_home / ".gemini" / "antigravity-cli" / "settings.json").read_text(encoding="utf-8"))["altScreenMode"] == "never"

    # 3. save_render_policy / CLI `render set` reports failure & nonzero exit if settings.json is unparseable
    bad_set_home = tmp_path / "bad_set_home"
    (bad_set_home / ".gemini" / "antigravity-cli").mkdir(parents=True)
    (bad_set_home / ".gemini" / "antigravity-cli" / "settings.json").write_text("{bad-json", encoding="utf-8")
    rc = arp.main(["set", "fullscreen", "--source", "external", "--home", str(bad_set_home)])
    out = json.loads(capsys.readouterr().out)
    assert rc == 1 and out["ok"] is False and out["policy_saved"] is True and out["settings_applied"] is False

    # 4. Fleet read error preserves remote external/never; confirmed missing seeds always even if local is never
    local_never = tmp_path / "local-never.json"
    local_never.write_text(json.dumps({"version": 1, "altScreenMode": "never", "source": "external"}), encoding="utf-8")
    monkeypatch.setenv("AGY_RENDER_CONFIG_PATH", str(local_never))
    rem_err: dict[str, bytes] = {
        ".gemini/antigravity-cli/settings.json": json.dumps({"altScreenMode": "never"}).encode("utf-8"),
        ".gemini/config/config.json": b"{}\n",
    }
    monkeypatch.setattr(hc_fleet_transport, "remote_read_checked", lambda _m, rel: ("error", None) if rel.endswith("agy-render.json") else ("ok", rem_err.get(rel)))
    monkeypatch.setattr(hc_fleet_transport, "remote_write", lambda _m, rel, data: rem_err.__setitem__(rel, data))
    with pytest.raises(hc_fleet_config.FleetDeployError):
        hc_fleet_config.merge_agy_configs("err-host", None, local_settings_path=None, preserve_permissions=False)
    assert json.loads(rem_err[".gemini/antigravity-cli/settings.json"])["altScreenMode"] == "never"
    assert ".omo/agy-render.json" not in rem_err

    rem_miss: dict[str, bytes] = {
        ".gemini/antigravity-cli/settings.json": json.dumps({"altScreenMode": "default"}).encode("utf-8"),
        ".gemini/config/config.json": b"{}\n",
    }
    monkeypatch.setattr(hc_fleet_transport, "remote_read_checked", lambda _m, rel: ("missing", None) if rel.endswith("agy-render.json") else ("ok", rem_miss.get(rel)))
    monkeypatch.setattr(hc_fleet_transport, "remote_write", lambda _m, rel, data: rem_miss.__setitem__(rel, data))
    hc_fleet_config.merge_agy_configs("miss-host", None, local_settings_path=None, preserve_permissions=True)
    assert json.loads(rem_miss[".gemini/antigravity-cli/settings.json"])["altScreenMode"] == "always"
    assert json.loads(rem_miss[".omo/agy-render.json"])["altScreenMode"] == "always"

    # 5. Compaction suppresses stale pre-compaction snapshot, then fresh post-compaction snapshot emits 75% only once
    tx = tmp_path / "transcript.jsonl"
    tx.write_text('{"type": "CHECKPOINT", "step_index": 1}\n', encoding="utf-8")
    snap = tmp_path / "statusline-last.json"
    snap.write_text(json.dumps({"conversation_id": "conv-once", "context_window": {"used_percentage": 100}}), encoding="utf-8")
    old_t = time.time() - 3.0
    os.utime(snap, (old_t, old_t))
    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(snap))
    monkeypatch.setattr(hook_pre_invoke.omo_config, "is_hook_disabled", lambda name, *_a, **_kw: name != "context-efficiency")
    monkeypatch.setattr(hook_pre_invoke.resume, "hook_state_path", lambda cid: str(tmp_path / f"{cid}.json"))
    p1 = {"conversationId": "conv-once", "cwd": str(tmp_path), "initialNumSteps": 2, "transcriptPath": str(tx), "lastUserInput": ""}
    (tmp_path / "conv-once.json").write_text(json.dumps({"lastInitialNumSteps": 10, "lastBundleDigest": hook_pre_invoke.resume.compute_bundle_digest(hook_pre_invoke.PLUGIN_ROOT)}), encoding="utf-8")
    out1 = hook_pre_invoke.process_pre_invoke(p1)
    assert "100%" not in json.dumps(out1)
    # Fresh snapshot after compaction triggers warn once, then deduplicates
    snap.write_text(json.dumps({"conversation_id": "conv-once", "context_window": {"used_percentage": 75}}), encoding="utf-8")
    new_t = time.time() + 16.0
    os.utime(snap, (new_t, new_t))
    out2 = hook_pre_invoke.process_pre_invoke({**p1, "initialNumSteps": 3})
    out3 = hook_pre_invoke.process_pre_invoke({**p1, "initialNumSteps": 4})
    assert "75%" in json.dumps(out2)
    assert "75%" not in json.dumps(out3)

    # 6. Malformed surfaced.json shapes (list, empty {}, non-string hash/at) rejected in strict mode without overwriting
    bscripts = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
    if str(bscripts) not in sys.path:
        sys.path.insert(0, str(bscripts))
    import omo_memory_core as mc  # noqa: PLC0415
    import omo_memory_recall as mr  # noqa: PLC0415

    rt = tmp_path / "rt"
    led = Path(mr._ledger_path({"runtime": str(rt)}, "s-bad"))
    led.parent.mkdir(parents=True, exist_ok=True)
    for bad_doc in ({"version": 1, "surfaced": ["bad-shape"]}, {}, {"version": 1, "surfaced": {"notes/x.md": {"hash": {"bad": 1}, "at": 123}}}):
        led.write_text(json.dumps(bad_doc), encoding="utf-8")
        with pytest.raises(mc.MemoryError):
            mr._mark_surfaced({"runtime": str(rt)}, "s-bad", [("notes/a.md", "hint")])
        assert json.loads(led.read_text(encoding="utf-8")) == bad_doc

    # 7. Symlinked .omo inside --home must never escape outside resolved home on render set / reconcile / read / install.py
    esc_out = tmp_path / "esc_outside"
    esc_out.mkdir()
    (esc_out / "agy-render.json").write_text(json.dumps({"version": 1, "altScreenMode": "never", "source": "external"}), encoding="utf-8")
    esc_home = tmp_path / "esc_home"
    esc_home.mkdir()
    (esc_home / ".omo").symlink_to(esc_out)
    assert arp.resolve_desired_mode_checked(home=str(esc_home)) == ("error", None)
    assert "error" in arp.load_render_policy(home=str(esc_home))
    rc_esc = arp.main(["set", "fullscreen", "--source", "external", "--home", str(esc_home)])
    esc_res = json.loads(capsys.readouterr().out)
    assert rc_esc == 1 and esc_res["ok"] is False and esc_res["policy_saved"] is False
    assert json.loads((esc_out / "agy-render.json").read_text(encoding="utf-8"))["altScreenMode"] == "never"

    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    import install as installer  # noqa: PLC0415

    preflight_called: list[bool] = []
    monkeypatch.setattr(installer.install_profile, "preflight_install", lambda *_a, **_kw: preflight_called.append(True) or {})
    monkeypatch.setattr(sys, "argv", ["install.py", "--target-home", str(esc_home), "--lite", "--no-fleet", "--no-permissions-prompt"])
    assert installer.main() == 1
    assert preflight_called == []
    assert json.loads(capsys.readouterr().out)["error"] == "target_home_symlink_escape"


def test_new_dag_and_workflow_auto_supersede_prior_running_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import types
    import dag_store
    import dag_swarm_observer as dso
    import stop_drivers

    repo = tmp_path / "repo"
    (repo / ".omo").mkdir(parents=True)
    # 1. Predecessor with both running and pending nodes -> superseded, late write rejected, Stop treats terminal
    c1 = dag_store.DagCache("old-dag", cwd=str(repo), conv_id="conv-1")
    c1.declare_nodes([{"id": "step-a", "route": "deep-worker"}, {"id": "step-p", "route": "deep-worker"}])
    c1.mark_running("step-a")

    # 2. Live execution-locked run & paused run must NOT be superseded
    c_live = dag_store.DagCache("live-locked", cwd=str(repo), conv_id="conv-2")
    c_live.declare_nodes([{"id": "l1", "route": "deep-worker"}])
    c_live.mark_running("l1")
    (repo / ".omo" / "dags" / "runs" / "live-locked.json.lock").mkdir()
    c_paused = dag_store.DagCache("paused-run", cwd=str(repo), conv_id="conv-3")
    c_paused.declare_nodes([{"id": "p1", "route": "deep-worker"}])
    c_paused.mark_running("p1")
    p_path = repo / ".omo" / "dags" / "runs" / "paused-run.json"
    p_doc = json.loads(p_path.read_text(encoding="utf-8"))
    p_doc["status"] = "paused"
    p_path.write_text(json.dumps(p_doc), encoding="utf-8")

    # Starting a new DAG run auto-supersedes ONLY unlocked non-terminal old-dag
    c2 = dag_store.DagCache("new-dag", cwd=str(repo), conv_id="conv-4")
    c2.declare_nodes([{"id": "step-b", "route": "deep-worker"}])
    c2.mark_running("step-b")
    old_after = json.loads((repo / ".omo" / "dags" / "runs" / "old-dag.json").read_text(encoding="utf-8"))
    assert old_after["status"] == "superseded"
    assert old_after["nodes"]["step-a"]["status"] == "skipped"
    assert old_after["nodes"]["step-p"]["status"] == "skipped"
    assert json.loads((repo / ".omo" / "dags" / "runs" / "live-locked.json").read_text(encoding="utf-8"))["status"] == "running"
    assert json.loads(p_path.read_text(encoding="utf-8"))["status"] == "paused"
    with pytest.raises(dag_store.DagStoreError):
        c1.mark_running("step-p")
    handled_old, res_old = stop_drivers.check_dag_runs(roots=[str(repo)], conv_id="conv-1", work_sig="sig", allow_fn=lambda *_a: True)
    assert handled_old is False and res_old is None
    handled_new, res_new = stop_drivers.check_dag_runs(roots=[str(repo)], conv_id="conv-4", work_sig="sig", allow_fn=lambda *_a: True)
    assert handled_new is True and isinstance(res_new, dict) and res_new.get("decision") == "continue"

    # 3. run_workflow PostToolUse persists completion into owning journal so subsequent DagCache save keeps it completed
    surf = tmp_path / "surf"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    c_wf = dag_store.DagCache("wf-job", cwd=str(repo), conv_id="conv-wf")
    c_wf.declare_nodes([{"id": "wf-node", "route": "deep-worker"}])
    c_wf.mark_running("wf-node")
    dso.observe_tool_event(types.SimpleNamespace(tool_name="run_workflow", conv_id="conv-wf", cwd=str(repo), error="", args={"Description": "release check"}))
    s = c_wf.summary()
    assert s["counts"]["running"] == 0 and s["counts"]["completed"] == 1 and s["status"] == "completed"
    c_wf.set_phase("post-check")
    mirrored = json.loads(Path(dso.orch.surface_orchestration_path("conv-wf")).read_text(encoding="utf-8"))
    assert mirrored["nodes"]["wf-node"]["status"] == "completed"

    # 4. Packaged worker module set boots cleanly isolated; JSON null journal rejected without superseding siblings
    import shutil, subprocess as sp  # noqa: E401
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    for mod in ("dag_orchestration.py", "dag_run.py", "dag_store.py", "dag_swarm_observer.py", "omo_workspace_scan.py"):
        shutil.copyfile(SCRIPTS_DIR / mod, pkg / mod)
    pkg_res = sp.run([sys.executable, "-X", "utf8", "-I", "-c", f"import sys; sys.path.insert(0, {str(pkg)!r}); from dag_store import DagCache; c = DagCache('iso-run', cwd={str(tmp_path)!r}); print(c.key)"], capture_output=True, text=True, timeout=10)
    assert pkg_res.returncode == 0 and pkg_res.stdout.strip() == "iso-run", pkg_res.stderr
    null_fp = repo / ".omo" / "dags" / "runs" / "null-run.json"
    null_fp.write_text("null\n", encoding="utf-8")
    with pytest.raises(dag_store.DagStoreError):
        dag_store.DagCache("null-run", cwd=str(repo))
    assert null_fp.read_text(encoding="utf-8").strip() == "null"
