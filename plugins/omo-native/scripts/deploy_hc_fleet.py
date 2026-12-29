#!/usr/bin/env python3
"""Idempotent v4 fleet deployment with canonical source payloads, target-side MCP render, and strict receipts."""
from __future__ import annotations

import argparse, json, os, shlex, subprocess, sys  # noqa: E401
from typing import Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import install_profile, install_tree, native_core_bin, omo_paths  # noqa: E401, E402
from full_permissions import JsonMap  # noqa: E402
from hc_fleet_config import (  # noqa: E402, F401
    LEGACY_BUNDLE_DUPES, cleanup_legacy_bundle, collect_bundle_files, deploy_cli_shim_and_statusline,
    deploy_full_permissions_env, merge_agy_configs, prune_remote_orphans, render_bundle_os_file,
    render_remote_profile_mcps, sync_agy_omo_jsonc_remote, sync_dori_config_remote, sync_omo_jsonc_remote,
)
from hc_fleet_transport import (  # noqa: E402
    HOME, PLUGIN_ROOT, FleetDeployError, detect_os, list_machines, merge_json_remote,
    pick_codex_slug, probe_remote_codex_models, remote_write, render_python_commands, render_template_for_host, run_hc,
)

__all__ = [
    "LEGACY_BUNDLE_DUPES", "OMO_BUNDLE_SYNC_FILES", "TEMPLATE_NAMES",
    "collect_plugin_files", "collect_template_names", "deploy_machine", "load_expected_hosts", "main", "pick_codex_slug", "render_template_for_host",
]

