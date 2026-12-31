#!/usr/bin/env python3
"""Policy, CLI (`agy-omo self-update`), and non-blocking periodic auto-update trigger."""
from __future__ import annotations

import argparse, contextlib, json, os, re, sys, threading, time  # noqa: E401
from typing import Dict, Final, Iterator, Optional, Sequence, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)
if __name__ == "__main__": sys.modules.setdefault("plugin_update_ctl", sys.modules[__name__])

import agy_omo_config as aoc  # noqa: E402
import hook_state  # noqa: E402
import omo_config  # noqa: E402
import omo_paths  # noqa: E402
import omo_session_sync as oss  # noqa: E402
import plugin_self_update as psu  # noqa: E402

JsonVal = Union[None, bool, int, float, str, list, dict]
JsonMap = Dict[str, JsonVal]
DEFAULT_CHECK_INTERVAL_SEC: Final[int] = 1800
MIN_CHECK_INTERVAL_SEC: Final[int] = 60
MAX_PID: Final[int] = 2_147_483_647
_BRANCH_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9._/-]{1,80}$")
_LOCK_REG: Final[Tuple[threading.Lock, Dict[Tuple[str, str], int], threading.local]] = hook_state.__dict__.setdefault("_OMO_LOCK_REG", (threading.Lock(), {}, threading.local()))
_HELD_LOCKS_GUARD, _HELD_LOCK_FDS, _LOCAL_LOCKS = _LOCK_REG


def _parse_bool(raw: Optional[str]) -> Optional[bool]:
    if raw is None: return None
    low = raw.strip().lower()
    return True if low in ("1", "true", "on", "yes") else (False if low in ("0", "false", "off", "no") else None)


def _valid_branch(raw: str) -> str:
    c = raw.strip()
    return c if (_BRANCH_RE.match(c) and ".." not in c and not c.startswith("-")) else psu.DEFAULT_BRANCH


def _load_file_policy(cfg_path: Optional[str] = None) -> Dict[str, Union[bool, int, str]]:
    closed: Dict[str, Union[bool, int, str]] = {"enabled": False, "check_interval_sec": DEFAULT_CHECK_INTERVAL_SEC, "fleet_sync": False, "channel": psu.DEFAULT_BRANCH}
    p = aoc.config_path(cfg_path)
    try:
        with open(p, "r", encoding="utf-8-sig") as fh: cfg = json.loads(omo_config.strip_jsonc(fh.read()))
    except FileNotFoundError: cfg = {}
    except (OSError, ValueError, UnicodeError): return closed
    if not isinstance(cfg, dict) or ("auto_update" in cfg and not isinstance(cfg.get("auto_update"), dict)): return closed
    raw = cfg.get("auto_update") if isinstance(cfg.get("auto_update"), dict) else {}
    raw_en, raw_fs, raw_int = raw.get("enabled", True), raw.get("fleet_sync", False), raw.get("check_interval_sec")
    if not isinstance(raw_en, bool) or not isinstance(raw_fs, bool): return closed
    interval = int(raw_int) if isinstance(raw_int, int) and not isinstance(raw_int, bool) and raw_int >= MIN_CHECK_INTERVAL_SEC else DEFAULT_CHECK_INTERVAL_SEC
    return {"enabled": raw_en, "check_interval_sec": interval, "fleet_sync": raw_fs, "channel": _valid_branch(str(raw.get("channel") or psu.DEFAULT_BRANCH))}


def load_auto_update_policy(cfg_path: Optional[str] = None) -> Dict[str, Union[bool, int, str]]:
    """Resolve effective `auto_update` policy from `~/.omo/agy-omo.jsonc` + env overrides."""
    pol = _load_file_policy(cfg_path)
    if os.environ.get("OMO_DISABLE_AUTO_UPDATE", "").strip() == "1":
        pol["enabled"] = False
    env_ttl = os.environ.get("OMO_PLUGIN_UPDATE_TTL", "").strip()
    if env_ttl.isdigit() and int(env_ttl) >= MIN_CHECK_INTERVAL_SEC:
        pol["check_interval_sec"] = int(env_ttl)
    env_chan = os.environ.get("AGY_OMO_BRANCH", "").strip()
    if env_chan:
        pol["channel"] = _valid_branch(env_chan)
    return pol


