from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_DIR = REPO_ROOT / "plugins" / "omo-native"
NATIVE_SCRIPTS = NATIVE_DIR / "scripts"
CRATE_DIR = REPO_ROOT / "crates" / "agy-omo-core"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import hook_post_tool  # noqa: E402
import hook_state  # noqa: E402

ALL_TEN_AGENT_LSP_WRITERS = (
    "apply_edit",
    "safe_apply_edit",
    "safe_edit",
    "rename_symbol",
    "commit_session",
    "refactor",
    "replace_symbol_body",
    "insert_after_symbol",
    "insert_before_symbol",
    "safe_delete_symbol",
)


def _isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    surf = tmp_path / "surface"
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "sys_tmp"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    monkeypatch.delenv("OMO_SURFACE_BASE", raising=False)
    return surf


def test_hooks_json_matcher_covers_agent_lsp_writers_and_excludes_readonly_formatters() -> None:
    cfg = json.loads((NATIVE_DIR / "hooks.json").read_text(encoding="utf-8"))
    matcher = cfg["omo-native-post-tool"]["PostToolUse"][0]["matcher"]
    pat = re.compile(f"^(?:{matcher})$")
    for tool in ALL_TEN_AGENT_LSP_WRITERS + ("rename", "format"):
        assert pat.match(f"mcp_omo-native_lsp_{tool}"), f"matcher missing {tool}"
    assert not pat.match("mcp_omo-native_lsp_format_document")
    assert not pat.match("mcp_omo-native_lsp_format_range")


def test_all_ten_agent_lsp_writers_direct_and_call_mcp_tool(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()

    for idx, tool in enumerate(ALL_TEN_AGENT_LSP_WRITERS, start=1):
        args = {"filePath": "src/app.py"}
        if tool == "commit_session":
            args["apply"] = True
        cid_dir = f"c-lsp-dir-{tool}"
        assert hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid_dir,
            "cwd": str(work),
            "stepIdx": idx * 2,
            "toolCall": {"name": f"mcp_omo-native_lsp_{tool}", "args": args},
        })) == {}
        recs = hook_state.load_receipts(cid_dir)
        assert len(recs) == 1 and recs[0]["kind"] == "edit" and recs[0]["relevant"] is True
        st = hook_state.read_turn_state(cid_dir, "edit_verify_state")
        assert st is not None and st["last_edit_step"] == idx * 2 and st["code_edit_step"] == idx * 2
        assert st["edited_paths"] == [str(work / "src" / "app.py")]

        cid_lazy = f"c-lsp-lazy-{tool}"
        assert hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid_lazy,
            "cwd": str(work),
            "stepIdx": idx * 2 + 1,
            "toolCall": {
                "name": "call_mcp_tool",
                "args": {"ServerName": "omo-native_lsp", "ToolName": tool, "Arguments": dict(args)},
            },
        })) == {}
        lrecs = hook_state.load_receipts(cid_lazy)
        assert len(lrecs) == 1 and lrecs[0]["kind"] == "edit"
        lst = hook_state.read_turn_state(cid_lazy, "edit_verify_state")
        assert lst is not None and lst["last_edit_step"] == idx * 2 + 1

    # commit_session also counts as mutating when write=True OR result confirms applied: true
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-commit-write",
        "cwd": str(work),
        "stepIdx": 30,
        "toolCall": {"name": "mcp_omo-native_lsp_commit_session", "args": {"filePath": "src/a.py", "write": True}},
    })) == {}
    assert hook_state.read_turn_state("c-commit-write", "edit_verify_state")["last_edit_step"] == 30

    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-commit-applied-res",
        "cwd": str(work),
        "stepIdx": 31,
        "toolCall": {"name": "mcp_omo-native_lsp_commit_session", "args": {"filePath": "src/a.py"}},
        "toolResult": {"applied": True},
    })) == {}
    assert hook_state.read_turn_state("c-commit-applied-res", "edit_verify_state")["last_edit_step"] == 31


