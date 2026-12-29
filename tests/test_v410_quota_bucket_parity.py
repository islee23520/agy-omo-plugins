from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STATUSLINE_DIR = REPO_ROOT / "statusline"
if str(STATUSLINE_DIR) not in sys.path:
    sys.path.insert(0, str(STATUSLINE_DIR))

import statusline_agents  # noqa: E402
import statusline_native_dedupe as nd  # noqa: E402
import statusline_prefs  # noqa: E402

RUST_BIN = REPO_ROOT / "crates" / "agy-omo-core" / "target" / "release" / (
    "agy-omo-core.exe" if os.name == "nt" else "agy-omo-core"
)
PY_STATUSLINE = STATUSLINE_DIR / "statusline.py"


def _build_isolated_env(
    tmp_path: Path,
    settings_doc: Optional[Dict[str, object]],
    prefs_overrides: Optional[Dict[str, object]] = None,
) -> Tuple[Dict[str, str], Dict[str, object]]:
    prefs_file = tmp_path / "statusline-prefs.json"
    settings_file = tmp_path / "settings.json"
    snap_file = tmp_path / "statusline-last.json"
    rpath = tmp_path / "readiness.json"
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    cdx_cache = cache_dir / "codex-rate-limits.json"
    cld_cache = cache_dir / "claude-rate-limits.json"
    acct_cache = cache_dir / "agy-account.json"
    agy_cfg = tmp_path / "agy-omo.jsonc"
    now = time.time()

    if settings_doc is not None:
        settings_file.write_text(json.dumps(settings_doc), encoding="utf-8")

    # Ensure both Python and Rust see identical Codex & Claude weekly rate-limit caches.
    agy_cfg.write_text(json.dumps({"cross_harness": {"disabled_harnesses": []}}), encoding="utf-8")
    rpath.write_text(
        json.dumps({"harnesses": {"codex": {"usable": True}, "claude": {"usable": True}}, "cooldowns": {}}),
        encoding="utf-8",
    )
    cdx_cache.write_text(
        json.dumps({
            "ts": now,
            "rate_limits": {
                "secondary": {"used_percent": 12.0, "window_minutes": 10080, "resets_at": now + 172800}
            },
        }),
        encoding="utf-8",
    )
    cld_cache.write_text(
        json.dumps({
            "ts": now,
            "seven_day": {"used_percentage": 20.0, "resets_at": now + 86400},
        }),
        encoding="utf-8",
    )
    acct_cache.write_text(
        json.dumps({"ts": now, "signed_in": True, "account": "tester@example.com"}),
        encoding="utf-8",
    )

    prefs = {
        **statusline_prefs.DEFAULTS,
        "show_ctx": True,
        "show_meta": True,
        "show_omo": False,
        "show_other_agents": False,
        "show_gui": False,
        "show_account": True,
        "show_reset": True,
        "show_gemini": True,
        "show_3p": True,
        "show_codex": True,
        "show_claude": True,
        "show_agents": True,
        "dedupe_native": True,
    }
    if prefs_overrides:
        prefs.update(prefs_overrides)
    prefs_file.write_text(json.dumps(prefs), encoding="utf-8")

    env = dict(os.environ)
    env.update({
        "HOME": str(tmp_path),
        "NO_COLOR": "1",
        "PYTEST_CURRENT_TEST": "test_v410_quota_bucket_parity",
        "OMO_STATUSLINE_PREFS_PATH": str(prefs_file),
        "OMO_AGY_SETTINGS_PATH": str(settings_file),
        "OMO_STATUSLINE_SNAPSHOT_PATH": str(snap_file),
        "OMO_AGENT_READINESS_PATH": str(rpath),
        "OMO_CODEX_HOME": str(tmp_path / "codex-home"),
        "OMO_CLAUDE_HOME": str(tmp_path / "claude-home"),
        "OMO_CODEX_RATE_LIMITS_PATH": str(cdx_cache),
        "OMO_CLAUDE_RATE_LIMITS_PATH": str(cld_cache),
        "OMO_AGY_ACCOUNT_CACHE_PATH": str(acct_cache),
        "OMO_AGY_USAGE_CACHE_PATH": str(cache_dir / "agy-usage.json"),
        "OMO_OTHER_AGENTS_CACHE_PATH": str(cache_dir / "other-agents.json"),
        "OMO_GUI_BRIDGE_STATE_PATH": str(cache_dir / "gui-bridge-state.json"),
        "OMO_GUI_HUB_STATE_PATH": str(cache_dir / "agy-hub-state.json"),
        "OMO_SURFACE_BASE": str(tmp_path / "surface"),
        "OMO_MEMORY_HOME": str(tmp_path / "empty-mem"),
        "OMO_AGY_CONFIG_PATH": str(agy_cfg),
    })

    payload: Dict[str, object] = {
        "terminal_width": 160,
        "conversation_id": "conv-v410-parity",
        "cwd": str(tmp_path),
        "cycle_mode": "plan",
        "context_window": {"used_percentage": 28.0, "context_window_size": 1000000},
        "quota": {
            "gemini-weekly": {"remaining_fraction": 0.86, "reset_in_seconds": 302400},
            "3p-weekly": {"remaining_fraction": 0.92, "reset_in_seconds": 241200},
        },
    }
    return env, payload


