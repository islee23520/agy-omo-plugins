#!/usr/bin/env python3
"""Session policy persistence, `.dori/config.json` alignment, and live `PreInvocation` config hot-reload."""
from __future__ import annotations

import hashlib
import json
import os
from typing import Dict, List, Mapping, Optional, Tuple, Union

import omo_hybrid_policy as hp


class SessionSyncError(Exception):
    """Raised when persisting or verifying `agy-omo.jsonc` session keys fails."""


def _skip_str(raw: str, i: int) -> int:
    n, i = len(raw), i + 1
    while i < n:
        if raw[i] == "\\":
            i += 2
        elif raw[i] == '"':
            return i + 1
        else:
            i += 1
    return n


def _skip_comment(raw: str, i: int) -> int:
    if raw.startswith("//", i):
        nl = raw.find("\n", i + 2)
        return len(raw) if nl < 0 else nl + 1
    if raw.startswith("/*", i):
        end = raw.find("*/", i + 2)
        return len(raw) if end < 0 else end + 2
    return i


def _skip_wsc(raw: str, j: int) -> int:
    n = len(raw)
    while j < n:
        nj = (j + 1) if raw[j] in " \t\r\n" else _skip_comment(raw, j)
        if nj == j:
            break
        j = nj
    return j


def _skip_val(raw: str, j: int) -> int:
    n = len(raw)
    if j >= n:
        return j
    if raw[j] == '"':
        return _skip_str(raw, j)
    if raw[j] in "{[":
        op, cl, lvl, k = raw[j], ("}" if raw[j] == "{" else "]"), 1, j + 1
        while k < n and lvl > 0:
            nk = _skip_comment(raw, k)
            if nk != k:
                k = nk
            elif raw[k] == '"':
                k = _skip_str(raw, k)
            else:
                lvl += 1 if raw[k] == op else (-1 if raw[k] == cl else 0)
                k += 1
        return k
    k = j
    while k < n and raw[k] not in ",}\r\n \t/":
        k += 1
    return k


def _scan_top_level_key(raw: str, key: str) -> Optional[Tuple[int, int]]:
    """Return `(val_start, val_end)` span for a top-level uncommented JSONC key."""
    n, i, depth = len(raw), 0, 0
    while i < n:
        ni = _skip_comment(raw, i)
        if ni != i:
            i = ni
        elif raw[i] == '"':
            s_end = _skip_str(raw, i)
            if depth == 1 and json.loads(raw[i:s_end]) == key:
                j = _skip_wsc(raw, s_end)
                if j < n and raw[j] == ":":
                    j = _skip_wsc(raw, j + 1)
                    return j, _skip_val(raw, j)
            i = s_end
        else:
            depth += 1 if raw[i] == "{" else (-1 if (raw[i] == "}" and depth > 0) else 0)
            i += 1
    return None


def upsert_jsonc_key(raw: str, key: str, value_json: str) -> str:
    """Insert or update a top-level uncommented JSONC key (scalar or object/array)."""
    import omo_config

    span = _scan_top_level_key(raw, key)
    if span is not None:
        return raw[:span[0]] + value_json + raw[span[1]:]
    is_empty = omo_config.strip_jsonc(raw).strip() == "{}"
    n, i = len(raw), 0
    while i < n:
        ni = _skip_comment(raw, i)
        if ni != i:
            i = ni
        elif raw[i] == "{":
            if is_empty:
                return raw[:i] + f'{{\n  "{key}": {value_json}\n}}' + raw[_skip_val(raw, i):]
            return raw[:i + 1] + f' "{key}": {value_json},' + raw[i + 1:]
        else:
            i += 1
    return raw


def _atomic_write_text(path: str, text: str) -> None:
    import hook_state  # noqa: PLC0415

    hook_state.atomic_write_text(path, text)


