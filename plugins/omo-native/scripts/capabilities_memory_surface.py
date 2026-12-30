#!/usr/bin/env python3
"""Role-classified runtime capability & local memfs telemetry mirror (`capabilities_memory.json`)."""
from __future__ import annotations

import datetime, hashlib, json, math, os, re, tempfile, time  # noqa: E401
from typing import Final, List, Mapping, Optional, Tuple

import dag_orchestration as orch
import orchestration_focus as ofoc
from dag_orchestration import JsonMap, utc_now

SCHEMA_VERSION: Final[int] = 1
MAX_RECENT_EVENTS: Final[int] = 12
MAX_LOADED_SKILLS: Final[int] = 16
MAX_LAST_PATHS: Final[int] = 8
KEYWORD_TTL_SEC: Final[float] = 1800.0
STANDARD_ROLES: Final[Tuple[str, ...]] = ("skill_catalog", "knowledge_base", "external_memory", "design_audit", "secrets_vault", "image_gen")
_SAFE_IDENT_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9가-힣._:/-]{1,80}$")
_SAFE_PATH_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9가-힣._/-]{1,120}$")
_ISO_TS_RE: Final[re.Pattern[str]] = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)\Z")
_HEX_SHA_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]{0,40}$")
_WIN_DRIVE_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z]:")
_SECRET_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|[/._:-])(?:gh[pousr]_|github_pat_|gl(?:pat|dt|rt|soat)-|[spr]k_(?:live|test)_|whsec_|sk-(?:ant-|proj-)?[A-Za-z0-9_-]{8,}|akia[0-9a-z]{12,}|asia[0-9a-z]{12,}|aiza[0-9a-z_-]{16,}|xox[baprs]-|xapp-|npm_[a-z0-9]{12,}|pypi-[a-z0-9_-]{12,}|eyj[a-z0-9_-]{10,}\.|bearer\b|basic\b)",
    re.IGNORECASE,
)
_SKILL_LOAD_TOOL_RE: Final[re.Pattern[str]] = re.compile(r"^(?:(?:load|read)_(?:[a-z0-9_]+_)?skill(?:_file)?|skill_(?:load|read))$", re.IGNORECASE)


def _conv_surface_dir(conv_id: str) -> Optional[str]:
    cid, override = str(conv_id or "").strip(), os.environ.get("OMO_SURFACE_BASE", "").strip()
    if not cid or cid == "default" or (os.environ.get("PYTEST_CURRENT_TEST", "").strip() and not override): return None
    return os.path.join(override or os.path.join(tempfile.gettempdir(), "omo-native-surface"), hashlib.sha256(cid.encode("utf-8", errors="replace")).hexdigest()[:24])


def surface_capabilities_path(conv_id: str) -> Optional[str]:
    """Resolve per-conversation `capabilities_memory.json` path (isolated under pytest)."""
    return os.path.join(cdir, "capabilities_memory.json") if (cdir := _conv_surface_dir(conv_id)) else None


def _read_surface_json_ro(conv_id: str, name: str) -> JsonMap:
    if not (cdir := _conv_surface_dir(conv_id)) or not os.path.isfile(path := os.path.join(cdir, f"{name}.json")) or os.path.islink(path): return {}
    try:
        with open(path, "r", encoding="utf-8") as fh: return data if isinstance(data := json.load(fh), dict) else {}
    except (OSError, ValueError, UnicodeDecodeError): return {}


def _safe_ident(raw: object, max_len: int = 80) -> str:  # noqa: OBJECT_OK
    if not isinstance(raw, str) or not raw or raw != raw.strip() or len(raw) > max_len or any(ord(c) < 32 or c in " \t\r\n=?#&" for c in raw): return ""
    if raw.startswith(("/", "\\", "~")) or _WIN_DRIVE_RE.match(raw) or _SECRET_TOKEN_RE.search(raw) or not _SAFE_IDENT_RE.match(raw) or any(p in ("", ".", "..") for p in raw.split("/")): return ""
    red = ofoc._redact_text(raw, limit=max_len + 16, fallback="")
    return raw if (red == raw and "<redacted>" not in red.lower()) else ""


