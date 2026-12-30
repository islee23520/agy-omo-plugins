"""Tests for v4.7.0 official Antigravity App/CLI sync upgrades & agent-invocable compaction."""
from __future__ import annotations

import http.server
import json
import os
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
STATUSLINE_DIR = REPO_ROOT / "statusline"
for _p in (str(SCRIPTS_DIR), str(STATUSLINE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agy_omo_shortcuts as shortcuts  # noqa: E402
import compact_ctl as cctl  # noqa: E402
import context_efficiency as ce  # noqa: E402
import gui_bridge as gb  # noqa: E402
import gui_handoff as gh  # noqa: E402
import gui_hub_ctl as ghc  # noqa: E402
import gui_sync_ops as gso  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_state  # noqa: E402
import omo_state_resume as resume  # noqa: E402
import statusline_native_dedupe as sl_dedupe  # noqa: E402


def _start_fake_conv_server() -> Tuple[http.server.HTTPServer, str, List[Tuple[str, Dict[str, object]]]]:
    recorded: List[Tuple[str, Dict[str, object]]] = []

    class _Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            if self.headers.get("x-antigravity-csrf-token") != "csrf-v470":
                self.send_response(403); self.end_headers(); return
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            recorded.append((self.path, body))
            if self.path.endswith("/GetConversation"):
                resp = {"id": body["conversationId"], "annotations": {"title": "Old Session", "tags": ["existing"]}, "state": {"summary": "Working on sync", "runState": "RUN_STATE_RUNNING"}}
            elif self.path.endswith("/UpdateConversation"):
                resp = {"id": body["conversationId"], "annotations": body["annotations"]}
            elif self.path.endswith("/CreateConversation"):
                resp = {"conversation": {"id": "conv-new-470", "annotations": {"title": body.get("title", "")}}}
            else:
                self.send_response(404); self.end_headers(); return
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)

        def log_message(self, *_args: object) -> None:
            return

    srv = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, f"127.0.0.1:{srv.server_address[1]}", recorded


def test_v470_server_skew_instance_strip_rollback_and_statusline_chip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sample_srv = (
        "Status: running\nPID: 20630\nAddress: http://127.0.0.1:53463\nMode: remote-control\n"
        "Version: 1.6.4\nBinary ID: aaaa1111\nAuth: ok\n"
        "Update: available (updated binary installed on disk; run `agy remote-control stop && agy remote-control start`)\n"
        "Active turns: 2\n  - First active task\n  - Second active task\n"
    )
    srv = gb.parse_server_status(sample_srv)
    assert srv["version"] == "1.6.4" and srv["binaryId"] == "aaaa1111" and srv["auth"] == "ok"
    assert srv["updateAvailable"] is True and srv["versionSkew"] is True
    assert srv["activeTurns"] == 2 and srv["activeTurnTitles"] == ["First active task", "Second active task"]

    rc = gb.parse_remote_control_status(
        "Daemon state = running\nDaemon state = active\n"
        "Instance name: dev-box-vortex (find it at https://antigravity.google.com)\n"
        "Signed in as: user@example.invalid\n"
    )
    assert rc["running"] is True and rc["instanceName"] == "dev-box-vortex" and rc["signedIn"] is True

    settings_p = tmp_path / "settings.json"
    settings_p.write_text(json.dumps({"sharedServer": "auto-start"}), encoding="utf-8")
    bridge_p = tmp_path / "gui-bridge-state.json"
    hub_p = tmp_path / "agy-hub-state.json"
    monkeypatch.setenv("OMO_GUI_BRIDGE_STATE_PATH", str(bridge_p))
    monkeypatch.setenv("OMO_GUI_HUB_STATE_PATH", str(hub_p))
    monkeypatch.setattr(gb, "find_agy_bin", lambda: "/usr/local/bin/agy")
    monkeypatch.setattr(gb, "detect_desktop_app", lambda: {"installed": True, "path": "/Applications/Antigravity.app", "version": "2.43.1", "versionKnown": True, "sidebarSupported": True, "sidebarStatus": "supported", "minSidebarVersion": "2.43.0", "updateHint": ""})

    def _fake_run(args: List[str], **_kw: object) -> Tuple[int, str, str]:
        if args == ["--version"]: return 0, "1.6.6", ""
        if args == ["server", "status"]: return 0, sample_srv, ""
        if args == ["remote-control", "status"]: return 0, "Daemon state = running\nInstance name: dev-box-vortex (find it at https://antigravity.google.com)\nSigned in as: user@example.invalid\n", ""
        if args[:2] == ["remote-control", "start"]: return 1, "", "simulated start failure"
        return 0, "", ""

    monkeypatch.setattr(gb, "run_agy", _fake_run)
    st = gb.probe_bridge_status(str(settings_p), persist_cache=True)
    assert st["recommendedAction"] == "restart_required" and st["server"]["versionSkew"] is True
    cached = json.loads(bridge_p.read_text(encoding="utf-8"))
    assert cached["serverSkew"] is True and cached["instanceName"] == "dev-box-vortex"
    assert "user@example.invalid" not in bridge_p.read_text(encoding="utf-8")

    # Statusline Python chip renders skew indicator matching Rust
    chip = sl_dedupe.format_gui_bridge_chip(show_gui=True) or ""
    assert "⇄ gui" in chip and "⚠skew" in chip

    # enable_live_sync rolls back sharedServer when daemon start fails
    settings_p.write_text(json.dumps({"sharedServer": "off"}), encoding="utf-8")
    res_fail = gb.enable_live_sync(settings_override=str(settings_p))
    assert res_fail["ok"] is False
    assert json.loads(settings_p.read_text(encoding="utf-8"))["sharedServer"] == "off"


def test_v470_gui_sync_ops_restart_settings_links_and_metadata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings_p = tmp_path / "settings.json"
    config_p = tmp_path / "config.json"
    settings_p.write_text(json.dumps({"sharedServer": "auto-start"}), encoding="utf-8")
    monkeypatch.setenv("OMO_GEMINI_CONFIG_PATH", str(config_p))

    # Settings validation & write
    upd = gso.update_gui_settings(shared_server="attach", agent_view_on_start="on", show_headless="off", hostname="my-workstation-01", settings_override=str(settings_p), config_override=str(config_p))
    assert upd["ok"] is True and upd["sharedServer"] == "attach" and upd["agentViewOnStart"] is True and upd["showHeadlessSessions"] is False and upd["cliRemoteControlHostname"] == "my-workstation-01"
    assert gso.update_gui_settings(hostname="bad host/name!", settings_override=str(settings_p))["ok"] is False
    assert gso.update_gui_settings(agent_view_on_start="maybe", settings_override=str(settings_p))["ok"] is False

    # Restart guard blocks when active turns > 0 without --force, succeeds with --force
    calls: List[List[str]] = []
    restarted = {"done": False}
    monkeypatch.setattr(gb, "find_agy_bin", lambda: "/usr/local/bin/agy")
    monkeypatch.setattr(gb, "detect_desktop_app", lambda: {"installed": True, "path": "/Applications/Antigravity.app", "version": "2.43.1", "versionKnown": True, "sidebarSupported": True, "sidebarStatus": "supported", "minSidebarVersion": "2.43.0", "updateHint": ""})

    def _fake_restart(args: List[str], **_kw: object) -> Tuple[int, str, str]:
        calls.append(list(args))
        if args == ["--version"]: return 0, "1.6.6", ""
        if args == ["server", "status"]:
            if restarted["done"]:
                return 0, "Status: running\nMode: remote-control\nVersion: 1.6.6\nActive turns: 0\n", ""
            return 0, "Status: running\nMode: remote-control\nVersion: 1.6.4\nUpdate: available\nActive turns: 2\n  - Active task\n", ""
        if args == ["remote-control", "status"]:
            return 0, "Daemon state = running\nInstance name: box-alpha (find it at https://antigravity.google.com)\n", ""
        if args[:2] == ["remote-control", "start"]:
            restarted["done"] = True
            return 0, "started", ""
        return 0, "ok", ""

    monkeypatch.setattr(gb, "run_agy", _fake_restart)
    blocked = ghc.execute_gui_action(["restart"], settings_override=str(settings_p))
    assert blocked["ok"] is False and blocked["blockedByActiveTurns"] is True and blocked["activeTurns"] == 2
    ok_res = ghc.execute_gui_action(["restart", "--force"], settings_override=str(settings_p))
    assert ok_res["ok"] is True and ["remote-control", "stop"] in calls and ["remote-control", "start", "--name", "box-alpha"] in calls

    # Links + ConversationService metadata sync (loopback-only enforcement)
    srv, addr, recorded = _start_fake_conv_server()
    try:
        monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "192.0.2.99:9999")
        monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "csrf-v470")
        monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "conv-abc-123")
        refused = gh.update_conversation_annotations({"title": "Nope"})
        assert refused["ok"] is False and "non-loopback" in str(refused["error"])

        monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", addr)
        synced = ghc.execute_gui_action(["sync-meta", "--auto", "--pin"], cwd=str(tmp_path), settings_override=str(settings_p))
        assert synced["ok"] is True
        upd_reqs = [b for p, b in recorded if p.endswith("/UpdateConversation")]
        assert upd_reqs and upd_reqs[-1]["annotations"]["pinned"] is True and "cli-sync" in upd_reqs[-1]["annotations"]["tags"]

        links = ghc.execute_gui_action(["link"], cwd=str(tmp_path), settings_override=str(settings_p))
        assert links["ok"] is True and str(links["desktopDeepLink"]).startswith("antigravity://open?prompt=")
        assert "https://antigravity.google.com/r/box-alpha?p=c%2Fconv-abc-123" == links["remoteControlUrl"]
    finally:
        srv.shutdown()


