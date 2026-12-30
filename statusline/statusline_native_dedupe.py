#!/usr/bin/env python3
"""Native Antigravity CLI settings reader, statusline deduplicator, fleet sync, and GUI bridge chip."""
from __future__ import annotations

import json, os, sys, time  # noqa: E401
from typing import Dict, Final, FrozenSet, List, Mapping, Optional, Sequence, Tuple, TypedDict, Union

_THIS_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import statusline_prefs  # noqa: E402
from statusline_prefs import CYAN, DIM, GREEN, RESET, YELLOW  # noqa: E402

VALID_NATIVE_INDICATORS: Final[Tuple[str, ...]] = ("context", "quota", "reset")
RECOMMENDED_NATIVE_INDICATORS: Final[Tuple[str, ...]] = ("context", "quota", "reset")
_THREE_P_TOKENS: Final[Tuple[str, ...]] = ("claude", "opus", "sonnet", "haiku", "anthropic", "3p", "third_party", "third-party")
_GEMINI_PREFIXES: Final[Tuple[str, ...]] = ("gemini", "g7d", "g5h", "antigravity", "google")
_CODEX_TOKENS: Final[Tuple[str, ...]] = ("codex", "openai", "gpt")
_SETTINGS_CACHE: Dict[str, Tuple[float, int, "NativeStatusConfig"]] = {}

Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
PrefVal = Union[str, bool, int]


class NativeStatusConfig(TypedDict):
    settings_exists: bool
    stack_with_default: bool
    usage_indicators: FrozenSet[str]
    hide_active_items: bool
    native_terminal_title: bool


class DedupePlan(TypedDict):
    enabled: bool
    settings_exists: bool
    stack_with_default: bool
    native_indicators: List[str]
    active_family: str
    suppress_ctx: bool
    suppress_gemini_quota: bool
    suppress_3p_quota: bool
    suppress_agy_active_reset: bool
    suppress_native_meta: bool
    suppress_native_tasks: bool
    suppressed: List[str]


def settings_path(override: Optional[str] = None) -> str:
    """Resolve Antigravity CLI `settings.json` hermetically alongside `statusline-prefs.json`."""
    raw = (override or "").strip() or os.environ.get("OMO_AGY_SETTINGS_PATH", "").strip()
    return os.path.expanduser(raw) if raw else os.path.join(os.path.dirname(os.path.abspath(statusline_prefs.prefs_path())), "settings.json")


def _ensure_plugin_scripts_path() -> None:
    for sdir in (os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "omo-native", "scripts"), os.path.join(os.path.dirname(_THIS_DIR), "plugins", "omo-native", "scripts")):
        if os.path.isfile(os.path.join(sdir, "hc_fleet_transport.py")) and sdir not in sys.path:
            sys.path.insert(0, sdir)


def _read_json_dict(path: str, enc: str = "utf-8-sig", errors: str = "strict") -> Optional[Dict[str, JsonVal]]:
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding=enc, errors=errors) as f:
        raw = json.loads(f.read() or "{}")
    return raw if isinstance(raw, dict) else None


def read_native_status_config(path: Optional[str] = None) -> NativeStatusConfig:
    """Read Antigravity CLI `settings.json` status flags with `(mtime, size)` caching."""
    target = settings_path(path)
    empty: NativeStatusConfig = {"settings_exists": False, "stack_with_default": False, "usage_indicators": frozenset(), "hide_active_items": False, "native_terminal_title": False}
    try:
        st = os.stat(target)
    except OSError:
        _SETTINGS_CACHE.pop(target, None)
        return empty
    cached = _SETTINGS_CACHE.get(target)
    if cached is not None and cached[0] == st.st_mtime and cached[1] == st.st_size:
        return cached[2]
    try:
        raw = _read_json_dict(target)
    except (OSError, ValueError, TypeError):
        return empty
    if raw is None:
        return empty
    sl, raw_ind, tt = raw.get("statusLine"), raw.get("usageIndicators"), raw.get("terminalTitle")
    inds = frozenset(str(x).strip().lower() for x in (raw_ind if isinstance(raw_ind, list) else ()) if isinstance(x, str) and str(x).strip().lower() in VALID_NATIVE_INDICATORS)
    cfg: NativeStatusConfig = {"settings_exists": True, "stack_with_default": bool(sl.get("stack_with_default")) if isinstance(sl, dict) else False, "usage_indicators": inds, "hide_active_items": bool(raw.get("hideActiveItems", False)), "native_terminal_title": bool(tt) and (not isinstance(tt, str) or tt.strip().lower() != "off")}
    _SETTINGS_CACHE[target] = (st.st_mtime, st.st_size, cfg)
    return cfg


