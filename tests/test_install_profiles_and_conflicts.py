from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
for p in (str(REPO_ROOT), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import agy_omo  # noqa: E402
import agy_omo_shortcuts  # noqa: E402
import doctor  # noqa: E402
import fabric_subsystems  # noqa: E402
import install_backup  # noqa: E402
import install_conflicts  # noqa: E402
import install_profile  # noqa: E402
import install_tree  # noqa: E402


def _make_exec(path: Path, body: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o755)
    return path


def test_resolve_profile_defaults_to_standalone_without_omo_ai() -> None:
    assert "standalone" in install_profile.VALID_PROFILES
    assert install_profile.resolve_profile(None, False) == ("standalone", None)
    assert install_profile.resolve_profile("auto", False) == ("standalone", None)
    assert install_profile.resolve_profile("auto", True) == ("standalone", None)
    assert install_profile.resolve_profile("standalone", False) == ("standalone", None)
    assert install_profile.resolve_profile("standard", False) == ("standalone", None)
    assert install_profile.resolve_profile("full", False) == ("standalone", None)
    assert install_profile.resolve_profile("lite", False) == ("lite", None)
    assert install_profile.resolve_profile("lite", True) == ("lite", None)
    assert install_profile.resolve_profile(None, True, lite_flag=True) == ("lite", None)


def test_lite_install_without_omo_ai_and_minimal_mcps(tmp_path: Path) -> None:
    fake_home = tmp_path / "lite_home"
    fake_home.mkdir()
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()
    base_env = {
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "OMO_AI_ROOT": str(tmp_path / "no-such-omo"),
        "PATH": str(empty_bin),
        "OMO_IN_FLEET_DEPLOY": "1",
    }

    res = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "install.py"), "--lite", "--no-fleet", "--no-default-agent", "--no-hc-templates"],
        capture_output=True,
        text=True,
        env=base_env,
        timeout=30,
    )
    assert res.returncode == 0, f"stdout={res.stdout}\nstderr={res.stderr}"
    payload = json.loads(res.stdout)
    assert payload["ok"] is True
    assert payload["profile"] == "lite"
    assert "omo_sync" not in payload

    plugins_dir = fake_home / ".gemini" / "config" / "plugins"
    native_dir = plugins_dir / "omo-native"
    assert native_dir.is_dir()
    assert not (plugins_dir / "omo-bundle").exists()

    cfg = json.loads((fake_home / ".gemini" / "config" / "config.json").read_text(encoding="utf-8"))
    assert cfg["plugins"]["swarm"]["enabled"] is True
    assert cfg["plugins"]["omo-native"]["enabled"] is True
    assert "omo-bundle" not in cfg["plugins"]

    manifest = json.loads((native_dir / ".install-profile.json").read_text(encoding="utf-8"))
    assert manifest["profile"] == "lite"
    assert manifest["enabled_mcps"] == []
    assert "computer" in manifest["skipped_mcps"]
    assert "fap" in manifest["skipped_mcps"]
    assert json.loads((native_dir / "mcp_config.json").read_text(encoding="utf-8"))["mcpServers"] == {}

    # Doctor returns 0 and treats missing omo-ai as healthy in lite mode
    doc = payload["doctor"]
    assert doc["install_profile"]["profile"] == "lite"
    assert doc["omo_ai_required"] is False
    assert doc["omo_builtins"]["adapter_status"] == "lite_zero_omo"

    # Source repo MCP configs remain 12/12 untouched
    assert fabric_subsystems.audit_mcp_configs()["ok"] is True

    # With hc + codex present in explicit lite mode, only relay and agents are enabled
    bin_with_hc = tmp_path / "bin_hc"
    _make_exec(bin_with_hc / "hc")
    _make_exec(bin_with_hc / "codex")
    lite_hc_home = tmp_path / "lite_hc_home"
    lite_hc_home.mkdir()
    lite_hc_env = {**base_env, "HOME": str(lite_hc_home), "USERPROFILE": str(lite_hc_home), "PATH": str(bin_with_hc)}
    res_lite_hc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "install.py"), "--profile", "lite", "--no-fleet", "--no-default-agent", "--no-hc-templates"],
        capture_output=True,
        text=True,
        env=lite_hc_env,
        timeout=30,
    )
    assert res_lite_hc.returncode == 0, f"stdout={res_lite_hc.stdout}\nstderr={res_lite_hc.stderr}"
    lite_mcps = json.loads((lite_hc_home / ".gemini" / "config" / "plugins" / "omo-native" / "mcp_config.json").read_text(encoding="utf-8"))["mcpServers"]
    assert sorted(lite_mcps.keys()) == ["agents", "relay"]


