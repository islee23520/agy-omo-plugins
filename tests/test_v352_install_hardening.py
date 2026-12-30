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

import deploy_hc_fleet  # noqa: E402
import install as installer  # noqa: E402
import install_backup  # noqa: E402
import install_conflicts  # noqa: E402
import install_profile  # noqa: E402
import install_tree  # noqa: E402
import plugin_self_update as psu  # noqa: E402


def test_p0_3_prune_backups_ignores_foreign_dirs_and_keeps_legacy_compat(tmp_path: Path) -> None:
    backup_root = tmp_path / "backups"
    backup_root.mkdir()
    src_file = tmp_path / "config.json"
    src_file.write_text('{"ok": true}\n', encoding="utf-8")

    # Foreign directories with empty, unrelated, other-owner, bool-ts, or corrupt manifests
    foreign_specs = {
        "foreign-empty-manifest": "{}",
        "foreign-unrelated": json.dumps({"app": "user-notes", "version": 1}),
        "foreign-other-owner": json.dumps({"managed_by": "other-tool", "id": "other-1", "ts": 1700000000.0, "files": []}),
        "foreign-bool-ts": json.dumps({"id": "bool-ts", "ts": True, "files": []}),
        "foreign-zero-ts": json.dumps({"id": "zero-ts", "ts": 0, "files": []}),
        "foreign-empty-id": json.dumps({"id": "", "ts": 1700000000.0, "files": []}),
        "foreign-no-manifest": None,
    }
    for dname, manifest_text in foreign_specs.items():
        fdir = backup_root / dname
        fdir.mkdir()
        (fdir / "precious.txt").write_text("do-not-delete\n", encoding="utf-8")
        if manifest_text is not None:
            (fdir / "manifest.json").write_text(manifest_text, encoding="utf-8")

    # Legacy v3.5.0/v3.5.1 snapshot (valid id, ts > 0, files list, no managed_by)
    legacy_dir = backup_root / "install-20260101-000000-abcdef"
    legacy_dir.mkdir()
    (legacy_dir / "manifest.json").write_text(
        json.dumps({"id": "install-20260101-000000-abcdef", "label": "install", "ts": 1700000001.0, "files": []}),
        encoding="utf-8",
    )

    # Create 2 managed snapshots with max_snapshots=2 -> legacy snapshot gets pruned, foreign dirs untouched
    created_ids = []
    for i in range(2):
        src_file.write_text(json.dumps({"v": i}) + "\n", encoding="utf-8")
        res = install_backup.create_backup([str(src_file)], str(backup_root), label="install", max_snapshots=2)
        assert res["ok"] is True
        created_ids.append(str(res["snapshot_id"]))
        manifest = json.loads(Path(str(res["manifest_path"])).read_text(encoding="utf-8"))
        assert manifest["managed_by"] == install_backup.MANAGED_BY

    listed = install_backup.list_backups(str(backup_root))
    listed_ids = [str(item["id"]) for item in listed]
    assert set(listed_ids) == set(created_ids)
    assert not legacy_dir.exists()

    # Explicitly prune with keep=1 -> only the older managed snapshot is removed; ALL foreign dirs remain intact
    pruned = install_backup.prune_backups(str(backup_root), keep=1)
    assert pruned == [created_ids[0]]
    for dname in foreign_specs:
        assert (backup_root / dname / "precious.txt").read_text(encoding="utf-8") == "do-not-delete\n"


def test_p1_2_collect_backup_targets_and_preflight_snapshot_all_config_files(tmp_path: Path) -> None:
    home = tmp_path / "home"
    gem = home / ".gemini" / "config"
    cli = home / ".gemini" / "antigravity-cli"
    plug = gem / "plugins"

    targets_explicit = install_profile.collect_backup_targets(str(gem), str(cli), str(plug), home=str(home))
    targets_inferred = install_profile.collect_backup_targets(str(gem), str(cli), str(plug))
    expected_extra = {
        str(cli / "statusline-prefs.json"),
        str(home / ".claude" / "settings.json"),
        str(home / ".omo" / "agy-omo.jsonc"),
    }
    assert expected_extra.issubset(set(targets_explicit))
    assert expected_extra.issubset(set(targets_inferred))

    # Preflight backup actually captures existing statusline-prefs.json, ~/.claude/settings.json, ~/.omo/agy-omo.jsonc
    for p, content in (
        (cli / "statusline-prefs.json", '{"quota_mode": "bars"}\n'),
        (home / ".claude" / "settings.json", '{"statusLine": {"command": "my-claude-sl"}}\n'),
        (home / ".omo" / "agy-omo.jsonc", '{"routing_strategy": "omo-hybrid"}\n'),
    ):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")

    pf = install_profile.preflight_install(
        str(home), str(gem), str(cli), str(plug), False, str(REPO_ROOT / "plugins" / "omo-native"), True, False
    )
    backed_files = set(pf["backup"]["files"])
    assert str(cli / "statusline-prefs.json") in backed_files
    assert str(home / ".claude" / "settings.json") in backed_files
    assert str(home / ".omo" / "agy-omo.jsonc") in backed_files


