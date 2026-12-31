#!/usr/bin/env python3
"""Automatic upstream update checker and installer for `agy-omo-plugins`."""
from __future__ import annotations

import argparse, http.client, json, os, re, subprocess, sys, time, urllib.error, urllib.request  # noqa: E401
from typing import Final, Optional, Tuple, TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path: sys.path.insert(0, SCRIPT_DIR)

import hook_state, install_profile, omo_paths, proc_liveness  # noqa: E401, E402

PLUGIN_ROOT: Final[str] = os.path.dirname(SCRIPT_DIR)
HOME: Final[str] = os.path.expanduser("~")
_CLI_DIR: Final[str] = os.path.join(HOME, ".gemini", "antigravity-cli")
_DEFAULT_CACHE_PATH: Final[str] = os.path.join(_CLI_DIR, "cache", "plugin-update-state.json")
CACHE_PATH: str = _DEFAULT_CACHE_PATH
APPLY_STATE_PATH: str = os.path.join(_CLI_DIR, "cache", "plugin-auto-update.json")
LOG_PATH: str = os.path.join(_CLI_DIR, "log", "plugin-auto-update.log")
DEFAULT_TTL_SECONDS: Final[int] = 1800
APPLY_COOLDOWN_SECONDS: Final[int] = 600
DEFAULT_REPO: Final[str] = "islee23520/agy-omo-plugins"
DEFAULT_BRANCH: Final[str] = "main"
_TAG_VER_RE: Final[re.Pattern[str]] = omo_paths._STRICT_SEMVER_RE


class PluginUpdateReport(TypedDict):
    installed: Optional[str]; latest: Optional[str]; update_available: bool
    from_cache: bool; checked_at: int; repo: str; branch: str


class PluginApplyResult(TypedDict, total=False):
    ts: int; pid: int; before: Optional[str]; after: Optional[str]; target: Optional[str]
    status: str; notified: bool; repo_dir: str; error: str; fleet: bool; repo: str; branch: str


def _read_json(path: str) -> Optional[PluginApplyResult]:
    try:
        with open(path, encoding="utf-8") as f: obj = json.load(f)
        return obj if isinstance(obj, dict) else None
    except (OSError, ValueError, UnicodeError): return None


def _safe_ts(val: object) -> int: return int(val) if (isinstance(val, (int, float)) and not isinstance(val, bool) and val == val and 0 < val <= (time.time() + 300)) else 0  # noqa: OBJECT_OK
def _write_json(path: str, payload: PluginApplyResult) -> None: hook_state.atomic_write_text(path, json.dumps(payload, indent=2, ensure_ascii=False))
def _run_cmd(cmd: list[str], timeout: int, env: Optional[dict[str, str]] = None) -> subprocess.CompletedProcess[str]: return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout)
def _in_apply_cooldown(prev: PluginApplyResult, target: Optional[str], now: int) -> bool: return bool(target and prev.get("target") == target and prev.get("status") in ("ok", "error") and (now - _safe_ts(prev.get("ts"))) < APPLY_COOLDOWN_SECONDS)


def get_installed_version(plugin_root: str = PLUGIN_ROOT) -> Optional[str]:
    """Read installed `omo-native` plugin version from `plugin.json`."""
    try:
        with open(os.path.join(plugin_root, "plugin.json"), encoding="utf-8") as f: obj = json.load(f)
        return obj["version"].strip() if (isinstance(obj, dict) and isinstance(obj.get("version"), str) and obj["version"].strip()) else None
    except (OSError, ValueError, UnicodeError): return None


def _repo_and_branch(repo: Optional[str] = None, branch: Optional[str] = None) -> Tuple[str, str]: return ((repo or os.environ.get("AGY_OMO_REPO", "")).strip() or DEFAULT_REPO), ((branch or os.environ.get("AGY_OMO_BRANCH", "")).strip() or DEFAULT_BRANCH)


