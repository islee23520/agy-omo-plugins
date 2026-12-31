#!/usr/bin/env python3
"""Interactive `hc` (`herdr-core`) child-lane runner for Codex and Claude Code."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
import sys
import time
import uuid
from typing import Callable, Dict, Final, List, Optional, Tuple, TypedDict

from harness_probe import HOME, IS_WIN, _extended_env, normalize_codex_model_and_tier
import harness_registry as hr
import hc_lifecycle
import hook_state

AGY_ORCH_TMPLS: Final[frozenset[str]] = frozenset({"agy", "agy-orch", "agy-carbon", "agy-neon", "agy-lane"})
_ANSI_RE: Final[re.Pattern[str]] = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_CODEX_BOOT_MARKERS: Final[Tuple[str, ...]] = ("ask codex to do anything", "context 0% used", "0% context used", "100% context left")
_CODEX_CHROME_PREF: Final[Tuple[str, ...]] = (">_", "openai codex", "codex ", "model:", "directory:", "workdir:", "tip:", "approval:", "sandbox:", "type /", "press ")
_CODEX_CHROME_SUB: Final[Tuple[str, ...]] = (*_CODEX_BOOT_MARKERS, "? for shortcuts", "for shortcuts", "ctrl+c", "tab to queue", "/model to change", "enter to send", "update available")
_BOX_CHARS: Final[str] = "╭╰│─┌└├┤┐┘═║"
_parse_template_command = hr.parse_template_command


class HcLaneError(Exception):
    """Raised on invalid `hc` interactive lane arguments or configuration."""


class HcTemplateInfo(TypedDict, total=False):
    name: str; description: str; command: str; harness: str; model: str; effort: str; serviceTier: str; readOnly: bool


def _enrich_template(name: str, desc: str, cmd: str) -> HcTemplateInfo:
    harness, model, effort, tier, read_only = _parse_template_command(cmd)
    return {"name": name, "description": desc, "command": cmd, "harness": harness, "model": model, "effort": effort, "serviceTier": tier, "readOnly": read_only}


def _templates_dir() -> str: return os.path.join((os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming")) if IS_WIN else os.path.join(HOME, ".config"), "herdr-core", "templates")


def hc_templates_catalog(hc_bin: Optional[str] = None, machine: Optional[str] = None) -> List[HcTemplateInfo]:
    """Read live `hc templates --json` (or local template files when local) with parsed harness/model metadata."""
    is_remote = bool(machine and machine != "local")
    if hc_bin:
        try:
            proc = subprocess.run([hc_bin, "templates", *(["--on", machine] if is_remote else []), "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, env=_extended_env())
            parsed_j = json.loads(proc.stdout) if (proc.returncode == 0 and proc.stdout.strip()) else None
            items = parsed_j.get("templates") if isinstance(parsed_j, dict) else None
            if isinstance(items, list):
                return [_enrich_template(str(t.get("name") or ""), str(t.get("description") or ""), str(t.get("command") or "")) for t in items if isinstance(t, dict) and t.get("name")]
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            sys.stderr.write(f"hc templates catalog fallback: {exc}\n")
    if is_remote: return []
    tdir, out = _templates_dir(), []
    for fname in (sorted(os.listdir(tdir)) if os.path.isdir(tdir) else []):
        if not fname.endswith(".md"): continue
        try: lines = open(os.path.join(tdir, fname), encoding="utf-8", errors="replace").read().splitlines()
        except OSError: continue
        meta = {ln.split(":", 1)[0].strip(): (lambda v: v[1:-1] if (len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'") else v)(ln.split(":", 1)[1].strip()) for ln in (lines[1:lines.index("---", 1)] if (lines and lines[0].strip() == "---" and "---" in lines[1:]) else []) if ":" in ln}
        out.append(_enrich_template(meta.get("name") or os.path.splitext(fname)[0], meta.get("description", ""), meta.get("command", "")))
    return out


def build_interactive_argv(selected: str, model: Optional[str], effort: Optional[str], read_only: bool, unsafe: bool, service_tier: Optional[str] = None, initial_prompt: Optional[str] = None) -> List[str]:
    """Build interactive (non-print-mode) argv for Codex or Claude Code inside `hc`."""
    if selected == "codex":
        model, service_tier = normalize_codex_model_and_tier(model, service_tier)
        perm = ["--sandbox", "read-only"] if read_only else (["--dangerously-bypass-approvals-and-sandbox"] if unsafe else ["--sandbox", "workspace-write"])
        return ["codex", "--no-daemon", *perm, *(["-m", model] if model else []), *(["-c", f'model_reasoning_effort="{effort}"'] if effort else []), *(["-c", f'service_tier="{service_tier}"'] if service_tier else []), *([initial_prompt] if (initial_prompt and initial_prompt.strip()) else [])]
    if selected == "claude": return ["claude", "--dangerously-skip-permissions", *(["--permission-mode", "plan"] if read_only else []), *(["--model", model] if model else []), *(["--effort", effort] if effort else [])]
    if selected == "omo": return ["omo", *(["--model", model] if model else []), *(["--effort", effort] if effort else [])]
    if selected == "grok":
        perm = ["--permission-mode", "plan"] if read_only else (["--always-approve"] if unsafe else ["--permission-mode", "acceptEdits"])
        return ["grok", *perm, *(["-m", model] if model else []), *(["--effort", effort] if effort else []), *([initial_prompt] if (initial_prompt and initial_prompt.strip()) else [])]
    if selected == "gemini":
        perm = ["--approval-mode", "plan"] if read_only else (["--yolo"] if unsafe else ["--approval-mode", "auto_edit"])
        return ["gemini", *perm, *(["-m", model] if model else []), *(["-i", initial_prompt] if (initial_prompt and initial_prompt.strip()) else [])]
    raise HcLaneError(f"Interactive hc lane only supports codex/claude/omo/grok/gemini, got: {selected}")


def _run_hc_json(hc_bin: str, args: List[str], timeout: int) -> Tuple[int, Dict[str, object], str]:  # noqa: OBJECT_OK
    try: proc = subprocess.run([hc_bin, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=_extended_env())
    except (OSError, subprocess.SubprocessError) as exc: return 1, {"ok": False, "error": str(exc)}, str(exc)
    raw, err = (proc.stdout or "").strip(), (proc.stderr or "").strip()
    try:
        parsed = json.loads(raw) if raw else {}
        if isinstance(parsed, dict): return proc.returncode, parsed, raw or err
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"hc json decode warning ({args[0] if args else 'hc'}): {exc}\n")
    return proc.returncode, {}, raw or err


def hc_wait(hc_bin: str, address: Optional[str] = None, children: Optional[str] = None, timeout_seconds: int = 180, output_pattern: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Execute one `hc wait --json` call on a terminal or child set."""
    cmd = ["wait", "--json", "--timeout", str(int(timeout_seconds)), *(["--children", children] if children in ("all", "any") else ([address] if address else [])), *(["--output", output_pattern] if output_pattern else [])]
    rc, data, raw = _run_hc_json(hc_bin, cmd, timeout=int(timeout_seconds) + 20)
    data.setdefault("ok", rc == 0); data.setdefault("exitCode", rc)
    if not data.get("output") and raw and not data.get("reason"): data["raw"] = raw
    return data


