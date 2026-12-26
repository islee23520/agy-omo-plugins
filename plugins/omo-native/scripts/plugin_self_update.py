#!/usr/bin/env python3
"""Automatic upstream update checker and installer for `agy-omo-plugins`."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Final, Optional, Tuple, TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import install_profile  # noqa: E402
import tool_updates  # noqa: E402

PLUGIN_ROOT: Final[str] = os.path.dirname(SCRIPT_DIR)
HOME: Final[str] = os.path.expanduser("~")
_DEFAULT_CACHE_PATH: Final[str] = os.path.join(HOME, ".gemini", "antigravity-cli", "cache", "plugin-update-state.json")
CACHE_PATH: str = _DEFAULT_CACHE_PATH
APPLY_STATE_PATH: str = os.path.join(HOME, ".gemini", "antigravity-cli", "cache", "plugin-auto-update.json")
LOG_PATH: str = os.path.join(HOME, ".gemini", "antigravity-cli", "log", "plugin-auto-update.log")
DEFAULT_TTL_SECONDS: Final[int] = 300
APPLY_COOLDOWN_SECONDS: Final[int] = 600
DEFAULT_REPO: Final[str] = "islee23520/agy-omo-plugins"
DEFAULT_BRANCH: Final[str] = "main"


class PluginUpdateReport(TypedDict):
    installed: Optional[str]
    latest: Optional[str]
    update_available: bool
    from_cache: bool
    checked_at: int
    repo: str
    branch: str


class PluginApplyResult(TypedDict, total=False):
    ts: int
    before: Optional[str]
    after: Optional[str]
    target: Optional[str]
    status: str
    notified: bool
    repo_dir: str
    error: str


def _read_json(path: str) -> Optional[PluginApplyResult]:
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _write_json(path: str, payload: PluginApplyResult) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        for attempt in range(3):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if os.name != "nt" or attempt == 2:
                    raise
                time.sleep(0.01 * (attempt + 1))
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError as exc:
                sys.stderr.write(f"[omo-native] warning: temp cleanup failed for {tmp}: {exc}\n")


def get_installed_version(plugin_root: str = PLUGIN_ROOT) -> Optional[str]:
    """Read installed `omo-native` plugin version from `plugin.json`."""
    try:
        with open(os.path.join(plugin_root, "plugin.json"), encoding="utf-8") as f:
            ver = json.load(f).get("version")
        return ver.strip() if isinstance(ver, str) and ver.strip() else None
    except (OSError, json.JSONDecodeError):
        return None


def _repo_and_branch(repo: Optional[str] = None, branch: Optional[str] = None) -> Tuple[str, str]:
    r = (repo or os.environ.get("AGY_OMO_REPO", "")).strip() or DEFAULT_REPO
    b = (branch or os.environ.get("AGY_OMO_BRANCH", "")).strip() or DEFAULT_BRANCH
    return r, b


def fetch_latest_version(repo: Optional[str] = None, branch: Optional[str] = None, timeout: float = 2.0) -> Optional[str]:
    """Fetch upstream `omo-native` version from GitHub raw `plugin.json`."""
    r, b = _repo_and_branch(repo, branch)
    url = f"https://raw.githubusercontent.com/{r}/{b}/plugins/omo-native/plugin.json"
    req = urllib.request.Request(url, headers={"User-Agent": "omo-native-self-update/1.0", "Cache-Control": "no-cache"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            obj = json.loads(resp.read().decode("utf-8", errors="replace"))
        ver = obj.get("version") if isinstance(obj, dict) else None
        return ver.strip() if isinstance(ver, str) and ver.strip() else None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
        return None


def check_plugin_update(force_refresh: bool = False, offline: bool = False, timeout: float = 2.0) -> PluginUpdateReport:
    """Check installed vs upstream `agy-omo-plugins` version with TTL caching."""
    r, b = _repo_and_branch()
    now = int(time.time())
    cached = _read_json(CACHE_PATH) or {}
    c_ts = int(cached.get("ts") or 0) if isinstance(cached.get("ts"), (int, float)) else 0
    c_lat = str(cached.get("target")).strip() if isinstance(cached.get("target"), str) and str(cached.get("target")).strip() else None
    raw_ttl = os.environ.get("OMO_PLUGIN_UPDATE_TTL", "").strip()
    ttl = int(raw_ttl) if raw_ttl.isdigit() else DEFAULT_TTL_SECONDS
    skip_net = offline or os.environ.get("OMO_SKIP_UPDATE_CHECK", "").strip() == "1" or (
        bool(os.environ.get("PYTEST_CURRENT_TEST", "").strip()) and CACHE_PATH == _DEFAULT_CACHE_PATH
    )
    from_cache, checked_at, latest = True, (c_ts or now), c_lat
    if not skip_net and (force_refresh or not (c_ts and (now - c_ts) < ttl and c_lat)):
        fetched = fetch_latest_version(r, b, timeout=timeout)
        if fetched:
            latest = fetched
        from_cache, checked_at = False, now
        try:
            _write_json(CACHE_PATH, {"ts": checked_at, "target": latest})
        except OSError as exc:
            sys.stderr.write(f"[omo-native] warning: failed to write plugin update cache: {exc}\n")
    installed = get_installed_version()
    return {
        "installed": installed, "latest": latest,
        "update_available": bool(installed and latest and tool_updates.is_update_available(installed, latest)),
        "from_cache": from_cache, "checked_at": checked_at, "repo": r, "branch": b,
    }


def sync_install_repo(repo_dir: Optional[str] = None, repo: Optional[str] = None, branch: Optional[str] = None) -> Tuple[bool, str]:
    """Ensure local checkout (`~/.agy-omo`) is cloned and fast-forwarded to latest upstream."""
    r, b = _repo_and_branch(repo, branch)
    tdir = os.path.expanduser(repo_dir or os.environ.get("AGY_OMO_DIR", "").strip() or os.path.join(HOME, ".agy-omo"))
    if os.path.isdir(os.path.join(tdir, ".git")):
        for cmd in (["git", "-C", tdir, "fetch", "origin", b], ["git", "-C", tdir, "pull", "--ff-only", "origin", b]):
            res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)
            if res.returncode != 0:
                return False, (res.stderr or res.stdout or f"exit {res.returncode}").strip()
        return True, tdir
    os.makedirs(os.path.dirname(os.path.abspath(tdir)), exist_ok=True)
    for remote_url in (f"https://github.com/{r}.git", f"git@github.com:{r}.git"):
        res = subprocess.run(["git", "clone", "--branch", b, "--depth", "1", remote_url, tdir], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
        if res.returncode == 0:
            return True, tdir
    return False, (res.stderr or res.stdout or "git clone failed").strip()


def run_self_update(fleet: bool = False, repo_dir: Optional[str] = None, target: Optional[str] = None) -> PluginApplyResult:
    """Pull latest `agy-omo-plugins` checkout and run `install.py`."""
    before = get_installed_version()
    ok, detail = sync_install_repo(repo_dir=repo_dir)
    if not ok:
        out: PluginApplyResult = {"ts": int(time.time()), "before": before, "after": before, "target": target, "status": "error", "notified": False, "error": detail}
        _write_json(APPLY_STATE_PATH, out)
        return out
    installer = os.path.join(detail, "install.py")
    installed_root = os.path.join(HOME, ".gemini", "config", "plugins", "omo-native")
    manifest = install_profile.read_profile_manifest(installed_root)
    active_profile = str(manifest.get("profile") or "").strip().lower() if isinstance(manifest, dict) else ""
    cmd = [sys.executable, "-X", "utf8", "-I", installer, "--with-hc-templates", "--with-statusline", "--install-cli", "--with-full-permissions"]
    if active_profile in ("lite", "standard", "full"):
        cmd.extend(["--profile", active_profile])
    if not fleet:
        cmd.append("--no-fleet")
    env = dict(os.environ)
    if not fleet:
        env["OMO_IN_FLEET_DEPLOY"] = "1"
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=240)
    after = get_installed_version(installed_root) or get_installed_version()
    status = "ok" if res.returncode == 0 else "error"
    out = {"ts": int(time.time()), "before": before, "after": after, "target": after or target, "status": status, "notified": False, "repo_dir": detail}
    if res.returncode != 0:
        out["error"] = (res.stderr or res.stdout or f"install.py exit {res.returncode}")[-400:].strip()
    _write_json(APPLY_STATE_PATH, out)
    return out


def spawn_background_update(target_version: str) -> bool:
    """Spawn detached background updater once per cooldown window."""
    now = int(time.time())
    prev = _read_json(APPLY_STATE_PATH) or {}
    if prev.get("target") == target_version and prev.get("status") in ("running", "ok") and (now - int(prev.get("ts") or 0)) < APPLY_COOLDOWN_SECONDS:
        return False
    _write_json(APPLY_STATE_PATH, {"ts": now, "target": target_version, "before": get_installed_version(), "status": "running", "notified": False})
    os.makedirs(os.path.dirname(os.path.abspath(LOG_PATH)), exist_ok=True)
    flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)) if os.name == "nt" else 0
    cmd = [sys.executable, "-X", "utf8", "-I", os.path.abspath(__file__), "--auto-apply", "--no-fleet"]
    with open(LOG_PATH, "a", encoding="utf-8") as log_f:
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log_f, stderr=log_f, close_fds=True, start_new_session=(os.name != "nt"), creationflags=flags)
    return True


def format_session_start_update(timeout: float = 2.0) -> str:
    """Check upstream `agy-omo-plugins` on SessionStart and trigger background auto-update when behind."""
    rep = check_plugin_update(timeout=timeout)
    inst, lat = rep["installed"], rep["latest"]
    if rep["update_available"] and lat:
        if os.environ.get("OMO_DISABLE_AUTO_UPDATE", "").strip() == "1":
            return f"[omo-native plugin-update] agy-omo-plugins {inst} -> {lat} available (auto-update disabled). Run `agy-omo update --repo`."
        if not (bool(os.environ.get("PYTEST_CURRENT_TEST", "").strip()) and CACHE_PATH == _DEFAULT_CACHE_PATH):
            spawn_background_update(lat)
        return f"[omo-native plugin-auto-update] Updating agy-omo-plugins {inst} -> {lat} automatically in background (~/.agy-omo -> install.py). Run `/reload` or restart `agy` once finished if hooks changed."
    st = _read_json(APPLY_STATE_PATH)
    if st and st.get("status") == "ok" and st.get("after") == inst and not st.get("notified"):
        st["notified"] = True
        try:
            _write_json(APPLY_STATE_PATH, st)
        except OSError:
            return f"[omo-native plugin-auto-update] Auto-updated agy-omo-plugins {st.get('before')} -> {inst} (now running latest)."
        return f"[omo-native plugin-auto-update] Auto-updated agy-omo-plugins {st.get('before')} -> {inst} (now running latest)."
    return f"[omo-native plugin-version] agy-omo-plugins={inst or 'unknown'} ({'latest' if lat else 'latest=unknown'})"


def maybe_auto_update_on_launch(timeout: float = 2.0) -> None:
    """Synchronously apply available `agy-omo-plugins` update before `agy` execs if enabled."""
    if os.environ.get("OMO_DISABLE_AUTO_UPDATE", "").strip() == "1" or os.environ.get("OMO_SKIP_UPDATE_CHECK", "").strip() == "1":
        return
    rep = check_plugin_update(timeout=timeout)
    if rep["update_available"] and rep["latest"]:
        sys.stderr.write(f"[agy-omo] Auto-updating agy-omo-plugins {rep['installed']} -> {rep['latest']}...\n")
        res = run_self_update(fleet=False, target=rep["latest"])
        if res.get("status") == "ok":
            sys.stderr.write(f"[agy-omo] Updated agy-omo-plugins to {res.get('after')}.\n")
        elif res.get("error"):
            sys.stderr.write(f"[agy-omo] Auto-update skipped: {res.get('error')}\n")


def main() -> int:
    hook_state.configure_stdio()
    p = argparse.ArgumentParser(description="Check and auto-update agy-omo-plugins.")
    p.add_argument("--check", action="store_true")
    p.add_argument("--refresh", action="store_true")
    p.add_argument("--offline", action="store_true")
    p.add_argument("--upgrade", "--auto-apply", dest="upgrade", action="store_true")
    p.add_argument("--fleet", action="store_true")
    p.add_argument("--no-fleet", "--local-only", dest="no_fleet", action="store_true")
    args = p.parse_args()
    if args.upgrade:
        use_fleet = bool(args.fleet and not args.no_fleet)
        res = run_self_update(fleet=use_fleet)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("status") == "ok" else 1
    print(json.dumps(check_plugin_update(force_refresh=args.refresh, offline=args.offline), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
