#!/usr/bin/env python3
"""Preflight conflict detector and safe auto-fixer for Antigravity OmO installs."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from typing import Dict, Final, List, Optional, Set, Tuple
from urllib.parse import urlparse

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hc_fleet_transport  # noqa: E402
import install_backup  # noqa: E402
import install_tree  # noqa: E402

OUR_PLUGINS: Final[frozenset[str]] = frozenset({"omo-native", "omo-bundle"})
OUR_MCPS: Final[frozenset[str]] = frozenset({
    "agents", "computer", "lsp", "sessions", "relay", "visualize", "fap",
    "context7", "grep_app", "bsk", "ast-grep", "omo-memory",
})
REMOTE_HOST_MAP: Final[Dict[str, str]] = {"mcp.context7.com": "context7", "mcp.grep.app": "grep_app"}
EXACT_ROLE_ALIASES: Final[Dict[str, str]] = {"memory": "omo-memory", "omo_memory": "omo-memory", "memfs": "omo-memory"}
ROLE_ALIAS_MAP: Final[Dict[str, str]] = {
    "playwright": "bsk", "chrome-devtools": "bsk", "chrome_devtools": "bsk", "puppeteer": "bsk",
    "ast_grep": "ast-grep", "astgrep": "ast-grep", "grep-app": "grep_app", "grepapp": "grep_app",
    "context-7": "context7", "computer-use": "computer", "computer_use": "computer", "language-server": "lsp",
}
_OWN_SKILL_MARKERS: Final[Tuple[str, ...]] = ("agy-omo", "[omo-native ", "agy-omo-plugins", "Antigravity CLI ↔ GUI App Instant Bridge")
_MAIN_AGENT_RE: Final[re.Pattern[str]] = re.compile(r"(?im)^\s*mainAgent\s*:\s*true\s*$")
_WIN_PY3_RE: Final[re.Pattern[str]] = re.compile(r'(?:"python3"|\bpython3\s)')


def _conflict(kind: str, source: str, message: str, fixable: bool = True, **extra: object) -> Dict[str, object]:  # noqa: OBJECT_OK
    return {"kind": kind, "severity": "warn", "source": source, "fixable": fixable, "message": message, **extra}


def _read_json_dict(path: str) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    try:
        with open(path, encoding="utf-8-sig") as fh:
            loaded = json.load(fh)
        return loaded if isinstance(loaded, dict) else None
    except (OSError, ValueError):
        return None


def _resolve_paths(
    home: Optional[str], gemini_cfg_dir: Optional[str], agy_cli_dir: Optional[str], plugins_dir: Optional[str]
) -> Tuple[str, str, str, str]:
    base = os.path.abspath(home) if home else os.path.expanduser("~")
    gem = os.path.abspath(gemini_cfg_dir) if gemini_cfg_dir else os.path.join(base, ".gemini", "config")
    cli = os.path.abspath(agy_cli_dir) if agy_cli_dir else os.path.join(base, ".gemini", "antigravity-cli")
    return base, gem, cli, os.path.abspath(plugins_dir) if plugins_dir else os.path.join(gem, "plugins")


def _match_mcp_conflict(srv_name: str, spec: Dict[str, object]) -> Optional[Tuple[str, str]]:  # noqa: OBJECT_OK
    norm = srv_name.strip().lower()
    if srv_name in OUR_MCPS or norm in OUR_MCPS:
        return (srv_name if srv_name in OUR_MCPS else norm), "name"
    raw_url = spec.get("url")
    if isinstance(raw_url, str) and raw_url.strip():
        host = (urlparse(raw_url.strip()).hostname or "").lower()
        if host in REMOTE_HOST_MAP:
            return REMOTE_HOST_MAP[host], "url"
    if norm in EXACT_ROLE_ALIASES:
        return EXACT_ROLE_ALIASES[norm], "role_alias"
    if norm in ROLE_ALIAS_MAP:
        return ROLE_ALIAS_MAP[norm], "role_alias"
    return next(((target, "role_alias") for alias, target in ROLE_ALIAS_MAP.items() if alias in norm), None)


def _scan_mcp_conflicts(gemini_cfg_dir: str, agy_cli_dir: str, plugins_dir: str) -> Tuple[List[Dict[str, object]], Set[str]]:  # noqa: OBJECT_OK
    conflicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    skip_mcps: Set[str] = set()
    cfg_paths = [os.path.join(agy_cli_dir, "mcp_config.json"), os.path.join(gemini_cfg_dir, "mcp_config.json")]
    if os.path.isdir(plugins_dir):
        cfg_paths.extend(
            os.path.join(plugins_dir, n, "mcp_config.json")
            for n in sorted(os.listdir(plugins_dir))
            if n not in OUR_PLUGINS and os.path.isfile(os.path.join(plugins_dir, n, "mcp_config.json"))
        )
    for cfg_path in cfg_paths:
        data = _read_json_dict(cfg_path)
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers, dict):
            continue
        for srv_name, spec in sorted(servers.items()):
            matched = _match_mcp_conflict(str(srv_name), spec) if isinstance(spec, dict) else None
            if not matched:
                continue
            our_mcp, reason = matched
            skip_mcps.add(our_mcp)
            conflicts.append(_conflict(
                "mcp", cfg_path, f"Existing MCP '{srv_name}' conflicts with '{our_mcp}' ({reason}); will skip '{our_mcp}'.",
                our_mcp=our_mcp, existing_name=str(srv_name), match_by=reason,
            ))
    return conflicts, skip_mcps


def _frontmatter_has_main_agent(path: str) -> bool:
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            lines = fh.readlines()
    except OSError:
        return False
    if not lines or lines[0].strip() != "---":
        return False
    fm: List[str] = []
    for line in lines[1:]:
        if line.strip() == "---":
            break
        fm.append(line)
    return bool(_MAIN_AGENT_RE.search("".join(fm)))


def _scan_main_agent_conflicts(plugins_dir: str) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    conflicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    if not os.path.isdir(plugins_dir):
        return conflicts
    for pname in sorted(os.listdir(plugins_dir)):
        pdir = os.path.join(plugins_dir, pname)
        if pname in OUR_PLUGINS or not os.path.isdir(pdir):
            continue
        pjson = os.path.join(pdir, "plugin.json")
        meta = _read_json_dict(pjson)
        if isinstance(meta, dict) and meta.get("mainAgent") is True:
            conflicts.append(_conflict("main_agent", pjson, f"Plugin '{pname}' sets mainAgent: true in plugin.json, suppressing native swarm/exit_plan_mode.", fixable=False, plugin=pname, agent=pname))
        agents_dir = os.path.join(pdir, "agents")
        for fn in sorted(os.listdir(agents_dir)) if os.path.isdir(agents_dir) else []:
            apath = os.path.join(agents_dir, fn)
            if fn.endswith(".md") and _frontmatter_has_main_agent(apath):
                aname = os.path.splitext(fn)[0]
                conflicts.append(_conflict("main_agent", apath, f"Plugin '{pname}' agent '{aname}' sets mainAgent: true, suppressing native swarm/exit_plan_mode.", fixable=False, plugin=pname, agent=aname))
    return conflicts


def _is_our_global_skill(path: str, sname: str, native_src_dir: Optional[str]) -> bool:
    try:
        with open(path, encoding="utf-8", errors="ignore") as fh:
            content = fh.read()
    except OSError:
        return False
    if native_src_dir:
        src_p = os.path.join(native_src_dir, "skills", sname, "SKILL.md")
        if os.path.isfile(src_p):
            try:
                with open(src_p, encoding="utf-8", errors="ignore") as sf:
                    if content.strip() == sf.read().strip():
                        return True
            except OSError:
                return False
    return any(marker in content for marker in _OWN_SKILL_MARKERS)


def _scan_global_skills(gemini_cfg_dir: str, agy_cli_dir: str, native_src_dir: Optional[str]) -> Tuple[List[Dict[str, object]], Set[str]]:  # noqa: OBJECT_OK
    conflicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    skip_skills: Set[str] = set()
    for base in (agy_cli_dir, gemini_cfg_dir):
        for sname in install_tree.GLOBAL_SLASH_SKILLS:
            sk_path = os.path.join(base, "skills", sname, "SKILL.md")
            if os.path.isfile(sk_path) and not _is_our_global_skill(sk_path, sname, native_src_dir):
                skip_skills.add(sname)
                conflicts.append(_conflict("global_skill", sk_path, f"User-authored global skill '/{sname}' at {sk_path} will be preserved (not overwritten).", skill=sname))
    return conflicts, skip_skills


def _scan_statusline_and_hygiene(home: str, gemini_cfg_dir: str, agy_cli_dir: str, plugins_dir: str, is_win: bool) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    conflicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    settings_path = os.path.join(agy_cli_dir, "settings.json")
    settings = _read_json_dict(settings_path)
    sl_obj = settings.get("statusLine") if isinstance(settings, dict) else None
    cmd = str(sl_obj.get("command") or "").strip() if isinstance(sl_obj, dict) else ""
    if cmd and "statusline.py" not in cmd and "statusline.sh" not in cmd and "agy-omo-core" not in cmd:
        conflicts.append(_conflict("statusline", settings_path, "Custom Antigravity statusLine command detected; it will be preserved unless --force-statusline is passed (recorded in agy-statusline-chain.json).", command=cmd))
    for scan_root in (plugins_dir, os.path.join(agy_cli_dir, "skills"), os.path.join(gemini_cfg_dir, "skills")):
        if not os.path.isdir(scan_root):
            continue
        for root, dirs, files in os.walk(scan_root):
            depth = os.path.relpath(root, scan_root).count(os.sep) if root != scan_root else 0
            dirs[:] = [] if depth >= 3 else [d for d in dirs if d != "__pycache__"]
            for entry in list(dirs) + list(files):
                full = os.path.join(root, entry)
                if os.path.islink(full) and not os.path.exists(full):
                    conflicts.append(_conflict("broken_symlink", full, f"Broken symlink: {full}"))
    if is_win:
        for cfg_p in (os.path.join(plugins_dir, p, fn) for p in ("omo-native", "omo-bundle") for fn in ("hooks.json", "mcp_config.json")):
            if not os.path.isfile(cfg_p):
                continue
            try:
                with open(cfg_p, encoding="utf-8") as fh:
                    raw = fh.read()
            except OSError:
                continue
            if raw and _WIN_PY3_RE.search(raw):
                conflicts.append(_conflict("wrong_os_python", cfg_p, f"Windows config uses python3: {cfg_p}"))
    else:
        shim = os.path.join(home, ".local", "bin", "agy-omo")
        if os.path.isfile(shim) and not os.access(shim, os.X_OK):
            conflicts.append(_conflict("permissions", shim, f"CLI shim is not executable: {shim}"))
    stale = [os.path.join(plugins_dir, "omo-native", "agents", f) for f in install_tree.STALE_AGENT_FILES] + [os.path.join(plugins_dir, "omo-bundle", "skills", s) for s in install_tree.STALE_SKILL_NAMES]
    conflicts.extend(_conflict("stale_file", sp, f"Stale entry: {sp}") for sp in stale if os.path.lexists(sp))
    return conflicts


def scan_conflicts(
    home: Optional[str] = None, gemini_cfg_dir: Optional[str] = None, agy_cli_dir: Optional[str] = None,
    plugins_dir: Optional[str] = None, is_win: Optional[bool] = None, native_src_dir: Optional[str] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Scan local Antigravity config and plugins for MCP, agent, skill, statusLine, and FS conflicts."""
    base, gem, cli, plug = _resolve_paths(home, gemini_cfg_dir, agy_cli_dir, plugins_dir)
    win = (os.name == "nt") if is_win is None else bool(is_win)
    mcp_c, skip_mcps = _scan_mcp_conflicts(gem, cli, plug)
    sk_c, skip_skills = _scan_global_skills(gem, cli, native_src_dir or os.path.dirname(SCRIPT_DIR))
    all_c = mcp_c + _scan_main_agent_conflicts(plug) + sk_c + _scan_statusline_and_hygiene(base, gem, cli, plug, win)
    return {
        "ok": not all_c, "count": len(all_c), "conflicts": all_c,
        "skip_mcps": sorted(skip_mcps), "skip_global_skills": sorted(skip_skills),
        "warnings": [str(c.get("message") or "") for c in all_c],
    }


