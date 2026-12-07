#!/usr/bin/env python3
"""Delegate unchanged Ultimate Browsing to a non-AGY interactive hc child lane."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Dict, Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import external_agents  # noqa: E402


def _unavailable(reason: str) -> Dict[str, object]:  # noqa: OBJECT_OK
    return {
        "ok": False,
        "delegationUnavailable": True,
        "error": reason,
        "safeFallback": "Use browser + bsk_assist or web-reader in AGY; keep ToS-safe limits.",
    }


def delegate(task: str, cwd: Optional[str] = None, harness: str = "auto", timeout_seconds: int = 180) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Require a local Codex/Claude hc lane; never fall back to AGY or direct mode."""
    if harness not in ("auto", "codex", "claude"):
        return _unavailable("Only Codex or Claude child lanes are supported.")
    if not task.strip():
        return _unavailable("A non-empty browsing task is required.")
    if os.environ.get("OMO_DISABLE_HC_LANES", "").strip() == "1":
        return _unavailable("hc child lanes are disabled.")
    if not external_agents.find_binary("hc"):
        return _unavailable("hc is not installed.")
    candidates = ("codex", "claude") if harness == "auto" else (harness,)
    available = [name for name in candidates if external_agents.find_binary(name)]
    if not available:
        return _unavailable("No requested Codex/Claude CLI is installed.")
    root = os.environ.get("OMO_AI_ROOT", "").strip()
    omo_root = Path(root).expanduser().resolve() if root else Path.home() / ".bun/install/global/node_modules/omo-ai"
    skill = omo_root / "plugin/skills/ultimate-browsing/SKILL.md"
    if not skill.is_file():
        return _unavailable("The local omo-ai ultimate-browsing skill is missing.")
    prompt = (
        "Execute this scoped browsing task as the delegated worker.\n"
        "Read and follow the unchanged upstream Ultimate Browsing skill at " + str(skill) + ".\n"
        "Its browser-skill root is " + str(omo_root / "plugin/skills/browser") + ".\n"
        "Read only the relevant upstream references. Apply your own policies and the upstream "
        "account/profile boundaries; delegation does not expand authorization. "
        "Do not modify the source skill or the user's live browser profile. "
        "Do not spawn nested workers or terminals. Close task-owned browser sessions. "
        "Return the result with URLs, observed evidence, snapshot provenance when relevant, "
        "and any unresolved access/auth/challenge blockers.\n\nUser task:\n" + task
    )
    result: Dict[str, object] = {}  # noqa: OBJECT_OK
    for selected in available:
        result = external_agents.run_agent(
            harness=selected, role="implementer", prompt=prompt, cwd=cwd,
            execution_mode="hc", fallback="none", keep_lane=True,
            timeout_seconds=timeout_seconds,
        )
        if result.get("ok") or result.get("laneAddress"):
            break
    # A started/pending lane must be continued, not duplicated or silently replaced.
    if not result.get("ok") and not result.get("laneAddress"):
        result["delegationUnavailable"] = True
        result["safeFallback"] = "Use browser + bsk_assist or web-reader in AGY; keep ToS-safe limits."
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task-file", help="UTF-8 task file; omit to read stdin")
    parser.add_argument("--cwd")
    parser.add_argument("--harness", choices=("auto", "codex", "claude"), default="auto")
    parser.add_argument("--timeout", type=int, default=180)
    args = parser.parse_args()
    try:
        task = Path(args.task_file).read_text(encoding="utf-8") if args.task_file else sys.stdin.read()
        result = delegate(task, args.cwd, args.harness, args.timeout)
    except OSError as exc:
        result = _unavailable(str(exc))
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
