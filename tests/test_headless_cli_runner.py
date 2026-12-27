#!/usr/bin/env python3
"""Negative contract tests for fail-closed direct dispatch, process-tree cleanup, and headless gemini."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import external_agents as ea  # noqa: E402
import harness_registry as hr  # noqa: E402
import headless_cli_runner as hcr  # noqa: E402


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def test_exec_harness_is_fail_closed_for_undeclared_harness(tmp_path: Path) -> None:
    with pytest.raises(hr.UnsupportedHarnessError):
        ea._exec_harness("bogus-cli", "/bin/bogus", str(tmp_path), "hi", True, False, None, None, None, 10, dict(os.environ))


def test_gemini_headless_lockdown_auth_fast_fail_rc41_and_large_stdin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(hcr.HeadlessCliError):
        hcr.build_gemini_headless_argv("/bin/gemini", True, False, None, None, lockdown_flags=())

    clean_env = {k: v for k, v in os.environ.items() if k not in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_GCA")}
    t0 = time.monotonic()
    spawned = [False]
    monkeypatch.setattr(hcr, "run_bounded_headless", lambda *_a, **_kw: (spawned.__setitem__(0, True), (0, "", "", False, False))[1])
    rc, sid, out, _err = hcr.run_gemini_headless("/bin/gemini", str(tmp_path), "hello", True, False, None, None, 10, clean_env, home=str(tmp_path))
    assert rc == 41 and sid is None and "auth marker missing" in out.lower()
    assert spawned[0] is False and (time.monotonic() - t0) < 0.2

    stub = tmp_path / "fake_gemini.py"
    stub.write_text(
        "import json, sys\n"
        "data = sys.stdin.read()\n"
        "if 'FORCE_41' in data:\n"
        "  print(json.dumps({'session_id':'s41','error':{'code':41,'message':'auth required'}}))\n"
        "  sys.exit(41)\n"
        "print(json.dumps({'session_id':'sg1','response':f'len={len(data)} argv={len(sys.argv)}'}))\n",
        encoding="utf-8",
    )
    monkeypatch.undo()
    authed_env = dict(clean_env, GEMINI_API_KEY="test-key")
    large_prompt = "x" * 12500
    orig_build = hcr.build_gemini_headless_argv
    monkeypatch.setattr(hcr, "build_gemini_headless_argv", lambda bp, *a, **kw: [sys.executable, str(stub), *orig_build(bp, *a, **kw)[1:]])
    rc_ok, sid_ok, out_ok, _ = hcr.run_gemini_headless("/bin/gemini", str(tmp_path), large_prompt, True, False, "gemini-2.5-pro", None, 15, authed_env, home=str(tmp_path))
    assert rc_ok == 0 and sid_ok == "sg1" and "len=12500" in out_ok

    rc41, sid41, out41, _ = hcr.run_gemini_headless("/bin/gemini", str(tmp_path), "FORCE_41", True, False, None, None, 15, authed_env, home=str(tmp_path))
    assert rc41 == 41 and sid41 == "s41" and "auth required" in out41


@pytest.mark.skipif(os.name == "nt", reason="POSIX process-group killpg verification")
def test_bounded_headless_kills_grandchild_tree_on_timeout_and_cancel(tmp_path: Path) -> None:
    pid_file = tmp_path / "grandchild.pid"
    spawner = tmp_path / "spawn_tree.py"
    spawner.write_text(
        "import pathlib, subprocess, sys, time\n"
        "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        "pathlib.Path(sys.argv[1]).write_text(str(p.pid), encoding='utf-8')\n"
        "time.sleep(60)\n",
        encoding="utf-8",
    )

    _rc, _out, _err, timed_out, cancelled = hcr.run_bounded_headless([sys.executable, str(spawner), str(pid_file)], "", str(tmp_path), 1, dict(os.environ))
    assert timed_out is True and cancelled is False
    gpid = int(pid_file.read_text(encoding="utf-8").strip())
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline and _pid_alive(gpid):
        time.sleep(0.05)
    assert not _pid_alive(gpid), f"grandchild PID {gpid} survived timeout teardown"

    pid_file2 = tmp_path / "grandchild2.pid"
    t0 = time.monotonic()
    _rc2, _out2, _err2, timed_out2, cancelled2 = hcr.run_bounded_headless(
        [sys.executable, str(spawner), str(pid_file2)], "", str(tmp_path), 30, dict(os.environ),
        cancel_check=lambda: pid_file2.is_file() and (time.monotonic() - t0) >= 0.25,
    )
    assert cancelled2 is True and timed_out2 is False
    gpid2 = int(pid_file2.read_text(encoding="utf-8").strip())
    deadline2 = time.monotonic() + 3.0
    while time.monotonic() < deadline2 and _pid_alive(gpid2):
        time.sleep(0.05)
    assert not _pid_alive(gpid2), f"grandchild PID {gpid2} survived cancel teardown"


def test_remote_gemini_uses_hc_exec_not_hc_run_bg(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called: dict[str, object] = {}
    monkeypatch.setattr(ea, "find_binary", lambda n: "/usr/local/bin/hc" if n == "hc" else None)
    monkeypatch.setattr(ea, "resolve_route", lambda **_kw: {"ok": False, "localBinaryMissing": True, "policyRefused": False, "harness": "gemini", "role": "researcher"})
    monkeypatch.setattr(ea, "_run_remote", lambda *a, **kw: (called.setdefault("args", a), {"ok": True, "executionMode": "remote-hc-exec", "harness": "gemini"})[1])
    monkeypatch.setattr(ea.hc_lane_runner, "hc_run_lane", lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("gemini must never enter hc_run_lane")))

    res = ea.run_agent(harness="gemini", role="researcher", prompt="inspect", machine="peer-a", cwd="/srv/repo")
    assert res["ok"] is True and res["harness"] == "gemini"
    assert called["args"][0] == "peer-a" and called["args"][1] == "gemini"
