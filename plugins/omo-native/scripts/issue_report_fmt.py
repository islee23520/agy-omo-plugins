#!/usr/bin/env python3
"""Secret redaction, fingerprinting, formatting, and OmO GitHub CLI helper for issue reporting."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import socket
import subprocess
import sys
import tempfile
from typing import Dict, Final, List, Mapping, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_paths  # noqa: E402

DEFAULT_REPO: Final[str] = "islee23520/agy-omo-plugins"
VALID_COMPONENTS: Final[Tuple[str, ...]] = (
    "hooks", "mcp", "cli", "statusline", "fleet", "fap", "memory", "skills", "other",
)
FP_PREFIX: Final[str] = "<!-- agy-omo-issue-fp:"
CHANNEL_PREFIX: Final[str] = "<!-- agy-omo-channel:v1 "
MAX_LOG_CHARS: Final[int] = 3500

JsonScalar = Union[str, int, bool, None]
JsonPayload = Mapping[str, Union[JsonScalar, List[str], Dict[str, JsonScalar]]]
GhResult = Tuple[int, str, str]

_SECRET_PATTERNS: Final[Tuple[Tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"), "[REDACTED_PRIVATE_KEY]"),
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{16,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"\bxapp-[A-Za-z0-9-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAIza[A-Za-z0-9_-]{20,}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/-]{12,}=*"), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"(?i)(Authorization\s*:\s*)(?!Bearer\s+\[REDACTED)[^\r\n]{8,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b((?:token|password|passwd|secret|api[_-]?key|access[_-]?token|auth[_-]?token)\s*[:=]\s*)['\"]?[^\s'\",;]{6,}['\"]?"), r"\1[REDACTED]"),
)
_FP_RE: Final[re.Pattern[str]] = re.compile(r"<!--\s*agy-omo-issue-fp:\s*([0-9a-f]{12})\s*-->")
_CH_RE: Final[re.Pattern[str]] = re.compile(r"<!--\s*agy-omo-channel:v1\s+([^>]*?)\s*-->")
_KV_RE: Final[re.Pattern[str]] = re.compile(r"([a-z0-9_]+)=([^\s]+)")


def redact_secrets(text: str) -> str:
    """Strip common credentials, PEM blocks, and local home directory prefixes from text."""
    out = text or ""
    for pat, repl in _SECRET_PATTERNS:
        out = pat.sub(repl, out)
    home = os.path.expanduser("~")
    if home and len(home) > 2:
        out = out.replace(home, "~")
        norm_home = home.replace("\\", "/")
        if norm_home != home:
            out = out.replace(norm_home, "~")
    return out


def compute_fingerprint(component: str, title: str, error_sig: str) -> str:
    """Return a deterministic 12-char SHA-256 fingerprint for issue deduplication."""
    parts = [re.sub(r"\s+", " ", (v or "").strip().lower()) for v in (component, title, error_sig[:240])]
    digest = hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()
    return digest[:12]


def _read_plugin_version() -> str:
    p = os.path.join(os.path.dirname(SCRIPT_DIR), "plugin.json")
    try:
        with open(p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        ver = data.get("version") if isinstance(data, dict) else None
        return ver.strip() if isinstance(ver, str) and ver.strip() else "unknown"
    except (OSError, ValueError):
        return "unknown"


def _collect_doctor_summary() -> str:
    doc_path = os.path.join(SCRIPT_DIR, "doctor.py")
    if not os.path.isfile(doc_path):
        return "doctor.py unavailable"
    try:
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-I", doc_path],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        data = json.loads(proc.stdout) if proc.stdout.strip().startswith("{") else {}
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return redact_secrets(f"doctor failed: {exc}")
    if not isinstance(data, dict):
        return "doctor output invalid"
    builtins = data.get("omo_builtins") if isinstance(data.get("omo_builtins"), dict) else {}
    fap = data.get("fap_drivers") if isinstance(data.get("fap_drivers"), dict) else {}
    summary = {
        "adapter_status": builtins.get("adapter_status"),
        "missing_scripts": data.get("missing_scripts") or [],
        "stale_linked_skills": builtins.get("stale_linked_skills") or [],
        "fap_installed": bool(fap.get("installed")),
    }
    return redact_secrets(json.dumps(summary, ensure_ascii=False))


def anonymize_host(host: str) -> str:
    """Return a stable, non-identifying `host-<8hex>` hash for public issue reports."""
    digest = hashlib.sha256((host or "unknown").strip().lower().encode("utf-8")).hexdigest()
    return f"host-{digest[:8]}"


def collect_host_context(cwd: Optional[str] = None, with_doctor: bool = False, include_host: bool = False) -> Dict[str, str]:
    """Collect safe, non-secret diagnostics (anonymizing host/terminal/cwd unless `include_host=True`)."""
    raw_host = (platform.node() or socket.gethostname() or "unknown").strip()
    abs_cwd = os.path.abspath(cwd or os.getcwd())
    if include_host:
        host = raw_host
        machine = os.environ.get("HC_MACHINE_NAME", "").strip() or raw_host.split(".")[0].lower()
        term_id = os.environ.get("HC_TERMINAL_ID", "").strip() or "none"
        cwd_val = redact_secrets(abs_cwd)
    else:
        host = anonymize_host(raw_host)
        machine = host
        term_id = "redacted"
        cwd_val = os.path.basename(abs_cwd) or "~"
    ctx: Dict[str, str] = {
        "host": host,
        "os": platform.system(),
        "os_release": platform.release(),
        "python": platform.python_version(),
        "plugin_version": _read_plugin_version(),
        "omo_ai_version": omo_paths.resolve_omo_version() or "missing",
        "hc_terminal_id": term_id,
        "hc_machine": machine,
        "cwd": cwd_val,
    }
    if with_doctor:
        ctx["doctor_summary"] = _collect_doctor_summary()
    return ctx


def _sanitize_meta_val(val: str) -> str:
    return re.sub(r"[\s>]+", "_", (val or "unknown").strip()) or "unknown"


def render_issue_body(
    fp: str,
    component: str,
    summary: str,
    repro: str,
    expected: str,
    actual: str,
    logs: str,
    ctx: Mapping[str, str],
) -> str:
    """Format a deduplication-tagged, secret-redacted GitHub Issue body."""
    meta = " ".join([
        f"host={_sanitize_meta_val(ctx.get('hc_machine', 'unknown'))}",
        f"os={_sanitize_meta_val(ctx.get('os', 'unknown'))}",
        f"terminal={_sanitize_meta_val(ctx.get('hc_terminal_id', 'none'))}",
        f"plugin={_sanitize_meta_val(ctx.get('plugin_version', 'unknown'))}",
        f"omo={_sanitize_meta_val(ctx.get('omo_ai_version', 'missing'))}",
        f"component={_sanitize_meta_val(component)}",
    ])
    trimmed_logs = redact_secrets(logs or "").strip()[:MAX_LOG_CHARS]
    lines: List[str] = [
        f"{FP_PREFIX} {fp} -->",
        f"{CHANNEL_PREFIX}{meta} -->",
        "",
        "## Summary",
        redact_secrets(summary or "(no summary provided)").strip(),
        "",
        "## Environment",
        "| Field | Value |",
        "|---|---|",
        f"| Host / Machine | `{ctx.get('host', 'unknown')}` (`{ctx.get('hc_machine', 'unknown')}`) |",
        f"| OS | `{ctx.get('os', 'unknown')} {ctx.get('os_release', '')}` |",
        f"| Python | `{ctx.get('python', 'unknown')}` |",
        f"| Plugin Version | `{ctx.get('plugin_version', 'unknown')}` |",
        f"| omo-ai Version | `{ctx.get('omo_ai_version', 'missing')}` |",
        f"| HC Terminal | `{ctx.get('hc_terminal_id', 'none')}` |",
        f"| Component | `{component}` |",
        f"| CWD | `{redact_secrets(ctx.get('cwd', 'unknown'))}` |",
        "",
        "## Reproduction",
        redact_secrets(repro or "(not provided)").strip(),
        "",
        "## Expected vs Actual",
        f"- **Expected**: {redact_secrets(expected or '(not provided)').strip()}",
        f"- **Actual**: {redact_secrets(actual or '(not provided)').strip()}",
    ]
    if trimmed_logs:
        lines.extend(["", "## Sanitized Logs", "```text", trimmed_logs, "```"])
    if ctx.get("doctor_summary"):
        lines.extend(["", "## Doctor Summary", "```json", redact_secrets(ctx["doctor_summary"]), "```"])
    lines.extend([
        "",
        "## Maintainer Checklist",
        "- [ ] Reproduce with a regression test",
        "- [ ] Fix honoring Py3.8+, `<= 250` pure LOC, `python3 -I`, and cross-OS rules",
        "- [ ] Verify `pytest -q` and `agy plugin validate --strict`",
        "- [ ] Release `vX.Y.Z` (no `Co-Authored-By`), push tags, and redeploy via `python3 install.py --with-statusline --install-cli`",
        "- [ ] Comment release SHA/deploy status, swap `gonow:in-progress` to `gonow:deployed`, and close",
    ])
    return "\n".join(lines) + "\n"


def render_duplicate_comment(summary: str, logs: str, ctx: Mapping[str, str]) -> str:
    """Format a concise follow-up comment when a matching open fingerprint already exists."""
    lines: List[str] = [
        "### Additional occurrence reported",
        f"- **Host**: `{ctx.get('hc_machine', 'unknown')}` (`{ctx.get('os', 'unknown')}`)",
        f"- **HC Terminal**: `{ctx.get('hc_terminal_id', 'none')}`",
        f"- **Plugin / omo-ai**: `{ctx.get('plugin_version', 'unknown')}` / `{ctx.get('omo_ai_version', 'missing')}`",
        "",
        redact_secrets(summary or "(same issue reproduced)").strip(),
    ]
    trimmed = redact_secrets(logs or "").strip()[:1200]
    if trimmed:
        lines.extend(["", "```text", trimmed, "```"])
    return "\n".join(lines) + "\n"


def extract_fingerprint(body: str) -> Optional[str]:
    """Extract the 12-char deduplication fingerprint from an issue body if present."""
    match = _FP_RE.search(body or "")
    return match.group(1) if match else None


def parse_channel_metadata(body: str) -> Dict[str, str]:
    """Parse key=value pairs embedded in `<!-- agy-omo-channel:v1 ... -->`."""
    match = _CH_RE.search(body or "")
    if not match:
        return {}
    return {m.group(1): m.group(2) for m in _KV_RE.finditer(match.group(1))}


def find_gh_cli() -> Tuple[Optional[str], Optional[str], Optional[str]]:
    """Return `(bun_bin, cli_ts, omo_root)` for OmO's typed GitHub CLI."""
    bun = omo_paths.find_bun()
    root, method = omo_paths.resolve_omo_install()
    if not bun or not root or method == "missing":
        return bun, None, None
    cli_ts = os.path.join(root, "plugin", "skills", "github", "scripts", "cli.ts")
    return (bun, cli_ts if os.path.isfile(cli_ts) else None, root)


def run_gh_cli(args: List[str], payload: Optional[JsonPayload] = None, timeout: int = 30) -> GhResult:
    """Invoke OmO's typed GitHub CLI passing optional JSON payload via temp `--input` file."""
    bun, cli_ts, omo_root = find_gh_cli()
    if not bun or not cli_ts or not omo_root:
        return 127, "", "OmO GitHub CLI or bun is unavailable on this host."
    env = omo_paths.extended_env()
    env["OMO_AI_ROOT"] = omo_root
    tmp_path: Optional[str] = None
    cmd = [bun, cli_ts, *args]
    try:
        if payload is not None:
            fd, tmp_path = tempfile.mkstemp(prefix="agy-omo-gh-", suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
            cmd.extend(["--input", tmp_path])
        proc = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "", str(exc)
    finally:
        if tmp_path and os.path.isfile(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError as exc:
                sys.stderr.write(f"warning: failed to remove temp gh input {tmp_path}: {exc}\n")
