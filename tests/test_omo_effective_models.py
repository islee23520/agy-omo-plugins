from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_cache  # noqa: E402
import agent_routing  # noqa: E402
import omo_effective_models as em  # noqa: E402


@pytest.fixture(autouse=True)
def _isolate_omo_builtin_models() -> None:
    """Override legacy conftest autouse fixture that monkeypatches removed `task_js_path`."""
    em._CACHE.clear()


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("OMO_AI_ROOT", "/nonexistent")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.delenv("OMO_CONFIG_PATH", raising=False)
    monkeypatch.delenv("AGY_OMO_CONFIG_PATH", raising=False)
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")
    monkeypatch.setattr(agent_cache, "HOME", str(tmp_path))
    em._CACHE.clear()
    return tmp_path


def _probe() -> dict[str, agent_routing.ProbeEntry]:
    return {h: {"installed": True, "usable": True, "reason": "ready"} for h in ("codex", "claude", "agy")}


def test_no_legacy_js_scraping_symbols_remain() -> None:
    assert not hasattr(em, "task_js_path")
    assert not hasattr(em, "omo_ai_root")
    assert not hasattr(em, "extract_js_object")
    assert Path(em.default_chains_path()).is_file()


def test_golden_default_chains_and_tier_slugs_without_omo_ai(isolated_env: Path) -> None:
    assert em.tier_slug("astra") == "gpt-6.3-astra"
    assert em.tier_slug("sol") == "gpt-6.2-sol"
    assert em.tier_slug("luna") == "gpt-6-luna-fast"
    assert em.tier_slug("claudeOpus") == "claude-opus-5-5"
    assert em.tier_slug("geminiCarbon") == "gemini-4-carbon-high"
    assert em.tier_slug("unknown-tier") is None

    expected_primary = {
        "ultrabrain": em.ChainEntry("gpt-6.3-astra", "max", ("chatgpt-subscription", "openai")),
        "deep-high": em.ChainEntry("gpt-6.3-astra", "high", ("chatgpt-subscription", "openai")),
        "deep-low": em.ChainEntry("gpt-6.2-sol", "medium", ("chatgpt-subscription", "openai")),
        "architect": em.ChainEntry("claude-fable-5", "xhigh", ("anthropic-subscription", "anthropic")),
        "gate-reviewer": em.ChainEntry("gpt-6.3-astra", "high", ("chatgpt-subscription", "openai")),
        "quick": em.ChainEntry("gpt-6-luna-fast", "low", ("chatgpt-subscription", "openai")),
    }
    for target, first_entry in expected_primary.items():
        resolved = em.effective_chain(target)
        assert resolved.source == "omo-default"
        assert resolved.entries
        assert resolved.entries[0] == first_entry
        assert len(resolved.entries) >= 2


def test_route_follows_tracked_default_manifest_without_omo_ai(isolated_env: Path) -> None:
    deep = agent_routing.resolve_route(category="deep-high", probe=_probe())
    assert (deep["harness"], deep["resolvedModel"], deep["resolvedEffort"]) == ("codex", "gpt-6.3-astra", "high")
    assert deep["modelSource"] == "omo-default"

    art = agent_routing.resolve_route(category="artistry", probe=_probe())
    assert (art["harness"], art["resolvedModel"], art["resolvedEffort"]) == ("claude", "fable", "max")
    assert art["modelSource"] == "omo-default"

    quick = agent_routing.resolve_route(category="quick", probe=_probe())
    assert (quick["harness"], quick["resolvedModel"], quick["resolvedEffort"]) == ("codex", "gpt-6-luna", "low")
    assert quick["resolvedServiceTier"] == "fast"
    assert quick["modelSource"] == "omo-default"


