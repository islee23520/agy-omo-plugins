from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
for p in (str(NATIVE_SCRIPTS), str(BUNDLE_SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import agy_omo_shortcuts  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_session_start  # noqa: E402
import hook_state  # noqa: E402
import hook_stop  # noqa: E402
import init_deep_advisor  # noqa: E402
import init_deep_drift  # noqa: E402
import omo_catalog_data  # noqa: E402
import omo_memory_admin  # noqa: E402
import omo_memory_bridge  # noqa: E402
import omo_memory_core  # noqa: E402
import omo_memory_doctor  # noqa: E402
import omo_memory_mcp  # noqa: E402
import omo_memory_memfs  # noqa: E402
import omo_memory_ops  # noqa: E402
import omo_memory_recall  # noqa: E402
import prompt_router_data  # noqa: E402
import surface_guards  # noqa: E402


NEW_SLASH_SKILLS = (
    "memory",
    "remember",
    "memfs",
    "memory-repository",
    "memory-doctor",
    "recompile",
    "people",
    "agreements",
    "dream",
    "reflect",
    "sleeptime",
    "facts",
    "kibitzer",
    "palace",
    "side-panel-diff",
    "sl",
    "give-me-tips",
    "onboarding",
)


def _git_init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.name", "Tester"], cwd=str(repo), check=True)
    subprocess.run(["git", "config", "user.email", "tester@example.com"], cwd=str(repo), check=True)
    (repo / "README.md").write_text("# test\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(repo), check=True)


def test_first_class_slash_skills_frontmatter_and_router_parity() -> None:
    skills_dir = REPO_ROOT / "plugins" / "omo-native" / "skills"
    for name in NEW_SLASH_SKILLS:
        assert name not in prompt_router_data.NATIVE_AGY_SLASH_COMMANDS
        md = skills_dir / name / "SKILL.md"
        assert md.is_file(), f"Missing {md}"
        raw = md.read_text(encoding="utf-8")
        m = re.match(r"^---\n([\s\S]*?)\n---\n", raw)
        assert m is not None, f"Missing frontmatter in {md}"
        fm = m.group(1)
        assert re.search(rf"^name:\s*{re.escape(name)}\s*$", fm, re.MULTILINE), f"name mismatch in {md}"
        desc_m = re.search(r'^description:\s*"?(.+?)"?\s*$', fm, re.MULTILINE)
        assert desc_m and len(desc_m.group(1)) <= 200

    assert "omo_memory_admin" in prompt_router_data.SLASH_COMMAND_ROUTES["recompile"]
    assert "kibitzer" not in prompt_router_data.SLASH_COMMAND_ROUTES["recompile"]
    assert "omo_memory_admin" in prompt_router_data.SLASH_COMMAND_ROUTES["sleeptime"]
    assert "invoke_subagent" not in prompt_router_data.SLASH_COMMAND_ROUTES["sleeptime"]
    assert omo_catalog_data.SKILL_CLASSIFICATION["give-me-tips"]["tier"] == "service_reimplemented"
    assert omo_catalog_data.SKILL_CLASSIFICATION["onboarding"]["tier"] == "service_reimplemented"


def test_memory_admin_memfs_doctor_repo_recompile_sleeptime_and_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mem_home = tmp_path / "mem_home"
    work = tmp_path / "proj"
    _git_init_repo(work)
    monkeypatch.setenv("OMO_MEMORY_HOME", str(mem_home))
    monkeypatch.setenv("HOME", str(tmp_path))

    ident = omo_memory_core.resolve_identity(cwd=str(work))
    init_res = omo_memory_core.init_repo(ident)
    assert init_res["ok"] is True
    ident = omo_memory_core.resolve_identity(cwd=str(work))
    repo = Path(str(ident["repo"]))

    # 1) adopt external edits + secret guard
    (repo / "notes" / "ext.md").parent.mkdir(parents=True, exist_ok=True)
    (repo / "notes" / "ext.md").write_text("---\ndescription: \"External\"\n---\nhello\n", encoding="utf-8")
    diff_res = omo_memory_memfs.memfs_diff(ident)
    assert "ext.md" in diff_res["status"]
    adopt_res = omo_memory_memfs.adopt_external_edits(ident)
    assert adopt_res["status"] == "adopted"
    assert "notes/ext.md" in adopt_res["paths"]
    assert omo_memory_memfs.adopt_external_edits(ident)["status"] == "clean"

    (repo / "notes" / "bad.md").write_text("AKIAIOSFODNN7EXAMPLE\n", encoding="utf-8")
    with pytest.raises(omo_memory_core.MemoryError):
        omo_memory_memfs.adopt_external_edits(ident)
    (repo / "notes" / "bad.md").unlink()

    # 2) unlock (live PID refusal vs stale vs force)
    locks_dir = Path(str(ident["locks"]))
    locks_dir.mkdir(parents=True, exist_ok=True)
    stale_lock = locks_dir / "stale.lock"
    stale_lock.write_text(json.dumps({"pid": 99999999, "created_at": "2020-01-01T00:00:00Z"}), encoding="utf-8")
    live_lock = locks_dir / "live.lock"
    live_lock.write_text(json.dumps({"pid": os.getpid(), "created_at": "2020-01-01T00:00:00Z"}), encoding="utf-8")
    with pytest.raises(omo_memory_core.MemoryError):
        omo_memory_doctor.unlock_lock(ident, lock_path="locks/live.lock", force=False)
    assert omo_memory_doctor.unlock_lock(ident, lock_path="locks/live.lock", force=True)["action"] == "unlocked"

    # 3) doctor --fix repairs stale locks & missing skill `name:` frontmatter
    bad_skill = repo / "skills" / "custom-flow" / "SKILL.md"
    bad_skill.parent.mkdir(parents=True, exist_ok=True)
    bad_skill.write_text("---\ndescription: \"Custom flow\"\n---\nbody\n", encoding="utf-8")
    doc_res = omo_memory_doctor.run_memory_doctor(ident, fix=True)
    assert doc_res["ok"] is True
    assert "stale.lock" in doc_res["reclaimed_locks"]
    assert "custom-flow" in doc_res["skills"]["repaired"]
    assert "name: custom-flow" in bad_skill.read_text(encoding="utf-8")

    # 4) tokens, backup, restore, reset
    tok_res = omo_memory_doctor.system_tokens_summary(ident)
    assert tok_res["total_tokens"] > 0 and tok_res["files"]
    bkp = omo_memory_memfs.memfs_backup(ident)
    (repo / "notes" / "after-backup.md").write_text("---\ndescription: \"After\"\n---\ntemp\n", encoding="utf-8")
    rst = omo_memory_memfs.memfs_restore(ident, backup_name=str(bkp["backup_name"]))
    assert rst["restored"] == bkp["backup_name"]
    assert not (repo / "notes" / "after-backup.md").exists()
    with pytest.raises(omo_memory_core.MemoryError):
        omo_memory_memfs.memfs_reset(ident, force=False)
    reset_res = omo_memory_memfs.memfs_reset(ident, force=True)
    assert reset_res["ok"] is True

    # 5) memory-repository set/status(redacted)/push/unset + memfs_sync
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "--bare", "-q", str(bare)], check=True)
    set_res = omo_memory_admin.memory_repository(ident, "set", str(bare))
    assert set_res["configured"] is True and set_res["pushed"] is True
    assert omo_memory_memfs.redact_url("https://user:secret@example.com/repo.git") == "https://***@example.com/repo.git"
    assert omo_memory_admin.memory_repository(ident, "status")["configured"] is True
    assert omo_memory_memfs.memfs_sync(ident)["ok"] is True
    assert omo_memory_admin.memory_repository(ident, "unset")["configured"] is False

    # 6) recompile cache bust forces project_memfs re-emit
    st: dict = {}
    first_proj = omo_memory_bridge.project_memfs(str(work), st, compacted=False)
    assert first_proj is not None
    assert omo_memory_bridge.project_memfs(str(work), st, compacted=False) is None
    rc_res = omo_memory_admin.bust_projection_cache(ident)
    assert rc_res["ok"] is True
    assert omo_memory_bridge.project_memfs(str(work), st, compacted=False) is not None

    # 7) sleeptime, agreements (--project + ack needs-human), facts_status, prepare_persona_run
    omo_cfg = tmp_path / ".omo" / "omo.jsonc"
    omo_cfg.parent.mkdir(parents=True, exist_ok=True)
    omo_cfg.write_text('{"memory": {"nudge": {"every_user_turns": 7}}}', encoding="utf-8")
    sl_res = omo_memory_admin.resolved_sleeptime_settings(ident, cwd=str(work))
    assert sl_res["settings"]["nudge"]["every_user_turns"] == 7

    ag_add = omo_memory_core.mutate_memory(ident, "agreements", "add proj", agreements_action="add", applies="project", text="Always test")
    assert ag_add["ok"] is True
    ag_file = repo / "system" / "agreements.md"
    ag_txt = ag_file.read_text(encoding="utf-8")
    assert "(project;" in ag_txt
    aid = re.search(r"\[([0-9a-f]{8})\]", ag_txt).group(1)
    ag_file.write_text(ag_txt.replace("status: active", "status: needs-human"), encoding="utf-8")
    omo_memory_memfs.adopt_external_edits(ident)
    omo_memory_core.mutate_memory(ident, "agreements", "ack human", agreements_action="ack", agreement_id=aid)
    assert "status: needs-human" not in ag_file.read_text(encoding="utf-8")

    omo_memory_ops.record_fact(ident, scope="project", text="Project fact")
    assert omo_memory_admin.facts_status(ident)["count"] >= 1

    tp = tmp_path / "transcript.jsonl"
    tp.write_text(json.dumps({"type": "USER_INPUT", "content": "hi"}) + "\n", encoding="utf-8")
    pr = omo_memory_ops.prepare_persona_run(ident, "dream", str(work), transcript_path=str(tp), recent_sessions=2, target_doc="notes/summary.md", focus="tests")
    assert pr["targetDoc"] == "notes/summary.md" and "TARGET_DOC=notes/summary.md" in pr["personaContext"]
    with pytest.raises(omo_memory_core.MemoryError):
        omo_memory_ops.prepare_persona_run(ident, "dream", str(work), transcript_path=str(tp), target_doc="../escape.md")

    # 8) MCP omo_memory_admin & agy-omo memory shortcut
    mcp_rep = omo_memory_mcp.handle_message({
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "omo_memory_admin", "arguments": {"action": "sleeptime", "cwd": str(work)}},
    })
    assert not mcp_rep.get("isError")
    assert omo_memory_admin.main(["sleeptime", "--cwd", str(work)]) == 0
    assert "memory" in agy_omo_shortcuts.SHORTCUT_NAMES
    assert "init-deep" in agy_omo_shortcuts.PY_SCRIPT_MAP


