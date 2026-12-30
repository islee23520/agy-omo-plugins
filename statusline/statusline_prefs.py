#!/usr/bin/env python3
"""Preferences store, display-width packer, and quota bar renderer for statusline."""
from __future__ import annotations

import hashlib, json, math, os, re, sys, time, unicodedata  # noqa: E401
from typing import Dict, List, Mapping, Optional, Tuple, Union

import statusline_anim  # noqa: E402

ESC = "\u001b["
RESET, DIM, GREEN, YELLOW, RED, CYAN, MAGENTA = ESC + "0m", ESC + "2m", ESC + "32m", ESC + "33m", ESC + "31m", ESC + "36m", ESC + "35m"
ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
PIPE_SEP, DOT_SEP = f" {DIM}│{RESET} ", f" {DIM}·{RESET} "

ULW_FRAMES = statusline_anim.ULW_FRAMES
MODE_BADGES = statusline_anim.MODE_BADGES
format_mode_chips = statusline_anim.format_mode_chips

VALID_MODES: Tuple[str, ...] = ("bars", "compact", "detail", "off")
CYCLE_MODES: Tuple[str, ...] = ("bars", "detail", "compact", "off")
VALID_WINDOWS: Tuple[str, ...] = ("weekly", "all", "5h")
CYCLE_WINDOWS: Tuple[str, ...] = ("weekly", "all", "5h")
VALID_PIPELINE_STYLES: Tuple[str, ...] = ("flow", "graph", "compact", "tree", "off")
CYCLE_PIPELINE_STYLES: Tuple[str, ...] = ("flow", "graph", "compact", "tree", "off")
VALID_ANIM_STYLES: Tuple[str, ...] = ("smooth", "minimal", "off")
CYCLE_ANIM_STYLES: Tuple[str, ...] = ("smooth", "minimal", "off")
BOOL_PREF_KEYS: Tuple[str, ...] = (
    "show_gemini", "show_3p", "show_codex", "show_claude", "show_other_agents", "show_agents",
    "show_copilot", "show_gemini_cli", "show_cursor", "show_opencode", "show_amp",
    "show_cost", "show_reset", "show_ctx", "show_tok", "show_omo", "show_mem", "show_account",
    "show_state", "show_vcs", "show_meta", "show_topology", "show_subagents", "dedupe_native", "show_gui",
)
TOGGLE_KEYS: Tuple[str, ...] = (
    "quota", "window", "gemini", "3p", "codex", "claude", "other", "agents",
    "copilot", "gcli", "cursor", "opencode", "amp", "cost", "reset", "omo", "mem", "account", "ctx", "tok",
    "state", "vcs", "meta", "topology", "subagents", "dedupe", "gui", "pipeline", "anim",
)
PREF_ALIASES: Dict[str, str] = {
    "other": "show_other_agents", "other_agents": "show_other_agents", "other-agents": "show_other_agents",
    "gcli": "show_gemini_cli", "gemini-cli": "show_gemini_cli", "cursor-agent": "show_cursor",
    "acct": "show_account", "email": "show_account", "user": "show_account",
    "graph": "pipeline_style", "topo": "show_topology",
    "sub": "show_subagents", "subs": "show_subagents",
    "telemetry": "show_meta", "details": "show_meta",
    "dedupe": "dedupe_native", "native_dedupe": "dedupe_native", "native-dedupe": "dedupe_native",
}

PrefVal = Union[str, bool, int]
PrefsMap = Dict[str, PrefVal]
Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
JsonMap = Dict[str, JsonVal]

DEFAULTS: PrefsMap = {
    "quota_mode": "bars", "quota_window": "weekly", "bar_width": 0,
    "pipeline_style": "flow", "anim_style": "smooth",
    "show_gemini": True, "show_3p": True, "show_codex": True, "show_claude": True,
    "show_other_agents": True, "show_agents": True,
    "show_copilot": True, "show_gemini_cli": True, "show_cursor": True, "show_opencode": True, "show_amp": True,
    "show_cost": True, "show_reset": True, "show_ctx": False, "show_tok": False, "show_omo": True, "show_mem": True, "show_account": True,
    "show_state": True, "show_vcs": False, "show_meta": False, "show_topology": True, "show_subagents": False, "dedupe_native": True, "show_gui": True,
}


def resolve_bool_field(key: str) -> str:
    """Resolve a short toggle/setting name or alias to its canonical `show_*` key."""
    k = key.strip().lower()
    if k in PREF_ALIASES:
        return PREF_ALIASES[k]
    return k if k in BOOL_PREF_KEYS else (f"show_{k}" if f"show_{k}" in BOOL_PREF_KEYS else "")


