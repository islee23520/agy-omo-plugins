#!/usr/bin/env python3
"""Pure-stdlib stdio MCP server exposing Codex, Claude Code, Agy, and `hc` child lanes."""
from __future__ import annotations

import json
import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import agent_frontmatter  # noqa: E402
import external_agents as ea  # noqa: E402
import external_agents_mcp_tools as mcp_tools  # noqa: E402
import hc_lane_runner  # noqa: E402
import hc_lifecycle  # noqa: E402
import hook_state  # noqa: E402
import mcp_jsonrpc_server as rpc  # noqa: E402
import omo_harness_catalog  # noqa: E402
import quota_allocator as qa  # noqa: E402


class UnknownToolError(Exception):
    """Raised when an MCP client calls an unregistered tool name."""


TOOLS = mcp_tools.build_agent_mcp_tools(sorted(list(ea.CATEGORY_ROUTING.keys()) + list(omo_harness_catalog.AGENT_ALIASES.keys())))


def _require_hc() -> str:
    hc_bin = ea.find_binary("hc")
    if not hc_bin:
        raise UnknownToolError("`hc` binary not found on PATH.")
    return hc_bin


def _is_async_tool(name: str, args: dict[str, object]) -> bool:  # noqa: OBJECT_OK
    return name in ("run", "hc_wait") or (name == "hc_send" and bool(args.get("wait", False)))


def _req_timeout(raw: object, default_sec: int) -> int:  # noqa: OBJECT_OK
    if raw is None or str(raw).strip() == "":
        return default_sec
    try:
        return max(1, int(float(str(raw).strip())))
    except ValueError:
        return default_sec


def _normalize_pending_wait(
    res: dict[str, object], addr: str, waited_sec: int, req_sec: int  # noqa: OBJECT_OK
) -> dict[str, object]:  # noqa: OBJECT_OK
    lane = str(res.get("laneAddress") or addr or "")
    out = dict(res)
    out.update({
        "ok": True,
        "pending": True,
        "stillRunning": True,
        "timedOut": True,
        "status": "running",
        "waitedSeconds": waited_sec,
        "requestedTimeoutSeconds": req_sec,
        "nextAction": (
            f"Lane `{lane}` is still running; call hc_wait(address='{lane}', timeoutSeconds={rpc.MCP_DEFAULT_WAIT_SECONDS}) "
            f"or hc_status(address='{lane}') to continue, or hc_kill(address='{lane}') to abort."
            if lane else "Target is still running; retry hc_wait or hc_status."
        ),
    })
    return out


def _is_still_running_timeout(res: dict[str, object]) -> bool:  # noqa: OBJECT_OK
    st_raw = hc_lane_runner.extract_status_str(res.get("status")).lower()
    reason = str(res.get("waitReason") or res.get("reason") or "").strip().lower()
    rejected = (res.get("sent") is False) or bool(res.get("rejected"))
    return reason == "timeout" and not rejected and st_raw not in ("blocked", "error", "failed", "rejected")