def _classify_explicit_bucket(raw: JsonVal) -> Optional[str]:
    qb = raw.strip().lower() if isinstance(raw, str) else ""
    if not qb: return None
    if qb.startswith("3p") or any(t in qb for t in ("claude", "anthropic", "third_party", "third-party")): return "3p"
    if qb.startswith(_GEMINI_PREFIXES) or "gemini" in qb or "antigravity" in qb: return "gemini"
    return "codex" if any(t in qb for t in _CODEX_TOKENS) else None


def _classify_model_text(raw: JsonVal) -> Optional[str]:
    txt = raw.strip().lower() if isinstance(raw, str) else ""
    if not txt: return None
    if any(t in txt for t in ("gemini", "orchestrator", "antigravity")): return "gemini"
    return "3p" if any(t in txt for t in _THREE_P_TOKENS) else ("codex" if any(t in txt for t in _CODEX_TOKENS) else None)


def resolve_model_quota_bucket(model: Union[JsonVal, Mapping[str, JsonVal]]) -> str:
    """Resolve canonical quota bucket (`'gemini'`, `'3p'`, or `'codex'`) via `quota_bucket` -> `id` -> `display_name`."""
    if isinstance(model, Mapping):
        return _classify_explicit_bucket(model.get("quota_bucket")) or _classify_model_text(model.get("id")) or _classify_model_text(model.get("display_name")) or "gemini"
    return _classify_model_text(model) or "gemini"


def active_model_family(data: Mapping[str, JsonVal]) -> str:
    """Classify the active Antigravity session model as `'gemini'`, `'3p'`, or `'codex'`."""
    return resolve_model_quota_bucket(data.get("model"))


def compute_dedupe_plan(data: Mapping[str, JsonVal], prefs: Mapping[str, PrefVal], native_cfg: Optional[NativeStatusConfig] = None) -> DedupePlan:
    """Compute which custom statusline segments duplicate live native Antigravity UI readouts."""
    cfg = read_native_status_config() if native_cfg is None else native_cfg
    enabled, family = bool(prefs.get("dedupe_native", True)), active_model_family(data)
    ordered_inds = [k for k in VALID_NATIVE_INDICATORS if k in cfg["usage_indicators"]]
    if not enabled or not cfg["settings_exists"]:
        return {"enabled": enabled, "settings_exists": cfg["settings_exists"], "stack_with_default": cfg["stack_with_default"], "native_indicators": ordered_inds, "active_family": family, "suppress_ctx": False, "suppress_gemini_quota": False, "suppress_3p_quota": False, "suppress_agy_active_reset": False, "suppress_native_meta": False, "suppress_native_tasks": False, "suppressed": []}
    stack, inds = cfg["stack_with_default"], cfg["usage_indicators"]
    sup_ctx, sup_rst, sup_meta, sup_tasks = ("context" in inds), (stack and "reset" in inds and family in ("gemini", "3p")), stack, (not cfg["hide_active_items"])
    sup_gem, sup_3p = stack and ("quota" in inds) and family == "gemini", stack and ("quota" in inds) and family == "3p"
    reasons = [lbl for cond, lbl in ((sup_ctx, "ctx(native:context)"), (sup_gem, "gemini-quota(native:quota)"), (sup_3p, "3p-quota(native:quota)"), (sup_rst, f"{family}-reset(native:reset)"), (sup_meta, "mode/sandbox/vim(native:stack)"), (sup_tasks, "bg/subagents(native:ActiveTasks)")) if cond]
    return {"enabled": True, "settings_exists": True, "stack_with_default": stack, "native_indicators": ordered_inds, "active_family": family, "suppress_ctx": sup_ctx, "suppress_gemini_quota": sup_gem, "suppress_3p_quota": sup_3p, "suppress_agy_active_reset": sup_rst, "suppress_native_meta": sup_meta, "suppress_native_tasks": sup_tasks, "suppressed": reasons}


