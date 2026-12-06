#!/usr/bin/env python3
"""OmO `claim-receipt` verifier: flags unverified or stale-after-edit pass claims on Stop."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from typing import Dict, Final, List, NamedTuple, Optional, Tuple, Union

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

import hook_state
from shell_safety import split_shell_segments, strip_quotes

TRANSCRIPT_TAIL_BYTES: Final[int] = 65536
WRAPPERS: Final[frozenset[str]] = frozenset({"env", "sudo", "command", "nohup", "exec"})
LOOKUP_CMDS: Final[frozenset[str]] = frozenset({"ls", "dir", "cat", "head", "tail", "rg", "grep", "find", "pwd", "which", "echo"})

EXEMPT_CLAIM_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:not\s+verified|unverified|did\s+not\s+run|didn't\s+run|haven't\s+run|cannot\s+verify|failed|failing|would\s+pass|should\s+pass)\b"
    r"|미확인|미검증|실행하지|돌리지\s*않|실패|확인하지\s*못)",
    re.IGNORECASE,
)

CLAIM_RULES: Final[Tuple[Tuple[str, re.Pattern[str]], ...]] = (
    (
        "test",
        re.compile(
            r"(?:(?<![\w.])(\d+)\s*/\s*\1\s*(?:pass(?:ed|ing|es)?|통과)"
            r"|\b[1-9]\d*\s+pass(?:ed|ing)?\b"
            r"|\btests?\b[^.\n]{0,30}?\b(?:pass(?:es|ed|ing)?|green|ok)\b"
            r"|테스트[^.\n]{0,20}?(?:모두\s*)?(?:통과|성공|패스))",
            re.IGNORECASE,
        ),
    ),
    (
        "typecheck",
        re.compile(
            r"(?:\b(?:typecheck(?:s|ing)?|type\s*checks?|tsc|tsgo|pyright|mypy)\b[^.\n]{0,25}?\b(?:pass(?:es|ed)?|clean|green|ok)\b"
            r"|타입\s*체크[^.\n]{0,18}?(?:통과|깨끗|성공))",
            re.IGNORECASE,
        ),
    ),
    (
        "lint",
        re.compile(
            r"(?:\b(?:lint(?:er|ing)?|ruff|eslint|check-no-excuse|check-test-junk)\b[^.\n]{0,25}?\b(?:pass(?:es|ed)?|clean|green|0\s+violations?)\b"
            r"|린트[^.\n]{0,15}?(?:통과|성공|깨끗))",
            re.IGNORECASE,
        ),
    ),
    (
        "build",
        re.compile(
            r"(?:\bbuilds?\b[^.\n]{0,18}?\b(?:pass(?:es|ed)?|succeed(?:s|ed)?|green|works)\b"
            r"|빌드[^.\n]{0,15}?(?:통과|성공|완료))",
            re.IGNORECASE,
        ),
    ),
)


class ClaimHit(NamedTuple):
    kind: str
    sentence: str


class StopContinueDecision(TypedDict):
    decision: str
    reason: str


StopPayload = Dict[str, Union[str, int, bool, List[str]]]


def _strip_env(tokens: List[str]) -> List[str]:
    idx = 0
    while idx < len(tokens):
        low = os.path.basename(strip_quotes(tokens[idx]).lower())
        if low in WRAPPERS:
            idx += 1
            continue
        if "=" in tokens[idx] and not tokens[idx].startswith("-"):
            idx += 1
            continue
        break
    return tokens[idx:]


def classify_command(cmd: str) -> List[str]:
    """Classify shell command into OmO check categories (`test`/`typecheck`/`lint`/`build`/`run`)."""
    if not cmd or not cmd.strip():
        return []
    categories: List[str] = []
    for seg in split_shell_segments(cmd):
        core = _strip_env(seg)
        if not core:
            continue
        base = os.path.basename(strip_quotes(core[0])).lower()
        plain = [strip_quotes(t).lower() for t in core[1:]]
        joined = " ".join([base] + plain)
        if base in LOOKUP_CMDS or (base == "git" and plain and plain[0] in ("status", "diff", "log", "branch", "show")):
            continue
        if base in ("pytest", "vitest", "jest", "mocha", "unittest") or any(
            k in joined for k in ("pytest", "bun test", "npm test", "yarn test", "pnpm test", "go test", "cargo test")
        ):
            categories.append("test")
        elif base in ("tsc", "tsgo", "mypy", "pyright", "basedpyright") or "cargo check" in joined:
            categories.append("typecheck")
        elif base in ("ruff", "eslint", "biome", "flake8", "clippy") or any(
            k in joined for k in ("check-no-excuse-rules", "check-test-junk", "plugin validate")
        ):
            categories.append("lint")
        elif any(k in joined for k in ("run build", "cargo build", "vite build", "next build", "tsc -b")):
            categories.append("build")
        else:
            categories.append("run")
    return sorted(set(categories))


def strip_non_prose(text: str) -> str:
    """Remove `<omo-*>`, fenced code, inline code, blockquotes, quoted spans, and URLs."""
    cleaned = re.sub(r"<omo-[a-z0-9_-]+>[\s\S]*?</omo-[a-z0-9_-]+>", " ", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"```[\s\S]*?```|~~~[\s\S]*?~~~", " ", cleaned)
    cleaned = re.sub(r"`[^`\n]+`", " ", cleaned)
    cleaned = re.sub(r"^\s*>.*$", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r'"[^"\n]{1,120}"|\'[^\'\n]{1,120}\'', " ", cleaned)
    cleaned = re.sub(r"https?://\S+", " ", cleaned)
    return cleaned


def extract_claims(prose: str) -> List[ClaimHit]:
    """Extract non-exempt test/typecheck/lint/build verification pass claims from prose."""
    cleaned = strip_non_prose(prose)
    hits: List[ClaimHit] = []
    seen = set()
    for sentence in re.split(r"(?<=[.!?。\n])\s+", cleaned):
        s = sentence.strip()
        if len(s) < 6 or EXEMPT_CLAIM_RE.search(s):
            continue
        for kind, pat in CLAIM_RULES:
            if pat.search(s) and (kind, s[:80]) not in seen:
                seen.add((kind, s[:80]))
                hits.append(ClaimHit(kind, s[:180]))
    return hits


def extract_assistant_prose(payload: StopPayload) -> str:
    """Return final assistant prose from `finalModelOutput` or `<=64 KB` tail of `transcriptPath`."""
    direct = payload.get("finalModelOutput")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    tpath = str(payload.get("transcriptPath") or "")
    if not tpath or not os.path.isfile(tpath):
        return ""
    try:
        with open(tpath, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - TRANSCRIPT_TAIL_BYTES))
            tail = f.read().decode("utf-8", errors="replace")
    except OSError:
        return ""

    lines = tail.splitlines()
    for raw in reversed(lines):
        raw_s = raw.strip()
        if not raw_s.startswith("{"):
            continue
        try:
            obj = json.loads(raw_s)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        typ = str(obj.get("type") or "")
        src = str(obj.get("source") or "")
        if typ == "USER_INPUT" or src == "USER":
            break
        if typ == "PLANNER_RESPONSE" and src == "MODEL":
            content = str(obj.get("content") or "").strip()
            if content:
                return content
    return ""


def _evaluate_claim_status(
    claim: ClaimHit, receipts: List[hook_state.ReceiptRecord]
) -> Optional[str]:
    checks = [
        r
        for r in receipts
        if r.get("kind") == "check" and claim.kind in (r.get("categories") or [])
    ]
    if not checks:
        return "no supporting check observed in session"
    latest = checks[-1]
    if latest.get("errored"):
        return f"latest {claim.kind} check failed (`{latest.get('command', '')}`)"
    latest_ts = float(latest.get("ts") or 0.0)
    stale_edits = [
        r
        for r in receipts
        if r.get("kind") == "edit" and r.get("relevant") and float(r.get("ts") or 0.0) > latest_ts
    ]
    if stale_edits:
        return f"stale after edit ({len(stale_edits)} code edit(s) occurred after latest {claim.kind} check)"
    return None


def check_stop_claim(payload: StopPayload) -> Optional[StopContinueDecision]:
    """Verify pass claims on `NO_TOOL_CALL` stop; emit `<claim-receipt>` at most once per turn."""
    if payload.get("continuationActive"):
        return None
    if payload.get("terminationReason") not in ("NO_TOOL_CALL", None, ""):
        return None
    conv_id = str(payload.get("conversationId") or "").strip()
    if not conv_id:
        return None

    prose = extract_assistant_prose(payload)
    if not prose:
        return None
    claims = extract_claims(prose)
    if not claims:
        return None

    prose_hash = hashlib.sha256(prose.encode("utf-8", errors="replace")).hexdigest()[:16]
    guard = hook_state.read_turn_state(conv_id, "claim_guard") or {}
    if guard.get("lastFlaggedHash") == prose_hash:
        return None

    receipts = hook_state.load_receipts(conv_id)
    flagged: List[str] = []
    for claim in claims:
        gap = _evaluate_claim_status(claim, receipts)
        if gap:
            flagged.append(f"- {json.dumps(claim.sentence, ensure_ascii=False)}: {gap}")

    if not flagged:
        return None
    hook_state.write_turn_state(conv_id, "claim_guard", {"lastFlaggedHash": prose_hash})
    reason = "\n".join(
        [
            "<claim-receipt>",
            "Your last answer states verification results not backed by a clean check after the latest edit:",
            *flagged,
            "Run the relevant check and report its actual result, or state plainly that it was not verified. (Shown once per turn.)",
            "</claim-receipt>",
        ]
    )
    return {"decision": "continue", "reason": reason}
