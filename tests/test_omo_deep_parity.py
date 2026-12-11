from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import agy_omo  # noqa: E402
import claim_receipt  # noqa: E402
import deploy_hc_fleet  # noqa: E402
import hc_fleet_transport  # noqa: E402
import hook_post_tool  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_state  # noqa: E402
import hook_stop  # noqa: E402
import omo_ledger  # noqa: E402
import omo_resume_render  # noqa: E402
import omo_state_resume  # noqa: E402
import prompt_router  # noqa: E402
import tool_updates  # noqa: E402
import tool_updates_fleet  # noqa: E402


def _isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    surf = tmp_path / "surface"
    surf.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    cfg = tmp_path / "omo.jsonc"
    cfg.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg))
    return cfg


def test_boulder_plan_counts_skips_fences_subitems_and_resolves_abs_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    wt = tmp_path / "wt-1"
    (repo / ".omo" / "plans").mkdir(parents=True)
    (wt / ".omo" / "plans").mkdir(parents=True)

    main_plan = repo / ".omo" / "plans" / "p.md"
    main_plan.write_text("- [ ] stale copy\n", encoding="utf-8")
    wt_plan = wt / ".omo" / "plans" / "p.md"
    wt_plan.write_text(
        "# Plan\n\n## Notes\n```md\n- [ ] fenced fake checkbox\n```\n\n## TODOs\n"
        "- [x] 1. Done task\n  - [ ] indented sub-checkbox ignored\n"
        "- [ ] 2. Real next task\n- [~] 3. In-progress task\n\n## Final Verification Wave\n- [ ] F1. Audit\n",
        encoding="utf-8",
    )

    counts = omo_resume_render.plan_counts(str(repo), str(main_plan), str(wt))
    assert counts is not None
    assert Path(str(counts["path"])) == wt_plan
    assert counts["checked"] == 1 and counts["unchecked"] == 2 and counts["blocked"] == 1
    assert counts["total"] == 4 and counts["next_task"] == "2. Real next task"

    ledger_counts = omo_ledger._plan_counts(str(repo), str(main_plan), str(wt))
    assert ledger_counts["exists"] is True and ledger_counts["unchecked"] == 2


def test_stop_precedence_abort_cap_and_new_turn_reset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _isolate(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    (repo / ".omo" / "plans").mkdir(parents=True)
    (repo / ".omo" / "ulw-loop" / "c-prio").mkdir(parents=True)
    (repo / ".omo" / "plans" / "b.md").write_text("## TODOs\n- [ ] 1. Boulder step\n", encoding="utf-8")
    (repo / ".omo" / "boulder.json").write_text(
        json.dumps({"active_plan": ".omo/plans/b.md", "plan_name": "b.md", "status": "active", "session_ids": ["agy:c-prio"]}),
        encoding="utf-8",
    )
    (repo / ".omo" / "ulw-loop" / "c-prio" / "goals.json").write_text(
        json.dumps({"version": 1, "revision": 1, "driverStatus": "active", "goals": [{"id": "G001", "title": "Goal", "status": "in_progress"}]}),
        encoding="utf-8",
    )

    assert hook_stop.evaluate_stop({"conversationId": "c-prio", "cwd": str(repo), "aborted": True}) == {}
    assert hook_stop.evaluate_stop({"conversationId": "c-prio", "cwd": str(repo), "willRetry": True}) == {}

    s1 = hook_stop.evaluate_stop({"conversationId": "c-prio", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"})
    assert "[omo-native boulder-driver]" in s1.get("reason", "") and "1. Boulder step" in s1.get("reason", "")
    assert "[omo-native boulder-driver]" in hook_stop.evaluate_stop({"conversationId": "c-prio", "cwd": str(repo)}).get("reason", "")
    # Third stagnant stop yields on boulder, then falls through; reset on new user turn restores boulder continuation.
    hook_pre_invoke.process_pre_invoke({"conversationId": "c-prio", "cwd": str(repo), "lastUserInput": "please keep going"})
    s_reset = hook_stop.evaluate_stop({"conversationId": "c-prio", "cwd": str(repo), "terminationReason": "NO_TOOL_CALL"})
    assert "[omo-native boulder-driver]" in s_reset.get("reason", "")

    for i in range(hook_stop.MAX_CONSECUTIVE_CONTINUATIONS):
        assert hook_stop.allow_continue("c-cap", "ulw-loop", f"rev:{i}") is True
    assert hook_stop.allow_continue("c-cap", "ulw-loop", "rev:99") is False
    hook_stop.reset_turn_stop_state("c-cap")
    assert hook_stop.allow_continue("c-cap", "ulw-loop", "rev:100") is True


def test_claim_receipt_lsp_satisfies_typecheck_new_patterns_and_gate_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    tr = tmp_path / "tr.jsonl"
    tr.write_text(
        json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "verify"}) + "\n"
        + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "No type errors and 0 failed."}) + "\n",
        encoding="utf-8",
    )

    hook_pre_invoke.process_pre_invoke({
        "conversationId": "c-cr", "cwd": str(tmp_path), "transcriptPath": str(tr), "lastUserInput": "verify", "invocationNum": 0,
    })
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-cr",
        "cwd": str(tmp_path),
        "toolCall": {"name": "mcp_omo-native_lsp_diagnostics", "args": {"filePath": str(tmp_path / "a.py")}},
    }))
    flagged = claim_receipt.check_stop_claim({"conversationId": "c-cr", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr)})
    assert flagged is not None and "0 failed" in flagged["reason"]
    assert "typecheck" not in flagged["reason"]

    # Continuation PreInvocation emits <claim-receipt-flags> once, then clears on new user turn.
    cont = hook_pre_invoke.process_pre_invoke({
        "conversationId": "c-cr", "cwd": str(tmp_path), "transcriptPath": str(tr), "lastUserInput": "verify", "invocationNum": 1,
    })
    assert "<claim-receipt-flags>" in cont["injectSteps"][0]["systemMessage"]["systemMessage"]
    cont2 = hook_pre_invoke.process_pre_invoke({
        "conversationId": "c-cr", "cwd": str(tmp_path), "transcriptPath": str(tr), "lastUserInput": "verify", "invocationNum": 2,
    })
    assert cont2 == {}


