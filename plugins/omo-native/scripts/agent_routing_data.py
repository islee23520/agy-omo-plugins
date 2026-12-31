#!/usr/bin/env python3
"""Static category/role routing tables and 3P Claude fallback patterns.

Models normally come from the effective chain (`agy-omo.jsonc` / read-only `omo.jsonc` over tracked
`default_model_chains.json`, see `omo_effective_models.py`). `CATEGORY_ROUTING` supplies role, template,
and cross-harness fallback defaults, and its primary models apply only when `default_model_chains.json`
cannot be read or yields no locally runnable entry.
"""
from __future__ import annotations

from typing import Dict, Final, Tuple

READ_ONLY_ROLES: Final[frozenset[str]] = frozenset({"reviewer", "architect", "researcher"})
AGY_GUIDE_FIRST_CATEGORIES: Final[frozenset[str]] = frozenset({"visual-engineering", "writing", "multimodal-looker"})
CLAUDE_GUIDE_FIRST_CATEGORIES: Final[frozenset[str]] = frozenset({"artistry", "architect", "plan-consultant"})
VALID_ROLES: Final[frozenset[str]] = frozenset({"implementer", "reviewer", "architect", "researcher", "quick"})
VALID_HARNESSES: Final[frozenset[str]] = frozenset({"auto", "codex", "claude", "agy", "gemini", "omo", "grok"})
VALID_FALLBACKS: Final[frozenset[str]] = frozenset({"cross", "none", "agy"})
VALID_SERVICE_TIERS: Final[frozenset[str]] = frozenset({"default", "fast", "priority", "flex"})

RouteTuple = Tuple[str, str, str, str, str, str, str, str, str]

# AGY-first Gemini alignment for `visual-engineering` & `writing` matching `default_model_chains.json`;
# remaining categories coordinate Codex + Claude auxiliary specialists alongside native agy tiers.
CATEGORY_ROUTING: Final[Dict[str, RouteTuple]] = {
    "ultrabrain": ("codex", "astra", "max", "claude", "fable", "max", "implementer", "codex-astra", "claude-fable"),
    "deep": ("codex", "astra", "medium", "claude", "fable", "medium", "implementer", "codex-astra", "claude-fable"),
    "deep-high": ("codex", "astra", "high", "claude", "fable", "high", "implementer", "codex-astra", "claude-fable"),
    "deep-low": ("codex", "sol", "medium", "claude", "sonnet", "medium", "implementer", "codex-sol", "claude-worker"),
    "gate-reviewer": ("codex", "astra", "high", "claude", "opus", "high", "reviewer", "codex-reviewer", "claude-reviewer"),
    "plan-reviewer": ("codex", "astra", "xhigh", "claude", "opus", "high", "reviewer", "codex-reviewer", "claude-reviewer"),
    "architect": ("claude", "fable", "xhigh", "codex", "astra", "high", "architect", "claude-architect", "codex-reviewer"),
    "plan-consultant": ("claude", "fable", "max", "codex", "astra", "high", "architect", "claude-architect", "codex-reviewer"),
    "unspecified-high": ("claude", "opus", "medium", "codex", "sol", "high", "implementer", "claude-opus", "codex-sol"),
    "unspecified-low": ("claude", "sonnet", "medium", "codex", "sol", "medium", "implementer", "claude-worker", "codex-sol"),
    "visual-engineering": ("agy", "gemini-4-carbon-high", "low", "claude", "fable", "max", "implementer", "agy-carbon", "claude-fable"),
    "artistry": ("claude", "fable", "max", "codex", "astra", "high", "implementer", "claude-fable", "codex-astra"),
    "writing": ("agy", "gemini-4-hydrogen-high", "low", "claude", "opus", "low", "implementer", "agy-orch", "claude-opus"),
    "quick": ("codex", "luna", "low", "claude", "haiku", "medium", "quick", "codex-quick", "claude-quick"),
    "explore": ("codex", "luna", "low", "claude", "haiku", "medium", "researcher", "codex-quick", "claude-quick"),
    "librarian": ("codex", "luna", "low", "claude", "haiku", "medium", "researcher", "codex-quick", "claude-quick"),
    "omo-native-code-reviewer": ("claude", "opus", "medium", "codex", "sol", "high", "reviewer", "claude-reviewer", "codex-reviewer"),
    "omo-native-gate-reviewer": ("codex", "astra", "high", "claude", "opus", "high", "reviewer", "codex-reviewer", "claude-reviewer"),
    "omo-native-qa-executor": ("codex", "sol", "medium", "claude", "sonnet", "medium", "implementer", "codex-sol", "claude-worker"),
    "dream": ("claude", "opus", "medium", "codex", "sol", "medium", "implementer", "claude-opus", "codex-sol"),
    "reflection": ("claude", "sonnet", "medium", "codex", "sol", "medium", "implementer", "claude-worker", "codex-sol"),
    "facts": ("codex", "luna", "low", "claude", "haiku", "medium", "implementer", "codex-quick", "claude-quick"),
    "kibitzer": ("codex", "luna", "low", "claude", "haiku", "medium", "researcher", "codex-quick", "claude-quick"),
    "multimodal-looker": ("agy", "gemini-4-neon-medium", "medium", "claude", "sonnet", "medium", "researcher", "agy-orch", "claude-worker"),
}

ROLE_DEFAULT_ROUTING: Final[Dict[str, RouteTuple]] = {
    "reviewer": ("claude", "opus", "high", "codex", "sol", "high", "reviewer", "claude-reviewer", "codex-sol"),
    "architect": ("claude", "fable", "xhigh", "codex", "astra", "high", "architect", "claude-architect", "codex-reviewer"),
    "quick": ("codex", "luna", "low", "claude", "haiku", "medium", "quick", "codex-quick", "claude-quick"),
    "researcher": ("codex", "luna", "low", "claude", "haiku", "medium", "researcher", "codex-quick", "claude-quick"),
    "implementer": ("codex", "sol", "medium", "claude", "sonnet", "medium", "implementer", "codex-sol", "claude-worker"),
}

CLAUDE_UNAVAILABLE_PATTERNS: Final[Tuple[str, ...]] = (
    "rate limit",
    "rate_limit",
    "hit your limit",
    "usage limit",
    "quota",
    "credit balance",
    "insufficient credits",
    "insufficient balance",
    "insufficient_quota",
    "overloaded",
    "429",
    "529",
    "not logged in",
    "please log in",
    "authentication",
    "unauthorized",
    "invalid api key",
    "expired token",
    "billing",
    "service unavailable",
    "temporarily unavailable",
    "account disabled",
    "account suspended",
    "past due",
    "can't use your claude subscription",
    "renew at https://claude.ai",
)
