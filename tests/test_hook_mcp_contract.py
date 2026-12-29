from __future__ import annotations

import ast
import ctypes
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_DIR = REPO_ROOT / "plugins" / "omo-native"
NATIVE_SCRIPTS = NATIVE_DIR / "scripts"
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
for _p in (str(NATIVE_SCRIPTS), str(BUNDLE_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agy_omo_shortcuts  # noqa: E402
import fap_installer  # noqa: E402
import fap_mcp  # noqa: E402
import hook_pre_tool  # noqa: E402
import hook_stop  # noqa: E402
import omo_harness_catalog  # noqa: E402
import omo_memory_git  # noqa: E402
import omo_memory_win  # noqa: E402
import proc_liveness  # noqa: E402
import surface_guards  # noqa: E402

CANONICAL_MCP_TOOLS: dict[str, frozenset[str]] = {
    "omo-native_lsp": frozenset({
        "diagnostics", "find_references", "format", "goto_definition",
        "install_decision", "prepare_rename", "rename", "status", "symbols",
        "apply_edit", "safe_apply_edit", "safe_edit", "rename_symbol",
        "commit_session", "refactor", "replace_symbol_body",
        "insert_after_symbol", "insert_before_symbol", "safe_delete_symbol",
        "get_diagnostics", "list_symbols",
    }),
    "omo-bundle_ast-grep": frozenset({"rewrite", "scan", "search"}),
    "omo-native_relay": frozenset({
        "relay_edit_file", "relay_fanout", "relay_grep", "relay_list_machines",
        "relay_read_file", "relay_shell", "relay_thread_close", "relay_thread_create",
        "relay_thread_list", "relay_thread_read", "relay_thread_send", "relay_write_file",
    }),
    "omo-native_agents": frozenset({
        "discover", "harness_catalog", "hc_kill", "hc_launch", "hc_send",
        "hc_status", "hc_wait", "probe", "route", "run",
    }),
}


def _load_hooks_matchers() -> tuple[re.Pattern[str], re.Pattern[str]]:
    hooks = json.loads((NATIVE_DIR / "hooks.json").read_text(encoding="utf-8"))
    pre = hooks["omo-native-pre-tool"]["PreToolUse"][0]["matcher"]
    post = hooks["omo-native-post-tool"]["PostToolUse"][0]["matcher"]
    return re.compile(f"^(?:{pre})$"), re.compile(f"^(?:{post})$")


def test_hooks_json_matchers_cover_all_python_handlers() -> None:
    pre_re, post_re = _load_hooks_matchers()
    assert pre_re.match("run_workflow")
    assert post_re.match("run_workflow")

    pre_src = (NATIVE_SCRIPTS / "hook_pre_tool.py").read_text(encoding="utf-8")
    tree = ast.parse(pre_src)
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Attribute) and node.left.attr == "tool_name":
            for comp in node.comparators:
                if isinstance(comp, ast.Constant) and isinstance(comp.value, str) and comp.value != "call_mcp_tool":
                    assert pre_re.match(comp.value), f"PreToolUse matcher missing {comp.value}"
                elif isinstance(comp, ast.Tuple):
                    for elt in comp.elts:
                        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
                            assert pre_re.match(elt.value), f"PreToolUse matcher missing {elt.value}"

    for tool in surface_guards.LOOKUP_TOOLS | surface_guards.MCP_MUTATING_DIRECT | {"run_workflow"}:
        assert post_re.match(tool), f"PostToolUse matcher missing {tool}"
    assert pre_re.match("invoke_subagent")


def test_mcp_tool_names_match_live_or_canonical_schemas() -> None:
    hooks_text = (NATIVE_DIR / "hooks.json").read_text(encoding="utf-8")
    refs = set(re.findall(r"mcp_(omo-(?:native|bundle)_[a-z-]+)_([a-z_]+)", hooks_text))
    refs |= {
        m.groups()
        for t in (surface_guards.LOOKUP_TOOLS | surface_guards.MCP_MUTATING_DIRECT)
        for m in [re.match(r"^mcp_(omo-(?:native|bundle)_[a-z-]+)_([a-z_]+)$", t)]
        if m
    }
    assert ("omo-native_lsp", "find_references") in refs
    assert ("omo-native_lsp", "goto_definition") in refs
    assert ("omo-native_lsp", "prepare_rename") in refs
    assert ("omo-native_lsp", "references") not in refs
    assert ("omo-native_lsp", "definition") not in refs

    mcp_root = Path.home() / ".gemini" / "antigravity-cli" / "mcp"
    for server, tool in sorted(refs):
        live_dir = mcp_root / server
        if live_dir.is_dir() and server != "omo-native_lsp":
            live_tools = {p.stem for p in live_dir.glob("*.json")}
            if live_tools:
                assert tool in live_tools, f"{server}.{tool} missing from live MCP schemas"
                continue
        if server in CANONICAL_MCP_TOOLS:
            assert tool in CANONICAL_MCP_TOOLS[server], f"{server}.{tool} missing from canonical set"


def test_native_agy_tools_are_never_overridden_or_blocked(tmp_path: Path) -> None:
    import hook_post_tool  # noqa: PLC0415

    pre_re, post_re = _load_hooks_matchers()
    for native_tool in ("exit_plan_mode", "teamwork", "schedule"):
        assert not pre_re.match(native_tool), f"PreToolUse must not gate {native_tool}"
    for native_tool in ("exit_plan_mode", "teamwork", "schedule"):
        assert not post_re.match(native_tool), f"PostToolUse must not gate {native_tool}"
    assert pre_re.match("swarm") and post_re.match("swarm") and post_re.match("post_message")
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-native", "cwd": str(tmp_path), "toolCall": {"name": "swarm", "args": {"action": "status"}},
    })) == {}

    for tc in (
        {"name": "invoke_subagent", "args": {"TypeName": "teamwork", "Prompt": "coordinate"}},
        {"name": "swarm", "args": {"action": "status"}},
    ):
        verdict = hook_pre_tool.evaluate_pre_tool(json.dumps({
            "conversationId": "c-native", "cwd": str(tmp_path), "toolCall": tc,
        }))
        assert verdict == {"decision": "allow"}

    assert hook_stop.evaluate_stop({
        "conversationId": "c-native", "workspacePaths": [str(tmp_path)],
        "terminationReason": "NO_TOOL_CALL", "fullyIdle": False,
    }) == {}
    assert hook_stop.evaluate_stop({
        "conversationId": "c-native", "workspacePaths": [str(tmp_path)],
        "terminationReason": "NO_TOOL_CALL", "fullyIdle": True,
    }) == {}


