#!/usr/bin/env python3
"""Codex model cache lookup and harness unavailability cooldown persistence."""
from __future__ import annotations

import json
import os
import sys
import time
from typing import Final

HOME: str = os.path.expanduser("~")
CLAUDE_COOLDOWN_SECONDS: Final[int] = 900
READINESS_CACHE_PATH: str = os.path.join(HOME, ".gemini", "antigravity-cli", "cache", "agent-readiness.json")

CODEX_TIER_CANDIDATES: Final[dict[str, list[str]]] = {
    "astra": ["gpt-6.2-astra", "gpt-6-astra"],
    "sol": ["gpt-6.2-sol", "gpt-6.1-sol", "gpt-6-sol"],
    "luna": ["gpt-6-luna-fast", "gpt-6-luna"],
}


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
    """Resolve a Codex logical tier (`astra`/`sol`/`luna`) against host cache."""
    if not tier_or_slug:
        return None
    candidates = CODEX_TIER_CANDIDATES.get(tier_or_slug)
    if not candidates:
        return tier_or_slug
    cached = set(load_codex_cached_models())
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
    """Atomically persist the readiness/cooldown cache JSON."""
    try:
        os.makedirs(os.path.dirname(READINESS_CACHE_PATH), exist_ok=True)
        tmp = READINESS_CACHE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp, READINESS_CACHE_PATH)
    except OSError as exc:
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