def test_non_mutating_lsp_calls_never_record_mutation_or_advance_edit_step(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()

    cases = [
        ("ro-doc-dir", {"toolCall": {"name": "mcp_omo-native_lsp_format_document", "args": {"filePath": "src/a.py"}}}),
        ("ro-rng-dir", {"toolCall": {"name": "mcp_omo-native_lsp_format_range", "args": {"filePath": "src/a.py"}}}),
        ("ro-doc-lazy", {"toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "omo-native_lsp", "ToolName": "format_document", "Arguments": {"filePath": "src/a.py"}}}}),
        ("dry-direct", {"toolCall": {"name": "mcp_omo-native_lsp_rename_symbol", "args": {"filePath": "src/a.py", "dry_run": True}}}),
        ("dry-camel", {"toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "omo-native_lsp", "ToolName": "rename_symbol", "Arguments": {"filePath": "src/a.py", "dryRun": True}}}}),
        ("applied-false", {"toolCall": {"name": "mcp_omo-native_lsp_safe_edit", "args": {"filePath": "src/a.py"}}, "toolResult": {"applied": False}}),
        ("refused-text", {"toolCall": {"name": "mcp_omo-native_lsp_safe_edit", "args": {"filePath": "src/a.py"}}, "toolResult": {"content": [{"type": "text", "text": "Edit refused: stale hash"}]}}),
        ("no-changes", {"toolCall": {"name": "mcp_omo-native_lsp_apply_edit", "args": {"filePath": "src/a.py"}}, "toolResult": "No changes applied"}),
        ("patch-only-res", {"toolCall": {"name": "mcp_omo-native_lsp_refactor", "args": {"filePath": "src/a.py"}}, "toolResult": {"patch_only": True}}),
        ("is-error-res", {"toolCall": {"name": "mcp_omo-native_lsp_safe_apply_edit", "args": {"filePath": "src/a.py"}}, "toolResult": {"isError": True}}),
        ("commit-default", {"toolCall": {"name": "mcp_omo-native_lsp_commit_session", "args": {"filePath": "src/a.py"}}}),
        ("commit-apply-refused", {"toolCall": {"name": "mcp_omo-native_lsp_commit_session", "args": {"filePath": "src/a.py", "apply": True}}, "toolResult": {"applied": False}}),
        ("hook-err", {"error": "lsp server crashed", "toolCall": {"name": "mcp_omo-native_lsp_apply_edit", "args": {"filePath": "src/a.py"}}}),
    ]

    for tag, extra in cases:
        cid = f"c-nomut-{tag}"
        payload = {"conversationId": cid, "cwd": str(work), "stepIdx": 10, **extra}
        assert hook_post_tool.handle_post_tool(json.dumps(payload)) == {}
        assert [r for r in hook_state.load_receipts(cid) if r.get("kind") == "edit"] == [], f"unexpected edit receipt for {tag}"
        assert hook_state.read_turn_state(cid, "edit_verify_state") is None, f"unexpected edit_verify_state for {tag}"

    # Pure markdown/doc edits must NOT advance last_edit_step
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-doc-only",
        "cwd": str(work),
        "stepIdx": 12,
        "toolCall": {"name": "write_file", "args": {"Path": "README.md"}},
    })) == {}
    assert hook_state.read_turn_state("c-doc-only", "edit_verify_state") is None


def test_verification_receipts_require_positive_confirmed_terminal_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()
    tr = tmp_path / "transcript.jsonl"
    tr.write_text(
        "\n".join([
            json.dumps({"step_index": 2, "type": "TOOL_RESULT", "content": "Command exited with code 1.\n\nCommand output:\n1 failed"}),
            json.dumps({"step_index": 3, "type": "TOOL_RESULT", "content": "Tool is running as a background task with task id: bg-42"}),
            json.dumps({"step_index": 4, "type": "TOOL_RESULT", "content": "Command exited with code 0.\n\nCommand output:\nfound match"}),
            json.dumps({"step_index": 5, "type": "TOOL_RESULT", "content": "Command exited with code 0.\n\nCommand output:\n12 passed"}),
        ]) + "\n",
        encoding="utf-8",
    )

    cid = "c-verify-seq"
    # Step 1: code edit advances last_edit_step=1
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(work), "stepIdx": 1, "transcriptPath": str(tr),
        "toolCall": {"name": "edit_file", "args": {"Path": "src/main.py"}},
    }))
    assert hook_state.read_turn_state(cid, "edit_verify_state")["last_edit_step"] == 1
    assert hook_state.read_turn_state(cid, "edit_verify_state")["last_verified_step"] == 0

    # Missing exit/output evidence (step 99 not in transcript, no exitCode/toolResult) -> verified_success=False
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(work), "stepIdx": 99, "transcriptPath": str(tr),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
    }))
    recs = hook_state.load_receipts(cid)
    assert recs[-1]["verified_success"] is False
    assert hook_state.read_turn_state(cid, "edit_verify_state")["last_verified_step"] == 0

    # Nonzero exit code without hook error (step 2 in transcript) -> errored=True, verified_success=False
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(work), "stepIdx": 2, "transcriptPath": str(tr),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
    }))
    recs = hook_state.load_receipts(cid)
    assert recs[-1]["errored"] is True and recs[-1]["verified_success"] is False
    assert hook_state.read_turn_state(cid, "edit_verify_state")["last_verified_step"] == 0

    # Pending background task (step 3 in transcript) -> verified_success=False
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(work), "stepIdx": 3, "transcriptPath": str(tr),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
    }))
    recs = hook_state.load_receipts(cid)
    assert recs[-1]["bgTaskId"] == "bg-42" and recs[-1]["verified_success"] is False
    assert hook_state.read_turn_state(cid, "edit_verify_state")["last_verified_step"] == 0

    # Lookup command with exit code 0 (step 4) -> verified_success=False
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(work), "stepIdx": 4, "transcriptPath": str(tr),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "rg foo src/"}},
    }))
    recs = hook_state.load_receipts(cid)
    assert recs[-1]["verified_success"] is False
    assert hook_state.read_turn_state(cid, "edit_verify_state")["last_verified_step"] == 0

    # Confirmed exit code 0 pytest (step 5 in transcript) -> verified_success=True, advances last_verified_step=5
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(work), "stepIdx": 5, "transcriptPath": str(tr),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
    }))
    recs = hook_state.load_receipts(cid)
    assert recs[-1]["errored"] is False and recs[-1]["verified_success"] is True
    assert hook_state.read_turn_state(cid, "edit_verify_state")["last_verified_step"] == 5

    # Inline exitCode=0 without transcript also confirms verification
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid, "cwd": str(work), "stepIdx": 6, "exitCode": 0,
        "toolCall": {"name": "run_command", "args": {"CommandLine": "ruff check ."}},
    }))
    recs = hook_state.load_receipts(cid)
    assert recs[-1]["verified_success"] is True
    assert hook_state.read_turn_state(cid, "edit_verify_state")["last_verified_step"] == 6