def test_v470_agent_compact_idle_checkpoint_resume_and_rotate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "compact" in shortcuts.SHORTCUT_NAMES
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))

    dry_sample = (
        "Matched 3 conversation(s) to compact (1.02 GB on disk):\n"
        "  ID                                    SIZE      MODIFIED    TITLE\n"
        "  11111111-1111-1111-1111-111111111111  800.0 MB  2026-12-29  Huge old run\n"
        "  22222222-2222-2222-2222-222222222222  200.0 MB  2026-12-30  Active self run\n"
        "  33333333-3333-3333-3333-333333333333  15.0 MB   2026-12-30  Small idle run\n"
        "Skipping 2 conversation(s) open in another process.\n"
        "Originals are kept as backups in /tmp/precompact until you delete them.\n"
    )
    parsed = cctl.parse_compact_dry_run(dry_sample)
    assert parsed["matchedCount"] == 3 and parsed["skippedOpenCount"] == 2 and parsed["backupDir"] == "/tmp/precompact"
    assert len(parsed["items"]) == 3 and parsed["items"][0]["sizeMb"] == 800.0

    # Idle compact strictly excludes active conversation id & honors --min-mb
    ran_args: List[List[str]] = []
    monkeypatch.setattr(gb, "find_agy_bin", lambda: "/usr/local/bin/agy")

    def _fake_compact_run(args: List[str], **_kw: object) -> Tuple[int, str, str]:
        ran_args.append(list(args))
        if "--dry-run" in args: return 0, dry_sample, ""
        return 0, "Compacted 1 conversation(s).", ""

    monkeypatch.setattr(gb, "run_agy", _fake_compact_run)
    res_idle = cctl.compact_idle(yes=True, min_mb=50.0, active_conv_id="22222222-2222-2222-2222-222222222222")
    assert res_idle["ok"] is True and res_idle["compactedCount"] == 1
    assert res_idle["targetIds"] == ["11111111-1111-1111-1111-111111111111"]
    assert ["conversations", "compact", "-y", "11111111-1111-1111-1111-111111111111"] in ran_args
    assert cctl.compact_idle(delete_backups=True, yes=False)["ok"] is False

    # Checkpoint + lossless compaction auto-resume + rotate via official ConversationService
    srv, addr, recorded = _start_fake_conv_server()
    try:
        monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", addr)
        monkeypatch.setenv("ANTIGRAVITY_CSRF_TOKEN", "csrf-v470")
        monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "conv-cp-470")
        monkeypatch.setenv("ANTIGRAVITY_PROJECT_ID", "proj-470")

        req_res = cctl.request_compact(focus="Implement Phase 2", summary="Phase 1 done", files=["a.py", "b.py"], cwd=str(tmp_path), conv_id="conv-cp-470")
        assert req_res["ok"] is True and req_res["slashCommand"] == "/compact Implement Phase 2"
        assert hook_state.read_turn_state("conv-cp-470", "compact_request")["focus"] == "Implement Phase 2"

        snap = resume.collect_resume_snapshot([str(tmp_path)], "conv-cp-470")
        msg = resume.render_compaction_resume_message(snap, "conv-cp-470", "compaction") or ""
        assert "Saved Compaction Checkpoint" in msg and "Implement Phase 2" in msg and "Phase 1 done" in msg and "`a.py`" in msg

        # PreInvocation clears compact_request on compaction and injects checkpoint
        tr = tmp_path / "tr.jsonl"
        tr.write_text(json.dumps({"step_index": 5, "type": "COMPACTION", "content": "compacted"}) + "\n", encoding="utf-8")
        out = hook_pre_invoke.process_pre_invoke({"conversationId": "conv-cp-470", "cwd": str(tmp_path), "workspacePaths": [str(tmp_path)], "transcriptPath": str(tr), "lastUserInput": "continue", "initialNumSteps": 6})
        joined = json.dumps(out, ensure_ascii=False)
        assert "Implement Phase 2" in joined
        assert hook_state.read_turn_state("conv-cp-470", "compact_request") == {}

        # Rotate creates fresh continuation conversation and archives old one
        rot = cctl.rotate_conversation(focus="Ship release", summary="Tests green", files=["a.py"], model="pro", archive_current=True, cwd=str(tmp_path), conv_id="conv-cp-470")
        assert rot["ok"] is True and rot["newConversationId"] == "conv-new-470" and rot["archivedPrevious"] is True
        create_reqs = [b for p, b in recorded if p.endswith("/CreateConversation")]
        assert create_reqs and create_reqs[-1]["projectId"] == "proj-470" and create_reqs[-1]["model"] == "pro"
        assert "Ship release" in create_reqs[-1]["prompt"][0]["text"]
    finally:
        srv.shutdown()

    # Context efficiency advisory surfaces agent-invocable compact commands
    snap_p = tmp_path / "statusline-last.json"
    snap_p.write_text(json.dumps({"conversation_id": "conv-adv", "context_window": {"used_percentage": 85}}), encoding="utf-8")
    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(snap_p))
    adv = ce.maybe_format_context_advisory("conv-adv", {}) or ""
    assert "agy-omo compact checkpoint" in adv and "agy-omo compact rotate" in adv


