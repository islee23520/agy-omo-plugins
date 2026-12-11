from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import hook_pre_tool  # noqa: E402
import omo_agent_specs  # noqa: E402
import prompt_router  # noqa: E402
import skill_resolver  # noqa: E402
import subagent_model_guard  # noqa: E402


def _pre_invoke(args: dict[str, object], cwd: str) -> dict[str, object]:
    payload = {
        "conversationId": "conv-guard-test",
        "cwd": cwd,
        "toolCall": {"name": "invoke_subagent", "args": args},
    }
    return dict(hook_pre_tool.evaluate_pre_tool(json.dumps(payload)))


@pytest.mark.parametrize("sub_type", sorted(subagent_model_guard.FRONTIER_PRO_SUBAGENTS))
def test_frontier_subagents_reject_missing_inherit_or_flash_models(
    tmp_path: Path, sub_type: str
) -> None:
    for bad_args in (
        {"TypeName": sub_type, "Prompt": "check architecture"},
        {"TypeName": sub_type, "Model": "inherit", "Prompt": "check architecture"},
        {"TypeName": sub_type, "Model": "flash", "Prompt": "check architecture"},
        {"TypeName": sub_type, "Model": "flash_lite", "Prompt": "check architecture"},
    ):
        verdict = _pre_invoke(bad_args, str(tmp_path))
        assert verdict["decision"] == "deny", f"Expected deny for {sub_type} args={bad_args}"
        assert "SubagentModelTierGuard" in str(verdict.get("reason") or "")

    ok_verdict = _pre_invoke({"TypeName": sub_type, "Model": "pro", "Prompt": "check architecture"}, str(tmp_path))
    assert ok_verdict["decision"] == "allow"


def test_non_flash_subagents_reject_hydrogen_and_allow_inherit_or_pro(tmp_path: Path) -> None:
    for sub_type in ("deep-low", "qa-executor", "omo-native-qa-executor", "dream"):
        for bad_model in ("flash", "flash_lite"):
            verdict = _pre_invoke({"TypeName": sub_type, "Model": bad_model, "Prompt": "run task"}, str(tmp_path))
            assert verdict["decision"] == "deny"
        assert _pre_invoke({"TypeName": sub_type, "Model": "inherit", "Prompt": "run task"}, str(tmp_path))["decision"] == "allow"
        assert _pre_invoke({"TypeName": sub_type, "Model": "pro", "Prompt": "run task"}, str(tmp_path))["decision"] == "allow"

    assert _pre_invoke({"TypeName": "explore", "Model": "flash_lite", "Prompt": "find files"}, str(tmp_path))["decision"] == "allow"


def test_subagent_model_guard_respects_disabled_hooks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = tmp_path / "omo.jsonc"
    cfg.write_text(json.dumps({"disabled_hooks": ["subagent-model-guard"]}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg))
    verdict = _pre_invoke({"TypeName": "plan-consultant", "Model": "flash", "Prompt": "plan"}, str(tmp_path))
    assert verdict["decision"] == "allow"


def test_agent_specs_reflect_frontier_and_qa_tiers() -> None:
    for agent_name in ("plan-consultant", "plan-reviewer", "architect", "artistry", "unspecified-high", "omo-native-code-reviewer"):
        assert omo_agent_specs.AGENT_SPECS[agent_name].model == "pro"
    assert omo_agent_specs.AGENT_SPECS["omo-native-qa-executor"].model == "inherit"


def test_ulw_cheat_skill_resolution_and_no_false_ultrawork(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(prompt_router.hook_state, "SURFACE_BASE", str(tmp_path / "state"))
    skills_dir = REPO_ROOT / "plugins" / "omo-native" / "skills"
    monkeypatch.setattr(skill_resolver, "NATIVE_SKILLS_DIR", str(skills_dir))

    for token in ("/ulw-cheat", "$ulw-cheat", "/ulwcheat"):
        mounted, _ = skill_resolver.resolve_skill_mounts(
            skill_resolver.MountRequest(token, [str(tmp_path)], {}, False)
        )
        assert mounted is not None
        assert "ulw-cheat" in mounted
        assert "이상적 상태" in mounted

    refs_dir = skills_dir / "ulw-cheat" / "references"
    expected_refs = (
        "core-philosophy.md",
        "reference-ingestion.md",
        "execution-and-parallelism.md",
        "qa-and-pr-evidence.md",
        "ui-hig-visual-qa.md",
        "plan-and-evidence.md",
        "original-prompt.md",
    )
    skill_md = (skills_dir / "ulw-cheat" / "SKILL.md").read_text(encoding="utf-8")
    for fname in expected_refs:
        assert (refs_dir / fname).is_file(), f"Missing ulw-cheat reference: {fname}"
        assert fname in skill_md, f"SKILL.md must route to reference module: {fname}"

    orig_prompt = (refs_dir / "original-prompt.md").read_text(encoding="utf-8")
    plan_tpl = (refs_dir / "plan-and-evidence.md").read_text(encoding="utf-8")
    assert "제품을 사용하는 사용자를 상상하라" in orig_prompt
    assert "결정을 위한 정보를 ulw explore 로 모두 수집하라" in orig_prompt
    assert "https://developer.apple.com/design/human-interface-guidelines" in orig_prompt
    assert "이상적 상태와 gap" in plan_tpl
    assert "검증 장치(H-*)" in plan_tpl

    for phrase in ("ulw-cheat으로 진행해", "마법프롬트로 진행해"):
        kws = prompt_router.extract_active_keywords(phrase, cwd=str(tmp_path))
        assert "ULW" not in kws and "ULTRAWORK" not in kws
        routed = prompt_router.route_prompt(phrase, "conv-cheat", cwd=str(tmp_path))
        assert routed is not None and "ulw-cheat/SKILL.md" in routed
        assert "Create durable Goal" not in routed and "ultrawork" not in routed.lower()

    routed_slash = prompt_router.route_prompt("/ulw-cheat", "conv-cheat", cwd=str(tmp_path))
    assert routed_slash is not None and "ulw-cheat" in routed_slash
    assert "Create durable Goal" not in routed_slash and "ultrawork" not in routed_slash.lower()
