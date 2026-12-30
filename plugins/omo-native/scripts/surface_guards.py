#!/usr/bin/env python3
"""Pure-core PreToolUse and PostToolUse lifecycle guardrails for Antigravity 2.0."""
from __future__ import annotations

import json, os, re, tempfile  # noqa: E401
from typing import Dict, Final, List, NamedTuple, Optional, Tuple, Union

import hook_state

GuardDecision = Dict[str, str]
_SHELL_EXPORTS: Final[frozenset[str]] = frozenset({"check_destructive_command", "has_git_commit_co_authored_by", "is_raw_gh_cli_command"})


def __getattr__(name: str) -> object:  # noqa: OBJECT_OK
    if name in _SHELL_EXPORTS: return getattr(__import__("shell_safety"), name)
    raise AttributeError(name)

READ_ONLY_SUBAGENTS: Final[frozenset[str]] = frozenset({"explore", "librarian", "research", "facts", "kibitzer", "multimodal-looker", "plan-consultant", "plan-reviewer"})
READ_ONLY_ROLES: Final[frozenset[str]] = frozenset({"reviewer", "architect", "researcher"})
READ_ONLY_HC_TEMPLATES: Final[frozenset[str]] = frozenset({"codex-reviewer", "claude-reviewer", "claude-architect"})
MUTATING_AGENT_MCP_TOOLS: Final[frozenset[str]] = frozenset({"run", "hc_launch", "hc_wait", "hc_send"})
ASYNC_LAUNCH_TOOLS: Final[frozenset[str]] = frozenset({"invoke_subagent", "mcp_omo-native_agents_hc_launch"})
LOOKUP_TOOLS: Final[frozenset[str]] = frozenset({"grep_search", "find_by_name", "list_dir", "mcp_omo-bundle_ast-grep_search", "mcp_omo-native_lsp_symbols", "mcp_omo-native_lsp_find_references", "mcp_omo-native_lsp_goto_definition", "mcp_omo-native_lsp_prepare_rename", "mcp_omo-native_relay_relay_read_file", "mcp_omo-native_relay_relay_grep"})
MCP_LOOKUP_CALLS: Final[frozenset[Tuple[str, str]]] = frozenset({("omo-bundle_ast-grep", "search"), ("omo-native_lsp", "symbols"), ("omo-native_lsp", "find_references"), ("omo-native_lsp", "goto_definition"), ("omo-native_lsp", "prepare_rename"), ("omo-native_relay", "relay_read_file"), ("omo-native_relay", "relay_grep")})
AGENT_LSP_WRITER_TOOLS: Final[frozenset[str]] = frozenset({"apply_edit", "safe_apply_edit", "safe_edit", "rename_symbol", "commit_session", "refactor", "replace_symbol_body", "insert_after_symbol", "insert_before_symbol", "safe_delete_symbol"})
MCP_MUTATING_DIRECT: Final[frozenset[str]] = frozenset({"mcp_omo-bundle_ast-grep_rewrite", "mcp_omo-bundle_ast-grep_scan", "mcp_omo-native_lsp_rename", "mcp_omo-native_lsp_format", "mcp_omo-native_relay_relay_write_file", "mcp_omo-native_relay_relay_edit_file"}) | frozenset(f"mcp_omo-native_lsp_{t}" for t in AGENT_LSP_WRITER_TOOLS)
MCP_MUTATING_CALLS: Final[frozenset[Tuple[str, str]]] = frozenset({("omo-bundle_ast-grep", "rewrite"), ("omo-bundle_ast-grep", "scan"), ("omo-native_lsp", "rename"), ("omo-native_lsp", "format"), ("omo-native_relay", "relay_write_file"), ("omo-native_relay", "relay_edit_file")}) | frozenset(("omo-native_lsp", t) for t in AGENT_LSP_WRITER_TOOLS)
NATIVE_EDIT_TOOLS: Final[frozenset[str]] = frozenset({"write_file", "write_to_file", "edit_file", "replace_file_content", "multi_replace_file_content"})
CODE_IRRELEVANT_EXTS: Final[Tuple[str, ...]] = (".md", ".txt", ".log", ".jsonl", ".csv")
_TOP_META_KEYS: Final[Tuple[str, ...]] = (
    "isError", "is_error", "errored", "status", "ok", "success", "passed", "applied",
    "done", "completed", "ended", "stillRunning",
    "dry_run", "dryRun", "refused", "patch_only", "patchOnly", "exitCode", "exit_code", "returncode", "returnCode",
    "background", "pending", "bgTaskId", "taskId", "changes", "edits_applied", "editsApplied", "files_modified", "filesModified", "modified", "stdout",
)


