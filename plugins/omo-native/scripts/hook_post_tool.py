#!/usr/bin/env python3
"""Antigravity PostToolUse hook entrypoint: records receipts & queues advisories."""
from __future__ import annotations

import json, os, re, sys  # noqa: E401
from typing import Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path: sys.path.insert(0, SCRIPT_DIR)

VERIFY_CATEGORIES: Final[frozenset[str]] = frozenset({"test", "lint", "build", "typecheck"})
AGENT_LSP_WRITERS: Final[frozenset[str]] = frozenset({"apply_edit", "safe_apply_edit", "safe_edit", "rename_symbol", "commit_session", "refactor", "replace_symbol_body", "insert_after_symbol", "insert_before_symbol", "safe_delete_symbol"})
_NON_MUTATING_STATUSES: Final[frozenset[str]] = frozenset({"no_op", "noop", "no_changes", "unchanged", "error", "failed", "failure", "refused", "rejected", "cancelled", "canceled", "skipped", "preview", "dry_run", "patch_only", "timeout", "timed_out", "pending", "running", "in_progress", "queued", "aborted"})
_PENDING_STATUSES: Final[frozenset[str]] = frozenset({"pending", "running", "background", "in_progress", "queued"})
_FAIL_STATUSES: Final[frozenset[str]] = frozenset({"error", "failed", "failure", "cancelled", "canceled", "timed_out", "timeout", "aborted"})
_OK_STATUSES: Final[frozenset[str]] = frozenset({"completed", "success", "passed", "ok"})
_ENVELOPE_KEYS: Final[Tuple[str, ...]] = ("result", "toolResult", "toolResponse", "toolOutput", "response", "data", "structuredContent")
_EXIT_CODE_KEYS: Final[Tuple[str, ...]] = ("exitCode", "exit_code", "returncode", "returnCode")
_ERR_MSG_KEYS: Final[Tuple[str, ...]] = ("error", "reason", "message", "detail", "stderr")
_NON_MUTATING_TEXT_RE: Final[re.Pattern[str]] = re.compile(
    r'"applied"\s*:\s*false|"ok"\s*:\s*false|"success"\s*:\s*false|"passed"\s*:\s*false|"dry_?run"\s*:\s*true|"patch_?only"\s*:\s*true|"is_?error"\s*:\s*true'
    r'|\b(?:refused|no[\s_-]+changes|patch[\s_-]+only|no edits applied|not applied)\b',
    re.IGNORECASE,
)
_APPLIED_TRUE_RE: Final[re.Pattern[str]] = re.compile(r'"applied"\s*:\s*true', re.IGNORECASE)
_EXIT_CODE_RE: Final[re.Pattern[str]] = re.compile(r"Command exited with code (\d+)", re.IGNORECASE)
_INT_STR_RE: Final[re.Pattern[str]] = re.compile(r"^-?\d+$")
_INCOMPLETE_RE: Final[re.Pattern[str]] = re.compile(r"Tool is running as a background task|still running in the background|Command timed out", re.IGNORECASE)
_BG_ID_RE: Final[re.Pattern[str]] = re.compile(r"Tool is running as a background task with task id:\s*([^\s\r\n]+)", re.IGNORECASE)
NATIVE_EDIT_TOOLS: Final[frozenset[str]] = frozenset({"write_file", "write_to_file", "edit_file", "replace_file_content", "multi_replace_file_content"})
_NESTED_AGENTS_TOOLS: Final[frozenset[str]] = frozenset({"read_file", "view_file"}) | NATIVE_EDIT_TOOLS
_UNTRACKED_ERR_KEYS: Final[Tuple[str, ...]] = ("toolResult", "result", "toolResponse", "toolOutput", "output", "response", "isError", "is_error", "errored", "ok", "success", "status")
_TRACKED_POST_TOOLS: Final[frozenset[str]] = frozenset({
    "ask_question", "run_workflow", "read_file", "view_file", "update_steps", "run_command", "shell_exec", "invoke_subagent", "swarm", "post_message", "call_mcp_tool", "grep_search", "find_by_name", "list_dir",
    "mcp_omo-native_lsp_diagnostics", "mcp_omo-bundle_ast-grep_search", "mcp_omo-native_lsp_symbols", "mcp_omo-native_lsp_find_references", "mcp_omo-native_lsp_goto_definition", "mcp_omo-native_lsp_prepare_rename",
    "mcp_omo-native_relay_relay_read_file", "mcp_omo-native_relay_relay_grep", "mcp_omo-bundle_ast-grep_rewrite", "mcp_omo-bundle_ast-grep_scan", "mcp_omo-native_lsp_rename", "mcp_omo-native_lsp_format",
    "mcp_omo-native_relay_relay_write_file", "mcp_omo-native_relay_relay_edit_file", "mcp_omo-native_agents_run", "mcp_omo-native_agents_hc_launch", "mcp_omo-native_agents_hc_wait", "mcp_omo-native_agents_hc_send",
}) | NATIVE_EDIT_TOOLS | frozenset(f"mcp_omo-native_lsp_{name}" for name in AGENT_LSP_WRITERS)

