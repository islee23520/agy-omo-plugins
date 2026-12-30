#!/usr/bin/env python3
"""Prompt router for `omo.dev` slash commands and OmO native keyword triggers."""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from typing import List, Optional

import hook_state
import omo_config
import omo_state_resume
import prompt_router_data as prd
from prompt_router_data import (  # noqa: F401
    BL,
    BR,
    HIGHLIGHT_SLASH,
    IS_WIN,
    KEYWORD_TTL_SECONDS,
    NATIVE_AGY_ENHANCEMENT_ROUTES,
    ROUTED_SLASH_NAMES,
    SLASH_COMMAND_ROUTES,
    extract_routed_slash_commands,
    py_cmd as _py_cmd,
    sanitize_prompt_for_triggers,
    strip_compound_ulw,
)


def __getattr__(name: str) -> object:  # noqa: OBJECT_OK
    return getattr(prd, name)


def _has_any(text: str, needles: tuple[str, ...]) -> bool:
    return any(n in text for n in needles)


def _has_mass_compound(cleaned: str) -> bool:
    if prd.get_pattern("MASS_ULW_RE").search(cleaned): return True
    pref = prd.get_pattern("_MASS_PREFIX_RE")
    return any(pref.match(m.group(0)) for p in ("ULW_LOOP_RE", "ULW_PLAN_RE", "ULW_EXEC_RE", "ULW_RESEARCH_RE") for m in prd.get_pattern(p).finditer(cleaned))


def _builtin_refs(skill_name: str) -> str:
    import native_substrate  # noqa: PLC0415

    sub = native_substrate.get_substrate(skill_name)
    if not sub or not sub.builtin_skills:
        return ""
    found = [f"`{b}` (`{p}`)" for b in sub.builtin_skills for p in (native_substrate.resolve_builtin_skill_path(b),) if p]
    return f" [attach native skill: {', '.join(found)}]" if found else ""