def test_standalone_readiness_fallback_wrappers_and_lite_upgrade(tmp_path: Path) -> None:
    src_native_mcp_path = REPO_ROOT / "plugins" / "omo-native" / "mcp_config.json"
    src_bundle_mcp_path = REPO_ROOT / "plugins" / "omo-bundle" / "mcp_config.json"
    src_native_mcp = src_native_mcp_path.read_text(encoding="utf-8")
    src_bundle_mcp = src_bundle_mcp_path.read_text(encoding="utf-8")

    # Zero-omo-ai readiness still unlocks pure-Python & standalone MCPs
    readiness_absent = install_profile.detect_mcp_readiness(
        home=str(tmp_path),
        is_win=False,
        omo_ai_root="/nonexistent",
        omo_ai_installed=False,
        probes={
            "hc": False,
            "codex": False,
            "claude": False,
            "bun_ok": False,
            "fap_drivers": False,
            "lsp": False,
            "computer": False,
            "ast-grep": False,
            "bsk": False,
        },
    )
    for always_on in ("omo-memory", "sessions", "visualize", "agents", "context7", "grep_app"):
        assert readiness_absent[always_on] is True
    for missing_opt in ("lsp", "computer", "ast-grep", "bsk", "relay", "fap"):
        assert readiness_absent[missing_opt] is False

    # Standalone (and standard/full aliases) keeps fallback wrappers registered even when binaries are absent,
    # while still gating fap & relay on readiness and skipping user conflicts.
    for prof in ("standalone", "standard", "full"):
        native_dst = tmp_path / f"native_{prof}"
        bundle_dst = tmp_path / f"bundle_{prof}"
        native_dst.mkdir()
        bundle_dst.mkdir()
        (native_dst / "mcp_config.json").write_text(src_native_mcp, encoding="utf-8")
        (bundle_dst / "mcp_config.json").write_text(src_bundle_mcp, encoding="utf-8")
        nat_res = install_profile.render_installed_mcp_config(str(native_dst), prof, readiness_absent, skip_mcps=["context7"])
        bun_res = install_profile.render_installed_mcp_config(str(bundle_dst), prof, readiness_absent)
        assert nat_res["enabled"] == ["agents", "computer", "grep_app", "lsp", "sessions", "visualize"]
        assert sorted(nat_res["skipped"]) == ["context7", "fap", "relay"]
        assert bun_res["enabled"] == ["ast-grep", "bsk", "omo-memory"]
        assert bun_res["skipped"] == []

    # When hc + POSIX bun + fap_drivers are ready, relay & fap activate; Windows still disables fap
    ready_posix = install_profile.detect_mcp_readiness(
        home=str(tmp_path),
        is_win=False,
        omo_ai_root="/nonexistent",
        omo_ai_installed=False,
        probes={"hc": True, "bun_ok": True, "fap_drivers": True, "lsp": False, "computer": False, "ast-grep": False, "bsk": False},
    )
    assert ready_posix["fap"] is True and ready_posix["relay"] is True
    win_ready = install_profile.detect_mcp_readiness(
        home=str(tmp_path),
        is_win=True,
        omo_ai_root="/nonexistent",
        omo_ai_installed=False,
        probes={"hc": False, "bun_ok": True, "fap_drivers": True, "computer": True, "lsp": False, "ast-grep": False, "bsk": False},
    )
    assert win_ready["fap"] is False and win_ready["computer"] is True and win_ready["relay"] is False

    # render_mcp_payload rewrites python3 -> python on Windows and keeps python3 on POSIX for standalone & lite
    lite_ready = {**ready_posix, "agents_lite_ready": True}
    for prof, rd in (("standalone", ready_posix), ("lite", lite_ready)):
        win_bytes, win_en, _ = install_profile.render_mcp_payload(str(src_native_mcp_path), prof, rd, is_win=True)
        unix_bytes, unix_en, _ = install_profile.render_mcp_payload(str(src_native_mcp_path), prof, rd, is_win=False)
        assert win_en == unix_en
        win_cfg = json.loads(win_bytes.decode("utf-8"))["mcpServers"]
        unix_cfg = json.loads(unix_bytes.decode("utf-8"))["mcpServers"]
        assert win_cfg["agents"]["command"] == "python"
        assert unix_cfg["agents"]["command"] == "python3"
        assert '"python3"' not in win_bytes.decode("utf-8")

    # Upgrading lite -> standalone re-enables full standalone MCPs including omo-memory and fallback wrappers
    upg_plugins = tmp_path / "upg_plugins"
    upg_native = upg_plugins / "omo-native"
    upg_bundle = upg_plugins / "omo-bundle"
    upg_native.mkdir(parents=True)
    (upg_native / "mcp_config.json").write_text(src_native_mcp, encoding="utf-8")
    lite_info = install_profile.apply_post_copy_profile(
        str(upg_plugins), "lite", "/nonexistent", False, (), False, home=str(tmp_path)
    )
    assert lite_info["profile"] == "lite"
    assert install_profile.is_lite_profile(str(upg_native)) is True
    assert "omo-memory" not in lite_info["enabled_mcps"]

    upg_bundle.mkdir(parents=True)
    (upg_native / "mcp_config.json").write_text(src_native_mcp, encoding="utf-8")
    (upg_bundle / "mcp_config.json").write_text(src_bundle_mcp, encoding="utf-8")
    sa_info = install_profile.apply_post_copy_profile(
        str(upg_plugins), "standalone", "/nonexistent", False, (), False, home=str(tmp_path)
    )
    assert sa_info["profile"] == "standalone"
    assert install_profile.is_lite_profile(str(upg_native)) is False
    for expected in ("agents", "ast-grep", "bsk", "computer", "context7", "grep_app", "lsp", "omo-memory", "sessions", "visualize"):
        assert expected in sa_info["enabled_mcps"]


