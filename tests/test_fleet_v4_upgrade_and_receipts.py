from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_cache  # noqa: E402
import deploy_hc_fleet  # noqa: E402
import hc_fleet_config  # noqa: E402
import hc_fleet_transport  # noqa: E402
import install_tree  # noqa: E402
import native_core_bin  # noqa: E402


def test_local_consecutive_upgrades_safe_legacy_cleanup_and_mixed_user_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    native_src = REPO_ROOT / "plugins" / "omo-native"
    bundle_src = REPO_ROOT / "plugins" / "omo-bundle"
    templates_src = REPO_ROOT / "templates" / "herdr-core"

    plugins_dst = tmp_path / ".gemini" / "config" / "plugins"
    native_dst = plugins_dst / "omo-native"
    bundle_dst = plugins_dst / "omo-bundle"
    templates_dst = tmp_path / ".config" / "herdr-core" / "templates"
    ext_target = tmp_path / "external-skill-src"
    ext_target.mkdir(parents=True)
    (ext_target / "SKILL.md").write_text("# external skill\n", encoding="utf-8")
    (ext_target / "precious.txt").write_text("keep-me\n", encoding="utf-8")

    # Seed legacy v3.x state: mixed regular copy, plain copy, POSIX symlink, dangling symlink, stale skill, retired scripts & template
    (bundle_dst / "skills" / "github").mkdir(parents=True)
    (bundle_dst / "skills" / "github" / "SKILL.md").write_text("# legacy github\n", encoding="utf-8")
    (bundle_dst / "skills" / "github" / "user-notes.md").write_text("my custom note\n", encoding="utf-8")
    (bundle_dst / "skills" / "github" / "custom").mkdir()
    (bundle_dst / "skills" / "github" / "custom" / "keep.txt").write_text("user-owned\n", encoding="utf-8")

    (bundle_dst / "skills" / "ulw-plan").mkdir(parents=True)
    (bundle_dst / "skills" / "ulw-plan" / "SKILL.md").write_text("# legacy ulw-plan\n", encoding="utf-8")

    os.symlink(str(ext_target), str(bundle_dst / "skills" / "ast-grep"))
    os.symlink(str(tmp_path / "nonexistent-dangling-target"), str(bundle_dst / "skills" / "debugging"))

    (bundle_dst / "skills" / "ultimate-browsing").mkdir(parents=True)
    (bundle_dst / "skills" / "ultimate-browsing" / "SKILL.md").write_text("# legacy stale\n", encoding="utf-8")
    (bundle_dst / "skills" / "ultimate-browsing" / "my-bookmark.txt").write_text("preserve\n", encoding="utf-8")

    (bundle_dst / "scripts").mkdir(parents=True)
    (bundle_dst / "scripts" / "link_omo_skills.py").write_text("# retired\n", encoding="utf-8")
    (bundle_dst / "scripts" / "omowright_run.mjs").write_text("// retired\n", encoding="utf-8")
    (bundle_dst / ".linked-omo-skills.json").write_text(
        json.dumps({"version": "5.1.164", "skills": ["github", "ulw-plan", "ast-grep", "debugging"]}),
        encoding="utf-8",
    )

    (native_dst / "agents").mkdir(parents=True)
    (native_dst / "agents" / "omo-orchestrator.md").write_text("# stale\n", encoding="utf-8")
    (native_dst / ".synced-omo-agents.json").write_text('{"agents": []}', encoding="utf-8")

    templates_dst.mkdir(parents=True)
    (templates_dst / "omo-isolated.md").write_text("# retired template\n", encoding="utf-8")

    monkeypatch.setattr(agent_cache, "load_codex_cached_models", lambda: ["gpt-6.3-astra", "gpt-6.2-sol", "gpt-6-luna"])

    # Consecutive upgrade passes #1 and #2
    for _pass in (1, 2):
        install_tree.copy_plugin_tree(str(native_src), str(native_dst), is_win=False, pname="omo-native")
        install_tree.copy_plugin_tree(str(bundle_src), str(bundle_dst), is_win=False, pname="omo-bundle")
        copied_tmpls = install_tree.copy_hc_templates(str(templates_src), str(templates_dst))

        assert not (bundle_dst / ".linked-omo-skills.json").exists()
        assert not (native_dst / ".synced-omo-agents.json").exists()
        assert not (native_dst / "agents" / "omo-orchestrator.md").exists()
        assert not (bundle_dst / "scripts" / "link_omo_skills.py").exists()
        assert not (bundle_dst / "scripts" / "omowright_run.mjs").exists()
        assert not (templates_dst / "omo-isolated.md").exists()
        assert "omo-isolated.md" not in copied_tmpls

        # All 31 agents and 23 bundle skills copied cleanly
        assert len(list((native_dst / "agents").glob("*.md"))) == 31
        assert len(list((bundle_dst / "skills").glob("*/SKILL.md"))) == 23

        # Symlink unlinked without deleting external target; replaced with real directory
        assert not os.path.islink(str(bundle_dst / "skills" / "ast-grep"))
        assert (bundle_dst / "skills" / "ast-grep" / "SKILL.md").is_file()
        assert (ext_target / "SKILL.md").read_text(encoding="utf-8") == "# external skill\n"
        assert (ext_target / "precious.txt").read_text(encoding="utf-8") == "keep-me\n"

        # Dangling symlink replaced cleanly
        assert not os.path.islink(str(bundle_dst / "skills" / "debugging"))
        assert (bundle_dst / "skills" / "debugging" / "SKILL.md").is_file()

        # Mixed-content user files preserved untouched across both upgrades
        assert (bundle_dst / "skills" / "github" / "user-notes.md").read_text(encoding="utf-8") == "my custom note\n"
        assert (bundle_dst / "skills" / "github" / "custom" / "keep.txt").read_text(encoding="utf-8") == "user-owned\n"
        assert not (bundle_dst / "skills" / "ultimate-browsing" / "SKILL.md").exists()
        assert (bundle_dst / "skills" / "ultimate-browsing" / "my-bookmark.txt").read_text(encoding="utf-8") == "preserve\n"


def test_cleanup_simulated_windows_junction_without_traversing_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle_dst = tmp_path / "omo-bundle"
    junction_dir = bundle_dst / "skills" / "refactor"
    junction_dir.mkdir(parents=True)
    # File inside simulates target contents behind an NTFS junction (must NEVER be deleted!)
    target_sentinel = junction_dir / "target-sentinel.txt"
    target_sentinel.write_text("untouched-by-junction-unlink\n", encoding="utf-8")
    (bundle_dst / ".linked-omo-skills.json").write_text(json.dumps(["refactor"]), encoding="utf-8")

    real_lstat = os.lstat
    real_rmdir = os.rmdir
    unlinked_junctions: list[str] = []

    def fake_lstat(path: str, *args: object, **kwargs: object) -> object:  # noqa: OBJECT_OK
        st = real_lstat(path, *args, **kwargs)
        if os.path.abspath(str(path)) == os.path.abspath(str(junction_dir)):
            return SimpleNamespace(st_mode=st.st_mode, st_file_attributes=0x0400, st_reparse_tag=0xA0000003)
        return st

    def fake_rmdir(path: str) -> None:
        if os.path.abspath(str(path)) == os.path.abspath(str(junction_dir)):
            unlinked_junctions.append(str(path))
            return
        real_rmdir(path)

    monkeypatch.setattr(os, "lstat", fake_lstat)
    monkeypatch.setattr(os, "rmdir", fake_rmdir)

    receipt = install_tree.cleanup_local_legacy_bundle(str(bundle_dst))
    assert receipt["ok"] is True
    assert receipt["removed_links"] == ["refactor"]
    assert len(unlinked_junctions) == 1
    assert target_sentinel.read_text(encoding="utf-8") == "untouched-by-junction-unlink\n"
    assert not (bundle_dst / ".linked-omo-skills.json").exists()