def _build_hc_hint(cwd: Optional[str]) -> str:
    import agy_omo_config  # noqa: PLC0415

    strat = agy_omo_config.get_routing_strategy(cwd=cwd)
    hc_on = bool(shutil.which("hc")) and os.environ.get("OMO_DISABLE_HC_LANES", "").strip() != "1"
    if hc_on and strat == "omo-hybrid":
        return " Follow `[omo-native dispatch]`: use interactive `hc` Codex lanes (`omo-native_agents` `run`/`hc_launch`) for GPT-frontier & independent cross-model reviews, and exact `Model`-pinned native `agy` subagents for AGY roles."
    if hc_on and strat != "agy-native-first":
        return " Default workers/reviewers via interactive `hc` child lanes (`omo-native_agents` `run`/`hc_launch`)."
    if hc_on and strat == "agy-native-first":
        return " Prefer native `agy` subagents (`invoke_subagent` / `run_workflow`; `swarm` when active or requested); use `hc` selectively per `[omo-native dispatch]`."
    return ""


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
    low = prd.fold_for_prefilter(cleaned)
    has_ulw_family = _has_any(low, ("ulw", "ultrawork", "mulw", "meth"))
    bare_ulw_text = strip_compound_ulw(cleaned) if (has_ulw_family or "마법" in cleaned) else cleaned
    hc_cache: List[str] = []

    def _hc() -> str:
        if not hc_cache:
            hc_cache.append(_build_hc_hint(cwd))
        return hc_cache[0]

    loop_cmd = _py_cmd("ulw_loop.py")
    if (
        has_ulw_family
        and prd.get_pattern("ULW_RE").search(bare_ulw_text)
        and not omo_config.is_keyword_disabled("ultrawork", cwd=cwd)
        and not omo_config.is_hook_disabled("ultrawork", cwd=cwd)
    ):
        was_armed = bool((hook_state.read_turn_state(conv_id, "ultrawork_armed") or {}).get("armed"))
        hook_state.write_turn_state(conv_id, "ultrawork_armed", {"armed": True, "convId": conv_id})
        if was_armed:
            matched.append("- `<omo-ultrawork-reminder>`: ultrawork mode is already armed for this session — the ultrawork directive remains binding; continue.")
        else:
            matched.append(
                "- `ultrawork` + `agy-goal-loop`: Attach to native `/goal` + `teamwork`/`swarm`/`run_workflow` first"
                f"{_builtin_refs('ultrawork')}, then layer `ultrawork` + `agy-goal-loop`.{_hc()} "
                f'Register durable Goal via `{loop_cmd} create-goals --session "{conv_id}" --brief "<task>" --when-to-stop "<observable condition>"`.'
            )
    if omo_config.is_hook_disabled("skill-pointers", cwd=cwd):
        return (f"[omo-native router] Active session `{conv_id}`:\n" + "\n".join(matched)) if matched else None
    if ("ulw" in low or "마법" in cleaned) and prd.get_pattern("ULW_CHEAT_RE").search(cleaned):
        matched.append("- `ulw-cheat` (`ulwcheat` / 마법프롬트): Load `ulw-cheat/SKILL.md` (`~/.gemini/config/plugins/omo-native/skills/ulw-cheat/SKILL.md`) and selectively mount its modular `references/` (`core-philosophy.md`, `reference-ingestion.md`, `execution-and-parallelism.md`, `qa-and-pr-evidence.md`, `ui-hig-visual-qa.md`, `plan-and-evidence.md`) matched to the user's provided references.")
    if has_ulw_family and "loop" in low and prd.get_pattern("ULW_LOOP_RE").search(cleaned):
        hook_state.write_turn_state(conv_id, "ultrawork_armed", {"armed": True, "convId": conv_id})
        matched.append(
            f'- `agy-goal-loop`: Attach to native `/goal`{_builtin_refs("agy-goal-loop")} and layer durable `.omo/ulw-loop/` checkpoints via `{loop_cmd} ... --session "{conv_id}"`.'
        )
    has_hyper = "hyper" in low and "plan" in low and bool(prd.get_pattern("HYPERPLAN_RE").search(cleaned))
    if has_ulw_family and "plan" in low and prd.get_pattern("ULW_PLAN_RE").search(cleaned):
        matched.append("- `ulw-plan`: Attach to native `/plan` & `/grill-me` (`ask_question` + reviewable Plan artifact) first, then layer `plan-consultant`/`plan-reviewer` (`Model=\"pro\"`) and `.omo/plans/` Boulder state.")
    elif "plan" not in slashed and not has_hyper and ("plan" in low or "계획" in cleaned) and prd.get_pattern("NATURAL_PLAN_INTENT_RE").search(cleaned):
        matched.append("- `plan` / `ulw-plan` pointer: User asked to plan before coding — use native `/plan` & `/grill-me` with `ulw-plan` (`plan-consultant`/`plan-reviewer`) if planning a multi-step implementation.")
    if has_ulw_family and "exec" in low and prd.get_pattern("ULW_EXEC_RE").search(cleaned):
        matched.append(f'- `ulw-execute`: Attach to native `swarm` / `run_workflow` + `Workspace="branch"|"share"`{_builtin_refs("ulw-execute")}, then layer `omo_ledger.py` Boulder tracking and `update_steps`.{_hc()}')
    if has_ulw_family and "research" in low and prd.get_pattern("ULW_RESEARCH_RE").search(cleaned):
        matched.append(
            f'- `ulw-research`: Attach to built-in `research` + native `swarm` fan-out{_builtin_refs("ulw-research")}, then layer OmO `explore`/`librarian` + `web-reader` claim-graph verification.{_hc()}\n'
            '  - Companion web skills: load `browser` (`~/.gemini/config/plugins/omo-bundle/skills/browser/SKILL.md`, `omo-bundle_bsk` `focused: false` + `bsk_assist`) and `web-reader` (`~/.gemini/config/plugins/omo-native/skills/web-reader/SKILL.md`) for web/signed-in lanes.'
        )
    if has_hyper:
        matched.append(f'- `hyperplan`: Attach cross-critique to native `swarm` board{_builtin_refs("hyperplan")} (or parallel `invoke_subagent`) + native Plan artifact, then hand off to `plan-consultant` (`Model="pro"`).{_hc()}')
    if ("team" in low or "팀" in cleaned) and prd.get_pattern("TEAMMODE_RE").search(cleaned):
        import agy_omo_config, omo_hybrid_policy as hp  # noqa: E401, PLC0415

        dis = agy_omo_config.get_disabled_harnesses(cwd=cwd)
        act_lbl, _ = hp.resolve_active_session_model(agy_omo_config.load_agy_omo_config(cwd=cwd)[0])
        dis_note = f" NEVER spawn/wait for disabled harnesses ({', '.join(sorted(dis))})." if dis else ""
        matched.append(
            "- `teammode` (Attach Native `agy` Teamwork / Swarm + OmO): Run ON TOP OF Antigravity's native team harness"
            f"{_builtin_refs('teammode')} — optimize workers/verifiers around user's active model (`{act_lbl}`).{dis_note} "
            'Dispatch native **`teamwork`** via `invoke_subagent(TypeName="teamwork", Role="Teamwork Coordinator", Prompt=...)`, '
            "native **`swarm`** tool (`swarm` + shared board + `@verifier`) when `/swarm` is invoked or active, "
            'or parallel `invoke_subagent(..., Workspace="branch"|"share")` + active usable `hc` child lanes + ONE active `gate-reviewer`.'
        )
    if "review" in low and "work" in low and prd.get_pattern("REVIEW_WORK_RE").search(cleaned):
        matched.append(f"- `review-work`: Run manual surface QA on native `/diff` & `/browser` (or `omo-bundle_bsk`) first, then spawn ONE `gate-reviewer` (`Model=\"pro\"`).{_hc()}")
    if "visual" in low and "qa" in low and prd.get_pattern("VISUAL_QA_RE").search(cleaned):
        matched.append("- `visual-qa`: Attach to native `/browser` (DevTools traces/screenshots) and pair with standalone MIT `omo-bundle_bsk` (`focused: false`, `bsk_assist`) and `multimodal-looker`.")
    if "web" in low and "reader" in low and prd.get_pattern("WEB_READER_RE").search(cleaned):
        matched.append("- `web-reader`: Use layered ToS-safe fetching (`search_web` -> public APIs/`yt-dlp`/Jina -> native `/browser` or `browser` + `bsk_assist`).")
    if ("palace" in low or "팰리스" in cleaned) and prd.get_pattern("MEMORY_PALACE_RE").search(cleaned):
        matched.append(f"- `memory-palace`: Render self-contained HTML Memory Palace via `{_py_cmd('palace_diff_render.py', '--mode palace --open')}`.")
    if "ultimate" in low and "brows" in low and prd.get_pattern("ULTIMATE_BROWSER_RE").search(cleaned):
        matched.append("- `ultimate-browser` / `ultimate-browsing`: Use `browser` + `bsk_assist` or `web-reader` for permitted access. Original upstream execution is disabled in AGY and hc workers; stop at access denials, anti-bot gates, or CAPTCHA.")
    if _has_any(low, ("browser", "bsk")) or "브라우저" in cleaned:
        if prd.get_pattern("BROWSER_RE").search(cleaned):
            matched.append("- `browser`: Attach to native `/browser` and pair with standalone MIT `omo-bundle_bsk` (`focused: false`, `bsk_assist` human handoff; no cloak/CAPTCHA bypass or cookie extraction) for signed-in browser tabs & interactive QA.")
    if has_ulw_family and _has_mass_compound(cleaned):
        matched.append(
            f'- `agy-dag` (`mass-ulw`): Attach to native `run_workflow`{_builtin_refs("agy-dag")} and layer `dag_store.py` `DagCache` + OmO category routing on top.{_hc()}'
        )
    if _has_any(low, ("relay", "bunshin", "mesh", "fleet", "other")) and prd.get_pattern("OMO_RELAY_RE").search(cleaned):
        matched.append(
            "- `omo-relay-native`: Use `omo-native_relay` MCP (`relay_list_machines`, `relay_shell`, `relay_fanout`, `relay_thread_*`) over `hc`."
        )
    if _has_any(low, ("visualize", "show_html_page", "desktop_html_preview")) and prd.get_pattern("VISUALIZE_RE").search(cleaned):
        matched.append(
            f'- `omo-native_visualize`: Attach to native `generative_ui`{_builtin_refs("visualize")} (Antigravity App inline/side-panel widgets) and pair with `omo-native_visualize` MCP (`visualize_lint`, `visualize_render`, `visualize_open`) for self-contained offline CLI/HTML previews.'
        )
    if _has_any(low, ("cross", "hc", "herdr", "doriterm", "codex", "claude")) or "코덱스" in cleaned or "클로드" in cleaned:
        if prd.get_pattern("CROSS_AGENT_RE").search(cleaned):
            import agy_omo_config  # noqa: PLC0415

            dis = agy_omo_config.get_disabled_harnesses(cwd=cwd)
            active_subs = [s for h, s in (("codex", "codex-worker"), ("codex", "codex-reviewer"), ("claude", "claude-worker"), ("claude", "claude-reviewer")) if h not in dis]
            sub_hint = " | ".join(f'"{s}"' for s in active_subs) or '"omo-native-gate-reviewer"'
            if shutil.which("hc"):
                matched.append(
                    "- `cross-agent` (**HC-NATIVE LANE MODE**): `hc` is installed — honor active `routing_strategy` & `disabled_harnesses`, running active external harnesses strictly as interactive "
                    f"`hc` child lanes (`hc_launch`/`hc_wait`/`hc_send`/`hc_kill` or `omo-native_agents run`), NEVER `claude -p` or `codex exec`. Active wrappers: `invoke_subagent(TypeName={sub_hint})`."
                )
            else:
                matched.append(
                    f"- `cross-agent`: Delegate active external lanes via `omo-native_agents` (`discover`, `run`) or `invoke_subagent(TypeName={sub_hint})`."
                )

    if not matched:
        return None
    return f"[omo-native router] Active session `{conv_id}`:\n" + "\n".join(matched)