def no_color() -> bool:
    """Return True when ANSI colors should be omitted."""
    return bool(os.environ.get("NO_COLOR", "").strip()) or os.environ.get("TERM", "") == "dumb"


def strip_ansi(text: str) -> str:
    """Remove ANSI SGR escape sequences from text."""
    return ANSI_RE.sub("", text)


def _char_width(ch: str) -> int:
    if ch < "\x7f":
        return 0 if ch < " " else 1
    if unicodedata.combining(ch) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def vis_width(text: str) -> int:
    """Measure terminal display columns, treating wide CJK chars as 2 columns."""
    return sum(_char_width(ch) for ch in strip_ansi(text))


def vis_trunc(text: str, max_cols: int) -> str:
    """Truncate ANSI-styled text to `max_cols` display columns without breaking escapes."""
    limit = max(1, int(max_cols))
    if vis_width(text) <= limit:
        return text
    out: List[str] = []
    vis, i, n = 0, 0, len(text)
    while i < n:
        m = ANSI_RE.match(text, i) if text[i] == "\x1b" else None
        if m:
            out.append(m.group(0))
            i = m.end()
            continue
        cw = _char_width(text[i])
        if vis + cw > limit - 1:
            break
        out.append(text[i])
        vis += cw
        i += 1
    out.append("…" + (RESET if "\x1b[" in "".join(out) else ""))
    return "".join(out)


def bar_width_for(mode: str, avail: int, override: int = 0) -> int:
    """Choose visual quota bar width dynamically for the active mode and terminal width."""
    if mode in ("bars", "detail") and override > 0:
        return max(1, min(12, int(override)))
    if mode == "bars":
        return 5 if avail >= 92 else (4 if avail >= 74 else (3 if avail >= 52 else 0))
    if mode == "detail":
        return 8 if avail >= 92 else (6 if avail >= 68 else (4 if avail >= 48 else 3))
    return 0


def render_bar(rem_pct: int, width: int = 5) -> str:
    """Render a compact remaining-quota bar (`████░`) colored by remaining percentage."""
    if width <= 0:
        return ""
    clamped = max(0, min(100, int(rem_pct)))
    filled = max(0, min(width, int(clamped * width / 100.0 + 0.5)))
    f_str, e_str = "█" * filled, "░" * (width - filled)
    if no_color():
        return f_str + e_str
    col = RED if clamped < 20 else (YELLOW if clamped < 50 else GREEN)
    return (f"{col}{f_str}{RESET}" if f_str else "") + (f"{DIM}{e_str}{RESET}" if e_str else "")


def pack_sections(sections: List[Tuple[List[str], str]], avail: int) -> List[str]:
    """Pack section chip groups onto lines within `avail` columns, wrapping cleanly at separators."""
    limit = max(20, int(avail))
    lines: List[str] = []
    cur = ""
    prev_sec: Optional[int] = None
    for sec_idx, (items, inner_sep) in enumerate(sections):
        for item in items:
            if not item:
                continue
            if not cur:
                cur = vis_trunc(item, limit)
                prev_sec = sec_idx
                continue
            sep = inner_sep if prev_sec == sec_idx else PIPE_SEP
            cand = cur + sep + item
            if vis_width(cand) <= limit:
                cur = cand
                prev_sec = sec_idx
            else:
                lines.append(cur)
                cur = vis_trunc(item, limit)
                prev_sec = sec_idx
    if cur:
        lines.append(cur)
    return lines


def prefs_path() -> str:
    """Return path to `statusline-prefs.json`."""
    override = os.environ.get("OMO_STATUSLINE_PREFS_PATH", "").strip()
    return override or os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "statusline-prefs.json")


def snapshot_path() -> str:
    """Return path to `statusline-last.json` used for live preview."""
    override = os.environ.get("OMO_STATUSLINE_SNAPSHOT_PATH", "").strip()
    return override or os.path.join(os.path.dirname(prefs_path()), "statusline-last.json")


def focus_path() -> str:
    """Return path to `statusline-focus.json` used for live pinned DAG/lane focus."""
    override = os.environ.get("OMO_STATUSLINE_FOCUS_PATH", "").strip()
    return override or os.path.join(os.path.dirname(prefs_path()), "statusline-focus.json")


def _atomic_write_json(path: str, payload: Mapping[str, JsonVal], retries: int = 6) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}-{os.urandom(8).hex()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    replaced = False
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dict(payload), f, indent=2, ensure_ascii=False)
            f.write("\n")
        statusline_anim.atomic_replace(tmp, path, retries=retries)
        replaced = True
    finally:
        if not replaced and os.path.exists(tmp):
            try: os.remove(tmp)
            except OSError as rm_exc: _ = rm_exc


