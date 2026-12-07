#!/usr/bin/env python3
"""Pure-core PreToolUse and PostToolUse lifecycle guardrails for Antigravity 2.0."""
from __future__ import annotations

import os
import re
import tempfile
from typing import Dict, Final, List, NamedTuple, Optional, Tuple, Union

import claim_receipt
import hook_state
import omo_config
import omo_memory_bridge as mem_bridge
from shell_safety import GuardDecision, check_destructive_command  # noqa: F401

READ_ONLY_SUBAGENTS: Final[frozenset[str]] = frozenset({
    "explore",
    "librarian",
    "research",
    "facts",
    "kibitzer",
    "multimodal-looker",
    "plan-consultant",
    "plan-reviewer",
})
READ_ONLY_ROLES: Final[frozenset[str]] = frozenset({"reviewer", "architect", "researcher"})
READ_ONLY_HC_TEMPLATES: Final[frozenset[str]] = frozenset({"codex-reviewer", "claude-reviewer", "claude-architect"})
MUTATING_AGENT_MCP_TOOLS: Final[frozenset[str]] = frozenset({"run", "hc_launch", "hc_wait", "hc_send"})
TRANSCRIPT_TAIL_BYTES: Final[int] = 262144
CODE_IRRELEVANT_EXTS: Final[Tuple[str, ...]] = (".md", ".txt", ".log", ".jsonl", ".csv")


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


def parse_hook_tool_input(
    conv_id: str,
    tool_name: str,
    raw_args: ToolArgsMap,
    meta: Tuple[str, str, str, str, int],
) -> HookToolInput:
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
    if tool_name == "call_mcp_tool" and isinstance(raw_args.get("Arguments"), dict):
        nested = raw_args.get("Arguments")
        for key in ("category", "role", "template"):
            val = nested.get(key)
            if val is not None:
                flat_args[f"mcp_{key}"] = str(val)
    ws = payload.get("workspacePaths")
    first_ws = str(ws[0]) if isinstance(ws, list) and ws else ""
    cwd = str(payload.get("cwd") or first_ws or os.getcwd())
    transcript = str(payload.get("transcriptPath") or "")
    artifact_dir = str(payload.get("artifactDirectoryPath") or "")
    error = str(payload.get("error") or "")
    step_raw = payload.get("stepIdx")
    step_idx = int(step_raw) if isinstance(step_raw, int) else 0
    return parse_hook_tool_input(
        str(payload.get("conversationId") or "default"),
        tool_name,
        flat_args,
        (cwd, transcript, artifact_dir, error, step_idx),
    )


def resolve_tool_path(raw_path: str, cwd: str) -> str:
    """Strip matching outer quotes, expand `~`, and resolve relative paths against `cwd`."""
    cleaned = raw_path.strip()
    while len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    if not cleaned:
        return ""
    expanded = os.path.expanduser(cleaned)
    if os.path.isabs(expanded):
        return os.path.normpath(expanded)
    base = cwd or os.getcwd()
    return os.path.normpath(os.path.join(base, expanded))


def _is_exempt_write_path(target: str, artifact_dir: str) -> bool:
    norm = os.path.normcase(os.path.realpath(target))
    tmp_root = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    if norm.startswith(tmp_root + os.sep) or norm.startswith("/tmp/"):
        return True
    sep = re.escape(os.sep)
    if re.search(rf"{sep}\.omo{sep}", norm) or re.search(rf"{sep}brain{sep}", norm):
        return True
    if artifact_dir:
        art = os.path.normcase(os.path.realpath(artifact_dir))
        if norm.startswith(art + os.sep) or norm == art:
            return True
    return False


def _transcript_has_prior_read(transcript_path: str, target: str, cwd: str) -> bool:
    if not transcript_path or not os.path.isfile(transcript_path):
        return False
    norm_target = os.path.normcase(os.path.realpath(target))
    try:
        with open(transcript_path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - TRANSCRIPT_TAIL_BYTES))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError:
        return False

    pattern = re.compile(
        r'"name"\s*:\s*"(?:read_file|view_file)"[^}]{0,400}?"(?:Path|TargetFile|path)"\s*:\s*"((?:[^"\\]|\\.)+)"'
    )
    for m in pattern.finditer(tail):
        raw = m.group(1).replace('\\"', '"').replace("\\\\", "\\")
        resolved = resolve_tool_path(raw, cwd)
        if resolved and os.path.normcase(os.path.realpath(resolved)) == norm_target:
            return True
    return False


def check_write_existing_file(inp: HookToolInput) -> Optional[GuardDecision]:
    """Deny `write_file` overwriting an existing non-empty workspace file without prior `read_file`."""
    raw_path = inp.args.get("Path") or inp.args.get("TargetFile") or inp.args.get("path") or ""
    target = resolve_tool_path(raw_path, inp.cwd)
    if not target or not os.path.isfile(target) or os.path.getsize(target) == 0:
        return None
    if _is_exempt_write_path(target, inp.artifact_dir):
        return None
    if hook_state.has_read_flag(inp.conv_id, target):
        return None
    if _transcript_has_prior_read(inp.transcript_path, target, inp.cwd):
        hook_state.mark_read_flag(inp.conv_id, target)
        return None
    return {
        "decision": "deny",
        "reason": f"WriteExistingFileGuard: '{os.path.basename(target)}' already exists and has not been read in this session. Call `read_file` first or use `edit_file`.",
    }


