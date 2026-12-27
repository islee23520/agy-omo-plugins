from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS_DIR = Path(__file__).resolve().parent.parent / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import external_agents as ea  # noqa: E402


@pytest.mark.parametrize(
    ("cached_slugs", "tier", "expected"),
    [
        (["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6-luna"], "sol", "gpt-6.2-sol"),
        (["gpt-6.1-sol", "gpt-6-astra"], "sol", "gpt-6.1-sol"),
        (["gpt-6.1-sol", "gpt-6-astra"], "astra", "gpt-6-astra"),
        (["gpt-6-luna-fast", "gpt-6-luna"], "luna", "gpt-6-luna"),
        (["gpt-6-luna"], "gpt-6-luna-fast", "gpt-6-luna"),
        (["gpt-6.2-sol"], "gpt-6.2-sol-fast", "gpt-6.2-sol"),
        ([], "astra", "gpt-6.3-astra"),
        (["gpt-6.2-astra"], "astra", "gpt-6.2-astra"),
        (["gpt-6.2-sol"], "custom-model-v9", "custom-model-v9"),
    ],
)
def test_resolve_codex_model_picks_host_cached_tier(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    cached_slugs: list[str],
    tier: str,
    expected: str,
) -> None:
    codex_dir = tmp_path / ".codex"
    codex_dir.mkdir(parents=True)
    (codex_dir / "models_cache.json").write_text(
        json.dumps({"models": [{"slug": s} for s in cached_slugs]}),
        encoding="utf-8",
    )
    monkeypatch.setattr(ea.agent_cache, "HOME", str(tmp_path))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "missing-omo.jsonc"))
    assert ea.resolve_codex_model(tier) == expected


