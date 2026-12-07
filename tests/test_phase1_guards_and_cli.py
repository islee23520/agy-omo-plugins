from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import agy_omo  # noqa: E402
import hook_state  # noqa: E402
import hook_stop  # noqa: E402
import omo_config  # noqa: E402
import omo_harness_catalog  # noqa: E402
import omo_js_extract  # noqa: E402
import shell_safety  # noqa: E402
import surface_guards  # noqa: E402


def test_omo_js_extract_resolves_renamed_minified_vars_and_fails_loud_on_missing(tmp_path: Path) -> None:
    task_js = tmp_path / "omo-task.js"
    vars_part = 'var zz_ultra=`<Category_Context name="u">UltraPrompt</Category_Context>`,zz_deep=`<Category_Context name="d">DeepPrompt</Category_Context>`;'
    entries = []
    for name in omo_harness_catalog.CURATED_AGENT_NAMES:
        entries.append(f'{{name:"{name}",description:"desc {name}",prompt:"prompt {name}"}}')
    for idx, cat in enumerate(omo_harness_catalog.CATEGORY_AGENT_NAMES):
        ref = "zz_ultra" if cat == "ultrabrain" else ("zz_deep" if cat == "deep-high" else f'`inline-{idx}`')
        entries.append(f'{{name:"{cat}",config:{{}},description:"cat {cat}",promptAppend:{ref}}}')
    task_js.write_text(vars_part + "\n" + "\n".join(entries), encoding="utf-8")

    extracted, warnings = omo_js_extract.extract_from_omo_task(str(task_js))
    assert warnings == []
    assert extracted["ultrabrain"]["prompt"] == '<Category_Context name="u">UltraPrompt</Category_Context>'
    assert extracted["deep-high"]["prompt"] == '<Category_Context name="d">DeepPrompt</Category_Context>'

    broken_js = tmp_path / "broken-task.js"
    broken_js.write_text('{name:"ultrabrain",config:{},description:"d"}', encoding="utf-8")
    _ext2, bad_warn = omo_js_extract.extract_from_omo_task(str(broken_js))
    assert any("ultrabrain" in w for w in bad_warn)


def test_agy_omo_conditional_orchestrator_default(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[list[str]] = []

    monkeypatch.setattr(agy_omo.ea, "probe_harnesses", lambda live_check=False: {"omo": {"usable": True}, "agy": {"path": "/usr/bin/agy", "usable": True}})
    monkeypatch.setattr(agy_omo, "_check_update", lambda timeout=2.0: {"update_available": False})
    monkeypatch.setattr(agy_omo, "IS_WIN", True)
    monkeypatch.setattr(agy_omo.subprocess, "call", lambda cmd: (captured.append(cmd), 0)[1])

    agy_omo.cmd_start(["-p", "hi"], no_update_check=True)
    agy_omo.cmd_start(["--agent", "explore", "-p", "hi"], no_update_check=True)
    agy_omo.cmd_start(["plugin", "list"], no_update_check=True)

    assert "--agent" not in captured[0] and "gemini-pro-orchestrator-neon" in captured[0]
    assert captured[1].count("explore") == 1 and "omo" not in captured[1]
    assert "--model" not in captured[2] and "--agent" not in captured[2]


def test_shell_safety_blocks_tos_bypasses_and_co_authored_by_while_allowing_inspectors() -> None:
    assert shell_safety.check_destructive_command("python3 extract_cookies.py")["decision"] == "deny"
    assert shell_safety.check_destructive_command("bash -c \"bun -e 'omowright.connectCloakProfile()'\"")["decision"] == "deny"
    assert shell_safety.check_destructive_command('rg "connectCloakProfile" plugins/') is None
    assert surface_guards.check_git_commit_attribution('git commit -m "msg\n\nCo-Authored-By: Bot <b@e.c>"')["decision"] == "deny"


def test_omo_config_jsonc_reader_handles_comments_and_trailing_commas(tmp_path: Path) -> None:
    cfg_file = tmp_path / "omo.jsonc"
    cfg_file.write_text(
        '{\n// line comment\n"categories": { "visual-engineering": { "model": "google/gemini-3-pro", } },\n'
        '/* block */\n"git_master": { "include_co_authored_by": true },\n"disabled_hooks": ["h1", ],\n}\n',
        encoding="utf-8",
    )
    assert omo_config.get_category_model_override("visual-engineering", str(cfg_file)) == "google/gemini-3-pro"
    assert omo_config.get_include_co_authored_by(str(cfg_file)) is True
    assert omo_config.get_disabled_hooks(str(cfg_file)) == ["h1"]


def test_hook_stop_stagnant_falls_through_to_claim_receipt_and_catalog_filters_assets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_stop, "_stop_state_path", lambda cid: str(tmp_path / f"{cid}.stop.json"))
    gp = tmp_path / ".omo" / "ulw-loop" / "s1" / "goals.json"
    gp.parent.mkdir(parents=True)
    gp.write_text(json.dumps({"driverStatus": "running", "revision": 1, "goals": [{"id": "G1", "status": "in_progress"}]}), encoding="utf-8")
    tr = tmp_path / "tr.jsonl"
    tr.write_text(json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All tests passed."}) + "\n", encoding="utf-8")

    payload = {"conversationId": "s1", "cwd": str(tmp_path), "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr)}
    assert hook_stop.evaluate_stop({**payload, "fullyIdle": False}) == {}
    assert "goal-driver" in hook_stop.evaluate_stop(payload)["reason"]
    assert "goal-driver" in hook_stop.evaluate_stop(payload)["reason"]
    third = hook_stop.evaluate_stop(payload)
    assert "<claim-receipt>" in str(third.get("reason"))

    ext_dir = tmp_path / "plugin" / "extensions"
    ext_dir.mkdir(parents=True)
    (ext_dir / "CaseFolding.txt").write_text("ignored", encoding="utf-8")
    (ext_dir / "new-plugin.js").write_text("// new", encoding="utf-8")
    assert omo_harness_catalog._list_live_extensions(str(ext_dir)) == ["new-plugin.js"]