def test_ultrawork_arming_todo_fanout_and_omo_jsonc_keyword_gh_toggles(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = _isolate(tmp_path, monkeypatch)
    tr = tmp_path / "tr_ulw.jsonl"
    tr.write_text(json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "ulw fix"}) + "\n", encoding="utf-8")

    first = prompt_router.route_prompt("ulw fix this", "c-ulw")
    assert first is not None and "create-goals" in first
    second = prompt_router.route_prompt("ulw next", "c-ulw")
    assert second is not None and "<omo-ultrawork-reminder>" in second

    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-ulw", "cwd": str(tmp_path),
        "toolCall": {"name": "update_steps", "args": {"steps": [{"title": "Step 1", "status": "in_progress"}]}},
    }))
    adv = hook_state.drain_advisories("c-ulw")
    assert any("SIZE each step" in m for m in adv)

    # Compaction re-arms ultrawork and todo-fanout-reminder
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 2, "type": "CHECKPOINT", "content": "Context compacted"}) + "\n")
    hook_pre_invoke.process_pre_invoke({"conversationId": "c-ulw", "cwd": str(tmp_path), "transcriptPath": str(tr), "lastUserInput": ""})
    rearmed = prompt_router.route_prompt("ulw after compact", "c-ulw")
    assert rearmed is not None and "create-goals" in rearmed

    # omo.jsonc keyword_detector.disabled_keywords & github_cli_reminder.enabled=false are honored
    cfg.write_text(json.dumps({"keyword_detector": {"disabled_keywords": ["ultrawork"]}, "github_cli_reminder": {"enabled": False}}), encoding="utf-8")
    assert prompt_router.route_prompt("ulw blocked", "c-ulw2") is None
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-ulw2", "cwd": str(tmp_path),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "gh pr list"}},
    }))
    assert hook_state.drain_advisories("c-ulw2") == []


