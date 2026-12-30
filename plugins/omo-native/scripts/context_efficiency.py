#!/usr/bin/env python3
"""Context-efficiency diagnostics, stale MCP cache pruner, and one-shot compaction advisor."""
from __future__ import annotations

import argparse, json, math, os, shutil, sys, time  # noqa: E401
from typing import Dict, Final, List, Optional, Sequence, Tuple

_SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import omo_paths  # noqa: E402

WARN_PCT: Final[int] = 70
CRITICAL_PCT: Final[int] = 82
SYSTEM_MEMFS_TOKEN_CAP: Final[int] = 4000
STALE_MCP_CACHE_DIRS: Final[Tuple[str, ...]] = (
    "omo-bundle_omo-bundle-bsk", "omo-bundle_omo-bundle-ast-grep", "omo-bundle_context7",
    "omo-bundle_sessions", "omo-bundle_grep_app", "omo-bundle_lsp", "omo-bundle_computer",
)

POLICY_SUMMARY: Final[Dict[str, object]] = {  # noqa: OBJECT_OK
    "optimal_band_pct": "0-69% of agy auto-compaction ceiling",
    "proactive_compact_pct": WARN_PCT,
    "critical_compact_pct": CRITICAL_PCT,
    "system_memfs_token_cap": SYSTEM_MEMFS_TOKEN_CAP,
    "rules": [
        "Operate in the 40-70% band of agy's auto-compaction ceiling; run `/compact <next focus>` at milestone boundaries before Context Rot / Compaction Cliff.",
        "Offload broad search, large logs, and heavy media inspection to subagents (`explore`, `librarian`, `multimodal-looker`) for Context-Folding.",
        "Keep system prompt prefixes and `system/*.md` memfs <= 4,000 tokens and stable per session to preserve KV-cache hit rate.",
        "Use bounded `read_file` ranges and redirect verbose CLI outputs to scratch/evidence files instead of dumping raw logs into root turns.",
        "Avoid unconditional per-turn cross-project memory hooks on `PreInvocation`; prefer project-scoped deduped recall (`Kibitzer` `surfaced.json`) and sleeptime `/facts` -> `/reflect` -> `/dream`.",
        "Prune stale legacy MCP schema cache directories and keep static customization budgets lean (`<= 42,000` chars).",
    ],
}


def _read_json_dict(path: str) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            loaded = json.load(fh)
        return loaded if isinstance(loaded, dict) else None
    except (OSError, ValueError, RecursionError):
        return None


def _base_home(home: Optional[str] = None) -> str:
    return os.path.abspath(os.path.expanduser(home)) if home else os.path.expanduser("~")


def classify_context_band(pct: Optional[float]) -> str:
    """Classify `agy` context usage percentage into optimal / watch / compact_recommended / critical."""
    if pct is None or pct < 0:
        return "unknown"
    if pct >= CRITICAL_PCT:
        return "critical"
    if pct >= WARN_PCT:
        return "compact_recommended"
    if pct >= 60:
        return "watch"
    return "optimal"


def read_live_context_snapshot(conv_id: Optional[str] = None, home: Optional[str] = None) -> Tuple[Optional[int], Optional[float]]:
    """Read `(used_percentage, snapshot_mtime)` atomically from one open descriptor of `statusline-last.json`."""
    override = os.environ.get("OMO_STATUSLINE_SNAPSHOT_PATH", "").strip()
    snap_p = os.path.abspath(os.path.expanduser(override)) if (override and home is None) else os.path.join(_base_home(home), ".gemini", "antigravity-cli", "statusline-last.json")
    if not os.path.isfile(snap_p):
        return None, None
    try:
        with open(snap_p, "r", encoding="utf-8-sig") as fh:
            snap_mtime: Optional[float] = os.fstat(fh.fileno()).st_mtime
            doc = json.load(fh)
    except (OSError, ValueError, RecursionError):
        return None, None
    if not isinstance(doc, dict):
        return None, None
    if conv_id:
        snap_cid = str(doc.get("conversation_id") or doc.get("conversationId") or "").strip()
        if snap_cid and snap_cid != conv_id:
            return None, None
    ctx = doc.get("context_window")
    raw_pct = (ctx.get("used_percentage") if isinstance(ctx, dict) else None)
    if raw_pct is None:
        raw_pct = doc.get("context_pct")
    if isinstance(raw_pct, (int, float)) and not isinstance(raw_pct, bool):
        return max(0, min(100, int(round(float(raw_pct))))), snap_mtime
    return None, None


def read_live_context_pct(conv_id: Optional[str] = None, home: Optional[str] = None) -> Optional[int]:
    """Read rounded context percentage from `statusline-last.json` (scoped to `conv_id` when given)."""
    return read_live_context_snapshot(conv_id=conv_id, home=home)[0]


