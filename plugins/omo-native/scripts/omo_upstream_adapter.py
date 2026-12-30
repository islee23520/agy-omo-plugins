#!/usr/bin/env python3
"""Selective live `omo` upstream adapter: tracks safe live assets while preserving `agy`-native ownership."""
from __future__ import annotations

import argparse, concurrent.futures, datetime, hashlib, json, os, subprocess, sys  # noqa: E401
from typing import Dict, Final, List, Optional, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state, omo_paths  # noqa: E401, E402

PERSONA_NAMES: Final[Tuple[str, ...]] = ("kibitzer", "dream", "facts", "reflection")
TOS_EXCLUDED_SKILLS: Final[frozenset[str]] = frozenset({"ultimate-browsing", "ultimate-browser"})
ADAPT_LIVE_ZONES: Final[Tuple[str, ...]] = (
    "shared_memfs_store", "memory_personas", "live_skill_references", "senpi_desktop_engine", "omo_config_od3", "upstream_changelog_radar",
)
AGY_NATIVE_OWNED_ZONES: Final[Tuple[str, ...]] = (
    "agy_lifecycle_hooks", "rust_native_core", "subagent_model_tier_guard", "hc_lifecycle_3layer", "native_swarm_workflow_goal", "statusline_and_cli",
)
TOS_EXCLUDED_ZONES: Final[Tuple[str, ...]] = (
    "ultimate_browsing_cloak_waf", "credential_cookie_extraction", "omo_cloud_sync", "senpi_runtime_binary_patches",
)


def _state_path() -> str: return os.path.join(omo_paths.omo_home(), "upstream-adapt.json")