def test_cleanup_fail_closed_on_malformed_manifest_traversal_symlink_escape_and_oserror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Malformed JSON fails closed
    b1 = tmp_path / "b1"
    b1.mkdir()
    (b1 / ".linked-omo-skills.json").write_text("{not valid json", encoding="utf-8")
    with pytest.raises(ValueError):
        install_tree.cleanup_local_legacy_bundle(str(b1))
    assert (b1 / ".linked-omo-skills.json").exists()

    # 2. Bad manifest schema fails closed
    b2 = tmp_path / "b2"
    b2.mkdir()
    (b2 / ".linked-omo-skills.json").write_text(json.dumps({"skills": "not-a-list"}), encoding="utf-8")
    with pytest.raises(ValueError):
        install_tree.cleanup_local_legacy_bundle(str(b2))

    # 3. Path traversal entry fails closed and leaves outside file untouched
    b3 = tmp_path / "b3"
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "SKILL.md").write_text("do-not-delete\n", encoding="utf-8")
    (b3 / "skills").mkdir(parents=True)
    (b3 / ".linked-omo-skills.json").write_text(json.dumps(["../outside"]), encoding="utf-8")
    with pytest.raises(ValueError):
        install_tree.cleanup_local_legacy_bundle(str(b3))
    assert (outside / "SKILL.md").read_text(encoding="utf-8") == "do-not-delete\n"

    # 4. skills/ dir itself is a symlink escaping bundle root -> fails closed
    b4 = tmp_path / "b4"
    b4.mkdir()
    escaped_skills = tmp_path / "escaped-skills"
    (escaped_skills / "github").mkdir(parents=True)
    (escaped_skills / "github" / "SKILL.md").write_text("keep\n", encoding="utf-8")
    os.symlink(str(escaped_skills), str(b4 / "skills"))
    (b4 / ".linked-omo-skills.json").write_text(json.dumps(["github"]), encoding="utf-8")
    with pytest.raises(ValueError):
        install_tree.cleanup_local_legacy_bundle(str(b4))
    assert (escaped_skills / "github" / "SKILL.md").read_text(encoding="utf-8") == "keep\n"

    # 5. OSError during removal is never swallowed
    b5 = tmp_path / "b5"
    (b5 / "skills" / "github").mkdir(parents=True)
    (b5 / "skills" / "github" / "SKILL.md").write_text("locked\n", encoding="utf-8")
    (b5 / ".linked-omo-skills.json").write_text(json.dumps(["github"]), encoding="utf-8")
    monkeypatch.setattr(os, "remove", lambda _p: (_ for _ in ()).throw(PermissionError("locked")))
    with pytest.raises(PermissionError):
        install_tree.cleanup_local_legacy_bundle(str(b5))


def test_run_auto_fleet_deploy_forwards_source_repo_and_drops_upgrade_omo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("OMO_IN_FLEET_DEPLOY", raising=False)
    fake_script = tmp_path / "deploy_hc_fleet.py"
    fake_script.write_text("# stub\n", encoding="utf-8")
    captured: list[list[str]] = []

    def fake_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:  # noqa: OBJECT_OK
        captured.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": True, "results": []}), "")

    monkeypatch.setattr(install_tree.shutil, "which", lambda _n, **_kw: "/usr/local/bin/hc")
    monkeypatch.setattr(install_tree.subprocess, "run", fake_run)

    out = install_tree.run_auto_fleet_deploy(
        str(fake_script), source_repo_dir=str(REPO_ROOT), sync_omo_config=True, only=["peer-a"], profile="standalone"
    )
    assert out["ran"] is True
    assert out["returncode"] == 0
    cmd = captured[0]
    assert "--source-repo" in cmd and cmd[cmd.index("--source-repo") + 1] == str(REPO_ROOT)
    assert "--sync-omo-config" in cmd
    assert "--profile" in cmd and cmd[cmd.index("--profile") + 1] == "standalone"
    assert "--only" in cmd and cmd[cmd.index("--only") + 1] == "peer-a"
    assert "--upgrade-omo" not in cmd


def test_collect_bundle_files_includes_all_21_skills_and_excludes_retired() -> None:
    files = hc_fleet_config.collect_bundle_files(str(REPO_ROOT / "plugins" / "omo-bundle"))
    skills = [f for f in files if f.startswith("skills/") and f.endswith("/SKILL.md")]
    assert len(skills) == 23
    assert "plugin.json" in files
    assert "assets/logo.svg" in files
    assert "rules/AGENTS.md" in files
    assert "scripts/ast_grep_runner.py" in files
    for excluded in (
        "hooks.json", "mcp_config.json", ".linked-omo-skills.json", ".install-profile.json",
        "scripts/omowright_run.mjs", "scripts/link_omo_skills.py", "scripts/skill_compiler.py",
    ):
        assert excluded not in files


