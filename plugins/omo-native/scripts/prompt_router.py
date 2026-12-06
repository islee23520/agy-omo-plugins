#!/usr/bin/env python3
"""Prompt router for `omo.dev` slash commands and OmO native keyword triggers."""
from __future__ import annotations

import os
import re
from typing import Final, List, Optional

IS_WIN: Final[bool] = os.name == "nt"

BOUNDARY_L: Final[str] = r"(?<![A-Za-z0-9가-힣_-])"
BOUNDARY_R: Final[str] = r"(?![A-Za-z0-9가-힣_-])"
HYPHEN_R: Final[str] = r"(?![A-Za-z0-9_-])"

ULW_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}(?:ultrawork|ulw){BOUNDARY_R}", re.IGNORECASE)
ULW_LOOP_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}ulw-loop{HYPHEN_R}", re.IGNORECASE)
MASS_ULW_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}mass-ulw{HYPHEN_R}", re.IGNORECASE)
OMO_RELAY_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}omo-relay{HYPHEN_R}", re.IGNORECASE)
VISUALIZE_RE: Final[re.Pattern[str]] = re.compile(
    rf"{BOUNDARY_L}(?:visualize|show_html_page|desktop_html_preview){HYPHEN_R}", re.IGNORECASE
)
CROSS_AGENT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:{BOUNDARY_L}(?:cross-agent|codex-worker|codex-reviewer|claude-worker){HYPHEN_R}"
    rf"|{BOUNDARY_L}(?:codex|claude){BOUNDARY_R}"
    rf"|(?<![A-Za-z0-9가-힣_-])(?:코덱스|클로드)(?:[을를이가은는에의로와과도만]?)(?![A-Za-z0-9가-힣_-]))",
    re.IGNORECASE,
)

SLASH_CMD_RE: Final[re.Pattern[str]] = re.compile(r"^\s*/([a-z][a-z0-9-]{1,40})(?:\s+(.*))?$", re.IGNORECASE)


def _py_cmd(script_name: str, args: str = "") -> str:
    suffix = f" {args}" if args else ""
    if IS_WIN:
        return f'python -I "%USERPROFILE%\\.gemini\\config\\plugins\\omo-native\\scripts\\{script_name}"{suffix}'
    return f"python3 -I ~/.gemini/config/plugins/omo-native/scripts/{script_name}{suffix}"


SLASH_COMMAND_ROUTES: Final[dict[str, str]] = {
    "memory": "Inspect/search OmO git-backed memfs via `omo-bundle_omo-memory` (`omo_memory_status`, `omo_memory_read`, `omo_memory_search`).",
    "remember": "Record durable user/project memory via `omo-bundle_omo-memory` (`omo_memory`) (no plaintext secrets).",
    "memfs": "Inspect or edit git-backed memfs blocks via `omo-bundle_omo-memory` (`omo_memory`, `omo_memory_read`, `omo_memory_status`).",
    "memory-repository": "Inspect memfs repo layout and sync status via `omo-bundle_omo-memory` (`omo_memory_status`).",
    "recompile": "Reconcile memfs blocks and surface observations via `omo-bundle_omo-memory` + `invoke_subagent(TypeName=\"kibitzer\")`.",
    "people": "Inspect or update people graph notes via `omo-bundle_omo-memory` (`omo_memory_people`, `omo_memory_read`).",
    "agreements": "Read or update `notes/agreements` via `omo-bundle_omo-memory` or extract agreements with `invoke_subagent(TypeName=\"facts\")`.",
    "init": "Initialize memfs or project `AGENTS.md`: use `omo-bundle_omo-memory` (`omo_memory_status`) or follow the `init-deep` skill.",
    "dream": "Run deep memory consolidation via `invoke_subagent(TypeName=\"dream\")` paired with `omo-bundle_omo-memory`.",
    "reflect": "Run conversation reflection via `invoke_subagent(TypeName=\"reflection\")` paired with `omo-bundle_omo-memory`.",
    "sleeptime": "Run background memory consolidation (`dream` / `reflection`) via `invoke_subagent`.",
    "facts": "Extract durable atomic facts via `invoke_subagent(TypeName=\"facts\")` (strictly read-only).",
    "kibitzer": "Solicit strictly read-only memory observations via `invoke_subagent(TypeName=\"kibitzer\")`.",
    "search": "Search memfs (`omo_memory_search`), past transcripts (`omo-native_sessions` `sessions_search`), or codebase (`rg` / `omo-bundle_ast-grep`).",
    "doctor": f"Run `{_py_cmd('doctor.py')}` and `{_py_cmd('omo_sync.py', '--check')}` to diagnose OmO Native adapters and fleet health.",
    "tasks": "Inspect active background tasks (`manage_task(Action='list')`, `manage_subagents(Action='list')`) and `.omo/` ledgers via `omo_ledger.py`.",
    "task-kill": "Terminate background tasks/subagents via `manage_task(Action='kill', ...)` or `manage_subagents(Action='kill', ...)`.",
    "dag": f"Inspect or run dependency DAGs via `run_workflow` and `{_py_cmd('dag_store.py')}` (`agy-dag` skill).",
    "computer": "Drive desktop automation/capture via `omo-native_computer` MCP (`computer-use` skill; stop path is user-only).",
    "remote": "List/run across connected `hc` fleet machines via `omo-native_relay` MCP (`relay_list_machines`, `relay_shell`, `relay_fanout`).",
    "palace": f"Render self-contained HTML Memory Palace via `{_py_cmd('palace_diff_render.py', '--mode palace --open')}` (uses `omo-native_visualize` lint/open).",
    "side-panel-diff": f"Render self-contained HTML diff viewer via `{_py_cmd('palace_diff_render.py', '--mode diff --open')}` (uses `omo-native_visualize` lint/open).",
    "feedback": f"Run `{_py_cmd('doctor.py')}` and inspect logs under `~/.gemini/antigravity-cli/log/` (OmO cloud feedback endpoint excluded by policy).",
    "bug": f"Run `{_py_cmd('doctor.py')}` and collect reproducible surface logs under `~/.gemini/antigravity-cli/log/`.",
}

