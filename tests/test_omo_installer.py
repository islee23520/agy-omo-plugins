"""Tests for optional OmO (`omo` CLI) status checks, opt-in installer, config toggle, and fleet hooks."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import List

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_omo_shortcuts  # noqa: E402
import deploy_hc_fleet  # noqa: E402
import omo_installer  # noqa: E402


def test_opt_in_config_env_precedence_and_toggle(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / ".omo" / "agy-omo.jsonc"
    monkeypatch.delenv("AGY_OMO_WITH_OMO", raising=False)
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg))
    monkeypatch.setattr(omo_installer.harness_probe, "find_binary", lambda _n: None)

    assert omo_installer.is_omo_install_enabled(cfg_path=str(cfg)) is False

    res_on = omo_installer.set_omo_install_enabled(True, cfg_path=str(cfg), sync_fleet=False)
    assert res_on["ok"] is True and res_on["with_omo"] is True
    assert omo_installer.is_omo_install_enabled(cfg_path=str(cfg)) is True

    monkeypatch.setenv("AGY_OMO_WITH_OMO", "0")
    assert omo_installer.is_omo_install_enabled(cfg_path=str(cfg)) is False
    monkeypatch.setenv("AGY_OMO_WITH_OMO", "1")
    assert omo_installer.is_omo_install_enabled(cfg_path=str(cfg)) is True
    monkeypatch.delenv("AGY_OMO_WITH_OMO", raising=False)

    res_off = omo_installer.set_omo_install_enabled(False, cfg_path=str(cfg), sync_fleet=False)
    assert res_off["ok"] is True and res_off["with_omo"] is False
    assert omo_installer.is_omo_install_enabled(cfg_path=str(cfg)) is False

    # Alias keys under `omo` section also work cleanly
    cfg.write_text('{"omo": {"auto_install": true}}\n', encoding="utf-8")
    assert omo_installer.is_omo_install_enabled(cfg_path=str(cfg)) is True


def test_fresh_install_and_upgrade_paths_and_setup_hook(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = tmp_path / ".omo" / "agy-omo.jsonc"
    monkeypatch.delenv("AGY_OMO_WITH_OMO", raising=False)
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg))

    # 1. Default setup hook skips install when not opted-in
    skipped = omo_installer.maybe_install_during_setup(with_omo=False, no_omo=False, cfg_path=str(cfg), home=str(tmp_path), isolated=True)
    assert skipped["action"] == "skipped"
    assert skipped["installed"] is False

    # 2. Fresh install downloads official script to temp file and invokes it, cleaning up temp file
    seen_cmds: List[List[str]] = []
    bin_name = "omo.exe" if omo_installer.IS_WIN else "omo"
    target_bin = tmp_path / ".local" / "bin" / bin_name

    def fake_dl(url: str, timeout: int = 30) -> str:
        assert "https://get.omo.dev/install." in url
        return "#!/bin/sh\necho installed\n"

    def fake_run(cmd: List[str], env: dict | None = None, timeout: int = 180) -> tuple[int, str]:  # noqa: DICT_OK
        seen_cmds.append(list(cmd))
        assert Path(cmd[-1]).is_file()
        assert env and env.get("OMO_NO_MODIFY_PATH") == "1"
        target_bin.parent.mkdir(parents=True, exist_ok=True)
        target_bin.write_text("#!/bin/sh\necho 'omo 5.1.203'\n", encoding="utf-8")
        if not omo_installer.IS_WIN:
            target_bin.chmod(0o755)
        return 0, "installed omo 5.1.203"

    monkeypatch.setattr(omo_installer, "_download_text", fake_dl)
    monkeypatch.setattr(omo_installer, "_run_cmd", fake_run)
    monkeypatch.setattr(omo_installer, "_probe_omo_version", lambda _p, home=None: "5.1.203")
    monkeypatch.setattr(omo_installer, "fetch_latest_version", lambda timeout=2.0: "5.1.203")

    res_ins = omo_installer.maybe_install_during_setup(with_omo=True, no_omo=False, cfg_path=str(cfg), home=str(tmp_path), isolated=True)
    assert res_ins["ok"] is True
    assert res_ins["action"] == "installed"
    assert res_ins["installed"] is True
    assert res_ins["after"] == "5.1.203"
    assert not Path(seen_cmds[0][-1]).exists()

    # 3. Already up-to-date skips running `omo update`
    seen_cmds.clear()
    res_up = omo_installer.install_or_update(home=str(tmp_path), cfg_path=str(cfg))
    assert res_up["ok"] is True and res_up["action"] == "up_to_date"
    assert seen_cmds == []

    # 4. Outdated native binary runs `[bin_path, "update"]`
    versions = iter(["5.1.195", "5.1.203"])
    monkeypatch.setattr(omo_installer, "_probe_omo_version", lambda _p, home=None: next(versions))
    monkeypatch.setattr(omo_installer, "_run_cmd", lambda cmd, env=None, timeout=180: (seen_cmds.append(list(cmd)) or (0, "updated")))
    res_upg = omo_installer.install_or_update(home=str(tmp_path), cfg_path=str(cfg))
    assert res_upg["ok"] is True and res_upg["action"] == "upgraded"
    assert res_upg["before"] == "5.1.195" and res_upg["after"] == "5.1.203"
    assert seen_cmds == [[str(target_bin), "update"]]

    # 5. `--no-omo` explicitly overrides config even when enabled
    monkeypatch.setattr(omo_installer, "_probe_omo_version", lambda _p, home=None: "5.1.203")
    omo_installer.set_omo_install_enabled(True, cfg_path=str(cfg), sync_fleet=False)
    res_no = omo_installer.maybe_install_during_setup(with_omo=False, no_omo=True, cfg_path=str(cfg), home=str(tmp_path), isolated=False)
    assert res_no["action"] == "skipped"


def test_shortcut_registered_and_fleet_remote_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    assert agy_omo_shortcuts.PY_SCRIPT_MAP["omo"] == "omo_installer.py"
    assert "omo" in agy_omo_shortcuts.SHORTCUT_NAMES

    seen: List[List[str]] = []

    def fake_hc(args: List[str], timeout: int = 60) -> SimpleNamespace:
        seen.append(list(args))
        return SimpleNamespace(returncode=0, stdout=b'{"ok": true, "action": "upgraded", "before": "5.1.195", "after": "5.1.203"}', stderr=b"")

    import hc_fleet_transport  # noqa: PLC0415

    monkeypatch.setattr(hc_fleet_transport, "run_hc", fake_hc)
    r_u = omo_installer.deploy_remote_omo("linux-box", "unix")
    r_w = omo_installer.deploy_remote_omo("win-box", "windows")
    assert r_u["ok"] is True and r_u["action"] == "upgraded"
    assert r_w["ok"] is True and r_w["action"] == "upgraded"
    assert any("omo_installer.py" in " ".join(c) and "install --local-only" in " ".join(c) for c in seen)
    assert any("win-box" in c and "python -X utf8 -I" in " ".join(c) for c in seen)

    # Recovery command preserves --with-omo / --no-omo
    ns = SimpleNamespace(source_repo=None, profile="standalone", sync_omo_config=False, preserve_permissions=False, with_omo=True, no_omo=False)
    rec = deploy_hc_fleet._build_recovery_command(["box-a"], ns, want_omo=True)
    assert "--with-omo" in rec
    ns_env = SimpleNamespace(source_repo=None, profile="standalone", sync_omo_config=False, preserve_permissions=False, with_omo=False, no_omo=False)
    assert "--with-omo" in deploy_hc_fleet._build_recovery_command(["box-a"], ns_env, want_omo=True)


def test_codex_gate_fail_closed_regressions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import agy_omo  # noqa: PLC0415
    import hc_fleet_transport  # noqa: PLC0415

    # 1. Isolated upgrades scope HOME, BUN_INSTALL, and NPM_CONFIG_PREFIX to target home
    iso_home = tmp_path / "iso"
    for method, rel_dir, exp_key in (
        ("native", ".local/bin", "HOME"),
        ("bun", ".bun/bin", "BUN_INSTALL"),
        ("npm", ".npm-global/bin", "NPM_CONFIG_PREFIX"),
    ):
        h = iso_home / method
        b = h / rel_dir / ("omo.exe" if omo_installer.IS_WIN else "omo")
        b.parent.mkdir(parents=True, exist_ok=True)
        b.write_text("#!/bin/sh\n", encoding="utf-8")
        if not omo_installer.IS_WIN:
            b.chmod(0o755)
        seen_env: dict[str, str] = {}
        vers = iter(["5.1.195", "5.1.203"])
        monkeypatch.setattr(omo_installer, "_probe_omo_version", lambda _p, home=None, v=vers: next(v))
        monkeypatch.setattr(omo_installer, "fetch_latest_version", lambda timeout=2.0: "5.1.203")
        monkeypatch.setattr(omo_installer, "_run_cmd", lambda cmd, env=None, timeout=180, se=seen_env: (se.update(env or {}) or (0, "ok")))
        res = omo_installer.install_or_update(home=str(h))
        assert res["ok"] is True and res["action"] == "upgraded"
        assert str(h) in seen_env.get(exp_key, ""), (method, exp_key, seen_env.get(exp_key))

    # 2. Post-upgrade binary disappearance or remaining behind latest fails closed (ok=False, action="error")
    h_bad = tmp_path / "post_bad"
    b_bad = h_bad / ".local" / "bin" / ("omo.exe" if omo_installer.IS_WIN else "omo")
    b_bad.parent.mkdir(parents=True, exist_ok=True)
    b_bad.write_text("#!/bin/sh\n", encoding="utf-8")
    if not omo_installer.IS_WIN:
        b_bad.chmod(0o755)
    monkeypatch.setattr(omo_installer, "fetch_latest_version", lambda timeout=2.0: "5.1.203")
    monkeypatch.setattr(omo_installer, "_probe_omo_version", lambda _p, home=None: "5.1.195")
    monkeypatch.setattr(omo_installer, "_run_cmd", lambda cmd, env=None, timeout=180: (0, "no-op"))
    res_behind = omo_installer.install_or_update(home=str(h_bad))
    assert res_behind["ok"] is False and res_behind["action"] == "error" and "behind latest" in str(res_behind.get("error"))

    monkeypatch.setattr(omo_installer, "_run_cmd", lambda cmd, env=None, timeout=180: (b_bad.unlink() or (0, "vanished")))
    res_gone = omo_installer.install_or_update(home=str(h_bad))
    assert res_gone["ok"] is False and res_gone["action"] == "error"

    # 3. Remote receipt validation rejects empty stdout, malformed JSON, nonzero rc with ok=true, truthy string "false", and unhashable action ([]/{})
    for bad_rc, bad_out in (
        (0, b""),
        (0, b"{not-json"),
        (1, b'{"ok": true, "action": "upgraded"}'),
        (0, b'{"ok": "false", "action": "upgraded"}'),
        (0, b'{"ok": true, "action": "unknown"}'),
        (0, b'{"ok": true, "action": []}'),
        (0, b'{"ok": true, "action": {}}'),
    ):
        monkeypatch.setattr(hc_fleet_transport, "run_hc", lambda args, timeout=60, r=bad_rc, o=bad_out: SimpleNamespace(returncode=r, stdout=o, stderr=b""))
        r_bad = omo_installer.deploy_remote_omo("peer-bad", "unix")
        assert r_bad["ok"] is False and r_bad["action"] == "error", (bad_rc, bad_out, r_bad)

    # 4. enable/disable merges per-host via remote CLI, continues past host-1 error, and propagates ok=False
    cfg = tmp_path / "toggle-agy-omo.jsonc"
    monkeypatch.setattr(omo_installer.harness_probe, "find_binary", lambda n: "/usr/bin/hc" if n == "hc" else None)
    monkeypatch.setattr(hc_fleet_transport, "list_machines", lambda: [{"name": "h1", "state": "connected"}, {"name": "h2", "state": "connected"}])
    monkeypatch.setattr(hc_fleet_transport, "detect_os", lambda _m: "unix")
    attempted: List[str] = []

    def fake_toggle_hc(args: List[str], timeout: int = 45) -> SimpleNamespace:
        host = args[args.index("--on") + 1]
        attempted.append(host)
        assert "enable --local-only" in " ".join(args)
        if host == "h1":
            raise hc_fleet_transport.FleetDeployError("h1 down")
        return SimpleNamespace(returncode=0, stdout=b'{"ok": true, "with_omo": true}', stderr=b"")

    monkeypatch.setattr(hc_fleet_transport, "run_hc", fake_toggle_hc)
    tog = omo_installer.set_omo_install_enabled(True, cfg_path=str(cfg), sync_fleet=True)
    assert attempted == ["h1", "h2"]
    assert tog["ok"] is False
    assert tog["fleet_sync"][0]["synced"] is False and tog["fleet_sync"][1]["synced"] is True

    # 5. Explicit --only missing or unreachable fails fleet install
    monkeypatch.setattr(omo_installer, "install_or_update", lambda force=False: {"ok": True, "action": "up_to_date"})
    monkeypatch.setattr(hc_fleet_transport, "list_machines", lambda: [{"name": "peer-off", "state": "disconnected", "why": "offline"}])
    rep_miss, rc_miss = omo_installer.install_or_update_fleet(only=["missing-host"])
    assert rc_miss == 1 and rep_miss["ok"] is False and rep_miss["fleet"][0]["status"] == "missing"
    rep_unr, rc_unr = omo_installer.install_or_update_fleet(only=["peer-off"])
    assert rc_unr == 1 and rep_unr["ok"] is False and rep_unr["fleet"][0]["status"] == "unreachable"

    # 6. AGY_OMO_WITH_OMO=1 resolves consistently for isolated setup and fleet
    monkeypatch.setenv("AGY_OMO_WITH_OMO", "1")
    assert omo_installer.resolve_setup_omo_policy(with_omo=False, no_omo=False, cfg_path=str(cfg)) is True
    assert omo_installer.resolve_setup_omo_policy(with_omo=False, no_omo=True, cfg_path=str(cfg)) is False
    monkeypatch.delenv("AGY_OMO_WITH_OMO", raising=False)

    # 7. agy-omo update --repo propagates repo_update error status to rc=1
    monkeypatch.setattr(agy_omo.plugin_self_update, "run_self_update", lambda fleet=False: {"status": "error", "error": "install failed"})
    monkeypatch.setattr(agy_omo.agent_frontmatter, "audit_agents_dir", lambda: {"ok": True})
    monkeypatch.setattr(agy_omo.tool_updates, "check_all", lambda force_refresh=True, timeout=3.0: {"outdated": [], "tools": {}})
    assert agy_omo.cmd_update(fleet=False, pull_repo=True) == 1


def test_codex_round2_probe_only_and_worker_regressions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import hc_fleet_transport  # noqa: PLC0415
    import tool_updates  # noqa: PLC0415
    import tool_updates_fleet  # noqa: PLC0415

    # 1. Failed `omo --version` (rc=1 with version in stderr) is rejected; scoped HOME is passed
    seen_probe_env: dict[str, str] = {}

    def fake_probe_sub(cmd: List[str], env: dict | None = None, **_kw: object) -> SimpleNamespace:  # noqa: DICT_OK, OBJECT_OK
        seen_probe_env.update(env or {})
        return SimpleNamespace(returncode=1, stdout="", stderr="error: omo 5.1.203\n")

    monkeypatch.setattr(omo_installer.subprocess, "run", fake_probe_sub)
    assert omo_installer._probe_omo_version("/fake/omo", home=str(tmp_path)) is None
    assert seen_probe_env.get("HOME") == str(tmp_path)

    # 2. CLI `--only` rejects `--local-only` conflict AND fails closed when `hc` is missing without running local install
    local_called = {"n": 0}
    monkeypatch.setattr(omo_installer, "install_or_update", lambda force=False: (local_called.__setitem__("n", local_called["n"] + 1) or {"ok": True}))
    monkeypatch.setattr(omo_installer.harness_probe, "find_binary", lambda _n: None)
    monkeypatch.setattr(hc_fleet_transport, "list_machines", lambda: (_ for _ in ()).throw(hc_fleet_transport.FleetDeployError("hc missing")))
    assert omo_installer.main(["install", "--only", "missing", "--local-only"]) == 1
    assert omo_installer.main(["install", "--only", "missing"]) == 1
    assert omo_installer.main(["update", "--only", "missing"]) == 1
    assert local_called["n"] == 0

    # 3. Fleet worker catches detect_os exceptions per host without losing sibling results
    monkeypatch.setattr(hc_fleet_transport, "list_machines", lambda: [{"name": "bad-os", "state": "connected"}, {"name": "good-os", "state": "connected"}])
    monkeypatch.setattr(hc_fleet_transport, "detect_os", lambda h: (_ for _ in ()).throw(hc_fleet_transport.FleetDeployError("os fail")) if h == "bad-os" else "unix")
    monkeypatch.setattr(omo_installer, "deploy_remote_omo", lambda h, o, force=False: {"machine": h, "os": o, "ok": True, "action": "up_to_date"})
    rep_w, rc_w = omo_installer.install_or_update_fleet(only=["bad-os", "good-os"])
    assert rc_w == 1 and rep_w["ok"] is False
    by_h = {r["machine"]: r for r in rep_w["fleet"]}
    assert by_h["bad-os"]["ok"] is False and by_h["good-os"]["ok"] is True

    # 4. SessionStart tool_updates_fleet fails closed when omo vanishes after exit-0 upgrade command
    seq = iter([
        {"omo": ("5.1.195", "native", "/bin/omo")},
        {"omo": (None, "native", None)},
    ])
    monkeypatch.setattr(tool_updates, "detect_local_tools", lambda: next(seq))
    monkeypatch.setattr(tool_updates_fleet.os.path, "isfile", lambda _p: True)
    monkeypatch.setattr(tool_updates_fleet, "_run_cmd", lambda cmd, timeout=180: (0, "done"))
    r_van = tool_updates_fleet.upgrade_local_tool("omo")
    assert r_van["status"] == "error" and "missing" in str(r_van.get("error"))

    # 5. Recovery command serializes resolved policy as explicit --no-omo when AGY_OMO_WITH_OMO=0
    ns = SimpleNamespace(source_repo=None, profile="standalone", sync_omo_config=False, preserve_permissions=False, with_omo=False, no_omo=False)
    assert "--no-omo" in deploy_hc_fleet._build_recovery_command(["box-a"], ns, want_omo=False)


def test_codex_round3_real_probe_and_malformed_semver_regressions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import tool_updates  # noqa: PLC0415
    import tool_updates_fleet  # noqa: PLC0415

    # 1. Consolidated strict SemVer extraction accepts valid v-prefix & build metadata and rejects malformed `5.1.195-beta..1`
    assert omo_installer._extract_valid_semver("omo 5.1.195-beta..1") is None
    assert tool_updates._extract_omo_version_str("omo 5.1.195-beta..1") is None
    for sample, exp in (
        ("omo 5.1.203", "5.1.203"),
        ("omo v5.1.203", "5.1.203"),
        ("omo 5.1.203+build.7", "5.1.203+build.7"),
        ("omo v5.1.203-beta.1+sha.9 (engine: x)", "5.1.203-beta.1+sha.9"),
    ):
        assert omo_installer._extract_valid_semver(sample) == exp
        assert tool_updates._extract_omo_version_str(sample) == exp
    h_mal = tmp_path / "mal"
    b_mal = h_mal / ".local" / "bin" / ("omo.exe" if omo_installer.IS_WIN else "omo")
    b_mal.parent.mkdir(parents=True, exist_ok=True)
    b_mal.write_text("#!/bin/sh\n", encoding="utf-8")
    if not omo_installer.IS_WIN:
        b_mal.chmod(0o755)
    monkeypatch.setattr(omo_installer, "fetch_latest_version", lambda timeout=2.0: "5.1.203")
    monkeypatch.setattr(
        omo_installer.subprocess,
        "run",
        lambda cmd, **kw: SimpleNamespace(returncode=0, stdout="omo 5.1.195-beta..1\n", stderr=""),
    )
    res_mal = omo_installer.install_or_update(home=str(h_mal))
    assert res_mal["ok"] is False and res_mal["action"] == "error"

    # 2. Real tool_updates._probe_omo_tool() + tool_updates_fleet.upgrade_local_tool("omo") fails closed on rc=1 + version in stderr
    monkeypatch.setattr(tool_updates.harness_probe, "find_binary", lambda n: str(b_mal) if n == "omo" else None)
    probe_seq = iter([
        SimpleNamespace(returncode=0, stdout="omo 5.1.195\n", stderr=""),
        SimpleNamespace(returncode=1, stdout="", stderr="error: omo 5.1.203\n"),
    ])
    monkeypatch.setattr(omo_installer.subprocess, "run", lambda cmd, **kw: next(probe_seq))
    monkeypatch.setattr(tool_updates_fleet, "_run_cmd", lambda cmd, timeout=180: (0, "updated"))
    res_ss = tool_updates_fleet.upgrade_local_tool("omo")
    assert res_ss["status"] == "error" and res_ss["after"] is None