def test_deploy_hc_fleet_remote_upgrade_passes_no_fleet_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[list[str]] = []

    def fake_hc(args: list[str], input_bytes: bytes | None = None, timeout: int = 30) -> subprocess.CompletedProcess[bytes]:
        seen.append(args)
        return subprocess.CompletedProcess(args, 0, b'{"ok":true}', b"")

    monkeypatch.setattr(deploy_hc_fleet, "run_hc", fake_hc)
    deploy_hc_fleet._run_remote_checks("win-box", "windows", upgrade_omo=True)
    deploy_hc_fleet._run_remote_checks("linux-box", "unix", upgrade_omo=True)
    assert any("--upgrade --no-fleet" in " ".join(c) for c in seen if "win-box" in c)
    assert any("--upgrade --no-fleet" in " ".join(c) for c in seen if "linux-box" in c)


def test_stop_no_ping_pong_between_boulder_and_todos_and_in_progress_boulder_continues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    (repo / ".omo" / "plans").mkdir(parents=True)
    (repo / ".omo" / "plans" / "p.md").write_text("## TODOs\n- [ ] 1. Step\n", encoding="utf-8")
    (repo / ".omo" / "boulder.json").write_text(
        json.dumps({"active_plan": ".omo/plans/p.md", "status": "active", "session_ids": ["agy:c-pp"]}),
        encoding="utf-8",
    )
    omo_resume_render.persist_active_todos("c-pp", json.dumps([{"title": "Step 1", "status": "in_progress"}]))

    assert "[omo-native boulder-driver]" in hook_stop.evaluate_stop({"conversationId": "c-pp", "cwd": str(repo)}).get("reason", "")
    assert "[omo-native boulder-driver]" in hook_stop.evaluate_stop({"conversationId": "c-pp", "cwd": str(repo)}).get("reason", "")
    assert hook_stop.evaluate_stop({"conversationId": "c-pp", "cwd": str(repo)}) == {}
    assert hook_stop.evaluate_stop({"conversationId": "c-pp", "cwd": str(repo)}) == {}

    # Active boulder with only [~] in-progress tasks stays active in resume + Stop
    (repo / ".omo" / "plans" / "p.md").write_text("## TODOs\n- [~] 1. Halfway\n", encoding="utf-8")
    snap = omo_state_resume.collect_resume_snapshot([str(repo)], "c-wip")
    assert snap["workspace_notices"] and snap["workspace_notices"][0]["type"] == "boulder"
    (repo / ".omo" / "boulder.json").write_text(
        json.dumps({"active_plan": ".omo/plans/p.md", "status": "active", "session_ids": ["agy:c-wip"]}),
        encoding="utf-8",
    )
    wip_stop = hook_stop.evaluate_stop({"conversationId": "c-wip", "cwd": str(repo)})
    assert wip_stop.get("decision") == "continue" and "in-progress/blocked" in wip_stop.get("reason", "")


def test_claim_receipt_contractions_negations_structural_cmd_and_lsp_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    for benign in (
        "I didn't run pytest, so I can't say tests pass.",
        "If tests pass, we can merge.",
        "Tests do not pass yet.",
        "10 passed, 2 failures.",
        "All tests pass. I have not run them yet.",
    ):
        assert claim_receipt.extract_claims(benign) == [], f"false positive on: {benign!r}"

    assert claim_receipt.classify_command('git commit -m "fix pytest"') == []
    assert claim_receipt.classify_command('git commit -m "fix ruff lint"') == []
    assert claim_receipt.classify_command("mkdir -p tmp/foo") == []
    assert claim_receipt.classify_command('bash -lc "pytest -q"') == ["test"]
    assert claim_receipt.classify_command("timeout 30 uv run mypy src/") == ["typecheck"]
    assert claim_receipt.classify_command("bun x tsc --noEmit") == ["typecheck"]

    # LSP diagnostics returning errors in transcript must NOT verify "No type errors."
    tr = tmp_path / "tr_lsp.jsonl"
    tr.write_text(
        json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "check"}) + "\n"
        + json.dumps({"step_index": 1, "type": "TOOL_RESULT", "content": "error[pyright] at 10:4: Type mismatch"}) + "\n"
        + json.dumps({"step_index": 2, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "No type errors."}) + "\n",
        encoding="utf-8",
    )
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-lsp-err", "cwd": str(tmp_path), "transcriptPath": str(tr), "stepIdx": 1,
        "toolCall": {"name": "mcp_omo-native_lsp_diagnostics", "args": {"filePath": str(tmp_path / "a.py")}},
    }))
    flagged = claim_receipt.check_stop_claim({"conversationId": "c-lsp-err", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr)})
    assert flagged is not None and "reported diagnostics errors" in flagged["reason"]


