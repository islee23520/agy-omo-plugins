from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
STATUSLINE_DIR = REPO_ROOT / "statusline"
for _p in (str(REPO_ROOT), str(SCRIPTS_DIR), str(STATUSLINE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import claim_receipt  # noqa: E402
import hc_fleet_config  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_pre_tool  # noqa: E402
import hook_post_tool  # noqa: E402
import hook_session_start  # noqa: E402
import hook_state  # noqa: E402
import init_deep_advisor  # noqa: E402
import init_deep_drift  # noqa: E402
import install as installer  # noqa: E402
import install_tree  # noqa: E402
import omo_config  # noqa: E402
import omo_config_audit  # noqa: E402
import omo_memory_bridge  # noqa: E402
import prompt_router  # noqa: E402
import skill_resolver  # noqa: E402
import statusline  # noqa: E402
import statusline_prefs  # noqa: E402
import surface_guards  # noqa: E402


def _git(cwd: Path, *args: str) -> str:
    res = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=True,
    )
    return res.stdout.strip()


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Tester")


def _isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(init_deep_advisor, "STATE_DIR", str(tmp_path / "init_deep_state"))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "empty_omo.jsonc"))
    monkeypatch.setenv("OMO_MEMORY_AUTO_INIT", "0")


def test_init_deep_advisor_coverage_gap_head_dedup_cooldown_and_worktree_decline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    repo = tmp_path / "app"
    _init_git_repo(repo)
    (repo / "covered").mkdir()
    (repo / "covered" / "AGENTS.md").write_text("# Covered\n", encoding="utf-8")
    (repo / "uncovered").mkdir()
    for i in range(8):
        (repo / "covered" / f"c{i}.py").write_text("x = 1\n", encoding="utf-8")
        (repo / "uncovered" / f"u{i}.py").write_text("y = 2\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")

    now_ms = 1_700_000_000_000.0
    adv = init_deep_advisor.should_advise([str(repo)], now_ms=now_ms)
    assert adv is not None
    assert "coverage-gap" in adv and "1/2 candidate source dirs covered" in adv
    assert "ask_question" in adv and "decline-project" in adv and "decline-global" in adv

    # Same HEAD must NOT re-propose.
    assert init_deep_advisor.should_advise([str(repo)], now_ms=now_ms + 1000.0) is None

    # New commit re-triggers, then 7-day skip cooldown suppresses until elapsed.
    (repo / "uncovered" / "u9.py").write_text("z = 3\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "second")
    init_deep_advisor.record_skip(str(repo), now_ms=now_ms)
    assert init_deep_advisor.should_advise([str(repo)], now_ms=now_ms + 3 * 86_400_000.0) is None
    after_cd = init_deep_advisor.should_advise([str(repo)], now_ms=now_ms + 8 * 86_400_000.0)
    assert after_cd is not None and "coverage-gap" in after_cd

    # Project decline must suppress linked git worktree via shared git-common-dir.
    wt = tmp_path / "app_wt"
    _git(repo, "worktree", "add", "-b", "wt-branch", str(wt))
    (wt / "uncovered" / "u10.py").write_text("w = 4\n", encoding="utf-8")
    _git(wt, "add", ".")
    _git(wt, "commit", "-m", "wt commit")
    init_deep_advisor.record_decline_project(str(repo), now_ms=now_ms)
    assert init_deep_advisor.should_advise([str(wt)], now_ms=now_ms + 9 * 86_400_000.0) is None

    # Global decline suppresses a brand-new unrelated repo.
    repo2 = tmp_path / "other"
    _init_git_repo(repo2)
    (repo2 / "pkg").mkdir()
    for i in range(9):
        (repo2 / "pkg" / f"p{i}.py").write_text("k = 1\n", encoding="utf-8")
    _git(repo2, "add", ".")
    _git(repo2, "commit", "-m", "init other")
    init_deep_advisor.record_decline_global(now_ms=now_ms)
    assert init_deep_advisor.should_advise([str(repo2)], now_ms=now_ms + 10 * 86_400_000.0) is None


def test_init_deep_advisor_snapshot_invalid_loc_churn_and_age_triggers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    repo = tmp_path / "drift_repo"
    _init_git_repo(repo)
    (repo / "AGENTS.md").write_text("# Root\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "core.py").write_text("\n".join(f"v{i} = {i}" for i in range(40)) + "\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")

    # Write a fresh snapshot -> no trigger.
    snap = init_deep_drift.write_snapshot(str(repo))
    assert snap is not None and snap["mode"] == "committed"
    now_ms = float(snap["timestamp"]) + 1000.0
    assert init_deep_advisor.should_advise([str(repo)], now_ms=now_ms) is None

    # Snapshot age >= 90 days triggers `snapshot-age`.
    (repo / "src" / "core.py").write_text(
        (repo / "src" / "core.py").read_text(encoding="utf-8") + "# tiny\n", encoding="utf-8"
    )
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "tiny change")
    age_adv = init_deep_advisor.should_advise([str(repo)], now_ms=now_ms + 91 * 86_400_000.0)
    assert age_adv is not None and "snapshot-age" in age_adv

    # LOC churn >= 25% triggers `loc-churn`.
    init_deep_advisor.reset_repo_state(str(repo))
    (repo / "src" / "core.py").write_text("\n".join(f"new_{i} = {i * 2}" for i in range(60)) + "\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "big rewrite")
    churn_adv = init_deep_advisor.should_advise([str(repo)], now_ms=now_ms + 2000.0)
    assert churn_adv is not None and "loc-churn" in churn_adv

    # Corrupt `.omo/init-deep.json` and non-finite numbers (`Infinity`) trigger `snapshot-invalid` without crashing.
    init_deep_advisor.reset_repo_state(str(repo))
    (repo / ".omo" / "init-deep.json").write_text("{not-json", encoding="utf-8")
    inv_adv = init_deep_advisor.should_advise([str(repo)], now_ms=now_ms + 3000.0)
    assert inv_adv is not None and "snapshot-invalid" in inv_adv

    init_deep_advisor.reset_repo_state(str(repo))
    (repo / ".omo" / "init-deep.json").write_text(
        '{"commitSha": "deadbeef", "fileCount": 1, "loc": Infinity, "timestamp": 1000, "mode": "local"}',
        encoding="utf-8",
    )
    inf_adv = init_deep_advisor.should_advise([str(repo)], now_ms=now_ms + 4000.0)
    assert inf_adv is not None and "snapshot-invalid" in inf_adv


def test_init_deep_advisor_commit_and_touch_30_commits_trigger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    repo = tmp_path / "ct_repo"
    _init_git_repo(repo)
    (repo / "AGENTS.md").write_text("# Root\n", encoding="utf-8")
    (repo / "src").mkdir()
    for i in range(4):
        (repo / "src" / f"f{i}.py").write_text("\n".join(f"x{j} = {j}" for j in range(100)) + "\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "base")

    snap = init_deep_drift.write_snapshot(str(repo))
    assert snap is not None
    # 30 tiny commits touching 1 of 5 tracked files (20% >= 15%) with tiny LOC churn (< 25%).
    target = repo / "src" / "f0.py"
    base_txt = target.read_text(encoding="utf-8")
    for n in range(30):
        target.write_text(base_txt + f"tick = {n}\n", encoding="utf-8")
        _git(repo, "add", "src/f0.py")
        _git(repo, "commit", "-m", f"c{n}")

    adv = init_deep_advisor.should_advise([str(repo)], now_ms=float(snap["timestamp"]) + 5000.0)
    assert adv is not None and "commit-and-touch" in adv and "record-snapshot" in adv


def test_config_startup_diagnostics_project_overlay_and_disabled_skills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    monkeypatch.delenv("OMO_CONFIG_PATH", raising=False)
    fake_home = tmp_path / "home"
    (fake_home / ".omo").mkdir(parents=True)
    (fake_home / ".omo" / "omo.jsonc").write_text(
        json.dumps({
            "model_profile": "recommended",
            "categories": {"explore": {"models": ["gemini-4-hydrogen-medium"]}},
            "disabled_skills": ["blocked-skill"],
            "exclude_models": ["*astra*"],
            "git_master": {"include_co_authored_by": False, "git_env_prefix": "HUSKY=0", "commit_footer": "Signed locally"},
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setattr(os.path, "expanduser", lambda p: str(fake_home) + p[1:] if p.startswith("~") else p)

    proj = tmp_path / "proj"
    (proj / ".git").mkdir(parents=True)
    (proj / ".omo").mkdir(parents=True)
    (proj / ".omo" / "omo.jsonc").write_text(
        json.dumps({
            "git_master": {"include_co_authored_by": True},
            "exclude_models": ["*haiku*"],
            "disabled_hooks": ["ultrawork", "edit-error-recovery"],
        }),
        encoding="utf-8",
    )

    # Project overlay overrides global `include_co_authored_by`, unions `exclude_models`, and propagates `disabled_hooks`.
    assert omo_config.get_include_co_authored_by(cwd=str(proj)) is True
    assert omo_config.get_include_co_authored_by(cwd=str(tmp_path)) is False
    excl = omo_config.get_exclude_models(cwd=str(proj))
    assert "*astra*" in excl and "*haiku*" in excl
    assert prompt_router.extract_active_keywords("ulw fix it", cwd=str(proj)) == []
    assert prompt_router.extract_active_keywords("ulw fix it", cwd=str(tmp_path)) == ["ULW"]

    # Startup diagnostics catch misplaced `categories.explore` and retired `model_profile`.
    notice = omo_config_audit.format_startup_config_notice(cwd=str(proj))
    assert notice is not None
    assert 'categories."explore"' in notice
    assert 'model_profile "recommended" is retired' in notice

    # `disabled_skills` blocks mounting in `skill_resolver`.
    nat_skills = tmp_path / "nat_skills"
    (nat_skills / "blocked-skill").mkdir(parents=True)
    (nat_skills / "blocked-skill" / "SKILL.md").write_text("# Blocked\n", encoding="utf-8")
    (nat_skills / "git").mkdir(parents=True)
    (nat_skills / "git" / "SKILL.md").write_text("# Git Skill\n", encoding="utf-8")
    monkeypatch.setattr(skill_resolver, "NATIVE_SKILLS_DIR", str(nat_skills))
    monkeypatch.setattr(skill_resolver, "BUNDLE_SKILLS_DIR", str(tmp_path / "empty_bundle"))

    msg_dis, mounted_dis = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest("run /blocked-skill", [str(proj)], {}, False)
    )
    assert msg_dis is not None and "skill-disabled" in msg_dis
    assert "blocked-skill" not in mounted_dis

    # Mounting `/git` injects `<git_env_prefix>` and `<commit_attribution>`.
    msg_git, _ = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest("use $git to commit", [str(proj)], {}, False)
    )
    assert msg_git is not None and "<git_env_prefix>" in msg_git and "HUSKY=0" in msg_git
    assert "<commit_attribution>" in msg_git and "Signed locally" in msg_git

    # Project `include_co_authored_by: true` allows Co-Authored-By in PreToolUse.
    pre_ok = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "c-proj-git",
        "cwd": str(proj),
        "toolCall": {"name": "run_command", "args": {"CommandLine": 'git commit -m "feat\n\nCo-Authored-By: Dev <d@e.com>"'}},
    }))
    assert pre_ok["decision"] == "allow"


def test_skill_pointers_natural_plan_intent_companions_and_active_contract_anchor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    # Companion browser/web-reader pointer on ulw-research.
    r_res = prompt_router.route_prompt("ulw-research latest MCP specs", "c-r1")
    assert r_res is not None and "Companion web skills" in r_res and "browser" in r_res

    # Natural-language plan intent (English & Korean).
    r_en = prompt_router.route_prompt("Please write an implementation plan before coding this.", "c-r2")
    assert r_en is not None and "ulw-plan" in r_en
    r_ko = prompt_router.route_prompt("구현 전에 먼저 계획서부터 세워줘", "c-r3")
    assert r_ko is not None and "ulw-plan" in r_ko
    assert prompt_router.route_prompt("fix typo in README", "c-r4") is None

    # Active boulder work emits mid-flight `<omo-senpi-ulw-execute>` anchor on follow-up user turn.
    repo = tmp_path / "boulder_repo"
    (repo / ".omo" / "plans").mkdir(parents=True)
    plan = repo / ".omo" / "plans" / "feat.md"
    plan.write_text("# Plan\n- [ ] Task 1\n## Verification\npytest\n", encoding="utf-8")
    (repo / ".omo" / "boulder.json").write_text(
        json.dumps({"status": "active", "active_plan": str(plan), "session_ids": ["agy:c-mid"]}),
        encoding="utf-8",
    )
    out = hook_pre_invoke.process_pre_invoke({
        "conversationId": "c-mid",
        "cwd": str(repo),
        "workspacePaths": [str(repo)],
        "lastUserInput": "keep going with task 1",
        "invocationNum": 0,
    })
    joined = "\n".join(s["systemMessage"]["systemMessage"] for s in out.get("injectSteps", []))
    assert "<omo-senpi-ulw-execute>" in joined


def test_claim_receipt_exists_done_should_pass_reported_and_remote_wrappers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    assert claim_receipt.classify_command("ssh prod pytest -q") == ["test"]
    assert claim_receipt.classify_command("hc exec --on windows pytest -q") == ["test"]
    assert claim_receipt.classify_command("vp check") == ["lint", "typecheck"]
    assert claim_receipt.classify_command("gh api repos/o/r/commits/abc/check-runs") == ["test"]
    assert claim_receipt.is_lookup_command("rg -n foo src/") is True
    assert claim_receipt.is_lookup_command("git grep bar") is True
    assert claim_receipt.is_lookup_command("ssh prod rg -n foo src/") is True
    assert claim_receipt.is_lookup_command("hc exec --on windows rg -n bar .") is True
    assert claim_receipt.is_lookup_command('bash -c "git show HEAD:README.md"') is True

    # Short `done` claims (`Done.`, `완료.`, `구현 완료`), Korean should-pass/exists, and non-failing `실패 케이스` are caught.
    for short_done in ("Done.", "Fixed", "완료.", "구현 완료"):
        assert any(h.kind == "done" for h in claim_receipt.extract_claims(short_done)), f"missed done: {short_done!r}"
    assert any(h.kind == "test" for h in claim_receipt.extract_claims("실패 케이스를 수정했고 테스트가 통과했습니다."))
    assert any(h.kind == "test" for h in claim_receipt.extract_claims("테스트 통과될 것입니다."))
    assert any(h.kind == "exists" for h in claim_receipt.extract_claims("그 기능은 이미 되어 있습니다."))

    # `call_mcp_tool` lookup receipt satisfies `exists` claim.
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-mcp-lk", "cwd": str(tmp_path), "stepIdx": 1,
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "omo-bundle_ast-grep", "ToolName": "search"}},
    }))
    tr_ex_mcp = tmp_path / "tr_ex_mcp.jsonl"
    tr_ex_mcp.write_text(
        json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "check"}) + "\n"
        + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "That helper already exists."}) + "\n",
        encoding="utf-8",
    )
    assert claim_receipt.check_stop_claim({"conversationId": "c-mcp-lk", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_ex_mcp)}) is None

    # 1. `exists` claim without any lookup -> flagged; after `read_file` lookup -> passes.
    tr_ex = tmp_path / "tr_ex.jsonl"
    tr_ex.write_text(
        json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "check feature"}) + "\n"
        + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "That hook already exists in the repo."}) + "\n",
        encoding="utf-8",
    )
    flag_ex = claim_receipt.check_stop_claim({"conversationId": "c-ex1", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_ex)})
    assert flag_ex is not None and "no supporting lookup/check" in flag_ex["reason"]

    f_target = tmp_path / "demo.py"
    f_target.write_text("x = 1\n", encoding="utf-8")
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-ex2", "cwd": str(tmp_path), "stepIdx": 1,
        "toolCall": {"name": "read_file", "args": {"Path": str(f_target)}},
    }))
    assert claim_receipt.check_stop_claim({"conversationId": "c-ex2", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_ex)}) is None

    # 2. `done` claim after relevant code edit without checks -> flagged; without edits -> NOT flagged.
    tr_done = tmp_path / "tr_done.jsonl"
    tr_done.write_text(
        json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "fix"}) + "\n"
        + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Fixed the parser bug."}) + "\n",
        encoding="utf-8",
    )
    assert claim_receipt.check_stop_claim({"conversationId": "c-done-noedit", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_done)}) is None

    monkeypatch.setattr(surface_guards, "_is_exempt_write_path", lambda _t, _a: False)
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-done-edit", "cwd": str(tmp_path), "stepIdx": 1,
        "toolCall": {"name": "edit_file", "args": {"Path": str(f_target)}},
    }))
    flag_done = claim_receipt.check_stop_claim({"conversationId": "c-done-edit", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_done)})
    assert flag_done is not None and "no supporting check" in flag_done["reason"]

    # After a passing remote `hc exec --on windows pytest -q`, `done` claim passes.
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-done-pass", "cwd": str(tmp_path), "stepIdx": 1,
        "toolCall": {"name": "edit_file", "args": {"Path": str(f_target)}},
    }))
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-done-pass", "cwd": str(tmp_path), "stepIdx": 2,
        "toolCall": {"name": "run_command", "args": {"CommandLine": "hc exec --on windows pytest -q"}},
    }))
    assert claim_receipt.check_stop_claim({"conversationId": "c-done-pass", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_done)}) is None

    # 3. `should pass` is flagged, while `reported` attribution is not flagged.
    assert any(h.kind == "test" for h in claim_receipt.extract_claims("Tests should now pass."))
    tr_rep = tmp_path / "tr_rep.jsonl"
    tr_rep.write_text(
        json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "status"}) + "\n"
        + json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "According to CI, tests passed."}) + "\n",
        encoding="utf-8",
    )
    assert claim_receipt.check_stop_claim({"conversationId": "c-rep", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_rep)}) is None


