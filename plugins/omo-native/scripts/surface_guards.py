#!/usr/bin/env python3
"""Pure-core PreToolUse and PostToolUse lifecycle guardrails for Antigravity 2.0."""
from __future__ import annotations

import json
import os
import re
import tempfile
from typing import Dict, Final, List, NamedTuple, Optional, Tuple, Union

import hook_state

GuardDecision = Dict[str, str]
_SHELL_EXPORTS: Final[frozenset[str]] = frozenset({"check_destructive_command", "has_git_commit_co_authored_by", "is_raw_gh_cli_command"})


def __getattr__(name: str) -> object:  # noqa: OBJECT_OK
    if name in _SHELL_EXPORTS:
        return getattr(__import__("shell_safety"), name)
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
CODE_IRRELEVANT_EXTS: Final[Tuple[str, ...]] = (".md", ".txt", ".log", ".jsonl", ".csv")
_TOP_META_KEYS: Final[Tuple[str, ...]] = (
    "isError", "is_error", "errored", "status", "ok", "success", "passed", "applied",
    "dry_run", "dryRun", "refused", "patch_only", "patchOnly",
    "exitCode", "exit_code", "returncode", "returnCode",
    "background", "pending", "bgTaskId", "taskId",
    "changes", "edits_applied", "editsApplied", "files_modified", "filesModified", "modified", "stdout",
)


class HookToolInput(NamedTuple):
    conv_id: str
    tool_name: str
    args: Dict[str, str]
    cwd: str
    transcript_path: str
    artifact_dir: str
    error: str
    step_idx: int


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
    for lk, dk in (("steps", "steps_json"), ("questions", "questions_json"), ("tasks", "tasks_json"), ("channels", "channels_json")):
        if isinstance(raw_args.get(lk), list):
            flat_args[dk] = json.dumps(raw_args[lk], ensure_ascii=False)
    if isinstance(raw_args.get("paths"), list) and raw_args["paths"]:
        flat_args["paths_list"] = "\n".join(str(p) for p in raw_args["paths"] if str(p).strip())
    if tool_name == "call_mcp_tool" and isinstance(raw_args.get("Arguments"), dict):
        nested = raw_args.get("Arguments")
        for key in ("category", "role", "template", "command", "filePath", "path", "file_path", "file", "uri", "workdir", "apply", "write", "dry_run", "dryRun", "machine"):
            val = nested.get(key)
            if val is not None:
                flat_args[f"mcp_{key}"] = str(val)
        if isinstance(nested.get("paths"), list) and nested["paths"]:
            flat_args["mcp_paths_list"] = "\n".join(str(p) for p in nested["paths"] if str(p).strip())
    for rk in ("toolResult", "result", "toolResponse", "toolOutput", "output", "response"):
        if (rval := payload.get(rk)) is not None:
            flat_args["_hook_result"] = json.dumps(rval, ensure_ascii=False) if isinstance(rval, (dict, list)) else str(rval)
            break
    top_meta = {k: payload[k] for k in _TOP_META_KEYS if k in payload and payload[k] is not None}
    if top_meta:
        flat_args["_hook_top_meta"] = json.dumps(top_meta, ensure_ascii=False)
    ws = payload.get("workspacePaths")
    first_ws = str(ws[0]) if isinstance(ws, list) and ws else ""
    cwd = str(payload.get("cwd") or first_ws or os.getcwd())
    step_raw = payload.get("stepIdx")
    meta = (cwd, str(payload.get("transcriptPath") or ""), str(payload.get("artifactDirectoryPath") or ""), str(payload.get("error") or ""), int(step_raw) if isinstance(step_raw, int) else 0)
    return parse_hook_tool_input(str(payload.get("conversationId") or "default"), tool_name, flat_args, meta)


def resolve_tool_path(raw_path: str, cwd: str) -> str:
    """Strip matching outer quotes, expand `~`, and resolve relative paths against `cwd`."""
    cleaned = raw_path.strip()
    while len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    if not cleaned: return ""
    expanded = os.path.expanduser(cleaned)
    return os.path.normpath(expanded) if os.path.isabs(expanded) else os.path.normpath(os.path.join(cwd or os.getcwd(), expanded))


