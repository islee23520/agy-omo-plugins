from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
for _p in (str(NATIVE_SCRIPTS), str(BUNDLE_SCRIPTS)):
    if _p not in sys.path:
        sys.path.append(_p)

import dori_handshake  # noqa: E402
import hook_session_start  # noqa: E402
import hook_state  # noqa: E402
import init_deep_advisor  # noqa: E402
import omo_comment_checker  # noqa: E402
import omo_memory_bridge  # noqa: E402
import omo_memory_core  # noqa: E402
import todo_resume  # noqa: E402


def _clear_non_interactive_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in (
        "DORI_LANE", "DORI_LANE_KEY", "DORI_LEAD_PANE", "FAP_DRIVERS_THREAD",
        "AGY_ACP", "AGY_CLI_DISABLE_AUTO_UPDATE", "AGY_NON_INTERACTIVE",
        "AGY_HEADLESS", "OMO_SUBAGENT", "CI",
    ):
        monkeypatch.delenv(key, raising=False)


def _isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_non_interactive_env(monkeypatch)
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(init_deep_advisor, "STATE_DIR", str(tmp_path / "init_deep_state"))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    monkeypatch.setenv("OMO_BUNDLE_SCRIPTS_DIR", str(BUNDLE_SCRIPTS))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "missing-omo.jsonc"))
    monkeypatch.delenv("OMO_COMMENT_CHECKER_BIN", raising=False)