class HookToolInput(NamedTuple):
    conv_id: str; tool_name: str; args: Dict[str, str]; cwd: str; transcript_path: str; artifact_dir: str; error: str; step_idx: int


ToolArgsMap = Dict[str, Union[str, int, float, bool]]
PayloadMap = Dict[str, Union[str, int, bool, List[str], ToolArgsMap]]


def parse_hook_tool_input(conv_id: str, tool_name: str, raw_args: ToolArgsMap, meta: Tuple[str, str, str, str, int]) -> HookToolInput:
    """Normalize tool payload into an immutable `HookToolInput`."""
    cwd, transcript_path, artifact_dir, error, step_idx = meta
    args: Dict[str, str] = {str(k): str(v) for k, v in raw_args.items() if v is not None}
    return HookToolInput(conv_id, tool_name, args, cwd, transcript_path, artifact_dir, error, step_idx)


def payload_to_tool_input(payload: PayloadMap) -> HookToolInput:
    """Convert raw hook stdin JSON dict to `HookToolInput` resolving workspace CWD."""
    tc = payload.get("toolCall")
    tool_name = str(tc.get("name") or "") if isinstance(tc, dict) else ""
    raw_args = tc.get("args") if isinstance(tc, dict) and isinstance(tc.get("args"), dict) else {}
    flat_args: ToolArgsMap = dict(raw_args)
    for lk, dk in (("steps", "steps_json"), ("questions", "questions_json"), ("tasks", "tasks_json"), ("channels", "channels_json"), ("Edits", "edits_json"), ("ReplacementChunks", "replacement_chunks_json")):
        if isinstance(raw_args.get(lk), list): flat_args[dk] = json.dumps(raw_args[lk], ensure_ascii=False)
    if isinstance(raw_args.get("paths"), list) and raw_args["paths"]:
        flat_args["paths_list"] = "\n".join(str(p) for p in raw_args["paths"] if str(p).strip())
    if tool_name == "call_mcp_tool" and isinstance(raw_args.get("Arguments"), dict):
        nested = raw_args.get("Arguments")
        for key in ("category", "role", "template", "command", "filePath", "path", "file_path", "file", "uri", "workdir", "apply", "write", "dry_run", "dryRun", "machine", "name", "skill", "skill_name", "project", "kb_project"):
            if (val := nested.get(key)) is not None: flat_args[f"mcp_{key}"] = str(val)
        if isinstance(nested.get("paths"), list) and nested["paths"]:
            flat_args["mcp_paths_list"] = "\n".join(str(p) for p in nested["paths"] if str(p).strip())
    extra_res: List[Union[str, int, float, bool, list, dict]] = []
    for rk in ("toolResult", "result", "toolResponse", "toolOutput", "output", "response"):
        if (rval := payload.get(rk)) is not None:
            if "_hook_result" not in flat_args: flat_args["_hook_result"] = json.dumps(rval, ensure_ascii=False) if isinstance(rval, (dict, list)) else str(rval)
            else: extra_res.append(rval)
    if extra_res: flat_args["_hook_extra_results"] = json.dumps(extra_res, ensure_ascii=False)
    top_meta = {k: payload[k] for k in _TOP_META_KEYS if k in payload and payload[k] is not None}
    if top_meta: flat_args["_hook_top_meta"] = json.dumps(top_meta, ensure_ascii=False)
    ws = payload.get("workspacePaths")
    first_ws = str(ws[0]) if isinstance(ws, list) and ws else ""
    cwd = str(payload.get("cwd") or first_ws or os.getcwd())
    step_raw = payload.get("stepIdx")
    meta = (cwd, str(payload.get("transcriptPath") or ""), str(payload.get("artifactDirectoryPath") or ""), str(payload.get("error") or ""), int(step_raw) if isinstance(step_raw, int) else 0)
    return parse_hook_tool_input(str(payload.get("conversationId") or "default"), tool_name, flat_args, meta)


