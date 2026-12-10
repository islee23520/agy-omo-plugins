#!/usr/bin/env python3
"""Persistent `hc` terminal thread lifecycle helpers for `omo-native_relay`."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Final

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hc_lanes  # noqa: E402
import hook_state  # noqa: E402
from harness_probe import _extended_env, find_binary  # noqa: E402


def error_payload(code: str, message: str, next_action: str = "") -> dict[str, str]:
    """Build a structured relay error payload."""
    return {"code": code, "message": message, "next_action": next_action}


def thread_list(machine: str | None = None, include_all: bool = False) -> dict[str, object]:  # noqa: OBJECT_OK
    """List persistent `hc` terminal threads across the mesh."""
    hc_bin = find_binary("hc")
    if not hc_bin:
        return {"ok": False, "error": error_payload("unsupported", "hc binary not found.")}
    cmd = [hc_bin, "ls", "--json"]
    if include_all:
        cmd.append("--all")
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, env=_extended_env())
    if proc.returncode != 0:
        return {"ok": False, "error": error_payload("host_unavailable", (proc.stderr or proc.stdout).strip())}
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": error_payload("internal_error", str(exc))}
    terminals = data.get("terminals") or []
    if machine:
        terminals = [t for t in terminals if isinstance(t, dict) and (t.get("machine") == machine or (machine == "local" and not t.get("machine")))]
    return {"ok": True, "threads": terminals, "machines": data.get("machines") or []}


def thread_create(
    template: str,
    prompt: str,
    cwd: str | None = None,
    name: str | None = None,
    machine: str | None = None,
    allow_agy_orchestrator: bool = False,
    orchestrator_reason: str | None = None,
    conv_id: str | None = None,
) -> dict[str, object]:  # noqa: OBJECT_OK
    """Create a persistent `hc` thread, enforcing the no-subordinate-agy guardrail."""
    res = hc_lanes.hc_launch(
        template=template, prompt=prompt, cwd=cwd, name=name, machine=machine,
        allow_agy_orchestrator=allow_agy_orchestrator, orchestrator_reason=orchestrator_reason,
        conv_id=conv_id,
    )
    if res.get("blocked"):
        res.setdefault("code", "policy_blocked")
    return res


def thread_read(address: str, lines: int = 80) -> dict[str, object]:  # noqa: OBJECT_OK
    """Read tail output and status from a persistent `hc` terminal."""
    return hc_lanes.hc_status(address=address, lines=lines)


def _run_thread_json(hc_bin: str, args: list[str], address: str, timeout: int) -> dict[str, object]:  # noqa: OBJECT_OK
    proc = subprocess.run([hc_bin, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=_extended_env())
    raw = (proc.stdout or "").strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            parsed.setdefault("ok", proc.returncode == 0)
            return parsed
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"relay_threads json parse fallback ({address}): {exc}\n")
    return {"ok": proc.returncode == 0, "address": address, "output": raw or (proc.stderr or "").strip()}


def thread_send(address: str, message: str, force: bool = False, wait: bool = False, timeout: int = 180) -> dict[str, object]:  # noqa: OBJECT_OK
    """Send input text into a persistent `hc` terminal using `hc send`."""
    hc_bin = find_binary("hc")
    if not hc_bin:
        return {"ok": False, "error": error_payload("unsupported", "hc binary not found.")}
    cmd = ["send", "--json"]
    if force:
        cmd.append("--force")
    if wait:
        cmd.extend(["--wait", "--timeout", str(int(timeout))])
    cmd.extend([address, message])
    return _run_thread_json(hc_bin, cmd, address, int(timeout) + 15 if wait else 20)


def thread_close(address: str) -> dict[str, object]:  # noqa: OBJECT_OK
    """Close/terminate a persistent `hc` terminal using `hc kill`."""
    hc_bin = find_binary("hc")
    if not hc_bin:
        return {"ok": False, "error": error_payload("unsupported", "hc binary not found.")}
    res = _run_thread_json(hc_bin, ["kill", "--json", address], address, 15)
    if res.get("ok"):
        hook_state.update_hc_lane_state(address, status="killed")
    return res