def test_blocker2_false_positive_terminal_verification_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()

    false_cases = [
        ("passed-false-nested", {"toolResult": {"status": "completed", "passed": False}}, True),
        ("passed-false-top", {"status": "completed", "passed": False}, True),
        ("str-exit-1-nested", {"toolResult": {"status": "completed", "exit_code": "1"}}, True),
        ("str-exit-1-top", {"status": "completed", "exit_code": "1"}, True),
        ("bare-completed-nested", {"toolResult": {"status": "completed"}}, False),
        ("bare-completed-top", {"status": "completed"}, False),
        ("int-exit-1-nested", {"toolResult": {"status": "completed", "exitCode": 1}}, True),
        ("int-exit-1-top", {"status": "completed", "exitCode": 1}, True),
        ("ok-false-override", {"toolResult": {"status": "completed", "ok": False, "exitCode": 0}}, True),
        ("str-returncode-1", {"toolResult": {"status": "completed", "returncode": "1"}}, True),
    ]
    for idx, (tag, extra, expect_err) in enumerate(false_cases, start=1):
        cid = f"c-b2-{tag}"
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid, "cwd": str(work), "stepIdx": idx,
            "toolCall": {"name": "edit_file", "args": {"Path": "src/app.py"}},
        }))
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid, "cwd": str(work), "stepIdx": idx + 100,
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
            **extra,
        }))
        checks = [r for r in hook_state.load_receipts(cid) if r.get("kind") == "check"]
        assert len(checks) == 1, f"missing check receipt for {tag}"
        assert checks[0]["verified_success"] is False, f"false positive for {tag}: {checks[0]}"
        assert checks[0]["errored"] is expect_err, f"unexpected errored flag for {tag}: {checks[0]}"
        st = hook_state.read_turn_state(cid, "edit_verify_state")
        assert st is not None and st["last_verified_step"] == 0, f"verified step advanced for {tag}"

    # Positive confirmation: completed + exitCode 0 + stdout "ok"
    for tag, extra in (
        ("pos-nested", {"toolResult": {"status": "completed", "exitCode": 0, "stdout": "ok"}}),
        ("pos-top", {"status": "completed", "exitCode": 0, "stdout": "ok"}),
        ("pos-str-zero", {"toolResult": {"status": "completed", "exit_code": "0"}}),
        ("pos-passed-true", {"toolResult": {"status": "completed", "passed": True}}),
    ):
        cid = f"c-b2-{tag}"
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid, "cwd": str(work), "stepIdx": 1,
            "toolCall": {"name": "edit_file", "args": {"Path": "src/app.py"}},
        }))
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid, "cwd": str(work), "stepIdx": 2,
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
            **extra,
        }))
        checks = [r for r in hook_state.load_receipts(cid) if r.get("kind") == "check"]
        assert len(checks) == 1 and checks[0]["verified_success"] is True and checks[0]["errored"] is False
        st = hook_state.read_turn_state(cid, "edit_verify_state")
        assert st is not None and st["last_verified_step"] == 2


