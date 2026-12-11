#!/usr/bin/env python3
"""Pure-stdlib stdio MCP server exposing Codex, Claude Code, Agy, and `hc` child lanes."""
from __future__ import annotations

import json
import os
import subprocess
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import external_agents as ea  # noqa: E402
import external_agents_mcp_tools as mcp_tools  # noqa: E402
import hc_lane_runner  # noqa: E402
import hook_state  # noqa: E402
import omo_agents_sync  # noqa: E402
import omo_harness_catalog  # noqa: E402
import omo_model_policy as mp  # noqa: E402
import quota_allocator as qa  # noqa: E402


class UnknownToolError(Exception):
    """Raised when an MCP client calls an unregistered tool name."""


TOOLS = mcp_tools.build_agent_mcp_tools(sorted(list(ea.CATEGORY_ROUTING.keys()) + list(omo_harness_catalog.AGENT_ALIASES.keys())))


def _require_hc() -> str:
    hc_bin = ea.find_binary("hc")
    if not hc_bin:
        raise UnknownToolError("`hc` binary not found on PATH.")
    return hc_bin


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
        res = hc_lane_runner.hc_wait(
            hc_bin,
            address=addr,
            children=args.get("children") if isinstance(args.get("children"), str) else None,
            timeout_seconds=int(str(args.get("timeoutSeconds") or 180)),
            output_pattern=args.get("outputPattern") if isinstance(args.get("outputPattern"), str) else None,
        )
        if addr:
            st_raw = str(res.get("status") or "").strip().lower()
            wait_st = st_raw if st_raw in ("done", "completed", "failed", "blocked", "idle") else ("done" if res.get("ok") else "failed")
            hook_state.update_hc_lane_state(addr, status=wait_st, conv_id=conv_id)
        return not bool(res.get("ok")), res
    if name == "hc_send":
        hc_bin, addr, text = _require_hc(), str(args.get("address") or ""), str(args.get("text") or "")
        wait = bool(args.get("wait", False))
        if addr:
            first_ln = next((ln.strip() for ln in text.splitlines() if ln.strip()), "")
            hook_state.update_hc_lane_state(addr, status="running", conv_id=conv_id, task=" ".join(first_ln.split())[:56])
        res = hc_lane_runner.hc_send(
            hc_bin,
            address=addr,
            text=text,
            wait=wait,
            timeout_seconds=int(str(args.get("timeoutSeconds") or 180)),
            if_status=args.get("ifStatus") if isinstance(args.get("ifStatus"), str) else None,
            force=bool(args.get("force", False)),
        )
        if wait and addr:
            hook_state.update_hc_lane_state(addr, status=("done" if res.get("ok") else "failed"), conv_id=conv_id)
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
        res = ea.run_agent(
            harness=str(args.get("harness") or "auto"),
            role=str(args.get("role") or "implementer"),
            prompt=str(args.get("prompt") or ""),
            cwd=args.get("cwd") if isinstance(args.get("cwd"), str) else None,
            model=args.get("model") if isinstance(args.get("model"), str) else None,
            effort=args.get("effort") if isinstance(args.get("effort"), str) else None,
            machine=args.get("machine") if isinstance(args.get("machine"), str) else None,
            resume_id=args.get("resumeId") if isinstance(args.get("resumeId"), str) else None,
            timeout_seconds=int(str(args.get("timeoutSeconds") or 300)),
            fallback=str(args.get("fallback") or "cross"),
            category=args.get("category") if isinstance(args.get("category"), str) else None,
            json_schema=args.get("jsonSchema") if isinstance(args.get("jsonSchema"), str) else None,
            execution_mode=str(args.get("executionMode") or "auto"),
            keep_lane=True if keep is None else bool(keep),
            conv_id=conv_id or None,
            service_tier=args.get("serviceTier") if isinstance(args.get("serviceTier"), str) else None,
        )
        return not bool(res.get("ok")), res
    if name in ("hc_launch", "hc_wait", "hc_send", "hc_kill", "hc_status"):
        return _handle_hc_lifecycle(name, args, conv_id=conv_id)
    if name == "harness_catalog":
        catalog = omo_harness_catalog.build_catalog()
        agents_audit = omo_agents_sync.audit_agents()
        payload = {"ok": bool(catalog.get("ok") and agents_audit.get("ok")), "catalog": catalog, "agents_audit": agents_audit}
        return not bool(payload["ok"]), payload
    if name == "model_policy":
        action = str(args.get("action") or "status").strip().lower()
        if action == "set_astra":
            mode = str(args.get("mode") or "")
            policy = mp.set_astra_mode(mode)
            out: dict[str, object] = {"ok": True, "policy": policy, "routes": ea.routing_table()}  # noqa: OBJECT_OK
            if bool(args.get("syncFleet", False)):
                out["fleet"] = _sync_omo_config_fleet()
            return False, out
        return False, {"ok": True, "policy": mp.get_astra_policy(), "routes": ea.routing_table()}
    raise UnknownToolError(f"Unknown tool: {name}")


def _sync_omo_config_fleet() -> list[dict[str, object]]:  # noqa: OBJECT_OK
    import hc_fleet_config
    import hc_fleet_transport

    synced: list[dict[str, object]] = []  # noqa: OBJECT_OK
    for m in hc_fleet_transport.list_machines():
        mname = str(m.get("name") or "")
        if not mname or m.get("state") != "connected":
            continue
        ok = hc_fleet_config.sync_omo_jsonc_remote(mname)
        synced.append({"machine": mname, "synced": ok})
    return synced


def main() -> None:
    """Serve JSON-RPC 2.0 MCP requests over stdio."""
    hook_state.configure_stdio()
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        mid = msg.get("id")
        if mid is None:
            continue
        method = msg.get("method")
        params = msg.get("params") or {}

        if method == "initialize":
            res: dict[str, object] = {  # noqa: OBJECT_OK
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "omo-native-external-agents", "version": "1.1.0"},
            }
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") or {}
            conv_id = hook_state.extract_mcp_conv_id(params)
            try:
                is_err, payload = _handle_call(tname, targs, conv_id=conv_id)
                res = {"isError": is_err, "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}]}
            except (UnknownToolError, ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
                res = {"isError": True, "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}]}
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\n")
            sys.stdout.flush()
            continue

        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
