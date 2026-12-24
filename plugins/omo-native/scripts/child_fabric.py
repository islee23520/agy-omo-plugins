#!/usr/bin/env python3
"""Unified child-agent policy facade & optional POSIX `fap-drivers` transport seam."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from typing import Dict, Final, List, Mapping, Optional, Sequence, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import agy_omo_config  # noqa: E402
import fap_installer  # noqa: E402
import omo_model_policy as mp  # noqa: E402
import omo_paths  # noqa: E402
import omo_skills_installer  # noqa: E402
from harness_probe import resolve_codex_model  # noqa: E402

AGY_ORCHESTRATOR_TEMPLATES: Final[frozenset[str]] = frozenset({
    "agy", "agy-orch", "agy-carbon", "agy-neon", "agy-lane",
})
FAP_SUPPORTED_HARNESSES: Final[frozenset[str]] = frozenset({
    "codex", "claude", "agy", "agy-acp", "omo", "omo-compatible", "opencode", "t3code", "omp", "fx",
})
NON_FALLBACK_FAP_CODES: Final[frozenset[str]] = frozenset({
    "writes_held", "scope_denied", "invalid_arguments", "permission_denied", "policy_denied",
})
_FAP_RUN_JS: Final[str] = (
    'const sdk = await import(process.env.OMO_FAP_SDK);'
    'const req = JSON.parse(process.env.OMO_FAP_REQ);'
    'const fap = sdk.connect();'
    'try {'
    '  const createArgs = { harness: req.harness, cwd: req.cwd, prompt: req.prompt, permission_preset: req.permission_preset };'
    '  if (req.model) createArgs.model = req.model;'
    '  if (req.reasoning) createArgs.reasoning = req.reasoning;'
    '  if (req.writes && req.writes.length) createArgs.writes = req.writes;'
    '  if (req.json_schema) createArgs.json_schema = req.json_schema;'
    '  const made = await fap.thread_create(createArgs);'
    '  if (made.kind === "error") { console.log(JSON.stringify({ ok: false, phase: "create", error: made.error })); }'
    '  else {'
    '    const tid = made.thread.thread;'
    '    let rd = null, rdErr = null, closed = null, closeErr = null;'
    '    try { rd = await fap.thread_read({ thread: tid, wait_ms: req.wait_ms }); }'
    '    catch (e) { rdErr = String(e); }'
    '    finally {'
    '      if (!req.keep_thread && tid) {'
    '        try { closed = await fap.thread_close({ thread: tid }); }'
    '        catch (e) { closeErr = String(e); }'
    '      }'
    '    }'
    '    if (rdErr) { console.log(JSON.stringify({ ok: false, phase: "read", threadId: tid, closed, closeError: closeErr, error: { code: "read_exception", message: rdErr } })); }'
    '    else if (rd.kind === "error") { console.log(JSON.stringify({ ok: false, phase: "read", threadId: tid, closed, closeError: closeErr, error: rd.error })); }'
    '    else { console.log(JSON.stringify({ ok: true, threadId: tid, closed, closeError: closeErr, read: rd })); }'
    '  }'
    '} finally { await fap.close(); }'
)


def _disabled_check(selected: str, template: Optional[str], cwd: Optional[str]) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    disabled = agy_omo_config.get_disabled_harnesses(cwd=cwd)
    tmpl, sel = (template or "").strip().lower(), (selected or "").strip().lower()
    if (sel == "claude" or tmpl == "claude" or tmpl.startswith("claude-")) and "claude" in disabled:
        return {"ok": False, "blocked": True, "policy": "harness-disabled-in-agy-omo-config", "error": f"Target '{template or selected}' requires direct `claude` CLI, which is disabled in `agy-omo.jsonc` (`cross_harness.disabled_harnesses`). Use active `codex-*` templates or native `agy` 3P Claude instead."}
    if (sel == "codex" or tmpl.startswith("codex")) and "codex" in disabled:
        return {"ok": False, "blocked": True, "policy": "harness-disabled-in-agy-omo-config", "error": f"Target '{template or selected}' requires `codex` CLI, which is disabled in `agy-omo.jsonc` (`cross_harness.disabled_harnesses`)."}
    return None


def check_child_policy(selected: str, template: Optional[str] = None, model: Optional[str] = None, cwd: Optional[str] = None, allow_agy_orchestrator: bool = False, orchestrator_reason: Optional[str] = None, hc_bin: Optional[str] = None, auto_overflow_astra: bool = False) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Single enforcement seam for disabled harnesses, subordinate-`agy`, and Astra lane caps."""
    dis = _disabled_check(selected, template, cwd)
    if dis is not None:
        return dis
    tmpl = (template or "").strip()
    if (tmpl in AGY_ORCHESTRATOR_TEMPLATES or selected == "agy-subordinate") and not (allow_agy_orchestrator and str(orchestrator_reason or "").strip()):
        return {"ok": False, "blocked": True, "policy": "no-subordinate-agy-under-hc", "error": f"Template '{tmpl or selected}' spawns an Antigravity (`agy`) lane under `hc`, reserved ONLY for independent multi-lane Orchestrators. Use Codex/Claude templates or pass allow_agy_orchestrator=True with orchestrator_reason."}
    if hc_bin and (selected == "codex" or tmpl.startswith("codex")):
        cap_blk = mp.astra_concurrency_block(hc_bin, template=template, model=model, cwd=cwd)
        if cap_blk is not None:
            return {"ok": True, "overflowModel": resolve_codex_model("sol") or "gpt-6.2-sol", "overflowEffort": "high", "fallbackReason": "astra-concurrency-cap -> codex-sol-high"} if auto_overflow_astra else cap_blk
    return {"ok": True}


