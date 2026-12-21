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
from typing import Dict, Final, List, Optional, Tuple, TypedDict

from harness_probe import HOME, IS_WIN, _extended_env, normalize_codex_model_and_tier
import hook_state

AGY_ORCH_TMPLS: Final[frozenset[str]] = frozenset({"agy", "agy-orch", "agy-carbon", "agy-neon", "agy-lane"})
MODEL_FLAG_RE: Final[re.Pattern[str]] = re.compile(r"(?:^|\s)(?:-m|--model)\s+([^\s\"']+|\"[^\"]+\"|'[^']+')")
EFFORT_RE: Final[re.Pattern[str]] = re.compile(r"(?:model_reasoning_effort\s*=\s*[\"']?([a-z0-9_-]+)[\"']?|--effort\s+([a-z0-9_-]+))")
SERVICE_TIER_RE: Final[re.Pattern[str]] = re.compile(r"service_tier\s*=\s*[\"']?([a-z0-9_-]+)[\"']?")


class HcLaneError(Exception):
    """Raised on invalid `hc` interactive lane arguments or configuration."""


class HcTemplateInfo(TypedDict, total=False):
    name: str
    description: str
    command: str
    harness: str
    model: str
    effort: str
    serviceTier: str
    readOnly: bool


def _parse_template_command(cmd_text: str) -> Tuple[str, str, str, str, bool]:
    low = cmd_text.lower()
    head = os.path.basename(low.strip().split()[0]) if low.strip() else ""
    harness = next((h for h in ("codex", "claude", "agy") if h in head or re.search(rf"\b{h}\b", low)), "")
    read_only = any(flag in low for flag in ("--sandbox read-only", "--permission-mode plan", "--mode plan"))
    m_mod, m_eff, m_tier = MODEL_FLAG_RE.search(cmd_text), EFFORT_RE.search(cmd_text), SERVICE_TIER_RE.search(cmd_text)
    model = m_mod.group(1).strip("\"'") if m_mod else ""
    effort = (m_eff.group(1) or m_eff.group(2) or "").strip() if m_eff else ""
    tier = (m_tier.group(1).strip("\"'").lower() if m_tier else "")
    return harness, model, effort, tier, read_only


def _enrich_template(name: str, desc: str, cmd: str) -> HcTemplateInfo:
    harness, model, effort, tier, read_only = _parse_template_command(cmd)
    return {"name": name, "description": desc, "command": cmd, "harness": harness, "model": model, "effort": effort, "serviceTier": tier, "readOnly": read_only}


def _templates_dir() -> str:
    if IS_WIN:
        appdata = os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming")
        return os.path.join(appdata, "herdr-core", "templates")
    return os.path.join(HOME, ".config", "herdr-core", "templates")


