"""Regression tests for v4.6.0 keyword parity, role-classified capability/memfs surface, and statusline omo_summary."""
from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
STATUSLINE_DIR = REPO_ROOT / "statusline"
for p in (str(SCRIPTS_DIR), str(STATUSLINE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import capabilities_memory_surface as cms  # noqa: E402
import dag_orchestration as orch  # noqa: E402
import hook_post_tool  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_state  # noqa: E402
import prompt_router  # noqa: E402
import statusline_anim  # noqa: E402
import statusline_prefs  # noqa: E402


def _setup_synthetic_external_mcps(home: Path, *, include_extra: bool = True) -> Path:
    mcp_cfg = home / ".gemini" / "antigravity-cli" / "mcp_config.json"
    mcp_cfg.parent.mkdir(parents=True, exist_ok=True)
    servers: Dict[str, Dict[str, object]] = {
        "local-skills": {"command": "echo", "args": ["ok"]},
        "local-kb": {"command": "echo", "args": ["ok"]},
        "local-mem": {"command": "echo", "args": ["ok"]},
    }
    if include_extra:
        servers.update({
            "local-audit": {"command": "echo", "args": ["ok"]},
            "local-vault": {"command": "echo", "args": ["ok"]},
            "local-img": {"command": "echo", "args": ["ok"]},
        })
    mcp_cfg.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")

    sdir = home / ".gemini" / "antigravity-cli" / "mcp"
    schemas = {
        "local-skills": {"load_skill": "Load a skill from local skill catalog", "search_skills": "Search skills"},
        "local-kb": {"kb_search": "Search project documents in knowledge base", "kb_read": "Read knowledge base doc"},
        "local-mem": {"memory_recall": "Recall memories", "memory_retain": "Retain durable memory"},
        "local-audit": {"design_audit": "Audit UI layout and visual rubric"},
        "local-vault": {"secret_get": "Retrieve secret from local vault"},
        "local-img": {"generate_image": "Generate an image asset"},
    }
    for srv, tools in schemas.items():
        if srv not in servers:
            continue
        d = sdir / srv
        d.mkdir(parents=True, exist_ok=True)
        for tname, desc in tools.items():
            (d / f"{tname}.json").write_text(json.dumps({"description": desc}), encoding="utf-8")
    return sdir


def test_v460_keyword_triggers_compound_routing_and_rendered_badges(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    surf = tmp_path / "surface"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    hook_state._READY_CONV_DIRS.clear()

    for prompt in (
        "teamproject 로 시작해줘",
        "team-project mode",
        "team_project build",
        "팀 프로젝트로 진행해",
        "team_create swarm",
    ):
        kws = prompt_router.extract_active_keywords(prompt, cwd=str(tmp_path))
        assert "TEAMMODE" in kws, f"missed TEAMMODE for {prompt!r}: {kws}"
        routed = prompt_router.route_prompt(prompt, "conv-tp", cwd=str(tmp_path))
        assert routed and "teammode" in routed

    assert prompt_router.extract_active_keywords("good teamwork helps velocity", cwd=str(tmp_path)) == []

    for prompt in ("ulw-cheat으로 진행해", "ulwcheat analyze", "마법프롬트로 진행해"):
        kws = prompt_router.extract_active_keywords(prompt, cwd=str(tmp_path))
        assert kws == ["ULW-CHEAT"], f"unexpected kws for {prompt!r}: {kws}"
        assert "ULW" not in kws and "ULTRAWORK" not in kws

    for prompt in ("mass ulw loop finish all tasks", "mass-ulw-loop finish all tasks", "ulw-loop mass-ulw-loop go", "mulw loop go"):
        kws = prompt_router.extract_active_keywords(prompt, cwd=str(tmp_path))
        assert "MASS-ULW" in kws and "ULW-LOOP" in kws, f"missing compound ulw for {prompt!r}: {kws}"
        routed = prompt_router.route_prompt(prompt, "conv-mass", cwd=str(tmp_path))
        assert routed and "agy-dag" in routed and "agy-goal-loop" in routed

    cid = "conv-v460-compound"
    prompt_router.route_prompt("mass-ulw-loop run pipeline", cid, cwd=str(tmp_path))
    banner = prompt_router.sync_active_keywords(cid, str(tmp_path), "mass-ulw-loop run pipeline", [str(tmp_path)])
    assert banner and "MASS-ULW" in banner and "ULW-LOOP" in banner

    ak_path = surf / hashlib.sha256(cid.encode("utf-8")).hexdigest()[:24] / "active_keyword.json"
    ak = json.loads(ak_path.read_text(encoding="utf-8"))
    assert ak["keywords"] == "MASS-ULW,ULW-LOOP"
    assert ak["items"] == ["MASS-ULW", "ULW-LOOP"]
    assert ak["armed"] is True
    assert ak["goal_loop"] == "none"
    assert ak["compound_mode"] == "mass-ulw-loop"

    rendered = " ".join(statusline_anim.format_mode_chips(["ULW-CHEAT", "MASS-ULW", "ULW-LOOP", "ULW-EXECUTE"], 100.0, False, True, False, False, anim_style="off"))
    assert "ulw-cheat" in rendered and "◌ dag" in rendered and "ultraworking" in rendered and "executing" in rendered
    assert "MASS-ULW" not in statusline_anim.MODE_BADGES and "ULW-CHEAT" in statusline_anim.MODE_BADGES


def test_v460_hooks_matcher_direct_mcp_privacy_and_role_accounting(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    hooks_doc = json.loads((REPO_ROOT / "plugins" / "omo-native" / "hooks.json").read_text(encoding="utf-8"))
    post_matcher = hooks_doc["omo-native-post-tool"]["PostToolUse"][0]["matcher"]
    assert re.fullmatch(post_matcher, "mcp_local-skills_load_skill") is not None
    assert re.fullmatch(post_matcher, "call_mcp_tool") is not None

    home, surf, repo = tmp_path / "home", tmp_path / "surface", tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "no-mem"))
    hook_state._READY_CONV_DIRS.clear()

    # Empty discovery still initializes all 6 standard role slots
    cid_empty = "conv-v460-empty"
    p_empty = cms.record_pre_invoke_snapshot(cid_empty, str(repo), home=str(home), mcp_dir=str(home / "no-mcp"))
    assert p_empty is not None
    d_empty = json.loads(Path(p_empty).read_text(encoding="utf-8"))
    assert set(d_empty["capabilities"]["by_role"].keys()) == set(cms.STANDARD_ROLES)
    assert all(ent["connected"] is False for ent in d_empty["capabilities"]["by_role"].values())

    sdir = _setup_synthetic_external_mcps(home, include_extra=True)
    monkeypatch.setenv("AGY_MCP_SCHEMA_DIR", str(sdir))
    cid = "conv-v460-cap"
    prompt_router.sync_active_keywords(cid, str(repo), "teamproject ulw-cheat", [str(repo)])
    out = cms.record_pre_invoke_snapshot(cid, str(repo), home=str(home), mcp_dir=str(sdir))
    assert out is not None

    # Successful load_skill populates loaded_skills; failed load_skill and search_skills do NOT
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(repo), "stepIdx": 1,
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "local-skills", "ToolName": "load_skill", "Arguments": {"name": "design-guide"}}},
        "toolResult": {"ok": True},
    }))
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(repo), "stepIdx": 2,
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "local-skills", "ToolName": "load_skill", "Arguments": {"name": "failed-skill"}}},
        "toolResult": {"ok": False, "error": "not found"},
    }))
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(repo), "stepIdx": 3,
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "local-skills", "ToolName": "search_skills", "Arguments": {"name": "search-only-skill"}}},
        "toolResult": {"ok": True},
    }))
    # Direct external mcp_* dispatch through hook_post_tool
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(repo), "stepIdx": 4,
        "toolCall": {"name": "mcp_local-mem_memory_recall", "args": {}},
        "toolResult": {"ok": True},
    }))
    # Cached server cannot be assigned an undiscovered role by tool name
    assert cms.record_post_tool_mcp(
        cid, str(repo), "call_mcp_tool",
        {"ServerName": "local-skills", "ToolName": "kb_search"},
        home=str(home), mcp_dir=str(sdir),
    ) is not None

    # Privacy-negative checks: GitLab, Stripe, overlength .. tail, embedded newline, query string
    assert cms._safe_ident("a" * 81) == ""
    assert cms._safe_rel_path("a" * 121) == ""
    for bad in (
        "glpat-1234567890abcdefghij",
        "sk_live_1234567890abcdefghij",
        "whsec_1234567890abcdefghij",
        "notes/foo\nbar.md",
        "notes/foo.md?token=abc",
        "a" * 118 + "/..",
    ):
        assert cms._safe_ident(bad) == "", f"_safe_ident leaked {bad!r}"
        assert cms._safe_rel_path(bad) == "", f"_safe_rel_path leaked {bad!r}"

    doc2 = json.loads(Path(out).read_text(encoding="utf-8"))
    assert doc2["capabilities"]["by_role"]["skill_catalog"]["loaded_skills"] == ["design-guide"]
    assert doc2["capabilities"]["by_role"]["skill_catalog"]["calls"] == 4
    assert doc2["capabilities"]["by_role"]["knowledge_base"]["calls"] == 0
    assert doc2["capabilities"]["by_role"]["external_memory"]["recall_count"] == 1


