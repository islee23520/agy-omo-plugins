from __future__ import annotations

import builtins
import io
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import claim_receipt  # noqa: E402
import evidence_retention  # noqa: E402
import hook_session_start as hss  # noqa: E402
import hook_state  # noqa: E402
import omo_memory_bridge  # noqa: E402
import surface_guards  # noqa: E402
import transcript_scan  # noqa: E402


def test_p0_2_2200kb_transcript_padding_does_not_bypass_claim_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    tr = tmp_path / "transcript.jsonl"
    tr.write_text(
        json.dumps({"step_index": 6, "type": "USER_INPUT", "source": "USER_EXPLICIT", "content": "check types"}) + "\n"
        + json.dumps({"step_index": 7, "type": "TOOL_RESULT", "content": "Found 1 error"}) + "\n"
        + json.dumps({"step_index": 8, "type": "TOOL_RESULT", "content": "x" * 2_200_000}) + "\n"
        + json.dumps({"step_index": 9, "type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Typecheck passed."}) + "\n",
        encoding="utf-8",
    )
    assert tr.stat().st_size > transcript_scan.MAX_FALLBACK_SCAN_BYTES

    assert transcript_scan.inspect_step_state(str(tr), 7) == ("reported diagnostics errors", None)

    receipt: hook_state.ReceiptRecord = {
        "kind": "check",
        "command": "lsp_diagnostics",
        "categories": ["lsp", "typecheck"],
        "errored": False,
        "stepIdx": 7,
        "ts": time.time(),
    }
    gap = claim_receipt._evaluate_claim_status(
        claim_receipt.ClaimHit("typecheck", "Typecheck passed."),
        [receipt],
        str(tr),
    )
    assert gap == "latest typecheck check reported diagnostics errors (`lsp_diagnostics`)"

    hook_state.record_receipt(
        "c-pad-bypass",
        "check",
        {"command": "lsp_diagnostics", "categories": ["lsp", "typecheck"], "errored": False, "stepIdx": 7},
    )
    verdict = claim_receipt.check_stop_claim(
        {"conversationId": "c-pad-bypass", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr)}
    )
    assert verdict is not None
    assert verdict["decision"] == "continue"
    assert "latest typecheck check reported diagnostics errors (`lsp_diagnostics`)" in verdict["reason"]


def test_p0_2_post_tool_lsp_diagnostics_and_fast_path_small_transcript(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    tr_small = tmp_path / "small.jsonl"
    tr_small.write_text(
        json.dumps({"step_index": 7, "type": "TOOL_RESULT", "content": "Found 2 errors"}) + "\n",
        encoding="utf-8",
    )
    # Fast path on small transcript must not invoke multi-window fallback
    monkeypatch.setattr(
        transcript_scan,
        "_stream_filtered_window",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("fast path should not use window fallback")),
    )
    assert transcript_scan.inspect_step_state(str(tr_small), 7) == ("reported diagnostics errors", None)

    # PostToolUse for lsp_diagnostics also records errored=True immediately from tail
    inp = surface_guards.parse_hook_tool_input(
        "c-lsp-post",
        "mcp_omo-native_lsp_diagnostics",
        {"filePath": str(tmp_path / "a.py")},
        (str(tmp_path), str(tr_small), "", "", 7),
    )
    surface_guards.process_post_tool(inp)
    receipts = hook_state.load_receipts("c-lsp-post")
    assert len(receipts) == 1 and receipts[0]["errored"] is True


def test_p1_1_memory_bridge_skips_in_lite_profile(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_plugin = tmp_path / "plugin-native"
    fake_plugin.mkdir(parents=True)
    (fake_plugin / ".install-profile.json").write_text(json.dumps({"profile": "lite"}), encoding="utf-8")
    monkeypatch.setattr(omo_memory_bridge, "PLUGIN_ROOT", str(fake_plugin))
    monkeypatch.setattr(
        omo_memory_bridge,
        "_load_mem_libs",
        lambda: (_ for _ in ()).throw(AssertionError("lite profile must not probe omo-bundle")),
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("lite profile must not spawn git")),
    )

    state: dict = {}
    assert omo_memory_bridge.collect_turn_memory(str(tmp_path), "c-lite", "hello", state, False) == []
    assert omo_memory_bridge.project_memfs(str(tmp_path), state, False) is None
    assert omo_memory_bridge.collect_memory_turn_signals(str(tmp_path), "c-lite", "hello", state, False) == []

    # Fallback check: ~/.gemini/config/plugins/omo-native/.install-profile.json
    (fake_plugin / ".install-profile.json").unlink()
    fake_home = tmp_path / "home"
    prof = fake_home / ".gemini" / "config" / "plugins" / "omo-native" / ".install-profile.json"
    prof.parent.mkdir(parents=True)
    prof.write_text(json.dumps({"profile": "lite"}), encoding="utf-8")
    monkeypatch.setenv("HOME", str(fake_home))
    assert omo_memory_bridge.collect_turn_memory(str(tmp_path), "c-lite2", "hello", {}, False) == []