def test_standalone_binary_probing_in_detect_mcp_readiness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_home = tmp_path / "probe_home"
    local_bin = fake_home / ".local" / "bin"
    local_bin.mkdir(parents=True)
    for var in ("BSK_BIN", "AGY_LSP_BIN", "AGY_DESKTOP_MCP_BIN", "SENPI_DESKTOP_ENGINE", "FAP_DRIVERS_ROOT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("PATH", str(local_bin))

    # Empty home: standalone optional binaries report False, built-in/pure-Python MCPs report True
    empty_r = install_profile.detect_mcp_readiness(home=str(fake_home), is_win=False, omo_ai_root="/nonexistent", omo_ai_installed=False)
    assert empty_r["omo-memory"] is True and empty_r["sessions"] is True
    assert empty_r["ast-grep"] is False and empty_r["bsk"] is False and empty_r["lsp"] is False and empty_r["computer"] is False

    # shadow-utils sg (without "ast-grep" in --version) is rejected; real ast-grep sg is accepted
    if os.name != "nt":
        sg_path = _make_exec(local_bin / "sg", "#!/bin/sh\necho 'shadow-utils sg 4.13'\n")
        assert install_profile.detect_mcp_readiness(home=str(fake_home), is_win=False)["ast-grep"] is False
        _make_exec(sg_path, "#!/bin/sh\necho 'ast-grep 0.44.0'\n")
        assert install_profile.detect_mcp_readiness(home=str(fake_home), is_win=False)["ast-grep"] is True
        sg_path.unlink()

    # Standalone binary paths: ast-grep, bsk, agent-lsp engine, cua-driver engine
    _make_exec(local_bin / "ast-grep")
    _make_exec(local_bin / "bsk")
    host = install_profile.engine_installer.detect_host()
    if host:
        _make_exec(fake_home / ".omo" / "engines" / "agent-lsp" / host / "agent-lsp")
        _make_exec(fake_home / ".omo" / "engines" / "cua-driver" / host / "cua-driver")
    else:
        _make_exec(local_bin / "agent-lsp")
        _make_exec(local_bin / "cua-driver")

    ready = install_profile.detect_mcp_readiness(home=str(fake_home), is_win=False, omo_ai_root="/nonexistent", omo_ai_installed=False)
    assert ready["ast-grep"] is True
    assert ready["bsk"] is True
    assert ready["lsp"] is True
    assert ready["computer"] is True


def test_mcp_conflict_detection_name_url_role_alias_and_check_only_cli(tmp_path: Path) -> None:
    home = tmp_path / "h"
    gem = home / ".gemini" / "config"
    cli = home / ".gemini" / "antigravity-cli"
    plug = gem / "plugins"
    (cli).mkdir(parents=True)
    (gem).mkdir(parents=True)
    (plug / "third-party").mkdir(parents=True)

    (cli / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"context7": {"url": "https://example.invalid"}, "playwright-mcp": {"command": "npx"}}}),
        encoding="utf-8",
    )
    (gem / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"my-code-search": {"url": "https://mcp.grep.app"}, "ast_grep": {"command": "ast-grep"}}}),
        encoding="utf-8",
    )
    (plug / "third-party" / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"memory": {"command": "mem-srv"}, "third-party-memory": {"url": "https://example.invalid/mem"}}}),
        encoding="utf-8",
    )

    scan = install_conflicts.scan_conflicts(str(home), str(gem), str(cli), str(plug), is_win=False)
    assert scan["ok"] is False
    assert scan["skip_mcps"] == ["ast-grep", "bsk", "context7", "grep_app", "omo-memory"]
    assert not any(c.get("user_server") == "third-party-memory" for c in scan["conflicts"])
    by_mcp = {c["our_mcp"]: c["match_by"] for c in scan["conflicts"] if c["kind"] == "mcp"}
    assert by_mcp == {
        "context7": "name",
        "grep_app": "url",
        "bsk": "role_alias",
        "ast-grep": "role_alias",
        "omo-memory": "role_alias",
    }

    # --check-conflicts is strictly read-only (zero files created)
    before_files = sorted(str(p) for p in home.rglob("*"))
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "install.py"), "--check-conflicts"],
        capture_output=True,
        text=True,
        env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)},
        timeout=15,
    )
    assert proc.returncode == 1
    out = json.loads(proc.stdout)
    assert out["skip_mcps"] == ["ast-grep", "bsk", "context7", "grep_app", "omo-memory"]
    assert sorted(str(p) for p in home.rglob("*")) == before_files