def _normalize_prefs(raw: Optional[Mapping[str, JsonVal]]) -> PrefsMap:
    out: PrefsMap = dict(DEFAULTS)
    if not isinstance(raw, Mapping): return out
    for k, valid in (("quota_mode", VALID_MODES), ("quota_window", VALID_WINDOWS), ("pipeline_style", VALID_PIPELINE_STYLES), ("anim_style", VALID_ANIM_STYLES)):
        v = str(raw.get(k) or "").strip().lower()
        if v in valid: out[k] = v
    bw = raw.get("bar_width")
    if isinstance(bw, int) and not isinstance(bw, bool): out["bar_width"] = max(0, min(12, bw))
    elif isinstance(bw, str) and bw.strip().lower() == "auto": out["bar_width"] = 0
    for k in BOOL_PREF_KEYS:
        if isinstance(val := raw.get(k), bool): out[k] = val
    return out


def load_prefs() -> PrefsMap:
    """Load statusline display preferences, falling back cleanly to `DEFAULTS`."""
    if not os.path.isfile(path := prefs_path()): return dict(DEFAULTS)
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f: obj = json.load(f)
        return _normalize_prefs(obj if isinstance(obj, dict) else None)
    except (OSError, ValueError, TypeError): return dict(DEFAULTS)


def save_prefs(prefs: Mapping[str, JsonVal]) -> PrefsMap:
    """Validate and atomically persist statusline display preferences."""
    clean = _normalize_prefs(prefs); _atomic_write_json(prefs_path(), clean); return clean


_SUMMARY_ROLES = frozenset({"skill_catalog", "knowledge_base", "external_memory", "design_audit", "secrets_vault", "image_gen"})
_HEX_RE, _SAFE_MODE_RE = re.compile(r"^[0-9a-fA-F]{0,40}\Z"), re.compile(r"^[A-Za-z0-9_-]{0,48}\Z")


def _safe_nonneg_int(val: object) -> int: return val if isinstance(val, int) and not isinstance(val, bool) and val >= 0 else 0  # noqa: OBJECT_OK


def _ts_fresh(raw_ts: object, now: float) -> bool:  # noqa: OBJECT_OK
    if not isinstance(raw_ts, (int, float)) or isinstance(raw_ts, bool): return False
    try: return math.isfinite(t := float(raw_ts)) and 0.0 <= (now - t) <= 1800.0
    except OverflowError: return False


def _kw_list_from(doc: Mapping[str, object], limit: int = 5) -> List[str]:  # noqa: OBJECT_OK
    raw = doc["items"] if isinstance(doc.get("items"), list) else (doc["keywords"] if isinstance(doc.get("keywords"), list) else (doc["keywords"].split(",") if isinstance(doc.get("keywords"), str) else []))
    return [x.strip().upper() for x in raw if isinstance(x, str) and x.strip() and _SAFE_MODE_RE.match(x.strip())][:limit]


def _clean_gl(raw: object) -> str: return raw.strip().lower() if (isinstance(raw, str) and raw.strip().lower() in ("running", "stopped", "none")) else "none"  # noqa: OBJECT_OK
def _clean_cm(raw: object) -> str: return raw.strip() if (isinstance(raw, str) and _SAFE_MODE_RE.match(raw.strip())) else ""  # noqa: OBJECT_OK