def resolve_tool_path(raw_path: str, cwd: str) -> str:
    """Strip matching outer quotes, expand `~`, and resolve relative paths against `cwd`."""
    cleaned = raw_path.strip()
    while len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"): cleaned = cleaned[1:-1].strip()
    if not cleaned: return ""
    expanded = os.path.expanduser(cleaned)
    return os.path.normpath(expanded) if os.path.isabs(expanded) else os.path.normpath(os.path.join(cwd or os.getcwd(), expanded))


def _is_exempt_write_path(target: str, artifact_dir: str) -> bool:
    norm = os.path.normcase(os.path.realpath(target))
    tmp_root = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    sep = re.escape(os.sep)
    if norm.startswith((tmp_root + os.sep, "/tmp/")) or re.search(rf"{sep}(?:\.omo|brain){sep}", norm): return True
    art = os.path.normcase(os.path.realpath(artifact_dir)) if artifact_dir else ""
    return bool(art and (norm == art or norm.startswith(art + os.sep)))


def _arg_path(inp: HookToolInput) -> str:
    return resolve_tool_path(inp.args.get("Path") or inp.args.get("AbsolutePath") or inp.args.get("TargetFile") or inp.args.get("path") or "", inp.cwd)


def extract_tool_target(inp: HookToolInput) -> str:
    """Extract canonical file path, command line, or tool argument key for doom-loop fingerprinting."""
    path = _arg_path(inp)
    if path: return path
    for k in ("CommandLine", "command", "mcp_command", "mcp_filePath", "mcp_path", "filePath", "ToolName", "TypeName"):
        if (val := (inp.args.get(k) or "").strip()): return val
    return inp.tool_name


def _is_code_relevant_path(target: str, artifact_dir: str) -> bool:
    return not _is_exempt_write_path(target, artifact_dir) and not target.lower().endswith(CODE_IRRELEVANT_EXTS)


def check_write_existing_file(inp: HookToolInput) -> Optional[GuardDecision]:
    """Deny `write_file` overwriting an existing non-empty workspace file without prior `read_file`."""
    if (inp.args.get("Append") or "").strip().lower() == "true": return None
    target = _arg_path(inp)
    if not target or not os.path.isfile(target) or os.path.getsize(target) == 0 or _is_exempt_write_path(target, inp.artifact_dir) or hook_state.has_read_flag(inp.conv_id, target):
        return None
    if __import__("transcript_scan").transcript_has_prior_read(inp.transcript_path, target, inp.cwd, resolve_tool_path):
        hook_state.mark_read_flag(inp.conv_id, target); return None
    return {"decision": "deny", "reason": f"WriteExistingFileGuard: '{os.path.basename(target)}' already exists and has not been read in this session. Call `read_file` first or use `edit_file`."}


def check_git_commit_attribution(cmd: str, cwd: Optional[str] = None) -> Optional[GuardDecision]:
    """Block `Co-Authored-By:` trailers on actual `git commit` segments unless enabled in `omo.jsonc`."""
    if not __import__("shell_safety").has_git_commit_co_authored_by(cmd) or __import__("omo_config").get_include_co_authored_by(cwd=cwd): return None
    return {"decision": "deny", "reason": "GitMasterAttributionGuard blocked `Co-Authored-By:` trailer in `git commit` (`include_co_authored_by: false`)."}


def check_shell_command_policy(cmd: str, cwd: Optional[str] = None) -> Optional[GuardDecision]:
    """Enforce DestructiveCommandGuard, ToSGuard, and GitMasterAttributionGuard on a shell command."""
    ss = __import__("shell_safety")
    verdict = ss.check_destructive_command(cmd, cwd=cwd or "")
    if verdict or not ss.has_git_commit_co_authored_by(cmd): return verdict
    return None if __import__("omo_config").is_hook_disabled("git-master-attribution", cwd=cwd) else check_git_commit_attribution(cmd, cwd=cwd)