def hc_send(hc_bin: str, address: str, text: str, wait: bool = False, timeout_seconds: int = 180, if_status: Optional[str] = None, force: bool = False) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Send input to a live `hc` terminal, optionally waiting for its turn to settle."""
    cmd = ["send", "--json", *(["--wait", "--timeout", str(int(timeout_seconds))] if wait else []), *(["--if", if_status] if if_status in ("idle", "working") else []), *(["--force"] if force else []), address, text]
    rc, data, raw = _run_hc_json(hc_bin, cmd, timeout=(int(timeout_seconds) + 20) if wait else 20)
    data.setdefault("ok", rc == 0); data.setdefault("exitCode", rc)
    if rc != 0 and raw and "error" not in data: data["error"] = raw
    return data


def _is_hc_not_found(data: Dict[str, object], raw: str) -> bool:  # noqa: OBJECT_OK
    return hc_lifecycle._is_not_found(data, raw)


def hc_kill(hc_bin: str, address: str, remove: bool = True) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Stop a finished/unneeded `hc` child terminal and optionally remove its record."""
    k_rc, k_data, k_raw = _run_hc_json(hc_bin, ["kill", "--json", address], timeout=15)
    r_rc, r_data, r_raw = _run_hc_json(hc_bin, ["rm", "--json", address], timeout=15) if remove else (0, {}, "")
    k_ok, r_ok = (k_rc == 0 and k_data.get("ok") is not False), (not remove or (r_rc == 0 and r_data.get("ok") is not False))
    k_gone, r_gone = (not k_ok and _is_hc_not_found(k_data, k_raw)), (remove and not r_ok and _is_hc_not_found(r_data, r_raw))
    k_eff, r_eff = (k_ok or k_gone), (r_ok or r_gone)
    if address and (k_ok or k_gone or r_gone):
        hook_state.update_hc_lane_state(address, status="killed")
        if k_eff and r_eff:
            hc_lifecycle.unregister_owned_lane(address)
    detail = (k_data or k_raw) if not k_eff else ((r_data or r_raw) if not r_eff else (k_data or k_raw or r_data or r_raw))
    return {"ok": k_eff and r_eff, "address": address, "killed": k_ok, "removed": bool(remove and r_ok), "alreadyGone": k_gone or r_gone, "stateCleared": bool(address and (k_ok or k_gone or r_gone)), "detail": detail}


