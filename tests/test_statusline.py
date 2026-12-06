from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STATUSLINE_DIR = REPO_ROOT / "statusline"
if str(STATUSLINE_DIR) not in sys.path:
    sys.path.insert(0, str(STATUSLINE_DIR))

import statusline  # noqa: E402


def test_render_full_payload_includes_ctx_tok_quota_cost() -> None:
    payload = {
        "terminal_width": 120,
        "context_window": {
            "total_input_tokens": 25000,
            "total_output_tokens": 5000,
            "context_window_size": 200000,
            "used_percentage": 15.0,
            "current_usage": {"cache_read_input_tokens": 12000},
        },
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.88, "reset_in_seconds": 7500},
            "gemini-weekly": {"remaining_fraction": 0.45, "reset_in_seconds": 172800},
            "3p-5h": {"remaining_fraction": 1.0, "reset_time": "1970-01-01T00:00:00Z"},
            "custom": {"remaining_amount": 42},
        },
        "cost": {"total_usd": 1.25, "subagent_usd": 0.4},
    }
    out = statusline.render(payload)
    assert "Ctx" in out
    assert "15%" in out
    assert "30k/200k" in out
    assert "Tok" in out
    assert "25k↑/5k↓" in out
    assert "12k⚡" in out
    assert "G5h" in out
    assert "88%" in out
    assert "2h5m" in out
    assert "G7d" in out
    assert "2d0h" in out
    assert "3P5h" not in out
    assert "custom 42" in out
    assert "$1.25" in out
    assert "sub $0.40" in out


def test_render_narrow_and_missing_window_fallback() -> None:
    narrow = {
        "terminal_width": 80,
        "context_window": {"total_input_tokens": 4000, "total_output_tokens": 1000, "context_window_size": 0},
    }
    out = statusline.render(narrow)
    assert "Ctx" in out
    assert "--" in out
    assert "Tok" not in out


def test_statusline_cli_utf8_and_graceful_invalid_stdin() -> None:
    sample = {
        "terminal_width": 120,
        "context_window": {"total_input_tokens": 1200, "total_output_tokens": 300, "context_window_size": 100000},
        "cost": {"total_usd": 0.05},
    }
    res_ok = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(STATUSLINE_DIR / "statusline.py")],
        input=json.dumps(sample),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert res_ok.returncode == 0
    assert "│" in res_ok.stdout
    assert "1.5%" in res_ok.stdout
    assert "$0.05" in res_ok.stdout

    res_bad = subprocess.run(
        [sys.executable, "-I", str(STATUSLINE_DIR / "statusline.py")],
        input="{not-json",
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert res_bad.returncode == 0
    assert res_bad.stdout == ""