def test_od3_conflicting_agy_omo_vs_readonly_omo_precedence(isolated_env: Path) -> None:
    global_dir = isolated_env / ".omo"
    global_dir.mkdir(parents=True)
    (global_dir / "omo.jsonc").write_text(
        json.dumps({
            "categories": {
                "deep-high": {"models": [{"model": "openai/gpt-6.2-sol", "reasoning": "low"}]},
                "deep-low": {"models": [{"model": "openai/gpt-6.2-sol", "reasoning": "high"}]},
            }
        }),
        encoding="utf-8",
    )
    (global_dir / "agy-omo.jsonc").write_text(
        json.dumps({
            "categories": {
                "deep-high": {"models": [{"model": "openai/gpt-6.3-astra", "reasoning": "xhigh"}]},
            }
        }),
        encoding="utf-8",
    )

    ch_high = em.effective_chain("deep-high")
    assert ch_high.source == "agy-omo.jsonc"
    assert ch_high.entries == [em.ChainEntry("openai/gpt-6.3-astra", "xhigh", ())]

    ch_low = em.effective_chain("deep-low")
    assert ch_low.source == "omo.jsonc"
    assert ch_low.entries == [em.ChainEntry("openai/gpt-6.2-sol", "high", ())]

    proj = isolated_env / "repo"
    (proj / ".git").mkdir(parents=True)
    (proj / ".omo").mkdir(parents=True)
    (proj / ".omo" / "omo.jsonc").write_text(
        json.dumps({"categories": {"deep-high": {"models": ["openai/gpt-6.2-sol:medium"]}}}),
        encoding="utf-8",
    )
    ch_proj_omo = em.effective_chain("deep-high", cwd=str(proj))
    assert ch_proj_omo.source == "omo.jsonc"
    assert ch_proj_omo.entries == [em.ChainEntry("openai/gpt-6.2-sol", "medium", ())]

    (proj / ".omo" / "agy-omo.jsonc").write_text(
        json.dumps({"categories": {"deep-high": {"models": ["anthropic/claude-opus-5-5:max"]}}}),
        encoding="utf-8",
    )
    ch_proj_agy = em.effective_chain("deep-high", cwd=str(proj))
    assert ch_proj_agy.source == "agy-omo.jsonc"
    assert ch_proj_agy.entries == [em.ChainEntry("anthropic/claude-opus-5-5", "max", ())]

    explicit = isolated_env / "explicit.jsonc"
    explicit.write_text(
        json.dumps({"categories": {"deep-high": {"models": ["openai/gpt-6-luna-fast:low"]}}}),
        encoding="utf-8",
    )
    ch_explicit = em.effective_chain("deep-high", path=str(explicit), cwd=str(proj))
    assert ch_explicit.source == "omo.jsonc"
    assert ch_explicit.entries == [em.ChainEntry("openai/gpt-6-luna-fast", "low", ())]


def test_unreadable_manifest_falls_back_to_static_table(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(em, "default_chains_path", lambda: str(isolated_env / "absent.json"))
    em._CACHE.clear()
    deep = agent_routing.resolve_route(category="deep-high", probe=_probe())
    assert (deep["harness"], deep["resolvedModel"], deep["modelSource"]) == ("codex", "gpt-6.3-astra", "default")


def test_deep_high_and_deep_low_fallback_to_deep_in_minimal_manifest(
    isolated_env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    minimal = isolated_env / "minimal_chains.json"
    minimal.write_text(
        json.dumps({
            "tiers": {"astra": "gpt-6.3-astra"},
            "chains": {
                "deep": [{"model": "gpt-6.3-astra", "reasoning": "medium", "providers": ["chatgpt-subscription", "openai"]}]
            },
        }),
        encoding="utf-8",
    )
    monkeypatch.setattr(em, "default_chains_path", lambda: str(minimal))
    em._CACHE.clear()
    ch_high = em.effective_chain("deep-high")
    assert ch_high.source == "omo-default"
    assert ch_high.entries == [em.ChainEntry("gpt-6.3-astra", "medium", ("chatgpt-subscription", "openai"))]
    assert em.effective_chain("deep-low").entries == ch_high.entries


def test_codex_models_cache_probe_honors_default_tier_slugs(isolated_env: Path) -> None:
    codex_dir = isolated_env / ".codex"
    codex_dir.mkdir(parents=True)
    (codex_dir / "models_cache.json").write_text(
        json.dumps({"models": [{"slug": "gpt-6.2-astra"}, {"slug": "gpt-6.2-sol"}]}),
        encoding="utf-8",
    )
    assert agent_cache.resolve_codex_model("astra") == "gpt-6.2-astra"
    assert agent_cache.resolve_codex_model("sol") == "gpt-6.2-sol"