def test_camelcase_hooks_md_payload_subprocess_replay(tmp_path: Path) -> None:
    env = dict(os.environ, HOME=str(tmp_path), OMO_SURFACE_HOME=str(tmp_path / "surf"))
    base = {
        "conversationId": "c-replay-1",
        "workspacePaths": [str(tmp_path)],
        "transcriptPath": str(tmp_path / "transcript.jsonl"),
        "artifactDirectoryPath": str(tmp_path / "artifacts"),
        "stepIdx": 1,
        "cwd": str(tmp_path),
    }
    cases = [
        ("hook_session_start.py", {**base, "hookEventName": "SessionStart", "modelName": "auto"}),
        ("hook_pre_tool.py", {**base, "hookEventName": "PreToolUse", "toolCall": {"id": "t1", "name": "run_workflow", "args": {"Description": "demo", "Script": "phase('a')"}}}),
        ("hook_post_tool.py", {**base, "hookEventName": "PostToolUse", "toolCall": {"id": "t1", "name": "mcp_omo-native_lsp_find_references", "args": {}}}),
        ("hook_pre_invoke.py", {**base, "hookEventName": "PreInvocation", "invocationNum": 0, "initialNumSteps": 0, "lastUserInput": "hello"}),
        ("hook_stop.py", {**base, "hookEventName": "Stop", "terminationReason": "NO_TOOL_CALL", "fullyIdle": True, "executionNum": 0}),
    ]
    for script, payload in cases:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / script)],
            input=json.dumps(payload), env=env, capture_output=True, text=True, timeout=15,
        )
        assert proc.returncode == 0, f"{script} stderr={proc.stderr}"
        out = json.loads(proc.stdout)
        assert isinstance(out, dict)
        if script == "hook_post_tool.py":
            assert out == {}
        for step in out.get("injectSteps", []):
            if "systemMessage" in step:
                assert "metadata" not in step["systemMessage"], f"{script} emitted forbidden metadata map"


