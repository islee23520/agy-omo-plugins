#!/usr/bin/env python3
"""Cross-platform health check for omo-native, omo-bundle, Antigravity settings, and hc templates."""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
from typing import Dict, Final, List, Optional, Tuple, Union

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

HOME: Final[str] = os.path.expanduser("~")
IS_WIN: Final[bool] = os.name == "nt"
PLUGIN_ROOT: Final[str] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OMO_BUNDLE_ROOT: Final[str] = os.path.join(HOME, ".gemini", "config", "plugins", "omo-bundle")

REQUIRED_SCRIPTS: Final[Tuple[str, ...]] = (
    "dag_store", "ulw_loop", "omo_ledger", "omo_state_resume", "agent_cache", "harness_probe", "agent_routing",
    "agy_omo_config_defaults", "agy_omo_config", "omo_hybrid_policy", "omo_session_sync", "orchestrator_ctl",
    "gui_bridge", "gui_handoff", "gui_hub_ctl", "gui_hub_proc",
    "omo_model_policy", "child_fabric", "dori_handshake", "fabric_subsystems", "omo_skills_installer",
    "hc_lanes", "harness_registry", "headless_cli_runner", "omo_child_guard", "external_agents", "external_agents_mcp", "agy_omo", "agy_omo_shortcuts",
    "omo_sync_audit", "omo_paths", "omo_sync", "plugin_self_update", "engine_installer",
    "mcp_stdio_proxy", "mcp_jsonrpc_server", "computer_use_mcp", "omo_catalog_data", "omo_harness_catalog",
    "omo_js_extract", "agent_frontmatter", "omo_agent_specs", "omo_agents_sync", "relay_core", "relay_mcp",
    "fap_installer", "fap_mcp", "visualize_mcp", "palace_diff_render", "hook_state", "omo_workspace_scan",
    "transcript_scan", "shell_parse", "shell_safety", "surface_guards", "subagent_model_guard",
    "claim_cmd_classify", "claim_receipt", "init_deep_advisor", "init_deep_drift", "omo_comment_checker",
    "omo_config_audit", "native_substrate", "prompt_router", "skill_resolver",
    "hook_session_start", "hook_pre_tool", "hook_post_tool", "hook_pre_invoke", "hook_stop", "stop_drivers",
    "todo_resume", "proc_liveness", "hot_reload_lanes", "hc_fleet_transport", "hc_fleet_config", "deploy_hc_fleet",
    "install_profile", "install_conflicts", "install_backup",
    "issue_report_fmt", "issue_reporter", "maintainer_dispatch",
    "log_redactor", "log_redactor_core", "log_redactor_shell", "plugin_error_log", "cli_log_scanner", "fleet_log_collector",
)


class JsonObj(TypedDict, total=False):
    name: str
    version: str
    model: str
    mcpServers: Dict[str, Dict[str, str]]
    plugins: Dict[str, Dict[str, bool]]


