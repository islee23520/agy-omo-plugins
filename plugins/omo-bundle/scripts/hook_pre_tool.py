#!/usr/bin/env python3
"""PreToolUse hook: kill-guard ported from OmO/Senpi.

Blocks shell commands that attempt to terminate PID 1, broadcast-kill all processes (-1/0),
kill the shell's own/parent PID ($$/$PPID), or mass-kill critical host/agent daemons.
"""
import json
import os
import re
import subprocess
import sys

PROTECTED_PROCS = (
    "agy",
    "antigravity",
    "herdr",
    "herdr-core",
    "sshd",
    "launchd",
    "systemd",
    "windowserver",
    "doriface-host",
)

DANGEROUS_KILL = re.compile(
    r"(?:^|[;&|(\n])\s*(?:sudo\s+)?(?:command\s+)?(?:/bin/)?kill\b([^;&|\n]*)",
    re.IGNORECASE,
)
DANGEROUS_PKILL = re.compile(
    r"(?:^|[;&|(\n])\s*(?:sudo\s+)?(?:command\s+)?(?:pkill|killall)\b([^;&|\n]*)",
    re.IGNORECASE,
)


def ancestor_pids():
    pids = {os.getpid(), os.getppid()}
    if os.name == "nt":
        return pids
    try:
        out = subprocess.check_output(["ps", "-eo", "pid=,ppid="], text=True, timeout=2)
        parent = {}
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
    except Exception:
        pass
    return pids


def check_command(cmd):
    if not cmd:
        return None
    anc = ancestor_pids()
    for m in DANGEROUS_KILL.finditer(cmd):
        args = m.group(1)
        tokens = args.split()
        # Skip `kill -l` (list signals)
        if any(t in ("-l", "-L") for t in tokens):
            continue
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("-s", "-n", "--signal"):
                i += 2
                continue
            if tok == "--":
                i += 1
                continue
            if tok.startswith("-") and tok not in ("-1", "-0"):
                # Flag like -9, -TERM, or negative PGID like -1234
                if tok[1:].isdigit() and i > 0 and tokens[i - 1] == "--":
                    pass
                else:
                    i += 1
                    continue
            if tok in ("1", "0", "-1", "-0", "$$", "$PPID", "${PPID}"):
                return f"kill targets protected PID/group ({tok})"
            if re.fullmatch(r"-?\d+", tok):
                pid = abs(int(tok))
                if pid <= 1 or pid in anc:
                    return f"kill targets PID {tok} (init or active agent ancestor process)"
            i += 1

    for m in DANGEROUS_PKILL.finditer(cmd):
        args = m.group(1).lower()
        for proc in PROTECTED_PROCS:
            if re.search(rf"(?:^|[\s'\"/-]){re.escape(proc)}(?:$|[\s'\"])", args):
                return f"pkill/killall targets protected process '{proc}'"
    return None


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
        print(json.dumps({"decision": "allow"}))
        return
    tool = payload.get("toolCall") or {}
    args = tool.get("args") or {}
    cmd = args.get("CommandLine") or args.get("command") or ""
    reason = check_command(str(cmd))
    if reason:
        print(json.dumps({"decision": "deny", "reason": f"[omo-bundle kill-guard] Blocked: {reason}"}))
    else:
        print(json.dumps({"decision": "allow"}))


if __name__ == "__main__":
    main()
