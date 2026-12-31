#!/usr/bin/env python3
"""Cross-platform standalone health check for omo-native, omo-bundle, settings, and hc templates."""
from __future__ import annotations

import argparse, importlib, json, os, platform, shutil, subprocess, sys  # noqa: E401
from typing import Dict, Final, List, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

HOME: Final[str] = os.path.expanduser("~")
IS_WIN: Final[bool] = os.name == "nt"
PLUGIN_ROOT: Final[str] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OMO_BUNDLE_ROOT: Final[str] = os.path.join(HOME, ".gemini", "config", "plugins", "omo-bundle")
EXPECTED_AGENTS_COUNT: Final[int] = 31
EXPECTED_BUNDLE_SKILLS: Final[frozenset[str]] = frozenset({
    "ast-grep", "browser", "coding-agent-sessions", "data-scientist", "debugging", "eval-integrity",
    "frontend", "git", "github", "hyperplan", "init-deep", "lsp-setup", "programming", "refactor",
    "remove-ai-slops", "review-work", "ultrawork", "ulw-execute", "ulw-plan", "ulw-research", "visual-qa",
    "visualize", "x-search",
})
EXPECTED_BUNDLE_SKILLS_COUNT: Final[int] = len(EXPECTED_BUNDLE_SKILLS)
MAX_MD_BYTES: Final[int] = 22800

REQUIRED_SCRIPTS: Final[Tuple[str, ...]] = (
    "dag_store", "ulw_loop", "omo_ledger", "omo_state_resume", "agent_cache", "harness_probe", "agent_routing",
    "agy_omo_config_defaults", "agy_omo_config", "omo_hybrid_policy", "omo_session_sync", "orchestrator_ctl",
    "gui_bridge", "gui_handoff", "gui_hub_ctl", "gui_hub_proc", "gui_sync_ops", "compact_ctl", "omo_model_policy", "child_fabric",
    "dori_handshake", "fabric_subsystems", "omo_installer", "omo_upstream_adapter", "omo_skills_installer", "hc_lanes", "hc_lifecycle", "harness_registry",
    "headless_cli_runner", "external_agents", "external_agents_mcp", "agy_omo", "agy_omo_shortcuts",
    "omo_paths", "plugin_self_update", "plugin_update_ctl", "fleet_harness_ctl", "engine_installer", "lsp_installer", "gh_shortcut", "query_shortcut",
    "sessions_reader", "sessions_cli", "auto_goal_enforcer", "nested_agents_md", "mcp_stdio_proxy",
    "mcp_jsonrpc_server", "computer_use_mcp", "omo_catalog_data", "omo_harness_catalog", "agent_frontmatter",
    "omo_agent_specs", "relay_core", "relay_mcp", "fap_installer", "fap_mcp", "visualize_mcp",
    "palace_diff_render", "hook_state", "omo_workspace_scan", "transcript_scan", "shell_parse", "shell_safety",
    "surface_guards", "doom_loop_guard", "post_edit_syntax", "subagent_model_guard", "claim_cmd_classify",
    "claim_receipt", "init_deep_advisor", "init_deep_drift", "omo_comment_checker", "omo_config_audit",
    "native_substrate", "prompt_router", "skill_resolver", "hook_session_start", "hook_pre_tool",
    "hook_post_tool", "hook_pre_invoke", "hook_stop", "stop_drivers", "todo_resume", "proc_liveness", "hot_reload_lanes", "hc_fleet_transport", "hc_fleet_config",
    "deploy_hc_fleet", "install_profile", "install_conflicts", "install_backup", "issue_report_fmt",
    "issue_reporter", "macos_permissions", "maintainer_dispatch", "log_redactor", "log_redactor_core", "log_redactor_shell",
    "plugin_error_log", "cli_log_scanner", "fleet_log_collector", "orchestrator_metrics",
)


class JsonObj(TypedDict, total=False):
    name: str; version: str; model: str
    mcpServers: Dict[str, Dict[str, str]]
    plugins: Dict[str, Dict[str, bool]]


