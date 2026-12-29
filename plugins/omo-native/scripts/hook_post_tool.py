#!/usr/bin/env python3
"""Antigravity PostToolUse hook entrypoint: records receipts & queues advisories."""
from __future__ import annotations

import json, os, re, sys  # noqa: E401
from typing import Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path: sys.path.insert(0, SCRIPT_DIR)

VERIFY_CATEGORIES: Final[frozenset[str]] = frozenset({"test", "lint", "build", "typecheck"})
AGENT_LSP_WRITERS: Final[frozenset[str]] = frozenset({
    "apply_edit", "safe_apply_edit", "safe_edit", "rename_symbol", "commit_session",
    "refactor", "replace_symbol_body", "insert_after_symbol", "insert_before_symbol", "safe_delete_symbol",
})
_NON_MUTATING_STATUSES: Final[frozenset[str]] = frozenset({
    "no_op", "noop", "no_changes", "unchanged", "error", "failed", "failure",
    "refused", "rejected", "cancelled", "canceled", "skipped", "preview", "dry_run", "patch_only",
    "timeout", "timed_out", "pending", "running", "in_progress", "queued", "aborted",
})
_PENDING_STATUSES: Final[frozenset[str]] = frozenset({"pending", "running", "background", "in_progress", "queued"})
_FAIL_STATUSES: Final[frozenset[str]] = frozenset({"error", "failed", "failure", "cancelled", "canceled", "timed_out", "timeout", "aborted"})
_OK_STATUSES: Final[frozenset[str]] = frozenset({"completed", "success", "passed", "ok"})
_ENVELOPE_KEYS: Final[Tuple[str, ...]] = ("result", "toolResult", "toolResponse", "toolOutput", "response", "data", "structuredContent")
_EXIT_CODE_KEYS: Final[Tuple[str, ...]] = ("exitCode", "exit_code", "returncode", "returnCode")
_NON_MUTATING_TEXT_RE: Final[re.Pattern[str]] = re.compile(
    r'"applied"\s*:\s*false|"ok"\s*:\s*false|"success"\s*:\s*false|"dry_?run"\s*:\s*true|"patch_?only"\s*:\s*true|"is_?error"\s*:\s*true'
    r'|\b(?:refused|no[\s_-]+changes|patch[\s_-]+only|no edits applied|not applied)\b',
    re.IGNORECASE,
)
_APPLIED_TRUE_RE: Final[re.Pattern[str]] = re.compile(r'"applied"\s*:\s*true', re.IGNORECASE)
_EXIT_CODE_RE: Final[re.Pattern[str]] = re.compile(r"Command exited with code (\d+)", re.IGNORECASE)
_INT_STR_RE: Final[re.Pattern[str]] = re.compile(r"^-?\d+$")
_INCOMPLETE_RE: Final[re.Pattern[str]] = re.compile(
    r"Tool is running as a background task|still running in the background|Command timed out", re.IGNORECASE
)
_BG_ID_RE: Final[re.Pattern[str]] = re.compile(
    r"Tool is running as a background task with task id:\s*([^\s\r\n]+)", re.IGNORECASE
)

_TRACKED_POST_TOOLS: Final[frozenset[str]] = frozenset({
    "ask_question", "run_workflow", "read_file", "view_file", "update_steps", "run_command", "shell_exec",
    "invoke_subagent", "swarm", "post_message", "call_mcp_tool", "write_file", "write_to_file", "edit_file",
    "replace_file_content", "multi_replace_file_content", "grep_search", "find_by_name", "list_dir",
    "mcp_omo-native_lsp_diagnostics", "mcp_omo-bundle_ast-grep_search", "mcp_omo-native_lsp_symbols",
    "mcp_omo-native_lsp_find_references", "mcp_omo-native_lsp_goto_definition", "mcp_omo-native_lsp_prepare_rename",
    "mcp_omo-native_relay_relay_read_file", "mcp_omo-native_relay_relay_grep", "mcp_omo-bundle_ast-grep_rewrite",
    "mcp_omo-bundle_ast-grep_scan", "mcp_omo-native_lsp_rename", "mcp_omo-native_lsp_format",
    "mcp_omo-native_relay_relay_write_file", "mcp_omo-native_relay_relay_edit_file",
    "mcp_omo-native_agents_run", "mcp_omo-native_agents_hc_launch", "mcp_omo-native_agents_hc_wait", "mcp_omo-native_agents_hc_send",
}) | frozenset(f"mcp_omo-native_lsp_{name}" for name in AGENT_LSP_WRITERS)

