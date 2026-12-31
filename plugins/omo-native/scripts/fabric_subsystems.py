#!/usr/bin/env python3
"""Explicit 4-subsystem Thin Native Fabric registry & profile-aware MCP auditor."""
from __future__ import annotations

import json
import os
from typing import Dict, Final, Iterable, List, Mapping, Optional, Set, Tuple

SUBSYSTEM_OWNERS: Final[Dict[str, Tuple[str, ...]]] = {
    "hooks": (
        "auto_goal_enforcer.py", "capabilities_memory_surface.py", "capability_routing.py", "claim_cmd_classify.py", "claim_receipt.py", "dag_swarm_observer.py",
        "doom_loop_guard.py", "dori_handshake.py", "hook_post_tool.py", "hook_pre_invoke.py",
        "hook_pre_tool.py", "hook_session_start.py", "hook_state.py", "hook_stop.py",
        "init_deep_advisor.py", "init_deep_drift.py", "native_substrate.py", "nested_agents_md.py",
        "omo_comment_checker.py", "omo_config.py", "omo_config_audit.py", "omo_resume_render.py",
        "omo_state_resume.py", "omo_workspace_scan.py", "post_edit_syntax.py", "prompt_router.py",
        "prompt_router_data.py", "runtime_capability_discovery.py", "shell_parse.py", "shell_safety.py", "skill_resolver.py",
        "stale_restart_guard.py", "stop_drivers.py", "subagent_model_guard.py", "surface_guards.py",
        "todo_resume.py", "transcript_scan.py",
    ),
    "compile": (
        "agent_frontmatter.py", "omo_agent_specs.py", "omo_catalog_data.py", "omo_harness_catalog.py",
        "omo_memory_admin.py", "omo_memory_bridge.py", "omo_memory_core.py", "omo_memory_doctor.py",
        "omo_memory_git.py", "omo_memory_mcp.py", "omo_memory_mcp_schema.py", "omo_memory_memfs.py",
        "omo_memory_mutations.py", "omo_memory_notes.py", "omo_memory_ops.py",
        "omo_memory_projection.py", "omo_memory_recall.py", "omo_memory_runner.py",
        "omo_memory_win.py", "omo_paths.py", "omo_skills_installer.py",
    ),
    "fabric": (
        "agent_cache.py", "agent_routing.py", "agent_routing_data.py", "agy_omo_config.py",
        "agy_omo_config_defaults.py", "agy_print_runner.py", "ast_grep_mcp.py", "ast_grep_runner.py",
        "bsk_mcp.py", "bundle_mcp_stdio.py", "child_fabric.py", "computer_use_mcp.py",
        "dag_orchestration.py", "dag_run.py", "dag_store.py", "external_agents.py",
        "external_agents_mcp.py", "external_agents_mcp_tools.py", "failure_envelope.py", "fap_installer.py", "fap_mcp.py",
        "harness_probe.py", "harness_registry.py", "hc_lane_runner.py", "hc_lanes.py", "hc_lifecycle.py",
        "headless_cli_runner.py", "lsp_mcp.py", "mcp_jsonrpc_server.py", "mcp_stdio_proxy.py",
        "omo_effective_models.py", "omo_hybrid_policy.py", "omo_ledger.py", "omo_model_policy.py",
        "omo_session_sync.py", "orchestration_focus.py", "quota_allocator.py", "relay_core.py", "relay_mcp.py",
        "relay_mcp_tools.py", "relay_threads.py", "sessions_cli.py", "sessions_mcp.py",
        "sessions_reader.py", "ulw_loop.py", "ulw_loop_ops.py", "ulw_loop_store.py",
    ),
    "ops": (
        "agy_omo.py", "agy_omo_shortcuts.py", "agy_render_policy.py", "cli_log_scanner.py", "compact_ctl.py", "context_breakdown.py", "context_efficiency.py", "deploy_hc_fleet.py", "doctor.py",
        "engine_installer.py", "evidence_retention.py", "fabric_subsystems.py", "fleet_harness_ctl.py", "fleet_log_collector.py",
        "full_permissions.py", "gh_shortcut.py", "gui_bridge.py", "gui_handoff.py", "gui_hub_ctl.py",
        "gui_hub_proc.py", "gui_sync_ops.py", "hc_fleet_config.py", "hc_fleet_transport.py", "hot_reload_lanes.py",
        "install_backup.py", "install_conflicts.py", "install_profile.py", "install_tree.py",
        "issue_report_fmt.py", "issue_reporter.py", "log_redactor.py", "log_redactor_core.py",
        "log_redactor_shell.py", "lsp_installer.py", "macos_permissions.py", "maintainer_dispatch.py", "native_core_bin.py", "native_core_hooks.py",
        "omo_installer.py", "omo_upstream_adapter.py", "orchestrator_ctl.py", "orchestrator_metrics.py", "orchestrator_telemetry.py", "palace_diff_render.py", "plugin_error_log.py",
        "plugin_self_update.py", "plugin_update_ctl.py", "proc_liveness.py", "query_shortcut.py", "sl_instant.py",
        "tool_updates.py", "tool_updates_fleet.py", "visualize_lint.py", "visualize_mcp.py", "worktree_hygiene.py",
    ),
}