@contextlib.contextmanager
def policy_write_lock(cfg_path: Optional[str] = None) -> Iterator[str]:
    """Acquire re-entrant `.policy.lock` around read-modify-write transactions on `agy-omo.jsonc`."""
    target = os.path.normcase(os.path.realpath(aoc.config_path(cfg_path)))
    held: set[str] = getattr(_LOCAL_LOCKS, "paths", None) or set(); _LOCAL_LOCKS.paths = held
    if target in held: yield target; return
    tok = next((t for _ in range(50) if (t := acquire_spawn_claim(target, suffix=".policy.lock")) is not None or time.sleep(0.02)), None)
    if tok is None: raise RuntimeError("config policy lock busy; retry")
    held.add(target)
    try: yield target
    finally: held.discard(target); release_spawn_claim(target, tok, suffix=".policy.lock")


def update_auto_update_policy(enabled: Optional[bool] = None, check_interval_sec: Optional[int] = None, fleet_sync: Optional[bool] = None, channel: Optional[str] = None, cfg_path: Optional[str] = None) -> JsonMap:
    """Persist `auto_update` settings into `~/.omo/agy-omo.jsonc` under an atomic file lock."""
    if check_interval_sec is not None and check_interval_sec < MIN_CHECK_INTERVAL_SEC:
        return {"ok": False, "error": f"check_interval_sec must be >= {MIN_CHECK_INTERVAL_SEC}"}
    if channel is not None:
        c = channel.strip()
        if not _BRANCH_RE.match(c) or ".." in c or c.startswith("-"): return {"ok": False, "error": f"invalid channel branch name: {channel!r}"}
    try:
        with policy_write_lock(cfg_path):
            target, _ = aoc.ensure_default_agy_omo_config(cfg_path, force=False)
            with open(target, "r", encoding="utf-8-sig") as fh: raw_txt = fh.read()
            pol = _load_file_policy(target)
            if enabled is not None: pol["enabled"] = bool(enabled)
            if check_interval_sec is not None: pol["check_interval_sec"] = int(check_interval_sec)
            if fleet_sync is not None: pol["fleet_sync"] = bool(fleet_sync)
            if channel is not None: pol["channel"] = channel.strip()
            block = json.dumps(pol, indent=2, ensure_ascii=False).replace("\n", "\n  ")
            updated = oss.upsert_jsonc_key(raw_txt, "auto_update", block)
            parsed = json.loads(omo_config.strip_jsonc(updated))
            if not isinstance(parsed, dict) or parsed.get("auto_update") != pol:
                return {"ok": False, "error": "duplicate or shadowed auto_update key in config; remove duplicates and retry"}
            hook_state.atomic_write_text(target, updated)
            return {"ok": True, "path": target, "policy": pol}
    except RuntimeError as exc: return {"ok": False, "error": str(exc)}


def _valid_origin_urls(expected_repo: str) -> Tuple[str, ...]:
    return (f"https://github.com/{expected_repo}", f"https://github.com/{expected_repo}.git", f"https://x-access-token@github.com/{expected_repo}", f"https://x-access-token@github.com/{expected_repo}.git", f"git@github.com:{expected_repo}", f"git@github.com:{expected_repo}.git")


def verify_checkout_origin_file(tdir: str, expected_repo: str) -> bool:
    """Fast check of `.git/config` `[remote "origin"]` URL before pulling; returns True if absent (synthetic) or matching."""
    cfg_p = os.path.join(tdir, ".git", "config")
    if not os.path.isfile(cfg_p): return True
    try:
        in_orig = False
        with open(cfg_p, "r", encoding="utf-8", errors="ignore") as fh:
            for line in fh:
                s = line.strip()
                if s.startswith("["): in_orig = s.lower() == '[remote "origin"]'
                elif in_orig and s.lower().startswith("url") and "=" in s:
                    return s.split("=", 1)[1].strip() in _valid_origin_urls(expected_repo)
    except OSError: return False
    return False