_NESTED_AGENTS_TOOLS: Final[frozenset[str]] = frozenset({
    "read_file", "view_file", "edit_file", "write_file",
    "write_to_file", "replace_file_content", "multi_replace_file_content",
})

ReceiptDict = Dict[str, Union[str, int, float, bool, List[str]]]


def _truthy(val: Optional[str]) -> bool:
    return bool(val and val.strip().lower() in ("true", "1", "yes"))


def _is_truthy_error(val: object) -> bool:  # noqa: OBJECT_OK
    if val is None or val is False: return False
    if isinstance(val, str): return bool(val.strip())
    if isinstance(val, (int, float)) and not isinstance(val, bool): return val != 0
    return (len(val) > 0) if isinstance(val, (list, dict)) else True


def _parse_exit_code(val: object) -> Optional[int]:  # noqa: OBJECT_OK
    if isinstance(val, int) and not isinstance(val, bool): return val
    return int(val.strip()) if isinstance(val, str) and _INT_STR_RE.match(val.strip()) else None


def _is_zero_val(val: object, allow_dict: bool = False) -> bool:  # noqa: OBJECT_OK
    return (isinstance(val, int) and not isinstance(val, bool) and val == 0) or (isinstance(val, (list, dict) if allow_dict else list) and len(val) == 0)