def _handle_hc_lifecycle(name: str, args: dict[str, object], conv_id: str = "") -> tuple[bool, dict[str, object]]:  # noqa: OBJECT_OK
    if name == "hc_launch":
        res = ea.hc_launch(
            template=str(args.get("template") or ""),
            prompt=str(args.get("prompt") or ""),
            cwd=args.get("cwd") if isinstance(args.get("cwd"), str) else None,
            name=args.get("name") if isinstance(args.get("name"), str) else None,
            machine=args.get("machine") if isinstance(args.get("machine"), str) else None,
            allow_agy_orchestrator=bool(args.get("allowAgyOrchestrator", False)),
            orchestrator_reason=args.get("orchestratorReason") if isinstance(args.get("orchestratorReason"), str) else None,
            category=args.get("category") if isinstance(args.get("category"), str) else None,
            conv_id=conv_id or None,
        )
        return not bool(res.get("ok")), res
    if name == "hc_wait":
        hc_bin = _require_hc()
        addr = args.get("address") if isinstance(args.get("address"), str) else None
        out_pat = args.get("outputPattern") if isinstance(args.get("outputPattern"), str) else None
        req_sec = _req_timeout(args.get("timeoutSeconds"), rpc.MCP_DEFAULT_WAIT_SECONDS)
        eff_sec = rpc.clamp_mcp_timeout(req_sec, default_sec=rpc.MCP_DEFAULT_WAIT_SECONDS)
        res = hc_lane_runner.hc_wait(
            hc_bin,
            address=addr,
            children=args.get("children") if isinstance(args.get("children"), str) else None,
            timeout_seconds=eff_sec,
            output_pattern=out_pat,
        )
        term_states = ("done", "completed", "failed", "blocked", "error", "idle")
        fail_states = ("failed", "blocked", "error")
        if isinstance(res.get("children"), list):
            for ch in res["children"]:
                if isinstance(ch, dict):
                    cid, cst = str(ch.get("address") or ch.get("terminal") or ""), hc_lane_runner.extract_status_str(ch.get("status")).lower()
                    if cid and cst in term_states:
                        hook_state.update_hc_lane_state(cid, status=cst, conv_id=conv_id, create=False, owned=False)
        st_raw = hc_lane_runner.extract_status_str(res.get("status")).lower()
        is_failed = st_raw in fail_states
        if not is_failed and _is_still_running_timeout(res):
            if addr:
                hook_state.update_hc_lane_state(addr, status="running", conv_id=conv_id, create=False, owned=False)
            return False, _normalize_pending_wait(res, addr or "", eff_sec, req_sec)
        if addr:
            is_pat_match = bool(out_pat) or str(res.get("reason") or "").strip().lower() == "output" or res.get("ended") is False
            wait_st = st_raw if st_raw in term_states else ("done" if (res.get("ok") and not is_pat_match) else "")
            if wait_st:
                hook_state.update_hc_lane_state(addr, status=wait_st, conv_id=conv_id, create=False, owned=False)
        if is_failed:
            res = dict(res); res["ok"] = False
            return True, res
        return not bool(res.get("ok")), res
    if name == "hc_send":
        hc_bin, addr, text = _require_hc(), str(args.get("address") or ""), str(args.get("text") or "")
        wait = bool(args.get("wait", False))
        req_sec = _req_timeout(args.get("timeoutSeconds"), rpc.MCP_DEFAULT_WAIT_SECONDS)
        eff_sec = rpc.clamp_mcp_timeout(req_sec, default_sec=rpc.MCP_DEFAULT_WAIT_SECONDS) if wait else req_sec
        first_ln = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
        task_lbl = " ".join(first_ln.split())[:56]
        res = hc_lane_runner.hc_send(
            hc_bin,
            address=addr,
            text=text,
            wait=wait,
            timeout_seconds=eff_sec,
            if_status=args.get("ifStatus") if isinstance(args.get("ifStatus"), str) else None,
            force=bool(args.get("force", False)),
        )
        st_raw = hc_lane_runner.extract_status_str(res.get("status")).lower()
        is_rejected = (res.get("sent") is False) or bool(res.get("rejected"))
        is_failed = st_raw in ("failed", "blocked", "error")
        if wait and not is_rejected and not is_failed and _is_still_running_timeout(res):
            if addr:
                hook_state.update_hc_lane_state(addr, status="running", conv_id=conv_id, task=task_lbl, create=True, owned=False)
            return False, _normalize_pending_wait(res, addr, eff_sec, req_sec)
        if wait and addr:
            eff_st = (st_raw if is_failed else (st_raw if st_raw in ("done", "completed", "failed", "blocked", "error", "idle") else ("done" if res.get("ok") else ""))) if (not is_rejected and (res.get("ok") or res.get("ended") is True or is_failed)) else ""
            if eff_st:
                hook_state.update_hc_lane_state(addr, status=eff_st, conv_id=conv_id, task=task_lbl, create=bool(res.get("ok") and not is_failed), owned=False)
        elif addr and not is_rejected and not is_failed and res.get("ok"):
            hook_state.update_hc_lane_state(addr, status="running", conv_id=conv_id, task=task_lbl, create=True, owned=False)
        elif addr and not is_rejected and is_failed:
            hook_state.update_hc_lane_state(addr, status=st_raw, conv_id=conv_id, task=task_lbl, create=False, owned=False)
        if is_rejected or is_failed:
            res = dict(res); res["ok"] = False
            return True, res
        return not bool(res.get("ok")), res
    if name == "hc_kill":
        hc_bin = _require_hc()
        res = hc_lane_runner.hc_kill(hc_bin, address=str(args.get("address") or ""), remove=bool(args.get("remove", True)))
        return not bool(res.get("ok")), res
    res = ea.hc_status(address=args.get("address") if isinstance(args.get("address"), str) else None, lines=int(str(args.get("lines") or 60)))
    return not bool(res.get("ok")), res