def extract_active_keywords(last_input: str, cwd: Optional[str] = None) -> List[str]:
    """Return ordered unique uppercase OmO mode/skill keywords found in `last_input`."""
    if not last_input or not last_input.strip():
        return []
    cleaned = sanitize_prompt_for_triggers(last_input)
    low = prd.fold_for_prefilter(cleaned)
    has_ulw_family = _has_any(low, ("ulw", "ultrawork", "mulw", "meth"))
    bare_ulw_text = strip_compound_ulw(cleaned) if (has_ulw_family or "마법" in cleaned) else cleaned
    found: List[str] = []
    if (
        has_ulw_family
        and prd.get_pattern("ULW_RE").search(bare_ulw_text)
        and not omo_config.is_keyword_disabled("ultrawork", cwd=cwd)
        and not omo_config.is_hook_disabled("ultrawork", cwd=cwd)
    ):
        found.append("ULTRAWORK" if ("ultrawork" in low and prd.get_pattern("ULTRAWORK_WORD_RE").search(bare_ulw_text)) else "ULW")
    if has_ulw_family and _has_mass_compound(cleaned) and "MASS-ULW" not in found:
        found.append("MASS-ULW")
    for needles, pat_name, label in (
        (("ulw", "마법"), "ULW_CHEAT_RE", "ULW-CHEAT"),
        (("loop",), "ULW_LOOP_RE", "ULW-LOOP"),
        (("plan",), "ULW_PLAN_RE", "ULW-PLAN"),
        (("exec",), "ULW_EXEC_RE", "ULW-EXECUTE"),
        (("research",), "ULW_RESEARCH_RE", "ULW-RESEARCH"),
        (("hyper",), "HYPERPLAN_RE", "HYPERPLAN"),
        (("review",), "REVIEW_WORK_RE", "REVIEW-WORK"),
        (("visual",), "VISUAL_QA_RE", "VISUAL-QA"),
        (("reader",), "WEB_READER_RE", "WEB-READER"),
        (("palace", "팰리스"), "MEMORY_PALACE_RE", "PALACE"),
        (("browser", "bsk", "브라우저"), "BROWSER_RE", "BROWSER"),
        (("relay", "bunshin", "mesh", "fleet", "other"), "OMO_RELAY_RE", "OMO-RELAY"),
        (("visualize", "show_html_page", "desktop_html_preview"), "VISUALIZE_RE", "VISUALIZE"),
        (("team", "팀"), "TEAMMODE_RE", "TEAMMODE"),
    ):
        if _has_any(low, needles) and prd.get_pattern(pat_name).search(cleaned) and label not in found:
            found.append(label)
    for cmd_name in extract_routed_slash_commands(last_input):
        if cmd_name in HIGHLIGHT_SLASH and cmd_name.upper() not in found:
            found.append(cmd_name.upper())
    return found[:4]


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
        hook_state.write_turn_state(conv_id, "ultrawork_armed", {"armed": False, "convId": conv_id})
    armed = bool((hook_state.read_turn_state(conv_id, "ultrawork_armed") or {}).get("armed"))
    ulw_on = loop_state == "running" or armed
    if kws:
        eff = list(kws) + (["ULTRAWORK"] if (ulw_on and not explicit_ulw) else [])
    else:
        eff = ["ULTRAWORK"] if ulw_on else []
    compound_mode = "mass-ulw-loop" if ("MASS-ULW" in eff and "ULW-LOOP" in eff) else ""
    payload = {"keywords": ",".join(eff), "items": list(eff), "armed": bool(ulw_on), "goal_loop": loop_state, "compound_mode": compound_mode, "ts": time.time(), "convId": conv_id, "cwd": cwd}
    try:
        hook_state.write_turn_state(conv_id, "active_keyword", payload)
    except OSError as exc:
        sys.stderr.write(f"warning: active keyword persist skipped: {exc}\n")
    if kws:
        return "🌈 " + " · ".join(f"**{k}**" for k in kws) + " mode active"
    return None
