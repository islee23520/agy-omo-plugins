#!/usr/bin/env python3
"""Hot-reload live sibling `agy` lanes via `hc send` without interrupting active work."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Dict, Final, List, Optional, Set, Union

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

def _plugin_version() -> str:
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "plugin.json")
    try:
        with open(p, "r", encoding="utf-8") as f:
            ver = json.load(f).get("version")
        return ver.strip() if isinstance(ver, str) and ver.strip() else "2.12.2"
    except (OSError, ValueError, TypeError):
        return "2.12.2"


def _build_default_message() -> str:
    try:
        import agy_omo_config

        strat = agy_omo_config.get_routing_strategy() or "agy-native-first"
        pol = agy_omo_config.get_session_policy()
        pair = agy_omo_config.get_orchestrator_pair()
        mode_desc = f"direct `{pol['direct_model']}`" if pol["session_mode"] == "direct" else f"orchestrator `{pair['planner']}` + `{pair['executor']}`"
        pol_summary = f"active policy: {mode_desc}, strategy=`{strat}`, floor=`{pol['reasoning_floor']}`"
    except (ImportError, OSError):
        pol_summary = "active policy updated on disk"
    return (
        f"[참고 반영만, 기존 승인 대기/진행 작업 착수 승인 아님] [omo-native hot-reload] `omo-native` v{_plugin_version()} "
        f"and `~/.omo/agy-omo.jsonc` updated ({pol_summary}). "
        "Keep your current task or approval wait uninterrupted — your `PreInvocation` hook automatically injects the refreshed "
        "`[omo-native dispatch]` & `rules/AGENTS.md` on this/next turn (run `/model` only if you want to switch this interactive TUI's own model)."
    )


DEFAULT_MESSAGE: Final[str] = _build_default_message()


class HotReloadEntry(TypedDict, total=False):
    address: str
    status: str
    reason: str
    lane_status: Optional[str]
    response: Union[str, Dict[str, Union[str, int, bool]]]
    error: str


class HotReloadReport(TypedDict):
    dry_run: bool
    self_excluded: List[str]
    sent: List[HotReloadEntry]
    skipped: List[HotReloadEntry]
    errors: List[HotReloadEntry]


class HotReloadError(Exception):
    """Raised when `hc ls --json` fails."""


def _run_hc(args: List[str], timeout: int = 15) -> subprocess.CompletedProcess:
    return subprocess.run(["hc"] + args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)


def _ancestor_pids() -> Set[int]:
    pids: Set[int] = {os.getpid(), os.getppid()}
    if os.name == "nt":
        return pids
    try:
        out = subprocess.check_output(["ps", "-eo", "pid=,ppid="], text=True, timeout=2)
        parent: Dict[int, int] = {}
        for line in out.splitlines():
            parts = line.split()
            if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
                parent[int(parts[0])] = int(parts[1])
        cur = os.getppid()
        for _ in range(32):
            if cur <= 1 or cur in pids:
                break
            pids.add(cur)
            cur = parent.get(cur, 0)
    except (OSError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"note: ancestor pid scan skipped: {exc}\n")
    return pids


def _is_self(addr: str, env_self_id: str, anc_pids: Set[int]) -> bool:
    if env_self_id and addr == env_self_id:
        return True
    if "/" in addr:
        return False
    res = _run_hc(["get", addr], timeout=10)
    if res.returncode != 0:
        return False
    try:
        info = json.loads(res.stdout)
    except json.JSONDecodeError:
        return False
    if not isinstance(info, dict):
        return False
    term_pid = info.get("pid")
    fg = info.get("foreground")
    fg_pid = fg.get("pid") if isinstance(fg, dict) else None
    return (isinstance(term_pid, int) and term_pid in anc_pids) or (isinstance(fg_pid, int) and fg_pid in anc_pids)


def hot_reload_lanes(
    only: Optional[List[str]] = None, dry_run: bool = False, message: Optional[str] = None
) -> HotReloadReport:
    """Broadcast non-disruptive hot-reload message to live sibling `agy` terminals."""
    res = _run_hc(["ls", "--json"], timeout=15)
    if res.returncode != 0:
        raise HotReloadError(res.stderr.strip() or "hc ls --json failed")
    data = json.loads(res.stdout)
    terminals = data.get("terminals") or []

    env_self_id = os.environ.get("HC_TERMINAL_ID", "").strip()
    anc_pids = _ancestor_pids()
    only_set = set(only) if only else None
    msg = message or _build_default_message()

    self_excluded: List[str] = []
    sent: List[HotReloadEntry] = []
    skipped: List[HotReloadEntry] = []
    errors: List[HotReloadEntry] = []

    for term in terminals:
        addr = term.get("address") if isinstance(term, dict) else None
        if not isinstance(addr, str) or not addr:
            continue
        if term.get("agent") != "antigravity" or term.get("state") != "live":
            continue
        if only_set is not None and addr not in only_set:
            skipped.append({"address": addr, "reason": "not_in_only"})
            continue
        if _is_self(addr, env_self_id, anc_pids):
            self_excluded.append(addr)
            continue
        if dry_run:
            sent.append({"address": addr, "status": "dry_run", "lane_status": term.get("status")})
            continue
        try:
            send_res = _run_hc(["send", "--json", addr, msg], timeout=15)
        except subprocess.TimeoutExpired:
            skipped.append({"address": addr, "reason": "send_timeout_busy", "lane_status": term.get("status")})
            continue
        if send_res.returncode == 0:
            raw_out = send_res.stdout.strip()
            payload: Union[str, Dict[str, Union[str, int, bool]]] = raw_out
            if raw_out.startswith("{"):
                try:
                    loaded = json.loads(raw_out)
                    if isinstance(loaded, dict):
                        payload = loaded
                except json.JSONDecodeError:
                    payload = raw_out
            sent.append({"address": addr, "status": "sent", "lane_status": term.get("status"), "response": payload})
        else:
            errors.append({"address": addr, "error": send_res.stderr.strip() or send_res.stdout.strip()})

    return {"dry_run": dry_run, "self_excluded": self_excluded, "sent": sent, "skipped": skipped, "errors": errors}


def main() -> int:
    parser = argparse.ArgumentParser(description="Hot-reload live sibling agy lanes via hc send.")
    parser.add_argument("--dry-run", action="store_true", help="List targets without sending.")
    parser.add_argument("--only", nargs="+", help="Restrict to specific terminal address(es).")
    parser.add_argument("--message", default=None, help="Custom message to send.")
    args = parser.parse_args()
    try:
        report = hot_reload_lanes(only=args.only, dry_run=args.dry_run, message=args.message)
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 1 if report["errors"] else 0
    except (HotReloadError, OSError, json.JSONDecodeError, subprocess.SubprocessError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