ROUTED_SLASH_NAMES: Final[frozenset[str]] = frozenset(SLASH_COMMAND_ROUTES.keys()) | frozenset(
    {"reload", "help", "clear", "plugin", "goal", "swarm", "artifact", "compact", "model"}
)


def route_prompt(last_input: str, conv_id: str) -> Optional[str]:
    """Build concise native routing guidance for a new user prompt, or `None`."""
    if not last_input or not last_input.strip():
        return None
    matched: List[str] = []
    cmd_m = SLASH_CMD_RE.match(last_input)
    if cmd_m:
        cmd_name = cmd_m.group(1).lower()
        route = SLASH_COMMAND_ROUTES.get(cmd_name)
        if route:
            matched.append(f"- `/{cmd_name}`: {route}")

    loop_cmd = _py_cmd("ulw_loop.py")
    if ULW_RE.search(last_input):
        matched.append(
            "- `ultrawork` + `agy-goal-loop`: Follow `ultrawork` and `agy-goal-loop`. "
            f'Register this turn\'s Goal immediately via `{loop_cmd} create-goals --session "{conv_id}" --brief "<task>" --when-to-stop "<observable condition>"` '
            "so `omo-native` Stop drives continuation until checkpointed complete."
        )
    if ULW_LOOP_RE.search(last_input):
        matched.append(
            f'- `agy-goal-loop`: Follow native `agy-goal-loop` via `{loop_cmd} ... --session "{conv_id}"`.'
        )
    if MASS_ULW_RE.search(last_input):
        matched.append("- `agy-dag`: Follow native `agy-dag` (`run_workflow` + `dag_store.py`).")
    if OMO_RELAY_RE.search(last_input):
        matched.append(
            "- `omo-relay-native`: Use `omo-native_relay` MCP (`relay_list_machines`, `relay_shell`, `relay_fanout`, `relay_thread_*`) over `hc`."
        )
    if VISUALIZE_RE.search(last_input):
        matched.append(
            "- `omo-native_visualize`: Use `omo-native_visualize` MCP (`visualize_lint`, `visualize_render`, `visualize_open`) for self-contained offline HTML."
        )
    if CROSS_AGENT_RE.search(last_input):
        matched.append(
            "- `cross-agent`: Delegate Codex/Claude/hc lanes via `omo-native_agents` (`discover`, `run`, `hc_launch`) "
            'or `invoke_subagent(TypeName="codex-worker" | "codex-reviewer" | "claude-worker")`.'
        )

    if not matched:
        return None
    return f"[omo-native router] Active session `{conv_id}`:\n" + "\n".join(matched)
