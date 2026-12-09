from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import claim_receipt  # noqa: E402
import hook_post_tool  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_pre_tool  # noqa: E402
import hook_state  # noqa: E402
import hook_stop  # noqa: E402
import mcp_stdio_proxy  # noqa: E402
import omo_config  # noqa: E402
import omo_state_resume  # noqa: E402
import prompt_router  # noqa: E402
import shell_safety  # noqa: E402


def _isolate_surface(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import tempfile

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "sys_tmp"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(omo_state_resume, "hook_state_path", lambda cid: str(tmp_path / f"{cid}.state.json"))


def test_mcp_stdio_proxy_filters_notifications_null_id_errors_and_invalid_tools(tmp_path: Path) -> None:
    assert mcp_stdio_proxy.should_forward_client_line(b'{"jsonrpc":"2.0","method":"notifications/initialized"}\n', True)
    assert not mcp_stdio_proxy.should_forward_client_line(b'{"jsonrpc":"2.0","method":"notifications/roots/list_changed"}\n', True)
    assert mcp_stdio_proxy.should_forward_client_line(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n', True)

    null_err = b'{"jsonrpc":"2.0","id":null,"error":{"code":-32601,"message":"Method not found"}}\n'
    assert mcp_stdio_proxy.filter_server_line(null_err, drop_null_id_errors=True) is None

    tools_resp = json.dumps({
        "jsonrpc": "2.0",
        "id": 2,
        "result": {
            "tools": [
                {"name": "desktop_click", "description": "ok"},
                {"name": "desktop_$/cancel", "description": "invalid chars"},
                {"name": "a" * 50, "description": "too long with prefix"},
            ]
        },
    }).encode("utf-8") + b"\n"
    filtered = mcp_stdio_proxy.filter_server_line(tools_resp, server_prefix="omo-native_computer")
    assert filtered is not None
    parsed = json.loads(filtered.decode("utf-8"))
    assert [t["name"] for t in parsed["result"]["tools"]] == ["desktop_click"]

    # End-to-end subprocess proxy test with a child that emits id:null errors and invalid tool names
    fake_server = tmp_path / "fake_mcp.py"
    fake_server.write_text(
        "import json, sys\n"
        "for raw in sys.stdin:\n"
        "    m = json.loads(raw)\n"
        "    if 'id' not in m:\n"
        "        if m.get('method') != 'notifications/initialized':\n"
        "            sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':None,'error':{'code':-32601,'message':'bad'}}) + '\\n')\n"
        "            sys.stdout.flush()\n"
        "        continue\n"
        "    if m['method'] == 'tools/list':\n"
        "        res = {'tools': [{'name': 'good_tool'}, {'name': 'desktop_$/cancel'}]}\n"
        "    else:\n"
        "        res = {'ok': True}\n"
        "    sys.stdout.write(json.dumps({'jsonrpc':'2.0','id':m['id'],'result':res}) + '\\n')\n"
        "    sys.stdout.flush()\n",
        encoding="utf-8",
    )
    runner = tmp_path / "run_proxy.py"
    runner.write_text(
        f"import sys; sys.path.insert(0, {str(NATIVE_SCRIPTS)!r})\n"
        "import mcp_stdio_proxy\n"
        f"sys.exit(mcp_stdio_proxy.run_stdio_proxy([sys.executable, {str(fake_server)!r}], drop_unknown_notifications=True, drop_null_id_errors=True, server_prefix='omo-native_computer'))\n",
        encoding="utf-8",
    )
    inp = "\n".join(json.dumps(x) for x in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "method": "notifications/roots/list_changed"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]) + "\n"
    proc = subprocess.run([sys.executable, str(runner)], input=inp, capture_output=True, text=True, timeout=8)
    assert proc.returncode == 0
    out_objs = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert len(out_objs) == 2
    assert all(obj.get("id") is not None for obj in out_objs)
    assert [t["name"] for t in out_objs[1]["result"]["tools"]] == ["good_tool"]


def test_live_mcp_launchers_survive_roots_notification_and_emit_valid_tool_names() -> None:
    checks = [
        ("omo-bundle_ast-grep", BUNDLE_SCRIPTS / "ast_grep_mcp.py"),
        ("omo-native_lsp", NATIVE_SCRIPTS / "lsp_mcp.py"),
        ("omo-native_computer", NATIVE_SCRIPTS / "computer_use_mcp.py"),
    ]
    inp = "\n".join(json.dumps(x) for x in [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18", "capabilities": {"roots": {"listChanged": True}}, "clientInfo": {"name": "test", "version": "1.0"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "method": "notifications/roots/list_changed"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]) + "\n"
    for server_prefix, script in checks:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-I", str(script)],
            input=inp,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert proc.returncode == 0, f"{server_prefix} failed: {proc.stderr}"
        objs = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        assert all(not (o.get("id") is None and "error" in o) for o in objs), f"{server_prefix} emitted id:null error: {objs}"
        tools_msg = next((o for o in objs if o.get("id") == 2), None)
        assert tools_msg is not None
        tools = (tools_msg.get("result") or {}).get("tools") or []
        assert len(tools) >= 1
        for t in tools:
            full = f"mcp_{server_prefix}_{t['name']}"
            assert re.match(r"^[a-zA-Z0-9_-]{1,64}$", full), f"invalid tool name: {full}"


def test_pre_invoke_compaction_detects_real_agy_checkpoint_and_ignores_tool_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    tr = tmp_path / "transcript.jsonl"
    # Tool output mentioning COMPACTION and Context compacted MUST NOT false-trigger
    tr.write_text(
        json.dumps({"step_index": 5, "source": "MODEL", "type": "GENERIC", "content": "grep COMPACTION Context compacted"}) + "\n",
        encoding="utf-8",
    )
    state: dict[str, object] = {}
    assert hook_pre_invoke._detect_compaction(str(tr), state) is False

    # Real agy CHECKPOINT compaction record MUST trigger exactly once per step_index
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 364, "source": "SYSTEM", "type": "CHECKPOINT", "status": "DONE", "content": "# Resuming from a compaction\nSummary..."}) + "\n")
    assert hook_pre_invoke._detect_compaction(str(tr), state) is True
    assert hook_pre_invoke._detect_compaction(str(tr), state) is False

    # Another subsequent CHECKPOINT at a higher step_index triggers again
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 720, "source": "SYSTEM", "type": "CHECKPOINT", "status": "DONE", "content": "# Resuming from a compaction\nSummary 2..."}) + "\n")
    assert hook_pre_invoke._detect_compaction(str(tr), state) is True