def test_v460_fail_closed_schemas_unreadable_and_stale_lock_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, surf, repo = tmp_path / "home", tmp_path / "surface", tmp_path / "repo"
    repo.mkdir()
    sdir = _setup_synthetic_external_mcps(home, include_extra=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))

    for case_name, raw_bytes in (
        ("truncated", b"{truncated json"),
        ("string-seq", json.dumps({"schemaVersion": 1, "seq": "90", "capabilities": {"by_role": {}, "recent_events": []}}).encode("utf-8")),
        ("future-schema", json.dumps({"schemaVersion": 99, "seq": 5, "capabilities": {"by_role": {}, "recent_events": []}}).encode("utf-8")),
        ("bad-utf8", b'{"schemaVersion":1,"seq":2,"bad":"\xff\xfe"}'),
    ):
        cid = f"conv-v460-{case_name}"
        target = Path(str(cms.surface_capabilities_path(cid)))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw_bytes)
        assert cms.record_pre_invoke_snapshot(cid, str(repo), home=str(home), mcp_dir=str(sdir)) is None
        assert target.read_bytes() == raw_bytes

    # Unknown top-level fields and unsanitized prior events are scrubbed on valid update
    cid_clean = "conv-v460-scrub"
    t_clean = Path(str(cms.surface_capabilities_path(cid_clean)))
    t_clean.parent.mkdir(parents=True, exist_ok=True)
    t_clean.write_text(json.dumps({
        "schemaVersion": 1, "seq": 4, "conv_id": cid_clean, "rogue_field": "secret",
        "capabilities": {
            "by_role": {},
            "recent_events": [{"ts": "2026-01-01T00:00:00Z", "role": "skill_catalog", "server": "glpat-abcdef1234567890", "tool": "load_skill", "ok": True}],
        },
    }), encoding="utf-8")
    assert cms.record_pre_invoke_snapshot(cid_clean, str(repo), home=str(home), mcp_dir=str(sdir)) is not None
    scrubbed = json.loads(t_clean.read_text(encoding="utf-8"))
    assert scrubbed["seq"] == 5
    assert "rogue_field" not in scrubbed
    assert scrubbed["capabilities"]["recent_events"] == []

    # PermissionError unreadable file fails closed
    cid_perm = "conv-v460-perm"
    t_perm = Path(str(cms.surface_capabilities_path(cid_perm)))
    t_perm.parent.mkdir(parents=True, exist_ok=True)
    t_perm.write_text('{"schemaVersion":1,"seq":7,"capabilities":{"by_role":{},"recent_events":[]}}\n', encoding="utf-8")
    monkeypatch.setattr(orch, "read_prev_mirror_checked", lambda _p: ("error", None))
    assert cms.record_pre_invoke_snapshot(cid_perm, str(repo), home=str(home), mcp_dir=str(sdir)) is None
    monkeypatch.undo()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))

    # Stale dead-PID lock dir is cleanly reclaimed
    lock_dir = tmp_path / "stale.lock"
    lock_dir.mkdir()
    (lock_dir / "owner.json").write_text(json.dumps({"pid": 99999999, "tid": 1, "token": "dead-tok", "ts": time.time() - 5.0}), encoding="utf-8")
    old_t = time.time() - 5.0
    os.utime(lock_dir, (old_t, old_t))
    assert orch.acquire_lock_dir(str(lock_dir), timeout=0.5) is True
    orch.release_lock_dir(str(lock_dir))
    assert not lock_dir.exists()


