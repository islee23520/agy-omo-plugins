#!/usr/bin/env python3
"""Fail-closed multi-harness descriptor table, passive auth checks, env scrubbing, and fleet probes."""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from typing import Dict, Final, Iterable, List, Mapping, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict


class UnsupportedHarnessError(ValueError):
    """Raised when a harness name is not supported for the requested execution seam."""


class HarnessSpec(TypedDict):
    name: str
    exes: Tuple[str, ...]
    transport: str
    explicitOnly: bool
    envScrubPrefixes: Tuple[str, ...]


HARNESS_SPECS: Final[Dict[str, HarnessSpec]] = {
    "codex": {
        "name": "codex",
        "exes": ("codex", "codex.exe", "codex.cmd"),
        "transport": "hc-tui",
        "explicitOnly": False,
        "envScrubPrefixes": (),
    },
    "claude": {
        "name": "claude",
        "exes": ("claude", "claude.exe", "claude.cmd"),
        "transport": "hc-tui",
        "explicitOnly": False,
        "envScrubPrefixes": (),
    },
    "agy": {
        "name": "agy",
        "exes": ("agy", "agy.exe", "agy.cmd", "antigravity"),
        "transport": "agy-print",
        "explicitOnly": False,
        "envScrubPrefixes": (),
    },
    "gemini": {
        "name": "gemini",
        "exes": ("gemini", "gemini.exe", "gemini.cmd", "gemini-cli"),
        "transport": "headless-json",
        "explicitOnly": True,
        "envScrubPrefixes": (),
    },
    "omo": {
        "name": "omo",
        "exes": ("omo", "omo.exe", "omo.cmd"),
        "transport": "hc-tui",
        "explicitOnly": True,
        "envScrubPrefixes": ("PI_", "SENPI_", "OMO_"),
    },
    "grok": {
        "name": "grok",
        "exes": ("grok", "grok.exe", "grok.cmd"),
        "transport": "hc-tui",
        "explicitOnly": False,
        "envScrubPrefixes": ("GROK_",),
    },
}

SUPPORTED_DISABLE_HARNESSES: Final[frozenset[str]] = frozenset(HARNESS_SPECS.keys())
TEMPLATE_COMMAND_HARNESSES: Final[Tuple[str, ...]] = ("codex", "claude", "agy", "gemini", "omo", "grok")
REMOTE_PROBE_HARNESSES: Final[Tuple[str, ...]] = ("codex", "claude", "agy", "gemini", "omo", "grok")
HARNESS_EXES: Final[Dict[str, str]] = {
    exe: name for name, spec in HARNESS_SPECS.items() for exe in spec["exes"]
}
_AGY_GEMINI_PREFIXES: Final[Tuple[str, ...]] = ("gemini-4-", "gemini-helium-", "gemini-pro-orchestrator")
_GEMINI_CLI_PREFIXES: Final[Tuple[str, ...]] = ("gemini-cli", "gemini-2.", "gemini-3.", "gemini-researcher", "gemini-worker", "gemini-reviewer")
_OMO_EXACT_TOKENS: Final[frozenset[str]] = frozenset({"omo", "omo.exe", "omo.cmd", "omo-worker", "omo-researcher"})
_GEMINI_AUTH_KEY_ENV: Final[Tuple[str, ...]] = ("GEMINI_API_KEY", "GOOGLE_API_KEY")
_GEMINI_AUTH_FLAG_ENV: Final[Tuple[str, ...]] = ("GOOGLE_GENAI_USE_VERTEXAI", "GOOGLE_GENAI_USE_GCA")
_OMO_AUTH_ENV: Final[Tuple[str, ...]] = ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY")
_GROK_AUTH_ENV: Final[Tuple[str, ...]] = ("XAI_API_KEY", "GROK_API_KEY")
_TERMINAL_WAIT_STATES: Final[frozenset[str]] = frozenset({"blocked", "error", "done", "completed", "exited"})
_CODEX_UNSAFE: Final[frozenset[str]] = frozenset({"--dangerously-bypass-approvals-and-sandbox", "--yolo", "--full-auto", "--always-approve", "--no-plan"})
_SHELL_META_RE: Final[re.Pattern[str]] = re.compile(r"(?:[&;|`\n\r]|\$\()")


