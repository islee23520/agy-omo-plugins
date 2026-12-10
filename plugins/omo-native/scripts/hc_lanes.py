#!/usr/bin/env python3
"""Remote `hc` machine probing, delegation, and persistent lane management."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import time
from typing import Final, Optional

import hc_lane_runner
import hook_state
import omo_model_policy as mp
from harness_probe import _extended_env, find_binary

AGY_ORCHESTRATOR_TEMPLATES: Final[frozenset[str]] = frozenset({"agy", "agy-orch", "agy-carbon", "agy-neon", "agy-lane"})
ASTRA_TEMPLATES: Final[frozenset[str]] = frozenset({"codex-astra", "codex-reviewer"})


def hc_orchestration_status(hc_bin: Optional[str] = None) -> dict[str, object]:  # noqa: OBJECT_OK
    """Return active `hc` orchestration default status for the current host."""
    resolved_hc = hc_bin if hc_bin is not None else find_binary("hc")
    disabled = os.environ.get("OMO_DISABLE_HC_LANES", "").strip() == "1"
    enabled = bool(resolved_hc) and not disabled
    mode = "hc-default" if enabled else ("disabled-by-env" if resolved_hc else "direct-fallback")
    tmpl_count = len(hc_lane_runner.hc_templates_catalog(resolved_hc)) if resolved_hc else 0
    return {
        "enabled": enabled,
        "mode": mode,
        "defaultExecutionMode": "hc" if enabled else "direct",
        "hcAvailable": bool(resolved_hc),
        "templatesCount": tmpl_count,
    }


def _template_uses_astra(template: str, hc_bin: str | None) -> bool:
    if template in ASTRA_TEMPLATES or mp.is_astra_model(template):
        return True
    for item in hc_lane_runner.hc_templates_catalog(hc_bin):
        if item.get("name") == template and mp.is_astra_model(item.get("model") or item.get("command")):
            return True
    return False


def _is_remote_unix(hc_bin: str, machine: str) -> bool:
    u = subprocess.run([hc_bin, "exec", "--on", machine, "--timeout", "10", "uname", "-s"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=12)
    return u.returncode == 0 and any(k in u.stdout.lower() for k in ("darwin", "linux"))


def _probe_remote_harnesses(hc_bin: str, machine: str) -> tuple[str, dict[str, str | None]]:
    if _is_remote_unix(hc_bin, machine):
        p = subprocess.run(
            [
                hc_bin, "exec", "--on", machine, "--timeout", "10", "sh", "-lc",
                'export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"; '
                'echo "codex=$(command -v codex || true)|claude=$(command -v claude || true)|agy=$(command -v agy || true)"',
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=12,
        )
        parsed: dict[str, str | None] = {}
        for part in (p.stdout or "").strip().split("|"):
            if "=" in part:
                k, v = part.split("=", 1)
                parsed[k] = v or None
        return "unix", parsed

    p = subprocess.run(
        [hc_bin, "exec", "--on", machine, "--timeout", "10", "cmd", "/c", "where codex 2>nul & echo --- & where claude 2>nul & echo --- & where agy 2>nul"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=12,
    )
    secs = (p.stdout or "").split("---")
    parsed_win: dict[str, str | None] = {}
    for idx, key in enumerate(("codex", "claude", "agy")):
        chunk = secs[idx] if idx < len(secs) else ""
        lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
        parsed_win[key] = lines[0] if lines else None
    return "windows", parsed_win


def _probe_remote_machines(hc_bin: str) -> list[dict[str, object]]:  # noqa: OBJECT_OK
    remotes: list[dict[str, object]] = []  # noqa: OBJECT_OK
    try:
        res = subprocess.run([hc_bin, "machine", "ls", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        if res.returncode != 0:
            return remotes
        machines = (json.loads(res.stdout) or {}).get("machines") or []
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return remotes

    for m in machines:
        name = m.get("name")
        state = m.get("state")
        if not name:
            continue
        if state != "connected":
            remotes.append({"machine": name, "state": state, "why": m.get("why")})
            continue
        os_kind, harnesses = _probe_remote_harnesses(hc_bin, str(name))
        remotes.append({"machine": name, "state": "connected", "os": os_kind, "harnesses": harnesses})
    return remotes


def _run_remote(
    machine: str,
    harness: str,
    role: str,
    prompt: str,
    cwd: str | None,
    model: str | None,
    effort: str | None,
    resume_id: str | None,
    timeout_seconds: int,
    fallback: str,
    unsafe: bool,
    category: str | None = None,
) -> dict[str, object]:  # noqa: OBJECT_OK
    hc_bin = find_binary("hc")
    if not hc_bin:
        return {"ok": False, "error": "hc binary not found locally for remote delegation."}

    remote_args = [
        "run", "--harness", harness, "--role", role,
        "--prompt-stdin", "--fallback", fallback, "--timeout", str(int(timeout_seconds)),
    ]
    for flag, val in (("--category", category), ("--cwd", cwd), ("--model", model), ("--effort", effort), ("--resume-id", resume_id)):
        if val:
            remote_args.extend([flag, val])
    if unsafe:
        remote_args.append("--unsafe")

    hc_timeout = str(min(600, int(timeout_seconds) + 10))
    if _is_remote_unix(hc_bin, machine):
        quoted = " ".join(shlex.quote(a) for a in remote_args)
        shell_cmd = (
            'export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"; '
            f'python3 -I "$HOME/.gemini/config/plugins/omo-native/scripts/external_agents.py" {quoted}'
        )
        hc_cmd = [hc_bin, "exec", "--on", machine, "--stdin", "--timeout", hc_timeout, "sh", "-lc", shell_cmd]
    else:
        script_path = r"%USERPROFILE%\.gemini\config\plugins\omo-native\scripts\external_agents.py"
        hc_cmd = [hc_bin, "exec", "--on", machine, "--stdin", "--timeout", hc_timeout, "cmd", "/c", "python", "-X", "utf8", "-I", script_path] + remote_args

    t0 = time.monotonic()
    res = subprocess.run(hc_cmd, input=prompt, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=int(timeout_seconds) + 20)
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    out_raw = (res.stdout or "").strip()
    try:
        parsed = json.loads(out_raw)
        if isinstance(parsed, dict):
            parsed.setdefault("machine", machine)
            return parsed
    except json.JSONDecodeError:
        return {
            "ok": res.returncode == 0,
            "harness": harness,
            "machine": machine,
            "exitCode": res.returncode,
            "output": out_raw or (res.stderr or "").strip(),
            "elapsedMs": elapsed_ms,
        }
    return {"ok": res.returncode == 0, "harness": harness, "machine": machine, "exitCode": res.returncode, "output": out_raw, "elapsedMs": elapsed_ms}


def _template_model_label(template: str, hc_bin: Optional[str] = None) -> str:
    for item in hc_lane_runner.hc_templates_catalog(hc_bin):
        if item.get("name") == template and str(item.get("model") or "").strip():
            mdl, eff = str(item["model"]).strip(), str(item.get("effort") or "").strip()
            return f"{mdl} ({eff})" if (eff and eff.lower() not in mdl.lower()) else mdl
    return template


def _task_summary(name: str | None, prompt: str) -> str:
    first_ln = next((ln.strip() for ln in str(prompt or "").splitlines() if ln.strip()), "")
    return " ".join(first_ln.split())[:56] if first_ln else str(name or "").strip()[:56]


def hc_launch(
    template: str,
    prompt: str,
    cwd: str | None = None,
    name: str | None = None,
    machine: str | None = None,
    allow_agy_orchestrator: bool = False,
    orchestrator_reason: str | None = None,
    category: str | None = None,
    conv_id: str | None = None,
) -> dict[str, object]:  # noqa: OBJECT_OK
    """Launch a persistent `hc run --bg` worker/reviewer lane with subordinate-agy & Astra guardrails."""
    if template in AGY_ORCHESTRATOR_TEMPLATES:
        if not (allow_agy_orchestrator and str(orchestrator_reason or "").strip()):
            return {
                "ok": False,
                "blocked": True,
                "policy": "no-subordinate-agy-under-hc",
                "error": (
                    f"Template '{template}' spawns an Antigravity (`agy`) lane under `hc`, which is reserved "
                    "ONLY for independent multi-lane Orchestrators. Use Codex/Claude worker templates instead "
                    "(codex-sol, codex-astra, codex-reviewer, codex-quick, claude-worker, claude-opus, "
                    "claude-architect, claude-reviewer, claude-quick), or pass allow_agy_orchestrator=True "
                    "with a non-empty orchestrator_reason if this lane truly needs its own Orchestrator."
                ),
            }
    hc_bin = find_binary("hc")
    if not hc_bin:
        return {"ok": False, "error": "hc binary not found."}
    if _template_uses_astra(template, hc_bin):
        policy = mp.get_astra_policy()
        if policy["mode"] == "off":
            return {"ok": False, "blocked": True, "policy": "astra-disabled-by-config", "error": f"Template '{template}' uses Astra, which is disabled in ~/.omo/omo.jsonc. Use claude-opus, claude-reviewer, or codex-sol instead (or run `agy-omo config astra restrained`)."}
        if category:
            ok_cat, why = mp.is_astra_permitted(category)
            if not ok_cat:
                return {"ok": False, "blocked": True, "policy": "astra-restrained-category", "error": f"Template '{template}' uses Astra ({why}). Use codex-sol or claude-worker for '{category}'."}
        ok_cap, active, cap = mp.check_astra_concurrency(hc_bin)
        if not ok_cap:
            return {"ok": False, "blocked": True, "policy": "astra-concurrency-limit", "error": f"Active Astra hc lanes ({active}) reached omo.jsonc task.model_concurrency limit ({cap}). Wait for it to finish or use codex-sol / claude-opus."}
    cmd = [hc_bin, "run", "--bg", "--json"]
    if name:
        cmd.extend(["--name", name])
    if cwd:
        cmd.extend(["--cwd", cwd])
    if machine and machine != "local":
        cmd.extend(["--on", machine])
    if category:
        cmd.extend(["--label", f"category={category}"])
    cmd.extend([template, prompt])
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20, env=_extended_env())
    raw = (res.stdout or "").strip()
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            raw_id = str(parsed.get("address") or parsed.get("id") or name or "")
            addr = f"{machine}/{raw_id}" if (machine and machine != "local" and raw_id and "/" not in raw_id) else raw_id
            if addr:
                parsed.setdefault("laneAddress", addr)
                eff_conv = str(conv_id or os.environ.get("AGY_CONVERSATION_ID") or os.environ.get("OMO_CONVERSATION_ID") or "").strip()
                hook_state.update_hc_lane_state(addr, template=template, machine=machine or "local", status="running", cwd=os.path.abspath(cwd or os.getcwd()), conv_id=eff_conv, model=_template_model_label(template, hc_bin), task=_task_summary(name, prompt), category=category or "")
            first_msg = parsed.get("first_message")
            if isinstance(first_msg, dict) and first_msg.get("sent") is False:
                parsed["ok"] = False
                parsed["blocked"] = True
                parsed["firstMessage"] = first_msg
            else:
                parsed.setdefault("ok", res.returncode == 0)
            return parsed
    except json.JSONDecodeError:
        return {"ok": res.returncode == 0, "output": raw or (res.stderr or "").strip()}
    return {"ok": res.returncode == 0, "output": raw or (res.stderr or "").strip()}


def hc_status(address: str | None = None, lines: int = 60) -> dict[str, object]:  # noqa: OBJECT_OK
    """Inspect live `hc` terminals/machines and optional terminal tail output."""
    hc_bin = find_binary("hc")
    if not hc_bin:
        return {"ok": False, "error": "hc binary not found."}
    ls_res = subprocess.run([hc_bin, "ls", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15, env=_extended_env())
    if ls_res.returncode != 0:
        return {"ok": False, "error": (ls_res.stderr or ls_res.stdout or "").strip()}
    data = json.loads(ls_res.stdout)
    out: dict[str, object] = {"ok": True, "terminals": data.get("terminals") or [], "machines": data.get("machines") or []}  # noqa: OBJECT_OK
    if address:
        get_res = subprocess.run([hc_bin, "get", address], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, env=_extended_env())
        read_res = subprocess.run([hc_bin, "read", "--lines", str(int(lines)), address], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10, env=_extended_env())
        try:
            out["detail"] = json.loads(get_res.stdout)
        except json.JSONDecodeError:
            out["detail"] = get_res.stdout.strip()
        out["tail"] = read_res.stdout
    return out
