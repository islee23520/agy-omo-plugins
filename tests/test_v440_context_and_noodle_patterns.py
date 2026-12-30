"""Regression tests for v4.4.0 Context Breakdown, Crash-Only Failure Envelope, Worktree Hygiene, Memory base_hash, and DAG generation."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
for p in (str(NATIVE_SCRIPTS), str(BUNDLE_SCRIPTS)):
    if p not in sys.path:
        sys.path.insert(0, p)

import context_breakdown  # noqa: E402
import dag_store  # noqa: E402
import dag_swarm_observer  # noqa: E402
import failure_envelope  # noqa: E402
import omo_memory_core  # noqa: E402
import omo_memory_mcp  # noqa: E402
import orchestrator_metrics  # noqa: E402
import shell_safety  # noqa: E402
import surface_guards  # noqa: E402
import worktree_hygiene  # noqa: E402


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, check=True)


def test_context_breakdown_classifies_generic_external_tags_tool_calls_and_enforces_byte_bound(tmp_path: Path) -> None:
    tp = tmp_path / "transcript.jsonl"
    ext_blob = "<SYSTEM_MESSAGE>\nThe following system message was injected:\n<custom_ext_recall>\n" + ("- unrelated item " * 260) + "\n</custom_ext_recall>\n</SYSTEM_MESSAGE>"
    tool_arg = "x" * 2000
    rows = [
        {"type": "SYSTEM_MESSAGE", "content": "<memory><human>prefs</human></memory>"},
        {"type": "SYSTEM_MESSAGE", "content": "[omo-native dispatch] routes ready"},
        {"type": "SYSTEM_MESSAGE", "content": ext_blob},
        {"type": "SYSTEM_MESSAGE", "content": ext_blob},
        {"type": "SYSTEM_MESSAGE", "content": ext_blob},
        {"type": "USER_INPUT", "content": "fix bug"},
        {"type": "PLANNER_RESPONSE", "content": "Done.", "tool_calls": [{"name": "run_command", "args": {"CommandLine": tool_arg}}]},
        {"type": "GENERIC", "content": "command output ok"},
    ]
    tp.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    rep = context_breakdown.analyze_context_breakdown(transcript_path=str(tp))
    assert rep["available"] is True
    assert rep["sessions_scanned"] == 1
    assert rep["by_category"]["memfs_projection"]["count"] == 1
    assert rep["by_category"]["omo_native_hooks"]["count"] == 1
    assert rep["by_category"]["external_hook_injections"]["count"] == 3
    assert rep["by_category"]["tool_io"]["count"] == 2
    assert rep["by_category"]["tool_io"]["chars"] >= 2000
    assert rep["top_external_tags"][0]["tag"] == "custom_ext_recall"
    assert any("custom_ext_recall" in r for r in rep["recommendations"])

    # Bounded binary read: single line exceeding MAX_BYTES_PER_TRANSCRIPT is never materialized past cap
    big = tmp_path / "huge.jsonl"
    big.write_bytes(b'{"type":"USER_INPUT","content":"' + (b"a" * (context_breakdown.MAX_BYTES_PER_TRANSCRIPT + 50000)) + b'"}\n')
    big_rep = context_breakdown.analyze_context_breakdown(transcript_path=str(big))
    assert big_rep["entries_scanned"] == 0
    assert big_rep["total_chars"] == 0


def test_metrics_cli_context_subcommand(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tp = tmp_path / "tx.jsonl"
    tp.write_text(json.dumps({"type": "USER_INPUT", "content": "hello world"}) + "\n", encoding="utf-8")
    rc = orchestrator_metrics.main(["context", "--transcript", str(tp)])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is True
    assert out["by_category"]["user_inputs"]["count"] == 1


def test_failure_envelope_unknown_fails_hard_and_crash_only_precedence() -> None:
    unk = failure_envelope.build_failure_envelope("invented_class", "mystery", recoverability="recoverable")
    assert unk.failure_class == "unknown"
    assert unk.recoverability == "hard"
    assert unk.retryable is False

    st, env = failure_envelope.classify_worker_outcome(exit_code=1, saw_result=True, cancelled=True)
    assert st == "completed" and env is None

    st2, env2 = failure_envelope.classify_worker_outcome(exit_code=1, saw_action=True, saw_init=True)
    assert st2 == "failed" and env2 is not None and env2.failure_class == "no_turn_completed"

    st3, env3 = failure_envelope.classify_worker_outcome(exit_code=1, saw_init=True)
    assert st3 == "failed" and env3 is not None and env3.failure_class == "no_work_produced"

    st4, env4 = failure_envelope.classify_worker_outcome(exit_code=1)
    assert st4 == "failed" and env4 is not None and env4.failure_class == "no_events_emitted"

    st5, env5 = failure_envelope.classify_worker_outcome(exit_code=-9)
    assert st5 == "killed" and env5 is not None and env5.failure_class == "killed"


def test_worktree_hygiene_patch_equivalence_revalidation_and_guards(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "test@example.com")
    _git(repo, "config", "user.name", "Test")
    (repo / "base.txt").write_text("v1\n", encoding="utf-8")
    _git(repo, "add", "base.txt")
    _git(repo, "commit", "-q", "-m", "init")

    wt_landed = tmp_path / "wt-landed"
    _git(repo, "worktree", "add", "-q", "-b", "feat/landed", str(wt_landed))
    (wt_landed / "a.txt").write_text("landed\n", encoding="utf-8")
    _git(wt_landed, "add", "a.txt")
    _git(wt_landed, "commit", "-q", "-m", "add a")
    sha_a = _git(wt_landed, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "cherry-pick", sha_a)

    wt_dirty = tmp_path / "wt-dirty"
    _git(repo, "worktree", "add", "-q", "-b", "feat/dirty", str(wt_dirty))
    (wt_dirty / "untracked.txt").write_text("wip\n", encoding="utf-8")

    wt_unlanded = tmp_path / "wt-unlanded"
    _git(repo, "worktree", "add", "-q", "-b", "feat/unlanded", str(wt_unlanded))
    (wt_unlanded / "b.txt").write_text("unlanded\n", encoding="utf-8")
    _git(wt_unlanded, "add", "b.txt")
    _git(wt_unlanded, "commit", "-q", "-m", "add b")

    # NUL-delimited parser preserves trailing whitespace in paths
    parsed_ws = worktree_hygiene._parse_worktree_porcelain("worktree /trees/task \x00HEAD abc123\x00branch refs/heads/landed\x00\x00", nul_delimited=True)
    assert parsed_ws == [{"path": "/trees/task ", "head": "abc123", "branch": "landed"}]

    # Caller inside wt_landed skips it
    inside = worktree_hygiene.inspect_worktrees(str(repo), base="main", caller_cwd=str(wt_landed))
    assert inside["ok"] is True and inside["prune_candidates"] == []

    # Revalidation aborts removal if worktree mutates after inspection (race guard)
    orig_inspect = worktree_hygiene.inspect_worktrees

    def _mutate_after_inspect(*a, **kw):
        res = orig_inspect(*a, **kw)
        (wt_landed / "late_dirty.txt").write_text("race\n", encoding="utf-8")
        return res

    with patch.object(worktree_hygiene, "inspect_worktrees", side_effect=_mutate_after_inspect):
        raced = worktree_hygiene.prune_worktrees(str(repo), base="main", apply=True, caller_cwd=str(repo))
    assert raced["removed"] == [] and any("dirty_tree_since_inspection" in e for e in raced["errors"])
    assert wt_landed.exists()
    (wt_landed / "late_dirty.txt").unlink()

    # Clean apply removes only wt_landed
    applied = worktree_hygiene.prune_worktrees(str(repo), base="main", apply=True, caller_cwd=str(repo))
    assert applied["ok"] is True and applied["applied"] is True and len(applied["removed"]) == 1
    assert not wt_landed.exists() and wt_dirty.exists() and wt_unlanded.exists()

    # Timeout/OSError returns structured error instead of crashing
    with patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["git"], 1)):
        tout = worktree_hygiene.inspect_worktrees(str(repo), base="main", caller_cwd=str(repo))
    assert tout["ok"] is False and "timed out" in str(tout["error"])

    # Branch validation & PreToolUse guards (including attached -b, git -C relative target, and deny-over-force_ask priority)
    assert worktree_hygiene.validate_branch_name("feat:bad")[0] is False
    assert surface_guards.check_shell_command_policy("git worktree add -b feat:bad ../wt", cwd=str(repo))["decision"] == "deny"
    assert surface_guards.check_shell_command_policy("git worktree add -bfeat:bad ../wt", cwd=str(repo))["decision"] == "deny"
    sub_dir = wt_dirty / "nested"
    sub_dir.mkdir()
    v_rel_c = surface_guards.check_shell_command_policy(f"git -C {repo} worktree remove ../{wt_dirty.name}", cwd=str(sub_dir))
    assert v_rel_c is not None and v_rel_c["decision"] == "force_ask"
    v_suffix = surface_guards.check_shell_command_policy(f"git -C {repo} worktree remove {wt_dirty.name}", cwd=str(sub_dir))
    assert v_suffix is not None and v_suffix["decision"] == "force_ask"
    # Even when a same-name directory exists inside repo, git matches unique registered suffix first
    (repo / wt_dirty.name).mkdir()
    v_collision = surface_guards.check_shell_command_policy(f"git -C {repo} worktree remove {wt_dirty.name}", cwd=str(sub_dir))
    assert v_collision is not None and v_collision["decision"] == "force_ask"
    v_compound = surface_guards.check_shell_command_policy(f"git worktree remove {wt_dirty} && git push --force origin main", cwd=str(wt_dirty))
    assert v_compound is not None and v_compound["decision"] == "deny"
    assert shell_safety.check_destructive_command("git worktree list", cwd=str(repo)) is None


def test_omo_memory_expected_sha256_optimistic_concurrency_and_agreements(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.delenv("OMO_MEMORY_HOME", raising=False)
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    ws = tmp_path / "proj"
    ws.mkdir()
    ident = omo_memory_core.resolve_identity(cwd=str(ws))
    omo_memory_core.mutate_memory(ident, "init", "init")
    omo_memory_core.mutate_memory(ident, "create", "add note", file_path="notes/a.md", description="Test note", file_text="line one")
    note = omo_memory_core.read_note(ident, "notes/a.md")
    sha = note["sha256"]
    assert isinstance(sha, str) and len(sha) == 64

    assert omo_memory_core.mutate_memory(
        ident, "str_replace", "update note", file_path="notes/a.md", old_string="line one", new_string="line two", expected_sha256=sha[:12]
    )["ok"] is True

    with pytest.raises(omo_memory_core.MemoryError, match="base_hash mismatch"):
        omo_memory_core.mutate_memory(
            ident, "str_replace", "stale update", file_path="notes/a.md", old_string="line two", new_string="line three", expected_sha256=sha[:12]
        )

    # Explicitly blank expected_sha256 passed via MCP must be rejected, not silently ignored
    with pytest.raises(omo_memory_core.MemoryError, match="invalid base_hash"):
        omo_memory_mcp.handle_call("omo_memory", {"command": "delete", "file_path": "notes/a.md", "expected_sha256": "   ", "cwd": str(ws)})

    # Agreements mutation also enforces expected_sha256 inside RepoWriteLock
    omo_memory_core.mutate_memory(ident, "agreements", "add rule", agreements_action="add", text="Always verify hashes")
    ag_note = omo_memory_core.read_note(ident, "system/agreements.md")
    ag_sha = ag_note["sha256"]
    with pytest.raises(omo_memory_core.MemoryError, match="base_hash mismatch"):
        omo_memory_core.mutate_memory(ident, "agreements", "stale add", agreements_action="add", text="Second rule", expected_sha256="0" * 64)
    assert omo_memory_core.mutate_memory(
        ident, "agreements", "fresh add", agreements_action="add", text="Second rule", expected_sha256=ag_sha[:16]
    )["ok"] is True


def test_dag_monotonic_generation_survives_invalidate_and_rejects_malformed_sidecar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surface"))
    frozen = "2026-12-30T00:00:00+00:00"
    with patch.object(dag_store, "utc_now", return_value=frozen):
        cache = dag_store.DagCache("gen-test", cwd=str(tmp_path), conv_id="conv-gen")
        n1 = cache.mark_running("step-a")
        assert n1["generation"] == 1
        sig1 = dag_swarm_observer._attempt_sig(n1)
        assert sig1 == f"g1:{frozen}"

        # Invalidate and respawn under frozen clock -> high-water mark yields g2 (never reuses g1)
        cache.invalidate(["step-a"])
        n2 = cache.mark_running("step-a")
        assert n2["generation"] == 2
        sig2 = dag_swarm_observer._attempt_sig(n2)
        assert sig2 == f"g2:{frozen}" and sig2 != sig1

    # Actual sidecar replay: stale g1 sidecar AND malformed targets:[] sidecar must NOT complete g2
    sc_stale = Path(cache.path + ".wf-complete.00000000000000000001-1-aaaaaaaa")
    sc_stale.write_text(json.dumps({"key": "gen-test", "conv_id": "conv-gen", "desc": "stale", "now": frozen, "targets": {"step-a": sig1}}), encoding="utf-8")
    sc_bad = Path(cache.path + ".wf-complete.00000000000000000002-1-bbbbbbbb")
    sc_bad.write_text(json.dumps({"key": "gen-test", "conv_id": "conv-gen", "desc": "bad", "now": frozen, "targets": []}), encoding="utf-8")

    reopened = dag_store.DagCache("gen-test", cwd=str(tmp_path), conv_id="conv-gen")
    assert reopened.summary()["nodes"]["step-a"]["status"] == "running"
    assert reopened.summary()["nodes"]["step-a"]["generation"] == 2
    assert not sc_stale.exists() and not sc_bad.exists()
