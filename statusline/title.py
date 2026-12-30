#!/usr/bin/env python3
"""Antigravity CLI dynamic terminal window title generator."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from typing import Dict, List, Union

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

try:
    import statusline_dynamic  # noqa: E402
except (ImportError, SyntaxError, OSError):
    if __name__ == "__main__":
        sys.exit(0)
    raise

JsonMap = Dict[str, Union[None, bool, int, float, str, list, dict]]


def _read_json_map(path: str) -> JsonMap:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            obj = json.load(f)
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _session_extras(data: JsonMap) -> List[str]:
    cid = next((str(data[k]).strip() for k in ("conversation_id", "conversationId", "session_id", "sessionId") if isinstance(data.get(k), str) and str(data[k]).strip()), "")
    if not cid:
        return []
    now = time.time()
    base = os.environ.get("OMO_SURFACE_BASE", "").strip() or os.path.join(tempfile.gettempdir(), "omo-native-surface")
    extras: List[str] = []
    wdoc = _read_json_map(os.path.join(base, "_active_workflows.json"))
    wfs = wdoc.get("workflows") if isinstance(wdoc.get("workflows"), dict) else {}
    wf_n = sum(1 for v in wfs.values() if isinstance(v, dict) and v.get("status") == "running" and str(v.get("conv_id") or "") == cid and (now - float(v.get("ts") or 0.0)) < 1800)
    if wf_n:
        extras.append(f"wf:{wf_n}")
    hdoc = _read_json_map(os.path.join(base, "_hc_lanes.json"))
    lanes = hdoc.get("lanes") if isinstance(hdoc.get("lanes"), dict) else {}
    hc_n = sum(1 for v in lanes.values() if isinstance(v, dict) and str(v.get("conv_id") or "") == cid and str(v.get("status") or "").lower() not in ("done", "completed", "failed", "blocked", "idle") and (now - float(v.get("ts") or 0.0)) < 1800)
    if hc_n:
        extras.append(f"hc:{hc_n}")
    cwd = str(data.get("cwd") or "").strip()
    if cwd and os.path.isdir(os.path.join(cwd, ".omo", "dags", "runs")):
        rdir = os.path.join(cwd, ".omo", "dags", "runs")
        dag_n = 0
        for fn in os.listdir(rdir):
            if not fn.endswith(".json"):
                continue
            doc = _read_json_map(os.path.join(rdir, fn))
            if str(doc.get("conv_id") or "") == cid and str(doc.get("status") or "").lower() not in ("completed", "cancelled", "canceled", "superseded"):
                dag_n += 1
        if dag_n:
            extras.append(f"dag:{dag_n}")
    return extras


def render_title(data: JsonMap) -> str:
    """Render a plain-text single-line terminal window title from `data`."""
    return statusline_dynamic.format_window_title(data, extra_chips=_session_extras(data))


def main() -> int:
    """Read status JSON from stdin and write the plain-text window title to stdout."""
    try:
        for stream in (sys.stdin, sys.stdout):
            if hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        payload = sys.stdin.read()
        data = json.loads(payload) if payload.strip() else None
        if isinstance(data, dict):
            sys.stdout.write(render_title(data) + "\n")
            sys.stdout.flush()
    except Exception:  # noqa: BROAD_EXCEPT_OK
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
