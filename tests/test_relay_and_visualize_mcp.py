from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import relay_core  # noqa: E402
import visualize_mcp  # noqa: E402


def _call_mcp(script_name: str, requests: list[dict[str, object]], env: dict[str, str] | None = None) -> list[dict[str, object]]:  # noqa: OBJECT_OK
    script = str(SCRIPTS_DIR / script_name)
    stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"
    proc = subprocess.run(
        [sys.executable, "-I", script],
        input=stdin_payload,
        env=env or dict(os.environ),
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert proc.returncode == 0, f"{script_name} failed: {proc.stderr}"
    return [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]


def test_relay_mcp_stdio_roundtrip_and_policy_guard(tmp_path: Path) -> None:
    target_file = tmp_path / "sample" / "hello.txt"
    responses = _call_mcp(
        "relay_mcp.py",
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "relay_shell", "arguments": {"machine": "local", "command": "echo relay-ok"}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "relay_write_file", "arguments": {"machine": "local", "path": str(target_file), "content": "alpha\nbeta\n"}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "relay_edit_file", "arguments": {"machine": "local", "path": str(target_file), "exact": "beta", "replacement": "gamma"}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "relay_read_file", "arguments": {"machine": "local", "path": str(target_file)}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "relay_grep", "arguments": {"machine": "local", "directory": str(tmp_path), "pattern": "gamma"}}},
            {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "relay_thread_create", "arguments": {"template": "agy-orch", "prompt": "blocked"}}},
        ],
    )
    assert [r["id"] for r in responses] == [1, 2, 3, 4, 5, 6, 7, 8]
    tool_names = {t["name"] for t in responses[1]["result"]["tools"]}
    assert {
        "relay_list_machines", "relay_shell", "relay_fanout",
        "relay_read_file", "relay_write_file", "relay_edit_file", "relay_grep",
        "relay_thread_list", "relay_thread_create", "relay_thread_read",
        "relay_thread_send", "relay_thread_close",
    }.issubset(tool_names)

    shell_out = json.loads(responses[2]["result"]["content"][0]["text"])
    assert shell_out["kind"] == "fulfilled"
    assert "relay-ok" in shell_out["value"]["stdout"]

    read_out = json.loads(responses[5]["result"]["content"][0]["text"])
    assert read_out["ok"] is True
    assert "gamma" in read_out["content"]

    grep_out = json.loads(responses[6]["result"]["content"][0]["text"])
    assert grep_out["ok"] is True and len(grep_out["matches"]) == 1

    assert responses[7]["result"]["isError"] is True
    blocked = json.loads(responses[7]["result"]["content"][0]["text"])
    assert blocked["blocked"] is True
    assert blocked["policy"] == "no-subordinate-agy-under-hc"


def test_relay_fanout_isolates_offline_and_failing_targets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        relay_core,
        "list_machines",
        lambda: {
            "ok": True,
            "machines": [
                {"name": "local", "online": True, "state": "connected"},
                {"name": "offline-box", "online": False, "state": "offline", "why": "disconnected"},
                {"name": "failing-box", "online": True, "state": "connected"},
            ],
        },
    )

    def fake_shell(machine: str, command: str, cwd: str | None = None, timeout_seconds: int = 30) -> dict[str, object]:  # noqa: OBJECT_OK
        if machine == "failing-box":
            return {"kind": "rejected", "machine": machine, "error": {"code": "host_unavailable", "message": "unreachable"}}
        return {"kind": "fulfilled", "machine": machine, "value": {"exitCode": 0, "stdout": "ok\n", "stderr": ""}}

    monkeypatch.setattr(relay_core, "run_shell", fake_shell)
    res = relay_core.fanout_shell("echo hi", machines="all")
    assert res["ok"] is True
    assert res["summary"] == {"fulfilled": 1, "rejected": 1, "skipped": 1}


