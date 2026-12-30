#!/usr/bin/env python3
"""OmO `claim-receipt` verifier: flags unverified or stale-after-edit pass claims on Stop."""
from __future__ import annotations

import hashlib
import json
import re
from typing import Dict, Final, List, NamedTuple, Optional, Tuple, TypedDict, Union

import hook_state
import transcript_scan
from claim_cmd_classify import classify_command, is_lookup_command  # noqa: F401

extract_assistant_prose = transcript_scan.extract_assistant_prose
inspect_step_outcome = transcript_scan.inspect_step_outcome

ZERO_FAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?<![0-9])0\s*(?:failed|failures?|fail)\b|실패\s*:?\s*0(?![0-9]))",
    re.IGNORECASE,
)
CONDITIONAL_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:if|once|when|whenever|whether|until|unless|as\s+soon\s+as)\b|(?:하|되|으|이|라)면(?=[\s,.]|$)|(?:할|될)\s*때",
    re.IGNORECASE,
)
ADMITTED_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:not\s+(?:yet\s+)?(?:been\s+)?(?:run|ran|verified|tested|checked|executed)"
    r"|(?:haven't|have\s+not|hasn't|has\s+not|didn't|did\s+not|couldn't|could\s+not|can't|cannot)\s+(?:yet\s+)?(?:run|verify|test|check|execute|say|confirm)"
    r"|untested|unverified|without\s+(?:running|testing|verifying))\b"
    r"|아직\s*(?:안|못)|(?:돌리지|실행(?:하지)?|검증(?:하지)?|확인(?:하지)?)\s*(?:않|못)|미검증|미확인)",
    re.IGNORECASE,
)
EXEMPT_CLAIM_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:not|never|cannot|no\s+longer|fail(?:s|ed|ing|ures?)?|broken|red)\b|n't\b"
    r"|않|못|아니|(?:^|\s)안\s|미(?:통과|완료|구현|검증|반영)|불통과|실패(?:하|했|해|함|입니다|예요|중)|(?:에러|오류)가\s*(?:나|발생))",
    re.IGNORECASE,
)
MIXED_FAIL_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:(?<![0-9])[1-9]\d*\s*(?:failed|failures?|fail)\b|실패\s*:?\s*[1-9]|(?<![0-9])[1-9]\d*\s*(?:건|개)?\s*실패)",
    re.IGNORECASE,
)
REPORTED_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:according\s+to|the\s+user\s+(?:said|reported|noted)|ci\s+(?:reported|showed)|reviewer\s+(?:said|noted)|reported\s+that)\b"
    r"|(?:사용자|리뷰어|CI)가?\s*(?:말한|보고한|알려준))",
    re.IGNORECASE,
)

CLAIM_SATISFIERS: Final[Dict[str, Tuple[str, ...]]] = {
    "test": ("test",),
    "typecheck": ("typecheck", "lsp"),
    "lint": ("lint",),
    "build": ("build",),
    "run": ("run", "test", "build"),
    "exists": ("lookup", "test", "typecheck", "lint", "build", "run", "lsp"),
    "done": ("test", "typecheck", "lint", "build", "run", "lsp"),
}