def _sha256_file(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as fh: return hashlib.sha256(fh.read()).hexdigest()[:16]
    except OSError: return None


def _load_state() -> Dict[str, object]:  # noqa: OBJECT_OK
    try:
        with open(_state_path(), "r", encoding="utf-8", errors="replace") as fh: return data if isinstance(data := json.load(fh), dict) else {}
    except (OSError, ValueError): return {}


def _is_contained(base_dir: str, cand: str, want_dir: bool = False) -> bool:
    if not (os.path.isdir(cand) if want_dir else os.path.isfile(cand)) or os.path.islink(base_dir): return False
    try:
        rel = os.path.relpath(cand, base_dir)
        if rel in (".", "..") or rel.startswith(f"..{os.sep}"): return False
        cur = base_dir
        for part in rel.split(os.sep):
            if os.path.islink(cur := os.path.join(cur, part)): return False
        base_r, cand_r = os.path.realpath(base_dir), os.path.realpath(cand)
        return os.path.commonpath([base_r, cand_r]) == base_r and cand_r != base_r
    except (OSError, ValueError): return False


def _skill_content_hash(skills_base: str, skill_dir: str) -> Optional[str]:
    md = os.path.join(skill_dir, "SKILL.md")
    if not _is_contained(skills_base, skill_dir, True) or not _is_contained(skills_base, md): return None
    h = hashlib.sha256()
    try:
        with open(md, "rb") as fh: h.update(fh.read())
        refs_dir = os.path.join(skill_dir, "references")
        if _is_contained(skills_base, refs_dir, True):
            for fn in sorted(os.listdir(refs_dir)):
                rp = os.path.join(refs_dir, fn)
                if fn.endswith(".md") and _is_contained(skills_base, rp):
                    h.update(fn.encode("utf-8") + b"\0")
                    with open(rp, "rb") as rf: h.update(rf.read())
        return h.hexdigest()[:16]
    except OSError: return None


def resolve_live_skill_md(skill_name: str) -> Optional[str]:
    """Return canonical-contained live `omo` `SKILL.md` path for a safe non-ToS skill (enables day-0 new skills)."""
    key = str(skill_name or "").strip().lower()
    root, method = omo_paths.resolve_omo_install()
    if not key or key in TOS_EXCLUDED_SKILLS or any(c in key for c in ("/", "\\", "..")) or not root or method == "missing" or os.path.islink(plugin_dir := os.path.join(root, "plugin")): return None
    for sub in ("skills", "skills-conditional"):
        sbase, sk_dir, md = os.path.join(plugin_dir, sub), os.path.join(plugin_dir, sub, key), os.path.join(plugin_dir, sub, key, "SKILL.md")
        if _is_contained(plugin_dir, sbase, True) and _is_contained(sbase, sk_dir, True) and _is_contained(sbase, md) and os.path.basename(os.path.realpath(sk_dir)).lower() not in TOS_EXCLUDED_SKILLS: return os.path.realpath(md)
    return None


def resolve_live_skill_references(skill_name: str, max_refs: int = 8) -> List[str]:
    """Return canonical-contained live `omo` `references/*.md` paths for a safe non-ToS skill."""
    key = str(skill_name or "").strip().lower()
    root, method = omo_paths.resolve_omo_install()
    if not key or key in TOS_EXCLUDED_SKILLS or any(c in key for c in ("/", "\\", "..")) or not root or method == "missing" or os.path.islink(plugin_dir := os.path.join(root, "plugin")): return []
    skills_base, sk_dir, refs_dir = os.path.join(plugin_dir, "skills"), os.path.join(plugin_dir, "skills", key), os.path.join(plugin_dir, "skills", key, "references")
    if not (_is_contained(plugin_dir, skills_base, True) and _is_contained(skills_base, sk_dir, True) and _is_contained(skills_base, refs_dir, True)) or os.path.basename(os.path.realpath(sk_dir)).lower() in TOS_EXCLUDED_SKILLS: return []
    try: return [os.path.realpath(os.path.join(refs_dir, fn)) for fn in sorted(os.listdir(refs_dir)) if fn.endswith(".md") and _is_contained(skills_base, os.path.join(refs_dir, fn))][:max_refs]
    except OSError: return []


def _list_skills(plugin_dir: str) -> Tuple[List[str], Dict[str, str], List[str]]:
    safe_hashes, excluded = {}, []
    if os.path.islink(plugin_dir): return [], {}, []
    for sub in ("skills", "skills-conditional"):
        sdir = os.path.join(plugin_dir, sub)
        if not _is_contained(plugin_dir, sdir, True): continue
        for name in sorted(os.listdir(sdir)):
            sk_dir = os.path.join(sdir, name)
            if not _is_contained(sdir, sk_dir, True): continue
            if name.lower() in TOS_EXCLUDED_SKILLS or os.path.basename(os.path.realpath(sk_dir)).lower() in TOS_EXCLUDED_SKILLS:
                if _is_contained(sdir, os.path.join(sk_dir, "SKILL.md")): excluded.append(name)
            elif (digest := _skill_content_hash(sdir, sk_dir)): safe_hashes[name] = digest
    return sorted(safe_hashes), safe_hashes, sorted(set(excluded))


def _scan_personas(plugin_dir: str) -> Dict[str, Dict[str, str]]:
    ext_dir, out = os.path.join(plugin_dir, "extensions"), {}
    if os.path.islink(plugin_dir) or not _is_contained(plugin_dir, ext_dir, True): return out
    for pname in PERSONA_NAMES:
        cand = os.path.join(ext_dir, f"{pname}-persona.md")
        if _is_contained(ext_dir, cand) and (digest := _sha256_file(cand)): out[pname] = {"path": os.path.realpath(cand), "sha256": digest}
    return out


def _extract_changelog_highlights(plugin_dir: str, version: Optional[str], max_lines: int = 12) -> List[str]:
    cl_path = os.path.join(plugin_dir, "CHANGELOG.md")
    if not _is_contained(plugin_dir, cl_path): return []
    try: lines = open(cl_path, "r", encoding="utf-8", errors="replace").read().splitlines()
    except OSError: return []
    in_sec, out, marker = (not bool(version)), [], (f"## [{version}]" if version else "## [")
    for ln in lines:
        s = ln.strip()
        if s.startswith("## ["):
            if in_sec and out: break
            if not version or s.startswith(marker): in_sec = True; continue
        if in_sec and s.startswith("- "):
            out.append(s[2:][:180])
            if len(out) >= max_lines: break
    return out


def _shared_memfs_health(cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    mem_home = omo_paths.omo_memory_home()
    agents_dir = os.path.join(mem_home, "agents")
    repos = sorted(d for d in (os.listdir(agents_dir) if os.path.isdir(agents_dir) else []) if os.path.isdir(os.path.join(agents_dir, d, "repo", ".git")))
    active_agent, commit_hook = None, False
    if cwd:
        bdir = os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(SCRIPT_DIR)), "omo-bundle", "scripts"))
        if os.path.isdir(bdir) and bdir not in sys.path: sys.path.append(bdir)
        try:
            import omo_memory_core as mc  # noqa: PLC0415

            ident = mc.resolve_identity(cwd=cwd)
            if ident.get("exists"):
                active_agent, commit_hook = str(ident["agent_id"]), os.path.isfile(os.path.join(str(ident["repo"]), ".git", "hooks", "commit-msg"))
        except (ImportError, OSError, ValueError): active_agent = None
    return {"memory_home": mem_home, "repos_count": len(repos), "active_agent_id": active_agent, "omo_commit_msg_hook_present": commit_hook, "writer_trailer_compatible": True}