def _load_omo_summary(cid: str) -> Optional[JsonMap]:
    cdir, now = os.path.join(statusline_anim.surface_base(), hashlib.sha256(cid.encode("utf-8", errors="replace")).hexdigest()[:24]), time.time()
    cap_p, ak_p, ak_doc, ak_mt = os.path.join(cdir, "capabilities_memory.json"), os.path.join(cdir, "active_keyword.json"), None, 0.0
    if os.path.isfile(ak_p):
        try:
            with open(ak_p, "r", encoding="utf-8") as f: d = json.load(f)
            if isinstance(d, dict) and _ts_fresh(d.get("ts"), now) and ("convId" not in d or (isinstance(d.get("convId"), str) and d["convId"] == cid)): ak_doc, ak_mt = d, os.path.getmtime(ak_p)
        except (OSError, ValueError, TypeError, OverflowError, UnicodeDecodeError): ak_doc = None
    if os.path.isfile(cap_p):
        try:
            with open(cap_p, "r", encoding="utf-8") as f: doc = json.load(f)
            if isinstance(doc, dict) and doc.get("schemaVersion") == 1 and not isinstance(doc.get("schemaVersion"), bool) and doc.get("conv_id") == cid:
                modes, mem, caps = (doc.get("modes") if isinstance(doc.get("modes"), dict) else {}), (doc.get("memfs") if isinstance(doc.get("memfs"), dict) else {}), (doc.get("capabilities") if isinstance(doc.get("capabilities"), dict) else {})
                by_role, kib = (caps.get("by_role") if isinstance(caps.get("by_role"), dict) else {}), (mem.get("kibitz") if isinstance(mem.get("kibitz"), dict) else {})
                src = ak_doc if (ak_doc is not None and ak_mt > os.path.getmtime(cap_p)) else modes
                hsha = mem.get("head_sha") if (isinstance(mem.get("head_sha"), str) and _HEX_RE.match(mem.get("head_sha"))) else ""
                return {"seq": _safe_nonneg_int(doc.get("seq")), "keywords": _kw_list_from(src, 5), "armed": bool(src.get("armed")) if isinstance(src.get("armed"), bool) else False, "goal_loop": _clean_gl(src.get("goal_loop")), "compound_mode": _clean_cm(src.get("compound_mode")), "memfs_head": hsha[:12], "memfs_tokens_est": _safe_nonneg_int(mem.get("system_tokens_est")), "kibitz_count": _safe_nonneg_int(kib.get("surfaced_count")), "active_cap_roles": sorted(r for r, e in by_role.items() if r in _SUMMARY_ROLES and isinstance(e, dict) and e.get("connected") is True)}
        except (OSError, ValueError, TypeError, OverflowError, UnicodeDecodeError): pass
    if ak_doc is not None:
        return {"seq": 0, "keywords": _kw_list_from(ak_doc, 5), "armed": bool(ak_doc.get("armed")) if isinstance(ak_doc.get("armed"), bool) else False, "goal_loop": _clean_gl(ak_doc.get("goal_loop")), "compound_mode": _clean_cm(ak_doc.get("compound_mode")), "memfs_head": "", "memfs_tokens_est": 0, "kibitz_count": 0, "active_cap_roles": []}
    return None


def maybe_save_snapshot(data: Mapping[str, JsonVal]) -> None:
    """Persist a throttled non-secret telemetry & quota snapshot for live previews."""
    if os.environ.get("PYTEST_CURRENT_TEST", "").strip() and not os.environ.get("OMO_STATUSLINE_SNAPSHOT_PATH", "").strip():
        return
    q = data.get("quota")
    has_q = isinstance(q, dict) and bool(q)
    has_ctx = bool((isinstance(data.get("conversation_id"), str) and data.get("conversation_id")) or isinstance(data.get("agent_state"), str))
    if not (has_q or has_ctx):
        return
    sp, now, min_iv = snapshot_path(), time.time(), (30.0 if os.name == "nt" else 15.0)
    try:
        if os.path.isfile(sp) and (now - os.path.getmtime(sp)) < min_iv:
            return
        cw = data.get("context_window")
        snap: JsonMap = {"ts": now}
        if has_q:
            snap["quota"] = q
        if isinstance(cw, dict):
            snap["context_window"] = {k: cw[k] for k in ("used_percentage", "context_window_size", "total_input_tokens", "total_output_tokens") if k in cw}
        for fk in ("agent_state", "cycle_mode", "vcs", "sandbox", "artifact_count", "task_count", "pending_input_count", "tool_confirmation_pending", "exceeds_200k_tokens", "cwd", "conversation_id", "model", "terminal_width"):
            if fk in data and data[fk] is not None:
                snap[fk] = data[fk]
        if isinstance(data.get("subagents"), list):
            snap["subagents"] = [{k: s[k] for k in ("name", "role", "status", "model") if k in s} for s in data["subagents"][:16] if isinstance(s, dict)]
        cid = str(data.get("conversation_id") or "").strip()
        if cid:
            if (omo_sum := _load_omo_summary(cid)): snap["omo_summary"] = omo_sum
        _atomic_write_json(sp, snap, retries=1)
    except OSError:
        return


def apply_action(action: str, value: str = "") -> Tuple[bool, PrefsMap, str]:
    """Apply a `mode`, `window`, `toggle`, `set`, `reset`, or `show` control action to saved prefs."""
    d = os.path.dirname(os.path.abspath(__file__))
    if d not in sys.path:
        sys.path.insert(0, d)
    import statusline_ctl  # noqa: PLC0415

    return statusline_ctl.apply_action(action, value)
