from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_ROOT = REPO_ROOT / "plugins" / "omo-native"
BUNDLE_ROOT = REPO_ROOT / "plugins" / "omo-bundle"
NATIVE_SCRIPTS = NATIVE_ROOT / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import fabric_subsystems  # noqa: E402


def test_four_subsystem_registry_and_12_mcp_configs() -> None:
    sub = fabric_subsystems.audit_subsystems()
    assert sub["ok"] is True, sub
    assert sub["unclassified_scripts"] == []
    assert sub["missing_mapped_scripts"] == []
    assert sub["duplicate_mappings"] == []
    assert sub["omo_paths_byte_identical"] is True

    mcp = fabric_subsystems.audit_mcp_configs()
    assert mcp["ok"] is True, mcp
    assert mcp["count"] == 12
    assert mcp["issues"] == []


def test_hook_cold_start_latency_and_stdio_hygiene(tmp_path: Path) -> None:
    cases = [
        ("hook_pre_tool.py", {"conversationId": "acp-bench", "toolName": "read_file", "toolArgs": {"Path": "README.md"}}, 80.0),
        ("hook_post_tool.py", {"conversationId": "acp-bench", "toolName": "read_file", "toolArgs": {"Path": "README.md"}}, 80.0),
        ("hook_stop.py", {"conversationId": "acp-bench", "terminationReason": "NO_TOOL_CALL", "workspaceRoots": [str(REPO_ROOT)]}, 80.0),
        ("hook_pre_invoke.py", {"conversationId": "acp-bench", "workspaceRoots": [str(REPO_ROOT)], "lastUserInput": "hi"}, 200.0),
        ("hook_session_start.py", {"conversationId": "acp-bench", "workspaceRoots": [str(REPO_ROOT)]}, 200.0),
    ]
    for mode, extra_env in (("dori", {"DORI_LANE": "synthetic-lane"}), ("acp", {"AGY_CLI_DISABLE_AUTO_UPDATE": "1"})):
        env = dict(os.environ)
        env["OMO_MEMORY_HOME"] = str(tmp_path / f"mem-{mode}")
        env.pop("DORI_LANE", None)
        env.pop("DORI_LANE_KEY", None)
        env.pop("AGY_CLI_DISABLE_AUTO_UPDATE", None)
        env.pop("AGY_ACP", None)
        env.update(extra_env)
        for script, payload, max_ms in cases:
            raw_in = json.dumps({**payload, "conversationId": f"{mode}-bench"}).encode("utf-8")
            samples: list[float] = []
            last_stdout = ""
            for _ in range(5):
                t0 = time.perf_counter()
                proc = subprocess.run(
                    [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / script)],
                    input=raw_in, capture_output=True, env=env, timeout=10,
                )
                samples.append((time.perf_counter() - t0) * 1000.0)
                assert proc.returncode == 0, f"{mode}/{script} failed: {proc.stderr.decode('utf-8', 'replace')}"
                last_stdout = proc.stdout.decode("utf-8", "replace").strip()
                parsed = json.loads(last_stdout)
                assert isinstance(parsed, dict), f"{mode}/{script} emitted non-object JSON"
                assert "\n" not in last_stdout, f"{mode}/{script} emitted stray multi-line stdout"
                assert "ACTION REQUIRED" not in last_stdout, f"{mode}/{script} emitted interactive ACTION REQUIRED nag"
                assert "call `ask_question` to ask whether" not in last_stdout, f"{mode}/{script} emitted interactive ask_question nag"
            median_ms = sorted(samples)[2]
            assert median_ms < max_ms, f"{mode}/{script} median cold-start {median_ms:.1f}ms >= {max_ms:.1f}ms"


def test_bundle_and_native_mcp_fallbacks_clean_stdio(tmp_path: Path) -> None:
    empty_path = os.path.dirname(sys.executable)
    env = dict(os.environ, HOME=str(tmp_path), PATH=empty_path, OMO_AI_ROOT=str(tmp_path / "missing"), FAP_DRIVERS_ROOT=str(tmp_path / "missing"))
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    raw_in = "\n".join(json.dumps(r) for r in reqs) + "\n"
    servers = [
        (NATIVE_SCRIPTS / "computer_use_mcp.py", "omo-bundle-computer-fallback", "computer_status"),
        (NATIVE_SCRIPTS / "lsp_mcp.py", "omo-bundle-lsp-fallback", "lsp_status"),
        (NATIVE_SCRIPTS / "sessions_mcp.py", "omo-bundle-sessions-fallback", "sessions_status"),
        (NATIVE_SCRIPTS / "fap_mcp.py", "omo-native-fap-fallback", "fap_status"),
        (BUNDLE_ROOT / "scripts" / "ast_grep_mcp.py", "omo-bundle-ast-grep-fallback", "ast_grep_status"),
        (BUNDLE_ROOT / "scripts" / "bsk_mcp.py", "omo-bundle-bsk-fallback", "bsk_status"),
    ]
    for script, expected_name, expected_tool in servers:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-I", str(script)],
            input=raw_in,
            capture_output=True,
            text=True,
            env=env,
            timeout=10,
        )
        assert proc.returncode == 0, f"{script.name} stderr: {proc.stderr}"
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        assert len(lines) == 2, f"{script.name} stray stdout: {proc.stdout!r}"
        init_res = json.loads(lines[0])["result"]
        list_res = json.loads(lines[1])["result"]
        assert init_res["serverInfo"]["name"] == expected_name
        assert [t["name"] for t in list_res["tools"]] == [expected_tool]


def test_live_agy_acp_initialize_stdio_hygiene() -> None:
    agy_bin = shutil.which("agy")
    if not agy_bin:
        return
    req = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}}) + "\n"
    proc = subprocess.run(
        [agy_bin, "acp", "--disable-telemetry"],
        input=req,
        capture_output=True,
        text=True,
        timeout=15,
    )
    lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
    assert len(lines) == 1, f"agy acp emitted unexpected stdout lines: {proc.stdout!r} stderr={proc.stderr!r}"
    obj = json.loads(lines[0])
    assert obj.get("id") == 1
    assert obj.get("result", {}).get("protocolVersion") == 1
