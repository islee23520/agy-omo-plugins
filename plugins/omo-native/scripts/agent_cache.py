#!/usr/bin/env python3
"""Codex model cache lookup and harness unavailability cooldown persistence."""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Final

import omo_config
import omo_effective_models

HOME: str = os.path.expanduser("~")
CLAUDE_COOLDOWN_SECONDS: Final[int] = 900
READINESS_CACHE_PATH: str = os.path.join(HOME, ".gemini", "antigravity-cli", "cache", "agent-readiness.json")

# Host-cache fallbacks behind OmO's own tier slug (omo-ai `la.gptAstra` / `la.gptSol` / `la.gptLunaFast`).
CODEX_TIER_CANDIDATES: Final[dict[str, list[str]]] = {
    "astra": ["gpt-6.3-astra", "gpt-6.2-astra", "gpt-6-astra"],
    "sol": ["gpt-6.2-sol", "gpt-6.1-sol", "gpt-6-sol"],
    "luna": ["gpt-6-luna"],
}


def split_codex_fast_slug(slug: str | None) -> tuple[str | None, str | None]:
    """Split an OmO `-fast` Codex alias into `(base_slug, 'fast')`."""
    s = str(slug or "").strip()
    if not s:
        return None, None
    low = s.lower()
    if low.startswith("gpt-") and low.endswith("-fast") and len(s) > 9:
        return s[:-5], "fast"
    return s, None


def normalize_codex_model_and_tier(model: str | None, service_tier: str | None = None) -> tuple[str | None, str | None]:
    """Normalize an OmO Codex model slug and explicit/implied `service_tier`."""
    base, implied = split_codex_fast_slug(model)
    explicit = str(service_tier or "").strip().lower() or None
    return base, (explicit if explicit is not None else implied)


def _slug_matches_tier(slug: str, tier: str) -> bool:
    low = slug.lower()
    if not low.startswith("gpt-"):
        return False
    if tier == "astra":
        return "astra" in low
    if tier == "sol":
        return "-sol" in low or low == "sol"
    if tier == "luna":
        return "luna" in low
    return False


def configured_codex_tier_slug(tier: str) -> str | None:
    """Return an explicit Codex model slug from `omo.jsonc` for `tier`, if configured."""
    if tier not in CODEX_TIER_CANDIDATES:
        return None
    cfg, _ = omo_config.load_omo_config()
    for section in ("categories", "agents"):
        block = cfg.get(section)
        if not isinstance(block, dict):
            continue
        for raw_entry in block.values():
            entries = omo_config.extract_entry_models(raw_entry)
            if not entries:
                continue
            model_ref = entries[0]["model"]
            slug = (model_ref.split("/", 1)[1] if "/" in model_ref else model_ref).strip()
            if _slug_matches_tier(slug, tier):
                base, _ = split_codex_fast_slug(slug)
                return base or slug
    return None


def codex_tier_candidates(tier: str) -> list[str]:
    """Return ordered slugs for a Codex tier: OmO's model-table slug first, then static fallbacks."""
    static = CODEX_TIER_CANDIDATES.get(tier, [])
    raw_omo = omo_effective_models.tier_slug(tier)
    omo_slug = split_codex_fast_slug(raw_omo)[0] if raw_omo else None
    return ([omo_slug] if omo_slug else []) + [s for s in static if s != omo_slug]


