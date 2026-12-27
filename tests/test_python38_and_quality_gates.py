from __future__ import annotations

import ast
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


def _resolve_no_excuse_checker() -> Path | None:
    candidates = []
    env_root = os.environ.get("OMO_AI_ROOT", "").strip()
    if env_root:
        candidates.append(Path(env_root) / "plugin" / "skills" / "programming" / "scripts" / "python" / "check-no-excuse-rules.py")
    candidates.extend([
        Path.home() / ".bun" / "install" / "global" / "node_modules" / "omo-ai" / "plugin" / "skills" / "programming" / "scripts" / "python" / "check-no-excuse-rules.py",
        Path.home() / ".gemini" / "config" / "plugins" / "omo-bundle" / "skills" / "programming" / "scripts" / "python" / "check-no-excuse-rules.py",
    ])
    return next((c for c in candidates if c.is_file()), None)


NO_EXCUSE_CHECKER = _resolve_no_excuse_checker()

V240_PYTHON_FILES = (
    "plugins/omo-native/scripts/omo_catalog_data.py",
    "plugins/omo-native/scripts/omo_harness_catalog.py",
    "plugins/omo-native/scripts/omo_js_extract.py",
    "plugins/omo-native/scripts/agent_frontmatter.py",
    "plugins/omo-native/scripts/omo_agent_specs.py",
    "plugins/omo-native/scripts/omo_agents_sync.py",
    "plugins/omo-native/scripts/agent_routing_data.py",
    "plugins/omo-native/scripts/agent_routing.py",
    "plugins/omo-native/scripts/omo_hybrid_policy.py",
    "plugins/omo-native/scripts/omo_session_sync.py",
    "plugins/omo-native/scripts/omo_skills_installer.py",
    "plugins/omo-native/scripts/child_fabric.py",
    "plugins/omo-native/scripts/dori_handshake.py",
    "plugins/omo-native/scripts/fabric_subsystems.py",
    "plugins/omo-bundle/scripts/bundle_mcp_stdio.py",
    "plugins/omo-native/scripts/dag_run.py",
    "plugins/omo-native/scripts/quota_allocator.py",
    "plugins/omo-native/scripts/omo_model_policy.py",
    "plugins/omo-native/scripts/omo_effective_models.py",
    "plugins/omo-native/scripts/engine_installer.py",
    "plugins/omo-native/scripts/mcp_stdio_proxy.py",
    "plugins/omo-native/scripts/mcp_jsonrpc_server.py",
    "plugins/omo-native/scripts/computer_use_mcp.py",
    "plugins/omo-native/scripts/fap_installer.py",
    "plugins/omo-native/scripts/fap_mcp.py",
    "plugins/omo-native/scripts/omo_sync_audit.py",
    "plugins/omo-native/scripts/omo_sync.py",
    "plugins/omo-native/scripts/plugin_self_update.py",
    "plugins/omo-native/scripts/tool_updates.py",
    "plugins/omo-native/scripts/tool_updates_fleet.py",
    "plugins/omo-native/scripts/hook_state.py",
    "plugins/omo-native/scripts/omo_workspace_scan.py",
    "plugins/omo-native/scripts/transcript_scan.py",
    "plugins/omo-native/scripts/shell_parse.py",
    "plugins/omo-native/scripts/shell_safety.py",
    "plugins/omo-native/scripts/surface_guards.py",
    "plugins/omo-native/scripts/hook_pre_tool.py",
    "plugins/omo-native/scripts/hook_post_tool.py",
    "plugins/omo-native/scripts/claim_cmd_classify.py",
    "plugins/omo-native/scripts/claim_receipt.py",
    "plugins/omo-native/scripts/hook_stop.py",
    "plugins/omo-native/scripts/stop_drivers.py",
    "plugins/omo-native/scripts/todo_resume.py",
    "plugins/omo-native/scripts/init_deep_advisor.py",
    "plugins/omo-native/scripts/init_deep_drift.py",
    "plugins/omo-native/scripts/omo_comment_checker.py",
    "plugins/omo-native/scripts/omo_config_audit.py",
    "plugins/omo-native/scripts/native_substrate.py",
    "plugins/omo-native/scripts/hook_session_start.py",
    "plugins/omo-native/scripts/prompt_router_data.py",
    "plugins/omo-native/scripts/prompt_router.py",
    "plugins/omo-native/scripts/skill_resolver.py",
    "plugins/omo-native/scripts/hook_pre_invoke.py",
    "plugins/omo-native/scripts/omo_config.py",
    "plugins/omo-native/scripts/omo_memory_bridge.py",
    "plugins/omo-native/scripts/omo_resume_render.py",
    "plugins/omo-native/scripts/omo_state_resume.py",
    "plugins/omo-native/scripts/visualize_lint.py",
    "plugins/omo-native/scripts/visualize_mcp.py",
    "plugins/omo-native/scripts/palace_diff_render.py",
    "plugins/omo-native/scripts/hot_reload_lanes.py",
    "plugins/omo-native/scripts/doctor.py",
    "plugins/omo-native/scripts/hc_fleet_config.py",
    "plugins/omo-native/scripts/hc_fleet_transport.py",
    "plugins/omo-native/scripts/deploy_hc_fleet.py",
    "plugins/omo-native/scripts/issue_report_fmt.py",
    "plugins/omo-native/scripts/issue_reporter.py",
    "plugins/omo-native/scripts/maintainer_dispatch.py",
    "plugins/omo-native/scripts/log_redactor_core.py",
    "plugins/omo-native/scripts/log_redactor_shell.py",
    "plugins/omo-native/scripts/log_redactor.py",
    "plugins/omo-native/scripts/plugin_error_log.py",
    "plugins/omo-native/scripts/cli_log_scanner.py",
    "plugins/omo-native/scripts/fleet_log_collector.py",
    "plugins/omo-native/scripts/install_tree.py",
    "plugins/omo-native/scripts/native_core_bin.py",
    "plugins/omo-native/scripts/full_permissions.py",
    "plugins/omo-native/scripts/gui_bridge.py",
    "plugins/omo-native/scripts/gui_handoff.py",
    "plugins/omo-native/scripts/gui_hub_ctl.py",
    "plugins/omo-native/scripts/gui_hub_proc.py",
    "plugins/omo-native/scripts/agy_omo.py",
    "plugins/omo-native/scripts/agy_omo_shortcuts.py",
    "plugins/omo-native/scripts/external_agents.py",
    "plugins/omo-native/scripts/external_agents_mcp_tools.py",
    "plugins/omo-native/scripts/external_agents_mcp.py",
    "plugins/omo-native/scripts/hc_lane_runner.py",
    "plugins/omo-native/scripts/hc_lanes.py",
    "plugins/omo-native/scripts/omo_memory_runner.py",
    "statusline/statusline.py",
    "statusline/log_redactor_core.py",
    "statusline/log_redactor_shell.py",
    "statusline/statusline_log_redactor.py",
    "statusline/statusline_error_log.py",
    "statusline/statusline_hc_format.py",
    "statusline/statusline_hc_lanes.py",
    "statusline/statusline_omo.py",
    "statusline/statusline_agents.py",
    "statusline/statusline_prefs.py",
    "statusline/statusline_native_dedupe.py",
    "statusline/statusline_ctl.py",
    "statusline/statusline_quota_cache.py",
    "statusline/statusline_quota_probes.py",
    "statusline/statusline_other_agents.py",
    "statusline/claude_statusline_bridge.py",
    "install.py",
    "plugins/omo-native/skills/get-unpublished-changes/scripts/unpublished_changes.py",
    "plugins/omo-bundle/scripts/omo_memory_ops.py",
    "plugins/omo-bundle/scripts/omo_memory_doctor.py",
    "plugins/omo-bundle/scripts/omo_memory_memfs.py",
    "plugins/omo-bundle/scripts/omo_memory_admin.py",
    "plugins/omo-bundle/scripts/omo_memory_recall.py",
    "plugins/omo-bundle/scripts/omo_memory_mcp_schema.py",
    "plugins/omo-bundle/scripts/omo_memory_mcp.py",
    "plugins/omo-bundle/scripts/skill_compiler.py",
    "plugins/omo-bundle/scripts/link_omo_skills.py",
    "plugins/omo-bundle/scripts/omo_memory_win.py",
    "plugins/omo-bundle/scripts/omo_paths.py",
    "plugins/omo-native/scripts/omo_paths.py",
    "plugins/omo-native/scripts/proc_liveness.py",
    "plugins/omo-native/scripts/agy_print_runner.py",
    "plugins/omo-native/scripts/stale_restart_guard.py",
)


