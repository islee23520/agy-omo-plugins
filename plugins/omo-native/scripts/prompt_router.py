#!/usr/bin/env python3
"""Prompt router for `omo.dev` slash commands and OmO native keyword triggers."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import time
from typing import List, Optional

import agy_omo_config
import hook_state
import native_substrate
import omo_config
import omo_state_resume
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
    NATIVE_AGY_ENHANCEMENT_ROUTES,
    NATURAL_PLAN_INTENT_RE,
    OMO_RELAY_RE,
    REVIEW_WORK_RE,
    ROUTED_SLASH_NAMES,
    SLASH_CMD_RE,
    SLASH_COMMAND_ROUTES,
    TEAMMODE_RE,
    ULW_CHEAT_RE,
    ULW_EXEC_RE,
    ULW_LOOP_RE,
    ULW_PLAN_RE,
    ULW_RE,
    ULW_RESEARCH_RE,
    ULTIMATE_BROWSER_RE,
    VISUAL_QA_RE,
    VISUALIZE_RE,
    WEB_READER_RE,
    extract_routed_slash_commands,
    py_cmd as _py_cmd,
    sanitize_prompt_for_triggers,
    strip_compound_ulw,
)


def _builtin_refs(skill_name: str) -> str:
    sub = native_substrate.get_substrate(skill_name)
    if not sub or not sub.builtin_skills:
        return ""
    found = [f"`{b}` (`{p}`)" for b in sub.builtin_skills for p in (native_substrate.resolve_builtin_skill_path(b),) if p]
    return f" [attach native skill: {', '.join(found)}]" if found else ""


def route_prompt(last_input: str, conv_id: str, cwd: Optional[str] = None) -> Optional[str]:
    """Build concise native routing guidance for a new user prompt, or `None`."""
    if not last_input or not last_input.strip():
        return None
    matched: List[str] = []
    slashed = extract_routed_slash_commands(last_input)
    for cmd_name in slashed:
        route = SLASH_COMMAND_ROUTES.get(cmd_name) or NATIVE_AGY_ENHANCEMENT_ROUTES.get(cmd_name)
        if route:
            matched.append(f"- `/{cmd_name}`: {route}")

    cleaned = sanitize_prompt_for_triggers(last_input)
    bare_ulw_text = strip_compound_ulw(cleaned)
    loop_cmd = _py_cmd("ulw_loop.py")
    strat = agy_omo_config.get_routing_strategy(cwd=cwd)
    hc_on = bool(shutil.which("hc")) and os.environ.get("OMO_DISABLE_HC_LANES", "").strip() != "1"
    hc_default = hc_on and strat != "agy-native-first"
    if hc_on and strat == "omo-hybrid":
        hc_hint = " Follow `[omo-native dispatch]`: use interactive `hc` Codex lanes (`omo-native_agents` `run`/`hc_launch`) for GPT-frontier & independent cross-model reviews, and exact `Model`-pinned native `agy` subagents for AGY roles."
    elif hc_default:
        hc_hint = " Default workers/reviewers via interactive `hc` child lanes (`omo-native_agents` `run`/`hc_launch`)."
    elif hc_on and strat == "agy-native-first":
        hc_hint = " Prefer native `agy` subagents (`invoke_subagent` / `run_workflow`; `swarm` when active or requested); use `hc` selectively per `[omo-native dispatch]`."
    else:
        hc_hint = ""
    if ULW_RE.search(bare_ulw_text) and not omo_config.is_keyword_disabled("ultrawork", cwd=cwd) and not omo_config.is_hook_disabled("ultrawork", cwd=cwd):
        was_armed = bool((hook_state.read_turn_state(conv_id, "ultrawork_armed") or {}).get("armed"))
        hook_state.write_turn_state(conv_id, "ultrawork_armed", {"armed": True})
        if was_armed:
            matched.append("- `<omo-ultrawork-reminder>`: ultrawork mode is already armed for this session — the ultrawork directive remains binding; continue.")
        else:
            matched.append(
                "- `ultrawork` + `agy-goal-loop`: Attach to native `/goal` + `teamwork`/`swarm`/`run_workflow` first"
                f"{_builtin_refs('ultrawork')}, then layer `ultrawork` + `agy-goal-loop`.{hc_hint} "
                f'Register durable Goal via `{loop_cmd} create-goals --session "{conv_id}" --brief "<task>" --when-to-stop "<observable condition>"`.'
            )
    if omo_config.is_hook_disabled("skill-pointers", cwd=cwd):
        return (f"[omo-native router] Active session `{conv_id}`:\n" + "\n".join(matched)) if matched else None
    if ULW_CHEAT_RE.search(cleaned):
        matched.append("- `ulw-cheat` (`ulwcheat` / 마법프롬트): Load `ulw-cheat/SKILL.md` (`~/.gemini/config/plugins/omo-native/skills/ulw-cheat/SKILL.md`) and selectively mount its modular `references/` (`core-philosophy.md`, `reference-ingestion.md`, `execution-and-parallelism.md`, `qa-and-pr-evidence.md`, `ui-hig-visual-qa.md`, `plan-and-evidence.md`) matched to the user's provided references.")
    if ULW_LOOP_RE.search(cleaned):
        hook_state.write_turn_state(conv_id, "ultrawork_armed", {"armed": True})
        matched.append(
            f'- `agy-goal-loop`: Attach to native `/goal`{_builtin_refs("agy-goal-loop")} and layer durable `.omo/ulw-loop/` checkpoints via `{loop_cmd} ... --session "{conv_id}"`.'
        )
    if ULW_PLAN_RE.search(cleaned):
        matched.append("- `ulw-plan`: Attach to native `/plan` & `/grill-me` (`ask_question` + reviewable Plan artifact) first, then layer `plan-consultant`/`plan-reviewer` (`Model=\"pro\"`) and `.omo/plans/` Boulder state.")
    elif "plan" not in slashed and not HYPERPLAN_RE.search(cleaned) and NATURAL_PLAN_INTENT_RE.search(cleaned):
        matched.append("- `plan` / `ulw-plan` pointer: User asked to plan before coding — use native `/plan` & `/grill-me` with `ulw-plan` (`plan-consultant`/`plan-reviewer`) if planning a multi-step implementation.")
    if ULW_EXEC_RE.search(cleaned):
        matched.append(f'- `ulw-execute`: Attach to native `swarm` / `run_workflow` + `Workspace="branch"|"share"`{_builtin_refs("ulw-execute")}, then layer `omo_ledger.py` Boulder tracking and `update_steps`.{hc_hint}')
    if ULW_RESEARCH_RE.search(cleaned):
        matched.append(
            f'- `ulw-research`: Attach to built-in `research` + native `swarm` fan-out{_builtin_refs("ulw-research")}, then layer OmO `explore`/`librarian` + `web-reader` claim-graph verification.{hc_hint}\n'
            '  - Companion web skills: load `browser` (`~/.gemini/config/plugins/omo-bundle/skills/browser/SKILL.md`, `omo-bundle_bsk` `focused: false` + `bsk_assist`) and `web-reader` (`~/.gemini/config/plugins/omo-native/skills/web-reader/SKILL.md`) for web/signed-in lanes.'
        )
    if HYPERPLAN_RE.search(cleaned):
        matched.append(f'- `hyperplan`: Attach cross-critique to native `swarm` board{_builtin_refs("hyperplan")} (or parallel `invoke_subagent`) + native Plan artifact, then hand off to `plan-consultant` (`Model="pro"`).{hc_hint}')
    if TEAMMODE_RE.search(cleaned):
        matched.append(
            "- `teammode` (Attach Native `agy` Teamwork / Swarm + OmO): Run ON TOP OF Antigravity's native team harness"
            f"{_builtin_refs('teammode')} — "
            'dispatch native **`teamwork`** via `invoke_subagent(TypeName="teamwork", Role="Teamwork Coordinator", Prompt=...)` for multi-milestone/repo-scale adversarial teams, '
            "native **`swarm`** tool (`swarm` + shared board + `@verifier`) when `/swarm` is invoked or active, "
            'or parallel `invoke_subagent(..., Workspace="branch"|"share")` + selective interactive `hc` Codex/Claude child lanes (per routing_strategy) + ONE `gate-reviewer` for category/cross-model work.'
        )
    if REVIEW_WORK_RE.search(cleaned):
        matched.append(f"- `review-work`: Run manual surface QA on native `/diff` & `/browser` (or `omo-bundle_bsk`) first, then spawn ONE `gate-reviewer` (`Model=\"pro\"`).{hc_hint}")
    if VISUAL_QA_RE.search(cleaned):
        matched.append("- `visual-qa`: Attach to native `/browser` (DevTools traces/screenshots) and pair with `omo-bundle_bsk` (`focused: false`, `bsk_assist`), `omowright_run.mjs` (`connectPipe`), and `multimodal-looker`.")
    if WEB_READER_RE.search(cleaned):
        matched.append("- `web-reader`: Use layered ToS-safe fetching (`search_web` -> public APIs/`yt-dlp`/Jina -> native `/browser` or `browser` + `bsk_assist`).")
    if MEMORY_PALACE_RE.search(cleaned):
        matched.append(f"- `memory-palace`: Render self-contained HTML Memory Palace via `{_py_cmd('palace_diff_render.py', '--mode palace --open')}`.")
    if ULTIMATE_BROWSER_RE.search(cleaned):
        matched.append("- `ultimate-browser` / `ultimate-browsing`: Use `browser` + `bsk_assist` or `web-reader` for permitted access. Original upstream execution is disabled in AGY and hc workers; stop at access denials, anti-bot gates, or CAPTCHA.")
    if BROWSER_RE.search(cleaned):
        matched.append("- `browser`: Attach to native `/browser` and pair with `omo-bundle_bsk` (`focused: false`, `bsk_assist` human handoff) or `omowright_run.mjs` (`connectBrowserSkill`/`connectPipe`) for signed-in Chrome tabs & scripted QA.")
    if MASS_ULW_RE.search(cleaned):
        matched.append(
            f'- `agy-dag` (`mass-ulw`): Attach to native `run_workflow`{_builtin_refs("agy-dag")} and layer `dag_store.py` `DagCache` + OmO category routing on top.{hc_hint}'
        )
    if OMO_RELAY_RE.search(cleaned):
        matched.append(
            "- `omo-relay-native`: Use `omo-native_relay` MCP (`relay_list_machines`, `relay_shell`, `relay_fanout`, `relay_thread_*`) over `hc`."
        )
    if VISUALIZE_RE.search(cleaned):
        matched.append(
            f'- `omo-native_visualize`: Attach to native `generative_ui`{_builtin_refs("visualize")} (Antigravity App inline/side-panel widgets) and pair with `omo-native_visualize` MCP (`visualize_lint`, `visualize_render`, `visualize_open`) for self-contained offline CLI/HTML previews.'
        )
    if CROSS_AGENT_RE.search(cleaned):
        if shutil.which("hc"):
            matched.append(
                "- `cross-agent` (**HC-NATIVE LANE MODE**): `hc` is installed — honor active `routing_strategy` (keep `agy-native-first` for native tasks), and when Codex/Claude is requested run strictly as interactive "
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


def extract_active_keywords(last_input: str, cwd: Optional[str] = None) -> List[str]:
    """Return ordered unique uppercase OmO mode/skill keywords found in `last_input`."""
    if not last_input or not last_input.strip():
        return []
    cleaned = sanitize_prompt_for_triggers(last_input)
    bare_ulw_text = strip_compound_ulw(cleaned)
    found: List[str] = []
    if (
        ULW_RE.search(bare_ulw_text)
        and not omo_config.is_keyword_disabled("ultrawork", cwd=cwd)
        and not omo_config.is_hook_disabled("ultrawork", cwd=cwd)
    ):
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
    for cmd_name in extract_routed_slash_commands(last_input):
        if cmd_name in HIGHLIGHT_SLASH and cmd_name.upper() not in found:
            found.append(cmd_name.upper())
    return found[:3]


def _goal_loop_state(conv_id: str, roots: List[str]) -> str:
    safe = omo_state_resume.safe_name(conv_id)
    saw_goal = False
    for root in roots:
        for cand in (safe, conv_id):
            gp = os.path.join(root, ".omo", "ulw-loop", cand, "goals.json")
            if not os.path.isfile(gp):
                continue
            saw_goal = True
            try:
                with open(gp, encoding="utf-8", errors="ignore") as f:
                    data = json.load(f)
                if isinstance(data, dict) and str(data.get("driverStatus") or "").strip().lower() in ("active", "running"):
                    agg = data.get("aggregateCompletion")
                    if not (isinstance(agg, dict) and str(agg.get("status") or "").strip().lower() == "complete"):
                        return "running"
            except (OSError, json.JSONDecodeError):
                continue
    return "stopped" if saw_goal else "none"


def _has_running_goal_loop(conv_id: str, roots: List[str]) -> bool:
    return _goal_loop_state(conv_id, roots) == "running"


def sync_active_keywords(conv_id: str, cwd: str, last_input: str, roots: List[str]) -> Optional[str]:
    """Persist active OmO keywords for statusline mode display and return inline banner if newly armed."""
    kws = extract_active_keywords(last_input, cwd=cwd)
    loop_state = _goal_loop_state(conv_id, roots)
    explicit_ulw = any(k in ("ULW", "ULTRAWORK", "ULW-LOOP") for k in kws)
    if loop_state == "stopped" and not explicit_ulw:
        hook_state.write_turn_state(conv_id, "ultrawork_armed", {"armed": False})
    armed = bool((hook_state.read_turn_state(conv_id, "ultrawork_armed") or {}).get("armed"))
    ulw_on = loop_state == "running" or armed
    if kws:
        eff = list(kws) + (["ULTRAWORK"] if (ulw_on and not explicit_ulw) else [])
    else:
        eff = ["ULTRAWORK"] if ulw_on else []
    payload = {"keywords": ",".join(eff), "ts": time.time(), "convId": conv_id, "cwd": cwd}
    try:
        hook_state.write_turn_state(conv_id, "active_keyword", payload)
    except OSError as exc:
        sys.stderr.write(f"warning: active keyword persist skipped: {exc}\n")
    if kws:
        return "🌈 " + " · ".join(f"**{k}**" for k in kws) + " mode active"
    return None