BUNDLE_ONLY_SCRIPTS: Final[frozenset[str]] = frozenset({
    "ast_grep_mcp.py", "ast_grep_runner.py", "bsk_mcp.py", "bundle_mcp_stdio.py",
    "omo_memory_admin.py", "omo_memory_core.py", "omo_memory_doctor.py", "omo_memory_git.py",
    "omo_memory_mcp.py", "omo_memory_mcp_schema.py", "omo_memory_memfs.py",
    "omo_memory_mutations.py", "omo_memory_notes.py", "omo_memory_ops.py",
    "omo_memory_projection.py", "omo_memory_recall.py", "omo_memory_win.py",
})

EXPECTED_NATIVE_SOURCE_MCPS: Final[frozenset[str]] = frozenset({
    "agents", "computer", "lsp", "sessions", "relay", "visualize", "fap", "context7", "grep_app",
})
EXPECTED_BUNDLE_SOURCE_MCPS: Final[frozenset[str]] = frozenset({"bsk", "ast-grep", "omo-memory"})
EXPECTED_SOURCE_MCPS: Final[frozenset[str]] = EXPECTED_NATIVE_SOURCE_MCPS | EXPECTED_BUNDLE_SOURCE_MCPS
LITE_ALLOWED_MCPS: Final[frozenset[str]] = frozenset({"relay", "agents"})
CONDITIONAL_STANDALONE_MCPS: Final[frozenset[str]] = frozenset({"fap", "relay"})
CORE_STANDALONE_NATIVE_MCPS: Final[frozenset[str]] = EXPECTED_NATIVE_SOURCE_MCPS - CONDITIONAL_STANDALONE_MCPS
PROFILE_MANIFEST_NAME: Final[str] = ".install-profile.json"


def _default_plugin_roots() -> Tuple[str, str]:
    native_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return native_root, os.path.join(os.path.dirname(native_root), "omo-bundle")


def _list_py(directory: str) -> List[str]:
    if not os.path.isdir(directory):
        return []
    return sorted(fn for fn in os.listdir(directory) if fn.endswith(".py") and os.path.isfile(os.path.join(directory, fn)))