def _all_plugin_scripts() -> list[Path]:
    return sorted(
        list((REPO_ROOT / "plugins").rglob("*.py"))
        + [REPO_ROOT / "install.py"]
        + list((REPO_ROOT / "statusline").glob("*.py"))
    )


def test_all_plugin_python_files_parse_under_python_38_floor() -> None:
    failures: list[str] = []
    for path in _all_plugin_scripts():
        src = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(src, filename=str(path), feature_version=(3, 8))
        except SyntaxError as exc:
            failures.append(f"{path}: Py3.8 SyntaxError: {exc}")
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ("removeprefix", "removesuffix"):
                failures.append(f"{path}:{node.lineno}: str.{node.attr} requires Python 3.9+")
            if isinstance(node, ast.keyword) and node.arg == "slots":
                failures.append(f"{path}:{node.lineno}: dataclass slots=True requires Python 3.10+")
            if isinstance(node, ast.Name) and node.id == "StrEnum":
                failures.append(f"{path}:{node.lineno}: StrEnum requires Python 3.11+")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "isinstance":
                if len(node.args) >= 2 and isinstance(node.args[1], ast.BinOp) and isinstance(node.args[1].op, ast.BitOr):
                    failures.append(f"{path}:{node.lineno}: isinstance(..., A | B) fails on Python <3.10")
            if isinstance(node, ast.JoinedStr):
                for val in node.values:
                    if isinstance(val, ast.FormattedValue):
                        seg = ast.get_source_segment(src, val) or ""
                        if "\\" in seg:
                            failures.append(f"{path}:{val.lineno}: backslash in f-string expression fails on Python <3.12")
    assert failures == []


