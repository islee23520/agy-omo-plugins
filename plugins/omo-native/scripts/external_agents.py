#!/usr/bin/env python3
"""Cross-harness subagent runner and discovery facade for Antigravity (`omo-native`).

Invokes official, unmodified `codex`, `claude`, and `agy` CLI binaries locally
or via `hc exec --on <machine>` without extracting tokens or proxying OAuth.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import agent_cache  # noqa: E402
import agent_routing  # noqa: E402
import full_permissions as fp  # noqa: E402
import harness_probe  # noqa: E402
import hc_lanes  # noqa: E402
from agent_routing import CATEGORY_ROUTING, READ_ONLY_ROLES, ROLE_DEFAULT_ROUTING, VALID_FALLBACKS, VALID_HARNESSES, VALID_ROLES, _is_claude_unavailable, resolve_agy_claude_model, resolve_route, routing_table  # noqa: E402
from harness_probe import CLAUDE_COOLDOWN_SECONDS, CODEX_TIER_CANDIDATES, HOME, IS_WIN, READINESS_CACHE_PATH, _extended_env, _probe_version, clear_cooldown, find_binary, get_active_cooldown, list_hc_templates, load_codex_cached_models, probe_harnesses, record_harness_cooldown, resolve_codex_model  # noqa: E402
from hc_lanes import AGY_ORCHESTRATOR_TEMPLATES, _probe_remote_machines, _run_remote, hc_launch, hc_status  # noqa: E402

__all__ = [
    "AGY_ORCHESTRATOR_TEMPLATES", "CATEGORY_ROUTING", "CLAUDE_COOLDOWN_SECONDS", "CODEX_TIER_CANDIDATES",
    "HOME", "IS_WIN", "READINESS_CACHE_PATH", "READ_ONLY_ROLES", "ROLE_DEFAULT_ROUTING", "VALID_FALLBACKS",
    "VALID_HARNESSES", "VALID_ROLES", "_is_claude_unavailable", "agent_cache", "agent_routing",
    "clear_cooldown", "discover", "find_binary", "get_active_cooldown", "harness_probe", "hc_lanes",
    "hc_launch", "hc_status", "list_hc_templates", "load_codex_cached_models", "main", "probe_harnesses",
    "record_harness_cooldown", "resolve_agy_claude_model", "resolve_codex_model", "resolve_route",
    "routing_table", "run_agent",
]


def discover(include_remote: bool = False) -> dict[str, object]:  # noqa: OBJECT_OK
    """Discover local (and optionally remote `hc`) coding harnesses and routing."""
    local: dict[str, dict[str, object]] = {}  # noqa: OBJECT_OK
    for name in ("codex", "claude", "agy", "hc", "omo"):
        path = find_binary(name)
        local[name] = {"available": bool(path), "path": path, "version": _probe_version(path) if path else None}
    out: dict[str, object] = {  # noqa: OBJECT_OK
        "ok": True, "local": local, "readiness": probe_harnesses(live_check=False),
        "hc_templates": list_hc_templates(), "codex_cached_models": load_codex_cached_models(), "routing_summary": routing_table(),
    }
    if include_remote and local["hc"]["available"]:
        hc_path = local["hc"]["path"]
        if isinstance(hc_path, str):
            out["remote"] = _probe_remote_machines(hc_path)
    return out


def _parse_codex_jsonl(stdout_text: str) -> tuple[str | None, str | None]:
    session_id: str | None = None
    last_agent_msg: str | None = None
    for line in (stdout_text or "").splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        for key in ("thread_id", "session_id", "sessionId"):
            val = obj.get(key)
            if isinstance(val, str) and val:
                session_id = val
        if obj.get("type") == "item.completed":
            item = obj.get("item") or {}
            if item.get("type") == "agent_message" and isinstance(item.get("text"), str):
                last_agent_msg = item["text"]
    return session_id, last_agent_msg


def _parse_json_result(stdout_text: str) -> tuple[str | None, str]:
    raw = (stdout_text or "").strip()
    if not raw:
        return None, ""
    try:
        obj = json.loads(raw)
        if isinstance(obj, dict):
            sid = obj.get("session_id") or obj.get("sessionId") or obj.get("conversation_id") or obj.get("conversationId")
            text = obj.get("result") or obj.get("response") or obj.get("text") or obj.get("message")
            return (str(sid) if sid else None), (json.dumps(obj, ensure_ascii=False) if text is None else str(text))
    except json.JSONDecodeError:
        return None, raw
    return None, raw


def _run_codex(bin_path: str, work_dir: str, prompt: str, read_only: bool, unsafe: bool, model: str | None, effort: str | None, resume_id: str | None, timeout_seconds: int, env: dict[str, str]) -> tuple[int, str | None, str, str]:
    last_msg_file: Path | None = None
    try:
        if resume_id:
            cmd = [bin_path, "exec", "resume", *(["-m", model] if model else []), *(["-c", f'model_reasoning_effort="{effort}"'] if effort else []), "--json", "--skip-git-repo-check", resume_id, "-"]
        else:
            fd, raw_path = tempfile.mkstemp(prefix="omo_codex_msg_", suffix=".txt")
            os.close(fd)
            last_msg_file = Path(raw_path)
            mode_flags = ["--sandbox", "read-only"] if read_only else (["--dangerously-bypass-approvals-and-sandbox"] if unsafe else ["--sandbox", "workspace-write"])
            cmd = [bin_path, "exec", "--skip-git-repo-check", "--json", "-o", raw_path, "-C", work_dir, *mode_flags, *(["-m", model] if model else []), *(["-c", f'model_reasoning_effort="{effort}"'] if effort else []), "-"]
        proc = subprocess.run(cmd, input=prompt, cwd=work_dir, capture_output=True, text=True, timeout=int(timeout_seconds), env=env)
        sid, jsonl_msg = _parse_codex_jsonl(proc.stdout)
        file_msg = last_msg_file.read_text(encoding="utf-8", errors="ignore").strip() if (last_msg_file and last_msg_file.is_file()) else ""
        return proc.returncode, sid, file_msg or jsonl_msg or (proc.stdout or "").strip() or (proc.stderr or "").strip(), (proc.stderr or "").strip()
    finally:
        if last_msg_file is not None:
            last_msg_file.unlink(missing_ok=True)


def _exec_harness(selected: str, bin_path: str, work_dir: str, prompt: str, read_only: bool, unsafe: bool, model: str | None, effort: str | None, resume_id: str | None, timeout_seconds: int, env: dict[str, str]) -> tuple[int, str | None, str, str]:
    if selected == "codex":
        return _run_codex(bin_path, work_dir, prompt, read_only, unsafe, model, effort, resume_id, timeout_seconds, env)
    if selected == "claude":
        mode_flags = ["--permission-mode", "plan", "--tools", "Read,Grep,Glob"] if read_only else (["--dangerously-skip-permissions"] if unsafe else ["--permission-mode", "acceptEdits"])
        cmd = [bin_path, "-p", "--output-format", "json", "--add-dir", work_dir, *mode_flags]
        stdin_text: str | None = prompt
    else:
        mode_flags = ["--sandbox", "--mode", "accept-edits"] if read_only else (["--dangerously-skip-permissions"] if unsafe else ["--mode", "accept-edits"])
        cmd = [bin_path, "--output-format", "json", "--add-dir", work_dir, *mode_flags]
        stdin_text = None
    if model:
        cmd.extend(["--model", model])
    if effort and not (selected == "agy" and model and str(model).startswith("claude-")):
        cmd.extend(["--effort", effort])
    if resume_id:
        cmd.extend(["--resume", resume_id])
    if selected == "agy":
        cmd.append(f"--print={prompt}")
    proc = subprocess.run(cmd, input=stdin_text, cwd=work_dir, capture_output=True, text=True, timeout=int(timeout_seconds), env=env)
    sid, output_text = _parse_json_result(proc.stdout)
    return proc.returncode, sid, output_text or (proc.stderr or "").strip(), (proc.stderr or "").strip()


def run_agent(harness: str = "auto", role: str = "implementer", prompt: str = "", cwd: str | None = None, model: str | None = None, effort: str | None = None, machine: str | None = None, resume_id: str | None = None, timeout_seconds: int = 300, fallback: str = "cross", unsafe: bool = False, category: str | None = None) -> dict[str, object]:  # noqa: OBJECT_OK
    """Execute a scoped subagent task locally or remotely with cross-fallback and agy 3P Claude recovery."""
    if harness not in VALID_HARNESSES:
        return {"ok": False, "error": f"Unsupported harness '{harness}'. Choose one of: {sorted(VALID_HARNESSES)}"}
    if role not in VALID_ROLES:
        return {"ok": False, "error": f"Unsupported role '{role}'. Choose one of: {sorted(VALID_ROLES)}"}
    if fallback not in VALID_FALLBACKS:
        return {"ok": False, "error": f"Unsupported fallback '{fallback}'. Choose one of: {sorted(VALID_FALLBACKS)}"}
    if not str(prompt or "").strip():
        return {"ok": False, "error": "Prompt must be non-empty."}
    if machine and machine != "local":
        return _run_remote(machine, harness, role, prompt, cwd, model, effort, resume_id, timeout_seconds, fallback, unsafe, category)

    work_dir = os.path.abspath(cwd or os.getcwd())
    if not os.path.isdir(work_dir):
        return {"ok": False, "error": f"Working directory does not exist: {work_dir}"}
    route = resolve_route(category=category, role=role, harness=harness, model=model, effort=effort, fallback=fallback)
    if not route.get("ok"):
        return {"ok": False, "error": route.get("error") or f"Harness CLI '{route.get('harness')}' unavailable.", "category": category, "requestedHarness": harness, "available": {k: bool(find_binary(k)) for k in ("codex", "claude", "agy")}}

    selected, bin_path, eff_role = str(route["harness"]), str(route["binPath"]), str(route["role"])
    eff_model = route["resolvedModel"] if isinstance(route["resolvedModel"], str) else None
    eff_effort = route["resolvedEffort"] if isinstance(route["resolvedEffort"], str) else None
    fallback_used, fallback_reason, rec_template = bool(route["fallbackUsed"]), route.get("fallbackReason"), route.get("recommendedTemplate")
    read_only, primary_error, env, t0 = eff_role in READ_ONLY_ROLES, None, _extended_env(), time.monotonic()
    eff_unsafe = bool(unsafe) or (not read_only and fp.is_full_permissions_enabled(selected, env=env, default=False))

    try:
        rc, sid, output_text, stderr_text = _exec_harness(selected, bin_path, work_dir, prompt, read_only, eff_unsafe, eff_model, eff_effort, resume_id, timeout_seconds, env)
        if selected == "claude" and rc != 0 and fallback in ("cross", "agy") and _is_claude_unavailable(rc, output_text, stderr_text):
            primary_error = f"claude exit {rc}: {(output_text or stderr_text)[:240]}"
            record_harness_cooldown("claude", primary_error)
            agy_bin, agy_model = find_binary("agy"), route.get("agyClaudeFallbackModel")
            if agy_bin and isinstance(agy_model, str):
                selected, eff_model, eff_effort, rec_template = "agy", agy_model, None, None
                fallback_used, fallback_reason = True, "claude-cli-unavailable -> agy-claude-quota"
                agy_unsafe = bool(unsafe) or (not read_only and fp.is_full_permissions_enabled("agy", env=env, default=False))
                rc, sid, output_text, stderr_text = _exec_harness("agy", agy_bin, work_dir, prompt, read_only, agy_unsafe, agy_model, None, None, timeout_seconds, env)
        res: dict[str, object] = {  # noqa: OBJECT_OK
            "ok": rc == 0, "harness": selected, "requestedHarness": harness, "fallbackUsed": fallback_used, "fallbackReason": fallback_reason,
            "category": category, "role": eff_role, "resolvedModel": eff_model, "resolvedEffort": eff_effort, "recommendedTemplate": rec_template,
            "readOnly": read_only, "machine": "local", "cwd": work_dir, "sessionId": sid, "exitCode": rc, "output": output_text,
            "stderr": stderr_text[:1000] if rc != 0 else "", "elapsedMs": int((time.monotonic() - t0) * 1000),
        }
        if primary_error:
            res["primaryError"] = primary_error
        return res
    except subprocess.TimeoutExpired:
        return {"ok": False, "harness": selected, "machine": "local", "error": f"Timed out after {timeout_seconds}s", "elapsedMs": int((time.monotonic() - t0) * 1000)}


def main() -> int:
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
        res = run_agent(
            harness=args.harness, role=args.role, prompt=prompt_text, cwd=args.cwd, model=args.model,
            effort=args.effort, machine=args.machine, resume_id=args.resume_id, timeout_seconds=args.timeout,
            fallback="none" if args.no_fallback else args.fallback, unsafe=args.unsafe, category=args.category,
        )
        print(json.dumps(res, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    return 1


if __name__ == "__main__":
    sys.exit(main())