def test_tool_updates_single_pass_omo_fleet_agy_omo_defaults_and_os_cache(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import install_tree

    # 1. tool_updates --upgrade omo-ai claude --only win: claude via upgrade_fleet, omo-ai via single deploy_hc_fleet pass
    fleet_tools_seen: list[list[str]] = []
    deploy_seen: list[tuple[bool, list[str] | None]] = []
    monkeypatch.setattr(tool_updates.harness_probe, "find_binary", lambda _n: "/usr/local/bin/hc")
    monkeypatch.setattr(tool_updates_fleet, "upgrade_fleet", lambda tools, include_local=True, only=None: fleet_tools_seen.append(list(tools)) or {"tools_requested": tools, "local": {}, "fleet": [], "errors": []})
    monkeypatch.setattr(tool_updates_fleet, "upgrade_local_tool", lambda t: {"tool": t, "status": "upgraded"})
    monkeypatch.setattr(install_tree, "run_auto_fleet_deploy", lambda _s, upgrade_omo=False, sync_omo_config=False, only=None: deploy_seen.append((upgrade_omo, only)) or {"ran": True, "returncode": 1})
    monkeypatch.setattr(sys, "argv", ["tool_updates.py", "--upgrade", "omo-ai", "claude", "--only", "win"])
    assert tool_updates.main() == 1
    assert fleet_tools_seen == [["claude"]]
    assert deploy_seen == [(True, ["win"])]

    # 2. agy_omo update & config astra default to auto-fleet when hc present, respect --no-fleet
    upd_deploys: list[bool] = []
    monkeypatch.setattr(agy_omo.ea, "find_binary", lambda _n: "/usr/local/bin/hc")
    monkeypatch.setattr(agy_omo.omo_sync, "run_upgrade", lambda: {"mode": "upgrade"})
    monkeypatch.setattr(agy_omo.install_tree, "run_auto_fleet_deploy", lambda _s, upgrade_omo=False: upd_deploys.append(upgrade_omo) or {"ran": True, "returncode": 0})
    assert agy_omo.cmd_update(fleet=None) == 0 and upd_deploys == [True]
    assert agy_omo.cmd_update(fleet=False) == 0 and upd_deploys == [True]

    import hc_fleet_config
    import hot_reload_lanes

    cfg_synced: list[str] = []
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "cfg.jsonc"))
    (tmp_path / "cfg.jsonc").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(hc_fleet_transport, "list_machines", lambda: [{"name": "m1", "state": "connected"}])
    monkeypatch.setattr(hc_fleet_config, "sync_omo_jsonc_remote", lambda m: cfg_synced.append(m) or True)
    monkeypatch.setattr(hot_reload_lanes, "hot_reload_lanes", lambda: {"ok": True})
    assert agy_omo.cmd_config("astra", "off", fleet=None) == 0 and cfg_synced == ["m1"]
    assert agy_omo.cmd_config("astra", "open", fleet=False) == 0 and cfg_synced == ["m1"]
    assert agy_omo.cmd_config("astra", "restrained", fleet=False) == 0 and cfg_synced == ["m1"]

    # 3. hc_fleet_transport.detect_os caches repeated probes & prompt_router uses safe_name
    hc_fleet_transport._REMOTE_OS_CACHE.clear()
    probe_n = {"n": 0}

    def fake_hc(args: list[str], input_bytes: bytes | None = None, timeout: int = 30) -> subprocess.CompletedProcess[bytes]:
        probe_n["n"] += 1
        return subprocess.CompletedProcess(args, 0, b"Darwin\n", b"")

    monkeypatch.setattr(hc_fleet_transport, "run_hc", fake_hc)
    assert hc_fleet_transport.detect_os("mac-box") == "unix"
    assert hc_fleet_transport.detect_os("mac-box") == "unix"
    assert probe_n["n"] == 1

    gl = tmp_path / ".omo" / "ulw-loop" / "a_b"
    gl.mkdir(parents=True)
    (gl / "goals.json").write_text(json.dumps({"driverStatus": "active"}), encoding="utf-8")
    assert prompt_router._has_running_goal_loop("a//b", [str(tmp_path)]) is True