def _safe_rel_path(raw: object) -> str:  # noqa: OBJECT_OK
    if not isinstance(raw, str) or not raw or raw != raw.strip() or len(raw) > 120 or any(ord(c) < 32 or c in " \t\r\n=?#&" for c in raw): return ""
    s = raw.replace("\\", "/")
    if s.startswith(("/", "~")) or _WIN_DRIVE_RE.match(s) or _SECRET_TOKEN_RE.search(s) or not _SAFE_PATH_RE.match(s) or any(p in ("", ".", "..") for p in s.split("/")): return ""
    red = ofoc._redact_text(s, limit=140, fallback="")
    return s if (red == s and "<redacted>" not in red.lower()) else ""


def _safe_iso_ts(raw: object) -> str:  # noqa: OBJECT_OK
    if not isinstance(raw, str) or raw != raw.strip() or len(raw) > 48 or not _ISO_TS_RE.match(raw): return ""
    try: datetime.datetime.fromisoformat(raw.replace("Z", "+00:00")); return raw
    except ValueError: return ""
def _pos_int(raw: object) -> int: return int(raw) if isinstance(raw, int) and not isinstance(raw, bool) and raw > 0 else 0  # noqa: OBJECT_OK


def _ts_within_ttl(raw_ts: object, now: float) -> bool:  # noqa: OBJECT_OK
    if not isinstance(raw_ts, (int, float)) or isinstance(raw_ts, bool): return False
    try: return math.isfinite(t := float(raw_ts)) and 0.0 <= (now - t) <= KEYWORD_TTL_SEC
    except OverflowError: return False


def _parse_kw_list(doc: Mapping[str, object], limit: int = 5) -> List[str]:  # noqa: OBJECT_OK
    if isinstance(doc.get("items"), list): src = [x.strip().upper() for x in doc["items"] if isinstance(x, str) and x.strip()]
    elif isinstance(doc.get("keywords"), list): src = [x.strip().upper() for x in doc["keywords"] if isinstance(x, str) and x.strip()]
    elif isinstance(doc.get("keywords"), str): src = [x.strip().upper() for x in doc["keywords"].split(",") if x.strip()]
    else: src = []
    return [k for k in src if _safe_ident(k, max_len=40)][:limit]


def _sanitize_modes(raw: object) -> Optional[JsonMap]:  # noqa: OBJECT_OK
    if not isinstance(raw, Mapping): return None
    kws = _parse_kw_list(raw, limit=5)
    gl = str(raw.get("goal_loop") or "none").strip().lower() if isinstance(raw.get("goal_loop"), str) else "none"
    cm = str(raw.get("compound_mode") or "").strip() if isinstance(raw.get("compound_mode"), str) else ""
    return {"keywords": kws, "armed": bool(raw.get("armed")) if isinstance(raw.get("armed"), bool) else False, "goal_loop": gl if gl in ("running", "stopped", "none") else "none", "compound_mode": cm if _safe_ident(cm, max_len=48) else ""}


def _sanitize_memfs(raw: object) -> Optional[JsonMap]:  # noqa: OBJECT_OK
    if not isinstance(raw, Mapping): return None
    sha_raw = raw.get("head_sha")
    sha = sha_raw[:12] if (isinstance(sha_raw, str) and _HEX_SHA_RE.match(sha_raw)) else ""
    kib = raw.get("kibitz") if isinstance(raw.get("kibitz"), Mapping) else {}
    lpaths = [p for p in (_safe_rel_path(x) for x in (kib.get("last_paths") or [])) if p][-MAX_LAST_PATHS:] if isinstance(kib.get("last_paths"), list) else []
    return {"enabled": bool(raw.get("enabled")), "agent_id": _safe_ident(raw.get("agent_id"), max_len=80), "head_sha": sha, "head_updated_at": _safe_iso_ts(raw.get("head_updated_at")), "system_tokens_est": _pos_int(raw.get("system_tokens_est")), "system_token_cap": _pos_int(raw.get("system_token_cap")), "steps_since_reflection": _pos_int(raw.get("steps_since_reflection")), "reflection_due": bool(raw.get("reflection_due")), "dream_overdue": bool(raw.get("dream_overdue")), "kibitz": {"surfaced_count": _pos_int(kib.get("surfaced_count")), "last_paths": lpaths}}


def _active_kw_valid(ak: Mapping[str, object], conv_id: str, now: float) -> bool: return _ts_within_ttl(ak.get("ts"), now) and ("convId" not in ak or (isinstance(ak.get("convId"), str) and ak["convId"] == conv_id))  # noqa: OBJECT_OK


