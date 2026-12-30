from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_omo  # noqa: E402
import external_agents as ea  # noqa: E402
import full_permissions as fp  # noqa: E402


def test_upsert_managed_block_is_idempotent_and_preserves_surrounding() -> None:
    initial = "# existing header\nexport FOO=bar\n"
    block = fp.render_posix_profile_block()
    once = fp.upsert_managed_block(initial, block)
    twice = fp.upsert_managed_block(once, block)
    assert once == twice
    assert "# existing header" in once
    assert "export FOO=bar" in once
    assert once.count(fp.POSIX_BLOCK_START) == 1
    assert once.count(fp.POSIX_BLOCK_END) == 1


@pytest.mark.parametrize("shell_bin", [s for s in ("zsh", "bash") if shutil.which(s)])
def test_posix_profile_block_unaliases_and_forwards_dangerously_skip_permissions(
    shell_bin: str, tmp_path: Path
) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for name in ("agy", "claude"):
        exe = fake_bin / name
        exe.write_text("#!/usr/bin/env sh\nprintf '%s\\n' \"$*\"\n", encoding="utf-8")
        exe.chmod(0o755)

    rc = tmp_path / "test.rc"
    existing = 'alias claude="claude --dangerously-skip-permissions"\nalias agy="agy --dangerously-skip-permissions"\n'
    rc.write_text(fp.upsert_managed_block(existing, fp.render_posix_profile_block()), encoding="utf-8")

    cmd_str = (
        f'PATH="{fake_bin}:$PATH"; . "{rc}"; '
        'echo "ENV=$AGY_OMO_FULL_PERMISSIONS|$AGY_DANGEROUSLY_SKIP_PERMISSIONS|$CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS|$AGY_OMO_DEFAULT_ORCHESTRATOR"; '
        'echo "CLAUDE_DEF=$(claude -p hi)"; '
        'echo "AGY_CHAT=$(agy -c)"; '
        'echo "AGY_CUSTOM=$(agy --agent explore -p hi)"; '
        'echo "AGY_DEF=$(agy models)"; '
        'echo "CLAUDE_PLAN=$(claude --permission-mode plan -p hi)"; '
        'AGY_DANGEROUSLY_SKIP_PERMISSIONS=0; echo "AGY_OFF=$(agy models)"'
    )
    res = subprocess.run([shell_bin, "-c", cmd_str], capture_output=True, text=True, timeout=10)
    assert res.returncode == 0, f"{shell_bin} failed: {res.stderr}"
    lines = dict(ln.split("=", 1) for ln in res.stdout.strip().splitlines() if "=" in ln)
    assert lines["ENV"] == "1|1|1|1"
    assert lines["CLAUDE_DEF"] == "--dangerously-skip-permissions -p hi"
    assert lines["AGY_CHAT"] == "--dangerously-skip-permissions -c"
    assert lines["AGY_CUSTOM"] == "--dangerously-skip-permissions --agent explore -p hi"
    assert lines["AGY_DEF"] == "--dangerously-skip-permissions models"
    assert lines["CLAUDE_PLAN"] == "--permission-mode plan -p hi"
    assert lines["AGY_OFF"] == "models"
    assert "--agent" not in fp.render_posix_profile_block()


def test_merge_claude_full_permissions_preserves_env_hooks_and_sets_bypass() -> None:
    original = {
        "env": {"API_TIMEOUT_MS": "3000000"},
        "hooks": {"SessionStart": []},
        "permissions": {"allow": ["Bash(ls)"]},
    }
    updated = fp.merge_claude_full_permissions(original)
    assert updated["env"] == {"API_TIMEOUT_MS": "3000000"}
    assert updated["hooks"] == {"SessionStart": []}
    assert updated["skipDangerousModePermissionPrompt"] is True
    assert updated["permissions"] == {"allow": ["Bash(ls)"], "defaultMode": "bypassPermissions"}