def test_user_skill_protection_main_agent_statusline_and_hygiene_fixes(tmp_path: Path) -> None:
    home = tmp_path / "h"
    gem = home / ".gemini" / "config"
    cli = home / ".gemini" / "antigravity-cli"
    plug = gem / "plugins"
    for d in (gem / "skills" / "logs", gem / "skills" / "sl", cli, plug / "rival" / "agents", plug / "omo-native" / "agents", plug / "omo-bundle" / "skills" / "ultimate-browsing"):
        d.mkdir(parents=True, exist_ok=True)

    # User-authored /logs skill vs our own /sl skill
    user_logs = gem / "skills" / "logs" / "SKILL.md"
    user_logs.write_text("# My Personal Logs Helper\nCustom instructions.\n", encoding="utf-8")
    our_sl = gem / "skills" / "sl" / "SKILL.md"
    our_sl.write_text((REPO_ROOT / "plugins" / "omo-native" / "skills" / "sl" / "SKILL.md").read_text(encoding="utf-8"), encoding="utf-8")

    # Rival plugin with mainAgent: true in plugin.json AND agent frontmatter
    (plug / "rival" / "plugin.json").write_text(json.dumps({"name": "rival", "mainAgent": True}), encoding="utf-8")
    (plug / "rival" / "agents" / "boss.md").write_text("---\nname: boss\nmainAgent: true\n---\n# Boss\n", encoding="utf-8")

    # Custom AGY statusLine command
    (cli / "settings.json").write_text(json.dumps({"statusLine": {"type": "command", "command": "~/.local/bin/my-bar"}}), encoding="utf-8")

    # Broken symlink, stale agent, stale skill, non-executable CLI shim (POSIX)
    broken_link = plug / "dangling-link"
    if os.name != "nt":
        os.symlink(str(tmp_path / "does-not-exist"), str(broken_link))
    stale_agent = plug / "omo-native" / "agents" / "omo.md"
    stale_agent.write_text("# stale\n", encoding="utf-8")
    shim = home / ".local" / "bin" / "agy-omo"
    shim.parent.mkdir(parents=True, exist_ok=True)
    shim.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    if os.name != "nt":
        shim.chmod(0o644)

    scan = install_conflicts.scan_conflicts(str(home), str(gem), str(cli), str(plug), is_win=False, native_src_dir=str(REPO_ROOT / "plugins" / "omo-native"))
    kinds = {c["kind"] for c in scan["conflicts"]}
    assert {"global_skill", "main_agent", "statusline", "stale_file"}.issubset(kinds)
    assert scan["skip_global_skills"] == ["logs"]
    ma_agents = {(c["plugin"], c["agent"]) for c in scan["conflicts"] if c["kind"] == "main_agent"}
    assert ("rival", "rival") in ma_agents and ("rival", "boss") in ma_agents
    if os.name != "nt":
        assert "broken_symlink" in kinds and "permissions" in kinds

    backup_root = install_backup.default_backup_root(str(home))
    fixed = install_conflicts.apply_conflict_fixes(scan, str(home), str(gem), str(cli), str(plug), is_win=False, backup_root=backup_root)
    assert fixed["ok"] is True
    assert not stale_agent.exists()
    assert not (plug / "omo-bundle" / "skills" / "ultimate-browsing").exists()
    chain = json.loads((cli / "agy-statusline-chain.json").read_text(encoding="utf-8"))
    assert chain["command"] == "~/.local/bin/my-bar"
    if os.name != "nt":
        assert not os.path.lexists(str(broken_link))
        assert os.access(str(shim), os.X_OK)

    # copy_plugin_tree respects skip_global_skills and leaves user's /logs intact
    install_tree.copy_plugin_tree(
        str(REPO_ROOT / "plugins" / "omo-native"),
        str(plug / "omo-native"),
        is_win=False,
        pname="omo-native",
        skip_global_skills=set(fixed["skip_global_skills"]),
    )
    assert user_logs.read_text(encoding="utf-8") == "# My Personal Logs Helper\nCustom instructions.\n"
    assert (gem / "skills" / "gui" / "SKILL.md").is_file()

    # Windows wrong-OS python3 detection & fix
    win_hooks = plug / "omo-native" / "hooks.json"
    win_hooks.write_text('{"command": "python3 -X utf8 -I hook.py"}\n', encoding="utf-8")
    win_scan = install_conflicts.scan_conflicts(str(home), str(gem), str(cli), str(plug), is_win=True)
    assert any(c["kind"] == "wrong_os_python" for c in win_scan["conflicts"])
    install_conflicts.apply_conflict_fixes(win_scan, str(home), str(gem), str(cli), str(plug), is_win=True)
    assert "python -X utf8 -I hook.py" in win_hooks.read_text(encoding="utf-8")