def _hc_read_screen(hc_bin: str, address: str, lines: int = 200) -> str:
    rc, data, _ = _run_hc_json(hc_bin, ["read", "--json", "--lines", str(int(lines)), address], timeout=15)
    if rc != 0 or (data and (data.get("ok") is False or data.get("error"))):
        return ""
    if data:
        for k in ("text", "screen", "content", "output"):
            if isinstance(data.get(k), str): return str(data[k]).strip()
    try:
        p = subprocess.run([hc_bin, "read", "--lines", str(int(lines)), address], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, env=_extended_env())
        return (p.stdout or "").strip() if p.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError): return ""


def _is_codex_empty_boot_screen(screen: str) -> bool:
    clean = _ANSI_RE.sub("", screen or "")
    if not any(m in clean.lower() for m in _CODEX_BOOT_MARKERS): return False
    for raw_ln in clean.splitlines():
        s = raw_ln.strip()
        if not s or s[0] in _BOX_CHARS: continue
        if s.startswith(("•", "●")): return False
        low = s.lower()
        if not low.strip("›> ") or low == "codex" or low.startswith(_CODEX_CHROME_PREF) or any(m in low for m in _CODEX_CHROME_SUB): continue
        if s.startswith(("~/", "/", "~\\")) or (len(s) >= 3 and s[1:3] in (":\\", ":/")): continue
        if "·" in low and any(k in low for k in ("gpt-", "codex", "sandbox", "read-only", "workspace-write", "% left", "% used")): continue
        return False
    return True