def _is_symlink_or_reparse(path: str) -> bool:
    if os.path.islink(path):
        return True
    try:
        st = os.lstat(path)
        return bool(getattr(st, "st_file_attributes", 0) & 0x400)
    except OSError:
        return False


def _safe_mcp_cache_dir(home: Optional[str] = None) -> Optional[str]:
    base = _base_home(home)
    if _is_symlink_or_reparse(base):
        return None
    cur = base
    for part in (".gemini", "antigravity-cli", "mcp"):
        cur = os.path.join(cur, part)
        if not os.path.lexists(cur):
            return None
        if _is_symlink_or_reparse(cur) or not os.path.isdir(cur):
            return None
    return cur


def scan_stale_mcp_caches(home: Optional[str] = None) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    """List known legacy duplicate `omo-bundle_*` MCP schema cache directories under `~/.gemini/antigravity-cli/mcp/`."""
    mcp_dir = _safe_mcp_cache_dir(home=home)
    found: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    if not mcp_dir:
        return found
    real_root = os.path.realpath(mcp_dir)
    for name in STALE_MCP_CACHE_DIRS:
        p = os.path.join(mcp_dir, name)
        if not os.path.lexists(p) or _is_symlink_or_reparse(p) or not os.path.isdir(p):
            continue
        try:
            if os.path.commonpath([real_root, os.path.realpath(p)]) != real_root:
                continue
        except ValueError:
            continue
        total_bytes = 0
        try:
            for fn in os.listdir(p):
                fp = os.path.join(p, fn)
                if not _is_symlink_or_reparse(fp) and os.path.isfile(fp):
                    total_bytes += os.path.getsize(fp)
        except OSError:
            pass
        found.append({"name": name, "bytes": total_bytes})
    return found