def test_p1_2_custom_agy_statusline_preserved_by_default_and_replaced_with_force(tmp_path: Path) -> None:
    fake_home = tmp_path / "sl_home"
    cli_dir = fake_home / ".gemini" / "antigravity-cli"
    cli_dir.mkdir(parents=True)
    custom_sl = {"type": "command", "command": "~/.local/bin/my-custom-statusline", "enabled": True}
    settings_path = cli_dir / "settings.json"
    settings_path.write_text(json.dumps({"statusLine": custom_sl, "theme": "dark"}), encoding="utf-8")

    # Conflict warning mentions --force-statusline instead of misleading auto-chain claim
    scan = install_conflicts.scan_conflicts(str(fake_home), is_win=False)
    sl_warnings = [c["message"] for c in scan["conflicts"] if c["kind"] == "statusline"]
    assert len(sl_warnings) == 1
    assert "--force-statusline" in str(sl_warnings[0])

    empty_bin = tmp_path / "empty_bin"
    empty_bin.mkdir()
    env = {
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "OMO_AI_ROOT": str(tmp_path / "no-omo"),
        "PATH": str(empty_bin),
        "OMO_IN_FLEET_DEPLOY": "1",
    }

    # 1. install.py --lite --with-statusline preserves custom statusLine in settings.json
    res_preserve = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "install.py"), "--lite", "--with-statusline", "--no-fleet", "--no-default-agent", "--no-hc-templates"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert res_preserve.returncode == 0, f"stdout={res_preserve.stdout}\nstderr={res_preserve.stderr}"
    payload_preserve = json.loads(res_preserve.stdout)
    assert (cli_dir / "statusline.py").is_file()
    assert json.loads((cli_dir / "agy-statusline-chain.json").read_text(encoding="utf-8"))["command"] == custom_sl["command"]
    assert json.loads(settings_path.read_text(encoding="utf-8"))["statusLine"] == custom_sl
    assert payload_preserve["extras"]["statusline_preserved"]["preserved"] is True
    assert "--force-statusline" in payload_preserve["extras"]["statusline_preserved"]["reason"]

    # 2. install.py --lite --with-statusline --force-statusline replaces settings.json statusLine
    res_force = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "install.py"), "--lite", "--with-statusline", "--force-statusline", "--no-fleet", "--no-default-agent", "--no-hc-templates"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert res_force.returncode == 0, f"stdout={res_force.stdout}\nstderr={res_force.stderr}"
    payload_force = json.loads(res_force.stdout)
    assert "statusline_preserved" not in payload_force["extras"]
    replaced_sl = json.loads(settings_path.read_text(encoding="utf-8"))["statusLine"]
    assert any(tok in replaced_sl["command"] for tok in ("statusline.py", "agy-omo-core"))


def test_p1_1_plugin_self_update_forwards_active_lite_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_dir = tmp_path / "repo"
    (repo_dir / ".git").mkdir(parents=True)
    fake_home = tmp_path / "home"
    inst_root = fake_home / ".gemini" / "config" / "plugins" / "omo-native"
    inst_root.mkdir(parents=True)
    install_profile.write_profile_manifest(str(inst_root), "lite", ["agents", "relay"], ["computer"])
    apply_state = tmp_path / "apply.json"

    cmds: list[list[str]] = []

    def fake_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:  # noqa: OBJECT_OK
        cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="{}", stderr="")

    monkeypatch.setattr(psu, "HOME", str(fake_home))
    monkeypatch.setattr(psu, "APPLY_STATE_PATH", str(apply_state))
    monkeypatch.setattr(psu, "get_installed_version", lambda _r=psu.PLUGIN_ROOT: "3.5.2")
    monkeypatch.setattr(psu.subprocess, "run", fake_run)

    res = psu.run_self_update(fleet=False, repo_dir=str(repo_dir), target="3.5.2")
    assert res["status"] == "ok"
    install_cmd = cmds[-1]
    assert "--profile" in install_cmd
    assert install_cmd[install_cmd.index("--profile") + 1] == "lite"

    # When no .install-profile.json exists in fake_home, --profile is omitted (no host leak)
    (inst_root / install_profile.PROFILE_MANIFEST_NAME).unlink()
    cmds.clear()
    res_none = psu.run_self_update(fleet=False, repo_dir=str(repo_dir), target="3.5.2")
    assert res_none["status"] == "ok"
    assert "--profile" not in cmds[-1]