def test_fap_windows_guard_and_pre_init_crash_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with monkeypatch.context() as mp:
        mp.setattr(fap_installer, "IS_WIN", True)
        called = []
        mp.setattr(fap_mcp.subprocess, "Popen", lambda *a, **k: called.append(a))
        captured: list[str] = []
        mp.setattr(fap_mcp, "serve_fallback", lambda reason, *a: captured.append(reason))
        fap_mcp.main()
        assert called == []
        assert captured and "libSystem.B.dylib" in captured[0] and "libc.so.6" in captured[0] and "omo-native_relay" in captured[0]

        mp.setattr(agy_omo_shortcuts.subprocess, "call", lambda *a, **k: called.append(a) or 0)
        assert agy_omo_shortcuts._dispatch_fap(["harnesses"], str(NATIVE_SCRIPTS)) == 1
        assert called == []
        err = capsys.readouterr().err
        assert "agy-omo fap status" in err and "omo-native_relay" in err

    # Subprocess pre-initialize crash test using fake bun printing libc.so.6 error & exiting 1.
    fake_bun = tmp_path / "bun"
    fake_bun.write_text(
        f"#!{sys.executable}\nimport sys\nif sys.argv[1:] == ['--version']:\n    print('1.5.0')\n    sys.exit(0)\nsys.stderr.write('error: Failed to open library \"libc.so.6\": error code 126\\n')\nsys.exit(1)\n",
        encoding="utf-8",
    )
    fake_bun.chmod(0o755)
    fap_root = tmp_path / "fap"
    (fap_root / "scripts").mkdir(parents=True)
    (fap_root / "scripts" / "cli.ts").write_text("// stub\n", encoding="utf-8")
    env = dict(os.environ, HOME=str(tmp_path), PATH=str(tmp_path), FAP_DRIVERS_ROOT=str(fap_root))
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "fap_status", "arguments": {}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "fap_mcp.py")],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        env=env, capture_output=True, text=True, timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    replies = [json.loads(ln) for ln in proc.stdout.strip().splitlines() if ln.strip()]
    assert [r["id"] for r in replies] == [1, 2, 3, 4]
    assert replies[0]["result"]["serverInfo"]["name"] == "omo-native-fap-fallback"
    assert [t["name"] for t in replies[2]["result"]["tools"]] == ["fap_status"]
    assert replies[3]["result"]["isError"] is True
    assert "libc.so.6" in replies[3]["result"]["content"][0]["text"]


