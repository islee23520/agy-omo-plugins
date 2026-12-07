#!/usr/bin/env python3
"""Offline HTML, no-network, and OmO `check-draft-guard.ts` linter."""
from __future__ import annotations

import json
import os
import re
import subprocess
import urllib.parse
from typing import Dict, Final, List, Optional, Tuple, Union

from harness_probe import _extended_env, find_binary
from omo_harness_catalog import omo_ai_root

EXTERNAL_RESOURCE_RE: Final[re.Pattern[str]] = re.compile(
    r"""(?:<(?:script|link|img|iframe|source)\b[^>]*\b(?:src|href)\s*=\s*["']https?://|@import\s+(?:url\()?["']?https?://|url\(\s*["']?https?://)""",
    re.IGNORECASE,
)
EMOJI_ICON_RE: Final[re.Pattern[str]] = re.compile(r"[\U0001F300-\U0001FAFF]")
PROMO_SLOP_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:delve|seamless(?:ly)?|cutting-edge|game-?changer|next-?gen(?:eration)?|revolutionize)\b",
    re.IGNORECASE,
)

FindingObj = Dict[str, Union[str, int]]
LintResult = Dict[str, Union[bool, str, List[FindingObj], List[str]]]


def draft_guard_script() -> Optional[str]:
    """Return path to `check-draft-guard.ts` in installed `omo-ai` if present."""
    cand = os.path.join(omo_ai_root(), "plugin", "skills", "frontend", "scripts", "perfection", "check-draft-guard.ts")
    return cand if os.path.isfile(cand) else None


def run_draft_guard(html_path: str, text: str) -> Tuple[bool, List[FindingObj], str]:
    """Run OmO's `check-draft-guard.ts` via Bun or pure-Python fallback rules."""
    bun_bin = find_binary("bun")
    dg_script = draft_guard_script()
    if bun_bin and dg_script:
        try:
            proc = subprocess.run(
                [bun_bin, dg_script, "--json", html_path],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                env=_extended_env(),
            )
            raw = (proc.stdout or "").strip()
            findings = json.loads(raw) if raw.startswith("[") else []
            if not isinstance(findings, list):
                findings = []
            return proc.returncode == 0, findings, "bun:check-draft-guard.ts"
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
            dg_err = f"bun fallback: {exc}"
            _ = dg_err

    fallback: List[FindingObj] = []
    for idx, line in enumerate(text.splitlines(), 1):
        if EMOJI_ICON_RE.search(line):
            fallback.append({"file": html_path, "line": idx, "rule": "emoji-icon", "excerpt": line.strip()[:120]})
        if PROMO_SLOP_RE.search(line):
            fallback.append({"file": html_path, "line": idx, "rule": "promo-copy", "excerpt": line.strip()[:120]})
    return len(fallback) == 0, fallback, "python-fallback"


def lint_html(path: str) -> LintResult:
    """Validate self-contained offline HTML via no-network, draft-guard, and theme checks."""
    target = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(target):
        return {"ok": False, "path": target, "errors": [{"code": "not_found", "message": f"File not found: {target}"}], "warnings": [], "draftGuard": []}
    with open(target, encoding="utf-8", errors="replace") as f:
        text = f.read()

    errors: List[FindingObj] = []
    warnings: List[str] = []
    if not text.strip():
        errors.append({"code": "empty_document", "message": "HTML file is empty."})
    for idx, line in enumerate(text.splitlines(), 1):
        if EXTERNAL_RESOURCE_RE.search(line):
            errors.append({"code": "external_network_resource", "line": idx, "message": "External http(s) asset found; inline all assets for offline visualization.", "excerpt": line.strip()[:160]})

    dg_ok, dg_findings, dg_engine = run_draft_guard(target, text)
    if not dg_ok:
        errors.append({"code": "draft_guard_failed", "message": f"Draft guard reported {len(dg_findings)} violation(s)."})

    lower = text.lower()
    if "color-scheme" not in lower:
        warnings.append("Missing `:root { color-scheme: light dark; }` for dual-theme fallback.")
    if "<html" not in lower and "<svg" not in lower:
        warnings.append("Document lacks top-level <html> or <svg> root tag.")

    return {
        "ok": len(errors) == 0,
        "path": target,
        "fileUrl": "file://" + urllib.parse.quote(target),
        "engine": dg_engine,
        "errors": errors,
        "warnings": warnings,
        "draftGuard": dg_findings,
    }