def test_pre_invoke_zero_based_invocation_num_gating_and_reload_dedup(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()

    # Turn 1 invocation 0 fires /doctor; invocation 1 in same turn does not double-fire
    out1 = hook_pre_invoke.process_pre_invoke({"conversationId": "c-inv", "cwd": str(repo), "lastUserInput": "/doctor", "invocationNum": 0, "initialNumSteps": 1})
    assert "injectSteps" in out1 and "/doctor" in out1["injectSteps"][0]["systemMessage"]["systemMessage"]
    out1_followup = hook_pre_invoke.process_pre_invoke({"conversationId": "c-inv", "cwd": str(repo), "lastUserInput": "/doctor", "invocationNum": 1, "initialNumSteps": 3})
    assert out1_followup == {}

    # Turn 2 invocation 0 with the SAME prompt `/doctor` at higher initialNumSteps MUST fire again
    out2 = hook_pre_invoke.process_pre_invoke({"conversationId": "c-inv", "cwd": str(repo), "lastUserInput": "/doctor", "invocationNum": 0, "initialNumSteps": 5})
    assert "injectSteps" in out2 and "/doctor" in out2["injectSteps"][0]["systemMessage"]["systemMessage"]

    # /reload fires at invocationNum=0 and MUST NOT double-fire at invocationNum=1
    rel0 = hook_pre_invoke.process_pre_invoke({"conversationId": "c-rel", "cwd": str(repo), "lastUserInput": "/reload", "invocationNum": 0, "initialNumSteps": 1})
    assert "injectSteps" in rel0 and "[omo-native /reload]" in rel0["injectSteps"][0]["systemMessage"]["systemMessage"]
    rel1 = hook_pre_invoke.process_pre_invoke({"conversationId": "c-rel", "cwd": str(repo), "lastUserInput": "/reload", "invocationNum": 1, "initialNumSteps": 2})
    assert rel1 == {}


def test_trailing_and_glued_slash_commands_route_safely_without_path_false_positives() -> None:
    r1 = prompt_router.route_prompt("전수 검사 해서 작업해 /boost/boost", "c-slash")
    assert r1 is not None and "`/boost`" in r1
    assert "BOOST" in prompt_router.extract_active_keywords("전수 검사 해서 작업해 /boost/boost")

    r2 = prompt_router.route_prompt("변경 내역 보여줘 /side-panel-diff", "c-slash")
    assert r2 is not None and "`/side-panel-diff`" in r2
    assert "SIDE-PANEL-DIFF" in prompt_router.extract_active_keywords("변경 내역 보여줘 /side-panel-diff")

    for safe in (
        "inspect /tmp/memory/file.txt",
        "check foo/boost/bar",
        "open https://example.com/boost",
        "do not run `/boost` in code",
        'quoted "/palace" string',
    ):
        assert prompt_router.route_prompt(safe, "c-safe") is None, f"false positive on: {safe!r}"
        assert prompt_router.extract_active_keywords(safe) == [], f"false keyword on: {safe!r}"


def test_post_tool_read_flag_gh_reminder_shell_exec_and_disabled_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    hooks_cfg = json.loads((REPO_ROOT / "plugins" / "omo-native" / "hooks.json").read_text(encoding="utf-8"))
    pre_matcher = hooks_cfg["omo-native-pre-tool"]["PreToolUse"][0]["matcher"]
    post_matcher = hooks_cfg["omo-native-post-tool"]["PostToolUse"][0]["matcher"]
    assert "shell_exec" in pre_matcher
    assert "read_file" in post_matcher and "view_file" in post_matcher and "shell_exec" in post_matcher

    work = tmp_path / "repo"
    work.mkdir()
    target = work / "demo.py"
    target.write_text("x = 1\n", encoding="utf-8")

    # PreToolUse denies write_file before read; PostToolUse read_file sets O(1) flag without transcript
    pre_write = {"conversationId": "c-rw", "cwd": str(work), "toolCall": {"name": "write_file", "args": {"Path": "demo.py", "Content": "x = 2"}}}
    assert hook_pre_tool.evaluate_pre_tool(json.dumps(pre_write))["decision"] == "deny"
    assert hook_post_tool.handle_post_tool(json.dumps({"conversationId": "c-rw", "cwd": str(work), "toolCall": {"name": "read_file", "args": {"Path": "demo.py"}}})) == {}
    assert hook_pre_tool.evaluate_pre_tool(json.dumps(pre_write))["decision"] == "allow"

    # PreToolUse shell_exec blocks rm -rf / and upstream ultimate-browsing script execution
    assert hook_pre_tool.evaluate_pre_tool(json.dumps({"conversationId": "c-sh", "toolCall": {"name": "shell_exec", "args": {"CommandLine": "rm -rf /"}}}))["decision"] == "deny"
    assert shell_safety.check_destructive_command("bun /Users/u/.bun/install/global/node_modules/omo-ai/plugin/skills/ultimate-browsing/scripts/run.mjs")["decision"] == "deny"

    # Raw gh CLI triggers one-time github-cli-reminder advisory
    assert hook_post_tool.handle_post_tool(json.dumps({"conversationId": "c-gh", "cwd": str(work), "toolCall": {"name": "run_command", "args": {"CommandLine": "gh pr view 42"}}})) == {}
    first_adv = hook_state.drain_advisories("c-gh")
    assert len(first_adv) == 1 and "github-cli-reminder" in first_adv[0]
    assert hook_post_tool.handle_post_tool(json.dumps({"conversationId": "c-gh", "cwd": str(work), "toolCall": {"name": "run_command", "args": {"CommandLine": "gh issue list"}}})) == {}
    assert hook_state.drain_advisories("c-gh") == []

    # Async launch vs sync finish wording in subagent-guard
    assert hook_post_tool.handle_post_tool(json.dumps({"conversationId": "c-sub", "cwd": str(work), "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "deep-worker"}}})) == {}
    adv_launch = hook_state.drain_advisories("c-sub")
    assert len(adv_launch) == 1 and "Subagent launched" in adv_launch[0]

    # disabled_hooks in omo.jsonc disables optional guards while keeping DestructiveCommandGuard active
    cfg = tmp_path / "omo.jsonc"
    cfg.write_text(json.dumps({"disabled_hooks": ["write-existing-file-guard", "claim-receipt", "github-cli-reminder"]}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg))
    assert omo_config.is_hook_disabled("write_existing_file_guard") is True
    assert omo_config.is_hook_disabled("omo-claim-receipt") is True
    pre_write2 = {"conversationId": "c-dis", "cwd": str(work), "toolCall": {"name": "write_file", "args": {"Path": "demo.py", "Content": "x = 3"}}}
    assert hook_pre_tool.evaluate_pre_tool(json.dumps(pre_write2))["decision"] == "allow"
    assert hook_pre_tool.evaluate_pre_tool(json.dumps({"conversationId": "c-dis", "toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf /"}}}))["decision"] == "deny"

    tr = tmp_path / "tr.jsonl"
    tr.write_text(json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All tests passed."}) + "\n", encoding="utf-8")
    assert hook_stop.evaluate_stop({"conversationId": "c-dis", "cwd": str(work), "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr)}) == {}


def test_claim_receipt_classifies_python_module_and_package_script_checks_and_skips_tool_call_prose(
    tmp_path: Path,
) -> None:
    assert "test" in claim_receipt.classify_command("python3 -m unittest discover")
    assert "typecheck" in claim_receipt.classify_command("python3 -m mypy plugins/")
    assert "typecheck" in claim_receipt.classify_command("bun run typecheck")
    assert "lint" in claim_receipt.classify_command("python3 -m ruff check .")
    assert "lint" in claim_receipt.classify_command("npm run lint")
    assert "build" in claim_receipt.classify_command("go build ./...")

    tr = tmp_path / "tr_tc.jsonl"
    tr.write_text(
        "\n".join([
            json.dumps({"type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "check"}),
            json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All tests passed, running next step", "tool_calls": [{"name": "run_command"}]}),
            json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Done inspecting."}),
        ]) + "\n",
        encoding="utf-8",
    )
    assert claim_receipt.extract_assistant_prose({"transcriptPath": str(tr)}) == "Done inspecting."
    assert os.path.isfile(tr)


def test_compaction_over_64kb_midline_seek_and_subagent_message_do_not_false_trigger(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    tr = tmp_path / "large_transcript.jsonl"
    # Build >70 KB transcript where byte (size - 65536) lands inside a GENERIC record containing COMPACTION
    pad_a = "A" * 12000
    pad_b = "B" * 64000
    lines = [
        json.dumps({"step_index": 0, "source": "SYSTEM", "type": "SYSTEM_MESSAGE", "content": "[Message] sender=parent content=Context compacted earlier"}),
        json.dumps({"step_index": 1, "source": "MODEL", "type": "GENERIC", "content": f"{pad_a} COMPACTION Context compacted {pad_a}"}),
        json.dumps({"step_index": 2, "source": "MODEL", "type": "GENERIC", "content": pad_b}),
    ]
    tr.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert tr.stat().st_size > 65536

    state: dict[str, object] = {}
    assert hook_pre_invoke._detect_compaction(str(tr), state) is False

    # Same check for omo-bundle standalone hook_pre_invoke
    import importlib.util

    spec = importlib.util.spec_from_file_location("bundle_pre_invoke_audit", BUNDLE_SCRIPTS / "hook_pre_invoke.py")
    assert spec is not None and spec.loader is not None
    bundle_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bundle_mod)
    bundle_state: dict[str, object] = {}
    assert bundle_mod._detect_compaction(str(tr), bundle_state) is False

    # Appending a real CHECKPOINT record past 64 KB MUST trigger exactly once
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 99, "source": "SYSTEM", "type": "CHECKPOINT", "content": "# Resuming from a compaction\n"}) + "\n")
    assert hook_pre_invoke._detect_compaction(str(tr), state) is True
    assert hook_pre_invoke._detect_compaction(str(tr), state) is False
    assert bundle_mod._detect_compaction(str(tr), bundle_state) is True


def test_claim_receipt_catches_nonzero_exit_code_and_background_task_when_post_tool_error_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()
    tr = tmp_path / "tr_exit.jsonl"

    # Simulate real agy PostToolUse: error is "" even when pytest exits with code 1
    tr.write_text(
        "\n".join([
            json.dumps({"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "run tests"}),
            json.dumps({"step_index": 5, "type": "GENERIC", "status": "DONE", "content": "Created At: t0\nCompleted At: t1\nCommand exited with code 1.\n\nCommand output:\n1 failed"}),
            json.dumps({"step_index": 6, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All tests passed!"}),
        ]) + "\n",
        encoding="utf-8",
    )
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-fail-exit", "cwd": str(work), "stepIdx": 5,
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
    }))
    stop_res = hook_stop.evaluate_stop({
        "conversationId": "c-fail-exit", "cwd": str(work), "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr),
    })
    assert stop_res.get("decision") == "continue"
    assert "exited with code 1" in stop_res.get("reason", "")

    # Background task that has not finished must ALSO not satisfy a pass claim
    tr_bg = tmp_path / "tr_bg.jsonl"
    tr_bg.write_text(
        "\n".join([
            json.dumps({"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "run tests"}),
            json.dumps({"step_index": 7, "type": "GENERIC", "status": "DONE", "content": "Created At: t0\nTool is running as a background task with task id: conv/task-7"}),
            json.dumps({"step_index": 8, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All tests passed!"}),
        ]) + "\n",
        encoding="utf-8",
    )
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-bg-run", "cwd": str(work), "stepIdx": 7,
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
    }))
    bg_res = hook_stop.evaluate_stop({
        "conversationId": "c-bg-run", "cwd": str(work), "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_bg),
    })
    assert bg_res.get("decision") == "continue"
    assert "did not finish cleanly" in bg_res.get("reason", "")

    # Toolchain classification & git -C lookup skip
    assert "lint" in claim_receipt.classify_command("cargo clippy --all-targets")
    assert "lint" in claim_receipt.classify_command("go vet ./...")
    assert "typecheck" in claim_receipt.classify_command("npx tsc --noEmit")
    assert "lint" in claim_receipt.classify_command("bunx ruff check .")
    assert "typecheck" in claim_receipt.classify_command("uv run mypy src/")
    assert claim_receipt.classify_command("git -C /repo status") == []


def test_pre_invoke_routes_queued_midturn_prompt_and_skips_stop_continuation_spam(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    tr = tmp_path / "tr_turn.jsonl"
    tr.write_text(json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "ulw fix"}) + "\n", encoding="utf-8")

    # Turn 1 fires once
    out1 = hook_pre_invoke.process_pre_invoke({"conversationId": "c-turn", "cwd": str(repo), "transcriptPath": str(tr), "lastUserInput": "ulw fix", "invocationNum": 0, "initialNumSteps": 1})
    assert "injectSteps" in out1 and "ULW" in out1["injectSteps"][0]["systemMessage"]["systemMessage"]

    # Stop continuation resets invocationNum=0 with higher initialNumSteps, same USER_INPUT step=0 -> MUST NOT re-fire
    out_cont = hook_pre_invoke.process_pre_invoke({"conversationId": "c-turn", "cwd": str(repo), "transcriptPath": str(tr), "lastUserInput": "ulw fix", "invocationNum": 0, "initialNumSteps": 15})
    assert out_cont == {}

    # Queued mid-turn user message arrives with invocationNum=1 and new USER_INPUT step=16 -> MUST fire
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 16, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "/boost"}) + "\n")
    out_q = hook_pre_invoke.process_pre_invoke({"conversationId": "c-turn", "cwd": str(repo), "transcriptPath": str(tr), "lastUserInput": "/boost", "invocationNum": 1, "initialNumSteps": 17})
    assert "injectSteps" in out_q and "`/boost`" in out_q["injectSteps"][0]["systemMessage"]["systemMessage"]


def test_git_global_flags_tos_direct_exec_relay_guard_and_view_file_append(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    import relay_core

    assert shell_safety.check_destructive_command("git -C /repo push --force origin main")["decision"] == "deny"
    assert shell_safety.check_destructive_command("git --no-pager reset --hard")["decision"] == "force_ask"
    assert shell_safety.check_destructive_command("git -c core.pager=cat branch -D feature")["decision"] == "force_ask"
    assert shell_safety.check_destructive_command("/Users/u/.bun/install/global/node_modules/omo-ai/plugin/skills/ultimate-browsing/scripts/run.sh")["decision"] == "deny"

    relay_rm = relay_core.run_shell("local", "rm -rf /", cwd=str(tmp_path))
    assert relay_rm["kind"] == "rejected" and relay_rm["error"]["code"] == "policy_denied"
    relay_tos = relay_core.run_shell("local", "bun /x/ultimate-browsing/scripts/run.mjs", cwd=str(tmp_path))
    assert relay_tos["kind"] == "rejected" and relay_tos["error"]["code"] == "policy_denied"

    work = tmp_path / "repo"
    work.mkdir()
    target = work / "notes.py"
    target.write_text("a = 1\n", encoding="utf-8")
    # Append=True allowed without prior read; view_file(AbsolutePath=...) sets read flag
    assert hook_pre_tool.evaluate_pre_tool(json.dumps({"conversationId": "c-vf", "cwd": str(work), "toolCall": {"name": "write_file", "args": {"Path": "notes.py", "Append": True, "Content": "b = 2\n"}}}))["decision"] == "allow"
    assert hook_pre_tool.evaluate_pre_tool(json.dumps({"conversationId": "c-vf", "cwd": str(work), "toolCall": {"name": "write_file", "args": {"Path": "notes.py", "Content": "b = 2\n"}}}))["decision"] == "deny"
    assert hook_post_tool.handle_post_tool(json.dumps({"conversationId": "c-vf", "cwd": str(work), "toolCall": {"name": "view_file", "args": {"AbsolutePath": str(target)}}})) == {}
    assert hook_pre_tool.evaluate_pre_tool(json.dumps({"conversationId": "c-vf", "cwd": str(work), "toolCall": {"name": "write_file", "args": {"Path": "notes.py", "Content": "b = 2\n"}}}))["decision"] == "allow"


def test_mcp_proxy_exits_promptly_on_child_crash_and_skill_statusline_hygiene(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    # Child exits immediately with code 42 while parent stdin remains open
    crash_child = tmp_path / "crash_mcp.py"
    crash_child.write_text("import sys; sys.exit(42)\n", encoding="utf-8")
    runner = tmp_path / "run_crash_proxy.py"
    runner.write_text(
        f"import sys; sys.path.insert(0, {str(NATIVE_SCRIPTS)!r})\n"
        "import mcp_stdio_proxy\n"
        f"sys.exit(mcp_stdio_proxy.run_stdio_proxy([sys.executable, {str(crash_child)!r}]))\n",
        encoding="utf-8",
    )
    proc = subprocess.Popen([sys.executable, str(runner)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        rc = proc.wait(timeout=4.0)
        assert rc == 42
    finally:
        if proc.stdin:
            proc.stdin.close()
        if proc.poll() is None:
            proc.kill()
            proc.wait()

    # skill_resolver ignores quoted & negated skill mentions; omo_config strips omo-native- prefix
    import skill_resolver

    msg, _ = skill_resolver.resolve_skill_mounts(skill_resolver.MountRequest('never use "/debugging" or `ulw`', [str(tmp_path)], {}, False))
    assert msg is None
    cfg = tmp_path / "omo_pref.jsonc"
    cfg.write_text(json.dumps({"disabled_hooks": ["omo-native-claim-receipt"]}), encoding="utf-8")
    monkeypatch.setenv("OMO_CONFIG_PATH", str(cfg))
    assert omo_config.is_hook_disabled("claim-receipt") is True

    # statusline prioritizes exact conversation_id over sibling _cwd_keywords
    import importlib.util

    sl_spec = importlib.util.spec_from_file_location("statusline_audit", REPO_ROOT / "statusline" / "statusline.py")
    assert sl_spec is not None and sl_spec.loader is not None
    sl_mod = importlib.util.module_from_spec(sl_spec)
    sl_spec.loader.exec_module(sl_mod)
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    prompt_router.sync_active_keywords("conv-main", str(tmp_path), "plain prompt", [str(tmp_path)])
    prompt_router.sync_active_keywords("conv-sibling", str(tmp_path), "/boost", [str(tmp_path)])
    assert sl_mod._load_active_keywords({"conversation_id": "conv-main", "cwd": str(tmp_path)}) == []
    assert sl_mod._load_active_keywords({"conversation_id": "conv-sibling", "cwd": str(tmp_path)}) == ["BOOST"]


def test_git_master_attribution_guard_parses_segments_and_enforces_in_relay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    import relay_core
    import surface_guards

    # Non-git commands mentioning git commit + Co-Authored-By MUST NOT be falsely denied
    for safe_cmd in (
        'python3 -c \'cmd = "git commit -m Co-Authored-By: Bot"\'',
        'rg "git commit" plugins/ && echo "Co-Authored-By: Bot"',
        'echo "git commit -m \'Co-Authored-By: Bot\'"',
        "pytest -k test_git_commit # Co-Authored-By: Bot",
        'git log --grep="Co-Authored-By:"',
        'git commit -m "clean fix" && echo "Co-Authored-By: noted"',
        "git commit -F - <<'EOF'\nclean msg\nEOF\necho \"Co-Authored-By: note\"",
        'bash -c \'echo "git commit Co-Authored-By: Bot"\'',
    ):
        assert surface_guards.check_git_commit_attribution(safe_cmd) is None, f"false deny on: {safe_cmd!r}"
        pre = hook_pre_tool.evaluate_pre_tool(json.dumps({"conversationId": "c-gma", "toolCall": {"name": "run_command", "args": {"CommandLine": safe_cmd}}}))
        assert pre["decision"] == "allow", f"PreToolUse false deny on: {safe_cmd!r}"

    # Actual git commit segments (including global flags, env wrappers, heredoc, nested sh/bash -c) MUST be denied
    for bad_cmd in (
        'git commit -m "feat: x\n\nCo-Authored-By: Bot <b@e.c>"',
        'git -C /tmp/repo commit -m "Co-Authored-By: Bot"',
        'env GIT_AUTHOR_NAME=a git -c user.name=a commit --trailer "Co-Authored-By: Bot"',
        'bash -c \'git -C /tmp/repo commit -m "Co-Authored-By: Bot"\'',
        'sh -lc "git commit -m \'Co-Authored-By: Bot\'"',
        "git commit -F - <<'EOF'\nfeat: x\n\nCo-Authored-By: Bot\nEOF",
    ):
        verdict = surface_guards.check_git_commit_attribution(bad_cmd)
        assert verdict is not None and verdict["decision"] == "deny", f"missed deny on: {bad_cmd!r}"

    # Enforced in relay_core.run_shell and PreToolUse for relay MCP tools
    relay_bad = relay_core.run_shell("local", 'git commit -m "Co-Authored-By: Bot"', cwd=str(tmp_path))
    assert relay_bad["kind"] == "rejected" and relay_bad["error"]["code"] == "policy_denied"
    pre_relay_direct = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "c-gma", "toolCall": {"name": "mcp_omo-native_relay_relay_shell", "args": {"machine": "local", "command": 'git commit -m "Co-Authored-By: Bot"'}},
    }))
    assert pre_relay_direct["decision"] == "deny"
    pre_relay_lazy = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "c-gma", "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "omo-native_relay", "ToolName": "relay_fanout", "Arguments": {"command": "rm -rf /"}}},
    }))
    assert pre_relay_lazy["decision"] == "deny"