def _read_active_modes(conv_id: str) -> JsonMap:
    ak, ua, now = _read_surface_json_ro(conv_id, "active_keyword"), _read_surface_json_ro(conv_id, "ultrawork_armed"), time.time()
    ts_ok, ua_ok = _active_kw_valid(ak, conv_id, now), ("convId" not in ua or (isinstance(ua.get("convId"), str) and ua["convId"] == conv_id))
    kws = _parse_kw_list(ak, limit=5) if ts_ok else []
    armed = bool(ak.get("armed")) if (ts_ok and isinstance(ak.get("armed"), bool)) else bool(ua_ok and ua.get("armed"))
    gl = str(ak.get("goal_loop") or "none").strip().lower() if (ts_ok and isinstance(ak.get("goal_loop"), str)) else "none"
    cm_raw = (ak.get("compound_mode") if isinstance(ak.get("compound_mode"), str) else "") or ("mass-ulw-loop" if ("MASS-ULW" in kws and "ULW-LOOP" in kws) else "")
    return {"keywords": kws, "armed": armed, "goal_loop": gl if gl in ("running", "stopped", "none") else "none", "compound_mode": cm_raw if (ts_ok and _safe_ident(cm_raw, max_len=48)) else ""}


def _fmt_utc_mtime(mt: float) -> str:
    if not (math.isfinite(mt) and mt > 0.0): return ""
    try: return datetime.datetime.fromtimestamp(mt, datetime.timezone.utc).isoformat()
    except (OSError, ValueError, OverflowError): return ""


def _read_hook_state_ro(conv_id: str) -> JsonMap:
    if not (sp := __import__("omo_state_resume").hook_state_path(conv_id)) or not os.path.isfile(sp) or os.path.islink(sp): return {}
    try:
        with open(sp, "r", encoding="utf-8") as fh: return data if isinstance(data := json.load(fh), dict) else {}
    except (OSError, ValueError, UnicodeDecodeError): return {}


def collect_memfs_snapshot(
    cwd: str, conv_id: str, *, hook_state_dict: Optional[Mapping[str, object]] = None, reflection_triggered: bool = False  # noqa: OBJECT_OK
) -> JsonMap:
    """Collect read-only local `memfs` health, HEAD, token estimate, and kibitz summary."""
    ce = __import__("context_efficiency")
    out: JsonMap = {"enabled": False, "agent_id": "", "head_sha": "", "head_updated_at": "", "system_tokens_est": 0, "system_token_cap": int(ce.SYSTEM_MEMFS_TOKEN_CAP), "steps_since_reflection": 0, "reflection_due": False, "dream_overdue": False, "kibitz": {"surfaced_count": 0, "last_paths": []}}
    mb = __import__("omo_memory_bridge")
    if mb._is_lite_profile() or mb._memory_cfg(cwd).get("enabled") is False: return out
    libs = mb._load_mem_libs()
    if libs is None: return out
    try:
        ident = mb._resolve_active_identity(libs[0], cwd, auto_create=False)
        if not ident: return out
        repo, rt = str(ident.get("repo") or ""), str(ident.get("runtime") or "")
        sha, gdir, head_mt = (mb._fast_head_sha(repo) or ""), os.path.join(repo, ".git"), 0.0
        if os.path.isdir(gdir):
            try:
                with open(os.path.join(gdir, "HEAD"), "r", encoding="utf-8") as hf: hd = hf.readline().strip()
                ref_p = os.path.join(gdir, *hd[5:].strip().split("/")) if hd.startswith("ref: ") else ""
                head_mt = os.path.getmtime(ref_p) if (ref_p and os.path.isfile(ref_p)) else os.path.getmtime(gdir)
            except OSError: head_mt = 0.0
        hst = hook_state_dict if isinstance(hook_state_dict, Mapping) else _read_hook_state_ro(conv_id)
        steps, mcfg = _pos_int(hst.get("memStepsSinceReflection")), mb._memory_cfg(cwd)
        rfcfg, dcfg = (mcfg.get("reflection") if isinstance(mcfg.get("reflection"), dict) else {}), (mcfg.get("dream") if isinstance(mcfg.get("dream"), dict) else {})
        tcfg = rfcfg.get("trigger") if isinstance(rfcfg.get("trigger"), dict) else {}
        raw_thr, raw_hrs = tcfg.get("step_count"), dcfg.get("min_hours_between")
        ref_thr = int(raw_thr) if isinstance(raw_thr, int) and not isinstance(raw_thr, bool) else 25
        dream_hrs = max(1.0, float(raw_hrs)) if isinstance(raw_hrs, (int, float)) and not isinstance(raw_hrs, bool) and math.isfinite(float(raw_hrs)) and float(raw_hrs) > 0 else 24.0
        dream_st = libs[1].load_runtime_ledgers(ident).get("dream_state") or {}
        sc = re.sub(r"[^A-Za-z0-9_.-]+", "_", conv_id)[:64].strip("_.-") or "session"
        if sc != conv_id: sc = f"{sc[:40]}-{hashlib.sha256(conv_id.encode('utf-8')).hexdigest()[:8]}"
        lg_p, surf_paths = os.path.join(rt, "recall", "ledger", f"{sc}.json"), []
        if conv_id and os.path.isfile(lg_p):
            try:
                with open(lg_p, "r", encoding="utf-8") as lf: lg = json.load(lf)
                if isinstance(lg, dict) and isinstance(lg.get("surfaced"), dict): surf_paths = [p for p in (_safe_rel_path(k) for k in lg["surfaced"].keys()) if p]
            except (OSError, ValueError, UnicodeDecodeError): surf_paths = []
        out.update({"enabled": True, "agent_id": _safe_ident(ident.get("agent_id"), max_len=80), "head_sha": sha[:12], "head_updated_at": _fmt_utc_mtime(head_mt), "system_tokens_est": max(0, int(ce._system_memfs_est_tokens(cwd=cwd) or 0)), "steps_since_reflection": steps, "reflection_due": bool(reflection_triggered or (rfcfg.get("enabled", True) is not False and ref_thr > 0 and steps >= ref_thr)), "dream_overdue": bool(dcfg.get("enabled", True) is not False and mb._dream_overdue(dream_st if isinstance(dream_st, dict) else {}, dream_hrs)), "kibitz": {"surfaced_count": len(surf_paths), "last_paths": surf_paths[-MAX_LAST_PATHS:]}})
    except Exception: return out  # noqa: BROAD_EXCEPT_OK
    return out


