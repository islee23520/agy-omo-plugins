from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STATUSLINE_DIR = REPO_ROOT / "statusline"
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
for p in (str(STATUSLINE_DIR), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import full_permissions as fp  # noqa: E402
import statusline  # noqa: E402
import statusline_ctl  # noqa: E402
import statusline_native_dedupe as nd  # noqa: E402
import statusline_prefs  # noqa: E402


def _setup_dedupe_env(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    settings_doc: Optional[Dict[str, object]],
    prefs_overrides: Optional[Dict[str, object]] = None,
) -> Tuple[Dict[str, object], Path, Path]:
    prefs_file = tmp_path / "statusline-prefs.json"
    settings_file = tmp_path / "settings.json"
    snap_file = tmp_path / "statusline-last.json"
    rpath = tmp_path / "readiness.json"
    cdx_home = tmp_path / "codex_home"
    surf = tmp_path / "surface"

    if settings_doc is not None:
        settings_file.write_text(json.dumps(settings_doc), encoding="utf-8")

    rpath.write_text(json.dumps({"harnesses": {"codex": {"usable": True}, "claude": {"usable": False}}, "cooldowns": {}}), encoding="utf-8")
    cdx_sess = cdx_home / "sessions" / "2026" / "12" / "25"
    cdx_sess.mkdir(parents=True)
    (cdx_sess / "rollout-1.jsonl").write_text(
        json.dumps({"payload": {"rate_limits": {"secondary": {"used_percent": 10.0, "window_minutes": 10080, "resets_at": time.time() + 172800}}}}) + "\n",
        encoding="utf-8",
    )

    cid = "conv-dedupe-1"
    ch = hashlib.sha256(cid.encode("utf-8")).hexdigest()[:24]
    (surf / ch).mkdir(parents=True)
    (surf / ch / "active_keyword.json").write_text(json.dumps({"keywords": "ULTRAWORK", "ts": time.time()}), encoding="utf-8")

    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(prefs_file))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(settings_file))
    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(snap_file))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(rpath))
    monkeypatch.setenv("OMO_CODEX_HOME", str(cdx_home))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "empty-mem"))
    acct_file = tmp_path / "cache" / "agy-account.json"
    acct_file.parent.mkdir(parents=True, exist_ok=True)
    acct_file.write_text(json.dumps({"ts": time.time(), "signed_in": True, "account": "tester@example.com"}), encoding="utf-8")
    monkeypatch.setenv("OMO_AGY_ACCOUNT_CACHE_PATH", str(acct_file))
    monkeypatch.setenv("OMO_GUI_BRIDGE_STATE_PATH", str(tmp_path / "cache" / "gui-bridge-state.json"))
    monkeypatch.setenv("OMO_GUI_HUB_STATE_PATH", str(tmp_path / "cache" / "agy-hub-state.json"))
    monkeypatch.setenv("NO_COLOR", "1")
    nd._SETTINGS_CACHE.clear()

    base_prefs: Dict[str, object] = {
        **statusline_prefs.load_prefs(),
        "show_ctx": True,
        "show_meta": True,
        "show_subagents": True,
        "show_bg_tasks": True,
    }
    if prefs_overrides:
        base_prefs.update(prefs_overrides)
    statusline_prefs.save_prefs(base_prefs)

    payload: Dict[str, object] = {
        "terminal_width": 160,
        "conversation_id": cid,
        "cwd": str(tmp_path),
        "model": {"id": "gemini-4-carbon-high", "display_name": "Gemini Carbon (High)"},
        "cycle_mode": "plan",
        "vim": {"mode": "NORMAL"},
        "sandbox": {"enabled": True},
        "task_count": 2,
        "subagents": [{"name": "worker-1", "role": "Check", "status": "running"}],
        "context_window": {"used_percentage": 28.0, "context_window_size": 1000000},
        "quota": {
            "gemini-weekly": {"remaining_fraction": 0.86, "reset_in_seconds": 302400},
            "3p-weekly": {"remaining_fraction": 0.92, "reset_in_seconds": 241200},
        },
    }
    return payload, settings_file, prefs_file


