#!/usr/bin/env python3
"""SessionStart hook for `omo-native`: `.omo/` resume, agent-matrix, update checks, and `/init-deep`."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from typing import Final, List, Optional, Tuple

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


def _read_cached_latest(cache_path: str) -> Optional[str]:
    try:
        with open(cache_path, encoding="utf-8") as f:
            data = json.load(f)
        ver = data.get("latest_version") if isinstance(data, dict) else None
        return ver.strip() if isinstance(ver, str) and ver.strip() else None
    except (OSError, json.JSONDecodeError):
        return None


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
    omo_desc = f"installed ({omo.get('version')})" if omo.get("usable") else ("not installed (lite profile)" if _is_lite_profile() else "MISSING (omo.dev required)")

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
        f"[omo-native agent-matrix] Detected external agent readiness on this machine:\n- omo.dev (`omo-ai`): {omo_desc}\n"
        f"- `codex`: {codex_desc}\n- `claude`: {claude_desc}\n- `agy` 3P Claude fallback: {agy_desc}\n- `hc`: {hc_desc}\n"
        + hc_default_line + policy_line
    )


def _run_tool_updates_check() -> Tuple[str, bool]:
    try:
        import tool_updates  # noqa: PLC0415

        return tool_updates.format_session_start_message(tool_updates.check_all(timeout=_net_timeout()), _script_cmd)
    except (ImportError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.stderr.write(f"[omo-native] tool updates check skipped: {exc}\n"); return "", False


def _run_plugin_self_update_check() -> str:
    try:
        import plugin_self_update  # noqa: PLC0415

        return plugin_self_update.format_session_start_update(timeout=_net_timeout())
    except (ImportError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.stderr.write(f"[omo-native] plugin self-update check skipped: {exc}\n"); return ""


def _run_omo_startup_check(skip_omo_upgrade_prompt: bool = False) -> str:
    try:
        import omo_sync  # noqa: PLC0415

        latest_ver = _read_cached_latest(omo_sync.CACHE_PATH)
        audit = omo_sync.audit_adapters(latest_version=latest_ver)
    except (ImportError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.stderr.write(f"[omo-native] omo startup audit skipped: {exc}\n"); return ""
    try: omo_sync.write_cache(audit, latest_ver)
    except OSError as exc: sys.stderr.write(f"[omo-native] warning: failed to update omo-sync cache: {exc}\n")

    installed_ver = audit.get("installed_version")
    upgrade_cmd, sync_cmd, check_cmd = _script_cmd("omo_sync.py", "--upgrade"), _script_cmd("omo_sync.py", "--sync"), _script_cmd("omo_sync.py", "--check")
    if not installed_ver:
        if _is_lite_profile():
            return ""
        return (
            "[omo-native omo-required] `omo.dev` (`omo-ai`) is NOT installed on this machine, and this plugin suite depends on `omo-ai`.\n"
            f"- In an interactive session, inform the user and use `ask_question` to ask whether to install `omo.dev` (`bun add -g omo-ai`) and run `{sync_cmd}` right now."
        )

    alerts: List[str] = []
    needs_upgrade = False if skip_omo_upgrade_prompt else bool(latest_ver and installed_ver != latest_ver)
    if needs_upgrade:
        alerts.append(f"`omo-ai` update available ({installed_ver} -> {latest_ver})")
    if not audit.get("engine_matches_omo"):
        eng_ver = audit.get("engine_version") or "missing"
        alerts.append(f"`senpi-desktop-engine` ({eng_ver}) trails `omo-ai` ({installed_ver})")

    drift_keys = ("broken_adapters", "new_runtimes", "removed_runtimes", "unlinked_skills", "stale_linked_skills", "missing_agents", "drifted_agents", "frontmatter_errors", "unclassified_extensions")
    drift_details = [f"{k}=" + ",".join(str(x) for x in audit[k]) for k in drift_keys if isinstance(audit.get(k), list) and audit[k]]
    if drift_details: alerts.append("adapter drift (" + "; ".join(drift_details) + ")")
    if not alerts: return ""

    summary = "; ".join(alerts)
    if needs_upgrade:
        return (
            f"[omo-native omo-update-prompt] Startup check detected: {summary}.\n"
            "ACTION REQUIRED (interactive sessions — skip only if running headless `-p` without user interaction): "
            "Before or alongside starting the user's request on this first turn, call `ask_question` to ask whether to auto-update OmO now with these options:\n"
            f"1. `(Recommended) 이 머신 + 연결된 hc 전체 머신 OmO 자동 업데이트 및 플릿 배포` -> run `{upgrade_cmd}`\n"
            f"2. `지금 이 머신만 OmO 업데이트 (hc 플릿 제외)` -> run `{upgrade_cmd} --no-fleet`\n"
            "3. `이번 세션은 건너뛰기` -> proceed without updating.\n"
            "If the user approves, run the selected command via `run_command` and report the resulting version."
        )
    return (
        f"[omo-native omo-update-prompt] Startup check detected: {summary}.\n"
        f"In an interactive session, use `ask_question` to offer running `{sync_cmd}` (or `{check_cmd}`) to align adapters/desktop-engine now."
    )


def main() -> None:
    """Read SessionStart JSON payload from stdin and emit merged system instructions."""
    t0 = time.monotonic()
    hook_state.configure_stdio()
    try: _run_session_start(t0)
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        import plugin_error_log as pel  # noqa: PLC0415

        pel.log_event("hook_session_start", "hook_exception", str(exc), exc=exc, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        sys.stderr.write(f"[omo-native] hook_session_start error: {exc}\n"); print("{}")


def _run_session_start(t0: float) -> None:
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
    tpath = str(payload.get("transcriptPath") or "").strip() or (os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "brain", conv_id, ".system_generated", "logs", "transcript.jsonl") if conv_id != "default" else "")
    if tpath and os.path.isfile(tpath) and not omo_config.is_hook_disabled("stale-restart-guard", cwd=first_root):
        import stale_restart_guard as srg  # noqa: PLC0415
        stale_hit = srg.detect_stale_server_restart(tpath, fresh_session_start=True)
        if stale_hit is not None:
            srg.activate_guard(conv_id, stale_hit)
            print("{}"); return

    surface = dori_handshake.detect_surface(payload)
    interactive, messages = bool(surface["isInteractive"]), []
    if surface["isDoriLane"]:
        messages.append(
            f"[omo-native dori-lane] Managed Dori lane `{surface['doriLaneKey']}` active (`host={surface['hostId']}`): "
            "interactive `ask_question` startup nags suppressed; `.omo/ulw-loop/<session>/dori-receipt.json` auto-emits on evidence/checkpoint."
        )
    cfg_notice = omo_config_audit.format_startup_config_notice(cwd=first_root)
    if cfg_notice: messages.append(cfg_notice)
    if roots:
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

    matrix_msg = "" if (_budget_left(t0) < 1.0 or omo_config.is_hook_disabled("agent-matrix", cwd=first_root)) else _build_agent_matrix_message()
    if matrix_msg: messages.append(matrix_msg)
    covers_omo = False
    if interactive and _budget_left(t0) >= 1.5 and not omo_config.is_hook_disabled("tool-updates", cwd=first_root):
        updates_msg, covers_omo = _run_tool_updates_check()
        if updates_msg: messages.append(updates_msg)
    plugin_msg = "" if (not interactive or _budget_left(t0) < 1.2 or omo_config.is_hook_disabled("plugin-auto-update", cwd=first_root)) else _run_plugin_self_update_check()
    if plugin_msg: messages.append(plugin_msg)
    omo_msg = "" if (not interactive or _budget_left(t0) < 1.0 or omo_config.is_hook_disabled("omo-update-check", cwd=first_root)) else _run_omo_startup_check(skip_omo_upgrade_prompt=covers_omo)
    if omo_msg: messages.append(omo_msg)

    elapsed = (time.monotonic() - t0) * 1000.0
    if elapsed >= 3000.0:
        import plugin_error_log as pel  # noqa: PLC0415

        pel.log_slow("hook_session_start", elapsed, 3000.0)
    print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(messages)}}]}, ensure_ascii=False) if messages else "{}")


if __name__ == "__main__":
    main()
