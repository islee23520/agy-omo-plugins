#!/usr/bin/env python3
"""PreInvocation hook for `omo-native`:
1. Explicit `/reload` & automatic bundle digest hot-reload.
2. Compaction & `agy -r` session-resume detection for `.omo/` state.
3. Advisory queue drain from lock-free PostToolUse state.
4. `omo.dev` slash-command / keyword router (`prompt_router.py`) + `/<skill>`/`$<skill>` mount (`skill_resolver.py`).
"""
from __future__ import annotations

import hashlib, json, os, re, sys  # noqa: E401
from typing import Callable, Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT: Final[str] = os.path.dirname(SCRIPT_DIR)
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import omo_config  # noqa: E402
import omo_state_resume as resume  # noqa: E402
import transcript_scan  # noqa: E402

RELOAD_RE: Final[re.Pattern[str]] = re.compile(r"^\s*/reload(?:\s+(.*))?$", re.IGNORECASE)
RawVal = Union[str, int, bool, List[str], Dict[str, str]]
InjectStep = Dict[str, Dict[str, Union[str, Dict[str, str]]]]
_detect_compaction = transcript_scan.detect_compaction
_STRAT_RESUME_MSGS: Final[Dict[str, str]] = {
    "agy-native-first": "[omo-native agy-first] Native `agy` orchestration (`invoke_subagent`, `run_workflow`, and `swarm` when active/requested) remains primary; use interactive `hc` lanes (`omo-native_agents` / `omo-native_relay`) selectively for configured external or cross-machine routes (NEVER `-p`/`codex exec`).",
    "omo-hybrid": "[omo-native omo-hybrid] OmO-philosophy hybrid routing active: follow `[omo-native dispatch]` — use interactive `hc` Codex lanes (`omo-native_agents`) for GPT-frontier & cross-model reviews, and exact `Model`-pinned native `agy` subagents for AGY roles (NEVER `-p`/`codex exec` or weak Helium fallback).",
}
_DEFAULT_HC_RESUME_MSG: Final[str] = "[omo-native hc-default] Always-on `hc` orchestration remains active: delegate coding/debug/research/review/QA work via `omo-native_agents` (`run`/`hc_launch`/`hc_wait`/`hc_send`/`hc_kill`) & `omo-native_relay` (NEVER `-p`/`codex exec`)."


def find_binary(name: str) -> Optional[str]:
    """Lazily resolve an external CLI binary via `harness_probe` without cold-start import cost."""
    from harness_probe import find_binary as _probe_find_binary  # noqa: PLC0415

    return _probe_find_binary(name)


def _read_rules() -> str:
    try:
        with open(os.path.join(PLUGIN_ROOT, "rules", "AGENTS.md"), "r", encoding="utf-8", errors="ignore") as f: return f.read().strip()
    except OSError: return ""


def _bundle_inventory() -> Tuple[str, List[str], List[str], List[str]]:
    plugin = resume._read_json(os.path.join(PLUGIN_ROOT, "plugin.json")) or {}
    mcp = resume._read_json(os.path.join(PLUGIN_ROOT, "mcp_config.json")) or {}
    sdir, adir = os.path.join(PLUGIN_ROOT, "skills"), os.path.join(PLUGIN_ROOT, "agents")
    skills = sorted(d for d in (os.listdir(sdir) if os.path.isdir(sdir) else []) if os.path.isfile(os.path.join(sdir, d, "SKILL.md")))
    agents = sorted(os.path.splitext(f)[0] for f in (os.listdir(adir) if os.path.isdir(adir) else []) if f.endswith(".md"))
    servers = mcp.get("mcpServers")
    return str(plugin.get("version") or "unknown"), skills, agents, (sorted(servers.keys()) if isinstance(servers, dict) else [])


def _config_stat_sig() -> str:
    agy_env = os.environ.get("AGY_OMO_CONFIG_PATH", "").strip()
    agy_p = os.path.expanduser(agy_env) if agy_env else os.path.join(omo_config.omo_home(), "agy-omo.jsonc")
    set_p = os.environ.get("OMO_AGY_SETTINGS_PATH", "").strip() or os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "settings.json")
    return "|".join(f"{p}:{resume._stat_tok(p)}" for p in (agy_p, omo_config.config_path(), set_p))


def _reload_mode(arg_text: Optional[str]) -> str:
    arg = (arg_text or "").strip().lower()
    return "fleet" if "fleet" in arg else ("lanes" if ("lane" in arg or "all" in arg) else "default")


