#!/usr/bin/env python3
"""Explicit 4-subsystem Thin Native Fabric registry & 12-MCP hygiene auditor."""
from __future__ import annotations

import json
import os
from typing import Dict, Final, List, Tuple

SUBSYSTEM_OWNERS: Final[Dict[str, Tuple[str, ...]]] = {
    "hooks": (
        "claim_cmd_classify.py", "claim_receipt.py", "dag_swarm_observer.py", "dori_handshake.py", "hook_post_tool.py",
        "hook_pre_invoke.py", "hook_pre_tool.py", "hook_session_start.py", "hook_state.py",
        "hook_stop.py", "init_deep_advisor.py", "init_deep_drift.py", "native_substrate.py",
        "omo_comment_checker.py", "omo_config.py", "omo_config_audit.py", "omo_resume_render.py",
        "omo_state_resume.py", "omo_workspace_scan.py", "prompt_router.py", "prompt_router_data.py",
        "shell_parse.py", "shell_safety.py", "skill_resolver.py", "stale_restart_guard.py", "stop_drivers.py", "subagent_model_guard.py",
        "surface_guards.py", "todo_resume.py", "transcript_scan.py",
    ),
    "compile": (
        "agent_frontmatter.py", "link_omo_skills.py", "omo_agent_specs.py", "omo_agents_sync.py",
        "omo_catalog_data.py", "omo_harness_catalog.py", "omo_js_extract.py", "omo_memory_admin.py",
        "omo_memory_bridge.py", "omo_memory_core.py", "omo_memory_doctor.py", "omo_memory_git.py",
        "omo_memory_mcp.py", "omo_memory_mcp_schema.py", "omo_memory_memfs.py", "omo_memory_mutations.py",
        "omo_memory_notes.py", "omo_memory_ops.py", "omo_memory_projection.py", "omo_memory_recall.py",
        "omo_memory_runner.py", "omo_memory_win.py", "omo_paths.py", "omo_skills_installer.py",
        "skill_compiler.py",
    ),
    "fabric": (
        "agent_cache.py", "agent_routing.py", "agent_routing_data.py", "agy_omo_config.py",
        "agy_omo_config_defaults.py", "agy_print_runner.py", "ast_grep_mcp.py", "bsk_mcp.py", "bundle_mcp_stdio.py",
        "child_fabric.py", "computer_use_mcp.py", "dag_orchestration.py", "dag_run.py", "dag_store.py",
        "external_agents.py", "external_agents_mcp.py", "external_agents_mcp_tools.py",
        "fap_installer.py", "fap_mcp.py", "harness_probe.py", "harness_registry.py", "hc_lane_runner.py",
        "hc_lanes.py", "headless_cli_runner.py", "lsp_mcp.py", "mcp_jsonrpc_server.py", "mcp_stdio_proxy.py",
        "omo_effective_models.py", "omo_hybrid_policy.py", "omo_ledger.py", "omo_model_policy.py", "omo_child_guard.py",
        "omo_session_sync.py", "quota_allocator.py", "relay_core.py", "relay_mcp.py",
        "relay_mcp_tools.py", "relay_threads.py", "sessions_mcp.py", "ulw_loop.py",
        "ulw_loop_ops.py", "ulw_loop_store.py",
    ),
    "ops": (
        "agy_omo.py", "agy_omo_shortcuts.py", "cli_log_scanner.py", "deploy_hc_fleet.py", "doctor.py",
        "engine_installer.py", "evidence_retention.py", "fabric_subsystems.py", "fleet_log_collector.py",
        "full_permissions.py", "gui_bridge.py", "gui_handoff.py", "gui_hub_ctl.py", "gui_hub_proc.py",
        "hc_fleet_config.py", "hc_fleet_transport.py",
        "hot_reload_lanes.py", "install_backup.py", "install_conflicts.py", "install_profile.py", "install_tree.py",
        "issue_report_fmt.py", "issue_reporter.py",
        "log_redactor.py", "log_redactor_core.py", "log_redactor_shell.py", "maintainer_dispatch.py", "native_core_bin.py", "omo_sync.py", "omo_sync_audit.py", "orchestrator_ctl.py",
        "palace_diff_render.py", "plugin_error_log.py", "plugin_self_update.py", "proc_liveness.py", "sl_instant.py",
        "tool_updates.py", "tool_updates_fleet.py", "visualize_lint.py", "visualize_mcp.py",
    ),
}


