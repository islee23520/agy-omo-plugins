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
from typing import List, Optional

import hook_state
from prompt_router_data import (  # noqa: F401
    BL,
    BR,
    BROWSER_RE,
    CROSS_AGENT_RE,
    HIGHLIGHT_SLASH,
    HYPERPLAN_RE,
    IS_WIN,
    KEYWORD_TTL_SECONDS,
    MASS_ULW_RE,
    MEMORY_PALACE_RE,
    OMO_RELAY_RE,
    REVIEW_WORK_RE,
    ROUTED_SLASH_NAMES,
    SLASH_CMD_RE,
    SLASH_COMMAND_ROUTES,
    TEAMMODE_RE,
    ULW_EXEC_RE,
    ULW_LOOP_RE,
    ULW_PLAN_RE,
    ULW_RE,
    ULW_RESEARCH_RE,
    ULTIMATE_BROWSER_RE,
    VISUAL_QA_RE,
    VISUALIZE_RE,
    WEB_READER_RE,
    py_cmd as _py_cmd,
    sanitize_prompt_for_triggers,
    strip_compound_ulw,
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

    cleaned = sanitize_prompt_for_triggers(last_input)
    bare_ulw_text = strip_compound_ulw(cleaned)
    loop_cmd = _py_cmd("ulw_loop.py")
    if ULW_RE.search(bare_ulw_text):
        matched.append(
            "- `ultrawork` + `agy-goal-loop`: Follow `ultrawork` and `agy-goal-loop`. "
            f'Register this turn\'s Goal immediately via `{loop_cmd} create-goals --session "{conv_id}" --brief "<task>" --when-to-stop "<observable condition>"` '
            "so `omo-native` Stop drives continuation until checkpointed complete."
        )
    if ULW_LOOP_RE.search(cleaned):
        matched.append(
            f'- `agy-goal-loop`: Follow native `agy-goal-loop` via `{loop_cmd} ... --session "{conv_id}"`.'
        )
    if ULW_PLAN_RE.search(cleaned):
        matched.append("- `ulw-plan`: Follow compiled `ulw-plan` with `plan-consultant`/`plan-reviewer` (`Model=\"pro\"`) + `ask_question`.")
    if ULW_EXEC_RE.search(cleaned):
        matched.append("- `ulw-execute`: Follow compiled `ulw-execute` using `omo_ledger.py`, `Workspace=\"branch\"`, and `update_steps`.")
    if ULW_RESEARCH_RE.search(cleaned):
        matched.append("- `ulw-research`: Follow compiled `ulw-research` fan-out (`explore`/`librarian`) + `web-reader`.")
    if HYPERPLAN_RE.search(cleaned):
        matched.append("- `hyperplan`: Follow compiled `hyperplan` cross-critique + `plan-consultant` (`Model=\"pro\"`) handoff.")
    if TEAMMODE_RE.search(cleaned):
        matched.append("- `teammode`: Follow native `teammode` with parallel `Workspace=\"branch\"` specialists and ONE final `gate-reviewer`.")
    if REVIEW_WORK_RE.search(cleaned):
        matched.append("- `review-work`: Run manual surface QA first, then spawn ONE `gate-reviewer` (`Model=\"pro\"`).")
    if VISUAL_QA_RE.search(cleaned):
        matched.append("- `visual-qa`: Use `omo-bundle_bsk` (`focused: false`), `omowright_run.mjs` (`connectPipe`), and `multimodal-looker`.")
    if WEB_READER_RE.search(cleaned):
        matched.append("- `web-reader`: Use layered ToS-safe fetching (`search_web` -> public APIs/`yt-dlp`/Jina -> `browser` + `bsk_assist`).")
    if MEMORY_PALACE_RE.search(cleaned):
        matched.append(f"- `memory-palace`: Render self-contained HTML Memory Palace via `{_py_cmd('palace_diff_render.py', '--mode palace --open')}`.")
    if ULTIMATE_BROWSER_RE.search(cleaned):
        matched.append("- `ultimate-browser` / `ultimate-browsing`: Use `browser` + `bsk_assist` or `web-reader` for permitted access. Original upstream execution is disabled in AGY and hc workers; stop at access denials, anti-bot gates, or CAPTCHA.")
    if BROWSER_RE.search(cleaned):
        matched.append("- `browser`: Use `omo-bundle_bsk` (`focused: false`, `bsk_assist` human handoff) or `omowright_run.mjs` (`connectBrowserSkill`/`connectPipe`).")
    if MASS_ULW_RE.search(cleaned):
        matched.append(
            "- `agy-dag` (`mass-ulw`): Follow native `agy-dag` (`run_workflow` + `dag_store.py`) to dispatch dependency-ordered waves as a workflow DAG."
        )
    if OMO_RELAY_RE.search(cleaned):
        matched.append(
            "- `omo-relay-native`: Use `omo-native_relay` MCP (`relay_list_machines`, `relay_shell`, `relay_fanout`, `relay_thread_*`) over `hc`."
        )
    if VISUALIZE_RE.search(cleaned):
        matched.append(
            "- `omo-native_visualize`: Use `omo-native_visualize` MCP (`visualize_lint`, `visualize_render`, `visualize_open`) for self-contained offline HTML."
        )
    if CROSS_AGENT_RE.search(cleaned):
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
    cleaned = sanitize_prompt_for_triggers(last_input)
    bare_ulw_text = strip_compound_ulw(cleaned)
    found: List[str] = []
    if ULW_RE.search(bare_ulw_text):
        found.append("ULTRAWORK" if re.search(rf"{BL}ultrawork{BR}", bare_ulw_text, re.IGNORECASE) else "ULW")
    for pat, label in (
        (MASS_ULW_RE, "MASS-ULW"), (ULW_LOOP_RE, "ULW-LOOP"), (ULW_PLAN_RE, "ULW-PLAN"),
        (ULW_EXEC_RE, "ULW-EXECUTE"), (ULW_RESEARCH_RE, "ULW-RESEARCH"), (HYPERPLAN_RE, "HYPERPLAN"),
        (REVIEW_WORK_RE, "REVIEW-WORK"), (VISUAL_QA_RE, "VISUAL-QA"), (WEB_READER_RE, "WEB-READER"),
        (MEMORY_PALACE_RE, "PALACE"), (BROWSER_RE, "OMOWRIGHT"), (OMO_RELAY_RE, "OMO-RELAY"),
        (VISUALIZE_RE, "VISUALIZE"), (TEAMMODE_RE, "TEAMMODE"),
    ):
        if pat.search(cleaned) and label not in found:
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