def _handle_reload(
    payload: Dict[str, RawVal], state: Dict[str, RawVal], info: Tuple[str, str, str, Optional[int]]
) -> Tuple[bool, bool, Optional[str]]:
    last_input, prompt_hash, cur_digest, user_step = info
    m = RELOAD_RE.match(last_input) if last_input.strip() else None
    if not m: return False, False, None
    inv_num = payload.get("invocationNum")
    if user_step is not None:
        turn_key, same_turn = f"reload:u:{user_step}:{prompt_hash}", state.get("lastReloadKey") == f"reload:u:{user_step}:{prompt_hash}"
    else:
        turn_key = f"reload:{payload.get('initialNumSteps', '')}:{prompt_hash}"
        same_turn = (isinstance(inv_num, int) and inv_num >= 1 and state.get("lastReloadHash") == prompt_hash) or (inv_num is None and state.get("lastReloadKey") == turn_key)
    if same_turn: return True, False, None
    state["lastReloadKey"], state["lastReloadHash"], state["lastBundleDigest"] = turn_key, prompt_hash, cur_digest
    version, skills, agents, mcps = _bundle_inventory()
    rules_text = _read_rules()
    header = f"[omo-native /reload] Reloaded bundle v{version} (digest {cur_digest}, mode: {_reload_mode(m.group(1))}).\n- Skills ({len(skills)}): {', '.join(skills)}\n- Agents ({len(agents)}): {', '.join(agents)}\n- MCP servers ({len(mcps)}): {', '.join(mcps)}\n- Follow `reload` skill (`~/.gemini/config/plugins/omo-native/skills/reload/SKILL.md`) for this mode."
    return True, True, (f"{header}\n\n{rules_text}" if rules_text else header)


