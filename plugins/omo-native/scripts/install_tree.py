#!/usr/bin/env python3
"""Shared local plugin tree copy and stale/orphan file pruning helper."""
from __future__ import annotations

import json, os, shutil, subprocess, sys, tempfile, time  # noqa: E401
from typing import Dict, Final, List, Optional, Set, Tuple

import agent_cache
import hc_fleet_transport

STALE_AGENT_FILES: Final[Tuple[str, ...]] = ("omo-orchestrator.md", "omo.md")
STALE_STATUSLINE_FILES: Final[Tuple[str, ...]] = ("statusline_web.py", "statusline_web_tpl.py", "cache/statusline-studio.json")
GLOBAL_SLASH_SKILLS: Final[Tuple[str, ...]] = ("orchestrator", "orch", "sl", "gui", "logs")

STALE_SKILL_NAMES: Final[Tuple[str, ...]] = (
    "ultimate-browsing",
    "ultimate-browser",
    "give-me-tips",
    "onboarding",
    "mass-ulw",
    "ulw-loop",
    "omo-relay",
    "visualize",
    "x-search",
)

STATUSLINE_HELPER_FILES: Final[Tuple[str, ...]] = (
    "statusline_anim.py",
    "log_redactor_core.py",
    "log_redactor_shell.py",
    "statusline_log_redactor.py",
    "statusline_error_log.py",
    "statusline_prefs.py",
    "statusline_native_dedupe.py",
    "statusline_dynamic.py",
    "statusline_quota_cache.py",
    "statusline_quota_probes.py",
    "statusline_quota_fleet.py",
    "statusline_other_agents.py",
    "statusline_agents.py",
    "statusline_hc_format.py",
    "statusline_hc_lanes.py",
    "statusline_graph.py",
    "statusline_omo.py",
    "statusline_dash_ui.py",
    "statusline_dash_tty.py",
    "statusline_dash.py",
    "statusline_ctl.py",
    "title.py",
    "claude_statusline_bridge.py",
)


def claude_statusline_config_for_os(os_kind: str, home: Optional[str] = None) -> Dict[str, str]:
    """Return official Claude Code `statusLine` config pointing to our cross-platform bridge."""
    if os_kind == "windows":
        norm_home = (home or "").replace("\\", "/").rstrip("/")
        if norm_home and not any(ch.isspace() or ch == '"' for ch in norm_home):
            cmd = f"python -X utf8 -I {norm_home}/.gemini/antigravity-cli/claude_statusline_bridge.py"
        else:
            cmd = "python -X utf8 -I ~/.gemini/antigravity-cli/claude_statusline_bridge.py"
    else:
        cmd = "~/.gemini/antigravity-cli/claude_statusline_bridge.py"
    return {"type": "command", "command": cmd}


def merge_claude_statusline_settings(
    obj: Dict[str, object], os_kind: str, home: Optional[str] = None  # noqa: OBJECT_OK
) -> Tuple[Dict[str, object], Optional[str]]:  # noqa: OBJECT_OK
    """Merge official Claude Code `statusLine` bridge config, returning any prior user command to chain."""
    prev_cmd: Optional[str] = None
    existing = obj.get("statusLine")
    new_cfg: Dict[str, object] = dict(claude_statusline_config_for_os(os_kind, home=home))  # noqa: OBJECT_OK
    if isinstance(existing, dict):
        old_cmd = str(existing.get("command") or "").strip()
        if old_cmd and "claude_statusline_bridge.py" not in old_cmd:
            prev_cmd = old_cmd
        for opt in ("padding", "refreshInterval"):
            if opt in existing:
                new_cfg[opt] = existing[opt]
    obj["statusLine"] = new_cfg
    return obj, prev_cmd