def test_resolve_codex_model_honors_omo_jsonc_override_over_models_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    codex_dir = tmp_path / ".codex"
    codex_dir.mkdir(parents=True)
    (codex_dir / "models_cache.json").write_text(
        json.dumps({"models": [{"slug": "gpt-6.2-astra"}, {"slug": "gpt-6.2-sol"}]}),
        encoding="utf-8",
    )
    omo_cfg = tmp_path / "omo.jsonc"
    omo_cfg.write_text(
        json.dumps({"categories": {"ultrabrain": {"models": [{"model": "chatgpt-subscription/gpt-6.3-astra", "reasoning": "max"}]}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(ea.agent_cache, "HOME", str(tmp_path))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(omo_cfg))
    assert ea.resolve_codex_model("astra") == "gpt-6.3-astra"
    assert ea.resolve_codex_model("sol") == "gpt-6.2-sol"


@pytest.mark.parametrize(
    ("claude_model", "effort", "expected"),
    [
        ("fable", "max", "claude-opus-5-5-high"),
        ("claude-fable-5-2", "xhigh", "claude-opus-5-5-high"),
        ("opus", "low", "claude-opus-5-5-low"),
        ("opus", "medium", "claude-opus-5-5-medium"),
        ("opus", "high", "claude-opus-5-5-high"),
        ("opus", "xhigh", "claude-opus-5-5-high"),
        ("opus", "max", "claude-opus-5-5-high"),
        ("sonnet", "low", "claude-sonnet-5-5-low"),
        ("sonnet", "medium", "claude-sonnet-5-5-medium"),
        ("sonnet", "high", "claude-sonnet-5-5-high"),
        ("haiku", "high", "claude-sonnet-5-5-low"),
        ("claude-opus-5-5-high", "low", "claude-opus-5-5-high"),
    ],
)
def test_resolve_agy_claude_model_tiers(claude_model: str, effort: str, expected: str) -> None:
    assert ea.resolve_agy_claude_model(claude_model, effort) == expected


@pytest.mark.parametrize(
    ("exit_code", "out", "err", "expected"),
    [
        (0, "rate limit hit", "", False),
        (1, "API rate limit reached (429)", "", True),
        (1, "", "HTTP 529 overloaded", True),
        (1, "You are not logged in", "", True),
        (1, "Your quota has been exhausted", "", True),
        (1, "Test failed in user account controller", "", False),
        (1, "AssertionError: insufficient test coverage for module", "", False),
    ],
)
def test_is_claude_unavailable_distinguishes_quota_from_task_failures(
    exit_code: int, out: str, err: str, expected: bool
) -> None:
    assert ea._is_claude_unavailable(exit_code, out, err) is expected


def _fake_probe(*, codex_usable: bool, claude_usable: bool, agy_usable: bool, claude_reason: str = "missing") -> dict[str, dict[str, object]]:  # noqa: OBJECT_OK
    return {
        "codex": {"installed": codex_usable, "usable": codex_usable, "reason": "ready" if codex_usable else "not installed"},
        "claude": {"installed": claude_usable, "usable": claude_usable, "reason": "ready" if claude_usable else claude_reason},
        "agy": {"installed": agy_usable, "usable": agy_usable, "reason": "ready" if agy_usable else "not installed"},
    }


def _patch_bins(monkeypatch: pytest.MonkeyPatch, present: set[str]) -> None:
    def fake_find(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in present else None

    monkeypatch.setattr(ea, "find_binary", fake_find)
    if hasattr(ea, "harness_probe"):
        monkeypatch.setattr(ea.harness_probe, "find_binary", fake_find)
    if hasattr(ea, "agent_routing"):
        monkeypatch.setattr(ea.agent_routing, "find_binary", fake_find)


def test_resolve_route_architect_falls_back_to_agy_claude_quota_when_claude_unavailable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "missing-omo.jsonc"))
    _patch_bins(monkeypatch, {"codex", "agy"})
    probe = _fake_probe(codex_usable=True, claude_usable=False, agy_usable=True, claude_reason="cooldown (800s left)")
    res = ea.resolve_route(category="architect", fallback="cross", probe=probe)
    assert res["ok"] is True
    assert res["harness"] == "agy"
    assert res["resolvedModel"] == "claude-opus-5-5-high"
    assert res["fallbackUsed"] is True


def test_resolve_route_deep_high_cross_fallback_to_claude_then_agy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "missing-omo.jsonc"))
    _patch_bins(monkeypatch, {"claude", "agy"})
    probe = _fake_probe(codex_usable=False, claude_usable=True, agy_usable=True)
    res_claude = ea.resolve_route(category="deep-high", fallback="cross", probe=probe)
    assert res_claude["ok"] is True
    assert res_claude["harness"] == "claude"
    assert res_claude["resolvedModel"] == "fable"

    _patch_bins(monkeypatch, {"agy"})
    probe_both_down = _fake_probe(codex_usable=False, claude_usable=False, agy_usable=True)
    res_agy = ea.resolve_route(category="deep-high", fallback="cross", probe=probe_both_down)
    assert res_agy["ok"] is True
    assert res_agy["harness"] == "agy"
    assert res_agy["resolvedModel"] == "claude-opus-5-5-high"


def test_resolve_route_none_fallback_and_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "missing-omo.jsonc"))
    _patch_bins(monkeypatch, {"agy"})
    probe = _fake_probe(codex_usable=False, claude_usable=False, agy_usable=True)
    assert ea.resolve_route(category="architect", fallback="none", probe=probe)["ok"] is False
    assert ea.resolve_route(category="no-such-category", fallback="cross", probe=probe)["ok"] is False
    assert ea.resolve_route(harness="unknown", fallback="cross", probe=probe)["ok"] is False
    assert ea.resolve_route(role="unknown", fallback="cross", probe=probe)["ok"] is False
    assert ea.resolve_route(fallback="invalid", probe=probe)["ok"] is False


