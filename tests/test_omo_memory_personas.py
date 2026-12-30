from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))
if str(BUNDLE_SCRIPTS) not in sys.path:
    sys.path.append(str(BUNDLE_SCRIPTS))

import omo_memory_bridge  # noqa: E402
import omo_memory_core  # noqa: E402
import omo_memory_ops  # noqa: E402
import palace_diff_render  # noqa: E402


def test_record_fact_and_agreement_commit_to_git_and_reject_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    proj = tmp_path / "proj"
    proj.mkdir()
    ident = omo_memory_core.resolve_identity(cwd=str(proj))

    proj_fact = omo_memory_ops.record_fact(
        ident, scope="project", text="Service binds port 4321", date="2026-12-06", source="user", user_quote="yes"
    )
    assert proj_fact["ok"] is True
    assert proj_fact["file_path"] == "notes/facts/2026-12.md"

    person_fact = omo_memory_ops.record_fact(
        ident, scope="person", text="Prefers Korean summaries", date="2026-12-06", person={"name": "Alice", "aliases": ["Ali"]}
    )
    assert person_fact["ok"] is True
    assert person_fact["file_path"] == "people/alice/observations.md"
    assert omo_memory_core.people_info(ident, "Ali")["person"]["identity"] == "Alice"
    assert omo_memory_core.search_notes(ident, "4321")["count"] == 1

    with pytest.raises(omo_memory_core.MemoryError):
        omo_memory_ops.record_fact(ident, scope="project", text="token=sk-proj-secret1234567890abcdef")

    ag_new = omo_memory_ops.record_agreement(ident, "new", text="Never add Co-Authored-By", applies="global", date="2026-12-06")
    assert ag_new["ok"] is True and ag_new["count"] == 1
    ag_re = omo_memory_ops.record_agreement(ident, "reaffirm", agreement_id=str(ag_new["agreement_id"]), date="2026-12-06")
    assert ag_re["ok"] is True and ag_re["count"] == 2
    ag_text = (Path(ident["repo"]) / "system" / "agreements.md").read_text(encoding="utf-8")
    assert "count: 2" in ag_text


def test_audit_memfs_and_prepare_persona_run_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    proj = tmp_path / "proj"
    proj.mkdir()
    ident = omo_memory_core.resolve_identity(cwd=str(proj))
    omo_memory_core.init_repo(ident)
    repo = Path(ident["repo"])
    (repo / "notes" / "no-desc.md").parent.mkdir(parents=True, exist_ok=True)
    (repo / "notes" / "no-desc.md").write_text("# Orphan without frontmatter\nSee [[notes/missing-target]].\n", encoding="utf-8")
    (repo / "system" / "old.md").write_text("---\ndescription: \"old\"\nexpires: \"2020-01-01\"\n---\nStale\n", encoding="utf-8")

    tr = tmp_path / "transcript.jsonl"
    tr.write_text(
        json.dumps({"type": "USER_INPUT", "source": "USER", "content": "Remember to use pytest"}) + "\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Recorded."}) + "\n",
        encoding="utf-8",
    )

    prep = omo_memory_ops.prepare_persona_run(ident, persona="dream", cwd=str(proj), transcript_path=str(tr))
    assert prep["ok"] is True and prep["transcriptEntries"] == 2
    audit = json.loads(Path(str(prep["auditPath"])).read_text(encoding="utf-8"))
    assert audit["counts"].get("frontmatter_invalid", 0) >= 1
    assert audit["counts"].get("expired_system", 0) >= 1
    assert audit["counts"].get("link_dangling", 0) >= 1
    assert Path(str(prep["systemTokensPath"])).is_file()
    assert "$MEMORY_DIR=" in str(prep["personaContext"])
    assert "$DREAM_POLICY_PATH=" in str(prep["personaContext"])


