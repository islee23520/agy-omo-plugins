#!/usr/bin/env python3
"""Cross-harness subagent runner and discovery facade for Antigravity (`omo-native`).

Prefers interactive `hc` child lanes (`hc run --bg`) for Codex and Claude whenever `hc`
is installed, falling back to direct `codex exec` / `claude -p` / `agy` on non-`hc` hosts.
"""
from __future__ import annotations

import argparse, json, os, subprocess, sys, tempfile, time  # noqa: E401
from pathlib import Path
from typing import Callable, Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import agent_cache, agent_routing, agy_omo_config, agy_print_runner, full_permissions as fp  # noqa: E401, E402
import harness_probe, harness_registry as hr, hc_lane_runner, hc_lanes, headless_cli_runner, hook_state, omo_model_policy as mp  # noqa: E401, E402
from agent_cache import parse_codex_jsonl as _parse_codex_jsonl, parse_json_result as _parse_json_result  # noqa: E402
from agent_routing import CATEGORY_ROUTING, READ_ONLY_ROLES, ROLE_DEFAULT_ROUTING, VALID_FALLBACKS, VALID_HARNESSES, VALID_ROLES, VALID_SERVICE_TIERS, _is_claude_unavailable, resolve_agy_claude_model, resolve_route, routing_table  # noqa: E402
from harness_probe import (  # noqa: E402
    CLAUDE_COOLDOWN_SECONDS, CODEX_TIER_CANDIDATES, HOME, IS_WIN, READINESS_CACHE_PATH, _extended_env,
    _probe_version, clear_cooldown, find_binary, get_active_cooldown, list_hc_templates,
    load_codex_cached_models, probe_harnesses, record_harness_cooldown, resolve_codex_model,
)
from hc_lanes import AGY_ORCHESTRATOR_TEMPLATES, _probe_remote_machines, _run_remote, hc_launch, hc_orchestration_status, hc_status  # noqa: E402

VALID_EXEC_MODES = frozenset({"auto", "hc", "fap", "direct"})

__all__ = [
    "AGY_ORCHESTRATOR_TEMPLATES", "CATEGORY_ROUTING", "CLAUDE_COOLDOWN_SECONDS", "CODEX_TIER_CANDIDATES",
    "HOME", "IS_WIN", "READINESS_CACHE_PATH", "READ_ONLY_ROLES", "ROLE_DEFAULT_ROUTING", "VALID_EXEC_MODES",
    "VALID_FALLBACKS", "VALID_HARNESSES", "VALID_ROLES", "_is_claude_unavailable", "agent_cache",
    "agent_routing", "clear_cooldown", "discover", "find_binary", "get_active_cooldown", "harness_probe",
    "hc_lane_runner", "hc_lanes", "hc_launch", "hc_orchestration_status", "hc_status", "list_hc_templates",
    "load_codex_cached_models", "main", "probe_harnesses", "record_harness_cooldown",
    "resolve_agy_claude_model", "resolve_codex_model", "resolve_route", "routing_table", "run_agent",
]


def discover(include_remote: bool = False) -> dict[str, object]:  # noqa: OBJECT_OK
    """Discover local (and optionally remote `hc`) coding harnesses, templates, and routing."""
    local: dict[str, dict[str, object]] = {  # noqa: OBJECT_OK
        n: {"available": bool(p), "path": p, "version": _probe_version(p) if p else None}
        for n in ("codex", "claude", "agy", "gemini", "grok", "hc", "omo")
        for p in (find_binary(n),)
    }
    hc_path = local["hc"]["path"]
    hc_orch = hc_orchestration_status(hc_path if isinstance(hc_path, str) else None)
    out: dict[str, object] = {  # noqa: OBJECT_OK
        "ok": True, "local": local, "readiness": probe_harnesses(live_check=False),
        "hc_lane_mode": bool(local["hc"]["available"]),
        "hc_orchestration_default": hc_orch["enabled"], "hc_orchestration_mode": hc_orch["mode"],
        "hc_templates": list_hc_templates(),
        "hc_template_details": hc_lane_runner.hc_templates_catalog(hc_path if isinstance(hc_path, str) else None),
        "codex_cached_models": load_codex_cached_models(),
        "routing_summary": routing_table(),
    }
    if include_remote and isinstance(hc_path, str):
        out["remote"] = _probe_remote_machines(hc_path)
    return out