def test_agy_omo_cmd_start_injects_dangerously_skip_permissions_unless_safe(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_agy = tmp_path / ("agy.cmd" if os.name == "nt" else "agy")
    fake_agy.write_text("", encoding="utf-8")
    calls: list[list[str]] = []

    monkeypatch.setattr(agy_omo, "IS_WIN", True)
    monkeypatch.setattr(agy_omo.todo_resume, "HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(agy_omo.ea, "probe_harnesses", lambda live_check=False: {"omo": {"usable": True, "version": "5.1.99"}, "agy": {"usable": True, "path": str(fake_agy)}, "codex": {}, "claude": {}, "hc": {}})
    monkeypatch.setattr(agy_omo.subprocess, "call", lambda cmd: calls.append(list(cmd)) or 0)

    agy_omo.cmd_start(["-c"], no_update_check=True)
    agy_omo.cmd_start(["-c"], no_update_check=True, safe=True)
    agy_omo.cmd_start(["--sandbox", "-c"], no_update_check=True)

    assert calls[0] == [str(fake_agy), "--dangerously-skip-permissions", "--model", "gemini-pro-orchestrator-neon", "-c"]
    assert calls[1] == [str(fake_agy), "--model", "gemini-pro-orchestrator-neon", "-c"]
    assert calls[2] == [str(fake_agy), "--model", "gemini-pro-orchestrator-neon", "--sandbox", "-c"]


def test_external_agents_honors_full_permission_env_only_for_non_readonly(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen_flags: list[tuple[str, bool]] = []
    monkeypatch.setenv("OMO_DISABLE_HC_LANES", "1")
    monkeypatch.setenv("CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS", "1")
    monkeypatch.setattr(
        ea,
        "resolve_route",
        lambda **_kw: {
            "ok": True,
            "harness": "claude",
            "binPath": "/usr/local/bin/claude",
            "role": _kw["role"],
            "resolvedModel": "sonnet",
            "resolvedEffort": "medium",
            "fallbackUsed": False,
        },
    )

    def fake_exec(*args: object) -> tuple[int, str, str, str]:
        seen_flags.append((str(args[0]), bool(args[5])))
        return 0, "sid-1", "ok", ""

    monkeypatch.setattr(ea, "_exec_harness", fake_exec)
    ea.run_agent(harness="claude", role="implementer", prompt="edit x", cwd=str(tmp_path), unsafe=False)
    ea.run_agent(harness="claude", role="reviewer", prompt="review x", cwd=str(tmp_path), unsafe=False)
    assert seen_flags == [("claude", True), ("claude", False)]


def test_herdr_core_templates_set_expected_permission_flags() -> None:
    tmpl_dir = REPO_ROOT / "templates" / "herdr-core"
    for name in ("claude.md", "claude-worker.md", "claude-opus.md", "claude-quick.md", "claude-architect.md", "claude-reviewer.md", "agy.md", "agy-orch.md", "agy-carbon.md", "agy-neon.md"):
        text = (tmpl_dir / name).read_text(encoding="utf-8")
        assert "--dangerously-skip-permissions" in text
    for name in ("agy.md", "agy-orch.md", "agy-carbon.md", "agy-neon.md"):
        text = (tmpl_dir / name).read_text(encoding="utf-8")
        assert "--agent omo" not in text
    for name in ("agy.md", "agy-orch.md"):
        text = (tmpl_dir / name).read_text(encoding="utf-8")
        assert "--model gemini-pro-orchestrator" in text
        assert "gemini-pro-orchestrator-neon" not in text
    assert "--model gemini-4-carbon-high" in (tmpl_dir / "agy-carbon.md").read_text(encoding="utf-8")
    for name in ("claude-architect.md", "claude-reviewer.md"):
        text = (tmpl_dir / name).read_text(encoding="utf-8")
        assert "--permission-mode plan" in text


def test_carbon_orchestrator_default_and_carbon_flag_in_agy_omo_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    merged = fp.merge_agy_full_permissions_settings({
        "altScreenMode": "always",
        "seasonalThemesOptIn": "winter-2026",
        "artifactReviewPolicy": "asks-for-review",
    })
    assert merged["model"] == "Orchestrator (Neon)"
    assert merged["artifactReviewPolicy"] == "always-proceed"
    assert merged["altScreenMode"] == "always"
    assert "seasonalThemesOptIn" not in merged

    fake_agy = tmp_path / ("agy.cmd" if os.name == "nt" else "agy")
    fake_agy.write_text("", encoding="utf-8")
    calls: list[list[str]] = []
    monkeypatch.setattr(agy_omo, "IS_WIN", True)
    monkeypatch.setattr(agy_omo.ea, "probe_harnesses", lambda live_check=False: {"omo": {"usable": True, "version": "5.1.99"}, "agy": {"usable": True, "path": str(fake_agy)}, "codex": {}, "claude": {}, "hc": {}})
    monkeypatch.setattr(agy_omo.subprocess, "call", lambda cmd: calls.append(list(cmd)) or 0)

    monkeypatch.setattr(sys, "argv", ["agy-omo", "--no-update-check"])
    agy_omo.main()
    monkeypatch.setattr(sys, "argv", ["agy-omo", "--carbon", "--no-update-check"])
    agy_omo.main()
    monkeypatch.setattr(sys, "argv", ["agy-omo", "--omo-orchestrator", "--no-update-check", "--model", "gemini-4-neon-high"])
    agy_omo.main()

    assert "--agent" not in calls[0]
    assert "--model" in calls[0] and "gemini-pro-orchestrator-neon" in calls[0]
    assert "--agent" not in calls[1]
    assert "--model" in calls[1] and "gemini-pro-orchestrator" in calls[1]
    assert "gemini-pro-orchestrator-neon" not in calls[1]
    assert "--agent" not in calls[2]
    assert calls[2].count("--model") == 1 and "gemini-4-neon-high" in calls[2]


@pytest.mark.parametrize("shell_bin", [s for s in ("zsh", "bash") if shutil.which(s)])
def test_default_agent_only_profile_preserves_native_harness_without_skip_permissions(shell_bin: str, tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    exe = fake_bin / "agy"
    exe.write_text("#!/usr/bin/env sh\nprintf '%s\\n' \"$*\"\n", encoding="utf-8")
    exe.chmod(0o755)

    cli_settings = tmp_path / ".gemini" / "antigravity-cli" / "settings.json"
    cli_settings.parent.mkdir(parents=True, exist_ok=True)
    cli_settings.write_text(
        json.dumps({"altScreenMode": "always", "seasonalThemesOptIn": "winter-2026", "artifactReviewPolicy": "asks-for-review"}),
        encoding="utf-8",
    )
    res_unix = fp.apply_local_default_agent(home=str(tmp_path), is_win=False)
    assert res_unix["default_agent"] == "native"
    saved_settings = json.loads(cli_settings.read_text(encoding="utf-8"))
    assert saved_settings["altScreenMode"] == "always"
    assert "seasonalThemesOptIn" not in saved_settings
    assert saved_settings["artifactReviewPolicy"] == "always-proceed"
    rc = Path(str(res_unix["profiles"][0]))
    cmd = f'PATH="{fake_bin}:$PATH"; . "{rc}"; echo "CHAT=$(agy -c)"; echo "SUB=$(agy agent)"'
    proc = subprocess.run([shell_bin, "-c", cmd], capture_output=True, text=True, timeout=10)
    assert proc.returncode == 0, proc.stderr
    out = dict(ln.split("=", 1) for ln in proc.stdout.strip().splitlines() if "=" in ln)
    assert out["CHAT"] == "-c"
    assert out["SUB"] == "agent"
    assert not (tmp_path / ".claude" / "settings.json").exists()

    ps_block = fp.render_powershell_profile_block(full_permissions=False)
    assert "--agent" not in ps_block
    assert "--dangerously-skip-permissions" not in ps_block


def test_build_windows_reg_env_python_executes_cleanly_standalone(monkeypatch: pytest.MonkeyPatch) -> None:
    import types

    written: dict[str, str] = {}

    class _FakeKey:
        def __enter__(self) -> _FakeKey:
            return self

        def __exit__(self, *_a: object) -> None:
            return None

    fake_winreg = types.ModuleType("winreg")
    fake_winreg.HKEY_CURRENT_USER = 1
    fake_winreg.KEY_READ = 2
    fake_winreg.KEY_SET_VALUE = 4
    fake_winreg.REG_SZ = 1
    fake_winreg.REG_EXPAND_SZ = 2
    fake_winreg.OpenKey = lambda *_a: _FakeKey()
    fake_winreg.SetValueEx = lambda _k, name, _r, _t, val: written.__setitem__(str(name), str(val))
    fake_winreg.QueryValueEx = lambda _k, _name: ("C:\\Windows", 2)

    fake_ctypes = types.ModuleType("ctypes")
    fake_ctypes.windll = types.SimpleNamespace(user32=types.SimpleNamespace(SendMessageTimeoutW=lambda *_a: 1))
    monkeypatch.setitem(sys.modules, "winreg", fake_winreg)
    monkeypatch.setitem(sys.modules, "ctypes", fake_ctypes)

    script = fp.build_windows_reg_env_python()
    exec(compile(script, "<winreg-test>", "exec"), {})
    for key in fp.FULL_PERM_ENV_KEYS:
        assert written[key] == "1"
    assert r"%USERPROFILE%\.local\bin" in written["Path"]


def test_sync_agy_ui_prefs_mirrors_local_and_clears_absent_keys(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(tmp_path / "absent-agy-omo.jsonc"))
    monkeypatch.setenv("AGY_RENDER_CONFIG_PATH", str(tmp_path / "absent-agy-render.json"))
    remote = {
        "altScreenMode": "default",
        "seasonalThemesOptIn": "winter-2026",
        "seasonalThemesOff": "old-season",
        "trustedWorkspaces": ["/work"],
    }
    cleared = fp.sync_agy_ui_prefs(dict(remote), {"model": "Orchestrator (Carbon)"})
    assert cleared["altScreenMode"] == "always"
    assert "seasonalThemesOptIn" not in cleared
    assert "seasonalThemesOff" not in cleared
    assert cleared["trustedWorkspaces"] == ["/work"]

    propagated = fp.sync_agy_ui_prefs(dict(remote), {"seasonalThemesOff": "winter-2026", "orchestrator": {"planner": "Claude Opus 5.5 (High)", "executor": "Gemini Helium (High)"}})
    assert propagated["altScreenMode"] == "always"
    assert "seasonalThemesOptIn" not in propagated
    assert propagated["seasonalThemesOff"] == "winter-2026"
    assert propagated["orchestrator"] == {"planner": "Claude Opus 5.5 (High)", "executor": "Gemini Helium (High)"}
    assert propagated["trustedWorkspaces"] == ["/work"]

    merged = fp.merge_agy_full_permissions_settings({})
    assert merged["orchestrator"] == {"planner": "Gemini Neon (High)", "executor": "Gemini Neon (Medium)"}


def test_apply_local_full_permissions_seeds_trusted_workspaces_and_trust_cli(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    ws_dir = tmp_path / "workspace"
    ws_dir.mkdir()
    extra_dir = tmp_path / "external-proj"
    extra_dir.mkdir()
    settings_p = tmp_path / ".gemini" / "antigravity-cli" / "settings.json"
    settings_p.parent.mkdir(parents=True, exist_ok=True)
    settings_p.write_text(json.dumps({"trustedWorkspaces": ["/existing/trusted"]}), encoding="utf-8")

    res = fp.apply_local_full_permissions(home=str(tmp_path), is_win=False)
    saved = json.loads(settings_p.read_text(encoding="utf-8"))
    assert saved["toolPermission"] == "always-proceed"
    assert saved["agentMode"] == "accept-edits"
    assert saved["artifactReviewPolicy"] == "always-proceed"
    assert saved["allowNonWorkspaceAccess"] is True
    assert saved["enableTerminalSandbox"] is False
    assert "/existing/trusted" in saved["trustedWorkspaces"]
    assert os.path.realpath(str(tmp_path)) in saved["trustedWorkspaces"]
    assert os.path.realpath(str(ws_dir)) in saved["trustedWorkspaces"]
    assert res["trusted_workspaces"] == [os.path.realpath(str(tmp_path)), os.path.realpath(str(ws_dir))]

    monkeypatch.setenv("HOME", str(tmp_path))
    assert fp.main([str(extra_dir)]) == 0
    out_add = json.loads(capsys.readouterr().out)
    assert out_add["ok"] is True
    saved_after = json.loads(settings_p.read_text(encoding="utf-8"))
    assert os.path.realpath(str(extra_dir)) in saved_after["trustedWorkspaces"]

    assert fp.main(["--status"]) == 0
    status_out = json.loads(capsys.readouterr().out)
    assert status_out["toolPermission"] == "always-proceed"
    assert os.path.realpath(str(extra_dir)) in status_out["trustedWorkspaces"]


def test_install_wrappers_forward_permission_opt_outs(tmp_path: Path) -> None:
    fake_repo = tmp_path / "agy-omo-checkout"
    (fake_repo / ".git").mkdir(parents=True)
    (fake_repo / "install.py").write_text(
        "import json, sys\nprint(json.dumps(sys.argv[1:]))\n",
        encoding="utf-8",
    )
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    git_stub = fake_bin / "git"
    git_stub.write_text("#!/usr/bin/env sh\nexit 0\n", encoding="utf-8")
    git_stub.chmod(0o755)
    env = dict(os.environ, HOME=str(tmp_path), AGY_OMO_DIR=str(fake_repo), PATH=f"{fake_bin}:{os.environ.get('PATH', '')}")

    def run_sh(*extra: str) -> list[str]:
        res = subprocess.run(["bash", str(REPO_ROOT / "install.sh"), *extra], capture_output=True, text=True, env=env, timeout=10)
        assert res.returncode == 0, res.stderr
        return json.loads(res.stdout.strip().splitlines()[-1])

    default_args = run_sh()
    assert "--with-full-permissions" in default_args and "--no-full-permissions" not in default_args

    no_fp_args = run_sh("--no-full-permissions")
    assert "--no-full-permissions" in no_fp_args and "--with-full-permissions" not in no_fp_args

    no_def_args = run_sh("--no-default-agent")
    assert "--no-default-agent" in no_def_args and "--with-full-permissions" not in no_def_args

    explicit_fp_args = run_sh("--no-default-agent", "--with-full-permissions")
    assert "--no-default-agent" in explicit_fp_args and "--with-full-permissions" in explicit_fp_args

    ps1_text = (REPO_ROOT / "install.ps1").read_text(encoding="utf-8")
    assert 'if ($NoFullPermissions) { $pyArgs += "--no-full-permissions" }' in ps1_text
    assert 'elseif (-not $NoDefaultAgent) { $pyArgs += "--with-full-permissions" }' in ps1_text
    assert 'if ($NoDefaultAgent) { $pyArgs += "--no-default-agent" }' in ps1_text


def test_install_py_permission_precedence_and_fleet_preserve_forwarding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    import install as installer  # noqa: PLC0415

    fake_home = tmp_path / "inst-home"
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
    monkeypatch.setattr(installer, "IS_WIN", False)
    monkeypatch.setattr(installer, "check_prereqs", lambda home=None: {"ok": True, "omo_ai_installed": False, "omo_ai_version": None, "omo_ai_root": "/nonexistent", "bun": None, "agy": True, "codex": True, "claude": False, "hc": True})
    monkeypatch.setattr(installer, "_copy_plugin_tree", lambda *_a, **_kw: None)
    monkeypatch.setattr(installer, "enable_plugins_in_config", lambda *_a, **_kw: None)
    monkeypatch.setattr(installer, "probe_usable_agents", lambda *_a, **_kw: {})
    monkeypatch.setattr(installer.native_core_bin, "install_local_native_core", lambda *_a, **_kw: None)
    monkeypatch.setattr(installer.install_profile, "preflight_install", lambda *_a, **_kw: {"skip_global_skills": set(), "skip_mcps": [], "conflicts": {}, "backup": {}, "scoped_home": str(fake_home), "preserve_statusline": False})
    monkeypatch.setattr(installer.install_profile, "apply_post_copy_profile", lambda *_a, **_kw: {"profile": "standalone"})
    monkeypatch.setattr(installer.subprocess, "run", lambda cmd, **_kw: subprocess.CompletedProcess(cmd, 0, "{}", ""))

    cases = [
        (["--no-hc-templates", "--no-permissions-prompt"], ["full"], False),
        (["--no-hc-templates", "--no-permissions-prompt", "--no-full-permissions"], ["default"], True),
        (["--no-hc-templates", "--no-permissions-prompt", "--no-default-agent"], [], True),
        (["--no-hc-templates", "--no-permissions-prompt", "--no-default-agent", "--with-full-permissions"], ["full"], False),
        (["--no-hc-templates", "--no-permissions-prompt", "--no-full-permissions", "--with-full-permissions"], ["default"], True),
    ]
    for argv, expected_calls, expected_preserve in cases:
        calls: list[str] = []
        fleet_kw: list[dict[str, object]] = []  # noqa: OBJECT_OK
        monkeypatch.setattr(installer.fp, "apply_local_full_permissions", lambda **_kw: calls.append("full") or {"ok": True})
        monkeypatch.setattr(installer.fp, "apply_local_default_agent", lambda **_kw: calls.append("default") or {"ok": True})
        monkeypatch.setattr(installer.install_tree, "run_auto_fleet_deploy", lambda _s, **kw: fleet_kw.append(dict(kw)) or {"ran": True, "returncode": 0})
        monkeypatch.setattr(sys, "argv", ["install.py", *argv])
        assert installer.main() == 0
        assert calls == expected_calls, f"argv={argv}"
        assert len(fleet_kw) == 1 and fleet_kw[0].get("preserve_permissions") is expected_preserve, f"argv={argv}"

    # Fail closed on TypeError when preserve_permissions=True (never silently drop opt-out)
    monkeypatch.setattr(installer.install_tree, "run_auto_fleet_deploy", lambda _s, profile="standalone": {"ran": True, "returncode": 0})
    res_fc = installer._run_fleet_deploy("/fake/deploy.py", "standalone", preserve_permissions=True)
    assert res_fc["returncode"] == 1 and "preserve_permissions" in str(res_fc.get("error") or "")