def _http_json(url: str, timeout: float) -> Optional[object]:  # noqa: OBJECT_OK
    req = urllib.request.Request(url, headers={"User-Agent": "omo-native-self-update/1.0", "Cache-Control": "no-cache", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp: return json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError, UnicodeError): return None


def fetch_latest_version(repo: Optional[str] = None, branch: Optional[str] = None, timeout: float = 2.0) -> Optional[str]:
    """Fetch upstream `omo-native` version within a single shared deadline (raw + Releases/Tags fallback)."""
    r, b, deadline = *_repo_and_branch(repo, branch), time.monotonic() + max(0.2, float(timeout))
    rem = lambda: deadline - time.monotonic()
    _tag_v = lambda raw: (raw.strip()[1:] if raw.strip().startswith("v") else raw.strip()) if (isinstance(raw, str) and len(raw.strip()) <= 256 and _TAG_VER_RE.fullmatch(raw.strip())) else None
    obj = _http_json(f"https://raw.githubusercontent.com/{r}/{b}/plugins/omo-native/plugin.json?cb={int(time.time())}", max(0.15, rem()))
    if isinstance(obj, dict) and isinstance(obj.get("version"), str) and obj["version"].strip(): return obj["version"].strip()
    if b != DEFAULT_BRANCH or rem() < 0.08: return None
    rel = _http_json(f"https://api.github.com/repos/{r}/releases/latest", max(0.1, rem()))
    if isinstance(rel, dict) and (rv := _tag_v(rel.get("tag_name"))): return rv
    if rem() < 0.08: return None
    tags = _http_json(f"https://api.github.com/repos/{r}/tags?per_page=8", max(0.1, rem()))
    best: Optional[str] = None
    for it in (tags if isinstance(tags, list) else ()):
        if isinstance(it, dict) and (v := _tag_v(it.get("name"))) and (best is None or _strict_cmp(best, v) == -1): best = v
    return best


def _strict_cmp(left: Optional[str], right: Optional[str]) -> Optional[int]: return omo_paths.compare_semver(left, right) if (isinstance(left, str) and isinstance(right, str) and len(left.strip()) <= 256 and len(right.strip()) <= 256) else None


def _load_policy() -> Tuple[bool, int, bool, Optional[str]]:
    env_off = os.environ.get("OMO_DISABLE_AUTO_UPDATE", "").strip() == "1"
    raw_ttl = os.environ.get("OMO_PLUGIN_UPDATE_TTL", "").strip()
    env_ttl = int(raw_ttl) if raw_ttl.isdigit() and int(raw_ttl) >= 60 else 0
    try:
        pol = __import__("plugin_update_ctl").load_auto_update_policy()
        return (False if env_off else bool(pol["enabled"])), (env_ttl or int(pol["check_interval_sec"])), bool(pol["fleet_sync"]), str(pol["channel"])
    except (ImportError, OSError, ValueError, KeyError, UnicodeError): return False, (env_ttl or DEFAULT_TTL_SECONDS), False, None


def _is_auto_update_enabled() -> bool: return _load_policy()[0]
def _effective_ttl() -> int: return _load_policy()[1]


def check_plugin_update(force_refresh: bool = False, offline: bool = False, timeout: float = 2.0, branch: Optional[str] = None) -> PluginUpdateReport:
    """Check installed vs upstream `agy-omo-plugins` version with repo/branch-scoped TTL caching."""
    r, b = _repo_and_branch(branch=branch)
    now, cached = int(time.time()), _read_json(CACHE_PATH) or {}
    c_match = (str(cached.get("repo") or DEFAULT_REPO).strip() == r and str(cached.get("branch") or DEFAULT_BRANCH).strip() == b)
    c_ts = _safe_ts(cached.get("ts")) if c_match else 0
    c_lat = str(cached.get("target")).strip() if (c_match and isinstance(cached.get("target"), str) and str(cached.get("target")).strip()) else None
    skip_net = offline or os.environ.get("OMO_SKIP_UPDATE_CHECK", "").strip() == "1" or (bool(os.environ.get("PYTEST_CURRENT_TEST", "").strip()) and CACHE_PATH == _DEFAULT_CACHE_PATH)
    from_cache, checked_at, latest = True, (c_ts or now), c_lat
    if not skip_net and (force_refresh or not (c_ts and (now - c_ts) < _effective_ttl() and c_lat)):
        fetched = fetch_latest_version(r, b, timeout=timeout)
        latest, from_cache, checked_at = (fetched if fetched else (None if force_refresh else c_lat)), False, now
        try: _write_json(CACHE_PATH, {"ts": checked_at, "target": latest, "repo": r, "branch": b})
        except OSError: pass
    installed = get_installed_version()
    upd_avail = bool(installed and latest and _strict_cmp(installed, latest) == -1)
    return {"installed": installed, "latest": latest, "update_available": upd_avail, "from_cache": from_cache, "checked_at": checked_at, "repo": r, "branch": b}


def sync_install_repo(repo_dir: Optional[str] = None, repo: Optional[str] = None, branch: Optional[str] = None, require_clean: bool = False) -> Tuple[bool, str]:
    """Ensure local checkout (`~/.agy-omo`) matches repo origin and fast-forwards safely."""
    puc, (r, b) = __import__("plugin_update_ctl"), _repo_and_branch(repo, branch)
    tdir = os.path.expanduser(repo_dir or os.environ.get("AGY_OMO_DIR", "").strip() or os.path.join(HOME, ".agy-omo"))
    try:
        if os.path.isdir(os.path.join(tdir, ".git")):
            if not puc.verify_checkout_origin_file(tdir, r): return False, f"checkout origin does not match configured repo {r}"
            has_gcfg = os.path.isfile(os.path.join(tdir, ".git", "config"))
            if require_clean and has_gcfg and ((st_r := _run_cmd(["git", "-C", tdir, "status", "--porcelain"], 10)).returncode != 0 or (st_r.stdout or "").strip()): return False, "checkout has uncommitted local modifications"
            fetch_ref = f"+refs/heads/{b}:refs/remotes/origin/{b}" if has_gcfg else b
            if (res_f := _run_cmd(["git", "-C", tdir, "fetch", "origin", fetch_ref], 45)).returncode != 0: return False, (res_f.stderr or res_f.stdout or f"exit {res_f.returncode}").strip()
            if has_gcfg:
                br_r = _run_cmd(["git", "-C", tdir, "rev-parse", "--abbrev-ref", "HEAD"], 10); cur_b = (br_r.stdout or "").strip() if br_r.returncode == 0 else ""
                if cur_b != b:
                    if puc.is_verified_managed_checkout(tdir, HOME, r, b, subprocess.run) and _run_cmd(["git", "-C", tdir, "checkout", "-B", b, f"origin/{b}"], 30).returncode == 0: return True, tdir
                    return False, f"checkout branch {cur_b or '?'} does not match channel {b}"
                if require_clean and ((ah_r := _run_cmd(["git", "-C", tdir, "rev-list", "--count", f"origin/{b}..HEAD"], 10)).returncode != 0 or (ah_r.stdout or "").strip() != "0"): return False, f"checkout commits diverged from origin/{b}"
            if (res_p := _run_cmd(["git", "-C", tdir, "pull", "--ff-only", "origin", b], 45)).returncode == 0: return True, tdir
            if puc.is_verified_managed_checkout(tdir, HOME, r, b, subprocess.run):
                for rec in (["git", "-C", tdir, "checkout", "-B", b, f"origin/{b}"], ["git", "-C", tdir, "reset", "--hard", f"origin/{b}"]):
                    if (rr := _run_cmd(rec, 30)).returncode != 0: return False, (rr.stderr or rr.stdout or f"exit {rr.returncode}").strip()
                return True, tdir
            return False, (res_p.stderr or res_p.stdout or f"exit {res_p.returncode}").strip()
        os.makedirs(os.path.dirname(os.path.abspath(tdir)), exist_ok=True)
        res = None
        for url in (f"https://github.com/{r}.git", f"git@github.com:{r}.git"):
            if (res := _run_cmd(["git", "clone", "--branch", b, "--depth", "1", url, tdir], 60)).returncode == 0: return True, tdir
        return False, ((res.stderr or res.stdout) if res else "git clone failed").strip()
    except (OSError, subprocess.SubprocessError) as exc: return False, str(exc)


def _write_apply_locked(payload: PluginApplyResult) -> bool:
    puc = __import__("plugin_update_ctl")
    tok = next((t for _ in range(25) if (t := puc.acquire_spawn_claim(APPLY_STATE_PATH)) is not None or time.sleep(0.02)), None)
    if tok is None: return False
    try: _write_json(APPLY_STATE_PATH, payload); return True
    except OSError: return False
    finally: puc.release_spawn_claim(APPLY_STATE_PATH, tok)


def run_self_update(fleet: bool = False, repo_dir: Optional[str] = None, target: Optional[str] = None, branch: Optional[str] = None, enforce_cooldown: bool = False, automatic: bool = False) -> PluginApplyResult:
    """Pull latest `agy-omo-plugins` checkout and run `install.py` under an exclusive owner-safe apply lock."""
    puc, now = __import__("plugin_update_ctl"), int(time.time())
    run_tok = puc.acquire_spawn_claim(APPLY_STATE_PATH, stale_sec=300.0, suffix=".run.lock")
    if run_tok is None: b_cur = get_installed_version(); return {"ts": now, "pid": os.getpid(), "before": b_cur, "after": b_cur, "target": target, "status": "busy", "error": "another updater is already running"}
    before = get_installed_version()
    def _fail(err_msg: str, rdir: str = "") -> PluginApplyResult:
        r: PluginApplyResult = {"ts": int(time.time()), "pid": os.getpid(), "before": before, "after": before, "target": target, "status": "error", "notified": False, "fleet": fleet, "error": err_msg[-400:].strip(), **({"repo_dir": rdir} if rdir else {})}
        _write_apply_locked(r); return r
    try:
        if automatic:
            if os.environ.get("OMO_SKIP_UPDATE_CHECK", "").strip() == "1": return {"ts": now, "pid": os.getpid(), "before": before, "after": before, "target": target, "status": "skipped", "error": "OMO_SKIP_UPDATE_CHECK=1"}
            pol_en, _, pol_fl, pol_ch = _load_policy()
            if not pol_en: return {"ts": now, "pid": os.getpid(), "before": before, "after": before, "target": target, "status": "disabled", "error": "auto-update disabled"}
            fleet, branch = bool(fleet and pol_fl), (pol_ch or branch)
            if not target or not before: return _fail("automatic apply requires target and readable installed version")
            if (cmp_b := _strict_cmp(before, target)) is None: return _fail(f"invalid version comparison: {before} -> {target}")
            if cmp_b >= 0: return {"ts": now, "pid": os.getpid(), "before": before, "after": before, "target": target, "status": "up_to_date"}
        if (enforce_cooldown or automatic) and _in_apply_cooldown(read_apply_state() or {}, target, now): return {"ts": now, "pid": os.getpid(), "before": before, "after": before, "target": target, "status": "cooldown", "error": "within apply cooldown"}
        if not _write_apply_locked({"ts": now, "pid": os.getpid(), "before": before, "target": target, "status": "running", "notified": False, "fleet": fleet}): return {"ts": now, "pid": os.getpid(), "before": before, "after": before, "target": target, "status": "busy", "error": "apply state lock unavailable"}
        ok, detail = sync_install_repo(repo_dir=repo_dir, branch=branch, require_clean=automatic)
        if not ok: return _fail(detail)
        staged_root = os.path.join(detail, "plugins", "omo-native")
        has_staged = os.path.isfile(os.path.join(staged_root, "plugin.json"))
        if automatic and not has_staged: return _fail("missing staged plugin.json in checkout", detail)
        if target and has_staged and ((cs := _strict_cmp(sv := get_installed_version(staged_root), target)) is None or cs < 0): return _fail(f"checkout version {sv or 'unreadable'} did not reach {target}", detail)
        installed_root = os.path.join(HOME, ".gemini", "config", "plugins", "omo-native")
        manifest = install_profile.read_profile_manifest(installed_root)
        raw_prof = str(manifest.get("profile") or "").strip().lower() if isinstance(manifest, dict) else ""
        eff_prof = "lite" if raw_prof == "lite" else ("standalone" if raw_prof in ("standalone", "standard", "full") else "")
        perm_flags = ["--no-full-permissions", "--no-default-agent"] if (automatic or puc.should_preserve_permissions(HOME)) else ["--with-full-permissions"]
        cmd = [sys.executable, "-X", "utf8", "-I", os.path.join(detail, "install.py"), "--with-hc-templates", "--with-statusline", "--install-cli", *perm_flags, "--no-permissions-prompt", *(["--profile", eff_prof] if eff_prof else []), *([] if fleet else ["--no-fleet"])]
        try: res = _run_cmd(cmd, 240, env={**os.environ, **({} if fleet else {"OMO_IN_FLEET_DEPLOY": "1"})})
        except (OSError, subprocess.SubprocessError) as exc: return _fail(str(exc), detail)
        after = get_installed_version(installed_root) or get_installed_version()
        st, err = ("ok", "") if res.returncode == 0 else ("error", (res.stderr or res.stdout or f"install.py exit {res.returncode}")[-400:].strip())
        if st == "ok" and target and ((ca := _strict_cmp(after, target)) is None or ca < 0): st, err = "error", f"installed version remained {after or 'unreadable'} (expected {target})"
        out: PluginApplyResult = {"ts": int(time.time()), "pid": os.getpid(), "before": before, "after": after, "target": target or after, "status": st, "notified": False, "repo_dir": detail, "fleet": fleet, **({"error": err} if err else {})}
        if not _write_apply_locked(out): out["status"], out["error"] = "error", "failed to persist apply receipt (state lock or I/O error)"
        return out
    finally: puc.release_spawn_claim(APPLY_STATE_PATH, run_tok, suffix=".run.lock")


def read_apply_state() -> Optional[PluginApplyResult]:
    """Read last apply state, marking stale/expired or dead-PID `running` records as `stale`."""
    st = _read_json(APPLY_STATE_PATH)
    if not st or st.get("status") != "running": return st
    age, pid = int(time.time()) - _safe_ts(st.get("ts")), st.get("pid")
    try: alive = bool(isinstance(pid, int) and not isinstance(pid, bool) and 1 <= pid <= 2_147_483_647 and proc_liveness.is_pid_alive(pid))
    except (OSError, OverflowError, ValueError): alive = False
    return {**st, "status": "stale"} if (age >= APPLY_COOLDOWN_SECONDS or (not alive and age > 5)) else st


def _spawn_detached(extra_args: Tuple[str, ...]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(LOG_PATH)), exist_ok=True)
    flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)) if os.name == "nt" else 0
    with open(LOG_PATH, "a", encoding="utf-8") as log_f:
        subprocess.Popen([sys.executable, "-X", "utf8", "-I", os.path.abspath(__file__), *extra_args], stdin=subprocess.DEVNULL, stdout=log_f, stderr=log_f, close_fds=True, start_new_session=(os.name != "nt"), creationflags=flags)


