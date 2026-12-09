#!/usr/bin/env python3
"""Native OmO-relay & Bunshin implementation backed by `hc` (`doriface-host`) mesh."""
from __future__ import annotations

import base64
import concurrent.futures
import json
import os
import platform
import re
import subprocess
import sys
import time
from typing import Final

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hc_fleet_transport as transport  # noqa: E402
import surface_guards  # noqa: E402
from harness_probe import _extended_env, find_binary  # noqa: E402
from relay_threads import (  # noqa: E402, F401
    error_payload as _error_payload,
    thread_close,
    thread_create,
    thread_list,
    thread_read,
    thread_send,
)

MAX_FANOUT_WORKERS: Final[int] = 8
MAX_FILE_BYTES: Final[int] = 65536

_REMOTE_FILE_HELPER: Final[str] = (
    "import base64,json,os,re,sys;"
    "req=json.loads(base64.b64decode(sys.stdin.read().strip()).decode('utf-8'));"
    "op=req['op'];p=os.path.expanduser(req['path']);"
    "\ndef _err(c,m,n=''): print(json.dumps({'ok':False,'error':{'code':c,'message':m,'next_action':n}})); sys.exit(0)"
    "\ntry:"
    "\n if op=='read':"
    "\n  if not os.path.isfile(p): _err('not_found',f'File not found: {p}','Check the path on this machine.')"
    "\n  with open(p,'r',encoding='utf-8',errors='replace') as f: lines=f.readlines()"
    "\n  sl=req.get('start_line'); el=req.get('end_line'); tot=len(lines); s=(max(1,int(sl))-1) if sl else 0; e=min(tot,int(el)) if el else tot"
    "\n  txt=''.join(lines[s:e]); mb=int(req.get('max_bytes') or 65536); enc=txt.encode('utf-8'); tr=len(enc)>mb"
    "\n  if tr: txt=enc[:mb].decode('utf-8',errors='ignore')"
    "\n  print(json.dumps({'ok':True,'path':p,'totalLines':tot,'startLine':s+1,'endLine':e,'truncated':tr,'content':txt}))"
    "\n elif op=='write':"
    "\n  if req.get('create_parent_dirs',True) and os.path.dirname(p): os.makedirs(os.path.dirname(p),exist_ok=True)"
    "\n  d=req.get('content','').encode('utf-8'); open(p,'wb').write(d); print(json.dumps({'ok':True,'path':p,'bytesWritten':len(d)}))"
    "\n elif op=='edit':"
    "\n  if not os.path.isfile(p): _err('not_found',f'File not found: {p}','Check the path before editing.')"
    "\n  orig=open(p,'r',encoding='utf-8').read(); ex=req['exact']; cnt=orig.count(ex)"
    "\n  if cnt==0: _err('not_found','Exact target text not found in file.','Read the file first.')"
    "\n  open(p,'w',encoding='utf-8').write(orig.replace(ex,req['replacement'],1)); print(json.dumps({'ok':True,'path':p,'replacements':1,'occurrencesBefore':cnt}))"
    "\n elif op=='grep':"
    "\n  if not os.path.isdir(p): _err('not_found',f'Directory not found: {p}','Pass an existing directory.')"
    "\n  rx=re.compile(req['pattern']); mm=int(req.get('max_matches') or 100); out=[]; tr=False"
    "\n  for r,ds,fs in os.walk(p):"
    "\n   ds[:]=[d for d in ds if d not in ('.git','node_modules','__pycache__','.venv')]"
    "\n   for fn in sorted(fs):"
    "\n    fp=os.path.join(r,fn)"
    "\n    try:"
    "\n     with open(fp,'r',encoding='utf-8',errors='ignore') as f:"
    "\n      for ln,line in enumerate(f,1):"
    "\n       if rx.search(line):"
    "\n        out.append({'path':fp,'line':ln,'text':line.rstrip('\\r\\n')[:300]})"
    "\n        if len(out)>=mm: tr=True; break"
    "\n    except OSError: continue"
    "\n    if tr: break"
    "\n   if tr: break"
    "\n  print(json.dumps({'ok':True,'directory':p,'pattern':req['pattern'],'matches':out,'truncated':tr}))"
    "\nexcept Exception as exc: _err('internal_error',str(exc),'Inspect permissions and inputs.')"
)


