#!/usr/bin/env python3
"""Atomic multi-root nested `AGENTS.md` discovery, queue, and delivery-time ack."""
from __future__ import annotations

import hashlib, json, os, stat, sys  # noqa: E401
from typing import Dict, Final, List, Optional, Sequence, Set, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402

NESTED_QUEUE_DIR: Final[str] = "nested_q"
INJECTED_STATE_NAME: Final[str] = "injected_nested_agents"
DEFAULT_MAX_CHARS: Final[int] = 4096
FILE_ACCESS_TOOLS: Final[frozenset[str]] = frozenset({"read_file", "view_file", "edit_file", "write_file", "write_to_file", "replace_file_content", "multi_replace_file_content"})


def _canonical_dir(raw: str) -> Optional[str]:
    text = (raw or "").strip()
    if not text: return None
    real = os.path.realpath(os.path.expanduser(text))
    return real if os.path.isdir(real) else None


def _is_strictly_inside(child: str, root: str) -> bool:
    c_norm, r_norm = os.path.normcase(child), os.path.normcase(root)
    if c_norm == r_norm: return False
    try: return os.path.commonpath([c_norm, r_norm]) == r_norm
    except ValueError: return False


def _canonical_roots(workspace_roots: Sequence[str]) -> List[str]:
    out: List[str] = []
    seen: Set[str] = set()
    for raw in workspace_roots:
        cdir = _canonical_dir(raw)
        if cdir and os.path.normcase(cdir) not in seen:
            seen.add(os.path.normcase(cdir)); out.append(cdir)
    return out


def extract_workspace_roots(workspace_paths: Sequence[str], cwd: str = "") -> List[str]:
    """Build canonical workspace roots preferring explicit `workspacePaths` with `cwd` fallback."""
    roots = _canonical_roots(workspace_paths)
    c_cwd = _canonical_dir(cwd)
    if c_cwd:
        cwd_norm = os.path.normcase(c_cwd)
        if not roots or not any(cwd_norm == os.path.normcase(r) or _is_strictly_inside(c_cwd, r) for r in roots):
            roots.append(c_cwd)
    return roots


def _normalize_rel_path(agents_real: str, root: str) -> Optional[str]:
    try: rel = os.path.relpath(agents_real, root).replace(os.sep, "/").replace("\\", "/")
    except ValueError: return None
    return rel if (rel and rel not in (".", "..") and not rel.startswith("../") and "/" in rel) else None


def canonical_key(canonical_root: str, rel_path: str) -> str:
    """Return multi-root collision-free 16-hex SHA-256 key matching Rust `post_tool.rs`."""
    norm_rel = rel_path.replace(os.sep, "/").replace("\\", "/")
    return hashlib.sha256((canonical_root + "\0" + norm_rel).encode("utf-8")).hexdigest()[:16]


def _validate_nested_agents_file(
    candidate_path: str, allowed_roots: Sequence[str]
) -> Optional[Tuple[str, str, str, str]]:
    text = (candidate_path or "").strip()
    if not text:
        return None
    real = os.path.realpath(text)
    try:
        if not stat.S_ISREG(os.stat(real).st_mode):
            return None
    except OSError:
        return None
    parent_norm = os.path.normcase(os.path.dirname(real))
    for root in allowed_roots:
        if not _is_strictly_inside(real, root) or parent_norm == os.path.normcase(root):
            continue
        rel = _normalize_rel_path(real, root)
        if rel is not None:
            return canonical_key(root, rel), root, rel, real
    return None


def _load_injected_keys(conv_id: str) -> Set[str]:
    data = hook_state.read_turn_state(conv_id, INJECTED_STATE_NAME)
    if not isinstance(data, dict):
        return set()
    out: Set[str] = {str(k) for k, v in data.items() if isinstance(v, bool) and v}
    raw_list = data.get("keys")
    if isinstance(raw_list, list):
        out.update(item.strip() for item in raw_list if isinstance(item, str) and item.strip())
    return out


def _save_injected_keys(conv_id: str, keys: Set[str]) -> None:
    payload: Dict[str, hook_state.JsonScalar] = {k: True for k in sorted(keys)}
    hook_state.write_turn_state(conv_id, INJECTED_STATE_NAME, payload)


def discover_nested_agents(file_path: str, workspace_roots: Sequence[str]) -> List[Dict[str, str]]:
    """Find ancestor `AGENTS.md` files strictly below the owning workspace root (shallowest-first)."""
    roots, raw = _canonical_roots(workspace_roots), (file_path or "").strip()
    if not roots or not raw:
        return []
    target = os.path.realpath(os.path.expanduser(raw))
    owner_root = next((r for r in roots if _is_strictly_inside(target, r)), None)
    if owner_root is None:
        return []
    found: List[Dict[str, str]] = []
    seen_keys: Set[str] = set()
    cur = os.path.dirname(target)
    while _is_strictly_inside(cur, owner_root):
        cand = os.path.join(cur, "AGENTS.md")
        hit = _validate_nested_agents_file(cand, [owner_root]) if os.path.exists(cand) else None
        if hit is not None and hit[0] not in seen_keys:
            seen_keys.add(hit[0])
            found.append({"key": hit[0], "root": hit[1], "rel_path": hit[2], "path": hit[3]})
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    found.reverse()
    return found


def enqueue_nested_agents(conv_id: str, file_path: str, workspace_roots: Sequence[str]) -> List[str]:
    """Atomically queue undelivered nested `AGENTS.md` descriptors under `nested_q/<key>.json`."""
    items = discover_nested_agents(file_path, workspace_roots) if conv_id else []
    if not items:
        return []
    delivered = _load_injected_keys(conv_id)
    q_dir = os.path.join(hook_state.conv_dir(conv_id), NESTED_QUEUE_DIR)
    queued: List[str] = []
    for item in items:
        key = item["key"]
        if key not in delivered:
            hook_state.atomic_write_json(os.path.join(q_dir, f"{key}.json"), item)
            queued.append(key)
    return queued