def process_pre_invoke(
    payload: Dict[str, RawVal],
    pending_nested_out: Optional[List[str]] = None,
    pending_advisories_out: Optional[List[Tuple[str, str]]] = None,
    pending_recall_acks_out: Optional[List[Callable[..., None]]] = None,
) -> Dict[str, List[InjectStep]]:
    """Build injected system messages for PreInvocation (avoiding agy 1.5.25 metadata map panic)."""
    raw_conv_id = str(payload.get("conversationId") or "").strip()
    conv_id, last_input = (raw_conv_id or "default"), str(payload.get("lastUserInput") or "")
    sp = resume.hook_state_path(conv_id)
    state, messages = resume.load_hook_state(sp), []

    roots = resume.candidate_roots(payload)
    mem_cwd = str(payload.get("cwd") or (roots[0] if roots else os.path.expanduser("~")))
    is_reload = bool(last_input.strip() and RELOAD_RE.match(last_input))
    cur_digest = resume.compute_bundle_digest(PLUGIN_ROOT, force=True) if is_reload else resume.compute_bundle_digest(PLUGIN_ROOT)
    prev_digest = state.get("lastBundleDigest")
    prompt_hash = hashlib.sha256(last_input.encode("utf-8")).hexdigest()[:16] if last_input.strip() else ""
    raw_steps, prev_steps = payload.get("initialNumSteps"), state.get("lastInitialNumSteps")
    initial_steps = int(raw_steps) if isinstance(raw_steps, int) else None

    transcript_path = str(payload.get("transcriptPath") or "")
    if transcript_path and not omo_config.is_hook_disabled("stale-restart-guard", cwd=mem_cwd):
        import stale_restart_guard as srg, time as _t  # noqa: E401, PLC0415
        fresh_ss = bool(initial_steps and initial_steps > 0 and state.get("freshSessionStartTs") and (_t.time() - float(state.get("freshSessionStartTs") or 0)) <= 120.0)
        stale_hit = srg.detect_stale_server_restart(transcript_path, fresh_session_start=fresh_ss, conv_id=conv_id)
        if stale_hit is not None or srg.is_guard_active(conv_id, transcript_path):
            if stale_hit is not None: srg.activate_guard(conv_id, stale_hit)
            eff_hit = stale_hit or (hook_state.read_turn_state(conv_id, "stale_restart_guard") or {"gap_sec": int(srg.DEFAULT_STALE_GAP_SEC)})
            state["lastInterruptedStep"], state["lastParentPid"], state["freshSessionStartTs"] = max(int(state.get("lastInterruptedStep") or -1), int(eff_hit.get("restart_step") or 0)), os.getppid(), 0
            try: resume.save_hook_state(sp, state)
            except OSError as exc: sys.stderr.write(f"omo-native stale-restart-guard state warning: {exc}\n")
            return {"injectSteps": [{"systemMessage": {"systemMessage": srg.format_guard_message(eff_hit)}}]}
        if state.get("freshSessionStartTs"): state["freshSessionStartTs"] = 0

    peeked_adv, seen_adv = hook_state.peek_advisories(conv_id), set()
    adv_ack_items: List[Tuple[str, str]] = [(n, h) for n, h, _ in peeked_adv]
    for _, _, adv_txt in peeked_adv:
        if adv_txt not in seen_adv: seen_adv.add(adv_txt); messages.append(adv_txt)
    dh = __import__("dori_handshake")
    is_sub, is_interactive = dh.is_subagent_session(payload), dh.is_interactive_session(payload)

    user_step = transcript_scan.latest_user_input_step(transcript_path) if last_input.strip() else None
    handled_reload, fired_reload, reload_msg = _handle_reload(payload, state, (last_input, prompt_hash, cur_digest, user_step))
    bundle_changed = False
    if reload_msg:
        messages.append(reload_msg)
    elif not handled_reload:
        if not prev_digest: state["lastBundleDigest"] = cur_digest
        elif prev_digest != cur_digest:
            state["lastBundleDigest"], bundle_changed = cur_digest, True
            if not omo_config.is_hook_disabled("hot-reload", cwd=mem_cwd):
                rules_text = _read_rules()
                messages.append(f"[omo-native hot-reload] Plugin bundle updated on disk ({prev_digest} -> {cur_digest}).")
                if rules_text: messages.append(rules_text)
    if not omo_config.is_hook_disabled("hot-reload", cwd=mem_cwd):
        cfg_stat, force_cfg = _config_stat_sig(), bool(fired_reload or bundle_changed)
        if force_cfg or not state.get("lastConfigDigest") or state.get("lastConfigStat") != cfg_stat:
            import omo_session_sync as oss  # noqa: PLC0415

            cfg_reload = oss.maybe_config_hot_reload(state, mem_cwd, force=force_cfg)
            state["lastConfigStat"] = cfg_stat
            if cfg_reload: messages.append(cfg_reload)

    tx_compacted = _detect_compaction(transcript_path, state); compacted = (isinstance(prev_steps, int) and initial_steps is not None and initial_steps < prev_steps) or tx_compacted
    import todo_resume  # noqa: PLC0415

    interrupt_reason = todo_resume.consume_interrupted_resume(conv_id, transcript_path, state)
    resumed = (not state.get("sessionStartInjected")) and initial_steps is not None and initial_steps > 0 and not state.get("resumedOnce")
    resume_reason = "compaction" if compacted else (interrupt_reason or ("session-resume" if resumed else ("reload" if fired_reload else "")))
    if resumed: state["resumedOnce"] = True
    if resume_reason == "interrupt-resume":
        import hook_stop  # noqa: PLC0415

        hook_stop.reset_turn_stop_state(conv_id)
        if hook_state.read_turn_state(conv_id, "edit_verify_state"): __import__("auto_goal_enforcer").maybe_reset_edit_verify_state(roots, conv_id)

    inv_num = payload.get("invocationNum")
    if user_step is not None:
        turn_key, is_new_turn = f"u:{user_step}:{prompt_hash}", state.get("lastTurnKey") != f"u:{user_step}:{prompt_hash}"
    else:
        turn_key = f"{initial_steps if initial_steps is not None else ''}:{prompt_hash}"
        is_new_turn = (inv_num == 0 and state.get("lastTurnKey") != turn_key) if isinstance(inv_num, int) else (state.get("lastPromptHash") != prompt_hash)

    mem_msgs: List[str] = []
    if not omo_config.is_hook_disabled("memfs-projection", cwd=mem_cwd):
        import omo_memory_bridge as mem_bridge  # noqa: PLC0415

        mem_prompt = last_input if ((is_new_turn and not handled_reload) or compacted) else ""
        mem_kw = {"is_new_turn": is_new_turn, "is_subagent": is_sub, "is_interactive": is_interactive, **({"defer_ack": pending_recall_acks_out} if pending_recall_acks_out is not None else {})}
        for drop in ((), ("defer_ack",), ("defer_ack", "is_interactive"), ("defer_ack", "is_interactive", "is_subagent", "is_new_turn")):
            try: mem_msgs = mem_bridge.collect_turn_memory(mem_cwd, conv_id, mem_prompt, state, compacted, **{k: v for k, v in mem_kw.items() if k not in drop}); break
            except TypeError: continue
        else: mem_msgs = []
        messages.extend(mem_msgs)
    if resume_reason and roots and not is_sub:
        state_msg = resume.render_compaction_resume_message(resume.collect_resume_snapshot(roots, conv_id), conv_id, resume_reason)
        if state_msg: messages.append(state_msg)
    if compacted:
        for key in ("ultrawork_armed", "todo_fanout_sent", "claim_guard", "compact_request"): hook_state.write_turn_state(conv_id, key, {})
    if resume_reason in ("compaction", "session-resume", "interrupt-resume") and not is_sub:
        todos = todo_resume.load_effective_todos(conv_id, transcript_path)
        if todos:
            t_lines = "\n".join(f"- [{t['status']}] {t['title']}" for t in todos[:8])
            hdr = f"(interrupt-resume) Previous turn was interrupted before finishing {len(todos)} step(s) from `update_steps`:\n{t_lines}\nResume and complete these remaining steps automatically without asking." if resume_reason == "interrupt-resume" else f"Unfinished steps from `update_steps` ({len(todos)} remaining):\n{t_lines}"
            messages.append(f"[omo-native todo-resume] {hdr}")
    if resume_reason in ("compaction", "session-resume") and not is_sub and os.environ.get("OMO_DISABLE_HC_LANES", "").strip() != "1" and find_binary("hc"):
        import agy_omo_config  # noqa: PLC0415

        messages.append(_STRAT_RESUME_MSGS.get(agy_omo_config.get_routing_strategy(cwd=mem_cwd), _DEFAULT_HC_RESUME_MSG))
    if initial_steps is not None and initial_steps != prev_steps: state["lastInitialNumSteps"] = initial_steps

    if last_input.strip() and not handled_reload and is_new_turn:
        import hook_stop  # noqa: PLC0415

        if os.name == "nt": __import__("dori_handshake").maybe_refresh_win_statusline_caches()
        state["lastPromptHash"], state["lastTurnKey"] = prompt_hash, turn_key
        hook_stop.reset_turn_stop_state(conv_id)
        if hook_state.read_turn_state(conv_id, "edit_verify_state"): __import__("auto_goal_enforcer").maybe_reset_edit_verify_state(roots, conv_id)
        for key in ("gh_reminded", "claim_flags", "comment_checked"): hook_state.write_turn_state(conv_id, key, {})
        if not resume_reason and roots:
            contract_msg = __import__("omo_config_audit").format_active_contract_reminder(roots, conv_id, cwd=mem_cwd)
            if contract_msg: messages.append(contract_msg)
        if roots and not state.get("initDeepAdvised") and not omo_config.is_hook_disabled("init-deep-advisor", cwd=mem_cwd):
            ida = __import__("init_deep_advisor")
            if ida.is_interactive_session(payload):
                adv_msg = ida.should_advise(roots, mark_proposed=False, require_confirmed=True)
                state["initDeepAdvised"] = True
                if adv_msg: messages.append(adv_msg)
        is_slash_lead = last_input.lstrip().startswith("/")
        if not state.get("modelAdvisorInjected") and not state.get("sessionStartInjected") and not omo_config.is_hook_disabled("model-mode-advisor", cwd=mem_cwd):
            is_orch = bool(__import__("orchestrator_ctl").ORCH_CMD_RE.match(last_input)) if is_slash_lead else False
            if not is_orch and __import__("dori_handshake").is_interactive_session(payload):
                m_adv = __import__("omo_session_sync").format_session_model_advisor(cwd=mem_cwd, is_win=(os.name == "nt"))
                state["modelAdvisorInjected"] = True
                if m_adv: messages.append(m_adv)
        if not omo_config.is_hook_disabled("skill-router", cwd=mem_cwd):
            sl_msg = (__import__("sl_instant").maybe_handle_sl_command(last_input, conv_id, mem_cwd, roots) or __import__("orchestrator_ctl").maybe_handle_orch_command(last_input, conv_id, mem_cwd) or __import__("gui_hub_ctl").maybe_handle_gui_command(last_input, conv_id, mem_cwd)) if is_slash_lead else None
            if sl_msg: messages.append(sl_msg)
            else:
                import prompt_router  # noqa: PLC0415

                messages.extend(m for m in (prompt_router.route_prompt(last_input, conv_id, cwd=mem_cwd), prompt_router.sync_active_keywords(conv_id, mem_cwd, last_input, roots)) if m)
                if "/" in last_input or "$" in last_input:
                    import skill_resolver  # noqa: PLC0415

                    mounted_map = dict(state["mountedSkills"]) if isinstance(state.get("mountedSkills"), dict) else {}
                    mount_msg, new_mounted = skill_resolver.resolve_skill_mounts(skill_resolver.MountRequest(last_input, roots, mounted_map, compacted))
                    state["mountedSkills"] = new_mounted
                    if mount_msg: messages.append(mount_msg)
                    newly_mounted = [k for k, v in new_mounted.items() if (compacted or mounted_map.get(k) != v) and not k.startswith("builtin:")]
                    if newly_mounted and not omo_config.is_hook_disabled("memfs-projection", cwd=mem_cwd): __import__("omo_memory_bridge").record_mounted_skills(mem_cwd, newly_mounted)
                elif compacted and isinstance(state.get("mountedSkills"), dict): state["mountedSkills"] = {}
        if not is_sub and (cap_adv := __import__("runtime_capability_discovery").format_pre_decision_advisory(last_input, state, cwd=mem_cwd, compacted=compacted)):
            messages.append(cap_adv)
        if not is_sub and raw_conv_id: __import__("capabilities_memory_surface").record_pre_invoke_snapshot(raw_conv_id, mem_cwd, hook_state_dict=state, reflection_triggered=any("Reflection trigger due" in m for m in mem_msgs))
    elif compacted:
        if isinstance(state.get("mountedSkills"), dict): state["mountedSkills"] = {}
        state["runtimeCapAdvised"] = []
    if not is_sub and is_interactive and not omo_config.is_hook_disabled("context-efficiency", cwd=mem_cwd) and (ctx_adv := __import__("context_efficiency").maybe_format_context_advisory(conv_id, state, compacted=compacted)):
        messages.append(ctx_adv)
    if not is_sub and is_new_turn and not omo_config.is_hook_disabled("plugin-auto-update", cwd=mem_cwd) and (upd_msg := __import__("plugin_update_ctl").maybe_background_refresh_on_turn()):
        messages.append(upd_msg)

    try: resume.save_hook_state(sp, state)
    except OSError as exc: sys.stderr.write(f"omo-native hook_pre_invoke state warning: {exc}\n")

    if adv_ack_items:
        if pending_advisories_out is not None: pending_advisories_out.extend(adv_ack_items)
        else: hook_state.ack_advisories(conv_id, adv_ack_items)
    if roots and os.path.isdir(os.path.join(hook_state.conv_dir(conv_id), "nested_q")) and not omo_config.is_hook_disabled("nested-agents-md", cwd=mem_cwd):
        nam = __import__("nested_agents_md")
        nested_msg, nested_keys = nam.prepare_for_pre_invoke(conv_id, roots)
        if nested_msg:
            messages.append(nested_msg)
            if pending_nested_out is not None: pending_nested_out.extend(nested_keys)
            else: nam.ack_delivered(conv_id, nested_keys)

    steps: List[InjectStep] = [{"systemMessage": {"systemMessage": "\n\n".join(messages)}}] if messages else []
    return {"injectSteps": steps} if steps else {}


