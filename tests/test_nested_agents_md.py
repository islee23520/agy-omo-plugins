"""Tests for atomic multi-root nested AGENTS.md queue, producers (Python & Rust), and delivery ack."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
CRATE_DIR = REPO_ROOT / "crates" / "agy-omo-core"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import hook_post_tool  # noqa: E402
import hook_state  # noqa: E402
import nested_agents_md  # noqa: E402


def _setup_surface(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    surf = tmp_path / "surface"
    surf.mkdir(exist_ok=True)
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    hook_state._READY_CONV_DIRS.clear()
    return surf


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


def _run_rust_post_tool(
    core_bin: Path, payload: Dict[str, object], surf: Path, iso_tmp: Path  # noqa: OBJECT_OK
) -> None:
    env = dict(
        os.environ,
        OMO_SURFACE_BASE=str(surf),
        OMO_NATIVE_SCRIPTS_DIR=str(NATIVE_SCRIPTS),
        TMPDIR=str(iso_tmp),
        TEMP=str(iso_tmp),
        TMP=str(iso_tmp),
    )
    res = subprocess.run(
        [str(core_bin), "hook", "post-tool"],
        input=json.dumps(payload),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "{}"


def _queue_entries(conv_id: str) -> Dict[str, Dict[str, str]]:
    q_dir = Path(hook_state.conv_dir(conv_id)) / "nested_q"
    if not q_dir.is_dir():
        return {}
    out: Dict[str, Dict[str, str]] = {}
    for p in sorted(q_dir.glob("*.json")):
        out[p.stem] = json.loads(p.read_text(encoding="utf-8"))
    return out


def test_python_producer_queues_statusline_agents_md_and_never_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_surface(tmp_path, monkeypatch)

    cid = "py-statusline-conv"
    out = hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid,
        "cwd": str(REPO_ROOT),
        "workspacePaths": [str(REPO_ROOT)],
        "stepIdx": 2,
        "toolCall": {"name": "read_file", "args": {"Path": str(REPO_ROOT / "statusline" / "statusline.py")}},
    }))
    assert out == {}
    queued = _queue_entries(cid)
    assert len(queued) == 1
    entry = next(iter(queued.values()))
    assert entry["rel_path"] == "statusline/AGENTS.md"
    assert entry["root"] == os.path.realpath(str(REPO_ROOT))
    assert entry["path"] == os.path.realpath(str(REPO_ROOT / "statusline" / "AGENTS.md"))
    assert entry["key"] == nested_agents_md.canonical_key(entry["root"], "statusline/AGENTS.md")

    # Root-level file must NEVER queue root AGENTS.md.
    cid_root = "py-root-only-conv"
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_root,
        "cwd": str(REPO_ROOT),
        "workspacePaths": [str(REPO_ROOT)],
        "stepIdx": 1,
        "toolCall": {"name": "read_file", "args": {"Path": str(REPO_ROOT / "install.py")}},
    })) == {}
    assert _queue_entries(cid_root) == {}

    # Edit/write tools also trigger producer; errored calls do not.
    ws = tmp_path / "ws"
    pkg = ws / "pkg"
    pkg.mkdir(parents=True)
    (ws / "AGENTS.md").write_text("# root\n", encoding="utf-8")
    (pkg / "AGENTS.md").write_text("# pkg rules\n", encoding="utf-8")
    mod = pkg / "mod.py"
    mod.write_text("x = 1\n", encoding="utf-8")

    for idx, tool in enumerate(("edit_file", "write_file", "replace_file_content", "multi_replace_file_content"), 1):
        cid_t = f"py-tool-{tool}"
        assert hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid_t,
            "cwd": str(ws),
            "workspacePaths": [str(ws)],
            "stepIdx": idx,
            "toolCall": {"name": tool, "args": {"Path": str(mod)}},
        })) == {}
        entries = _queue_entries(cid_t)
        assert len(entries) == 1
        assert next(iter(entries.values()))["rel_path"] == "pkg/AGENTS.md"

    cid_err = "py-err-conv"
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid_err,
        "cwd": str(ws),
        "workspacePaths": [str(ws)],
        "error": "read failed",
        "toolCall": {"name": "read_file", "args": {"Path": str(mod)}},
    })) == {}
    assert _queue_entries(cid_err) == {}


def test_rust_producer_and_python_producer_exact_key_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = _setup_surface(tmp_path, monkeypatch)
    iso_tmp = tmp_path / "iso_tmp"
    iso_tmp.mkdir()

    proc = subprocess.run(
        ["cargo", "test", "--manifest-path", str(CRATE_DIR / "Cargo.toml"), "post_tool::tests::nested_agents_md"],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, f"cargo test failed:\n{proc.stdout}\n{proc.stderr}"
    core_bin = _build_rust_core()

    target = str(REPO_ROOT / "statusline" / "statusline.py")
    cid_py = "parity-py-conv"
    cid_rs = "parity-rs-conv"
    payload_base = {
        "cwd": str(REPO_ROOT),
        "workspacePaths": [str(REPO_ROOT)],
        "stepIdx": 4,
        "toolCall": {"name": "read_file", "args": {"Path": target}},
    }

    assert hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_py, **payload_base})) == {}
    _run_rust_post_tool(core_bin, {"conversationId": cid_rs, **payload_base}, surf, iso_tmp)

    py_entries = _queue_entries(cid_py)
    rs_entries = _queue_entries(cid_rs)
    assert len(py_entries) == 1
    assert py_entries == rs_entries

    # Once delivered, Rust producer must skip queuing the same key again.
    key = next(iter(rs_entries.keys()))
    nested_agents_md.ack_delivered(cid_rs, [key])
    assert _queue_entries(cid_rs) == {}
    _run_rust_post_tool(core_bin, {"conversationId": cid_rs, **payload_base}, surf, iso_tmp)
    assert _queue_entries(cid_rs) == {}


def test_multi_root_collision_safety_python_and_rust(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = _setup_surface(tmp_path, monkeypatch)
    iso_tmp = tmp_path / "iso_tmp"
    iso_tmp.mkdir()
    core_bin = _build_rust_core()

    root_a = tmp_path / "root_a"
    root_b = tmp_path / "root_b"
    (root_a / "pkg").mkdir(parents=True)
    (root_b / "pkg").mkdir(parents=True)
    (root_a / "pkg" / "AGENTS.md").write_text("# Root A pkg rules\n", encoding="utf-8")
    (root_b / "pkg" / "AGENTS.md").write_text("# Root B pkg rules\n", encoding="utf-8")
    file_a = root_a / "pkg" / "mod.py"
    file_b = root_b / "pkg" / "mod.py"
    file_a.write_text("A = 1\n", encoding="utf-8")
    file_b.write_text("B = 2\n", encoding="utf-8")
    roots = [str(root_a), str(root_b)]

    # Python producer across both roots
    cid_py = "multi-root-py"
    for fp in (file_a, file_b):
        assert hook_post_tool.handle_post_tool(json.dumps({
            "conversationId": cid_py,
            "cwd": str(root_a),
            "workspacePaths": roots,
            "toolCall": {"name": "read_file", "args": {"Path": str(fp)}},
        })) == {}
    py_entries = _queue_entries(cid_py)
    assert len(py_entries) == 2
    items = nested_agents_md.peek_pending(cid_py, roots)
    assert len(items) == 2
    assert len({it["key"] for it in items}) == 2
    assert {it["content"] for it in items} == {"# Root A pkg rules", "# Root B pkg rules"}
    block = nested_agents_md.format_inject_block(items)
    assert "[omo-native nested-agents-md]" in block
    assert "root_a:pkg/AGENTS.md" in block
    assert "root_b:pkg/AGENTS.md" in block

    # Rust CLI producer across both roots (root_a via Rust fast path, root_b via multi-root path)
    cid_rs = "multi-root-rs"
    for fp in (file_a, file_b):
        _run_rust_post_tool(
            core_bin,
            {
                "conversationId": cid_rs,
                "cwd": str(root_a),
                "workspacePaths": roots,
                "toolCall": {"name": "read_file", "args": {"Path": str(fp)}},
            },
            surf,
            iso_tmp,
        )
    assert _queue_entries(cid_rs) == py_entries


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink semantics")
def test_symlink_escape_rejected_at_queue_and_peek_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = _setup_surface(tmp_path, monkeypatch)
    iso_tmp = tmp_path / "iso_tmp"
    iso_tmp.mkdir()
    core_bin = _build_rust_core()

    ws = tmp_path / "ws"
    outside = tmp_path / "outside"
    (ws / "pkg").mkdir(parents=True)
    (ws / "evil").mkdir(parents=True)
    (ws / "rootlink").mkdir(parents=True)
    (ws / "swap").mkdir(parents=True)
    outside.mkdir(parents=True)

    (ws / "AGENTS.md").write_text("# root agents\n", encoding="utf-8")
    (outside / "AGENTS.md").write_text("# outside secret agents\n", encoding="utf-8")
    secret = outside / "secret.py"
    secret.write_text("SECRET = 1\n", encoding="utf-8")

    # 1. Symlinked target file escaping workspace root
    esc_target = ws / "pkg" / "escape.py"
    esc_target.symlink_to(secret)
    # 2. Symlinked AGENTS.md pointing outside workspace root
    (ws / "evil" / "AGENTS.md").symlink_to(outside / "AGENTS.md")
    evil_code = ws / "evil" / "code.py"
    evil_code.write_text("x = 1\n", encoding="utf-8")
    # 3. Symlinked AGENTS.md pointing to root AGENTS.md
    (ws / "rootlink" / "AGENTS.md").symlink_to(ws / "AGENTS.md")
    rl_code = ws / "rootlink" / "code.py"
    rl_code.write_text("y = 2\n", encoding="utf-8")

    cid_py = "sym-queue-py"
    cid_rs = "sym-queue-rs"
    for fp in (esc_target, evil_code, rl_code):
        payload = {
            "cwd": str(ws),
            "workspacePaths": [str(ws)],
            "toolCall": {"name": "read_file", "args": {"Path": str(fp)}},
        }
        assert hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_py, **payload})) == {}
        _run_rust_post_tool(core_bin, {"conversationId": cid_rs, **payload}, surf, iso_tmp)
    assert _queue_entries(cid_py) == {}
    assert _queue_entries(cid_rs) == {}

    # 4. TOCTOU symlink swap after enqueue + forged queue entries rejected by peek_pending
    swap_agents = ws / "swap" / "AGENTS.md"
    swap_agents.write_text("# legit initially\n", encoding="utf-8")
    swap_code = ws / "swap" / "mod.py"
    swap_code.write_text("z = 3\n", encoding="utf-8")

    cid_peek = "sym-peek-conv"
    keys = nested_agents_md.enqueue_nested_agents(cid_peek, str(swap_code), [str(ws)])
    assert len(keys) == 1
    swap_agents.unlink()
    swap_agents.symlink_to(outside / "AGENTS.md")

    q_dir = Path(hook_state.conv_dir(cid_peek)) / "nested_q"
    (q_dir / "forged_out.json").write_text(
        json.dumps({"key": "forged_out", "root": str(ws), "rel_path": "../outside/AGENTS.md", "path": str(outside / "AGENTS.md")}),
        encoding="utf-8",
    )
    (q_dir / "forged_root.json").write_text(
        json.dumps({"key": "forged_root", "root": str(ws), "rel_path": "AGENTS.md", "path": str(ws / "AGENTS.md")}),
        encoding="utf-8",
    )
    assert nested_agents_md.peek_pending(cid_peek, [str(ws)]) == []


def test_peek_pending_preserves_queue_until_ack_delivered_and_caps_chars(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_surface(tmp_path, monkeypatch)
    ws = tmp_path / "ws"
    deep = ws / "sub" / "deep"
    deep.mkdir(parents=True)
    (ws / "AGENTS.md").write_text("# root ignored\n", encoding="utf-8")
    (ws / "sub" / "AGENTS.md").write_text("# shallow instructions\n", encoding="utf-8")
    (deep / "AGENTS.md").write_text("# deep\n" + ("A" * 5000), encoding="utf-8")
    target = deep / "app.py"
    target.write_text("print(1)\n", encoding="utf-8")

    cid = "peek-ack-conv"
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid,
        "cwd": str(ws),
        "workspacePaths": [str(ws)],
        "toolCall": {"name": "read_file", "args": {"Path": str(target)}},
    })) == {}

    first_peek = nested_agents_md.peek_pending(cid, [str(ws)], max_chars=4096)
    assert [it["rel_path"] for it in first_peek] == ["sub/AGENTS.md", "sub/deep/AGENTS.md"]
    assert len(first_peek[1]["content"]) <= 4096
    assert "[truncated]" in first_peek[1]["content"]

    # Queue must remain completely intact and undelivered before ack_delivered (stale_restart_guard retry safety).
    assert len(_queue_entries(cid)) == 2
    assert hook_state.read_turn_state(cid, "injected_nested_agents") is None
    second_peek = nested_agents_md.peek_pending(cid, [str(ws)], max_chars=4096)
    assert second_peek == first_peek

    # Ack delivery -> unlinks nested_q files, marks delivered, prevents re-queueing.
    delivered_keys: List[str] = [it["key"] for it in first_peek]
    nested_agents_md.ack_delivered(cid, delivered_keys)
    assert _queue_entries(cid) == {}
    assert nested_agents_md.peek_pending(cid, [str(ws)]) == []
    state = hook_state.read_turn_state(cid, "injected_nested_agents")
    assert isinstance(state, dict)
    for k in delivered_keys:
        assert state.get(k) is True

    # Subsequent access queues nothing.
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid,
        "cwd": str(ws),
        "workspacePaths": [str(ws)],
        "toolCall": {"name": "edit_file", "args": {"Path": str(target)}},
    })) == {}
    assert _queue_entries(cid) == {}
    assert nested_agents_md.format_inject_block([]) == ""


def test_hook_pre_invoke_delivers_after_stale_restart_guard_and_acks_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_surface(tmp_path, monkeypatch)
    import hook_pre_invoke  # noqa: PLC0415
    import stale_restart_guard as srg  # noqa: PLC0415

    ws = tmp_path / "ws"
    sub = ws / "pkg"
    sub.mkdir(parents=True)
    (ws / "AGENTS.md").write_text("# root\n", encoding="utf-8")
    (sub / "AGENTS.md").write_text("# pkg scoped convention\n", encoding="utf-8")
    mod = sub / "mod.py"
    mod.write_text("VALUE = 1\n", encoding="utf-8")

    cid = "pre-invoke-guard-conv"
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid,
        "cwd": str(ws),
        "workspacePaths": [str(ws)],
        "toolCall": {"name": "read_file", "args": {"Path": str(mod)}},
    })) == {}
    assert len(_queue_entries(cid)) == 1

    # Simulate active stale_restart_guard returning early -> queue MUST stay intact.
    tpath = tmp_path / "transcript.jsonl"
    tpath.write_text('{"type":"user","text":"hi"}\n', encoding="utf-8")
    srg.activate_guard(cid, {"restart_step": 1, "gap_sec": 300})
    guarded = hook_pre_invoke.process_pre_invoke({
        "conversationId": cid,
        "cwd": str(ws),
        "workspacePaths": [str(ws)],
        "transcriptPath": str(tpath),
        "lastUserInput": "continue",
        "invocationNum": 1,
    })
    guarded_text = "\n".join(s["systemMessage"]["systemMessage"] for s in guarded.get("injectSteps", []))
    assert "[omo-native nested-agents-md]" not in guarded_text
    assert len(_queue_entries(cid)) == 1

    # Clear guard -> next PreInvocation delivers nested AGENTS.md and acks it.
    hook_state.write_turn_state(cid, "stale_restart_guard", {})
    delivered = hook_pre_invoke.process_pre_invoke({
        "conversationId": cid,
        "cwd": str(ws),
        "workspacePaths": [str(ws)],
        "transcriptPath": str(tpath),
        "lastUserInput": "continue",
        "invocationNum": 2,
    })
    delivered_text = "\n".join(s["systemMessage"]["systemMessage"] for s in delivered.get("injectSteps", []))
    assert "[omo-native nested-agents-md]" in delivered_text
    assert "### pkg/AGENTS.md" in delivered_text
    assert "# pkg scoped convention" in delivered_text
    assert _queue_entries(cid) == {}

    # Subsequent PreInvocation does NOT re-inject.
    again = hook_pre_invoke.process_pre_invoke({
        "conversationId": cid,
        "cwd": str(ws),
        "workspacePaths": [str(ws)],
        "transcriptPath": str(tpath),
        "lastUserInput": "continue again",
        "invocationNum": 3,
    })
    again_text = "\n".join(s["systemMessage"]["systemMessage"] for s in again.get("injectSteps", []))
    assert "[omo-native nested-agents-md]" not in again_text


def test_blocker5_rust_production_nested_cwd_workspace_root_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    surf = _setup_surface(tmp_path, monkeypatch)
    iso_tmp = tmp_path / "iso_tmp"
    iso_tmp.mkdir()
    core_bin = _build_rust_core()

    nested_cwd = REPO_ROOT / "plugins" / "omo-native" / "scripts"
    target = nested_cwd / "hook_post_tool.py"
    expected_key = nested_agents_md.canonical_key(
        os.path.realpath(str(REPO_ROOT)), "plugins/omo-native/scripts/AGENTS.md"
    )

    base_payload = {
        "cwd": str(nested_cwd),
        "workspacePaths": [str(REPO_ROOT)],
        "stepIdx": 3,
        "toolCall": {"name": "read_file", "args": {"Path": str(target)}},
    }

    cid_py = "b5-nested-cwd-py"
    assert hook_post_tool.handle_post_tool(json.dumps({"conversationId": cid_py, **base_payload})) == {}
    py_entries = _queue_entries(cid_py)
    assert expected_key in py_entries
    assert py_entries[expected_key]["rel_path"] == "plugins/omo-native/scripts/AGENTS.md"

    # Run Rust production binary with OMO_NATIVE_SCRIPTS_DIR disabled to prove native Rust parity
    cid_rs = "b5-nested-cwd-rs"
    env = dict(
        os.environ,
        OMO_SURFACE_BASE=str(surf),
        OMO_NATIVE_SCRIPTS_DIR=str(tmp_path / "no_scripts"),
        TMPDIR=str(iso_tmp),
        TEMP=str(iso_tmp),
        TMP=str(iso_tmp),
    )
    res = subprocess.run(
        [str(core_bin), "hook", "post-tool"],
        input=json.dumps({"conversationId": cid_rs, **base_payload}),
        env=env,
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == "{}"
    rs_entries = _queue_entries(cid_rs)
    assert expected_key in rs_entries
    assert rs_entries == py_entries


def test_blocker5_hook_pre_invoke_main_acks_only_after_stdout_flush(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_surface(tmp_path, monkeypatch)
    import io  # noqa: PLC0415
    import hook_pre_invoke  # noqa: PLC0415

    ws = tmp_path / "ws"
    sub = ws / "pkg"
    sub.mkdir(parents=True)
    (ws / "AGENTS.md").write_text("# root\n", encoding="utf-8")
    (sub / "AGENTS.md").write_text("# pkg scoped convention\n", encoding="utf-8")
    mod = sub / "mod.py"
    mod.write_text("VALUE = 1\n", encoding="utf-8")

    cid = "b5-flush-ack-conv"
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid,
        "cwd": str(ws),
        "workspacePaths": [str(ws)],
        "toolCall": {"name": "read_file", "args": {"Path": str(mod)}},
    })) == {}
    assert len(_queue_entries(cid)) == 1

    payload_json = json.dumps({
        "conversationId": cid,
        "cwd": str(ws),
        "workspacePaths": [str(ws)],
        "lastUserInput": "continue",
        "invocationNum": 1,
    })

    class FailingStdout(io.StringIO):
        def flush(self) -> None:
            raise OSError("broken pipe")

    monkeypatch.setattr(sys, "stdin", io.StringIO(payload_json))
    monkeypatch.setattr(sys, "stdout", FailingStdout())
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    hook_pre_invoke.main()

    # Failed stdout flush MUST NOT ack nested_q or mark injected_nested_agents
    assert len(_queue_entries(cid)) == 1
    assert hook_state.read_turn_state(cid, "injected_nested_agents") is None

    # Subsequent successful stdout write + flush delivers AND acks
    ok_out = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload_json))
    monkeypatch.setattr(sys, "stdout", ok_out)
    monkeypatch.setattr(sys, "stderr", io.StringIO())
    hook_pre_invoke.main()

    emitted = json.loads(ok_out.getvalue())
    text = "\n".join(s["systemMessage"]["systemMessage"] for s in emitted.get("injectSteps", []))
    assert "[omo-native nested-agents-md]" in text
    assert "# pkg scoped convention" in text
    assert _queue_entries(cid) == {}
    injected = hook_state.read_turn_state(cid, "injected_nested_agents")
    assert isinstance(injected, dict) and len(injected) == 1


def test_blocker9_hook_pre_invoke_main_post_flush_ack_error_never_corrupts_stdout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_surface(tmp_path, monkeypatch)
    import io  # noqa: PLC0415
    import hook_pre_invoke  # noqa: PLC0415

    ws = tmp_path / "ws"
    sub = ws / "pkg"
    sub.mkdir(parents=True)
    (ws / "AGENTS.md").write_text("# root\n", encoding="utf-8")
    (sub / "AGENTS.md").write_text("# pkg scoped convention\n", encoding="utf-8")
    mod = sub / "mod.py"
    mod.write_text("VALUE = 1\n", encoding="utf-8")

    cid = "b9-post-flush-ack-err"
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": cid,
        "cwd": str(ws),
        "workspacePaths": [str(ws)],
        "toolCall": {"name": "read_file", "args": {"Path": str(mod)}},
    })) == {}
    assert len(_queue_entries(cid)) == 1

    payload_json = json.dumps({
        "conversationId": cid,
        "cwd": str(ws),
        "workspacePaths": [str(ws)],
        "lastUserInput": "continue",
        "invocationNum": 1,
    })

    def _boom_ack(_conv_id: str, _keys: List[str]) -> None:
        raise OSError("write failed")

    monkeypatch.setattr(nested_agents_md, "ack_delivered", _boom_ack)
    out_buf = io.StringIO()
    err_buf = io.StringIO()
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload_json))
    monkeypatch.setattr(sys, "stdout", out_buf)
    monkeypatch.setattr(sys, "stderr", err_buf)

    hook_pre_invoke.main()

    raw_stdout = out_buf.getvalue()
    non_empty_lines = [ln for ln in raw_stdout.splitlines() if ln.strip()]
    assert len(non_empty_lines) == 1, f"stdout corrupted with extra JSON document: {raw_stdout!r}"
    parsed = json.loads(raw_stdout)
    text = "\n".join(s["systemMessage"]["systemMessage"] for s in parsed.get("injectSteps", []))
    assert "[omo-native nested-agents-md]" in text
    assert "# pkg scoped convention" in text
    assert "write failed" in err_buf.getvalue()


def test_cap_content_prefers_markdown_heading_and_line_or_word_boundaries() -> None:
    # 1. Markdown heading within upper half -> slices cleanly before the heading
    sec1 = "# Guide\n\n## Overview\n" + ("alpha line\n" * 12)
    sec2 = "\n## Conventions\n" + ("beta rule line\n" * 10)
    sec3 = "\n## Commands\n" + ("gamma cmd line\n" * 20)
    doc = sec1 + sec2 + sec3
    budget = len(sec1) + len(sec2) + 45
    capped = nested_agents_md._cap_content(doc, budget)
    assert len(capped) <= budget
    assert capped.endswith("\n...[truncated]")
    assert "## Conventions" in capped
    assert "## Commands" not in capped
    assert "gamma" not in capped

    # 2. No heading in upper half -> slices on newline before partial bullet (never mid-word like Turn-)
    bullets = "# Rules\n" + "".join(f"- Rule {i:02d}: keep every check deterministic and fast.\n" for i in range(12))
    bullets += "- Two-Stage Confirmation: SessionStart and Turn-1 confirmation required before writing.\n"
    bullets += "- Final rule after the budget.\n"
    # Aim budget right after "Turn-" inside that bullet line
    turn_idx = bullets.index("Turn-") + len("Turn-")
    cap_line = nested_agents_md._cap_content(bullets, turn_idx + len("\n...[truncated]"))
    assert len(cap_line) <= turn_idx + len("\n...[truncated]")
    assert cap_line.endswith("\n...[truncated]")
    assert "Turn-" not in cap_line
    assert "Rule 11:" in cap_line

    # 3. Single long line with spaces -> slices at word boundary (never mid-word)
    prose = " ".join(["SessionStart", "and"] + [f"token{i}" for i in range(30)] + ["Turn-1", "confirmation", "extra"])
    t_pos = prose.index("Turn-") + len("Turn-")
    cap_word = nested_agents_md._cap_content(prose, t_pos + len("\n...[truncated]"))
    assert len(cap_word) <= t_pos + len("\n...[truncated]")
    assert cap_word.endswith("\n...[truncated]")
    assert "Turn-" not in cap_word
    assert cap_word.splitlines()[0].endswith("token29")

    # 4. Boundary cases
    assert nested_agents_md._cap_content("hello", 0) == ""
    assert nested_agents_md._cap_content("hello", 5) == "hello"
    assert len(nested_agents_md._cap_content("hello world", 5)) == 5


def test_skill_resolver_enforces_aggregate_utf8_budget_before_mounting_and_retries_omitted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import skill_resolver  # noqa: PLC0415

    bundle_dir = tmp_path / "bundle_skills"
    empty_dir = tmp_path / "empty_skills"
    empty_dir.mkdir()
    # Create 4 bundle skills with multibyte Korean prose so 900-char previews exceed 6144 UTF-8 bytes combined
    for idx in range(1, 5):
        sdir = bundle_dir / f"ko-skill-{idx}"
        sdir.mkdir(parents=True)
        body = f"# Korean Skill {idx}\n" + (f"한국어 테스트 규칙 {idx} 문장입니다.\n" * 220)
        (sdir / "SKILL.md").write_text(body, encoding="utf-8")

    monkeypatch.setattr(skill_resolver, "BUNDLE_SKILLS_DIR", str(bundle_dir))
    monkeypatch.setattr(skill_resolver, "NATIVE_SKILLS_DIR", str(empty_dir))
    monkeypatch.setattr(skill_resolver, "GLOBAL_SKILL_ROOTS", ())
    monkeypatch.setattr(skill_resolver, "BUILTIN_SKILLS_DIR", str(empty_dir))
    monkeypatch.setattr(skill_resolver, "BUILTIN_SKILLS_DIRS", (str(empty_dir), str(empty_dir)))

    msg1, mounted1 = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest(
            "Use /ko-skill-1 /ko-skill-2 /ko-skill-3 /ko-skill-4",
            [str(tmp_path)],
            {},
            False,
        )
    )
    assert msg1 is not None
    assert len(msg1.encode("utf-8")) <= skill_resolver.MAX_MOUNT_BYTES == 6144
    assert skill_resolver.OMO_COMPAT_DELTA in msg1
    assert len(mounted1) >= 1
    assert len(mounted1) < 4, f"Expected budget omission for later skills, got {mounted1}"

    omitted = [f"ko-skill-{i}" for i in range(1, 5) if f"ko-skill-{i}" not in mounted1]
    assert omitted, "At least one over-budget skill must be omitted from mountedSkills"
    for name in omitted:
        assert f"`{name}`" not in msg1
    for name in mounted1:
        assert f"`{name}`" in msg1

    # Next turn retries the omitted skill cleanly and mounts it within budget
    retry_skill = omitted[0]
    msg2, mounted2 = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest(f"Now run /{retry_skill}", [str(tmp_path)], mounted1, False)
    )
    assert msg2 is not None
    assert len(msg2.encode("utf-8")) <= skill_resolver.MAX_MOUNT_BYTES
    assert retry_skill in mounted2
    assert f"`{retry_skill}`" in msg2