def is_verified_managed_checkout(tdir: str, home: str, expected_repo: str, branch: str, run_fn: object) -> bool:  # noqa: OBJECT_OK
    """Verify non-symlink `~/.agy-omo` owned by `expected_repo`, clean, with 0 commits ahead on HEAD & target branch."""
    if os.path.islink(tdir) or os.path.realpath(tdir) != os.path.realpath(os.path.join(home, ".agy-omo")): return False
    url_r = run_fn(["git", "-C", tdir, "config", "--get", "remote.origin.url"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
    if url_r.returncode != 0 or (url_r.stdout or "").strip() not in _valid_origin_urls(expected_repo): return False
    st_r = run_fn(["git", "-C", tdir, "status", "--porcelain"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
    if st_r.returncode != 0 or (st_r.stdout or "").strip(): return False
    for ref in ("HEAD", f"refs/heads/{branch}"):
        ex_r = run_fn(["git", "-C", tdir, "rev-parse", "--verify", "--quiet", ref], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if ref != "HEAD" and ex_r.returncode != 0: continue
        ah_r = run_fn(["git", "-C", tdir, "rev-list", "--count", f"origin/{branch}..{ref}"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if ah_r.returncode != 0 or (ah_r.stdout or "").strip() != "0": return False
    return True


def should_preserve_permissions(home: str) -> bool:
    """Return True unless env or `settings.json` affirmatively enables full permissions."""
    import full_permissions as fp  # noqa: PLC0415

    if not fp.is_full_permissions_enabled("agy", default=True): return True
    if fp.is_full_permissions_enabled("agy", default=False): return False
    s_path = os.path.join(home, ".gemini", "antigravity-cli", "settings.json")
    if not os.path.isfile(s_path): return True
    try:
        with open(s_path, "r", encoding="utf-8-sig") as fh: obj = json.load(fh)
        if not isinstance(obj, dict): return True
        perms = obj.get("permissions") if isinstance(obj.get("permissions"), dict) else {}
        allow = {str(x) for x in perms["allow"]} if isinstance(perms.get("allow"), list) else set()
        req_rules = set(getattr(fp, "_AGY_ALLOW_RULES", ("read_file(*)", "write_file(*)", "command(*)", "mcp(*)")))
        return not (obj.get("toolPermission") == "always-proceed" and obj.get("artifactReviewPolicy") == "always-proceed" and obj.get("allowNonWorkspaceAccess") is True and obj.get("enableTerminalSandbox") is False and obj.get("agentMode") == "accept-edits" and req_rules.issubset(allow))
    except (OSError, ValueError): return True


def _flock_fd(fd: int, unlock: bool) -> None:
    if sys.platform == "win32":
        import msvcrt  # noqa: PLC0415

        os.lseek(fd, 0, os.SEEK_SET); msvcrt.locking(fd, msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK, 1)
    else:
        import fcntl  # noqa: PLC0415

        fcntl.flock(fd, fcntl.LOCK_UN if unlock else (fcntl.LOCK_EX | fcntl.LOCK_NB))


def acquire_spawn_claim(state_path: str, stale_sec: float = 10.0, suffix: str = ".lock") -> Optional[str]:
    """Acquire non-blocking OS kernel file lock (`flock`/`msvcrt`); auto-releases on crash with zero stale races."""
    _ = stale_sec
    lock_path, fd = os.path.abspath(f"{state_path}{suffix}"), -1
    try:
        os.makedirs(os.path.dirname(lock_path), exist_ok=True)
        fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
        _flock_fd(fd, False)
        token = f"{os.getpid()}:{time.time_ns()}"
        with _HELD_LOCKS_GUARD: _HELD_LOCK_FDS[(lock_path, token)] = fd
        try: os.lseek(fd, 0, os.SEEK_SET); os.ftruncate(fd, 0); os.write(fd, f"{token}\n".encode("ascii"))
        except OSError: pass
        return token
    except OSError:
        if fd >= 0:
            try: os.close(fd)
            except OSError: pass
        return None


def release_spawn_claim(state_path: str, token: Optional[str] = None, suffix: str = ".lock") -> None:
    """Release OS kernel file lock strictly when owned by `token`."""
    if token is None: return
    lock_path = os.path.abspath(f"{state_path}{suffix}")
    with _HELD_LOCKS_GUARD: fd = _HELD_LOCK_FDS.pop((lock_path, token), None)
    if fd is None: return
    try: _flock_fd(fd, True)
    except OSError: pass
    finally:
        try: os.close(fd)
        except OSError: pass


def maybe_background_refresh_on_turn(cfg_path: Optional[str] = None) -> Optional[str]:
    """<1ms non-blocking PreInvocation trigger: spawns detached check-and-apply when interval elapsed."""
    if os.environ.get("OMO_SKIP_UPDATE_CHECK", "").strip() == "1":
        return None
    if bool(os.environ.get("PYTEST_CURRENT_TEST", "").strip()) and psu.CACHE_PATH == psu._DEFAULT_CACHE_PATH:
        return None
    try:
        pol = load_auto_update_policy(cfg_path)
        notice = psu.consume_apply_notice()
        if not pol["enabled"]:
            return notice
        now = int(time.time())
        cached = psu._read_json(psu.CACHE_PATH) or {}
        r_exp, b_exp = psu._repo_and_branch(branch=str(pol["channel"]))
        c_match = (str(cached.get("repo") or psu.DEFAULT_REPO).strip() == r_exp and str(cached.get("branch") or psu.DEFAULT_BRANCH).strip() == b_exp)
        c_ts = psu._safe_ts(cached.get("ts")) if c_match else 0
        if not c_ts or (now - c_ts) >= int(pol["check_interval_sec"]):
            psu.spawn_background_check_and_apply(fleet=bool(pol["fleet_sync"]), branch=str(pol["channel"]))
        return notice
    except (OSError, ValueError):
        return None


def offline_summary(cfg_path: Optional[str] = None) -> JsonMap:
    """Zero-network-I/O summary for `doctor.py`."""
    st = get_status(refresh=False, offline=True, cfg_path=cfg_path)
    pol = st["policy"] if isinstance(st.get("policy"), dict) else {}
    ap = st["last_apply"] if isinstance(st.get("last_apply"), dict) else {}
    return {"installed": st["installed"], "latest": st["latest"], "update_available": bool(st["update_available"]), "auto_update_enabled": bool(pol.get("enabled", True)), "check_interval_sec": int(pol.get("check_interval_sec") or DEFAULT_CHECK_INTERVAL_SEC), "fleet_sync": bool(pol.get("fleet_sync", False)), "channel": str(pol.get("channel") or psu.DEFAULT_BRANCH), "last_apply_status": (ap.get("status") if ap else None), "last_apply_error": (ap.get("error") if ap else None)}


def get_status(refresh: bool = False, offline: bool = False, cfg_path: Optional[str] = None) -> JsonMap:
    """Return full plugin update status, effective policy, and last apply outcome."""
    pol = load_auto_update_policy(cfg_path)
    rep = psu.check_plugin_update(force_refresh=refresh, offline=offline, branch=str(pol["channel"]))
    return {"ok": True, "installed": rep["installed"], "latest": rep["latest"], "update_available": rep["update_available"], "from_cache": rep["from_cache"], "checked_at": rep["checked_at"], "repo": rep["repo"], "branch": rep["branch"], "policy": pol, "last_apply": psu.read_apply_state(), "log_path": psu.LOG_PATH}


def _format_human(res: JsonMap) -> str:
    if not res.get("ok") and res.get("status") != "ok":
        return f"[agy-omo self-update] ERROR: {res.get('error') or 'failed'}\n"
    if "policy" in res and "installed" in res:
        pol = res["policy"] if isinstance(res.get("policy"), dict) else {}
        inst, lat = res.get("installed"), res.get("latest")
        cmp_v = psu._strict_cmp(inst, lat) if (isinstance(inst, str) and isinstance(lat, str)) else None
        st = "UPDATE AVAILABLE" if res.get("update_available") else ("up-to-date" if cmp_v is not None else ("invalid version" if lat else "latest unknown / unreachable"))
        ap = res.get("last_apply") if isinstance(res.get("last_apply"), dict) else {}
        ap_txt = f" | last_apply={ap.get('status')} ({ap.get('before')}->{ap.get('after')})" if ap else ""
        return f"[agy-omo self-update] installed={inst or '?'} | latest={lat or '?'} ({st})\n  auto_update={'on' if pol.get('enabled') else 'off'} | interval={pol.get('check_interval_sec')}s | fleet_sync={pol.get('fleet_sync')} | channel={pol.get('channel')}{ap_txt}\n"
    if "policy" in res:
        pol = res["policy"] if isinstance(res.get("policy"), dict) else {}
        return f"[agy-omo self-update] saved policy: enabled={pol.get('enabled')} interval={pol.get('check_interval_sec')}s fleet_sync={pol.get('fleet_sync')} channel={pol.get('channel')}\n"
    if "before" in res and "after" in res:
        return f"[agy-omo self-update] {res.get('status')}: {res.get('before')} -> {res.get('after')}\n"
    return json.dumps(res, ensure_ascii=False) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for `agy-omo self-update`."""
    hook_state.configure_stdio()
    p = argparse.ArgumentParser(prog="agy-omo self-update", description="Check, configure, and apply automatic agy-omo-plugins updates.")
    sub = p.add_subparsers(dest="cmd")
    p_st, p_ck, p_now = sub.add_parser("status"), sub.add_parser("check"), sub.add_parser("now")
    p_en, p_dis, p_cfg = sub.add_parser("enable"), sub.add_parser("disable"), sub.add_parser("config")
    for fl in ("--refresh", "--offline", "--json"): p_st.add_argument(fl, action="store_true")
    for fl in ("--fleet", "--no-fleet", "--force", "--json"): p_now.add_argument(fl, action="store_true")
    for sp in (p_ck, p_en, p_dis, p_cfg): sp.add_argument("--json", action="store_true")
    p_cfg.add_argument("--interval", type=int, default=None); p_cfg.add_argument("--fleet-sync", default=None); p_cfg.add_argument("--channel", default=None)
    args = p.parse_args(argv)
    cmd, as_json = args.cmd or "status", bool(getattr(args, "json", False))
    if cmd == "status": res = get_status(refresh=bool(getattr(args, "refresh", False)), offline=bool(getattr(args, "offline", False)))
    elif cmd == "check":
        res = get_status(refresh=True, offline=False)
        inst, lat = res.get("installed"), res.get("latest")
        if not lat: res.update({"ok": False, "error": "upstream version check failed (offline or unreachable)"})
        elif not isinstance(inst, str) or not isinstance(lat, str) or psu._strict_cmp(inst, lat) is None: res.update({"ok": False, "error": f"invalid or uncomparable version (installed={inst!r}, latest={lat!r})"})
    elif cmd in ("enable", "disable"): res = update_auto_update_policy(enabled=(cmd == "enable"))
    elif cmd == "config":
        fs_val = _parse_bool(args.fleet_sync) if args.fleet_sync is not None else None
        res = {"ok": False, "error": f"invalid --fleet-sync {args.fleet_sync!r}; use on|off"} if (args.fleet_sync is not None and fs_val is None) else update_auto_update_policy(check_interval_sec=args.interval, fleet_sync=fs_val, channel=args.channel)
    elif cmd == "now":
        pol = load_auto_update_policy()
        if args.fleet and args.no_fleet: res = {"ok": False, "error": "conflicting flags: cannot combine --fleet and --no-fleet"}
        else:
            rep = psu.check_plugin_update(force_refresh=True, branch=str(pol["channel"]))
            cmp_now = psu._strict_cmp(rep["installed"], rep["latest"]) if (rep["installed"] and rep["latest"]) else None
            if not args.force and not rep["latest"]: res = {"ok": False, "status": "unavailable", "installed": rep["installed"], "latest": None, "error": "upstream version check failed (offline or unreachable); pass --force to sync anyway"}
            elif not args.force and cmp_now is None: res = {"ok": False, "status": "invalid_version", "installed": rep["installed"], "latest": rep["latest"], "error": f"invalid or uncomparable version (installed={rep['installed']!r}, latest={rep['latest']!r}); pass --force to sync anyway"}
            elif not args.force and not rep["update_available"]: res = {"ok": True, "status": "up_to_date", "before": rep["installed"], "after": rep["installed"], "latest": rep["latest"]}
            else:
                eff_target = rep["latest"] if (isinstance(rep["latest"], str) and psu._strict_cmp(rep["latest"], rep["latest"]) == 0) else None
                ap = psu.run_self_update(fleet=(False if args.no_fleet else (True if args.fleet else bool(pol["fleet_sync"]))), target=eff_target, branch=str(pol["channel"]))
                res = {"ok": ap.get("status") == "ok", **dict(ap)}
    else: res = {"ok": False, "error": f"unknown subcommand: {cmd}"}
    print(json.dumps(res, indent=2, ensure_ascii=False)) if as_json else sys.stdout.write(_format_human(res))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