def _empty_role_entry(role: str) -> JsonMap:
    ent: JsonMap = {"server": "", "connected": False, "calls": 0}
    if role == "skill_catalog": ent["loaded_skills"] = []
    elif role == "external_memory": ent["recall_count"], ent["retain_count"] = 0, 0
    return ent


def _sanitize_role_entry(role: str, raw: Mapping[str, object]) -> JsonMap:  # noqa: OBJECT_OK
    ent = _empty_role_entry(role)
    ent.update({"server": _safe_ident(raw.get("server"), max_len=64), "connected": bool(raw.get("connected")), "calls": _pos_int(raw.get("calls"))})
    if lt := _safe_ident(raw.get("last_tool"), max_len=64): ent["last_tool"] = lt
    if isinstance(raw.get("last_ok"), bool): ent["last_ok"] = raw["last_ok"]
    if lat := _safe_iso_ts(raw.get("last_at")): ent["last_at"] = lat
    if role == "skill_catalog" and isinstance(raw.get("loaded_skills"), list): ent["loaded_skills"] = [s for s in (_safe_ident(x) for x in raw["loaded_skills"]) if s][-MAX_LOADED_SKILLS:]
    elif role == "knowledge_base" and (lp := _safe_ident(raw.get("last_project"))): ent["last_project"] = lp
    elif role == "external_memory": ent["recall_count"], ent["retain_count"] = _pos_int(raw.get("recall_count")), _pos_int(raw.get("retain_count"))
    return ent