def _run_codex(bin_path: str, work_dir: str, prompt: str, read_only: bool, unsafe: bool, model: str | None, effort: str | None, resume_id: str | None, timeout_seconds: int, env: dict[str, str], service_tier: str | None = None) -> tuple[int, str | None, str, str]:
    last_msg_file: Path | None = None
    model, service_tier = agent_cache.normalize_codex_model_and_tier(model, service_tier)
    tier_args = ["-c", f'service_tier="{service_tier}"'] if service_tier else []
    try:
        if resume_id:
            cmd = [bin_path, "exec", "resume", *(["-m", model] if model else []), *(["-c", f'model_reasoning_effort="{effort}"'] if effort else []), *tier_args, "--json", "--skip-git-repo-check", resume_id, "-"]
        else:
            fd, raw_path = tempfile.mkstemp(prefix="omo_codex_msg_", suffix=".txt")
            os.close(fd)
            last_msg_file = Path(raw_path)
            mode_flags = ["--sandbox", "read-only"] if read_only else (["--dangerously-bypass-approvals-and-sandbox"] if unsafe else ["--sandbox", "workspace-write"])
            cmd = [bin_path, "exec", "--skip-git-repo-check", "--json", "-o", raw_path, "-C", work_dir, *mode_flags, *(["-m", model] if model else []), *(["-c", f'model_reasoning_effort="{effort}"'] if effort else []), *tier_args, "-"]
        proc = subprocess.run(
            cmd, input=prompt, cwd=work_dir, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=int(timeout_seconds), env=env,
        )
        sid, jsonl_msg = _parse_codex_jsonl(proc.stdout)
        file_msg = last_msg_file.read_text(encoding="utf-8", errors="ignore").strip() if (last_msg_file and last_msg_file.is_file()) else ""
        return proc.returncode, sid, file_msg or jsonl_msg or (proc.stdout or "").strip() or (proc.stderr or "").strip(), (proc.stderr or "").strip()
    finally:
        if last_msg_file is not None:
            last_msg_file.unlink(missing_ok=True)