def test_comment_checker_dedup_per_turn_and_enhanced_slop_detection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    monkeypatch.delenv("OMO_COMMENT_CHECKER_BIN", raising=False)
    monkeypatch.setattr(omo_memory_bridge, "_find_comment_checker_bin", lambda: None)

    src = tmp_path / "mod.py"
    src.write_text("# Added foo for bar\n# 1단계: 처리\nx = 1  # noqa: F841\n", encoding="utf-8")
    first = omo_memory_bridge.check_ai_slop_comments_once("c-slop", str(src))
    assert first is not None and "Added foo for bar" in first and "noqa" not in first
    # Second edit to same file in same turn deduplicates.
    assert omo_memory_bridge.check_ai_slop_comments_once("c-slop", str(src)) is None


def test_comment_checker_binary_protocol_and_real_binary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    stub = tmp_path / "fake_cc.py"
    stub.write_text(
        "import json, sys\n"
        "assert sys.argv[1:] == ['check'], sys.argv\n"
        "doc = json.loads(sys.stdin.read())\n"
        "ti = doc['tool_input']\n"
        "body = ti.get('new_string') or ti.get('content') or ''\n"
        "if 'BAD_MEMO' in body:\n"
        "    sys.stderr.write('AGENT MEMO COMMENT DETECTED')\n"
        "    sys.exit(2)\n"
        "if 'CRASH_BIN' in body:\n"
        "    sys.stderr.write('internal error')\n"
        "    sys.exit(1)\n"
        "sys.exit(0)\n",
        encoding="utf-8",
    )
    wrapper = tmp_path / ("fake_cc.cmd" if os.name == "nt" else "fake_cc.sh")
    if os.name == "nt":
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{stub}" %*\r\n', encoding="utf-8")
    else:
        wrapper.write_text(f'#!/usr/bin/env sh\nexec "{sys.executable}" "{stub}" "$@"\n', encoding="utf-8")
        os.chmod(wrapper, 0o755)
    monkeypatch.setenv("OMO_COMMENT_CHECKER_BIN", str(wrapper))

    f_hit = tmp_path / "hit.py"
    f_hit.write_text("# BAD_MEMO\nx = 1\n", encoding="utf-8")
    hit_msg = omo_memory_bridge.check_ai_slop_comments([str(f_hit)])
    assert hit_msg is not None and "AGENT MEMO COMMENT DETECTED" in hit_msg

    # When binary returns rc=0 (clean), do NOT fall through to regex fallback.
    f_clean = tmp_path / "clean_ast.py"
    f_clean.write_text("# Added foo for bar\nx = 1\n", encoding="utf-8")
    assert omo_memory_bridge.check_ai_slop_comments([str(f_clean)]) is None

    # Edit mode passes old_string/new_string to binary.
    edit_hit = omo_memory_bridge.check_ai_slop_comments([str(f_clean)], old_text="x = 1", new_text="# BAD_MEMO\nx = 2")
    assert edit_hit is not None and "AGENT MEMO COMMENT DETECTED" in edit_hit

    # On binary rc=1 error, fall back to regex checker cleanly.
    f_err = tmp_path / "err.py"
    f_err.write_text("# CRASH_BIN\n# Added foo for bar\nx = 1\n", encoding="utf-8")
    err_fb = omo_memory_bridge.check_ai_slop_comments([str(f_err)])
    assert err_fb is not None and "Added foo for bar" in err_fb and "internal error" not in err_fb

    # Exercise real OmO comment-checker binary when installed locally.
    monkeypatch.delenv("OMO_COMMENT_CHECKER_BIN", raising=False)
    real_bin = omo_memory_bridge._find_comment_checker_bin()
    if real_bin:
        f_real_hit = tmp_path / "real_hit.py"
        f_real_hit.write_text("# Added foo for bar\n# Initialize the variable\nx = 1\n", encoding="utf-8")
        real_msg = omo_memory_bridge.check_ai_slop_comments([str(f_real_hit)])
        assert real_msg is not None and "comment-checker" in real_msg
        f_real_clean = tmp_path / "real_clean.py"
        f_real_clean.write_text("x = 1\n", encoding="utf-8")
        assert omo_memory_bridge.check_ai_slop_comments([str(f_real_clean)]) is None