def test_p2_1_fast_git_head_resolution_without_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("fast HEAD path must not call subprocess.run")),
    )
    repo = tmp_path / "mem-repo"
    gdir = repo / ".git"
    (gdir / "refs" / "heads").mkdir(parents=True)
    sha_branch = "1" * 40
    sha_packed = "2" * 40
    sha_detached = "3" * 40

    # 1. Normal branch ref
    (gdir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (gdir / "refs" / "heads" / "main").write_text(f"{sha_branch.upper()}\n", encoding="utf-8")
    assert omo_memory_bridge._fast_head_sha(str(repo)) == sha_branch

    # 2. packed-refs when loose ref is absent
    (gdir / "refs" / "heads" / "main").unlink()
    (gdir / "packed-refs").write_text(
        f"# pack-refs with: peeled fully-peeled\n{sha_packed} refs/heads/main\n^{'9' * 40}\n",
        encoding="utf-8",
    )
    assert omo_memory_bridge._fast_head_sha(str(repo)) == sha_packed

    # 3. Detached SHA
    (gdir / "HEAD").write_text(f"{sha_detached.upper()}\n", encoding="utf-8")
    assert omo_memory_bridge._fast_head_sha(str(repo)) == sha_detached

    # 4. Loose-ref PermissionError must NOT fall through to stale packed-refs
    (gdir / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    real_open = builtins.open
    loose_path = os.path.join(str(gdir), "refs", "heads", "main")
    monkeypatch.setattr(
        builtins,
        "open",
        lambda p, *a, **k: (_ for _ in ()).throw(PermissionError("denied")) if str(p) == loose_path else real_open(p, *a, **k),
    )
    assert omo_memory_bridge._fast_head_sha(str(repo)) is None
    monkeypatch.setattr(builtins, "open", real_open)

    # 5. _resolve_head_sha uses _fast_head_sha for real omo_memory_git/core without calling git fallback
    def _legacy_git_head(_repo: str) -> str:
        raise AssertionError("legacy git head_sha should not run when _fast_head_sha succeeds")

    _legacy_git_head.__module__ = "omo_memory_git"
    fake_core = SimpleNamespace(head_sha=_legacy_git_head)
    (gdir / "HEAD").write_text(f"{sha_detached}\n", encoding="utf-8")
    assert omo_memory_bridge._resolve_head_sha(fake_core, str(repo)) == sha_detached

    # 6. Unusual gitdir file (worktree) returns None and falls back cleanly
    wt = tmp_path / "wt-repo"
    wt.mkdir()
    (wt / ".git").write_text("gitdir: ../somewhere/.git/worktrees/wt\n", encoding="utf-8")
    assert omo_memory_bridge._fast_head_sha(str(wt)) is None
    fb_calls = {"n": 0}

    def _fallback_head(_repo: str) -> str:
        fb_calls["n"] += 1
        return sha_branch

    _fallback_head.__module__ = "omo_memory_git"
    assert omo_memory_bridge._resolve_head_sha(SimpleNamespace(head_sha=_fallback_head), str(wt)) == sha_branch
    assert fb_calls["n"] == 1


def test_p2_2_session_start_evidence_retention_12h_marker(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    surface = tmp_path / "surface"
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surface))
    workspace = tmp_path / "repo"
    workspace.mkdir()

    calls: list[list[str]] = []
    monkeypatch.setattr(evidence_retention, "run_session_start", lambda roots: calls.append(list(roots)))

    # Keep SessionStart focused on workspace evidence retention
    monkeypatch.setattr(hss.resume, "candidate_roots", lambda _p: [str(workspace)])
    monkeypatch.setattr(hss.resume, "collect_resume_snapshot", lambda _r, _c: {})
    monkeypatch.setattr(hss.resume, "render_session_start_message", lambda _s, _c: "")
    monkeypatch.setattr(hss.omo_config_audit, "format_startup_config_notice", lambda cwd=None: "")
    monkeypatch.setattr(hss, "_build_agent_matrix_message", lambda: "")
    monkeypatch.setattr(hss.dori_handshake, "detect_surface", lambda _p: {"isInteractive": False, "isDoriLane": False, "doriLaneKey": "", "hostId": ""})

    # 1. First SessionStart runs evidence_retention and writes marker in SURFACE_BASE (NOT in workspace)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "c-ev-1", "cwd": str(workspace)})))
    hss.main()
    capsys.readouterr()
    assert len(calls) == 1
    assert list(workspace.iterdir()) == []
    marker = surface / ".evidence-prune" / f"{hook_state.path_hash16(str(workspace))}.ts"
    assert marker.is_file()

    # 2. Second SessionStart within 12h skips evidence_retention completely
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "c-ev-2", "cwd": str(workspace)})))
    hss.main()
    capsys.readouterr()
    assert len(calls) == 1

    # 3. Once marker mtime is > 12h old, evidence_retention runs again and refreshes marker
    stale_ts = time.time() - (hss.EVIDENCE_PRUNE_INTERVAL_SEC + 60.0)
    os.utime(marker, (stale_ts, stale_ts))
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "c-ev-3", "cwd": str(workspace)})))
    hss.main()
    capsys.readouterr()
    assert len(calls) == 2
    assert (time.time() - marker.stat().st_mtime) < 60.0
