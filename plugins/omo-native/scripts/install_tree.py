#!/usr/bin/env python3
"""Shared local plugin tree copy, safe legacy cleanup, and orphan pruning helper."""
from __future__ import annotations

import json, os, shutil, subprocess, sys, tempfile, time  # noqa: E401
from typing import Dict, Final, List, Optional, Set, Tuple

import agent_cache
import hc_fleet_transport

STALE_AGENT_FILES: Final[Tuple[str, ...]] = ("omo-orchestrator.md", "omo.md")
STALE_STATUSLINE_FILES: Final[Tuple[str, ...]] = ("statusline_web.py", "statusline_web_tpl.py", "cache/statusline-studio.json")
GLOBAL_SLASH_SKILLS: Final[Tuple[str, ...]] = ("orchestrator", "orch", "sl", "gui", "logs")
RETIRED_TEMPLATE_NAMES: Final[Tuple[str, ...]] = ("omo-isolated.md",)
RETIRED_BUNDLE_SCRIPTS: Final[frozenset[str]] = frozenset({"link_omo_skills.py", "skill_compiler.py", "omowright_run.mjs"})
STALE_SKILL_NAMES: Final[Tuple[str, ...]] = ("ultimate-browsing", "ultimate-browser", "give-me-tips", "onboarding", "mass-ulw", "ulw-loop", "omo-relay", "visualize", "x-search")
LEGACY_BUNDLE_DUPES: Final[List[str]] = [
    "agents", "skills/computer-use", "skills/hc-orchestration", "skills/mass-ulw", "skills/ulw-loop", "skills/omo-relay", "skills/visualize", "skills/ultimate-browsing", "skills/ultimate-browser", "skills/give-me-tips", "skills/onboarding", "skills/x-search",
    "scripts/computer_use_mcp.py", "scripts/lsp_mcp.py", "scripts/sessions_mcp.py", "scripts/dag_store.py", "scripts/ulw_loop.py", "scripts/doctor.py", "scripts/deploy_hc_fleet.py", "scripts/hook_session.py", "scripts/hook_pre_tool.py", "scripts/hook_post_tool.py", "scripts/hook_pre_invoke.py", "scripts/hook_stop.py",
]
STATUSLINE_HELPER_FILES: Final[Tuple[str, ...]] = (
    "statusline_anim.py", "log_redactor_core.py", "log_redactor_shell.py", "statusline_log_redactor.py", "statusline_error_log.py", "statusline_prefs.py", "statusline_native_dedupe.py", "statusline_dynamic.py", "statusline_quota_cache.py", "statusline_quota_probes.py", "statusline_quota_fleet.py", "statusline_other_agents.py",
    "statusline_agents.py", "statusline_hc_format.py", "statusline_hc_lanes.py", "statusline_graph.py", "statusline_omo.py", "statusline_dash_ui.py", "statusline_dash_tty.py", "statusline_dash.py", "statusline_ctl.py", "title.py", "claude_statusline_bridge.py",
)
_SKIP_META: Final[Tuple[str, ...]] = (".DS_Store", ".linked-omo-skills.json", ".synced-omo-agents.json", ".install-profile.json")
_SKIP_PLUGIN_RELS: Final[frozenset[str]] = frozenset({"scripts/AGENTS.md"})


def claude_statusline_config_for_os(os_kind: str, home: Optional[str] = None) -> Dict[str, str]:
    """Return official Claude Code `statusLine` config pointing to our cross-platform bridge."""
    if os_kind == "windows":
        norm_home = (home or "").replace("\\", "/").rstrip("/")
        prefix = norm_home if (norm_home and not any(ch.isspace() or ch == '"' for ch in norm_home)) else "~"
        return {"type": "command", "command": f"python -X utf8 -I {prefix}/.gemini/antigravity-cli/claude_statusline_bridge.py"}
    return {"type": "command", "command": "~/.gemini/antigravity-cli/claude_statusline_bridge.py"}


