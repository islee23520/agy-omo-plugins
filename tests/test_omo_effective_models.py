from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_routing  # noqa: E402
import omo_effective_models as em  # noqa: E402

FIXTURE_TASK_JS = (
    'var Ea=r(()=>{la={claudeOpus:"claude-opus-9",claudeFable:"claude-fable-9",gptAstra:"gpt-9-astra",'
    'gptSol:"gpt-9-sol",gptLunaFast:"gpt-9-luna-fast"}}),$a=r(()=>{Ea(),ua={explore:[{providers:["kimi-coding"],'
    'model:"kimi-x",variant:"off"},{providers:["chatgpt-subscription","openai"],model:la.gptLunaFast,variant:"low"}]}}),'
    'rk=r(()=>{Ea(),ek={"deep-high":[{providers:["chatgpt-subscription","openai","opencode"],model:la.gptAstra,'
    'variant:"high"}],artistry:[{providers:["zai"],model:"glm-x"},{providers:["anthropic-subscription","anthropic"],'
    'model:la.claudeFable,variant:"max"}]}});'
)


@pytest.fixture
def omo_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    task_js = tmp_path / "omo-task.js"
    task_js.write_text(FIXTURE_TASK_JS, encoding="utf-8")
    monkeypatch.setattr(em, "task_js_path", lambda: str(task_js))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "omo.jsonc"))
    monkeypatch.setattr(agent_routing, "find_binary", lambda n: f"/usr/bin/{n}")
    return tmp_path


def _probe() -> dict[str, agent_routing.ProbeEntry]:
    return {h: {"installed": True, "usable": True, "reason": "ready"} for h in ("codex", "claude", "agy")}


def test_builtin_chains_resolve_model_table_refs_and_literals(omo_env: Path) -> None:
    chains = em.builtin_chains()
    assert chains["deep-high"] == [em.ChainEntry("gpt-9-astra", "high", ("chatgpt-subscription", "openai", "opencode"))]
    assert chains["explore"][1] == em.ChainEntry("gpt-9-luna-fast", "low", ("chatgpt-subscription", "openai"))
    assert chains["artistry"][0] == em.ChainEntry("glm-x", None, ("zai",))
    assert em.tier_slug("astra") == "gpt-9-astra"


def test_route_follows_omo_default_chain_with_exact_slug(omo_env: Path) -> None:
    deep = agent_routing.resolve_route(category="deep-high", probe=_probe())
    assert (deep["harness"], deep["resolvedModel"], deep["resolvedEffort"]) == ("codex", "gpt-9-astra", "high")
    assert deep["modelSource"] == "omo-default"
    art = agent_routing.resolve_route(category="artistry", probe=_probe())
    assert (art["harness"], art["resolvedModel"], art["resolvedEffort"]) == ("claude", "fable", "max")
    assert art["modelSource"] == "omo-default"


def test_omo_jsonc_override_wins_over_builtin_chain(omo_env: Path) -> None:
    (omo_env / "omo.jsonc").write_text(
        json.dumps({"categories": {"deep-high": {"models": [{"model": "openai/gpt-9-sol", "reasoning": "medium"}]}}}),
        encoding="utf-8",
    )
    deep = agent_routing.resolve_route(category="deep-high", probe=_probe())
    assert (deep["harness"], deep["resolvedModel"], deep["resolvedEffort"]) == ("codex", "gpt-9-sol", "medium")
    assert deep["modelSource"] == "omo.jsonc"


def test_unreadable_omo_task_falls_back_to_static_table(omo_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(em, "task_js_path", lambda: str(omo_env / "absent.js"))
    deep = agent_routing.resolve_route(category="deep-high", probe=_probe())
    assert (deep["harness"], deep["resolvedModel"], deep["modelSource"]) == ("codex", "gpt-6.2-astra", "default")


def test_deep_high_and_deep_low_fall_back_to_5108_deep_chain(omo_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    src_5108 = (
        'var Ea=r(()=>{la={claudeOpus:"claude-opus-5-5",gptAstra:"gpt-6.3-astra"}}),rk=r(()=>{Ea(),ek={'
        'deep:[{providers:["chatgpt-subscription","openai"],model:la.gptAstra,variant:"medium"}]}});'
    )
    task_js = omo_env / "omo-task-5108.js"
    task_js.write_text(src_5108, encoding="utf-8")
    monkeypatch.setattr(em, "task_js_path", lambda: str(task_js))
    (omo_env / "omo.jsonc").write_text("{}", encoding="utf-8")
    ch = em.effective_chain("deep-high")
    assert ch.source == "omo-default"
    assert ch.entries == [em.ChainEntry("gpt-6.3-astra", "medium", ("chatgpt-subscription", "openai"))]
    ch_low = em.effective_chain("deep-low")
    assert ch_low.entries == ch.entries