def _exec_harness(selected: str, bin_path: str, work_dir: str, prompt: str, read_only: bool, unsafe: bool, model: str | None, effort: str | None, resume_id: str | None, timeout_seconds: int, env: dict[str, str], json_schema: str | None = None, service_tier: str | None = None, cancel_check: Optional[Callable[[], bool]] = None) -> tuple[int, str | None, str, str]:
    resume_id = (resume_id or "").strip() or None
    if selected == "codex":
        return _run_codex(bin_path, work_dir, prompt, read_only, unsafe, model, effort, resume_id, timeout_seconds, env, service_tier=service_tier)
    if selected == "gemini":
        return headless_cli_runner.run_gemini_headless(bin_path, work_dir, prompt, read_only, unsafe, model, resume_id, timeout_seconds, env, cancel_check=cancel_check)
    if selected == "claude":
        perm = ["--permission-mode", "plan", "--tools", "Read,Grep,Glob"] if read_only else (["--dangerously-skip-permissions"] if unsafe else ["--permission-mode", "acceptEdits"])
        cmd = [bin_path, "-p", "--output-format", "json", "--add-dir", work_dir, *perm, *(["--model", model] if model else []), *(["--effort", effort] if effort else []), *(["--resume", resume_id] if resume_id else [])]
        proc = subprocess.run(cmd, input=prompt, cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=int(timeout_seconds), env=env)
        sid, output_text = _parse_json_result(proc.stdout)
        return proc.returncode, sid, output_text or (proc.stderr or "").strip(), (proc.stderr or "").strip()
    if selected == "grok":
        perm = ["--permission-mode", "plan"] if read_only else (["--always-approve"] if unsafe else ["--permission-mode", "acceptEdits"])
        cmd = [bin_path, "-p", prompt, "--output-format", "json", "--cwd", work_dir, *perm, *(["-m", model] if model else []), *(["--effort", effort] if effort else []), *(["--resume", resume_id] if resume_id else [])]
        proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=int(timeout_seconds), env=env)
        sid, output_text = _parse_json_result(proc.stdout)
        return proc.returncode, sid, output_text or (proc.stderr or "").strip(), (proc.stderr or "").strip()
    if selected == "agy":
        mode_flags = ["--sandbox", "--mode", "plan"] if read_only else (["--dangerously-skip-permissions"] if unsafe else ["--mode", "accept-edits"])
        p_to = max(1, int(timeout_seconds) - 5) if int(timeout_seconds) >= 15 else max(1, int(timeout_seconds))
        cmd = [bin_path, "--input-format", "stream-json", "--output-format", "stream-json", "--print-timeout", f"{p_to}s", *mode_flags, *(["--json-schema", json_schema] if json_schema else []), *(["--model", model] if model else []), *(["--effort", effort] if (effort and not (model and str(model).startswith("claude-"))) else []), *(["--resume", resume_id] if resume_id else [])]
        stdin_text = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"
        return agy_print_runner.run_agy_print(cmd, stdin_text, work_dir, timeout_seconds, env, resume_id=resume_id, subprocess_mod=subprocess)
    raise hr.UnsupportedHarnessError(f"Unsupported direct harness: {selected}")


