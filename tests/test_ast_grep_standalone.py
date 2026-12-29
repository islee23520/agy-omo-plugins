from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
MCP_SCRIPT = BUNDLE_SCRIPTS / "ast_grep_mcp.py"
RUNNER_SCRIPT = BUNDLE_SCRIPTS / "ast_grep_runner.py"

if str(BUNDLE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(BUNDLE_SCRIPTS))

import ast_grep_runner as runner  # noqa: E402


def _make_exe(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def _rpc_session(messages: List[Dict[str, object]], env: Optional[Dict[str, str]] = None, extra_raw_lines: Optional[List[str]] = None) -> List[Dict[str, object]]:
    lines = [json.dumps(m) for m in messages]
    if extra_raw_lines:
        lines = extra_raw_lines + lines
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(MCP_SCRIPT)],
        input="\n".join(lines) + "\n",
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=20,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}"
    return [json.loads(ln) for ln in proc.stdout.splitlines() if ln.strip()]


def _tool_payload(resp: Dict[str, object]) -> tuple[bool, Dict[str, object]]:
    result = resp["result"]
    assert isinstance(result, dict)
    is_err = bool(result.get("isError", False))
    content = result["content"]
    assert isinstance(content, list) and content
    text = content[0]["text"]
    return is_err, json.loads(text)


def test_clean_room_source_has_no_omo_ai_or_cli_js_refs() -> None:
    for script in (MCP_SCRIPT, RUNNER_SCRIPT):
        src = script.read_text(encoding="utf-8")
        assert "resolve_omo_plugin_dir" not in src
        assert "cli.js" not in src
        assert "shell=True" not in src


def test_sg_shadow_utils_rejected_and_ast_grep_preferred(tmp_path: Path) -> None:
    if os.name == "nt":
        pytest.skip("POSIX executable shell shim test")
    bin_bad = tmp_path / "bin_bad"
    bin_bad.mkdir()
    _make_exe(bin_bad / "sg", "#!/bin/sh\necho 'shadow-utils 4.13'\n")
    assert runner.find_ast_grep(search_path=str(bin_bad)) is None

    bin_good_sg = tmp_path / "bin_good_sg"
    bin_good_sg.mkdir()
    good_sg = _make_exe(bin_good_sg / "sg", "#!/bin/sh\necho 'ast-grep 0.44.0'\n")
    assert runner.find_ast_grep(search_path=f"{bin_bad}{os.pathsep}{bin_good_sg}") == str(good_sg)

    bin_primary = tmp_path / "bin_primary"
    bin_primary.mkdir()
    primary = _make_exe(bin_primary / "ast-grep", "#!/bin/sh\necho 'ast-grep 0.44.0'\n")
    assert runner.find_ast_grep(search_path=f"{bin_good_sg}{os.pathsep}{bin_primary}") == str(primary)


def test_mcp_fallback_status_when_binary_absent(tmp_path: Path) -> None:
    env = dict(os.environ, OMO_AI_ROOT="/nonexistent", AST_GREP_BIN=str(tmp_path / "missing-ast-grep"))
    resps = _rpc_session(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "ast_grep_status", "arguments": {}}},
        ],
        env=env,
    )
    assert [r["id"] for r in resps] == [1, 2, 3]
    tools = [t["name"] for t in resps[1]["result"]["tools"]]
    assert tools == ["ast_grep_status"]
    call_res = resps[2]["result"]
    assert call_res["isError"] is True
    hint = call_res["content"][0]["text"]
    for tok in ("brew install ast-grep", "cargo install ast-grep", "winget install ast-grep.ast-grep", "npm i -g @ast-grep/cli"):
        assert tok in hint


