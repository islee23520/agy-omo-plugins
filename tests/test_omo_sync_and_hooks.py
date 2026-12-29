from __future__ import annotations

import io
import json
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agy_omo  # noqa: E402
import hook_session_start as hss  # noqa: E402
import omo_harness_catalog  # noqa: E402
import prompt_router  # noqa: E402
import tool_updates  # noqa: E402


def test_harness_catalog_standalone_and_unclassified_conditional_skill(tmp_path: Path) -> None:
    standalone = omo_harness_catalog.build_catalog(omo_root=str(tmp_path / "missing-omo"))
    assert standalone["ok"] is True
    assert standalone["mode"] == "standalone-v4"
    assert standalone["agents"]["expected_total"] == 31

    omo_root = tmp_path / "omo-ai"
    (omo_root / "plugin" / "skills-conditional" / "new-skill").mkdir(parents=True)
    (omo_root / "plugin" / "skills-conditional" / "new-skill" / "SKILL.md").write_text("# new\n", encoding="utf-8")
    catalog = omo_harness_catalog.build_catalog(omo_root=str(omo_root))
    assert catalog["ok"] is False
    assert "new-skill" in catalog["conditional_skills"]["unclassified"]


def test_hook_session_start_standalone_emits_zero_omo_required_nags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("OMO_AI_ROOT", str(tmp_path / "nonexistent"))
    monkeypatch.setattr(hss.resume, "hook_state_path", lambda _cid: str(tmp_path / "hook-state.json"))
    monkeypatch.setattr(hss.resume, "candidate_roots", lambda _p: [])
    monkeypatch.setattr(
        tool_updates,
        "check_all",
        lambda timeout=2.0: {
            "checked_at": 1000,
            "from_cache": True,
            "tools": {
                "claude": {"installed": None, "latest": None, "update_available": False, "method": "native", "path": None},
                "codex": {"installed": "0.180.0", "latest": "0.180.0", "update_available": False, "method": "standalone", "path": "/bin/codex"},
            },
            "outdated": [],
        },
    )
    monkeypatch.setattr(hss, "_run_plugin_self_update_check", lambda: "[omo-native plugin-version] agy-omo-plugins=4.0.0 (latest)")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "c-standalone"})))

    hss.main()
    out = json.loads(capsys.readouterr().out)
    sys_msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native omo-required]" not in sys_msg
    assert "[omo-native omo-update-prompt]" not in sys_msg
    assert "omo.dev (`omo-ai`, optional):" in sys_msg


def test_prompt_router_routes_all_standalone_adapter_workflows() -> None:
    for phrase, expected_skill in (
        ("run ulw-plan now", "ulw-plan"),
        ("execute ulw-execute", "ulw-execute"),
        ("run ulw-research", "ulw-research"),
        ("do hyperplan", "hyperplan"),
        ("check review-work", "review-work"),
        ("run visual-qa", "visual-qa"),
        ("use web-reader", "web-reader"),
        ("launch bsk browser", "browser"),
        ("use ultimate-browser", "Original upstream execution is disabled"),
        ("use ultimate-browsing", "Original upstream execution is disabled"),
    ):
        msg = prompt_router.route_prompt(phrase, "conv-1")
        assert msg is not None and expected_skill in msg


def test_agy_omo_top_level_no_update_check_flag_is_consumed_not_forwarded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}  # noqa: OBJECT_OK

    def fake_start(extra_args: list[str], no_update_check: bool = False, auto_update: bool = False) -> int:
        captured["extra_args"] = extra_args
        captured["no_update_check"] = no_update_check
        captured["auto_update"] = auto_update
        return 0

    monkeypatch.setattr(agy_omo, "cmd_start", fake_start)
    monkeypatch.setattr(sys, "argv", ["agy-omo", "--no-update-check", "--version"])
    rc = agy_omo.main()
    assert rc == 0
    assert captured["no_update_check"] is True
    assert captured["extra_args"] == ["--version"]