def run_agent(harness: str = "auto", role: str = "implementer", prompt: str = "", cwd: str | None = None, model: str | None = None, effort: str | None = None, machine: str | None = None, resume_id: str | None = None, timeout_seconds: int = 300, fallback: str = "cross", unsafe: bool = False, category: str | None = None, json_schema: str | None = None, execution_mode: str = "auto", keep_lane: bool = True, conv_id: str | None = None, service_tier: str | None = None, writes: list[str] | None = None, cancel_check: Optional[Callable[[], bool]] = None) -> dict[str, object]:  # noqa: OBJECT_OK
    """Execute a scoped subagent task (via interactive `hc` child lane when `hc` is installed)."""
    resume_id = (resume_id or "").strip() or None
    norm_tier = (service_tier or "").strip().lower() or None
    if harness not in VALID_HARNESSES or role not in VALID_ROLES or fallback not in VALID_FALLBACKS or execution_mode not in VALID_EXEC_MODES or (norm_tier and norm_tier not in VALID_SERVICE_TIERS):
        return {"ok": False, "error": f"Invalid run parameter (harness={harness}, role={role}, fallback={fallback}, execution_mode={execution_mode}, service_tier={norm_tier})."}
    if not str(prompt or "").strip():
        return {"ok": False, "error": "Prompt must be non-empty."}

    hc_bin = find_binary("hc")
    use_hc = bool(hc_bin) and execution_mode != "direct" and os.environ.get("OMO_DISABLE_HC_LANES", "").strip() != "1"
    if execution_mode == "hc" and not hc_bin:
        return {"ok": False, "error": "execution_mode='hc' requested, but `hc` binary is not installed."}

    is_remote = bool(machine and machine != "local")
    fap_wanted = execution_mode == "fap" or bool(writes)
    if fap_wanted and (is_remote or resume_id):
        return {"ok": False, "executionMode": "fap", "fallbackEligible": False, "error": "Explicit FAP mode or write-locks are supported only for fresh local runs (unsupported for remote or resume)."}

    work_dir = os.path.abspath(cwd or os.getcwd()) if (not is_remote or cwd) else None
    if work_dir and not is_remote and not os.path.isdir(work_dir):
        return {"ok": False, "error": f"Working directory does not exist: {work_dir}"}

    eff_fallback = "none" if resume_id else fallback
    route = resolve_route(category=category, role=role, harness=harness, model=model, effort=effort, fallback=eff_fallback)
    if not route.get("ok") and not (is_remote and route.get("localBinaryMissing") and not route.get("policyRefused")):
        return {"ok": False, "policyRefused": bool(route.get("policyRefused")), "error": route.get("error") or f"Harness CLI '{route.get('harness')}' unavailable.", "category": category, "requestedHarness": harness, "available": {k: bool(find_binary(k)) for k in ("codex", "claude", "agy", "gemini", "grok", "omo")}}

    selected = str(route.get("harness") or (harness if harness in ("codex", "claude", "gemini", "grok", "omo") else "codex"))
    bin_path, eff_role = str(route.get("binPath") or ""), str(route.get("role") or role)
    eff_model = route["resolvedModel"] if isinstance(route.get("resolvedModel"), str) else model
    eff_effort = route["resolvedEffort"] if isinstance(route.get("resolvedEffort"), str) else effort
    if selected == "codex":
        route_tier = route["resolvedServiceTier"] if isinstance(route.get("resolvedServiceTier"), str) else None
        eff_model, norm_tier = agent_cache.normalize_codex_model_and_tier(eff_model, norm_tier or route_tier)
        if norm_tier is None and not mp.is_astra_model(eff_model):
            cfg_tier = agy_omo_config.get_codex_service_tier(cwd=work_dir)
            norm_tier = cfg_tier if cfg_tier in ("fast", "priority", "flex") else None
    fallback_used, fallback_reason, rec_tmpl = bool(route.get("fallbackUsed")), route.get("fallbackReason"), (route["recommendedTemplate"] if isinstance(route.get("recommendedTemplate"), str) else None)
    read_only, env, t0 = eff_role in READ_ONLY_ROLES, _extended_env(), time.monotonic()
    eff_unsafe = bool(unsafe) or (not read_only and fp.is_full_permissions_enabled(selected, env=env, default=False))

    import child_fabric as cf

    astra_overflow = False
    if resume_id:
        res_pol = cf.verify_resume_target(hc_bin if use_hc else None, resume_id, selected, cwd=work_dir)
        if not res_pol.get("ok"):
            return res_pol
    pol_tmpl = rec_tmpl if (use_hc and not resume_id and selected in ("codex", "claude", "omo", "grok")) else None
    pol = cf.check_child_policy(selected, template=pol_tmpl, model=eff_model, cwd=work_dir, hc_bin=(hc_bin if (use_hc and not resume_id) else None), auto_overflow_astra=(not resume_id and harness == "auto" and model is None))
    if pol.get("blocked"):
        return pol
    if pol.get("overflowModel"):
        eff_model, eff_effort, rec_tmpl, astra_overflow, fallback_used, fallback_reason = str(pol["overflowModel"]), str(pol.get("overflowEffort") or "high"), None, True, True, str(pol.get("fallbackReason") or "astra-concurrency-cap -> codex-sol-high")
    if is_remote and (not use_hc or harness in ("agy", "gemini") or selected in ("agy", "gemini")):
        return _run_remote(machine or "", harness, role, prompt, cwd, model, effort, resume_id, timeout_seconds, eff_fallback, unsafe, category, service_tier=norm_tier)
    if not is_remote and not resume_id:
        if cf.should_use_fap(selected, execution_mode, cwd=work_dir, writes=writes):
            fap_res = cf.run_fap_child(selected, eff_role, prompt, work_dir or os.getcwd(), eff_model, eff_effort, read_only, eff_unsafe, timeout_seconds=timeout_seconds, json_schema=json_schema, writes=writes, keep_thread=keep_lane, category=category)
            if fap_res.get("ok") or fap_wanted or eff_fallback == "none" or not fap_res.get("fallbackEligible"):
                return fap_res
            fallback_used, fallback_reason = True, f"fap-unavailable -> {'hc-lane' if use_hc else 'direct'}"
        elif fap_wanted:
            return {"ok": False, "executionMode": "fap", "harness": selected, "fallbackEligible": False, "error": "Explicit FAP mode or write-locks requested, but local `fap-drivers` is unavailable or unsupported for this harness."}
    if use_hc and hc_bin and selected in ("codex", "claude", "omo", "grok"):
        lane = hc_lane_runner.hc_run_lane(hc_bin, selected, eff_role, prompt, work_dir, eff_model, eff_effort, read_only, eff_unsafe, rec_tmpl, machine=machine, resume_id=resume_id, timeout_seconds=timeout_seconds, keep_lane=keep_lane, explicit_override=bool(model or effort), conv_id=conv_id, category=category, service_tier=norm_tier, cancel_check=cancel_check)
        if astra_overflow:
            lane["astraOverflowUsed"] = True
        for lk, lv in (("requestedHarness", harness), ("category", category), ("fallbackUsed", fallback_used), ("fallbackReason", fallback_reason)):
            lane.setdefault(lk, lv)
        if not (selected == "claude" and not lane.get("ok") and not machine and eff_fallback in ("cross", "agy") and _is_claude_unavailable(1, str(lane.get("output") or ""), str(lane.get("error") or ""))):
            return lane
        if isinstance(lane.get("laneAddress"), str):
            hc_lane_runner.hc_kill(hc_bin, str(lane["laneAddress"]), remove=True)
        record_harness_cooldown("claude", str(lane.get("error") or lane.get("output") or "claude unavailable")[:240])
        agy_bin, agy_model = find_binary("agy"), route.get("agyClaudeFallbackModel")
        if not (agy_bin and isinstance(agy_model, str)):
            return lane
        selected, bin_path, eff_model, eff_effort, fallback_used, fallback_reason = "agy", agy_bin, agy_model, None, True, "claude-hc-lane-unavailable -> agy-claude-quota"

    extra_kw: dict[str, object] = {k: v for k, v in (("json_schema", json_schema), ("service_tier", norm_tier if selected == "codex" else None), ("cancel_check", cancel_check)) if v is not None}  # noqa: OBJECT_OK
    try:
        rc, sid, out_txt, err_txt = _exec_harness(selected, bin_path, work_dir or os.getcwd(), prompt, read_only, eff_unsafe, eff_model, eff_effort, resume_id, timeout_seconds, env, **extra_kw)
        if selected == "claude" and rc != 0 and eff_fallback in ("cross", "agy") and _is_claude_unavailable(rc, out_txt, err_txt):
            record_harness_cooldown("claude", f"claude exit {rc}: {(out_txt or err_txt)[:240]}")
            agy_bin, agy_model = find_binary("agy"), route.get("agyClaudeFallbackModel")
            if agy_bin and isinstance(agy_model, str):
                selected, eff_model, eff_effort, rec_tmpl = "agy", agy_model, None, None
                fallback_used, fallback_reason = True, "claude-cli-unavailable -> agy-claude-quota"
                agy_unsafe = bool(unsafe) or (not read_only and fp.is_full_permissions_enabled("agy", env=env, default=False))
                rc, sid, out_txt, err_txt = _exec_harness("agy", agy_bin, work_dir or os.getcwd(), prompt, read_only, agy_unsafe, agy_model, None, None, timeout_seconds, env, **extra_kw)
        return {
            "ok": rc == 0, "executionMode": "direct", "harness": selected, "requestedHarness": harness,
            "fallbackUsed": fallback_used, "fallbackReason": fallback_reason, "category": category, "role": eff_role,
            "resolvedModel": eff_model, "resolvedEffort": eff_effort, "serviceTier": norm_tier if selected == "codex" else None,
            "recommendedTemplate": rec_tmpl, "readOnly": read_only, "machine": "local", "cwd": work_dir,
            "sessionId": sid, "exitCode": rc, "output": out_txt, "stderr": err_txt[:1000] if rc != 0 else "",
            "elapsedMs": int((time.monotonic() - t0) * 1000),
        }
    except agy_print_runner.AgyPrintAbort as exc:
        return {"ok": False, "harness": selected, "machine": "local", "sessionId": exc.conversation_id, "cleanedUp": exc.cleaned_up, "cancelled": exc.cancelled, "error": exc.message, "elapsedMs": int((time.monotonic() - t0) * 1000)}
    except subprocess.TimeoutExpired:
        return {"ok": False, "harness": selected, "machine": "local", "error": f"Timed out after {timeout_seconds}s", "elapsedMs": int((time.monotonic() - t0) * 1000)}