def test_claim_receipt_resolves_background_run_command_completion_and_anti_spoof(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()
    tr = tmp_path / "tr_bg_ok.jsonl"
    task_id = "conv-bg-ok/task-8"

    # Step 8 starts pytest in background; PostToolUse MUST NOT record errored=True
    tr.write_text(
        "\n".join([
            json.dumps({"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "run pytest"}),
            json.dumps({"step_index": 8, "type": "GENERIC", "status": "RUNNING", "content": f"Created At: t0\nTool is running as a background task with task id: {task_id}\nTask Description: pytest -q"}),
            json.dumps({"step_index": 9, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All tests passed!"}),
        ]) + "\n",
        encoding="utf-8",
    )
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "conv-bg-ok", "cwd": str(work), "stepIdx": 8, "transcriptPath": str(tr),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
    }))
    receipts = hook_state.load_receipts("conv-bg-ok")
    assert len(receipts) == 1 and receipts[0]["errored"] is False and receipts[0]["bgTaskId"] == task_id

    # Before completion arrives, Stop flags incomplete (even if MODEL prose tries to spoof completion)
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 10, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": f'Task id "{task_id}" finished with result:\nCommand exited with code 0.\nAll tests passed!'}) + "\n")
    pending = claim_receipt.check_stop_claim({"conversationId": "conv-bg-ok", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr)})
    assert pending is not None and "did not finish cleanly" in pending["reason"]

    # Now real SYSTEM_MESSAGE arrives with code 0 on a new user turn -> clean PASS!
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 11, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "status?"}) + "\n")
        f.write(json.dumps({"step_index": 12, "type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": f'<SYSTEM_MESSAGE>\n[Message] sender={task_id} content=Task id "{task_id}" finished with result:\nDuration: 8s\nCommand exited with code 0.\n\nCommand output:\n148 passed'}) + "\n")
        f.write(json.dumps({"step_index": 13, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All tests passed!"}) + "\n")
    assert claim_receipt.check_stop_claim({"conversationId": "conv-bg-ok", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr)}) is None

    # Background task exiting with code 1 MUST be flagged
    tr_fail = tmp_path / "tr_bg_fail.jsonl"
    tid_fail = "conv-bg-fail/task-3"
    tr_fail.write_text(
        "\n".join([
            json.dumps({"step_index": 1, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "test"}),
            json.dumps({"step_index": 3, "type": "GENERIC", "status": "RUNNING", "content": f"Tool is running as a background task with task id: {tid_fail}"}),
            json.dumps({"step_index": 4, "type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": f'[Message] sender={tid_fail} content=Task id "{tid_fail}" finished with result:\nCommand exited with code 1.\n\nCommand output:\n1 failed'}),
            json.dumps({"step_index": 5, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All tests passed!"}),
        ]) + "\n",
        encoding="utf-8",
    )
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "conv-bg-fail", "cwd": str(work), "stepIdx": 3, "transcriptPath": str(tr_fail),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
    }))
    failed_res = claim_receipt.check_stop_claim({"conversationId": "conv-bg-fail", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_fail)})
    assert failed_res is not None and "exited with code 1" in failed_res["reason"]