def test_statusline_hot_deploy_writes_helpers_before_entrypoint_and_handles_transient_typeerror(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. Fleet deploy (`hc_fleet_config`) writes helpers BEFORE `statusline.py` on both Windows & Unix.
    for os_kind in ("windows", "unix"):
        writes: List[str] = []
        monkeypatch.setattr(hc_fleet_config, "remote_write", lambda _m, rel, _b: writes.append(rel))
        monkeypatch.setattr(hc_fleet_config, "remote_read", lambda _m, _rel: None)
        monkeypatch.setattr(
            hc_fleet_config,
            "run_hc",
            lambda _args, **_kw: subprocess.CompletedProcess([], 0, b"", b""),
        )
        cfg = hc_fleet_config.deploy_cli_shim_and_statusline("box", os_kind)
        assert cfg is not None
        sl_writes = [w.split("/")[-1] for w in writes if w.startswith(".gemini/antigravity-cli/statusline")]
        assert "statusline.py" in sl_writes
        idx_entry = sl_writes.index("statusline.py")
        for helper in ("statusline_prefs.py", "statusline_agents.py", "statusline_omo.py", "statusline_ctl.py"):
            assert helper in sl_writes and sl_writes.index(helper) < idx_entry, (
                f"{os_kind}: {helper} must be deployed before statusline.py, got {sl_writes}"
            )

    # 2. Local `install.install_statusline()` copies helpers atomically BEFORE `statusline.py`.
    copied: List[str] = []
    orig_atomic = install_tree.atomic_copy2

    def _spy_copy(src: str, dst: str) -> None:
        copied.append(os.path.basename(dst))
        orig_atomic(src, dst)

    monkeypatch.setattr(installer, "AGY_CLI_DIR", str(tmp_path / "agy-cli"))
    monkeypatch.setattr(install_tree, "atomic_copy2", _spy_copy)
    dst = installer.install_statusline()
    assert dst is not None and "statusline.py" in copied
    idx_local = copied.index("statusline.py")
    for helper in ("statusline_prefs.py", "statusline_agents.py", "statusline_omo.py", "statusline_ctl.py"):
        assert helper in copied and copied.index(helper) < idx_local

    # 3. `statusline.main()` catches transient `TypeError` (e.g. old `bar_width_for` signature) and exits 0.
    def _old_bar_width_for(mode: str, avail: int) -> int:
        return 5

    monkeypatch.setattr(statusline_prefs, "bar_width_for", _old_bar_width_for)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"terminal_width": 120, "quota": {}})))
    buf = io.StringIO()
    monkeypatch.setattr(sys, "stdout", buf)
    rc = statusline.main()
    assert rc == 0

    # 4. Executing `statusline.py` directly while a helper is transiently half-written (`SyntaxError`/`ImportError`) exits 0.
    staging = tmp_path / "sl_race"
    staging.mkdir()
    shutil.copy2(STATUSLINE_DIR / "statusline.py", staging / "statusline.py")
    (staging / "statusline_prefs.py").write_text("def broken(\n", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(staging / "statusline.py")],
        input='{"terminal_width": 120, "quota": {}}',
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    assert proc.returncode == 0, f"expected clean exit 0 on transient helper SyntaxError, got {proc.returncode}: {proc.stderr}"


def test_session_start_surfaces_config_startup_warning(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    bad_cfg = tmp_path / "bad_omo.jsonc"
    bad_cfg.write_text("{ invalid jsonc !!!", encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(bad_cfg))
    monkeypatch.setattr(hook_session_start, "_build_agent_matrix_message", lambda: "")
    monkeypatch.setattr(hook_session_start, "_run_tool_updates_check", lambda: ("", False))
    monkeypatch.setattr(hook_session_start, "_run_plugin_self_update_check", lambda: "")
    monkeypatch.setattr(hook_session_start, "_run_omo_startup_check", lambda skip_omo_upgrade_prompt=False: "")

    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "c-cfg", "cwd": str(tmp_path)})))
    out = io.StringIO()
    monkeypatch.setattr(sys, "stdout", out)
    hook_session_start.main()
    parsed = json.loads(out.getvalue())
    msg = parsed["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "[omo-native config-startup]" in msg and "parse error" in msg