def test_omo_memory_mcp_roundtrip_auto_init_and_palace_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    monkeypatch.setenv("OMO_BUNDLE_SCRIPTS_DIR", str(BUNDLE_SCRIPTS))
    git_proj = tmp_path / "git-repo"
    (git_proj / ".git").mkdir(parents=True)

    state: dict[str, str] = {}
    proj_xml = omo_memory_bridge.project_memfs(str(git_proj), state, False)
    assert proj_xml is not None and "<self>" in proj_xml and "<memory_metadata>" in proj_xml

    iso_env = dict(os.environ, HOME=str(tmp_path), OMO_MEMORY_HOME=str(tmp_path / "omo-mem"))
    mcp_script = str(BUNDLE_SCRIPTS / "omo_memory_mcp.py")
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "omo_memory_record_fact", "arguments": {"scope": "project", "text": "Palace indexed fact", "cwd": str(git_proj)}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "omo_memory_record_agreement", "arguments": {"action": "new", "text": "Verify real behavior", "cwd": str(git_proj)}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "omo_memory_prepare_run", "arguments": {"persona": "facts", "cwd": str(git_proj)}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-I", mcp_script],
        input="\n".join(json.dumps(r) for r in requests) + "\n",
        env=iso_env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0
    replies = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    tool_names = {t["name"] for t in replies[1]["result"]["tools"]}
    assert {"omo_memory_record_fact", "omo_memory_record_agreement", "omo_memory_prepare_run"}.issubset(tool_names)
    for idx in (2, 3, 4):
        assert not replies[idx]["result"].get("isError")

    monkeypatch.setattr(palace_diff_render, "HOME", str(tmp_path))
    mem_agent_repo = Path(omo_memory_core.resolve_identity(cwd=str(git_proj))["repo"])
    assert mem_agent_repo.is_dir()
    # Point palace discovery at the isolated memfs root
    (tmp_path / ".omo").mkdir(exist_ok=True)
    palace_link = tmp_path / ".omo" / "memory"
    if not palace_link.exists():
        palace_link.symlink_to(tmp_path / "omo-mem")
    palace = palace_diff_render.render_view("palace", cwd=str(git_proj), output_path=str(tmp_path / "palace.html"))
    assert palace["ok"] is True
    assert "Palace indexed fact" in (tmp_path / "palace.html").read_text(encoding="utf-8")