def _is_local_machine(machine: str | None) -> bool:
    val = str(machine or "local").strip().lower()
    if val in ("", "local", "localhost", "here"):
        return True
    host_short = platform.node().split(".", 1)[0].lower()
    return val == host_short or val == platform.node().lower()


def _resolve_os_kind(machine: str) -> str:
    try:
        return transport.detect_os(machine)
    except transport.FleetDeployError:
        return "unix"


def list_machines() -> dict[str, object]:  # noqa: OBJECT_OK
    """List the local machine plus all `hc` mesh peers with state."""
    peers: list[dict[str, object]] = [{  # noqa: OBJECT_OK
        "name": "local", "host": platform.node(), "os": platform.system().lower(), "state": "connected", "online": True, "this_device": True,
    }]
    if not find_binary("hc"):
        return {"ok": True, "hcAvailable": False, "machines": peers}
    try:
        raw_peers = transport.list_machines()
    except (transport.FleetDeployError, OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "hcAvailable": True, "machines": peers, "error": _error_payload("host_unavailable", str(exc), "Verify doriface-host / hc daemon is running.")}

    for row in raw_peers:
        name = str(row.get("name") or row.get("host") or "")
        if not name:
            continue
        state = str(row.get("state") or "unknown")
        peers.append({
            "id": row.get("id"), "name": name, "host": row.get("host") or name, "state": state,
            "online": state == "connected", "this_device": False, "version": row.get("version"), "why": row.get("why"),
        })
    return {"ok": True, "hcAvailable": True, "machines": peers}