def wire_local_claude_statusline(home: str, agy_cli_dir: str, is_win: bool) -> bool:
    """Wire `~/.claude/settings.json` `statusLine` locally while preserving any existing user command."""
    try:
        if os.path.commonpath([os.path.abspath(home), os.path.abspath(agy_cli_dir)]) != os.path.abspath(home):
            return False
    except ValueError:
        return False
    settings_path = os.path.join(home, ".claude", "settings.json")
    obj: Dict[str, object] = {}  # noqa: OBJECT_OK
    if os.path.isfile(settings_path):
        try:
            with open(settings_path, encoding="utf-8-sig") as f:
                raw = f.read().strip()
            if raw:
                loaded = json.loads(raw)
                if not isinstance(loaded, dict):
                    return False
                obj = loaded
        except (OSError, ValueError):
            return False
    updated, prev_cmd = merge_claude_statusline_settings(obj, "windows" if is_win else "unix", home=home)
    if prev_cmd:
        chain_path = os.path.join(agy_cli_dir, "claude-statusline-chain.json")
        os.makedirs(os.path.dirname(chain_path), exist_ok=True)
        with open(chain_path, "w", encoding="utf-8") as cf:
            json.dump({"command": prev_cmd}, cf, indent=2, ensure_ascii=False)
            cf.write("\n")
    os.makedirs(os.path.dirname(settings_path), exist_ok=True)
    with open(settings_path, "w", encoding="utf-8") as sf:
        json.dump(updated, sf, indent=2, ensure_ascii=False)
        sf.write("\n")
    return True


def _replace_with_retry(tmp: str, dst: str) -> None:
    for attempt in range(6):
        try:
            os.replace(tmp, dst); return
        except OSError as exc:
            is_win_lock = os.name == "nt" and (isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in (5, 32))
            if not is_win_lock or attempt == 5:
                raise
            time.sleep(0.05 * (attempt + 1))


def atomic_write_bytes(dst: str, data: bytes) -> None:
    """Write `data` to `dst` via exclusive sibling temp file and atomic `os.replace` with Windows lock retry."""
    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(dst)}.", suffix=".tmp", dir=os.path.dirname(os.path.abspath(dst)))
    try:
        with os.fdopen(fd, "wb") as f: f.write(data)
        _replace_with_retry(tmp, dst)
    except OSError:
        if os.path.exists(tmp):
            try: os.remove(tmp)
            except OSError as exc: sys.stderr.write(f"warning: failed to remove temp write {tmp}: {exc}\n")
        raise


def atomic_copy2(src: str, dst: str) -> None:
    """Copy `src` to `dst` via an exclusive sibling temp file and atomic `os.replace` (with Windows lock retry)."""
    fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(dst)}.", suffix=".tmp", dir=os.path.dirname(os.path.abspath(dst)))
    try:
        with os.fdopen(fd, "wb") as df:
            with open(src, "rb") as sf: shutil.copyfileobj(sf, df)
        shutil.copystat(src, tmp)
        _replace_with_retry(tmp, dst)
    except OSError:
        if os.path.exists(tmp):
            try: os.remove(tmp)
            except OSError as exc: sys.stderr.write(f"warning: failed to remove temp copy {tmp}: {exc}\n")
        raise


def prune_orphans(src_dir: str, dst_dir: str, pname: str) -> None:
    """Remove deleted files in `dst_dir` while preserving compiled agents/skills."""
    expected: Set[str] = set()
    preserved = (".DS_Store", ".linked-omo-skills.json", ".synced-omo-agents.json", ".install-profile.json")
    for root, dirs, files in os.walk(src_dir):
        rel_root = os.path.relpath(root, src_dir)
        dirs[:] = [d for d in dirs if d != "__pycache__" and not (rel_root == "." and d == "bin")]
        for fn in files:
            if fn.endswith((".pyc", ".pyo")) or fn in preserved:
                continue
            rel = fn if rel_root == "." else os.path.join(rel_root, fn).replace("\\", "/")
            expected.add(rel.replace("\\", "/"))
    for root, dirs, files in os.walk(dst_dir, topdown=False):
        rel_root = os.path.relpath(root, dst_dir).replace("\\", "/")
        if (rel_root == "bin" or rel_root.startswith("bin/")) and pname == "omo-native":
            continue
        if rel_root == "agents" and pname == "omo-native":
            for fn in files:
                if fn in STALE_AGENT_FILES:
                    os.remove(os.path.join(root, fn))
            continue
        if (rel_root == "skills" or rel_root.startswith("skills/")) and pname == "omo-bundle":
            if rel_root == "skills":
                for d in list(dirs):
                    if d in STALE_SKILL_NAMES:
                        p = os.path.join(root, d)
                        os.unlink(p) if os.path.islink(p) else shutil.rmtree(p, ignore_errors=True)
            continue
        for fn in files:
            if fn in preserved[1:]:
                continue
            rel = fn if rel_root == "." else f"{rel_root}/{fn}"
            if rel not in expected:
                os.remove(os.path.join(root, fn))


