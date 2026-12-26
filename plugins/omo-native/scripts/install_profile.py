#!/usr/bin/env python3
"""Install profile resolution (`lite` / `standard` / `full`) and dynamic MCP rendering."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from collections.abc import Iterable
from typing import Dict, Final, List, Optional, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import engine_installer  # noqa: E402
import fap_installer  # noqa: E402
import hc_fleet_transport  # noqa: E402
import install_backup  # noqa: E402
import install_conflicts  # noqa: E402
import install_tree  # noqa: E402
import omo_paths  # noqa: E402

VALID_PROFILES: Final[Tuple[str, ...]] = ("auto", "lite", "standard", "full")
PROFILE_MANIFEST_NAME: Final[str] = ".install-profile.json"
LITE_ALLOWED_MCPS: Final[frozenset[str]] = frozenset({"relay", "agents"})


def resolve_profile(requested: Optional[str], omo_ai_installed: bool, lite_flag: bool = False) -> Tuple[str, Optional[str]]:
    """Resolve effective install profile (`lite`, `standard`, or `full`) and optional fallback notice."""
    if lite_flag:
        return "lite", None
    if requested is None:
        return "full", None
    req = requested.strip().lower()
    if req == "auto":
        if omo_ai_installed:
            return "standard", None
        return "lite", "[agy-omo] `omo-ai` not found; `--profile auto` falling back to `lite` (Zero-OmO) profile.\n"
    return (req, None) if req in ("lite", "standard", "full") else ("full", None)


def _has_fap_drivers(home: Optional[str]) -> bool:
    override = os.environ.get("FAP_DRIVERS_ROOT", "").strip()
    if override and os.path.isfile(os.path.join(os.path.expanduser(override), "scripts", "cli.ts")):
        return True
    if home is None:
        return bool(fap_installer.find_fap_drivers_root())
    roots = (
        os.path.join(home, ".agents", "skills", "fap-drivers"),
        os.path.join(home, ".fap-drivers-skill-src"),
        os.path.join(home, ".claude", "skills", "fap-drivers"),
        os.path.join(home, ".local", "share", "fap-drivers"),
    )
    return any(os.path.isfile(os.path.join(r, "scripts", "cli.ts")) for r in roots)


def _has_desktop_engine(home: Optional[str], is_win: bool) -> bool:
    override = os.environ.get("SENPI_DESKTOP_ENGINE", "").strip()
    if override and os.path.isfile(override):
        return True
    if home is None:
        return bool(engine_installer.find_engine())
    host = engine_installer.detect_host()
    if not host:
        return False
    fname = engine_installer.engine_filename()
    return any(
        os.path.isfile(p) and (is_win or os.access(p, os.X_OK))
        for p in (os.path.join(home, ".omo", b, "senpi-desktop-engine", host, fname) for b in ("engines", "cache"))
    )


def detect_mcp_readiness(
    home: Optional[str] = None, is_win: Optional[bool] = None,
    omo_ai_root: Optional[str] = None, omo_ai_installed: Optional[bool] = None,
    probes: Optional[Dict[str, bool]] = None,
) -> Dict[str, bool]:
    """Probe runtime prerequisites for each MCP server in `omo-native` and `omo-bundle`."""
    ov = probes or {}
    win = (os.name == "nt") if is_win is None else bool(is_win)
    if home is not None:
        base_path = os.environ.get("PATH", "")
        path_str = os.pathsep.join([p for p in (os.path.join(home, ".local", "bin"), os.path.join(home, ".bun", "bin"), base_path) if p])
    else:
        path_str = omo_paths.extended_env()["PATH"]

    def _p(key: str, default_fn: object) -> bool:  # noqa: OBJECT_OK
        return bool(ov[key]) if key in ov else (bool(default_fn()) if callable(default_fn) else False)

    root = omo_ai_root if omo_ai_root is not None else omo_paths.resolve_omo_root()
    pdir = os.path.join(root, "plugin") if root else ""
    omo_ok = bool(omo_ai_installed) if omo_ai_installed is not None else bool(root and os.path.isdir(os.path.join(pdir, "skills")))
    hc_ok = _p("hc", lambda: bool(shutil.which("hc", path=path_str)))
    codex_ok = _p("codex", lambda: bool(shutil.which("codex", path=path_str)))
    claude_ok = _p("claude", lambda: bool(shutil.which("claude", path=path_str)))
    bsk_bin = _p("bsk_bin", lambda: bool(shutil.which("bsk", path=path_str)))
    bun_bin = shutil.which("bun", path=path_str) or (None if home is not None else omo_paths.find_bun())
    bun_ok = _p("bun_ok", lambda: omo_paths.bun_meets_min(omo_paths.read_bun_version(bun_bin), fap_installer.BUN_MIN_VERSION))
    fap_drv = _p("fap_drivers", lambda: _has_fap_drivers(home))
    desktop_ok = _p("senpi_desktop_engine", lambda: _has_desktop_engine(home, win))
    lsp_ok = _p("lsp_daemon", lambda: bool(omo_ok and os.path.isfile(os.path.join(pdir, "runtime", "lsp-daemon", "dist", "cli.js"))))
    sess_ok = _p("sessions_cli", lambda: bool(omo_ok and os.path.isfile(os.path.join(pdir, "skills", "coding-agent-sessions", "scripts", "cli.ts"))))
    ow_ok = _p("omowright", lambda: bool(omo_ok and os.path.isfile(os.path.join(pdir, "skills", "browser", "scripts", "omowright.mjs"))))
    ast_ok = _p("ast_grep_cli", lambda: bool(omo_ok and os.path.isfile(os.path.join(pdir, "runtime", "ast-grep-mcp", "cli.js"))))
    return {
        "fap": (not win) and bun_ok and fap_drv, "relay": hc_ok, "computer": desktop_ok,
        "lsp": lsp_ok, "sessions": sess_ok, "bsk": ow_ok or bsk_bin, "ast-grep": ast_ok,
        "omo-memory": omo_ok, "agents": True, "agents_lite_ready": codex_ok or claude_ok or hc_ok,
        "visualize": True, "context7": True, "grep_app": True,
    }


def filter_mcp_servers(
    servers: Dict[str, object], profile: str, readiness: Dict[str, bool], skip_mcps: Iterable[str] = ()  # noqa: OBJECT_OK
) -> Tuple[Dict[str, object], List[str]]:  # noqa: OBJECT_OK
    """Filter an `mcpServers` map according to `profile`, `readiness`, and conflict `skip_mcps`."""
    skip_set = set(skip_mcps)
    kept: Dict[str, object] = {}  # noqa: OBJECT_OK
    skipped: List[str] = []
    for name, spec in servers.items():
        if name in skip_set:
            skipped.append(name)
        elif profile == "full":
            kept[name] = spec
        elif profile == "lite":
            ready = readiness.get("relay", False) if name == "relay" else readiness.get("agents_lite_ready", False)
            if name in LITE_ALLOWED_MCPS and ready:
                kept[name] = spec
            else:
                skipped.append(name)
        elif readiness.get(name, True):
            kept[name] = spec
        else:
            skipped.append(name)
    return kept, skipped


def render_mcp_payload(
    src_mcp_path: str, profile: str, readiness: Dict[str, bool], skip_mcps: Iterable[str] = (), is_win: bool = False
) -> Tuple[bytes, List[str], List[str]]:
    """Return `(rendered_bytes, enabled_mcps, skipped_mcps)` for `src_mcp_path` under `profile`."""
    with open(src_mcp_path, encoding="utf-8") as fh:
        data = json.load(fh)
    servers = data.get("mcpServers") if isinstance(data, dict) else None
    if not isinstance(servers, dict):
        return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8"), [], []
    kept, skipped = filter_mcp_servers(servers, profile, readiness, skip_mcps=skip_mcps)
    out_obj = dict(data)
    out_obj["mcpServers"] = kept
    raw_text = json.dumps(out_obj, indent=2, ensure_ascii=False) + "\n"
    raw_bytes = hc_fleet_transport.render_python_commands(raw_text, "windows" if is_win else "unix")
    return raw_bytes, sorted(kept.keys()), sorted(skipped)


def render_installed_mcp_config(
    dst_plugin_dir: str, profile: str, readiness: Dict[str, bool], skip_mcps: Iterable[str] = (), is_win: bool = False
) -> Dict[str, List[str]]:
    """Filter and atomically rewrite `<dst_plugin_dir>/mcp_config.json` without touching source repo."""
    cfg_path = os.path.join(dst_plugin_dir, "mcp_config.json")
    if not os.path.isfile(cfg_path):
        return {"enabled": [], "skipped": []}
    raw_bytes, enabled, skipped = render_mcp_payload(cfg_path, profile, readiness, skip_mcps=skip_mcps, is_win=is_win)
    if not enabled and not skipped:
        return {"enabled": [], "skipped": []}
    install_tree.atomic_write_bytes(cfg_path, raw_bytes)
    return {"enabled": enabled, "skipped": skipped}


def build_profile_manifest_bytes(
    profile: str, enabled_mcps: List[str], skipped_mcps: List[str], conflicts_skipped: Optional[List[str]] = None
) -> bytes:
    """Serialize `.install-profile.json` payload bytes."""
    payload: Dict[str, object] = {  # noqa: OBJECT_OK
        "profile": profile, "enabled_mcps": sorted(set(enabled_mcps)),
        "skipped_mcps": sorted(set(skipped_mcps)), "conflicts_skipped": sorted(set(conflicts_skipped or ())),
        "ts": int(time.time()),
    }
    return (json.dumps(payload, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def write_profile_manifest(
    native_dst_dir: str, profile: str, enabled_mcps: List[str], skipped_mcps: List[str], conflicts_skipped: Optional[List[str]] = None
) -> str:
    """Write `.install-profile.json` into installed `omo-native` directory."""
    manifest_path = os.path.join(native_dst_dir, PROFILE_MANIFEST_NAME)
    os.makedirs(native_dst_dir, exist_ok=True)
    install_tree.atomic_write_bytes(manifest_path, build_profile_manifest_bytes(profile, enabled_mcps, skipped_mcps, conflicts_skipped))
    return manifest_path


def read_profile_manifest(native_dir: Optional[str] = None) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    """Read `.install-profile.json` from `native_dir` or default installed `omo-native` location."""
    default_path = os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "omo-native", PROFILE_MANIFEST_NAME)
    candidates: List[str] = [os.path.join(native_dir, PROFILE_MANIFEST_NAME)] if native_dir else []
    if not native_dir or os.path.basename(os.path.dirname(os.path.dirname(os.path.abspath(native_dir)))) != "config":
        candidates.append(default_path)
    for path in candidates:
        if not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as fh:
                loaded = json.load(fh)
            if isinstance(loaded, dict):
                return loaded
        except (OSError, ValueError):
            continue
    return None


def is_lite_profile(native_dir: Optional[str] = None) -> bool:
    """Return True when the active installed profile manifest records `lite` mode."""
    manifest = read_profile_manifest(native_dir)
    return bool(manifest and manifest.get("profile") == "lite")


def collect_backup_targets(
    gemini_cfg_dir: str, agy_cli_dir: str, plugins_dir: str, home: Optional[str] = None
) -> List[str]:
    """Return installer-managed target file paths that should be snapshotted before overwriting."""
    base_home = os.path.abspath(home) if home else os.path.dirname(os.path.dirname(os.path.abspath(gemini_cfg_dir)))
    targets = [
        os.path.join(gemini_cfg_dir, "config.json"), os.path.join(agy_cli_dir, "settings.json"),
        os.path.join(agy_cli_dir, "statusline-prefs.json"),
        os.path.join(plugins_dir, "omo-native", "mcp_config.json"), os.path.join(plugins_dir, "omo-bundle", "mcp_config.json"),
        os.path.join(plugins_dir, "omo-native", PROFILE_MANIFEST_NAME),
        os.path.join(base_home, ".claude", "settings.json"), os.path.join(base_home, ".omo", "agy-omo.jsonc"),
    ]
    return targets + [os.path.join(gemini_cfg_dir, "skills", s, "SKILL.md") for s in install_tree.GLOBAL_SLASH_SKILLS]


def _scoped_dirs(home: str, gemini_cfg_dir: str, agy_cli_dir: str, plugins_dir: str) -> Tuple[str, str, str, str]:
    plug_abs, gem_abs = os.path.abspath(plugins_dir), os.path.abspath(gemini_cfg_dir)
    if os.path.dirname(plug_abs) != gem_abs:
        base = os.path.dirname(plug_abs)
        return base, base, os.path.join(base, "antigravity-cli"), plug_abs
    return os.path.abspath(home), gem_abs, os.path.abspath(agy_cli_dir), plug_abs


def preflight_install(
    home: str, gemini_cfg_dir: str, agy_cli_dir: str, plugins_dir: str,
    is_win: bool, native_src_dir: str, fix_conflicts: bool, skip_conflicting_mcps: bool,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Run conflict scan/fix and pre-install snapshot backup safely scoped to target dirs."""
    s_home, s_gem, s_cli, s_plug = _scoped_dirs(home, gemini_cfg_dir, agy_cli_dir, plugins_dir)
    backup_root = install_backup.default_backup_root(s_home)
    scan = install_conflicts.scan_conflicts(s_home, s_gem, s_cli, s_plug, is_win=is_win, native_src_dir=native_src_dir)
    backup = install_backup.create_backup(collect_backup_targets(s_gem, s_cli, s_plug, home=s_home), backup_root, label="install")
    resolved = (
        install_conflicts.apply_conflict_fixes(scan, s_home, s_gem, s_cli, s_plug, is_win=is_win, native_src_dir=native_src_dir, backup_root=backup_root)
        if fix_conflicts
        else {**scan, "fixes_applied": []}
    )
    has_custom_sl = any(isinstance(c, dict) and c.get("kind") == "statusline" for c in (resolved.get("conflicts") or []))
    return {
        "conflicts": resolved, "backup": backup, "scoped_home": s_home,
        "skip_mcps": list(resolved.get("skip_mcps") or []) if (fix_conflicts or skip_conflicting_mcps) else [],
        "skip_global_skills": set(resolved.get("skip_global_skills") or []) if fix_conflicts else set(),
        "preserve_statusline": bool(fix_conflicts and has_custom_sl),
    }