def main() -> None:
    import time  # noqa: PLC0415

    t0, emitted, pending_recall = time.monotonic(), False, []
    hook_state.configure_stdio()
    try:
        payload = json.load(sys.stdin)
        pending_nested, pending_adv = [], []
        out = process_pre_invoke(payload, pending_nested_out=pending_nested, pending_advisories_out=pending_adv, pending_recall_acks_out=pending_recall) if isinstance(payload, dict) else {}
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n"); sys.stdout.flush(); emitted = True
        if isinstance(payload, dict):
            cid = str(payload.get("conversationId") or "default")
            if pending_adv: hook_state.ack_advisories(cid, pending_adv)
            if pending_nested: __import__("nested_agents_md").ack_delivered(cid, pending_nested)
            for ack_fn in pending_recall:
                try: ack_fn(False)
                except Exception as ack_exc: sys.stderr.write(f"omo-native recall ack warning: {ack_exc}\n")  # noqa: BROAD_EXCEPT_OK
        if (elapsed := (time.monotonic() - t0) * 1000.0) >= 2000.0: __import__("plugin_error_log").log_slow("hook_pre_invoke", elapsed, 2000.0)
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        if not emitted:
            for ack_fn in pending_recall:
                try: ack_fn(True)
                except Exception: pass  # noqa: BROAD_EXCEPT_OK
        __import__("plugin_error_log").log_event("hook_pre_invoke", "hook_exception", str(exc), exc=exc, elapsed_ms=(time.monotonic() - t0) * 1000.0)
        sys.stderr.write(f"omo-native hook_pre_invoke warning: {exc}\n")
        if not emitted:
            try: sys.stdout.write("{}\n"); sys.stdout.flush()
            except OSError: pass


if __name__ == "__main__":
    main()