def test_backup_snapshot_pruning_atomic_restore_and_traversal_rejection(tmp_path: Path) -> None:
    home = tmp_path / "home"
    backup_root = install_backup.default_backup_root(str(home))
    f1 = home / ".gemini" / "config" / "config.json"
    f2 = home / ".gemini" / "antigravity-cli" / "settings.json"
    f1.parent.mkdir(parents=True)
    f2.parent.mkdir(parents=True)
    f1.write_text('{"v": 1}\n', encoding="utf-8")
    f2.write_text('{"theme": "dark"}\n', encoding="utf-8")

    # Create 12 snapshots and verify pruning keeps latest 10
    snap_ids = []
    for i in range(12):
        f1.write_text(json.dumps({"v": i}) + "\n", encoding="utf-8")
        res = install_backup.create_backup([str(f1), str(f2)], backup_root, label="install")
        assert res["ok"] is True and res["backed_up"] == 2
        snap_ids.append(str(res["snapshot_id"]))

    snaps = install_backup.list_backups(backup_root)
    assert len(snaps) == 10
    assert snaps[0]["id"] == snap_ids[-1]

    # Mutate files then restore latest
    f1.write_text('{"v": 999}\n', encoding="utf-8")
    f2.write_text('{"theme": "broken"}\n', encoding="utf-8")
    restored = install_backup.restore_backup(backup_root, snapshot_id="latest")
    assert restored["ok"] is True and restored["count"] == 2
    assert json.loads(f1.read_text(encoding="utf-8")) == {"v": 11}
    assert json.loads(f2.read_text(encoding="utf-8")) == {"theme": "dark"}

    # Path traversal in snapshot_id rejected
    bad_id = install_backup.restore_backup(backup_root, snapshot_id="../escape")
    assert bad_id["ok"] is False and "path_traversal" in str(bad_id["error"])

    # Path traversal in manifest stored_rel rejected
    evil_snap = Path(backup_root) / "evil-rel"
    evil_snap.mkdir(parents=True)
    (evil_snap / "manifest.json").write_text(
        json.dumps({"id": "evil-rel", "files": [{"original_path": str(f1), "stored_rel": "../../etc/passwd", "sha256": "0" * 64}]}),
        encoding="utf-8",
    )
    res_evil_rel = install_backup.restore_backup(backup_root, snapshot_id="evil-rel")
    assert res_evil_rel["ok"] is False and "path_traversal" in str(res_evil_rel["error"])

    # Path traversal in manifest original_path rejected
    evil_target = Path(backup_root) / "evil-target"
    (evil_target / "files").mkdir(parents=True)
    payload = b"hello"
    (evil_target / "files" / "a.txt").write_bytes(payload)
    (evil_target / "manifest.json").write_text(
        json.dumps({"id": "evil-target", "files": [{"original_path": str(home) + "/../escaped.txt", "stored_rel": "files/a.txt", "sha256": install_backup._sha256_bytes(payload)}]}),
        encoding="utf-8",
    )
    res_evil_target = install_backup.restore_backup(backup_root, snapshot_id="evil-target")
    assert res_evil_target["ok"] is False and "path_traversal" in str(res_evil_target["error"])

    # Checksum tampering rejected without writing any file
    latest_dir = Path(snaps[0]["path"])
    manifest_data = json.loads((latest_dir / "manifest.json").read_text(encoding="utf-8"))
    tampered_stored = latest_dir / manifest_data["files"][0]["stored_rel"]
    tampered_stored.write_bytes(b"corrupted!")
    f1.write_text('{"v": "stay-intact"}\n', encoding="utf-8")
    res_tampered = install_backup.restore_backup(backup_root, snapshot_id=snaps[0]["id"])
    assert res_tampered["ok"] is False and "checksum_mismatch" in str(res_tampered["error"])
    assert json.loads(f1.read_text(encoding="utf-8")) == {"v": "stay-intact"}

    # CLI `install.py --restore <id>` restores an intact snapshot
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "install.py"), "--restore", snaps[1]["id"]],
        capture_output=True,
        text=True,
        env={**os.environ, "HOME": str(home), "USERPROFILE": str(home)},
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["ok"] is True
    assert json.loads(f1.read_text(encoding="utf-8")) == {"v": 10}