@pytest.mark.skipif(runner.find_ast_grep() is None, reason="host ast-grep binary not installed")
def test_mcp_live_search_rewrite_scan_and_errors(tmp_path: Path) -> None:
    env = dict(os.environ, OMO_AI_ROOT="/nonexistent")
    env.pop("AST_GREP_BIN", None)

    sample = tmp_path / "sample.py"
    orig_code = "a = old_fn(1)\nb = old_fn(2)\nc = old_fn(3)\n"
    sample.write_text(orig_code, encoding="utf-8")

    rule_file = tmp_path / "rule.yml"
    rule_file.write_text("id: no-old-fn\nlanguage: python\nrule:\n  pattern: old_fn($X)\nfix: new_fn($X)\n", encoding="utf-8")

    resps = _rpc_session(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search", "arguments": {"pattern": "old_fn($X)", "lang": "python", "path": str(tmp_path), "maxMatches": 2}}},
            {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "search", "arguments": {"pattern": "nonexistent_fn($X)", "lang": "python", "path": str(tmp_path)}}},
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "search", "arguments": {"pattern": "def (:", "lang": "python", "path": str(tmp_path)}}},
            {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "rewrite", "arguments": {"pattern": "old_fn($X)", "rewrite": "new_fn($X)", "lang": "python", "path": str(sample), "apply": False}}},
            {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "rewrite", "arguments": {"pattern": "old_fn($X)", "rewrite": "new_fn($X)", "lang": "python", "path": str(sample), "apply": True, "maxMatches": 3}}},
            {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "scan", "arguments": {"inlineRules": "id: r1\nlanguage: python\nrule:\n  pattern: old_fn($X)\n", "path": str(sample), "apply": False}}},
            {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "scan", "arguments": {"ruleFile": str(rule_file), "inlineRules": "id: r2\n", "path": str(sample)}}},
            {"jsonrpc": "2.0", "id": 10, "method": "tools/call", "params": {"name": "scan", "arguments": {"ruleFile": str(rule_file), "path": str(sample), "apply": False}}},
        ],
        env=env,
        extra_raw_lines=["not-json-should-be-ignored-silently"],
    )
    assert [r["id"] for r in resps] == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
    assert [t["name"] for t in resps[1]["result"]["tools"]] == ["search", "rewrite", "scan"]

    err3, p3 = _tool_payload(resps[2])
    assert err3 is False and p3["ok"] is True and p3["matchCount"] == 2 and p3["totalMatches"] == 3 and p3["truncated"] is True

    err4, p4 = _tool_payload(resps[3])
    assert err4 is False and p4["ok"] is True and p4["matchCount"] == 0

    err5, p5 = _tool_payload(resps[4])
    assert err5 is True and p5["ok"] is False

    err6, p6 = _tool_payload(resps[5])
    assert err6 is False and p6["dryRun"] is True and p6["applied"] is False and p6["matchCount"] == 3
    assert sample.read_text(encoding="utf-8") == orig_code

    err7, p7 = _tool_payload(resps[6])
    assert err7 is True and p7["ok"] is False and "maxMatches" in str(p7["error"])
    assert sample.read_text(encoding="utf-8") == orig_code

    err8, p8 = _tool_payload(resps[7])
    assert err8 is False and p8["ok"] is True and p8["matchCount"] == 3

    err9, p9 = _tool_payload(resps[8])
    assert err9 is True and p9["ok"] is False

    err10, p10 = _tool_payload(resps[9])
    assert err10 is False and p10["ok"] is True and p10["matchCount"] == 3
    assert sample.read_text(encoding="utf-8") == orig_code

    apply_resps = _rpc_session(
        [
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "rewrite", "arguments": {"pattern": "old_fn($X)", "rewrite": "new_fn($X)", "lang": "python", "path": str(sample), "apply": True, "maxMatches": 10}}},
        ],
        env=env,
    )
    err_a, p_a = _tool_payload(apply_resps[0])
    assert err_a is False and p_a["ok"] is True and p_a["applied"] is True and p_a["matchCount"] == 3
    assert sample.read_text(encoding="utf-8") == "a = new_fn(1)\nb = new_fn(2)\nc = new_fn(3)\n"


@pytest.mark.skipif(runner.find_ast_grep() is None, reason="host ast-grep binary not installed")
def test_scan_inline_rules_apply_and_size_cap(tmp_path: Path) -> None:
    target = tmp_path / "mod.py"
    target.write_text("x = legacy(42)\n", encoding="utf-8")

    too_big = runner.run_scan(inline_rules="a" * (runner.MAX_INLINE_RULES_BYTES + 1), path=str(target))
    assert too_big["ok"] is False and "byte limit" in str(too_big["error"])

    res = runner.run_scan(
        inline_rules="id: fix-legacy\nlanguage: python\nrule:\n  pattern: legacy($V)\nfix: modern($V)\n",
        path=str(target),
        apply=True,
    )
    assert res["ok"] is True and res["applied"] is True
    assert target.read_text(encoding="utf-8") == "x = modern(42)\n"