def _spawn_with_lock(fn_body: object) -> bool:  # noqa: OBJECT_OK
    puc = __import__("plugin_update_ctl")
    tok = puc.acquire_spawn_claim(APPLY_STATE_PATH)
    if tok is None: return False
    try: return bool(fn_body())
    finally: puc.release_spawn_claim(APPLY_STATE_PATH, tok)


def spawn_background_update(target_version: str, fleet: bool = False, branch: Optional[str] = None) -> bool:
    """Spawn detached background updater once per cooldown window with exclusive cross-process claim."""
    def _do() -> bool:
        now, prev = int(time.time()), read_apply_state() or {}
        if (prev.get("status") == "running" and (now - _safe_ts(prev.get("ts"))) < APPLY_COOLDOWN_SECONDS) or _in_apply_cooldown(prev, target_version, now): return False
        _write_json(APPLY_STATE_PATH, {"ts": now, "pid": 0, "target": target_version, "before": get_installed_version(), "status": "running", "notified": False, "fleet": fleet})
        _spawn_detached(("--auto-apply", "--fleet" if fleet else "--no-fleet", "--target", target_version) + (("--branch", branch) if branch else ())); return True
    return _spawn_with_lock(_do)


def spawn_background_check_and_apply(fleet: bool = False, branch: Optional[str] = None) -> bool:
    """Spawn detached background check-and-apply worker for long-running sessions."""
    def _do() -> bool:
        now, prev, (r, b) = int(time.time()), read_apply_state() or {}, _repo_and_branch(branch=branch)
        if prev.get("status") in ("running", "error") and (now - _safe_ts(prev.get("ts"))) < APPLY_COOLDOWN_SECONDS: return False
        cached = _read_json(CACHE_PATH) or {}
        c_match = (str(cached.get("repo") or DEFAULT_REPO).strip() == r and str(cached.get("branch") or DEFAULT_BRANCH).strip() == b)
        if c_match and (cts := _safe_ts(cached.get("ts"))) and (now - cts) < _effective_ttl(): return False
        _write_json(CACHE_PATH, {"ts": now, "target": (cached.get("target") if c_match else None), "repo": r, "branch": b})
        _spawn_detached(("--check-and-apply", "--fleet" if fleet else "--no-fleet") + (("--branch", branch) if branch else ())); return True
    return _spawn_with_lock(_do)


