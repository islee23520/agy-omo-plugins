#!/usr/bin/env python3
"""Persistent `hc` terminal thread lifecycle helpers for `omo-native_relay`."""
from __future__ import annotations

import os
import sys
from typing import Final

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hc_lane_runner  # noqa: E402
import hc_lanes  # noqa: E402
from harness_probe import find_binary  # noqa: E402


def error_payload(code: str, message: str, next_action: str = "") -> dict[str, str]:
    return {"code": code, "message": message, "next_action": next_action}


def thread_list(machine: str | None = None, include_all: bool = False) -> dict[str, object]:  # noqa: OBJECT_OK
    hc_bin = find_binary("hc")
    if not hc_bin:
        return {"ok": False, "error": error_payload("unsupported", "hc binary not found.")}
    cmd = ["ls", "--json", *(["--all"] if include_all else [])]
    rc, data, raw = hc_lane_runner._run_hc_json(hc_bin, cmd, timeout=15)
    if rc != 0 or not data:
        return {"ok": False, "error": error_payload("host_unavailable" if rc != 0 else "internal_error", raw)}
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
    res = hc_lanes.hc_launch(
        template=template, prompt=prompt, cwd=cwd, name=name, machine=machine,
        allow_agy_orchestrator=allow_agy_orchestrator, orchestrator_reason=orchestrator_reason,
        conv_id=conv_id,
    )
    if res.get("blocked"):
        res.setdefault("code", "policy_blocked")
    return res


def thread_read(address: str, lines: int = 80) -> dict[str, object]:  # noqa: OBJECT_OK
    return hc_lanes.hc_status(address=address, lines=lines)


def thread_send(address: str, message: str, force: bool = False, wait: bool = False, timeout: int = 180) -> dict[str, object]:  # noqa: OBJECT_OK
    hc_bin = find_binary("hc")
    if not hc_bin:
        return {"ok": False, "error": error_payload("unsupported", "hc binary not found.")}
    return hc_lane_runner.hc_send(hc_bin, address=address, text=message, wait=wait, timeout_seconds=timeout, force=force)


def thread_close(address: str) -> dict[str, object]:  # noqa: OBJECT_OK
    hc_bin = find_binary("hc")
    if not hc_bin:
        return {"ok": False, "error": error_payload("unsupported", "hc binary not found.")}
    return hc_lane_runner.hc_kill(hc_bin, address=address, remove=True)
