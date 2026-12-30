"""Regression suite for v4.2.0 OmO local memory parity (H-1..H-3), persona isolation & live refs (H-4), and selective upstream adapter (H-5)."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
for _p in (str(NATIVE_SCRIPTS), str(BUNDLE_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agent_frontmatter  # noqa: E402
import hook_post_tool  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_pre_tool  # noqa: E402
import omo_installer  # noqa: E402
import omo_memory_bridge  # noqa: E402
import omo_memory_core  # noqa: E402
import omo_memory_ops  # noqa: E402
import omo_memory_recall  # noqa: E402
import omo_paths  # noqa: E402
import omo_upstream_adapter  # noqa: E402
import skill_resolver  # noqa: E402
import transcript_scan  # noqa: E402


def _make_fake_omo(root: Path, ver: str = "5.1.203") -> Path:
    plugin = root / "plugin"
    (plugin / "extensions").mkdir(parents=True)
    for persona in ("kibitzer", "dream", "facts", "reflection"):
        (plugin / "extensions" / f"{persona}-persona.md").write_text(f"# {persona} live {ver}\nbody", encoding="utf-8")
    dbg = plugin / "skills" / "debugging"
    (dbg / "references").mkdir(parents=True)
    (dbg / "SKILL.md").write_text("# debugging\n", encoding="utf-8")
    (dbg / "references" / "playbook.md").write_text("alpha-ref-v1", encoding="utf-8")
    ub = plugin / "skills" / "ultimate-browsing"
    (ub / "references").mkdir(parents=True)
    (ub / "SKILL.md").write_text("# ultimate-browsing\n", encoding="utf-8")
    (ub / "references" / "cloak.md").write_text("forbidden", encoding="utf-8")
    (plugin / "CHANGELOG.md").write_text(f"## [{ver}] - 2026-12-30\n- Highlight A\n- Highlight B\n", encoding="utf-8")
    (root / "package.json").write_text(json.dumps({"name": "omo-ai", "version": ver}), encoding="utf-8")
    return root


def _init_identity(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Dict[str, object]:
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / ".omo" / "memory"))
    ws = tmp_path / "proj"
    ws.mkdir(exist_ok=True)
    ident = omo_memory_core.resolve_identity(cwd=str(ws))
    omo_memory_core.init_repo(ident)
    return omo_memory_core.resolve_identity(cwd=str(ws))


def test_h1_shared_memfs_writer_hook_and_standalone_install_json(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    omo_home = tmp_path / ".omo"
    fake_omo = _make_fake_omo(omo_home / "binary-runtime" / "5.1.203")
    (omo_home / "install.json").write_text(
        json.dumps({"method": "native", "version": "5.1.203"}),
        encoding="utf-8",
    )
    monkeypatch.delenv("OMO_AI_ROOT", raising=False)
    monkeypatch.setenv("OMO_HOME", str(omo_home))
    root, method = omo_paths.resolve_omo_install()
    assert root == str(fake_omo) and method == "standalone"
    assert omo_paths.resolve_omo_version() == "5.1.203"

    # Install strict Omo-Writer commit-msg hook and verify mutate_memory passes it
    ident = _init_identity(tmp_path, monkeypatch)
    hook_p = Path(str(ident["repo"])) / ".git" / "hooks" / "commit-msg"
    hook_p.write_text("#!/bin/sh\ngrep -q '^Omo-Writer: memory-tool$' \"$1\" || exit 1\n", encoding="utf-8")
    hook_p.chmod(hook_p.stat().st_mode | stat.S_IXUSR)
    res = omo_memory_core.mutate_memory(ident, "create", "test writer trailer", file_path="notes/test.md", description="Test note", file_text="hello")
    assert res["ok"] is True


def test_h1_ledger_lock_two_process_contention_and_nudge_overflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ident = _init_identity(tmp_path, monkeypatch)
    for i in range(6):
        omo_memory_core.mutate_memory(ident, "create", f"note {i}", file_path=f"notes/n{i}.md", description=f"Note {i}", file_text=f"body {i}")

    # 1) Five distinct nudges -> all 5 retained and drained cleanly as 2, 2, 1, 0
    for i in range(5):
        r = omo_memory_recall.queue_kibitzer_nudge(ident, "sess-ovf", f"notes/n{i}.md", f"Note {i} records detail {i}.")
        assert r["ok"] is True
    b1 = omo_memory_recall.collect_recalled_memories(ident, "sess-ovf", "", max_items=2)
    b2 = omo_memory_recall.collect_recalled_memories(ident, "sess-ovf", "", max_items=2)
    b3 = omo_memory_recall.collect_recalled_memories(ident, "sess-ovf", "", max_items=2)
    b4 = omo_memory_recall.collect_recalled_memories(ident, "sess-ovf", "", max_items=2)
    assert [len(b1), len(b2), len(b3), len(b4)] == [2, 2, 1, 0]

    # 2) Capacity overflow raises explicitly rather than silently dropping accepted entries
    monkeypatch.setattr(omo_memory_recall, "MAX_PENDING_NUDGES", 2)
    omo_memory_recall.queue_kibitzer_nudge(ident, "sess-cap", "notes/n0.md", "Detail zero.")
    omo_memory_recall.queue_kibitzer_nudge(ident, "sess-cap", "notes/n1.md", "Detail one.")
    with pytest.raises(omo_memory_core.MemoryError, match="full"):
        omo_memory_recall.queue_kibitzer_nudge(ident, "sess-cap", "notes/n2.md", "Detail two.")

    # 3) Crash-safe surfaced & pending commits: both _mark_surfaced failure AND _commit_pending failure preserve 3/3 nudges
    monkeypatch.setattr(omo_memory_recall, "MAX_PENDING_NUDGES", 16)
    for i in range(3):
        omo_memory_recall.queue_kibitzer_nudge(ident, "sess-crash", f"notes/n{i}.md", f"Crash safety {i}.")
    orig_mark = omo_memory_recall._mark_surfaced
    monkeypatch.setattr(omo_memory_recall, "_mark_surfaced", lambda *_a, **_kw: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(OSError, match="disk full"):
        omo_memory_recall.collect_recalled_memories(ident, "sess-crash", "", max_items=2)
    monkeypatch.setattr(omo_memory_recall, "_mark_surfaced", orig_mark)
    orig_commit = omo_memory_recall._commit_pending
    monkeypatch.setattr(omo_memory_recall, "_commit_pending", lambda *_a, **_kw: (_ for _ in ()).throw(OSError("rewrite fail")))
    r1 = omo_memory_recall.collect_recalled_memories(ident, "sess-crash", "", max_items=2)
    monkeypatch.setattr(omo_memory_recall, "_commit_pending", orig_commit)
    r2 = omo_memory_recall.collect_recalled_memories(ident, "sess-crash", "", max_items=2)
    r3 = omo_memory_recall.collect_recalled_memories(ident, "sess-crash", "", max_items=2)
    assert [len(r1), len(r2), len(r3)] == [2, 1, 0]

    # 3b) Transient read error on pending.json MUST NOT delete the queue; deferred ack leaves queue intact until flush
    for i in range(3):
        omo_memory_recall.queue_kibitzer_nudge(ident, "sess-read", f"notes/n{i}.md", f"Read retry {i}.")
    ppath_r = omo_memory_recall._pending_path(ident, "sess-read")
    orig_open = open
    def flaky_open(path, *a, **kw):
        if str(path) == ppath_r and (not a or "r" in str(a[0])):
            raise OSError("transient read error")
        return orig_open(path, *a, **kw)
    monkeypatch.setattr("builtins.open", flaky_open)
    with pytest.raises(OSError, match="transient read error"):
        omo_memory_recall.collect_recalled_memories(ident, "sess-read", "", max_items=2)
    monkeypatch.undo()
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / ".omo" / "memory"))
    assert Path(ppath_r).is_file()
    acks: List[object] = []
    deferred_1 = omo_memory_recall.collect_recalled_memories(ident, "sess-read", "", max_items=2, defer_ack=acks)
    assert len(deferred_1) == 2 and len(acks) == 1
    # Concurrent second selection while lease is active MUST NOT return the same batch; releasing restores immediate retry
    acks_conc: List[object] = []
    deferred_conc = omo_memory_recall.collect_recalled_memories(ident, "sess-read", "", max_items=2, defer_ack=acks_conc)
    assert len(deferred_conc) == 1
    acks_conc[0](True)  # release concurrent selection
    acks[0](True)  # release first selection (simulating failed stdout flush)
    acks2: List[object] = []
    deferred_retry = omo_memory_recall.collect_recalled_memories(ident, "sess-read", "", max_items=2, defer_ack=acks2)
    assert len(deferred_retry) == 2
    # Replacement hint for notes/n0.md enqueued between selection and ack MUST survive older ack and be delivered next
    omo_memory_recall.queue_kibitzer_nudge(ident, "sess-read", "notes/n0.md", "Updated replacement hint zero.")
    acks2[0](False)  # ack older batch -> removes n1 and older n0 rev, keeps newer n0 rev + n2
    acks3: List[object] = []
    deferred_next = omo_memory_recall.collect_recalled_memories(ident, "sess-read", "", max_items=2, defer_ack=acks3)
    assert len(deferred_next) == 2 and any("Updated replacement hint zero." in b for b in deferred_next)
    acks3[0](False)
    assert omo_memory_recall.collect_recalled_memories(ident, "sess-read", "", max_items=2) == []

    # Concurrent ranked prompt-recall MUST NOT duplicate blocks across simultaneous callers & strict surfaced read preserves prior ledger
    omo_memory_core.mutate_memory(ident, "create", "ranked alpha", file_path="notes/quantum-cache.md", description="Quantum cache design", file_text="Quantum cache invalidation strategy.")
    r_acks_a: List[object] = []
    r_acks_b: List[object] = []
    rank_a = omo_memory_recall.collect_recalled_memories(ident, "sess-rank", "explain quantum cache invalidation", max_items=2, defer_ack=r_acks_a)
    rank_b = omo_memory_recall.collect_recalled_memories(ident, "sess-rank", "explain quantum cache invalidation", max_items=2, defer_ack=r_acks_b)
    assert len(rank_a) == 1 and rank_b == [] and omo_memory_recall.CLAIM_TTL_SEC > 25.0
    r_acks_a[0](False)
    assert omo_memory_recall.collect_recalled_memories(ident, "sess-rank", "explain quantum cache invalidation", max_items=2) == []

    # Transient read error on surfaced ledger during _mark_surfaced MUST abort instead of erasing prior records
    lpath = omo_memory_recall._ledger_path(ident, "sess-rank")
    orig_open2 = open
    def flaky_ledger(path, *a, **kw):
        if str(path) == lpath and (not a or "r" in str(a[0])):
            raise OSError("ledger read glitch")
        return orig_open2(path, *a, **kw)
    monkeypatch.setattr("builtins.open", flaky_ledger)
    with pytest.raises(OSError, match="ledger read glitch"):
        omo_memory_recall._mark_surfaced(ident, "sess-rank", [("notes/n0.md", "new hint")])
    monkeypatch.undo()
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / ".omo" / "memory"))
    assert "notes/quantum-cache.md" in omo_memory_recall._surfaced_set(ident, "sess-rank")[1]

    # 4) Cross-platform two-process kernel lock contention + doctor --fix & unlock_lock (case-insensitive) must never unlink runtime-ledger.lock
    import omo_memory_doctor

    ready = tmp_path / "lock_ready"
    locks_dir = Path(str(ident["locks"]))
    locks_dir.mkdir(parents=True, exist_ok=True)
    lock_p = locks_dir / "runtime-ledger.lock"
    holder_code = (
        f"import os, sys, time\n"
        f"sys.path.insert(0, {str(BUNDLE_SCRIPTS)!r})\n"
        f"import omo_memory_recall as r\n"
        f"ident = {dict(ident)!r}\n"
        f"def hold():\n"
        f"    open({str(ready)!r}, 'w').write('1')\n"
        f"    time.sleep(5)\n"
        f"r._with_ledger_lock(ident, hold, timeout_s=5.0)\n"
    )
    proc = subprocess.Popen([sys.executable, "-c", holder_code])
    try:
        for _ in range(150):
            if ready.is_file():
                break
            time.sleep(0.02)
        assert ready.is_file()
        os.utime(lock_p, (time.time() - 3600, time.time() - 3600))
        doc_res = omo_memory_doctor.run_memory_doctor(ident, fix=True)
        assert doc_res["ok"] is True and lock_p.is_file()
        with pytest.raises(omo_memory_core.MemoryError, match="kernel lock"):
            omo_memory_doctor.unlock_lock(ident, str(lock_p), force=True)
        upper_lock = locks_dir / "RUNTIME-LEDGER.LOCK"
        expected_pat = "kernel lock" if upper_lock.exists() else "Lock file not found"
        with pytest.raises(omo_memory_core.MemoryError, match=expected_pat):
            omo_memory_doctor.unlock_lock(ident, str(upper_lock), force=True)
        assert lock_p.is_file()
        ran = {"n": 0}
        with pytest.raises(omo_memory_core.MemoryError, match="busy"):
            omo_memory_recall._with_ledger_lock(ident, lambda: ran.__setitem__("n", ran["n"] + 1), timeout_s=0.15)
        assert ran["n"] == 0
        # Bridge catches lock contention cleanly and still returns `<memory>` projection without aborting hook_pre_invoke
        orig_lock = omo_memory_recall._with_ledger_lock
        monkeypatch.setattr(omo_memory_recall, "_with_ledger_lock", lambda idt, fn, timeout_s=5.0: orig_lock(idt, fn, timeout_s=0.05))
        turn_msgs = omo_memory_bridge.collect_turn_memory(str(tmp_path / "proj"), "sess-busy", "hello", {}, False, is_new_turn=True, is_subagent=False, is_interactive=True)
        assert any("<memory>" in m for m in turn_msgs)
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_h2_compaction_step_zero_lowercase_and_3mib_burst_offsets(tmp_path: Path) -> None:
    # 1) Step zero fires once and does NOT re-fire on ordinary append
    t0 = tmp_path / "step0.jsonl"
    t0.write_text(json.dumps({"type": "CHECKPOINT", "step_index": 0}) + "\n", encoding="utf-8")
    st0: Dict[str, object] = {}
    assert transcript_scan.detect_compaction(str(t0), st0) is True
    assert st0["lastCompactStep"] == 0
    with t0.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps({"type": "TOOL_RESULT", "content": "ok"}) + "\n")
    assert transcript_scan.detect_compaction(str(t0), st0) is False

    # 2) Lowercase plain marker matches case-insensitively
    t_plain = tmp_path / "plain.log"
    t_plain.write_text("line 1\ncontext compacted now\n", encoding="utf-8")
    st_plain: Dict[str, object] = {}
    assert transcript_scan.detect_compaction(str(t_plain), st_plain) is True

    # 3) Second unnumbered CHECKPOINT before a 3 MiB burst preserves true byte offset
    t_big = tmp_path / "burst.jsonl"
    with t_big.open("wb") as fh:
        fh.write(b'{"type":"USER_INPUT","content":"a"}\n' * 300)
        fh.write(b'{"type":"CHECKPOINT"}\n')
    st_big: Dict[str, object] = {}
    assert transcript_scan.detect_compaction(str(t_big), st_big) is True
    with t_big.open("ab") as fh:
        fh.write(b'{"type":"CHECKPOINT"}\n')
        fh.write((b'{"type":"TOOL_RESULT","content":"' + b"x" * 1000 + b'"}\n') * 3100)
    assert transcript_scan.detect_compaction(str(t_big), st_big) is True
    assert transcript_scan.detect_compaction(str(t_big), st_big) is False

    # 3b) Deterministically compacted system record behind 3 MiB burst & exact deep-scan boundary alignment
    with t_big.open("ab") as fh:
        fh.write(json.dumps({"type": "SYSTEM_MESSAGE", "source": "SYSTEM", "content": "Context was deterministically compacted."}).encode("utf-8") + b"\n")
        fh.write((b'{"type":"TOOL_RESULT","content":"' + b"z" * 1000 + b'"}\n') * 3100)
    assert transcript_scan.detect_compaction(str(t_big), st_big) is True

    # 4) Exact 65536-byte aligned checkpoint & unnumbered checkpoint after numbered one in same tail
    t_exact = tmp_path / "exact64k.jsonl"
    cp = b'{"type":"CHECKPOINT"}\n'
    pad_len = transcript_scan.COMPACT_TAIL_BYTES - len(cp)
    with t_exact.open("wb") as fh:
        fh.write(b'{"type":"USER_INPUT","content":"head"}\n')
        fh.write(cp)
        fh.write(b'{"type":"TOOL_RESULT","content":"' + b"y" * (pad_len - 36) + b'"}\n')
    st_exact: Dict[str, object] = {}
    assert transcript_scan.detect_compaction(str(t_exact), st_exact) is True
    with t_exact.open("ab") as fh:
        fh.write(b'{"type":"CHECKPOINT","step_index":5}\n')
        fh.write(b'{"type":"CHECKPOINT"}\n')
    assert transcript_scan.detect_compaction(str(t_exact), st_exact) is True
    with t_exact.open("ab") as fh:
        fh.write(b'{"type":"CHECKPOINT"}\n')
    assert transcript_scan.detect_compaction(str(t_exact), st_exact) is True


def test_h3_default_on_interactive_lifecycle_and_builtin_skill_usage_exclusion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ident = _init_identity(tmp_path, monkeypatch)
    ws = str(tmp_path / "proj")
    st: Dict[str, object] = {"memLastHead": omo_memory_core.head_sha(str(ident["repo"])), "memTurnsSinceSave": 9}
    # Interactive root defaults ON
    msgs = omo_memory_bridge.collect_memory_turn_signals(ws, "c-root", "hello", st, False, is_new_turn=True, is_subagent=False, is_interactive=True)
    assert any("10 user turns" in m for m in msgs)
    # Subagent & non-interactive stay silent
    st_sub: Dict[str, object] = {"memLastHead": omo_memory_core.head_sha(str(ident["repo"])), "memTurnsSinceSave": 9}
    assert omo_memory_bridge.collect_memory_turn_signals(ws, "c-sub", "hello", st_sub, False, is_new_turn=True, is_subagent=True, is_interactive=True) == []
    assert omo_memory_bridge.collect_memory_turn_signals(ws, "c-ni", "hello", st_sub, False, is_new_turn=True, is_subagent=False, is_interactive=False) == []

    # Direct builtin skill mount keys with `builtin:` so it never enters skills-usage.json
    bdir = tmp_path / "builtins"
    (bdir / "mybuiltin").mkdir(parents=True)
    (bdir / "mybuiltin" / "SKILL.md").write_text("# mybuiltin\n", encoding="utf-8")
    monkeypatch.setattr(skill_resolver, "BUILTIN_SKILLS_DIR", str(bdir))
    monkeypatch.setattr(skill_resolver, "BUILTIN_SKILLS_DIRS", (str(bdir), str(bdir)))
    _, mounted = skill_resolver.resolve_skill_mounts(skill_resolver.MountRequest("/builtin:mybuiltin", [], {}, False))
    assert "builtin:mybuiltin" in mounted and "mybuiltin" not in mounted
    omo_memory_recall.record_skills_usage(ident, ["debugging", "builtin:mybuiltin"])
    ledgers = omo_memory_recall.load_runtime_ledgers(ident)
    assert "debugging" in ledgers["skills_usage"] and "builtin:mybuiltin" not in ledgers["skills_usage"]


def test_h4_memory_persona_tool_isolation_and_live_ref_content_digest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1) Static frontmatter audit enforces no write/edit/shell for dream & reflection
    for name in ("dream", "reflection"):
        raw = (REPO_ROOT / "plugins" / "omo-native" / "agents" / f"{name}.md").read_text(encoding="utf-8")
        audit = agent_frontmatter.audit_agent_markdown(name, raw)
        assert audit["ok"] is True, audit["errors"]
        assert "write_file" not in audit["tools"] and "edit_file" not in audit["tools"] and "run_command" not in audit["tools"]

    # 2) Rendered PreToolUse matcher catches direct MCP tools & PostToolUse tags child identity -> PreToolUse enforces isolation + $MEMORY_DIR binding
    import re as _re

    hooks_doc = json.loads((REPO_ROOT / "plugins" / "omo-native" / "hooks.json").read_text(encoding="utf-8"))
    pre_re = _re.compile(hooks_doc["omo-native-pre-tool"]["PreToolUse"][0]["matcher"])
    assert pre_re.match("mcp_omo-bundle_ast-grep_rewrite") and pre_re.match("mcp_omo-bundle_omo-memory_omo_memory_admin")
    assert not pre_re.match("exit_plan_mode")

    monkeypatch.setenv("OMO_SURFACE_BASE", str(tmp_path / "surf"))
    ws_bound = tmp_path / "bound-proj"
    ws_other = tmp_path / "other-proj"
    ws_bound.mkdir(); ws_other.mkdir()
    post_payload = {
        "conversationId": "parent-conv",
        "cwd": str(ws_bound),
        "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "dream", "Role": "Dream", "Prompt": "consolidate"}},
        "toolResult": {"conversationId": "dream-child-1"},
    }
    hook_post_tool.handle_post_tool(json.dumps(post_payload))
    deny_relay = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "dream-child-1",
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "omo-native_relay", "ToolName": "relay_write_file"}},
    }))
    assert deny_relay["decision"] == "deny"
    deny_ast = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "dream-child-1",
        "toolCall": {"name": "mcp_omo-bundle_ast-grep_rewrite", "args": {}},
    }))
    assert deny_ast["decision"] == "deny"
    deny_admin = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "dream-child-1",
        "toolCall": {"name": "mcp_omo-bundle_omo-memory_omo_memory_admin", "args": {"action": "reset"}},
    }))
    assert deny_admin["decision"] == "deny"
    deny_foreign_mem = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "dream-child-1",
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "omo-bundle_omo-memory", "ToolName": "omo_memory", "Arguments": {"command": "create", "cwd": str(ws_other), "file_path": "notes/x.md"}}},
    }))
    assert deny_foreign_mem["decision"] == "deny"
    deny_omit_target = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "dream-child-1",
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "omo-bundle_omo-memory", "ToolName": "omo_memory", "Arguments": {"command": "create", "file_path": "notes/x.md"}}},
    }))
    assert deny_omit_target["decision"] == "deny"
    deny_rel_cwd = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "dream-child-1",
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "omo-bundle_omo-memory", "ToolName": "omo_memory", "Arguments": {"command": "create", "cwd": ".", "file_path": "notes/x.md"}}},
    }))
    assert deny_rel_cwd["decision"] == "deny"
    deny_padded_cwd = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "dream-child-1",
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "omo-bundle_omo-memory", "ToolName": "omo_memory", "Arguments": {"command": "create", "cwd": f" {ws_bound} ", "file_path": "notes/x.md"}}},
    }))
    assert deny_padded_cwd["decision"] == "deny"
    allow_mem = hook_pre_tool.evaluate_pre_tool(json.dumps({
        "conversationId": "dream-child-1",
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "omo-bundle_omo-memory", "ToolName": "omo_memory", "Arguments": {"command": "create", "cwd": str(ws_bound), "file_path": "notes/x.md"}}},
    }))
    assert allow_mem["decision"] == "allow"

    # 3) Same-size edit within 1s invalidates skill_resolver sha16 hermetically even with empty HOME
    fake_omo = _make_fake_omo(tmp_path / "omo-refs")
    monkeypatch.setenv("OMO_AI_ROOT", str(fake_omo))
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.setattr(skill_resolver, "BUNDLE_SKILLS_DIR", str(REPO_ROOT / "plugins" / "omo-bundle" / "skills"))
    ref_file = fake_omo / "plugin" / "skills" / "debugging" / "references" / "playbook.md"
    m1 = skill_resolver._lookup_skill("omo-bundle", "debugging", [])
    assert m1 is not None
    st_before = ref_file.stat()
    ref_file.write_text("alpha-ref-v2", encoding="utf-8")  # exact same byte length
    os.utime(ref_file, (st_before.st_atime, st_before.st_mtime))
    m2 = skill_resolver._lookup_skill("omo-bundle", "debugging", [])
    assert m2 is not None and m1.sha16 != m2.sha16


def test_h4_h5_symlink_containment_upstream_adapt_diff_and_fleet_fault_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_omo = _make_fake_omo(tmp_path / "omo-live")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("SECRET_OUTSIDE", encoding="utf-8")
    (outside / "SKILL.md").write_text("# escaped\n", encoding="utf-8")
    (outside / "references").mkdir()
    (outside / "references" / "leak.md").write_text("LEAK", encoding="utf-8")
    # Symlinked skill dir & symlinked persona file MUST be rejected
    os.symlink(str(outside), str(fake_omo / "plugin" / "skills" / "escaped-skill"))
    (fake_omo / "plugin" / "extensions" / "dream-persona.md").unlink()
    os.symlink(str(outside / "secret.md"), str(fake_omo / "plugin" / "extensions" / "dream-persona.md"))

    monkeypatch.setenv("OMO_AI_ROOT", str(fake_omo))
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    assert omo_upstream_adapter.resolve_live_skill_references("escaped-skill") == []
    assert omo_upstream_adapter.resolve_live_skill_references("ultimate-browsing") == []
    assert omo_memory_ops._load_live_omo_persona("dream") == (None, None, None)
    assert omo_memory_ops._load_live_omo_persona("kibitzer")[2] is not None

    # Adapt -> clean diff -> installer up_to_date triggers adapt
    d0 = omo_upstream_adapter.compute_diff()
    assert d0["update_pending"] is True and "escaped-skill" not in d0["skills_added"]
    ad = omo_upstream_adapter.adapt()
    assert ad["ok"] is True and ad["action"] == "adapted" and "ultimate-browsing" in ad["tos_excluded_blocked"]
    d1 = omo_upstream_adapter.compute_diff()
    assert d1["update_pending"] is False and d1["skills_changed"] == []

    # Day-0 live skill auto-mount for future safe omo skills, auto_adapt_if_needed, and enhanced permitted /ultimate-browsing
    fut = fake_omo / "plugin" / "skills" / "future-safe-skill"
    fut.mkdir(parents=True)
    (fut / "SKILL.md").write_text("# future-safe-skill\nDo safe work.\n", encoding="utf-8")
    monkeypatch.setattr(skill_resolver, "BUNDLE_SKILLS_DIR", str(REPO_ROOT / "plugins" / "omo-bundle" / "skills"))
    assert (REPO_ROOT / "plugins" / "omo-bundle" / "skills" / "visualize" / "SKILL.md").is_file()
    assert (REPO_ROOT / "plugins" / "omo-bundle" / "skills" / "x-search" / "SKILL.md").is_file()
    live_msg, live_mounted = skill_resolver.resolve_skill_mounts(skill_resolver.MountRequest("/future-safe-skill", [], {}, False))
    assert live_msg and "future-safe-skill" in live_mounted and "OmO -> Antigravity" in live_msg
    ub_msg, ub_mounted = skill_resolver.resolve_skill_mounts(skill_resolver.MountRequest("/ultimate-browsing", [], {}, False))
    assert ub_msg and "browser" in ub_mounted and "web-reader" in ub_mounted and "bsk_assist" in ub_msg
    adapted_flag, notice_str = omo_upstream_adapter.auto_adapt_if_needed()
    assert adapted_flag is True and "Auto-adapted" in notice_str
    assert omo_upstream_adapter.auto_adapt_if_needed() == (False, "")

    # Fleet fault isolation: one host fails OS detection, one times out, one succeeds -> ok=False, rc=1, healthy peer preserved
    import hc_fleet_transport

    monkeypatch.setattr(hc_fleet_transport, "list_machines", lambda: [
        {"name": "h-bad-os", "state": "connected"},
        {"name": "h-timeout", "state": "connected"},
        {"name": "h-good", "state": "connected"},
    ])
    def fake_detect(host: str) -> str:
        if host == "h-bad-os":
            raise hc_fleet_transport.FleetDeployError("os probe failed")
        return "linux"
    def fake_run(cmd: List[str], timeout: int = 45) -> subprocess.CompletedProcess:
        if "h-timeout" in cmd:
            raise subprocess.TimeoutExpired(cmd, timeout)
        return subprocess.CompletedProcess(cmd, 0, json.dumps({"ok": True, "action": "up_to_date"}).encode("utf-8"), b"")
    monkeypatch.setattr(hc_fleet_transport, "detect_os", fake_detect)
    monkeypatch.setattr(hc_fleet_transport, "run_hc", fake_run)
    fres, frc = omo_upstream_adapter.adapt_fleet()
    assert frc == 1 and fres["ok"] is False
    by_host = {r["machine"]: r for r in fres["fleet"]}
    assert by_host["h-bad-os"]["ok"] is False and by_host["h-timeout"]["ok"] is False and by_host["h-good"]["ok"] is True