def _harness_from_token(raw: str) -> Optional[str]:
    low = (raw or "").strip().lower()
    if low in ("codex", "codex.exe") or low.startswith(("codex-", "gpt-")):
        return "codex"
    if low in ("claude", "claude.exe", "claude-code") or low.startswith("claude-"):
        return "claude"
    return "agy" if (low in ("agy", "agy.exe", "antigravity") or low.startswith(("agy-", "gemini-"))) else None


_SHELL_BINS: Final[frozenset[str]] = frozenset({"sh", "bash", "zsh", "dash", "fish", "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "pwsh.exe"})
_HARNESS_EXES: Final[Dict[str, str]] = {"codex": "codex", "codex.exe": "codex", "codex.cmd": "codex", "claude": "claude", "claude.exe": "claude", "claude.cmd": "claude", "agy": "agy", "agy.exe": "agy", "agy.cmd": "agy", "antigravity": "agy"}


def _exe_basename(raw: str) -> str:
    return re.split(r"[/\\]", (raw or "").strip())[-1].lower() if raw else ""


def _valid_exe_token(tok: str) -> bool:
    return bool(tok and "=" not in tok and not tok.startswith("-") and re.fullmatch(r"[A-Za-z0-9._/\\:-]+", tok))


def _lane_harness_from_obj(obj: Mapping[str, object]) -> Optional[str]:  # noqa: OBJECT_OK
    import shlex

    sigs = {h for h in (_harness_from_token(str(obj.get(k) or "")) for k in ("agent", "template", "model")) if h}
    argv = obj.get("argv")
    if isinstance(argv, list) and argv:
        toks = [str(a) for a in argv]
        if not _valid_exe_token(toks[0]):
            return "<conflict>"
        head = _exe_basename(toks[0])
        if head in _SHELL_BINS:
            if not (len(toks) == 3 and head in ("sh", "bash", "zsh") and toks[1] == "-c") or re.search(r"[&;|<>()`$\n\r]", toks[2]):
                return "<conflict>"
            try:
                toks = shlex.split(toks[2])
            except ValueError:
                return "<conflict>"
            if not toks or not _valid_exe_token(toks[0]) or _exe_basename(toks[0]) in _SHELL_BINS:
                return "<conflict>"
        ah = _HARNESS_EXES.get(_exe_basename(toks[0]))
        if not ah:
            return "<conflict>"
        sigs.add(ah)
    return "<conflict>" if len(sigs) > 1 else (next(iter(sigs)) if sigs else None)


def verify_resume_target(hc_bin: Optional[str], resume_id: str, selected: str, cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Verify resumed lane's actual harness matches `selected` and passes provider & disabled-harness policies."""
    import hc_lane_runner, hook_state  # noqa: E401

    actual_h: Optional[str] = None
    if hc_bin:
        g_rc, g_meta, _ = hc_lane_runner._run_hc_json(hc_bin, ["get", "--json", resume_id], timeout=10)
        t_obj = (g_meta.get("terminal") if isinstance(g_meta.get("terminal"), dict) else g_meta) if g_rc == 0 else None
        actual_h = _lane_harness_from_obj(t_obj) if isinstance(t_obj, dict) else None
    else:
        try:
            st = json.load(open(os.path.join(os.environ.get("OMO_SURFACE_BASE", "").strip() or hook_state.SURFACE_BASE, "_hc_lanes.json"), encoding="utf-8"))
            lane = (st.get("lanes") or {}).get(resume_id) if isinstance(st, dict) else None
            actual_h = _lane_harness_from_obj(lane) if isinstance(lane, dict) else None
        except (OSError, ValueError):
            actual_h = None
    if actual_h == "<conflict>" or (hc_bin and not actual_h):
        return {"ok": False, "blocked": True, "policyRefused": True, "error": f"Cannot unambiguously verify harness identity for resumed lane '{resume_id}'."}
    target = actual_h or selected
    if actual_h and actual_h != selected:
        return {"ok": False, "blocked": True, "policyRefused": True, "error": f"Cannot resume '{resume_id}' (actual harness '{actual_h}') under target harness '{selected}'."}
    allowed = mp.get_allowed_providers(cwd=cwd)
    if allowed and not mp.harness_allowed_by_providers(target, allowed):
        return {"ok": False, "blocked": True, "policyRefused": True, "error": f"Resumed lane '{resume_id}' harness '{target}' is refused by task.allowedProviders."}
    return _disabled_check(target, None, cwd) or {"ok": True, "harness": target}


def should_use_fap(selected: str, execution_mode: str, cwd: Optional[str] = None, writes: Optional[Sequence[str]] = None) -> bool:
    """Return True when POSIX `fap-drivers` should execute this local child task."""
    if selected not in FAP_SUPPORTED_HARNESSES or not fap_installer.is_local_fap_supported() or execution_mode in ("direct", "hc") or not fap_installer.status().get("usable"):
        return False
    if execution_mode == "fap" or bool(writes) or os.environ.get("OMO_PREFER_FAP_DRIVERS", "").strip() == "1":
        return True
    ch = (agy_omo_config.load_agy_omo_config(cwd=cwd)[0] or {}).get("cross_harness")
    return isinstance(ch, dict) and ch.get("prefer_fap_drivers") is True


def _extract_fap_output(read_obj: Dict[str, object]) -> Tuple[str, Optional[Dict[str, object]]]:  # noqa: OBJECT_OK
    turn_obj = read_obj.get("turn") if isinstance(read_obj.get("turn"), dict) else {}
    raw_so = turn_obj.get("structured_output")
    report = raw_so if isinstance(raw_so, dict) else (read_obj.get("report") if isinstance(read_obj.get("report"), dict) else None)
    resp = turn_obj.get("response")
    if isinstance(resp, str) and resp.strip():
        return resp.strip(), report
    for list_key in ("items", "messages"):
        items = read_obj.get(list_key)
        if isinstance(items, list):
            for msg in reversed(items):
                if isinstance(msg, dict) and msg.get("role") == "assistant":
                    txt = msg.get("text") or msg.get("content")
                    if isinstance(txt, str) and txt.strip():
                        return txt.strip(), report
    text_val = read_obj.get("text")
    if isinstance(text_val, str) and text_val.strip():
        return text_val.strip(), report
    return json.dumps(report, ensure_ascii=False) if report else "", report


def run_fap_child(selected: str, role: str, prompt: str, work_dir: str, model: Optional[str], effort: Optional[str], read_only: bool, unsafe: bool, timeout_seconds: int = 300, json_schema: Optional[str] = None, writes: Optional[Sequence[str]] = None, keep_thread: bool = False, category: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Run one structured child thread through POSIX `fap-drivers` SDK."""
    t0 = time.monotonic()
    if not fap_installer.is_local_fap_supported():
        return {"ok": False, "executionMode": "fap", "harness": selected, "fallbackEligible": True, "error": fap_installer.platform_unsupported_reason()}
    bun, fap_root = omo_paths.find_bun(), fap_installer.find_fap_drivers_root()
    if not bun or not fap_root:
        return {"ok": False, "executionMode": "fap", "harness": selected, "fallbackEligible": True, "error": "fap-drivers or bun unavailable"}
    sdk_ts = os.path.join(fap_root, "scripts", "sdk.ts")
    if not os.path.isfile(sdk_ts):
        return {"ok": False, "executionMode": "fap", "harness": selected, "fallbackEligible": True, "error": f"FAP SDK missing: {sdk_ts}"}
    parsed_schema: Optional[object] = None  # noqa: OBJECT_OK
    if json_schema:
        try:
            parsed_schema = json.loads(json_schema) if isinstance(json_schema, str) else json_schema
        except ValueError:
            parsed_schema = None
    req_payload: Dict[str, object] = {  # noqa: OBJECT_OK
        "harness": selected, "cwd": work_dir, "prompt": prompt, "permission_preset": ("read-only" if read_only else ("full-access" if unsafe else "accept-edits")),
        "model": model, "reasoning": effort, "writes": list(writes) if writes else [], "json_schema": parsed_schema,
        "wait_ms": max(1000, min(600000, int(timeout_seconds) * 1000)), "keep_thread": bool(keep_thread),
    }
    env = omo_paths.extended_env()
    env["OMO_FAP_SDK"], env["OMO_FAP_REQ"] = "file://" + os.path.abspath(sdk_ts), json.dumps(req_payload, ensure_ascii=False)
    mem_dir = omo_skills_installer.resolve_project_memory_dir(work_dir)
    if mem_dir:
        env["OMO_MEMORY_DIR"] = mem_dir
    try:
        proc = subprocess.run([bun, "-e", _FAP_RUN_JS], cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=int(timeout_seconds) + 20, env=env)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "executionMode": "fap", "harness": selected, "fallbackEligible": False, "error": str(exc), "elapsedMs": int((time.monotonic() - t0) * 1000)}
    raw = (proc.stdout or "").strip().splitlines()
    try:
        data = json.loads(raw[-1]) if raw else {}
    except ValueError:
        return {"ok": False, "executionMode": "fap", "harness": selected, "fallbackEligible": False, "error": (proc.stderr or proc.stdout or "invalid FAP JSON").strip()[:400], "elapsedMs": int((time.monotonic() - t0) * 1000)}
    if proc.returncode != 0 or not isinstance(data, dict) or not data.get("ok"):
        err_obj = data.get("error") if isinstance(data, dict) and isinstance(data.get("error"), dict) else {}
        code = str(err_obj.get("code") or "")
        phase = str(data.get("phase") or "") if isinstance(data, dict) else ""
        fb_ok = proc.returncode == 0 and phase == "pre_create" and code not in NON_FALLBACK_FAP_CODES
        return {
            "ok": False, "executionMode": "fap", "harness": selected, "role": role, "category": category,
            "threadId": data.get("threadId") if isinstance(data, dict) else None, "exitCode": proc.returncode,
            "error": err_obj or (proc.stderr or f"fap exited {proc.returncode}").strip()[:400],
            "fallbackEligible": fb_ok, "elapsedMs": int((time.monotonic() - t0) * 1000),
        }
    if not keep_thread:
        closed_obj = data.get("closed")
        if data.get("closeError") or not (isinstance(closed_obj, dict) and closed_obj.get("kind") == "ok"):
            return {
                "ok": False, "executionMode": "fap", "harness": selected, "role": role, "category": category,
                "threadId": data.get("threadId"), "sessionId": data.get("threadId"),
                "error": f"FAP temporary thread cleanup failed: {data.get('closeError') or closed_obj}",
                "fallbackEligible": False, "elapsedMs": int((time.monotonic() - t0) * 1000),
            }
    read_obj = data.get("read") if isinstance(data.get("read"), dict) else {}
    turn_obj = read_obj.get("turn") if isinstance(read_obj.get("turn"), dict) else None
    wait_obj = read_obj.get("wait") if isinstance(read_obj.get("wait"), dict) else {}
    turn_st = str(turn_obj.get("status") or "").strip().lower() if isinstance(turn_obj, dict) else ""
    state_st = str(read_obj.get("state") or "").strip().lower()
    bad_err = (turn_obj.get("error") or turn_obj.get("structured_error")) if isinstance(turn_obj, dict) else None
    if not isinstance(turn_obj, dict) or turn_st != "success" or wait_obj.get("ended") is not True or bad_err:
        return {
            "ok": False, "executionMode": "fap", "harness": selected, "role": role, "category": category,
            "threadId": data.get("threadId"), "sessionId": data.get("threadId"),
            "status": turn_st or state_st or "incomplete", "pending": wait_obj.get("ended") is False or turn_st in ("running", "queued", "pending"),
            "error": str(bad_err or f"FAP turn did not succeed (status={turn_st or state_st or 'missing'}, ended={wait_obj.get('ended')})"),
            "fallbackEligible": False, "elapsedMs": int((time.monotonic() - t0) * 1000),
        }
    out_txt, report = _extract_fap_output(read_obj)
    return {
        "ok": True, "executionMode": "fap", "harness": selected, "role": role, "category": category,
        "threadId": data.get("threadId"), "sessionId": data.get("threadId"), "resolvedModel": model,
        "resolvedEffort": effort, "readOnly": read_only, "machine": "local", "cwd": work_dir,
        "status": "success", "output": out_txt, "report": report, "fallbackEligible": False,
        "elapsedMs": int((time.monotonic() - t0) * 1000),
    }