def _is_exempt_write_path(target: str, artifact_dir: str) -> bool:
    norm = os.path.normcase(os.path.realpath(target))
    tmp_root = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    sep = re.escape(os.sep)
    if norm.startswith((tmp_root + os.sep, "/tmp/")) or re.search(rf"{sep}(?:\.omo|brain){sep}", norm):
        return True
    art = os.path.normcase(os.path.realpath(artifact_dir)) if artifact_dir else ""
    return bool(art and (norm == art or norm.startswith(art + os.sep)))


def _arg_path(inp: HookToolInput) -> str:
    return resolve_tool_path(inp.args.get("Path") or inp.args.get("AbsolutePath") or inp.args.get("TargetFile") or inp.args.get("path") or "", inp.cwd)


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
    verdict = ss.check_destructive_command(cmd)
    if verdict or not ss.has_git_commit_co_authored_by(cmd): return verdict
    return None if __import__("omo_config").is_hook_disabled("git-master-attribution", cwd=cwd) else check_git_commit_attribution(cmd, cwd=cwd)


def _is_mutating_agent_tool(inp: HookToolInput) -> bool:
    tool = inp.tool_name
    if tool in ("invoke_subagent", "run_workflow"):
        return (inp.args.get("TypeName") or inp.args.get("category") or "").strip().lower() not in READ_ONLY_SUBAGENTS
    if tool in ("mcp_omo-native_agents_run", "mcp_omo-native_agents_hc_launch", "mcp_omo-native_agents_hc_wait", "mcp_omo-native_agents_hc_send"):
        prefix = ""
    elif tool == "call_mcp_tool" and (inp.args.get("ServerName") or "").strip() == "omo-native_agents" and (inp.args.get("ToolName") or "").strip() in MUTATING_AGENT_MCP_TOOLS:
        prefix = "mcp_"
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
    else:
        return None
    if srv == "omo-native_lsp" and not __import__("hook_post_tool").is_lsp_disk_mutation(tname, inp.args, prefix, inp.error, inp.transcript_path, inp.step_idx):
        return None
    if ("rewrite" in kind or "scan" in kind) and (inp.args.get(f"{prefix}apply") or "").strip().lower() != "true":
        return None
    if "relay_" in kind:
        node = __import__("platform").node().lower()
        if (inp.args.get(f"{prefix}machine") or "local").strip().lower() not in ("", "local", "localhost", "here", node, node.split(".", 1)[0]):
            return None
    base_dir = inp.args.get(f"{prefix}workdir") or inp.cwd
    paths_raw = [p for p in (inp.args.get(f"{prefix}paths_list") or "").splitlines() if p.strip()]
    if paths_raw:
        resolved = [resolve_tool_path(p[7:] if p.startswith("file://") else p, base_dir) for p in paths_raw]
        return next((c for c in resolved if c and _is_code_relevant_path(c, inp.artifact_dir)), resolved[0] or f"mcp:{kind}")
    raw_p = inp.args.get(f"{prefix}filePath") or inp.args.get(f"{prefix}path") or inp.args.get(f"{prefix}file_path") or inp.args.get(f"{prefix}file") or inp.args.get(f"{prefix}uri") or ""
    raw_p = raw_p[7:] if raw_p.startswith("file://") else raw_p
    return resolve_tool_path(raw_p, base_dir) if raw_p else f"mcp:{kind}"


def record_post_tool_receipt(
    inp: HookToolInput, kind: str, detail: hook_state.ReceiptRecord, confirmed_terminal: bool = False
) -> hook_state.ReceiptRecord:
    """Record a PostToolUse receipt with `verified_success` and `edit_verify_state` tracking."""
    return __import__("hook_post_tool").record_post_tool_receipt(inp.conv_id, inp.tool_name, kind, detail, inp.step_idx, confirmed_terminal=confirmed_terminal)