def test_v460_memfs_lifecycle_parity_and_statusline_edge_cases(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, surf, repo = tmp_path / "home", tmp_path / "surface", tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", str(repo)], check=True, capture_output=True)
    mem_home = tmp_path / "mem_home"
    sdir = _setup_synthetic_external_mcps(home, include_extra=False)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("OMO_HOME", str(home / ".omo"))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(mem_home))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("AGY_MCP_SCHEMA_DIR", str(sdir))
    snap_p = tmp_path / "statusline-last.json"
    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(snap_p))
    hook_state._READY_CONV_DIRS.clear()

    import omo_memory_bridge as mb  # noqa: PLC0415
    import omo_state_resume as resume  # noqa: PLC0415

    libs = mb._load_mem_libs()
    assert libs is not None
    ident = mb._resolve_active_identity(libs[0], str(repo), auto_create=True)
    assert ident is not None
    mem_repo, mem_rt = Path(str(ident["repo"])), Path(str(ident["runtime"]))
    (mem_repo / "system").mkdir(parents=True, exist_ok=True)
    (mem_repo / "system" / "persona.md").write_text("Test persona body\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(mem_repo), "add", "-A"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(mem_repo), "commit", "-m", "init", "--allow-empty"], check=True, capture_output=True, env={**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})

    # Fresh dream/state.json -> dream_overdue=False; old dream/state.json -> dream_overdue=True
    dream_p = mem_rt / "dream" / "state.json"
    dream_p.parent.mkdir(parents=True, exist_ok=True)
    dream_p.write_text(json.dumps({"lastDreamAt": datetime.datetime.now(datetime.timezone.utc).isoformat()}), encoding="utf-8")

    cid = "conv-v460-e2e"
    ledger_p = mem_rt / "recall" / "ledger" / f"{cid}.json"
    ledger_p.parent.mkdir(parents=True, exist_ok=True)
    ledger_p.write_text(json.dumps({"version": 1, "surfaced": {"notes/facts/2026-12.md": {"hash": "abc", "at": "2026-12-30T00:00:00Z"}, "bad\npath.md": {"hash": "def", "at": "2026-12-30T00:00:00Z"}}}), encoding="utf-8")
    # Default reflection threshold is 25: 20 steps -> reflection_due=False
    sp = resume.hook_state_path(cid)
    resume.save_hook_state(sp, {"memStepsSinceReflection": 20})

    hook_pre_invoke.process_pre_invoke({
        "conversationId": cid, "cwd": str(repo), "workspacePaths": [str(repo)],
        "lastUserInput": "mass-ulw-loop teamproject", "invocationNum": 0,
    })
    cap_path = Path(str(cms.surface_capabilities_path(cid)))
    doc = json.loads(cap_path.read_text(encoding="utf-8"))
    assert doc["memfs"]["enabled"] is True
    assert doc["memfs"]["steps_since_reflection"] == 21
    assert doc["memfs"]["reflection_due"] is False
    assert doc["memfs"]["dream_overdue"] is False
    assert doc["memfs"]["kibitz"] == {"surfaced_count": 1, "last_paths": ["notes/facts/2026-12.md"]}

    # Expired dream/state.json (48h ago) -> dream_overdue=True
    old_iso = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(hours=48)).isoformat()
    dream_p.write_text(json.dumps({"lastDreamAt": old_iso}), encoding="utf-8")
    snap_mem = cms.collect_memfs_snapshot(str(repo), cid, hook_state_dict={"memStepsSinceReflection": 25})
    assert snap_mem["reflection_due"] is True
    assert snap_mem["dream_overdue"] is True

    # Statusline summary handles normal, expired, and malformed payloads safely
    statusline_prefs.maybe_save_snapshot({"conversation_id": cid, "agent_state": "running", "cwd": str(repo)})
    snap = json.loads(snap_p.read_text(encoding="utf-8"))
    assert snap["omo_summary"]["compound_mode"] == "mass-ulw-loop"
    assert snap["omo_summary"]["kibitz_count"] == 1

    # Malformed non-string keywords + float overflow + dict-valued fields + unknown role in capabilities_memory.json
    cap_path.write_text(json.dumps({"schemaVersion": 1, "conv_id": cid, "seq": 1e309, "modes": {"keywords": [{"query": "bad"}, "ULW"], "goal_loop": {"bad": 1}, "compound_mode": {"bad": 2}}, "memfs": {"head_sha": {"bad": 3}, "system_tokens_est": True}, "capabilities": {"by_role": {"rogue_role": {"connected": True}, "skill_catalog": {"connected": True}}}}), encoding="utf-8")
    sum_mal = statusline_prefs._load_omo_summary(cid)
    assert sum_mal is not None and sum_mal["keywords"] == ["ULW"] and sum_mal["seq"] == 0 and sum_mal["memfs_tokens_est"] == 0
    assert sum_mal["goal_loop"] == "none" and sum_mal["compound_mode"] == "" and sum_mal["memfs_head"] == "" and sum_mal["active_cap_roles"] == ["skill_catalog"]

    # Expired active_keyword.json fallback returns None
    cap_path.unlink()
    ak_path = cap_path.parent / "active_keyword.json"
    ak_path.write_text(json.dumps({"keywords": "ULW", "items": ["ULW"], "ts": time.time() - 9999.0}), encoding="utf-8")
    assert statusline_prefs._load_omo_summary(cid) is None