CLAIM_RULES: Final[Tuple[Tuple[str, re.Pattern[str]], ...]] = (
    ("test", re.compile(
        r"(?:(?<![0-9])0\s*(?:failed|failures?|fail)\b|실패\s*:?\s*0(?![0-9])"
        r"|(?<![\w.])(\d+)\s*/\s*\1\s*(?:pass(?:ed|ing|es)?|통과)|\b[1-9]\d*\s+pass(?:ed|ing)?\b"
        r"|\b(?:tests?|suite|ci|checks)\b[^.\n]{0,30}?\b(?:pass(?:es|ed|ing)?|succeed(?:s|ed)?|green|ok)\b"
        r"|\b(?:should|will|would)\s+(?:now\s+|still\s+|all\s+)?pass\b"
        r"|테스트[^.\n]{0,20}?(?:모두\s*)?(?:통과|성공|패스)|(?:모두|전부|다)\s*통과|통과(?:했|합니다|해요|함|됐|된다|될|할)|(?<![0-9])[1-9]\d*\s*(?:개|건)?\s*통과)",
        re.IGNORECASE,
    )),
    ("typecheck", re.compile(
        r"(?:\b(?:typecheck(?:s|ing)?|type\s*checks?|tsc|tsgo|pyright|mypy)\b[^.\n]{0,25}?\b(?:pass(?:es|ed)?|clean|green|ok)\b"
        r"|\bno\s+(?:type|ts|typescript)\s+errors?\b|타입\s*(?:체크|검사)[^.\n]{0,18}?(?:통과|깨끗|성공)|타입\s*(?:에러|오류)\s*(?:없|0))",
        re.IGNORECASE,
    )),
    ("lint", re.compile(
        r"(?:\b(?:lint(?:er|ing)?|ruff|eslint|biome|check-no-excuse|check-test-junk)\b[^.\n]{0,25}?\b(?:pass(?:es|ed)?|clean|green|0\s+violations?)\b"
        r"|린트[^.\n]{0,15}?(?:통과|성공|깨끗))",
        re.IGNORECASE,
    )),
    ("build", re.compile(
        r"(?:\bbuilds?\b[^.\n]{0,18}?\b(?:pass(?:es|ed)?|succeed(?:s|ed)?|green|works)\b|빌드[^.\n]{0,15}?(?:통과|성공|완료))",
        re.IGNORECASE,
    )),
    ("run", re.compile(
        r"(?:\b(?:works|is\s+working|runs)\s+(?:as\s+expected|correctly|end\s+to\s+end|fine)\b|(?:정상(?:적으로)?|잘)\s*(?:동작|작동))",
        re.IGNORECASE,
    )),
    ("exists", re.compile(
        r"(?:\balready\s+(?:exists?|implemented|in\s+place|supported|wired\s+up|present)\b"
        r"|이미\s*(?:있|존재|구현(?:되어|돼|됐|되었|했|해)|되어|돼|지원(?:되|돼|해|합)|반영(?:되|돼|됐|했)|들어))",
        re.IGNORECASE,
    )),
    ("done", re.compile(
        r"(?:^(?:done|completed|finished|fixed|implemented|verified|confirmed|all\s+set)\b"
        r"|^(?:완료|끝|구현\s*완료|수정\s*완료|확인\s*완료)|완료(?:했|됐|되었|입니다|됨)|끝났(?:어요|습니다|다))",
        re.IGNORECASE,
    )),
)


class ClaimHit(NamedTuple):
    kind: str
    sentence: str
    reported: bool = False


class StopContinueDecision(TypedDict):
    decision: str
    reason: str


StopPayload = Dict[str, Union[str, int, bool, List[str]]]


def strip_non_prose(text: str) -> str:
    """Remove `<omo-*>`, fenced/inline code, blockquotes, quoted spans, and URLs without breaking contractions."""
    cleaned = re.sub(r"<(omo-[a-z0-9_-]+|ultrawork-mode)>[\s\S]*?</\1>", " ", text, flags=re.IGNORECASE)
    cleaned = re.sub(r"```[\s\S]*?```|~~~[\s\S]*?~~~", " ", cleaned)
    cleaned = re.sub(r"(?<!`)(`+)(?!`)[\s\S]*?(?<!`)\1(?!`)", " ", cleaned)
    cleaned = re.sub(r"^\s*>.*$", "", cleaned, flags=re.MULTILINE)
    cleaned = re.sub(r'"[^"\n]{1,200}"|\u201C[^\u201D\n]{1,200}\u201D', " ", cleaned)
    cleaned = re.sub(r"(?<![\w'])'[^'\n]{1,200}'(?![\w])|\u2018[^\u2019\n]{1,200}\u2019|[\u300C\u300E][^\u300D\u300F\n]{1,200}[\u300D\u300F]", " ", cleaned)
    cleaned = re.sub(r"https?://\S+", " ", cleaned)
    return cleaned


def extract_claims(prose: str) -> List[ClaimHit]:
    """Extract non-exempt test/typecheck/lint/build/run verification pass claims from prose."""
    cleaned = strip_non_prose(prose)
    sents = [s.strip() for s in re.split(r"(?<=[.!?。\n])\s+", cleaned) if s.strip()]
    hits: List[ClaimHit] = []
    seen = set()
    for idx, s in enumerate(sents):
        if len(s) < 2 or CONDITIONAL_RE.search(s):
            continue
        window = " ".join(sents[max(0, idx - 1) : idx + 2])
        if ADMITTED_RE.search(window) or EXEMPT_CLAIM_RE.search(ZERO_FAIL_RE.sub("", s)):
            continue
        has_fail = bool(MIXED_FAIL_RE.search(s))
        is_reported = bool(REPORTED_RE.search(s))
        for kind, pat in CLAIM_RULES:
            if has_fail and kind == "test":
                continue
            if pat.search(s) and (kind, s[:80]) not in seen:
                seen.add((kind, s[:80]))
                hits.append(ClaimHit(kind, s[:180], is_reported))
    return hits