def consume_apply_notice() -> Optional[str]:
    """Atomically consume a one-shot notice for a newly completed or failed background auto-update."""
    out: list[Optional[str]] = [None]
    def _do() -> bool:
        st, inst = read_apply_state(), get_installed_version()
        if not st or st.get("notified"): return False
        msg = (f"[omo-native plugin-auto-update] Auto-updated agy-omo-plugins {st.get('before')} -> {inst}." if (st.get("status") == "ok" and st.get("after") == inst) else (f"[omo-native plugin-auto-update] Last auto-update failed ({str(st.get('error') or 'unknown')[:140]}); run `agy-omo self-update now` to retry." if st.get("status") == "error" else None))
        if msg:
            st["notified"], out[0] = True, msg
            try: _write_json(APPLY_STATE_PATH, st)
            except OSError: pass
        return bool(msg)
    _spawn_with_lock(_do)
    return out[0]


def format_session_start_update(timeout: float = 2.0) -> str:
    """Check upstream `agy-omo-plugins` on SessionStart and trigger background auto-update when behind."""
    enabled, _, fleet_sync, chan = _load_policy()
    skip_upd, rep = os.environ.get("OMO_SKIP_UPDATE_CHECK", "").strip() == "1", check_plugin_update(timeout=timeout, branch=chan)
    inst, lat, notice = rep["installed"], rep["latest"], consume_apply_notice()
    if notice and "failed" in notice: return notice
    if rep["update_available"] and lat:
        if skip_upd: return f"[omo-native plugin-version] agy-omo-plugins={inst or 'unknown'} (latest={lat}, update skipped)"
        if not enabled: return f"[omo-native plugin-update] agy-omo-plugins {inst} -> {lat} available (auto-update disabled). Run `agy-omo self-update now`."
        in_test = bool(os.environ.get("PYTEST_CURRENT_TEST", "").strip()) and CACHE_PATH == _DEFAULT_CACHE_PATH
        if in_test or spawn_background_update(lat, fleet=fleet_sync, branch=rep["branch"]):
            return f"[omo-native plugin-auto-update] Updating agy-omo-plugins {inst} -> {lat} automatically in background (~/.agy-omo -> install.py). Auto hot-reload will apply on next turn (or run `/reload`)."
        return f"[omo-native plugin-update] agy-omo-plugins {inst} -> {lat} available (updater active or in cooldown). Run `agy-omo self-update status`."
    return notice or f"[omo-native plugin-version] agy-omo-plugins={inst or 'unknown'} ({'latest' if (inst and lat and _strict_cmp(inst, lat) is not None) else 'latest=unknown'})"