def prune_stale_mcp_caches(home: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Remove only known legacy duplicate `omo-bundle_*` MCP schema cache directories (rejecting symlinks/reparse points)."""
    mcp_dir = _safe_mcp_cache_dir(home=home)
    removed: List[str] = []
    reclaimed_bytes = 0
    if not mcp_dir:
        return {"ok": True, "removed": removed, "reclaimed_bytes": reclaimed_bytes}
    real_root = os.path.realpath(mcp_dir)
    for item in scan_stale_mcp_caches(home=home):
        name = str(item["name"])
        target = os.path.join(mcp_dir, name)
        if not os.path.lexists(target) or _is_symlink_or_reparse(target) or not os.path.isdir(target):
            continue
        try:
            if os.path.commonpath([real_root, os.path.realpath(target)]) != real_root:
                continue
            shutil.rmtree(target)
            removed.append(name)
            reclaimed_bytes += int(item.get("bytes") or 0)
        except (OSError, ValueError):
            continue
    return {"ok": True, "removed": removed, "reclaimed_bytes": reclaimed_bytes}


def scan_external_pre_invoke_hooks(home: Optional[str] = None) -> List[str]:
    """Identify external `PreInvocation` hook groups in `~/.gemini/config/hooks.json` that may inject per-turn context."""
    hooks_p = os.path.join(_base_home(home), ".gemini", "config", "hooks.json")
    doc = _read_json_dict(hooks_p)
    if not isinstance(doc, dict):
        return []
    found: List[str] = []
    for group_name, events in sorted(doc.items()):
        if isinstance(events, dict) and isinstance(events.get("PreInvocation"), list) and events["PreInvocation"]:
            found.append(str(group_name))
    return found


def _system_memfs_est_tokens(cwd: Optional[str] = None) -> Optional[int]:
    bdir = os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(_SCRIPT_DIR)), "omo-bundle", "scripts"))
    if not os.path.isfile(os.path.join(bdir, "omo_memory_core.py")):
        bdir = os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "omo-bundle", "scripts")
    if not os.path.isfile(os.path.join(bdir, "omo_memory_core.py")):
        return None
    if bdir not in sys.path:
        sys.path.append(bdir)
    try:
        import omo_memory_core  # noqa: PLC0415

        ident = omo_memory_core.resolve_identity(cwd=cwd or os.getcwd())
        sys_dir = os.path.join(str(ident.get("repo") or ""), "system")
    except (ImportError, OSError, ValueError, TypeError):
        return None
    if not os.path.isdir(sys_dir):
        return 0
    total = 0
    for root, _, files in os.walk(sys_dir):
        for fn in files:
            if fn.endswith(".md"):
                try:
                    total += os.path.getsize(os.path.join(root, fn))
                except OSError:
                    pass
    return total // 4


def audit_context_health(home: Optional[str] = None, cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Audit active context %, stale MCP caches, external PreInvocation hooks, and memfs system/ budget."""
    pct = read_live_context_pct(home=home)
    stale = scan_stale_mcp_caches(home=home)
    ext_hooks = scan_external_pre_invoke_hooks(home=home)
    sys_tok = _system_memfs_est_tokens(cwd=cwd)
    recs: List[str] = []
    if pct is not None and pct >= CRITICAL_PCT:
        recs.append(f"Context at {pct}% of auto-compaction ceiling (>= {CRITICAL_PCT}%): run `/compact <next focus>` now to avoid lossy mid-turn compaction.")
    elif pct is not None and pct >= WARN_PCT:
        recs.append(f"Context at {pct}% (>= {WARN_PCT}%): finish current milestone and run `/compact <next focus>` before Context Rot sets in.")
    if stale:
        recs.append(f"Found {len(stale)} stale legacy MCP schema cache dir(s); run `agy-omo context prune-stale-mcp`.")
    if ext_hooks:
        recs.append(f"External PreInvocation hook(s) active ({', '.join(ext_hooks)}): scope recalls per-project or session-start to avoid per-turn context bloat.")
    if isinstance(sys_tok, int) and sys_tok > SYSTEM_MEMFS_TOKEN_CAP:
        recs.append(f"memfs system/ estimated at ~{sys_tok} tok (> {SYSTEM_MEMFS_TOKEN_CAP} cap); run `/dream` to move non-core notes to `notes/` or `reference/`.")
    return {
        "ok": True,
        "context_pct": pct,
        "band": classify_context_band(pct),
        "thresholds": {"warn_pct": WARN_PCT, "critical_pct": CRITICAL_PCT},
        "stale_mcp_caches": stale,
        "stale_mcp_cache_count": len(stale),
        "external_pre_invoke_hooks": ext_hooks,
        "system_memfs_est_tokens": sys_tok,
        "recommendations": recs,
    }


def maybe_format_context_advisory(
    conv_id: str, state: Dict[str, object], home: Optional[str] = None, compacted: bool = False,  # noqa: OBJECT_OK
) -> Optional[str]:
    """Emit at most one concise advisory per threshold tier per compaction epoch, suppressing stale pre-compaction snapshots."""
    if compacted:
        prev_ep = state.get("compactionEpoch")
        state["compactionEpoch"] = (int(prev_ep) if isinstance(prev_ep, int) and not isinstance(prev_ep, bool) else 0) + 1
        state["lastCompactionTs"], state["lastContextAdvTier"] = time.time(), ""
        return None
    pct, snap_mtime = read_live_context_snapshot(conv_id=conv_id, home=home)
    last_cmp = state.get("lastCompactionTs")
    try:
        v = float(last_cmp) if (isinstance(last_cmp, (int, float)) and not isinstance(last_cmp, bool)) else None
    except (OverflowError, ValueError):
        v = None
    if v is not None and math.isfinite(v) and v > 0.0 and (snap_mtime is None or snap_mtime <= v):
        return None
    if pct is None or pct < WARN_PCT:
        return None
    tier, prev = ("critical" if pct >= CRITICAL_PCT else "warn"), str(state.get("lastContextAdvTier") or "")
    if prev == tier or (prev == "critical" and tier == "warn"):
        return None
    state["lastContextAdvTier"] = tier
    if tier == "critical":
        return f"[omo-native context-budget] Context at {pct}% of auto-compaction ceiling: save a lossless checkpoint (`agy-omo compact checkpoint --focus \"<next step>\"`) and either invoke fresh continuation (`agy-omo compact rotate --focus \"<next step>\"`) or prompt user to run `/compact <next focus>` before hitting 100% mid-turn compaction."
    return f"[omo-native context-budget] Context at {pct}%: approaching optimal ceiling (70%); offload broad searches/logs to subagents and prepare `agy-omo compact checkpoint --focus \"<next step>\"` (or `agy-omo compact idle --yes` for idle disk bloat)."


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for `agy-omo context [status|audit|policy|prune-stale-mcp]`."""
    parser = argparse.ArgumentParser(prog="agy-omo context", description="Context efficiency audit, policy, and stale MCP cache pruner.")
    parser.add_argument("command", nargs="?", choices=("status", "audit", "policy", "prune-stale-mcp"), default="audit")
    parser.add_argument("--cwd", default=None)
    parser.add_argument("--home", default=None)
    args = parser.parse_args(argv)
    if args.command == "policy":
        print(json.dumps({"ok": True, "policy": POLICY_SUMMARY}, indent=2, ensure_ascii=False)); return 0
    if args.command == "prune-stale-mcp":
        print(json.dumps(prune_stale_mcp_caches(home=args.home), indent=2, ensure_ascii=False)); return 0
    print(json.dumps(audit_context_health(home=args.home, cwd=args.cwd), indent=2, ensure_ascii=False)); return 0


if __name__ == "__main__":
    sys.exit(main())