def merge_claude_statusline_settings(
    obj: Dict[str, object], os_kind: str, home: Optional[str] = None  # noqa: OBJECT_OK
) -> Tuple[Dict[str, object], Optional[str]]:  # noqa: OBJECT_OK
    """Merge official Claude Code `statusLine` bridge config, returning any prior user command to chain."""
    prev_cmd, existing, new_cfg = None, obj.get("statusLine"), dict(claude_statusline_config_for_os(os_kind, home=home))
    if isinstance(existing, dict):
        old_cmd = str(existing.get("command") or "").strip()
        if old_cmd and "claude_statusline_bridge.py" not in old_cmd: prev_cmd = old_cmd
        for opt in ("padding", "refreshInterval"):
            if opt in existing: new_cfg[opt] = existing[opt]
    obj["statusLine"] = new_cfg
    return obj, prev_cmd


def wire_local_claude_statusline(home: str, agy_cli_dir: str, is_win: bool) -> bool:
    """Wire `~/.claude/settings.json` `statusLine` locally while preserving any existing user command."""
    try:
        if os.path.commonpath([os.path.abspath(home), os.path.abspath(agy_cli_dir)]) != os.path.abspath(home): return False
    except ValueError: return False
    settings_path, obj = os.path.join(home, ".claude", "settings.json"), {}
    if os.path.isfile(settings_path):
        try:
            with open(settings_path, encoding="utf-8-sig") as f: raw = f.read().strip()
            loaded = json.loads(raw) if raw else {}
            if not isinstance(loaded, dict): return False
            obj = loaded
        except (OSError, ValueError): return False
    updated, prev_cmd = merge_claude_statusline_settings(obj, "windows" if is_win else "unix", home=home)
    if prev_cmd:
        chain_path = os.path.join(agy_cli_dir, "claude-statusline-chain.json")
        os.makedirs(os.path.dirname(chain_path), exist_ok=True)
        with open(chain_path, "w", encoding="utf-8") as cf: json.dump({"command": prev_cmd}, cf, indent=2, ensure_ascii=False); cf.write("\n")
    os.makedirs(os.path.dirname(settings_path), exist_ok=True)
    with open(settings_path, "w", encoding="utf-8") as sf: json.dump(updated, sf, indent=2, ensure_ascii=False); sf.write("\n")
    return True


def _replace_with_retry(tmp: str, dst: str) -> None:
    for attempt in range(6):
        try: os.replace(tmp, dst); return
        except OSError as exc:
            if not (os.name == "nt" and (isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32))) or attempt == 5: raise
            time.sleep(0.05 * (attempt + 1))


def _atomic_tmp(dst: str) -> Tuple[int, str]:
    return tempfile.mkstemp(prefix=f".{os.path.basename(dst)}.", suffix=".tmp", dir=os.path.dirname(os.path.abspath(dst)))


def _cleanup_tmp(tmp: str, label: str) -> None:
    if os.path.exists(tmp):
        try: os.remove(tmp)
        except OSError as exc: sys.stderr.write(f"warning: failed to remove temp {label} {tmp}: {exc}\n")


def atomic_write_bytes(dst: str, data: bytes) -> None:
    """Write `data` to `dst` via exclusive sibling temp file and atomic `os.replace` with Windows lock retry."""
    fd, tmp = _atomic_tmp(dst)
    try:
        with os.fdopen(fd, "wb") as f: f.write(data)
        _replace_with_retry(tmp, dst)
    except OSError: _cleanup_tmp(tmp, "write"); raise


def atomic_copy2(src: str, dst: str) -> None:
    """Copy `src` to `dst` via an exclusive sibling temp file and atomic `os.replace` (with Windows lock retry)."""
    fd, tmp = _atomic_tmp(dst)
    try:
        with os.fdopen(fd, "wb") as df, open(src, "rb") as sf: shutil.copyfileobj(sf, df)
        shutil.copystat(src, tmp); _replace_with_retry(tmp, dst)
    except OSError: _cleanup_tmp(tmp, "copy"); raise