def test_cooldown_lifecycle_records_expires_and_clears(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache_path = str(tmp_path / "agent-readiness.json")
    monkeypatch.setattr(ea.agent_cache, "READINESS_CACHE_PATH", cache_path)

    ea.record_harness_cooldown("claude", "429 rate limit", ttl_seconds=60)
    active = ea.get_active_cooldown("claude")
    assert active is not None and active["remainingSeconds"] > 0

    ea.record_harness_cooldown("claude", "expired", ttl_seconds=-10)
    assert ea.get_active_cooldown("claude") is None

    ea.record_harness_cooldown("claude", "quota", ttl_seconds=60)
    ea.clear_cooldown("claude")
    assert ea.get_active_cooldown("claude") is None


def test_hc_launch_blocks_subordinate_agy_unless_explicitly_justified(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_hc = tmp_path / "hc"
    fake_hc.write_text("#!/usr/bin/env sh\necho '{\"ok\": true, \"id\": \"t99\"}'\n", encoding="utf-8")
    fake_hc.chmod(0o755)
    monkeypatch.setattr(ea, "find_binary", lambda n: str(fake_hc) if n == "hc" else None)
    if hasattr(ea, "hc_lanes"):
        monkeypatch.setattr(ea.hc_lanes, "find_binary", lambda n: str(fake_hc) if n == "hc" else None)

    blocked_default = ea.hc_launch("agy-orch", "do work")
    assert blocked_default["ok"] is False
    assert blocked_default["blocked"] is True
    assert blocked_default["policy"] == "no-subordinate-agy-under-hc"

    blocked_blank = ea.hc_launch("agy-neon", "do work", allow_agy_orchestrator=True, orchestrator_reason="   ")
    assert blocked_blank["ok"] is False
    assert blocked_blank["blocked"] is True

    allowed = ea.hc_launch(
        "agy-orch",
        "lead epic",
        allow_agy_orchestrator=True,
        orchestrator_reason="Independent multi-repo orchestrator",
    )
    assert allowed["ok"] is True
    assert allowed["id"] == "t99"


def test_run_agent_claude_quota_error_falls_back_to_agy_and_records_cooldown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    fake_claude = bin_dir / "claude"
    fake_claude.write_text("#!/bin/sh\necho 'HTTP 429 rate limit reached' >&2\nexit 1\n", encoding="utf-8")
    fake_claude.chmod(0o755)
    fake_agy = bin_dir / "agy"
    fake_agy.write_text("#!/bin/sh\necho '{\"session_id\": \"s-agy\", \"result\": \"OK-FROM-AGY\"}'\n", encoding="utf-8")
    fake_agy.chmod(0o755)

    def fake_local_bin(name: str) -> str | None:
        cand = bin_dir / name
        return str(cand) if cand.exists() else None

    cache_path = str(tmp_path / "agent-readiness.json")
    monkeypatch.setattr(ea.agent_cache, "READINESS_CACHE_PATH", cache_path)
    monkeypatch.setenv("PATH", str(bin_dir))
    monkeypatch.setattr(ea, "find_binary", fake_local_bin)
    monkeypatch.setattr(ea.agent_routing, "find_binary", fake_local_bin)
    monkeypatch.setattr(
        ea.agent_routing,
        "probe_harnesses",
        lambda live_check=False: _fake_probe(codex_usable=False, claude_usable=True, agy_usable=True),
    )

    res = ea.run_agent(category="architect", prompt="design plan", cwd=str(tmp_path), fallback="cross", timeout_seconds=10)
    assert res["ok"] is True
    assert res["harness"] == "agy"
    assert res["resolvedModel"] == "claude-opus-5-5-high"
    assert res["fallbackUsed"] is True
    assert res["output"] == "OK-FROM-AGY"
    assert ea.get_active_cooldown("claude") is not None


def test_external_agents_mcp_stdio_roundtrip(tmp_path: Path) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    for tool_name in ("codex", "claude", "agy", "hc"):
        stub = bin_dir / tool_name
        stub.write_text("#!/usr/bin/env sh\nexit 0\n", encoding="utf-8")
        stub.chmod(0o755)
    (tmp_path / ".codex").mkdir()
    (tmp_path / ".codex" / "auth.json").write_text("{}", encoding="utf-8")

    iso_env = dict(os.environ, HOME=str(tmp_path), PATH=f"{bin_dir}:{os.path.dirname(sys.executable)}", CODEX_API_KEY="stub")
    mcp_script = str(SCRIPTS_DIR / "external_agents_mcp.py")
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "route", "arguments": {"category": "quick"}}},
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "hc_launch", "arguments": {"template": "agy-orch", "prompt": "hi"}},
        },
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "nonexistent", "arguments": {}}},
    ]
    stdin_payload = "\n".join(json.dumps(r) for r in requests) + "\n"
    proc = subprocess.run(
        [sys.executable, "-I", mcp_script],
        input=stdin_payload,
        env=iso_env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0
    responses = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    assert [r["id"] for r in responses] == [1, 2, 3, 4, 5]
    tool_names = {t["name"] for t in responses[1]["result"]["tools"]}
    assert {"discover", "probe", "route", "run", "hc_launch", "hc_status"}.issubset(tool_names)
    assert responses[2]["result"]["isError"] is False
    assert responses[3]["result"]["isError"] is True
    blocked_payload = json.loads(responses[3]["result"]["content"][0]["text"])
    assert blocked_payload["policy"] == "no-subordinate-agy-under-hc"
    assert responses[4]["result"]["isError"] is True


def test_exec_harness_agy_uses_plan_mode_and_ndjson_stdin_and_agy_first_gemini(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    seen: dict[str, object] = {}  # noqa: OBJECT_OK

    def fake_run(cmd, **kwargs):
        seen["cmd"] = cmd
        seen["input"] = kwargs.get("input")
        ndjson = json.dumps({"event": "result", "result": {"conversation_id": "c-stream", "response": "DONE"}})
        return subprocess.CompletedProcess(cmd, 0, ndjson, "")

    monkeypatch.setattr(ea.subprocess, "run", fake_run)
    rc, sid, out, _err = ea._exec_harness(
        "agy", "/usr/bin/agy", str(tmp_path), "audit codebase", True, False, "gemini-4-carbon-high", None, None, 30, {}, json_schema='{"type":"object"}'
    )
    assert rc == 0 and sid == "c-stream" and out == "DONE"
    cmd_list = seen["cmd"]
    assert isinstance(cmd_list, list)
    assert "--mode" in cmd_list and cmd_list[cmd_list.index("--mode") + 1] == "plan"
    assert "--input-format" in cmd_list and "stream-json" in cmd_list
    assert "--print-timeout" in cmd_list and cmd_list[cmd_list.index("--print-timeout") + 1] == "25s"
    assert "--json-schema" in cmd_list
    assert not any(str(x).startswith("--print=") for x in cmd_list)
    assert json.loads(str(seen["input"]))["message"]["content"] == "audit codebase"

    probe = _fake_probe(codex_usable=True, claude_usable=True, agy_usable=True)
    _patch_bins(monkeypatch, {"codex", "claude", "agy"})
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "missing-omo.jsonc"))
    assert ea.resolve_route(category="visual-engineering", probe=probe)["harness"] == "agy"
    assert ea.resolve_route(category="writing", probe=probe)["harness"] == "agy"


