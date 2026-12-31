#!/usr/bin/env python3
"""SessionStart hook for `omo-native`: `.omo/` resume, agent-matrix, update checks, and `/init-deep`."""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import time
from typing import Final, List, Mapping

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT: Final[str] = os.path.dirname(SCRIPT_DIR)
IS_WIN: Final[bool] = os.name == "nt"
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import dori_handshake  # noqa: E402
import hook_state  # noqa: E402
import omo_config  # noqa: E402
import omo_config_audit  # noqa: E402
import omo_state_resume as resume  # noqa: E402

SESSION_BUDGET_SEC: float = 5.0 if IS_WIN else 8.0
EVIDENCE_PRUNE_INTERVAL_SEC: Final[float] = 12 * 3600.0


def _maybe_run_evidence_retention(roots: List[str]) -> bool:
    marker = os.path.join(hook_state.SURFACE_BASE, ".evidence-prune", f"{hook_state.path_hash16(roots[0])}.ts")
    try: recent = (time.time() - os.path.getmtime(marker)) < EVIDENCE_PRUNE_INTERVAL_SEC
    except OSError: recent = False
    if recent: return False
    import evidence_retention  # noqa: PLC0415

    evidence_retention.run_session_start(roots)
    try: hook_state.atomic_write_text(marker, str(int(time.time())))
    except OSError as exc: sys.stderr.write(f"[omo-native] warning: evidence marker write skipped: {exc}\n")
    return True


def _budget_left(t0: float) -> float:
    raw = os.environ.get("OMO_SESSION_START_BUDGET_SEC", "").strip()
    try:
        budget = float(raw) if raw else SESSION_BUDGET_SEC
    except ValueError:
        budget = SESSION_BUDGET_SEC
    return budget - (time.monotonic() - t0)


def _net_timeout() -> float:
    return 0.8 if IS_WIN else 1.5


def _is_lite_profile() -> bool:
    for p in (os.path.join(PLUGIN_ROOT, ".install-profile.json"), os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "omo-native", ".install-profile.json")):
        if not os.path.isfile(p): continue
        try:
            with open(p, encoding="utf-8") as f: data = json.load(f)
            return isinstance(data, dict) and str(data.get("profile") or "").strip().lower() == "lite"
        except (OSError, json.JSONDecodeError): continue
    return False


def _script_cmd(script_name: str, args: str = "") -> str:
    suffix = f" {args}" if args else ""
    return f'python -X utf8 -I "%USERPROFILE%\\.gemini\\config\\plugins\\omo-native\\scripts\\{script_name}"{suffix}' if IS_WIN else f"python3 -I ~/.gemini/config/plugins/omo-native/scripts/{script_name}{suffix}"