def read_json(path: str) -> Optional[JsonObj]:
    """Read a JSON object file, returning `None` on missing or invalid JSON."""
    try:
        with open(path, encoding="utf-8") as f: loaded = json.load(f)
        return loaded if isinstance(loaded, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def find_bin(name: str) -> Optional[str]:
    """Locate a CLI executable across standard user/system directories."""
    candidates = [name + ".exe", name + ".cmd", name] if IS_WIN else [name]
    extra_dirs = [os.path.join(HOME, ".local", "bin"), os.path.join(HOME, "AppData", "Local", "Microsoft", "WinGet", "Links")] if IS_WIN else [os.path.join(HOME, ".local", "bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    for c in candidates:
        found = shutil.which(c)
        if found: return found
        for d in extra_dirs:
            p = os.path.join(d, c)
            if os.path.isfile(p): return p
    return None


def _audit_required_scripts(scripts_dir: str) -> Tuple[Dict[str, bool], Dict[str, str]]:
    if scripts_dir not in sys.path: sys.path.insert(0, scripts_dir)
    status: Dict[str, bool] = {}
    import_errors: Dict[str, str] = {}
    for name in REQUIRED_SCRIPTS:
        if not os.path.isfile(os.path.join(scripts_dir, f"{name}.py")):
            status[name] = False; continue
        try:
            importlib.import_module(name); status[name] = True
        except (ImportError, SyntaxError, OSError, ValueError) as exc:
            status[name] = False; import_errors[name] = str(exc)
    return status, import_errors


def _audit_agents(agents_dir: str) -> Dict[str, object]:  # noqa: OBJECT_OK
    import agent_frontmatter as af

    errors: List[str] = []
    files = sorted(f for f in (os.listdir(agents_dir) if os.path.isdir(agents_dir) else []) if f.endswith(".md"))
    names = [os.path.splitext(f)[0] for f in files]
    if len(names) != EXPECTED_AGENTS_COUNT:
        errors.append(f"expected {EXPECTED_AGENTS_COUNT} agents, found {len(names)}")
    for fn, name in zip(files, names):
        try: raw = open(os.path.join(agents_dir, fn), "rb").read()
        except OSError as exc: errors.append(f"{name}: read error ({exc})"); continue
        if len(raw) > MAX_MD_BYTES: errors.append(f"{name}: size {len(raw)} exceeds {MAX_MD_BYTES} bytes")
        res = af.audit_agent_markdown(name, raw.decode("utf-8", errors="replace"))
        if not res["ok"]: errors.extend(res["errors"])
    return {"ok": not errors, "count": len(names), "expected": EXPECTED_AGENTS_COUNT, "agents": names, "errors": errors}


def _audit_bundle_skills(bundle_root: str, is_lite: bool) -> Dict[str, object]:  # noqa: OBJECT_OK
    if is_lite: return {"ok": True, "skipped": "lite_profile", "count": 0, "skills": [], "errors": []}
    skills_dir = os.path.join(bundle_root, "skills")
    if not os.path.isdir(skills_dir):
        return {"ok": False, "count": 0, "expected": EXPECTED_BUNDLE_SKILLS_COUNT, "skills": [], "errors": [f"missing bundle skills dir: {skills_dir}"]}
    present = {d for d in os.listdir(skills_dir) if os.path.isfile(os.path.join(skills_dir, d, "SKILL.md"))}
    missing = sorted(EXPECTED_BUNDLE_SKILLS - present)
    names = sorted(EXPECTED_BUNDLE_SKILLS & present)
    errors: List[str] = []
    if missing:
        errors.append(f"missing required omo-bundle skills ({len(missing)}): {', '.join(missing)}")
    for name in names:
        p = os.path.join(skills_dir, name, "SKILL.md")
        try: raw = open(p, "rb").read()
        except OSError as exc: errors.append(f"{name}: read error ({exc})"); continue
        if len(raw) > MAX_MD_BYTES: errors.append(f"{name}: SKILL.md size {len(raw)} exceeds {MAX_MD_BYTES} bytes")
        txt = raw.decode("utf-8", errors="replace").lstrip("\ufeff")
        end = txt.find("\n---\n", 4) if txt.startswith("---\n") else -1
        if end == -1: errors.append(f"{name}: invalid YAML frontmatter fences"); continue
        fm, body = txt[4:end], txt[end + 5 :].strip()
        if "name:" not in fm or "description:" not in fm: errors.append(f"{name}: frontmatter must declare name and description")
        if not body: errors.append(f"{name}: empty SKILL.md body")
    return {"ok": not errors, "count": len(names), "expected": EXPECTED_BUNDLE_SKILLS_COUNT, "skills": names, "errors": errors}


def _audit_fabric_and_mcps(
    bundle_root: str, eff_profile: str, readiness: Optional[Dict[str, bool]] = None
) -> Tuple[Dict[str, object], Dict[str, object]]:  # noqa: OBJECT_OK
    import fabric_subsystems as fs

    n_scripts, b_scripts = os.path.join(PLUGIN_ROOT, "scripts"), os.path.join(bundle_root, "scripts")
    try: sub_audit = fs.audit_subsystems(native_scripts_dir=n_scripts, bundle_scripts_dir=b_scripts, profile=eff_profile)
    except TypeError:
        sub_audit = fs.audit_subsystems(native_scripts_dir=n_scripts, bundle_scripts_dir=b_scripts)
        if eff_profile == "lite" and not os.path.isdir(b_scripts):
            sub_audit = {"ok": True, "skipped": "lite_profile", "present_count": sub_audit.get("present_count", 0)}
    if hasattr(fs, "audit_installed_mcp_configs"):
        try: mcp_audit = fs.audit_installed_mcp_configs(native_root=PLUGIN_ROOT, bundle_root=bundle_root, profile=eff_profile, readiness=readiness)
        except TypeError: mcp_audit = fs.audit_installed_mcp_configs(native_root=PLUGIN_ROOT, bundle_root=bundle_root)
    else:
        mcp_audit = fs.audit_mcp_configs(native_root=PLUGIN_ROOT, bundle_root=bundle_root)
        if eff_profile == "lite" and not os.path.isdir(bundle_root):
            mcp_audit = {"ok": True, "skipped": "lite_profile", "issues": []}
    return sub_audit, mcp_audit


def _probe_optional_engines() -> Dict[str, Optional[str]]:
    desktop_engine = desktop_ver = lsp_engine = None
    try:
        import computer_use_mcp

        desktop_engine, desktop_ver = computer_use_mcp.find_engine(), computer_use_mcp.installed_engine_version()
    except (ImportError, OSError): desktop_engine = None
    try:
        import lsp_installer

        lsp_engine = lsp_installer.find_agent_lsp() if hasattr(lsp_installer, "find_agent_lsp") else None
    except (ImportError, OSError): lsp_engine = None
    return {"desktop_engine": desktop_engine, "desktop_engine_version": desktop_ver, "lsp_engine": lsp_engine}


def _optional_status(mod_name: str) -> Dict[str, object]:  # noqa: OBJECT_OK
    try: return importlib.import_module(mod_name).status()
    except (ImportError, OSError): return {"installed": False}


def _optional_macos_permissions() -> Dict[str, object]:  # noqa: OBJECT_OK
    try: return importlib.import_module("macos_permissions").permission_status()
    except (ImportError, OSError): return {"applicable": False, "platform": sys.platform, "ready": True}


def _optional_plugin_update() -> Dict[str, object]:  # noqa: OBJECT_OK
    try: return importlib.import_module("plugin_update_ctl").offline_summary()
    except (ImportError, OSError, ValueError): return {"auto_update_enabled": True, "update_available": False}


def main(argv: Optional[List[str]] = None) -> int:
    """Emit JSON diagnostics covering standalone plugins, agents, skills, MCPs, conflicts, and CLI tools."""
    parser = argparse.ArgumentParser(description="Standalone health check for omo-native and omo-bundle.")
    parser.add_argument("--fix", action="store_true", help="Apply safe, non-destructive conflict fixes.")
    parser.add_argument("--profile", default=None, help="Override detected install profile (standalone or lite).")
    args, _ = parser.parse_known_args(argv)
    scripts_dir = os.path.join(PLUGIN_ROOT, "scripts")
    if scripts_dir not in sys.path: sys.path.insert(0, scripts_dir)
    import hook_state, install_conflicts, install_profile  # noqa: E401

    hook_state.configure_stdio()
    sibling_bundle = os.path.join(os.path.dirname(PLUGIN_ROOT), "omo-bundle")
    bundle_root = sibling_bundle if os.path.isdir(sibling_bundle) or not os.path.isdir(OMO_BUNDLE_ROOT) else OMO_BUNDLE_ROOT
    profile_manifest = install_profile.read_profile_manifest(PLUGIN_ROOT)
    raw_prof = args.profile or (profile_manifest.get("profile") if isinstance(profile_manifest, dict) else None)
    eff_profile = "lite" if str(raw_prof or "").strip().lower() == "lite" else "standalone"
    is_lite = eff_profile == "lite"

    gem_dir, cli_dir = os.path.join(HOME, ".gemini", "config"), os.path.join(HOME, ".gemini", "antigravity-cli")
    plug_dir = os.path.join(gem_dir, "plugins")
    conflict_fn = install_conflicts.apply_conflict_fixes if args.fix else install_conflicts.scan_conflicts
    conflict_res = conflict_fn(home=HOME, gemini_cfg_dir=gem_dir, agy_cli_dir=cli_dir, plugins_dir=plug_dir, is_win=IS_WIN, native_src_dir=PLUGIN_ROOT)
    plugin, mcp = read_json(os.path.join(PLUGIN_ROOT, "plugin.json")) or {}, read_json(os.path.join(PLUGIN_ROOT, "mcp_config.json")) or {}
    bundle_mcp, hooks = read_json(os.path.join(bundle_root, "mcp_config.json")) or {}, read_json(os.path.join(PLUGIN_ROOT, "hooks.json")) or {}

    scripts_status, import_errors = _audit_required_scripts(scripts_dir)
    missing_scripts = [k for k, ok in scripts_status.items() if not ok]
    agents_audit = _audit_agents(os.path.join(PLUGIN_ROOT, "agents"))
    bundle_skills_audit = _audit_bundle_skills(bundle_root, is_lite=is_lite)
    readiness = install_profile.detect_mcp_readiness(home=HOME, is_win=IS_WIN)
    sub_audit, mcp_audit = _audit_fabric_and_mcps(bundle_root, eff_profile, readiness=readiness)

    skills_dir = os.path.join(PLUGIN_ROOT, "skills")
    skills = sorted(d for d in (os.listdir(skills_dir) if os.path.isdir(skills_dir) else []) if os.path.isfile(os.path.join(skills_dir, d, "SKILL.md")))
    own_mcps_raw, bundle_mcps_raw = mcp.get("mcpServers"), bundle_mcp.get("mcpServers")
    own_mcps = sorted(own_mcps_raw.keys()) if isinstance(own_mcps_raw, dict) else []
    bundle_mcps = sorted(bundle_mcps_raw.keys()) if isinstance(bundle_mcps_raw, dict) else []
    settings, cfg = read_json(os.path.join(cli_dir, "settings.json")) or {}, read_json(os.path.join(gem_dir, "config.json")) or {}
    tmpl_dir = os.path.join(os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming"), "herdr-core", "templates") if IS_WIN else os.path.join(HOME, ".config", "herdr-core", "templates")
    hc_templates = sorted(os.path.splitext(f)[0] for f in (os.listdir(tmpl_dir) if os.path.isdir(tmpl_dir) else []) if f.endswith(".md"))

    ext_harnesses: Optional[str] = None
    hc_orch: Dict[str, object] = {"enabled": False, "mode": "direct-fallback"}  # noqa: OBJECT_OK
    try:
        import external_agents, hc_lanes  # noqa: E401

        ext_harnesses = str(len((external_agents.discover(include_remote=False).get("local") or {}).keys()))
        hc_orch = hc_lanes.hc_orchestration_status(find_bin("hc"))
    except (ImportError, OSError, subprocess.SubprocessError): ext_harnesses = None

    plugins_cfg = cfg.get("plugins")
    swarm_cfg = plugins_cfg.get("swarm") if isinstance(plugins_cfg, dict) else None
    overall_ok = (
        not missing_scripts and not import_errors and bool(agents_audit["ok"])
        and bool(bundle_skills_audit["ok"]) and bool(sub_audit.get("ok")) and bool(mcp_audit.get("ok"))
    )
    report: Dict[str, object] = {  # noqa: OBJECT_OK
        "ok": overall_ok, "host": platform.node(), "os": platform.system(),
        "plugin_name": plugin.get("name"), "plugin_version": plugin.get("version"),
        "install_profile": profile_manifest or {"profile": eff_profile}, "effective_profile": eff_profile,
        "omo_ai_required": False, "conflicts": conflict_res,
        "logo_present": os.path.isfile(os.path.join(PLUGIN_ROOT, "assets", "logo.svg")),
        "agents_count": agents_audit["count"], "agents": agents_audit["agents"], "main_agents": [],
        "subagents_count": agents_audit["count"], "agents_audit_ok": agents_audit["ok"],
        "agents_invalid_tools": agents_audit["errors"], "skills": skills, "skills_count": len(skills),
        "bundle_skills": bundle_skills_audit, "mcp_servers": own_mcps, "omo_bundle_mcp_servers": bundle_mcps,
        "combined_mcp_servers": sorted(set(own_mcps) | set(bundle_mcps)), "mcp_audit": mcp_audit,
        "hooks_count": len(hooks), "scripts": scripts_status, "missing_scripts": missing_scripts,
        "import_errors": import_errors, "fabric_subsystems": sub_audit,
        "external_harnesses_count": ext_harnesses, "settings_model": settings.get("model"),
        "settings_orchestrator": settings.get("orchestrator"),
        "swarm_enabled": isinstance(swarm_cfg, dict) and swarm_cfg.get("enabled") is True,
        "hc_orchestration_default": bool(hc_orch.get("enabled")),
        "hc_orchestration_mode": str(hc_orch.get("mode") or "direct-fallback"),
        "hc_templates_dir": tmpl_dir, "hc_templates": hc_templates,
        "omo_builtins": {"adapter_status": "lite_zero_omo" if is_lite else "standalone", **_probe_optional_engines()},
        "cli_tools": {k: find_bin(k) for k in ("agy", "codex", "gemini", "grok", "omo", "hc", "bsk")},
        "omo_cli": _optional_status("omo_installer"),
        "fap_drivers": _optional_status("fap_installer"), "omo_skills": _optional_status("omo_skills_installer"),
        "macos_permissions": _optional_macos_permissions(),
        "plugin_update": _optional_plugin_update(),
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if overall_ok else 1


if __name__ == "__main__":
    sys.exit(main())