def copy_plugin_tree(src_dir: str, dst_dir: str, is_win: bool = False, pname: str = "", skip_global_skills: Optional[Set[str]] = None) -> None:
    """Copy a plugin source tree cleanly and prune orphan files when `pname` is set."""
    skip_files = (".DS_Store", ".linked-omo-skills.json", ".synced-omo-agents.json", ".install-profile.json")
    for root, dirs, files in os.walk(src_dir):
        rel_root = os.path.relpath(root, src_dir)
        dirs[:] = [d for d in dirs if d != "__pycache__" and not (rel_root == "." and d == "bin")]
        target_root = dst_dir if rel_root == "." else os.path.join(dst_dir, rel_root)
        os.makedirs(target_root, exist_ok=True)
        for fn in files:
            if fn.endswith((".pyc", ".pyo")) or fn in skip_files:
                continue
            src_file, dst_file = os.path.join(root, fn), os.path.join(target_root, fn)
            if is_win and rel_root == "." and fn in ("hooks.json", "mcp_config.json"):
                with open(src_file, encoding="utf-8") as f:
                    raw = hc_fleet_transport.render_python_commands(f.read(), "windows")
                atomic_write_bytes(dst_file, raw)
            else:
                atomic_copy2(src_file, dst_file)
    if pname:
        prune_orphans(src_dir, dst_dir, pname)
    if pname == "omo-native" and os.path.basename(os.path.dirname(os.path.abspath(dst_dir))) == "plugins":
        cfg_root, skip_sk = os.path.dirname(os.path.dirname(os.path.abspath(dst_dir))), (skip_global_skills or set())
        for sname in GLOBAL_SLASH_SKILLS:
            src_sk = os.path.join(src_dir, "skills", sname, "SKILL.md")
            if sname not in skip_sk and os.path.isfile(src_sk):
                dst_sk = os.path.join(cfg_root, "skills", sname, "SKILL.md")
                os.makedirs(os.path.dirname(dst_sk), exist_ok=True)
                atomic_copy2(src_sk, dst_sk)


def copy_hc_templates(src_dir: str, dst_dir: str) -> List[str]:
    """Copy `herdr-core` templates to `dst_dir`, adapting Codex slugs to local cached models."""
    os.makedirs(dst_dir, exist_ok=True)
    cached = set(agent_cache.load_codex_cached_models())
    copied: List[str] = []
    for fn in sorted(os.listdir(src_dir)):
        if not fn.endswith(".md"):
            continue
        with open(os.path.join(src_dir, fn), "rb") as f:
            rendered = hc_fleet_transport.render_template_for_host(fn, f.read(), cached)
        atomic_write_bytes(os.path.join(dst_dir, fn), rendered)
        copied.append(fn)
    return copied


def run_auto_fleet_deploy(
    deploy_script: str, upgrade_omo: bool = False, sync_omo_config: bool = False, only: Optional[List[str]] = None, profile: Optional[str] = None
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Run `deploy_hc_fleet.py` automatically when `hc` is installed and not already inside fleet deploy."""
    if os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() == "1":
        return {"skipped": "already_in_fleet_deploy"}
    if not shutil.which("hc") or not os.path.isfile(deploy_script):
        return {"skipped": "hc_or_deploy_script_missing"}
    cmd = [sys.executable, "-X", "utf8", "-I", deploy_script, "--hot-reload-lanes"]
    if upgrade_omo:
        cmd.append("--upgrade-omo")
    if sync_omo_config:
        cmd.append("--sync-omo-config")
    if profile:
        cmd.extend(["--profile", profile])
    if only:
        cmd.extend(["--only", *only])
    env = dict(os.environ, OMO_IN_FLEET_DEPLOY="1")
    res = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=360)
    out = res.stdout.strip()
    parsed = None
    if out.startswith("{"):
        try:
            parsed = json.loads(out)
        except ValueError:
            parsed = None
    return {
        "ran": True,
        "returncode": res.returncode,
        "result": parsed if isinstance(parsed, dict) else out[-400:],
        "stderr": res.stderr.strip()[-300:] if res.stderr else "",
    }
