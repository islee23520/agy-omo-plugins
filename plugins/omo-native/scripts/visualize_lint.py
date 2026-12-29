#!/usr/bin/env python3
"""Pure-Python offline HTML, no-network, and draft-guard linter."""
from __future__ import annotations

import os
import re
import urllib.parse
from typing import Dict, Final, List, Tuple, Union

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


def run_draft_guard(html_path: str, text: str) -> Tuple[bool, List[FindingObj], str]:
    """Run pure-Python offline draft-guard checks for emoji icons and promotional copy."""
    findings: List[FindingObj] = []
    for idx, line in enumerate(text.splitlines(), 1):
        if EMOJI_ICON_RE.search(line):
            findings.append({"file": html_path, "line": idx, "rule": "emoji-icon", "excerpt": line.strip()[:120]})
        if PROMO_SLOP_RE.search(line):
            findings.append({"file": html_path, "line": idx, "rule": "promo-copy", "excerpt": line.strip()[:120]})
    return len(findings) == 0, findings, "python-offline"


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
