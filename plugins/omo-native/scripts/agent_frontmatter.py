#!/usr/bin/env python3
"""Antigravity 2.0 agent frontmatter renderer and strict tool-registry auditor."""
from __future__ import annotations

import json
import os
import sys
from typing import Dict, Final, List, NamedTuple, Optional, Sequence, Tuple, Union

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

VALID_AGY_MODELS: Final[frozenset[str]] = frozenset({"inherit", "pro", "flash", "flash_lite"})

VALID_AGY_TOOLS: Final[frozenset[str]] = frozenset({
    "read_file",
    "write_file",
    "edit_file",
    "run_command",
    "manage_task",
    "search_web",
    "send_message",
    "invoke_subagent",
    "define_subagent",
    "manage_subagents",
    "ask_question",
    "schedule",
    "generate_image",
    "finish",
    "run_workflow",
    "update_steps",
})

FORBIDDEN_MCP_BRIDGE_TOOLS: Final[frozenset[str]] = frozenset({
    "call_mcp_tool",
    "list_resources",
    "read_resource",
})

LEGACY_IDE_TOOLS: Final[frozenset[str]] = frozenset({
    "view_file",
    "write_to_file",
    "list_dir",
    "grep_search",
    "find_by_name",
    "replace_file_content",
    "multi_replace_file_content",
    "read_url_content",
    "command_status",
    "send_command_input",
    "read_terminal",
})

STRICT_READ_ONLY_NO_EDIT: Final[frozenset[str]] = frozenset({
    "explore",
    "librarian",
    "plan-consultant",
    "plan-reviewer",
    "dream",
    "reflection",
    "facts",
    "kibitzer",
    "multimodal-looker",
    "codex-reviewer",
    "claude-reviewer",
    "gate-reviewer",
    "qa-executor",
})

NO_SHELL_AGENTS: Final[frozenset[str]] = frozenset({"dream", "reflection", "facts", "kibitzer", "multimodal-looker"})

FrontmatterValue = Union[str, bool, List[str]]


class AgentFrontmatterError(Exception):
    """Raised when rendered or parsed agent frontmatter violates Antigravity contracts."""


class AgentRenderSpec(NamedTuple):
    name: str
    description: str
    model: str
    main_agent: bool
    subagent: bool
    tools: Tuple[str, ...]
    body: str


class FrontmatterAudit(TypedDict):
    name: str
    ok: bool
    errors: List[str]
    tools: List[str]
    model: str


def _parse_scalar(raw: str) -> Union[str, bool]:
    val = raw.strip()
    if val == "true":
        return True
    if val == "false":
        return False
    if val.startswith('"') and val.endswith('"') and len(val) >= 2:
        try:
            loaded = json.loads(val)
            if isinstance(loaded, str):
                return loaded
        except json.JSONDecodeError:
            return val[1:-1]
    return val.strip("'")


def _append_description_line(meta: Dict[str, FrontmatterValue], line: str) -> None:
    prev = meta.get("description")
    chunk = line.strip()
    if isinstance(prev, str):
        meta["description"] = f"{prev} {chunk}".strip() if prev not in (">-", "|") else chunk


def parse_agent_markdown(md_text: str) -> Tuple[Dict[str, FrontmatterValue], str]:
    """Parse Antigravity YAML frontmatter and markdown body from an agent `.md` file."""
    text = md_text.lstrip("\ufeff")
    if not text.startswith("---\n"):
        raise AgentFrontmatterError("Missing opening YAML frontmatter fence '---'")
    end = text.find("\n---\n", 4)
    if end == -1:
        raise AgentFrontmatterError("Missing closing YAML frontmatter fence '---'")

    fm_lines = text[4:end].splitlines()
    data: Dict[str, FrontmatterValue] = {}
    cur_list_key: Optional[str] = None
    in_folded_desc = False

    for line in fm_lines:
        if in_folded_desc and line.startswith("  "):
            _append_description_line(data, line)
            continue
        in_folded_desc = False
        if line.startswith("  - ") and cur_list_key:
            lst = data.get(cur_list_key)
            if isinstance(lst, list):
                lst.append(line[4:].strip().strip('"').strip("'"))
            continue
        cur_list_key = None
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            key = k.strip()
            val = v.strip()
            if val == "":
                data[key] = []
                cur_list_key = key
            elif val in (">-", "|") and key == "description":
                data[key] = ""
                in_folded_desc = True
            elif val.startswith("[") and val.endswith("]"):
                inner = [item.strip().strip('"').strip("'") for item in val[1:-1].split(",") if item.strip()]
                data[key] = inner
            else:
                data[key] = _parse_scalar(val)
    return data, text[end + 5 :]


