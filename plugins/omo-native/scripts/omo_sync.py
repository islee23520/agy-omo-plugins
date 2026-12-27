#!/usr/bin/env python3
"""Check, upgrade, and verify adapter alignment with global `omo-ai`."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Dict, Final, List, Optional, Union

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import install_tree  # noqa: E402
import omo_paths  # noqa: E402
from engine_installer import InstallResult  # noqa: E402
from omo_agents_sync import SyncReport  # noqa: E402
from omo_sync_audit import EXCLUDED_SKILLS, KNOWN_RUNTIMES, AuditSummary, audit_adapters as _audit_adapters_impl  # noqa: E402, F401

HOME: Final[str] = os.path.expanduser("~")
IS_WIN: Final[bool] = os.name == "nt"
OMO_BUNDLE_ROOT: str = os.path.join(HOME, ".gemini", "config", "plugins", "omo-bundle")
CACHE_PATH: str = os.path.join(HOME, ".gemini", "antigravity-cli", "cache", "omo-sync-state.json")


class SyncCacheState(TypedDict):
    checked_at: int
    installed_version: Optional[str]
    latest_version: Optional[str]
    update_available: bool
    engine_version: Optional[str]
    engine_matches_omo: bool
    broken_adapters: List[str]
    new_runtimes: List[str]
    removed_runtimes: List[str]
    unlinked_skills: List[str]
    stale_linked_skills: List[str]
    missing_agents: List[str]
    drifted_agents: List[str]
    frontmatter_errors: List[str]
    unclassified_extensions: List[str]
    unclassified_conditional_skills: List[str]
    status: str


class SyncCommandResult(TypedDict, total=False):
    mode: str
    offline: bool
    latest_version: Optional[str]
    link_skills: Dict[str, Union[int, str, bool]]
    sync_agents: SyncReport
    engine: InstallResult
    engine_busy: bool
    engine_restart_required: bool
    replaced_while_running: bool
    audit: AuditSummary
    cache: SyncCacheState
    upgraded_from: Optional[str]
    upgraded_to: Optional[str]
    upgrade_ran: bool
    upgrade_skipped: str
    install_method: str
    bun_rc: int


class OmoSyncError(Exception):
    """Raised when `omo-ai` upgrade or adapter synchronization fails."""


def omo_root() -> str:
    """Resolve the active global `omo-ai` installation directory."""
    return omo_paths.resolve_omo_root()


def get_installed_omo_version() -> Optional[str]:
    """Return installed `omo-ai` version from `package.json`, or `None`."""
    return omo_paths.resolve_omo_version()


def fetch_latest_npm_version(timeout: float = 5) -> Optional[str]:
    """Fetch the latest published `omo-ai` version from the npm registry."""
    req = urllib.request.Request(
        "https://registry.npmjs.org/omo-ai/latest",
        headers={"User-Agent": "omo-native-sync/1.0", "Accept": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        ver = data.get("version")
        return ver.strip() if isinstance(ver, str) and ver.strip() else None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return None


def find_bun() -> Optional[str]:
    """Locate the `bun` binary if installed."""
    return omo_paths.find_bun()


def audit_adapters(latest_version: Optional[str] = None) -> AuditSummary:
    """Inspect `omo-ai` runtime adapters, linked skills, and `senpi-desktop-engine` alignment."""
    return _audit_adapters_impl(omo_root(), get_installed_omo_version(), OMO_BUNDLE_ROOT, latest_version)


def is_newer_version(latest: Optional[str], installed: Optional[str]) -> bool:
    """Return True only when `latest` is strictly newer than `installed` by SemVer 2.0.0."""
    if not latest or not installed:
        return False
    return omo_paths.compare_semver(latest, installed) == 1


def write_cache(audit: AuditSummary, latest_version: Optional[str]) -> SyncCacheState:
    """Persist the latest `omo-ai` audit snapshot for `SessionStart` hooks."""
    os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
    installed_ver = audit.get("installed_version")
    state: SyncCacheState = {
        "checked_at": int(time.time()),
        "installed_version": installed_ver,
        "latest_version": latest_version,
        "update_available": is_newer_version(latest_version, installed_ver if isinstance(installed_ver, str) else None),
        "engine_version": audit.get("engine_version"),
        "engine_matches_omo": bool(audit.get("engine_matches_omo")),
        "broken_adapters": list(audit.get("broken_adapters") or []),
        "new_runtimes": list(audit.get("new_runtimes") or []),
        "removed_runtimes": list(audit.get("removed_runtimes") or []),
        "unlinked_skills": list(audit.get("unlinked_skills") or []),
        "stale_linked_skills": list(audit.get("stale_linked_skills") or []),
        "missing_agents": list(audit.get("missing_agents") or []),
        "drifted_agents": list(audit.get("drifted_agents") or []),
        "frontmatter_errors": list(audit.get("frontmatter_errors") or []),
        "unclassified_extensions": list(audit.get("unclassified_extensions") or []),
        "unclassified_conditional_skills": list(audit.get("unclassified_conditional_skills") or []),
        "status": str(audit.get("status") or "ok"),
    }
    tmp = f"{CACHE_PATH}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)
    hook_state.atomic_replace(tmp, CACHE_PATH)
    return state


def _sync_bundle_links() -> Dict[str, Union[int, str, bool]]:
    link_script = os.path.join(OMO_BUNDLE_ROOT, "scripts", "link_omo_skills.py")
    if not os.path.isfile(link_script):
        return {"linked": 0, "skipped": "link_omo_skills.py not found"}
    spec = importlib.util.spec_from_file_location("link_omo_skills", link_script)
    if spec is None or spec.loader is None:
        return {"linked": 0, "skipped": f"cannot load {link_script}"}
    link_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(link_mod)
    res = link_mod.sync_links()
    return dict(res) if isinstance(res, dict) else {"linked": 0}


def run_sync(latest_version: Optional[str] = None) -> SyncCommandResult:
    """Re-link `omo-ai` skills, sync desktop engine, and refresh adapter audit."""
    import computer_use_mcp
    import omo_agents_sync

    link_res = _sync_bundle_links()
    agents_res = omo_agents_sync.sync_agents(agents_dir=os.path.join(os.path.dirname(SCRIPT_DIR), "agents"))
    engine_res = computer_use_mcp.install_engine(if_outdated=True)
    audit = audit_adapters(latest_version=latest_version)
    busy = bool(engine_res.get("busy"))
    restart_req = bool(engine_res.get("restart_required"))
    replaced_running = bool(engine_res.get("replaced_while_running"))
    if busy:
        print(f"warning: senpi-desktop-engine busy: {engine_res.get('error', '')}", file=sys.stderr)
    elif restart_req:
        print("note: senpi-desktop-engine replaced while running; restart active MCP session.", file=sys.stderr)
    return {
        "mode": "sync",
        "link_skills": link_res,
        "sync_agents": agents_res,
        "engine": engine_res,
        "engine_busy": busy,
        "engine_restart_required": restart_req,
        "replaced_while_running": replaced_running,
        "audit": audit,
        "cache": write_cache(audit, latest_version),
    }


def run_upgrade(force: bool = False) -> SyncCommandResult:
    """Upgrade global `omo-ai` via `bun` if outdated (or skip on standalone), then synchronize adapters."""
    _, install_method = omo_paths.resolve_omo_install()
    installed_before = get_installed_omo_version()
    latest_ver = fetch_latest_npm_version(timeout=10)
    if install_method == "standalone":
        print("note: standalone omo-ai install detected; run `omo update` to upgrade (running sync only).", file=sys.stderr)
        sync_res = run_sync(latest_version=latest_ver or installed_before)
        sync_res.update({
            "mode": "upgrade",
            "upgraded_from": installed_before,
            "upgraded_to": installed_before,
            "upgrade_ran": False,
            "upgrade_skipped": "standalone",
            "install_method": "standalone",
            "bun_rc": 0,
        })
        return sync_res
    bun_bin = find_bun()
    if not bun_bin:
        raise OmoSyncError("`bun` binary not found; cannot upgrade omo-ai.")
    need_upgrade = force or (installed_before is None) or is_newer_version(latest_ver, installed_before)
    bun_rc = 0
    if need_upgrade:
        env = dict(os.environ, PATH=os.path.dirname(bun_bin) + os.pathsep + os.environ.get("PATH", ""))
        res = subprocess.run(
            [bun_bin, "add", "-g", "omo-ai@latest"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        bun_rc = res.returncode
        if bun_rc != 0:
            err_detail = (res.stdout + "\n" + res.stderr).strip()
            raise OmoSyncError(f"bun add -g omo-ai@latest failed (rc={bun_rc}): {err_detail}")
    installed_after = get_installed_omo_version()
    sync_res = run_sync(latest_version=latest_ver or installed_after)
    sync_res.update({
        "mode": "upgrade",
        "upgraded_from": installed_before,
        "upgraded_to": installed_after,
        "upgrade_ran": need_upgrade,
        "install_method": install_method,
        "bun_rc": bun_rc,
    })
    return sync_res


def run_check(offline: bool = False) -> SyncCommandResult:
    """Run a non-mutating `omo-ai` version and adapter audit."""
    latest_ver = None if offline else fetch_latest_npm_version(timeout=5)
    audit = audit_adapters(latest_version=latest_ver)
    return {"mode": "check", "offline": offline, "latest_version": latest_ver, "audit": audit, "cache": write_cache(audit, latest_ver)}


def main() -> int:
    hook_state.configure_stdio()
    parser = argparse.ArgumentParser(description="Check, sync, and upgrade omo-ai and its adapters.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--check", action="store_true", help="Inspect versions and adapter contracts (default).")
    group.add_argument("--sync", action="store_true", help="Re-link skills, sync desktop engine, and audit adapters.")
    group.add_argument("--upgrade", action="store_true", help="Upgrade global omo-ai via bun if needed, then sync.")
    parser.add_argument("--offline", action="store_true", help="Skip npm registry check in --check mode.")
    parser.add_argument("--force", action="store_true", help="Force `bun add -g omo-ai@latest` in --upgrade mode.")
    parser.add_argument("--no-fleet", "--local-only", dest="no_fleet", action="store_true", help="Skip automatic `hc` fleet deployment after --upgrade.")
    args = parser.parse_args()
    try:
        if args.upgrade:
            out = run_upgrade(force=args.force)
            if not args.no_fleet and shutil.which("hc") and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1":
                out["fleet_deploy"] = install_tree.run_auto_fleet_deploy(os.path.join(SCRIPT_DIR, "deploy_hc_fleet.py"), upgrade_omo=True)
        elif args.sync:
            out = run_sync(latest_version=None if args.offline else fetch_latest_npm_version(timeout=5))
        else:
            out = run_check(offline=args.offline)
        print(json.dumps(out, indent=2, ensure_ascii=False))
        audit_obj = out.get("audit")
        return 1 if isinstance(audit_obj, dict) and audit_obj.get("broken_adapters") else 0
    except (OmoSyncError, OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