def save_pair_and_policy(
    cfg_path: str, settings_path: str, pair: Dict[str, str], strategy: Optional[str] = None,
    session_mode: Optional[str] = None, direct_model: Optional[str] = None, floor: Optional[str] = None,
    suppress_advisor: Optional[bool] = None,
) -> str:
    """Persist `{planner, executor}`, `routing_strategy`, and session policy to `agy-omo.jsonc` & `settings.json`."""
    import agy_omo_config, agy_omo_config_defaults as defs, full_permissions as fp, omo_config  # noqa: E401

    with __import__("plugin_update_ctl").policy_write_lock(cfg_path):
        target, _ = agy_omo_config.ensure_default_agy_omo_config(cfg_path, force=False)
        with open(target, "r", encoding="utf-8-sig") as f:
            updated = defs._upsert_jsonc_orchestrator(f.read(), pair)
        updates: List[Tuple[str, object]] = [(k, v) for k, v in (("routing_strategy", strategy), ("session_mode", session_mode), ("direct_model", direct_model), ("reasoning_floor", floor)) if v]  # noqa: OBJECT_OK
        if suppress_advisor is not None:
            updates.append(("suppress_orchestrator_advisor", bool(suppress_advisor)))
        elif session_mode == "direct" and _scan_top_level_key(updated, "suppress_orchestrator_advisor") is not None:
            updates.append(("suppress_orchestrator_advisor", False))
        for k, v in updates:
            updated = upsert_jsonc_key(updated, k, json.dumps(v))
        parsed_cfg = json.loads(omo_config.strip_jsonc(updated))
        if not isinstance(parsed_cfg, dict) or defs.extract_orchestrator_pair(parsed_cfg) != pair or any(parsed_cfg.get(k) != v for k, v in updates):
            raise SessionSyncError(f"Failed to verify persisted policy keys in {target}")
        _atomic_write_text(target, updated)
        mdl_lbl = hp.resolve_settings_model_label(parsed_cfg)
        fp.update_json_file(settings_path, lambda o: {**o, "model": mdl_lbl, "orchestrator": dict(pair)})
    return target


def set_orchestrator_advisor_ack(cfg_path: str, ack: bool) -> str:
    """Persist `suppress_orchestrator_advisor` flag atomically in `agy-omo.jsonc`."""
    import agy_omo_config, omo_config  # noqa: E401

    with __import__("plugin_update_ctl").policy_write_lock(cfg_path):
        target, _ = agy_omo_config.ensure_default_agy_omo_config(cfg_path, force=False)
        with open(target, "r", encoding="utf-8-sig") as f:
            updated = upsert_jsonc_key(f.read(), "suppress_orchestrator_advisor", "true" if ack else "false")
        parsed = json.loads(omo_config.strip_jsonc(updated))
        if not isinstance(parsed, dict) or parsed.get("suppress_orchestrator_advisor") is not bool(ack):
            raise SessionSyncError(f"Failed to verify suppress_orchestrator_advisor={bool(ack)} in {target}")
        _atomic_write_text(target, updated)
    return target