def test_fap_mcp_bun_version_guard_ping_before_init_and_buffer_overflow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fap_root = tmp_path / "fap"
    (fap_root / "scripts").mkdir(parents=True)
    (fap_root / "scripts" / "cli.ts").write_text("// stub\n", encoding="utf-8")

    # (a) Bun 1.4.5 triggers serve_fallback with upgrade message
    with monkeypatch.context() as mp:
        mp.setattr(fap_installer, "IS_WIN", False)
        mp.setattr(fap_installer, "find_bun", lambda: "/usr/bin/bun")
        mp.setattr(fap_installer, "find_fap_drivers_root", lambda: str(fap_root))
        mp.setattr(fap_installer, "_read_bun_version", lambda _b: "1.4.5")
        called: list[object] = []  # noqa: OBJECT_OK
        mp.setattr(fap_mcp.subprocess, "Popen", lambda *a, **k: called.append(a))
        captured: list[str] = []
        mp.setattr(fap_mcp, "serve_fallback", lambda reason, *a: captured.append(reason))
        fap_mcp.main()
        assert called == []
        assert len(captured) == 1
        assert "1.5.0" in captured[0] and "bun upgrade" in captured[0]

    # (b) ping response before initialize response does NOT prematurely latch initialized_evt
    ping_bun = tmp_path / "bun_ping"
    ping_bun.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "if sys.argv[1:] == ['--version']:\n"
        "    print('1.5.0')\n"
        "    sys.exit(0)\n"
        "for line in sys.stdin:\n"
        "    msg = json.loads(line)\n"
        "    if msg.get('method') == 'ping':\n"
        "        sys.stdout.write(json.dumps({'jsonrpc': '2.0', 'id': msg['id'], 'result': {}}) + '\\n')\n"
        "        sys.stdout.flush()\n"
        "        sys.exit(1)\n",
        encoding="utf-8",
    )
    ping_bun.chmod(0o755)
    bin_dir_b = tmp_path / "bin_b"
    bin_dir_b.mkdir()
    (bin_dir_b / "bun").symlink_to(ping_bun)
    env_b = dict(os.environ, HOME=str(tmp_path), PATH=str(bin_dir_b), FAP_DRIVERS_ROOT=str(fap_root))
    reqs_b = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "ping", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "fap_status", "arguments": {}}},
    ]
    proc_b = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "fap_mcp.py")],
        input="\n".join(json.dumps(r) for r in reqs_b) + "\n",
        env=env_b, capture_output=True, text=True, timeout=15,
    )
    assert proc_b.returncode == 0, proc_b.stderr
    replies_b = [json.loads(ln) for ln in proc_b.stdout.strip().splitlines() if ln.strip()]
    init_replies = [r for r in replies_b if r.get("id") == 1]
    assert len(init_replies) == 1
    assert init_replies[0]["result"]["serverInfo"]["name"] == "omo-native-fap-fallback"
    call_replies = [r for r in replies_b if r.get("id") == 4]
    assert len(call_replies) == 1 and call_replies[0]["result"]["isError"] is True
    assert "before initialize" in call_replies[0]["result"]["content"][0]["text"]

    # (c) >32 pre-init queued lines trigger explicit buffer-overflow fallback instead of silent drop
    slow_bun = tmp_path / "bun_slow"
    slow_bun.write_text(
        f"#!{sys.executable}\n"
        "import sys, time\n"
        "if sys.argv[1:] == ['--version']:\n"
        "    print('1.5.0')\n"
        "    sys.exit(0)\n"
        "time.sleep(10)\n",
        encoding="utf-8",
    )
    slow_bun.chmod(0o755)
    bin_dir_c = tmp_path / "bin_c"
    bin_dir_c.mkdir()
    (bin_dir_c / "bun").symlink_to(slow_bun)
    env_c = dict(os.environ, HOME=str(tmp_path), PATH=str(bin_dir_c), FAP_DRIVERS_ROOT=str(fap_root))
    reqs_c = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}]
    reqs_c.extend({"jsonrpc": "2.0", "id": i, "method": "ping", "params": {}} for i in range(2, 35))
    reqs_c.append({"jsonrpc": "2.0", "id": 35, "method": "tools/call", "params": {"name": "fap_status", "arguments": {}}})
    proc_c = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "fap_mcp.py")],
        input="\n".join(json.dumps(r) for r in reqs_c) + "\n",
        env=env_c, capture_output=True, text=True, timeout=15,
    )
    assert proc_c.returncode == 0, proc_c.stderr
    replies_c = [json.loads(ln) for ln in proc_c.stdout.strip().splitlines() if ln.strip()]
    assert [r["id"] for r in replies_c] == list(range(1, 36))
    assert replies_c[0]["result"]["serverInfo"]["name"] == "omo-native-fap-fallback"
    assert replies_c[-1]["result"]["isError"] is True
    assert "exceeded 32 messages" in replies_c[-1]["result"]["content"][0]["text"]