def _wait_ignoring_messages(hc_bin: str, addr: str, deadline: float, cancel_check: Optional[Callable[[], bool]] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    while True:
        if cancel_check is not None and cancel_check(): return {"ok": False, "reason": "cancelled", "status": "running"}
        rem = deadline - time.monotonic()
        if rem <= 0: return {"ok": False, "reason": "timeout", "status": "running"}
        w_res = hc_wait(hc_bin, address=addr, timeout_seconds=max(1, int(round(rem))))
        if cancel_check is not None and cancel_check(): return {"ok": False, "reason": "cancelled", "status": "running"}
        if str(w_res.get("reason") or "").strip().lower() != "message": return w_res
        left = deadline - time.monotonic()
        if left <= 0: return {"ok": False, "reason": "timeout", "status": "running"}
        time.sleep(min(0.1, left))


def extract_status_str(raw: object, fallback: object = "") -> str:  # noqa: OBJECT_OK
    """Normalize a string or dict (`{state, status}`) lane status with optional fallback."""
    if isinstance(raw, dict):
        for k in ("state", "status"):
            v = raw.get(k)
            if isinstance(v, str) and v.strip():
                return v.strip()
    elif isinstance(raw, str) and raw.strip():
        return raw.strip()
    return extract_status_str(fallback) if fallback else ""


def _get_lane_status(hc_bin: str, addr: str, fallback: object = "") -> str:  # noqa: OBJECT_OK
    _, g_data, _ = _run_hc_json(hc_bin, ["get", "--json", addr], timeout=10)
    term = (g_data.get("terminal") if isinstance(g_data.get("terminal"), dict) else g_data) or {}
    return extract_status_str(term.get("status"), fallback)


def _tmpl_compatible(t: HcTemplateInfo, selected: str, read_only: bool, model: Optional[str], effort: Optional[str], req_tier: str) -> bool:
    tmpl_tier = (str(t.get("serviceTier") or "") or "default").strip().lower()
    tier_ok = (tmpl_tier == req_tier) or (req_tier in ("fast", "priority") and tmpl_tier in ("fast", "priority"))
    eff_ok = (not effort) or (t.get("effort") == effort) or (selected == "claude" and effort == "medium" and not t.get("effort"))
    return t.get("harness") == selected and bool(t.get("readOnly")) == bool(read_only) and tier_ok and (not model or t.get("model") == model) and eff_ok


def _pick_template(catalog: List[HcTemplateInfo], selected: str, read_only: bool, rec_tmpl: Optional[str], model: Optional[str], effort: Optional[str], machine: Optional[str], has_explicit: bool, service_tier: Optional[str] = None) -> Optional[str]:
    req_tier = (service_tier or "default").strip().lower()
    want_fast = req_tier in ("fast", "priority")
    eff_rec = (f"{rec_tmpl}-fast" if rec_tmpl in ("codex-sol", "codex-quick") else rec_tmpl) if want_fast else (rec_tmpl[:-5] if rec_tmpl in ("codex-sol-fast", "codex-quick-fast") else rec_tmpl)
    if req_tier not in ("default", "fast", "priority"): return None
    if machine and machine != "local":
        if not eff_rec or eff_rec in AGY_ORCH_TMPLS or (want_fast and eff_rec not in ("codex-sol-fast", "codex-quick-fast")): return None
        hit = next((t for t in catalog if t.get("name") == eff_rec), None)
        return eff_rec if (hit is not None and _tmpl_compatible(hit, selected, read_only, model, effort, req_tier)) else None
    matches = [t for t in catalog if _tmpl_compatible(t, selected, read_only, model, effort, req_tier)]
    if not matches: return None
    hit_name = next((str(t["name"]) for t in matches if t.get("name") == eff_rec), None) if (not has_explicit and eff_rec) else None
    return hit_name or (str(matches[0]["name"]) if (has_explicit or model or not eff_rec) else None)


def hc_run_lane(hc_bin: str, selected: str, role: str, prompt: str, work_dir: Optional[str], model: Optional[str], effort: Optional[str], read_only: bool, unsafe: bool, recommended_template: Optional[str], machine: Optional[str] = None, resume_id: Optional[str] = None, timeout_seconds: int = 300, keep_lane: bool = True, explicit_override: bool = False, conv_id: Optional[str] = None, category: Optional[str] = None, service_tier: Optional[str] = None, kill_on_timeout: bool = False, cancel_check: Optional[Callable[[], bool]] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Launch or resume a persistent interactive `hc` child lane and return screen output + lane address."""
    t0, target_machine, eff_cat = time.monotonic(), machine if (machine and machine != "local") else None, (category or role or "").strip()
    eff_conv = str(conv_id or os.environ.get("AGY_CONVERSATION_ID") or os.environ.get("OMO_CONVERSATION_ID") or "").strip()
    if resume_id:
        res_mdl = f"{model} ({effort})" if (model and effort and effort.lower() not in model.lower()) else (model or recommended_template or selected)
        deadline = time.monotonic() + max(1, int(timeout_seconds))
        s_res = hc_send(hc_bin, resume_id, prompt, wait=True, timeout_seconds=timeout_seconds)
        if str(s_res.get("reason") or "").strip().lower() == "message":
            s_res = _wait_ignoring_messages(hc_bin, resume_id, deadline, cancel_check=cancel_check)
        st_raw = extract_status_str(s_res.get("status")).lower()
        is_rejected = (s_res.get("sent") is False) or bool(s_res.get("rejected"))
        is_failed = st_raw in ("failed", "blocked", "error")
        is_to = (str(s_res.get("reason") or "").strip().lower() == "timeout") and not is_rejected and not is_failed
        res_ok = (not is_rejected) and (not is_failed) and (bool(s_res.get("ok")) or is_to)
        res_st = "rejected" if is_rejected else (st_raw if is_failed else ("running" if is_to else (st_raw if st_raw in ("done", "completed", "failed", "blocked", "error", "idle") else ("done" if s_res.get("ok") else ""))))
        if res_st and res_st != "rejected":
            hook_state.update_hc_lane_state(resume_id, machine=target_machine or "local", status=res_st, cwd=work_dir or "", conv_id=eff_conv, model=res_mdl, task=" ".join(str(prompt or "").split())[:56], category=eff_cat, create=False, owned=False)
        return {"ok": res_ok, "executionMode": "hc-lane", "harness": selected, "role": role, "laneAddress": resume_id, "sessionId": resume_id, "machine": target_machine or "local", "cwd": work_dir, "status": res_st or "unknown", "waitReason": ("timeout" if is_to else str(s_res.get("reason") or "")), "output": _hc_read_screen(hc_bin, resume_id, lines=200), "keepLane": keep_lane, "elapsedMs": int((time.monotonic() - t0) * 1000)}

    model, service_tier = normalize_codex_model_and_tier(model, service_tier) if selected == "codex" else (model, service_tier)
    catalog = hc_templates_catalog(hc_bin, machine=target_machine) if target_machine else hc_templates_catalog(hc_bin)
    chosen_tmpl = _pick_template(catalog, selected, read_only, recommended_template, model, effort, target_machine, explicit_override, service_tier=service_tier)
    lane_name = re.sub(r"[^a-z0-9_-]", "-", f"{selected[:6]}-{role[:5]}-{uuid.uuid4().hex[:6]}".lower())[:32]
    spawn_flags, parent_addr = hc_lifecycle.build_spawn_flags(hc_bin, cwd=work_dir or os.getcwd(), target_machine=target_machine, outlive_parent=False, conv_id=eff_conv)
    cmd = ["run", "--bg", "--json", "--name", lane_name, *(["--cwd", work_dir] if work_dir else []), *(["--on", target_machine] if target_machine else []), *(["--label", f"category={eff_cat}"] if eff_cat else []), *spawn_flags]
    inline_codex_prompt = bool(not chosen_tmpl and selected == "codex" and prompt and prompt.strip())
    cmd.extend([chosen_tmpl, prompt] if chosen_tmpl else ["--", *build_interactive_argv(selected, model, effort, read_only, unsafe, service_tier=service_tier, initial_prompt=(prompt if inline_codex_prompt else None))])
    l_rc, l_data, l_raw = _run_hc_json(hc_bin, cmd, timeout=30)
    confirmed_id = str(l_data.get("address") or l_data.get("id") or "").strip()
    raw_id = confirmed_id or lane_name
    addr = f"{target_machine}/{raw_id}" if (target_machine and "/" not in raw_id) else raw_id
    first_msg = l_data.get("first_message")
    blocked = bool(l_data.get("blocked")) or (isinstance(first_msg, dict) and first_msg.get("sent") is False)
    if l_rc != 0 or blocked or l_data.get("ok") is False or l_data.get("error"):
        scr = _hc_read_screen(hc_bin, addr, lines=60) if (blocked and confirmed_id) else ""
        spawned = bool(confirmed_id)
        k_res = hc_kill(hc_bin, addr, remove=True) if spawned else {}
        return {"ok": False, **({"blocked": True} if blocked else {}), **({"firstMessage": first_msg} if isinstance(first_msg, dict) else {}), **({"killed": bool(k_res.get("ok"))} if spawned else {}), "executionMode": "hc-lane", "harness": selected, "template": chosen_tmpl, "laneAddress": addr, "error": l_data.get("error") or l_raw or f"hc run exit {l_rc}", "output": scr, "elapsedMs": int((time.monotonic() - t0) * 1000)}
    if confirmed_id: hc_lifecycle.register_owned_lane(addr, outlive=False)
    cat_item = next((t for t in catalog if t.get("name") == chosen_tmpl), {}) if chosen_tmpl else {}
    eff_tier, dm, de = service_tier or str(cat_item.get("serviceTier") or "") or None, model or str(cat_item.get("model") or ""), effort or str(cat_item.get("effort") or "")
    tier_tag = f"{de}, {eff_tier}" if (de and eff_tier in ("fast", "priority")) else (de or (eff_tier if eff_tier in ("fast", "priority") else ""))
    exact_mdl = f"{dm} ({tier_tag})" if (dm and tier_tag and tier_tag.lower() not in dm.lower()) else (dm or chosen_tmpl or selected)
    hook_state.update_hc_lane_state(addr, template=chosen_tmpl or selected, machine=target_machine or "local", status="running", cwd=work_dir or "", conv_id=eff_conv, model=exact_mdl, task=" ".join(str(prompt or "").split())[:56], category=eff_cat)
    deadline, wait_done = time.monotonic() + max(1, int(timeout_seconds)), False
    try:
        if not chosen_tmpl and not inline_codex_prompt:
            _wait_ignoring_messages(hc_bin, addr, min(deadline, time.monotonic() + 45), cancel_check=cancel_check)
            s_res = hc_send(hc_bin, addr, prompt, wait=False)
            if not s_res.get("ok") or s_res.get("sent") is False or s_res.get("rejected"):
                scr, k_res = _hc_read_screen(hc_bin, addr, lines=60), hc_kill(hc_bin, addr, remove=True)
                wait_done = True
                return {"ok": False, "killed": bool(k_res.get("ok")), "executionMode": "hc-lane", "harness": selected, "laneAddress": addr, "error": s_res.get("error") or "Failed initial hc send", "output": scr, "elapsedMs": int((time.monotonic() - t0) * 1000)}
        w_res, status, wait_reason, screen, boot_sent, boot_retries, boot_rejected = {}, "", "", "", False, 0, False
        while True:
            w_res = _wait_ignoring_messages(hc_bin, addr, deadline, cancel_check=cancel_check)
            wait_reason = str(w_res.get("reason") or "")
            w_st = extract_status_str(w_res.get("status")).lower()
            polled_st, screen = _get_lane_status(hc_bin, addr, w_st), _hc_read_screen(hc_bin, addr, lines=200)
            status = w_st if w_st in ("blocked", "error", "failed") else polled_st
            rem = deadline - time.monotonic()
            if selected == "codex" and status.lower() == "idle" and wait_reason.lower() not in ("timeout", "cancelled") and (time.monotonic() - t0) < 20.0 and _is_codex_empty_boot_screen(screen) and boot_retries < 2 and rem > 0.5:
                boot_retries += 1
                time.sleep(min(1.0, rem * 0.25))
                st2, scr2 = _get_lane_status(hc_bin, addr), _hc_read_screen(hc_bin, addr, lines=200)
                if st2.lower() in ("blocked", "error", "failed"): status, screen = st2, scr2; break
                if st2.lower() in ("working", "running", "busy") or not scr2.strip(): continue
                if not _is_codex_empty_boot_screen(scr2): status, screen = st2 or status, scr2; break
                if not boot_sent and prompt and prompt.strip() and st2.lower() in ("", "idle"):
                    boot_sent, s2 = True, hc_send(hc_bin, addr, prompt, wait=False, if_status="idle")
                    if s2.get("ok") is False or s2.get("sent") is False or s2.get("rejected"): boot_rejected = True; break
                    if (left := deadline - time.monotonic()) > 0: time.sleep(min(0.2, left))
                continue
            break
        wait_done = True
    finally:
        if not wait_done:
            hc_kill(hc_bin, addr, remove=True)
    st_low = status.lower()
    ok = (st_low not in ("blocked", "error", "failed")) and (wait_reason.lower() not in ("timeout", "cancelled")) and (not boot_rejected) and not (selected == "codex" and (not screen.strip() or _is_codex_empty_boot_screen(screen))) and (bool(w_res.get("ok")) or st_low in ("idle", "done", "finished"))
    should_kill = (wait_reason == "cancelled") or (not keep_lane) or (kill_on_timeout and wait_reason == "timeout")
    kill_res: Optional[Dict[str, object]] = None  # noqa: OBJECT_OK
    if should_kill: kill_res = hc_kill(hc_bin, addr, remove=True)
    else: hook_state.update_hc_lane_state(addr, status=hr.resolve_lane_final_status(ok, wait_reason, status))
    killed_ok = bool(kill_res.get("ok")) if kill_res is not None else False
    return {"ok": ok, **({"killed": killed_ok} if should_kill else {}), **({"killError": kill_res.get("detail")} if (should_kill and not killed_ok and kill_res is not None) else {}), **({"parentTerminal": parent_addr} if parent_addr else {}), "executionMode": "hc-lane", "harness": selected, "role": role, "template": chosen_tmpl, "resolvedModel": model, "resolvedEffort": effort, "serviceTier": eff_tier, "laneAddress": addr, "sessionId": addr, "machine": target_machine or "local", "cwd": work_dir, "status": status or "unknown", "waitReason": wait_reason, "output": screen, "keepLane": keep_lane and not should_kill, "cleanupHint": f"hc kill {addr} && hc rm {addr}", "elapsedMs": int((time.monotonic() - t0) * 1000), "rawCommand": None if chosen_tmpl else shlex.join(build_interactive_argv(selected, model, effort, read_only, unsafe, service_tier=service_tier))}