def _evaluate_claim_status(
    claim: ClaimHit, receipts: List[hook_state.ReceiptRecord], transcript_path: str = ""
) -> Optional[str]:
    if claim.kind in ("run", "done") and not any(r.get("kind") == "edit" and r.get("relevant") for r in receipts):
        return None
    satisfiers = CLAIM_SATISFIERS.get(claim.kind, (claim.kind,))
    checks = [r for r in receipts if r.get("kind") == "check" and any(k in (r.get("categories") or []) for k in satisfiers)]
    if claim.kind == "exists":
        if any(not c.get("errored") for c in checks):
            return None
        return None if (claim.reported or any(r.get("kind") == "check" for r in receipts)) else "no supporting lookup/check observed in session"
    if not checks:
        return None if claim.reported else "no supporting check observed in session"
    latest = checks[-1]
    bg_task_id = str(latest.get("bgTaskId") or "").strip()
    step_raw = latest.get("stepIdx")
    tr_confirmed, tr_unconfirmed = False, False
    if bg_task_id:
        outcome = transcript_scan.inspect_bg_task_outcome(transcript_path, bg_task_id)
        if outcome:
            return f"latest {claim.kind} check {outcome} (`{latest.get('command', '')}`)"
    elif isinstance(step_raw, int) and step_raw > 0 and transcript_path:
        outcome = inspect_step_outcome(transcript_path, step_raw)
        if outcome:
            return f"latest {claim.kind} check {outcome} (`{latest.get('command', '')}`)"
        t_err, t_bg, t_ok, t_body = transcript_scan.inspect_step_verification(transcript_path, step_raw)
        if t_err:
            return f"latest {claim.kind} check {t_err} (`{latest.get('command', '')}`)"
        if t_bg:
            bg_out = transcript_scan.inspect_bg_task_outcome(transcript_path, t_bg)
            if bg_out:
                return f"latest {claim.kind} check {bg_out} (`{latest.get('command', '')}`)"
            tr_confirmed = True
        elif t_ok:
            tr_confirmed = True
        elif t_body:
            tr_unconfirmed = True
    if latest.get("errored"):
        return f"latest {claim.kind} check failed (`{latest.get('command', '')}`)"
    if latest.get("pending") and not bg_task_id and not tr_confirmed:
        return f"latest {claim.kind} check is still pending (`{latest.get('command', '')}`)"
    if ((latest.get("unconfirmed") and not tr_confirmed) or tr_unconfirmed) and not bg_task_id and claim.kind in ("test", "typecheck", "lint", "build", "done", "run"):
        return f"latest {claim.kind} check did not confirm terminal success (`{latest.get('command', '')}`)"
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
    hook_state.write_turn_state(conv_id, "claim_flags", {"items_json": json.dumps(flagged[:20], ensure_ascii=False), "delivered": False})
    reason = "\n".join([
        "<claim-receipt>",
        "Your last answer states verification results not backed by a clean check after the latest edit:",
        *flagged,
        "Run the relevant check and report its actual result, or state plainly that it was not verified. (Shown once per turn.)",
        "</claim-receipt>",
    ])
    return {"decision": "continue", "reason": reason}


def render_gate_reviewer_flags(conv_id: str, consume: bool = False) -> Optional[str]:
    """Return `<claim-receipt-flags>` block for gate reviewers if prior claims were flagged."""
    rec = hook_state.read_turn_state(conv_id, "claim_flags") or {}
    if consume and rec.get("delivered"):
        return None
    try:
        items = json.loads(str(rec.get("items_json") or ""))
    except (ValueError, TypeError):
        return None
    if not isinstance(items, list) or not items:
        return None
    if consume:
        hook_state.write_turn_state(conv_id, "claim_flags", {"items_json": str(rec.get("items_json") or ""), "delivered": True})
    return "\n".join([
        "<claim-receipt-flags>",
        "The parent session made these success claims without a supporting check result (claim-receipt). Treat each as unverified and reproduce it from the artifacts:",
        *[str(x) for x in items[:20]],
        "</claim-receipt-flags>",
    ])