def parse_template_command(cmd_text: str) -> Tuple[str, str, str, str, bool]:
    """Parse an `hc` template command line into `(harness, model, effort, service_tier, read_only)`."""
    raw, fail = (cmd_text or "").strip(), ("", "", "", "", False)
    if not raw or _SHELL_META_RE.search(raw):
        return fail
    try:
        lx = shlex.shlex(raw, posix=True)
        lx.whitespace_split, lx.commenters = True, ""
        toks = list(lx)
    except ValueError:
        return fail
    head = os.path.basename(toks[0]).lower() if toks else ""
    harness = next((h for h in TEMPLATE_COMMAND_HARNESSES if head == h or head.startswith(f"{h}.")), "") if (toks and head not in ("sh", "bash", "zsh") and not any(t.startswith("#") for t in toks)) else ""
    if not harness:
        return fail
    model, effort, tier, has_ro, has_unsafe, i = "", "", "", False, False, 1
    while i < len(toks) and toks[i] != "--":
        tok, nxt = toks[i], (toks[i + 1] if i + 1 < len(toks) else "")
        opt, eq_val = (tok.split("=", 1) if "=" in tok else (tok, ""))
        low, val, step = opt.lower(), (eq_val if "=" in tok else nxt), (1 if ("=" in tok or not nxt) else 2)
        bad_val = not val or not val.strip() or val.strip().startswith("-")
        if low in _CODEX_UNSAFE: has_unsafe, step = True, 1
        elif low == "--read-only" and harness == "omo":
            has_ro, step = True, 1
        elif low == "--sandbox" and harness == "codex" and not bad_val:
            has_ro, has_unsafe = (has_ro or val.lower() == "read-only"), (has_unsafe or val.lower() != "read-only")
        elif low in ("--permission-mode", "--mode") and harness in ("claude", "grok") and not bad_val:
            has_ro, has_unsafe = (has_ro or val.lower() == "plan"), (has_unsafe or val.lower() != "plan")
        elif low == "--approval-mode" and harness == "gemini" and not bad_val:
            has_ro, has_unsafe = (has_ro or val.lower() == "plan"), (has_unsafe or val.lower() != "plan")
        elif low in ("--sandbox", "--permission-mode", "--mode", "--approval-mode"): return fail
        elif low in ("-m", "--model", "--effort", "--service-tier"):
            if bad_val: return fail
            sv = val.strip().strip("\"'")
            model, effort, tier = (sv if low in ("-m", "--model") else model), (sv.lower() if low == "--effort" else effort), (sv.lower() if low == "--service-tier" else tier)
        elif low in ("-c", "--config"):
            ck, cv = (tuple(p.strip().strip("\"'").lower() for p in val.split("=", 1)) if (not bad_val and "=" in val) else ("", ""))
            if not ck or not cv or ck.startswith("-") or not re.fullmatch(r"[a-z0-9_.-]+", ck) or ck in ("sandbox_mode", "approval_policy", "ask_for_approval"): return fail
            effort, tier = (cv if ck == "model_reasoning_effort" else effort), (cv if ck == "service_tier" else tier)
        elif low in ("-a", "--ask-for-approval", "-p", "--profile") or (low.startswith(("-c", "-a", "-p")) and not low.startswith("--") and len(low) > 2): return fail
        else: step = 1
        i += step
    return harness, model, effort, tier, bool(has_ro and not has_unsafe)


def harness_from_token(raw: str) -> Optional[str]:
    """Resolve an agent/template/model/exe token to its canonical harness name, or `None`."""
    low = (raw or "").strip().lower()
    if not low:
        return None
    if low in HARNESS_EXES:
        return HARNESS_EXES[low]
    if low.startswith(("codex-", "gpt-")):
        return "codex"
    if low == "claude-code" or low.startswith("claude-"):
        return "claude"
    if low.startswith("agy-") or low.startswith(_AGY_GEMINI_PREFIXES):
        return "agy"
    if low.startswith(_GEMINI_CLI_PREFIXES):
        return "gemini"
    if low in _OMO_EXACT_TOKENS: return "omo"
    if low == "grok" or low.startswith("grok-"): return "grok"
    return None


def disabled_check(selected: str, template: Optional[str], disabled: Iterable[str]) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    """Return a structured policy block when `selected` or `template` targets a disabled harness."""
    dis = {str(x).strip().lower() for x in disabled if isinstance(x, str) and str(x).strip()}
    if not dis:
        return None
    sel = (selected or "").strip().lower()
    tmpl_h = harness_from_token(template or "")
    target = sel if sel in dis else (tmpl_h if tmpl_h in dis else "")
    if not target:
        return None
    label = template or selected or target
    if target == "claude":
        msg = (
            f"Target '{label}' requires direct `claude` CLI, which is disabled in `agy-omo.jsonc` "
            "(`cross_harness.disabled_harnesses`). Use active `codex-*` templates or native `agy` 3P Claude instead."
        )
    else:
        msg = (
            f"Target '{label}' requires `{target}` CLI, which is disabled in `agy-omo.jsonc` "
            "(`cross_harness.disabled_harnesses`)."
        )
    return {"ok": False, "blocked": True, "policy": "harness-disabled-in-agy-omo-config", "error": msg}


def _json_has_nonempty_dict(path: str) -> bool:
    if not os.path.isfile(path): return False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh: data = json.load(fh)
        return isinstance(data, dict) and bool(data)
    except (OSError, ValueError): return False