def _is_mutating_agent_tool(inp: HookToolInput) -> bool:
    tool = inp.tool_name
    if tool in ("invoke_subagent", "run_workflow"):
        return (inp.args.get("TypeName") or inp.args.get("category") or "").strip().lower() not in READ_ONLY_SUBAGENTS
    if tool in ("mcp_omo-native_agents_run", "mcp_omo-native_agents_hc_launch", "mcp_omo-native_agents_hc_wait", "mcp_omo-native_agents_hc_send"): prefix = ""
    elif tool == "call_mcp_tool" and (inp.args.get("ServerName") or "").strip() == "omo-native_agents" and (inp.args.get("ToolName") or "").strip() in MUTATING_AGENT_MCP_TOOLS: prefix = "mcp_"
    else: return False
    role, cat, tmpl = ((inp.args.get(f"{prefix}{k}") or "").strip().lower() for k in ("role", "category", "template"))
    return role not in READ_ONLY_ROLES and cat not in READ_ONLY_SUBAGENTS and tmpl not in READ_ONLY_HC_TEMPLATES


def _maybe_queue_gh_reminder(conv_id: str, cmd: str, cwd: Optional[str] = None) -> None:
    if not __import__("shell_safety").is_raw_gh_cli_command(cmd): return
    oc = __import__("omo_config")
    if oc.is_hook_disabled("github-cli-reminder", cwd=cwd) or not oc.is_github_cli_reminder_enabled(cwd=cwd) or (hook_state.read_turn_state(conv_id, "gh_reminded") or {}).get("reminded"): return
    hook_state.write_turn_state(conv_id, "gh_reminded", {"reminded": True})
    hook_state.queue_advisory(conv_id, "github_cli", "[omo-native github-cli-reminder] Prefer OmO's short typed CLI `agy-omo gh <subcommand>` (or `agy-omo gh eval`) over raw `gh` CLI for PR/Issue/CI work.")


def _extract_mcp_mutating_edit_target(inp: HookToolInput) -> Optional[str]:
    tool = inp.tool_name
    if tool in MCP_MUTATING_DIRECT:
        srv = "omo-native_lsp" if tool.startswith("mcp_omo-native_lsp_") else ""
        tname = tool[len("mcp_omo-native_lsp_") :] if srv else tool
        kind, prefix = (f"{srv}:{tname}" if srv else tool), ""
    elif tool == "call_mcp_tool":
        srv, tname = (inp.args.get("ServerName") or "").strip(), (inp.args.get("ToolName") or "").strip()
        if (srv, tname) not in MCP_MUTATING_CALLS: return None
        kind, prefix = f"{srv}:{tname}", "mcp_"
    else: return None
    if srv == "omo-native_lsp" and not __import__("hook_post_tool").is_lsp_disk_mutation(tname, inp.args, prefix, inp.error, inp.transcript_path, inp.step_idx): return None
    if ("rewrite" in kind or "scan" in kind) and (inp.args.get(f"{prefix}apply") or "").strip().lower() != "true": return None
    if "relay_" in kind:
        node = __import__("platform").node().lower()
        if (inp.args.get(f"{prefix}machine") or "local").strip().lower() not in ("", "local", "localhost", "here", node, node.split(".", 1)[0]): return None
    base_dir = inp.args.get(f"{prefix}workdir") or inp.cwd
    paths_raw = [p for p in (inp.args.get(f"{prefix}paths_list") or "").splitlines() if p.strip()]
    if paths_raw:
        resolved = [resolve_tool_path(p[7:] if p.startswith("file://") else p, base_dir) for p in paths_raw]
        return next((c for c in resolved if c and _is_code_relevant_path(c, inp.artifact_dir)), resolved[0] or f"mcp:{kind}")
    raw_p = inp.args.get(f"{prefix}filePath") or inp.args.get(f"{prefix}path") or inp.args.get(f"{prefix}file_path") or inp.args.get(f"{prefix}file") or inp.args.get(f"{prefix}uri") or ""
    raw_p = raw_p[7:] if raw_p.startswith("file://") else raw_p
    return resolve_tool_path(raw_p, base_dir) if raw_p else f"mcp:{kind}"


