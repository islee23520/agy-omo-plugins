#!/usr/bin/env python3
"""Official Claude Code `statusLine` bridge caching non-secret `rate_limits` for Antigravity statusline."""
from __future__ import annotations

import datetime
import json
import math
import os
import re
import subprocess
import sys
import time
from typing import Dict, Optional, Union

Scalar = Union[None, bool, int, float, str]
JsonVal = Union[Scalar, list, dict]
JsonMap = Dict[str, JsonVal]

_ISO_FRAC_RE = re.compile(r"\.\d+")
_NUM_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def _parse_epoch(val: JsonVal) -> Optional[float]:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        num = float(val)
        return ((num / 1000.0) if num > 1e12 else (num if num > 0 else None)) if math.isfinite(num) else None
    if not isinstance(val, str):
        return None
    text = val.strip()
    if not text:
        return None
    if _NUM_RE.match(text):
        num = float(text)
        return ((num / 1000.0) if num > 1e12 else (num if num > 0 else None)) if math.isfinite(num) else None
    iso = _ISO_FRAC_RE.sub("", text[:-1] + "+00:00" if text[-1] in ("Z", "z") else text)
    try:
        dt = datetime.datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        ts = dt.timestamp()
        return ts if (math.isfinite(ts) and ts > 0) else None
    except ValueError:
        return None


def _rate_limits_path() -> str:
    ov = os.environ.get("OMO_CLAUDE_RATE_LIMITS_PATH", "").strip()
    if ov:
        return ov
    return os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "cache", "claude-rate-limits.json")


def _models_cache_path() -> str:
    ov = os.environ.get("OMO_CLAUDE_MODELS_PATH", "").strip()
    if ov:
        return ov
    return os.path.join(os.path.dirname(_rate_limits_path()), "hc-claude-models.json")


def _chain_config_path() -> str:
    ov = os.environ.get("OMO_CLAUDE_STATUSLINE_CHAIN_PATH", "").strip()
    if ov:
        return ov
    return os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "claude-statusline-chain.json")


def _atomic_write_json(path: str, payload: JsonMap) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.write("\n")
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if os.name != "nt" or attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))
    except OSError:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError as rm_exc:
                sys.stderr.write(f"claude statusline bridge cleanup warning: {rm_exc}\n")
        raise


def extract_rate_limits(payload: JsonVal, now: Optional[float] = None) -> Optional[JsonMap]:
    """Extract non-secret `five_hour` and `seven_day` windows from Claude Code statusLine JSON."""
    if not isinstance(payload, dict):
        return None
    rl = payload.get("rate_limits")
    if not isinstance(rl, dict):
        return None
    out: JsonMap = {"ts": time.time() if now is None else float(now), "source": "claude-statusline"}
    found = False
    for k in ("five_hour", "seven_day"):
        ent = rl.get(k)
        if not isinstance(ent, dict):
            continue
        used = ent.get("used_percentage")
        if isinstance(used, (int, float)) and not isinstance(used, bool) and math.isfinite(float(used)):
            win: JsonMap = {"used_percentage": max(0.0, min(100.0, float(used)))}
            resets = _parse_epoch(ent.get("resets_at"))
            if resets is not None:
                win["resets_at"] = resets
            out[k] = win
            found = True
    return out if found else None


def save_model_info(payload: JsonVal, now: Optional[float] = None) -> bool:
    """Persist exact Claude Code `model.id` per `$HC_TERMINAL_ID` and family alias (`opus`/`sonnet`/`haiku`)."""
    m_obj = payload.get("model") if isinstance(payload, dict) else None
    mid = str(m_obj.get("id") or "").strip() if isinstance(m_obj, dict) else ""
    if not mid:
        return False
    dname = str(m_obj.get("display_name") or "").strip() if isinstance(m_obj, dict) else ""
    cur_now = time.time() if now is None else float(now)
    mpath = _models_cache_path()
    doc: JsonMap = {}
    if os.path.isfile(mpath):
        try:
            with open(mpath, "r", encoding="utf-8", errors="ignore") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                doc = loaded
        except (OSError, ValueError):
            doc = {}
    raw_terms = doc.get("terminals")
    terms: Dict[str, JsonMap] = {
        k: v for k, v in raw_terms.items()
        if isinstance(k, str) and isinstance(v, dict) and (cur_now - float(v.get("ts") or 0.0)) < 86400
    } if isinstance(raw_terms, dict) else {}
    raw_aliases = doc.get("aliases")
    aliases: Dict[str, str] = {str(k): str(v) for k, v in raw_aliases.items() if isinstance(v, str)} if isinstance(raw_aliases, dict) else {}
    hc_tid = os.environ.get("HC_TERMINAL_ID", "").strip()
    if hc_tid:
        terms[hc_tid] = {"id": mid, "display_name": dname, "ts": cur_now}
    low = mid.lower()
    for al in ("fable", "opus", "sonnet", "haiku"):
        if al in low:
            aliases[al] = mid
    try:
        _atomic_write_json(mpath, {"ts": cur_now, "terminals": terms, "aliases": aliases})
        return True
    except OSError:
        return False


def save_rate_limits(payload: JsonVal, now: Optional[float] = None) -> bool:
    """Persist Claude Code `rate_limits` snapshot when valid; never clobber on empty ticks."""
    extracted = extract_rate_limits(payload, now=now)
    if not extracted:
        return False
    try:
        _atomic_write_json(_rate_limits_path(), extracted)
        return True
    except OSError:
        return False


def _run_chained_command(raw_stdin: str) -> str:
    if os.environ.get("OMO_CLAUDE_BRIDGE_ACTIVE", "").strip() == "1":
        return ""
    cpath = _chain_config_path()
    if not os.path.isfile(cpath):
        return ""
    try:
        with open(cpath, "r", encoding="utf-8", errors="ignore") as f:
            cfg = json.load(f)
    except (OSError, ValueError):
        return ""
    cmd = str(cfg.get("command") or "").strip() if isinstance(cfg, dict) else ""
    if not cmd or "claude_statusline_bridge.py" in cmd:
        return ""
    try:
        env = dict(os.environ, OMO_CLAUDE_BRIDGE_ACTIVE="1")
        res = subprocess.run(cmd, shell=True, input=raw_stdin, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=3.0, env=env)
        return res.stdout or ""
    except (OSError, subprocess.SubprocessError):
        return ""


def main() -> int:
    """Read Claude Code statusLine stdin JSON, cache rate_limits, and forward any chained statusLine."""
    for stream in (sys.stdin, sys.stdout):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        raw = sys.stdin.read()
    except OSError:
        return 0
    if raw.strip():
        try:
            parsed = json.loads(raw)
            save_rate_limits(parsed)
            save_model_info(parsed)
        except ValueError:
            raw = raw
    chained = _run_chained_command(raw)
    if chained:
        try:
            sys.stdout.write(chained)
        except (OSError, BrokenPipeError):
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