def _read_local_manifest(native_root: str) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    path = os.path.join(native_root, PROFILE_MANIFEST_NAME)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def audit_subsystems(
    native_scripts_dir: Optional[str] = None,
    bundle_scripts_dir: Optional[str] = None,
    profile: Optional[str] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Verify scripts belong to one subsystem; in `lite` audit only `omo-native`."""
    nat_root, bun_root = _default_plugin_roots()
    n_dir = native_scripts_dir or os.path.join(nat_root, "scripts")
    b_dir = bundle_scripts_dir or os.path.join(bun_root, "scripts")
    eff_native_root = os.path.dirname(os.path.abspath(n_dir))
    manifest = _read_local_manifest(eff_native_root)
    is_lite = (profile.strip().lower() == "lite") if isinstance(profile, str) else (
        not os.path.isdir(b_dir) and bool(manifest and manifest.get("profile") == "lite")
    )
    mapped_all: Dict[str, List[str]] = {}
    for sub, names in SUBSYSTEM_OWNERS.items():
        for name in names:
            mapped_all.setdefault(name, []).append(sub)
    duplicates = sorted(name for name, subs in mapped_all.items() if len(subs) > 1)
    expected_set: Set[str] = (set(mapped_all) - BUNDLE_ONLY_SCRIPTS) if is_lite else set(mapped_all)
    present = set(_list_py(n_dir)) if is_lite else (set(_list_py(n_dir)) | set(_list_py(b_dir)))
    unclassified = sorted(present - expected_set)
    missing = sorted(expected_set - present)

    np_path, bp_path = os.path.join(n_dir, "omo_paths.py"), os.path.join(b_dir, "omo_paths.py")
    omo_paths_identical: Optional[bool]
    if is_lite and not os.path.isfile(bp_path):
        omo_paths_identical = None
    elif os.path.isfile(np_path) and os.path.isfile(bp_path):
        with open(np_path, "rb") as nf, open(bp_path, "rb") as bf:
            omo_paths_identical = nf.read() == bf.read()
    else:
        omo_paths_identical = False
    paths_ok = (omo_paths_identical is not False) if is_lite else bool(omo_paths_identical)
    eff_prof = "lite" if is_lite else (
        profile.strip().lower() if isinstance(profile, str) else str((manifest or {}).get("profile") or "standalone")
    )
    return {
        "ok": not unclassified and not missing and not duplicates and paths_ok,
        "profile": eff_prof,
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


def audit_source_mcp_configs(
    native_root: Optional[str] = None,
    bundle_root: Optional[str] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Strictly audit all 12 source MCP server definitions across `omo-native` and `omo-bundle`."""
    d_nat, d_bun = _default_plugin_roots()
    n_entries, n_issues = _audit_single_mcp("omo-native", native_root or d_nat)
    b_entries, b_issues = _audit_single_mcp("omo-bundle", bundle_root or d_bun)
    issues = n_issues + b_issues
    n_names, b_names = {str(e["name"]) for e in n_entries}, {str(e["name"]) for e in b_entries}
    for miss in sorted(EXPECTED_NATIVE_SOURCE_MCPS - n_names):
        issues.append(f"omo-native: missing expected source MCP '{miss}'")
    for extra in sorted(n_names - EXPECTED_NATIVE_SOURCE_MCPS):
        issues.append(f"omo-native: unexpected source MCP '{extra}'")
    for miss in sorted(EXPECTED_BUNDLE_SOURCE_MCPS - b_names):
        issues.append(f"omo-bundle: missing expected source MCP '{miss}'")
    for extra in sorted(b_names - EXPECTED_BUNDLE_SOURCE_MCPS):
        issues.append(f"omo-bundle: unexpected source MCP '{extra}'")
    servers = n_entries + b_entries
    return {"ok": not issues and len(servers) == len(EXPECTED_SOURCE_MCPS), "mode": "source", "count": len(servers), "servers": servers, "issues": issues}


def audit_installed_mcp_configs(
    native_root: Optional[str] = None,
    bundle_root: Optional[str] = None,
    profile: Optional[str] = None,
    readiness: Optional[Mapping[str, bool]] = None,
    conflicts_skipped: Optional[Iterable[str]] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Audit installed MCP configs respecting `profile`, conditional servers, and conflict skips."""
    d_nat, d_bun = _default_plugin_roots()
    n_root, b_root = native_root or d_nat, bundle_root or d_bun
    manifest = _read_local_manifest(n_root)
    eff_profile = (profile.strip().lower() if isinstance(profile, str) else str((manifest or {}).get("profile") or "standalone").strip().lower())
    skip_set: Set[str] = (
        {str(s) for s in conflicts_skipped}
        if conflicts_skipped is not None
        else {str(s) for s in ((manifest or {}).get("conflicts_skipped") or ()) if isinstance(s, str)}
    )
    n_entries, issues = _audit_single_mcp("omo-native", n_root)
    n_names = {str(e["name"]) for e in n_entries}
    if eff_profile == "lite":
        for extra in sorted(n_names - LITE_ALLOWED_MCPS):
            issues.append(f"omo-native: disallowed MCP '{extra}' in lite profile")
        if readiness is not None:
            for req, ready in (("relay", readiness.get("relay", False)), ("agents", readiness.get("agents_lite_ready", readiness.get("agents", False)))):
                if ready and req not in skip_set and req not in n_names:
                    issues.append(f"omo-native: missing ready lite MCP '{req}'")
        return {"ok": not issues, "mode": "installed", "profile": "lite", "count": len(n_entries), "servers": n_entries, "issues": issues, "conflicts_skipped": sorted(skip_set)}

    b_entries, b_issues = _audit_single_mcp("omo-bundle", b_root)
    issues.extend(b_issues)
    b_names = {str(e["name"]) for e in b_entries}
    for extra in sorted(n_names - EXPECTED_NATIVE_SOURCE_MCPS):
        issues.append(f"omo-native: unexpected MCP '{extra}'")
    for extra in sorted(b_names - EXPECTED_BUNDLE_SOURCE_MCPS):
        issues.append(f"omo-bundle: unexpected MCP '{extra}'")
    for req in sorted(CORE_STANDALONE_NATIVE_MCPS - skip_set):
        if req not in n_names:
            issues.append(f"omo-native: missing core standalone MCP '{req}'")
    for req in sorted(EXPECTED_BUNDLE_SOURCE_MCPS - skip_set):
        if req not in b_names:
            issues.append(f"omo-bundle: missing core standalone MCP '{req}'")
    if readiness is not None:
        for cond in sorted(CONDITIONAL_STANDALONE_MCPS - skip_set):
            if readiness.get(cond) and cond not in n_names:
                issues.append(f"omo-native: missing ready conditional MCP '{cond}'")
    servers = n_entries + b_entries
    return {"ok": not issues, "mode": "installed", "profile": eff_profile, "count": len(servers), "servers": servers, "issues": issues, "conflicts_skipped": sorted(skip_set)}


def audit_mcp_configs(
    native_root: Optional[str] = None,
    bundle_root: Optional[str] = None,
    profile: Optional[str] = None,
    readiness: Optional[Mapping[str, bool]] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Audit MCP configs using installed-profile rules when a profile/manifest exists, else source rules."""
    d_nat, _ = _default_plugin_roots()
    n_root = native_root or d_nat
    if profile is not None or _read_local_manifest(n_root) is not None:
        return audit_installed_mcp_configs(native_root=native_root, bundle_root=bundle_root, profile=profile, readiness=readiness)
    return audit_source_mcp_configs(native_root=native_root, bundle_root=bundle_root)
