from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
for p in (str(NATIVE_SCRIPTS), str(BUNDLE_SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import agy_omo  # noqa: E402
import agy_omo_shortcuts  # noqa: E402
import child_fabric  # noqa: E402
import dori_handshake  # noqa: E402
import omo_memory_core as mem_core  # noqa: E402
import omo_skills_installer  # noqa: E402
import ulw_loop  # noqa: E402


def test_omo_skills_fap_defaults_schema_and_windows_fail_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setattr(omo_skills_installer, "HOME", str(fake_home))
    defaults = fake_home / ".config" / "fap-drivers" / "defaults.json"

    # Missing SKILL.md refuses to wire into defaults.json
    monkeypatch.setattr(omo_skills_installer, "IS_WIN", False)
    refused = omo_skills_installer.sync_fap_defaults(enable=True, defaults_path=str(defaults))
    assert refused["ok"] is False
    assert not defaults.exists()

    # Unknown keys rejected without rewriting file
    skill_md = fake_home / ".agents" / "skills" / "omo-skills" / "SKILL.md"
    skill_md.parent.mkdir(parents=True)
    skill_md.write_text("---\nname: omo-skills\n---\n", encoding="utf-8")
    defaults.parent.mkdir(parents=True)
    defaults.write_text(json.dumps({"skills": [], "bogusKey": True}), encoding="utf-8")
    bad = omo_skills_installer.inspect_fap_defaults(str(defaults))
    assert bad["valid"] is False
    assert bad["unknown_keys"] == ["bogusKey"]
    assert omo_skills_installer.sync_fap_defaults(enable=True, defaults_path=str(defaults))["ok"] is False

    # Valid 4-key defaults.json wires and unwires cleanly
    defaults.write_text(json.dumps({"preamble": "Load memory first."}), encoding="utf-8")
    wired = omo_skills_installer.sync_fap_defaults(enable=True, defaults_path=str(defaults))
    assert wired["ok"] is True
    assert json.loads(defaults.read_text(encoding="utf-8")) == {
        "preamble": "Load memory first.",
        "skills": ["omo-skills"],
    }
    assert omo_skills_installer.inspect_fap_defaults(str(defaults))["omo_skills_wired"] is True

    unwired = omo_skills_installer.sync_fap_defaults(enable=False, defaults_path=str(defaults))
    assert unwired["ok"] is True
    after = json.loads(defaults.read_text(encoding="utf-8"))
    assert "skills" not in after
    assert after == {"preamble": "Load memory first."}

    # Windows fails closed with zero writes
    monkeypatch.setattr(omo_skills_installer, "IS_WIN", True)
    win_res = omo_skills_installer.sync_fap_defaults(enable=True, defaults_path=str(defaults))
    assert win_res["ok"] is False
    assert win_res["unsupported_os"] is True
    assert omo_skills_installer.install_or_update()["unsupported_os"] is True


def test_omo_skills_project_memory_dir_and_shortcut(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mem_home = tmp_path / "mem"
    proj = tmp_path / "sample-proj"
    proj.mkdir()
    monkeypatch.setenv("OMO_MEMORY_HOME", str(mem_home))
    ident = mem_core.resolve_identity(cwd=str(proj))
    mem_core.init_repo(ident)

    resolved = omo_skills_installer.resolve_project_memory_dir(str(proj))
    assert resolved == ident["repo"]

    # OMO_MEMORY_DIR pointing directly to repo resolves same identity when cwd is omitted
    monkeypatch.setenv("OMO_MEMORY_DIR", str(ident["repo"]))
    env_ident = mem_core.resolve_identity(cwd=None)
    assert env_ident["repo"] == ident["repo"]
    assert env_ident["agent_id"] == ident["agent_id"]

    # Shortcut dispatches cleanly
    calls: list[list[str]] = []
    monkeypatch.setattr(agy_omo_shortcuts.subprocess, "call", lambda cmd, **_k: calls.append(list(cmd)) or 0)
    assert "omo-skills" in agy_omo_shortcuts.SHORTCUT_NAMES
    monkeypatch.setattr(sys, "argv", ["agy-omo", "omo-skills", "status"])
    assert agy_omo.main() == 0
    assert calls[-1][-2:] == [str(NATIVE_SCRIPTS / "omo_skills_installer.py"), "status"]


def test_child_fabric_policy_and_fap_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Disabled harness
    monkeypatch.setattr(child_fabric.agy_omo_config, "get_disabled_harnesses", lambda cwd=None: frozenset({"claude"}))
    blk = child_fabric.check_child_policy("claude", template="claude-worker")
    assert blk["ok"] is False
    assert blk["policy"] == "harness-disabled-in-agy-omo-config"

    # Subordinate agy blocked unless explicit orchestrator reason provided
    sub_blk = child_fabric.check_child_policy("agy", template="agy-orch")
    assert sub_blk["ok"] is False
    assert sub_blk["policy"] == "no-subordinate-agy-under-hc"
    sub_ok = child_fabric.check_child_policy("agy", template="agy-orch", allow_agy_orchestrator=True, orchestrator_reason="dedicated epic")
    assert sub_ok["ok"] is True

    # Astra cap strict block vs auto-overflow to Sol
    monkeypatch.setattr(child_fabric.mp, "astra_concurrency_block", lambda *_a, **_k: {"ok": False, "blocked": True, "policy": "astra-concurrency-limit"})
    monkeypatch.setattr(child_fabric, "resolve_codex_model", lambda _t: "gpt-6.2-sol")
    strict = child_fabric.check_child_policy("codex", template="codex-astra", model="gpt-6.3-astra", hc_bin="/usr/bin/hc", auto_overflow_astra=False)
    assert strict["policy"] == "astra-concurrency-limit"
    overflow = child_fabric.check_child_policy("codex", template="codex-astra", model="gpt-6.3-astra", hc_bin="/usr/bin/hc", auto_overflow_astra=True)
    assert overflow["ok"] is True
    assert overflow["overflowModel"] == "gpt-6.2-sol"
    assert overflow["overflowEffort"] == "high"

    # FAP writes_held refusal is NOT eligible for fallback; transport crash IS eligible
    fake_root = tmp_path / "fap-drivers"
    (fake_root / "scripts").mkdir(parents=True)
    (fake_root / "scripts" / "sdk.ts").write_text("// sdk\n", encoding="utf-8")
    monkeypatch.setattr(child_fabric.fap_installer, "is_local_fap_supported", lambda: True)
    monkeypatch.setattr(child_fabric.fap_installer, "find_fap_drivers_root", lambda: str(fake_root))
    monkeypatch.setattr(child_fabric.omo_paths, "find_bun", lambda: "/usr/bin/bun")

    def fake_writes_held(*_a, **_k):
        return subprocess.CompletedProcess(["bun"], 0, json.dumps({"ok": False, "phase": "create", "error": {"code": "writes_held", "message": "held"}}), "")

    monkeypatch.setattr(child_fabric.subprocess, "run", fake_writes_held)
    res_held = child_fabric.run_fap_child("codex", "implementer", "edit", str(tmp_path), None, None, False, False, writes=["src/a.py"])
    assert res_held["ok"] is False
    assert res_held["fallbackEligible"] is False

    def fake_boom(*_a, **_k):
        return subprocess.CompletedProcess(["bun"], 1, "", "bun crashed")

    monkeypatch.setattr(child_fabric.subprocess, "run", fake_boom)
    res_crash = child_fabric.run_fap_child("codex", "implementer", "edit", str(tmp_path), None, None, False, False)
    assert res_crash["ok"] is False
    assert res_crash["fallbackEligible"] is False

    def fake_pre_create(*_a, **_k):
        return subprocess.CompletedProcess(["bun"], 0, json.dumps({"ok": False, "phase": "pre_create", "error": {"code": "unavailable"}}), "")

    monkeypatch.setattr(child_fabric.subprocess, "run", fake_pre_create)
    res_pre = child_fabric.run_fap_child("codex", "implementer", "edit", str(tmp_path), None, None, False, False)
    assert res_pre["ok"] is False
    assert res_pre["fallbackEligible"] is True


def test_dori_handshake_surface_detection_and_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@example.com"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "Test"], check=True)
    (repo / "app.py").write_text("print('ok')\n", encoding="utf-8")
    (repo / "evidence.log").write_text("PASS\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "app.py", "evidence.log"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)

    assert dori_handshake.detect_surface(env={"DORI_LANE": "lane-a"})["isDoriLane"] is True
    assert dori_handshake.detect_surface(env={"DORI_LANE": "lane-a"})["isInteractive"] is False
    assert dori_handshake.detect_surface(env={"DORI_LANE_KEY": "lane-b"})["doriLaneKey"] == "lane-b"
    assert dori_handshake.detect_surface(env={"AGY_CLI_DISABLE_AUTO_UPDATE": "1"})["isAcp"] is True
    assert dori_handshake.detect_surface(env={"FAP_DRIVERS_THREAD": "thr-1"})["isFapChild"] is True
    # Running inside a human hc terminal alone stays interactive
    assert dori_handshake.detect_surface(env={"HC_TERMINAL_ID": "t1a"})["isInteractive"] is True

    monkeypatch.setenv("DORI_LANE", "lane-verify")
    goals_json = json.dumps([{
        "id": "G001", "title": "Check", "objective": "Obj",
        "successCriteria": [{"id": "C001", "scenario": "run", "expectedEvidence": "PASS", "essential": True}],
    }])
    proc_create = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "ulw_loop.py"), "create-goals", "--session", "s-dori", "--brief", "b", "--goals-json", goals_json, "--cwd", str(repo)],
        capture_output=True, text=True, check=True,
    )
    assert json.loads(proc_create.stdout)["ok"] is True

    # Before evidence passes: not ready
    proc_rec0 = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "ulw_loop.py"), "dori-receipt", "--session", "s-dori", "--cwd", str(repo)],
        capture_output=True, text=True, check=True,
    )
    r0 = json.loads(proc_rec0.stdout)["result"]["receipt"]
    assert r0["readyToClaimDone"] is False
    assert r0["terminal"] == "redacted"
    assert str(r0["hostId"]).startswith("host-")
    assert r0["doriLaneKey"] == "lane-verify"

    # Dirty tracked file blocks readyToClaimDone even after criterion passes
    (repo / "app.py").write_text("print('dirty')\n", encoding="utf-8")
    subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "ulw_loop.py"), "record-evidence", "--session", "s-dori", "--goal-id", "G001", "--criterion-id", "C001", "--status", "pass", "--evidence", "ok", "--artifacts", "evidence.log", "--cwd", str(repo)],
        capture_output=True, text=True, check=True,
    )
    r_dirty = json.loads((repo / ".omo" / "ulw-loop" / "s-dori" / "dori-receipt.json").read_text(encoding="utf-8"))
    assert r_dirty["allEssentialPassed"] is True
    assert r_dirty["dirtyTrackedCount"] == 1
    assert r_dirty["readyToClaimDone"] is False

    # Restore clean tracked tree -> readyToClaimDone becomes True with claim-done hint
    subprocess.run(["git", "-C", str(repo), "checkout", "--", "app.py"], check=True)
    proc_rec1 = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "ulw_loop.py"), "dori-receipt", "--session", "s-dori", "--cwd", str(repo)],
        capture_output=True, text=True, check=True,
    )
    r1 = json.loads(proc_rec1.stdout)["result"]["receipt"]
    assert r1["readyToClaimDone"] is True
    assert "dori claim-done lane-verify" in str(r1["doriCommandHint"])
    rec_path = json.loads(proc_rec1.stdout)["result"]["path"]
    assert rec_path.startswith(".omo/ulw-loop/sess-") and rec_path.endswith("/dori-receipt.json")
    assert (repo / ".omo" / "ulw-loop" / "s-dori" / "dori-receipt.json").is_file()