def _validate_and_init_doc(prev: Optional[JsonMap], conv_id: str, cwd: str, now: str) -> Optional[Tuple[int, JsonMap]]:
    if prev is not None:
        sv, pseq, caps = prev.get("schemaVersion"), prev.get("seq"), prev.get("capabilities")
        pcid = prev.get("conv_id")
        if sv != SCHEMA_VERSION or isinstance(sv, bool) or not isinstance(pseq, int) or isinstance(pseq, bool) or pseq < 1: return None
        if not isinstance(pcid, str) or pcid != conv_id: return None
        if not isinstance(caps, dict) or not isinstance(caps.get("by_role"), dict) or not isinstance(caps.get("recent_events"), list): return None
        by_role = {r: _sanitize_role_entry(r, caps["by_role"].get(r)) if isinstance(caps["by_role"].get(r), dict) else _empty_role_entry(r) for r in STANDARD_ROLES}
        events: List[JsonMap] = []
        for e in caps["recent_events"][-MAX_RECENT_EVENTS:]:
            if not isinstance(e, dict) or e.get("role") not in STANDARD_ROLES: continue
            ts, srv, tl = _safe_iso_ts(e.get("ts")), _safe_ident(e.get("server"), max_len=64), _safe_ident(e.get("tool"), max_len=64)
            if not ts or not srv or not tl: continue
            lbl = _safe_ident(e.get("label"))
            events.append({"ts": ts, "role": str(e["role"]), "server": srv, "tool": tl, "ok": bool(e.get("ok")), **({"label": lbl} if lbl else {})})
        next_seq = pseq + 1
    else:
        by_role, events, next_seq = {r: _empty_role_entry(r) for r in STANDARD_ROLES}, [], 1
    doc: JsonMap = {"schemaVersion": SCHEMA_VERSION, "seq": next_seq, "conv_id": conv_id, "cwd": cwd, "updated_at": now, "capabilities": {"by_role": by_role, "recent_events": events}}
    if prev is not None and (pm := _sanitize_modes(prev.get("modes"))) is not None: doc["modes"] = pm
    if prev is not None and (pmem := _sanitize_memfs(prev.get("memfs"))) is not None: doc["memfs"] = pmem
    return next_seq, doc


def _role_server_names(raw_entries: object) -> List[str]:  # noqa: OBJECT_OK
    return [safe for item in raw_entries if (safe := _safe_ident(item.get("name") if isinstance(item, dict) else item, max_len=64))] if isinstance(raw_entries, list) else []


def record_pre_invoke_snapshot(
    conv_id: str, cwd: str, *, modes: Optional[JsonMap] = None, home: Optional[str] = None, mcp_dir: Optional[str] = None,
    hook_state_dict: Optional[Mapping[str, object]] = None, reflection_triggered: bool = False,  # noqa: OBJECT_OK
) -> Optional[str]:
    """Atomically refresh `capabilities_memory.json` with runtime-discovered roles, active modes, and local memfs state."""
    cid, path = str(conv_id or "").strip(), surface_capabilities_path(str(conv_id or "").strip())
    if not path or not orch.acquire_lock_dir(path + ".lock"): return None
    try:
        st, prev = orch.read_prev_mirror_checked(path)
        if st in ("error", "corrupt") or (init := _validate_and_init_doc(prev, cid, cwd, utc_now())) is None: return None
        _, doc = init
        doc["modes"] = (_sanitize_modes(modes) or _read_active_modes(cid)) if isinstance(modes, Mapping) else _read_active_modes(cid)
        disc = __import__("runtime_capability_discovery").discover_external_capabilities(home=home, cwd=cwd, mcp_dir=mcp_dir)
        by_role_raw, by_role = (disc.get("by_role") if isinstance(disc.get("by_role"), dict) else {}), doc["capabilities"]["by_role"]
        for role in STANDARD_ROLES:
            srvs, ent = _role_server_names(by_role_raw.get(role)), by_role[role]
            if srvs: ent.update({"server": srvs[0], "connected": True})
            else: ent["connected"] = False
        doc["memfs"] = collect_memfs_snapshot(cwd, cid, hook_state_dict=hook_state_dict, reflection_triggered=reflection_triggered)
        orch.atomic_write_text(path, json.dumps(doc, indent=2, ensure_ascii=False) + "\n", mode=0o600)
        return path
    except OSError: return None
    finally: orch.release_lock_dir(path + ".lock")


def _parse_external_mcp_call(tool_name: str, args: Mapping[str, str], disc_servers: Mapping[str, object]) -> Tuple[str, str]:  # noqa: OBJECT_OK
    if tool_name == "call_mcp_tool": srv, short = str(args.get("ServerName") or "").strip(), str(args.get("ToolName") or "").strip()
    elif tool_name.startswith("mcp_"):
        rest = tool_name[4:]
        srv, short = next(((c, rest[len(c) + 1 :]) for c in sorted(disc_servers.keys(), key=len, reverse=True) if rest.startswith(c + "_")), ("", ""))
    else: return "", ""
    return (srv, short) if (srv and short and srv in disc_servers and not srv.startswith(("omo-native_", "omo-bundle_"))) else ("", "")


