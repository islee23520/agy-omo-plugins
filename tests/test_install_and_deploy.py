from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
UNPUB_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "skills" / "get-unpublished-changes" / "scripts"
for p in (str(REPO_ROOT), str(SCRIPTS_DIR), str(UNPUB_SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import deploy_hc_fleet  # noqa: E402
import hc_fleet_config  # noqa: E402
import install as installer  # noqa: E402
import unpublished_changes  # noqa: E402


def test_install_check_succeeds_standalone_without_omo_ai(tmp_path: Path) -> None:
    missing_env = dict(os.environ, OMO_AI_ROOT=str(tmp_path / "missing-omo"))
    res_missing = subprocess.run(
        [sys.executable, "-I", str(REPO_ROOT / "install.py"), "--check"],
        capture_output=True,
        text=True,
        env=missing_env,
        timeout=10,
    )
    assert res_missing.returncode == 0
    missing_payload = json.loads(res_missing.stdout)
    assert missing_payload["ok"] is True
    assert missing_payload["omo_ai_installed"] is False

    omo_root = tmp_path / "valid-omo"
    (omo_root / "plugin" / "skills").mkdir(parents=True)
    (omo_root / "package.json").write_text(json.dumps({"version": "5.1.99"}), encoding="utf-8")
    res_ok = subprocess.run(
        [sys.executable, "-I", str(REPO_ROOT / "install.py"), "--check"],
        capture_output=True,
        text=True,
        env=dict(os.environ, OMO_AI_ROOT=str(omo_root)),
        timeout=10,
    )
    assert res_ok.returncode == 0
    payload = json.loads(res_ok.stdout)
    assert payload["omo_ai_installed"] is True
    assert payload["omo_ai_version"] == "5.1.99"


def test_copy_plugin_tree_rewrites_windows_python_fresh_and_existing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    (src / "__pycache__").mkdir(parents=True)
    (src / "__pycache__" / "x.pyc").write_bytes(b"123")
    (src / ".linked-omo-skills.json").write_text("[]", encoding="utf-8")
    (src / "hooks.json").write_text('{"command": "python3 -I hook.py"}', encoding="utf-8")
    (src / "mcp_config.json").write_text('{"command": "python3"}', encoding="utf-8")

    monkeypatch.setattr(installer, "IS_WIN", True)
    installer._copy_plugin_tree(str(src), str(dst))
    assert "python -I hook.py" in (dst / "hooks.json").read_text(encoding="utf-8")
    assert '"python"' in (dst / "mcp_config.json").read_text(encoding="utf-8")

    import hc_fleet_transport
    import install_tree

    hooks_v2 = '{"command": "python3 -X utf8 -I hook_v2.py"}'
    mcp_v2 = '{"command": "python3"}'
    (src / "hooks.json").write_text(hooks_v2, encoding="utf-8")
    (src / "mcp_config.json").write_text(mcp_v2, encoding="utf-8")
    install_tree.copy_plugin_tree(str(src), str(dst), is_win=True)
    assert "python -X utf8 -I hook_v2.py" in (dst / "hooks.json").read_text(encoding="utf-8")
    assert (dst / "hooks.json").read_bytes() == hc_fleet_transport.render_python_commands(hooks_v2, "windows")
    assert (dst / "mcp_config.json").read_bytes() == hc_fleet_transport.render_python_commands(mcp_v2, "windows")
    assert not (dst / "__pycache__").exists()
    assert not (dst / ".linked-omo-skills.json").exists()

    for cfg_path in (
        REPO_ROOT / "plugins" / "omo-native" / "mcp_config.json",
        REPO_ROOT / "plugins" / "omo-bundle" / "mcp_config.json",
    ):
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        for srv in cfg["mcpServers"].values():
            if srv.get("command") == "python3":
                assert srv["args"][:3] == ["-X", "utf8", "-I"]


def test_deploy_collect_plugin_files_matches_install_tree_and_syncs_bundle(tmp_path: Path) -> None:
    native_root = REPO_ROOT / "plugins" / "omo-native"
    dst = tmp_path / "installed-native"
    installer._copy_plugin_tree(str(native_root), str(dst))

    installed_files = sorted(
        str(p.relative_to(dst)).replace(os.sep, "/")
        for p in dst.rglob("*")
        if p.is_file()
        and str(p.relative_to(dst)).replace(os.sep, "/") not in deploy_hc_fleet.ROOT_EXCLUDED_FILES
    )
    collected = deploy_hc_fleet.collect_plugin_files(str(native_root))
    assert collected == installed_files
    assert "assets/logo.svg" in collected
    assert "agents/multimodal-looker.md" in collected
    assert "skills/teammode/SKILL.md" in collected
    assert "skills/get-unpublished-changes/scripts/unpublished_changes.py" in collected
    assert "scripts/hook_pre_tool.py" in collected
    assert "hooks.json" not in collected
    assert "scripts/link_omo_skills.py" not in deploy_hc_fleet.OMO_BUNDLE_SYNC_FILES
    assert "scripts/ast_grep_mcp.py" in deploy_hc_fleet.OMO_BUNDLE_SYNC_FILES
    assert "scripts/omo_memory_win.py" in deploy_hc_fleet.OMO_BUNDLE_SYNC_FILES
    assert "scripts/omo_paths.py" in deploy_hc_fleet.OMO_BUNDLE_SYNC_FILES
    assert "scripts/hook_stop.py" not in deploy_hc_fleet.OMO_BUNDLE_SYNC_FILES
    assert "scripts/hook_pre_invoke.py" not in deploy_hc_fleet.OMO_BUNDLE_SYNC_FILES
    assert "scripts/hook_stop.py" in deploy_hc_fleet.LEGACY_BUNDLE_DUPES
    assert "scripts/hook_pre_invoke.py" in deploy_hc_fleet.LEGACY_BUNDLE_DUPES


def test_render_template_for_host_adapts_codex_slugs_and_keeps_claude_untouched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "missing-omo.jsonc"))
    codex_tmpl = b"model: gpt-6.1-sol\nGPT-6.1 Sol worker\nreviewer: gpt-6-astra\nGPT-6 Astra\nquick: gpt-6-luna\n"
    upgraded = deploy_hc_fleet.render_template_for_host(
        "codex-sol.md",
        codex_tmpl,
        {"gpt-6.2-sol", "gpt-6.2-astra", "gpt-6-luna-fast"},
    ).decode("utf-8")
    assert "gpt-6.2-sol" in upgraded
    assert "gpt-6.2-astra" in upgraded
    assert "gpt-6-luna" in upgraded
    assert "gpt-6-luna-fast" not in upgraded
    assert "GPT-6.2 Sol" in upgraded
    assert "GPT-6.2 Astra" in upgraded

    claude_tmpl = b"model: sonnet\nuses gpt-6.1-sol in comment\n"
    assert deploy_hc_fleet.render_template_for_host("claude-worker.md", claude_tmpl, {"gpt-6.2-sol"}) == claude_tmpl

    # omo.jsonc `-fast` alias still renders base `-m gpt-6-luna` in codex-quick*.md templates
    fast_omo_cfg = tmp_path / "fast-omo.jsonc"
    fast_omo_cfg.write_text(
        json.dumps({"categories": {"quick": {"models": [{"model": "chatgpt-subscription/gpt-6-luna-fast", "reasoning": "low"}]}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("OMO_CONFIG_PATH", str(fast_omo_cfg))
    for tmpl_name in ("codex-quick.md", "codex-quick-fast.md"):
        raw_t = (REPO_ROOT / "templates" / "herdr-core" / tmpl_name).read_bytes()
        rendered_t = deploy_hc_fleet.render_template_for_host(tmpl_name, raw_t, {"gpt-6-luna"}).decode("utf-8")
        assert "-m gpt-6-luna" in rendered_t
        assert "gpt-6-luna-fast" not in rendered_t
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "missing-omo.jsonc"))

    # Local copy_hc_templates adapts codex slugs to local cached models
    import agent_cache
    import install_tree

    src_t = tmp_path / "src_tmpl"
    dst_t = tmp_path / "dst_tmpl"
    src_t.mkdir()
    (src_t / "codex-sol.md").write_text("command: codex -m gpt-6.1-sol\nGPT-6.1 Sol\n", encoding="utf-8")
    (src_t / "claude-fable.md").write_text("command: claude --model fable\n", encoding="utf-8")
    monkeypatch.setattr(agent_cache, "load_codex_cached_models", lambda: ["gpt-6.2-sol", "gpt-6.2-astra"])
    copied = install_tree.copy_hc_templates(str(src_t), str(dst_t))
    assert copied == ["claude-fable.md", "codex-sol.md"]
    assert "gpt-6.2-sol" in (dst_t / "codex-sol.md").read_text(encoding="utf-8")
    assert "claude --model fable" in (dst_t / "claude-fable.md").read_text(encoding="utf-8")

    omo_cfg = tmp_path / "omo.jsonc"
    omo_cfg.write_text(
        json.dumps({"categories": {"deep-high": {"models": [{"model": "chatgpt-subscription/gpt-6.3-astra", "reasoning": "high"}]}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cfg))
    overridden = deploy_hc_fleet.render_template_for_host(
        "codex-reviewer.md",
        b"command: codex --no-daemon --sandbox read-only -m gpt-6.2-astra\nGPT-6.2 Astra reviewer\n",
        {"gpt-6.2-astra", "gpt-6.2-sol"},
    ).decode("utf-8")
    assert "-m gpt-6.3-astra" in overridden
    assert "GPT-6.3 Astra reviewer" in overridden


def test_install_sh_check_does_not_clone_or_pull_and_exits_0_without_omo(tmp_path: Path) -> None:
    isolated_dir = tmp_path / "isolated-checkout"
    env = dict(os.environ, HOME=str(tmp_path), AGY_OMO_DIR=str(isolated_dir), OMO_AI_ROOT=str(tmp_path / "no-omo"))
    res_missing = subprocess.run(
        ["bash", str(REPO_ROOT / "install.sh"), "--check"],
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert res_missing.returncode == 0
    assert json.loads(res_missing.stdout)["omo_ai_installed"] is False
    assert not isolated_dir.exists()


def test_windows_statusline_command_has_no_double_quotes(monkeypatch: pytest.MonkeyPatch) -> None:
    writes: dict[str, bytes] = {}
    monkeypatch.setattr(hc_fleet_config, "remote_write", lambda _m, rel, data: writes.__setitem__(rel, data))
    monkeypatch.setattr(hc_fleet_config, "remote_read", lambda _m, _rel: b"# ok")

    cfg = deploy_hc_fleet.deploy_cli_shim_and_statusline("win-host", "windows")
    assert isinstance(cfg, dict)
    cmd = str(cfg["command"])
    assert '"' not in cmd
    assert r"%USERPROFILE%\.gemini\antigravity-cli\statusline.py" in cmd
    assert ".gemini/antigravity-cli/statusline.py" in writes
    assert ".gemini/antigravity-cli/statusline_hc_format.py" in writes
    assert ".gemini/antigravity-cli/statusline_hc_lanes.py" in writes
    assert ".gemini/antigravity-cli/statusline_omo.py" in writes
    wkeys = list(writes.keys())
    assert wkeys.index(".gemini/antigravity-cli/statusline_hc_format.py") < wkeys.index(".gemini/antigravity-cli/statusline_hc_lanes.py") < wkeys.index(".gemini/antigravity-cli/statusline_omo.py") < wkeys.index(".gemini/antigravity-cli/statusline.py")
    assert ".gemini/antigravity-cli/statusline_agents.py" in writes
    assert ".gemini/antigravity-cli/statusline_prefs.py" in writes
    assert ".gemini/antigravity-cli/statusline_native_dedupe.py" in writes
    assert ".gemini/antigravity-cli/statusline_ctl.py" in writes
    assert ".gemini/antigravity-cli/statusline_quota_cache.py" in writes
    assert ".gemini/antigravity-cli/statusline_quota_probes.py" in writes
    assert ".gemini/antigravity-cli/statusline_other_agents.py" in writes
    assert ".gemini/antigravity-cli/claude_statusline_bridge.py" in writes


def test_unix_deploy_cli_shim_copies_statusline_py_without_jq(monkeypatch: pytest.MonkeyPatch) -> None:
    writes: dict[str, bytes] = {}
    monkeypatch.setattr(hc_fleet_config, "remote_write", lambda _m, rel, data: writes.__setitem__(rel, data))
    monkeypatch.setattr(hc_fleet_config, "remote_read", lambda _m, _rel: None)
    monkeypatch.setattr(
        hc_fleet_config,
        "run_hc",
        lambda args, timeout=15: subprocess.CompletedProcess(args, 0, b"", b""),
    )

    cfg = deploy_hc_fleet.deploy_cli_shim_and_statusline("mac-host", "unix")
    assert isinstance(cfg, dict)
    assert cfg["command"] == "~/.gemini/antigravity-cli/statusline.py"
    assert ".gemini/antigravity-cli/statusline.py" in writes
    assert ".gemini/antigravity-cli/statusline_hc_format.py" in writes
    assert ".gemini/antigravity-cli/statusline_hc_lanes.py" in writes
    assert ".gemini/antigravity-cli/statusline_omo.py" in writes
    wkeys = list(writes.keys())
    assert wkeys.index(".gemini/antigravity-cli/statusline_hc_format.py") < wkeys.index(".gemini/antigravity-cli/statusline_hc_lanes.py") < wkeys.index(".gemini/antigravity-cli/statusline_omo.py") < wkeys.index(".gemini/antigravity-cli/statusline.py")
    assert ".gemini/antigravity-cli/statusline_agents.py" in writes
    assert ".gemini/antigravity-cli/statusline_prefs.py" in writes
    assert ".gemini/antigravity-cli/statusline_native_dedupe.py" in writes
    assert ".gemini/antigravity-cli/statusline_ctl.py" in writes
    assert ".gemini/antigravity-cli/statusline_quota_cache.py" in writes
    assert ".gemini/antigravity-cli/statusline_quota_probes.py" in writes
    assert ".gemini/antigravity-cli/statusline_other_agents.py" in writes
    assert ".gemini/antigravity-cli/claude_statusline_bridge.py" in writes


def test_install_statusline_writes_script_and_settings_on_win_and_unix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for is_win, expected_cmd in ((True, r"python -X utf8 -I -S %USERPROFILE%\.gemini\antigravity-cli\statusline.py"), (False, "~/.gemini/antigravity-cli/statusline.py")):
        cli_dir = tmp_path / ("win" if is_win else "unix")
        monkeypatch.setattr(installer, "IS_WIN", is_win)
        monkeypatch.setattr(installer, "AGY_CLI_DIR", str(cli_dir))

        dst = installer.install_statusline()
        expected_dst = cli_dir / "statusline.py"
        assert dst == str(expected_dst)
        assert expected_dst.is_file()
        assert expected_dst.read_bytes() == (REPO_ROOT / "statusline" / "statusline.py").read_bytes()
        assert (cli_dir / "statusline_hc_format.py").read_bytes() == (REPO_ROOT / "statusline" / "statusline_hc_format.py").read_bytes()
        assert (cli_dir / "statusline_hc_lanes.py").read_bytes() == (REPO_ROOT / "statusline" / "statusline_hc_lanes.py").read_bytes()
        assert (cli_dir / "statusline_omo.py").read_bytes() == (REPO_ROOT / "statusline" / "statusline_omo.py").read_bytes()
        assert (cli_dir / "statusline_agents.py").read_bytes() == (REPO_ROOT / "statusline" / "statusline_agents.py").read_bytes()
        assert (cli_dir / "statusline_prefs.py").read_bytes() == (REPO_ROOT / "statusline" / "statusline_prefs.py").read_bytes()
        assert (cli_dir / "statusline_ctl.py").read_bytes() == (REPO_ROOT / "statusline" / "statusline_ctl.py").read_bytes()
        assert (cli_dir / "statusline_quota_cache.py").read_bytes() == (REPO_ROOT / "statusline" / "statusline_quota_cache.py").read_bytes()
        assert (cli_dir / "statusline_quota_probes.py").read_bytes() == (REPO_ROOT / "statusline" / "statusline_quota_probes.py").read_bytes()
        assert (cli_dir / "statusline_other_agents.py").read_bytes() == (REPO_ROOT / "statusline" / "statusline_other_agents.py").read_bytes()
        assert (cli_dir / "claude_statusline_bridge.py").read_bytes() == (REPO_ROOT / "statusline" / "claude_statusline_bridge.py").read_bytes()
        settings = json.loads((cli_dir / "settings.json").read_text(encoding="utf-8"))
        assert settings["statusLine"]["command"] == expected_cmd
        assert settings["statusLine"]["enabled"] is True


def test_claude_statusline_bridge_install_and_fleet_preserves_existing_command(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for is_win in (True, False):
        fake_home = tmp_path / ("win_home" if is_win else "unix_home")
        expected_cmd = (
            f"python -X utf8 -I {str(fake_home).replace(chr(92), '/').rstrip('/')}/.gemini/antigravity-cli/claude_statusline_bridge.py"
            if is_win
            else "~/.gemini/antigravity-cli/claude_statusline_bridge.py"
        )
        cli_dir = fake_home / ".gemini" / "antigravity-cli"
        claude_settings = fake_home / ".claude" / "settings.json"
        claude_settings.parent.mkdir(parents=True)
        claude_settings.write_text(
            json.dumps({"statusLine": {"type": "command", "command": "~/.claude/my-bar.sh", "padding": 2}}),
            encoding="utf-8",
        )
        monkeypatch.setattr(installer, "IS_WIN", is_win)
        monkeypatch.setattr(installer, "HOME", str(fake_home))
        monkeypatch.setattr(installer, "AGY_CLI_DIR", str(cli_dir))

        assert installer.install_statusline() == str(cli_dir / "statusline.py")
        updated = json.loads(claude_settings.read_text(encoding="utf-8"))
        assert updated["statusLine"] == {"type": "command", "command": expected_cmd, "padding": 2}
        assert '"' not in updated["statusLine"]["command"]
        chain = json.loads((cli_dir / "claude-statusline-chain.json").read_text(encoding="utf-8"))
        assert chain == {"command": "~/.claude/my-bar.sh"}

        # Idempotent second install keeps original user command chained (never self-chains)
        assert installer.install_statusline() == str(cli_dir / "statusline.py")
        assert json.loads((cli_dir / "claude-statusline-chain.json").read_text(encoding="utf-8")) == {"command": "~/.claude/my-bar.sh"}

    # Remote fleet sync preserves existing remote user statusLine and skips malformed JSON safely
    writes: dict[str, bytes] = {}
    remote_files = {".claude/settings.json": json.dumps({"statusLine": {"type": "command", "command": "custom-sl"}}).encode("utf-8")}
    monkeypatch.setattr(hc_fleet_config, "remote_read", lambda _m, rel: remote_files.get(rel))
    monkeypatch.setattr(hc_fleet_config, "remote_write", lambda _m, rel, data: writes.__setitem__(rel, data))
    monkeypatch.setattr(hc_fleet_config, "detect_remote_home", lambda _m, _os: r"C:\Users\tester")
    assert hc_fleet_config.sync_claude_statusline_remote("win-box", "windows") is True
    assert json.loads(writes[".gemini/antigravity-cli/claude-statusline-chain.json"]) == {"command": "custom-sl"}
    rem_cfg = json.loads(writes[".claude/settings.json"])
    assert rem_cfg["statusLine"]["command"] == "python -X utf8 -I C:/Users/tester/.gemini/antigravity-cli/claude_statusline_bridge.py"

    writes.clear()
    monkeypatch.setattr(hc_fleet_config, "detect_remote_home", lambda _m, _os: (_ for _ in ()).throw(hc_fleet_config.FleetDeployError("offline")))
    assert hc_fleet_config.sync_claude_statusline_remote("win-box", "windows") is True
    assert json.loads(writes[".claude/settings.json"])["statusLine"]["command"] == "python -X utf8 -I ~/.gemini/antigravity-cli/claude_statusline_bridge.py"

    writes.clear()
    remote_files[".claude/settings.json"] = b"{broken json"
    assert hc_fleet_config.sync_claude_statusline_remote("win-box", "windows") is False
    assert ".claude/settings.json" not in writes


def test_merge_json_remote_handles_utf8_bom(monkeypatch: pytest.MonkeyPatch) -> None:
    import hc_fleet_transport

    written: dict[str, bytes] = {}
    bom_payload = b"\xef\xbb\xbf" + json.dumps({"env": {"K": "V"}}).encode("utf-8")
    monkeypatch.setattr(hc_fleet_transport, "remote_read", lambda _m, _p: bom_payload)
    monkeypatch.setattr(hc_fleet_transport, "remote_write", lambda _m, p, b: written.__setitem__(p, b))

    res = hc_fleet_transport.merge_json_remote("win", ".claude/settings.json", lambda o: {**o, "skipDangerousModePermissionPrompt": True})
    assert res["env"] == {"K": "V"}
    assert res["skipDangerousModePermissionPrompt"] is True
    assert not written[".claude/settings.json"].startswith(b"\xef\xbb\xbf")


def test_unpublished_changes_reports_dirty_worktree(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    (repo / "f.py").write_text("a = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "f.py"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@e.c", "commit", "-q", "-m", "init"],
        check=True,
    )
    (repo / "untracked.txt").write_text("pending\n", encoding="utf-8")
    rep = unpublished_changes.collect_unpublished(str(repo))
    assert rep["ok"] is True
    assert rep["has_unpublished"] is True
    assert len(rep["unpushed_commits"]) == 1
    assert rep["worktrees"][0]["dirty_count"] == 1


def test_copy_plugin_tree_prunes_orphans_and_stale_skills(tmp_path: Path) -> None:
    src = tmp_path / "src"
    dst = tmp_path / "dst"
    (src / "scripts").mkdir(parents=True)
    (src / "scripts" / "keep.py").write_text("# keep\n", encoding="utf-8")
    (dst / "scripts").mkdir(parents=True)
    (dst / "scripts" / "deleted_old.py").write_text("# stale\n", encoding="utf-8")
    (dst / "skills" / "ultimate-browsing").mkdir(parents=True)
    (dst / "skills" / "ultimate-browser").mkdir(parents=True)
    (dst / "skills" / "git").mkdir(parents=True)

    installer._copy_plugin_tree(str(src), str(dst), pname="omo-bundle")
    assert (dst / "scripts" / "keep.py").is_file()
    assert not (dst / "scripts" / "deleted_old.py").exists()
    assert not (dst / "skills" / "ultimate-browsing").exists()
    assert not (dst / "skills" / "ultimate-browser").exists()
    assert (dst / "skills" / "git").is_dir()

    nat_src = tmp_path / "nat_src"
    nat_dst = tmp_path / "nat_dst"
    (nat_src / "agents").mkdir(parents=True)
    (nat_src / "agents" / "deep-worker.md").write_text("---\nname: deep-worker\n---\n", encoding="utf-8")
    (nat_dst / "agents").mkdir(parents=True)
    (nat_dst / "agents" / "omo-orchestrator.md").write_text("---\nname: omo-orchestrator\n---\n", encoding="utf-8")
    (nat_dst / "agents" / "omo.md").write_text("---\nname: omo\n---\n", encoding="utf-8")
    (nat_dst / "scripts").mkdir(parents=True)
    (nat_dst / "scripts" / "ultimate_browser.py").write_text("# old dispatcher", encoding="utf-8")
    (nat_dst / "skills" / "ultimate-browser").mkdir(parents=True)
    (nat_dst / "skills" / "ultimate-browser" / "SKILL.md").write_text("# old delegation", encoding="utf-8")
    installer._copy_plugin_tree(str(nat_src), str(nat_dst), pname="omo-native")
    assert not (nat_dst / "scripts" / "ultimate_browser.py").exists()
    assert not (nat_dst / "skills" / "ultimate-browser" / "SKILL.md").exists()
    assert (nat_dst / "agents" / "deep-worker.md").is_file()
    assert not (nat_dst / "agents" / "omo.md").exists()
    assert not (nat_dst / "agents" / "omo-orchestrator.md").exists()


def test_install_auto_installs_hc_templates_when_hc_present_unless_opted_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    fake_omo = tmp_path / "omo"
    (fake_omo / "plugin" / "skills").mkdir(parents=True)
    (fake_omo / "package.json").write_text(json.dumps({"version": "5.1.101"}), encoding="utf-8")
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    hc_bin = fake_bin / "hc"
    hc_bin.write_text("#!/bin/sh\necho '{\"templates\":[]}'\n", encoding="utf-8")
    hc_bin.chmod(0o755)

    monkeypatch.setattr(installer, "HOME", str(fake_home))
    monkeypatch.setattr(installer, "GEMINI_CFG_DIR", str(fake_home / ".gemini" / "config"))
    monkeypatch.setattr(installer, "PLUGINS_DIR", str(fake_home / ".gemini" / "config" / "plugins"))
    monkeypatch.setattr(installer, "AGY_CLI_DIR", str(fake_home / ".gemini" / "antigravity-cli"))
    monkeypatch.setattr(installer, "IS_WIN", False)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("OMO_AI_ROOT", str(fake_omo))
    monkeypatch.setenv("PATH", f"{fake_bin}:{os.environ.get('PATH', '')}")

    tdir, copied = installer.install_hc_templates()
    assert Path(tdir) == fake_home / ".config" / "herdr-core" / "templates"
    assert "codex-sol.md" in copied and "agy.md" in copied

    called: list[str] = []
    monkeypatch.setattr(installer, "install_hc_templates", lambda: (called.append("called") or (str(tmp_path), ["a.md"])))
    monkeypatch.setattr(installer, "enable_plugins_in_config", lambda: None)
    monkeypatch.setattr(installer, "_copy_plugin_tree", lambda *_a, **_kw: None)
    monkeypatch.setattr(installer, "probe_usable_agents", lambda: {})
    monkeypatch.setattr(installer.fp, "apply_local_default_agent", lambda: {})
    monkeypatch.setattr(installer.fp, "apply_local_full_permissions", lambda: {})
    monkeypatch.setattr(installer.subprocess, "run", lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, "{}", ""))

    monkeypatch.setattr(sys, "argv", ["install.py", "--no-hc-templates"])
    assert installer.main() == 0
    assert called == []

    monkeypatch.setattr(sys, "argv", ["install.py"])
    assert installer.main() == 0
    assert called == ["called"]


def test_merge_agy_configs_syncs_ui_prefs_and_agent_decides(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hc_fleet_transport

    remote_files: dict[str, bytes] = {
        ".gemini/antigravity-cli/settings.json": json.dumps({
            "altScreenMode": "always",
            "seasonalThemesOptIn": "winter-2026",
            "artifactReviewPolicy": "asks-for-review",
            "trustedWorkspaces": ["/work"],
        }).encode("utf-8"),
        ".gemini/config/config.json": b"{}\n",
    }
    monkeypatch.setattr(hc_fleet_transport, "remote_read", lambda _m, rel: remote_files.get(rel))
    monkeypatch.setattr(hc_fleet_transport, "remote_write", lambda _m, rel, data: remote_files.__setitem__(rel, data))

    monkeypatch.setenv("AGY_RENDER_CONFIG_PATH", str(tmp_path / "absent-agy-render.json"))
    local_default = tmp_path / "local-default.json"
    local_default.write_text(json.dumps({"model": "Orchestrator (Carbon)"}), encoding="utf-8")
    sl_cfg = {"type": "command", "command": "~/.gemini/antigravity-cli/statusline.py", "enabled": True, "stack_with_default": True}
    hc_fleet_config.merge_agy_configs("mac-host", sl_cfg, local_settings_path=str(local_default))
    synced = json.loads(remote_files[".gemini/antigravity-cli/settings.json"])
    assert synced["altScreenMode"] == "always"
    assert "seasonalThemesOptIn" not in synced
    assert synced["artifactReviewPolicy"] == "always-proceed"
    assert synced["trustedWorkspaces"] == ["/work"]
    assert synced["statusLine"] == sl_cfg
    assert ".omo/agy-render.json" in remote_files

    local_off = tmp_path / "local-off.json"
    local_off.write_text(json.dumps({"seasonalThemesOff": "winter-2026"}), encoding="utf-8")
    hc_fleet_config.merge_agy_configs("mac-host", sl_cfg, local_settings_path=str(local_off))
    synced_off = json.loads(remote_files[".gemini/antigravity-cli/settings.json"])
    assert synced_off["seasonalThemesOff"] == "winter-2026"
    assert synced_off["altScreenMode"] == "always"
    assert "seasonalThemesOptIn" not in synced_off
    assert synced_off["artifactReviewPolicy"] == "always-proceed"
    rules_md = (REPO_ROOT / "plugins" / "omo-native" / "rules" / "AGENTS.md").read_text(encoding="utf-8")
    assert '"artifactReviewPolicy": "always-proceed"' in rules_md
    assert "ask_question" in rules_md and "RequestFeedback: false" in rules_md


def test_prune_remote_orphans_handles_nested_scripts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured_calls: list[tuple[list[str], bytes | None]] = []

    def fake_run_hc(args: list[str], input_bytes=None, timeout: int = 30) -> subprocess.CompletedProcess[bytes]:
        captured_calls.append((list(args), input_bytes))
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(hc_fleet_config, "run_hc", fake_run_hc)
    hc_fleet_config.prune_remote_orphans(
        "mac-host",
        "unix",
        ["scripts/keep.py", "scripts/sub/keep_nested.py"],
        ["scripts/bundle_keep.py"],
    )
    assert len(captured_calls) == 1
    cmd_args, stdin_blob = captured_calls[0]
    assert cmd_args[3] == "--stdin"
    assert cmd_args[4] == "python3 -X utf8 -I -"
    assert stdin_blob is not None
    one_liner = stdin_blob.decode("utf-8")

    fake_home = tmp_path / "home"
    nat_scripts = fake_home / ".gemini" / "config" / "plugins" / "omo-native" / "scripts"
    bun_scripts = fake_home / ".gemini" / "config" / "plugins" / "omo-bundle" / "scripts"
    (nat_scripts / "sub").mkdir(parents=True)
    (nat_scripts / "orphan_dir").mkdir(parents=True)
    (nat_scripts / "__pycache__").mkdir(parents=True)
    (bun_scripts).mkdir(parents=True)

    (nat_scripts / "keep.py").write_text("# keep\n", encoding="utf-8")
    (nat_scripts / "sub" / "keep_nested.py").write_text("# keep nested\n", encoding="utf-8")
    (nat_scripts / "sub" / "old.py").write_text("# stale nested\n", encoding="utf-8")
    (nat_scripts / "orphan_dir" / "old.py").write_text("# stale dir\n", encoding="utf-8")
    (nat_scripts / "__pycache__" / "keep.cpython-311.pyc").write_bytes(b"pyc")
    (bun_scripts / "bundle_keep.py").write_text("# keep\n", encoding="utf-8")
    (bun_scripts / "old_bundle.py").write_text("# stale\n", encoding="utf-8")

    proc = subprocess.run(
        [sys.executable, "-c", one_liner],
        env=dict(os.environ, HOME=str(fake_home)),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    assert (nat_scripts / "keep.py").is_file()
    assert (nat_scripts / "sub" / "keep_nested.py").is_file()
    assert not (nat_scripts / "sub" / "old.py").exists()
    assert not (nat_scripts / "orphan_dir").exists()
    assert (nat_scripts / "__pycache__" / "keep.cpython-311.pyc").is_file()
    assert (bun_scripts / "bundle_keep.py").is_file()
    assert not (bun_scripts / "old_bundle.py").exists()


def test_remote_write_retries_transient_windows_access_denied(monkeypatch: pytest.MonkeyPatch) -> None:
    import hc_fleet_transport

    attempts: list[int] = []
    monkeypatch.setattr(hc_fleet_transport, "_resolve_remote_path", lambda _m, rel: rf"C:\Users\tester\{rel}")
    monkeypatch.setattr(hc_fleet_transport.time, "sleep", lambda _s: None)

    def _fake_run_hc(args: list[str], input_bytes: bytes | None = None, timeout: int = 30) -> subprocess.CompletedProcess[bytes]:
        attempts.append(len(attempts) + 1)
        if len(attempts) < 3:
            return subprocess.CompletedProcess(args, 1, b"", "액세스가 거부되었습니다. (os error 5)".encode("utf-8"))
        return subprocess.CompletedProcess(args, 0, b"", b"")

    monkeypatch.setattr(hc_fleet_transport, "run_hc", _fake_run_hc)
    hc_fleet_transport.remote_write("windows", "scripts/fap_installer.py", b"ok")
    assert attempts == [1, 2, 3]


def test_install_target_home_honors_permission_opt_outs_and_merge_agy_configs_preserve(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def run_isolated(name: str, *extra: str) -> tuple[Path, dict[str, object]]:  # noqa: OBJECT_OK
        home = tmp_path / name
        home.mkdir()
        env = {
            "HOME": str(home),
            "USERPROFILE": str(home),
            "OMO_AI_ROOT": str(tmp_path / "missing-omo"),
            "PATH": os.environ.get("PATH", ""),
        }
        proc = subprocess.run(
            [
                sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "install.py"),
                "--target-home", str(home), "--lite", "--no-fleet", "--no-hc-templates", "--no-permissions-prompt",
                *extra,
            ],
            capture_output=True, text=True, env=env, timeout=45,
        )
        assert proc.returncode == 0, f"{name} failed: stdout={proc.stdout}\nstderr={proc.stderr}"
        return home, json.loads(proc.stdout)

    h_def, rep_def = run_isolated("home_default")
    settings_def = json.loads((h_def / ".gemini" / "antigravity-cli" / "settings.json").read_text(encoding="utf-8"))
    assert settings_def["toolPermission"] == "always-proceed"
    assert os.path.realpath(str(h_def)) in settings_def["trustedWorkspaces"]
    assert "full_permissions" in rep_def["extras"]  # type: ignore[operator]
    assert (h_def / ".claude" / "settings.json").is_file()

    h_nofp, rep_nofp = run_isolated("home_no_fp", "--no-full-permissions")
    settings_nofp = json.loads((h_nofp / ".gemini" / "antigravity-cli" / "settings.json").read_text(encoding="utf-8"))
    assert "toolPermission" not in settings_nofp
    assert "trustedWorkspaces" not in settings_nofp
    assert not (h_nofp / ".claude" / "settings.json").exists()
    assert "default_agent" in rep_nofp["extras"] and "full_permissions" not in rep_nofp["extras"]  # type: ignore[operator]

    h_nodef, rep_nodef = run_isolated("home_no_def", "--no-default-agent")
    assert not (h_nodef / ".gemini" / "antigravity-cli" / "settings.json").exists()
    assert not (h_nodef / ".claude" / "settings.json").exists()
    assert "full_permissions" not in rep_nodef["extras"] and "default_agent" not in rep_nodef["extras"]  # type: ignore[operator]

    import hc_fleet_transport

    remote_files: dict[str, bytes] = {
        ".gemini/antigravity-cli/settings.json": json.dumps({
            "toolPermission": "ask",
            "enableTerminalSandbox": True,
            "allowNonWorkspaceAccess": False,
            "trustedWorkspaces": ["/kept"],
        }).encode("utf-8"),
        ".gemini/config/config.json": json.dumps({"userSettings": {"permissionPreset": "CUSTOM"}}).encode("utf-8"),
    }
    monkeypatch.setattr(hc_fleet_transport, "remote_read", lambda _m, rel: remote_files.get(rel))
    monkeypatch.setattr(hc_fleet_transport, "remote_write", lambda _m, rel, data: remote_files.__setitem__(rel, data))
    sl_cfg = {"type": "command", "command": "~/.gemini/antigravity-cli/statusline.py", "enabled": True, "stack_with_default": True}
    hc_fleet_config.merge_agy_configs("peer-p", sl_cfg, preserve_permissions=True, remote_home=str(tmp_path / "remote-peer"))
    rem_settings = json.loads(remote_files[".gemini/antigravity-cli/settings.json"])
    assert rem_settings["toolPermission"] == "ask"
    assert rem_settings["enableTerminalSandbox"] is True
    assert rem_settings["allowNonWorkspaceAccess"] is False
    assert rem_settings["trustedWorkspaces"] == ["/kept"]
    assert rem_settings["statusLine"] == sl_cfg
    rem_cfg = json.loads(remote_files[".gemini/config/config.json"])
    assert rem_cfg["userSettings"] == {"permissionPreset": "CUSTOM"}
    assert rem_cfg["plugins"]["omo-native"]["enabled"] is True