def _validate_plan_markdown(conv_id: str, target: str) -> None:
    tag = f"planfmt_{hook_state.path_hash16(target)}"
    try:
        with open(target, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return
    issues: List[str] = []
    if not re.search(r"^#\s+.+", text, re.MULTILINE):
        issues.append("missing top-level `# Title` heading")
    if "- [ ]" not in text and "- [x]" not in text:
        issues.append("missing `- [ ]` task checkboxes")
    if not re.search(r"(?:Verification|Acceptance|Success\s+[Cc]riteria|검증)", text, re.IGNORECASE):
        issues.append("missing verification/success criteria section")
    if issues:
        hook_state.queue_advisory(
            conv_id,
            tag,
            f"[omo-native plan-validator] `{os.path.basename(target)}`: {'; '.join(issues)}.",
        )
    else:
        hook_state.clear_advisories_for_tag(conv_id, tag)


def check_git_commit_attribution(cmd: str) -> Optional[GuardDecision]:
    """Block `Co-Authored-By:` trailers on `git commit` unless enabled in `omo.jsonc`."""
    if not cmd or "co-authored-by:" not in cmd.lower():
        return None
    if not re.search(r"\bgit(?:\.exe)?\b[^\n;|&]*\bcommit\b", cmd, re.IGNORECASE):
        return None
    if omo_config.get_include_co_authored_by():
        return None
    return {
        "decision": "deny",
        "reason": "GitMasterAttributionGuard blocked `Co-Authored-By:` trailer in `git commit` (`include_co_authored_by: false`).",
    }


def _is_mutating_agent_tool(inp: HookToolInput) -> bool:
    tool = inp.tool_name
    if tool in ("invoke_subagent", "run_workflow"):
        agent_name = (inp.args.get("TypeName") or inp.args.get("category") or "").strip().lower()
        return agent_name not in READ_ONLY_SUBAGENTS
    prefix = ""
    if tool in (
        "mcp_omo-native_agents_run",
        "mcp_omo-native_agents_hc_launch",
        "mcp_omo-native_agents_hc_wait",
        "mcp_omo-native_agents_hc_send",
    ):
        prefix = ""
    elif tool == "call_mcp_tool":
        if (inp.args.get("ServerName") or "").strip() != "omo-native_agents":
            return False
        if (inp.args.get("ToolName") or "").strip() not in MUTATING_AGENT_MCP_TOOLS:
            return False
        prefix = "mcp_"
    else:
        return False
    role = (inp.args.get(f"{prefix}role") or "").strip().lower()
    cat = (inp.args.get(f"{prefix}category") or "").strip().lower()
    tmpl = (inp.args.get(f"{prefix}template") or "").strip().lower()
    return role not in READ_ONLY_ROLES and cat not in READ_ONLY_SUBAGENTS and tmpl not in READ_ONLY_HC_TEMPLATES


def process_post_tool(inp: HookToolInput) -> None:
    """Process `PostToolUse` guardrails and receipt recording (strictly `{}` output)."""
    tool = inp.tool_name
    if tool == "update_steps":
        if not inp.error and "done" in (inp.args.get("steps") or "").lower():
            hook_state.queue_advisory(
                inp.conv_id,
                "todo_fanout",
                "[omo-native todo-fanout-reminder] Verify observed tool output on every completed step before final report.",
            )
        return
    if tool == "run_command":
        cmd = inp.args.get("CommandLine") or inp.args.get("command") or ""
        kinds = claim_receipt.classify_command(cmd)
        if kinds:
            hook_state.record_receipt(
                inp.conv_id,
                "check",
                {"command": cmd[:180], "categories": kinds, "errored": bool(inp.error), "stepIdx": inp.step_idx},
            )
        return

    if _is_mutating_agent_tool(inp):
        if inp.error:
            return
        hook_state.queue_advisory(
            inp.conv_id,
            "subagent_verify",
            "[omo-native subagent-guard] Subagent finished; inspect modified files and run relevant checks on disk before claiming completion.",
        )
        return

    if tool not in ("write_file", "write_to_file", "edit_file", "replace_file_content", "multi_replace_file_content"):
        return

    raw_path = inp.args.get("Path") or inp.args.get("TargetFile") or inp.args.get("path") or ""
    target = resolve_tool_path(raw_path, inp.cwd)
    if not target:
        return
    tag = f"editerr_{hook_state.path_hash16(target)}"
    if inp.error:
        hook_state.queue_advisory(
            inp.conv_id,
            tag,
            f"[omo-native edit-recovery] `{os.path.basename(target)}` failed ({inp.error[:140]}). Call `read_file` to re-verify exact content before retrying.",
        )
        return

    hook_state.clear_advisories_for_tag(inp.conv_id, tag)
    hook_state.mark_read_flag(inp.conv_id, target)
    relevant = not _is_exempt_write_path(target, inp.artifact_dir) and not target.lower().endswith(CODE_IRRELEVANT_EXTS)
    hook_state.record_receipt(inp.conv_id, "edit", {"path": target, "relevant": relevant, "stepIdx": inp.step_idx})
    if relevant:
        slop = mem_bridge.check_ai_slop_comments([target])
        if slop:
            hook_state.queue_advisory(inp.conv_id, f"slop_{hook_state.path_hash16(target)}", slop)
    if re.search(r"[/\\]\.omo[/\\]plans[/\\][^/\\]+\.md$", target):
        _validate_plan_markdown(inp.conv_id, target)