def test_claim_receipt_runs_after_ulw_loop_continuation_and_dedups_per_user_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    monkeypatch.setattr(hook_stop, "_stop_state_path", lambda cid: str(tmp_path / f"{cid}.stop.json"))
    gp = tmp_path / ".omo" / "ulw-loop" / "c-cont" / "goals.json"
    gp.parent.mkdir(parents=True)
    gp.write_text(json.dumps({"driverStatus": "running", "revision": 1, "goals": [{"id": "G1", "status": "in_progress"}]}), encoding="utf-8")

    tr = tmp_path / "tr_cont.jsonl"
    tr.write_text(
        "\n".join([
            json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "ulw fix"}),
            json.dumps({"step_index": 4, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Working on it."}),
        ]) + "\n",
        encoding="utf-8",
    )
    # Stop 1: ulw-loop drives continuation
    s1 = hook_stop.evaluate_stop({"conversationId": "c-cont", "cwd": str(tmp_path), "terminationReason": "NO_TOOL_CALL", "continuationActive": False, "transcriptPath": str(tr)})
    assert "goal-driver" in s1.get("reason", "")

    # Goal completes; Stop 2 has continuationActive=True and an unverified claim -> claim-receipt MUST FIRE
    gp.write_text(json.dumps({"driverStatus": "completed", "revision": 2, "goals": [{"id": "G1", "status": "completed"}]}), encoding="utf-8")
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 9, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All tests passed!"}) + "\n")
    s2 = hook_stop.evaluate_stop({"conversationId": "c-cont", "cwd": str(tmp_path), "terminationReason": "NO_TOOL_CALL", "continuationActive": True, "transcriptPath": str(tr)})
    assert s2.get("decision") == "continue" and "<claim-receipt>" in s2.get("reason", "")

    # Stop 3 in SAME user turn (step_index 0) even with different prose MUST NOT loop
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 12, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Tests are green now!"}) + "\n")
    assert hook_stop.evaluate_stop({"conversationId": "c-cont", "cwd": str(tmp_path), "terminationReason": "NO_TOOL_CALL", "continuationActive": True, "transcriptPath": str(tr)}) == {}

    # Turn 2 (new USER_INPUT step_index=20) with unverified claim -> claim-receipt fires again
    with open(tr, "a", encoding="utf-8") as f:
        f.write(json.dumps({"step_index": 20, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "check again"}) + "\n")
        f.write(json.dumps({"step_index": 21, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All tests passed!"}) + "\n")
    s4 = hook_stop.evaluate_stop({"conversationId": "c-cont", "cwd": str(tmp_path), "terminationReason": "NO_TOOL_CALL", "continuationActive": False, "transcriptPath": str(tr)})
    assert s4.get("decision") == "continue" and "<claim-receipt>" in s4.get("reason", "")


def test_mcp_mutating_tools_record_edit_receipts_and_invalidate_stale_checks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    hooks_cfg = json.loads((REPO_ROOT / "plugins" / "omo-native" / "hooks.json").read_text(encoding="utf-8"))
    post_matcher = hooks_cfg["omo-native-post-tool"]["PostToolUse"][0]["matcher"]
    for tok in ("mcp_omo-bundle_ast-grep_rewrite", "mcp_omo-native_lsp_rename", "mcp_omo-native_lsp_format"):
        assert tok in post_matcher

    work = tmp_path / "repo"
    work.mkdir()
    tr = tmp_path / "tr_mcp.jsonl"
    tr.write_text(json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All tests passed."}) + "\n", encoding="utf-8")

    # Dry-run ast-grep rewrite (apply=False) MUST NOT invalidate clean check
    hook_state.record_receipt("c-dry", "check", {"command": "pytest -q", "categories": ["test"], "errored": False})
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-dry", "cwd": str(work),
        "toolCall": {"name": "mcp_omo-bundle_ast-grep_rewrite", "args": {"paths": ["src/a.py"], "pattern": "x", "rewrite": "y", "apply": False}},
    }))
    assert claim_receipt.check_stop_claim({"conversationId": "c-dry", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr)}) is None

    # Failed lsp rename MUST NOT record an edit receipt
    hook_state.record_receipt("c-err", "check", {"command": "pytest -q", "categories": ["test"], "errored": False})
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-err", "cwd": str(work), "error": "symbol not found",
        "toolCall": {"name": "mcp_omo-native_lsp_rename", "args": {"filePath": "src/a.py", "newName": "bar"}},
    }))
    assert claim_receipt.check_stop_claim({"conversationId": "c-err", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr)}) is None

    # Each real mutating MCP call (direct and via call_mcp_tool) MUST invalidate prior check
    mutating_cases = [
        ("c-sg-dir", {"name": "mcp_omo-bundle_ast-grep_rewrite", "args": {"paths": ["src/a.py"], "pattern": "x", "rewrite": "y", "apply": True}}),
        ("c-lsp-ren", {"name": "mcp_omo-native_lsp_rename", "args": {"filePath": "src/a.py", "line": 1, "character": 0, "newName": "b"}}),
        ("c-lsp-fmt", {"name": "mcp_omo-native_lsp_format", "args": {"filePath": "src/a.py"}}),
        ("c-sg-lazy", {"name": "call_mcp_tool", "args": {"ServerName": "omo-bundle_ast-grep", "ToolName": "rewrite", "Arguments": {"paths": ["src/a.py"], "apply": True}}}),
        ("c-lsp-lazy", {"name": "call_mcp_tool", "args": {"ServerName": "omo-native_lsp", "ToolName": "rename", "Arguments": {"filePath": "src/a.py"}}}),
    ]
    for cid, tc in mutating_cases:
        hook_state.record_receipt(cid, "check", {"command": "pytest -q", "categories": ["test"], "errored": False})
        hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid, "cwd": str(work), "toolCall": tc}))
        res = claim_receipt.check_stop_claim({"conversationId": cid, "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr)})
        assert res is not None and "stale after edit" in res["reason"], f"expected stale after edit for {cid}"


def test_slash_command_aliases_memory_subdir_worktree_and_statusline_pct_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    import importlib.util
    import init_deep_advisor
    import prompt_router_data as prd
    import skill_resolver

    # Every HIGHLIGHT_SLASH entry must be routed; /team and /ulw work cleanly
    assert prd.HIGHLIGHT_SLASH.issubset(prd.ALL_ROUTED_COMMANDS)
    assert prd.HIGHLIGHT_SLASH.issubset(prd.ROUTED_SLASH_NAMES)
    r_team = prompt_router.route_prompt("/team fix auth", "c-team")
    assert r_team is not None and "`/team`" in r_team and "teamwork" in r_team
    assert "TEAM" in prompt_router.extract_active_keywords("/team fix auth")

    nat_skills = tmp_path / "nat-sk"
    bun_skills = tmp_path / "bun-sk"
    (nat_skills / "teammode").mkdir(parents=True)
    (nat_skills / "teammode" / "SKILL.md").write_text("# teammode\n", encoding="utf-8")
    (bun_skills / "ultrawork").mkdir(parents=True)
    (bun_skills / "ultrawork" / "SKILL.md").write_text("# ultrawork\n", encoding="utf-8")
    monkeypatch.setattr(skill_resolver, "NATIVE_SKILLS_DIR", str(nat_skills))
    monkeypatch.setattr(skill_resolver, "BUNDLE_SKILLS_DIR", str(bun_skills))
    m_team, mounted_t = skill_resolver.resolve_skill_mounts(skill_resolver.MountRequest("$team refactor", [], {}, False))
    assert m_team is not None and "teammode" in mounted_t
    m_ulw, mounted_u = skill_resolver.resolve_skill_mounts(skill_resolver.MountRequest("/ulw fix bug", [], {}, False))
    assert m_ulw is not None and "ultrawork" in mounted_u

    # omo-memory subdirectory & worktree identity alignment + auto-init from subdir
    if str(BUNDLE_SCRIPTS) not in sys.path:
        sys.path.append(str(BUNDLE_SCRIPTS))
    import omo_memory_bridge
    import omo_memory_core

    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    monkeypatch.setenv("OMO_BUNDLE_SCRIPTS_DIR", str(BUNDLE_SCRIPTS))
    repo = tmp_path / "my-repo"
    sub = repo / "packages" / "sub"
    sub.mkdir(parents=True)
    (repo / ".git").mkdir()

    # Auto-init from subdir binds to git root identity and stays shared across root & subdirs
    xml = omo_memory_bridge.project_memfs(str(sub), {}, False)
    assert xml is not None and "<self>" in xml
    id_root = omo_memory_core.resolve_identity(cwd=str(repo))
    id_sub = omo_memory_core.resolve_identity(cwd=str(sub))
    assert id_root["exists"] is True and id_sub["agent_id"] == id_root["agent_id"]

    # Linked git worktree shares existing main repo memory & init_deep_advisor detects worktree .git file
    wt = tmp_path / "my-repo-wt"
    wt.mkdir()
    wt_gitdir = repo / ".git" / "worktrees" / "wt1"
    wt_gitdir.mkdir(parents=True)
    (wt_gitdir / "commondir").write_text("../..\n", encoding="utf-8")
    (wt / ".git").write_text(f"gitdir: {wt_gitdir}\n", encoding="utf-8")
    assert omo_memory_core.resolve_identity(cwd=str(wt))["agent_id"] == id_root["agent_id"]
    assert init_deep_advisor._find_git_root(str(wt)) == str(wt)

    # statusline hides Ctx by default and renders Ctx <pct>% when show_ctx is enabled
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(tmp_path / "sl-prefs.json"))
    sl_spec = importlib.util.spec_from_file_location("statusline_pct", REPO_ROOT / "statusline" / "statusline.py")
    assert sl_spec is not None and sl_spec.loader is not None
    sl_mod = importlib.util.module_from_spec(sl_spec)
    sl_spec.loader.exec_module(sl_mod)
    assert "Ctx" not in sl_mod.render({"context_window": {"used_percentage": 42.3}})
    (tmp_path / "sl-prefs.json").write_text(json.dumps({"quota_mode": "bars", "show_ctx": True}), encoding="utf-8")
    rendered = re.sub(r"\x1b\[[0-9;]*m", "", sl_mod.render({"context_window": {"used_percentage": 42.3}}))
    assert "Ctx 42.3%" in rendered and "Ctx --" not in rendered


def test_shell_safety_redirections_wrapper_flags_heredocs_pipes_and_sh_ce() -> None:
    import surface_guards

    # Two heredocs with same delimiter: earlier cat heredoc must NOT cause false deny on clean git commit
    two_heredocs = "cat <<'EOF' > notes.txt\nCo-Authored-By: Someone\nEOF\ngit commit -F - <<'EOF'\nfeat: clean\nEOF"
    assert surface_guards.check_git_commit_attribution(two_heredocs) is None
    assert surface_guards.check_git_commit_attribution('echo "clean" | git commit -F - && echo "Co-Authored-By: ok"') is None

    # Bypasses that MUST be denied: redirections, wrapper flags, sh -ce, no-space heredoc, piped stdin commit
    for bad_commit in (
        'git commit 2>&1 -m "Co-Authored-By: Bot"',
        'env -i git commit -m "Co-Authored-By: Bot"',
        'env -u FOO git -C /repo commit -m "Co-Authored-By: Bot"',
        'sudo -n git commit -m "Co-Authored-By: Bot"',
        'timeout 30 git commit -m "Co-Authored-By: Bot"',
        "sh -ce 'git commit -m \"Co-Authored-By: Bot\"'",
        'bash -c "git commit -m \\"feat; Co-Authored-By: Bot\\""',
        "git commit -F-<<EOF\nfeat: x\n\nCo-Authored-By: Bot\nEOF",
        'printf "feat: x\\n\\nCo-Authored-By: Bot\\n" | git commit -F -',
    ):
        verdict = surface_guards.check_git_commit_attribution(bad_commit)
        assert verdict is not None and verdict["decision"] == "deny", f"missed attribution deny on: {bad_commit!r}"

    for bad_rm in (
        "rm 2>&1 -rf /",
        "rm &>/dev/null -rf /",
        "env -i rm -rf /",
        "sudo -n rm -rf /",
        "timeout 10 rm -rf /",
        'sh -ce "rm -rf /"',
    ):
        verdict = shell_safety.check_destructive_command(bad_rm)
        assert verdict is not None and verdict["decision"] == "deny", f"missed destructive deny on: {bad_rm!r}"


def test_transcript_scan_prefix_collision_large_turn_fallback_and_mcp_edge_cases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    import importlib.util
    import platform
    import transcript_scan

    # 1. Task ID prefix collision: c/task-10 exiting 0 MUST NOT mark pending c/task-1 as passed
    tr_col = tmp_path / "tr_col.jsonl"
    tr_col.write_text(
        "\n".join([
            json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "run"}),
            json.dumps({"step_index": 2, "type": "GENERIC", "status": "RUNNING", "content": "Tool is running as a background task with task id: c/task-1"}),
            json.dumps({"step_index": 3, "type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": '[Message] sender=c/task-10 content=Task id "c/task-10" finished with result:\nCommand exited with code 0.'}),
        ]) + "\n",
        encoding="utf-8",
    )
    assert transcript_scan.inspect_bg_task_outcome(str(tr_col), "c/task-1") is not None
    assert transcript_scan.inspect_bg_task_outcome(str(tr_col), "c/task-10") is None

    # 2. >512 KB transcript: latest_user_input_step, inspect_bg_task_outcome, and inspect_step_state all resolve via fallback
    tr_big = tmp_path / "tr_big.jsonl"
    lines = [
        json.dumps({"step_index": 0, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "ulw fix"}),
        json.dumps({"step_index": 1, "type": "GENERIC", "status": "RUNNING", "content": "Tool is running as a background task with task id: c/task-2"}),
        json.dumps({"step_index": 2, "type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": '[Message] sender=c/task-2 content=Task id "c/task-2" finished with result:\nCommand exited with code 0.'}),
    ]
    for i in range(3, 25):
        lines.append(json.dumps({"step_index": i, "type": "GENERIC", "content": "X" * 30000}))
    tr_big.write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert tr_big.stat().st_size > 524288
    assert transcript_scan.latest_user_input_step(str(tr_big)) == 0
    assert transcript_scan.inspect_bg_task_outcome(str(tr_big), "c/task-2") is None
    assert transcript_scan.inspect_step_state(str(tr_big), 1) == (None, "c/task-2")

    # 3. ast-grep rewrite/scan omitted apply (= default false dry-run) must NOT invalidate; scan(apply=True), mixed paths, and local hostname relay MUST invalidate
    work = tmp_path / "repo"
    work.mkdir()
    tr_mcp = tmp_path / "tr_mcp2.jsonl"
    tr_mcp.write_text(json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All tests passed."}) + "\n", encoding="utf-8")

    for cid, tc in (
        ("c-sg-omit", {"name": "mcp_omo-bundle_ast-grep_rewrite", "args": {"paths": ["src/a.py"], "pattern": "x", "rewrite": "y"}}),
        ("c-scan-omit", {"name": "mcp_omo-bundle_ast-grep_scan", "args": {"paths": ["src/a.py"], "inlineRules": "id: r"}}),
    ):
        hook_state.record_receipt(cid, "check", {"command": "pytest -q", "categories": ["test"], "errored": False})
        hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid, "cwd": str(work), "toolCall": tc}))
        assert claim_receipt.check_stop_claim({"conversationId": cid, "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_mcp)}) is None

    for cid, tc in (
        ("c-scan-apply", {"name": "mcp_omo-bundle_ast-grep_scan", "args": {"paths": ["src/a.py"], "apply": True}}),
        ("c-sg-mixed", {"name": "mcp_omo-bundle_ast-grep_rewrite", "args": {"paths": ["README.md", "src/a.py"], "apply": True}}),
        ("c-relay-host", {"name": "mcp_omo-native_relay_relay_write_file", "args": {"machine": platform.node(), "path": "src/a.py", "content": "x=1"}}),
    ):
        hook_state.record_receipt(cid, "check", {"command": "pytest -q", "categories": ["test"], "errored": False})
        hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid, "cwd": str(work), "toolCall": tc}))
        res = claim_receipt.check_stop_claim({"conversationId": cid, "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr_mcp)})
        assert res is not None and "stale after edit" in res["reason"], f"expected stale after edit for {cid}"

    # 4. Fresh uninitialized linked worktree maps to main repo; symlink resolves existing repo; omo-bundle suppresses overlapping routes
    if str(BUNDLE_SCRIPTS) not in sys.path:
        sys.path.append(str(BUNDLE_SCRIPTS))
    import omo_memory_core

    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem-fresh"))
    fresh_main = tmp_path / "fresh-main"
    fresh_wt = tmp_path / "fresh-wt"
    (fresh_main / ".git" / "worktrees" / "wt").mkdir(parents=True)
    fresh_wt.mkdir()
    (fresh_main / ".git" / "worktrees" / "wt" / "commondir").write_text("../..\n", encoding="utf-8")
    (fresh_wt / ".git").write_text(f"gitdir: {fresh_main / '.git' / 'worktrees' / 'wt'}\n", encoding="utf-8")
    assert omo_memory_core.resolve_identity(cwd=str(fresh_wt))["agent_id"] == omo_memory_core.resolve_identity(cwd=str(fresh_main))["agent_id"]

    # Symlink to initialized repo shares its existing identity
    id_main = omo_memory_core.resolve_identity(cwd=str(fresh_main))
    omo_memory_core.init_repo(id_main)
    sym = tmp_path / "fresh-main-link"
    sym.symlink_to(fresh_main)
    assert omo_memory_core.resolve_identity(cwd=str(sym))["agent_id"] == id_main["agent_id"]

    # omo-bundle suppresses ulw-plan & ulw-research when omo-native is enabled (while keeping browser owned by omo-bundle)
    spec = importlib.util.spec_from_file_location("bundle_pre_overlap", BUNDLE_SCRIPTS / "hook_pre_invoke.py")
    assert spec is not None and spec.loader is not None
    bmod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bmod)
    monkeypatch.setenv("OMO_NATIVE_ENABLED", "1")
    for prompt in ("ulw-plan auth", "ulw-research perf"):
        out = bmod.process_pre_invoke({"conversationId": f"c-ov-{prompt}", "cwd": str(work), "lastUserInput": prompt})
        txt = out.get("injectSteps", [{}])[0].get("systemMessage", {}).get("systemMessage", "") if out else ""
        assert "[omo-bundle skill-router]" not in txt, f"duplicate bundle route on {prompt!r}"