def apply_native_indicators(indicators: Sequence[str], stack_with_default: Optional[bool] = None, path: Optional[str] = None) -> Tuple[bool, List[str], str]:
    """Persist native `usageIndicators` (and optional `statusLine.stack_with_default`) to `settings.json`."""
    cleaned: List[str] = []
    for raw in indicators:
        tok = str(raw).strip().lower()
        if tok and tok not in VALID_NATIVE_INDICATORS:
            return False, [], f"invalid native indicator {raw!r}; expected {', '.join(VALID_NATIVE_INDICATORS)}"
        if tok and tok not in cleaned:
            cleaned.append(tok)
    target, obj = settings_path(path), {}
    if os.path.isfile(target):
        try:
            obj = _read_json_dict(target) or {}
        except (OSError, ValueError):
            return False, [], f"failed to read {target}"
    obj["usageIndicators"] = cleaned
    need_stack = stack_with_default if stack_with_default is not None else any(k in cleaned for k in ("quota", "reset"))
    has_sl = isinstance(obj.get("statusLine"), dict)
    if has_sl and (need_stack or stack_with_default is False):
        obj["statusLine"] = {**obj["statusLine"], "stack_with_default": bool(need_stack)}
    statusline_prefs._atomic_write_json(target, obj)
    _SETTINGS_CACHE.pop(target, None)
    st_lbl = ("on" if bool(obj["statusLine"].get("stack_with_default")) else "off") if has_sl else "unchanged(no statusLine)"
    return True, cleaned, f"usageIndicators=[{','.join(cleaned)}], stack_with_default={st_lbl}"


def handle_ctl_action(act: str, val: str, prefs: Mapping[str, PrefVal]) -> Tuple[bool, Dict[str, PrefVal], str]:
    """Handle `dedupe` (`on|off|apply|status`) and `native` (`on|off|<csv>|status`) actions."""
    updated: Dict[str, PrefVal] = dict(prefs)
    if act == "dedupe":
        if val in ("", "status"):
            plan = compute_dedupe_plan({}, updated)
            return True, updated, f"dedupe_native={'on' if plan['enabled'] else 'off'} indicators=[{','.join(plan['native_indicators'])}] stack={'on' if plan['stack_with_default'] else 'off'} suppressed=({', '.join(plan['suppressed']) or 'none'})"
        if val == "apply":
            ok, _, ind_msg = apply_native_indicators(RECOMMENDED_NATIVE_INDICATORS, stack_with_default=True)
            if not ok:
                return False, updated, ind_msg
            updated["dedupe_native"] = True
            return True, statusline_prefs.save_prefs(updated), f"dedupe applied ({ind_msg}, dedupe_native=on)"
        if val in ("on", "true", "1", "yes", "off", "false", "0", "no"):
            updated["dedupe_native"] = val in ("on", "true", "1", "yes")
            saved = statusline_prefs.save_prefs(updated)
            return True, saved, f"dedupe_native={'on' if saved['dedupe_native'] else 'off'}"
        return False, updated, f"invalid dedupe action {val!r}; expected on|off|apply|status"
    if act == "native":
        if val in ("", "status"):
            cfg = read_native_status_config()
            return True, updated, f"native usageIndicators=[{','.join(k for k in VALID_NATIVE_INDICATORS if k in cfg['usage_indicators'])}] stack_with_default={'on' if cfg['stack_with_default'] else 'off'}"
        if val in ("on", "all", "default"):
            ok, _, msg = apply_native_indicators(RECOMMENDED_NATIVE_INDICATORS, stack_with_default=True)
            return ok, updated, msg
        if val in ("off", "none", "clear"):
            ok, _, msg = apply_native_indicators([], stack_with_default=False)
            return ok, updated, msg
        ok, _, msg = apply_native_indicators([p.strip() for p in val.replace(" ", ",").split(",") if p.strip()])
        return ok, updated, msg
    return False, updated, f"unknown native action {act!r}"