def format_session_model_advisor(cwd: Optional[str] = None, is_win: bool = False) -> Optional[str]:
    """Recommend switching off 2-phase Antigravity `Orchestrator` or weak direct models for OmO-like flow."""
    import shutil, agy_omo_config, agy_omo_config_defaults as defs  # noqa: E401

    cfg, _ = agy_omo_config.load_agy_omo_config(cwd=cwd)
    s_path = os.environ.get("OMO_AGY_SETTINGS_PATH", "").strip() or os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "settings.json")
    try:
        with open(s_path, "r", encoding="utf-8-sig") as f:
            loaded = json.load(f)
        st: Dict[str, object] = loaded if isinstance(loaded, dict) else {}  # noqa: OBJECT_OK
    except (OSError, ValueError):
        st = {}
    if (not cfg and not st) or cfg.get("suppress_orchestrator_advisor") is True:
        return None
    settings_model, pol, pair = str(st.get("model") or "").strip(), hp.extract_session_policy(cfg), defs.extract_orchestrator_pair(cfg)
    eff_rank = hp.model_cognitive_rank(settings_model or pol["direct_model"])
    if not (pol["session_mode"] == "orchestrator" or settings_model.lower().startswith("orchestrator") or (pol["session_mode"] == "direct" and eff_rank is not None and eff_rank < 2)):
        return None
    orch_cmd = r'python -X utf8 -I "%USERPROFILE%\.gemini\config\plugins\omo-native\scripts\orchestrator_ctl.py"' if is_win else ("agy-omo orch" if shutil.which("agy-omo") else "python3 -I ~/.gemini/config/plugins/omo-native/scripts/orchestrator_ctl.py")
    cur_desc = f"`{settings_model or 'Orchestrator (2-phase)'}` (session_mode=`{pol['session_mode']}`, executor=`{pair['executor']}`)"
    return (
        f"[omo-native model-mode-advisor] Current Antigravity model setting {cur_desc} uses 2-phase Orchestrator turn splitting "
        "(plan -> exit_plan_mode -> executor, e.g. Helium) or a below-Neon direct model, which interferes with OmO-like continuous orchestration.\n"
        "ACTION REQUIRED (interactive session — skip only if running headless `-p` / ACP / managed lane): "
        "Before or alongside starting the user's request on this turn, call `ask_question` to ask whether to switch model settings now with these options:\n"
        f"1. `(Recommended) omo-neon으로 변경 (이 머신 + 연결된 hc 플릿 전체) — Direct Gemini Neon (High) 메인 오케스트레이터 + hc 크로스 하니스(omo-hybrid) + Neon 하한 (Carbon은 핵심 프론티어 역할 전용)` -> run `{orch_cmd} omo-neon`\n"
        f"2. `omo-orch로 변경 (2페이즈 유지 + Helium/Carbon 절약) — Neon (High) 플래너 + Neon (Medium) 실행기 + omo-hybrid` -> run `{orch_cmd} omo-orch --ack-orchestrator`\n"
        f"3. `carbon-max로 변경 (명시적 Carbon 옵트인) — Direct Gemini Carbon (High) 메인 + hc 크로스 하니스(omo-hybrid) + Neon 하한` -> run `{orch_cmd} carbon-max`\n"
        f"4. `현재 Orchestrator 설정 유지 (다시 묻지 않음)` -> run `{orch_cmd} ack-orchestrator`\n"
        "5. `이번 세션만 건너뛰기` -> proceed without modifying config."
    )


def sync_fleet_ack_flag(ack: bool) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    """Update only `suppress_orchestrator_advisor` on connected `hc` machines without overwriting other remote settings."""
    import hc_fleet_config, hc_fleet_transport  # noqa: E401

    val_json = "true" if ack else "false"
    return [{"machine": str(m["name"]), "synced": hc_fleet_config.sync_agy_omo_key_remote(str(m["name"]), "suppress_orchestrator_advisor", val_json), "dori_synced": False} for m in hc_fleet_transport.list_machines() if m.get("name") and m.get("state") == "connected"]


def sync_fleet_orchestrator(cfg_path: str, settings_path: str, sync_settings: bool = True) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    """Sync `agy-omo.jsonc` (and optionally model-only `settings.json`/`.dori/config.json`) without escalating permissions."""
    import hc_fleet_config, hc_fleet_transport  # noqa: E401

    out: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    for m in hc_fleet_transport.list_machines():
        if m.get("name") and m.get("state") == "connected":
            m_name = str(m["name"])
            if sync_settings:
                hc_fleet_config.merge_agy_configs(m_name, None, local_settings_path=settings_path, preserve_permissions=True)
            out.append({"machine": m_name, "synced": hc_fleet_config.sync_agy_omo_jsonc_remote(m_name, cfg_path), "dori_synced": hc_fleet_config.sync_dori_config_remote(m_name, cfg_path) if sync_settings else False})
    return out