def test_blocker2_transcript_backed_completed_outcomes_normalized(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()

    neg_cases = [
        ("tr-passed-false-top", {"type": "TOOL_RESULT", "status": "completed", "passed": False}, True),
        ("tr-passed-false-with-text", {"type": "TOOL_RESULT", "status": "completed", "passed": False, "content": "2 tests failed"}, True),
        ("tr-passed-false-json-content", {"type": "TOOL_RESULT", "content": json.dumps({"status": "completed", "passed": False})}, True),
        ("tr-str-exit-1-top", {"type": "TOOL_RESULT", "status": "completed", "exit_code": "1"}, True),
        ("tr-str-exit-1-with-text", {"type": "TOOL_RESULT", "status": "completed", "exit_code": "1", "content": "1 failed"}, True),
        ("tr-str-exit-1-json-content", {"type": "TOOL_RESULT", "content": json.dumps({"status": "completed", "exit_code": "1"})}, True),
        ("tr-bare-completed-top", {"type": "TOOL_RESULT", "status": "completed"}, False),
        ("tr-bare-completed-json-content", {"type": "TOOL_RESULT", "content": json.dumps({"status": "completed"})}, False),
        ("tr-bare-completed-dict-content", {"type": "TOOL_RESULT", "status": "completed", "content": {"status": "completed"}}, False),
        ("tr-ok-false-exit0", {"type": "TOOL_RESULT", "status": "completed", "ok": False, "exitCode": 0}, True),
        ("tr-returncode-str-2", {"type": "TOOL_RESULT", "status": "completed", "returncode": "2"}, True),
    ]
    tr = tmp_path / "tr_b2.jsonl"
    lines = []
    for idx, (_tag, rec, _exp_err) in enumerate(neg_cases, start=10):
        lines.append(json.dumps({"step_index": idx, **rec}))
    pos_cases = [
        ("tr-pos-str-zero", {"type": "TOOL_RESULT", "status": "completed", "exit_code": "0"}),
        ("tr-pos-passed-true", {"type": "TOOL_RESULT", "status": "completed", "passed": True}),
        ("tr-pos-json-stdout", {"type": "TOOL_RESULT", "content": json.dumps({"status": "completed", "exitCode": 0, "stdout": "ok"})}),
    ]
    for idx, (_tag, rec) in enumerate(pos_cases, start=100):
        lines.append(json.dumps({"step_index": idx, **rec}))
    tr.write_text("\n".join(lines) + "\n", encoding="utf-8")

    for idx, (tag, _rec, expect_err) in enumerate(neg_cases, start=10):
        cid = f"c-b2-tr-{tag}"
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid, "cwd": str(work), "stepIdx": 1, "transcriptPath": str(tr),
            "toolCall": {"name": "edit_file", "args": {"Path": "src/app.py"}},
        }))
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid, "cwd": str(work), "stepIdx": idx, "transcriptPath": str(tr),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
        }))
        checks = [r for r in hook_state.load_receipts(cid) if r.get("kind") == "check"]
        assert len(checks) == 1, f"missing check receipt for {tag}"
        assert checks[0]["verified_success"] is False, f"false positive for {tag}: {checks[0]}"
        assert checks[0]["errored"] is expect_err, f"unexpected errored flag for {tag}: {checks[0]}"
        st = hook_state.read_turn_state(cid, "edit_verify_state")
        assert st is not None and st["last_verified_step"] == 0, f"last_verified_step advanced for {tag}"

    for idx, (tag, _rec) in enumerate(pos_cases, start=100):
        cid = f"c-b2-tr-{tag}"
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid, "cwd": str(work), "stepIdx": 1, "transcriptPath": str(tr),
            "toolCall": {"name": "edit_file", "args": {"Path": "src/app.py"}},
        }))
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid, "cwd": str(work), "stepIdx": idx, "transcriptPath": str(tr),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
        }))
        checks = [r for r in hook_state.load_receipts(cid) if r.get("kind") == "check"]
        assert len(checks) == 1 and checks[0]["verified_success"] is True and checks[0]["errored"] is False
        st = hook_state.read_turn_state(cid, "edit_verify_state")
        assert st is not None and st["last_verified_step"] == idx