def run_shell(machine: str, command: str, cwd: str | None = None, timeout_seconds: int = 30) -> dict[str, object]:  # noqa: OBJECT_OK
    """Execute a shell command on `local` or an `hc` peer with structured OmO-relay outcome."""
    if not str(command or "").strip():
        return {"kind": "rejected", "machine": machine, "error": _error_payload("invalid_arguments", "Command must be non-empty.")}
    verdict = surface_guards.check_shell_command_policy(str(command))
    if verdict and verdict.get("decision") == "deny":
        return {"kind": "rejected", "machine": machine, "error": _error_payload("policy_denied", str(verdict.get("reason") or "Blocked by safety guard."), "Remove destructive or ToS-prohibited command.")}
    t0 = time.monotonic()
    timeout_sec = max(1, min(600, int(timeout_seconds)))
    if _is_local_machine(machine):
        work_dir = os.path.abspath(os.path.expanduser(cwd)) if cwd else os.getcwd()
        if not os.path.isdir(work_dir):
            return {"kind": "rejected", "machine": machine, "error": _error_payload("not_found", f"Working directory missing: {work_dir}")}
        try:
            proc = subprocess.run(command, shell=True, cwd=work_dir, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_sec, env=_extended_env())
            return {"kind": "fulfilled", "machine": "local", "value": {"exitCode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr, "timedOut": False, "durationMs": int((time.monotonic() - t0) * 1000)}}
        except subprocess.TimeoutExpired:
            return {"kind": "rejected", "machine": "local", "error": _error_payload("timeout", f"Timed out after {timeout_sec}s", "Increase timeoutSeconds or run via relay_thread_create.")}

    hc_bin = find_binary("hc")
    if not hc_bin:
        return {"kind": "rejected", "machine": machine, "error": _error_payload("unsupported", "hc binary not found locally.")}
    hc_args = ["exec", "--on", machine, "--timeout", str(timeout_sec)]
    if cwd:
        hc_args.extend(["--cwd", cwd])
    hc_args.extend(["cmd", "/c", command] if _resolve_os_kind(machine) == "windows" else ["sh", "-lc", command])
    try:
        proc = subprocess.run([hc_bin, *hc_args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout_sec + 10, env=_extended_env())
        return {"kind": "fulfilled", "machine": machine, "value": {"exitCode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr, "timedOut": False, "durationMs": int((time.monotonic() - t0) * 1000)}}
    except subprocess.TimeoutExpired:
        return {"kind": "rejected", "machine": machine, "error": _error_payload("timeout", f"Remote command timed out after {timeout_sec}s", "Retry this target alone or raise timeoutSeconds.")}
    except OSError as exc:
        return {"kind": "rejected", "machine": machine, "error": _error_payload("host_unavailable", str(exc))}


def fanout_shell(command: str, machines: list[str] | str | None = None, cwd: str | None = None, timeout_seconds: int = 30) -> dict[str, object]:  # noqa: OBJECT_OK
    """Run one shell command across chosen or all `hc` machines with per-target outcome isolation."""
    all_rows = list_machines().get("machines")
    rows = all_rows if isinstance(all_rows, list) else []
    by_name = {str(r["name"]): r for r in rows if isinstance(r, dict) and r.get("name")}
    if machines is None or machines == "all":
        targets = list(by_name.keys())
    elif isinstance(machines, str):
        targets = [machines]
    else:
        targets = [str(m) for m in machines if str(m).strip()]

    results: list[dict[str, object]] = []  # noqa: OBJECT_OK
    runnable: list[str] = []
    for t in targets:
        row = by_name.get(t)
        if row is not None and not row.get("online"):
            results.append({"kind": "skipped", "machine": t, "reason": str(row.get("why") or row.get("state") or "offline")})
        else:
            runnable.append(t)
    if runnable:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(MAX_FANOUT_WORKERS, len(runnable))) as pool:
            futs = [pool.submit(run_shell, m, command, cwd, timeout_seconds) for m in runnable]
            results.extend(fut.result() for fut in concurrent.futures.as_completed(futs))
    by_kind = {"fulfilled": 0, "rejected": 0, "skipped": 0}
    for item in results:
        k = str(item.get("kind") or "")
        if k in by_kind:
            by_kind[k] += 1
    results.sort(key=lambda r: str(r.get("machine") or ""))
    return {"ok": True, "summary": by_kind, "results": results}


def _local_grep(p: str, pattern: str, max_matches: int) -> dict[str, object]:  # noqa: OBJECT_OK
    if not os.path.isdir(p):
        return {"ok": False, "error": _error_payload("not_found", f"Directory not found: {p}", "Pass an existing directory.")}
    rx = re.compile(pattern)
    out: list[dict[str, object]] = []  # noqa: OBJECT_OK
    for root_dir, dirs, files in os.walk(p):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", "__pycache__", ".venv")]
        for fn in sorted(files):
            fp = os.path.join(root_dir, fn)
            try:
                with open(fp, encoding="utf-8", errors="ignore") as f:
                    for ln, line in enumerate(f, 1):
                        if rx.search(line):
                            out.append({"path": fp, "line": ln, "text": line.rstrip("\r\n")[:300]})
                            if len(out) >= max_matches:
                                return {"ok": True, "directory": p, "pattern": pattern, "matches": out, "truncated": True}
            except OSError:
                continue
    return {"ok": True, "directory": p, "pattern": pattern, "matches": out, "truncated": False}


def _run_local_file_op(req: dict[str, object]) -> dict[str, object]:  # noqa: OBJECT_OK
    op, p = str(req["op"]), os.path.abspath(os.path.expanduser(str(req["path"])))
    if op == "read":
        if not os.path.isfile(p):
            return {"ok": False, "error": _error_payload("not_found", f"File not found: {p}", "Verify the path.")}
        with open(p, encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        total, sl, el = len(lines), req.get("start_line"), req.get("end_line")
        s, e = (max(1, int(str(sl))) - 1) if sl else 0, min(total, int(str(el))) if el else total
        mb = int(str(req.get("max_bytes") or MAX_FILE_BYTES))
        encoded = "".join(lines[s:e]).encode("utf-8")
        trunc = len(encoded) > mb
        return {"ok": True, "path": p, "totalLines": total, "startLine": s + 1, "endLine": e, "truncated": trunc, "content": (encoded[:mb] if trunc else encoded).decode("utf-8", errors="ignore")}
    if op == "write":
        if req.get("create_parent_dirs", True) and os.path.dirname(p):
            os.makedirs(os.path.dirname(p), exist_ok=True)
        data = str(req.get("content") or "").encode("utf-8")
        with open(p, "wb") as f:
            f.write(data)
        return {"ok": True, "path": p, "bytesWritten": len(data)}
    if op == "edit":
        if not os.path.isfile(p):
            return {"ok": False, "error": _error_payload("not_found", f"File not found: {p}", "Verify the path.")}
        with open(p, encoding="utf-8") as f:
            orig = f.read()
        exact = str(req["exact"])
        cnt = orig.count(exact)
        if cnt == 0:
            return {"ok": False, "error": _error_payload("not_found", "Exact target text not found in file.", "Read the file first.")}
        with open(p, "w", encoding="utf-8") as f:
            f.write(orig.replace(exact, str(req["replacement"]), 1))
        return {"ok": True, "path": p, "replacements": 1, "occurrencesBefore": cnt}
    if op == "grep":
        return _local_grep(p, str(req["pattern"]), int(str(req.get("max_matches") or 100)))
    return {"ok": False, "error": _error_payload("invalid_arguments", f"Unknown op: {op}")}


def _exec_file_op(machine: str, req: dict[str, object]) -> dict[str, object]:  # noqa: OBJECT_OK
    if _is_local_machine(machine):
        res = _run_local_file_op(req)
        res["machine"] = "local"
        return res
    hc_bin = find_binary("hc")
    if not hc_bin:
        return {"ok": False, "machine": machine, "error": _error_payload("unsupported", "hc binary not found.")}
    py_bin = "python" if _resolve_os_kind(machine) == "windows" else "python3"
    b64_req = base64.b64encode(json.dumps(req, ensure_ascii=False).encode("utf-8")).decode("ascii")
    try:
        proc = subprocess.run([hc_bin, "exec", "--on", machine, "--stdin", "--timeout", "30", py_bin, "-c", _REMOTE_FILE_HELPER], input=b64_req + "\n", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=35, env=_extended_env())
    except (OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "machine": machine, "error": _error_payload("host_unavailable", str(exc))}
    out = (proc.stdout or "").strip()
    try:
        parsed = json.loads(out)
        if isinstance(parsed, dict):
            parsed["machine"] = machine
            return parsed
    except json.JSONDecodeError as exc:
        sys.stderr.write(f"relay_core remote file json error ({machine}): {exc}\n")
    return {"ok": False, "machine": machine, "error": _error_payload("internal_error", (proc.stderr or out or f"rc={proc.returncode}").strip())}


def read_file(machine: str, path: str, start_line: int | None = None, end_line: int | None = None, max_bytes: int = MAX_FILE_BYTES) -> dict[str, object]:  # noqa: OBJECT_OK
    return _exec_file_op(machine, {"op": "read", "path": path, "start_line": start_line, "end_line": end_line, "max_bytes": max_bytes})


def write_file(machine: str, path: str, content: str, create_parent_dirs: bool = True) -> dict[str, object]:  # noqa: OBJECT_OK
    return _exec_file_op(machine, {"op": "write", "path": path, "content": content, "create_parent_dirs": create_parent_dirs})


def edit_file(machine: str, path: str, exact: str, replacement: str) -> dict[str, object]:  # noqa: OBJECT_OK
    return _exec_file_op(machine, {"op": "edit", "path": path, "exact": exact, "replacement": replacement})


def grep_files(machine: str, directory: str, pattern: str, max_matches: int = 100) -> dict[str, object]:  # noqa: OBJECT_OK
    return _exec_file_op(machine, {"op": "grep", "path": directory, "pattern": pattern, "max_matches": max_matches})