def test_external_agents_mcp_survives_cp949_stdio_for_tools_list_and_unicode_calls(tmp_path: Path) -> None:
    """Reproduces Windows Korean cp949 stdio under `python -I` where em-dash in tools/list crashed ListTools."""
    harness_code = (
        "import io, sys\n"
        f"sys.path.insert(0, {str(SCRIPTS_DIR)!r})\n"
        "sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding='cp949', errors='strict')\n"
        "sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='cp949', errors='strict')\n"
        "sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='cp949', errors='strict')\n"
        "import external_agents_mcp\n"
        "external_agents_mcp.main()\n"
    )
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "hc_launch", "arguments": {"template": "agy-orch", "prompt": "한국어 테스트 — 확인"}},
        },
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
    tools = {t["name"]: t for t in responses[1]["result"]["tools"]}
    assert {"discover", "probe", "route", "run", "hc_launch", "hc_status"}.issubset(tools)
    assert "model_policy" not in tools
    assert "\u2014" in tools["run"]["description"]
    blocked = json.loads(responses[2]["result"]["content"][0]["text"])
    assert blocked["policy"] == "no-subordinate-agy-under-hc"


def test_probe_harnesses_persists_readiness_cache_when_missing_and_keeps_cooldowns(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_path = tmp_path / "agent-readiness.json"
    cache_path.write_text(json.dumps({"cooldowns": {"claude": {"until": 9999999999, "reason": "429"}}}), encoding="utf-8")
    monkeypatch.setattr(ea.agent_cache, "READINESS_CACHE_PATH", str(cache_path))

    res = ea.probe_harnesses(live_check=False)
    saved = json.loads(cache_path.read_text(encoding="utf-8"))
    assert isinstance(saved.get("checkedAt"), int)
    assert saved["cooldowns"]["claude"]["reason"] == "429"
    assert set(res.keys()).issubset(set(saved["harnesses"].keys()))