def _run_comment_checker(conv_id: str, target: str, tool: str, edit_pairs: List[Tuple[str, str]]) -> Optional[str]:
    is_edit = bool(edit_pairs and tool not in ("write_file", "write_to_file"))
    old_t = (edit_pairs[0][0] if len(edit_pairs) == 1 else "\n".join(p[0] for p in edit_pairs)) if is_edit else None
    new_t = (edit_pairs[0][1] if len(edit_pairs) == 1 else "\n".join(p[1] for p in edit_pairs)) if is_edit else None
    cc = __import__("omo_comment_checker")
    try: return cc.check_ai_slop_comments_once(conv_id, target, old_text=old_t, new_text=new_t, edit_pairs=edit_pairs or None)
    except TypeError: return cc.check_ai_slop_comments_once(conv_id, target, old_text=old_t, new_text=new_t)


def record_post_tool_receipt(
    inp: HookToolInput, kind: str, detail: hook_state.ReceiptRecord, confirmed_terminal: bool = False
) -> hook_state.ReceiptRecord:
    """Record a PostToolUse receipt with `verified_success` and `edit_verify_state` tracking."""
    return __import__("hook_post_tool").record_post_tool_receipt(inp.conv_id, inp.tool_name, kind, detail, inp.step_idx, confirmed_terminal=confirmed_terminal)


def track_workflow_start(inp: HookToolInput) -> None:
    """Record active `run_workflow` metadata for statusline tree visualization and live orchestration mirror."""
    if __import__("dag_orchestration").surface_orchestration_path(inp.conv_id): __import__("orchestration_focus").mirror_workflow_start(inp.conv_id, inp.args)
    else: __import__("omo_workspace_scan").track_workflow_start_from_args(hook_state.SURFACE_BASE, inp.conv_id, {**inp.args, "Description": __import__("orchestration_focus").safe_workflow_desc(inp.args)})