def maybe_auto_update_on_launch(timeout: float = 2.0) -> None:
    """Synchronously apply available `agy-omo-plugins` update before `agy` execs if enabled."""
    enabled, _, fleet_sync, chan = _load_policy()
    if not enabled or os.environ.get("OMO_SKIP_UPDATE_CHECK", "").strip() == "1": return
    rep = check_plugin_update(timeout=timeout, branch=chan)
    if not (rep["update_available"] and rep["latest"]): return
    sys.stderr.write(f"[agy-omo] Auto-updating agy-omo-plugins {rep['installed']} -> {rep['latest']}...\n")
    res = run_self_update(fleet=fleet_sync, target=rep["latest"], branch=rep["branch"], automatic=True)
    msg = f"[agy-omo] Updated agy-omo-plugins to {res.get('after')}.\n" if res.get("status") == "ok" else (f"[agy-omo] Auto-update skipped: {res.get('error')}\n" if res.get("error") else "")
    if msg: sys.stderr.write(msg)


def main() -> int:
    hook_state.configure_stdio()
    p = argparse.ArgumentParser(description="Check and auto-update agy-omo-plugins.")
    for fl in ("--check", "--refresh", "--offline", "--fleet", "--check-and-apply", "--upgrade", "--auto-apply"): p.add_argument(fl, action="store_true")
    p.add_argument("--no-fleet", "--local-only", dest="no_fleet", action="store_true"); p.add_argument("--branch", default=None); p.add_argument("--target", default=None)
    args = p.parse_args()
    use_fleet, ok_st = bool(args.fleet and not args.no_fleet), ("ok", "busy", "cooldown", "disabled", "up_to_date", "skipped")
    if args.check_and_apply:
        rep = check_plugin_update(force_refresh=True, offline=args.offline, branch=args.branch)
        skip_auto = args.offline or os.environ.get("OMO_SKIP_UPDATE_CHECK", "").strip() == "1"
        res_obj: object = run_self_update(fleet=use_fleet, target=rep["latest"], branch=rep["branch"], automatic=True) if (not skip_auto and rep["update_available"] and rep["latest"] and _is_auto_update_enabled()) else rep  # noqa: OBJECT_OK
        print(json.dumps(res_obj, indent=2, ensure_ascii=False)); return 0 if (res_obj is rep or (isinstance(res_obj, dict) and res_obj.get("status") in ok_st)) else 1
    res_fin: object = ({"status": "skipped", "error": "offline"} if (args.auto_apply and args.offline) else run_self_update(fleet=use_fleet, target=args.target, branch=args.branch, automatic=bool(args.auto_apply))) if (args.auto_apply or args.upgrade) else check_plugin_update(force_refresh=args.refresh, offline=args.offline, branch=args.branch)  # noqa: OBJECT_OK
    print(json.dumps(res_fin, indent=2, ensure_ascii=False))
    return 0 if (not (args.auto_apply or args.upgrade) or (isinstance(res_fin, dict) and res_fin.get("status") in ok_st)) else 1


if __name__ == "__main__": sys.exit(main())