TEMPLATES_ROOT: Final[str] = (
    os.path.join(os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming"), "herdr-core", "templates")
    if os.name == "nt" else os.path.join(HOME, ".config", "herdr-core", "templates")
)
OMO_BUNDLE_ROOT: Final[str] = os.path.join(HOME, ".gemini", "config", "plugins", "omo-bundle")
ROOT_EXCLUDED_FILES: Final[frozenset[str]] = frozenset({"hooks.json", "mcp_config.json", ".synced-omo-agents.json", ".linked-omo-skills.json", ".install-profile.json", ".DS_Store"})
SKIP_WALK_DIRS: Final[frozenset[str]] = frozenset({"__pycache__", ".git", ".pytest_cache"})

OMO_BUNDLE_SYNC_FILES: Final[Tuple[str, ...]] = (
    "plugin.json", "hooks.json", "mcp_config.json", "assets/logo.svg", "rules/AGENTS.md", "skills/browser/SKILL.md",
    "scripts/bundle_mcp_stdio.py", "scripts/ast_grep_runner.py", "scripts/ast_grep_mcp.py", "scripts/bsk_mcp.py",
    "scripts/omo_memory_win.py", "scripts/omo_memory_git.py", "scripts/omo_memory_notes.py", "scripts/omo_memory_projection.py",
    "scripts/omo_memory_mutations.py", "scripts/omo_memory_core.py", "scripts/omo_memory_recall.py", "scripts/omo_memory_ops.py",
    "scripts/omo_memory_doctor.py", "scripts/omo_memory_memfs.py", "scripts/omo_memory_admin.py",
    "scripts/omo_memory_mcp_schema.py", "scripts/omo_memory_mcp.py", "scripts/omo_paths.py",
)
_DEFAULT_TEMPLATE_NAMES: Final[Tuple[str, ...]] = (
    "agy.md", "agy-orch.md", "agy-carbon.md", "agy-neon.md",
    "codex-sol.md", "codex-sol-fast.md", "codex-astra.md", "codex-reviewer.md", "codex-quick.md", "codex-quick-fast.md",
    "claude.md", "claude-worker.md", "claude-opus.md", "claude-fable.md", "claude-architect.md", "claude-reviewer.md", "claude-quick.md",
)


def collect_template_names(templates_root: str = TEMPLATES_ROOT) -> List[str]:
    """Dynamically list tracked `.md` `hc` template filenames from `templates_root` (excluding retired templates)."""
    if not os.path.isdir(templates_root): return []
    tracked = install_tree.tracked_rel_set(templates_root)
    return sorted(
        f for f in os.listdir(templates_root)
        if f.endswith(".md") and f not in install_tree.RETIRED_TEMPLATE_NAMES
        and (tracked is None or f in tracked) and os.path.isfile(os.path.join(templates_root, f))
    )


TEMPLATE_NAMES: Final[List[str]] = collect_template_names() or list(_DEFAULT_TEMPLATE_NAMES)


def collect_plugin_files(plugin_root: str = PLUGIN_ROOT) -> List[str]:
    """Collect canonical tracked relative paths from `plugin_root` (excluding OS-rendered/cache files)."""
    return [rel for rel in install_tree.collect_source_files(plugin_root, "omo-native") if rel not in ROOT_EXCLUDED_FILES]


def _resolve_source_roots(source_repo_dir: Optional[str]) -> Tuple[str, str, str]:
    if not source_repo_dir: return PLUGIN_ROOT, OMO_BUNDLE_ROOT, TEMPLATES_ROOT
    repo = os.path.abspath(os.path.expanduser(source_repo_dir))
    nat = os.path.join(repo, "plugins", "omo-native")
    if not os.path.isdir(nat): raise FleetDeployError(f"Invalid --source-repo: missing {nat}")
    return nat, os.path.join(repo, "plugins", "omo-bundle"), os.path.join(repo, "templates", "herdr-core")


def _read_plugin_version(native_src: str) -> str:
    pjson = os.path.join(native_src, "plugin.json")
    if not os.path.isfile(pjson): return ""
    try:
        with open(pjson, encoding="utf-8") as fh: data = json.load(fh)
        return str(data.get("version") or "").strip() if isinstance(data, dict) else ""
    except (OSError, ValueError):
        return ""


def load_expected_hosts(path: Optional[str] = None) -> List[str]:
    """Load optional local expected-host inventory (`$OMO_HOME/fleet-hosts.json` or `OMO_FLEET_HOSTS_PATH`)."""
    env_p = os.environ.get("OMO_FLEET_HOSTS_PATH", "").strip()
    target = os.path.expanduser(path) if path else (os.path.expanduser(env_p) if env_p else os.path.join(omo_paths.omo_home(), "fleet-hosts.json"))
    if not os.path.isfile(target): return []
    try:
        with open(target, encoding="utf-8") as fh: raw = json.load(fh)
    except (OSError, ValueError) as exc:
        raise FleetDeployError(f"Invalid expected-hosts file {target}: {exc}") from exc
    items = raw if isinstance(raw, list) else (raw.get("expected_hosts") if isinstance(raw, dict) and isinstance(raw.get("expected_hosts"), list) else None)
    if items is None or any(not isinstance(h, str) or not h.strip() for h in items):
        raise FleetDeployError(f"Malformed expected-hosts list in {target}")
    return list(dict.fromkeys(h.strip() for h in items))


def _run_remote_doctor(name: str, os_kind: str) -> Tuple[bool, Optional[JsonMap]]:
    if os_kind == "windows":
        doc_cmd = r'python -X utf8 -I "%USERPROFILE%\.gemini\config\plugins\omo-native\scripts\doctor.py"'
    else:
        doc_cmd = 'export PATH="$HOME/.bun/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"; python3 -X utf8 -I "$HOME/.gemini/config/plugins/omo-native/scripts/doctor.py"'
    doc_res = run_hc(["exec", "--on", name, doc_cmd], timeout=25)
    doc_json: Optional[JsonMap] = None
    raw_out = doc_res.stdout.decode("utf-8", errors="replace").strip()
    if raw_out.startswith("{"):
        try:
            loaded = json.loads(raw_out)
            if isinstance(loaded, dict): doc_json = loaded
        except ValueError:
            doc_json = None
    return bool(doc_res.returncode == 0 and isinstance(doc_json, dict) and doc_json.get("ok") is True), doc_json


def _disable_bundle_in_config(obj: JsonMap) -> JsonMap:
    plugins = obj.get("plugins")
    if isinstance(plugins, dict) and isinstance(plugins.get("omo-bundle"), dict):
        plugins["omo-bundle"]["enabled"] = False
    return obj


def _render_src_os_file(src_root: str, rel_path: str, os_kind: str) -> bytes:
    with open(os.path.join(src_root, rel_path), encoding="utf-8") as fh:
        return render_python_commands(fh.read(), os_kind)


def _receipt_ok(rec: JsonMap, expected_ver: str) -> bool:
    return (
        rec.get("status") == "deployed"
        and rec.get("cleanup_ok") is True
        and rec.get("mcp_render_ok") is True
        and rec.get("doctor_ok") is True
        and bool(expected_ver and rec.get("version") == expected_ver)
    )


def deploy_machine(
    machine_info: Dict[str, Union[str, int, bool]], sync_omo_config: bool = False,
    profile: Optional[str] = None, source_repo_dir: Optional[str] = None, preserve_permissions: bool = False,
    with_omo: bool = False,
) -> JsonMap:
    """Deploy canonical plugin trees, run target-side cleanup + MCP render, templates, and strict doctor check."""
    name = str(machine_info["name"])
    if machine_info.get("state") != "connected":
        probe = run_hc(["exec", "--on", name, "echo ok"], timeout=15)
        if probe.returncode != 0:
            return {"machine": name, "status": "unreachable", "reason": str(machine_info.get("why") or probe.stderr.decode("utf-8", errors="replace").strip()), "cleanup_ok": False, "mcp_render_ok": False, "doctor_ok": False}

    native_src, bundle_src, templates_src = _resolve_source_roots(source_repo_dir)
    expected_version, os_kind = _read_plugin_version(native_src), detect_os(name)
    if profile == "lite": eff_profile = "lite"
    elif profile in ("standalone", "standard", "full"): eff_profile = "standalone"
    else: eff_profile = "lite" if ((source_repo_dir is None and install_profile.is_lite_profile(native_src)) or not os.path.isdir(bundle_src)) else "standalone"
    is_lite = eff_profile == "lite"

    native_files = collect_plugin_files(native_src)
    global_skill_rels = {f"skills/{s}/SKILL.md" for s in install_tree.GLOBAL_SLASH_SKILLS}
    files_synced: List[str] = []
    for rel in native_files:
        with open(os.path.join(native_src, rel), "rb") as f: blob = f.read()
        remote_write(name, f".gemini/config/plugins/omo-native/{rel}", blob)
        if rel in global_skill_rels: remote_write(name, f".gemini/config/{rel}", blob)
        files_synced.append(rel)
    native_deployed = native_core_bin.deploy_remote_binary(name, os_kind)
    with open(os.path.join(native_src, "hooks.json"), encoding="utf-8") as fh:
        remote_write(name, ".gemini/config/plugins/omo-native/hooks.json", native_core_bin.render_hooks_for_os(fh.read(), os_kind, has_native_bin=native_deployed))
    remote_write(name, ".gemini/config/plugins/omo-native/mcp_config.json", _render_src_os_file(native_src, "mcp_config.json", os_kind))
    files_synced.extend(["hooks.json", "mcp_config.json"])

    cleanup_receipt = cleanup_legacy_bundle(name, os_kind, is_lite=True) if is_lite else cleanup_legacy_bundle(name, os_kind)
    cleanup_ok = isinstance(cleanup_receipt, dict) and cleanup_receipt.get("ok") is True
    if not cleanup_ok:
        raise FleetDeployError(f"Remote {'lite' if is_lite else 'legacy'} cleanup failed on {name}")
    if is_lite:
        prune_remote_orphans(name, os_kind, native_files, None)
    else:
        bundle_files = collect_bundle_files(bundle_src) or [r for r in OMO_BUNDLE_SYNC_FILES if r not in ("hooks.json", "mcp_config.json")]
        for bundle_rel in bundle_files:
            bpath = os.path.join(bundle_src, bundle_rel)
            if os.path.isfile(bpath):
                with open(bpath, "rb") as bf: remote_write(name, f".gemini/config/plugins/omo-bundle/{bundle_rel}", bf.read())
        for brel in ("hooks.json", "mcp_config.json"):
            rendered = render_bundle_os_file(bundle_src, brel, os_kind)
            if rendered is not None: remote_write(name, f".gemini/config/plugins/omo-bundle/{brel}", rendered)
        prune_remote_orphans(name, os_kind, native_files, bundle_files)

    mcp_receipt = render_remote_profile_mcps(name, os_kind, eff_profile)
    mcp_render_ok = isinstance(mcp_receipt, dict) and mcp_receipt.get("ok") is True
    if not mcp_render_ok: raise FleetDeployError(f"Remote MCP profile render failed on {name}")

    sl_cfg = deploy_cli_shim_and_statusline(name, os_kind, native_core=native_deployed, source_repo_dir=source_repo_dir) if source_repo_dir else deploy_cli_shim_and_statusline(name, os_kind, native_core=native_deployed)
    remote_home = str(mcp_receipt.get("home") or "").strip() or None
    if preserve_permissions: merge_agy_configs(name, sl_cfg, preserve_permissions=True)
    elif remote_home: merge_agy_configs(name, sl_cfg, remote_home=remote_home)
    else: merge_agy_configs(name, sl_cfg)
    if is_lite: merge_json_remote(name, ".gemini/config/config.json", _disable_bundle_in_config)
    if not preserve_permissions: deploy_full_permissions_env(name, os_kind)
    omo_cfg_synced = sync_omo_jsonc_remote(name) if sync_omo_config else False
    agy_cfg_synced, dori_cfg_synced = sync_agy_omo_jsonc_remote(name), sync_dori_config_remote(name)
    omo_res: Optional[JsonMap] = None
    if with_omo:
        import omo_installer  # noqa: PLC0415

        omo_res = omo_installer.deploy_remote_omo(name, os_kind)
    tmpl_prefix = "AppData/Roaming/herdr-core/templates" if os_kind == "windows" else ".config/herdr-core/templates"
    remote_codex, active_templates = probe_remote_codex_models(name), collect_template_names(templates_src)
    for tmpl in active_templates:
        with open(os.path.join(templates_src, tmpl), "rb") as f:
            remote_write(name, f"{tmpl_prefix}/{tmpl}", render_template_for_host(tmpl, f.read(), remote_codex))

    doctor_ok, doc_json = _run_remote_doctor(name, os_kind)
    remote_version = str((doc_json or {}).get("plugin_version") or "").strip()
    version_ok = bool(expected_version and remote_version and remote_version == expected_version)
    omo_act = omo_res.get("action") if isinstance(omo_res, dict) else None
    omo_ok = (not with_omo) or bool(isinstance(omo_res, dict) and omo_res.get("ok") is True and isinstance(omo_act, str) and omo_act in ("installed", "upgraded", "up_to_date"))
    all_ok = cleanup_ok and mcp_render_ok and doctor_ok and version_ok and omo_ok
    result: JsonMap = {
        "machine": name, "status": "deployed" if all_ok else "error", "os": os_kind, "profile": eff_profile,
        "version": remote_version, "cleanup_ok": cleanup_ok, "mcp_render_ok": mcp_render_ok, "doctor_ok": doctor_ok,
        "plugin_files_count": len(files_synced), "templates_deployed": list(active_templates),
        "omo_config_synced": omo_cfg_synced, "agy_omo_config_synced": agy_cfg_synced, "dori_config_synced": dori_cfg_synced,
        "cleanup": cleanup_receipt, "mcp_render": mcp_receipt, "doctor": doc_json,
    }
    if omo_res is not None: result["omo"] = omo_res
    if not all_ok:
        errs = ([] if version_ok else [f"version mismatch (expected {expected_version or '<missing>'}, got {remote_version or '<missing>'})"]) + ([] if doctor_ok else ["remote doctor failed"]) + ([] if omo_ok else [f"remote omo install failed: {(omo_res or {}).get('error', 'error')}"])
        result["error"] = "; ".join(errs) or "host receipt verification failed"
    return result


def _build_recovery_command(failed_hosts: List[str], args: argparse.Namespace, want_omo: Optional[bool] = None) -> str:
    parts = ["python3", os.path.abspath(__file__), "--only", *failed_hosts]
    if args.source_repo: parts.extend(["--source-repo", os.path.abspath(os.path.expanduser(args.source_repo))])
    if args.profile: parts.extend(["--profile", args.profile])
    if args.sync_omo_config: parts.append("--sync-omo-config")
    if getattr(args, "preserve_permissions", False): parts.append("--preserve-permissions")
    eff_omo = want_omo if want_omo is not None else (False if getattr(args, "no_omo", False) else bool(getattr(args, "with_omo", False)))
    if eff_omo: parts.append("--with-omo")
    elif want_omo is not None or getattr(args, "no_omo", False): parts.append("--no-omo")
    return " ".join(shlex.quote(p) for p in parts)


def main() -> int:
    parser = argparse.ArgumentParser(description="Deploy omo-native, omo-bundle, settings, and hc templates to hc machines.")
    parser.add_argument("--only", nargs="+", help="Restrict deployment to specific machine name(s).")
    parser.add_argument("--profile", choices=install_profile.VALID_PROFILES, default=None, help="Install profile (auto, standalone, lite, standard, full).")
    parser.add_argument("--source-repo", default=None, help="Canonical repository root to deploy unfiltered source payloads from.")
    parser.add_argument("--sync-omo-config", action="store_true", help="Also sync local `~/.omo/omo.jsonc` to every remote hc machine.")
    parser.add_argument("--preserve-permissions", action="store_true", help="Preserve remote permission settings instead of escalating full-permissions.")
    parser.add_argument("--with-omo", action="store_true", help="Also install/update optional `omo` CLI on remote hc machines.")
    parser.add_argument("--no-omo", action="store_true", help="Skip optional `omo` CLI installation even when enabled in agy-omo.jsonc.")
    parser.add_argument("--hot-reload-lanes", action="store_true", help="Send non-disruptive hot-reload notice to live sibling agy lanes.")
    args = parser.parse_args()
    import omo_installer  # noqa: PLC0415

    want_omo = omo_installer.resolve_setup_omo_policy(with_omo=args.with_omo, no_omo=args.no_omo)

    try:
        expected_version = _read_plugin_version(_resolve_source_roots(args.source_repo)[0])
        if not expected_version:
            raise FleetDeployError("Missing plugin version in source plugin.json")
        expected_hosts, discovered = load_expected_hosts(), list_machines()
    except (FleetDeployError, OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc), "results": []}, indent=2, ensure_ascii=False))
        return 1

    by_name = {str(m["name"]): m for m in discovered if isinstance(m, dict) and m.get("name")}
    target_names = list(dict.fromkeys(args.only)) if args.only else list(dict.fromkeys(list(by_name.keys()) + expected_hosts))
    results: List[JsonMap] = []
    for host in target_names:
        if host not in by_name:
            results.append({"machine": host, "status": "missing", "reason": "expected host not found in hc machine ls", "cleanup_ok": False, "mcp_render_ok": False, "doctor_ok": False})
            continue
        try:
            dm_kw: Dict[str, object] = {"sync_omo_config": args.sync_omo_config, "profile": args.profile, "source_repo_dir": args.source_repo}  # noqa: OBJECT_OK
            if args.preserve_permissions: dm_kw["preserve_permissions"] = True
            if want_omo: dm_kw["with_omo"] = True
            results.append(deploy_machine(by_name[host], **dm_kw))  # type: ignore[arg-type]
        except (FleetDeployError, OSError, subprocess.SubprocessError, ValueError) as exc:
            results.append({"machine": host, "status": "error", "error": str(exc), "cleanup_ok": False, "mcp_render_ok": False, "doctor_ok": False})

    failed_hosts = [str(r.get("machine") or "unknown") for r in results if not _receipt_ok(r, expected_version)]
    output: JsonMap = {"ok": not failed_hosts, "expected_version": expected_version, "results": results}
    if failed_hosts:
        output["failed_hosts"] = failed_hosts
        output["recovery_command"] = _build_recovery_command(failed_hosts, args, want_omo=want_omo)
    if args.hot_reload_lanes:
        import hot_reload_lanes

        output["hot_reload_lanes"] = hot_reload_lanes.hot_reload_lanes()
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 1 if failed_hosts else 0


if __name__ == "__main__":
    sys.exit(main())