ReceiptDict = Dict[str, Union[str, int, float, bool, List[str]]]


def _truthy(val: Optional[str]) -> bool: return bool(val and val.strip().lower() in ("true", "1", "yes"))


def _is_truthy_error(val: object) -> bool:  # noqa: OBJECT_OK
    if val is None or val is False: return False
    if isinstance(val, str): return bool(val.strip())
    if isinstance(val, (int, float)) and not isinstance(val, bool): return val != 0
    return (len(val) > 0) if isinstance(val, (list, dict)) else True


def _parse_exit_code(val: object) -> Optional[int]:  # noqa: OBJECT_OK
    return val if isinstance(val, int) and not isinstance(val, bool) else (int(val.strip()) if isinstance(val, str) and _INT_STR_RE.match(val.strip()) else None)


def _is_zero_val(val: object, allow_dict: bool = False) -> bool:  # noqa: OBJECT_OK
    return (isinstance(val, int) and not isinstance(val, bool) and val == 0) or (isinstance(val, (list, dict) if allow_dict else list) and len(val) == 0)


def _object_rejects_mutation(obj: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    return (any(obj.get(k) is True for k in ("isError", "is_error", "errored", "dry_run", "dryRun", "refused", "patch_only", "patchOnly")) or any(obj.get(k) is False for k in ("applied", "ok", "success", "passed", "modified")) or _is_truthy_error(obj.get("error")) or str(obj.get("status") or "").strip().lower() in _NON_MUTATING_STATUSES or any(k in obj and _is_zero_val(obj[k], allow_dict=True) for k in ("changes", "edits_applied", "editsApplied")) or any(k in obj and _is_zero_val(obj[k]) for k in ("files_modified", "filesModified", "modified")))


def _unpack_result_value(val: object, dicts: List[Dict[str, object]], out_texts: List[str], raw_texts: List[str], depth: int = 0, depth_hit: Optional[List[bool]] = None) -> None:  # noqa: OBJECT_OK
    if val is None: return
    if val is False: dicts.append({"ok": False}); return
    if depth > 16:
        if depth_hit is not None: depth_hit.append(True)
        return
    if isinstance(val, str):
        if not (text := val.strip()): return
        raw_texts.append(text)
        if text[0] in "{[":
            try: sub = json.loads(text)
            except ValueError: sub = None
            if isinstance(sub, (dict, list)): _unpack_result_value(sub, dicts, out_texts, raw_texts, depth + 1, depth_hit); return
        elif text.lower() == "false": dicts.append({"ok": False}); return
        out_texts.append(text); return
    if isinstance(val, list):
        for item in val: _unpack_result_value(item, dicts, out_texts, raw_texts, depth, depth_hit)
        return
    if not isinstance(val, dict): return
    dicts.append(val); raw_texts.append(json.dumps(val, ensure_ascii=False))
    for ek in _ENVELOPE_KEYS:
        if val.get(ek) is not None: _unpack_result_value(val[ek], dicts, out_texts, raw_texts, depth + 1, depth_hit)
    if str(val.get("type") or "").upper() != "TOOL_CALL":
        for ok_key in ("stdout", "output", "content", "text"):
            if isinstance(ov := val.get(ok_key), (str, dict, list)): _unpack_result_value(ov, dicts, out_texts, raw_texts, depth + 1, depth_hit)


def _extract_err_text(dicts: List[Dict[str, object]], out_texts: List[str], fallback: str) -> str:  # noqa: OBJECT_OK
    for obj in dicts:
        for k in _ERR_MSG_KEYS:
            val = obj.get(k)
            if isinstance(val, str) and val.strip(): return val.strip()
            if isinstance(val, dict) and isinstance(sub := (val.get("message") or val.get("detail") or val.get("error")), str) and sub.strip(): return sub.strip()
    return next((t.strip() for t in out_texts if t.strip()), fallback)


def _collect_envelopes(val: object, out: List[Dict[str, object]], depth: int = 0) -> None:  # noqa: OBJECT_OK
    if depth > 4 or val is None: return
    if isinstance(val, str):
        if (s := val.strip()).startswith(("{", "[")):
            try: _collect_envelopes(json.loads(s), out, depth + 1)
            except ValueError: return
    elif isinstance(val, list):
        for it in val: _collect_envelopes(it, out, depth + 1)
    elif isinstance(val, dict):
        out.append(val)
        for ek in _ENVELOPE_KEYS + ("output", "content"):
            if val.get(ek) is not None: _collect_envelopes(val[ek], out, depth + 1)
        if isinstance(val.get("text"), str) and val["text"].lstrip().startswith(("{", "[")): _collect_envelopes(val["text"], out, depth + 1)


def normalize_tool_error(tool_name: str, args: Dict[str, str], raw_error: str) -> str:
    """Return normalized non-empty error string from top-level error or nested toolResult envelopes."""
    if (raw_error or "").strip(): return raw_error.strip()
    if not (blobs := [b for b in (args.get("_hook_top_meta", ""), args.get("_hook_result", ""), args.get("_hook_extra_results", "")) if b.strip()]): return ""
    if tool_name in NATIVE_EDIT_TOOLS:
        dicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
        out_texts, raw_texts = [], []
        for blob in blobs: _unpack_result_value(blob, dicts, out_texts, raw_texts)
        if any(_object_rejects_mutation(d) for d in dicts): return _extract_err_text(dicts, out_texts, "edit rejected")
        if not any(d.get(k) is True for d in dicts for k in ("applied", "ok", "success", "passed")): return next((t for t in (*out_texts, (args.get("_hook_result") or "").strip()) if t and _NON_MUTATING_TEXT_RE.search(t)), "")
        return ""
    env_dicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    for blob in blobs:
        try: _collect_envelopes(json.loads(blob) if blob.lstrip().startswith(("{", "[")) else blob, env_dicts, 0)
        except ValueError: _collect_envelopes(blob, env_dicts, 0)
    is_shell = tool_name in ("run_command", "shell_exec", "run_workflow")
    if not any(any(d.get(k) is True for k in ("isError", "is_error", "errored")) or _is_truthy_error(d.get("error")) or any(d.get(k) is False for k in ("ok", "success", "passed", "applied")) or str(d.get("status") or "").strip().lower() in _FAIL_STATUSES or (is_shell and any((ec := _parse_exit_code(d[k])) is not None and ec != 0 for k in _EXIT_CODE_KEYS if k in d)) for d in env_dicts): return ""
    out_texts = [t for d in env_dicts for ok_k in ("output", "stdout", "content") for ov in (d.get(ok_k),) for t in ([ov.strip()] if isinstance(ov, str) and ov.strip() else [it["text"].strip() for it in ov if isinstance(it, dict) and isinstance(it.get("text"), str) and it["text"].strip()] if isinstance(ov, list) else [])]
    return _extract_err_text(env_dicts, out_texts, "tool error")


def is_lsp_disk_mutation(tool_short: str, args: Dict[str, str], prefix: str, error: str, transcript_path: str, step_idx: int) -> bool:
    """Return True only when an `omo-native_lsp` disk-writer actually applied changes to disk."""
    if error or _truthy(args.get(f"{prefix}dry_run")) or _truthy(args.get(f"{prefix}dryRun")): return False
    step_body = ""
    if transcript_path and step_idx > 0:
        t_err, t_bg, _, step_body = __import__("transcript_scan").inspect_step_verification(transcript_path, step_idx)
        if t_err or t_bg: return False
    dicts, out_texts, raw_texts, confirmed_applied = [], [], [], False
    for blob in (args.get("_hook_top_meta", ""), args.get("_hook_result", ""), step_body):
        if blob.strip(): _unpack_result_value(blob, dicts, out_texts, raw_texts)
    for obj in dicts:
        if _object_rejects_mutation(obj): return False
        if obj.get("applied") is True: confirmed_applied = True
    for txt in raw_texts:
        if _NON_MUTATING_TEXT_RE.search(txt): return False
        if _APPLIED_TRUE_RE.search(txt): confirmed_applied = True
    return (_truthy(args.get(f"{prefix}apply")) or _truthy(args.get(f"{prefix}write")) or confirmed_applied) if tool_short == "commit_session" else True


def evaluate_command_outcome(args: Dict[str, str], error: str, transcript_path: str, step_idx: int) -> Tuple[bool, Optional[str], bool]:
    """Return `(errored, bg_task_id, confirmed_terminal_success)` from payload + transcript."""
    t_err, t_bg, t_ok, step_body = __import__("transcript_scan").inspect_step_verification(transcript_path, step_idx)
    bg_id: Optional[str] = t_bg
    pending, hook_err, saw_zero_ec, explicit_pass, dict_ok = bool(t_bg), bool(error), False, False, False
    dicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    out_texts, raw_texts, step_out, depth_hit = [], [], [], []
    for blob in (args.get("_hook_top_meta", ""), args.get("_hook_result", ""), args.get("_hook_extra_results", "")):
        if blob.strip(): _unpack_result_value(blob, dicts, out_texts, raw_texts, 0, depth_hit)
    if step_body.strip(): _unpack_result_value(step_body, dicts, step_out, raw_texts, 0, depth_hit)
    out_texts.extend(step_out)
    if depth_hit or (args.get("_hook_result") or "").strip().lower() == "false": hook_err = True
    for obj in dicts:
        is_tc = str(obj.get("type") or "").upper() == "TOOL_CALL"
        if any(obj.get(k) is True for k in ("isError", "is_error", "errored", "refused", "dry_run", "dryRun", "patch_only", "patchOnly")) or _is_truthy_error(obj.get("error")) or (not is_tc and any(obj.get(k) is False for k in ("ok", "passed", "success"))): hook_err = True
        if obj.get("background") is True or obj.get("pending") is True or obj.get("stillRunning") is True or (not is_tc and any(obj.get(k) is False for k in ("done", "completed", "ended"))): pending = True
        if d_bg := str(obj.get("bgTaskId") or obj.get("taskId") or "").strip(): bg_id, pending = (bg_id or d_bg), True
        d_st = str(obj.get("status") or "").strip().lower()
        if d_st in _PENDING_STATUSES: pending = True
        elif d_st in (_FAIL_STATUSES | _NON_MUTATING_STATUSES | {"denied", "blocked", "forbidden", "unauthorized"}): hook_err = True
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
    t_pending_only = bool(t_err and "still running in background or timed out" in t_err)
    if t_pending_only: pending = True
    errored = hook_err or bool(t_err and not t_pending_only)
    return errored, bg_id, (not errored and not pending and not bg_id and (saw_zero_ec or explicit_pass or bool(t_ok) or (dict_ok and any(t.strip().lower() not in ("", "false", "null", "none") for t in out_texts))))


def is_shell_outcome_pending(args: Dict[str, str], transcript_path: str = "", step_idx: int = 0) -> bool:
    """Return True when shell payload or transcript explicitly reports a pending/stillRunning state."""
    dicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    out_texts, raw_texts = [], []
    step_body = __import__("transcript_scan").inspect_step_verification(transcript_path, step_idx)[3] if (transcript_path and step_idx > 0) else ""
    for b in (args.get("_hook_top_meta", ""), args.get("_hook_result", ""), args.get("_hook_extra_results", ""), step_body):
        if b and b.strip(): _unpack_result_value(b, dicts, out_texts, raw_texts)
    return bool(any(_INCOMPLETE_RE.search(t) for t in out_texts) or any(d.get("background") is True or d.get("pending") is True or d.get("stillRunning") is True or (str(d.get("type") or "").upper() != "TOOL_CALL" and any(d.get(k) is False for k in ("done", "completed", "ended"))) or str(d.get("status") or "").strip().lower() in _PENDING_STATUSES for d in dicts))


def update_edit_verify_state(conv_id: str, step_idx: int, edited_path: Optional[str] = None, code_relevant: bool = False, verified_success: bool = False) -> None:
    """Update per-conversation `edit_verify_state.json` atomically via `hook_state`."""
    if not conv_id or (not (code_relevant and edited_path) and not verified_success): return
    import hook_state  # noqa: PLC0415

    prev = hook_state.read_turn_state(conv_id, "edit_verify_state") or {}
    last_edit, code_edit, last_ver = int(prev.get("last_edit_step") or 0), int(prev.get("code_edit_step") or 0), int(prev.get("last_verified_step") or 0)
    paths: List[str] = [str(p) for p in prev.get("edited_paths")] if isinstance(prev.get("edited_paths"), list) else []
    if code_relevant and edited_path: last_edit, code_edit, paths = max(last_edit, step_idx), max(code_edit, step_idx), ([p for p in paths if p != edited_path] + [edited_path])[-20:]
    if verified_success: last_ver = max(last_ver, step_idx)
    hook_state.write_turn_state(conv_id, "edit_verify_state", {"last_edit_step": last_edit, "code_edit_step": code_edit, "last_verified_step": last_ver, "edited_paths": paths})


def record_post_tool_receipt(conv_id: str, tool_name: str, kind: str, detail: ReceiptDict, step_idx: int, confirmed_terminal: bool = False) -> ReceiptDict:
    """Record a PostToolUse receipt, computing `verified_success` and updating `edit_verify_state`."""
    import hook_state  # noqa: PLC0415

    rec: ReceiptDict = dict(detail)
    if kind == "check":
        cats = [str(c) for c in rec.get("categories")] if isinstance(rec.get("categories"), list) else []
        verified = bool(tool_name in ("run_command", "shell_exec") and any(c in VERIFY_CATEGORIES for c in cats) and confirmed_terminal and not rec.get("errored") and not rec.get("bgTaskId"))
        rec["verified_success"] = verified; hook_state.record_receipt(conv_id, "check", rec)
        if verified: update_edit_verify_state(conv_id, step_idx, verified_success=True)
    elif kind == "edit":
        hook_state.record_receipt(conv_id, "edit", rec)
        if rec.get("relevant"): update_edit_verify_state(conv_id, step_idx, edited_path=str(rec.get("path") or ""), code_relevant=True)
    else: hook_state.record_receipt(conv_id, kind, rec)
    return rec


_MCP_WRAP_KEYS: Final[frozenset[str]] = frozenset(_ENVELOPE_KEYS) | frozenset(_EXIT_CODE_KEYS) | frozenset({"isError", "is_error", "errored", "type", "content", "output", "stdout", "stderr", "text", "status", "error", "stillRunning", "pending", "background", "done", "completed", "ended", "ok", "success", "passed", "applied"})


def _mcp_confirmed_ok(args: Dict[str, str], norm_err: str) -> bool:
    if norm_err or (args.get("_hook_result") or "").strip().lower() in ("false", "null", "none"): return False
    res_dicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    meta_dicts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    res_texts, meta_texts, raw_texts, depth_hit = [], [], [], []
    for b in (args.get("_hook_result", ""), args.get("_hook_extra_results", "")):
        if b and b.strip(): _unpack_result_value(b, res_dicts, res_texts, raw_texts, 0, depth_hit)
    if (tm := args.get("_hook_top_meta", "")) and tm.strip(): _unpack_result_value(tm, meta_dicts, meta_texts, raw_texts, 0, depth_hit)
    all_dicts, all_texts = res_dicts + meta_dicts, res_texts + meta_texts
    if depth_hit or (not all_dicts and not all_texts) or any(_INCOMPLETE_RE.search(t) for t in all_texts) or any(any(d.get(k) is True for k in ("isError", "is_error", "errored", "pending", "background", "stillRunning", "refused", "dry_run", "dryRun", "patch_only", "patchOnly")) or any(d.get(k) is False for k in ("ok", "success", "passed", "done", "completed", "ended", "applied")) or _is_truthy_error(d.get("error")) or bool(str(d.get("bgTaskId") or d.get("taskId") or "").strip()) or str(d.get("status") or "").strip().lower() in (_NON_MUTATING_STATUSES | _PENDING_STATUSES | _FAIL_STATUSES | {"denied", "blocked", "forbidden", "unauthorized"}) or any((ec := _parse_exit_code(d[k])) is not None and ec != 0 for k in _EXIT_CODE_KEYS if k in d) for d in all_dicts): return False
    return bool(any(t.strip() and t.strip().lower() not in ("false", "null", "none") for t in res_texts) or any(d.get(k) is True for d in all_dicts for k in ("ok", "success", "passed", "done", "completed", "ended", "applied")) or any(str(d.get("status") or "").strip().lower() in _OK_STATUSES for d in all_dicts) or any((ec := _parse_exit_code(d[k])) is not None and ec == 0 for d in res_dicts for k in _EXIT_CODE_KEYS if k in d) or any(k not in _MCP_WRAP_KEYS and v not in (None, "", [], {}, False) for d in res_dicts for k, v in d.items()))


def handle_post_tool(raw_stdin: str) -> Dict[str, str]:
    """Process PostToolUse stdin JSON and return `{}` (never clobbering tool output)."""
    if not raw_stdin.strip(): return {}
    payload = json.loads(raw_stdin)
    if not isinstance(payload, dict): return {}
    tc, raw_cid = payload.get("toolCall"), str(payload.get("conversationId") or "").strip()
    tname = str(tc.get("name") or "") if isinstance(tc, dict) else ""
    if tname not in _TRACKED_POST_TOOLS:
        conv_id = raw_cid or "default"
        if conv_id:
            step_i, hs = (payload["stepIdx"] if isinstance(payload.get("stepIdx"), int) else 0), __import__("hook_state")
            hs.bump_tool_watermark(conv_id, step_i)
            has_ring = os.path.isfile(os.path.join(hs.conv_dir(conv_id), "tool_fail_ring.json"))
            if tname and (payload.get("error") or has_ring or tname.startswith("mcp_") or any(payload.get(k) is not None for k in _UNTRACKED_ERR_KEYS)):
                sg = __import__("surface_guards")
                inp = sg.payload_to_tool_input(payload)
                norm_err = normalize_tool_error(tname, inp.args, inp.error)
                if norm_err or has_ring: __import__("doom_loop_guard").record_tool_outcome(conv_id, tname, sg.extract_tool_target(inp), norm_err, inp.cwd, step_i)
                if raw_cid and tname.startswith("mcp_") and not tname.startswith(("mcp_omo-native_", "mcp_omo-bundle_")): __import__("capabilities_memory_surface").record_post_tool_mcp(raw_cid, inp.cwd, tname, inp.args, ok=_mcp_confirmed_ok(inp.args, norm_err))
        return {}
    sg = __import__("surface_guards")
    inp = sg.payload_to_tool_input(payload)
    norm_err = normalize_tool_error(inp.tool_name, inp.args, inp.error)
    sg.process_post_tool(inp)
    if inp.tool_name in _NESTED_AGENTS_TOOLS and not norm_err:
        if target := sg.resolve_tool_path(inp.args.get("Path") or inp.args.get("AbsolutePath") or inp.args.get("TargetFile") or inp.args.get("path") or "", inp.cwd):
            nam, ws_raw = __import__("nested_agents_md"), payload.get("workspacePaths")
            nam.enqueue_nested_agents(inp.conv_id, target, nam.extract_workspace_roots([str(w) for w in ws_raw if isinstance(w, str) and w.strip()] if isinstance(ws_raw, list) else [], inp.cwd))
    if inp.tool_name in ("swarm", "post_message") and not norm_err: __import__("dag_swarm_observer").observe_tool_event(inp)
    elif inp.tool_name == "run_workflow": __import__("dag_swarm_observer").observe_tool_event(inp, norm_err=norm_err)
    elif inp.tool_name == "call_mcp_tool" and raw_cid: __import__("capabilities_memory_surface").record_post_tool_mcp(raw_cid, inp.cwd, inp.tool_name, inp.args, ok=_mcp_confirmed_ok(inp.args, norm_err))
    if inp.tool_name == "invoke_subagent" and not norm_err and (persona := str(inp.args.get("TypeName") or "").strip().lower()) in ("dream", "reflection", "facts", "kibitzer"):
        envs: List[Dict[str, object]] = []  # noqa: OBJECT_OK
        _collect_envelopes(inp.args.get("_hook_result", ""), envs, 0)
        if child_cid := next((str(e[k]).strip() for e in envs for k in ("conversationId", "conversation_id") if isinstance(e.get(k), str) and str(e[k]).strip()), ""):
            aid = __import__("hook_pre_tool")._resolve_agent_id_for_cwd(inp.cwd)
            __import__("hook_state").write_turn_state(child_cid, "memory_persona", {"persona": persona, "cwd": os.path.realpath(inp.cwd), "agent_id": aid})
    return {}


def main() -> None:
    import time  # noqa: PLC0415

    t0 = time.monotonic(); __import__("hook_state").configure_stdio()
    try:
        sys.stdout.write(json.dumps(handle_post_tool(sys.stdin.read()), ensure_ascii=False))
        if (elapsed := (time.monotonic() - t0) * 1000.0) >= 2000.0: __import__("plugin_error_log").log_slow("hook_post_tool", elapsed, 2000.0)
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        __import__("plugin_error_log").log_event("hook_post_tool", "hook_exception", str(exc), exc=exc, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        sys.stderr.write(f"omo-native hook_post_tool warning: {exc}\n"); sys.stdout.write("{}")


if __name__ == "__main__":
    main()