def process_post_tool(inp: HookToolInput) -> None:
    """Process `PostToolUse` guardrails and receipt recording (strictly `{}` output)."""
    if inp.conv_id: hook_state.bump_tool_watermark(inp.conv_id, inp.step_idx)
    tool, hpt, dlg = inp.tool_name, __import__("hook_post_tool"), __import__("doom_loop_guard")
    norm_err = hpt.normalize_tool_error(tool, inp.args, inp.error)
    mcp_t = (inp.args.get("ToolName") or "").strip() if tool == "call_mcp_tool" else ""
    if tool == "ask_question" and not norm_err:
        qtxt = (inp.args.get("questions_json") or inp.args.get("questions") or "").lower()
        if "init-deep" in qtxt or "agents.md" in qtxt: __import__("init_deep_advisor").mark_proposed(inp.cwd, confirmed=True)
        return
    if tool == "run_workflow" and not __import__("dag_orchestration").surface_orchestration_path(inp.conv_id):
        ofoc = __import__("orchestration_focus")
        if (wf_err := ofoc.detect_workflow_failure(inp.args, norm_err)) or not ofoc.is_background_workflow_launch(inp.args):
            __import__("omo_workspace_scan").update_workflow_state(hook_state.SURFACE_BASE, inp.conv_id, "", status=("failed" if wf_err else "completed"))
    if tool in ("read_file", "view_file"):
        target = _arg_path(inp) if not norm_err else ""
        if target:
            dlg.clear_edit_recovery(inp.conv_id, target)
            hook_state.mark_read_flag(inp.conv_id, target)
            mem_root = __import__("omo_paths").omo_memory_home()
            if os.path.normcase(os.path.realpath(target)).startswith(os.path.normcase(os.path.realpath(mem_root)) + os.sep):
                __import__("omo_memory_bridge").track_memfs_file_read(inp.cwd, target)
            record_post_tool_receipt(inp, "check", {"command": tool, "categories": ["lookup"], "errored": False, "stepIdx": inp.step_idx})
            if target.lower().endswith("skill.md") and "git" in target.lower():
                audit = __import__("omo_config_audit")
                if gm_dir := (audit.format_git_master_directives(cwd=inp.cwd) if audit.is_git_skill_path(target) else ""):
                    hook_state.queue_advisory(inp.conv_id, "git_master_attr", gm_dir)
        return
    if (tool in LOOKUP_TOOLS or (tool == "call_mcp_tool" and ((inp.args.get("ServerName") or "").strip(), mcp_t) in MCP_LOOKUP_CALLS)):
        if not norm_err: record_post_tool_receipt(inp, "check", {"command": tool, "categories": ["lookup"], "errored": False, "stepIdx": inp.step_idx})
        return
    if tool == "update_steps":
        if not norm_err:
            __import__("omo_resume_render").persist_active_todos(inp.conv_id, inp.args.get("steps_json") or "", inp.args.get("steps") or "", inp.cwd, inp.step_idx if inp.step_idx > 0 else -1, inp.transcript_path)
            if not __import__("omo_config").is_hook_disabled("todo-fanout-reminder", cwd=inp.cwd):
                if (hook_state.read_turn_state(inp.conv_id, "ultrawork_armed") or {}).get("armed") and not (hook_state.read_turn_state(inp.conv_id, "todo_fanout_sent") or {}).get("sent"):
                    hook_state.write_turn_state(inp.conv_id, "todo_fanout_sent", {"sent": True})
                    hook_state.queue_advisory(inp.conv_id, "todo_fanout", "[omo-native todo-fanout-reminder] Ultrawork mode is active: (1) SIZE each step, (2) COMPUTE fan-out for disjoint parallel slices, (3) TELL the user your delegation decision, (4) KEEP `update_steps` fresh.")
                elif "done" in (inp.args.get("steps") or "").lower():
                    hook_state.queue_advisory(inp.conv_id, "todo_fanout", "[omo-native todo-fanout-reminder] Verify observed tool output on every completed step before final report.")
        dlg.record_tool_outcome(inp.conv_id, tool, "update_steps", norm_err, inp.cwd, inp.step_idx)
        return
    if tool == "mcp_omo-native_lsp_diagnostics" or (tool == "call_mcp_tool" and (inp.args.get("ServerName") or "").strip() == "omo-native_lsp" and mcp_t == "diagnostics"):
        errored = bool(norm_err) or bool(__import__("transcript_scan").inspect_step_state(inp.transcript_path, inp.step_idx)[0])
        record_post_tool_receipt(inp, "check", {"command": "lsp_diagnostics", "categories": ["lsp", "typecheck"], "errored": errored, "stepIdx": inp.step_idx})
        return
    if tool in ("run_command", "shell_exec"):
        cc, cmd = __import__("claim_cmd_classify"), inp.args.get("CommandLine") or inp.args.get("command") or ""
        kinds = cc.classify_command(cmd)
        errored, bg_task_id, confirmed = hpt.evaluate_command_outcome(inp.args, norm_err, inp.transcript_path, inp.step_idx) if (kinds or norm_err or inp.args.get("_hook_result") or inp.args.get("_hook_extra_results") or inp.args.get("_hook_top_meta")) else (False, None, False)
        if kinds:
            rec: hook_state.ReceiptRecord = {"command": cmd[:180], "categories": kinds, "errored": errored, "stepIdx": inp.step_idx, **({"bgTaskId": bg_task_id} if bg_task_id else ({"pending": True} if (not confirmed and not errored and hpt.is_shell_outcome_pending(inp.args, inp.transcript_path, inp.step_idx)) else ({"unconfirmed": True} if (not confirmed and not errored) else {})))}
            record_post_tool_receipt(inp, "check", rec, confirmed_terminal=confirmed)
        elif not errored and cc.is_lookup_command(cmd):
            record_post_tool_receipt(inp, "check", {"command": cmd[:120], "categories": ["lookup"], "errored": False, "stepIdx": inp.step_idx})
        if errored:
            dlg.record_tool_outcome(inp.conv_id, tool, cmd, norm_err or inp.args.get("_hook_result", "")[:160] or "command failed", inp.cwd, inp.step_idx)
        elif not bg_task_id and not any(tok in (inp.args.get("_hook_result", "") + inp.args.get("_hook_top_meta", "")).lower() for tok in ('"running"', '"pending"', '"queued"', '"in_progress"', '"background": true')):
            dlg.record_tool_outcome(inp.conv_id, tool, cmd, "", inp.cwd, inp.step_idx)
        _maybe_queue_gh_reminder(inp.conv_id, cmd, cwd=inp.cwd)
        return
    if _is_mutating_agent_tool(inp):
        dlg.record_tool_outcome(inp.conv_id, tool, extract_tool_target(inp), norm_err, inp.cwd, inp.step_idx, mcp_tool=mcp_t)
        if norm_err or __import__("omo_config").is_hook_disabled("subagent-guard", cwd=inp.cwd): return
        verb = "launched; once it completes," if (tool in ASYNC_LAUNCH_TOOLS or mcp_t == "hc_launch") else "finished;"
        hook_state.queue_advisory(inp.conv_id, "subagent_verify", f"[omo-native subagent-guard] Subagent {verb} inspect modified files and run relevant checks on disk before claiming completion.")
        return
    if (mcp_target := _extract_mcp_mutating_edit_target(inp)) is not None:
        if not norm_err:
            if not mcp_target.startswith("mcp:"): dlg.clear_edit_recovery(inp.conv_id, mcp_target)
            dlg.record_edit_progress(inp.conv_id, inp.step_idx)
            dlg.record_tool_outcome(inp.conv_id, tool, mcp_target, "", inp.cwd, inp.step_idx, mcp_tool=mcp_t)
            record_post_tool_receipt(inp, "edit", {"path": mcp_target, "relevant": mcp_target.startswith("mcp:") or _is_code_relevant_path(mcp_target, inp.artifact_dir), "stepIdx": inp.step_idx})
        else: dlg.record_tool_outcome(inp.conv_id, tool, mcp_target, norm_err, inp.cwd, inp.step_idx, mcp_tool=mcp_t)
        return
    if tool not in NATIVE_EDIT_TOOLS:
        dlg.record_tool_outcome(inp.conv_id, tool, extract_tool_target(inp), norm_err, inp.cwd, inp.step_idx, mcp_tool=mcp_t)
        return
    target = _arg_path(inp)
    if not target: return
    if norm_err:
        dlg.queue_edit_recovery(inp.conv_id, target, norm_err, inp.cwd); dlg.record_tool_outcome(inp.conv_id, tool, target, norm_err, inp.cwd, inp.step_idx); return
    oc, pes = __import__("omo_config"), __import__("post_edit_syntax")
    dlg.clear_edit_recovery(inp.conv_id, target); dlg.record_edit_progress(inp.conv_id, inp.step_idx); dlg.record_tool_outcome(inp.conv_id, tool, target, "", inp.cwd, inp.step_idx)
    hook_state.mark_read_flag(inp.conv_id, target)
    relevant = _is_code_relevant_path(target, inp.artifact_dir)
    record_post_tool_receipt(inp, "edit", {"path": target, "relevant": relevant, "stepIdx": inp.step_idx})
    edit_pairs = pes.extract_edit_pairs(tool, inp.args)
    pes.check_post_edit_syntax(inp.conv_id, target, tool, inp.cwd, edit_pairs=edit_pairs)
    if relevant and not oc.is_hook_disabled("comment-checker", cwd=inp.cwd):
        if slop := _run_comment_checker(inp.conv_id, target, tool, edit_pairs):
            hook_state.queue_advisory(inp.conv_id, f"slop_{hook_state.path_hash16(target)}", slop)
    if re.search(r"[/\\]\.omo[/\\]plans[/\\][^/\\]+\.md$", target) and not oc.is_hook_disabled("plan-validator", cwd=inp.cwd):
        __import__("omo_config_audit").validate_plan_markdown(inp.conv_id, target)