def test_v240_modules_pass_no_excuse_checker_with_zero_violations() -> None:
    if NO_EXCUSE_CHECKER is None or not NO_EXCUSE_CHECKER.is_file():
        pytest.fail("check-no-excuse-rules.py could not be located in OMO_AI_ROOT or installed plugin.")
    targets = [str(p) for p in _all_plugin_scripts()]
    assert targets
    proc = subprocess.run(
        [sys.executable, str(NO_EXCUSE_CHECKER), *targets],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"no-excuse violations:\n{proc.stdout}\n{proc.stderr}"


def test_repo_plugins_pass_agy_strict_validate_when_installed() -> None:
    agy_bin = shutil.which("agy")
    if not agy_bin:
        return
    for pname in ("omo-native", "omo-bundle"):
        proc = subprocess.run(
            [agy_bin, "plugin", "validate", str(REPO_ROOT / "plugins" / pname), "--strict", "--json"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert proc.returncode == 0, f"{pname} strict validate failed:\n{proc.stdout}\n{proc.stderr}"


def test_agy_print_mode_and_stale_restart_guard_invariants() -> None:
    """Prevent zombie server-restart quota storms from ever regressing."""
    scripts_dir = REPO_ROOT / "plugins" / "omo-native" / "scripts"
    allow_direct = {"agy_print_runner.py", "dag_run.py"}
    bad_raw_agy: list[str] = []
    for path in (REPO_ROOT / "plugins").rglob("*.py"):
        if path.name in allow_direct:
            continue
        src = path.read_text(encoding="utf-8")
        if "--input-format" in src and "stream-json" in src:
            tree = ast.parse(src, filename=str(path))
            uses_runner = "run_agy_print" in src
            calls_sub_run = any(
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and n.func.attr == "run"
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id == "subprocess"
                for n in ast.walk(tree)
            )
            if not uses_runner and calls_sub_run:
                bad_raw_agy.append(str(path.relative_to(REPO_ROOT)))
    assert bad_raw_agy == [], f"agy print-mode must route through agy_print_runner.run_agy_print: {bad_raw_agy}"

    ea_src = (scripts_dir / "external_agents.py").read_text(encoding="utf-8")
    assert "agy_print_runner.run_agy_print(" in ea_src
    assert '"--print-timeout"' in ea_src

    pre_src = (scripts_dir / "hook_pre_invoke.py").read_text(encoding="utf-8")
    assert "detect_stale_server_restart(" in pre_src and "is_guard_active(" in pre_src

    stop_src = (scripts_dir / "hook_stop.py").read_text(encoding="utf-8")
    assert "stale_restart_guard" in stop_src and "is_guard_active(" in stop_src

    ss_src = (scripts_dir / "hook_session_start.py").read_text(encoding="utf-8")
    assert "activate_guard(" not in ss_src, "SessionStart must never activate stale_restart_guard (protects manual agy -r resume)"