def _build_agent_matrix_message() -> str:
    try:
        import external_agents as ea

        harnesses = ea.probe_harnesses(live_check=False)
    except (ImportError, OSError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"[omo-native] agent-matrix probe skipped: {exc}\n")
        return ""

    omo = harnesses.get("omo") or {}
    codex = harnesses.get("codex") or {}
    claude = harnesses.get("claude") or {}
    agy = harnesses.get("agy") or {}
    hc = harnesses.get("hc") or {}

    codex_models = codex.get("models")
    m = codex_models if isinstance(codex_models, dict) else {}
    codex_desc = f"usable ({m.get('astra', '?')}, {m.get('sol', '?')}, {m.get('luna', '?')})" if codex.get("usable") else f"unavailable ({codex.get('reason') or 'missing'})"
    claude_desc = "usable (opus/sonnet/haiku)" if claude.get("usable") else f"unavailable ({claude.get('reason') or 'missing'})"
    agy_desc = "usable (3P Claude quota: claude-opus-5-5-*, claude-sonnet-5-5-*)" if agy.get("usable") else f"unavailable ({agy.get('reason') or 'missing'})"
    templates = hc.get("templates")
    t_count = len(templates) if isinstance(templates, list) else 0
    hc_default_line = ""
    if hc.get("usable"):
        import agy_omo_config

        hc_disabled = os.environ.get("OMO_DISABLE_HC_LANES", "").strip() == "1"
        strat = agy_omo_config.get_routing_strategy()
        if hc_disabled:
            hc_desc = f"available ({t_count} templates) — disabled by OMO_DISABLE_HC_LANES=1 (direct CLI mode)"
        elif strat == "agy-native-first":
            hc_desc = f"usable ({t_count} templates) — AGY-FIRST ACTIVE (`hc` available for selective cross-model / multi-machine lanes; NEVER `claude -p` / `codex exec`)"
            hc_default_line = "\n[omo-native agy-first] Prefer native delegation; respect configured external routes."
        elif strat == "omo-hybrid":
            hc_desc = f"usable ({t_count} templates) — OMO-HYBRID ACTIVE (interactive `hc` Codex lanes for GPT-frontier & cross-model gates + exact AGY Carbon/Neon subagents; NEVER `claude -p` / `codex exec`)"
            hc_default_line = "\n[omo-native omo-hybrid] Follow `[omo-native dispatch]`: dispatch GPT-frontier & independent reviews via `omo-native_agents.run` (`hc` Codex) and AGY roles via exact `Model`-pinned `invoke_subagent`."
        else:
            hc_desc = f"usable ({t_count} templates) — HC-DEFAULT ORCHESTRATION ACTIVE (NEVER `claude -p` / `codex exec`)"
            hc_default_line = "\n[omo-native hc-default] Use interactive hc lanes for external routes."
    else:
        hc_desc = "unavailable (direct CLI fallback)"
    omo_desc = f"installed ({omo.get('version')}) [optional]" if omo.get("installed") else ("not installed (lite profile)" if _is_lite_profile() else "not installed (optional, standalone)")

    policy_line = ""
    try:
        import quota_allocator

        policy_line = quota_allocator.format_policy_and_quota_block()
        policy_line += "\n[omo-native dispatch] Keep agy as Orchestrator. Choose by task, then use the indicated tool with a scoped prompt. Native Model is a tier, not a guaranteed backend. Refresh via omo-native_agents.route after changes; never bypass unavailable routes."
        for category, route in ea.routing_table(ea.agent_routing.readiness(harnesses)).items():
            call, model, tier = route.get("dispatch"), route.get("resolvedModel") or "", route.get("resolvedServiceTier") or ""
            label = model if re.fullmatch(r"[\w./:-]{1,128}", model) else "configured"
            if tier in ("fast", "priority"):
                label = f"{label}:{tier}"
            target = f"{call} [{route.get('harness')}/{label}]" if call else "unavailable"
            policy_line += f"\n- {category}: {target}"
    except (ImportError, OSError):
        policy_line = ""

    return (
        f"[omo-native agent-matrix] Detected external agent readiness on this machine:\n- omo.dev (`omo-ai`, optional): {omo_desc}\n"
        f"- `codex`: {codex_desc}\n- `claude`: {claude_desc}\n- `agy` 3P Claude fallback: {agy_desc}\n- `hc`: {hc_desc}\n"
        + hc_default_line + policy_line
    )


