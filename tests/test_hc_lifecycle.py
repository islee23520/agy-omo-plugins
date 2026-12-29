"""Tests for 3-layer `hc` child-lane lifecycle & zombie/orphan prevention (`hc_lifecycle`)."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_omo_shortcuts  # noqa: E402
import hc_lane_runner  # noqa: E402
import hc_lanes  # noqa: E402
import hc_lifecycle  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_owned_lanes(monkeypatch: pytest.MonkeyPatch) -> None:
    hc_lifecycle.cleanup_owned_lanes(hc_bin="/nonexistent-hc")
    for k in ("HERDR_TERMINAL", "HC_TERMINAL", "DORI_TERMINAL"):
        monkeypatch.delenv(k, raising=False)


def test_resolve_parent_terminal_precedence_and_ambiguity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    proj = tmp_path / "proj"
    proj.mkdir()

    # 1) Env var wins (and ignores remote machine/addr values)
    monkeypatch.setenv("HERDR_TERMINAL", "peer/term-remote")
    monkeypatch.setenv("HC_TERMINAL", "term-env")
    assert hc_lifecycle.resolve_parent_terminal("/fake/hc", cwd=str(proj)) == "term-env"
    monkeypatch.delenv("HERDR_TERMINAL")
    monkeypatch.delenv("HC_TERMINAL")

    # 2) Ancestor PID match via hc get --json
    monkeypatch.setattr(hc_lifecycle, "_ancestor_pids", lambda: [500, 400, 300])
    def fake_hc_pid(_bin: str, args: List[str], timeout: int = 10) -> Tuple[int, Dict[str, object], str]:
        if args == ["ls", "--json"]:
            return 0, {"terminals": [{"address": "term-pid", "state": "live", "agent": "antigravity", "cwd": str(proj)}, {"address": "peer/term-pid-rem", "state": "live"}]}, ""
        if args == ["get", "--json", "term-pid"]:
            return 0, {"address": "term-pid", "pid": 999, "foreground": {"pid": 400}}, ""
        return 1, {}, "err"

    monkeypatch.setattr(hc_lifecycle, "_run_hc_json", fake_hc_pid)
    assert hc_lifecycle.resolve_parent_terminal("/fake/hc", cwd=str(proj)) == "term-pid"

    # 3) Unambiguous single antigravity terminal matching cwd (hub daemon case: no PID match)
    monkeypatch.setattr(hc_lifecycle, "_ancestor_pids", lambda: [9001])
    def fake_hc_cwd(_bin: str, args: List[str], timeout: int = 10) -> Tuple[int, Dict[str, object], str]:
        if args == ["ls", "--json"]:
            return 0, {"terminals": [
                {"address": "term-cwd-agy", "state": "live", "agent": "antigravity", "cwd": str(proj), "status": "idle"},
                {"address": "term-cwd-cdx", "state": "live", "agent": "codex", "cwd": str(proj), "status": "working"},
            ]}, ""
        return 0, {"address": args[-1], "pid": 111}, ""

    monkeypatch.setattr(hc_lifecycle, "_run_hc_json", fake_hc_cwd)
    assert hc_lifecycle.resolve_parent_terminal("/fake/hc", cwd=str(proj)) == "term-cwd-agy"

    # 4) Two antigravity terminals in same cwd: single working (dict status) resolves; two working returns None
    def fake_hc_one_working(_bin: str, args: List[str], timeout: int = 10) -> Tuple[int, Dict[str, object], str]:
        if args == ["ls", "--json"]:
            return 0, {"terminals": [
                {"address": "term-idle", "state": "live", "agent": "antigravity", "cwd": str(proj), "status": "idle"},
                {"address": "term-work", "state": "live", "agent": "antigravity", "cwd": str(proj), "status": {"state": "working"}},
            ]}, ""
        return 0, {"address": args[-1], "pid": 111}, ""

    monkeypatch.setattr(hc_lifecycle, "_run_hc_json", fake_hc_one_working)
    assert hc_lifecycle.resolve_parent_terminal("/fake/hc", cwd=str(proj)) == "term-work"

    def fake_hc_ambiguous(_bin: str, args: List[str], timeout: int = 10) -> Tuple[int, Dict[str, object], str]:
        if args == ["ls", "--json"]:
            return 0, {"terminals": [
                {"address": "term-amb-1", "state": "live", "agent": "antigravity", "cwd": str(proj), "status": "working"},
                {"address": "term-amb-2", "state": "live", "agent": "antigravity", "cwd": str(proj), "status": "working"},
            ]}, ""
        return 0, {"address": args[-1], "pid": 111}, ""

    monkeypatch.setattr(hc_lifecycle, "_run_hc_json", fake_hc_ambiguous)
    assert hc_lifecycle.resolve_parent_terminal("/fake/hc", cwd=str(proj)) is None


def test_build_spawn_flags_local_remote_and_outlive(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hc_lifecycle, "resolve_parent_terminal", lambda _b, cwd=None: "term-parent")
    monkeypatch.setattr(hc_lifecycle.dori_handshake, "anonymize_host", lambda: "host-deadbeef")

    flags, parent = hc_lifecycle.build_spawn_flags("/fake/hc", cwd="/repo", target_machine=None, outlive_parent=False, conv_id="conv_123!@#")
    assert parent == "term-parent"
    assert "--parent" in flags and flags[flags.index("--parent") + 1] == "term-parent"
    assert "--outlive-parent" not in flags
    assert "omo_owner=agy-omo" in flags
    assert "omo_origin_host=host-deadbeef" in flags
    assert f"omo_mcp_pid={os.getpid()}" in flags
    assert "omo_parent=term-parent" in flags
    assert "omo_conv=conv_123" in flags

    out_flags, out_parent = hc_lifecycle.build_spawn_flags("/fake/hc", cwd="/repo", outlive_parent=True)
    assert out_parent is None
    assert "--outlive-parent" in out_flags
    assert "--parent" not in out_flags
    assert "omo_outlive=1" in out_flags

    rem_flags, rem_parent = hc_lifecycle.build_spawn_flags("/fake/hc", cwd="/repo", target_machine="peer-box", outlive_parent=False)
    assert rem_parent is None
    assert "--parent" not in rem_flags
    assert "omo_owner=agy-omo" in rem_flags
    assert "omo_origin_host=host-deadbeef" in rem_flags


def test_owned_lane_tracker_idempotent_cleanup_and_truthful_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: List[List[str]] = []

    def fake_run(_bin: str, args: List[str], timeout: int = 10) -> Tuple[int, Dict[str, object], str]:
        calls.append(args)
        if args[-1] == "tbad":
            return 1, {"ok": False}, "permission denied"
        return 0, {"ok": True}, ""

    monkeypatch.setattr(hc_lifecycle, "_run_hc_json", fake_run)
    monkeypatch.setattr(hc_lifecycle.hook_state, "update_hc_lane_state", lambda *a, **kw: None)

    hc_lifecycle.register_owned_lane("t1", outlive=False)
    hc_lifecycle.register_owned_lane("t2", outlive=True)
    hc_lifecycle.register_owned_lane("tbad", outlive=False)
    assert hc_lifecycle.list_owned_lanes() == ["t1", "tbad"]

    res1 = hc_lifecycle.cleanup_owned_lanes(hc_bin="/fake/hc")
    assert res1["ok"] is False
    assert res1["cleaned"] == ["t1"]
    assert res1["failed"] == ["tbad"]
    assert any(c == ["kill", "--json", "t1"] for c in calls)
    assert any(c == ["rm", "--json", "t1"] for c in calls)

    # Idempotent second call sees drained set and makes zero extra hc calls
    prev_len = len(calls)
    res2 = hc_lifecycle.cleanup_owned_lanes(hc_bin="/fake/hc")
    assert res2 == {"ok": True, "cleaned": [], "failed": []}
    assert len(calls) == prev_len


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell fake hc binary test")
def test_mcp_serve_stdio_eof_triggers_cleanup_owned_lanes(tmp_path: Path) -> None:
    log_file = tmp_path / "hc_calls.log"
    fake_hc = tmp_path / "hc"
    fake_hc.write_text(
        f"#!/bin/sh\necho \"$@\" >> {str(log_file)!r}\necho '{{\"ok\": true}}'\n",
        encoding="utf-8",
    )
    fake_hc.chmod(fake_hc.stat().st_mode | stat.S_IEXEC)

    driver = (
        f"import sys; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); "
        "import hc_lifecycle, mcp_jsonrpc_server as rpc; "
        f"hc_lifecycle.register_owned_lane('t_eof_1'); "
        f"rpc.serve_stdio('test-srv', '1.0', [], lambda n,a,c: (False, {{}}), on_shutdown=lambda: hc_lifecycle.cleanup_owned_lanes({str(fake_hc)!r}))"
    )
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", "-c", driver],
        input='{"jsonrpc":"2.0","id":1,"method":"ping"}\n',
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    logged = log_file.read_text(encoding="utf-8").splitlines()
    assert "kill --json t_eof_1" in logged
    assert "rm --json t_eof_1" in logged


def test_prune_orphan_lanes_safety_boundaries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hc_lifecycle.dori_handshake, "anonymize_host", lambda: "host-local1")
    monkeypatch.setattr(hc_lifecycle.proc_liveness, "is_pid_alive", lambda pid: pid == 2222)
    monkeypatch.setattr(hc_lifecycle.hook_state, "update_hc_lane_state", lambda *a, **kw: None)

    killed: List[Tuple[str, bool]] = []
    details: Dict[str, Dict[str, object]] = {
        "t_dead_pid": {"labels": {"omo_owner": "agy-omo", "omo_origin_host": "host-local1", "omo_mcp_pid": "9999", "omo_parent": "t_parent_live"}},
        "t_dead_parent": {"labels": {"omo_owner": "agy-omo", "omo_origin_host": "host-local1", "omo_mcp_pid": "2222", "omo_parent": "t_parent_gone"}},
        "t_alive": {"labels": {"omo_owner": "agy-omo", "omo_origin_host": "host-local1", "omo_mcp_pid": "2222", "omo_parent": "t_parent_live"}},
        "t_outlive": {"labels": {"omo_owner": "agy-omo", "omo_origin_host": "host-local1", "omo_mcp_pid": "9999", "omo_parent": "t_parent_gone", "omo_outlive": "1"}},
        "peer/t_foreign": {"labels": {"omo_owner": "agy-omo", "omo_origin_host": "host-other2", "omo_mcp_pid": "9999", "omo_parent": "t_parent_gone"}},
    }
    owned_rows = [
        {"address": "t_finished", "state": "exited"},
        *[{"address": addr, "state": "live"} for addr in details],
    ]

    def fake_run(_bin: str, args: List[str], timeout: int = 10) -> Tuple[int, Dict[str, object], str]:
        if args[:3] == ["ls", "--label", "omo_owner=agy-omo"]:
            return 0, {"terminals": owned_rows}, ""
        if args == ["ls", "--json"]:
            return 0, {"terminals": [{"address": "t_parent_live", "state": "live"}]}, ""
        if args[:2] == ["get", "--json"]:
            return 0, details[args[2]], ""
        if args[:2] == ["kill", "--json"]:
            killed.append((args[2], True))
            return 0, {"ok": True}, ""
        if args[:2] == ["rm", "--json"]:
            killed.append((args[2], False))
            return 0, {"ok": True}, ""
        return 1, {}, "unexpected"

    monkeypatch.setattr(hc_lifecycle, "_run_hc_json", fake_run)

    # Dry-run makes zero mutations
    dry = hc_lifecycle.prune_orphan_lanes(hc_bin="/fake/hc", dry_run=True)
    assert dry["ok"] is True
    assert killed == []
    assert {p["address"] for p in dry["pruned"]} == {"t_finished", "t_dead_pid", "t_dead_parent"}
    assert {k["address"] for k in dry["kept"]} == {"t_alive", "t_outlive", "peer/t_foreign"}

    # Live prune executes exact kill/rm commands and preserves alive/outlive/foreign
    live = hc_lifecycle.prune_orphan_lanes(hc_bin="/fake/hc", dry_run=False)
    assert live["ok"] is True
    assert ("t_finished", False) in killed and ("t_finished", True) not in killed
    assert ("t_dead_pid", True) in killed and ("t_dead_pid", False) in killed
    assert ("t_dead_parent", True) in killed and ("t_dead_parent", False) in killed
    assert not any(a in ("t_alive", "t_outlive", "peer/t_foreign") for a, _ in killed)

    # If `hc ls --json` fails, dead_parent check is skipped (never mass-kills live lanes!)
    killed.clear()
    def fake_run_live_ls_fail(_bin: str, args: List[str], timeout: int = 10) -> Tuple[int, Dict[str, object], str]:
        if args == ["ls", "--json"]:
            return 1, {}, "daemon busy"
        return fake_run(_bin, args, timeout)

    monkeypatch.setattr(hc_lifecycle, "_run_hc_json", fake_run_live_ls_fail)
    safe_res = hc_lifecycle.prune_orphan_lanes(hc_bin="/fake/hc", dry_run=True)
    assert {p["address"] for p in safe_res["pruned"]} == {"t_finished", "t_dead_pid"}
    assert "t_dead_parent" in {k["address"] for k in safe_res["kept"]}


def test_hc_run_lane_and_hc_launch_wire_parent_flags_and_tracker(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_cmds: List[List[str]] = []
    monkeypatch.setattr(hc_lifecycle, "resolve_parent_terminal", lambda _b, cwd=None: "t_parent_1")
    monkeypatch.setattr(hc_lifecycle.dori_handshake, "anonymize_host", lambda: "host-abc12345")
    monkeypatch.setattr(hc_lane_runner, "hc_templates_catalog", lambda *a, **kw: [])
    monkeypatch.setattr(hc_lane_runner.hook_state, "update_hc_lane_state", lambda *a, **kw: None)
    monkeypatch.setattr(hc_lanes.hook_state, "update_hc_lane_state", lambda *a, **kw: None)

    def fake_runner_json(_bin: str, args: List[str], timeout: int) -> Tuple[int, Dict[str, object], str]:
        seen_cmds.append(args)
        if args[0] == "run":
            return 0, {"ok": True, "address": "t_child_run"}, ""
        if args[0] == "get":
            return 0, {"status": "idle"}, ""
        if args[0] == "read":
            return 0, {"text": "done output"}, ""
        return 0, {"ok": True}, ""

    monkeypatch.setattr(hc_lane_runner, "_run_hc_json", fake_runner_json)
    monkeypatch.setattr(hc_lane_runner, "_wait_ignoring_messages", lambda *a, **kw: {"ok": True, "status": "idle", "reason": "idle"})
    monkeypatch.setattr(hc_lane_runner, "hc_send", lambda *a, **kw: {"ok": True})

    res = hc_lane_runner.hc_run_lane(
        "/fake/hc", "codex", "reviewer", "audit", "/repo", "gpt-6.3-astra", "xhigh", True, False, None, keep_lane=True,
    )
    assert res["ok"] is True
    assert res["parentTerminal"] == "t_parent_1"
    run_cmd = seen_cmds[0]
    assert "--parent" in run_cmd and "t_parent_1" in run_cmd
    assert "omo_owner=agy-omo" in run_cmd
    assert "t_child_run" in hc_lifecycle.list_owned_lanes()

    # Explicit hc_kill unregisters the lane
    hc_lane_runner.hc_kill("/fake/hc", "t_child_run", remove=True)
    assert "t_child_run" not in hc_lifecycle.list_owned_lanes()

    # hc_lanes.hc_launch with allow_agy_orchestrator=True uses --outlive-parent & is NOT tracked for EOF kill
    launched: List[List[str]] = []
    def fake_subproc(cmd: List[str], **_kw: object) -> subprocess.CompletedProcess[str]:
        launched.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": True, "address": "t_sub_orch"}), "")

    monkeypatch.setattr(hc_lanes, "find_binary", lambda _n: "/fake/hc")
    monkeypatch.setattr(hc_lanes.subprocess, "run", fake_subproc)
    import child_fabric as cf
    monkeypatch.setattr(cf, "check_child_policy", lambda *a, **kw: {"blocked": False})

    res_orch = hc_lanes.hc_launch("agy-orch", "lead", cwd="/repo", allow_agy_orchestrator=True, orchestrator_reason="independent epic")
    assert res_orch["ok"] is True
    assert "--outlive-parent" in launched[0]
    assert "omo_outlive=1" in launched[0]
    assert "t_sub_orch" not in hc_lifecycle.list_owned_lanes()

    # Shortcut map exposes `agy-omo lanes`
    assert agy_omo_shortcuts.PY_SCRIPT_MAP.get("lanes") == "hc_lifecycle.py"


def test_background_orphan_prune_skips_in_pytest_and_opt_out(monkeypatch: pytest.MonkeyPatch) -> None:
    assert hc_lifecycle.spawn_background_orphan_prune() is False
    monkeypatch.delenv("PYTEST_CURRENT_TEST", raising=False)
    monkeypatch.setenv("OMO_DISABLE_ORPHAN_PRUNE", "1")
    assert hc_lifecycle.spawn_background_orphan_prune() is False


def test_nearest_unique_ancestor_and_pid_tie_rejection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Ancestor chain: 500 (self, dist 0) -> 400 (inner, dist 1) -> 300 (outer, dist 2)
    monkeypatch.setattr(hc_lifecycle, "_ancestor_pids", lambda: [500, 400, 300])

    def fake_nested(_bin: str, args: List[str], timeout: int = 10) -> Tuple[int, Dict[str, object], str]:
        if args == ["ls", "--json"]:
            return 0, {"terminals": [
                {"address": "term-outer", "state": "live", "agent": "antigravity", "cwd": str(tmp_path)},
                {"address": "term-inner", "state": "live", "agent": "antigravity", "cwd": str(tmp_path)},
            ]}, ""
        if args == ["get", "--json", "term-outer"]:
            return 0, {"address": "term-outer", "pid": 300}, ""
        if args == ["get", "--json", "term-inner"]:
            return 0, {"address": "term-inner", "pid": 400}, ""
        return 1, {}, "err"

    monkeypatch.setattr(hc_lifecycle, "_run_hc_json", fake_nested)
    assert hc_lifecycle.resolve_parent_terminal("/fake/hc", cwd=str(tmp_path)) == "term-inner"

    # Tied PIDs at identical distance reject (never pick arbitrarily)
    def fake_tied(_bin: str, args: List[str], timeout: int = 10) -> Tuple[int, Dict[str, object], str]:
        if args == ["ls", "--json"]:
            return 0, {"terminals": [
                {"address": "term-tie-a", "state": "live"},
                {"address": "term-tie-b", "state": "live"},
            ]}, ""
        return 0, {"address": args[-1], "pid": 400}, ""

    monkeypatch.setattr(hc_lifecycle, "_run_hc_json", fake_tied)
    assert hc_lifecycle.resolve_parent_terminal("/fake/hc", cwd=str(tmp_path)) is None


def test_malformed_zero_exit_ls_and_machine_not_found_fail_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hc_lifecycle.dori_handshake, "anonymize_host", lambda: "host-local1")
    monkeypatch.setattr(hc_lifecycle.proc_liveness, "is_pid_alive", lambda _pid: True)
    monkeypatch.setattr(hc_lifecycle.hook_state, "update_hc_lane_state", lambda *a, **kw: None)

    # 1) "machine not found" must NOT be treated as terminal absence
    assert hc_lifecycle._is_not_found({"ok": False, "error": "machine not found"}, "machine not found") is False
    assert hc_lifecycle._is_not_found({"code": "not_found", "error": "host not found"}, "host not found") is False
    assert hc_lifecycle._is_not_found({"error": "no such terminal"}, "no such terminal") is True
    assert hc_lifecycle._is_not_found({"code": "terminal_not_found"}, "") is True

    # 2) Malformed / empty / {"ok": false} / partial-row live `hc ls --json` with rc == 0 must NEVER infer dead_parent
    for bad_live in ({}, {"ok": False, "terminals": []}, {"ok": True}, {"terminals": [{"address": "term-live-child"}, {"id": "term-parent-x"}]}, {"terminals": [None]}):
        def fake_bad_live(_bin: str, args: List[str], timeout: int = 10, _bad: Dict[str, object] = bad_live) -> Tuple[int, Dict[str, object], str]:
            if args[:3] == ["ls", "--label", "omo_owner=agy-omo"]:
                return 0, {"terminals": [{"address": "term-live-child", "state": "live"}]}, ""
            if args == ["ls", "--json"]:
                return 0, _bad, ""
            if args[:2] == ["get", "--json"]:
                return 0, {"labels": {"omo_owner": "agy-omo", "omo_origin_host": "host-local1", "omo_mcp_pid": "2222", "omo_parent": "term-parent-x"}}, ""
            return 1, {}, "unexpected"

        monkeypatch.setattr(hc_lifecycle, "_run_hc_json", fake_bad_live)
        res = hc_lifecycle.prune_orphan_lanes(hc_bin="/fake/hc", dry_run=False)
        assert res["ok"] is True
        assert res["pruned"] == []
        assert [k["address"] for k in res["kept"]] == ["term-live-child"]


def test_blocked_launch_without_address_and_failed_hc_kill_truthfulness(monkeypatch: pytest.MonkeyPatch) -> None:
    import child_fabric as cf

    monkeypatch.setattr(hc_lifecycle, "resolve_parent_terminal", lambda _b, cwd=None: "term-parent")
    monkeypatch.setattr(hc_lanes, "find_binary", lambda _n: "/fake/hc")
    monkeypatch.setattr(cf, "check_child_policy", lambda *a, **kw: {"blocked": False})

    # Blocked launch returning no address/id MUST NOT register caller-supplied name
    monkeypatch.setattr(
        hc_lanes.subprocess,
        "run",
        lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 1, json.dumps({"blocked": True, "error": "policy"}), ""),
    )
    blk = hc_lanes.hc_launch("codex-sol", "hi", cwd="/repo", name="existing-user-lane")
    assert blk["ok"] is False and blk["blocked"] is True
    assert "existing-user-lane" not in hc_lifecycle.list_owned_lanes()

    # hc_run_lane with keep_lane=False reports killed=False when hc_kill fails
    monkeypatch.setattr(hc_lane_runner, "hc_templates_catalog", lambda *a, **kw: [])
    monkeypatch.setattr(hc_lane_runner.hook_state, "update_hc_lane_state", lambda *a, **kw: None)
    monkeypatch.setattr(hc_lane_runner, "_wait_ignoring_messages", lambda *a, **kw: {"ok": True, "status": "idle", "reason": "idle"})
    monkeypatch.setattr(hc_lane_runner, "hc_send", lambda *a, **kw: {"ok": True})

    def fake_runner_fail_kill(_bin: str, args: List[str], timeout: int) -> Tuple[int, Dict[str, object], str]:
        if args[0] == "run":
            return 0, {"ok": True, "address": "term-no-kill"}, ""
        if args[0] == "get":
            return 0, {"status": "idle"}, ""
        if args[0] == "read":
            return 0, {"text": "done"}, ""
        if args[0] in ("kill", "rm"):
            return 1, {"ok": False, "error": "permission denied"}, "permission denied"
        return 0, {"ok": True}, ""

    monkeypatch.setattr(hc_lane_runner, "_run_hc_json", fake_runner_fail_kill)
    res = hc_lane_runner.hc_run_lane(
        "/fake/hc", "codex", "reviewer", "audit", "/repo", "gpt-6.3-astra", "high", True, False, None, keep_lane=False,
    )
    assert res["ok"] is True
    assert res["killed"] is False
    assert "killError" in res
    assert "term-no-kill" in hc_lifecycle.list_owned_lanes()


@pytest.mark.skipif(os.name == "nt", reason="POSIX shell fake hc binary test")
def test_atexit_interpreter_shutdown_cleans_up_without_threadpool_error(tmp_path: Path) -> None:
    log_file = tmp_path / "atexit_hc.log"
    fake_hc = tmp_path / "hc"
    fake_hc.write_text(
        f"#!/bin/sh\necho \"$@\" >> {str(log_file)!r}\necho '{{\"ok\": true}}'\n",
        encoding="utf-8",
    )
    fake_hc.chmod(fake_hc.stat().st_mode | stat.S_IEXEC)

    driver = (
        f"import sys; sys.path.insert(0, {str(SCRIPTS_DIR)!r}); "
        "import hc_lifecycle; "
        f"hc_lifecycle.install_shutdown_handlers({str(fake_hc)!r}); "
        "hc_lifecycle.register_owned_lane('term-atexit-1')"
    )
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", "-c", driver],
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    assert "RuntimeError" not in proc.stderr and "Exception ignored" not in proc.stderr
    logged = log_file.read_text(encoding="utf-8").splitlines()
    assert "kill --json term-atexit-1" in logged
    assert "rm --json term-atexit-1" in logged


def test_r2_hardening_failed_detail_rm_error_and_machine_not_found_hc_kill(monkeypatch: pytest.MonkeyPatch) -> None:
    # 1) resolve_parent_terminal rejects {"ok": False, "pid": 400}
    monkeypatch.setattr(hc_lifecycle, "_ancestor_pids", lambda: [500, 400])
    def fake_bad_detail(_bin: str, args: List[str], timeout: int = 10) -> Tuple[int, Dict[str, object], str]:
        if args == ["ls", "--json"]:
            return 0, {"terminals": [{"address": "term-bad-det", "state": "live"}]}, ""
        return 0, {"ok": False, "pid": 400}, ""
    monkeypatch.setattr(hc_lifecycle, "_run_hc_json", fake_bad_detail)
    assert hc_lifecycle.resolve_parent_terminal("/fake/hc") is None

    # 2) hc_lane_runner.hc_kill rejects "machine not found" / "host not found" and preserves ownership
    monkeypatch.setattr(hc_lane_runner.hook_state, "update_hc_lane_state", lambda *a, **kw: None)
    hc_lifecycle.register_owned_lane("peer/term-m1")
    monkeypatch.setattr(
        hc_lane_runner, "_run_hc_json",
        lambda _b, _a, timeout=15: (1, {"ok": False, "error": "machine not found"}, "machine not found"),
    )
    k_m = hc_lane_runner.hc_kill("/fake/hc", "peer/term-m1", remove=True)
    assert k_m["ok"] is False and k_m["alreadyGone"] is False
    assert "peer/term-m1" in hc_lifecycle.list_owned_lanes()
    hc_lifecycle.unregister_owned_lane("peer/term-m1")

    # 3) kill succeeds + rm fails surfaces the failing rm payload as detail / killError (not kill's ok payload)
    hc_lifecycle.register_owned_lane("term-rm-fail")
    def fake_kill_ok_rm_err(_b: str, args: List[str], timeout: int = 15) -> Tuple[int, Dict[str, object], str]:
        if args[0] == "kill":
            return 0, {"ok": True, "stopped": True}, ""
        return 1, {"ok": False, "error": "rm permission denied"}, "rm permission denied"
    monkeypatch.setattr(hc_lane_runner, "_run_hc_json", fake_kill_ok_rm_err)
    k_rm = hc_lane_runner.hc_kill("/fake/hc", "term-rm-fail", remove=True)
    assert k_rm["ok"] is False
    assert isinstance(k_rm["detail"], dict) and k_rm["detail"].get("error") == "rm permission denied"
    assert "term-rm-fail" in hc_lifecycle.list_owned_lanes()
    hc_lifecycle.unregister_owned_lane("term-rm-fail")
