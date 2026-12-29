#!/usr/bin/env python3
"""Clean-room pure-Python stdio MCP server wrapping the MIT `ast-grep` binary."""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, Final, List, Optional, Sequence, Tuple

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.append(SCRIPT_DIR)

import ast_grep_runner as runner  # noqa: E402
import bundle_mcp_stdio as stdio  # noqa: E402

SERVER_NAME: Final[str] = "omo-bundle-ast-grep"
SERVER_VERSION: Final[str] = "4.0.0"
FALLBACK_SERVER_NAME: Final[str] = "omo-bundle-ast-grep-fallback"
ToolPayload = Dict[str, object]  # noqa: OBJECT_OK

TOOLS: Final[Tuple[ToolPayload, ...]] = (
    {
        "name": "search",
        "description": "Search code by AST pattern using the MIT ast-grep CLI.",
        "inputSchema": {
            "type": "object",
            "required": ["pattern", "lang"],
            "properties": {
                "pattern": {"type": "string", "description": "AST pattern to match (e.g. foo($ARG))."},
                "lang": {"type": "string", "description": "Target language (e.g. python, typescript, rust, go)."},
                "path": {"type": "string", "description": "File or directory to search (default '.')."},
                "paths": {"type": "array", "items": {"type": "string"}, "description": "Optional list of paths to search."},
                "maxMatches": {"type": "integer", "description": "Maximum matches to return (default 50, max 500)."},
            },
        },
    },
    {
        "name": "rewrite",
        "description": "Preview or apply AST pattern rewrites using ast-grep. Runs dry-run preview by default.",
        "inputSchema": {
            "type": "object",
            "required": ["pattern", "rewrite", "lang"],
            "properties": {
                "pattern": {"type": "string", "description": "AST pattern to match."},
                "rewrite": {"type": "string", "description": "Replacement AST pattern."},
                "lang": {"type": "string", "description": "Target language."},
                "path": {"type": "string", "description": "File or directory to rewrite (default '.')."},
                "paths": {"type": "array", "items": {"type": "string"}, "description": "Optional list of paths."},
                "apply": {"type": "boolean", "description": "Apply rewrites on disk via --update-all (default false)."},
                "maxMatches": {"type": "integer", "description": "Preview limit and apply safety cap (default 50, max 500)."},
            },
        },
    },
    {
        "name": "scan",
        "description": "Scan (and optionally apply fixes) with an ast-grep YAML ruleFile or inlineRules.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "ruleFile": {"type": "string", "description": "Path to a YAML rule file (mutually exclusive with inlineRules)."},
                "inlineRules": {"type": "string", "description": "Inline YAML rule content up to 64 KiB (mutually exclusive with ruleFile)."},
                "path": {"type": "string", "description": "File or directory to scan (default '.')."},
                "paths": {"type": "array", "items": {"type": "string"}, "description": "Optional list of paths."},
                "apply": {"type": "boolean", "description": "Apply rule fixes on disk via --update-all (default false)."},
                "maxMatches": {"type": "integer", "description": "Preview limit and apply safety cap (default 50, max 500)."},
            },
        },
    },
)


def _str_arg(args: ToolPayload, *keys: str, default: str = "") -> str:
    for key in keys:
        val = args.get(key)
        if isinstance(val, str):
            return val
    return default


def _opt_str_arg(args: ToolPayload, *keys: str) -> Optional[str]:
    for key in keys:
        val = args.get(key)
        if isinstance(val, str):
            return val
    return None


def _paths_arg(args: ToolPayload) -> Optional[List[str]]:
    raw = args.get("paths")
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, str) and item.strip()]
    return None


def _bool_arg(args: ToolPayload, key: str, default: bool = False) -> bool:
    val = args.get(key)
    return val if isinstance(val, bool) else default


def _max_arg(args: ToolPayload) -> int:
    raw = args.get("maxMatches") if "maxMatches" in args else args.get("max_matches")
    return runner.clamp_max_matches(raw)


def handle_tool_call(name: str, args: ToolPayload, binary: Optional[str] = None) -> ToolPayload:
    path = _str_arg(args, "path", default=".")
    paths: Optional[Sequence[str]] = _paths_arg(args)
    max_matches = _max_arg(args)
    if name == "search":
        return runner.run_search(
            pattern=_str_arg(args, "pattern"),
            lang=_str_arg(args, "lang", "language"),
            path=path,
            max_matches=max_matches,
            paths=paths,
            binary=binary,
        )
    if name == "rewrite":
        rewrite_val = _opt_str_arg(args, "rewrite")
        return runner.run_rewrite(
            pattern=_str_arg(args, "pattern"),
            rewrite=rewrite_val if rewrite_val is not None else "",
            lang=_str_arg(args, "lang", "language"),
            path=path,
            apply=_bool_arg(args, "apply", False),
            max_matches=max_matches,
            paths=paths,
            binary=binary,
        ) if rewrite_val is not None else {"ok": False, "error": "rewrite must be a string."}
    if name == "scan":
        return runner.run_scan(
            rule_file=_opt_str_arg(args, "ruleFile", "rule_file"),
            inline_rules=_opt_str_arg(args, "inlineRules", "inline_rules"),
            path=path,
            apply=_bool_arg(args, "apply", False),
            max_matches=max_matches,
            paths=paths,
            binary=binary,
        )
    return {"ok": False, "error": f"Unknown tool: {name}"}


def handle_message(msg: ToolPayload, binary: str) -> Optional[ToolPayload]:
    mid = msg.get("id")
    if mid is None or isinstance(mid, bool) or not isinstance(mid, (str, int)):
        return None
    method = msg.get("method")
    params_raw = msg.get("params")
    params: ToolPayload = params_raw if isinstance(params_raw, dict) else {}
    if method == "initialize":
        result: ToolPayload = {
            "protocolVersion": str(params.get("protocolVersion") or "2025-06-18"),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        }
        return {"jsonrpc": "2.0", "id": mid, "result": result}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": mid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": mid, "result": {"tools": list(TOOLS)}}
    if method == "tools/call":
        tname = str(params.get("name") or "")
        raw_args = params.get("arguments")
        targs: ToolPayload = raw_args if isinstance(raw_args, dict) else {}
        payload = handle_tool_call(tname, targs, binary=binary)
        res_body: ToolPayload = {
            "isError": not bool(payload.get("ok")),
            "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}],
        }
        return {"jsonrpc": "2.0", "id": mid, "result": res_body}
    return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}


def serve_fallback(reason: str = runner.INSTALL_HINT) -> None:
    stdio.serve_fallback_stdio(
        FALLBACK_SERVER_NAME,
        "ast_grep_status",
        "Reports why the standalone MIT ast-grep MCP server is unavailable on this machine.",
        reason,
    )


def serve_stdio(binary: str) -> None:
    stdio.configure_stdio()
    try:
        for raw in sys.stdin:
            text = raw.strip()
            if not text:
                continue
            try:
                msg = json.loads(text)
            except (ValueError, RecursionError):
                continue
            if not isinstance(msg, dict):
                continue
            reply = handle_message(msg, binary)
            if reply is not None:
                sys.stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
                sys.stdout.flush()
    except (BrokenPipeError, KeyboardInterrupt):
        return


def main() -> None:
    binary = runner.find_ast_grep()
    if not binary:
        serve_fallback(runner.INSTALL_HINT)
        return
    serve_stdio(binary)


if __name__ == "__main__":
    main()
