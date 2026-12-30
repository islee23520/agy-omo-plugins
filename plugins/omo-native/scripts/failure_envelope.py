#!/usr/bin/env python3
"""Canonical crash-only worker outcome classifier and orthogonal failure taxonomy.

Adapted for Antigravity's thin-fabric orchestration layer:
- Orthogonal axes: `owner` x `scope` x `recoverability` x `failure_class`.
- Fail-hard unknown fallback: unrecognized failure classes default to `hard`.
- Crash-only worker classification: observed terminal completion evidence beats
  transient non-zero exit codes or cancel races, distinguishing `no_turn_completed`,
  `no_work_produced`, and `no_events_emitted`.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, Final, Optional, Tuple

VALID_OWNERS: Final[frozenset[str]] = frozenset({"plugin", "orchestrator", "worker", "runtime"})
VALID_SCOPES: Final[frozenset[str]] = frozenset({"system", "dag", "stage", "session"})
VALID_RECOVERABILITIES: Final[frozenset[str]] = frozenset({"hard", "recoverable", "degrade"})

CLASS_DEFAULTS: Final[Dict[str, Tuple[str, str, str]]] = {
    "config_invalid": ("plugin", "system", "hard"),
    "harness_unavailable": ("runtime", "system", "degrade"),
    "timeout": ("worker", "session", "recoverable"),
    "aborted": ("orchestrator", "session", "hard"),
    "cancelled": ("orchestrator", "session", "hard"),
    "killed": ("runtime", "session", "recoverable"),
    "no_turn_completed": ("worker", "session", "recoverable"),
    "no_work_produced": ("worker", "session", "recoverable"),
    "no_events_emitted": ("runtime", "session", "recoverable"),
    "policy_blocked": ("plugin", "stage", "hard"),
    "io_error": ("runtime", "stage", "recoverable"),
    "unknown": ("runtime", "system", "hard"),
}


@dataclass(frozen=True)
class FailureEnvelope:
    failure_class: str
    owner: str
    scope: str
    recoverability: str
    reason: str
    retryable: bool

    def to_dict(self) -> Dict[str, object]:  # noqa: OBJECT_OK
        return asdict(self)


def build_failure_envelope(
    failure_class: str,
    reason: str = "",
    *,
    owner: Optional[str] = None,
    scope: Optional[str] = None,
    recoverability: Optional[str] = None,
) -> FailureEnvelope:
    """Construct a validated FailureEnvelope; unknown classes fail hard (`recoverability='hard'`)."""
    raw_cls = str(failure_class or "").strip().lower()
    norm_cls = raw_cls if raw_cls in CLASS_DEFAULTS else "unknown"
    def_owner, def_scope, def_rec = CLASS_DEFAULTS[norm_cls]
    eff_owner = str(owner).strip().lower() if owner and str(owner).strip().lower() in VALID_OWNERS else def_owner
    eff_scope = str(scope).strip().lower() if scope and str(scope).strip().lower() in VALID_SCOPES else def_scope
    if norm_cls == "unknown":
        eff_rec = "hard"
    else:
        eff_rec = str(recoverability).strip().lower() if recoverability and str(recoverability).strip().lower() in VALID_RECOVERABILITIES else def_rec
    msg = " ".join(str(reason or "").split())[:240] or f"{norm_cls} failure"
    return FailureEnvelope(
        failure_class=norm_cls,
        owner=eff_owner,
        scope=eff_scope,
        recoverability=eff_rec,
        reason=msg,
        retryable=(eff_rec == "recoverable"),
    )


def classify_worker_outcome(
    *,
    exit_code: Optional[int],
    saw_result: bool = False,
    saw_action: bool = False,
    saw_init: bool = False,
    cancelled: bool = False,
    killed: bool = False,
    timed_out: bool = False,
) -> Tuple[str, Optional[FailureEnvelope]]:
    """Crash-only outcome classifier: drain stream first, then classify deterministically.

    Returns `(status, failure_envelope)` where `status == 'completed'` implies `failure_envelope is None`.
    """
    if saw_result:
        return "completed", None
    if cancelled:
        return "cancelled", build_failure_envelope("cancelled", "worker cancelled before completion", owner="orchestrator", scope="session")
    if timed_out:
        return "failed", build_failure_envelope("timeout", "worker timed out before emitting terminal result", owner="worker", scope="session")
    if killed or (isinstance(exit_code, int) and not isinstance(exit_code, bool) and exit_code < 0):
        return "killed", build_failure_envelope("killed", f"worker terminated by signal (exit={exit_code})", owner="runtime", scope="session")
    if saw_action:
        return "failed", build_failure_envelope("no_turn_completed", f"worker took actions without completing turn (exit={exit_code})", owner="worker", scope="session")
    if saw_init:
        return "failed", build_failure_envelope("no_work_produced", f"worker initialized without producing actions (exit={exit_code})", owner="worker", scope="session")
    return "failed", build_failure_envelope("no_events_emitted", f"worker exited with no observed events (exit={exit_code})", owner="runtime", scope="session")
