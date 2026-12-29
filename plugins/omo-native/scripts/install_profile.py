#!/usr/bin/env python3
"""Install profile resolution (`standalone` / `lite`) and dynamic MCP rendering."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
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

VALID_PROFILES: Final[Tuple[str, ...]] = ("auto", "standalone", "lite", "standard", "full")
PROFILE_MANIFEST_NAME: Final[str] = ".install-profile.json"
LITE_ALLOWED_MCPS: Final[frozenset[str]] = frozenset({"relay", "agents"})
STANDALONE_FALLBACK_WRAPPER_MCPS: Final[frozenset[str]] = frozenset({"lsp", "computer", "ast-grep", "bsk"})


def resolve_profile(requested: Optional[str], omo_ai_installed: bool = False, lite_flag: bool = False) -> Tuple[str, Optional[str]]:
    """Resolve effective install profile (`standalone` or `lite`) and optional notice."""
    _ = omo_ai_installed
    return ("lite", None) if (lite_flag or (requested is not None and requested.strip().lower() == "lite")) else ("standalone", None)


def _is_exec_file(path: str, is_win: bool) -> bool:
    return os.path.isfile(path) and (is_win or os.access(path, os.X_OK))


def _which_bin(base: str, path_str: str, is_win: bool) -> Optional[str]:
    mode = os.F_OK if is_win else (os.F_OK | os.X_OK)
    names = (f"{base}.exe", base) if is_win else (base,)
    return next((p for n in names for p in (shutil.which(n, mode=mode, path=path_str),) if p), None)


def _env_exec(env_keys: Tuple[str, ...], is_win: bool) -> bool:
    return any(val and _is_exec_file(os.path.expanduser(val), is_win) for val in (os.environ.get(k, "").strip() for k in env_keys))


def _has_engine_bin(home: Optional[str], pkg: str, base: str, is_win: bool, subdirs: Tuple[str, ...] = ("engines",)) -> bool:
    host = engine_installer.detect_host()
    if not host:
        return False
    base_omo = os.path.join(home, ".omo") if home is not None else omo_paths.omo_home()
    fname = f"{base}.exe" if is_win else base
    return any(_is_exec_file(os.path.join(base_omo, sub, pkg, host, fname), is_win) for sub in subdirs)


def _has_fap_drivers(home: Optional[str]) -> bool:
    override = os.environ.get("FAP_DRIVERS_ROOT", "").strip()
    if override and os.path.isfile(os.path.join(os.path.expanduser(override), "scripts", "cli.ts")):
        return True
    if home is None:
        return bool(fap_installer.find_fap_drivers_root())
    rels = ((".agents", "skills", "fap-drivers"), (".fap-drivers-skill-src",), (".claude", "skills", "fap-drivers"), (".local", "share", "fap-drivers"))
    return any(os.path.isfile(os.path.join(home, *rel, "scripts", "cli.ts")) for rel in rels)


def _has_ast_grep(path_str: str, is_win: bool) -> bool:
    if _which_bin("ast-grep", path_str, is_win):
        return True
    sg = _which_bin("sg", path_str, is_win)
    if not sg:
        return False
    try:
        proc = subprocess.run([sg, "--version"], capture_output=True, text=True, timeout=3, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode == 0 and "ast-grep" in ((proc.stdout or "") + (proc.stderr or "")).lower()


def _has_desktop_engine(home: Optional[str], path_str: str, is_win: bool) -> bool:
    return (
        _env_exec(("AGY_DESKTOP_MCP_BIN", "SENPI_DESKTOP_ENGINE"), is_win)
        or _has_engine_bin(home, "cua-driver", "cua-driver", is_win)
        or _has_engine_bin(home, "senpi-desktop-engine", "senpi-desktop-engine", is_win, ("engines", "cache"))
        or bool(_which_bin("cua-driver", path_str, is_win))
        or (home is None and bool(engine_installer.find_engine()))
    )


def detect_mcp_readiness(
    home: Optional[str] = None, is_win: Optional[bool] = None,
    omo_ai_root: Optional[str] = None, omo_ai_installed: Optional[bool] = None,
    probes: Optional[Dict[str, bool]] = None,
) -> Dict[str, bool]:
    """Probe standalone runtime prerequisites for each MCP server in `omo-native` and `omo-bundle`."""
    _ = (omo_ai_root, omo_ai_installed)
    ov, win = (probes or {}), ((os.name == "nt") if is_win is None else bool(is_win))
    path_str = (
        os.pathsep.join([p for p in (os.path.join(home, ".local", "bin"), os.path.join(home, ".bun", "bin"), os.environ.get("PATH", "")) if p])
        if home is not None
        else omo_paths.extended_env()["PATH"]
    )

    def _p(key: str, default_fn: object, *aliases: str) -> bool:  # noqa: OBJECT_OK
        for k in (key,) + aliases:
            if k in ov:
                return bool(ov[k])
        return bool(default_fn()) if callable(default_fn) else False

    def _bun_ready() -> bool:
        bun_bin = _which_bin("bun", path_str, win) or (None if home is not None else omo_paths.find_bun())
        return omo_paths.bun_meets_min(omo_paths.read_bun_version(bun_bin), fap_installer.BUN_MIN_VERSION)

    hc_ok = _p("hc", lambda: bool(_which_bin("hc", path_str, win)), "relay")
    codex_ok, claude_ok = _p("codex", lambda: bool(_which_bin("codex", path_str, win))), _p("claude", lambda: bool(_which_bin("claude", path_str, win)))
    fap_ok = (not win) and (bool(ov["fap"]) if "fap" in ov else (_p("bun_ok", _bun_ready) and _p("fap_drivers", lambda: _has_fap_drivers(home))))
    ast_ok = _p("ast-grep", lambda: _has_ast_grep(path_str, win), "ast_grep", "ast_grep_cli")
    bsk_ok = _p("bsk", lambda: _env_exec(("BSK_BIN",), win) or bool(_which_bin("bsk", path_str, win)), "bsk_bin")
    lsp_ok = _p("lsp", lambda: _env_exec(("AGY_LSP_BIN",), win) or _has_engine_bin(home, "agent-lsp", "agent-lsp", win) or bool(_which_bin("agent-lsp", path_str, win)), "lsp_daemon")
    comp_ok = _p("computer", lambda: _has_desktop_engine(home, path_str, win), "senpi_desktop_engine")
    return {
        "fap": fap_ok, "relay": hc_ok, "computer": comp_ok,
        "lsp": lsp_ok, "sessions": True, "bsk": bsk_ok, "ast-grep": ast_ok,
        "omo-memory": True, "agents": True, "agents_lite_ready": codex_ok or claude_ok or hc_ok,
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
        elif profile == "lite":
            ready = readiness.get("relay", False) if name == "relay" else readiness.get("agents_lite_ready", False)
            if name in LITE_ALLOWED_MCPS and ready:
                kept[name] = spec
            else:
                skipped.append(name)
        elif readiness.get(name, True) or name in STANDALONE_FALLBACK_WRAPPER_MCPS:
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
    raw_text = json.dumps({**data, "mcpServers": kept}, indent=2, ensure_ascii=False) + "\n"
    return hc_fleet_transport.render_python_commands(raw_text, "windows" if is_win else "unix"), sorted(kept.keys()), sorted(skipped)


def render_installed_mcp_config(
    dst_plugin_dir: str, profile: str, readiness: Dict[str, bool], skip_mcps: Iterable[str] = (), is_win: bool = False
) -> Dict[str, List[str]]:
    """Filter and atomically rewrite `<dst_plugin_dir>/mcp_config.json` without touching source repo."""
    cfg_path = os.path.join(dst_plugin_dir, "mcp_config.json")
    if not os.path.isfile(cfg_path):
        return {"enabled": [], "skipped": []}
    raw_bytes, enabled, skipped = render_mcp_payload(cfg_path, profile, readiness, skip_mcps=skip_mcps, is_win=is_win)
    if enabled or skipped:
        install_tree.atomic_write_bytes(cfg_path, raw_bytes)
    return {"enabled": enabled, "skipped": skipped}


def build_profile_manifest_bytes(
    profile: str, enabled_mcps: List[str], skipped_mcps: List[str], conflicts_skipped: Optional[List[str]] = None
) -> bytes:
    """Serialize `.install-profile.json` payload bytes."""
    payload: Dict[str, object] = {  # noqa: OBJECT_OK
        "profile": profile, "enabled_mcps": sorted(set(enabled_mcps)),
        "skipped_mcps": sorted(set(skipped_mcps)), "conflicts_skipped": sorted(set(conflicts_skipped or ())), "ts": int(time.time()),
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


def collect_backup_targets(gemini_cfg_dir: str, agy_cli_dir: str, plugins_dir: str, home: Optional[str] = None) -> List[str]:
    """Return installer-managed target file paths that should be snapshotted before overwriting."""
    base_home = os.path.abspath(home) if home else os.path.dirname(os.path.dirname(os.path.abspath(gemini_cfg_dir)))
    targets = [
        os.path.join(gemini_cfg_dir, "config.json"), os.path.join(agy_cli_dir, "settings.json"), os.path.join(agy_cli_dir, "statusline-prefs.json"),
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
    resolved = install_conflicts.apply_conflict_fixes(scan, s_home, s_gem, s_cli, s_plug, is_win=is_win, native_src_dir=native_src_dir, backup_root=backup_root) if fix_conflicts else {**scan, "fixes_applied": []}
    has_custom_sl = any(isinstance(c, dict) and c.get("kind") == "statusline" for c in (resolved.get("conflicts") or []))
    return {
        "conflicts": resolved, "backup": backup, "scoped_home": s_home,
        "skip_mcps": list(resolved.get("skip_mcps") or []) if (fix_conflicts or skip_conflicting_mcps) else [],
        "skip_global_skills": set(resolved.get("skip_global_skills") or []) if fix_conflicts else set(),
        "preserve_statusline": bool(fix_conflicts and has_custom_sl),
    }


def apply_post_copy_profile(
    plugins_dir: str, profile: str, omo_ai_root: str = "", omo_ai_installed: bool = False,
    skip_mcps: Iterable[str] = (), is_win: bool = False, home: Optional[str] = None,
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