def load_codex_cached_models() -> list[str]:
    """Read cached Codex model slugs from `~/.codex/models_cache.json`."""
    cache_path = os.path.join(HOME, ".codex", "models_cache.json")
    try:
        with open(cache_path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return []
    models = data.get("models") if isinstance(data, dict) else data
    if not isinstance(models, list):
        return []
    return [str(m.get("slug")) for m in models if isinstance(m, dict) and m.get("slug")]


def resolve_codex_model(tier_or_slug: str | None) -> str | None:
    """Resolve a Codex logical tier (`astra`/`sol`/`luna`) against `omo.jsonc` overrides then host cache."""
    base_in, _ = split_codex_fast_slug(tier_or_slug)
    if not base_in:
        return None
    override = configured_codex_tier_slug(base_in)
    if override:
        return override
    candidates = codex_tier_candidates(base_in)
    if not candidates:
        return base_in
    cached = {split_codex_fast_slug(s)[0] or s for s in load_codex_cached_models()}
    if cached:
        for slug in candidates:
            if slug in cached:
                return slug
    return candidates[0]


def load_readiness_cache() -> dict[str, object]:  # noqa: OBJECT_OK
    """Load the persisted harness readiness/cooldown cache JSON."""
    try:
        with open(READINESS_CACHE_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_readiness_cache(data: dict[str, object]) -> None:  # noqa: OBJECT_OK
    """Atomically persist the readiness/cooldown cache JSON with Windows lock retry."""
    import hook_state  # noqa: PLC0415
    import plugin_error_log  # noqa: PLC0415

    try:
        hook_state.atomic_write_text(READINESS_CACHE_PATH, json.dumps(data, indent=2, ensure_ascii=False))
    except OSError as exc:
        plugin_error_log.log_event("agent_cache", "cache_write_failed", str(exc), level="warn", exc=exc)
        sys.stderr.write(f"[omo-native] warning: failed to save readiness cache: {exc}\n")


def get_active_cooldown(harness: str) -> dict[str, object] | None:  # noqa: OBJECT_OK
    """Return remaining cooldown info if `harness` is temporarily backed off."""
    data = load_readiness_cache()
    cooldowns = data.get("cooldowns")
    if not isinstance(cooldowns, dict):
        return None
    cd = cooldowns.get(harness)
    if not isinstance(cd, dict):
        return None
    until = float(cd.get("until") or 0)
    now = time.time()
    if until > now:
        return {"until": int(until), "remainingSeconds": int(until - now), "reason": str(cd.get("reason") or "unavailable")}
    return None


def record_harness_cooldown(harness: str, reason: str, ttl_seconds: int = CLAUDE_COOLDOWN_SECONDS) -> None:
    """Persist a temporary unavailability cooldown for `harness`."""
    data = load_readiness_cache()
    cooldowns = data.get("cooldowns")
    if not isinstance(cooldowns, dict):
        cooldowns = {}
        data["cooldowns"] = cooldowns
    now = time.time()
    cooldowns[harness] = {"recordedAt": int(now), "until": int(now + ttl_seconds), "reason": str(reason or "unavailable")[:240]}
    save_readiness_cache(data)


def clear_cooldown(harness: str | None = None) -> dict[str, object]:  # noqa: OBJECT_OK
    """Clear stored cooldown state for one or all harnesses."""
    data = load_readiness_cache()
    if harness:
        cooldowns = data.get("cooldowns")
        if isinstance(cooldowns, dict):
            cooldowns.pop(harness, None)
    else:
        data["cooldowns"] = {}
    save_readiness_cache(data)
    return {"ok": True, "cleared": harness or "all"}


def parse_codex_jsonl(stdout_text: str) -> tuple[str | None, str | None]:
    """Extract session ID and final agent_message text from Codex JSONL stdout."""
    session_id: str | None = None
    last_agent_msg: str | None = None
    for line in (stdout_text or "").splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        for key in ("thread_id", "session_id", "sessionId"):
            val = obj.get(key)
            if isinstance(val, str) and val:
                session_id = val
        if obj.get("type") == "item.completed":
            item = obj.get("item") or {}
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                last_agent_msg = item["text"]
    return session_id, last_agent_msg


def _extract_result_obj(obj: dict[str, object]) -> tuple[str | None, str]:  # noqa: OBJECT_OK
    inner = obj.get("result")
    target = inner if isinstance(inner, dict) else obj
    sid = target.get("session_id") or target.get("sessionId") or target.get("conversation_id") or target.get("conversationId")
    text = target.get("result") or target.get("response") or target.get("text") or target.get("message") or target.get("error")
    return (str(sid) if sid else None), (json.dumps(target, ensure_ascii=False) if text is None else str(text))


def parse_json_result(stdout_text: str) -> tuple[str | None, str]:
    """Parse single-JSON or NDJSON stream-json result from Claude or Agy CLI stdout."""
    raw = (stdout_text or "").strip()
    if not raw:
        return None, ""
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            return _extract_result_obj(obj)
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"external_agents json decode fallback: {exc}\n")
    last_result: dict[str, object] | None = None  # noqa: OBJECT_OK
    for line in raw.splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            item = json.loads(s)
        except json.JSONDecodeError:
            continue
        if isinstance(item, dict) and (item.get("event") == "result" or "result" in item or "response" in item):
            last_result = item
    if last_result is not None:
        return _extract_result_obj(last_result)
    return None, raw
