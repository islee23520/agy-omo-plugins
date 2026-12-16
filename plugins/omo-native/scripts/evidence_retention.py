#!/usr/bin/env python3
"""Automatic `.omo/evidence/` retention cleanup matching OmO 5.1.112+ (`#10799`)."""
from __future__ import annotations

import os
import shutil
import sys
import time
from typing import Dict, List, Optional

import omo_config

DEFAULT_RETENTION_DAYS = 30
SECONDS_PER_DAY = 86400.0


def load_retention_days(cwd: str, path: Optional[str] = None) -> Optional[int]:
    """Load `evidence.retention_days` from `omo.jsonc` (default 30, 0 disables, None skips on error)."""
    cfg, warn = omo_config.load_omo_config(path=path, cwd=cwd)
    if warn:
        sys.stderr.write(f"[omo-native] evidence retention skipped: configuration unreadable ({warn})\n")
        return None
    ev = cfg.get("evidence")
    if ev is None:
        return DEFAULT_RETENTION_DAYS
    if not isinstance(ev, dict):
        sys.stderr.write("[omo-native] evidence retention skipped: invalid `evidence` config block\n")
        return None
    days = ev.get("retention_days")
    if days is None:
        return DEFAULT_RETENTION_DAYS
    if isinstance(days, bool) or not isinstance(days, int) or days < 0:
        sys.stderr.write("[omo-native] evidence retention skipped: invalid `evidence.retention_days`\n")
        return None
    return days


def _newest_entry_mtime(dir_path: str) -> float:
    newest = os.lstat(dir_path).st_mtime
    for root, dirs, files in os.walk(dir_path, followlinks=False):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for fn in files:
            fp = os.path.join(root, fn)
            if os.path.islink(fp):
                continue
            try:
                mt = os.lstat(fp).st_mtime
                if mt > newest:
                    newest = mt
            except OSError:
                continue
    return newest


def prune_expired_evidence(
    cwd: str, now: Optional[float] = None, retention_days: Optional[int] = None, config_path: Optional[str] = None
) -> Dict[str, List[str]]:
    """Remove expired subdirectories under `<cwd>/.omo/evidence/` without following symlinks."""
    out: Dict[str, List[str]] = {"removed": [], "failed": []}
    if not cwd or not os.path.isdir(cwd):
        return out
    home_real = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    cwd_real = os.path.normcase(os.path.realpath(cwd))
    if cwd_real == home_real:
        return out
    days = retention_days if retention_days is not None else load_retention_days(cwd, path=config_path)
    if days is None or days <= 0:
        return out
    ev_dir = os.path.join(cwd, ".omo", "evidence")
    if os.path.islink(ev_dir) or not os.path.isdir(ev_dir):
        return out
    cur_now = time.time() if now is None else float(now)
    cutoff = days * SECONDS_PER_DAY
    try:
        entries = sorted(os.listdir(ev_dir))
    except OSError as exc:
        sys.stderr.write(f"[omo-native] evidence retention list failed: {exc}\n")
        return out
    for name in entries:
        sub = os.path.join(ev_dir, name)
        if os.path.islink(sub) or not os.path.isdir(sub):
            continue
        try:
            newest = _newest_entry_mtime(sub)
        except OSError as exc:
            out["failed"].append(name)
            sys.stderr.write(f"[omo-native] evidence retention stat failed for {name}: {exc}\n")
            continue
        if (cur_now - newest) > cutoff:
            try:
                shutil.rmtree(sub)
                out["removed"].append(name)
            except OSError as exc:
                out["failed"].append(name)
                sys.stderr.write(f"[omo-native] evidence retention failed for {name}: {exc}\n")
    if out["removed"]:
        sys.stderr.write(f"[omo-native] evidence retention removed expired folders (days={days}): {', '.join(out['removed'])}\n")
    return out


def run_session_start(roots: List[str]) -> None:
    """Run evidence retention on the primary workspace root if enabled."""
    if not roots:
        return
    cwd = roots[0]
    if not omo_config.is_hook_disabled("evidence-retention", cwd=cwd):
        prune_expired_evidence(cwd)
