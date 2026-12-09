#!/usr/bin/env python3
"""SessionStart hook for `omo-native`:
1. Automatic `.omo/` resume (`ulw-loop` & `boulder.json`).
2. Startup external-agent usability detection (`[omo-native agent-matrix]`).
3. Live `omo-ai` version & adapter check with interactive `ask_question` upgrade directive.
4. One-time per-repo `/init-deep` advisor (`[omo-native init-deep-advisor]`).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from typing import Final, List, Optional, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
PLUGIN_ROOT: Final[str] = os.path.dirname(SCRIPT_DIR)
IS_WIN: Final[bool] = os.name == "nt"
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import init_deep_advisor  # noqa: E402
import omo_config  # noqa: E402
import omo_config_audit  # noqa: E402
import omo_state_resume as resume  # noqa: E402
import todo_resume  # noqa: E402


def _script_cmd(script_name: str, args: str = "") -> str:
    suffix = f" {args}" if args else ""
    if IS_WIN:
        return f'python -X utf8 -I "%USERPROFILE%\\.gemini\\config\\plugins\\omo-native\\scripts\\{script_name}"{suffix}'
    return f"python3 -I ~/.gemini/config/plugins/omo-native/scripts/{script_name}{suffix}"


def _read_cached_latest(cache_path: str) -> Optional[str]:
    try:
        with open(cache_path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(data, dict):
        ver = data.get("latest_version")
        return ver.strip() if isinstance(ver, str) and ver.strip() else None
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
    codex_desc = (
        f"usable ({m.get('astra', '?')}, {m.get('sol', '?')}, {m.get('luna', '?')})"
        if codex.get("usable")
        else f"unavailable ({codex.get('reason') or 'missing'})"
    )
    claude_desc = "usable (opus/sonnet/haiku)" if claude.get("usable") else f"unavailable ({claude.get('reason') or 'missing'})"
    agy_desc = "usable (3P Claude quota: claude-opus-5-5-*, claude-sonnet-5-5-*)" if agy.get("usable") else f"unavailable ({agy.get('reason') or 'missing'})"
    templates = hc.get("templates")
    t_count = len(templates) if isinstance(templates, list) else 0
    hc_default_line = ""
    if hc.get("usable"):
        hc_disabled = os.environ.get("OMO_DISABLE_HC_LANES", "").strip() == "1"
        if hc_disabled:
            hc_desc = f"available ({t_count} templates) — disabled by OMO_DISABLE_HC_LANES=1 (direct CLI mode)"
        else:
            hc_desc = f"usable ({t_count} templates) — HC-DEFAULT ORCHESTRATION ACTIVE (NEVER `claude -p` / `codex exec`)"
            hc_default_line = (
                "\n[omo-native hc-default] `hc` orchestration is the ALWAYS-ON DEFAULT for every task in this session: "
                "keep this `agy` session as Orchestrator and delegate coding, debugging, refactoring, research, review, QA, "
                "background, and multi-machine work via interactive `hc` child lanes (`omo-native_agents` "
                "`run`/`hc_launch`/`hc_wait`/`hc_send`/`hc_kill` + `omo-native_relay`, honoring `hc templates --json` and "
                "`~/.omo/omo.jsonc` Astra policy). AGY-first Gemini/multimodal roles (`visual-engineering`, `writing`, "
                "`multimodal-looker`, `image-generator`) stay on native `agy` `invoke_subagent`; native `teamwork`/`swarm`/`run_workflow` compose with `hc` lanes."
            )
    else:
        hc_desc = "unavailable (direct CLI fallback)"
    omo_desc = f"installed ({omo.get('version')})" if omo.get("usable") else "MISSING (omo.dev required)"

    policy_line = ""
    try:
        import omo_model_policy as mp

        pol = mp.get_astra_policy()
        allowed_txt = ", ".join(pol["astraAllowedTargets"]) if pol["astraAllowedTargets"] else "NONE (all Astra blocked)"
        policy_line = (
            f"\n[omo-native model-policy] `~/.omo/omo.jsonc` Astra mode={pol['mode']} "
            f"(profile={pol['modelProfile'] or 'default'}, max_concurrency={pol['astraMaxConcurrency']}, "
            f"exclude_models={pol['excludeModels'] or 'none'}).\n"
            "- AGY-first (OmO Guide #1 = Gemini 4 / Multimodal): `visual-engineering` (`pro`/Carbon), `writing` (`flash`/Hydrogen-High), `multimodal-looker` (`flash`/Neon) run directly on native `agy` (`invoke_subagent`).\n"
            "- Claude-first (OmO Guide = Claude-only, no GPT): `artistry`, `architect`, `plan-consultant` run on `claude` Opus (fallback `agy` 3P Claude), never Codex/Astra.\n"
            f"- Astra allowed targets: {allowed_txt}.\n"
            "- Follow `~/.omo/omo.jsonc` model matching strictly; never delegate non-Astra categories or ad-hoc tasks to Astra. "
            "Toggle anytime via `agy-omo config astra off|restrained [--fleet]` or `omo-native_agents` `model_policy`."
        )
    except (ImportError, OSError):
        policy_line = ""

    return (
        "[omo-native agent-matrix] Detected external agent readiness on this machine:\n"
        f"- omo.dev (`omo-ai`): {omo_desc}\n"
        f"- `codex`: {codex_desc}\n"
        f"- `claude`: {claude_desc}\n"
        f"- `agy` 3P Claude fallback: {agy_desc}\n"
        f"- `hc`: {hc_desc}\n"
        "Use `omo-native_agents` (`discover`, `route`, `run`, `model_policy`, `hc_launch`, `hc_wait`, `hc_send`, `hc_kill`) or `invoke_subagent` (`codex-worker`, `codex-reviewer`, `claude-worker`, `claude-architect`, `claude-reviewer`) to delegate sub-tasks automatically using the usable tools above."
        + hc_default_line
        + policy_line
    )


def _run_tool_updates_check() -> Tuple[str, bool]:
    try:
        import tool_updates

        report = tool_updates.check_all(timeout=2.0)
        return tool_updates.format_session_start_message(report, _script_cmd)
    except (ImportError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.stderr.write(f"[omo-native] tool updates check skipped: {exc}\n")
        return "", False


def _run_plugin_self_update_check() -> str:
    try:
        import plugin_self_update

        return plugin_self_update.format_session_start_update(timeout=2.0)
    except (ImportError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.stderr.write(f"[omo-native] plugin self-update check skipped: {exc}\n")
        return ""


def _run_omo_startup_check(skip_omo_upgrade_prompt: bool = False) -> str:
    try:
        import omo_sync

        latest_ver = _read_cached_latest(omo_sync.CACHE_PATH)
        audit = omo_sync.audit_adapters(latest_version=latest_ver)
    except (ImportError, OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.stderr.write(f"[omo-native] omo startup audit skipped: {exc}\n")
        return ""

    try:
        omo_sync.write_cache(audit, latest_ver)
    except OSError as exc:
        sys.stderr.write(f"[omo-native] warning: failed to update omo-sync cache: {exc}\n")

    installed_ver = audit.get("installed_version")
    upgrade_cmd = _script_cmd("omo_sync.py", "--upgrade")
    sync_cmd = _script_cmd("omo_sync.py", "--sync")
    check_cmd = _script_cmd("omo_sync.py", "--check")

    if not installed_ver:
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

    drift_details: List[str] = []
    drift_keys = (
        "broken_adapters",
        "new_runtimes",
        "removed_runtimes",
        "unlinked_skills",
        "stale_linked_skills",
        "missing_agents",
        "drifted_agents",
        "frontmatter_errors",
        "unclassified_extensions",
    )
    for key in drift_keys:
        items = audit.get(key)
        if isinstance(items, list) and items:
            drift_details.append(f"{key}=" + ",".join(str(x) for x in items))
    if drift_details:
        alerts.append("adapter drift (" + "; ".join(drift_details) + ")")
    if not alerts:
        return ""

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
    hook_state.configure_stdio()
    try:
        payload = json.load(sys.stdin)
    except (OSError, json.JSONDecodeError):
        print("{}")
        return

    conv_id = str(payload.get("conversationId") or "default").strip() or "default"
    sp = resume.hook_state_path(conv_id)
    state = resume.load_hook_state(sp)
    state["sessionStartInjected"] = True
    state["lastParentPid"] = os.getppid()
    state["lastBundleDigest"] = resume.compute_bundle_digest(PLUGIN_ROOT)
    try:
        resume.save_hook_state(sp, state)
    except OSError as exc:
        sys.stderr.write(f"[omo-native] warning: failed to save hook state: {exc}\n")

    messages: List[str] = []
    roots = resume.candidate_roots(payload)
    first_root = roots[0] if roots else None
    cfg_notice = omo_config_audit.format_startup_config_notice(cwd=first_root)
    if cfg_notice:
        messages.append(cfg_notice)
    if roots:
        if not omo_config.is_hook_disabled("session-resume", cwd=first_root):
            snapshot = resume.collect_resume_snapshot(roots, conv_id)
            resume_msg = resume.render_session_start_message(snapshot, conv_id)
            if resume_msg:
                messages.append(resume_msg)
            prev_todos = todo_resume.load_interrupted_cwd_todos(roots[0], conv_id)
            if prev_todos:
                items_txt = "\n".join(f"- [{t['status']}] {t['title']}" for t in prev_todos["items"][:6])
                messages.append(
                    f"[omo-native interrupted-todos] Previous session `{prev_todos['convId']}` in this workspace left "
                    f"{prev_todos['count']} unfinished step(s) in `update_steps`:\n{items_txt}\n"
                    f"Run `agy-omo -r {prev_todos['convId']}` to resume that exact conversation, or continue those steps here if appropriate."
                )
        if not omo_config.is_hook_disabled("init-deep-advisor", cwd=first_root):
            advisor_msg = init_deep_advisor.should_advise(roots)
            if advisor_msg:
                messages.append(advisor_msg)

    if not omo_config.is_hook_disabled("agent-matrix", cwd=first_root):
        matrix_msg = _build_agent_matrix_message()
        if matrix_msg:
            messages.append(matrix_msg)
    covers_omo = False
    if not omo_config.is_hook_disabled("tool-updates", cwd=first_root):
        updates_msg, covers_omo = _run_tool_updates_check()
        if updates_msg:
            messages.append(updates_msg)
    if not omo_config.is_hook_disabled("plugin-auto-update", cwd=first_root):
        plugin_msg = _run_plugin_self_update_check()
        if plugin_msg:
            messages.append(plugin_msg)
    if not omo_config.is_hook_disabled("omo-update-check", cwd=first_root):
        omo_msg = _run_omo_startup_check(skip_omo_upgrade_prompt=covers_omo)
        if omo_msg:
            messages.append(omo_msg)

    if not messages:
        print("{}")
        return

    print(json.dumps({"injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(messages)}}]}, ensure_ascii=False))


if __name__ == "__main__":
    main()