def _is_reparse_point(path: str) -> bool:
    """Return True if `path` is a POSIX symlink or Windows junction/reparse point."""
    if os.path.islink(path): return True
    try: st = os.lstat(path)
    except OSError: return False
    return bool((getattr(st, "st_file_attributes", 0) & 0x0400) or getattr(st, "st_reparse_tag", 0))


def _unlink_reparse_point(path: str) -> None:
    if not os.path.islink(path):
        os.rmdir(path); return
    try: os.unlink(path)
    except OSError:
        if os.name == "nt": os.rmdir(path)
        else: raise


def _validate_skill_name(raw: object) -> str:  # noqa: OBJECT_OK
    if not isinstance(raw, str) or not raw or raw in (".", "..") or any(ch in raw for ch in ("/", "\\", "\x00")):
        raise ValueError(f"Invalid legacy skill entry: {raw!r}")
    return raw


def _clean_stale_agents(agents_dir: str, prefix: str, removed_files: List[str], rmdir_if_empty: bool = False) -> None:
    for fn in STALE_AGENT_FILES:
        ap = os.path.join(agents_dir, fn)
        if os.path.lexists(ap):
            _unlink_reparse_point(ap) if _is_reparse_point(ap) else os.remove(ap); removed_files.append(f"{prefix}{fn}")
    if rmdir_if_empty and os.path.isdir(agents_dir) and not os.listdir(agents_dir): os.rmdir(agents_dir)


def _clean_skill_entry(
    skills_dir: str, sname: str, removed_links: List[str], removed_files: List[str], preserved_dirs: List[str]
) -> None:
    skills_abs = os.path.abspath(skills_dir)
    entry = os.path.join(skills_abs, sname)
    if os.path.dirname(os.path.abspath(entry)) != skills_abs: raise ValueError(f"Legacy skill entry escapes skills dir: {sname!r}")
    if not os.path.lexists(entry): return
    if _is_reparse_point(entry): _unlink_reparse_point(entry); removed_links.append(sname); return
    if not os.path.isdir(entry): return
    real_skills, real_entry = os.path.realpath(skills_abs), os.path.realpath(entry)
    if os.path.commonpath([real_skills, real_entry]) != real_skills or real_entry == real_skills:
        raise ValueError(f"Legacy skill path escapes skills dir: {entry}")
    skill_md = os.path.join(entry, "SKILL.md")
    if os.path.lexists(skill_md):
        _unlink_reparse_point(skill_md) if _is_reparse_point(skill_md) else os.remove(skill_md); removed_files.append(f"skills/{sname}/SKILL.md")
    os.rmdir(entry) if not os.listdir(entry) else preserved_dirs.append(sname)