def _cap_content(text: str, max_chars: int) -> str:
    if max_chars <= 0: return ""
    if len(text) <= max_chars: return text
    suffix = "\n...[truncated]"
    if max_chars <= len(suffix): return text[:max_chars]
    budget = max_chars - len(suffix)
    window, half = text[:budget], budget // 2
    hdr_cuts = [pos for marker in ("\n## ", "\n### ") for pos in (text.rfind(marker, half, min(len(text), budget + len(marker))),) if pos >= half]
    if hdr_cuts:
        cut = max(hdr_cuts)
    elif text[budget : budget + 1] == "\n":
        cut = budget
    else:
        nl = window.rfind("\n")
        if nl >= half:
            cut = nl
        elif text[budget : budget + 1] in (" ", "\t"):
            cut = budget
        else:
            sp = max(window.rfind(" "), window.rfind("\t"))
            cut = sp if sp >= half else budget
    clipped = text[:cut].rstrip() or window.rstrip()
    return clipped + suffix


def _read_queue_entry(path: str) -> Optional[Dict[str, str]]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh: data = json.load(fh)
    except (OSError, ValueError): return None
    return {k: str(v) for k, v in data.items() if isinstance(k, str) and isinstance(v, str)} if isinstance(data, dict) else None


def peek_pending(
    conv_id: str, workspace_roots: Sequence[str], max_chars: int = DEFAULT_MAX_CHARS
) -> List[Dict[str, str]]:
    """Read & re-validate queued nested `AGENTS.md` files without deleting or acknowledging them."""
    allowed = _canonical_roots(workspace_roots)
    q_dir = os.path.join(hook_state.conv_dir(conv_id), NESTED_QUEUE_DIR) if conv_id else ""
    if not allowed or not q_dir or not os.path.isdir(q_dir):
        return []
    delivered, allowed_map = _load_injected_keys(conv_id), {os.path.normcase(r): r for r in allowed}
    out: List[Dict[str, str]] = []
    seen_keys: Set[str] = set()
    try:
        names = sorted(os.listdir(q_dir))
    except OSError:
        return []
    for name in names:
        data = _read_queue_entry(os.path.join(q_dir, name)) if name.endswith(".json") else None
        if not data:
            continue
        pref = allowed_map.get(os.path.normcase(data.get("root", ""))) if data.get("root") else None
        roots_order = [pref] + [r for r in allowed if r != pref] if pref else allowed
        hit = _validate_nested_agents_file(data.get("path", ""), roots_order)
        if hit is None or hit[0] in delivered or hit[0] in seen_keys:
            continue
        try:
            with open(hit[3], "r", encoding="utf-8", errors="replace") as fh:
                body = _cap_content(fh.read().strip(), max_chars)
        except OSError:
            continue
        if body:
            seen_keys.add(hit[0])
            out.append({"key": hit[0], "root": hit[1], "rel_path": hit[2], "path": hit[3], "content": body})
    out.sort(key=lambda it: (it["root"], it["rel_path"].count("/"), it["rel_path"]))
    return out


def ack_delivered(conv_id: str, keys: Sequence[str]) -> None:
    """Mark nested `AGENTS.md` keys delivered and unlink their `nested_q/<key>.json` files."""
    clean = [k.strip() for k in keys if isinstance(k, str) and k.strip()]
    if not conv_id or not clean:
        return
    delivered = _load_injected_keys(conv_id)
    delivered.update(clean)
    _save_injected_keys(conv_id, delivered)
    q_dir = os.path.join(hook_state.conv_dir(conv_id), NESTED_QUEUE_DIR)
    for key in clean:
        try:
            os.unlink(os.path.join(q_dir, f"{key}.json"))
        except OSError:
            continue


def format_inject_block(items: Sequence[Dict[str, str]]) -> str:
    """Render concise `[omo-native nested-agents-md]` context block for `PreInvocation`."""
    if not items:
        return ""
    multi_root = len({it.get("root", "") for it in items if it.get("root")}) > 1
    sections: List[str] = [
        "[omo-native nested-agents-md] Scoped directory instructions (injected once per conversation):"
    ]
    for it in items:
        rel = it.get("rel_path") or it.get("path") or "AGENTS.md"
        root_name = os.path.basename(it["root"].rstrip("/\\")) if multi_root and it.get("root") else ""
        label = f"{root_name}:{rel}" if root_name else rel
        body = (it.get("content") or "").strip()
        if body:
            sections.append(f"### {label}\n{body}")
    return "\n\n".join(sections) if len(sections) > 1 else ""


def prepare_for_pre_invoke(
    conv_id: str, workspace_roots: Sequence[str], max_chars: int = DEFAULT_MAX_CHARS
) -> Tuple[str, List[str]]:
    """Peek queued nested `AGENTS.md` files and return `(inject_block, pending_keys)` without acking."""
    items = peek_pending(conv_id, workspace_roots, max_chars=max_chars)
    block = format_inject_block(items)
    return (block, [it["key"] for it in items]) if block else ("", [])


def consume_for_pre_invoke(
    conv_id: str, workspace_roots: Sequence[str], max_chars: int = DEFAULT_MAX_CHARS
) -> str:
    """Peek queued nested `AGENTS.md` files, format injection block, and ack only on delivery."""
    block, keys = prepare_for_pre_invoke(conv_id, workspace_roots, max_chars=max_chars)
    if block and keys:
        ack_delivered(conv_id, keys)
    return block
