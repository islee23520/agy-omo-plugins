"""Regression tests for v4.1.0 discipline guards: edit recovery, doom-loop, & post-edit syntax."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
CRATE_DIR = REPO_ROOT / "crates" / "agy-omo-core"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import claim_receipt  # noqa: E402
import doom_loop_guard  # noqa: E402
import hook_post_tool  # noqa: E402
import hook_state  # noqa: E402
import omo_comment_checker  # noqa: E402
import omo_config  # noqa: E402
import post_edit_syntax  # noqa: E402
import surface_guards  # noqa: E402


def _isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    surf = tmp_path / "surface"
    surf.mkdir(exist_ok=True)
    home = tmp_path / "home"
    (home / ".omo").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "sys_tmp"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_HOME", str(home / ".omo"))
    monkeypatch.delenv("OMO_CONFIG_PATH", raising=False)
    monkeypatch.delenv("AGY_OMO_CONFIG_PATH", raising=False)
    hook_state._READY_CONV_DIRS.clear()
    omo_config._SINGLE_CONFIG_CACHE.clear()
    return surf


def _write_disabled_hooks(work: Path, disabled: List[str]) -> None:
    cfg_dir = work / ".omo"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "agy-omo.jsonc").write_text(json.dumps({"disabled_hooks": disabled}), encoding="utf-8")
    omo_config._SINGLE_CONFIG_CACHE.clear()


def _build_rust_core() -> Path:
    subprocess.run(
        ["cargo", "build", "--manifest-path", str(CRATE_DIR / "Cargo.toml")],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    )
    bin_name = "agy-omo-core.exe" if os.name == "nt" else "agy-omo-core"
    core_bin = CRATE_DIR / "target" / "debug" / bin_name
    assert core_bin.is_file()
    return core_bin


def test_nested_edit_errors_prevent_receipts_and_queue_classified_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    sub = work / "pkg"
    sub.mkdir(parents=True)
    (sub / "AGENTS.md").write_text("# pkg rules\n", encoding="utf-8")
    target = sub / "app.py"
    target.write_text("x = 1\n", encoding="utf-8")

    cases = [
        ("iserror", {"toolResult": {"isError": True, "content": [{"type": "text", "text": "Target not found"}]}}, "not_found"),
        ("applied-false", {"toolResult": {"applied": False, "reason": "ambiguous: matched 3 times"}}, "ambiguous"),
        ("json-err-not-found", {"toolResult": {"error": "target not found"}}, "not_found"),
        ("stale", {"toolResult": {"ok": False, "error": "file modified since last read (stale)"}}, "stale"),
        ("perm", {"toolResult": {"isError": True, "error": "EACCES: Permission denied"}}, "permission"),
        ("missing", {"toolResult": {"error": "ENOENT: No such file or directory"}}, "missing_file"),
    ]
    for tag_name, extra, expected_kind in cases:
        cid = f"c-edit-err-{tag_name}"
        payload = {
            "conversationId": cid,
            "cwd": str(work),
            "workspacePaths": [str(work)],
            "stepIdx": 5,
            "toolCall": {"name": "edit_file", "args": {"Path": str(target), "Target": "a", "Replacement": "b"}},
            **extra,
        }
        assert hook_post_tool.handle_post_tool(json.dumps(payload)) == {}
        assert [r for r in hook_state.load_receipts(cid) if r.get("kind") == "edit"] == []
        assert hook_state.read_turn_state(cid, "edit_verify_state") is None
        # Failed edit must NOT queue nested AGENTS.md
        q_dir = Path(hook_state.conv_dir(cid)) / "nested_q"
        assert not q_dir.exists() or list(q_dir.glob("*.json")) == []
        advs = hook_state.drain_advisories(cid)
        assert len(advs) == 1
        assert "[omo-native edit-recovery]" in advs[0]
        assert f"({expected_kind}:" in advs[0]

    # Verify exact tag length (10-hex sha256) and clean read/edit clearing in Python
    cid_clear = "c-edit-clear-py"
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_clear,
        "cwd": str(work),
        "stepIdx": 1,
        "toolCall": {"name": "edit_file", "args": {"Path": str(target)}},
        "toolResult": {"applied": False},
    })) == {}
    expected_tag = doom_loop_guard.editerr_tag(str(target))
    assert len(expected_tag) == len("editerr_") + 10
    adv_files = list((Path(hook_state.conv_dir(cid_clear)) / "advisories").glob("*.json"))
    assert len(adv_files) == 1 and adv_files[0].name.endswith(f"_{expected_tag}.json")

    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_clear,
        "cwd": str(work),
        "stepIdx": 2,
        "toolCall": {"name": "read_file", "args": {"Path": str(target)}},
    })) == {}
    assert hook_state.drain_advisories(cid_clear) == []


def test_rust_native_read_file_clears_python_editerr_advisory_and_respects_nested_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = _isolate(tmp_path, monkeypatch)
    core_bin = _build_rust_core()
    work = tmp_path / "repo"
    work.mkdir()
    target = work / "mod.py"
    target.write_text("value = 1\n", encoding="utf-8")
    iso_tmp = tmp_path / "iso_tmp"
    iso_tmp.mkdir()

    cid = "c-rust-clear-editerr"
    # Queue edit-recovery via Python hook_post_tool (nested toolResult error)
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid,
        "cwd": str(work),
        "stepIdx": 1,
        "toolCall": {"name": "edit_file", "args": {"Path": str(target)}},
        "toolResult": {"isError": True, "error": "target not found"},
    })) == {}
    # Also queue an unrelated syntax advisory to verify selective clearing
    syn_tag = f"syntax_{hook_state.path_hash16(str(target))[:10]}"
    hook_state.queue_advisory(cid, syn_tag, "[omo-native post-edit-syntax] keep me")

    rust_env = dict(
        os.environ,
        OMO_SURFACE_BASE=str(surf),
        OMO_NATIVE_SCRIPTS_DIR=str(tmp_path / "no_scripts"),
        TMPDIR=str(iso_tmp),
        TEMP=str(iso_tmp),
        TMP=str(iso_tmp),
    )

    # Failed read_file with nested isError MUST NOT clear editerr advisory
    res_fail = subprocess.run(
        [str(core_bin), "hook", "post-tool"],
        input=json.dumps({
            "conversationId": cid,
            "cwd": str(work),
            "stepIdx": 2,
            "toolCall": {"name": "read_file", "args": {"Path": str(target)}},
            "toolResult": {"isError": True, "error": "ENOENT"},
        }),
        env=rust_env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert res_fail.returncode == 0 and res_fail.stdout.strip() == "{}"
    adv_dir = Path(hook_state.conv_dir(cid)) / "advisories"
    assert len(list(adv_dir.glob("*_editerr_*.json"))) == 1

    # Clean Rust native read_file clears editerr_<hash10> while preserving syntax_<hash10>
    res_ok = subprocess.run(
        [str(core_bin), "hook", "post-tool"],
        input=json.dumps({
            "conversationId": cid,
            "cwd": str(work),
            "stepIdx": 3,
            "toolCall": {"name": "read_file", "args": {"Path": str(target)}},
        }),
        env=rust_env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert res_ok.returncode == 0 and res_ok.stdout.strip() == "{}"
    assert list(adv_dir.glob("*_editerr_*.json")) == []
    remaining = hook_state.drain_advisories(cid)
    assert remaining == ["[omo-native post-edit-syntax] keep me"]


def test_structured_edit_pairs_extraction_and_comment_checker_forwarding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()
    target = work / "calc.py"
    target.write_text("a = 1\nb = 2\n", encoding="utf-8")

    # 1. Empty replacement preserved (not collapsed to None)
    inp_empty = surface_guards.payload_to_tool_input({
        "conversationId": "c-pairs",
        "cwd": str(work),
        "toolCall": {"name": "edit_file", "args": {"Path": str(target), "Target": "old", "Replacement": ""}},
    })
    assert post_edit_syntax.extract_edit_pairs("edit_file", inp_empty.args) == [("old", "")]

    # 2. Multi-edit Edits list preserved as structured JSON
    inp_multi = surface_guards.payload_to_tool_input({
        "conversationId": "c-pairs",
        "cwd": str(work),
        "toolCall": {
            "name": "edit_file",
            "args": {
                "Path": str(target),
                "Edits": [{"Target": "a = 1", "Replacement": "a = 10"}, {"Target": "b = 2", "Replacement": ""}],
            },
        },
    })
    assert post_edit_syntax.extract_edit_pairs("edit_file", inp_multi.args) == [("a = 1", "a = 10"), ("b = 2", "")]

    # 3. multi_replace_file_content ReplacementChunks & write_file Content
    inp_chunks = surface_guards.payload_to_tool_input({
        "conversationId": "c-pairs",
        "cwd": str(work),
        "toolCall": {
            "name": "multi_replace_file_content",
            "args": {
                "TargetFile": str(target),
                "ReplacementChunks": [{"TargetContent": "x", "ReplacementContent": "y"}],
            },
        },
    })
    assert post_edit_syntax.extract_edit_pairs("multi_replace_file_content", inp_chunks.args) == [("x", "y")]
    inp_write = surface_guards.payload_to_tool_input({
        "conversationId": "c-pairs",
        "cwd": str(work),
        "toolCall": {"name": "write_file", "args": {"Path": str(target), "Content": "a = 1\n"}},
    })
    assert post_edit_syntax.extract_edit_pairs("write_file", inp_write.args) == [("", "a = 1\n")]

    # 4. Forward edit_pairs when signature accepts it, and gracefully fall back on TypeError
    seen_pairs: List[Optional[List[Tuple[str, str]]]] = []

    def _accepts_pairs(
        conv_id: str,
        t: str,
        old_text: Optional[str] = None,
        new_text: Optional[str] = None,
        edit_pairs: Optional[List[Tuple[str, str]]] = None,
    ) -> Optional[str]:
        seen_pairs.append(edit_pairs)
        return None

    monkeypatch.setattr(omo_comment_checker, "check_ai_slop_comments_once", _accepts_pairs)
    surface_guards.process_post_tool(inp_multi)
    assert seen_pairs == [[("a = 1", "a = 10"), ("b = 2", "")]]

    legacy_calls: List[Tuple[Optional[str], Optional[str]]] = []

    def _legacy_sig(conv_id: str, t: str, old_text: Optional[str] = None, new_text: Optional[str] = None) -> Optional[str]:
        legacy_calls.append((old_text, new_text))
        return None

    monkeypatch.setattr(omo_comment_checker, "check_ai_slop_comments_once", _legacy_sig)
    surface_guards.process_post_tool(inp_empty)
    assert legacy_calls == [("old", "")]


def test_doom_loop_breaker_strikes_resets_exemptions_and_kill_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()
    code_file = work / "app.py"
    code_file.write_text("x = 1\n", encoding="utf-8")
    doc_file = work / "README.md"
    doc_file.write_text("# doc\n", encoding="utf-8")

    # 1. 3 consecutive identical failures -> exactly 1 doom-loop advisory (4th does not duplicate)
    cid = "c-doom-3"
    for step in range(1, 5):
        assert hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid,
            "cwd": str(work),
            "stepIdx": step,
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
            "toolResult": {"exitCode": 1, "output": "AssertionError: boom"},
        })) == {}
    advs = hook_state.drain_advisories(cid)
    assert len([a for a in advs if "[omo-native doom-loop]" in a]) == 1
    ring = json.loads((Path(hook_state.conv_dir(cid)) / "tool_fail_ring.json").read_text(encoding="utf-8"))
    assert len(ring["entries"]) <= 16

    # 2. Interleaved CODE edit breaks streak -> 0 doom-loop advisories
    cid_code = "c-doom-code-edit"
    for step in (1, 2):
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid_code, "cwd": str(work), "stepIdx": step,
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
            "toolResult": {"exitCode": 1, "output": "1 failed"},
        }))
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_code, "cwd": str(work), "stepIdx": 3,
        "toolCall": {"name": "edit_file", "args": {"Path": str(code_file), "Target": "x = 1", "Replacement": "x = 2"}},
    }))
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_code, "cwd": str(work), "stepIdx": 4,
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
        "toolResult": {"exitCode": 1, "output": "1 failed"},
    }))
    assert not any("[omo-native doom-loop]" in a for a in hook_state.drain_advisories(cid_code))

    # 3. Interleaved NON-CODE edit (README.md) ALSO breaks streak without touching edit_verify_state
    cid_doc = "c-doom-doc-edit"
    for _ in range(2):
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid_doc, "cwd": str(work),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
            "toolResult": {"exitCode": 1, "output": "1 failed"},
        }))
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_doc, "cwd": str(work),
        "toolCall": {"name": "write_file", "args": {"Path": str(doc_file), "Content": "# updated\n"}},
    }))
    assert hook_state.read_turn_state(cid_doc, "edit_verify_state") is None
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_doc, "cwd": str(work),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
        "toolResult": {"exitCode": 1, "output": "1 failed"},
    }))
    assert not any("[omo-native doom-loop]" in a for a in hook_state.drain_advisories(cid_doc))

    # 4. Succeeding call on same tool/target resets streak
    cid_ok = "c-doom-reset-ok"
    for _ in range(2):
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid_ok, "cwd": str(work),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
            "toolResult": {"exitCode": 1, "output": "1 failed"},
        }))
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_ok, "cwd": str(work),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
        "toolResult": {"exitCode": 0, "output": "1 passed"},
    }))
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_ok, "cwd": str(work),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
        "toolResult": {"exitCode": 1, "output": "1 failed"},
    }))
    assert not any("[omo-native doom-loop]" in a for a in hook_state.drain_advisories(cid_ok))

    # 5. Polling/read tools are exempt
    cid_exempt = "c-doom-exempt"
    for exempt_tool in ("read_file", "view_file", "list_dir", "grep_search", "find_by_name", "hc_wait", "manage_task", "manage_subagents"):
        for _ in range(4):
            hook_post_tool.handle_post_tool(json.dumps({
                "conversationId": cid_exempt, "cwd": str(work), "error": "temporary timeout",
                "toolCall": {"name": exempt_tool, "args": {"Path": str(code_file)}},
            }))
    assert hook_state.drain_advisories(cid_exempt) == []

    # 6. disabled_hooks: ["doom-loop"] suppresses advisory
    disabled_work = tmp_path / "repo_disabled"
    disabled_work.mkdir()
    _write_disabled_hooks(disabled_work, ["doom-loop"])
    cid_off = "c-doom-off"
    for _ in range(4):
        hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid_off, "cwd": str(disabled_work),
            "toolCall": {"name": "run_command", "args": {"CommandLine": "pytest -q"}},
            "toolResult": {"exitCode": 1, "output": "1 failed"},
        }))
    assert hook_state.drain_advisories(cid_off) == []


def test_post_edit_syntax_diagnostics_speed_dedupe_jsonc_preexisting_and_claim_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()

    # 1. Broken .py -> 1 advisory in <= 50ms
    bad_py = work / "broken.py"
    bad_py.write_text("def broken(:\n    return 1\n", encoding="utf-8")
    cid_py = "c-syn-py"
    t0 = time.monotonic()
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_py, "cwd": str(work), "stepIdx": 1,
        "toolCall": {"name": "write_file", "args": {"Path": str(bad_py), "Content": bad_py.read_text(encoding="utf-8")}},
    })) == {}
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    assert elapsed_ms <= 50.0, f"post-edit-syntax took {elapsed_ms:.1f}ms (> 50ms)"
    advs_py = [a for a in hook_state.drain_advisories(cid_py) if "[omo-native post-edit-syntax]" in a]
    assert len(advs_py) == 1 and "broken.py" in advs_py[0]

    # Content-hash dedupe: identical broken content produces 0 new advisories
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_py, "cwd": str(work), "stepIdx": 2,
        "toolCall": {"name": "write_file", "args": {"Path": str(bad_py), "Content": bad_py.read_text(encoding="utf-8")}},
    })) == {}
    assert hook_state.drain_advisories(cid_py) == []

    # Re-queue broken syntax (different content), then clean edit auto-clears advisory before drain
    bad_py.write_text("def broken2(:\n    return 2\n", encoding="utf-8")
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_py, "cwd": str(work), "stepIdx": 3,
        "toolCall": {"name": "write_file", "args": {"Path": str(bad_py), "Content": bad_py.read_text(encoding="utf-8")}},
    }))
    assert list((Path(hook_state.conv_dir(cid_py)) / "advisories").glob("*_syntax_*.json"))

    bad_py.write_text("def fixed() -> int:\n    return 2\n", encoding="utf-8")
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_py, "cwd": str(work), "stepIdx": 4,
        "toolCall": {"name": "write_file", "args": {"Path": str(bad_py), "Content": bad_py.read_text(encoding="utf-8")}},
    }))
    assert list((Path(hook_state.conv_dir(cid_py)) / "advisories").glob("*_syntax_*.json")) == []
    assert hook_state.drain_advisories(cid_py) == []

    # Syntax pass MUST NEVER record a check receipt or satisfy claim_receipt!
    assert [r for r in hook_state.load_receipts(cid_py) if r.get("kind") == "check"] == []
    tr = tmp_path / "tr_syn.jsonl"
    tr.write_text(
        json.dumps({"type": "USER_INPUT", "content": "fix"}) + "\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Done. All tests passed."}) + "\n",
        encoding="utf-8",
    )
    claim = claim_receipt.check_stop_claim({"conversationId": cid_py, "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr)})
    assert claim is not None and claim["decision"] == "continue" and "<claim-receipt>" in claim["reason"]

    # 2. Broken .json -> 1 advisory in <= 50ms
    bad_json = work / "broken.json"
    bad_json.write_text('{"a": [1, 2}\n', encoding="utf-8")
    cid_json = "c-syn-json"
    t1 = time.monotonic()
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_json, "cwd": str(work),
        "toolCall": {"name": "write_file", "args": {"Path": str(bad_json), "Content": bad_json.read_text(encoding="utf-8")}},
    }))
    assert (time.monotonic() - t1) * 1000.0 <= 50.0
    advs_json = [a for a in hook_state.drain_advisories(cid_json) if "[omo-native post-edit-syntax]" in a]
    assert len(advs_json) == 1 and "broken.json" in advs_json[0]

    # 3. Valid .jsonc with // and /* */ comments, URLs in strings, and trailing commas -> 0 advisories
    good_jsonc = work / "config.jsonc"
    good_jsonc.write_text(
        '{\n  // line comment\n  "url": "https://example.com/a//b",\n  /* block\n     comment */\n  "note": "/* keep */",\n  "arr": [1, 2,],\n}\n',
        encoding="utf-8",
    )
    cid_jsonc = "c-syn-jsonc"
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_jsonc, "cwd": str(work),
        "toolCall": {"name": "write_file", "args": {"Path": str(good_jsonc), "Content": good_jsonc.read_text(encoding="utf-8")}},
    }))
    assert hook_state.drain_advisories(cid_jsonc) == []

    # 4. > 128 KB broken file -> skipped (0 advisories)
    big_py = work / "huge.py"
    big_py.write_text(("x = 1\n" * 24000) + "def broken(:\n", encoding="utf-8")
    assert big_py.stat().st_size > 128 * 1024
    cid_big = "c-syn-big"
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_big, "cwd": str(work),
        "toolCall": {"name": "write_file", "args": {"Path": str(big_py)}},
    }))
    assert hook_state.drain_advisories(cid_big) == []

    # 5. Pre-existing syntax error untouched by edit_file -> 0 advisories
    pre_py = work / "preexisting.py"
    pre_py.write_text("def old_broken(:\n    pass\n\nVALUE = 2\n", encoding="utf-8")
    cid_pre = "c-syn-pre"
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_pre, "cwd": str(work),
        "toolCall": {"name": "edit_file", "args": {"Path": str(pre_py), "Target": "VALUE = 1", "Replacement": "VALUE = 2"}},
    }))
    assert hook_state.drain_advisories(cid_pre) == []

    # 6. disabled_hooks: ["post-edit-syntax"] -> 0 advisories
    off_work = tmp_path / "repo_syn_off"
    off_work.mkdir()
    _write_disabled_hooks(off_work, ["post-edit-syntax"])
    off_py = off_work / "bad.py"
    off_py.write_text("def nope(:\n", encoding="utf-8")
    cid_off = "c-syn-off"
    hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_off, "cwd": str(off_work),
        "toolCall": {"name": "write_file", "args": {"Path": str(off_py)}},
    }))
    assert hook_state.drain_advisories(cid_off) == []


def test_p1_5_native_edit_passed_false_and_applied_true_refused_prose(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    sub = work / "pkg"
    sub.mkdir(parents=True)
    (sub / "AGENTS.md").write_text("# pkg rules\n", encoding="utf-8")
    target = sub / "net.py"
    target.write_text('MSG = "connection refused"\n', encoding="utf-8")

    # Counterexample A: {"result": {"passed": false}} -> FAILED edit (no receipt, no read flag, no nested AGENTS)
    cid_a = "c-p15-passed-false"
    payload_a = {
        "conversationId": cid_a,
        "cwd": str(work),
        "workspacePaths": [str(work)],
        "stepIdx": 10,
        "toolCall": {"name": "edit_file", "args": {"Path": str(target), "Target": "a", "Replacement": "b"}},
        "toolResult": {"result": {"passed": False}},
    }
    inp_a = surface_guards.payload_to_tool_input(payload_a)
    assert hook_post_tool.normalize_tool_error("edit_file", inp_a.args, inp_a.error) != ""
    assert hook_post_tool.handle_post_tool(json.dumps(payload_a)) == {}
    assert [r for r in hook_state.load_receipts(cid_a) if r.get("kind") == "edit"] == []
    assert not hook_state.has_read_flag(cid_a, str(target))
    q_dir_a = Path(hook_state.conv_dir(cid_a)) / "nested_q"
    assert not q_dir_a.exists() or list(q_dir_a.glob("*.json")) == []
    advs_a = hook_state.drain_advisories(cid_a)
    assert len(advs_a) == 1 and "[omo-native edit-recovery]" in advs_a[0]

    # Counterexample B: {"applied": true, "output": "Updated the connection refused error message"} -> SUCCESS
    cid_b = "c-p15-applied-true-prose"
    payload_b = {
        "conversationId": cid_b,
        "cwd": str(work),
        "workspacePaths": [str(work)],
        "stepIdx": 11,
        "toolCall": {"name": "edit_file", "args": {"Path": str(target), "Target": "old", "Replacement": 'MSG = "connection refused"'}},
        "toolResult": {"applied": True, "output": "Updated the connection refused error message"},
    }
    inp_b = surface_guards.payload_to_tool_input(payload_b)
    assert hook_post_tool.normalize_tool_error("edit_file", inp_b.args, inp_b.error) == ""
    assert hook_post_tool.handle_post_tool(json.dumps(payload_b)) == {}
    edit_recs_b = [r for r in hook_state.load_receipts(cid_b) if r.get("kind") == "edit"]
    assert len(edit_recs_b) == 1
    assert hook_state.has_read_flag(cid_b, str(target))
    advs_b = hook_state.drain_advisories(cid_b)
    assert not any("[omo-native edit-recovery]" in a for a in advs_b)

    # Round 2 counterexamples: wrapped non-mutating outputs without explicit applied:true MUST be rejected
    for idx, res_obj in enumerate(({"output": "Edit rejected: no changes applied"}, {"output": "dry run: no changes made"})):
        cid_nm = f"c-p15-wrapped-nonmut-{idx}"
        p_nm = {
            "conversationId": cid_nm, "cwd": str(work), "workspacePaths": [str(work)], "stepIdx": 20 + idx,
            "toolCall": {"name": "edit_file", "args": {"Path": str(target), "Target": "old", "Replacement": "new"}},
            "toolResult": res_obj,
        }
        assert hook_post_tool.handle_post_tool(json.dumps(p_nm)) == {}
        assert [r for r in hook_state.load_receipts(cid_nm) if r.get("kind") == "edit"] == []
        assert any("[omo-native edit-recovery]" in a for a in hook_state.drain_advisories(cid_nm))

    # Round 2 depth-4 nested JSON-string error on read_file MUST NOT clear editerr or mark read
    cid_d4 = "c-p14-depth4-read"
    doom_loop_guard.queue_edit_recovery(cid_d4, str(target), "target not found", str(work))
    p_d4 = {
        "conversationId": cid_d4, "cwd": str(work), "workspacePaths": [str(work)], "stepIdx": 30,
        "toolCall": {"name": "read_file", "args": {"Path": str(target)}},
        "toolResult": {"result": {"result": {"result": '{"isError":true}'}}},
    }
    assert hook_post_tool.handle_post_tool(json.dumps(p_d4)) == {}
    assert not hook_state.has_read_flag(cid_d4, str(target))
    assert any("[omo-native edit-recovery]" in a for a in hook_state.drain_advisories(cid_d4))


def test_p2_1_generic_mcp_success_resets_doom_loop_streak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()

    # Tracked generic call_mcp_tool: failure -> failure -> success -> failure => NO doom-loop
    cid_lazy = "c-p21-generic-call-mcp"
    base_call = {
        "name": "call_mcp_tool",
        "args": {"ServerName": "custom-mcp", "ToolName": "deploy_release", "Arguments": {"env": "staging"}},
    }
    for step, extra in (
        (1, {"toolResult": {"isError": True, "error": "timeout"}}),
        (2, {"toolResult": {"isError": True, "error": "timeout"}}),
        (3, {"toolResult": {"ok": True, "output": "deployed"}}),
        (4, {"toolResult": {"isError": True, "error": "timeout"}}),
    ):
        assert hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid_lazy, "cwd": str(work), "stepIdx": step, "toolCall": base_call, **extra,
        })) == {}
    assert not any("[omo-native doom-loop]" in a for a in hook_state.drain_advisories(cid_lazy))

    # Direct untracked generic MCP tool: failure -> failure -> success -> failure => NO doom-loop
    cid_direct = "c-p21-generic-direct-mcp"
    direct_call = {"name": "mcp_custom_deploy_release", "args": {"env": "staging"}}
    for step, extra in (
        (1, {"toolResult": {"isError": True, "error": "timeout"}}),
        (2, {"toolResult": {"isError": True, "error": "timeout"}}),
        (3, {"toolResult": {"ok": True, "output": "deployed"}}),
        (4, {"toolResult": {"isError": True, "error": "timeout"}}),
    ):
        assert hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid_direct, "cwd": str(work), "stepIdx": step, "toolCall": direct_call, **extra,
        })) == {}
    assert not any("[omo-native doom-loop]" in a for a in hook_state.drain_advisories(cid_direct))


def test_p2_2_post_edit_syntax_64kb_cap_fast_skip_and_pre_edit_size_bound(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()
    assert post_edit_syntax.MAX_SYNTAX_BYTES == 32_768

    # 0. Worst-case 32 KiB dense Python with trailing syntax error completes strictly < 50ms
    dense_32k = work / "dense_32k.py"
    dense_32k.write_text(("a = 1; b = 2\n" * 2400) + "def broken(:\n", encoding="utf-8")
    assert 30_000 <= dense_32k.stat().st_size <= 32_768
    t_dense = time.monotonic()
    res_dense = post_edit_syntax.check_post_edit_syntax("c-p22-32k-dense", str(dense_32k), "write_file", str(work))
    dt_dense_ms = (time.monotonic() - t_dense) * 1000.0
    assert res_dense is not None and dt_dense_ms < 50.0, f"32KB dense parse took {dt_dense_ms:.2f}ms"

    # 1. Valid 65 KiB & 130 KB Python files must be skipped in < 5ms (well under 50ms)
    big_65k = work / "large_65k.py"
    big_65k.write_text("x = 1\n" * 10_923, encoding="utf-8")
    assert big_65k.stat().st_size >= 65_535
    t_65 = time.monotonic()
    assert post_edit_syntax.check_post_edit_syntax("c-p22-65k", str(big_65k), "edit_file", str(work)) is None
    assert (time.monotonic() - t_65) * 1000.0 < 5.0
    big_valid = work / "large_valid.py"
    big_valid.write_text("x = 1\n" * 22_000, encoding="utf-8")
    assert big_valid.stat().st_size >= 130_000
    cid_big = "c-p22-130kb-valid"
    t0 = time.monotonic()
    res = post_edit_syntax.check_post_edit_syntax(cid_big, str(big_valid), "edit_file", str(work))
    elapsed_ms = (time.monotonic() - t0) * 1000.0
    assert res is None
    assert elapsed_ms < 5.0, f"130KB valid file skip took {elapsed_ms:.2f}ms (expected < 5ms)"
    assert hook_state.drain_advisories(cid_big) == []

    # 2. Small broken file whose reconstructed pre-edit text exceeds 64 KB skips pre-edit reparse
    small_broken = work / "shrunk_broken.py"
    small_broken.write_text("def broken(:\n    pass\nMARKER = 2\n", encoding="utf-8")
    huge_old = ("y = 1\n" * 15_000) + "MARKER = 1\n"
    assert len(huge_old.encode("utf-8")) > post_edit_syntax.MAX_SYNTAX_BYTES
    parse_calls: List[int] = []
    real_check = post_edit_syntax._check_syntax

    def _spy_check(ext: str, text: str, filename: str) -> Optional[Tuple[int, str]]:
        parse_calls.append(len(text.encode("utf-8")))
        return real_check(ext, text, filename)

    monkeypatch.setattr(post_edit_syntax, "_check_syntax", _spy_check)
    cid_prev = "c-p22-pre-edit-cap"
    t1 = time.monotonic()
    msg = post_edit_syntax.check_post_edit_syntax(
        cid_prev, str(small_broken), "edit_file", str(work), edit_pairs=[(huge_old, "MARKER = 2\n")]
    )
    elapsed_pre_ms = (time.monotonic() - t1) * 1000.0
    assert msg is not None and "shrunk_broken.py" in msg
    assert len(parse_calls) == 1 and all(sz <= post_edit_syntax.MAX_SYNTAX_BYTES for sz in parse_calls)
    assert elapsed_pre_ms < 50.0


def test_p1_4_rust_read_file_json_string_error_envelopes_preserve_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = _isolate(tmp_path, monkeypatch)
    core_bin = _build_rust_core()
    work = tmp_path / "repo"
    work.mkdir()
    target = work / "mod.py"
    target.write_text("value = 1\n", encoding="utf-8")
    iso_tmp = tmp_path / "iso_tmp"
    iso_tmp.mkdir()

    rust_env = dict(
        os.environ,
        OMO_SURFACE_BASE=str(surf),
        OMO_NATIVE_SCRIPTS_DIR=str(tmp_path / "no_scripts"),
        TMPDIR=str(iso_tmp),
        TEMP=str(iso_tmp),
        TMP=str(iso_tmp),
    )

    for label, extra in (
        ("toolResult-str", {"toolResult": '{"isError": true, "error": "boom"}'}),
        ("output-str", {"output": '{"isError": true}'}),
        ("nested-output-str", {"toolResult": {"output": '{"isError": true}'}}),
    ):
        cid = f"c-p14-rs-{label}"
        doom_loop_guard.queue_edit_recovery(cid, str(target), "target not found", str(work))
        proc = subprocess.run(
            [str(core_bin), "hook", "post-tool"],
            input=json.dumps({
                "conversationId": cid,
                "cwd": str(work),
                "stepIdx": 2,
                "toolCall": {"name": "read_file", "args": {"Path": str(target)}},
                **extra,
            }),
            env=rust_env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert proc.returncode == 0 and proc.stdout.strip() == "{}"
        adv_dir = Path(hook_state.conv_dir(cid)) / "advisories"
        assert len(list(adv_dir.glob("*_editerr_*.json"))) == 1, f"{label} cleared editerr"
        assert not hook_state.has_read_flag(cid, str(target)), f"{label} marked read flag"
        assert hook_state.load_receipts(cid) == [], f"{label} emitted lookup receipt"