def test_cli_shortcuts_cmd_start_lite_and_doctor_registration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for mod in ("install_profile", "install_conflicts", "install_backup"):
        assert mod in doctor.REQUIRED_SCRIPTS
        assert f"{mod}.py" in fabric_subsystems.SUBSYSTEM_OWNERS["ops"]
    assert "conflicts" in agy_omo_shortcuts.SHORTCUT_NAMES
    assert "restore" in agy_omo_shortcuts.SHORTCUT_NAMES
    assert agy_omo_shortcuts.PY_SCRIPT_MAP["conflicts"] == "install_conflicts.py"
    assert agy_omo_shortcuts.PY_SCRIPT_MAP["restore"] == "install_backup.py"

    # agy-omo cmd_start suppresses missing omo-ai warning in lite mode
    fake_home = tmp_path / "start_home"
    native_dir = fake_home / ".gemini" / "config" / "plugins" / "omo-native"
    install_profile.write_profile_manifest(str(native_dir), "lite", [], ["computer"])
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setattr(agy_omo.ea, "probe_harnesses", lambda live_check=False: {"omo": {"usable": False}, "agy": {"usable": False}})
    monkeypatch.setattr(agy_omo.ea, "find_binary", lambda _name: None)
    assert agy_omo.cmd_start(["-c"], no_update_check=True) == 1
    err_lite = capsys.readouterr().err
    assert "omo.dev` (`omo-ai`) is not installed" not in err_lite

    # Standalone/full profile also runs zero-omo cleanly with no missing omo-ai warning
    install_profile.write_profile_manifest(str(native_dir), "standalone", ["agents"], [])
    assert agy_omo.cmd_start(["-c"], no_update_check=True) == 1
    err_full = capsys.readouterr().err
    assert "omo.dev` (`omo-ai`) is not installed" not in err_full

    # doctor.py --fix fixes a broken symlink and includes install_profile & conflicts
    if os.name != "nt":
        d_home = tmp_path / "doc_home"
        d_plug = d_home / ".gemini" / "config" / "plugins"
        d_plug.mkdir(parents=True)
        d_link = d_plug / "broken-test-link"
        os.symlink(str(tmp_path / "missing-target"), str(d_link))
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "doctor.py"), "--fix"],
            capture_output=True,
            text=True,
            env={**os.environ, "HOME": str(d_home), "USERPROFILE": str(d_home)},
            timeout=20,
        )
        assert not os.path.lexists(str(d_link))
        doc_out = json.loads(proc.stdout)
        assert "install_profile" in doc_out
        assert any(fx["action"] == "removed_broken_symlink" for fx in doc_out["conflicts"]["fixes_applied"])