def _desktop_engine_info() -> Dict[str, Optional[str]]:
    try:
        import computer_use_mcp  # noqa: PLC0415

        eng = computer_use_mcp.find_engine()
        return {"binary": eng, "engine": os.path.basename(eng) if eng else None}
    except (ImportError, OSError): return {"binary": None, "engine": None}


def inspect_live_omo(cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Inspect installed live `omo` runtime assets without modifying any files."""
    root, method = omo_paths.resolve_omo_install()
    ver = omo_paths.resolve_omo_version()
    installed = bool(root and method != "missing" and os.path.isdir(os.path.join(root, "plugin")))
    plugin_dir = os.path.join(root, "plugin") if (installed and root) else ""
    safe_skills, skill_hashes, tos_skills = _list_skills(plugin_dir) if installed else ([], {}, [])
    personas = _scan_personas(plugin_dir) if installed else {}
    return {
        "installed": installed, "method": method, "version": ver, "root": root if installed else None,
        "personas": personas, "skills": safe_skills, "skill_hashes": skill_hashes, "skills_count": len(safe_skills),
        "tos_excluded_skills": tos_skills, "desktop_engine": _desktop_engine_info(),
        "shared_memfs": _shared_memfs_health(cwd=cwd),
        "changelog_highlights": _extract_changelog_highlights(plugin_dir, ver) if installed else [],
        "zones": {"adapt_live": list(ADAPT_LIVE_ZONES), "agy_native_owned": list(AGY_NATIVE_OWNED_ZONES), "tos_excluded": list(TOS_EXCLUDED_ZONES)},
    }


def compute_diff(cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Compare live `omo` runtime against the last adapted snapshot (`~/.omo/upstream-adapt.json`)."""
    live, prev = inspect_live_omo(cwd=cwd), _load_state()
    prev_ver, live_ver = (str(prev.get("version") or "") or None), (str(live.get("version") or "") or None)
    prev_p = prev.get("personas") if isinstance(prev.get("personas"), dict) else {}
    live_p = live.get("personas") if isinstance(live.get("personas"), dict) else {}
    changed_personas = sorted(k for k in (set(prev_p) | set(live_p)) if (prev_p.get(k) or {}).get("sha256") != (live_p.get(k) or {}).get("sha256"))
    prev_sh = prev.get("skill_hashes") if isinstance(prev.get("skill_hashes"), dict) else {}
    live_sh = live.get("skill_hashes") if isinstance(live.get("skill_hashes"), dict) else {}
    prev_sk = set(prev.get("skills") or []) if isinstance(prev.get("skills"), list) else set(prev_sh)
    live_sk = set(live_sh)
    changed_skills = sorted(k for k in (prev_sk & live_sk) if prev_sh.get(k) != live_sh.get(k)) if prev_sh else []
    update_pending = bool(live["installed"] and (live_ver != prev_ver or bool(changed_personas) or prev_sk != live_sk or bool(changed_skills)))
    return {
        "ok": True, "omo_installed": bool(live["installed"]), "from_version": prev_ver, "to_version": live_ver,
        "update_pending": update_pending, "personas_changed": changed_personas, "skills_changed": changed_skills,
        "skills_added": sorted(live_sk - prev_sk), "skills_removed": sorted(prev_sk - live_sk),
        "tos_excluded_blocked": live["tos_excluded_skills"], "changelog_highlights": live["changelog_highlights"],
        "zones": live["zones"],
    }


def status(cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Return current live `omo` adaptation status, shared `memfs` health, and zone boundaries."""
    live, prev, diff = inspect_live_omo(cwd=cwd), _load_state(), compute_diff(cwd=cwd)
    return {
        "ok": True, "omo_installed": bool(live["installed"]), "method": live["method"],
        "live_version": live["version"], "adapted_version": prev.get("version"), "adapted_at": prev.get("adapted_at"),
        "update_pending": bool(diff["update_pending"]), "personas_adapted": sorted((live.get("personas") or {}).keys()),
        "skills_tracked": live["skills_count"], "tos_excluded_blocked": live["tos_excluded_skills"],
        "desktop_engine": live["desktop_engine"], "shared_memfs": live["shared_memfs"],
        "state_path": _state_path(), "zones": live["zones"],
    }


def adapt(cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Persist adapted live `omo` runtime snapshot (personas, skill content hashes, memfs & engine checks)."""
    live = inspect_live_omo(cwd=cwd)
    if not live["installed"]:
        return {"ok": True, "action": "standalone_no_omo", "live_version": None, "shared_memfs": live["shared_memfs"], "zones": live["zones"]}
    diff = compute_diff(cwd=cwd)
    snapshot = {
        "schema": 2, "version": live["version"], "method": live["method"], "root": live["root"],
        "adapted_at": datetime.datetime.now(datetime.timezone.utc).isoformat(), "personas": live["personas"],
        "skills": live["skills"], "skill_hashes": live["skill_hashes"],
        "tos_excluded_skills": live["tos_excluded_skills"], "desktop_engine": live["desktop_engine"],
    }
    hook_state.atomic_write_json(_state_path(), snapshot)
    return {
        "ok": True, "action": "adapted" if diff["update_pending"] else "up_to_date",
        "from_version": diff["from_version"], "to_version": live["version"],
        "personas_adapted": sorted((live.get("personas") or {}).keys()), "personas_changed": diff["personas_changed"],
        "skills_added": diff["skills_added"], "skills_changed": diff["skills_changed"],
        "tos_excluded_blocked": live["tos_excluded_skills"], "desktop_engine": live["desktop_engine"],
        "shared_memfs": live["shared_memfs"], "state_path": _state_path(),
    }


def adapt_remote_host(machine: str, os_kind: str) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Run `omo_upstream_adapter.py adapt` on a remote `hc` host with Windows/POSIX command normalization."""
    import hc_fleet_transport  # noqa: PLC0415

    cmd = (
        ["exec", "--on", machine, r'python -X utf8 -I "%USERPROFILE%\.gemini\config\plugins\omo-native\scripts\omo_upstream_adapter.py" adapt']
        if os_kind == "windows"
        else ["exec", "--on", machine, "--", "sh", "-c", 'python3 -X utf8 -I "$HOME/.gemini/config/plugins/omo-native/scripts/omo_upstream_adapter.py" adapt']
    )
    try:
        res = hc_fleet_transport.run_hc(cmd, timeout=45)
        out = res.stdout.decode("utf-8", errors="replace").strip()
        doc = json.loads(out) if out.startswith("{") else None
        if res.returncode == 0 and isinstance(doc, dict) and doc.get("ok") is True and doc.get("action") in ("adapted", "up_to_date", "standalone_no_omo"):
            return {"machine": machine, "os": os_kind, **doc}
        return {"machine": machine, "os": os_kind, "ok": False, "action": "error", "error": (res.stderr.decode("utf-8", errors="replace") or out or f"rc={res.returncode}")[:300]}
    except (hc_fleet_transport.FleetDeployError, subprocess.SubprocessError, OSError, ValueError) as exc:
        return {"machine": machine, "os": os_kind, "ok": False, "action": "error", "error": str(exc)}


def adapt_fleet(cwd: Optional[str] = None) -> Tuple[Dict[str, object], int]:  # noqa: OBJECT_OK
    """Adapt local host and all connected `hc` fleet hosts in parallel."""
    import hc_fleet_transport  # noqa: PLC0415

    local_res = adapt(cwd=cwd)
    try: machines = [str(m["name"]) for m in hc_fleet_transport.list_machines() if isinstance(m, dict) and m.get("name") and m.get("state") == "connected"]
    except (hc_fleet_transport.FleetDeployError, subprocess.SubprocessError, OSError) as exc:
        return {"ok": False, "local": local_res, "fleet": [], "error": str(exc)}, 1
    def _adapt_one(host: str) -> Dict[str, object]:  # noqa: OBJECT_OK
        try: os_kind = hc_fleet_transport.detect_os(host)
        except (hc_fleet_transport.FleetDeployError, subprocess.SubprocessError, OSError, ValueError) as exc:
            return {"machine": host, "os": "unknown", "ok": False, "action": "error", "error": str(exc)}
        return adapt_remote_host(host, os_kind)
    fleet: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    if machines:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(machines))) as pool:
            fleet = list(pool.map(_adapt_one, machines))
    ok = bool(local_res.get("ok")) and all(r.get("ok") is True for r in fleet)
    return {"ok": ok, "local": local_res, "fleet": fleet}, (0 if ok else 1)


def auto_adapt_if_needed(cwd: Optional[str] = None) -> Tuple[bool, str]:
    """Auto-adapt when live `omo` upgraded or changed personas/skills; returns `(adapted, 1-line notice)`."""
    try:
        diff = compute_diff(cwd=cwd)
        if not diff.get("omo_installed") or not diff.get("update_pending") or not (res := adapt(cwd=cwd)).get("ok"): return False, ""
        added, chg = (res.get("skills_added") or []), (res.get("skills_changed") or [])
        delta = f", new_skills={len(added)}" if added else (f", updated_skills={len(chg)}" if chg else "")
        return True, f"[omo-native upstream-adapt] Auto-adapted live `omo` `{res.get('from_version') or 'initial'}` -> `{res.get('to_version')}` (personas={len(res.get('personas_adapted') or [])}{delta}, ToS-guarded; `agy`-native layers preserved)."
    except (OSError, ValueError): return False, ""


def format_session_start_notice() -> str: return auto_adapt_if_needed()[1]


def main(argv: Optional[List[str]] = None) -> int:
    hook_state.configure_stdio()
    p = argparse.ArgumentParser(description="Inspect, diff, or selectively adapt live `omo` runtime updates for `agy`.")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("status"); sub.add_parser("diff")
    sub.add_parser("adapt").add_argument("--fleet", action="store_true")
    args, cwd = p.parse_args(argv), os.getcwd()
    if args.cmd == "adapt" and getattr(args, "fleet", False):
        res, rc = adapt_fleet(cwd); print(json.dumps(res, indent=2, ensure_ascii=False)); return rc
    res = compute_diff(cwd) if args.cmd == "diff" else (adapt(cwd) if args.cmd == "adapt" else status(cwd))
    print(json.dumps(res, indent=2, ensure_ascii=False)); return 0 if res.get("ok") is True else 1


if __name__ == "__main__":
    sys.exit(main())