def read_json(path: str) -> Optional[JsonObj]:
    """Read a JSON object file, returning `None` on missing or invalid JSON."""
    try:
        with open(path, encoding="utf-8") as f:
            loaded = json.load(f)
        return loaded if isinstance(loaded, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def find_bin(name: str) -> Optional[str]:
    """Locate a CLI executable across standard user/system directories."""
    candidates = [name + ".exe", name + ".cmd", name] if IS_WIN else [name]
    extra_dirs = (
        [os.path.join(HOME, ".local", "bin"), "/opt/homebrew/bin", "/usr/local/bin"]
        if not IS_WIN
        else [os.path.join(HOME, ".local", "bin"), os.path.join(HOME, "AppData", "Local", "Microsoft", "WinGet", "Links")]
    )
    for c in candidates:
        found = shutil.which(c)
        if found:
            return found
        for d in extra_dirs:
            p = os.path.join(d, c)
            if os.path.isfile(p):
                return p
    return None


def _probe_omo_modules(scripts_dir: str, agents_dir: str, is_lite: bool = False) -> Dict[str, Union[Optional[str], bool, List[str], Dict[str, str]]]:
    sys.path.insert(0, scripts_dir)
    desktop_engine: Optional[str] = None
    desktop_ver: Optional[str] = None
    adapter_status: Optional[str] = None
    omo_ai_ver: Optional[str] = None
    engine_matches = False
    audit_ok = False
    fm_errors: List[str] = []
    stale_skills: List[str] = []
    missing_ag: List[str] = []
    drifted_ag: List[str] = []
    unclass_ext: List[str] = []

    try:
        import computer_use_mcp

        desktop_engine = computer_use_mcp.find_engine()
        desktop_ver = computer_use_mcp.installed_engine_version()
    except (ImportError, OSError):
        desktop_engine = None
    if is_lite:
        adapter_status = "lite_zero_omo"
    else:
        try:
            import omo_sync

            aa = omo_sync.audit_adapters()
            adapter_status = str(aa.get("status") or "")
            omo_ai_ver = aa.get("installed_version")
            engine_matches = bool(aa.get("engine_matches_omo"))
            stale_skills = list(aa.get("stale_linked_skills") or [])
            missing_ag = list(aa.get("missing_agents") or [])
            drifted_ag = list(aa.get("drifted_agents") or [])
            unclass_ext = list(aa.get("unclassified_extensions") or [])
        except (ImportError, OSError, json.JSONDecodeError):
            adapter_status = None
    try:
        import omo_agents_sync

        ag = omo_agents_sync.audit_agents(agents_dir=agents_dir)
        fm_errors = list(ag.get("frontmatter_errors") or [])
        audit_ok = (not fm_errors) if is_lite else bool(ag.get("ok"))
    except (ImportError, OSError, json.JSONDecodeError):
        audit_ok = False

    return {
        "desktop_engine": desktop_engine,
        "desktop_engine_version": desktop_ver,
        "adapter_status": adapter_status,
        "omo_ai_version": omo_ai_ver,
        "engine_matches_omo": engine_matches,
        "agents_audit_ok": audit_ok,
        "agents_invalid_tools": fm_errors,
        "stale_linked_skills": stale_skills,
        "missing_agents": missing_ag,
        "drifted_agents": drifted_ag,
        "unclassified_extensions": unclass_ext,
    }


def main(argv: Optional[List[str]] = None) -> int:
    """Emit JSON diagnostics covering plugins, MCP servers, adapters, profiles, conflicts, and CLI binaries."""
    parser = argparse.ArgumentParser(description="Health check for omo-native and omo-bundle.")
    parser.add_argument("--fix", action="store_true", help="Apply safe, non-destructive conflict fixes.")
    args, _ = parser.parse_known_args(argv)
    scripts_dir = os.path.join(PLUGIN_ROOT, "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import hook_state
    import install_conflicts
    import install_profile
    import omo_paths

    hook_state.configure_stdio()
    profile_manifest = install_profile.read_profile_manifest(PLUGIN_ROOT)
    profile_name = str(profile_manifest.get("profile") or "full") if isinstance(profile_manifest, dict) else "full"
    is_lite = profile_name == "lite"
    gem_dir = os.path.join(HOME, ".gemini", "config")
    cli_dir = os.path.join(HOME, ".gemini", "antigravity-cli")
    plug_dir = os.path.join(gem_dir, "plugins")
    conflict_res = (
        install_conflicts.apply_conflict_fixes(home=HOME, gemini_cfg_dir=gem_dir, agy_cli_dir=cli_dir, plugins_dir=plug_dir, is_win=IS_WIN, native_src_dir=PLUGIN_ROOT)
        if args.fix
        else install_conflicts.scan_conflicts(home=HOME, gemini_cfg_dir=gem_dir, agy_cli_dir=cli_dir, plugins_dir=plug_dir, is_win=IS_WIN, native_src_dir=PLUGIN_ROOT)
    )
    plugin = read_json(os.path.join(PLUGIN_ROOT, "plugin.json")) or {}
    mcp = read_json(os.path.join(PLUGIN_ROOT, "mcp_config.json")) or {}
    bundle_mcp = read_json(os.path.join(OMO_BUNDLE_ROOT, "mcp_config.json")) or {}
    hooks = read_json(os.path.join(PLUGIN_ROOT, "hooks.json")) or {}

    agents_dir = os.path.join(PLUGIN_ROOT, "agents")
    agents = sorted(os.path.splitext(f)[0] for f in (os.listdir(agents_dir) if os.path.isdir(agents_dir) else []) if f.endswith(".md"))
    skills_dir = os.path.join(PLUGIN_ROOT, "skills")
    skills = sorted(d for d in (os.listdir(skills_dir) if os.path.isdir(skills_dir) else []) if os.path.isfile(os.path.join(skills_dir, d, "SKILL.md")))
    scripts_dir = os.path.join(PLUGIN_ROOT, "scripts")
    scripts_status = {name: os.path.isfile(os.path.join(scripts_dir, f"{name}.py")) for name in REQUIRED_SCRIPTS}

    own_mcps_raw = mcp.get("mcpServers")
    own_mcps = sorted(own_mcps_raw.keys()) if isinstance(own_mcps_raw, dict) else []
    bundle_mcps_raw = bundle_mcp.get("mcpServers")
    bundle_mcps = sorted(bundle_mcps_raw.keys()) if isinstance(bundle_mcps_raw, dict) else []

    settings = read_json(os.path.join(HOME, ".gemini", "antigravity-cli", "settings.json")) or {}
    cfg = read_json(os.path.join(HOME, ".gemini", "config", "config.json")) or {}
    tmpl_dir = (
        os.path.join(os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming"), "herdr-core", "templates")
        if IS_WIN
        else os.path.join(HOME, ".config", "herdr-core", "templates")
    )
    hc_templates = sorted(os.path.splitext(f)[0] for f in (os.listdir(tmpl_dir) if os.path.isdir(tmpl_dir) else []) if f.endswith(".md"))
    omo_root = omo_paths.resolve_omo_plugin_dir()

    probed = _probe_omo_modules(scripts_dir, agents_dir, is_lite=is_lite)
    ext_harnesses: Optional[str] = None
    hc_orch: Dict[str, object] = {"enabled": False, "mode": "direct-fallback"}  # noqa: OBJECT_OK
    try:
        import external_agents
        import hc_lanes

        ext_harnesses = str(len((external_agents.discover(include_remote=False).get("local") or {}).keys()))
        hc_orch = hc_lanes.hc_orchestration_status(find_bin("hc"))
    except (ImportError, OSError, subprocess.SubprocessError):
        ext_harnesses = None

    bundle_manifest = read_json(os.path.join(OMO_BUNDLE_ROOT, ".linked-omo-skills.json")) or {}
    plugins_cfg = cfg.get("plugins")
    swarm_cfg = plugins_cfg.get("swarm") if isinstance(plugins_cfg, dict) else None
    report = {
        "host": platform.node(), "os": platform.system(),
        "plugin_name": plugin.get("name"), "plugin_version": plugin.get("version"),
        "install_profile": profile_manifest or {"profile": profile_name},
        "omo_ai_required": not is_lite,
        "conflicts": conflict_res,
        "logo_present": os.path.isfile(os.path.join(PLUGIN_ROOT, "assets", "logo.svg")),
        "agents_count": len(agents), "agents": agents,
        "main_agents": [],
        "subagents_count": len(agents),
        "skills": skills, "skills_count": len(skills),
        "agents_audit_ok": probed["agents_audit_ok"], "agents_invalid_tools": probed["agents_invalid_tools"],
        "mcp_servers": own_mcps, "omo_bundle_mcp_servers": bundle_mcps,
        "combined_mcp_servers": sorted(set(own_mcps) | set(bundle_mcps)),
        "hooks_count": len(hooks), "scripts": scripts_status,
        "missing_scripts": [k for k, ok in scripts_status.items() if not ok],
        "external_harnesses_count": ext_harnesses, "settings_model": settings.get("model"), "settings_orchestrator": settings.get("orchestrator"),
        "swarm_enabled": isinstance(swarm_cfg, dict) and swarm_cfg.get("enabled") is True,
        "hc_orchestration_default": bool(hc_orch.get("enabled")),
        "hc_orchestration_mode": str(hc_orch.get("mode") or "direct-fallback"),
        "hc_templates_dir": tmpl_dir, "hc_templates": hc_templates,
        "omo_builtins": {
            "omo_ai_version": probed["omo_ai_version"],
            "senpi_desktop_engine": probed["desktop_engine"],
            "senpi_desktop_engine_version": probed["desktop_engine_version"],
            "engine_matches_omo": probed["engine_matches_omo"],
            "adapter_status": probed["adapter_status"],
            "stale_linked_skills": probed["stale_linked_skills"],
            "missing_agents": probed["missing_agents"],
            "drifted_agents": probed["drifted_agents"],
            "unclassified_extensions": probed["unclassified_extensions"],
            "compiled_skills_mode": bundle_manifest.get("mode"),
            "compiled_skills_adapter_version": bundle_manifest.get("adapter_version"),
            "ast_grep_cli": os.path.isfile(os.path.join(omo_root, "runtime", "ast-grep-mcp", "cli.js")),
            "lsp_daemon_cli": os.path.isfile(os.path.join(omo_root, "runtime", "lsp-daemon", "dist", "cli.js")),
            "sessions_cli": os.path.isfile(os.path.join(omo_root, "skills", "coding-agent-sessions", "scripts", "cli.ts")),
            "omowright_mjs": os.path.isfile(os.path.join(omo_root, "skills", "browser", "scripts", "omowright.mjs")),
        },
        "cli_tools": {"agy": find_bin("agy"), "codex": find_bin("codex"), "gemini": find_bin("gemini"), "omo": find_bin("omo"), "hc": find_bin("hc"), "bsk": find_bin("bsk"), "omo_skills_dir": os.path.isdir(os.path.join(omo_root, "skills"))},
    }
    try:
        import fap_installer

        report["fap_drivers"] = fap_installer.status()
    except (ImportError, OSError):
        report["fap_drivers"] = {"installed": False}
    try:
        import fabric_subsystems
        import omo_skills_installer

        report["omo_skills"] = omo_skills_installer.status()
        report["fabric_subsystems"] = fabric_subsystems.audit_subsystems()
    except (ImportError, OSError):
        report["omo_skills"] = {"installed": False}
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if not report["missing_scripts"] and not probed["agents_invalid_tools"] else 1


if __name__ == "__main__":
    sys.exit(main())