def apply_post_copy_profile(
    plugins_dir: str, profile: str, omo_ai_root: str, omo_ai_installed: bool,
    skip_mcps: Iterable[str], is_win: bool, home: Optional[str] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Render installed MCP configs according to profile and write `.install-profile.json`."""
    readiness = detect_mcp_readiness(home=home, is_win=is_win, omo_ai_root=omo_ai_root, omo_ai_installed=omo_ai_installed)
    skip_list = sorted(set(skip_mcps))
    native_dst, bundle_dst = os.path.join(plugins_dir, "omo-native"), os.path.join(plugins_dir, "omo-bundle")
    nat_res = render_installed_mcp_config(native_dst, profile, readiness, skip_mcps=skip_list, is_win=is_win)
    bun_res = render_installed_mcp_config(bundle_dst, profile, readiness, skip_mcps=skip_list, is_win=is_win) if profile != "lite" and os.path.isdir(bundle_dst) else {"enabled": [], "skipped": []}
    enabled = sorted(set(nat_res["enabled"]) | set(bun_res["enabled"]))
    skipped = sorted(set(nat_res["skipped"]) | set(bun_res["skipped"]))
    manifest_path = write_profile_manifest(native_dst, profile, enabled, skipped, conflicts_skipped=skip_list) if os.path.isdir(native_dst) else None
    return {"profile": profile, "enabled_mcps": enabled, "skipped_mcps": skipped, "conflicts_skipped": skip_list, "manifest_path": manifest_path}
