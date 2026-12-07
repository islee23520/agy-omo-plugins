#!/usr/bin/env python3
"""PostToolUse hook: records edited files (for comment-checker) and `gh` CLI calls
into a per-conversation state file without overwriting tool output.
"""
import hashlib
import json
import os
import re
import sys
import tempfile

EDIT_TOOLS = {"write_file", "edit_file", "replace_file_content", "multi_replace_file_content"}
GH_CMD_RE = re.compile(r"(?:^|[;&|(\n])\s*gh\s+(?:pr|issue|run|workflow|api|repo|release|search)\b")


def state_path(conv_id):
    base = os.path.join(tempfile.gettempdir(), "omo-bundle-state")
    os.makedirs(base, mode=0o700, exist_ok=True)
    key = hashlib.sha256((conv_id or "default").encode("utf-8")).hexdigest()[:24]
    return os.path.join(base, f"{key}.json")


def load_state(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def save_state(path, data):
    tmp = path + ".tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(tmp, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def main():
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, AttributeError):
                pass
    try:
        payload = json.load(sys.stdin)
    except Exception:
        print("{}")
        return
    if payload.get("error"):
        print("{}")
        return
    tool = payload.get("toolCall") or {}
    name = str(tool.get("name") or "")
    args = tool.get("args") or {}
    conv_id = str(payload.get("conversationId") or "default")
    sp = state_path(conv_id)
    changed = False
    state = load_state(sp)

    if name in EDIT_TOOLS:
        target = args.get("Path") or args.get("TargetFile") or args.get("path") or ""
        if isinstance(target, str) and target.strip():
            edited = state.setdefault("editedFiles", [])
            if target not in edited:
                edited.append(target)
                # Cap queue size so state stays tiny
                if len(edited) > 20:
                    del edited[:-20]
                changed = True
    elif name == "run_command":
        cmd = str(args.get("CommandLine") or args.get("command") or "")
        if GH_CMD_RE.search(cmd) and not state.get("ghReminded"):
            state["ghPending"] = True
            changed = True

    if changed:
        try:
            save_state(sp, state)
        except Exception:
            pass
    print("{}")


if __name__ == "__main__":
    main()