def test_blocker1_failed_lsp_outcomes_rejected_in_python_and_rust_direct_and_lazy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()
    isolated_tmp = tmp_path / "iso_tmp"
    isolated_tmp.mkdir()

    bin_name = "agy-omo-core.exe" if os.name == "nt" else "agy-omo-core"
    subprocess.run(
        ["cargo", "build", "--manifest-path", str(CRATE_DIR / "Cargo.toml")],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    core_bin = CRATE_DIR / "target" / "debug" / bin_name
    assert core_bin.is_file()

    # Point OMO_NATIVE_SCRIPTS_DIR to nonexistent path to prove Rust handles top-level result envelopes natively
    rust_env = dict(
        os.environ,
        OMO_SURFACE_BASE=str(surf),
        OMO_NATIVE_SCRIPTS_DIR=str(tmp_path / "no_scripts"),
        TMPDIR=str(isolated_tmp),
        TEMP=str(isolated_tmp),
        TMP=str(isolated_tmp),
    )

    def _mk_tool_call(lazy: bool) -> dict:  # noqa: DICT_OK
        if lazy:
            return {
                "name": "call_mcp_tool",
                "args": {"ServerName": "omo-native_lsp", "ToolName": "safe_edit", "Arguments": {"filePath": "src/lib.rs"}},
            }
        return {"name": "mcp_omo-native_lsp_safe_edit", "args": {"filePath": "src/lib.rs"}}

    negative_envelopes = [
        ("err-mismatch", {"toolResult": {"error": "version mismatch"}}),
        ("res-no-op", {"result": {"status": "no_op"}}),
        ("resp-ok-false", {"toolResponse": {"ok": False}}),
        ("out-applied-false", {"output": {"applied": False}}),
        ("success-false", {"toolResult": {"success": False}}),
        ("status-unchanged", {"toolResult": {"status": "unchanged"}}),
        ("status-skipped", {"toolResult": {"status": "skipped"}}),
        ("status-preview", {"toolResult": {"status": "preview"}}),
        ("status-timeout", {"toolResult": {"status": "timeout"}}),
        ("status-timed-out", {"toolResult": {"status": "timed_out"}}),
        ("status-pending", {"toolResult": {"status": "pending"}}),
        ("status-running", {"toolResult": {"status": "running"}}),
        ("status-in-progress", {"toolResult": {"status": "in_progress"}}),
        ("status-queued", {"toolResult": {"status": "queued"}}),
        ("status-aborted", {"toolResult": {"status": "aborted"}}),
        ("zero-changes", {"toolResult": {"changes": 0}}),
        ("zero-edits", {"toolResult": {"edits_applied": 0}}),
        ("empty-files-mod", {"toolResult": {"files_modified": []}}),
        ("empty-modified", {"toolResult": {"modified": []}}),
        ("mcp-text-err", {"toolResult": {"content": [{"type": "text", "text": json.dumps({"error": "version mismatch"})}]}}),
        ("top-is-error", {"isError": True}),
    ]

    for lazy in (False, True):
        mode = "lazy" if lazy else "direct"
        for tag, extra in negative_envelopes:
            cid_py = f"b1-py-{mode}-{tag}"
            payload_py = {"conversationId": cid_py, "cwd": str(work), "stepIdx": 5, "toolCall": _mk_tool_call(lazy), **extra}
            assert hook_post_tool.handle_post_tool(json.dumps(payload_py)) == {}
            assert [r for r in hook_state.load_receipts(cid_py) if r.get("kind") == "edit"] == [], f"python accepted {mode}/{tag}"
            assert hook_state.read_turn_state(cid_py, "edit_verify_state") is None

            cid_rs = f"b1-rs-{mode}-{tag}"
            payload_rs = {"conversationId": cid_rs, "cwd": str(work), "stepIdx": 5, "toolCall": _mk_tool_call(lazy), **extra}
            proc = subprocess.run(
                [str(core_bin), "hook", "post-tool"],
                input=json.dumps(payload_rs),
                env=rust_env,
                capture_output=True,
                text=True,
                timeout=20,
            )
            assert proc.returncode == 0, proc.stderr
            assert proc.stdout.strip() == "{}"
            assert [r for r in hook_state.load_receipts(cid_rs) if r.get("kind") == "edit"] == [], f"rust accepted {mode}/{tag}"
            assert hook_state.read_turn_state(cid_rs, "edit_verify_state") is None

        # Positive applied=true accepted in BOTH Python and Rust for direct & lazy
        cid_py_ok = f"b1-py-{mode}-applied-true"
        assert hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid_py_ok, "cwd": str(work), "stepIdx": 9,
            "toolCall": _mk_tool_call(lazy), "toolResult": {"applied": True},
        })) == {}
        assert len([r for r in hook_state.load_receipts(cid_py_ok) if r.get("kind") == "edit"]) == 1
        assert hook_state.read_turn_state(cid_py_ok, "edit_verify_state")["last_edit_step"] == 9

        cid_rs_ok = f"b1-rs-{mode}-applied-true"
        proc_ok = subprocess.run(
            [str(core_bin), "hook", "post-tool"],
            input=json.dumps({
                "conversationId": cid_rs_ok, "cwd": str(work), "stepIdx": 9,
                "toolCall": _mk_tool_call(lazy), "toolResult": {"applied": True},
            }),
            env=rust_env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert proc_ok.returncode == 0, proc_ok.stderr
        assert proc_ok.stdout.strip() == "{}"
        assert len([r for r in hook_state.load_receipts(cid_rs_ok) if r.get("kind") == "edit"]) == 1
        assert hook_state.read_turn_state(cid_rs_ok, "edit_verify_state")["last_edit_step"] == 9


def test_rust_post_tool_unit_tests_and_cli_parity(tmp_path: Path) -> None:
    proc = subprocess.run(
        ["cargo", "test", "--manifest-path", str(CRATE_DIR / "Cargo.toml"), "post_tool::tests"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, f"cargo test failed:\n{proc.stdout}\n{proc.stderr}"

    bin_name = "agy-omo-core.exe" if os.name == "nt" else "agy-omo-core"
    subprocess.run(
        ["cargo", "build", "--manifest-path", str(CRATE_DIR / "Cargo.toml")],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    core_bin = CRATE_DIR / "target" / "debug" / bin_name
    assert core_bin.is_file()

    surf = tmp_path / "rust_surf"
    work = tmp_path / "repo"
    isolated_tmp = tmp_path / "isolated_tmp"
    work.mkdir()
    isolated_tmp.mkdir()
    tr = tmp_path / "tr.jsonl"
    tr.write_text(
        "\n".join([
            json.dumps({"step_index": 10, "type": "TOOL_RESULT", "content": json.dumps({"applied": True})}),
            json.dumps({"step_index": 11, "type": "TOOL_RESULT", "content": json.dumps({"applied": False})}),
            json.dumps({"step_index": 12, "type": "TOOL_RESULT", "content": "Command exited with code 0.\n\nCommand output:\n3 passed"}),
        ]) + "\n",
        encoding="utf-8",
    )
    env = dict(
        os.environ,
        OMO_SURFACE_BASE=str(surf),
        OMO_NATIVE_SCRIPTS_DIR=str(NATIVE_SCRIPTS),
        TMPDIR=str(isolated_tmp),
        TEMP=str(isolated_tmp),
        TMP=str(isolated_tmp),
    )

    def invoke_rust(payload: dict) -> None:  # noqa: DICT_OK
        r = subprocess.run(
            [str(core_bin), "hook", "post-tool"],
            input=json.dumps(payload),
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert r.returncode == 0, r.stderr
        assert r.stdout.strip() == "{}"

    cid = "rust-parity-conv"
    invoke_rust({
        "conversationId": cid, "cwd": str(work), "stepIdx": 10, "transcriptPath": str(tr),
        "toolCall": {"name": "mcp_omo-native_lsp_safe_edit", "args": {"filePath": "src/lib.rs"}},
    })
    invoke_rust({
        "conversationId": cid, "cwd": str(work), "stepIdx": 11, "transcriptPath": str(tr),
        "toolCall": {"name": "mcp_omo-native_lsp_safe_edit", "args": {"filePath": "src/lib.rs"}},
    })
    invoke_rust({
        "conversationId": cid, "cwd": str(work), "stepIdx": 12, "transcriptPath": str(tr),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
    })

    old_env = os.environ.get("OMO_SURFACE_BASE")
    os.environ["OMO_SURFACE_BASE"] = str(surf)
    try:
        st = hook_state.read_turn_state(cid, "edit_verify_state")
        assert st is not None
        assert st["last_edit_step"] == 10
        assert st["last_verified_step"] == 12
        recs = hook_state.load_receipts(cid)
        assert len([r for r in recs if r.get("kind") == "edit"]) == 1
        checks = [r for r in recs if r.get("kind") == "check"]
        assert len(checks) == 1 and checks[0]["verified_success"] is True
    finally:
        if old_env is None:
            os.environ.pop("OMO_SURFACE_BASE", None)
        else:
            os.environ["OMO_SURFACE_BASE"] = old_env