def test_comment_checker_clean_edits_cached_once_and_new_slop_caught(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    src = tmp_path / "clean.py"
    src.write_text("x = 1\ny = 2\n", encoding="utf-8")

    calls = {"n": 0}
    real_check = omo_comment_checker.check_ai_slop_comments

    def _spy(*args, **kwargs):
        calls["n"] += 1
        return real_check(*args, **kwargs)

    monkeypatch.setattr(omo_comment_checker, "check_ai_slop_comments", _spy)

    for _ in range(4):
        assert omo_comment_checker.check_ai_slop_comments_once(
            "c-clean4", str(src), old_text="x = 1\n", new_text="x = 2\n"
        ) is None
    assert calls["n"] == 1

    # A new edit introducing slop on the same file has a new diff hash and is caught.
    hit = omo_comment_checker.check_ai_slop_comments_once(
        "c-clean4", str(src), old_text="x = 2\n", new_text="# Step 1: Initialize x\nx = 3\n"
    )
    assert hit is not None and "Step 1: Initialize x" in hit
    assert calls["n"] == 2

    # Repeating the exact same slop edit hits the cache without re-running.
    assert omo_comment_checker.check_ai_slop_comments_once(
        "c-clean4", str(src), old_text="x = 2\n", new_text="# Step 1: Initialize x\nx = 3\n"
    ) is None
    assert calls["n"] == 2


def test_comment_checker_diff_only_ignores_untouched_slop_docstrings_directives_and_strings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    src = tmp_path / "legacy.py"
    src.write_text(
        "# Step 1: Initialize legacy\n"
        "# Added old hack for compat\n"
        + "".join(f"v{i} = {i}\n" for i in range(40))
        + "y = 1\n",
        encoding="utf-8",
    )

    # Untouched slop on lines 1-2 must NOT fire when editing line 43.
    assert omo_comment_checker.check_ai_slop_comments(
        [str(src)], old_text="y = 1\n", new_text="y = 2\n"
    ) is None
    assert omo_comment_checker.check_ai_slop_comments(
        [str(src)], edit_pairs=[("y = 1\n", "y = 2\n")]
    ) is None

    # Docstrings, multiline strings, directives, and pre-existing kept comments produce 0 hits.
    safe_new = (
        'def helper():\n'
        '    """\n'
        '    # Step 1: Initialize docstring\n'
        '    """\n'
        "    alt = '''\n"
        "    # Step 1: Initialize single docstring\n"
        "    '''\n"
        '    lit = "# Step 1: Initialize string literal"\n'
        '    # noqa: F841\n'
        '    # type: ignore[assignment]\n'
        '    # pragma: no cover\n'
        '    # SAFETY: invariant verified\n'
        '    # SPDX-License-Identifier: MIT\n'
        '    # TODO(dev): refactor later\n'
        '    # FIXME(dev): handle edge\n'
        '    # Step 1: Initialize kept\n'
        '    return lit, alt\n'
    )
    assert omo_comment_checker.check_ai_slop_comments(
        [str(src)], old_text="    # Step 1: Initialize kept\n", new_text=safe_new
    ) is None

    # Newly added slop line produces 1 hit.
    hit = omo_comment_checker.check_ai_slop_comments(
        [str(src)], old_text="y = 2\n", new_text="# Step 1: Initialize x\ny = 3\n"
    )
    assert hit is not None and "Step 1: Initialize x" in hit
    assert "Initialize legacy" not in hit and "old hack" not in hit

    # Multi-edit `edit_pairs` catches slop added in a later pair.
    multi_hit = omo_comment_checker.check_ai_slop_comments(
        [str(src)], edit_pairs=[("a = 1\n", "a = 2\n"), ("b = 1\n", "# Step 1: Initialize x\nb = 2\n")]
    )
    assert multi_hit is not None and "Step 1: Initialize x" in multi_hit


def test_comment_checker_binary_opt_in_and_boilerplate_stripping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    fake_bin_dir = tmp_path / "bin"
    fake_bin_dir.mkdir()
    stub = tmp_path / "cc_stub.py"
    stub.write_text(
        "import sys\n"
        "sys.stderr.write(\n"
        "    'COMMENT/DOCSTRING DETECTED - IMMEDIATE ACTION REQUIRED\\n\\n'\n"
        "    'Your recent edit introduced unnecessary comments or docstrings.\\n\\n'\n"
        "    'PRIORITY-BASED ACTION GUIDELINES:\\n'\n"
        "    + '\\n'.join(f'{i}. Remove redundant commentary and keep code clean.' for i in range(1, 20))\n"
        "    + '\\n\\nDetected comments:\\n'\n"
        "    '- app.py:12: # Step 1: Initialize x\\n'\n"
        "    '- app.py:24: # Loop through items\\n'\n"
        "    '- app.py:36: # Return the result\\n'\n"
        "    '- app.py:48: # Added extra helper\\n'\n"
        ")\n"
        "sys.exit(2)\n",
        encoding="utf-8",
    )
    exe_name = "comment-checker.cmd" if os.name == "nt" else "comment-checker"
    wrapper = fake_bin_dir / exe_name
    if os.name == "nt":
        wrapper.write_text(f'@echo off\r\n"{sys.executable}" "{stub}" %*\r\n', encoding="utf-8")
    else:
        wrapper.write_text(f'#!/usr/bin/env sh\nexec "{sys.executable}" "{stub}" "$@"\n', encoding="utf-8")
        os.chmod(wrapper, 0o755)

    monkeypatch.setenv("PATH", str(fake_bin_dir) + os.pathsep + os.environ.get("PATH", ""))

    # Default config does NOT opt into external binary on PATH.
    assert omo_comment_checker.find_comment_checker_bin(cwd=str(tmp_path)) is None

    # Config opt-in `comment_checker.use_binary: true` enables discovery.
    cfg = tmp_path / "cc_opt_in.jsonc"
    cfg.write_text(json.dumps({"comment_checker": {"use_binary": True}}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg))
    found = omo_comment_checker.find_comment_checker_bin(cwd=str(tmp_path))
    assert found is not None and os.path.samefile(found, wrapper)

    src = tmp_path / "app.py"
    src.write_text("# Step 1: Initialize x\nx = 1\n", encoding="utf-8")
    msg = omo_comment_checker.check_ai_slop_comments([str(src)])
    assert msg is not None
    assert "COMMENT/DOCSTRING DETECTED" not in msg
    assert "PRIORITY-BASED ACTION GUIDELINES" not in msg
    assert "app.py:12: # Step 1: Initialize x" in msg
    assert "app.py:24: # Loop through items" in msg
    assert "app.py:36: # Return the result" in msg
    assert "app.py:48:" not in msg
    assert len(msg) <= 1300


def test_memory_enabled_false_hard_gates_projection_and_identity_creation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    cfg = tmp_path / "mem_off.jsonc"
    cfg.write_text(json.dumps({"memory": {"enabled": False}}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg))

    proj = tmp_path / "proj_off"
    (proj / ".git").mkdir(parents=True)
    state: dict = {}
    assert omo_memory_bridge.project_memfs(str(proj), state, False) is None
    assert omo_memory_bridge.collect_turn_memory(str(proj), "c-off", "hello", state, False) == []
    assert omo_memory_bridge.collect_memory_turn_signals(str(proj), "c-off", "hello", state, False) == []
    assert not (tmp_path / "omo-mem" / "agents").exists()


def _seed_rich_memory_repo(proj: Path) -> dict:
    (proj / ".git").mkdir(parents=True, exist_ok=True)
    ident = omo_memory_core.resolve_identity(cwd=str(proj))
    omo_memory_core.init_repo(ident)
    for i in range(8):
        omo_memory_core.mutate_memory(
            ident,
            "create",
            f"seed note {i}",
            file_path=f"notes/topic-{i}.md",
            description=f"Orbit topic {i}",
            file_text=f"Orbit service detail number {i}.\n",
        )
    omo_memory_core.mutate_memory(
        ident,
        "create",
        "seed agreement",
        file_path="system/agreements.md",
        description="Working agreements",
        file_text="- [abc12345] (global; since 2026-12-06; broken x3; status: needs-human) Always verify outputs\n",
    )
    return omo_memory_core.resolve_identity(cwd=str(proj))


def test_memory_auto_nudges_default_off_keeps_projection_recall_and_agreements(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    cfg = tmp_path / "mem_nudge_off.jsonc"
    cfg.write_text(json.dumps({"memory": {"enabled": True, "auto_nudges": False}}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg))
    proj = tmp_path / "proj_default_off"
    _seed_rich_memory_repo(proj)

    state: dict = {}
    all_msgs: list[str] = []
    for turn in range(1, 30):
        all_msgs.extend(
            omo_memory_bridge.collect_turn_memory(
                str(proj), "c-def-off", f"check orbit service detail {turn}", state, compacted=(turn == 29)
            )
        )
    joined = "\n".join(all_msgs)
    assert "<memory_metadata>" in joined
    assert "<recalled-memory" in joined
    assert "Agreement NEEDS-HUMAN (broken x3)" in joined
    assert "user turns since your last memory save" not in joined
    assert "Reflection trigger due" not in joined
    assert "Dream consolidation overdue" not in joined


def test_memory_auto_nudges_opt_in_cadence_empty_prompt_24h_cooldown_and_subagent_silence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    cfg = tmp_path / "mem_on.jsonc"
    cfg.write_text(
        json.dumps({
            "memory": {
                "auto_nudges": True,
                "nudge": {"enabled": True, "every_user_turns": 2},
                "reflection": {"enabled": True, "trigger": {"step_count": 3, "on_compaction": True}},
                "dream": {"enabled": True, "min_hours_between": 24},
            }
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg))
    proj = tmp_path / "proj_opt_in"
    ident = _seed_rich_memory_repo(proj)

    # Empty prompts and non-new-turn invocations must NOT increment counters or emit save/reflection nudges.
    st_empty: dict = {}
    for _ in range(6):
        out_e = "\n".join(omo_memory_bridge.collect_memory_turn_signals(str(proj), "s-empty", "   ", st_empty, False, is_new_turn=True))
        assert "user turns since your last memory save" not in out_e
        assert "Reflection trigger due" not in out_e
    for _ in range(6):
        out_mid = "\n".join(omo_memory_bridge.collect_memory_turn_signals(str(proj), "s-empty", "mid turn", st_empty, False, is_new_turn=False))
        assert "user turns since your last memory save" not in out_mid
        assert "Reflection trigger due" not in out_mid
    assert int(st_empty.get("memTurnsSinceSave") or 0) == 0
    assert int(st_empty.get("memStepsSinceReflection") or 0) == 0

    # Reset advised.json if created by empty prompt check (shouldn't matter, test subagent silence explicitly).
    adv_path = Path(ident["repo"]).parent / "advised.json"
    if adv_path.exists():
        adv_path.unlink()

    # Subagent sessions emit ZERO automatic nudges (save/reflection/dream).
    st_sub: dict = {}
    sub_msgs = "\n".join(
        "\n".join(omo_memory_bridge.collect_turn_memory(str(proj), "s-sub", f"sub prompt {i}", st_sub, compacted=(i == 4), is_new_turn=True, is_subagent=True))
        for i in range(1, 5)
    )
    assert "user turns since your last memory save" not in sub_msgs
    assert "Reflection trigger due" not in sub_msgs
    assert "Dream consolidation overdue" not in sub_msgs
    assert not adv_path.exists()

    # Root interactive session 1 triggers dream (writes advised.json), save nudge at turn 2, reflection at turn 3.
    st1: dict = {}
    m1 = "\n".join(omo_memory_bridge.collect_turn_memory(str(proj), "s-root-1", "prompt 1", st1, False, is_new_turn=True, is_subagent=False))
    assert "Dream consolidation overdue" in m1
    assert adv_path.is_file()
    m2 = "\n".join(omo_memory_bridge.collect_turn_memory(str(proj), "s-root-1", "prompt 2", st1, False, is_new_turn=True, is_subagent=False))
    assert "- 2 user turns since your last memory save." in m2
    m3 = "\n".join(omo_memory_bridge.collect_turn_memory(str(proj), "s-root-1", "prompt 3", st1, False, is_new_turn=True, is_subagent=False))
    assert "Reflection trigger due" in m3

    # Fresh session 2 in the SAME workspace within 24h must NOT re-nag dream.
    st2: dict = {}
    m_fresh = "\n".join(omo_memory_bridge.collect_turn_memory(str(proj), "s-root-2", "fresh session", st2, False, is_new_turn=True, is_subagent=False))
    assert "Dream consolidation overdue" not in m_fresh

    # Backdate identity-scoped advised.json by 25h -> fresh session 3 advises dream again.
    adv_path.write_text(json.dumps({"dream_ts": time.time() - 25 * 3600.0}), encoding="utf-8")
    st3: dict = {}
    m_after = "\n".join(omo_memory_bridge.collect_turn_memory(str(proj), "s-root-3", "next day session", st3, False, is_new_turn=True, is_subagent=False))
    assert "Dream consolidation overdue" in m_after


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    for cmd in (["git", "init"], ["git", "config", "user.email", "t@example.com"], ["git", "config", "user.name", "T"]):
        subprocess.run(cmd, cwd=str(repo), capture_output=True, check=True)


def test_session_start_subagent_startup_diet_suppresses_parent_noise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    repo = tmp_path / "ws"
    _init_git_repo(repo)
    (repo / "src").mkdir()
    for i in range(8):
        (repo / "src" / f"m{i}.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=str(repo), capture_output=True, check=True)
    subprocess.run(["git", "commit", "-m", "init"], cwd=str(repo), capture_output=True, check=True)

    # Create stale plan + parent interrupted todos.
    (repo / ".omo" / "plans").mkdir(parents=True)
    (repo / ".omo" / "plans" / "stale.md").write_text("# Plan\n- [ ] Task A\n", encoding="utf-8")
    todo_resume.persist_todos("parent-conv", json.dumps([{"title": "Parent unfinished step", "status": "in_progress"}]), cwd=str(repo))

    fake_dispatch = "[omo-native agent-matrix]\n[omo-native dispatch] Keep agy as Orchestrator.\n" + "\n".join(
        f"- cat-{i}: invoke_subagent(TypeName='cat-{i}')" for i in range(24)
    )
    monkeypatch.setattr(hook_session_start, "_build_agent_matrix_message", lambda: fake_dispatch)
    monkeypatch.setattr(hook_session_start, "_run_tool_updates_check", lambda: "[omo-native tool-updates] codex=0.180.0")
    monkeypatch.setattr(hook_session_start, "_run_plugin_self_update_check", lambda: "[omo-native plugin-version] agy-omo-plugins=4.0.0")

    def _run_ss(payload: dict) -> str:
        monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
        out = io.StringIO()
        monkeypatch.setattr(sys, "stdout", out)
        hook_session_start.main()
        parsed = json.loads(out.getvalue())
        steps = parsed.get("injectSteps") or []
        return "\n".join(s["systemMessage"]["systemMessage"] for s in steps)

    # Sanity check: interactive root session DOES get full startup messages.
    root_out = _run_ss({"conversationId": "root-conv", "cwd": str(repo), "workspacePaths": [str(repo)]})
    assert "[omo-native workspace-state]" in root_out and "stale.md" in root_out
    assert "[omo-native interrupted-todos]" in root_out
    assert "[omo-native init-deep-advisor]" in root_out
    assert "[omo-native dispatch]" in root_out
    assert "[omo-native tool-updates]" in root_out
    assert "[omo-native plugin-version]" in root_out

    # Subagent payloads and OMO_SUBAGENT=1 must suppress all parent/interactive/dispatch noise.
    subagent_cases = [
        ({"conversationId": "sub-1", "cwd": str(repo), "workspacePaths": [str(repo)], "isSubagent": True}, None),
        ({"conversationId": "sub-2", "cwd": str(repo), "workspacePaths": [str(repo)], "parentConversationId": "root-conv"}, None),
        ({"conversationId": "sub-3", "cwd": str(repo), "workspacePaths": [str(repo)], "nonInteractive": True}, None),
        ({"conversationId": "sub-4", "cwd": str(repo), "workspacePaths": [str(repo)]}, "1"),
    ]
    for payload, env_sub in subagent_cases:
        if env_sub:
            monkeypatch.setenv("OMO_SUBAGENT", env_sub)
        else:
            monkeypatch.delenv("OMO_SUBAGENT", raising=False)
        sub_out = _run_ss(payload)
        for forbidden in (
            "init-deep-advisor",
            "interrupted-todos",
            "stale.md",
            "workspace-state",
            "tool-updates",
            "plugin-version",
            "Dream consolidation overdue",
            "[omo-native dispatch]",
        ):
            assert forbidden not in sub_out, f"subagent payload {payload} leaked {forbidden!r}"

    # Verify composition with canonical `dori_handshake.is_subagent_session` when provided by T3.
    monkeypatch.delenv("OMO_SUBAGENT", raising=False)
    monkeypatch.setattr(dori_handshake, "is_subagent_session", lambda p: p.get("agentType") == "explore", raising=False)
    sub_via_canonical = _run_ss({"conversationId": "sub-5", "cwd": str(repo), "workspacePaths": [str(repo)], "agentType": "explore"})
    assert "[omo-native dispatch]" not in sub_via_canonical
    assert "interrupted-todos" not in sub_via_canonical
    assert "init-deep-advisor" not in sub_via_canonical


def test_acp_payload_only_never_emits_opt_in_auto_nudges(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hook_pre_invoke  # noqa: PLC0415

    _isolate(tmp_path, monkeypatch)
    monkeypatch.setattr(dori_handshake, "_PARENT_ARGV_CACHE", ())
    monkeypatch.setattr(hook_pre_invoke.resume, "hook_state_path", lambda cid: str(tmp_path / f"hs-{cid}.json"))
    cfg = tmp_path / "mem_acp_on.jsonc"
    cfg.write_text(
        json.dumps({
            "memory": {
                "auto_nudges": True,
                "nudge": {"enabled": True, "every_user_turns": 1},
                "reflection": {"enabled": True, "trigger": {"step_count": 1, "on_compaction": True}},
                "dream": {"enabled": True, "min_hours_between": 24},
            }
        }),
        encoding="utf-8",
    )
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg))
    proj = tmp_path / "proj_acp"
    ident = _seed_rich_memory_repo(proj)
    adv_path = Path(ident["repo"]).parent / "advised.json"
    if adv_path.exists():
        adv_path.unlink()

    # Payload-only ACP session (no AGY_ACP env var): projection works, but ZERO automatic nudges fire.
    acp_msgs: list[str] = []
    for turn in range(1, 4):
        out = hook_pre_invoke.process_pre_invoke({
            "conversationId": "c-acp-payload",
            "cwd": str(proj),
            "lastUserInput": f"acp turn {turn}",
            "initialNumSteps": turn,
            "clientName": "acp",
        })
        steps = out.get("injectSteps") or []
        acp_msgs.extend(s["systemMessage"]["systemMessage"] for s in steps)

    joined_acp = "\n".join(acp_msgs)
    assert "<memory_metadata>" in joined_acp
    assert "user turns since your last memory save" not in joined_acp
    assert "Reflection trigger due" not in joined_acp
    assert "Dream consolidation overdue" not in joined_acp
    assert not adv_path.exists()

    # Direct bridge calls with is_interactive=False also stay silent on auto-nudges.
    st_direct: dict = {}
    direct_out = "\n".join(
        omo_memory_bridge.collect_memory_turn_signals(
            str(proj), "c-acp-direct", "prompt", st_direct, compacted=True, is_new_turn=True, is_interactive=False
        )
    )
    assert "user turns since your last memory save" not in direct_out
    assert "Reflection trigger due" not in direct_out
    assert "Dream consolidation overdue" not in direct_out

    # Sanity check: same config WITHOUT clientName="acp" DOES emit opt-in auto-nudges.
    root_out = hook_pre_invoke.process_pre_invoke({
        "conversationId": "c-root-interactive",
        "cwd": str(proj),
        "lastUserInput": "interactive turn 1",
        "initialNumSteps": 1,
    })
    root_txt = "\n".join(s["systemMessage"]["systemMessage"] for s in (root_out.get("injectSteps") or []))
    assert "user turns since your last memory save" in root_txt
    assert "Reflection trigger due" in root_txt
    assert "Dream consolidation overdue" in root_txt