def test_remote_cleanup_and_target_side_mcp_render_real_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote_home = tmp_path / "remote-home"
    plugins_dir = remote_home / ".gemini" / "config" / "plugins"
    native_dst = plugins_dir / "omo-native"
    bundle_dst = plugins_dir / "omo-bundle"
    templates_dst = remote_home / ".config" / "herdr-core" / "templates"
    ext_target = tmp_path / "remote-ext-skill"
    ext_target.mkdir(parents=True)
    (ext_target / "keep.txt").write_text("external-ok\n", encoding="utf-8")

    # Install canonical scripts & unfiltered mcp_config.json onto simulated remote host
    install_tree.copy_plugin_tree(str(REPO_ROOT / "plugins" / "omo-native"), str(native_dst), is_win=False, pname="omo-native")
    install_tree.copy_plugin_tree(str(REPO_ROOT / "plugins" / "omo-bundle"), str(bundle_dst), is_win=False, pname="omo-bundle")

    # Plant legacy state on remote host
    (bundle_dst / "skills" / "github" / "user-custom.txt").write_text("remote-user-file\n", encoding="utf-8")
    (bundle_dst / "skills" / "ast-grep" / "SKILL.md").unlink()
    (bundle_dst / "skills" / "ast-grep").rmdir()
    os.symlink(str(ext_target), str(bundle_dst / "skills" / "ast-grep"))
    (bundle_dst / ".linked-omo-skills.json").write_text(json.dumps(["github", "ast-grep"]), encoding="utf-8")
    (native_dst / ".synced-omo-agents.json").write_text("{}", encoding="utf-8")
    templates_dst.mkdir(parents=True)
    (templates_dst / "omo-isolated.md").write_text("# retired\n", encoding="utf-8")

    # Simulated remote host has `hc`, `agent-lsp`, and `bsk` in its PATH (even if local host lacked them)
    remote_bin = remote_home / ".local" / "bin"
    remote_bin.mkdir(parents=True)
    for bname in ("hc", "agent-lsp", "bsk"):
        bp = remote_bin / bname
        bp.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
        bp.chmod(0o755)

    def fake_run_hc(args: list[str], input_bytes: bytes | None = None, timeout: int = 30) -> subprocess.CompletedProcess[bytes]:
        assert args[:4] == ["exec", "--on", "peer-remote", "--stdin"]
        env = {"HOME": str(remote_home), "PATH": f"{remote_bin}:/usr/bin:/bin", "OMO_HOME": str(remote_home / ".omo")}
        return subprocess.run([sys.executable, "-X", "utf8", "-I", "-"], input=input_bytes, capture_output=True, env=env, timeout=timeout)

    monkeypatch.setattr(hc_fleet_config, "run_hc", fake_run_hc)

    # 1. Remote safe cleanup succeeds with strict receipt
    clean_receipt = hc_fleet_config.cleanup_legacy_bundle("peer-remote", "unix")
    assert clean_receipt["ok"] is True
    assert "ast-grep" in clean_receipt["removed_links"]
    assert "github" in clean_receipt["preserved_dirs"]
    assert "omo-isolated.md" in clean_receipt["removed_templates"]
    assert (ext_target / "keep.txt").read_text(encoding="utf-8") == "external-ok\n"
    assert (bundle_dst / "skills" / "github" / "user-custom.txt").read_text(encoding="utf-8") == "remote-user-file\n"
    assert not (templates_dst / "omo-isolated.md").exists()
    assert not (native_dst / ".synced-omo-agents.json").exists()

    # 2. Target-side MCP render enables remote-present capabilities (relay, lsp, bsk) from canonical unfiltered mcp_config.json
    mcp_receipt = hc_fleet_config.render_remote_profile_mcps("peer-remote", "unix", "standalone")
    assert mcp_receipt["ok"] is True
    assert mcp_receipt["profile"] == "standalone"
    enabled = set(mcp_receipt["enabled_mcps"])
    assert {"relay", "lsp", "bsk", "omo-memory", "sessions", "agents"}.issubset(enabled)
    manifest = json.loads((native_dst / ".install-profile.json").read_text(encoding="utf-8"))
    assert manifest["profile"] == "standalone"
    assert "relay" in manifest["enabled_mcps"]

    # 3. Malformed remote manifest fails closed with FleetDeployError
    (bundle_dst / ".linked-omo-skills.json").write_text("{malformed", encoding="utf-8")
    with pytest.raises(hc_fleet_transport.FleetDeployError):
        hc_fleet_config.cleanup_legacy_bundle("peer-remote", "unix")


