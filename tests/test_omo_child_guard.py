#!/usr/bin/env python3
"""Negative containment and integration tests (QA-7..QA-9) for mechanically isolated `omo` child lanes."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_routing as ar  # noqa: E402
import child_fabric as cf  # noqa: E402
import harness_registry as hr  # noqa: E402
import hc_lane_runner as hlr  # noqa: E402
import omo_child_guard as ocg  # noqa: E402


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_qa7_env_scrub_recursion_fence_and_disabled_provider_enforcement(tmp_path: Path) -> None:
    raw_env = {
        "PATH": "/usr/bin",
        "PI_CODING_AGENT_DIR": "/bad/pi",
        "SENPI_CODING_AGENT_DIR": "/bad/senpi",
        "OMO_HOME": "/bad/omo",
        "OMO_SESSION_ID": "leak",
        "AGY_CHILD_DEPTH": "0",
    }
    iso_home = tmp_path / "iso"
    clean = ocg.build_isolated_omo_env(raw_env, str(iso_home), home=str(tmp_path))
    assert not any(k.startswith(("PI_", "SENPI_")) for k in clean)
    assert "OMO_SESSION_ID" not in clean
    assert clean["OMO_HOME"] == str(iso_home.resolve())
    assert clean["OMO_CODING_AGENT_DIR"] == str(tmp_path / ".omo" / "agent")
    assert clean["AGY_CHILD_DEPTH"] == "1"

    with pytest.raises(ocg.OmoContainmentError, match="recursive"):
        ocg.build_isolated_omo_env(dict(raw_env, AGY_CHILD_DEPTH="1"), str(iso_home), home=str(tmp_path))
    with pytest.raises(ocg.OmoContainmentError, match="recursive"):
        ocg.build_isolated_omo_env(dict(raw_env, AGY_CHILD_DEPTH="invalid"), str(iso_home), home=str(tmp_path))

    with pytest.raises(ocg.OmoContainmentError, match="disabled"):
        ocg.effective_allowed_providers(disabled_harnesses=["omo"], host_allowed=["chatgpt-subscription"])

    allowed = ocg.effective_allowed_providers(
        disabled_harnesses=["claude"],
        host_allowed=["chatgpt-subscription", "anthropic-subscription", "anthropic", "openai"],
    )
    assert allowed == ["chatgpt-subscription", "openai"]
    assert "zai" not in allowed and "cli-proxy-adapter" not in allowed

    with pytest.raises(ocg.OmoContainmentError, match="No allowed providers"):
        ocg.effective_allowed_providers(disabled_harnesses=["claude", "codex"], host_allowed=["anthropic", "openai"])


def test_qa8_single_writer_isolation_tos_and_fail_closed_version_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    boulder = repo / ".omo" / "boulder.json"
    boulder.parent.mkdir(parents=True)
    boulder.write_text('{"active_work_id":"w1"}', encoding="utf-8")

    host_mem = tmp_path / ".omo" / "memory" / "agents" / "proj" / "repo" / "notes.md"
    host_mem.parent.mkdir(parents=True)
    host_mem.write_text("host memory", encoding="utf-8")

    host_auth = tmp_path / ".omo" / "agent" / "auth.json"
    host_auth.parent.mkdir(parents=True)
    host_auth.write_text('{"chatgpt-subscription":{"ok":true}}', encoding="utf-8")

    boulder_h0, mem_h0 = _sha256(boulder), _sha256(host_mem)
    iso_dir = tmp_path / "isolated-home"
    out_home = ocg.prepare_isolated_omo_home(
        base_dir=str(iso_dir), cwd=str(repo), home=str(tmp_path),
        disabled_harnesses=["claude"], host_allowed=["chatgpt-subscription", "openai", "anthropic"],
    )
    assert Path(out_home) == iso_dir.resolve()
    cfg = json.loads((iso_dir / "omo.jsonc").read_text(encoding="utf-8"))
    assert cfg["memory"]["enabled"] is False
    assert cfg["telemetry"]["enabled"] is False
    assert cfg["disabled_skills"] == ["ultimate-browsing", "ultimate-browser"]
    for allowed_skill in ("ulw-plan", "ulw-execute", "ulw-loop", "ultrawork"):
        assert allowed_skill not in cfg["disabled_skills"]
    cfg_strict = ocg.build_isolated_omo_config(disabled_harnesses=["claude"], host_allowed=["chatgpt-subscription"], block_ulw=True)
    assert set(ocg.LEDGER_CONTENDING_SKILLS).issubset(set(cfg_strict["disabled_skills"]))
    assert cfg["task"]["allowedProviders"] == ["chatgpt-subscription", "openai"]
    assert not (iso_dir / "agent" / "auth.json").exists()
    assert not (iso_dir / "memory").exists()
    safe_wr = iso_dir / "skills" / "web-reader" / "SKILL.md"
    assert safe_wr.is_file() and "bsk_assist" in safe_wr.read_text(encoding="utf-8")
    assert _sha256(boulder) == boulder_h0
    assert _sha256(host_mem) == mem_h0

    ro_argv = ocg.build_isolated_omo_argv("/bin/omo", read_only=True, model="gpt-6.2-sol", effort="high")
    assert ro_argv == ["/bin/omo", "--no-session", "--exclude-tools", "schedule_prompt", "--tools", "read,grep,find,ls", "--model", "gpt-6.2-sol", "--thinking", "high"]

    bad_omo = tmp_path / "bad_omo.py"
    bad_omo.write_text("import sys; sys.exit(1)\n", encoding="utf-8")
    monkeypatch.setattr(ocg.harness_probe, "find_binary", lambda n: sys.executable if n == "omo" else None)
    monkeypatch.setattr(ocg, "verify_omo_containment_support", lambda *_a, **_kw: False)
    with pytest.raises(ocg.OmoContainmentError, match="containment flag"):
        ocg.launch_isolated_omo(cwd=str(repo), base_dir=str(iso_dir))


def test_qa9_template_parsing_identity_explicit_routing_and_live_flag_smoke(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert hr.parse_template_command("agy-omo omo-isolated") == ("omo", "", "", "", False)
    assert hr.parse_template_command("agy-omo omo-isolated --read-only") == ("omo", "", "", "", True)
    assert cf._lane_harness_from_obj({"template": "omo-isolated", "argv": ["agy-omo", "omo-isolated"]}) == "omo"
    assert hlr.build_interactive_argv("omo", "gpt-6.2-sol", "high", read_only=True, unsafe=False) == [
        "agy-omo", "omo-isolated", "--read-only", "--model", "gpt-6.2-sol", "--effort", "high",
    ]

    fake_probe = {
        "codex": {"installed": True, "usable": True, "reason": "ready"},
        "claude": {"installed": False, "usable": False, "reason": "disabled"},
        "agy": {"installed": True, "usable": True, "reason": "ready"},
        "gemini": {"installed": False, "usable": False, "reason": "missing"},
        "omo": {"installed": True, "usable": True, "reason": "ready"},
    }
    monkeypatch.setattr(ar, "find_binary", lambda n: f"/bin/{n}" if n in ("codex", "agy", "omo") else None)
    auto_route = ar.resolve_route(category="deep-low", harness="auto", probe=fake_probe)
    assert auto_route["harness"] != "omo"

    explicit_route = ar.resolve_route(role="implementer", harness="omo", probe=fake_probe)
    assert explicit_route["ok"] is True
    assert explicit_route["harness"] == "omo"
    assert explicit_route["recommendedTemplate"] == "omo-isolated"

    live_omo = shutil.which("omo") or os.path.expanduser("~/.local/bin/omo")
    if os.path.isfile(live_omo) and os.access(live_omo, os.X_OK):
        assert ocg.verify_omo_containment_support(live_omo) is True