def test_init_deep_advisor_gemini_md_turn1_and_posttool_confirm(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "app"
    src = repo / "src"
    src.mkdir(parents=True)
    for i in range(9):
        (src / f"m{i}.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "GEMINI.md").write_text("# Root Gemini guide\n", encoding="utf-8")
    _git_init_repo(repo)
    subprocess.run(["git", "add", "."], cwd=str(repo), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "src"], cwd=str(repo), check=True)

    state_dir = tmp_path / "init_deep_state"
    monkeypatch.setattr(init_deep_advisor, "STATE_DIR", str(state_dir))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.delenv("AGY_NON_INTERACTIVE", raising=False)
    monkeypatch.delenv("AGY_HEADLESS", raising=False)
    monkeypatch.delenv("OMO_SUBAGENT", raising=False)
    monkeypatch.delenv("CI", raising=False)

    # 1) GEMINI.md must NOT falsely satisfy AGENTS.md coverage
    cov = init_deep_drift.scan_coverage(str(repo))
    assert cov is not None and cov["coveredDirs"] == 0

    # 2) Pre-existing unconfirmed proposal file must NOT suppress Turn-1 advisory
    repo_hash = init_deep_drift.repo_common_hash(str(repo))
    prop_file = state_dir / "proposals" / f"{repo_hash}.json"
    prop_file.parent.mkdir(parents=True, exist_ok=True)
    prop_file.write_text(json.dumps({"lastProposedHead": init_deep_drift.git_head_sha(str(repo)), "lastProposedAt": int(time.time() * 1000)}), encoding="utf-8")

    assert init_deep_advisor.should_advise([str(repo)], mark_proposed=False, require_confirmed=True) is not None
    # SessionStart mode does not overwrite unconfirmed proposal
    assert "confirmedAsked" not in json.loads(prop_file.read_text(encoding="utf-8"))

    # 3) Non-interactive session skips advisor
    monkeypatch.setenv("AGY_NON_INTERACTIVE", "1")
    assert not init_deep_advisor.is_interactive_session()
    monkeypatch.delenv("AGY_NON_INTERACTIVE")

    # 4) Turn-1 PreInvocation emits advisor once per session; Turn 2 skips; PostToolUse ask_question confirms it
    out1 = hook_pre_invoke.process_pre_invoke({
        "conversationId": "conv-init-1",
        "cwd": str(repo),
        "workspacePaths": [str(repo)],
        "lastUserInput": "hello",
        "invocationNum": 0,
    })
    msg1 = out1["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native init-deep-advisor]" in msg1 and "ACTION REQUIRED" in msg1

    out2 = hook_pre_invoke.process_pre_invoke({
        "conversationId": "conv-init-1",
        "cwd": str(repo),
        "workspacePaths": [str(repo)],
        "lastUserInput": "next step",
        "invocationNum": 0,
        "initialNumSteps": 4,
    })
    msgs2 = out2.get("injectSteps", [])
    assert not msgs2 or "[omo-native init-deep-advisor]" not in msgs2[0]["systemMessage"]["systemMessage"]

    inp = surface_guards.payload_to_tool_input({
        "conversationId": "conv-init-1",
        "cwd": str(repo),
        "toolCall": {"name": "ask_question", "args": {"questions": [{"question": "지금 /init-deep을 실행할까요?"}]}},
    })
    surface_guards.process_post_tool(inp)
    saved = json.loads(prop_file.read_text(encoding="utf-8"))
    assert saved.get("confirmedAsked") is True
    assert init_deep_advisor.should_advise([str(repo)], mark_proposed=False, require_confirmed=True) is None

    # hook_session_start sanity check
    assert hook_session_start._script_cmd("init_deep_advisor.py", "status")


def test_stop_hook_skips_on_unanswered_question_or_abort(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    repo = tmp_path / "repo"
    _git_init_repo(repo)
    goal_dir = repo / ".omo" / "ulw-loop" / "conv-stop"
    goal_dir.mkdir(parents=True)
    (goal_dir / "goals.json").write_text(json.dumps({
        "driverStatus": "active",
        "activeGoalId": "G1",
        "goals": [{"id": "G1", "status": "in_progress"}],
    }), encoding="utf-8")

    tp = tmp_path / "transcript.jsonl"
    # Unanswered ask_question -> skip continuation
    tp.write_text(
        json.dumps({"type": "USER_INPUT", "content": "start"}) + "\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"id": "q1", "name": "ask_question", "args": {}}]}) + "\n",
        encoding="utf-8",
    )
    assert hook_stop.evaluate_stop({"conversationId": "conv-stop", "cwd": str(repo), "workspacePaths": [str(repo)], "transcriptPath": str(tp), "terminationReason": "NO_TOOL_CALL"}) == {}

    # Answered ask_question -> continuation fires
    tp.write_text(
        json.dumps({"type": "USER_INPUT", "content": "start"}) + "\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "tool_calls": [{"id": "q1", "name": "ask_question", "args": {}}]}) + "\n"
        + json.dumps({"type": "TOOL_RESULT", "tool_call_id": "q1", "name": "ask_question"}) + "\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "content": "ok"}) + "\n",
        encoding="utf-8",
    )
    res_cont = hook_stop.evaluate_stop({"conversationId": "conv-stop", "cwd": str(repo), "workspacePaths": [str(repo)], "transcriptPath": str(tp), "terminationReason": "NO_TOOL_CALL"})
    assert res_cont.get("decision") == "continue"

    # Aborted last reply -> skip continuation
    tp.write_text(
        json.dumps({"type": "USER_INPUT", "content": "start"}) + "\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "aborted": True, "stopReason": "aborted"}) + "\n",
        encoding="utf-8",
    )
    assert hook_stop.evaluate_stop({"conversationId": "conv-stop", "cwd": str(repo), "workspacePaths": [str(repo)], "transcriptPath": str(tp), "terminationReason": "NO_TOOL_CALL"}) == {}