def test_v460_round2_hardening_and_issue2_flutter_dart_node_test_verification(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import auto_goal_enforcer as age  # noqa: PLC0415
    import claim_cmd_classify as ccc  # noqa: PLC0415
    import hook_stop  # noqa: PLC0415
    import surface_guards as sg  # noqa: PLC0415

    monkeypatch.setattr(sg, "_is_exempt_write_path", lambda _p, _a="": False)

    # Issue #2: Flutter, Dart, and node --test commands classify into VERIFY_CATEGORIES
    assert "test" in ccc.classify_command("cd apps/mobile && flutter test --no-pub test/foo_test.dart")
    assert "lint" in ccc.classify_command("cd apps/mobile && flutter analyze")
    assert "lint" in ccc.classify_command("dart analyze lib/main.dart")
    assert "test" in ccc.classify_command("dart test")
    assert "lint" in ccc.classify_command("dart format --set-exit-if-changed lib/")
    assert "build" in ccc.classify_command("flutter build apk")
    assert "build" in ccc.classify_command("dart compile exe bin/app.dart")
    assert "test" in ccc.classify_command("node --test test/relay.test.mjs")

    surf, repo = tmp_path / "surf2", tmp_path / "mobile_repo"
    repo.mkdir()
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    hook_state._READY_CONV_DIRS.clear()
    cid = "conv-issue2-flutter"

    # Edit .dart file -> unverified_edits blocks Stop; passing flutter test clears it cleanly
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(repo), "stepIdx": 2,
        "toolCall": {"name": "edit_file", "args": {"Path": str(repo / "app.dart")}},
        "toolResult": {"ok": True},
    }))
    ev1 = hook_state.read_turn_state(cid, "edit_verify_state") or {}
    assert ev1["code_edit_step"] == 2 and ev1["last_verified_step"] == 0

    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(repo), "stepIdx": 5,
        "toolCall": {"name": "run_command", "args": {"CommandLine": "cd apps/mobile && flutter analyze && flutter test"}},
        "toolResult": {"exitCode": 0, "output": "No issues found! All tests passed!"},
    }))
    ev2 = hook_state.read_turn_state(cid, "edit_verify_state") or {}
    assert ev2["last_verified_step"] == 5

    # Manual explicit loop stop (paused with no internal pauseReason) does NOT re-seed G001 for same edit step
    cid_stop = "conv-issue2-manual-stop"
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_stop, "cwd": str(repo), "stepIdx": 4,
        "toolCall": {"name": "edit_file", "args": {"Path": str(repo / "b.dart")}},
        "toolResult": {"ok": True},
    }))
    monkeypatch.setattr(age.dori_handshake, "is_interactive_session", lambda _p=None: True)
    d1 = age.evaluate_auto_goal([str(repo)], cid_stop, {"conversationId": cid_stop}, "p:1:s:4:o:10:r:0", hook_stop.allow_continue, set())
    assert d1 and d1["decision"] == "continue"
    gp = repo / ".omo" / "ulw-loop" / cid_stop / "goals.json"
    gdoc = json.loads(gp.read_text(encoding="utf-8"))
    gdoc["driverStatus"] = "paused"
    gdoc.pop("pauseReason", None)
    gp.write_text(json.dumps(gdoc), encoding="utf-8")
    assert age.evaluate_auto_goal([str(repo)], cid_stop, {"conversationId": cid_stop}, "p:1:s:5:o:20:r:0", hook_stop.allow_continue, set()) is None

    # Round 2 hardening checks:
    # 1. Live lock (confirmed alive PID) is NEVER stolen even if older than 30s
    live_lock = tmp_path / "live.lock"
    live_lock.mkdir()
    (live_lock / "owner.json").write_text(json.dumps({"pid": 424242, "tid": 1, "token": "tok-live", "ts": time.time() - 60.0}), encoding="utf-8")
    old = time.time() - 60.0
    os.utime(live_lock, (old, old))
    import proc_liveness  # noqa: PLC0415

    monkeypatch.setattr(proc_liveness, "is_pid_alive", lambda _p: True)
    assert orch._try_reclaim_stale_lock(str(live_lock), stale_sec=30.0) is False
    assert live_lock.exists()

    # 2. Grammar-derived mass compound: ulw mass-loop and ulw--mass-loop
    for p in ("ulw mass-loop run", "ulw--mass-loop run"):
        kws = prompt_router.extract_active_keywords(p, cwd=str(repo))
        assert "MASS-ULW" in kws and "ULW-LOOP" in kws, (p, kws)
        routed = prompt_router.route_prompt(p, "conv-grammar", cwd=str(repo))
        assert routed and "agy-dag" in routed

    # 3. Trailing newline / double-slash / dot-segment rejected before strip; get_skill_metadata rejected; missing conversationId ignored
    assert cms._safe_ident("guide\n") == ""
    assert cms._safe_ident("a//b") == ""
    assert cms._safe_ident("a/./b") == ""
    assert cms._SKILL_LOAD_TOOL_RE.search("get_skill_metadata") is None
    assert cms._SKILL_LOAD_TOOL_RE.search("get_skill_status") is None
    assert cms._SKILL_LOAD_TOOL_RE.search("load_skill") is not None
    assert cms.surface_capabilities_path("default") is None
    assert cms.surface_capabilities_path("") is None

    # 4. List keywords with dict element + huge integer ts never leak or raise OverflowError
    cid_kw = "conv-kw-list"
    ak_dir = surf / hashlib.sha256(cid_kw.encode("utf-8")).hexdigest()[:24]
    ak_dir.mkdir(parents=True, exist_ok=True)
    (ak_dir / "active_keyword.json").write_text(json.dumps({"keywords": ["ULW", {"query": "bad"}, "TEAMMODE"], "ts": time.time()}), encoding="utf-8")
    sum_kw = statusline_prefs._load_omo_summary(cid_kw)
    assert sum_kw is not None and sum_kw["keywords"] == ["ULW", "TEAMMODE"]
    assert cms._ts_within_ttl(10**400, time.time()) is False
    assert statusline_prefs._ts_fresh(10**400, time.time()) is False

    # 5. Fresher active_keyword.json overlays stale capabilities_memory.json modes
    cap_p = ak_dir / "capabilities_memory.json"
    cap_p.write_text(json.dumps({"schemaVersion": 1, "seq": 2, "conv_id": cid_kw, "modes": {"keywords": ["OLD"], "armed": False, "goal_loop": "none", "compound_mode": ""}, "capabilities": {"by_role": {}, "recent_events": []}, "memfs": {}}), encoding="utf-8")
    past = time.time() - 10.0
    os.utime(cap_p, (past, past))
    sum_fresh = statusline_prefs._load_omo_summary(cid_kw)
    assert sum_fresh is not None and sum_fresh["keywords"] == ["ULW", "TEAMMODE"] and sum_fresh["seq"] == 2

    # Round 3 checks: matcher excludes built-in readonly LSP formatters, false verification rejected,
    # standalone ./.. and impossible timestamps rejected, unseparated mass*loop grammar, statusline.py OverflowError
    hooks_doc = json.loads((REPO_ROOT / "plugins" / "omo-native" / "hooks.json").read_text(encoding="utf-8"))
    post_m = hooks_doc["omo-native-post-tool"]["PostToolUse"][0]["matcher"]
    assert re.fullmatch(post_m, "mcp_omo-native_lsp_format_document") is None
    assert re.fullmatch(post_m, "mcp_local-skills_load_skill") is not None
    for non_ver in ("node app.js --test", "node --test --help", "flutter test --help", "dart format --output=none lib"):
        assert not any(c in ("test", "lint", "build", "typecheck") for c in ccc.classify_command(non_ver)), non_ver
    assert cms._safe_ident(".") == "" and cms._safe_ident("..") == ""
    assert cms._safe_iso_ts("2026-99-99T88:77:66Z") == "" and cms._safe_iso_ts("2026-01-01T00:00:00+09:00") == "" and cms._safe_iso_ts("2026-01-01T00:00:00Z\n") == ""
    for p in ("massulwloop go", "ulwmassloop go", "mulwloop go"):
        kws = prompt_router.extract_active_keywords(p, cwd=str(repo))
        assert "MASS-ULW" in kws and "ULW-LOOP" in kws, (p, kws)
    assert hook_post_tool._mcp_confirmed_ok({"_hook_result": "{}"}, "") is False
    assert hook_post_tool._mcp_confirmed_ok({"_hook_result": "[]"}, "") is False
    assert hook_post_tool._mcp_confirmed_ok({"_hook_result": '{"status":"pending"}'}, "") is False
    assert hook_post_tool._mcp_confirmed_ok({"_hook_result": '{"ok":true}'}, "") is True
    import statusline as sl_mod  # noqa: PLC0415

    huge_p = tmp_path / "huge_kw.json"
    huge_p.write_text(json.dumps({"keywords": "ULW", "ts": 10**400}), encoding="utf-8")
    assert sl_mod._read_kw_file(str(huge_p), time.time()) == (0.0, [])


