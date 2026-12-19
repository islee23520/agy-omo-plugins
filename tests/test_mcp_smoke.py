from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"


@pytest.mark.parametrize(
    ("script_path", "expected_any_tool", "status_tool"),
    [
        (NATIVE_SCRIPTS / "lsp_mcp.py", ("find_references", "lsp_status"), "lsp_status"),
        (NATIVE_SCRIPTS / "sessions_mcp.py", ("sessions_list", "sessions_status"), "sessions_status"),
        (NATIVE_SCRIPTS / "computer_use_mcp.py", ("desktop_windows", "computer_status"), "computer_status"),
        (NATIVE_SCRIPTS / "fap_mcp.py", ("harnesses", "fap_status"), "fap_status"),
        (BUNDLE_SCRIPTS / "ast_grep_mcp.py", ("search", "ast_grep_status"), "ast_grep_status"),
        (BUNDLE_SCRIPTS / "bsk_mcp.py", ("bsk_session", "bsk_status"), "bsk_status"),
        (BUNDLE_SCRIPTS / "omo_memory_mcp.py", ("omo_memory_status",), "omo_memory_status"),
    ],
)
def test_mcp_servers_complete_stdio_initialize_and_tools_list(
    tmp_path: Path, script_path: Path, expected_any_tool: tuple[str, ...], status_tool: str
) -> None:
    env = dict(os.environ, HOME=str(tmp_path), PATH=os.path.dirname(sys.executable), BSK_BIN=str(tmp_path / "missing-bsk"))
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
    ]
    proc = subprocess.run(
        [sys.executable, "-I", str(script_path)],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    resps = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert [r["id"] for r in resps] == [1, 2]
    names = {t["name"] for t in resps[1]["result"]["tools"]}
    assert any(tok in names for tok in expected_any_tool), f"Expected one of {expected_any_tool} in {names}"

    call_tool = next(tok for tok in expected_any_tool if tok in names) if status_tool not in names else status_tool
    call_req = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": call_tool, "arguments": {}}},
    ]
    call_proc = subprocess.run(
        [sys.executable, "-I", str(script_path)],
        input="\n".join(json.dumps(r) for r in call_req) + "\n",
        env=env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert call_proc.returncode == 0
    call_resps = [json.loads(line) for line in call_proc.stdout.strip().splitlines() if line.strip()]
    assert len(call_resps) == 2 and "content" in call_resps[1]["result"]