def apply_conflict_fixes(
    scan_result: Optional[Dict[str, object]] = None, home: Optional[str] = None,  # noqa: OBJECT_OK
    gemini_cfg_dir: Optional[str] = None, agy_cli_dir: Optional[str] = None, plugins_dir: Optional[str] = None,
    is_win: Optional[bool] = None, native_src_dir: Optional[str] = None, backup_root: Optional[str] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Apply safe, non-destructive conflict resolutions and return structured actions."""
    base, gem, cli, plug = _resolve_paths(home, gemini_cfg_dir, agy_cli_dir, plugins_dir)
    scan = scan_result if scan_result is not None else scan_conflicts(base, gem, cli, plug, is_win, native_src_dir)
    conflicts = list(scan.get("conflicts") or []) if isinstance(scan.get("conflicts"), list) else []
    fixes: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    skill_backups: List[str] = []
    for item in (c for c in conflicts if isinstance(c, dict)):
        kind, src = str(item.get("kind") or ""), str(item.get("source") or "")
        if kind == "broken_symlink" and src and os.path.islink(src) and not os.path.exists(src):
            os.unlink(src)
            fixes.append({"kind": kind, "action": "removed_broken_symlink", "source": src})
        elif kind == "wrong_os_python" and src and os.path.isfile(src):
            with open(src, encoding="utf-8") as fh:
                rendered = hc_fleet_transport.render_python_commands(fh.read(), "windows")
            install_tree.atomic_write_bytes(src, rendered)
            fixes.append({"kind": kind, "action": "rewrote_windows_python", "source": src})
        elif kind == "permissions" and src and os.path.isfile(src) and os.name != "nt":
            os.chmod(src, 0o755)
            fixes.append({"kind": kind, "action": "chmod_755", "source": src})
        elif kind == "stale_file" and src and os.path.lexists(src):
            os.unlink(src) if (os.path.islink(src) or os.path.isfile(src)) else shutil.rmtree(src, ignore_errors=True)
            fixes.append({"kind": kind, "action": "removed_stale", "source": src})
        elif kind == "statusline" and str(item.get("command") or "").strip():
            cmd, chain_p = str(item.get("command") or "").strip(), os.path.join(cli, "agy-statusline-chain.json")
            os.makedirs(cli, exist_ok=True)
            install_tree.atomic_write_bytes(chain_p, (json.dumps({"command": cmd, "source": src}, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
            fixes.append({"kind": kind, "action": "recorded_statusline_chain", "path": chain_p, "command": cmd})
        elif kind == "global_skill" and src and os.path.isfile(src):
            skill_backups.append(src)
            fixes.append({"kind": kind, "action": "skip_overwrite_user_skill", "skill": item.get("skill"), "source": src})
    if skill_backups and backup_root:
        install_backup.create_backup(skill_backups, backup_root, label="user-skills")
    return {
        "ok": True, "conflicts": conflicts, "skip_mcps": list(scan.get("skip_mcps") or []),
        "skip_global_skills": list(scan.get("skip_global_skills") or []),
        "preserve_statusline": any(isinstance(c, dict) and c.get("kind") == "statusline" for c in conflicts),
        "fixes_applied": fixes, "warnings": list(scan.get("warnings") or []),
    }


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for `agy-omo conflicts [--fix]`."""
    parser = argparse.ArgumentParser(prog="agy-omo conflicts", description="Scan and optionally fix installer conflicts.")
    parser.add_argument("--fix", action="store_true")
    args = parser.parse_args(argv)
    res = apply_conflict_fixes() if args.fix else scan_conflicts()
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