def _default_plugin_roots() -> Tuple[str, str]:
    native_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    plugins_dir = os.path.dirname(native_root)
    return native_root, os.path.join(plugins_dir, "omo-bundle")


def _list_py(directory: str) -> List[str]:
    if not os.path.isdir(directory):
        return []
    return sorted(fn for fn in os.listdir(directory) if fn.endswith(".py") and os.path.isfile(os.path.join(directory, fn)))


def audit_subsystems(
    native_scripts_dir: str | None = None,
    bundle_scripts_dir: str | None = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Verify every script in `omo-native` and `omo-bundle` belongs to exactly one subsystem."""
    nat_root, bun_root = _default_plugin_roots()
    n_dir = native_scripts_dir or os.path.join(nat_root, "scripts")
    b_dir = bundle_scripts_dir or os.path.join(bun_root, "scripts")
    present = set(_list_py(n_dir)) | set(_list_py(b_dir))
    mapped_all: Dict[str, List[str]] = {}
    for sub, names in SUBSYSTEM_OWNERS.items():
        for name in names:
            mapped_all.setdefault(name, []).append(sub)
    duplicates = sorted(name for name, subs in mapped_all.items() if len(subs) > 1)
    unclassified = sorted(present - set(mapped_all))
    missing = sorted(set(mapped_all) - present)

    np_path, bp_path = os.path.join(n_dir, "omo_paths.py"), os.path.join(b_dir, "omo_paths.py")
    omo_paths_identical = False
    if os.path.isfile(np_path) and os.path.isfile(bp_path):
        with open(np_path, "rb") as nf, open(bp_path, "rb") as bf:
            omo_paths_identical = nf.read() == bf.read()
    return {
        "ok": not unclassified and not missing and not duplicates and omo_paths_identical,
        "counts": {sub: len(names) for sub, names in SUBSYSTEM_OWNERS.items()},
        "present_count": len(present),
        "unclassified_scripts": unclassified,
        "missing_mapped_scripts": missing,
        "duplicate_mappings": duplicates,
        "omo_paths_byte_identical": omo_paths_identical,
    }


def _audit_single_mcp(plugin_name: str, root: str) -> Tuple[List[Dict[str, object]], List[str]]:  # noqa: OBJECT_OK
    cfg_path = os.path.join(root, "mcp_config.json")
    issues: List[str] = []
    entries: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    if not os.path.isfile(cfg_path):
        return entries, [f"{plugin_name}: missing mcp_config.json"]
    try:
        with open(cfg_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return entries, [f"{plugin_name}: invalid mcp_config.json ({exc})"]
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return entries, [f"{plugin_name}: missing mcpServers object"]
    for name, spec in sorted(servers.items()):
        if not isinstance(spec, dict):
            issues.append(f"{plugin_name}.{name}: non-object server spec")
            continue
        if "url" in spec:
            url = str(spec.get("url") or "")
            ok = url.startswith("https://")
            if not ok:
                issues.append(f"{plugin_name}.{name}: remote URL must use https://")
            entries.append({"plugin": plugin_name, "name": name, "transport": "remote-https", "ok": ok})
            continue
        cmd = str(spec.get("command") or "")
        args = spec.get("args") if isinstance(spec.get("args"), list) else []
        arg_strs = [str(a) for a in args]
        isolated = cmd in ("python3", "python") and "-X" in arg_strs and "utf8" in arg_strs and "-I" in arg_strs
        script_arg = next((a for a in arg_strs if a.endswith(".py")), "")
        resolved = script_arg.replace("${PLUGIN_ROOT}", root)
        exists = bool(resolved and os.path.isfile(resolved))
        if not isolated:
            issues.append(f"{plugin_name}.{name}: must run python3/python -X utf8 -I")
        if not exists:
            issues.append(f"{plugin_name}.{name}: missing script {script_arg}")
        entries.append({"plugin": plugin_name, "name": name, "transport": "stdio", "isolated": isolated, "scriptExists": exists, "ok": isolated and exists})
    return entries, issues


def audit_mcp_configs(
    native_root: str | None = None,
    bundle_root: str | None = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Audit all MCP server definitions across `omo-native` and `omo-bundle`."""
    d_nat, d_bun = _default_plugin_roots()
    n_entries, n_issues = _audit_single_mcp("omo-native", native_root or d_nat)
    b_entries, b_issues = _audit_single_mcp("omo-bundle", bundle_root or d_bun)
    servers = n_entries + b_entries
    issues = n_issues + b_issues
    return {"ok": not issues and len(servers) == 12, "count": len(servers), "servers": servers, "issues": issues}