def _object_rejects_mutation(obj: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    if (any(obj.get(k) is True for k in ("isError", "is_error", "errored", "dry_run", "dryRun", "refused", "patch_only", "patchOnly"))
            or any(obj.get(k) is False for k in ("applied", "ok", "success", "modified"))
            or _is_truthy_error(obj.get("error"))
            or str(obj.get("status") or "").strip().lower() in _NON_MUTATING_STATUSES):
        return True
    return any(k in obj and _is_zero_val(obj[k], allow_dict=True) for k in ("changes", "edits_applied", "editsApplied")) or any(k in obj and _is_zero_val(obj[k]) for k in ("files_modified", "filesModified", "modified"))


def _unpack_result_value(
    val: object, dicts: List[Dict[str, object]], out_texts: List[str], raw_texts: List[str], depth: int = 0  # noqa: OBJECT_OK
) -> None:
    if depth > 6 or val is None: return
    if isinstance(val, str):
        text = val.strip()
        if not text: return
        raw_texts.append(text)
        if text.startswith("{"):
            try: sub = json.loads(text)
            except ValueError: sub = None
            if isinstance(sub, dict): _unpack_result_value(sub, dicts, out_texts, raw_texts, depth + 1); return
        out_texts.append(text); return
    if not isinstance(val, dict): return
    dicts.append(val); raw_texts.append(json.dumps(val, ensure_ascii=False))
    for ek in _ENVELOPE_KEYS:
        if val.get(ek) is not None: _unpack_result_value(val[ek], dicts, out_texts, raw_texts, depth + 1)
    if str(val.get("type") or "").upper() == "TOOL_CALL": return
    for ok_key in ("stdout", "output", "content"):
        ov = val.get(ok_key)
        if isinstance(ov, (str, dict)): _unpack_result_value(ov, dicts, out_texts, raw_texts, depth + 1)
        elif isinstance(ov, list):
            for item in ov:
                if isinstance(item, dict) and isinstance(item.get("text"), str): _unpack_result_value(item["text"], dicts, out_texts, raw_texts, depth + 1)


def is_lsp_disk_mutation(
    tool_short: str, args: Dict[str, str], prefix: str, error: str, transcript_path: str, step_idx: int
) -> bool:
    """Return True only when an `omo-native_lsp` disk-writer actually applied changes to disk."""
    if error or _truthy(args.get(f"{prefix}dry_run")) or _truthy(args.get(f"{prefix}dryRun")): return False
    step_body = ""
    if transcript_path and step_idx > 0:
        t_err, t_bg, _, step_body = __import__("transcript_scan").inspect_step_verification(transcript_path, step_idx)
        if t_err or t_bg: return False
    dicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    out_texts, raw_texts = [], []
    for blob in (args.get("_hook_top_meta", ""), args.get("_hook_result", ""), step_body):
        if blob.strip(): _unpack_result_value(blob, dicts, out_texts, raw_texts)
    confirmed_applied = False
    for obj in dicts:
        if _object_rejects_mutation(obj): return False
        if obj.get("applied") is True: confirmed_applied = True
    for txt in raw_texts:
        if _NON_MUTATING_TEXT_RE.search(txt): return False
        if _APPLIED_TRUE_RE.search(txt): confirmed_applied = True
    return (_truthy(args.get(f"{prefix}apply")) or _truthy(args.get(f"{prefix}write")) or confirmed_applied) if tool_short == "commit_session" else True


def evaluate_command_outcome(
    args: Dict[str, str], error: str, transcript_path: str, step_idx: int
) -> Tuple[bool, Optional[str], bool]:
    """Return `(errored, bg_task_id, confirmed_terminal_success)` from payload + transcript."""
    t_err, t_bg, t_ok, step_body = __import__("transcript_scan").inspect_step_verification(transcript_path, step_idx)
    bg_id: Optional[str] = t_bg
    pending, hook_err, saw_zero_ec, explicit_pass, dict_ok = bool(t_bg), bool(error), False, False, False
    dicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    out_texts, raw_texts, step_out = [], [], []
    for blob in (args.get("_hook_top_meta", ""), args.get("_hook_result", "")):
        if blob.strip(): _unpack_result_value(blob, dicts, out_texts, raw_texts)
    if step_body.strip(): _unpack_result_value(step_body, dicts, step_out, raw_texts)
    out_texts.extend(step_out)
    for obj in dicts:
        is_tc = str(obj.get("type") or "").upper() == "TOOL_CALL"
        if any(obj.get(k) is True for k in ("isError", "is_error", "errored")) or _is_truthy_error(obj.get("error")): hook_err = True
        if not is_tc and any(obj.get(k) is False for k in ("ok", "passed", "success")): hook_err = True
        if obj.get("background") is True or obj.get("pending") is True: pending = True
        if d_bg := str(obj.get("bgTaskId") or obj.get("taskId") or "").strip(): bg_id, pending = (bg_id or d_bg), True
        d_st = str(obj.get("status") or "").strip().lower()
        if d_st in _PENDING_STATUSES: pending = True
        elif d_st in _FAIL_STATUSES: hook_err = True
        elif d_st in _OK_STATUSES and not is_tc: dict_ok = True
        if not is_tc and any(obj.get(k) is True for k in ("ok", "passed", "success")): explicit_pass = True
        for ek in _EXIT_CODE_KEYS:
            if ek in obj and (ec := _parse_exit_code(obj[ek])) is not None:
                if ec != 0: hook_err = True
                else: saw_zero_ec = True
    for txt in out_texts:
        if m_ec := _EXIT_CODE_RE.search(txt):
            if int(m_ec.group(1)) != 0: hook_err = True
            else: saw_zero_ec = True
        if m_bg := _BG_ID_RE.search(txt): bg_id, pending = (bg_id or m_bg.group(1).strip()), True
        if _INCOMPLETE_RE.search(txt): pending = True
    errored = hook_err or bool(t_err)
    confirmed = not errored and not pending and not bg_id and (saw_zero_ec or explicit_pass or bool(t_ok) or (dict_ok and bool(out_texts)))
    return errored, bg_id, confirmed


def update_edit_verify_state(
    conv_id: str, step_idx: int, edited_path: Optional[str] = None, code_relevant: bool = False, verified_success: bool = False
) -> None:
    """Update per-conversation `edit_verify_state.json` atomically via `hook_state`."""
    if not conv_id or (not (code_relevant and edited_path) and not verified_success): return
    import hook_state  # noqa: PLC0415

    prev = hook_state.read_turn_state(conv_id, "edit_verify_state") or {}
    last_edit, code_edit, last_ver = int(prev.get("last_edit_step") or 0), int(prev.get("code_edit_step") or 0), int(prev.get("last_verified_step") or 0)
    raw_paths = prev.get("edited_paths")
    paths: List[str] = [str(p) for p in raw_paths if isinstance(p, str)] if isinstance(raw_paths, list) else []
    if code_relevant and edited_path:
        last_edit, code_edit = max(last_edit, step_idx), max(code_edit, step_idx)
        if edited_path in paths: paths.remove(edited_path)
        paths = (paths + [edited_path])[-20:]
    if verified_success: last_ver = max(last_ver, step_idx)
    hook_state.write_turn_state(conv_id, "edit_verify_state", {"last_edit_step": last_edit, "code_edit_step": code_edit, "last_verified_step": last_ver, "edited_paths": paths})


def record_post_tool_receipt(
    conv_id: str, tool_name: str, kind: str, detail: ReceiptDict, step_idx: int, confirmed_terminal: bool = False
) -> ReceiptDict:
    """Record a PostToolUse receipt, computing `verified_success` and updating `edit_verify_state`."""
    import hook_state  # noqa: PLC0415

    rec: ReceiptDict = dict(detail)
    if kind == "check":
        raw_cats = rec.get("categories")
        cats = [str(c) for c in raw_cats] if isinstance(raw_cats, list) else []
        is_verify = tool_name in ("run_command", "shell_exec") and any(c in VERIFY_CATEGORIES for c in cats)
        verified = bool(is_verify and confirmed_terminal and not rec.get("errored") and not rec.get("bgTaskId"))
        rec["verified_success"] = verified
        hook_state.record_receipt(conv_id, "check", rec)
        if verified:
            update_edit_verify_state(conv_id, step_idx, verified_success=True)
    elif kind == "edit":
        hook_state.record_receipt(conv_id, "edit", rec)
        if rec.get("relevant"):
            update_edit_verify_state(conv_id, step_idx, edited_path=str(rec.get("path") or ""), code_relevant=True)
    else:
        hook_state.record_receipt(conv_id, kind, rec)
    return rec


def handle_post_tool(raw_stdin: str) -> Dict[str, str]:
    """Process PostToolUse stdin JSON and return `{}` (never clobbering tool output)."""
    if not raw_stdin.strip(): return {}
    payload = json.loads(raw_stdin)
    if isinstance(payload, dict):
        tc = payload.get("toolCall")
        tname = str(tc.get("name") or "") if isinstance(tc, dict) else ""
        if tname not in _TRACKED_POST_TOOLS:
            conv_id = str(payload.get("conversationId") or "default")
            if conv_id:
                step_raw = payload.get("stepIdx")
                __import__("hook_state").bump_tool_watermark(conv_id, int(step_raw) if isinstance(step_raw, int) else 0)
            return {}
        sg = __import__("surface_guards")
        inp = sg.payload_to_tool_input(payload)
        sg.process_post_tool(inp)
        if inp.tool_name in _NESTED_AGENTS_TOOLS and not inp.error:
            raw_path = inp.args.get("Path") or inp.args.get("AbsolutePath") or inp.args.get("TargetFile") or inp.args.get("path") or ""
            target = sg.resolve_tool_path(raw_path, inp.cwd)
            if target:
                nam, ws_raw = __import__("nested_agents_md"), payload.get("workspacePaths")
                ws_list = [str(w) for w in ws_raw if isinstance(w, str) and w.strip()] if isinstance(ws_raw, list) else []
                nam.enqueue_nested_agents(inp.conv_id, target, nam.extract_workspace_roots(ws_list, inp.cwd))
        if inp.tool_name in ("swarm", "post_message", "run_workflow") and not inp.error:
            __import__("dag_swarm_observer").observe_tool_event(inp)
    return {}


def main() -> None:
    import time  # noqa: PLC0415

    t0 = time.monotonic()
    __import__("hook_state").configure_stdio()
    try:
        sys.stdout.write(json.dumps(handle_post_tool(sys.stdin.read()), ensure_ascii=False))
        elapsed = (time.monotonic() - t0) * 1000.0
        if elapsed >= 2000.0: __import__("plugin_error_log").log_slow("hook_post_tool", elapsed, 2000.0)
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        __import__("plugin_error_log").log_event("hook_post_tool", "hook_exception", str(exc), exc=exc, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        sys.stderr.write(f"omo-native hook_post_tool warning: {exc}\n")
        sys.stdout.write("{}")


if __name__ == "__main__":
    main()