@pytest.mark.parametrize(
    ("settings_doc", "model_doc", "prefs_ov", "must_have", "must_not_have"),
    [
        (
            None,
            {"id": "gemini-4-carbon-high", "display_name": "Gemini Carbon (High)"},
            {},
            ["Ctx 28%", "G7d 86%", "3P7d 92%", "codex 7d 90%", "mode:plan", "bg 2", "sub 1"],
            [],
        ),
        (
            {"usageIndicators": ["context"], "statusLine": {"stack_with_default": False}, "hideActiveItems": True},
            {"id": "gemini-4-carbon-high", "display_name": "Gemini Carbon (High)"},
            {},
            ["G7d 86%", "3P7d 92%", "codex 7d 90%", "mode:plan"],
            ["Ctx 28%"],
        ),
        (
            {"usageIndicators": ["context", "quota", "reset"], "statusLine": {"stack_with_default": True}, "hideActiveItems": False},
            {"id": "gemini-4-carbon-high", "display_name": "Gemini Carbon (High)"},
            {},
            ["agy tester@example.com", "3P7d 92%", "2d19h", "codex 7d 90%", "⚡ ultraworking"],
            ["Ctx 28%", "G7d 86%", "3d12h", "mode:plan", "VIM:NORMAL", "sandbox:ON", "bg 2", "sub 1"],
        ),
        (
            {"usageIndicators": ["context", "quota", "reset"], "statusLine": {"stack_with_default": True}, "hideActiveItems": False},
            {"id": "claude-opus-5-5-high", "display_name": "Claude Opus 5.5 (High)"},
            {},
            ["agy tester@example.com", "G7d 86%", "3d12h", "codex 7d 90%"],
            ["Ctx 28%", "3P7d 92%", "2d19h", "mode:plan", "bg 2", "sub 1"],
        ),
        (
            {"usageIndicators": ["quota"], "statusLine": {"stack_with_default": True}, "hideActiveItems": True},
            {"id": "gemini-4-carbon-high", "display_name": "Gemini Carbon (High)"},
            {},
            ["G7d ↻3d12h", "3P7d 92%", "2d19h", "codex 7d 90%", "Ctx 28%"],
            ["G7d 86%"],
        ),
        (
            {"usageIndicators": ["reset"], "statusLine": {"stack_with_default": True}, "hideActiveItems": True},
            {"id": "gemini-4-carbon-high", "display_name": "Gemini Carbon (High)"},
            {},
            ["G7d 86%", "3P7d 92%", "2d19h", "codex 7d 90%", "bg 2", "sub 1"],
            ["3d12h"],
        ),
        (
            {"usageIndicators": ["context", "quota", "reset"], "statusLine": {"stack_with_default": True}, "hideActiveItems": False},
            {"id": "gemini-4-carbon-high", "display_name": "Gemini Carbon (High)"},
            {"dedupe_native": False},
            ["Ctx 28%", "G7d 86%", "3P7d 92%", "mode:plan", "bg 2", "sub 1"],
            [],
        ),
    ],
)
def test_statusline_dedupe_suppresses_only_active_family_and_native_duplicates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    settings_doc: Optional[Dict[str, object]],
    model_doc: Dict[str, str],
    prefs_ov: Dict[str, object],
    must_have: List[str],
    must_not_have: List[str],
) -> None:
    payload, _, _ = _setup_dedupe_env(tmp_path, monkeypatch, settings_doc, prefs_ov)
    payload["model"] = model_doc
    rendered = statusline.render(payload)
    for token in must_have:
        assert token in rendered, f"expected {token!r} in:\n{rendered}"
    for token in must_not_have:
        assert token not in rendered, f"unexpected duplicate {token!r} in:\n{rendered}"