def test_v470_round1_gate_hardening_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess as sp  # noqa: PLC0415

    # P1-1: --delete-backups & --undo honor --dry-run, reject conflicting flags, and block active ID
    ran: List[List[str]] = []
    monkeypatch.setattr(gb, "find_agy_bin", lambda: "/usr/local/bin/agy")
    monkeypatch.setattr(gb, "run_agy", lambda a, **_kw: (ran.append(list(a)) or (0, "Compacted 0 conversation(s).", "")))
    assert cctl.compact_idle(undo=True, delete_backups=True)["ok"] is False
    dry_del = cctl.compact_idle(delete_backups=True, dry_run=True, yes=True)
    assert dry_del["ok"] is True and dry_del["dryRun"] is True and ran == []
    assert cctl.compact_idle(undo=True, ids=["cid-live"], yes=True, active_conv_id="cid-live")["ok"] is False
    dry_undo = cctl.compact_idle(undo=True, ids=["cid-old"], dry_run=True, yes=True, active_conv_id="cid-live")
    assert dry_undo["ok"] is True and dry_undo["dryRun"] is True and ran == []

    # P2-1 & P2-2: rotate --dry-run does zero writes; real rotate inherits prior checkpoint summary/files
    cp_dir = tmp_path / "cp_ws"
    cp_dir.mkdir()
    monkeypatch.setenv("ANTIGRAVITY_CONVERSATION_ID", "cid-rot-1")
    monkeypatch.setenv("ANTIGRAVITY_LS_ADDRESS", "")
    dry_rot = cctl.rotate_conversation(focus="Preview only", dry_run=True, cwd=str(cp_dir), conv_id="cid-rot-1")
    assert dry_rot["ok"] is True and dry_rot["dryRun"] is True and not (cp_dir / ".omo").exists()
    cctl.save_checkpoint(focus="Step 1", summary="Detailed prior summary", files=["x.py"], cwd=str(cp_dir), conv_id="cid-rot-1", tag_conversation=False)
    dry_rot2 = cctl.rotate_conversation(focus="Step 2", dry_run=True, cwd=str(cp_dir), conv_id="cid-rot-1")
    assert "Detailed prior summary" in str(dry_rot2["promptPreview"]) and "`x.py`" in str(dry_rot2["promptPreview"])

    # P1-2: restart fails closed on unknown status, rejects --wait --force, dispatches local mode even if RC running
    sp_path = tmp_path / "s.json"
    sp_path.write_text(json.dumps({"sharedServer": "auto-start"}), encoding="utf-8")
    assert gso.restart_shared_server(wait=True, force=True, settings_override=str(sp_path))["ok"] is False
    local_calls: List[List[str]] = []

    def _fake_local_plus_rc(args: List[str], **_kw: object) -> Tuple[int, str, str]:
        local_calls.append(list(args))
        if args == ["--version"]: return 0, "1.6.6", ""
        if args == ["server", "status"]: return 0, "Status: running\nMode: local\nVersion: 1.6.6\nActive turns: 0\n", ""
        if args == ["remote-control", "status"]: return 0, "Daemon state = running\nInstance name: box\n", ""
        return 0, "restarted", ""

    monkeypatch.setattr(gb, "run_agy", _fake_local_plus_rc)
    r_loc = gso.restart_shared_server(settings_override=str(sp_path))
    assert r_loc["ok"] is True and r_loc["mode"] == "local" and ["server", "restart"] in local_calls and ["remote-control", "stop"] not in local_calls

    monkeypatch.setattr(gb, "run_agy", lambda a, **_kw: (0, "1.6.6", "") if a == ["--version"] else (1, "", "unreachable"))
    assert gso.restart_shared_server(wait=True, settings_override=str(sp_path))["ok"] is False

    # P1-3: sync-meta --auto refuses to overwrite tags/title when GetConversation fails
    monkeypatch.setattr(gh, "fetch_current_conversation_meta", lambda *_a, **_kw: {})
    assert gso.sync_conversation_metadata(auto=True, cwd=str(cp_dir))["ok"] is False

    # P1-4 & P2-5: fleet anonymization never leaks machine name on TimeoutExpired and catches FleetDeployError
    import hc_fleet_transport as tr  # noqa: PLC0415

    monkeypatch.setattr(tr, "list_machines", lambda: [{"name": "secret-box-99", "state": "connected"}])
    monkeypatch.setattr(gso.subprocess, "run", lambda *_a, **_kw: (_ for _ in ()).throw(sp.TimeoutExpired(["hc", "exec", "--on", "secret-box-99"], 15)))
    fl = gso.probe_fleet_sync_status(anonymize=True)
    assert fl["ok"] is True and "secret-box-99" not in json.dumps(fl) and fl["hosts"][-1]["error"] == "probe timeout"

    monkeypatch.setattr(tr, "list_machines", lambda: (_ for _ in ()).throw(tr.FleetDeployError("hc unreachable")))
    fl_err = gso.probe_fleet_sync_status()
    assert fl_err["ok"] is True and fl_err["discoveryError"] == "FleetDeployError"

    # P2-3: conditional rollback preserves concurrent user change
    sp_race = tmp_path / "race.json"
    sp_race.write_text(json.dumps({"sharedServer": "attach"}), encoding="utf-8")

    def _race_run(args: List[str], **_kw: object) -> Tuple[int, str, str]:
        if args[:2] == ["remote-control", "start"]:
            sp_race.write_text(json.dumps({"sharedServer": "off"}), encoding="utf-8")
            return 1, "", "start failed"
        return 0, "", ""

    monkeypatch.setattr(gb, "run_agy", _race_run)
    gb.enable_live_sync(settings_override=str(sp_race))
    assert json.loads(sp_race.read_text(encoding="utf-8"))["sharedServer"] == "off"

    # P2-4: _format_human renders pair, link, settings, and fleet instead of generic 'ok'
    assert "PAIR-CODE-123" in ghc._format_human({"ok": True, "output": "PAIR-CODE-123"})
    assert "https://antigravity.google.com/r/x" in ghc._format_human({"ok": True, "desktopDeepLink": "antigravity://open?prompt=a", "remoteControlUrl": "https://antigravity.google.com/r/x", "attachment": "shared-server", "liveSyncReady": True, "versionSkew": False})
    assert "agentViewOnStart=True" in ghc._format_human({"ok": True, "sharedServer": "auto-start", "agentViewOnStart": True, "showHeadlessSessions": False, "cliRemoteControlHostname": "box"})
    assert "host-1" in ghc._format_human({"ok": True, "count": 1, "skewedHosts": [], "hosts": [{"host": "host-1", "cliVersion": "1.6.6", "serverVersion": "1.6.6", "remoteControlRunning": True, "versionSkew": False}]})

    # P2-6: compactedCount reflects CLI output across both stdout and stderr (0 when stderr prints 0 compacted)
    monkeypatch.setattr(gb, "run_agy", lambda a, **_kw: (0, "Matched 1 conversation(s) to compact (100.0 MB on disk):\n  11111111-1111-1111-1111-111111111111  100.0 MB  2026-12-30  Old\n", "") if "--dry-run" in a else (0, "done", "Compacted 0 conversation(s)."))
    res0 = cctl.compact_idle(yes=True, active_conv_id="")
    assert res0["ok"] is True and res0["compactedCount"] == 0 and res0["requestedCount"] == 1
    # Round 2 regressions: explicit active-id rejection, stopped server never guesses RC, full desktop link & discoveryError shown
    ran_r2: List[List[str]] = []
    monkeypatch.setattr(gb, "run_agy", lambda a, **_kw: (ran_r2.append(list(a)) or (0, "ok", "")))
    assert cctl.compact_idle(ids=["cid-live"], delete_backups=True, yes=True, active_conv_id="cid-live")["ok"] is False and ran_r2 == []
    assert cctl.compact_idle(ids=[" "], delete_backups=True, yes=True, active_conv_id="cid-live")["ok"] is False and ran_r2 == []
    assert cctl.compact_idle(ids=["cid-live"], yes=True, active_conv_id="cid-live")["ok"] is False and ran_r2 == []
    monkeypatch.setattr(gb, "run_agy", lambda a, **_kw: (0, "Matched 1 conversation(s) to compact (100.0 MB on disk):\n  11111111-1111-1111-1111-111111111111  100.0 MB  2026-12-30  Old\n", "") if "--dry-run" in a else (0, "No conversational data available", ""))
    assert cctl.compact_idle(yes=True, active_conv_id="")["compactedCount"] is None
    monkeypatch.setattr(gb, "run_agy", lambda a, **_kw: (0, "1.6.6", "") if a == ["--version"] else (0, "Status: stopped\nMode: local\n", ""))
    assert gso.restart_shared_server(settings_override=str(sp_path))["ok"] is False
    long_url = "antigravity://open?prompt=" + ("x" * 200)
    assert long_url in ghc._format_human({"ok": True, "desktopDeepLink": long_url, "remoteControlUrl": "", "attachment": "standalone", "liveSyncReady": False, "versionSkew": False})
    assert "FleetDeployError" in ghc._format_human({"ok": True, "count": 1, "skewedHosts": [], "discoveryError": "FleetDeployError", "hosts": []})