def test_v460_round4_and_round5_hardening(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import argparse  # noqa: PLC0415
    import threading  # noqa: PLC0415
    import auto_goal_enforcer as age  # noqa: PLC0415
    import claim_cmd_classify as ccc  # noqa: PLC0415
    import hook_stop  # noqa: PLC0415
    import statusline as sl_mod  # noqa: PLC0415
    import statusline_omo as sl_omo  # noqa: PLC0415
    import surface_guards as sg  # noqa: PLC0415
    import ulw_loop_ops  # noqa: PLC0415

    # P1-1 & P2-4 & P2-5: Unified kernel .ctl lock guarantees mutual exclusion across threads, recovers from crashed .ctl files, and exercises OS lock helper cleanly
    race_lock = tmp_path / "race.lock"
    active_holders, max_holders, wins = 0, 0, 0
    mu = threading.Lock()

    def _worker() -> None:
        nonlocal active_holders, max_holders, wins
        for _ in range(5):
            if orch.acquire_lock_dir(str(race_lock), timeout=1.5):
                with mu:
                    active_holders += 1
                    max_holders = max(max_holders, active_holders)
                    wins += 1
                time.sleep(0.005)
                with mu:
                    active_holders -= 1
                orch.release_lock_dir(str(race_lock))

    threads = [threading.Thread(target=_worker) for _ in range(6)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert max_holders == 1 and wins == 30 and not race_lock.exists()
    # Pre-existing leftover .ctl file from a crashed process never blocks stale reclamation
    (tmp_path / "crash.lock.ctl").write_bytes(b"")
    crash_lock = tmp_path / "crash.lock"
    crash_lock.mkdir()
    old_t = time.time() - 60.0
    os.utime(crash_lock, (old_t, old_t))
    assert orch.acquire_lock_dir(str(crash_lock), timeout=0.5) is True
    orch.release_lock_dir(str(crash_lock))
    assert not crash_lock.exists()
    # Exercise Windows msvcrt branch explicitly without POSIX assumptions
    import types  # noqa: PLC0415

    nt_ops = []
    fake_msvcrt = types.SimpleNamespace(LK_NBLCK=1, LK_UNLCK=0, locking=lambda fd, mode, n: nt_ops.append((mode, n)))
    monkeypatch.setitem(sys.modules, "msvcrt", fake_msvcrt)
    monkeypatch.setattr(os, "name", "nt")
    nt_lock = tmp_path / "nt.lock"
    assert orch.acquire_lock_dir(str(nt_lock), timeout=0.5) is True
    orch.release_lock_dir(str(nt_lock))
    monkeypatch.undo()
    assert not nt_lock.exists() and (1, 1) in nt_ops and (0, 1) in nt_ops

    # P1-2, P1-3 & P2-1: Non-execution flags (including through wrappers & combined flags), verbose -v, and shell control flow (||, ||\n, |, ;, & # comment)
    for non_ver in (
        "pytest --help", "python3 -m pytest --version", "python3 -V -m pytest", "python3 -VV -m pytest", "python3 -IV -m pytest",
        "python3 -cpass -m pytest", "python3 --help -m pytest", "python3 -B /dev/null -m pytest", "python3 -m pytest --collect-only", "pytest --collectonly", "python3 -B -m pytest -s --markers", "pytest --funcargs", "pytest -qV", "pytest -qh", "pytest --cache-show=foo",
        "npm -v test", "npm --versions test", "npx -v pytest", "go test -n ./...", "go test --n ./...", "go test -n=true ./...", "go test -c=true ./...", "go test -list . ./...", "go test -test.list=. ./...", "cargo test --no-run", "node --test --version>/dev/null", 'node --test "--version">/dev/null',
        "env --help pytest", "command -v pytest", "bash -n -c 'flutter test'", "bash -o noexec -c 'flutter test'", "bash -D -c 'flutter test'", "bash /dev/null -c 'flutter test'", "make -n test", "make -sn test", "make --touch test",
        "cargo check --help", "node --test --v8-options /nonexistent/no.test.js", "node --test --completion-bash", "node -- --test",
        "pytest -V", "tsc -v", "true || node --test", "true || flutter test", "true || dart analyze",
        "flutter test || true", "true ||\n flutter test", "flutter test ||\n true",
        "node --test | tail -n 1", "dart analyze; echo done", "flutter test &", "flutter test & # async",
    ):
        assert not any(c in ("test", "lint", "build", "typecheck") for c in ccc.classify_command(non_ver)), non_ver
    for ok_cmd in ("go test -v ./...", "go test -short ./...", "go test -shuffle=on ./...", "ssh host go test -short ./...", "node --import node:fs --test /dev/null", "node --require node:fs --test /dev/null", "cargo test -v", "flutter test -v", "pytest -v", "pytest --trace-config -q", "python3 -IB -m pytest -v", "rm -f tmp || true; pytest -q", "cd app && flutter analyze && flutter test"):
        assert any(c in ("test", "lint") for c in ccc.classify_command(ok_cmd)), ok_cmd

    # P1-4 & P2-1: Contradictory shell outcomes never advance last_verified_step AND claim_receipt flags unconfirmed checks
    import claim_receipt as cr  # noqa: PLC0415

    surf = tmp_path / "surf_r5"
    repo = tmp_path / "repo_r5"
    repo.mkdir()
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setattr(sg, "_is_exempt_write_path", lambda _p, _a="": False)
    hook_state._READY_CONV_DIRS.clear()
    cid_sh = "conv-r5-shell"
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_sh, "cwd": str(repo), "stepIdx": 2,
        "toolCall": {"name": "edit_file", "args": {"Path": str(repo / "a.dart")}},
        "toolResult": {"ok": True},
    }))
    for bad_sh in (
        {"conversationId": cid_sh, "cwd": str(repo), "stepIdx": 3, "stillRunning": True, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}, "toolResult": {"exitCode": 0}},
        {"conversationId": cid_sh, "cwd": str(repo), "stepIdx": 4, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}, "toolResult": {"exitCode": 0}, "result": {"exitCode": 1}},
        {"conversationId": cid_sh, "cwd": str(repo), "stepIdx": 5, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}, "toolResult": {"exitCode": 0}, "result": {"output": [{"completed": False}]}},
        {"conversationId": cid_sh, "cwd": str(repo), "stepIdx": 6, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}, "toolResult": {"exitCode": 0}, "result": {"status": "refused"}},
        {"conversationId": cid_sh, "cwd": str(repo), "stepIdx": 7, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}, "toolResult": {"exitCode": 0}, "result": {"refused": True}},
    ):
        hook_post_tool.handle_post_tool(json.dumps(bad_sh))
    assert (hook_state.read_turn_state(cid_sh, "edit_verify_state") or {}).get("last_verified_step") == 0
    cid_pend = "conv-r6-pending-claim"
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_pend, "cwd": str(repo), "stepIdx": 2, "stillRunning": True, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}, "toolResult": {"exitCode": 0}}))
    assert cr.check_stop_claim({"conversationId": cid_pend, "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "Tests passed."}) is not None
    # P2-1 (R7): Transcript-only stillRunning:true stamps pending and blocks claim_receipt
    cid_tr_pend = "conv-r7-tr-pending"
    tr_pend = tmp_path / "tr_pend.jsonl"
    tr_pend.write_text(json.dumps({"step_index": 2, "type": "TOOL_RESULT", "content": '{"stillRunning": true}'}) + "\n", encoding="utf-8")
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_tr_pend, "cwd": str(repo), "stepIdx": 2, "transcriptPath": str(tr_pend), "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}}))
    assert cr.check_stop_claim({"conversationId": cid_tr_pend, "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "Tests passed."}) is not None

    # P1-1 & P1-2 (R7): release_lock_dir transient .ctl timeout auto-drains on next acquire_lock_dir without second release; unreadable owner.json fails closed
    retry_lock = tmp_path / "retry.lock"
    assert orch.acquire_lock_dir(str(retry_lock), timeout=0.5) is True
    real_ctl = orch._ctl_lock

    @orch.contextlib.contextmanager
    def _busy_once(lp: str, dl: float):
        yield False

    monkeypatch.setattr(orch, "_ctl_lock", _busy_once)
    orch.release_lock_dir(str(retry_lock))
    assert retry_lock.exists()
    monkeypatch.setattr(orch, "_ctl_lock", real_ctl)
    assert orch.acquire_lock_dir(str(retry_lock), timeout=0.5) is True
    orch.release_lock_dir(str(retry_lock))
    assert not retry_lock.exists()
    # P1-3 (R8): Long (>4096 char) transcript JSON keeps stillRunning/completed/refused/dryRun flags evaluated before truncation
    for idx_t, extra_kv in enumerate(({"stillRunning": True}, {"completed": False}, {"refused": True}, {"dryRun": True}, {"status": "skipped"}, {"content": ['{"refused": true}']}, {"result": [{"status": "refused"}]}, {"content": '[{"refused": true}]'}, {"result": {"content": [{"type": "text", "text": '{"exitCode": 1}'}]}}), start=1):
        cid_long = f"conv-r8-long-{idx_t}"
        tr_long = tmp_path / f"tr_long_{idx_t}.jsonl"
        tr_long.write_text(json.dumps({"step_index": 2, "type": "TOOL_RESULT", "content": json.dumps({"exitCode": 0, "stdout": "x" * 5000, **extra_kv})}) + "\n", encoding="utf-8")
        hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_long, "cwd": str(repo), "stepIdx": 2, "transcriptPath": str(tr_long), "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}}))
        assert (hook_state.read_turn_state(cid_long, "edit_verify_state") or {}).get("last_verified_step", 0) == 0
        assert cr.check_stop_claim({"conversationId": cid_long, "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "Tests passed."}) is not None
    # P1-2 & P2-2 (R12): Deep (>16) nested error fails closed AND unconfirmed {} / {"status":"completed"} blocks claim_receipt
    deep_env: dict = {"exitCode": 1}
    for _ in range(18):
        deep_env = {"result": deep_env}
    cid_deep = "conv-r12-deep"
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_deep, "cwd": str(repo), "stepIdx": 2, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}, "toolResult": {"exitCode": 0, "result": deep_env}}))
    assert (hook_state.read_turn_state(cid_deep, "edit_verify_state") or {}).get("last_verified_step", 0) == 0
    for idx_u, unconf in enumerate(({}, {"status": "completed"}), start=1):
        cid_u = f"conv-r12-unconf-{idx_u}"
        hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_u, "cwd": str(repo), "stepIdx": 2, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}, "toolResult": unconf}))
        assert cr.check_stop_claim({"conversationId": cid_u, "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "Tests passed."}) is not None
        tr_u = tmp_path / f"tr_unconf_{idx_u}.jsonl"
        tr_u.write_text(json.dumps({"step_index": 2, "type": "TOOL_RESULT", "content": json.dumps(unconf)}) + "\n", encoding="utf-8")
        cid_tu = f"conv-r13-tr-unconf-{idx_u}"
        hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_tu, "cwd": str(repo), "stepIdx": 2, "transcriptPath": str(tr_u), "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}}))
        assert cr.check_stop_claim({"conversationId": cid_tu, "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "Tests passed."}) is not None
    for idx_sf, sf_pay in enumerate((
        {"status": "completed", "toolResult": False},
        {"toolResult": {"exitCode": 0}, "result": False},
        {"toolResult": {"exitCode": 0, "result": False}},
    ), start=1):
        cid_sf = f"conv-r14-sf-{idx_sf}"
        hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_sf, "cwd": str(repo), "stepIdx": 2, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}, **sf_pay}))
        assert (hook_state.read_turn_state(cid_sf, "edit_verify_state") or {}).get("last_verified_step", 0) == 0
        assert cr.check_stop_claim({"conversationId": cid_sf, "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "Tests passed."}) is not None
    # P1-1 & P2-2 (R14): Transcript "false"/"null" rejected AND late transcript confirmation reconciles both ways
    for idx_tn, tval in enumerate(("false", "null"), start=1):
        tr_n = tmp_path / f"tr_sc_{idx_tn}.jsonl"
        tr_n.write_text(json.dumps({"step_index": 2, "type": "TOOL_RESULT", "status": "completed", "content": tval}) + "\n", encoding="utf-8")
        cid_tn = f"conv-r14-tr-{idx_tn}"
        hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_tn, "cwd": str(repo), "stepIdx": 2, "transcriptPath": str(tr_n), "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}}))
        assert (hook_state.read_turn_state(cid_tn, "edit_verify_state") or {}).get("last_verified_step", 0) == 0
        assert cr.check_stop_claim({"conversationId": cid_tn, "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "Tests passed."}) is not None
    cid_late_ok = "conv-r14-late-ok"
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_late_ok, "cwd": str(repo), "stepIdx": 2, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}, "toolResult": {}}))
    tr_ok = tmp_path / "tr_late_ok.jsonl"
    tr_ok.write_text(json.dumps({"step_index": 2, "type": "TOOL_RESULT", "content": '{"exitCode": 0}'}) + "\n", encoding="utf-8")
    assert cr.check_stop_claim({"conversationId": cid_late_ok, "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_ok), "finalModelOutput": "Tests passed."}) is None
    cid_late_empty = "conv-r14-late-empty"
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_late_empty, "cwd": str(repo), "stepIdx": 2, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}}))
    tr_emp = tmp_path / "tr_late_emp.jsonl"
    tr_emp.write_text(json.dumps({"step_index": 2, "type": "TOOL_RESULT", "content": "{}"}) + "\n", encoding="utf-8")
    assert cr.check_stop_claim({"conversationId": cid_late_empty, "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_emp), "finalModelOutput": "Tests passed."}) is not None
    # Round 15 regressions: P1-1..P2-3
    import claim_cmd_classify as cc  # noqa: PLC0415
    assert cc.classify_command('node --test --version&>/dev/null') == []
    assert cc.classify_command('node --test --ver"sion"') == []
    assert cc.classify_command('node -C dev --test /dev/null') == ["test"]
    assert cc.classify_command('go test -count=0 ./...') == []
    assert cc.classify_command('go test -count 0 ./...') == []
    assert cc.classify_command('go test -test.count=0 ./...') == []
    assert cc.classify_command('go test -count=1 ./...') == ["test"]
    assert cc.classify_command('go build -n ./...') == []
    assert cc.classify_command('go vet -n ./...') == []
    cid_nores = "conv-r15-nores"
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_nores, "cwd": str(repo), "stepIdx": 2, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}}))
    assert cr.check_stop_claim({"conversationId": cid_nores, "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "Tests passed."}) is not None
    cid_p21 = "conv-r15-pend-late"
    tr_p21 = tmp_path / "tr_p21.jsonl"
    tr_p21.write_text(json.dumps({"step_index": 2, "type": "TOOL_RESULT", "stillRunning": True}) + "\n", encoding="utf-8")
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_p21, "cwd": str(repo), "stepIdx": 1, "toolCall": {"name": "edit_file", "args": {"Path": str(repo / "lib" / "app.dart")}}}))
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_p21, "cwd": str(repo), "stepIdx": 2, "transcriptPath": str(tr_p21), "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}}))
    assert cr.check_stop_claim({"conversationId": cid_p21, "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_p21), "finalModelOutput": "Tests passed."}) is not None
    tr_p21.write_text(json.dumps({"step_index": 2, "type": "TOOL_RESULT", "exitCode": 0}) + "\n", encoding="utf-8")
    assert cr.check_stop_claim({"conversationId": cid_p21, "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_p21), "finalModelOutput": "Tests passed."}) is None
    assert hook_stop.evaluate_stop({"conversationId": cid_p21, "cwd": str(repo), "workspacePaths": [str(repo)], "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_p21), "finalModelOutput": "Done."}) == {}
    assert (hook_state.read_turn_state(cid_p21, "edit_verify_state") or {}).get("last_verified_step", 0) == 2
    # Round 16 regressions: tsc non-exec, go -count=00, unconfirmed run, late transcript bgTaskId, bare TOOL_CALL transcript
    assert cc.classify_command("tsc -b --dry") == []
    assert cc.classify_command("tsc -b -d") == []
    assert cc.classify_command("tsgo --build -d") == []
    assert cc.classify_command("tsc --showConfig") == []
    assert cc.classify_command("go test -count=00 ./...") == []
    assert cc.classify_command("go test -count 0x0 ./...") == []
    cid_run_u = "conv-r16-run-unconf"
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_run_u, "cwd": str(repo), "stepIdx": 1, "toolCall": {"name": "edit_file", "args": {"Path": str(repo / "lib" / "app.dart")}}}))
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_run_u, "cwd": str(repo), "stepIdx": 2, "toolCall": {"name": "run_command", "args": {"CommandLine": "python3 app.py"}}}))
    assert cr.check_stop_claim({"conversationId": cid_run_u, "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "It works as expected."}) is not None
    cid_lbg = "conv-r16-late-bg"
    tr_lbg = tmp_path / "tr_lbg.jsonl"
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_lbg, "cwd": str(repo), "stepIdx": 1, "toolCall": {"name": "edit_file", "args": {"Path": str(repo / "lib" / "app.dart")}}}))
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_lbg, "cwd": str(repo), "stepIdx": 2, "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}}))
    tr_lbg.write_text(
        json.dumps({"step_index": 2, "type": "TOOL_RESULT", "content": "Tool is running as a background task with task id: bg-r16-1"}) + "\n"
        + json.dumps({"step_index": 3, "type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": 'Task id "bg-r16-1" finished.\nCommand exited with code 0\n\nCommand output:\nok'}) + "\n",
        encoding="utf-8",
    )
    assert cr.check_stop_claim({"conversationId": cid_lbg, "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_lbg), "finalModelOutput": "Tests passed."}) is None
    assert hook_stop.evaluate_stop({"conversationId": cid_lbg, "cwd": str(repo), "workspacePaths": [str(repo)], "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_lbg), "finalModelOutput": "Done."}) == {}
    cid_btc = "conv-r16-bare-tc"
    tr_btc = tmp_path / "tr_btc.jsonl"
    tr_btc.write_text(json.dumps({"step_index": 2, "type": "TOOL_CALL", "name": "run_command", "args": {"CommandLine": "flutter test"}}) + "\n", encoding="utf-8")
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_btc, "cwd": str(repo), "stepIdx": 2, "transcriptPath": str(tr_btc), "toolCall": {"name": "run_command", "args": {"CommandLine": "flutter test"}}, "toolResult": {"exitCode": 0}}))
    assert cr.check_stop_claim({"conversationId": cid_btc, "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_btc), "finalModelOutput": "Tests passed."}) is None
    # P1-1 (R8): Malformed owner.json ({} or string pid) fails closed and never deletes unrelated files
    for bad_owner in ("{corrupt", "{}", '{"pid":"123","token":"t"}', '{"pid":4294967296,"token":"t"}'):
        bad_lock = tmp_path / f"bad_{abs(hash(bad_owner)) % 10000}.lock"
        bad_lock.mkdir(exist_ok=True)
        (bad_lock / "owner.json").write_text(bad_owner, encoding="utf-8")
        (bad_lock / "unrelated.txt").write_text("keep", encoding="utf-8")
        os.utime(bad_lock, (time.time() - 120.0, time.time() - 120.0))
        assert orch._try_reclaim_stale_lock(str(bad_lock), stale_sec=30.0) is False and (bad_lock / "unrelated.txt").exists()

    # P1-4 & P2-1: Mismatched or null convId rejected across active_keyword.json AND ultrawork_armed.json (hooks, prompt_router, statusline_omo, statusline_prefs)
    cid = "conv-THIS"
    cdir = surf / hashlib.sha256(cid.encode("utf-8")).hexdigest()[:24]
    cdir.mkdir(parents=True, exist_ok=True)
    for bad_cid in ("OTHER", None):
        (cdir / "active_keyword.json").write_text(json.dumps({"convId": bad_cid, "keywords": "ULW", "items": ["ULW"], "ts": time.time()}), encoding="utf-8")
        (cdir / "ultrawork_armed.json").write_text(json.dumps({"convId": bad_cid, "armed": True}), encoding="utf-8")
        assert cms._read_active_modes(cid)["keywords"] == [] and cms._read_active_modes(cid)["armed"] is False
        assert sl_mod._load_active_keywords({"conversation_id": cid}) == []
        assert statusline_prefs._load_omo_summary(cid) is None
        assert hook_state.read_turn_state(cid, "ultrawork_armed") is None
        prompt_router.sync_active_keywords(cid, str(repo), "hello", [str(repo)])
        repub = json.loads((cdir / "active_keyword.json").read_text(encoding="utf-8"))
        assert repub["armed"] is False and repub["items"] == []
        lines, _, _ = sl_omo.render_omo_with_phase({"conversation_id": cid, "cwd": str(repo)}, width=120, show_mem=False, anim_style="off")
        assert not any("ultraworking" in ln for ln in lines)

    # P2-2 & P2-3 (R6): Edit 4 -> auto-goal -> edit 5 -> internal pause -> manual paused stop -> interactive stop (even with deferral prose) stays None
    cid_p2 = "conv-p2-edit5-stop"
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_p2, "cwd": str(repo), "stepIdx": 4, "toolCall": {"name": "edit_file", "args": {"Path": str(repo / "x.py")}}, "toolResult": {"ok": True}}))
    monkeypatch.setattr(age.dori_handshake, "is_interactive_session", lambda _p=None: True)
    assert age.evaluate_auto_goal([str(repo)], cid_p2, {"conversationId": cid_p2}, "p:1:s:4:o:10:r:0", hook_stop.allow_continue, set()) is not None
    hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_p2, "cwd": str(repo), "stepIdx": 5, "toolCall": {"name": "edit_file", "args": {"Path": str(repo / "x.py")}}, "toolResult": {"ok": True}}))
    monkeypatch.setattr(age.dori_handshake, "is_interactive_session", lambda _p=None: False)
    assert age.evaluate_auto_goal([str(repo)], cid_p2, {"conversationId": cid_p2}, "p:1:s:5:o:15:r:0", hook_stop.allow_continue, set()) is None
    _, rc = ulw_loop_ops.cmd_stop(argparse.Namespace(cwd=str(repo), session=cid_p2, status="paused", reason="user stop"))
    assert rc == 0
    # Even when stop command's own PostToolUse advances work_sig to step 6, deferral prose does NOT resurrect G001
    monkeypatch.setattr(age.dori_handshake, "is_interactive_session", lambda _p=None: True)
    assert age.evaluate_auto_goal([str(repo)], cid_p2, {"conversationId": cid_p2, "finalModelOutput": "Remaining tests are pending. Would you like me to continue?"}, "p:1:s:6:o:20:r:1", hook_stop.allow_continue, set()) is None

    # P2-3 & P2-2 (R6): Unconfirmed / refused / exitCode:1 / scalar False / nested {"output":{"isError":false}} MCP calls rejected
    for raw_payload in (
        {"conversationId": cid, "cwd": str(repo), "stillRunning": True, "toolCall": {"name": "call_mcp_tool", "args": {}}, "toolResult": {"ok": True}},
        {"conversationId": cid, "cwd": str(repo), "isError": False, "toolCall": {"name": "call_mcp_tool", "args": {}}, "toolResult": {}},
        {"conversationId": cid, "cwd": str(repo), "toolCall": {"name": "call_mcp_tool", "args": {}}, "toolResult": False},
        {"conversationId": cid, "cwd": str(repo), "toolCall": {"name": "call_mcp_tool", "args": {}}, "toolResult": {"output": {"isError": False}}},
        {"conversationId": cid, "cwd": str(repo), "toolCall": {"name": "call_mcp_tool", "args": {}}, "toolResult": {"content": [{"type": "text", "text": '{"ok": false}'}]}},
        {"conversationId": cid, "cwd": str(repo), "toolCall": {"name": "call_mcp_tool", "args": {}}, "toolResult": {"status": "refused"}},
        {"conversationId": cid, "cwd": str(repo), "toolCall": {"name": "call_mcp_tool", "args": {}}, "toolResult": {"exitCode": 1}},
        {"conversationId": cid, "cwd": str(repo), "toolCall": {"name": "call_mcp_tool", "args": {}}, "toolResult": {"result": {"isError": False}}},
    ):
        inp = sg.payload_to_tool_input(raw_payload)
        nerr = hook_post_tool.normalize_tool_error(inp.tool_name, inp.args, inp.error)
        assert hook_post_tool._mcp_confirmed_ok(inp.args, nerr) is False, raw_payload
    ok_inp = sg.payload_to_tool_input({"conversationId": cid, "cwd": str(repo), "toolCall": {"name": "call_mcp_tool", "args": {}}, "toolResult": {"content": [{"type": "text", "text": "loaded skill body"}]}})
    assert hook_post_tool._mcp_confirmed_ok(ok_inp.args, hook_post_tool.normalize_tool_error(ok_inp.tool_name, ok_inp.args, ok_inp.error)) is True