def test_statusline_ctl_dedupe_apply_preserves_show_ctx_and_syncs_native_settings_to_fleet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    payload, settings_file, prefs_file = _setup_dedupe_env(
        tmp_path,
        monkeypatch,
        {"statusLine": {"type": "command", "command": "~/.gemini/antigravity-cli/statusline.py", "enabled": True, "stack_with_default": False}},
    )
    assert "Ctx 28%" in statusline.render(payload) and "G7d 86%" in statusline.render(payload)

    assert statusline_ctl.run_cli(["dedupe", "apply"]) == 0
    saved_settings = json.loads(settings_file.read_text(encoding="utf-8"))
    saved_prefs = json.loads(prefs_file.read_text(encoding="utf-8"))
    assert saved_settings["usageIndicators"] == ["context", "quota", "reset"]
    assert saved_settings["statusLine"]["stack_with_default"] is True
    assert saved_prefs["dedupe_native"] is True and saved_prefs["show_ctx"] is True

    after = statusline.render(payload)
    assert "Ctx 28%" not in after and "G7d 86%" not in after
    assert "3P7d 92%" in after and "codex 7d 90%" in after

    assert statusline_ctl.run_cli(["native", "off"]) == 0
    assert json.loads(settings_file.read_text(encoding="utf-8"))["usageIndicators"] == []
    restored = statusline.render(payload)
    assert "Ctx 28%" in restored and "G7d 86%" in restored

    assert statusline_ctl.run_cli(["native", "context"]) == 0
    assert json.loads(settings_file.read_text(encoding="utf-8"))["usageIndicators"] == ["context"]
    assert "G7d 86%" in statusline.render(payload) and "Ctx 28%" not in statusline.render(payload)

    capsys.readouterr()
    assert statusline_ctl.run_cli(["native", "bogus"]) == 1
    assert "invalid native indicator" in capsys.readouterr().err

    import hc_fleet_config  # noqa: PLC0415
    import hc_fleet_transport  # noqa: PLC0415

    remote_files: Dict[str, bytes] = {
        ".gemini/antigravity-cli/settings.json": json.dumps({
            "trustedWorkspaces": ["/work"],
            "statusLine": {"type": "command", "command": "~/.gemini/antigravity-cli/statusline.py", "enabled": True, "stack_with_default": False},
        }).encode("utf-8"),
    }
    monkeypatch.setattr(hc_fleet_transport, "list_machines", lambda: [{"name": "peer-a", "state": "connected"}])
    monkeypatch.setattr(hc_fleet_transport, "remote_read_checked", lambda _m, rel: ("ok", remote_files[rel]) if rel in remote_files else ("missing", None))
    monkeypatch.setattr(hc_fleet_config, "remote_read", hc_fleet_transport.remote_read)
    monkeypatch.setattr(hc_fleet_config, "remote_write", lambda _m, rel, b: remote_files.__setitem__(rel, b))
    monkeypatch.setattr(hc_fleet_transport, "remote_write", lambda _m, rel, b: remote_files.__setitem__(rel, b))

    capsys.readouterr()
    assert statusline_ctl.run_cli(["dedupe", "apply", "--fleet", "--no-fleet", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["fleet_sync"] == []

    capsys.readouterr()
    assert statusline_ctl.run_cli(["dedupe", "apply", "--fleet", "--json"]) == 0
    sync_out = json.loads(capsys.readouterr().out)
    assert sync_out["fleet_sync"] == [{"machine": "peer-a", "synced": True, "native_settings_synced": True}]
    rem_settings = json.loads(remote_files[".gemini/antigravity-cli/settings.json"])
    assert rem_settings["usageIndicators"] == ["context", "quota", "reset"]
    assert rem_settings["statusLine"]["stack_with_default"] is True
    assert rem_settings["trustedWorkspaces"] == ["/work"]

    writes_on_err: List[str] = []
    monkeypatch.setattr(hc_fleet_transport, "remote_write", lambda _m, rel, _b: writes_on_err.append(rel))
    for bad_read in (("error", None), ("ok", b"   \n"), ("ok", b"\xff\xfe")):
        monkeypatch.setattr(hc_fleet_transport, "remote_read_checked", lambda _m, _rel, r=bad_read: r)
        assert nd.sync_native_status_settings_remote("peer-a", local_settings_path=str(settings_file)) is False
    monkeypatch.setattr(hc_fleet_transport, "remote_read_checked", lambda _m, _rel: ("error", None))
    with pytest.raises(hc_fleet_transport.FleetDeployError):
        hc_fleet_transport.merge_json_remote("peer-a", ".gemini/antigravity-cli/settings.json", lambda o: {**o, "x": 1})
    assert writes_on_err == []

    bare_settings = tmp_path / "bare-settings.json"
    bare_settings.write_text("{}", encoding="utf-8")
    ok_bare, _, bare_msg = nd.apply_native_indicators(["context", "quota"], stack_with_default=True, path=str(bare_settings))
    assert ok_bare is True and "unchanged(no statusLine)" in bare_msg
    ok_ctx_existing, _, existing_msg = nd.apply_native_indicators(["context"], path=str(settings_file))
    assert ok_ctx_existing is True and "stack_with_default=on" in existing_msg

    sl_cfg = {"type": "command", "command": "~/.gemini/antigravity-cli/statusline.py", "enabled": True, "stack_with_default": True}
    assert fp.merge_agy_statusline({}, sl_cfg)["usageIndicators"] == ["context", "quota", "reset"]
    assert fp.merge_agy_statusline({"usageIndicators": ["context"]}, sl_cfg)["usageIndicators"] == ["context"]
    synced = fp.sync_agy_ui_prefs({}, {"sharedServer": "auto-start", "usageIndicators": ["context", "quota", "reset"]})
    assert synced["sharedServer"] == "auto-start" and synced["usageIndicators"] == ["context", "quota", "reset"]


def test_sl_instant_handles_dedupe_fleet_sync_and_no_fleet(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for mod_nm in ("hook_pre_invoke", "hook_state", "sl_instant"):
        mod = sys.modules.get(mod_nm)
        if mod is not None and not str(getattr(mod, "__file__", "")).startswith(str(SCRIPTS_DIR)):
            sys.modules.pop(mod_nm, None)
    import hook_pre_invoke  # noqa: PLC0415
    import hook_state  # noqa: PLC0415

    _, settings_file, _ = _setup_dedupe_env(
        tmp_path,
        monkeypatch,
        {"statusLine": {"type": "command", "command": "~/.gemini/antigravity-cli/statusline.py", "enabled": True}},
    )
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    synced_calls: List[bool] = []
    monkeypatch.setattr(nd, "sync_statusline_to_fleet", lambda include_native_settings=False: synced_calls.append(include_native_settings) or [{"machine": "peer-a", "synced": True}])

    def _run_pre(prompt: str, idx: int) -> str:
        res = hook_pre_invoke.process_pre_invoke({
            "conversationId": "conv-sl-dedupe",
            "cwd": str(tmp_path),
            "workspacePaths": [str(tmp_path)],
            "lastUserInput": prompt,
            "invocationNum": 0,
            "initialNumSteps": idx,
        })
        steps = res.get("injectSteps") or []
        return str((steps[0].get("systemMessage") or {}).get("systemMessage") or "") if steps else ""

    applied_local = _run_pre("/sl dedupe apply --fleet --no-fleet", 1)
    assert "[omo-native /sl instant-applied]" in applied_local
    assert synced_calls == []
    assert json.loads(settings_file.read_text(encoding="utf-8"))["usageIndicators"] == ["context", "quota", "reset"]

    sync_skipped = _run_pre("/sl sync --no-fleet", 2)
    assert "skipped" in sync_skipped and synced_calls == []

    applied_fleet = _run_pre("/sl dedupe apply --fleet", 3)
    assert "(fleet 1/1)" in applied_fleet
    assert synced_calls == [True]

    panel = _run_pre("/sl", 4)
    assert "[omo-native /sl interactive-panel]" in panel
    assert "dedupe=on (native=[context,quota,reset]" in panel


def test_gui_bridge_statusline_chip_reflects_live_sync_hub_and_prunes_dead_pid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload, _, _ = _setup_dedupe_env(tmp_path, monkeypatch, None)
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    bpath = cache_dir / "gui-bridge-state.json"
    hpath = cache_dir / "agy-hub-state.json"

    assert "⇄ gui" not in statusline.render(payload) and "hub:" not in statusline.render(payload)

    bpath.write_text(json.dumps({"ts": time.time(), "sharedServer": "auto-start", "remoteControlRunning": True}), encoding="utf-8")
    assert "⇄ gui" in statusline.render(payload)

    hpath.write_text(json.dumps({"pid": os.getpid(), "port": 4400}), encoding="utf-8")
    assert "⇄ gui+hub:4400" in statusline.render(payload)

    bpath.unlink()
    assert "◈ hub:4400" in statusline.render(payload)

    hpath.write_text(json.dumps({"pid": 99999999, "port": 4400}), encoding="utf-8")
    assert "hub:4400" not in statusline.render(payload)

    bpath.write_text(json.dumps({"ts": time.time() - 90000.0, "sharedServer": "auto-start", "remoteControlRunning": True}), encoding="utf-8")
    assert "⇄ gui" not in statusline.render(payload)

    bpath.write_text(json.dumps({"ts": time.time(), "sharedServer": "auto-start", "remoteControlRunning": True}), encoding="utf-8")
    assert statusline_ctl.run_cli(["set", "show_gui=off"]) == 0
    assert "⇄ gui" not in statusline.render(payload)