def render_agent_markdown(spec: AgentRenderSpec) -> str:
    """Render deterministic Antigravity `.md` agent file after validating model & tools."""
    if spec.model not in VALID_AGY_MODELS:
        raise AgentFrontmatterError(f"Invalid agy model tier '{spec.model}' for agent '{spec.name}'")
    for tool_name in spec.tools:
        if tool_name in FORBIDDEN_MCP_BRIDGE_TOOLS or tool_name in LEGACY_IDE_TOOLS:
            raise AgentFrontmatterError(f"Forbidden tool '{tool_name}' in agent '{spec.name}'")
        if tool_name not in VALID_AGY_TOOLS:
            raise AgentFrontmatterError(f"Unknown agy tool '{tool_name}' in agent '{spec.name}'")

    tools_yaml = "\n".join(f"  - {t}" for t in spec.tools)
    clean_desc = " ".join(spec.description.splitlines()).strip()
    frontmatter = (
        "---\n"
        f"name: {spec.name}\n"
        f"description: {json.dumps(clean_desc, ensure_ascii=False)}\n"
        f"model: {spec.model}\n"
        f"mainAgent: {'true' if spec.main_agent else 'false'}\n"
        f"subagent: {'true' if spec.subagent else 'false'}\n"
        "commandExecutionPolicy: auto\n"
        "tools:\n"
        f"{tools_yaml}\n"
        "inheritMcp: true\n"
        "inheritCustomizations: true\n"
        "---\n\n"
    )
    return frontmatter + spec.body.rstrip() + "\n"


def _audit_tools_list(name: str, fm: Dict[str, FrontmatterValue], errors: List[str]) -> List[str]:
    tools = fm.get("tools")
    if not isinstance(tools, list) or not tools:
        errors.append(f"{name}: missing or empty tools list")
        return []
    out: List[str] = []
    for t in tools:
        tool_name = str(t)
        out.append(tool_name)
        if tool_name in FORBIDDEN_MCP_BRIDGE_TOOLS:
            errors.append(f"{name}: forbidden synthetic MCP bridge tool '{tool_name}' (use inheritMcp: true)")
        elif tool_name in LEGACY_IDE_TOOLS:
            errors.append(f"{name}: legacy IDE tool '{tool_name}' is invalid in agy CLI registry")
        elif tool_name not in VALID_AGY_TOOLS:
            errors.append(f"{name}: unknown tool '{tool_name}' not in VALID_AGY_TOOLS")
    if name in STRICT_READ_ONLY_NO_EDIT:
        for edit_tool in ("write_file", "edit_file"):
            if edit_tool in out:
                errors.append(f"{name}: read-only agent must not declare '{edit_tool}'")
    if name in NO_SHELL_AGENTS and "run_command" in out:
        errors.append(f"{name}: strict no-shell agent must not declare 'run_command'")
    return out


def audit_agent_markdown(name: str, md_text: str) -> FrontmatterAudit:
    """Validate an agent `.md` payload against Antigravity 2.0 runtime contracts."""
    errors: List[str] = []
    try:
        fm, body = parse_agent_markdown(md_text)
    except AgentFrontmatterError as exc:
        return {"name": name, "ok": False, "errors": [f"{name}: {exc}"], "tools": [], "model": ""}

    if fm.get("name") != name:
        errors.append(f"{name}: frontmatter name '{fm.get('name')}' does not match '{name}'")
    desc = fm.get("description")
    if not isinstance(desc, str) or len(desc.strip()) < 8:
        errors.append(f"{name}: missing or too short description")
    model = str(fm.get("model") or "")
    if model not in VALID_AGY_MODELS:
        errors.append(f"{name}: invalid model '{model}'")
    if fm.get("inheritMcp") is not True:
        errors.append(f"{name}: inheritMcp must be true")
    if fm.get("inheritCustomizations") is not True:
        errors.append(f"{name}: inheritCustomizations must be true")

    if fm.get("mainAgent") is not False or fm.get("subagent") is not True:
        errors.append(f"{name}: omo-native agents must be pure subagents (mainAgent: false, subagent: true)")
    if not body.strip():
        errors.append(f"{name}: empty agent prompt body")

    tools = _audit_tools_list(name, fm, errors)
    if tools and "finish" not in tools:
        errors.append(f"{name}: subagent must declare 'finish' tool for run_workflow compatibility")
    return {"name": name, "ok": not errors, "errors": errors, "tools": tools, "model": model}


def audit_agents_dir(
    agents_dir: Optional[str] = None,
    expected_names: Optional[Sequence[str]] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Audit all tracked native `agy` subagents in `agents_dir` against frontmatter contracts."""
    from omo_catalog_data import LEGACY_AGENT_NAMES
    from omo_harness_catalog import all_expected_native_agents

    default_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "agents")
    target_dir = os.path.abspath(agents_dir or default_dir)
    expected = set(expected_names) if expected_names is not None else set(all_expected_native_agents())
    present = {
        os.path.splitext(fn)[0]
        for fn in (os.listdir(target_dir) if os.path.isdir(target_dir) else [])
        if fn.endswith(".md")
    }
    missing = sorted(expected - present)
    fm_errors: List[str] = []
    warnings: List[str] = []
    for name in sorted(expected & present):
        with open(os.path.join(target_dir, f"{name}.md"), encoding="utf-8", errors="ignore") as fh:
            res = audit_agent_markdown(name, fh.read())
        if not res["ok"]:
            fm_errors.extend(res["errors"])
    legacy_present = sorted(n for n in LEGACY_AGENT_NAMES if n in present)
    if legacy_present:
        warnings.append(f"Legacy agent file(s) still present: {', '.join(legacy_present)}")
    ok = not missing and not fm_errors and not warnings
    return {
        "ok": ok,
        "status": "ok" if ok else ("frontmatter_error" if fm_errors else "missing_or_legacy"),
        "agents_dir": target_dir,
        "expected_total": len(expected),
        "present_total": len(present),
        "missing_agents": missing,
        "frontmatter_errors": fm_errors,
        "warnings": warnings,
    }