def hc_templates_catalog(hc_bin: Optional[str] = None) -> List[HcTemplateInfo]:
    """Read live `hc templates --json` (or local template files) with parsed harness/model metadata."""
    if hc_bin:
        try:
            proc = subprocess.run([hc_bin, "templates", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, env=_extended_env())
            if proc.returncode == 0 and proc.stdout.strip():
                items = (json.loads(proc.stdout) or {}).get("templates") or []
                if isinstance(items, list):
                    return [
                        _enrich_template(str(t.get("name") or ""), str(t.get("description") or ""), str(t.get("command") or ""))
                        for t in items
                        if isinstance(t, dict) and t.get("name")
                    ]
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            sys.stderr.write(f"hc templates catalog fallback: {exc}\n")

    tdir = _templates_dir()
    if not os.path.isdir(tdir):
        return []
    out: List[HcTemplateInfo] = []
    for fname in sorted(os.listdir(tdir)):
        if not fname.endswith(".md"):
            continue
        meta: Dict[str, str] = {}
        try:
            with open(os.path.join(tdir, fname), encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except OSError:
            continue
        if lines and lines[0].strip() == "---":
            for ln in lines[1:]:
                if ln.strip() == "---":
                    break
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    meta[k.strip()] = v.strip().strip("\"'")
        name = meta.get("name") or os.path.splitext(fname)[0]
        out.append(_enrich_template(name, meta.get("description", ""), meta.get("command", "")))
    return out


def build_interactive_argv(selected: str, model: Optional[str], effort: Optional[str], read_only: bool, unsafe: bool, service_tier: Optional[str] = None) -> List[str]:
    """Build interactive (non-print-mode) argv for Codex or Claude Code inside `hc`."""
    if selected == "codex":
        model, service_tier = normalize_codex_model_and_tier(model, service_tier)
        perm = ["--sandbox", "read-only"] if read_only else (
            ["--dangerously-bypass-approvals-and-sandbox"] if unsafe else ["--sandbox", "workspace-write"]
        )
        args = ["codex", "--no-daemon", *perm]
        if model:
            args.extend(["-m", model])
        if effort:
            args.extend(["-c", f'model_reasoning_effort="{effort}"'])
        if service_tier:
            args.extend(["-c", f'service_tier="{service_tier}"'])
        return args
    if selected == "claude":
        return [
            "claude", "--dangerously-skip-permissions",
            *(["--permission-mode", "plan"] if read_only else []),
            *(["--model", model] if model else []),
            *(["--effort", effort] if effort else []),
        ]
    raise HcLaneError(f"Interactive hc lane only supports codex/claude, got: {selected}")


def _run_hc_json(hc_bin: str, args: List[str], timeout: int) -> Tuple[int, Dict[str, object], str]:  # noqa: OBJECT_OK
    try:
        proc = subprocess.run([hc_bin, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=_extended_env())
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, {"ok": False, "error": str(exc)}, str(exc)
    raw = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    try:
        parsed = json.loads(raw) if raw else {}
        if isinstance(parsed, dict):
            return proc.returncode, parsed, raw or err
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"hc json decode warning ({args[0] if args else 'hc'}): {exc}\n")
    return proc.returncode, {}, raw or err


def hc_wait(hc_bin: str, address: Optional[str] = None, children: Optional[str] = None, timeout_seconds: int = 180, output_pattern: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Execute one `hc wait --json` call on a terminal or child set."""
    cmd = ["wait", "--json", "--timeout", str(int(timeout_seconds))]
    if children in ("all", "any"):
        cmd.extend(["--children", children])
    elif address:
        cmd.append(address)
    if output_pattern:
        cmd.extend(["--output", output_pattern])
    rc, data, raw = _run_hc_json(hc_bin, cmd, timeout=int(timeout_seconds) + 20)
    data.setdefault("ok", rc == 0)
    data.setdefault("exitCode", rc)
    if not data.get("output") and raw and not data.get("reason"):
        data["raw"] = raw
    return data


def hc_send(hc_bin: str, address: str, text: str, wait: bool = False, timeout_seconds: int = 180, if_status: Optional[str] = None, force: bool = False) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Send input to a live `hc` terminal, optionally waiting for its turn to settle."""
    cmd = ["send", "--json"]
    if wait:
        cmd.extend(["--wait", "--timeout", str(int(timeout_seconds))])
    if if_status in ("idle", "working"):
        cmd.extend(["--if", if_status])
    if force:
        cmd.append("--force")
    cmd.extend([address, text])
    wait_budget = (int(timeout_seconds) + 20) if wait else 20
    rc, data, raw = _run_hc_json(hc_bin, cmd, timeout=wait_budget)
    data.setdefault("ok", rc == 0)
    data.setdefault("exitCode", rc)
    if rc != 0 and raw and "error" not in data:
        data["error"] = raw
    return data


def hc_kill(hc_bin: str, address: str, remove: bool = True) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Stop a finished/unneeded `hc` child terminal and optionally remove its record."""
    k_rc, k_data, k_raw = _run_hc_json(hc_bin, ["kill", "--json", address], timeout=15)
    r_rc = 0
    if remove:
        r_rc, _, _ = _run_hc_json(hc_bin, ["rm", "--json", address], timeout=15)
    if k_rc == 0:
        hook_state.update_hc_lane_state(address, status="killed")
    return {"ok": k_rc == 0 and (not remove or r_rc == 0), "address": address, "killed": k_rc == 0, "removed": bool(remove and r_rc == 0), "detail": k_data or k_raw}


def _hc_read_screen(hc_bin: str, address: str, lines: int = 200) -> str:
    rc, data, raw = _run_hc_json(hc_bin, ["read", "--json", "--lines", str(int(lines)), address], timeout=15)
    if data:
        for key in ("text", "screen", "content", "output"):
            val = data.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    if rc == 0 or raw:
        plain = subprocess.run([hc_bin, "read", "--lines", str(int(lines)), address], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, env=_extended_env())
        return (plain.stdout or raw).strip()
    return ""


def _pick_template(catalog: List[HcTemplateInfo], selected: str, read_only: bool, rec_tmpl: Optional[str], model: Optional[str], effort: Optional[str], machine: Optional[str], has_explicit: bool, service_tier: Optional[str] = None) -> Optional[str]:
    want_fast = (service_tier or "").strip().lower() in ("fast", "priority")
    eff_rec = (f"{rec_tmpl}-fast" if rec_tmpl in ("codex-sol", "codex-quick") else rec_tmpl) if want_fast else (rec_tmpl[:-5] if rec_tmpl in ("codex-sol-fast", "codex-quick-fast") else rec_tmpl)
    if machine and machine != "local":
        bad_tier = (service_tier and service_tier not in ("default", "fast", "priority")) or (want_fast and eff_rec not in ("codex-sol-fast", "codex-quick-fast"))
        return None if bad_tier else (eff_rec if (eff_rec and eff_rec not in AGY_ORCH_TMPLS) else None)
    if service_tier and not want_fast and service_tier != "default":
        return None
    matches = [t for t in catalog if t.get("harness") == selected and bool(t.get("readOnly")) == bool(read_only) and (t.get("serviceTier") in ("fast", "priority")) == want_fast]
    if has_explicit:
        return next((str(t["name"]) for t in matches if (not model or t.get("model") == model) and (not effort or not t.get("effort") or t.get("effort") == effort)), None)
    return next((str(t["name"]) for t in matches if eff_rec and t.get("name") == eff_rec), next((str(t["name"]) for t in matches if model and t.get("model") == model), None if eff_rec else (str(matches[0]["name"]) if matches else None)))


def hc_run_lane(hc_bin: str, selected: str, role: str, prompt: str, work_dir: Optional[str], model: Optional[str], effort: Optional[str], read_only: bool, unsafe: bool, recommended_template: Optional[str], machine: Optional[str] = None, resume_id: Optional[str] = None, timeout_seconds: int = 300, keep_lane: bool = True, explicit_override: bool = False, conv_id: Optional[str] = None, category: Optional[str] = None, service_tier: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Launch or resume a persistent interactive `hc` child lane and return screen output + lane address."""
    t0, target_machine, eff_cat = time.monotonic(), machine if (machine and machine != "local") else None, (category or role or "").strip()
    eff_conv = str(conv_id or os.environ.get("AGY_CONVERSATION_ID") or os.environ.get("OMO_CONVERSATION_ID") or "").strip()
    if resume_id:
        res_mdl = f"{model} ({effort})" if (model and effort and effort.lower() not in model.lower()) else (model or recommended_template or selected)
        hook_state.update_hc_lane_state(resume_id, machine=target_machine or "local", status="running", cwd=work_dir or "", conv_id=eff_conv, model=res_mdl, task=" ".join(str(prompt or "").split())[:56], category=eff_cat)
        s_res = hc_send(hc_bin, resume_id, prompt, wait=True, timeout_seconds=timeout_seconds)
        hook_state.update_hc_lane_state(resume_id, status=("done" if s_res.get("ok") else "failed"), conv_id=eff_conv)
        out = _hc_read_screen(hc_bin, resume_id, lines=200)
        return {"ok": bool(s_res.get("ok")), "executionMode": "hc-lane", "harness": selected, "role": role, "laneAddress": resume_id, "sessionId": resume_id, "machine": target_machine or "local", "cwd": work_dir, "output": out, "keepLane": keep_lane, "elapsedMs": int((time.monotonic() - t0) * 1000)}

    model, service_tier = normalize_codex_model_and_tier(model, service_tier) if selected == "codex" else (model, service_tier)
    catalog = hc_templates_catalog(hc_bin)
    chosen_tmpl = _pick_template(catalog, selected, read_only, recommended_template, model, effort, target_machine, explicit_override, service_tier=service_tier)
    lane_name = re.sub(r"[^a-z0-9_-]", "-", f"{selected[:6]}-{role[:5]}-{uuid.uuid4().hex[:6]}".lower())[:32]
    cmd = ["run", "--bg", "--json", "--name", lane_name]
    if work_dir:
        cmd.extend(["--cwd", work_dir])
    if target_machine:
        cmd.extend(["--on", target_machine])
    if eff_cat:
        cmd.extend(["--label", f"category={eff_cat}"])
    if chosen_tmpl:
        cmd.extend([chosen_tmpl, prompt])
    else:
        cmd.extend(["--", *build_interactive_argv(selected, model, effort, read_only, unsafe, service_tier=service_tier)])

    l_rc, l_data, l_raw = _run_hc_json(hc_bin, cmd, timeout=30)
    raw_id = str(l_data.get("address") or l_data.get("id") or lane_name)
    addr = f"{target_machine}/{raw_id}" if (target_machine and "/" not in raw_id) else raw_id
    if l_rc != 0:
        return {"ok": False, "executionMode": "hc-lane", "harness": selected, "template": chosen_tmpl, "laneAddress": addr, "error": l_data.get("error") or l_raw or f"hc run exit {l_rc}", "elapsedMs": int((time.monotonic() - t0) * 1000)}

    first_msg = l_data.get("first_message")
    if isinstance(first_msg, dict) and first_msg.get("sent") is False:
        return {"ok": False, "blocked": True, "executionMode": "hc-lane", "harness": selected, "template": chosen_tmpl, "laneAddress": addr, "firstMessage": first_msg, "output": _hc_read_screen(hc_bin, addr, lines=60), "elapsedMs": int((time.monotonic() - t0) * 1000)}
    cat_item = next((t for t in catalog if t.get("name") == chosen_tmpl), {}) if chosen_tmpl else {}
    eff_tier = service_tier or str(cat_item.get("serviceTier") or "") or None
    dm, de = model or str(cat_item.get("model") or ""), effort or str(cat_item.get("effort") or "")
    tier_tag = f"{de}, {eff_tier}" if (de and eff_tier in ("fast", "priority")) else (de or (eff_tier if eff_tier in ("fast", "priority") else ""))
    exact_mdl = f"{dm} ({tier_tag})" if (dm and tier_tag and tier_tag.lower() not in dm.lower()) else (dm or chosen_tmpl or selected)
    hook_state.update_hc_lane_state(addr, template=chosen_tmpl or selected, machine=target_machine or "local", status="running", cwd=work_dir or "", conv_id=eff_conv, model=exact_mdl, task=" ".join(str(prompt or "").split())[:56], category=eff_cat)
    if not chosen_tmpl:
        hc_wait(hc_bin, address=addr, timeout_seconds=45)
        s_res = hc_send(hc_bin, addr, prompt, wait=False)
        if not s_res.get("ok"):
            hook_state.update_hc_lane_state(addr, status="done")
            return {"ok": False, "executionMode": "hc-lane", "harness": selected, "laneAddress": addr, "error": s_res.get("error") or "Failed initial hc send", "output": _hc_read_screen(hc_bin, addr, lines=60), "elapsedMs": int((time.monotonic() - t0) * 1000)}

    w_res = hc_wait(hc_bin, address=addr, timeout_seconds=timeout_seconds)
    _, g_data, _ = _run_hc_json(hc_bin, ["get", "--json", addr], timeout=10)
    term_obj = g_data.get("terminal") if isinstance(g_data.get("terminal"), dict) else g_data
    status = str((term_obj or {}).get("status") or w_res.get("status") or "")
    wait_reason = str(w_res.get("reason") or "")
    screen = _hc_read_screen(hc_bin, addr, lines=200)
    ok = (status not in ("blocked", "error")) and (wait_reason != "timeout") and (bool(w_res.get("ok")) or status in ("idle", "done", "finished"))
    if not keep_lane:
        hc_kill(hc_bin, addr, remove=True)
    else:
        hook_state.update_hc_lane_state(addr, status=("done" if ok else "failed"))
    return {
        "ok": ok, "executionMode": "hc-lane", "harness": selected, "role": role, "template": chosen_tmpl,
        "resolvedModel": model, "resolvedEffort": effort, "serviceTier": eff_tier, "laneAddress": addr, "sessionId": addr,
        "machine": target_machine or "local", "cwd": work_dir, "status": status or "unknown",
        "waitReason": wait_reason, "output": screen, "keepLane": keep_lane,
        "cleanupHint": f"hc kill {addr} && hc rm {addr}", "elapsedMs": int((time.monotonic() - t0) * 1000),
        "rawCommand": None if chosen_tmpl else shlex.join(build_interactive_argv(selected, model, effort, read_only, unsafe, service_tier=service_tier)),
    }