def _gemini_settings_has_auth(path: str) -> bool:
    if not os.path.isfile(path): return False
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh: data = json.load(fh)
    except (OSError, ValueError): return False
    if not isinstance(data, dict): return False
    if isinstance(data.get("selectedAuthType"), str) and data["selectedAuthType"].strip(): return True
    sec = data.get("security")
    auth = sec.get("auth") if isinstance(sec, dict) else None
    return bool(isinstance(auth, dict) and isinstance(auth.get("selectedType"), str) and auth["selectedType"].strip())


def is_gemini_auth_ready(home: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> bool:
    """Passive `<1ms` auth readiness check for `@google/gemini-cli` (zero subprocess spawns)."""
    e = env if env is not None else os.environ
    if any(str(e.get(k) or "").strip() for k in _GEMINI_AUTH_KEY_ENV): return True
    if any(str(e.get(k) or "").strip().lower() in ("1", "true", "yes", "on") for k in _GEMINI_AUTH_FLAG_ENV): return True
    base = os.path.join(home or os.path.expanduser("~"), ".gemini")
    if any(os.path.isfile(os.path.join(base, fn)) for fn in ("oauth_creds.json", "google_accounts.json")): return True
    return _gemini_settings_has_auth(os.path.join(base, "settings.json"))


def is_grok_auth_ready(home: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> bool:
    """Passive `<1ms` metadata-only auth marker check for xAI `grok` CLI (never reads credentials)."""
    e = env if env is not None else os.environ
    if any(str(e.get(k) or "").strip() for k in _GROK_AUTH_ENV): return True
    base = os.path.join(home or os.path.expanduser("~"), ".grok")
    for fn in ("auth.json", "credentials.json"):
        p = os.path.join(base, fn)
        try:
            if os.path.isfile(p) and os.path.getsize(p) > 2: return True
        except OSError: continue
    return False


def is_omo_auth_ready(home: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> bool:
    """Passive `<1ms` auth readiness check for `omo` CLI (zero subprocess spawns)."""
    e = env if env is not None else os.environ
    if any(str(e.get(k) or "").strip() for k in _OMO_AUTH_ENV):
        return True
    h = home or os.path.expanduser("~")
    cands = (
        os.path.join(h, ".omo", "agent", "auth.json"),
        os.path.join(h, ".omo", "auth.json"),
        os.path.join(h, ".pi", "agent", "auth.json"),
    )
    return any(_json_has_nonempty_dict(p) for p in cands)


def scrub_child_env(env: Mapping[str, str], harness: str) -> Dict[str, str]:
    """Return a clean child env scrubbing harness-conflicting prefixes and bumping `AGY_CHILD_DEPTH`."""
    spec = HARNESS_SPECS.get((harness or "").strip().lower())
    prefixes = spec["envScrubPrefixes"] if spec else ()
    out = {k: v for k, v in env.items() if not (prefixes and k.startswith(prefixes))}
    try:
        depth = max(0, int(str(env.get("AGY_CHILD_DEPTH") or "0").strip()))
    except ValueError:
        depth = 0
    out["AGY_CHILD_DEPTH"] = str(depth + 1)
    return out


def remote_probe_command(os_kind: str) -> List[str]:
    """Return remote shell args to probe all registered harnesses on Unix or Windows."""
    if os_kind == "unix":
        parts = "|".join(f"{h}=$(command -v {h} || true)" for h in REMOTE_PROBE_HARNESSES)
        return [
            "sh", "-lc",
            'export PATH="$HOME/.local/bin:$HOME/.bun/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"; '
            f'echo "{parts}"',
        ]
    win_parts = " & echo --- & ".join(f"where {h} 2>nul" for h in REMOTE_PROBE_HARNESSES)
    return ["cmd", "/c", win_parts]


def parse_remote_probe_output(os_kind: str, stdout: str) -> Dict[str, Optional[str]]:
    """Parse output of `remote_probe_command(os_kind)` into `{harness: path_or_None}`."""
    parsed: Dict[str, Optional[str]] = {h: None for h in REMOTE_PROBE_HARNESSES}
    if os_kind == "unix":
        for part in (stdout or "").strip().split("|"):
            if "=" in part:
                k, v = part.split("=", 1)
                if k in parsed:
                    parsed[k] = v.strip() or None
        return parsed
    secs = (stdout or "").split("---")
    for idx, key in enumerate(REMOTE_PROBE_HARNESSES):
        chunk = secs[idx] if idx < len(secs) else ""
        lines = [ln.strip() for ln in chunk.splitlines() if ln.strip()]
        parsed[key] = lines[0] if lines else None
    return parsed


def resolve_lane_final_status(ok: bool, wait_reason: str, status: str) -> str:
    """Resolve persisted `_hc_lanes.json` status for an unkilled `hc` lane without hiding live timeouts."""
    if ok:
        return "done"
    if (wait_reason or "").strip().lower() == "timeout" and (status or "").strip().lower() not in _TERMINAL_WAIT_STATES:
        return "running"
    return "failed"