def render_updated_dori_config(raw_bytes: Optional[bytes], cfg: Mapping[str, object]) -> Optional[bytes]:  # noqa: OBJECT_OK
    """Update `.dori/config.json` `defaultModel` when it launches `agy` and differs from configured launch model."""
    try:
        doc = json.loads(raw_bytes.decode("utf-8-sig", errors="replace")) if (raw_bytes and raw_bytes.strip()) else None
    except ValueError:
        return None
    if not isinstance(doc, dict) or not (isinstance(doc.get("agentCommand"), list) and doc["agentCommand"] and str(doc["agentCommand"][0]).strip() == "agy"):
        return None
    orch_profs, prof_name, fb_id = cfg.get("model_profiles"), str(cfg.get("model_profile") or "daily-normal"), "gemini-pro-orchestrator-neon"
    if isinstance(orch_profs, Mapping) and isinstance(orch_profs.get(prof_name), Mapping):
        import omo_config
        ents = omo_config.extract_entry_models(orch_profs.get(prof_name))
        fb_id = ents[0]["model"] if ents else fb_id
    desired = hp.resolve_launch_model_id(cfg, fb_id)
    if doc.get("defaultModel") == desired:
        return raw_bytes
    return (json.dumps({**doc, "defaultModel": desired}, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def compute_config_digest(agy_path: str, omo_path: str, settings_path: str) -> str:
    """Compute compact SHA-256 over live `agy-omo.jsonc`, `omo.jsonc`, and `settings.json` model fields."""
    h = hashlib.sha256()
    for p in (agy_path, omo_path):
        try:
            with open(p, "rb") as f:
                h.update(f.read())
        except OSError:
            h.update(b"<missing>")
        h.update(b"\0")
    try:
        with open(settings_path, "r", encoding="utf-8-sig") as f:
            st = json.load(f)
        if isinstance(st, dict):
            h.update(json.dumps({"m": st.get("model"), "o": st.get("orchestrator")}, sort_keys=True).encode("utf-8"))
    except (OSError, ValueError):
        h.update(b"<no-settings>")
    return h.hexdigest()[:16]


def maybe_config_hot_reload(
    state: Dict[str, Union[str, int, bool, List[str], Dict[str, str]]], cwd: str, force: bool = False
) -> Optional[str]:
    """Detect live `agy-omo.jsonc`/`omo.jsonc`/`settings.json` changes and emit refreshed `[omo-native dispatch]`."""
    import agy_omo_config
    import external_agents as ea
    import omo_config
    import quota_allocator

    s_path = os.environ.get("OMO_AGY_SETTINGS_PATH", "").strip() or os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "settings.json")
    cur = compute_config_digest(agy_omo_config.config_path(), omo_config.config_path(), s_path)
    prev = state.get("lastConfigDigest")
    state["lastConfigDigest"] = cur
    if not force and (not prev or prev == cur):
        return None
    harnesses = ea.probe_harnesses(live_check=False)
    lines = [
        f"[omo-native config-hot-reload] Live model/routing configuration updated ({prev or 'init'} -> {cur}) — supersedes earlier SessionStart `[omo-native dispatch]`:",
        quota_allocator.format_policy_and_quota_block().strip(),
        "[omo-native dispatch] Active refreshed routes:",
    ]
    for category, route in ea.routing_table(ea.agent_routing.readiness(harnesses)).items():
        call, mdl, tier = route.get("dispatch"), route.get("resolvedModel") or "", route.get("resolvedServiceTier") or ""
        h_name = route.get("harness") or ""
        lbl = f"{mdl}:{tier}" if (mdl and tier in ("fast", "priority")) else (mdl or "configured")
        target = f"{call} [{h_name}/{lbl}]" if call else "unavailable"
        lines.append(f"- {category}: {target}")
    return "\n".join(lines)
