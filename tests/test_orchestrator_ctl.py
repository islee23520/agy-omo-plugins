from __future__ import annotations

import builtins
import json
import sys
import uuid
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_omo_shortcuts  # noqa: E402
import doctor  # noqa: E402
import hook_pre_invoke  # noqa: E402
import orchestrator_ctl  # noqa: E402


def _setup_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    cfg_p = tmp_path / "agy-omo.jsonc"
    set_p = tmp_path / "settings.json"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg_p))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(set_p))
    return cfg_p, set_p


def test_orchestrator_ctl_presets_aliases_strategy_and_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg_p, set_p = _setup_env(tmp_path, monkeypatch)

    st = orchestrator_ctl.execute_action(["status"])
    assert st["ok"] is True
    assert st["orchestrator"] == {"planner": "Gemini Neon (High)", "executor": "Gemini Neon (Medium)"}

    # Preset switches
    r_nh = orchestrator_ctl.execute_action(["neon-heavy", "--no-fleet"])
    assert r_nh["ok"] is True
    assert r_nh["orchestrator"] == {"planner": "Gemini Neon (XHigh)", "executor": "Gemini Helium (High)"}
    r_og = orchestrator_ctl.execute_action(["omo-guide", "--no-fleet"])
    assert r_og["ok"] is True
    assert r_og["orchestrator"] == {"planner": "Claude Opus 5.5 (High)", "executor": "Gemini Helium (High)"}
    r1 = orchestrator_ctl.execute_action(["claude-pure", "--no-fleet"])
    assert r1["ok"] is True
    assert r1["orchestrator"] == {"planner": "Claude Opus 5.5 (High)", "executor": "Claude Sonnet 5.5 (High)"}
    assert json.loads(set_p.read_text(encoding="utf-8"))["orchestrator"] == r1["orchestrator"]

    # Positional shorthand aliases
    r2 = orchestrator_ctl.execute_action(["carbon", "helium-xhigh", "--no-fleet"])
    assert r2["ok"] is True
    assert r2["orchestrator"] == {"planner": "Gemini Carbon (High)", "executor": "Gemini Helium (XHigh)"}

    # Key=value + strategy switch
    r3 = orchestrator_ctl.execute_action(["set", "planner=neon-xhigh", "executor=sonnet-medium", "strategy=hc-cross-harness", "--no-fleet"])
    assert r3["ok"] is True
    assert r3["orchestrator"] == {"planner": "Gemini Neon (XHigh)", "executor": "Claude Sonnet 5.5 (Medium)"}
    assert r3["strategy"] == "hc-cross-harness"

    # Reset restores omo-neon default + auto (auto-enables omo-hybrid when hc is installed)
    r4 = orchestrator_ctl.execute_action(["reset", "--no-fleet"])
    assert r4["ok"] is True
    assert r4["sessionMode"] == "direct"
    assert r4["directModel"] == "Gemini Neon (High)"
    assert r4["reasoningFloor"] == "neon"
    assert r4["orchestrator"] == {"planner": "Gemini Neon (High)", "executor": "Gemini Neon (Medium)"}
    assert r4["strategy"] == "auto"
    assert cfg_p.is_file()

    # Invalid model rejected cleanly
    bad = orchestrator_ctl.execute_action(["--planner", "not-a-model", "--no-fleet"])
    assert bad["ok"] is False


def test_orchestrator_ctl_interactive_menu_and_pre_invoke_slash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, set_p = _setup_env(tmp_path, monkeypatch)

    # Interactive TTY preset selection (choice 1 -> omo-neon, choice 6 -> neon-guide)
    monkeypatch.setattr(builtins, "input", lambda _prompt="": "1")
    assert orchestrator_ctl.run_interactive(no_fleet=True) == 0
    assert json.loads(set_p.read_text(encoding="utf-8"))["model"] == "Gemini Neon (High)"

    monkeypatch.setattr(builtins, "input", lambda _prompt="": "6")
    assert orchestrator_ctl.run_interactive(no_fleet=True) == 0
    assert json.loads(set_p.read_text(encoding="utf-8"))["orchestrator"] == {
        "planner": "Gemini Neon (High)",
        "executor": "Gemini Helium (High)",
    }

    # PreInvocation bare `/orch` -> interactive panel
    panel = hook_pre_invoke.process_pre_invoke({
        "conversationId": f"orch-panel-{uuid.uuid4().hex[:10]}",
        "cwd": str(tmp_path),
        "lastUserInput": "/orch",
        "invocationNum": 0,
    })
    panel_txt = "\n".join(s["systemMessage"]["systemMessage"] for s in panel.get("injectSteps", []))
    assert "[omo-native /orchestrator interactive-panel]" in panel_txt
    assert "ask_question" in panel_txt

    # PreInvocation `/orchestrator carbon-heavy --no-fleet` -> instant apply
    applied = hook_pre_invoke.process_pre_invoke({
        "conversationId": f"orch-apply-{uuid.uuid4().hex[:10]}",
        "cwd": str(tmp_path),
        "lastUserInput": "/orchestrator carbon-heavy --no-fleet",
        "invocationNum": 0,
    })
    applied_txt = "\n".join(s["systemMessage"]["systemMessage"] for s in applied.get("injectSteps", []))
    assert "[omo-native /orchestrator instant-applied]" in applied_txt
    assert json.loads(set_p.read_text(encoding="utf-8"))["orchestrator"] == {
        "planner": "Gemini Carbon (High)",
        "executor": "Gemini Helium (High)",
    }

    assert "orchestrator" in agy_omo_shortcuts.SHORTCUT_NAMES
    assert "orch" in agy_omo_shortcuts.SHORTCUT_NAMES
    assert "orchestrator_ctl" in doctor.REQUIRED_SCRIPTS


def test_orchestrator_and_orch_skills_mirrored_globally(tmp_path: Path) -> None:
    import install_tree  # noqa: PLC0415

    src_native = REPO_ROOT / "plugins" / "omo-native"
    for sname in ("orchestrator", "orch"):
        sk = src_native / "skills" / sname / "SKILL.md"
        assert sk.is_file()
        assert f"name: {sname}" in sk.read_text(encoding="utf-8")

    dst_native = tmp_path / "plugins" / "omo-native"
    install_tree.copy_plugin_tree(str(src_native), str(dst_native), pname="omo-native")
    for sname in ("orchestrator", "orch", "sl"):
        mirrored = tmp_path / "skills" / sname / "SKILL.md"
        assert mirrored.is_file(), f"Missing mirrored global skill {sname}"

