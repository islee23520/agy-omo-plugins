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
import transcript_scan
from shell_safety import extract_git_subcommand, split_shell_segments, strip_quotes

WRAPPERS: Final[frozenset[str]] = frozenset({"env", "sudo", "command", "nohup", "exec", "npx", "bunx"})
LOOKUP_CMDS: Final[frozenset[str]] = frozenset({"ls", "dir", "cat", "head", "tail", "rg", "grep", "find", "pwd", "which", "echo"})
extract_assistant_prose = transcript_scan.extract_assistant_prose
inspect_step_outcome = transcript_scan.inspect_step_outcome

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
        if low in ("uv", "poetry") and idx + 1 < len(tokens) and strip_quotes(tokens[idx + 1]).lower() == "run":
            idx += 2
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
        git_sub = extract_git_subcommand(core[1:])[0] if base in ("git", "git.exe") else ""
        if base in LOOKUP_CMDS or git_sub in ("status", "diff", "log", "branch", "show"):
            continue
        if base in ("pytest", "vitest", "jest", "mocha", "unittest") or any(
            k in joined for k in ("pytest", "unittest", "bun test", "npm test", "yarn test", "pnpm test", "go test", "cargo test")
        ):
            categories.append("test")
        elif base in ("tsc", "tsgo", "mypy", "pyright", "basedpyright") or any(
            k in joined for k in ("cargo check", "bun check", "pnpm check", "yarn check", "run check", "-m mypy", "-m pyright", "-m basedpyright", "run typecheck", "pnpm typecheck", "yarn typecheck")
        ):
            categories.append("typecheck")
        elif base in ("ruff", "eslint", "biome", "flake8", "clippy") or any(
            k in joined for k in ("cargo clippy", "go vet", "check-no-excuse-rules", "check-test-junk", "plugin validate", "-m ruff", "-m flake8", "run lint", "pnpm lint", "yarn lint")
        ):
            categories.append("lint")
        elif any(k in joined for k in ("run build", "cargo build", "go build", "-m build", "vite build", "next build", "tsc -b")):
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


def _evaluate_claim_status(
    claim: ClaimHit, receipts: List[hook_state.ReceiptRecord], transcript_path: str = ""
) -> Optional[str]:
    checks = [r for r in receipts if r.get("kind") == "check" and claim.kind in (r.get("categories") or [])]
    if not checks:
        return "no supporting check observed in session"
    latest = checks[-1]
    if latest.get("errored"):
        return f"latest {claim.kind} check failed (`{latest.get('command', '')}`)"
    bg_task_id = str(latest.get("bgTaskId") or "").strip()
    step_raw = latest.get("stepIdx")
    if bg_task_id:
        outcome = transcript_scan.inspect_bg_task_outcome(transcript_path, bg_task_id)
        if outcome:
            return f"latest {claim.kind} check {outcome} (`{latest.get('command', '')}`)"
    elif isinstance(step_raw, int) and step_raw > 0 and transcript_path:
        outcome = inspect_step_outcome(transcript_path, step_raw)
        if outcome:
            return f"latest {claim.kind} check {outcome} (`{latest.get('command', '')}`)"
    latest_ts = float(latest.get("ts") or 0.0)
    stale_edits = [r for r in receipts if r.get("kind") == "edit" and r.get("relevant") and float(r.get("ts") or 0.0) > latest_ts]
    if stale_edits:
        return f"stale after edit ({len(stale_edits)} code edit(s) occurred after latest {claim.kind} check)"
    return None


def check_stop_claim(payload: StopPayload) -> Optional[StopContinueDecision]:
    """Verify pass claims on `NO_TOOL_CALL` stop; emit `<claim-receipt>` at most once per turn."""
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

    tpath = str(payload.get("transcriptPath") or "")
    user_step = transcript_scan.latest_user_input_step(tpath)
    exec_raw = payload.get("executionNum")
    exec_num = int(exec_raw) if isinstance(exec_raw, int) else None
    prose_hash = hashlib.sha256(prose.encode("utf-8", errors="replace")).hexdigest()[:16]
    guard = hook_state.read_turn_state(conv_id, "claim_guard") or {}
    if user_step is not None:
        if guard.get("lastFlaggedUserStep") == user_step:
            return None
    else:
        if guard.get("lastFlaggedHash") == prose_hash:
            return None
        prev_exec = guard.get("lastFlaggedExecNum")
        if payload.get("continuationActive") and isinstance(exec_num, int) and isinstance(prev_exec, int) and exec_num > prev_exec:
            return None

    receipts = hook_state.load_receipts(conv_id)
    flagged: List[str] = []
    for claim in claims:
        gap = _evaluate_claim_status(claim, receipts, tpath)
        if gap:
            flagged.append(f"- {json.dumps(claim.sentence, ensure_ascii=False)}: {gap}")

    if not flagged:
        return None
    guard_data: Dict[str, hook_state.JsonScalar] = {"lastFlaggedHash": prose_hash}
    if user_step is not None:
        guard_data["lastFlaggedUserStep"] = user_step
    if exec_num is not None:
        guard_data["lastFlaggedExecNum"] = exec_num
    hook_state.write_turn_state(conv_id, "claim_guard", guard_data)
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