def _handle_call(name: str, args: dict[str, object], conv_id: str = "") -> tuple[bool, dict[str, object]]:  # noqa: OBJECT_OK
    if name == "discover":
        out = dict(ea.discover(include_remote=bool(args.get("includeRemote", False))))
        out["quotas"] = qa.read_harness_quotas()
        return False, out
    if name == "probe":
        if args.get("clearCooldown"):
            ea.clear_cooldown()
        return False, {"ok": True, "harnesses": ea.probe_harnesses(live_check=bool(args.get("liveCheck", False))), "quotas": qa.read_harness_quotas()}
    if name == "route":
        cat = args.get("category")
        role = str(args.get("role") or "implementer")
        raw_cnt = args.get("count")
        if raw_cnt is not None and int(str(raw_cnt)) >= 1:
            alloc = qa.allocate_tasks(count=int(str(raw_cnt)), role=role, category=str(cat) if cat else None)
            return not bool(alloc.get("ok")), alloc
        if cat:
            res = dict(ea.resolve_route(category=str(cat), role=role, fallback="cross"))
            res["quotas"] = qa.read_harness_quotas()
            return not bool(res.get("ok")), res
        return False, {"ok": True, "routes": ea.routing_table(), "quotas": qa.read_harness_quotas()}
    if name == "run":
        keep = args.get("keepLane")
        req_sec = _req_timeout(args.get("timeoutSeconds"), 300)
        eff_sec = rpc.clamp_mcp_timeout(req_sec, default_sec=rpc.MCP_DEFAULT_WAIT_SECONDS)
        res = ea.run_agent(
            harness=str(args.get("harness") or "auto"),
            role=str(args.get("role") or "implementer"),
            prompt=str(args.get("prompt") or ""),
            cwd=args.get("cwd") if isinstance(args.get("cwd"), str) else None,
            model=args.get("model") if isinstance(args.get("model"), str) else None,
            effort=args.get("effort") if isinstance(args.get("effort"), str) else None,
            machine=args.get("machine") if isinstance(args.get("machine"), str) else None,
            resume_id=args.get("resumeId") if isinstance(args.get("resumeId"), str) else None,
            timeout_seconds=eff_sec,
            fallback=str(args.get("fallback") or "cross"),
            category=args.get("category") if isinstance(args.get("category"), str) else None,
            json_schema=args.get("jsonSchema") if isinstance(args.get("jsonSchema"), str) else None,
            execution_mode=str(args.get("executionMode") or "auto"),
            keep_lane=True if keep is None else bool(keep),
            conv_id=conv_id or None,
            service_tier=args.get("serviceTier") if isinstance(args.get("serviceTier"), str) else None,
            writes=[str(w) for w in args["writes"] if isinstance(w, str) and w.strip()] if isinstance(args.get("writes"), list) else None,
            cancel_check=rpc.is_request_cancelled,
        )
        if res.get("executionMode") == "hc-lane" and bool(res.get("keepLane")) and _is_still_running_timeout(res):
            lane_addr = str(res.get("laneAddress") or "")
            if lane_addr:
                hook_state.update_hc_lane_state(lane_addr, status="running", conv_id=conv_id, create=False, owned=False)
            return False, _normalize_pending_wait(res, lane_addr, eff_sec, req_sec)
        return not bool(res.get("ok")), res
    if name in ("hc_launch", "hc_wait", "hc_send", "hc_kill", "hc_status"):
        return _handle_hc_lifecycle(name, args, conv_id=conv_id)
    if name == "harness_catalog":
        catalog = omo_harness_catalog.build_catalog()
        agents_audit = agent_frontmatter.audit_agents_dir()
        payload = {"ok": bool(catalog.get("ok") and agents_audit.get("ok")), "catalog": catalog, "agents_audit": agents_audit}
        return not bool(payload["ok"]), payload
    raise UnknownToolError(f"Unknown tool: {name}")


def main() -> None:
    """Serve JSON-RPC 2.0 MCP requests over stdio with non-blocking async waits."""
    hc_lifecycle.install_shutdown_handlers()
    rpc.serve_stdio(
        "omo-native-external-agents",
        "1.2.0",
        TOOLS,
        _handle_call,
        is_async_tool=_is_async_tool,
        extract_conv_id=hook_state.extract_mcp_conv_id,
        on_shutdown=hc_lifecycle.cleanup_owned_lanes,
    )


if __name__ == "__main__":
    main()