def test_p1_1_auto_fleet_deploy_and_deploy_hc_fleet_preserve_lite_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. install_tree.run_auto_fleet_deploy forwards --profile lite
    monkeypatch.delenv("OMO_IN_FLEET_DEPLOY", raising=False)
    fake_deploy = tmp_path / "deploy_hc_fleet.py"
    fake_deploy.write_text("# stub\n", encoding="utf-8")
    seen_cmds: list[list[str]] = []

    real_which, real_run = install_tree.shutil.which, subprocess.run

    def fake_subproc(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:  # noqa: OBJECT_OK
        if cmd and os.path.basename(str(cmd[0])).startswith("git"):
            return real_run(cmd, **kw)  # type: ignore[arg-type]
        seen_cmds.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"results": []}), "")

    monkeypatch.setattr(install_tree.shutil, "which", lambda n, **kw: "/usr/local/bin/hc" if n == "hc" else real_which(n, **kw))
    monkeypatch.setattr(install_tree.subprocess, "run", fake_subproc)
    out = install_tree.run_auto_fleet_deploy(str(fake_deploy), profile="lite")
    assert out["ran"] is True
    assert "--profile" in seen_cmds[0]
    assert seen_cmds[0][seen_cmds[0].index("--profile") + 1] == "lite"

    # 2. install.py --lite forwards profile="lite" to install_tree.run_auto_fleet_deploy
    fleet_kwargs: list[dict[str, object]] = []  # noqa: OBJECT_OK
    fake_home = tmp_path / "inst_home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("OMO_HOME", str(fake_home / ".omo"))
    monkeypatch.setenv("AGY_RENDER_CONFIG_PATH", str(fake_home / ".omo" / "agy-render.json"))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(fake_home / ".gemini" / "antigravity-cli" / "settings.json"))
    monkeypatch.setattr(installer, "HOME", str(fake_home))
    monkeypatch.setattr(installer, "GEMINI_CFG_DIR", str(fake_home / ".gemini" / "config"))
    monkeypatch.setattr(installer, "PLUGINS_DIR", str(fake_home / ".gemini" / "config" / "plugins"))
    monkeypatch.setattr(installer, "AGY_CLI_DIR", str(fake_home / ".gemini" / "antigravity-cli"))
    monkeypatch.setattr(installer, "check_prereqs", lambda home=None: {"ok": True, "omo_ai_installed": False, "omo_ai_version": None, "omo_ai_root": "/none", "bun": None, "agy": True, "codex": True, "claude": False, "hc": True})
    monkeypatch.setattr(installer, "probe_usable_agents", lambda: {})
    monkeypatch.setattr(installer.subprocess, "run", lambda cmd, **kw: real_run(cmd, **kw) if (cmd and os.path.basename(str(cmd[0])).startswith("git")) else subprocess.CompletedProcess(cmd, 0, "{}", ""))
    monkeypatch.setattr(
        installer.install_tree,
        "run_auto_fleet_deploy",
        lambda _s, **kw: fleet_kwargs.append(dict(kw)) or {"ran": True, "returncode": 0},
    )
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setattr(sys, "argv", ["install.py", "--lite", "--no-hc-templates", "--no-default-agent"])
    assert installer.main() == 0
    assert len(fleet_kwargs) == 1
    assert fleet_kwargs[0]["profile"] == "lite"
    assert fleet_kwargs[0].get("sync_omo_config", False) is False

    writes: dict[str, bytes] = {}
    remote_files: dict[str, bytes] = {
        ".gemini/config/config.json": json.dumps({"plugins": {"swarm": {"enabled": True}, "omo-native": {"enabled": True}, "omo-bundle": {"enabled": True}}}).encode("utf-8"),
    }
    hc_execs: list[list[str]] = []
    remote_profiles: list[str] = []

    def fake_remote_write(_m: str, rel: str, data: bytes) -> None:
        writes[rel] = data
        remote_files[rel] = data

    def fake_merge_json(_m: str, rel: str, updater: object) -> dict[str, object]:  # noqa: OBJECT_OK
        cur = json.loads(remote_files[rel].decode("utf-8")) if rel in remote_files else {}
        updated = updater(cur) if callable(updater) else cur
        raw = (json.dumps(updated, indent=2) + "\n").encode("utf-8")
        writes[rel] = raw
        remote_files[rel] = raw
        return updated

    def fake_run_hc(args: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:  # noqa: OBJECT_OK
        hc_execs.append(args)
        return subprocess.CompletedProcess(args, 0, b'{"ok": true, "plugin_version": "4.2.0"}', b"")

    monkeypatch.setattr(deploy_hc_fleet, "PLUGIN_ROOT", str(REPO_ROOT / "plugins" / "omo-native"))
    monkeypatch.setattr(deploy_hc_fleet, "TEMPLATES_ROOT", str(REPO_ROOT / "templates" / "herdr-core"))
    monkeypatch.setattr(deploy_hc_fleet, "detect_os", lambda _m: "unix")
    monkeypatch.setattr(deploy_hc_fleet, "remote_write", fake_remote_write)
    monkeypatch.setattr(deploy_hc_fleet, "merge_json_remote", fake_merge_json)
    monkeypatch.setattr(deploy_hc_fleet, "run_hc", fake_run_hc)
    monkeypatch.setattr(deploy_hc_fleet, "deploy_cli_shim_and_statusline", lambda _m, _o, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "merge_agy_configs", lambda _m, _s: None)
    monkeypatch.setattr(deploy_hc_fleet, "deploy_full_permissions_env", lambda _m, _o: None)
    monkeypatch.setattr(deploy_hc_fleet, "sync_agy_omo_jsonc_remote", lambda _m: False)
    monkeypatch.setattr(deploy_hc_fleet, "sync_dori_config_remote", lambda _m: False)
    monkeypatch.setattr(deploy_hc_fleet, "probe_remote_codex_models", lambda _m: set())
    cleanup_calls: list[tuple[str, str, bool]] = []
    prune_calls: list[tuple[str, str, bool]] = []
    monkeypatch.setattr(
        deploy_hc_fleet,
        "cleanup_legacy_bundle",
        lambda m, o, is_lite=False: cleanup_calls.append((m, o, is_lite)) or {"ok": True, "removed_manifests": ["omo-native/.synced-omo-agents.json"]},
    )
    monkeypatch.setattr(
        deploy_hc_fleet,
        "prune_remote_orphans",
        lambda m, o, nat, bun=None: prune_calls.append((m, o, bun is None)),
    )
    monkeypatch.setattr(
        deploy_hc_fleet,
        "render_remote_profile_mcps",
        lambda _m, _o, prof: (remote_profiles.append(prof) or {"ok": True, "profile": prof, "enabled_mcps": ["agents", "relay"], "skipped_mcps": ["computer"]}),
    )

    dep = deploy_hc_fleet.deploy_machine({"name": "peer-box", "state": "connected"}, profile="lite")
    assert dep["status"] == "deployed"
    assert dep["profile"] == "lite"
    assert dep["cleanup_ok"] is True
    assert cleanup_calls == [("peer-box", "unix", True)]
    assert prune_calls == [("peer-box", "unix", True)]
    assert remote_profiles == ["lite"]
    assert not any("omo-bundle/" in k for k in writes)
    assert not any("omo_sync.py" in " ".join(c) for c in hc_execs)
    assert any("doctor.py" in " ".join(c) for c in hc_execs)
    remote_cfg = json.loads(remote_files[".gemini/config/config.json"].decode("utf-8"))
    assert remote_cfg["plugins"]["omo-bundle"]["enabled"] is False

    seen_profiles: list[str | None] = []
    monkeypatch.setattr(deploy_hc_fleet, "list_machines", lambda: [{"name": "peer-box", "state": "connected"}])
    monkeypatch.setattr(
        deploy_hc_fleet,
        "deploy_machine",
        lambda _m, sync_omo_config=False, profile=None, source_repo_dir=None: (
            seen_profiles.append(profile) or {"machine": "peer-box", "status": "deployed", "version": "4.2.0", "cleanup_ok": True, "mcp_render_ok": True, "doctor_ok": True, "profile": profile or "standalone"}
        ),
    )
    monkeypatch.setattr(sys, "argv", ["deploy_hc_fleet.py", "--profile", "lite"])
    assert deploy_hc_fleet.main() == 0
    assert seen_profiles == ["lite"]