def sync_native_status_settings_remote(name: str, local_settings_path: Optional[str] = None) -> bool:
    """Merge local `usageIndicators` and `statusLine.stack_with_default` into remote `settings.json`, aborting on read error."""
    _ensure_plugin_scripts_path()
    import full_permissions as fp, hc_fleet_transport  # noqa: E401, PLC0415

    src = os.path.expanduser(local_settings_path) if local_settings_path else settings_path()
    try:
        local = _read_json_dict(src)
    except (OSError, ValueError):
        local = None
    if local is None:
        return False
    raw_ind, loc_sl = local.get("usageIndicators"), local.get("statusLine")
    inds = [str(x).strip().lower() for x in raw_ind if isinstance(x, str) and str(x).strip().lower() in VALID_NATIVE_INDICATORS] if isinstance(raw_ind, list) else None
    stack_val = bool(loc_sl["stack_with_default"]) if (isinstance(loc_sl, dict) and "stack_with_default" in loc_sl) else None
    if inds is None and stack_val is None:
        return True
    rel = ".gemini/antigravity-cli/settings.json"
    st, prev = hc_fleet_transport.remote_read_checked(name, rel)
    if st == "error" or (st != "missing" and prev is None):
        return False
    try:
        loaded: JsonVal = {} if st == "missing" else (json.loads(prev.decode("utf-8-sig").strip()) if prev and prev.decode("utf-8-sig").strip() else None)
    except (UnicodeDecodeError, ValueError):
        return False
    if not isinstance(loaded, dict):
        return False
    updated = {**loaded, **({"usageIndicators": inds} if inds is not None else {})}
    if stack_val is not None:
        updated["statusLine"] = {**updated["statusLine"], "stack_with_default": stack_val} if isinstance(updated.get("statusLine"), dict) else {**fp.statusline_config_for_os(hc_fleet_transport.detect_os(name)), "stack_with_default": stack_val}
    payload = (json.dumps(updated, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if prev != payload:
        hc_fleet_transport.remote_write(name, rel, payload)
    return True


def sync_statusline_to_fleet(include_native_settings: bool = False) -> List[Dict[str, Union[str, bool]]]:
    """Sync `statusline-prefs.json` (and optional native `usageIndicators`/`stack_with_default`) across connected `hc` hosts."""
    _ensure_plugin_scripts_path()
    try:
        import subprocess  # noqa: PLC0415
        import hc_fleet_config, hc_fleet_transport  # noqa: E401, PLC0415

        machines = hc_fleet_transport.list_machines()
    except (ImportError, OSError, ValueError):
        return []
    nat_src = settings_path()
    sync_native, out = bool(include_native_settings and os.path.isfile(nat_src)), []
    for m in machines:
        name = str(m.get("name") or "")
        if not name or m.get("state") != "connected":
            continue
        try:
            prefs_ok = bool(hc_fleet_config.sync_statusline_prefs_remote(name, local_path=statusline_prefs.prefs_path()))
            nat_ok = bool(sync_native_status_settings_remote(name, local_settings_path=nat_src)) if sync_native else True
            out.append({"machine": name, "synced": bool(prefs_ok and nat_ok), **({"native_settings_synced": nat_ok} if sync_native else {})})
        except (OSError, ValueError, subprocess.SubprocessError, hc_fleet_transport.FleetDeployError):
            out.append({"machine": name, "synced": False})
    return out


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes  # noqa: PLC0415

        k32, h = ctypes.windll.kernel32, ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        code = ctypes.c_ulong(0)
        ok = k32.GetExitCodeProcess(h, ctypes.byref(code))
        k32.CloseHandle(h)
        return bool(ok and code.value == 259)
    try:
        os.kill(pid, 0)
        return True
    except PermissionError:
        return True
    except OSError:
        return False


def format_gui_bridge_chip(show_gui: bool = True) -> Optional[str]:
    """Render a compact non-blocking chip (`⇄ gui` / `◈ hub:<port>`) when a CLI-GUI bridge is active."""
    if not show_gui:
        return None
    base_cache = os.path.join(os.path.dirname(os.path.abspath(statusline_prefs.prefs_path())), "cache")
    bpath = os.environ.get("OMO_GUI_BRIDGE_STATE_PATH", "").strip() or os.path.join(base_cache, "gui-bridge-state.json")
    hpath = os.environ.get("OMO_GUI_HUB_STATE_PATH", "").strip() or os.path.join(base_cache, "agy-hub-state.json")
    rc_live, rc_skew, hub_port = False, False, 0
    try:
        bdoc = _read_json_dict(bpath, enc="utf-8", errors="ignore")
        b_ts = float(bdoc.get("ts") or 0.0) if bdoc else 0.0
        age = time.time() - b_ts
        fresh = b_ts > 0.0 and -300.0 <= age < 86400.0
        rc_live = bool(bdoc and fresh and bdoc.get("remoteControlRunning") and str(bdoc.get("sharedServer") or "off").lower() != "off")
        rc_skew = bool(bdoc and fresh and bdoc.get("serverSkew") is True)
    except (OSError, ValueError, TypeError):
        rc_live, rc_skew = False, False
    try:
        hdoc = _read_json_dict(hpath, enc="utf-8", errors="ignore")
        pid, port = (int(hdoc.get("pid") or 0), int(hdoc.get("port") or 0)) if hdoc else (0, 0)
        hub_port = port if (pid > 0 and port > 0 and _pid_alive(pid)) else 0
    except (OSError, ValueError, TypeError):
        hub_port = 0
    skew_tag = f" {YELLOW}⚠skew{RESET}" if rc_skew else ""
    if rc_live and hub_port: return f"{GREEN}⇄ gui{RESET}{DIM}+{RESET}{CYAN}hub:{hub_port}{RESET}{skew_tag}"
    if rc_live: return f"{GREEN}⇄ gui{RESET}{skew_tag}"
    return f"{CYAN}◈ hub:{hub_port}{RESET}{skew_tag}" if hub_port else (f"{YELLOW}⚠ gui-skew{RESET}" if rc_skew else None)