def test_visualize_mcp_stdio_roundtrip_accepts_clean_and_blocks_external_network(tmp_path: Path) -> None:
    clean_html = (
        "<!doctype html><html><head><style>"
        ":root{color-scheme:light dark;}"
        "body{font-family:var(--font-sans,system-ui);color:var(--foreground,CanvasText);background:var(--background,Canvas);}"
        "</style></head><body><h1>Latency breakdown</h1><p>Measured from local trace.</p></body></html>"
    )
    cdn_html = (
        "<!doctype html><html><head><script src=\"https://cdn.example.com/chart.js\"></script></head>"
        "<body><h1>Broken</h1></body></html>"
    )

    out_clean = tmp_path / "clean.html"
    out_cdn = tmp_path / "cdn.html"
    responses = _call_mcp(
        "visualize_mcp.py",
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "visualize_render", "arguments": {"html": clean_html, "outputPath": str(out_clean)}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "visualize_open", "arguments": {"path": str(out_clean), "openBrowser": False}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "visualize_render", "arguments": {"html": cdn_html, "outputPath": str(out_cdn)}}},
        ],
    )
    assert [r["id"] for r in responses] == [1, 2, 3, 4, 5]
    tool_names = {t["name"] for t in responses[1]["result"]["tools"]}
    assert tool_names == {"visualize_lint", "visualize_render", "visualize_open"}

    assert responses[2]["result"]["isError"] is False
    clean_payload = json.loads(responses[2]["result"]["content"][0]["text"])
    assert clean_payload["ok"] is True
    assert Path(clean_payload["path"]).is_file()

    open_payload = json.loads(responses[3]["result"]["content"][0]["text"])
    assert open_payload["ok"] is True
    assert open_payload["opened"] is False
    assert str(open_payload["fileUrl"]).startswith("file://")

    assert responses[4]["result"]["isError"] is True
    cdn_payload = json.loads(responses[4]["result"]["content"][0]["text"])
    assert cdn_payload["ok"] is False
    codes = {e["code"] for e in cdn_payload["lint"]["errors"]}
    assert "external_network_resource" in codes

    # Also test direct fallback check when bun is absent
    assert visualize_mcp._run_draft_guard(str(out_clean), clean_html)[0] is True


def test_relay_run_shell_handles_non_utf8_bytes_without_crashing() -> None:
    res = relay_core.run_shell("local", "python3 -c \"import sys; sys.stdout.buffer.write(b'ok:\\xb5\\xff\\n')\"")
    assert res["kind"] == "fulfilled"
    assert res["value"]["exitCode"] == 0
    assert "ok:" in res["value"]["stdout"]


@pytest.mark.parametrize(
    ("module_name", "call_req"),
    [
        (
            "relay_mcp",
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "relay_thread_create", "arguments": {"template": "agy-orch", "prompt": "한글 — 테스트"}}},
        ),
        (
            "visualize_mcp",
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "visualize_lint", "arguments": {"path": "/nonexistent/한글—보고서.html"}}},
        ),
    ],
)
def test_relay_and_visualize_mcp_survive_cp949_stdio_with_unicode(
    tmp_path: Path, module_name: str, call_req: dict[str, object]  # noqa: OBJECT_OK
) -> None:
    harness_code = (
        "import io, sys\n"
        f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})\n"
        "sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding='cp949', errors='strict')\n"
        "sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='cp949', errors='strict')\n"
        "sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='cp949', errors='strict')\n"
        f"import {module_name}\n"
        f"{module_name}.main()\n"
    )
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        call_req,
    ]
    stdin_bytes = ("\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n").encode("utf-8")
    proc = subprocess.run(
        [sys.executable, "-I", "-c", harness_code],
        input=stdin_bytes,
        env=dict(os.environ, HOME=str(tmp_path)),
        capture_output=True,
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr.decode("utf-8", errors="replace")
    responses = [json.loads(line) for line in proc.stdout.decode("utf-8").strip().splitlines() if line.strip()]
    assert [r["id"] for r in responses] == [1, 2, 3]