def _run_tool_updates_check() -> str:
    try:
        import tool_updates  # noqa: PLC0415

        res = tool_updates.format_session_start_message(tool_updates.check_all(timeout=_net_timeout()), _script_cmd)
        return str(res[0]) if isinstance(res, tuple) else str(res)
    except (ImportError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.stderr.write(f"[omo-native] tool updates check skipped: {exc}\n"); return ""


_PLUGIN_UPDATE_TIMEOUT: float = 0.0


def _run_plugin_self_update_check() -> str:
    try:
        import plugin_self_update  # noqa: PLC0415

        to = _PLUGIN_UPDATE_TIMEOUT if _PLUGIN_UPDATE_TIMEOUT > 0 else _net_timeout()
        return plugin_self_update.format_session_start_update(timeout=to)
    except (ImportError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.stderr.write(f"[omo-native] plugin self-update check skipped: {exc}\n"); return ""


def main() -> None:
    """Read SessionStart JSON payload from stdin and emit merged system instructions."""
    t0 = time.monotonic()
    hook_state.configure_stdio()
    try: _run_session_start(t0)
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        import plugin_error_log as pel  # noqa: PLC0415

        pel.log_event("hook_session_start", "hook_exception", str(exc), exc=exc, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        sys.stderr.write(f"[omo-native] hook_session_start error: {exc}\n"); print("{}")


def _is_subagent(payload: Mapping[str, object]) -> bool:  # noqa: OBJECT_OK
    fn = getattr(dori_handshake, "is_subagent_session", None)
    if callable(fn) and fn(payload):
        return True
    return bool(
        payload.get("isSubagent") is True
        or str(payload.get("parentConversationId") or "").strip()
        or payload.get("nonInteractive") is True
        or os.environ.get("OMO_SUBAGENT", "").strip() == "1"
    )


def _run_session_start(t0: float) -> None:
    now_m = time.monotonic()
    try:
        t0_f = None if (isinstance(t0, bool) or not isinstance(t0, (int, float))) else float(t0)
    except (OverflowError, ValueError):
        t0_f = None
    t0 = t0_f if (t0_f is not None and math.isfinite(t0_f) and 0.0 < t0_f <= now_m) else now_m
    try: payload = json.load(sys.stdin)
    except (OSError, json.JSONDecodeError): print("{}"); return

    conv_id = str(payload.get("conversationId") or "default").strip() or "default"
    sp = resume.hook_state_path(conv_id)
    state = resume.load_hook_state(sp)
    state["sessionStartInjected"], state["lastParentPid"], state["lastBundleDigest"], state["freshSessionStartTs"] = True, os.getppid(), resume.compute_bundle_digest(PLUGIN_ROOT), int(time.time())
    try: resume.save_hook_state(sp, state)
    except OSError as exc: sys.stderr.write(f"[omo-native] warning: failed to save hook state: {exc}\n")

    roots = resume.candidate_roots(payload)
    first_root = roots[0] if roots else None
    surface = dori_handshake.detect_surface(payload)
    is_sub = _is_subagent(payload)
    if IS_WIN: dori_handshake.maybe_refresh_win_statusline_caches()
    interactive, messages = bool(surface["isInteractive"]) and not is_sub, []
    if not is_sub and not omo_config.is_hook_disabled("render-policy", cwd=first_root):
        try:
            __import__("agy_render_policy").reconcile_agy_settings()
        except (ImportError, OSError, ValueError):
            pass
    if interactive and not omo_config.is_hook_disabled("hc-orphan-prune", cwd=first_root):
        import hc_lifecycle  # noqa: PLC0415

        hc_lifecycle.spawn_background_orphan_prune()
    if surface["isDoriLane"] and not is_sub:
        messages.append(
            f"[omo-native dori-lane] Managed Dori lane `{surface['doriLaneKey']}` active (`host={surface['hostId']}`): "
            "interactive `ask_question` startup nags suppressed; `.omo/ulw-loop/<session>/dori-receipt.json` auto-emits on evidence/checkpoint."
        )
    if not is_sub:
        cfg_notice = omo_config_audit.format_startup_config_notice(cwd=first_root)
        if cfg_notice: messages.append(cfg_notice)
    if roots and not is_sub:
        if not omo_config.is_hook_disabled("session-resume", cwd=first_root):
            import todo_resume  # noqa: PLC0415

            resume_msg = resume.render_session_start_message(resume.collect_resume_snapshot(roots, conv_id), conv_id)
            if resume_msg: messages.append(resume_msg)
            prev_todos = todo_resume.load_interrupted_cwd_todos(roots[0], conv_id)
            if prev_todos:
                items_txt = "\n".join(f"- [{t['status']}] {t['title']}" for t in prev_todos["items"][:6])
                messages.append(
                    f"[omo-native interrupted-todos] Previous session `{prev_todos['convId']}` in this workspace left "
                    f"{prev_todos['count']} unfinished step(s) in `update_steps`:\n{items_txt}\n"
                    f"Run `agy-omo -r {prev_todos['convId']}` to resume that exact conversation, or continue those steps here if appropriate."
                )
        if _budget_left(t0) >= 1.5:
            _maybe_run_evidence_retention(roots)
        if interactive and _budget_left(t0) >= 1.5 and not omo_config.is_hook_disabled("init-deep-advisor", cwd=first_root):
            import init_deep_advisor  # noqa: PLC0415

            if init_deep_advisor.is_interactive_session(payload):
                advisor_msg = init_deep_advisor.should_advise(roots, mark_proposed=False, require_confirmed=True)
                if advisor_msg: messages.append(advisor_msg)

    if interactive and _budget_left(t0) >= 1.2 and not omo_config.is_hook_disabled("model-mode-advisor", cwd=first_root):
        import omo_session_sync as oss  # noqa: PLC0415

        model_adv = oss.format_session_model_advisor(cwd=first_root, is_win=IS_WIN)
        if model_adv:
            messages.append(model_adv); state["modelAdvisorInjected"] = True; resume.save_hook_state(sp, state)

    matrix_msg = "" if (is_sub or _budget_left(t0) < 1.0 or omo_config.is_hook_disabled("agent-matrix", cwd=first_root)) else _build_agent_matrix_message()
    if matrix_msg: messages.append(matrix_msg)
    global _PLUGIN_UPDATE_TIMEOUT
    rem_b = _budget_left(t0)
    _PLUGIN_UPDATE_TIMEOUT = min(_net_timeout(), max(0.25, rem_b - 0.1))
    plugin_msg = "" if (is_sub or rem_b < 0.5 or omo_config.is_hook_disabled("plugin-auto-update", cwd=first_root)) else _run_plugin_self_update_check()
    if plugin_msg: messages.append(plugin_msg)
    if interactive and _budget_left(t0) >= 1.5 and not omo_config.is_hook_disabled("tool-updates", cwd=first_root):
        updates_msg = _run_tool_updates_check()
        if updates_msg: messages.append(updates_msg)
    if interactive and not omo_config.is_hook_disabled("upstream-adapt", cwd=first_root):
        up_msg = __import__("omo_upstream_adapter").format_session_start_notice()
        if up_msg: messages.append(up_msg)

    elapsed = (time.monotonic() - t0) * 1000.0
    if elapsed >= 3000.0:
        import plugin_error_log as pel  # noqa: PLC0415

        pel.log_slow("hook_session_start", elapsed, 3000.0)
    print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(messages)}}]}, ensure_ascii=False) if messages else "{}")


if __name__ == "__main__":
    main()