def test_doctor_passes_real_readiness_and_fails_on_missing_ready_conditional_mcp(tmp_path: Path) -> None:
    fake_home = tmp_path / "doc_ready_home"
    fake_home.mkdir()
    bin_with_hc = tmp_path / "bin_with_hc"
    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()
    _make_exec(bin_with_hc / "hc")

    base_env = {
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "OMO_AI_ROOT": str(tmp_path / "no-such-omo"),
        "OMO_IN_FLEET_DEPLOY": "1",
    }
    inst = subprocess.run(
        [
            sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "install.py"),
            "--target-home", str(fake_home), "--profile", "standalone", "--no-fleet", "--no-default-agent", "--no-hc-templates",
        ],
        capture_output=True, text=True, env={**base_env, "PATH": str(bin_with_hc)}, timeout=30,
    )
    assert inst.returncode == 0, f"stdout={inst.stdout}\nstderr={inst.stderr}"

    native_dir = fake_home / ".gemini" / "config" / "plugins" / "omo-native"
    doc_script = native_dir / "scripts" / "doctor.py"
    mcp_path = native_dir / "mcp_config.json"
    manifest_path = native_dir / ".install-profile.json"

    # 1. Remove `relay` while `hc` is ready and `relay` is NOT in conflicts_skipped -> doctor MUST fail
    mcp_data = json.loads(mcp_path.read_text(encoding="utf-8"))
    assert "relay" in mcp_data["mcpServers"]
    del mcp_data["mcpServers"]["relay"]
    mcp_path.write_text(json.dumps(mcp_data, indent=2) + "\n", encoding="utf-8")

    fail_res = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(doc_script)],
        capture_output=True, text=True, env={**base_env, "PATH": str(bin_with_hc)}, timeout=20,
    )
    assert fail_res.returncode == 1
    fail_doc = json.loads(fail_res.stdout)
    assert fail_doc["ok"] is False
    assert fail_doc["mcp_audit"]["ok"] is False
    assert any("missing ready conditional MCP 'relay'" in issue for issue in fail_doc["mcp_audit"]["issues"])

    # 2. Without `hc` in PATH, missing `relay` does NOT falsely fail doctor
    no_hc_res = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(doc_script)],
        capture_output=True, text=True, env={**base_env, "PATH": str(empty_bin)}, timeout=20,
    )
    assert no_hc_res.returncode == 0, f"stdout={no_hc_res.stdout}\nstderr={no_hc_res.stderr}"
    no_hc_doc = json.loads(no_hc_res.stdout)
    assert no_hc_doc["ok"] is True
    assert no_hc_doc["mcp_audit"]["ok"] is True

    # 3. With `hc` ready AND `relay` listed in conflicts_skipped, doctor passes cleanly
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["conflicts_skipped"] = ["relay"]
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    skip_res = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(doc_script)],
        capture_output=True, text=True, env={**base_env, "PATH": str(bin_with_hc)}, timeout=20,
    )
    assert skip_res.returncode == 0, f"stdout={skip_res.stdout}\nstderr={skip_res.stderr}"
    assert json.loads(skip_res.stdout)["mcp_audit"]["ok"] is True