def _run_both(payload: Dict[str, object], env: Dict[str, str]) -> Tuple[str, str]:
    raw = json.dumps(payload)
    py_res = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(PY_STATUSLINE)],
        input=raw,
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    rs_res = subprocess.run(
        [str(RUST_BIN), "statusline"],
        input=raw,
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert py_res.returncode == 0, f"python stderr: {py_res.stderr}"
    assert rs_res.returncode == 0, f"rust stderr: {rs_res.stderr}"
    return py_res.stdout.strip(), rs_res.stdout.strip()


@pytest.mark.parametrize(
    ("model_doc", "expected_bucket"),
    [
        ({"id": "gemini-4-carbon-high", "display_name": "Custom Model", "quota_bucket": "3p"}, "3p"),
        ({"id": "gemini-4-carbon-high", "display_name": "Gemini Carbon", "quota_bucket": "  CLAUDE  "}, "3p"),
        ({"id": "gemini-4", "display_name": "Gemini", "quota_bucket": "anthropic"}, "3p"),
        ({"id": "gemini-4", "display_name": "Gemini", "quota_bucket": "third_party"}, "3p"),
        ({"id": "gemini-4", "display_name": "Gemini", "quota_bucket": "third-party"}, "3p"),
        ({"id": "gemini-4", "display_name": "Gemini", "quota_bucket": "3p-weekly"}, "3p"),
        ({"id": "claude-opus-5-5", "display_name": "Claude Opus", "quota_bucket": "gemini"}, "gemini"),
        ({"id": "claude-opus-5-5", "display_name": "Claude Opus", "quota_bucket": "g7d"}, "gemini"),
        ({"id": "claude-opus-5-5", "display_name": "Claude Opus", "quota_bucket": "g5h"}, "gemini"),
        ({"id": "claude-opus-5-5", "display_name": "Claude Opus", "quota_bucket": "antigravity"}, "gemini"),
        ({"id": "claude-opus-5-5", "display_name": "Claude Opus", "quota_bucket": "google"}, "gemini"),
        ({"id": "claude-opus-5-5", "display_name": "Claude Opus", "quota_bucket": "gemini_pro"}, "gemini"),
        ({"id": "claude-opus-5-5", "display_name": "Claude Opus", "quota_bucket": "gemini_flash"}, "gemini"),
        ({"id": "gemini-4", "display_name": "Gemini", "quota_bucket": "codex"}, "codex"),
        ({"id": "gemini-4", "display_name": "Gemini", "quota_bucket": "openai"}, "codex"),
        ({"id": "gemini-4", "display_name": "Gemini", "quota_bucket": "gpt"}, "codex"),
        ({"id": "gemini-4", "display_name": "Claude Wrapper", "quota_bucket": ""}, "gemini"),
        ({"id": "claude-sonnet-5-5", "display_name": "Gemini Wrapper", "quota_bucket": "unknown-tier"}, "3p"),
        ({"id": "gpt-6.3-astra", "display_name": "Claude Wrapper"}, "codex"),
        ({"id": "opaque-id-1", "display_name": "Claude Opus 5.5"}, "3p"),
        ({"id": "opaque-id-2", "display_name": "OpenAI GPT-6"}, "codex"),
        ({"id": "opaque-id-3", "display_name": "Opaque Model"}, "gemini"),
        ({"id": "gemini-4", "display_name": "Claude", "quota_bucket": 42}, "gemini"),
        ("claude-opus-5-5", "3p"),
        ("gpt-6.2-sol", "codex"),
        (None, "gemini"),
    ],
)
def test_resolve_model_quota_bucket_canonical_matrix(model_doc: object, expected_bucket: str) -> None:
    assert nd.resolve_model_quota_bucket(model_doc) == expected_bucket
    assert nd.active_model_family({"model": model_doc}) == expected_bucket


def test_statusline_agents_prioritizes_active_bucket_without_duplicating_logic(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, _ = _build_isolated_env(tmp_path, settings_doc=None)
    for k, v in env.items():
        if k.startswith("OMO_") or k == "NO_COLOR":
            monkeypatch.setenv(k, v)

    chips_3p = statusline_agents.render_agent_chips(
        prefs={"show_other_agents": False},
        model={"id": "gemini-4", "display_name": "Custom", "quota_bucket": "3p"},
    )
    assert len(chips_3p) == 2
    assert chips_3p[0].startswith("claude 7d 80%") and chips_3p[1].startswith("codex 7d 88%")

    chips_gem = statusline_agents.render_agent_chips(
        prefs={"show_other_agents": False},
        model={"id": "gemini-4", "display_name": "Claude Wrapper", "quota_bucket": ""},
    )
    assert len(chips_gem) == 2
    assert chips_gem[0].startswith("codex 7d 88%") and chips_gem[1].startswith("claude 7d 80%")


@pytest.mark.skipif(not RUST_BIN.is_file(), reason="Release agy-omo-core binary not built")
@pytest.mark.parametrize(
    ("model_doc", "must_have", "must_not_have", "ordered_pair"),
    [
        (
            {"id": "gemini-4-carbon-high", "display_name": "Custom Model", "quota_bucket": "3p"},
            ["G7d 86%", "3d12h", "claude 7d 80%", "codex 7d 88%"],
            ["Ctx 28%", "3P7d 92%", "2d19h", "mode:plan"],
            ("claude 7d 80%", "codex 7d 88%"),
        ),
        (
            {"id": "gemini-4-carbon-high", "display_name": "Gemini Carbon", "quota_bucket": "claude"},
            ["G7d 86%", "3d12h", "claude 7d 80%", "codex 7d 88%"],
            ["Ctx 28%", "3P7d 92%", "2d19h", "mode:plan"],
            ("claude 7d 80%", "codex 7d 88%"),
        ),
        (
            {"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5", "quota_bucket": "gemini"},
            ["3P7d 92%", "2d19h", "codex 7d 88%", "claude 7d 80%"],
            ["Ctx 28%", "G7d 86%", "3d12h", "mode:plan"],
            ("codex 7d 88%", "claude 7d 80%"),
        ),
        (
            {"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5", "quota_bucket": "g7d"},
            ["3P7d 92%", "2d19h", "codex 7d 88%", "claude 7d 80%"],
            ["Ctx 28%", "G7d 86%", "3d12h", "mode:plan"],
            ("codex 7d 88%", "claude 7d 80%"),
        ),
        (
            {"id": "gemini-4-carbon-high", "display_name": "Gemini Carbon", "quota_bucket": "codex"},
            ["codex 7d 88%", "claude 7d 80%", "G7d 86%", "3d12h", "3P7d 92%", "2d19h"],
            ["Ctx 28%", "mode:plan"],
            ("codex 7d 88%", "G7d 86%"),
        ),
        (
            {"id": "gemini-4-carbon-high", "display_name": "Claude Wrapper", "quota_bucket": ""},
            ["3P7d 92%", "2d19h", "codex 7d 88%", "claude 7d 80%"],
            ["Ctx 28%", "G7d 86%", "3d12h", "mode:plan"],
            ("codex 7d 88%", "claude 7d 80%"),
        ),
        (
            {"id": "claude-sonnet-5-5", "display_name": "Gemini Wrapper", "quota_bucket": "unknown-bucket"},
            ["G7d 86%", "3d12h", "claude 7d 80%", "codex 7d 88%"],
            ["Ctx 28%", "3P7d 92%", "2d19h", "mode:plan"],
            ("claude 7d 80%", "codex 7d 88%"),
        ),
        (
            {"id": "opaque-model", "display_name": "Claude Wrapper"},
            ["G7d 86%", "3d12h", "claude 7d 80%", "codex 7d 88%"],
            ["Ctx 28%", "3P7d 92%", "2d19h", "mode:plan"],
            ("claude 7d 80%", "codex 7d 88%"),
        ),
    ],
)
def test_python_and_rust_quota_bucket_dedupe_parity(
    tmp_path: Path,
    model_doc: Dict[str, str],
    must_have: List[str],
    must_not_have: List[str],
    ordered_pair: Tuple[str, str],
) -> None:
    settings = {
        "usageIndicators": ["context", "quota", "reset"],
        "statusLine": {"stack_with_default": True},
        "hideActiveItems": False,
    }
    env, payload = _build_isolated_env(tmp_path, settings_doc=settings)
    payload["model"] = model_doc

    py_out, rs_out = _run_both(payload, env)
    assert py_out == rs_out, f"Python/Rust mismatch:\nPY: {py_out}\nRS: {rs_out}"
    for token in must_have:
        assert token in py_out, f"expected {token!r} in {py_out!r}"
    for token in must_not_have:
        assert token not in py_out, f"unexpected {token!r} in {py_out!r}"
    first, second = ordered_pair
    assert py_out.index(first) < py_out.index(second), f"expected {first!r} before {second!r} in {py_out!r}"


@pytest.mark.skipif(not RUST_BIN.is_file(), reason="Release agy-omo-core binary not built")
@pytest.mark.parametrize(
    ("model_doc", "ordered_tokens"),
    [
        (
            {"id": "gemini-4", "display_name": "Custom Model", "quota_bucket": "3p"},
            ["3P7d 92%", "G7d 86%", "claude 7d 80%", "codex 7d 88%"],
        ),
        (
            {"id": "claude-opus-5-5", "display_name": "Claude Opus", "quota_bucket": "g7d"},
            ["G7d 86%", "3P7d 92%", "codex 7d 88%", "claude 7d 80%"],
        ),
        (
            {"id": "gemini-4", "display_name": "Gemini", "quota_bucket": "codex"},
            ["codex 7d 88%", "claude 7d 80%", "G7d 86%", "3P7d 92%"],
        ),
    ],
)
def test_python_and_rust_active_chip_prioritization_parity(
    tmp_path: Path, model_doc: Dict[str, str], ordered_tokens: List[str]
) -> None:
    env, payload = _build_isolated_env(tmp_path, settings_doc=None, prefs_overrides={"show_ctx": False})
    payload["model"] = model_doc

    py_out, rs_out = _run_both(payload, env)
    assert py_out == rs_out, f"Python/Rust mismatch:\nPY: {py_out}\nRS: {rs_out}"
    positions = [py_out.index(tok) for tok in ordered_tokens]
    assert positions == sorted(positions), f"expected order {ordered_tokens} in {py_out!r}"


@pytest.mark.skipif(not RUST_BIN.is_file(), reason="Release agy-omo-core binary not built")
@pytest.mark.parametrize(
    ("settings_doc", "expect_ctx_suppressed"),
    [
        (
            {"usageIndicators": ["context"], "statusLine": {"stack_with_default": False}, "hideActiveItems": True},
            True,
        ),
        (
            {"usageIndicators": ["context", "quota", "reset"], "statusLine": {"stack_with_default": False}, "hideActiveItems": False},
            True,
        ),
        (
            {"usageIndicators": [], "statusLine": {"stack_with_default": False}, "hideActiveItems": True},
            False,
        ),
    ],
)
def test_python_and_rust_stack_with_default_false_context_suppression_parity(
    tmp_path: Path, settings_doc: Dict[str, object], expect_ctx_suppressed: bool
) -> None:
    env, payload = _build_isolated_env(tmp_path, settings_doc=settings_doc)
    payload["model"] = {"id": "gemini-4-carbon-high", "display_name": "Gemini Carbon (High)"}

    py_out, rs_out = _run_both(payload, env)
    if expect_ctx_suppressed:
        assert py_out == rs_out, f"Python/Rust mismatch:\nPY: {py_out}\nRS: {rs_out}"
        assert "Ctx 28%" not in py_out and "Ctx 28%" not in rs_out
    else:
        assert "Ctx 28%" in py_out and "Ctx 28%" in rs_out
    for expected in ("G7d 86%", "3d12h", "3P7d 92%", "2d19h", "mode:plan"):
        assert expected in py_out and expected in rs_out
