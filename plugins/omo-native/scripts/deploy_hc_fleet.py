#!/usr/bin/env python3
"""Idempotent fleet deployment for `omo-native`, `omo-bundle` sync, settings, and `hc` templates."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Dict, Final, List, Optional, Tuple, Union

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import install_profile  # noqa: E402
import native_core_bin  # noqa: E402
from hc_fleet_config import (  # noqa: E402, F401
    LEGACY_BUNDLE_DUPES, cleanup_legacy_bundle, collect_bundle_files, deploy_cli_shim_and_statusline,
    deploy_full_permissions_env, merge_agy_configs, prune_remote_orphans, render_bundle_os_file,
    sync_agy_omo_jsonc_remote, sync_dori_config_remote, sync_omo_jsonc_remote,
)
from hc_fleet_transport import (  # noqa: E402
    HOME, PLUGIN_ROOT, FleetDeployError, detect_os, list_machines, merge_json_remote,
    pick_codex_slug, probe_remote_codex_models, remote_write, render_for_os, render_template_for_host, run_hc,
)

__all__ = [
    "LEGACY_BUNDLE_DUPES", "OMO_BUNDLE_SYNC_FILES", "TEMPLATE_NAMES",
    "collect_plugin_files", "collect_template_names", "deploy_machine", "main", "pick_codex_slug", "render_template_for_host",
]

TEMPLATES_ROOT: Final[str] = (
    os.path.join(os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming"), "herdr-core", "templates")
    if os.name == "nt"
    else os.path.join(HOME, ".config", "herdr-core", "templates")
)
OMO_BUNDLE_ROOT: Final[str] = os.path.join(HOME, ".gemini", "config", "plugins", "omo-bundle")

ROOT_EXCLUDED_FILES: Final[frozenset[str]] = frozenset({
    "hooks.json", "mcp_config.json", ".synced-omo-agents.json",
    ".linked-omo-skills.json", ".install-profile.json", ".DS_Store",
})
SKIP_WALK_DIRS: Final[frozenset[str]] = frozenset({"__pycache__", ".git", ".pytest_cache"})

OMO_BUNDLE_SYNC_FILES: Final[Tuple[str, ...]] = (
    "plugin.json", "hooks.json", "mcp_config.json", "assets/logo.svg",
    "scripts/bundle_mcp_stdio.py", "scripts/ast_grep_mcp.py", "scripts/bsk_mcp.py",
    "scripts/link_omo_skills.py", "scripts/skill_compiler.py", "scripts/omo_memory_win.py",
    "scripts/omo_memory_git.py", "scripts/omo_memory_notes.py", "scripts/omo_memory_projection.py",
    "scripts/omo_memory_mutations.py", "scripts/omo_memory_core.py", "scripts/omo_memory_recall.py",
    "scripts/omo_memory_ops.py", "scripts/omo_memory_doctor.py", "scripts/omo_memory_memfs.py",
    "scripts/omo_memory_admin.py", "scripts/omo_memory_mcp_schema.py", "scripts/omo_memory_mcp.py",
    "scripts/omo_paths.py", "scripts/omowright_run.mjs", "skills/browser/SKILL.md", "rules/AGENTS.md",
)

_DEFAULT_TEMPLATE_NAMES: Final[Tuple[str, ...]] = (
    "agy.md", "agy-orch.md", "agy-carbon.md", "agy-neon.md",
    "codex-sol.md", "codex-sol-fast.md", "codex-astra.md",
    "codex-reviewer.md", "codex-quick.md", "codex-quick-fast.md",
    "claude.md", "claude-worker.md", "claude-opus.md", "claude-fable.md",
    "claude-architect.md", "claude-reviewer.md", "claude-quick.md",
    "omo-isolated.md",
)


def collect_template_names(templates_root: str = TEMPLATES_ROOT) -> List[str]:
    """Dynamically list `.md` `hc` template filenames from `templates_root`."""
    if not os.path.isdir(templates_root):
        return []
    return sorted(f for f in os.listdir(templates_root) if f.endswith(".md") and os.path.isfile(os.path.join(templates_root, f)))


TEMPLATE_NAMES: Final[List[str]] = collect_template_names() or list(_DEFAULT_TEMPLATE_NAMES)


class MachineDeployResult(TypedDict, total=False):
    machine: str
    status: str
    reason: str
    os: str
    profile: str
    plugin_files_count: int
    templates_deployed: List[str]
    engine_busy: bool
    engine_restart_required: bool
    omo_config_synced: bool
    agy_omo_config_synced: bool
    dori_config_synced: bool
    omo_sync: Dict[str, Union[str, bool, int, List[str], Dict[str, str]]]
    doctor: Optional[Dict[str, Union[str, bool, int, List[str], Dict[str, str]]]]
    error: str


class DeployOutput(TypedDict, total=False):
    results: List[MachineDeployResult]
    hot_reload_lanes: Dict[str, Union[bool, List[str], List[Dict[str, Union[str, bool, int]]]]]


def collect_plugin_files(plugin_root: str = PLUGIN_ROOT) -> List[str]:
    """Dynamically walk `plugin_root` returning relative paths (excluding OS-rendered/cache files)."""
    files: List[str] = []
    for cur_dir, dirnames, filenames in os.walk(plugin_root):
        is_root = os.path.abspath(cur_dir) == os.path.abspath(plugin_root)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_WALK_DIRS and not (is_root and d == "bin"))
        for fname in sorted(filenames):
            if fname.endswith((".pyc", ".pyo")) or fname == ".DS_Store":
                continue
            rel = os.path.relpath(os.path.join(cur_dir, fname), plugin_root).replace(os.sep, "/")
            if rel in ROOT_EXCLUDED_FILES:
                continue
            files.append(rel)
    return sorted(files)


def _run_remote_checks(
    name: str, os_kind: str, upgrade_omo: bool, is_lite: bool = False
) -> Tuple[
    Dict[str, Union[str, bool, int, List[str], Dict[str, str]]],
    Optional[Dict[str, Union[str, bool, int, List[str], Dict[str, str]]]],
]:
    sync_flag = "--upgrade --no-fleet" if upgrade_omo else "--sync"
    if os_kind == "windows":
        doc_cmd = r'python -X utf8 -I "%USERPROFILE%\.gemini\config\plugins\omo-native\scripts\doctor.py"'
        sync_cmd = rf'python -X utf8 -I "%USERPROFILE%\.gemini\config\plugins\omo-native\scripts\omo_sync.py" {sync_flag}'
    else:
        path_prefix = 'export PATH="$HOME/.bun/bin:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"; '
        doc_cmd = path_prefix + 'python3 -I "$HOME/.gemini/config/plugins/omo-native/scripts/doctor.py"'
        sync_cmd = path_prefix + f'python3 -I "$HOME/.gemini/config/plugins/omo-native/scripts/omo_sync.py" {sync_flag}'

    if is_lite:
        omo_sync_res: Dict[str, Union[str, bool, int, List[str], Dict[str, str]]] = {"skipped": "lite_profile"}
    else:
        sync_res = run_hc(["exec", "--on", name, sync_cmd], timeout=240)
        if sync_res.returncode != 0:
            err_text = (sync_res.stderr.decode("utf-8", errors="replace") or sync_res.stdout.decode("utf-8", errors="replace")).strip()
            raise FleetDeployError(f"omo_sync.py {sync_flag} failed on {name}: {err_text}")
        sync_out = sync_res.stdout.decode("utf-8", errors="replace").strip()
        try:
            omo_sync_res = json.loads(sync_out) if sync_out.startswith("{") else {"raw": sync_out}
        except json.JSONDecodeError:
            omo_sync_res = {"raw": sync_out}

    doc_json = None
    doc_res = run_hc(["exec", "--on", name, doc_cmd], timeout=20)
    if doc_res.returncode == 0:
        try:
            loaded_doc = json.loads(doc_res.stdout.decode("utf-8", errors="replace"))
            if isinstance(loaded_doc, dict):
                doc_json = loaded_doc
        except json.JSONDecodeError:
            doc_json = None
    return omo_sync_res, doc_json


def _disable_bundle_in_config(obj: Dict[str, object]) -> Dict[str, object]:  # noqa: OBJECT_OK
    plugins = obj.get("plugins")
    if isinstance(plugins, dict) and isinstance(plugins.get("omo-bundle"), dict):
        plugins["omo-bundle"]["enabled"] = False
    return obj


def deploy_machine(
    machine_info: Dict[str, Union[str, int, bool]],
    upgrade_omo: bool = False,
    sync_omo_config: bool = False,
    profile: Optional[str] = None,
) -> MachineDeployResult:
    """Deploy `omo-native`, `omo-bundle` sync files (unless `lite`), settings, `hc` templates, and `omo_sync`."""
    name = str(machine_info["name"])
    if machine_info.get("state") != "connected":
        probe = run_hc(["exec", "--on", name, "echo ok"], timeout=15)
        if probe.returncode != 0:
            return {"machine": name, "status": "unreachable", "reason": str(machine_info.get("why") or probe.stderr.decode("utf-8", errors="replace").strip())}

    os_kind = detect_os(name)
    eff_profile = ("lite" if (install_profile.is_lite_profile(PLUGIN_ROOT) or not os.path.isdir(OMO_BUNDLE_ROOT)) else "full") if profile == "auto" else profile
    is_lite = eff_profile == "lite"
    native_files = collect_plugin_files()
    files_synced: List[str] = []
    for rel in native_files:
        with open(os.path.join(PLUGIN_ROOT, rel), "rb") as f:
            blob = f.read()
        remote_write(name, f".gemini/config/plugins/omo-native/{rel}", blob)
        if rel in ("skills/orchestrator/SKILL.md", "skills/orch/SKILL.md", "skills/sl/SKILL.md", "skills/gui/SKILL.md"):
            remote_write(name, f".gemini/config/{rel}", blob)
        files_synced.append(rel)
    native_deployed = native_core_bin.deploy_remote_binary(name, os_kind)
    with open(os.path.join(PLUGIN_ROOT, "hooks.json"), encoding="utf-8") as fh:
        hooks_blob = native_core_bin.render_hooks_for_os(fh.read(), os_kind, has_native_bin=native_deployed)
    remote_write(name, ".gemini/config/plugins/omo-native/hooks.json", hooks_blob)
    files_synced.append("hooks.json")

    if is_lite:
        mcp_bytes, enabled_mcps, skipped_mcps = install_profile.render_mcp_payload(
            os.path.join(PLUGIN_ROOT, "mcp_config.json"), "lite", {"relay": True, "agents_lite_ready": True}, is_win=(os_kind == "windows")
        )
        remote_write(name, ".gemini/config/plugins/omo-native/mcp_config.json", mcp_bytes)
        remote_write(name, ".gemini/config/plugins/omo-native/.install-profile.json", install_profile.build_profile_manifest_bytes("lite", enabled_mcps, skipped_mcps))
        files_synced.append("mcp_config.json")
    else:
        remote_write(name, ".gemini/config/plugins/omo-native/mcp_config.json", render_for_os("mcp_config.json", os_kind))
        files_synced.append("mcp_config.json")
        cleanup_legacy_bundle(name, os_kind)
        bundle_files = collect_bundle_files(OMO_BUNDLE_ROOT) or [r for r in OMO_BUNDLE_SYNC_FILES if r not in ("hooks.json", "mcp_config.json")]
        for bundle_rel in bundle_files:
            bundle_src = os.path.join(OMO_BUNDLE_ROOT, bundle_rel)
            if os.path.isfile(bundle_src):
                with open(bundle_src, "rb") as f:
                    remote_write(name, f".gemini/config/plugins/omo-bundle/{bundle_rel}", f.read())
        for brel in ("hooks.json", "mcp_config.json"):
            rendered = render_bundle_os_file(OMO_BUNDLE_ROOT, brel, os_kind)
            if rendered is not None:
                remote_write(name, f".gemini/config/plugins/omo-bundle/{brel}", rendered)
        prune_remote_orphans(name, os_kind, native_files, bundle_files)

    merge_agy_configs(name, deploy_cli_shim_and_statusline(name, os_kind, native_core=native_deployed))
    if is_lite:
        merge_json_remote(name, ".gemini/config/config.json", _disable_bundle_in_config)
    deploy_full_permissions_env(name, os_kind)
    omo_cfg_synced = sync_omo_jsonc_remote(name) if sync_omo_config else False
    agy_cfg_synced = sync_agy_omo_jsonc_remote(name)
    dori_cfg_synced = sync_dori_config_remote(name)
    tmpl_prefix = "AppData/Roaming/herdr-core/templates" if os_kind == "windows" else ".config/herdr-core/templates"
    remote_codex = probe_remote_codex_models(name)
    active_templates = collect_template_names(TEMPLATES_ROOT) or list(TEMPLATE_NAMES)
    for tmpl in active_templates:
        with open(os.path.join(TEMPLATES_ROOT, tmpl), "rb") as f:
            remote_write(name, f"{tmpl_prefix}/{tmpl}", render_template_for_host(tmpl, f.read(), remote_codex))

    omo_sync_res, doc_json = _run_remote_checks(name, os_kind, upgrade_omo, is_lite=is_lite)
    audit_obj = omo_sync_res.get("audit")
    if isinstance(audit_obj, dict) and (audit_obj.get("broken_adapters") or audit_obj.get("stale_linked_skills")):
        raise FleetDeployError(f"Post-sync audit failed on {name}: {audit_obj.get('status')}")
    result: MachineDeployResult = {
        "machine": name, "status": "deployed", "os": os_kind,
        "plugin_files_count": len(files_synced), "templates_deployed": list(active_templates),
        "engine_busy": bool(omo_sync_res.get("engine_busy")),
        "engine_restart_required": bool(omo_sync_res.get("engine_restart_required")),
        "omo_config_synced": omo_cfg_synced, "agy_omo_config_synced": agy_cfg_synced, "dori_config_synced": dori_cfg_synced,
        "omo_sync": omo_sync_res, "doctor": doc_json,
    }
    if eff_profile:
        result["profile"] = eff_profile
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description="Deploy omo-native, settings, and hc templates to hc machines.")
    parser.add_argument("--only", nargs="+", help="Restrict deployment to specific machine name(s).")
    parser.add_argument("--profile", choices=install_profile.VALID_PROFILES, default=None, help="Install profile (auto, lite, standard, full).")
    parser.add_argument("--upgrade-omo", action="store_true", help="Upgrade global `omo-ai` via bun if outdated and sync adapters.")
    parser.add_argument("--sync-omo-config", action="store_true", help="Also sync local `~/.omo/omo.jsonc` to every remote hc machine.")
    parser.add_argument("--hot-reload-lanes", action="store_true", help="Send non-disruptive hot-reload notice to live sibling agy lanes.")
    args = parser.parse_args()

    machines = list_machines()
    if args.only:
        wanted = set(args.only)
        machines = [m for m in machines if m.get("name") in wanted]

    results: List[MachineDeployResult] = []
    for m in machines:
        try:
            results.append(deploy_machine(m, upgrade_omo=args.upgrade_omo, sync_omo_config=args.sync_omo_config, profile=args.profile))
        except (FleetDeployError, OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            results.append({"machine": str(m.get("name") or "unknown"), "status": "error", "error": str(exc)})

    output: DeployOutput = {"results": results}
    if args.hot_reload_lanes:
        import hot_reload_lanes

        output["hot_reload_lanes"] = hot_reload_lanes.hot_reload_lanes()
    print(json.dumps(output, indent=2, ensure_ascii=False))
    return 1 if any(r.get("status") == "error" for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