def track_workflow_start(inp: HookToolInput) -> None:
    """Record active `run_workflow` metadata for statusline tree visualization."""
    __import__("omo_workspace_scan").track_workflow_start_from_args(hook_state.SURFACE_BASE, inp.conv_id, inp.args)


def process_post_tool(inp: HookToolInput) -> None:
    """Process `PostToolUse` guardrails and receipt recording (strictly `{}` output)."""
    if inp.conv_id:
        hook_state.bump_tool_watermark(inp.conv_id, inp.step_idx)
    tool = inp.tool_name
    if tool == "ask_question" and not inp.error:
        qtxt = (inp.args.get("questions_json") or inp.args.get("questions") or "").lower()
        if "init-deep" in qtxt or "agents.md" in qtxt:
            __import__("init_deep_advisor").mark_proposed(inp.cwd, confirmed=True)
        return
    if tool == "run_workflow":
        __import__("omo_workspace_scan").update_workflow_state(hook_state.SURFACE_BASE, inp.conv_id, "", status="completed")
    if tool in ("read_file", "view_file"):
        target = _arg_path(inp) if not inp.error else ""
        if target:
            hook_state.mark_read_flag(inp.conv_id, target)
            mem_root = __import__("omo_paths").omo_memory_home()
            if os.path.normcase(os.path.realpath(target)).startswith(os.path.normcase(os.path.realpath(mem_root)) + os.sep):
                __import__("omo_memory_bridge").track_memfs_file_read(inp.cwd, target)
            record_post_tool_receipt(inp, "check", {"command": tool, "categories": ["lookup"], "errored": False, "stepIdx": inp.step_idx})
            if target.lower().endswith("skill.md") and "git" in target.lower():
                audit = __import__("omo_config_audit")
                gm_dir = audit.format_git_master_directives(cwd=inp.cwd) if audit.is_git_skill_path(target) else ""
                if gm_dir:
                    hook_state.queue_advisory(inp.conv_id, "git_master_attr", gm_dir)
        return
    if (tool in LOOKUP_TOOLS or (tool == "call_mcp_tool" and ((inp.args.get("ServerName") or "").strip(), (inp.args.get("ToolName") or "").strip()) in MCP_LOOKUP_CALLS)) and not inp.error:
        record_post_tool_receipt(inp, "check", {"command": tool, "categories": ["lookup"], "errored": False, "stepIdx": inp.step_idx})
        return
    if tool == "update_steps" and not inp.error:
        __import__("omo_resume_render").persist_active_todos(inp.conv_id, inp.args.get("steps_json") or "", inp.args.get("steps") or "", inp.cwd, inp.step_idx if inp.step_idx > 0 else -1, inp.transcript_path)
        if not __import__("omo_config").is_hook_disabled("todo-fanout-reminder", cwd=inp.cwd):
            armed = (hook_state.read_turn_state(inp.conv_id, "ultrawork_armed") or {}).get("armed")
            sent = (hook_state.read_turn_state(inp.conv_id, "todo_fanout_sent") or {}).get("sent")
            if armed and not sent:
                hook_state.write_turn_state(inp.conv_id, "todo_fanout_sent", {"sent": True})
                hook_state.queue_advisory(inp.conv_id, "todo_fanout", "[omo-native todo-fanout-reminder] Ultrawork mode is active: (1) SIZE each step, (2) COMPUTE fan-out for disjoint parallel slices, (3) TELL the user your delegation decision, (4) KEEP `update_steps` fresh.")
            elif "done" in (inp.args.get("steps") or "").lower():
                hook_state.queue_advisory(inp.conv_id, "todo_fanout", "[omo-native todo-fanout-reminder] Verify observed tool output on every completed step before final report.")
        return
    if tool == "mcp_omo-native_lsp_diagnostics" or (tool == "call_mcp_tool" and (inp.args.get("ServerName") or "").strip() == "omo-native_lsp" and (inp.args.get("ToolName") or "").strip() == "diagnostics"):
        record_post_tool_receipt(inp, "check", {"command": "lsp_diagnostics", "categories": ["lsp", "typecheck"], "errored": bool(inp.error) or bool(__import__("transcript_scan").inspect_step_state(inp.transcript_path, inp.step_idx)[0]), "stepIdx": inp.step_idx})
        return
    if tool in ("run_command", "shell_exec"):
        cc = __import__("claim_cmd_classify")
        cmd = inp.args.get("CommandLine") or inp.args.get("command") or ""
        kinds = cc.classify_command(cmd)
        if kinds:
            errored, bg_task_id, confirmed = __import__("hook_post_tool").evaluate_command_outcome(inp.args, inp.error, inp.transcript_path, inp.step_idx)
            rec: hook_state.ReceiptRecord = {"command": cmd[:180], "categories": kinds, "errored": errored, "stepIdx": inp.step_idx}
            if bg_task_id: rec["bgTaskId"] = bg_task_id
            record_post_tool_receipt(inp, "check", rec, confirmed_terminal=confirmed)
        elif not inp.error and cc.is_lookup_command(cmd):
            record_post_tool_receipt(inp, "check", {"command": cmd[:120], "categories": ["lookup"], "errored": False, "stepIdx": inp.step_idx})
        _maybe_queue_gh_reminder(inp.conv_id, cmd, cwd=inp.cwd)
        return
    if _is_mutating_agent_tool(inp):
        if inp.error or __import__("omo_config").is_hook_disabled("subagent-guard", cwd=inp.cwd): return
        is_async = tool in ASYNC_LAUNCH_TOOLS or (tool == "call_mcp_tool" and (inp.args.get("ToolName") or "").strip() == "hc_launch")
        verb = "launched; once it completes," if is_async else "finished;"
        hook_state.queue_advisory(inp.conv_id, "subagent_verify", f"[omo-native subagent-guard] Subagent {verb} inspect modified files and run relevant checks on disk before claiming completion.")
        return
    mcp_target = _extract_mcp_mutating_edit_target(inp)
    if mcp_target is not None:
        if not inp.error:
            rel = mcp_target.startswith("mcp:") or _is_code_relevant_path(mcp_target, inp.artifact_dir)
            record_post_tool_receipt(inp, "edit", {"path": mcp_target, "relevant": rel, "stepIdx": inp.step_idx})
        return
    if tool not in ("write_file", "write_to_file", "edit_file", "replace_file_content", "multi_replace_file_content"):
        return
    target = _arg_path(inp)
    if not target: return
    oc, tag = __import__("omo_config"), f"editerr_{hook_state.path_hash16(target)}"
    if inp.error:
        if not oc.is_hook_disabled("edit-error-recovery", cwd=inp.cwd):
            hook_state.queue_advisory(inp.conv_id, tag, f"[omo-native edit-recovery] `{os.path.basename(target)}` failed ({inp.error[:140]}). Call `read_file` to re-verify exact content before retrying.")
        return
    hook_state.clear_advisories_for_tag(inp.conv_id, tag)
    hook_state.mark_read_flag(inp.conv_id, target)
    relevant = _is_code_relevant_path(target, inp.artifact_dir)
    record_post_tool_receipt(inp, "edit", {"path": target, "relevant": relevant, "stepIdx": inp.step_idx})
    if relevant and not oc.is_hook_disabled("comment-checker", cwd=inp.cwd):
        slop = __import__("omo_memory_bridge").check_ai_slop_comments_once(inp.conv_id, target, old_text=inp.args.get("Target") or inp.args.get("TargetContent"), new_text=inp.args.get("Replacement") or inp.args.get("ReplacementContent"))
        if slop:
            hook_state.queue_advisory(inp.conv_id, f"slop_{hook_state.path_hash16(target)}", slop)
    if re.search(r"[/\\]\.omo[/\\]plans[/\\][^/\\]+\.md$", target) and not oc.is_hook_disabled("plan-validator", cwd=inp.cwd):
        __import__("omo_config_audit").validate_plan_markdown(inp.conv_id, target)