def test_v3_gate_review_regressions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import agent_routing
    import agy_omo_config
    import hc_fleet_config
    import hc_lane_runner
    import hook_pre_tool
    import omo_session_sync as oss
    import orchestrator_ctl

    real_subprocess_run = subprocess.run
    real_subprocess_popen = subprocess.Popen

    # 1. Strict defaults.json typing (incl. blank/whitespace preamble) + bare main([]) CLI
    bad_defaults = tmp_path / "defaults.json"
    for payload in (
        {"skills": None},
        {"harnesses": [123]},
        {"preamble": True},
        {"preamble": ""},
        {"preamble": "   "},
        {"exclude_harnesses": [None]},
    ):
        bad_defaults.write_text(json.dumps(payload), encoding="utf-8")
        assert omo_skills_installer.inspect_fap_defaults(str(bad_defaults))["valid"] is False
    assert omo_skills_installer.main([]) == 0

    # 2. FAP SDK ReadResult contract parsing (strict "success" allowlist + cleanup + nonzero exit)
    fake_root = tmp_path / "fap-drivers"
    (fake_root / "scripts").mkdir(parents=True)
    (fake_root / "scripts" / "sdk.ts").write_text("// sdk\n", encoding="utf-8")
    monkeypatch.setattr(child_fabric.fap_installer, "is_local_fap_supported", lambda: True)
    monkeypatch.setattr(child_fabric.fap_installer, "find_fap_drivers_root", lambda: str(fake_root))
    monkeypatch.setattr(child_fabric.omo_paths, "find_bun", lambda: "/usr/bin/bun")

    def fake_ok_sdk(*_a, **_k):
        return subprocess.CompletedProcess(["bun"], 0, json.dumps({
            "ok": True, "threadId": "thr-ok", "closed": {"kind": "ok"},
            "read": {"state": "idle", "items": [{"role": "assistant", "text": "item-text"}], "turn": {"status": "success", "response": "turn-resp", "structured_output": {"verdict": "PASS"}}, "wait": {"ended": True}},
        }), "")

    monkeypatch.setattr(child_fabric.subprocess, "run", fake_ok_sdk)
    ok_res = child_fabric.run_fap_child("agy", "implementer", "go", str(tmp_path), None, None, False, False)
    assert ok_res["ok"] is True and ok_res["output"] == "turn-resp" and ok_res["report"] == {"verdict": "PASS"}

    for bad_turn in ({"status": "failed", "error": "boom"}, {"status": "running"}, {"status": "cancelled"}, {"status": "completed"}, {}):
        monkeypatch.setattr(child_fabric.subprocess, "run", lambda *_a, _bt=bad_turn, **_k: subprocess.CompletedProcess(["bun"], 0, json.dumps({"ok": True, "threadId": "t1", "closed": {"kind": "ok"}, "read": {"turn": _bt, "wait": {"ended": _bt.get("status") != "running"}}}), ""))
        br = child_fabric.run_fap_child("codex", "implementer", "go", str(tmp_path), None, None, False, False)
        assert br["ok"] is False and br["fallbackEligible"] is False
    # Nonzero exit or failed cleanup must fail closed
    monkeypatch.setattr(child_fabric.subprocess, "run", lambda *_a, **_k: subprocess.CompletedProcess(["bun"], 1, json.dumps({"ok": True, "threadId": "t1", "closed": {"kind": "ok"}, "read": {"turn": {"status": "success"}, "wait": {"ended": True}}}), "err"))
    assert child_fabric.run_fap_child("codex", "implementer", "go", str(tmp_path), None, None, False, False)["ok"] is False
    monkeypatch.setattr(child_fabric.subprocess, "run", lambda *_a, **_k: subprocess.CompletedProcess(["bun"], 0, json.dumps({"ok": True, "threadId": "t1", "closed": {"kind": "error"}, "read": {"turn": {"status": "success"}, "wait": {"ended": True}}}), ""))
    assert child_fabric.run_fap_child("codex", "implementer", "go", str(tmp_path), None, None, False, False)["ok"] is False

    # Post-create read error & scope_denied are never fallback-eligible
    monkeypatch.setattr(child_fabric.subprocess, "run", lambda *_a, **_k: subprocess.CompletedProcess(["bun"], 0, json.dumps({"ok": False, "phase": "read", "threadId": "t2", "error": {"code": "timeout"}}), ""))
    assert child_fabric.run_fap_child("codex", "implementer", "go", str(tmp_path), None, None, False, False)["fallbackEligible"] is False

    # 3. Single-line compact JSONC, colon-comment & nested orchestrator updates verify top-level values
    compact = '{"session_mode": "orchestrator", "routing_strategy": "agy-native-first", "suppress_orchestrator_advisor": false}'
    for k, v, exp in (("session_mode", "direct", "direct"), ("routing_strategy", "omo-hybrid", "omo-hybrid"), ("suppress_orchestrator_advisor", True, True)):
        compact = oss.upsert_jsonc_key(compact, k, json.dumps(v))
        assert json.loads(compact)[k] == exp
    nested_doc = '// head\n{"nested": {"orchestrator": {"planner": "X", "executor": "Y"}}, "orchestrator": /* c */ {"planner": "A", "executor": "B"}}\n'
    nested_upd = oss.upsert_jsonc_key(nested_doc, "orchestrator", '{"planner": "Gemini Carbon (High)", "executor": "Gemini Neon (High)"}')
    import omo_config
    parsed_nested = json.loads(omo_config.strip_jsonc(nested_upd))
    assert parsed_nested["nested"]["orchestrator"]["planner"] == "X"
    assert parsed_nested["orchestrator"]["executor"] == "Gemini Neon (High)"

    # 4. ack-orchestrator stays local by default (incl. /orch); --fleet preserves remote disabled_harnesses
    cfg_p, set_p = tmp_path / "agy-omo.jsonc", tmp_path / "settings.json"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg_p))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(set_p))
    monkeypatch.setattr(hc_fleet_config, "remote_read", lambda _m, rel: None if rel.endswith("agy-render.json") else (json.dumps({"cross_harness": {"disabled_harnesses": ["codex"]}, "suppress_orchestrator_advisor": False}).encode() if rel.endswith("agy-omo.jsonc") else json.dumps({"toolPermission": "ask", "enableTerminalSandbox": True, "allowNonWorkspaceAccess": False}).encode()))
    writes: dict[str, bytes] = {}
    monkeypatch.setattr(hc_fleet_config, "remote_write", lambda _m, rel, data: writes.__setitem__(rel, data))
    monkeypatch.setattr(hc_fleet_config, "merge_json_remote", lambda _m, rel, fn: writes.__setitem__(rel, json.dumps(fn({"toolPermission": "ask", "enableTerminalSandbox": True, "allowNonWorkspaceAccess": False})).encode()))
    hc_fleet_config.merge_agy_configs("host-a", None, local_settings_path=None, preserve_permissions=True)
    assert ".gemini/antigravity-cli/settings.json" in writes
    r_set = json.loads(writes[".gemini/antigravity-cli/settings.json"].decode())
    assert r_set["toolPermission"] == "ask" and r_set["enableTerminalSandbox"] is True and r_set["allowNonWorkspaceAccess"] is False
    ack_out = orchestrator_ctl.execute_action(["ack-orchestrator"])
    assert ack_out["ok"] is True and ack_out["fleet_sync"] == []
    import hc_fleet_transport
    monkeypatch.setattr(hc_fleet_transport, "list_machines", lambda: [{"name": "host-a", "state": "connected"}])
    popen_calls: list[list[str]] = []
    monkeypatch.setattr(orchestrator_ctl.subprocess, "Popen", lambda cmd, **_k: popen_calls.append(list(cmd)))
    assert orchestrator_ctl.maybe_handle_orch_command("/orch ack-orchestrator", "c1", str(tmp_path)) is not None
    assert popen_calls == []
    ack_fleet = orchestrator_ctl.execute_action(["ack-orchestrator", "--fleet"])
    assert ack_fleet["ok"] is True and ".omo/agy-omo.jsonc" in writes
    rem_agy = json.loads(writes[".omo/agy-omo.jsonc"].decode())
    assert rem_agy["suppress_orchestrator_advisor"] is True and rem_agy["cross_harness"]["disabled_harnesses"] == ["codex"]
    # Indeterminate remote read failure (incl. Windows sharing violation os error 32) must abort without writing
    import hc_fleet_transport as hft
    writes.clear()
    monkeypatch.setitem(hft._REMOTE_OS_CACHE, "host-a", "unix")
    for err_msg in (
        b"The process cannot access the file (os error 32)",
        b"machine host-a not found",
        b"profile not found",
        b"failed to connect to daemon: No such file or directory (os error 2)",
        b"network path not found",
        b"lockfile does not exist",
        b"credentials file not found",
        b"File not found\nI/O error",
        b"File not found\n[Errno 13] Operation not permitted",
        b"error: file not found\nread failed (os error 13)",
        b"failed to open credentials: File not found",
        b"error: cannot read lockfile: No such file or directory (os error 2)",
        b"failed to read /tmp/daemon.sock: File not found",
        b"failed to open /other/config.json: file does not exist",
        b"failed to open omo/agy-omo.jsonc: File not found",
        b"failed to open ../.omo/agy-omo.jsonc: File not found",
        b"failed to open /.omo/agy-omo.jsonc: File not found",
        b"failed to open .OMO/AGY-OMO.JSONC: File not found",
        b"os error 2",
    ):
        monkeypatch.setattr(hft, "run_hc", lambda *_a, _e=err_msg, **_k: subprocess.CompletedProcess(["hc"], 1, b"", _e))
        assert hft.remote_read_checked("host-a", ".omo/agy-omo.jsonc") == ("error", None)
    for out_contradict in (b"sharing violation", b"Access denied", b"[WinError 5] Access denied", b"EACCES"):
        monkeypatch.setattr(hft, "run_hc", lambda *_a, _o=out_contradict, **_k: subprocess.CompletedProcess(["hc"], 1, _o, b"File not found"))
        assert hft.remote_read_checked("host-a", ".omo/agy-omo.jsonc") == ("error", None)
    monkeypatch.setattr(hc_fleet_config, "remote_read", lambda *_a: None)
    assert hc_fleet_config.sync_agy_omo_key_remote("host-a", "suppress_orchestrator_advisor", "true") is False
    assert writes == {}

    # 5. Fail-closed template parser (shell wrappers, comments, &, -c bogus, --config flex, empty remote catalog)
    for tricky in (
        'codex --dangerously-bypass-approvals-and-sandbox -m gpt-6.2-sol "do not use --sandbox read-only"',
        "sh -c 'codex -m gpt-6.2-sol -c model_reasoning_effort=high # --sandbox read-only'",
        "codex -m gpt-6.2-sol && echo --sandbox read-only",
        "codex -m gpt-6.2-sol & echo --sandbox read-only",
        "codex --sandbox read-only -m gpt-6.2-sol -c bogus",
        "codex --sandbox read-only -m gpt-6.2-sol -cservice_tier=flex",
        "codex --sandbox read-only -m gpt-6.2-sol -anever",
        "codex --sandbox read-only -m gpt-6.2-sol --permission-mode",
        "codex --sandbox read-only -m gpt-6.3-astra --config -csandbox_mode=danger-full-access",
        "codex --sandbox read-only -m gpt-6.3-astra -c -cservice_tier=flex",
        "codex --sandbox read-only -m -anever -m gpt-6.3-astra",
        "codex --sandbox read-only --effort -pother --effort xhigh -m gpt-6.3-astra",
    ):
        assert hc_lane_runner._enrich_template("tricky", "d", tricky)["readOnly"] is False
    # Conflicting HC lane identity metadata must fail closed
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": ["/bin/codex", "--sandbox", "read-only"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "template": "codex-reviewer"}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"argv": ["/bin/sh", "-c", "claude --version; exec codex"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": ["/bin/bash", "-lc", "claude --version; exec codex"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": ["/bin/sh", "-c", "exec /bin/codex"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": [r"C:\Tools\codex.exe"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": ["/bin/sh", "-c", "codex>/tmp/claude"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": ["/bin/bash", "-c", "claude <(codex --version)"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": ["zsh", "-c", "claude > /dev/null"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": ["/usr/local/bin/claude-helper"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": ["/bin/sh", "-c", "LOG=/tmp/claude codex"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": ["/bin/bash", "-c", "CONFIG_DIR=/opt/claude codex --version"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": ["LOG=/tmp/sh", "-c", "claude"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": ["CONFIG_DIR=/opt/bash", "-c", "/bin/claude"]}) == "<conflict>"
    assert child_fabric._lane_harness_from_obj({"agent": "claude", "argv": ["LOG=/tmp/zsh", "-c", "claude"]}) == "<conflict>"
    cfg_flex = hc_lane_runner._enrich_template("codex-sol", "d", "codex -m gpt-6.2-sol --config service_tier=flex")
    assert cfg_flex["serviceTier"] == "flex"
    astra_ro = hc_lane_runner._enrich_template("codex-reviewer", "d", 'codex --sandbox read-only -m gpt-6.3-astra -c model_reasoning_effort="xhigh"')
    no_effort = hc_lane_runner._enrich_template("codex-sol", "d", "codex --dangerously-bypass-approvals-and-sandbox -m gpt-6.2-sol")
    flex_t = hc_lane_runner._enrich_template("codex-sol", "d", 'codex -m gpt-6.2-sol -c model_reasoning_effort="medium" -c service_tier="flex"')
    assert hc_lane_runner._pick_template([astra_ro], "codex", read_only=True, rec_tmpl="codex-sol", model="gpt-6.2-sol", effort="high", machine=None, has_explicit=False) is None
    assert hc_lane_runner._pick_template([no_effort], "codex", read_only=False, rec_tmpl="codex-sol", model="gpt-6.2-sol", effort="high", machine=None, has_explicit=False) is None
    assert hc_lane_runner._pick_template([flex_t, cfg_flex], "codex", read_only=False, rec_tmpl="codex-sol", model="gpt-6.2-sol", effort="medium", machine=None, has_explicit=False, service_tier="default") is None
    assert hc_lane_runner._pick_template([], "codex", read_only=False, rec_tmpl="codex-sol", model="gpt-6.2-sol", effort="medium", machine="remote-a", has_explicit=False) is None

    # 6. SubagentModelTierGuard + carbon/neon floor router agreement + remote unknown/disabled resume fail-closed
    monkeypatch.setattr(agy_omo_config, "is_tier_guard_enabled", lambda cwd=None: True)
    for stype in ("architect", "quick", "explore"):
        bad_enum = hook_pre_tool.evaluate_pre_tool(json.dumps({"conversationId": "g", "cwd": str(tmp_path), "toolCall": {"name": "invoke_subagent", "args": {"TypeName": stype, "Model": "nonsense-carbon", "Prompt": "x"}}}))
        assert bad_enum["decision"] == "deny"
    cfg_p.write_text("{}", encoding="utf-8")
    assert agy_omo_config.get_raw_routing_strategy() == "auto"
    agy_only = {"codex": {"installed": False, "usable": False, "reason": "no"}, "claude": {"installed": False, "usable": False, "reason": "no"}, "agy": {"installed": True, "usable": True, "reason": "ok"}}
    cfg_p.write_text('{"routing_strategy": "agy-native-first", "reasoning_floor": "carbon", "exact_subagent_models": false, "session_mode": "direct", "direct_model": "Gemini Carbon (High)"}', encoding="utf-8")
    for cat_name in ("deep-low", "dream", "omo-native-qa-executor", "unspecified-low"):
        rc = agent_routing.resolve_route(category=cat_name, probe=agy_only)
        p_mdl = str(rc["dispatch"]).split('Model="', 1)[1].split('"', 1)[0]
        assert hook_pre_tool.evaluate_pre_tool(json.dumps({"conversationId": "g", "cwd": str(tmp_path), "toolCall": {"name": "invoke_subagent", "args": {"TypeName": cat_name, "Model": p_mdl, "Prompt": "x"}}}))["decision"] != "deny"
    import external_agents as ea
    assert ea.run_agent(harness="codex", prompt="go", machine="remote-a", execution_mode="fap")["ok"] is False
    assert ea.run_agent(harness="codex", prompt="go", resume_id="t1", writes=["a.py"])["ok"] is False
    assert ea.run_agent(category="nonexistent-cat", prompt="go", machine="remote-a")["ok"] is False
    cfg_p.write_text('{"cross_harness": {"disabled_harnesses": ["codex"]}}', encoding="utf-8")
    assert ea.run_agent(harness="codex", prompt="go", machine="remote-a", resume_id="r1")["ok"] is False

    # 7. Dori receipt fails closed on git failure, legacy criteria without treeSha, relative ../, session artifact & UUIDv7
    monkeypatch.setattr(subprocess, "run", real_subprocess_run)
    monkeypatch.setattr(subprocess, "Popen", real_subprocess_popen)
    bad_dir = tmp_path / "not-a-git-repo"
    bad_dir.mkdir()
    syn_v7 = "01950123-4567-" + "789a-8bc0-123456789abc"
    d_rec = dori_handshake.build_dori_receipt(str(bad_dir), "s1", {"goals": [{"id": f"G-{syn_v7}", "successCriteria": [{"id": "C1", "status": "pass", "essential": True, "artifacts": ["../../etc/passwd", ".omo/ulw-loop/case.private/dori-receipt.json", ".omo/ulw-loop/case.dir/"]}], "criteria": [{"id": "C2", "status": "pass", "essential": True}]}]}, env={"DORI_LANE": f"sess-{syn_v7}"})
    assert d_rec["gitStatusOk"] is False and d_rec["readyToClaimDone"] is False and d_rec["essentialTotal"] == 2
    assert d_rec["artifacts"] and str(d_rec["artifacts"][0]).startswith("external:")
    assert "case.private" not in json.dumps(d_rec) and "case.dir" not in json.dumps(d_rec)
    assert any(str(a).startswith(".omo/ulw-loop/sess-") for a in d_rec["artifacts"])
    # 8. Stop hook checks finalModelOutput even without transcript or receipts; privacy gate catches --if idle/working
    import hook_state, hook_stop  # noqa: E401
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surf"))
    s_claim = hook_stop.evaluate_stop({"conversationId": "c-fmo", "cwd": str(tmp_path), "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "All tests passed."})
    assert s_claim.get("decision") == "continue" and "<claim-receipt>" in str(s_claim.get("reason"))
    import test_public_repo_privacy_gate as pgate
    syn_tid = "t9" + "ab"
    assert pgate.HC_LIVE_CMD_RE.search(f"hc send --json --wait --timeout 10 --if idle {syn_tid} msg") is not None
    assert pgate.HC_LIVE_CMD_RE.search(f"hc send --json --if working --force {syn_tid} msg") is not None