def test_git_optional_locks_and_win32_pid_liveness(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[list[str], dict[str, str]]] = []

    def fake_run(argv, **kwargs):
        seen.append((list(argv), dict(kwargs.get("env") or {})))
        return subprocess.CompletedProcess(argv, 0, b"", b"")

    monkeypatch.setattr(omo_memory_git.subprocess, "run", fake_run)
    for ro in (["rev-parse", "HEAD"], ["ls-tree", "HEAD"], ["show", "HEAD:a"], ["status"], ["log"], ["diff"], ["cat-file", "-t", "HEAD"], ["remote", "get-url", "origin"]):
        omo_memory_git.git_run("/tmp", ro)
        assert seen[-1][1].get("GIT_OPTIONAL_LOCKS") == "0", f"expected GIT_OPTIONAL_LOCKS=0 for {ro}"
    for rw in (["init"], ["add", "."], ["commit", "-m", "x"], ["rm", "a"], ["mv", "a", "b"], ["remote", "set-url", "origin", "u"]):
        monkeypatch.delenv("GIT_OPTIONAL_LOCKS", raising=False)
        omo_memory_git.git_run("/tmp", rw)
        assert "GIT_OPTIONAL_LOCKS" not in seen[-1][1], f"must not force GIT_OPTIONAL_LOCKS for {rw}"

    class _FakeFn:
        def __init__(self, impl):
            self.impl = impl
            self.argtypes = None
            self.restype = None

        def __call__(self, *args):
            return self.impl(*args)

    state = {"handle": 42, "exit_code": 259, "last_err": 0, "closed": []}

    class _FakeKernel32:
        def __init__(self):
            self.OpenProcess = _FakeFn(lambda _a, _b, _p: state["handle"])
            self.GetExitCodeProcess = _FakeFn(lambda _h, ref: (setattr(ref._obj, "value", state["exit_code"]) or 1))
            self.CloseHandle = _FakeFn(lambda h: state["closed"].append(h) or 1)

    if not hasattr(ctypes, "WinDLL"):
        monkeypatch.setattr(ctypes, "WinDLL", lambda *_a, **_k: _FakeKernel32(), raising=False)
    else:
        monkeypatch.setattr(ctypes, "WinDLL", lambda *_a, **_k: _FakeKernel32())
    if not hasattr(ctypes, "get_last_error"):
        monkeypatch.setattr(ctypes, "get_last_error", lambda: state["last_err"], raising=False)
    else:
        monkeypatch.setattr(ctypes, "get_last_error", lambda: state["last_err"])

    from ctypes import wintypes
    if not hasattr(wintypes, "HANDLE"):
        pytest.skip("ctypes.wintypes missing HANDLE on platform")

    for mod, fn in ((omo_memory_win, omo_memory_win.pid_alive), (proc_liveness, proc_liveness.is_pid_alive)):
        monkeypatch.setattr(mod.os, "name", "nt")
        state.update(handle=42, exit_code=259, last_err=0, closed=[])
        assert fn(1234) is True and state["closed"] == [42]
        state.update(handle=42, exit_code=0, last_err=0, closed=[])
        assert fn(1234) is False and state["closed"] == [42]
        state.update(handle=0, exit_code=0, last_err=5, closed=[])
        assert fn(1234) is True
        state.update(handle=0, exit_code=0, last_err=87, closed=[])
        assert fn(1234) is False
        assert fn(True) is False and fn(False) is False and fn(0) is False and fn(-5) is False


def test_omo_51164_catalog_native_owned_and_runtime_files() -> None:
    cat = omo_harness_catalog.build_catalog()
    expected = {
        "question-gates", "model-profile", "fallback-architect", "native-badge",
        "config-watch", "js-kernel-guard", "rollback-migrate.js",
    }
    assert expected.issubset(set(cat["native_owned_components"].keys()))
    if os.path.isdir(os.path.join(cat["omo_root"], "plugin", "runtime")):
        assert "rollback-migrate.js" in cat["runtime_files"]
