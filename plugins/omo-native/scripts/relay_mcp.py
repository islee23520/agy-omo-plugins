#!/usr/bin/env python3
"""Pure-stdlib stdio MCP server exposing native OmO-relay over `hc` (`omo-native_relay`)."""
from __future__ import annotations

import os
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hc_lane_runner  # noqa: E402
import hc_lifecycle  # noqa: E402
import hook_state  # noqa: E402
import mcp_jsonrpc_server as rpc  # noqa: E402
import relay_core as relay  # noqa: E402
import relay_mcp_tools  # noqa: E402


class UnknownToolError(Exception):
    """Raised when an MCP client calls an unknown tool name."""


TOOLS = relay_mcp_tools.build_relay_mcp_tools()


def _handle_call(name: str, args: dict[str, object], conv_id: str = "") -> tuple[bool, dict[str, object]]:  # noqa: OBJECT_OK
    if name == "relay_list_machines":
        res = relay.list_machines()
        return not bool(res.get("ok")), res
    if name == "relay_shell":
        eff_sec = rpc.clamp_mcp_timeout(args.get("timeoutSeconds"), default_sec=30)
        res = relay.run_shell(
            machine=str(args.get("machine") or "local"),
            command=str(args.get("command") or ""),
            cwd=args.get("cwd") if isinstance(args.get("cwd"), str) else None,
            timeout_seconds=eff_sec,
        )
        return res.get("kind") == "rejected", res
    if name == "relay_fanout":
        raw_machines = args.get("machines")
        machines_arg = raw_machines if isinstance(raw_machines, (str, list)) else None
        eff_sec = rpc.clamp_mcp_timeout(args.get("timeoutSeconds"), default_sec=30)
        res = relay.fanout_shell(
            command=str(args.get("command") or ""),
            machines=machines_arg,
            cwd=args.get("cwd") if isinstance(args.get("cwd"), str) else None,
            timeout_seconds=eff_sec,
        )
        return not bool(res.get("ok")), res
    if name == "relay_read_file":
        res = relay.read_file(
            machine=str(args.get("machine") or "local"),
            path=str(args.get("path") or ""),
            start_line=int(str(args["startLine"])) if args.get("startLine") is not None else None,
            end_line=int(str(args["endLine"])) if args.get("endLine") is not None else None,
            max_bytes=int(str(args.get("maxBytes") or relay.MAX_FILE_BYTES)),
        )
        return not bool(res.get("ok")), res
    if name == "relay_write_file":
        res = relay.write_file(
            machine=str(args.get("machine") or "local"),
            path=str(args.get("path") or ""),
            content=str(args.get("content") or ""),
            create_parent_dirs=bool(args.get("createParentDirs", True)),
        )
        return not bool(res.get("ok")), res
    if name == "relay_edit_file":
        res = relay.edit_file(
            machine=str(args.get("machine") or "local"),
            path=str(args.get("path") or ""),
            exact=str(args.get("exact") or ""),
            replacement=str(args.get("replacement") or ""),
        )
        return not bool(res.get("ok")), res
    if name == "relay_grep":
        res = relay.grep_files(
            machine=str(args.get("machine") or "local"),
            directory=str(args.get("directory") or ""),
            pattern=str(args.get("pattern") or ""),
            max_matches=int(str(args.get("maxMatches") or 100)),
        )
        return not bool(res.get("ok")), res
    if name == "relay_thread_list":
        res = relay.thread_list(
            machine=args.get("machine") if isinstance(args.get("machine"), str) else None,
            include_all=bool(args.get("includeAll", False)),
        )
        return not bool(res.get("ok")), res
    if name == "relay_thread_create":
        res = relay.thread_create(
            template=str(args.get("template") or ""),
            prompt=str(args.get("prompt") or ""),
            cwd=args.get("cwd") if isinstance(args.get("cwd"), str) else None,
            name=args.get("name") if isinstance(args.get("name"), str) else None,
            machine=args.get("machine") if isinstance(args.get("machine"), str) else None,
            allow_agy_orchestrator=bool(args.get("allowAgyOrchestrator", False)),
            orchestrator_reason=args.get("orchestratorReason") if isinstance(args.get("orchestratorReason"), str) else None,
            conv_id=conv_id or None,
        )
        return not bool(res.get("ok")), res
    if name == "relay_thread_read":
        res = relay.thread_read(address=str(args.get("address") or ""), lines=int(str(args.get("lines") or 80)))
        return not bool(res.get("ok")), res
    if name == "relay_thread_send":
        addr = str(args.get("address") or "")
        wait = bool(args.get("wait", False))
        eff_sec = rpc.clamp_mcp_timeout(args.get("timeout"), default_sec=rpc.MCP_DEFAULT_WAIT_SECONDS) if wait else rpc.MCP_DEFAULT_WAIT_SECONDS
        res = relay.thread_send(
            address=addr,
            message=str(args.get("message") or ""),
            force=bool(args.get("force", False)),
            wait=wait,
            timeout=eff_sec,
        )
        st_raw = hc_lane_runner.extract_status_str(res.get("status")).lower()
        is_rejected = (res.get("sent") is False) or bool(res.get("rejected"))
        is_failed = st_raw in ("failed", "blocked", "error")
        if wait and not is_rejected and not is_failed and str(res.get("reason") or "").strip().lower() == "timeout":
            if addr:
                hook_state.update_hc_lane_state(addr, status="running", conv_id=conv_id, create=False, owned=False)
            out = dict(res)
            out.update({"ok": True, "pending": True, "stillRunning": True, "timedOut": True, "status": "running", "waitedSeconds": eff_sec})
            return False, out
        if addr:
            eff_st = (st_raw if is_failed else ((st_raw if st_raw in ("done", "completed", "failed", "blocked", "error", "idle") else ("done" if res.get("ok") else "")) if (res.get("ok") or res.get("ended") is True) else "")) if (not is_rejected and (wait or is_failed)) else ("running" if (not wait and not is_rejected and not is_failed and res.get("ok")) else "")
            if eff_st:
                hook_state.update_hc_lane_state(addr, status=eff_st, conv_id=conv_id, create=False, owned=False)
        if is_rejected or is_failed:
            res = dict(res); res["ok"] = False
            return True, res
        return not bool(res.get("ok")), res
    if name == "relay_thread_close":
        res = relay.thread_close(address=str(args.get("address") or ""))
        return not bool(res.get("ok")), res
    raise UnknownToolError(f"Unknown tool: {name}")


def main() -> None:
    """Serve JSON-RPC 2.0 MCP requests over stdio with non-blocking waits."""
    hc_lifecycle.install_shutdown_handlers()
    rpc.serve_stdio(
        "omo-native-relay",
        "1.1.0",
        TOOLS,
        _handle_call,
        is_async_tool=lambda n, a: n == "relay_thread_send" and bool(a.get("wait", False)),
        extract_conv_id=hook_state.extract_mcp_conv_id,
        on_shutdown=hc_lifecycle.cleanup_owned_lanes,
    )


if __name__ == "__main__":
    main()