def _extract_event_label(role: str, args: Mapping[str, str]) -> str:
    keys = (("mcp_name", "mcp_skill", "mcp_skill_name", "name", "skill", "skill_name") if role == "skill_catalog" else (("mcp_project", "mcp_kb_project", "project", "kb_project") if role == "knowledge_base" else ()))
    for k in keys:
        if (val := _safe_ident(args.get(k))): return val
    raw_a = str(args.get("Arguments") or "").strip()
    if raw_a.startswith("{"):
        try: parsed = json.loads(raw_a)
        except ValueError: parsed = None
        if isinstance(parsed, dict):
            for k in ("name", "skill", "skill_name") if role == "skill_catalog" else (("project", "kb_project") if role == "knowledge_base" else ()):
                if (val := _safe_ident(parsed.get(k))): return val
    return ""


def record_post_tool_mcp(
    conv_id: str, cwd: str, tool_name: str, args: Mapping[str, str], *, ok: bool = True, home: Optional[str] = None, mcp_dir: Optional[str] = None
) -> Optional[str]:
    """Record non-secret external MCP call telemetry into `capabilities_memory.json` by runtime role."""
    if tool_name != "call_mcp_tool" and not tool_name.startswith("mcp_"): return None
    cid, path = str(conv_id or "").strip(), surface_capabilities_path(str(conv_id or "").strip())
    if not path: return None
    rcd = __import__("runtime_capability_discovery")
    servers = (rcd.discover_external_capabilities(home=home, cwd=cwd, mcp_dir=mcp_dir).get("servers") or {})
    if not isinstance(servers, dict): return None
    srv, short = _parse_external_mcp_call(tool_name, args, servers)
    safe_srv, safe_tool = _safe_ident(srv, max_len=64), _safe_ident(short, max_len=64)
    if not safe_srv or not safe_tool: return None
    smeta = servers.get(srv) if isinstance(servers.get(srv), dict) else {}
    roles = [str(r) for r in (smeta.get("roles") or []) if str(r) in STANDARD_ROLES] if isinstance(smeta.get("roles"), list) else []
    pat_role = next((r for r, pat in rcd.ROLE_TOOL_PATTERNS if r in STANDARD_ROLES and pat.search(short)), "")
    role = (pat_role if pat_role in roles else (roles[0] if roles else "")) if smeta.get("cached") is not False else (pat_role or (roles[0] if roles else ""))
    if role not in STANDARD_ROLES or not orch.acquire_lock_dir(path + ".lock"): return None
    try:
        st, prev = orch.read_prev_mirror_checked(path)
        now = utc_now()
        if st in ("error", "corrupt") or (init := _validate_and_init_doc(prev, cid, cwd, now)) is None: return None
        _, doc = init
        if _active_kw_valid(_read_surface_json_ro(cid, "active_keyword"), cid, time.time()) or not isinstance(doc.get("modes"), dict): doc["modes"] = _read_active_modes(cid)
        if not isinstance(doc.get("memfs"), dict): doc["memfs"] = collect_memfs_snapshot(cwd, cid)
        ent = doc["capabilities"]["by_role"][role]
        ent.update({"server": safe_srv, "connected": True, "calls": _pos_int(ent.get("calls")) + 1, "last_tool": safe_tool, "last_ok": bool(ok), "last_at": now})
        label = _extract_event_label(role, args)
        if role == "skill_catalog" and ok and label and _SKILL_LOAD_TOOL_RE.search(short):
            ent["loaded_skills"] = ([x for x in ent["loaded_skills"] if x != label] + [label])[-MAX_LOADED_SKILLS:]
        elif role == "knowledge_base" and label: ent["last_project"] = label
        elif role == "external_memory":
            low_t = short.lower()
            ent["recall_count"] = _pos_int(ent.get("recall_count")) + (1 if ("recall" in low_t or "search" in low_t) else 0)
            ent["retain_count"] = _pos_int(ent.get("retain_count")) + (1 if any(k in low_t for k in ("retain", "store", "reflect")) else 0)
        ev = {"ts": now, "role": role, "server": safe_srv, "tool": safe_tool, "ok": bool(ok), **({"label": label} if label else {})}
        doc["capabilities"]["recent_events"] = (list(doc["capabilities"]["recent_events"]) + [ev])[-MAX_RECENT_EVENTS:]
        orch.atomic_write_text(path, json.dumps(doc, indent=2, ensure_ascii=False) + "\n", mode=0o600)
        return path
    except OSError: return None
    finally: orch.release_lock_dir(path + ".lock")