def main() -> int:
    hook_state.configure_stdio()
    parser = argparse.ArgumentParser(description="Cross-harness agent discovery and execution CLI.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("discover").add_argument("--remote", action="store_true")
    p_probe = sub.add_parser("probe")
    p_probe.add_argument("--live", action="store_true")
    p_probe.add_argument("--clear-cooldown", action="store_true")
    p_route = sub.add_parser("route")
    p_route.add_argument("--category", default=None)
    p_route.add_argument("--all", action="store_true")
    p_run = sub.add_parser("run")
    p_run.add_argument("--harness", default="auto", choices=sorted(VALID_HARNESSES))
    p_run.add_argument("--role", default="implementer", choices=sorted(VALID_ROLES))
    p_run.add_argument("--category", default=None)
    p_run.add_argument("--prompt", default=None)
    p_run.add_argument("--prompt-stdin", action="store_true")
    p_run.add_argument("--cwd", default=None)
    p_run.add_argument("--model", default=None)
    p_run.add_argument("--effort", default=None)
    p_run.add_argument("--machine", default=None)
    p_run.add_argument("--resume-id", default=None)
    p_run.add_argument("--timeout", type=int, default=300)
    p_run.add_argument("--fallback", default="cross", choices=sorted(VALID_FALLBACKS))
    p_run.add_argument("--no-fallback", action="store_true")
    p_run.add_argument("--unsafe", action="store_true")
    p_run.add_argument("--json-schema", default=None)
    p_run.add_argument("--execution-mode", default="auto", choices=sorted(VALID_EXEC_MODES))
    p_run.add_argument("--service-tier", default=None, choices=sorted(VALID_SERVICE_TIERS))
    p_run.add_argument("--fast", action="store_true")
    p_run.add_argument("--ephemeral", action="store_true")

    args = parser.parse_args()
    if args.command == "discover":
        print(json.dumps(discover(include_remote=args.remote), indent=2, ensure_ascii=False))
        return 0
    if args.command == "probe":
        if args.clear_cooldown:
            clear_cooldown()
        print(json.dumps({"ok": True, "harnesses": probe_harnesses(live_check=args.live)}, indent=2, ensure_ascii=False))
        return 0
    if args.command == "route":
        res = resolve_route(category=args.category, fallback="cross") if args.category else {"ok": True, "routes": routing_table()}
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if args.command == "run":
        prompt_text = sys.stdin.read() if args.prompt_stdin else (args.prompt or "")
        tier = args.service_tier or ("fast" if args.fast else None)
        res = run_agent(harness=args.harness, role=args.role, prompt=prompt_text, cwd=args.cwd, model=args.model, effort=args.effort, machine=args.machine, resume_id=args.resume_id, timeout_seconds=args.timeout, fallback="none" if args.no_fallback else args.fallback, unsafe=args.unsafe, category=args.category, json_schema=args.json_schema, execution_mode=args.execution_mode, keep_lane=not args.ephemeral, service_tier=tier)
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