def test_deploy_machine_canonical_source_payload_target_render_and_opt_in_omo_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Local installed plugin dir has a STRIPPED mcp_config.json, while canonical source repo has the FULL unfiltered config
    local_stripped = tmp_path / "local-stripped-native"
    local_stripped.mkdir()
    (local_stripped / "mcp_config.json").write_text(json.dumps({"mcpServers": {"agents": {"command": "python3"}}}), encoding="utf-8")

    writes: dict[str, bytes] = {}
    hc_calls: list[list[str]] = []
    render_calls: list[tuple[str, str, str]] = []
    omo_sync_calls: list[str] = []

    expected_ver = json.loads((REPO_ROOT / "plugins" / "omo-native" / "plugin.json").read_text(encoding="utf-8"))["version"]

    monkeypatch.setattr(deploy_hc_fleet, "PLUGIN_ROOT", str(local_stripped))
    monkeypatch.setattr(deploy_hc_fleet, "detect_os", lambda _m: "unix")
    monkeypatch.setattr(deploy_hc_fleet, "remote_write", lambda _m, rel, data: writes.__setitem__(rel, data))
    monkeypatch.setattr(deploy_hc_fleet, "merge_json_remote", lambda _m, _r, _u: {})
    monkeypatch.setattr(deploy_hc_fleet, "deploy_cli_shim_and_statusline", lambda *_a, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "merge_agy_configs", lambda *_a, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "deploy_full_permissions_env", lambda *_a, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "prune_remote_orphans", lambda *_a, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "sync_agy_omo_jsonc_remote", lambda _m: True)
    monkeypatch.setattr(deploy_hc_fleet, "sync_dori_config_remote", lambda _m: False)
    monkeypatch.setattr(deploy_hc_fleet, "sync_omo_jsonc_remote", lambda m: omo_sync_calls.append(m) or True)
    monkeypatch.setattr(deploy_hc_fleet, "probe_remote_codex_models", lambda _m: set())
    monkeypatch.setattr(native_core_bin, "deploy_remote_binary", lambda _m, _o: False)
    monkeypatch.setattr(deploy_hc_fleet, "cleanup_legacy_bundle", lambda _m, _o: {"ok": True, "removed_links": []})
    monkeypatch.setattr(
        deploy_hc_fleet,
        "render_remote_profile_mcps",
        lambda m, o, p: render_calls.append((m, o, p)) or {"ok": True, "profile": p, "enabled_mcps": ["agents", "relay", "lsp", "bsk"], "skipped_mcps": []},
    )

    def fake_run_hc(args: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:  # noqa: OBJECT_OK
        hc_calls.append(args)
        return subprocess.CompletedProcess(args, 0, json.dumps({"ok": True, "plugin_version": expected_ver}).encode("utf-8"), b"")

    monkeypatch.setattr(deploy_hc_fleet, "run_hc", fake_run_hc)

    # Default (sync_omo_config=False): canonical source payload sent, omo.jsonc NOT synced
    res = deploy_hc_fleet.deploy_machine(
        {"name": "peer-a", "state": "connected"}, source_repo_dir=str(REPO_ROOT), profile="standalone"
    )
    assert res["status"] == "deployed"
    assert res["version"] == expected_ver
    assert res["cleanup_ok"] is True
    assert res["mcp_render_ok"] is True
    assert res["doctor_ok"] is True
    assert res["omo_config_synced"] is False
    assert omo_sync_calls == []
    assert render_calls == [("peer-a", "unix", "standalone")]

    # Canonical unfiltered mcp_config.json was uploaded (contains relay/lsp/computer/etc., NOT stripped local copy)
    uploaded_mcp = json.loads(writes[".gemini/config/plugins/omo-native/mcp_config.json"].decode("utf-8"))
    source_mcp = json.loads((REPO_ROOT / "plugins" / "omo-native" / "mcp_config.json").read_text(encoding="utf-8"))
    assert set(uploaded_mcp["mcpServers"].keys()) == set(source_mcp["mcpServers"].keys())
    assert "omo-isolated.md" not in res["templates_deployed"]
    assert not any("omo_sync.py" in " ".join(c) for c in hc_calls)
    assert not any(k.endswith(("link_omo_skills.py", "skill_compiler.py", "omowright_run.mjs")) for k in writes)
    bundle_skill_writes = [k for k in writes if k.startswith(".gemini/config/plugins/omo-bundle/skills/") and k.endswith("/SKILL.md")]
    assert len(bundle_skill_writes) == 23

    # Explicit opt-in sync_omo_config=True syncs omo.jsonc
    res_opt = deploy_hc_fleet.deploy_machine(
        {"name": "peer-a", "state": "connected"}, sync_omo_config=True, source_repo_dir=str(REPO_ROOT)
    )
    assert res_opt["omo_config_synced"] is True
    assert omo_sync_calls == ["peer-a"]


def test_deploy_main_strict_receipts_expected_hosts_doctor_fail_and_recovery_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    expected_ver = json.loads((REPO_ROOT / "plugins" / "omo-native" / "plugin.json").read_text(encoding="utf-8"))["version"]
    hosts_file = tmp_path / "fleet-hosts.json"
    hosts_file.write_text(
        json.dumps({"expected_hosts": ["host-ok", "host-missing", "host-bad-doc", "host-stale-ver", "host-unreachable"]}),
        encoding="utf-8",
    )
    monkeypatch.setenv("OMO_FLEET_HOSTS_PATH", str(hosts_file))

    monkeypatch.setattr(
        deploy_hc_fleet,
        "list_machines",
        lambda: [
            {"name": "host-ok", "state": "connected"},
            {"name": "host-bad-doc", "state": "connected"},
            {"name": "host-stale-ver", "state": "connected"},
            {"name": "host-unreachable", "state": "disconnected", "why": "offline"},
        ],
    )

    def fake_deploy_machine(m: dict[str, object], **_kw: object) -> dict[str, object]:  # noqa: OBJECT_OK
        name = str(m["name"])
        if name == "host-ok":
            return {"machine": name, "status": "deployed", "version": expected_ver, "cleanup_ok": True, "mcp_render_ok": True, "doctor_ok": True}
        if name == "host-bad-doc":
            return {"machine": name, "status": "error", "version": expected_ver, "cleanup_ok": True, "mcp_render_ok": True, "doctor_ok": False, "error": "remote doctor failed"}
        if name == "host-stale-ver":
            return {"machine": name, "status": "deployed", "version": "3.0.0", "cleanup_ok": True, "mcp_render_ok": True, "doctor_ok": True}
        return {"machine": name, "status": "unreachable", "reason": "offline", "cleanup_ok": False, "mcp_render_ok": False, "doctor_ok": False}

    monkeypatch.setattr(deploy_hc_fleet, "deploy_machine", fake_deploy_machine)
    monkeypatch.setattr(sys, "argv", ["deploy_hc_fleet.py", "--source-repo", str(REPO_ROOT), "--profile", "standalone"])

    rc = deploy_hc_fleet.main()
    payload = json.loads(capsys.readouterr().out)
    assert rc == 1
    assert payload["ok"] is False
    assert payload["expected_version"] == expected_ver
    assert set(payload["failed_hosts"]) == {"host-missing", "host-bad-doc", "host-stale-ver", "host-unreachable"}
    rec_cmd = payload["recovery_command"]
    assert "deploy_hc_fleet.py" in rec_cmd and "--only" in rec_cmd and "--source-repo" in rec_cmd
    for h in ("host-missing", "host-bad-doc", "host-stale-ver", "host-unreachable"):
        assert h in rec_cmd
    by_host = {r["machine"]: r for r in payload["results"]}
    assert by_host["host-missing"]["status"] == "missing"

    # All-green scenario returns exit code 0 with ok=True and no recovery_command
    hosts_file.write_text(json.dumps(["host-ok"]), encoding="utf-8")
    monkeypatch.setattr(deploy_hc_fleet, "list_machines", lambda: [{"name": "host-ok", "state": "connected"}])
    monkeypatch.setattr(sys, "argv", ["deploy_hc_fleet.py", "--source-repo", str(REPO_ROOT)])
    rc_ok = deploy_hc_fleet.main()
    payload_ok = json.loads(capsys.readouterr().out)
    assert rc_ok == 0
    assert payload_ok["ok"] is True
    assert "recovery_command" not in payload_ok


def test_tracked_only_payload_excludes_gitignored_scripts_agents_md(tmp_path: Path) -> None:
    native_src = REPO_ROOT / "plugins" / "omo-native"
    bundle_src = REPO_ROOT / "plugins" / "omo-bundle"

    # Real repo: git-ignored scripts/AGENTS.md excluded, tracked rules/AGENTS.md included
    native_collected = deploy_hc_fleet.collect_plugin_files(str(native_src))
    bundle_collected = hc_fleet_config.collect_bundle_files(str(bundle_src))
    assert "scripts/AGENTS.md" not in native_collected
    assert "scripts/AGENTS.md" not in bundle_collected
    assert "rules/AGENTS.md" in native_collected
    assert "rules/AGENTS.md" in bundle_collected

    nat_dst = tmp_path / "dst-native"
    bun_dst = tmp_path / "dst-bundle"
    install_tree.copy_plugin_tree(str(native_src), str(nat_dst), is_win=False, pname="omo-native")
    install_tree.copy_plugin_tree(str(bundle_src), str(bun_dst), is_win=False, pname="omo-bundle")
    assert not (nat_dst / "scripts" / "AGENTS.md").exists()
    assert not (bun_dst / "scripts" / "AGENTS.md").exists()
    assert (nat_dst / "rules" / "AGENTS.md").is_file()
    assert (bun_dst / "rules" / "AGENTS.md").is_file()

    # Temp git repo: git-ignored files excluded from collect_* and copy_plugin_tree
    repo = tmp_path / "mini-repo"
    (repo / "plugins" / "omo-native" / "scripts").mkdir(parents=True)
    (repo / "plugins" / "omo-native" / "rules").mkdir(parents=True)
    (repo / ".gitignore").write_text("**/scripts/AGENTS.md\n**/scripts/ignored.py\n", encoding="utf-8")
    (repo / "plugins" / "omo-native" / "scripts" / "keep.py").write_text("# ok\n", encoding="utf-8")
    (repo / "plugins" / "omo-native" / "scripts" / "AGENTS.md").write_text("# ignored\n", encoding="utf-8")
    (repo / "plugins" / "omo-native" / "scripts" / "ignored.py").write_text("# ignored\n", encoding="utf-8")
    (repo / "plugins" / "omo-native" / "rules" / "AGENTS.md").write_text("# tracked\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "add", ".gitignore", "plugins/omo-native/scripts/keep.py", "plugins/omo-native/rules/AGENTS.md"], check=True)

    mini_nat = repo / "plugins" / "omo-native"
    mini_files = deploy_hc_fleet.collect_plugin_files(str(mini_nat))
    assert mini_files == ["rules/AGENTS.md", "scripts/keep.py"]
    mini_dst = tmp_path / "mini-dst"
    install_tree.copy_plugin_tree(str(mini_nat), str(mini_dst), is_win=False, pname="omo-native")
    assert not (mini_dst / "scripts" / "AGENTS.md").exists()
    assert not (mini_dst / "scripts" / "ignored.py").exists()
    assert (mini_dst / "scripts" / "keep.py").is_file()

    # Non-git fixture still explicitly excludes scripts/AGENTS.md
    nongit = tmp_path / "nongit-bundle"
    (nongit / "scripts").mkdir(parents=True)
    (nongit / "scripts" / "AGENTS.md").write_text("# local doc\n", encoding="utf-8")
    (nongit / "scripts" / "keep.py").write_text("# ok\n", encoding="utf-8")
    assert "scripts/AGENTS.md" not in hc_fleet_config.collect_bundle_files(str(nongit))
    assert "scripts/keep.py" in hc_fleet_config.collect_bundle_files(str(nongit))


def test_cleanup_preserves_regular_file_at_skill_path_and_unrelated_bundle_agent_mds(tmp_path: Path) -> None:
    bundle_dst = tmp_path / "omo-bundle"
    (bundle_dst / "skills").mkdir(parents=True)
    (bundle_dst / "agents").mkdir(parents=True)

    # Regular file occupying a manifest-listed skill path MUST NOT be deleted
    reg_skill_file = bundle_dst / "skills" / "custom-skill"
    reg_skill_file.write_text("user-owned regular file\n", encoding="utf-8")
    (bundle_dst / ".linked-omo-skills.json").write_text(json.dumps(["custom-skill"]), encoding="utf-8")

    # Unrelated .md file in legacy omo-bundle/agents/ MUST NOT be deleted, while stale agent IS removed
    unrelated_md = bundle_dst / "agents" / "custom-user-agent.md"
    unrelated_md.write_text("# user agent\n", encoding="utf-8")
    stale_md = bundle_dst / "agents" / "omo-orchestrator.md"
    stale_md.write_text("# stale\n", encoding="utf-8")

    receipt = install_tree.cleanup_local_legacy_bundle(str(bundle_dst))
    assert receipt["ok"] is True
    assert reg_skill_file.is_file() and reg_skill_file.read_text(encoding="utf-8") == "user-owned regular file\n"
    assert unrelated_md.is_file() and unrelated_md.read_text(encoding="utf-8") == "# user agent\n"
    assert not stale_md.exists()

    # Subsequent copy_plugin_tree (including prune_orphans) also preserves both user files
    install_tree.copy_plugin_tree(str(REPO_ROOT / "plugins" / "omo-bundle"), str(bundle_dst), is_win=False, pname="omo-bundle")
    assert reg_skill_file.is_file() and reg_skill_file.read_text(encoding="utf-8") == "user-owned regular file\n"
    assert unrelated_md.is_file() and unrelated_md.read_text(encoding="utf-8") == "# user agent\n"


def test_strict_fleet_receipts_fail_closed_on_missing_remote_or_expected_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(deploy_hc_fleet, "detect_os", lambda _m: "unix")
    monkeypatch.setattr(deploy_hc_fleet, "remote_write", lambda *_a: None)
    monkeypatch.setattr(deploy_hc_fleet, "merge_json_remote", lambda *_a: {})
    monkeypatch.setattr(deploy_hc_fleet, "deploy_cli_shim_and_statusline", lambda *_a, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "merge_agy_configs", lambda *_a, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "deploy_full_permissions_env", lambda *_a, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "prune_remote_orphans", lambda *_a, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "sync_agy_omo_jsonc_remote", lambda _m: True)
    monkeypatch.setattr(deploy_hc_fleet, "sync_dori_config_remote", lambda _m: False)
    monkeypatch.setattr(deploy_hc_fleet, "probe_remote_codex_models", lambda _m: set())
    monkeypatch.setattr(native_core_bin, "deploy_remote_binary", lambda _m, _o: False)
    monkeypatch.setattr(deploy_hc_fleet, "cleanup_legacy_bundle", lambda _m, _o, **_kw: {"ok": True})
    monkeypatch.setattr(deploy_hc_fleet, "render_remote_profile_mcps", lambda _m, _o, _p: {"ok": True})

    # (a) Missing remote plugin_version fails deploy_machine AND main() with exit 1
    monkeypatch.setattr(
        deploy_hc_fleet,
        "run_hc",
        lambda args, **_kw: subprocess.CompletedProcess(args, 0, json.dumps({"ok": True}).encode("utf-8"), b""),
    )
    res_missing_remote = deploy_hc_fleet.deploy_machine(
        {"name": "peer-a", "state": "connected"}, source_repo_dir=str(REPO_ROOT), profile="lite"
    )
    assert res_missing_remote["status"] == "error"
    assert res_missing_remote["version"] == ""
    assert "version mismatch" in str(res_missing_remote.get("error", ""))

    monkeypatch.setattr(deploy_hc_fleet, "load_expected_hosts", lambda *_a: [])
    monkeypatch.setattr(deploy_hc_fleet, "list_machines", lambda: [{"name": "peer-a", "state": "connected"}])
    monkeypatch.setattr(sys, "argv", ["deploy_hc_fleet.py", "--source-repo", str(REPO_ROOT), "--profile", "lite"])
    assert deploy_hc_fleet.main() == 1
    out_missing_remote = json.loads(capsys.readouterr().out)
    assert out_missing_remote["ok"] is False
    assert out_missing_remote["failed_hosts"] == ["peer-a"]

    # (b) Missing expected_ver in source plugin.json fails closed in both deploy_machine and main()
    bad_repo = tmp_path / "bad-repo"
    bad_nat = bad_repo / "plugins" / "omo-native"
    bad_nat.mkdir(parents=True)
    (bad_nat / "plugin.json").write_text(json.dumps({"name": "omo-native"}), encoding="utf-8")
    (bad_nat / "hooks.json").write_text("{}\n", encoding="utf-8")
    (bad_nat / "mcp_config.json").write_text('{"mcpServers": {}}\n', encoding="utf-8")
    (bad_repo / "templates" / "herdr-core").mkdir(parents=True)
    monkeypatch.setattr(
        deploy_hc_fleet,
        "run_hc",
        lambda args, **_kw: subprocess.CompletedProcess(args, 0, json.dumps({"ok": True, "plugin_version": "4.0.0"}).encode("utf-8"), b""),
    )
    res_missing_expected = deploy_hc_fleet.deploy_machine(
        {"name": "peer-a", "state": "connected"}, source_repo_dir=str(bad_repo), profile="lite"
    )
    assert res_missing_expected["status"] == "error"
    assert deploy_hc_fleet._receipt_ok({"status": "deployed", "cleanup_ok": True, "mcp_render_ok": True, "doctor_ok": True, "version": ""}, "") is False

    monkeypatch.setattr(sys, "argv", ["deploy_hc_fleet.py", "--source-repo", str(bad_repo), "--profile", "lite"])
    assert deploy_hc_fleet.main() == 1
    out_missing_expected = json.loads(capsys.readouterr().out)
    assert out_missing_expected["ok"] is False


def test_install_fails_closed_when_hc_missing_and_expected_fleet_hosts_configured(tmp_path: Path) -> None:
    fake_home = tmp_path / "no_hc_home"
    fake_home.mkdir()
    import shutil  # noqa: PLC0415

    empty_bin = tmp_path / "no_hc_bin"
    empty_bin.mkdir()
    git_bin = shutil.which("git")
    if git_bin:
        (empty_bin / os.path.basename(git_bin)).symlink_to(git_bin)
    hosts_file = tmp_path / "fleet-hosts.json"
    hosts_file.write_text(json.dumps({"expected_hosts": ["peer-a", "peer-b"]}), encoding="utf-8")

    env = {
        "HOME": str(fake_home),
        "USERPROFILE": str(fake_home),
        "OMO_AI_ROOT": str(tmp_path / "no-such-omo"),
        "PATH": str(empty_bin),
        "OMO_FLEET_HOSTS_PATH": str(hosts_file),
    }
    proc = subprocess.run(
        [
            sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "install.py"),
            "--target-home", str(fake_home), "--lite", "--no-default-agent", "--no-hc-templates",
        ],
        capture_output=True, text=True, env=env, timeout=30,
    )
    assert proc.returncode != 0, f"expected failure, got rc=0: stdout={proc.stdout}\nstderr={proc.stderr}"
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    fd = payload["extras"]["fleet_deploy"]
    assert fd["ran"] is True
    assert fd["returncode"] == 1
    assert fd["expected_hosts"] == ["peer-a", "peer-b"]
    assert "hc binary missing" in fd["error"]


def test_strict_tracked_only_inventory_excludes_untracked_files_in_plugins_and_templates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "tracked-repo"
    nat = repo / "plugins" / "omo-native"
    bun = repo / "plugins" / "omo-bundle"
    tmpls = repo / "templates" / "herdr-core"
    (nat / "scripts").mkdir(parents=True)
    (bun / "scripts").mkdir(parents=True)
    tmpls.mkdir(parents=True)

    (nat / "scripts" / "tracked_nat.py").write_text("# tracked\n", encoding="utf-8")
    (nat / "scripts" / "untracked_stray.py").write_text("# stray\n", encoding="utf-8")
    (bun / "scripts" / "tracked_bun.py").write_text("# tracked\n", encoding="utf-8")
    (bun / "scripts" / "untracked_stray.py").write_text("# stray\n", encoding="utf-8")
    (tmpls / "codex-sol.md").write_text("command: codex -m gpt-6.2-sol\n", encoding="utf-8")
    (tmpls / "untracked-stray.md").write_text("# stray template\n", encoding="utf-8")

    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(
        [
            "git", "-C", str(repo), "add",
            "plugins/omo-native/scripts/tracked_nat.py",
            "plugins/omo-bundle/scripts/tracked_bun.py",
            "templates/herdr-core/codex-sol.md",
        ],
        check=True,
    )

    assert deploy_hc_fleet.collect_plugin_files(str(nat)) == ["scripts/tracked_nat.py"]
    assert hc_fleet_config.collect_bundle_files(str(bun)) == ["scripts/tracked_bun.py"]
    assert deploy_hc_fleet.collect_template_names(str(tmpls)) == ["codex-sol.md"]

    nat_dst = tmp_path / "dst-nat"
    bun_dst = tmp_path / "dst-bun"
    tmpl_dst = tmp_path / "dst-tmpls"
    install_tree.copy_plugin_tree(str(nat), str(nat_dst), is_win=False, pname="omo-native")
    install_tree.copy_plugin_tree(str(bun), str(bun_dst), is_win=False, pname="omo-bundle")
    monkeypatch.setattr(agent_cache, "load_codex_cached_models", lambda: ["gpt-6.2-sol"])
    copied = install_tree.copy_hc_templates(str(tmpls), str(tmpl_dst))

    assert (nat_dst / "scripts" / "tracked_nat.py").is_file()
    assert not (nat_dst / "scripts" / "untracked_stray.py").exists()
    assert (bun_dst / "scripts" / "tracked_bun.py").is_file()
    assert not (bun_dst / "scripts" / "untracked_stray.py").exists()
    assert copied == ["codex-sol.md"]
    assert not (tmpl_dst / "untracked-stray.md").exists()


def test_doctor_bundle_skills_allows_preserved_user_dir_and_fails_on_missing_skill_md(tmp_path: Path) -> None:
    import doctor  # noqa: PLC0415

    bundle_dst = tmp_path / "omo-bundle"
    (bundle_dst / "skills" / "give-me-tips").mkdir(parents=True)
    (bundle_dst / "skills" / "give-me-tips" / "SKILL.md").write_text("# legacy\n", encoding="utf-8")
    (bundle_dst / "skills" / "give-me-tips" / "notes.txt").write_text("user notes\n", encoding="utf-8")

    install_tree.copy_plugin_tree(str(REPO_ROOT / "plugins" / "omo-bundle"), str(bundle_dst), is_win=False, pname="omo-bundle")
    assert not (bundle_dst / "skills" / "give-me-tips" / "SKILL.md").exists()
    assert (bundle_dst / "skills" / "give-me-tips" / "notes.txt").is_file()

    audit_ok = doctor._audit_bundle_skills(str(bundle_dst), is_lite=False)
    assert audit_ok["ok"] is True
    assert audit_ok["count"] == 23
    assert "give-me-tips" not in audit_ok["skills"]  # type: ignore[operator]

    (bundle_dst / "skills" / "git" / "SKILL.md").unlink()
    audit_missing = doctor._audit_bundle_skills(str(bundle_dst), is_lite=False)
    assert audit_missing["ok"] is False
    assert audit_missing["count"] == 22

    (bundle_dst / "skills" / "local-custom").mkdir(parents=True)
    (bundle_dst / "skills" / "local-custom" / "SKILL.md").write_text(
        "---\nname: local-custom\ndescription: custom local skill\n---\n\nbody\n",
        encoding="utf-8",
    )
    audit_masked = doctor._audit_bundle_skills(str(bundle_dst), is_lite=False)
    assert audit_masked["ok"] is False
    assert audit_masked["count"] == 22
    assert any("git" in str(err) for err in audit_masked["errors"])  # type: ignore[union-attr]


def test_tracked_rel_set_fails_closed_when_ls_files_fails_inside_git_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "broken-ls-files-repo"
    nat = repo / "plugins" / "omo-native"
    (nat / "scripts").mkdir(parents=True)
    (nat / "scripts" / "untracked.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)

    real_run = subprocess.run

    def fake_run(cmd: object, *args: object, **kwargs: object) -> object:  # noqa: OBJECT_OK
        if isinstance(cmd, list) and "ls-files" in cmd:
            return subprocess.CompletedProcess(cmd, 128, b"", b"fatal: index corrupted")
        return real_run(cmd, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(install_tree.subprocess, "run", fake_run)
    with pytest.raises(OSError, match="git ls-files failed"):
        install_tree.tracked_rel_set(str(nat))
    with pytest.raises(OSError, match="git ls-files failed"):
        deploy_hc_fleet.collect_plugin_files(str(nat))

    def fake_rev_parse_fail(cmd: object, *args: object, **kwargs: object) -> object:  # noqa: OBJECT_OK
        if isinstance(cmd, list) and "rev-parse" in cmd:
            return subprocess.CompletedProcess(cmd, 128, "", "fatal: invalid config")
        return real_run(cmd, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(install_tree.subprocess, "run", fake_rev_parse_fail)
    with pytest.raises(OSError, match="git rev-parse failed"):
        install_tree.tracked_rel_set(str(nat))
    with pytest.raises(OSError, match="git rev-parse failed"):
        deploy_hc_fleet.collect_plugin_files(str(nat))

    def fake_git_missing(cmd: object, *args: object, **kwargs: object) -> object:  # noqa: OBJECT_OK
        raise FileNotFoundError("git not found")

    monkeypatch.setattr(install_tree.subprocess, "run", fake_git_missing)
    with pytest.raises(OSError):
        install_tree.tracked_rel_set(str(nat))

    non_git = tmp_path / "plain-non-git-dir"
    non_git.mkdir()
    assert install_tree.tracked_rel_set(str(non_git)) is None

    import errno  # noqa: PLC0415

    real_lstat = os.lstat

    def fake_lstat_eio(path: object, *args: object, **kwargs: object) -> object:  # noqa: OBJECT_OK
        if str(path).endswith(".git"):
            raise OSError(errno.EIO, "input/output error", str(path))
        return real_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(install_tree.os, "lstat", fake_lstat_eio)
    with pytest.raises(OSError, match="input/output error"):
        install_tree.tracked_rel_set(str(nat))
    with pytest.raises(OSError, match="input/output error"):
        deploy_hc_fleet.collect_plugin_files(str(nat))


def test_install_propagates_custom_omo_home_fleet_hosts_when_hc_is_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    custom_home = tmp_path / "custom_home"
    custom_omo = custom_home / "custom-omo"
    custom_omo.mkdir(parents=True)
    hosts_file = custom_omo / "fleet-hosts.json"
    hosts_file.write_text(json.dumps({"expected_hosts": ["missing-peer"]}), encoding="utf-8")

    # Dynamic OMO_HOME lookup in deploy_hc_fleet.load_expected_hosts()
    monkeypatch.delenv("OMO_FLEET_HOSTS_PATH", raising=False)
    monkeypatch.setenv("OMO_HOME", str(custom_omo))
    assert deploy_hc_fleet.load_expected_hosts() == ["missing-peer"]

    fake_bin = tmp_path / "fake_bin"
    fake_bin.mkdir()
    hc_stub = fake_bin / "hc"
    hc_stub.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = \"machine\" ] && [ \"$2\" = \"ls\" ]; then\n"
        "  echo '{\"machines\": []}'\n"
        "  exit 0\n"
        "fi\n"
        "echo '{}'\n",
        encoding="utf-8",
    )
    hc_stub.chmod(0o755)

    env = {
        "HOME": str(custom_home),
        "USERPROFILE": str(custom_home),
        "OMO_HOME": str(custom_omo),
        "OMO_AI_ROOT": str(tmp_path / "no-such-omo"),
        "PATH": f"{fake_bin}:/usr/bin:/bin",
    }
    proc = subprocess.run(
        [
            sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "install.py"),
            "--target-home", str(custom_home), "--lite", "--no-default-agent", "--no-hc-templates",
        ],
        capture_output=True, text=True, env=env, timeout=45,
    )
    assert proc.returncode == 1, f"expected rc=1, got {proc.returncode}: stdout={proc.stdout}\nstderr={proc.stderr}"
    payload = json.loads(proc.stdout)
    assert payload["ok"] is False
    fd = payload["extras"]["fleet_deploy"]
    assert fd["ran"] is True
    assert fd["returncode"] == 1
    assert fd["result"]["ok"] is False
    assert fd["result"]["failed_hosts"] == ["missing-peer"]


def test_lite_deployment_runs_observed_remote_cleanup_and_orphan_pruning_and_fails_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    remote_home = tmp_path / "lite-remote-home"
    plugins_dir = remote_home / ".gemini" / "config" / "plugins"
    native_dst = plugins_dir / "omo-native"
    bundle_dst = plugins_dir / "omo-bundle"
    templates_dst = remote_home / ".config" / "herdr-core" / "templates"

    install_tree.copy_plugin_tree(str(REPO_ROOT / "plugins" / "omo-native"), str(native_dst), is_win=False, pname="omo-native")
    (native_dst / "agents" / "omo-orchestrator.md").write_text("# stale agent\n", encoding="utf-8")
    (native_dst / ".synced-omo-agents.json").write_text("{}", encoding="utf-8")
    (native_dst / "scripts" / "orphan_native.py").write_text("# orphan\n", encoding="utf-8")
    (bundle_dst / "scripts").mkdir(parents=True)
    (bundle_dst / "scripts" / "user_bundle_keep.py").write_text("# keep\n", encoding="utf-8")
    templates_dst.mkdir(parents=True)
    (templates_dst / "omo-isolated.md").write_text("# retired\n", encoding="utf-8")

    def fake_run_hc_remote(args: list[str], input_bytes: bytes | None = None, timeout: int = 30) -> subprocess.CompletedProcess[bytes]:
        env = {"HOME": str(remote_home), "PATH": "/usr/bin:/bin", "OMO_HOME": str(remote_home / ".omo")}
        return subprocess.run([sys.executable, "-X", "utf8", "-I", "-"], input=input_bytes, capture_output=True, env=env, timeout=timeout)

    monkeypatch.setattr(hc_fleet_config, "run_hc", fake_run_hc_remote)

    receipt = hc_fleet_config.cleanup_legacy_bundle("peer-lite", "unix", is_lite=True)
    assert receipt["ok"] is True
    assert not (native_dst / "agents" / "omo-orchestrator.md").exists()
    assert not (native_dst / ".synced-omo-agents.json").exists()
    assert not (templates_dst / "omo-isolated.md").exists()
    assert (bundle_dst / "scripts" / "user_bundle_keep.py").is_file()

    native_files = deploy_hc_fleet.collect_plugin_files(str(REPO_ROOT / "plugins" / "omo-native"))
    hc_fleet_config.prune_remote_orphans("peer-lite", "unix", native_files, None)
    assert not (native_dst / "scripts" / "orphan_native.py").exists()
    assert (bundle_dst / "scripts" / "user_bundle_keep.py").is_file()

    expected_ver = json.loads((REPO_ROOT / "plugins" / "omo-native" / "plugin.json").read_text(encoding="utf-8"))["version"]
    cleanup_calls: list[tuple[str, str, bool]] = []
    prune_calls: list[tuple[str, str, object]] = []  # noqa: OBJECT_OK
    monkeypatch.setattr(deploy_hc_fleet, "detect_os", lambda _m: "unix")
    monkeypatch.setattr(deploy_hc_fleet, "remote_write", lambda *_a: None)
    monkeypatch.setattr(deploy_hc_fleet, "merge_json_remote", lambda *_a: {})
    monkeypatch.setattr(deploy_hc_fleet, "deploy_cli_shim_and_statusline", lambda *_a, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "merge_agy_configs", lambda *_a, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "deploy_full_permissions_env", lambda *_a, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "sync_agy_omo_jsonc_remote", lambda _m: True)
    monkeypatch.setattr(deploy_hc_fleet, "sync_dori_config_remote", lambda _m: False)
    monkeypatch.setattr(deploy_hc_fleet, "probe_remote_codex_models", lambda _m: set())
    monkeypatch.setattr(native_core_bin, "deploy_remote_binary", lambda _m, _o: False)
    monkeypatch.setattr(deploy_hc_fleet, "render_remote_profile_mcps", lambda _m, _o, _p: {"ok": True})
    monkeypatch.setattr(
        deploy_hc_fleet,
        "run_hc",
        lambda args, **_kw: subprocess.CompletedProcess(args, 0, json.dumps({"ok": True, "plugin_version": expected_ver}).encode("utf-8"), b""),
    )
    monkeypatch.setattr(
        deploy_hc_fleet,
        "cleanup_legacy_bundle",
        lambda m, o, is_lite=False: cleanup_calls.append((m, o, is_lite)) or {"ok": True, "removed_templates": ["omo-isolated.md"]},
    )
    monkeypatch.setattr(
        deploy_hc_fleet,
        "prune_remote_orphans",
        lambda m, o, nat, bun=None: prune_calls.append((m, o, bun)),
    )

    ok_res = deploy_hc_fleet.deploy_machine({"name": "peer-lite", "state": "connected"}, source_repo_dir=str(REPO_ROOT), profile="lite")
    assert ok_res["status"] == "deployed"
    assert ok_res["cleanup_ok"] is True
    assert cleanup_calls == [("peer-lite", "unix", True)]
    assert prune_calls == [("peer-lite", "unix", None)]

    monkeypatch.setattr(deploy_hc_fleet, "cleanup_legacy_bundle", lambda _m, _o, is_lite=False: {"ok": False})
    with pytest.raises(deploy_hc_fleet.FleetDeployError):
        deploy_hc_fleet.deploy_machine({"name": "peer-lite", "state": "connected"}, source_repo_dir=str(REPO_ROOT), profile="lite")


def test_fleet_deploy_honors_preserve_permissions_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("OMO_IN_FLEET_DEPLOY", raising=False)
    fake_script = tmp_path / "deploy_hc_fleet.py"
    fake_script.write_text("# stub\n", encoding="utf-8")
    captured_cmds: list[list[str]] = []
    with monkeypatch.context() as mp:
        mp.setattr(install_tree.shutil, "which", lambda _n, **_kw: "/usr/local/bin/hc")
        mp.setattr(
            install_tree.subprocess,
            "run",
            lambda cmd, **_kw: captured_cmds.append(list(cmd)) or subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": True, "results": []}), ""),
        )
        install_tree.run_auto_fleet_deploy(str(fake_script), source_repo_dir=str(REPO_ROOT), preserve_permissions=True)
        install_tree.run_auto_fleet_deploy(str(fake_script), source_repo_dir=str(REPO_ROOT), preserve_permissions=False)
    assert "--preserve-permissions" in captured_cmds[0]
    assert "--preserve-permissions" not in captured_cmds[1]

    expected_ver = json.loads((REPO_ROOT / "plugins" / "omo-native" / "plugin.json").read_text(encoding="utf-8"))["version"]
    merge_calls: list[tuple[tuple[object, ...], dict[str, object]]] = []  # noqa: OBJECT_OK
    fp_env_calls: list[tuple[str, str]] = []
    sl_cfg = {"type": "command", "command": "~/.gemini/antigravity-cli/statusline.py", "enabled": True}

    monkeypatch.setattr(deploy_hc_fleet, "detect_os", lambda _m: "unix")
    monkeypatch.setattr(deploy_hc_fleet, "remote_write", lambda *_a: None)
    monkeypatch.setattr(deploy_hc_fleet, "merge_json_remote", lambda *_a: {})
    monkeypatch.setattr(deploy_hc_fleet, "deploy_cli_shim_and_statusline", lambda *_a, **_kw: sl_cfg)
    monkeypatch.setattr(deploy_hc_fleet, "merge_agy_configs", lambda *a, **kw: merge_calls.append((a, dict(kw))))
    monkeypatch.setattr(deploy_hc_fleet, "deploy_full_permissions_env", lambda m, o: fp_env_calls.append((m, o)))
    monkeypatch.setattr(deploy_hc_fleet, "prune_remote_orphans", lambda *_a, **_kw: None)
    monkeypatch.setattr(deploy_hc_fleet, "sync_agy_omo_jsonc_remote", lambda _m: True)
    monkeypatch.setattr(deploy_hc_fleet, "sync_dori_config_remote", lambda _m: False)
    monkeypatch.setattr(deploy_hc_fleet, "probe_remote_codex_models", lambda _m: set())
    monkeypatch.setattr(native_core_bin, "deploy_remote_binary", lambda _m, _o: False)
    monkeypatch.setattr(deploy_hc_fleet, "cleanup_legacy_bundle", lambda *_a, **_kw: {"ok": True})
    monkeypatch.setattr(deploy_hc_fleet, "render_remote_profile_mcps", lambda *_a: {"ok": True, "home": str(tmp_path / "peer-a")})
    monkeypatch.setattr(
        deploy_hc_fleet,
        "run_hc",
        lambda args, **_kw: subprocess.CompletedProcess(args, 0, json.dumps({"ok": True, "plugin_version": expected_ver}).encode("utf-8"), b""),
    )

    res = deploy_hc_fleet.deploy_machine(
        {"name": "peer-a", "state": "connected"},
        source_repo_dir=str(REPO_ROOT),
        profile="standalone",
        preserve_permissions=True,
    )
    assert res["status"] == "deployed"
    assert fp_env_calls == []
    assert merge_calls == [(("peer-a", sl_cfg), {"preserve_permissions": True})]

    seen_preserve: list[bool] = []
    monkeypatch.setattr(deploy_hc_fleet, "load_expected_hosts", lambda *_a: [])
    monkeypatch.setattr(deploy_hc_fleet, "list_machines", lambda: [{"name": "peer-a", "state": "connected"}])
    monkeypatch.setattr(
        deploy_hc_fleet,
        "deploy_machine",
        lambda _m, **kw: seen_preserve.append(bool(kw.get("preserve_permissions"))) or {
            "machine": "peer-a", "status": "error", "version": expected_ver, "cleanup_ok": True, "mcp_render_ok": True, "doctor_ok": False,
        },
    )
    monkeypatch.setattr(sys, "argv", ["deploy_hc_fleet.py", "--source-repo", str(REPO_ROOT), "--preserve-permissions"])
    assert deploy_hc_fleet.main() == 1
    out = json.loads(capsys.readouterr().out)
    assert seen_preserve == [True]
    assert "--preserve-permissions" in out["recovery_command"]