def test_kibitzer_auto_recall_dedupes_across_turns_and_nudge_mcp_validates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hook_pre_invoke  # noqa: PLC0415
    import hook_state  # noqa: PLC0415
    import omo_memory_mcp  # noqa: PLC0415

    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    monkeypatch.setenv("OMO_BUNDLE_SCRIPTS_DIR", str(BUNDLE_SCRIPTS))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "missing-omo.jsonc"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(hook_pre_invoke.resume, "hook_state_path", lambda cid: str(tmp_path / f"hs-{cid}.json"))
    git_proj = tmp_path / "proj"
    (git_proj / ".git").mkdir(parents=True)
    ident = omo_memory_core.resolve_identity(cwd=str(git_proj))
    omo_memory_core.init_repo(ident)
    omo_memory_core.mutate_memory(
        ident,
        "create",
        "add deploy rule",
        file_path="reference/deploy-rule.md",
        description="Worktree rebase rule while child writes",
        file_text="Never rebase worktree while child task is writing; queue until child completes.",
    )
    omo_memory_core.mutate_memory(
        ident,
        "create",
        "add port note",
        file_path="reference/orbit-port.md",
        description="Custom orbit debug port",
        file_text="The orbit daemon listens on port 7741 by default.",
    )

    # 1) Kibitzer auto-recall with Korean prompt -> Korean disclaimer, then dedupes on turn 2
    p1 = {
        "conversationId": "conv-kibitz-1",
        "cwd": str(git_proj),
        "lastUserInput": "worktree rebase 규칙 확인해줘",
        "initialNumSteps": 1,
    }
    res1 = hook_pre_invoke.process_pre_invoke(p1)
    msg1 = res1["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert '<recalled-memory source="[[reference/deploy-rule.md]]">' in msg1
    assert "백그라운드 메모리 조언자 키비처가 짚어준 저장 메모입니다" in msg1

    p2 = {
        "conversationId": "conv-kibitz-1",
        "cwd": str(git_proj),
        "lastUserInput": "worktree rebase 다시 체크해",
        "initialNumSteps": 2,
    }
    res2 = hook_pre_invoke.process_pre_invoke(p2)
    msg2 = res2["injectSteps"][0]["systemMessage"]["systemMessage"] if res2.get("injectSteps") else ""
    assert '<recalled-memory source="[[reference/deploy-rule.md]]">' not in msg2

    # 2) omo_memory_nudge MCP validation & pending queue drain
    bad_calls = [
        {"path": "system/human.md", "hint": "The system note records user preference.", "cwd": str(git_proj), "session_id": "conv-kibitz-1"},
        {"path": "reference/orbit-port.md", "hint": "Do not forget port 7741.", "cwd": str(git_proj), "session_id": "conv-kibitz-1"},
        {"path": "reference/orbit-port.md", "hint": "line1\nline2", "cwd": str(git_proj), "session_id": "conv-kibitz-1"},
        {"path": "reference/orbit-port.md", "hint": "x" * 201, "cwd": str(git_proj), "session_id": "conv-kibitz-1"},
        {"path": "reference/orbit-port.md", "hint": "token=sk-proj-secret1234567890abcdef", "cwd": str(git_proj), "session_id": "conv-kibitz-1"},
    ]
    for bad in bad_calls:
        reply = omo_memory_mcp.handle_message({"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "omo_memory_nudge", "arguments": bad}})
        assert reply["isError"] is True

    good = {"path": "reference/orbit-port.md", "hint": "The orbit note records that the daemon binds port 7741.", "cwd": str(git_proj), "session_id": "conv-kibitz-1"}
    good_reply = omo_memory_mcp.handle_message({"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "omo_memory_nudge", "arguments": good}})
    assert not good_reply.get("isError")

    p3 = {
        "conversationId": "conv-kibitz-1",
        "cwd": str(git_proj),
        "lastUserInput": "hello there",
        "initialNumSteps": 3,
    }
    res3 = hook_pre_invoke.process_pre_invoke(p3)
    msg3 = res3["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert '<recalled-memory source="[[reference/orbit-port.md]]">' in msg3
    assert "Kibitzer, a background memory advisor" in msg3


def test_usage_ledgers_save_nudge_needs_human_and_sleeptime_signals(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for key in ("DORI_LANE", "DORI_LANE_KEY", "DORI_LEAD_PANE", "FAP_DRIVERS_THREAD", "AGY_ACP", "AGY_CLI_DISABLE_AUTO_UPDATE", "AGY_NON_INTERACTIVE", "AGY_HEADLESS", "OMO_SUBAGENT", "CI"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    monkeypatch.setenv("OMO_BUNDLE_SCRIPTS_DIR", str(BUNDLE_SCRIPTS))
    cfg = tmp_path / "omo.jsonc"
    cfg.write_text(
        json.dumps({"memory": {"nudge": {"enabled": True, "every_user_turns": 3}, "reflection": {"enabled": True, "trigger": {"step_count": 25, "on_compaction": True}}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg))

    git_proj = tmp_path / "proj2"
    (git_proj / ".git").mkdir(parents=True)
    ident = omo_memory_core.resolve_identity(cwd=str(git_proj))
    omo_memory_core.init_repo(ident)
    omo_memory_core.mutate_memory(ident, "create", "add note", file_path="notes/guide.md", description="Guide", file_text="Follow real tests.")
    omo_memory_core.mutate_memory(
        ident,
        "create",
        "needs-human agreement",
        file_path="system/agreements.md",
        description="Working agreements",
        file_text="- [deadbeef] (global; since 2026-12-06; broken x3; status: needs-human) Never skip tests before push",
    )

    # Real usage tracking via read_note & track_memfs_file_read
    omo_memory_core.read_note(ident, "notes/guide.md")
    skill_path = Path(ident["repo"]) / "skills" / "memory-discipline" / "SKILL.md"
    omo_memory_bridge.track_memfs_file_read(str(git_proj), str(skill_path))
    prep = omo_memory_ops.prepare_persona_run(ident, persona="dream", cwd=str(git_proj))
    mem_usage = json.loads(Path(str(prep["memoryUsagePath"])).read_text(encoding="utf-8"))
    sk_usage = json.loads(Path(str(prep["skillsUsagePath"])).read_text(encoding="utf-8"))
    dream_state = json.loads(Path(ident["runtime"]) .joinpath("dream", "state.json").read_text(encoding="utf-8"))
    assert mem_usage["notes/guide.md"]["count"] == 1
    assert sk_usage["memory-discipline"]["count"] == 1
    assert dream_state.get("lastDreamAt")

    # Explicit opt-out (`memory.auto_nudges: false`): NEEDS-HUMAN stays active, automatic nudges stay OFF.
    cfg.write_text(json.dumps({"memory": {"auto_nudges": False}}), encoding="utf-8")
    st_def: dict[str, str | int | bool] = {}
    def_msgs = "\n".join(
        "\n".join(omo_memory_bridge.collect_memory_turn_signals(str(git_proj), "s-def", f"turn {i}", st_def, compacted=(i == 4)))
        for i in range(1, 5)
    )
    assert "Agreement NEEDS-HUMAN (broken x3)" in def_msgs
    assert "user turns since your last memory save" not in def_msgs
    assert "Reflection trigger due" not in def_msgs

    # Default / enabled config: Turn 1..3 save nudge every 3 turns, reflection & facts advisories on compaction.
    cfg.write_text(
        json.dumps({"memory": {"enabled": True, "nudge": {"enabled": True, "every_user_turns": 3}, "reflection": {"enabled": True, "trigger": {"step_count": 25, "on_compaction": True}}}}),
        encoding="utf-8",
    )
    state: dict[str, str | int | bool] = {}
    s1 = "\n".join(omo_memory_bridge.collect_memory_turn_signals(str(git_proj), "s-sig", "turn 1", state, False))
    assert "Agreement NEEDS-HUMAN (broken x3)" in s1
    s2 = "\n".join(omo_memory_bridge.collect_memory_turn_signals(str(git_proj), "s-sig", "turn 2", state, False))
    assert "user turns since your last memory save" not in s2
    s3 = "\n".join(omo_memory_bridge.collect_memory_turn_signals(str(git_proj), "s-sig", "turn 3", state, False))
    assert "- 3 user turns since your last memory save." in s3
    s4 = "\n".join(omo_memory_bridge.collect_memory_turn_signals(str(git_proj), "s-sig", "turn 4", state, True))
    assert "[omo-native memory-lifecycle] Reflection trigger due" in s4

    # Markdown tables and seed skills/memory-discipline/SKILL.md are excluded from casual lexical recall
    import omo_memory_recall  # noqa: PLC0415

    hint = omo_memory_recall._build_hint({"description": "Clean fallback"}, "| Col A | Col B |\n| --- | --- |\nReal rule statement.", ["rule"], False)
    assert "| Col A" not in hint and "Real rule statement" in hint
    noisy = "\n".join(omo_memory_recall.collect_recalled_memories(ident, "s-noise", "remember write facts skills", max_items=3))
    assert "memory-discipline/SKILL.md" not in noisy
    explicit = "\n".join(omo_memory_recall.collect_recalled_memories(ident, "s-explicit", "check memory-discipline skill note", max_items=3))
    assert "memory-discipline/SKILL.md" in explicit


def test_omo_memory_mcp_parameter_aliases_and_long_agreement_text(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import omo_memory_mcp  # noqa: PLC0415

    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    proj = tmp_path / "alias-proj"
    (proj / ".git").mkdir(parents=True)

    # 1. omo_memory_record_fact accepts `fact` alias instead of `text`
    res_fact = omo_memory_mcp.handle_call("omo_memory_record_fact", {"scope": "project", "fact": "Alias port 9090 bound.", "date": "2026-12-10", "cwd": str(proj)})
    assert res_fact["ok"] is True and res_fact["file_path"] == "notes/facts/2026-12.md"

    # 2. omo_memory_read accepts `path` alias instead of `file_path`
    res_read = omo_memory_mcp.handle_call("omo_memory_read", {"path": "notes/facts/2026-12.md", "cwd": str(proj)})
    assert "Alias port 9090 bound." in res_read["content"]

    # 3. omo_memory_record_agreement accepts `agreement`/`scope` aliases and multi-clause text > 240 chars
    long_rule = "Standing Session Rules: " + "; ".join(f"({i}) Always verify gateway and emulator parity end-to-end before merge" for i in range(1, 7))
    assert len(long_rule) > 240
    res_agr = omo_memory_mcp.handle_call("omo_memory_record_agreement", {"agreement": long_rule, "scope": "project", "cwd": str(proj)})
    assert res_agr["ok"] is True

    # 4. omo_memory accepts `action: "status"` and `action: "read"` with `path`
    res_st = omo_memory_mcp.handle_call("omo_memory", {"action": "status", "cwd": str(proj)})
    assert res_st["initialized"] is True and res_st["total_notes"] >= 1
    res_r2 = omo_memory_mcp.handle_call("omo_memory", {"action": "read", "path": "notes/facts/2026-12.md", "cwd": str(proj)})
    assert "Alias port 9090 bound." in res_r2["content"]

    # 5. omo_memory_nudge accepts `file_path` alias instead of `path`
    res_ndg = omo_memory_mcp.handle_call("omo_memory_nudge", {"file_path": "notes/facts/2026-12.md", "hint": "Alias port 9090 is recorded in project facts.", "session_id": "s-alias", "cwd": str(proj)})
    assert res_ndg["ok"] is True


def test_omo_memory_mcp_standalone_without_omo_ai_and_runner_missing_bundle(tmp_path: Path) -> None:
    mem_home = tmp_path / "isolated-mem"
    work = tmp_path / "work"
    work.mkdir()
    iso_env = dict(
        os.environ,
        HOME=str(tmp_path),
        OMO_HOME=str(tmp_path / ".omo"),
        OMO_MEMORY_HOME=str(mem_home),
        OMO_AI_ROOT="/nonexistent",
    )
    iso_env.pop("OMO_CONFIG_PATH", None)
    iso_env.pop("AGY_OMO_CONFIG_PATH", None)

    mcp_script = str(BUNDLE_SCRIPTS / "omo_memory_mcp.py")
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "omo_memory_status", "arguments": {"cwd": str(work)}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", mcp_script],
        input="\n".join(json.dumps(r) for r in requests) + "\n",
        env=iso_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    replies = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert len(replies) == 3
    assert "serverInfo" in replies[0]["result"]
    tool_names = {t["name"] for t in replies[1]["result"]["tools"]}
    assert "omo_memory_status" in tool_names
    assert not replies[2]["result"].get("isError")
    status_payload = json.loads(replies[2]["result"]["content"][0]["text"])
    assert status_payload["initialized"] is False
    assert str(mem_home) in str(status_payload["repo"])

    runner_script = str(NATIVE_SCRIPTS / "omo_memory_runner.py")
    missing_env = dict(iso_env, OMO_BUNDLE_SCRIPTS_DIR=str(tmp_path / "missing-bundle-scripts"))
    miss = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", runner_script, "status", "--cwd", str(work)],
        env=missing_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    assert miss.returncode == 1
    miss_json = json.loads(miss.stdout)
    assert miss_json["ok"] is False
    assert miss_json["reason"] == "missing_bundle_scripts"

    ok_env = dict(iso_env, OMO_BUNDLE_SCRIPTS_DIR=str(BUNDLE_SCRIPTS))
    ok_run = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", runner_script, "status", "--cwd", str(work)],
        env=ok_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    assert ok_run.returncode == 0, ok_run.stderr
    ok_json = json.loads(ok_run.stdout)
    assert ok_json["initialized"] is False
    assert str(mem_home) in str(ok_json["repo"])