def cleanup_local_legacy_bundle(
    bundle_dst: Optional[str], templates_dst: Optional[str] = None, native_dst: Optional[str] = None, agy_cli_dir: Optional[str] = None
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Fail-closed cleanup of legacy `.linked-omo-skills.json`, symlinks/junctions, and retired artifacts."""
    removed_links: List[str] = []; removed_files: List[str] = []; preserved_dirs: List[str] = []; removed_manifests: List[str] = []; removed_templates: List[str] = []
    if bundle_dst:
        bundle_abs, skills_dir = os.path.abspath(bundle_dst), os.path.join(os.path.abspath(bundle_dst), "skills")
        if (os.path.lexists(bundle_abs) and _is_reparse_point(bundle_abs)) or (os.path.lexists(skills_dir) and _is_reparse_point(skills_dir)):
            raise ValueError(f"Refusing to traverse symlink/junction under {bundle_abs}")
        if os.path.lexists(skills_dir) and os.path.commonpath([os.path.realpath(bundle_abs), os.path.realpath(skills_dir)]) != os.path.realpath(bundle_abs):
            raise ValueError(f"Skills dir escapes bundle root: {skills_dir}")
        manifest_path = os.path.join(bundle_abs, ".linked-omo-skills.json")
        if os.path.lexists(manifest_path):
            if _is_reparse_point(manifest_path): raise ValueError(f"Refusing symlink/junction manifest: {manifest_path}")
            with open(manifest_path, encoding="utf-8") as mf: raw = json.load(mf)
            items = raw if isinstance(raw, list) else (raw.get("skills") if isinstance(raw, dict) and isinstance(raw.get("skills"), list) else None)
            if items is None: raise ValueError(f"Malformed legacy skills manifest: {manifest_path}")
            for sname in [_validate_skill_name(x) for x in items]: _clean_skill_entry(skills_dir, sname, removed_links, removed_files, preserved_dirs)
            os.unlink(manifest_path); removed_manifests.append(".linked-omo-skills.json")
        if os.path.isdir(skills_dir):
            for sname in STALE_SKILL_NAMES: _clean_skill_entry(skills_dir, sname, removed_links, removed_files, preserved_dirs)
        if os.path.isdir(bundle_abs):
            for rel in LEGACY_BUNDLE_DUPES:
                if rel.startswith("skills/"): _clean_skill_entry(skills_dir, rel[len("skills/"):], removed_links, removed_files, preserved_dirs); continue
                p = os.path.join(bundle_abs, *rel.split("/"))
                if not os.path.lexists(p): continue
                if _is_reparse_point(p): _unlink_reparse_point(p); removed_links.append(rel)
                elif rel == "agents" and os.path.isdir(p): _clean_stale_agents(p, "agents/", removed_files, rmdir_if_empty=True)
                elif os.path.isfile(p): os.remove(p); removed_files.append(rel)
    if native_dst: _clean_stale_agents(os.path.join(os.path.abspath(native_dst), "agents"), "omo-native/agents/", removed_files)
    for label, mp in ([(".synced-omo-agents.json", os.path.join(os.path.abspath(bundle_dst), ".synced-omo-agents.json"))] if bundle_dst else []) + (
        [("omo-native/.synced-omo-agents.json", os.path.join(os.path.abspath(native_dst), ".synced-omo-agents.json"))] if native_dst else []
    ):
        if os.path.lexists(mp): os.unlink(mp); removed_manifests.append(label)
    for tmpl in (RETIRED_TEMPLATE_NAMES if templates_dst else ()):
        tp = os.path.join(str(templates_dst), tmpl)
        if os.path.lexists(tp): os.unlink(tp); removed_templates.append(tmpl)
    for rel in (STALE_STATUSLINE_FILES if agy_cli_dir else ()):
        sp = os.path.join(str(agy_cli_dir), *rel.split("/"))
        if os.path.lexists(sp): os.unlink(sp); removed_files.append(rel)
    return {"ok": True, "removed_links": removed_links, "removed_files": removed_files, "preserved_dirs": preserved_dirs, "removed_manifests": removed_manifests, "removed_templates": removed_templates}


def tracked_rel_set(src_dir: str) -> Optional[Set[str]]:
    """Return git tracked relative POSIX paths under `src_dir`, or `None` outside git."""
    abs_src, real_src = os.path.abspath(src_dir), os.path.realpath(os.path.abspath(src_dir))
    if not os.path.isdir(abs_src): return None
    cur = real_src
    while True:
        try: os.lstat(os.path.join(cur, ".git")); break
        except FileNotFoundError:
            if os.path.dirname(cur) == cur: return None
            cur = os.path.dirname(cur)
    git_bin = shutil.which("git") or next((p for p in ("/usr/bin/git", "/opt/homebrew/bin/git", "/usr/local/bin/git") if os.path.isfile(p)), "git")
    try:
        top = subprocess.run([git_bin, "-C", abs_src, "rev-parse", "--show-toplevel"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
        if top.returncode != 0 or not (top.stdout or "").strip(): raise OSError(f"git rev-parse failed in {abs_src} (rc={top.returncode})")
        git_root = os.path.realpath(top.stdout.strip())
        if os.path.commonpath([git_root, real_src]) != git_root: raise OSError(f"source {real_src} outside git root {git_root}")
        rel_src = os.path.relpath(real_src, git_root).replace(os.sep, "/")
        res = subprocess.run([git_bin, "-C", git_root, "ls-files", "-z", "--cached"] + ([] if rel_src == "." else ["--", rel_src]), capture_output=True, timeout=5)
        if res.returncode != 0 or not isinstance(res.stdout, (bytes, bytearray)): raise OSError(f"git ls-files failed in {git_root} (rc={res.returncode})")
    except (subprocess.SubprocessError, ValueError) as exc: raise OSError(f"git inventory failed in {abs_src}: {exc}") from exc
    prefix = "" if rel_src == "." else f"{rel_src}/"
    rels = (raw.decode("utf-8", errors="replace").replace("\\", "/") for raw in res.stdout.split(b"\x00") if raw)
    return {r[len(prefix):] for r in rels if (not prefix or r.startswith(prefix)) and r[len(prefix):] and os.path.isfile(os.path.join(abs_src, *r[len(prefix):].split("/")))}


def collect_source_files(src_dir: str, pname: str = "") -> List[str]:
    """Return sorted relative POSIX source files for a plugin tree, excluding git-ignored and cache files."""
    if not os.path.isdir(src_dir): return []
    tracked, out = tracked_rel_set(src_dir), []
    for root, dirs, files in os.walk(src_dir):
        rel_root = os.path.relpath(root, src_dir).replace("\\", "/")
        dirs[:] = sorted(d for d in dirs if d not in ("__pycache__", ".git", ".pytest_cache") and not (rel_root == "." and d == "bin"))
        for fn in sorted(files):
            rel = fn if rel_root == "." else f"{rel_root}/{fn}"
            if fn.endswith((".pyc", ".pyo")) or fn in _SKIP_META or rel in _SKIP_PLUGIN_RELS or (pname == "omo-bundle" and rel_root == "scripts" and fn in RETIRED_BUNDLE_SCRIPTS):
                continue
            if tracked is not None and rel not in tracked: continue
            out.append(rel)
    return sorted(out)


def prune_orphans(src_dir: str, dst_dir: str, pname: str) -> None:
    """Remove deleted files in `dst_dir` without touching unrelated user files in mixed skill/agent dirs."""
    expected: Set[str] = set(collect_source_files(src_dir, pname))
    for root, _dirs, files in os.walk(dst_dir, topdown=False):
        rel_root = os.path.relpath(root, dst_dir).replace("\\", "/")
        if ((rel_root == "bin" or rel_root.startswith("bin/")) and pname == "omo-native") or ((rel_root in ("skills", "agents") or rel_root.startswith(("skills/", "agents/"))) and pname == "omo-bundle"):
            continue
        for fn in files:
            if fn != ".install-profile.json" and (fn if rel_root == "." else f"{rel_root}/{fn}") not in expected:
                os.remove(os.path.join(root, fn))


def copy_plugin_tree(src_dir: str, dst_dir: str, is_win: bool = False, pname: str = "", skip_global_skills: Optional[Set[str]] = None) -> None:
    """Clean legacy state, copy a plugin source tree cleanly, and prune orphan files."""
    if pname == "omo-bundle": cleanup_local_legacy_bundle(dst_dir)
    elif pname == "omo-native" and os.path.lexists(os.path.join(dst_dir, ".synced-omo-agents.json")): os.unlink(os.path.join(dst_dir, ".synced-omo-agents.json"))
    for rel in collect_source_files(src_dir, pname):
        src_file, dst_file = os.path.join(src_dir, *rel.split("/")), os.path.join(dst_dir, *rel.split("/"))
        os.makedirs(os.path.dirname(dst_file), exist_ok=True)
        if is_win and rel in ("hooks.json", "mcp_config.json"):
            with open(src_file, encoding="utf-8") as f: atomic_write_bytes(dst_file, hc_fleet_transport.render_python_commands(f.read(), "windows"))
        else: atomic_copy2(src_file, dst_file)
    if pname: prune_orphans(src_dir, dst_dir, pname)
    if pname == "omo-native" and os.path.basename(os.path.dirname(os.path.abspath(dst_dir))) == "plugins":
        cfg_root, skip_sk = os.path.dirname(os.path.dirname(os.path.abspath(dst_dir))), (skip_global_skills or set())
        for sname in GLOBAL_SLASH_SKILLS:
            src_sk = os.path.join(src_dir, "skills", sname, "SKILL.md")
            if sname not in skip_sk and os.path.isfile(src_sk):
                dst_sk = os.path.join(cfg_root, "skills", sname, "SKILL.md")
                os.makedirs(os.path.dirname(dst_sk), exist_ok=True); atomic_copy2(src_sk, dst_sk)


def copy_hc_templates(src_dir: str, dst_dir: str) -> List[str]:
    """Copy tracked `herdr-core` templates to `dst_dir`, adapting Codex slugs and removing retired templates."""
    os.makedirs(dst_dir, exist_ok=True)
    for retired in RETIRED_TEMPLATE_NAMES:
        rp = os.path.join(dst_dir, retired)
        if os.path.lexists(rp): os.unlink(rp)
    cached, tracked, copied = set(agent_cache.load_codex_cached_models()), tracked_rel_set(src_dir), []
    for fn in sorted(os.listdir(src_dir)):
        if not fn.endswith(".md") or fn in RETIRED_TEMPLATE_NAMES or (tracked is not None and fn not in tracked): continue
        with open(os.path.join(src_dir, fn), "rb") as f:
            atomic_write_bytes(os.path.join(dst_dir, fn), hc_fleet_transport.render_template_for_host(fn, f.read(), cached))
        copied.append(fn)
    return copied


def run_auto_fleet_deploy(
    deploy_script: str, source_repo_dir: Optional[str] = None, sync_omo_config: bool = False,
    only: Optional[List[str]] = None, profile: Optional[str] = None, extra_env: Optional[Dict[str, str]] = None,
    preserve_permissions: bool = False, with_omo: bool = False, no_omo: bool = False,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Run `deploy_hc_fleet.py` automatically when `hc` is installed and not already inside fleet deploy."""
    if os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() == "1": return {"skipped": "already_in_fleet_deploy"}
    if not shutil.which("hc") or not os.path.isfile(deploy_script): return {"skipped": "hc_or_deploy_script_missing"}
    cmd = [sys.executable, "-X", "utf8", "-I", deploy_script, "--hot-reload-lanes"]
    cmd += (["--source-repo", source_repo_dir] if source_repo_dir else []) + (["--sync-omo-config"] if sync_omo_config else []) + (["--preserve-permissions"] if preserve_permissions else [])
    cmd += (["--with-omo"] if with_omo else []) + (["--no-omo"] if no_omo else [])
    cmd += (["--profile", profile] if profile else []) + (["--only", *only] if only else [])
    sub_env = dict(os.environ, **(extra_env or {})); sub_env["OMO_IN_FLEET_DEPLOY"] = "1"
    res = subprocess.run(cmd, env=sub_env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=360)
    out = res.stdout.strip()
    try: parsed = json.loads(out) if out.startswith("{") else None
    except ValueError: parsed = None
    return {"ran": True, "returncode": res.returncode, "result": parsed if isinstance(parsed, dict) else out[-400:], "stderr": res.stderr.strip()[-300:] if res.stderr else ""}
