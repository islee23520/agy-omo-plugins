#!/usr/bin/env python3
"""Prompt router for `omo.dev` slash commands and OmO native keyword triggers."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import time
from typing import Final, List, Optional

import hook_state

IS_WIN: Final[bool] = os.name == "nt"

BOUNDARY_L: Final[str] = r"(?<![A-Za-z0-9가-힣_-])"
BOUNDARY_R: Final[str] = r"(?![A-Za-z0-9가-힣_-])"
HYPHEN_R: Final[str] = r"(?![A-Za-z0-9_-])"

ULW_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}(?:ultrawork|ulw){BOUNDARY_R}", re.IGNORECASE)
ULW_LOOP_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}ulw-loop{HYPHEN_R}", re.IGNORECASE)
ULW_PLAN_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}ulw-plan{HYPHEN_R}", re.IGNORECASE)
ULW_EXEC_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}ulw-execute{HYPHEN_R}", re.IGNORECASE)
ULW_RESEARCH_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}ulw-research{HYPHEN_R}", re.IGNORECASE)
HYPERPLAN_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}hyperplan{HYPHEN_R}", re.IGNORECASE)
REVIEW_WORK_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}review-work{HYPHEN_R}", re.IGNORECASE)
VISUAL_QA_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}visual-qa{HYPHEN_R}", re.IGNORECASE)
WEB_READER_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}web-reader{HYPHEN_R}", re.IGNORECASE)
MEMORY_PALACE_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:{BOUNDARY_L}memory-palace{HYPHEN_R}|메모리\s*팰리스)",
    re.IGNORECASE,
)
BROWSER_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:{BOUNDARY_L}(?:omowright|browserskill|browser-skill|bsk){HYPHEN_R}|(?<![A-Za-z0-9가-힣_-])(?:오모라이트|브라우저\s*스킬)(?![A-Za-z0-9가-힣_-]))",
    re.IGNORECASE,
)
MASS_ULW_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}mass-ulw{HYPHEN_R}", re.IGNORECASE)
TEAMMODE_RE: Final[re.Pattern[str]] = re.compile(rf"{BOUNDARY_L}teammode{HYPHEN_R}", re.IGNORECASE)
HIGHLIGHT_SLASH: Final[frozenset[str]] = frozenset({
    "dream", "reflect", "facts", "kibitzer", "palace", "memory", "people", "agreements", "side-panel-diff", "dag", "doctor", "remote", "team",
})
KEYWORD_TTL_SECONDS: Final[int] = 1800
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
    "memory": "Call `omo-bundle_omo-memory` (`omo_memory_status`, `omo_memory_read`, `omo_memory_search`) to inspect live memfs.",
    "remember": "Call `omo-bundle_omo-memory` `omo_memory_record_fact` or `omo_memory` to commit durable facts (never secrets).",
    "memfs": "Inspect or edit git-backed memfs blocks via `omo-bundle_omo-memory` (`omo_memory`, `omo_memory_read`, `omo_memory_status`).",
    "memory-repository": "Inspect memfs repo layout and sync status via `omo-bundle_omo-memory` (`omo_memory_status`).",
    "recompile": "Call `omo_memory_prepare_run(persona='kibitzer')` then `invoke_subagent(TypeName='kibitzer')` with `personaContext`, applying edits via `omo-bundle_omo-memory`.",
    "people": "Inspect or update people graph notes via `omo-bundle_omo-memory` (`omo_memory_people`, `omo_memory_record_fact`).",
    "agreements": "Call `omo_memory_record_agreement` or run `omo_memory_prepare_run(persona='facts')` -> `invoke_subagent(TypeName='facts')` with `personaContext`.",
    "init": "Initialize memfs (`omo_memory(command='init')`) or project `AGENTS.md` (`init-deep` skill).",
    "dream": "Call `omo-bundle_omo-memory` `omo_memory_prepare_run(persona='dream')`, then `invoke_subagent(TypeName='dream')` passing `personaContext` + run tool bindings (`omo_memory*`).",
    "reflect": "Call `omo-bundle_omo-memory` `omo_memory_prepare_run(persona='reflection')`, then `invoke_subagent(TypeName='reflection')` passing `personaContext`.",
    "sleeptime": "Call `omo_memory_prepare_run(persona='dream')` -> `invoke_subagent(TypeName='dream')` (and `reflection`) with `personaContext`.",
    "facts": "Call `omo_memory_prepare_run(persona='facts')`, then `invoke_subagent(TypeName='facts')` passing `personaContext` so extracted items commit via `omo_memory_record_fact` / `omo_memory_record_agreement`.",
    "kibitzer": "Call `omo_memory_prepare_run(persona='kibitzer')`, then `invoke_subagent(TypeName='kibitzer')` passing `personaContext` (strictly read-only).",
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
    if ULW_PLAN_RE.search(last_input):
        matched.append("- `ulw-plan`: Follow compiled `ulw-plan` with `plan-consultant`/`plan-reviewer` (`Model=\"pro\"`) + `ask_question`.")
    if ULW_EXEC_RE.search(last_input):
        matched.append("- `ulw-execute`: Follow compiled `ulw-execute` using `omo_ledger.py`, `Workspace=\"branch\"`, and `update_steps`.")
    if ULW_RESEARCH_RE.search(last_input):
        matched.append("- `ulw-research`: Follow compiled `ulw-research` fan-out (`explore`/`librarian`) + `web-reader`.")
    if HYPERPLAN_RE.search(last_input):
        matched.append("- `hyperplan`: Follow compiled `hyperplan` cross-critique + `plan-consultant` (`Model=\"pro\"`) handoff.")
    if REVIEW_WORK_RE.search(last_input):
        matched.append("- `review-work`: Run manual surface QA first, then spawn ONE `gate-reviewer` (`Model=\"pro\"`).")
    if VISUAL_QA_RE.search(last_input):
        matched.append("- `visual-qa`: Use `omo-bundle_bsk` (`focused: false`), `omowright_run.mjs` (`connectPipe`), and `multimodal-looker`.")
    if WEB_READER_RE.search(last_input):
        matched.append("- `web-reader`: Use layered ToS-safe fetching (`search_web` -> public APIs/`yt-dlp`/Jina -> `browser` + `bsk_assist`).")
    if MEMORY_PALACE_RE.search(last_input):
        matched.append(f"- `memory-palace`: Render self-contained HTML Memory Palace via `{_py_cmd('palace_diff_render.py', '--mode palace --open')}`.")
    if BROWSER_RE.search(last_input):
        matched.append("- `browser`: Use `omo-bundle_bsk` (`focused: false`, `bsk_assist` human handoff) or `omowright_run.mjs` (`connectBrowserSkill`/`connectPipe`).")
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
        if shutil.which("hc"):
            matched.append(
                "- `cross-agent` (**HC-NATIVE LANE MODE**): `hc` is installed — run Codex/Claude strictly as interactive "
                "`hc` child lanes (`hc_launch`/`hc_wait`/`hc_send`/`hc_kill` or `omo-native_agents run`, honoring `hc templates --json` "
                "models), NEVER `claude -p` or `codex exec`. Or delegate via `invoke_subagent(TypeName=\"codex-worker\" | \"codex-reviewer\" | \"claude-worker\")`."
            )
        else:
            matched.append(
                "- `cross-agent`: Delegate Codex/Claude lanes via `omo-native_agents` (`discover`, `run`) "
                'or `invoke_subagent(TypeName="codex-worker" | "codex-reviewer" | "claude-worker")`.'
            )

    if not matched:
        return None
    return f"[omo-native router] Active session `{conv_id}`:\n" + "\n".join(matched)


def extract_active_keywords(last_input: str) -> List[str]:
    """Return ordered unique uppercase OmO mode/skill keywords found in `last_input`."""
    if not last_input or not last_input.strip():
        return []
    found: List[str] = []
    if ULW_RE.search(last_input):
        found.append("ULTRAWORK" if re.search(rf"{BOUNDARY_L}ultrawork{BOUNDARY_R}", last_input, re.IGNORECASE) else "ULW")
    for pat, label in (
        (ULW_LOOP_RE, "ULW-LOOP"), (ULW_PLAN_RE, "ULW-PLAN"), (ULW_EXEC_RE, "ULW-EXECUTE"),
        (ULW_RESEARCH_RE, "ULW-RESEARCH"), (HYPERPLAN_RE, "HYPERPLAN"), (MASS_ULW_RE, "MASS-ULW"),
        (REVIEW_WORK_RE, "REVIEW-WORK"), (VISUAL_QA_RE, "VISUAL-QA"), (WEB_READER_RE, "WEB-READER"),
        (MEMORY_PALACE_RE, "PALACE"), (BROWSER_RE, "OMOWRIGHT"), (OMO_RELAY_RE, "OMO-RELAY"),
        (VISUALIZE_RE, "VISUALIZE"), (TEAMMODE_RE, "TEAMMODE"),
    ):
        if pat.search(last_input) and label not in found:
            found.append(label)
    cmd_m = SLASH_CMD_RE.match(last_input)
    if cmd_m:
        cmd_name = cmd_m.group(1).lower()
        if cmd_name in HIGHLIGHT_SLASH and cmd_name.upper() not in found:
            found.append(cmd_name.upper())
    return found[:3]


def _has_running_goal_loop(conv_id: str, roots: List[str]) -> bool:
    safe = "".join(ch if (ch.isalnum() or ch in ("-", "_", ".")) else "_" for ch in (conv_id or "default"))
    for root in roots:
        for cand in (safe, conv_id):
            gp = os.path.join(root, ".omo", "ulw-loop", cand, "goals.json")
            if not os.path.isfile(gp):
                continue
            try:
                with open(gp, encoding="utf-8", errors="ignore") as f:
                    data = json.load(f)
                if isinstance(data, dict) and data.get("driverStatus") == "running":
                    return True
            except (OSError, json.JSONDecodeError):
                continue
    return False


def sync_active_keywords(conv_id: str, cwd: str, last_input: str, roots: List[str]) -> Optional[str]:
    """Persist active OmO keywords for statusline rainbow display and return inline banner if newly armed."""
    kws = extract_active_keywords(last_input)
    eff = kws if kws else (["ULTRAWORK"] if _has_running_goal_loop(conv_id, roots) else [])
    payload = {"keywords": ",".join(eff), "ts": time.time(), "convId": conv_id, "cwd": cwd}
    try:
        hook_state.write_turn_state(conv_id, "active_keyword", payload)
        norm_cwd = os.path.normcase(os.path.realpath(cwd or os.path.expanduser("~")))
        cwd_key = hashlib.sha256(norm_cwd.encode("utf-8", errors="replace")).hexdigest()[:12]
        cwd_path = os.path.join(hook_state.SURFACE_BASE, "_cwd_keywords", f"{cwd_key}.json")
        hook_state.atomic_write_json(cwd_path, payload)
    except OSError as exc:
        sys.stderr.write(f"warning: active keyword persist skipped: {exc}\n")
    if kws:
        return "🌈 " + " · ".join(f"**{k}**" for k in kws) + " mode active"
    return None
