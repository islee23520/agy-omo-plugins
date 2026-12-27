#!/usr/bin/env python3
"""Graceful streaming runner and official-API orphan cleanup for `agy` print-mode calls."""
from __future__ import annotations

import hashlib, json, math, os, signal, subprocess, threading, time  # noqa: E401
from typing import Dict, Final, List, Mapping, Optional, Sequence, Tuple

import hook_state
import mcp_jsonrpc_server as rpc
import omo_config

ABORTED_TTL_SEC: Final[float] = 7.0 * 86400.0
ABORTED_MAX_ENTRIES: Final[int] = 256
GRACEFUL_TERM_WAIT_SEC: Final[float] = 3.0
HTTP_CLEANUP_TIMEOUT_SEC: Final[float] = 3.0
_ABORTED_LOCK = threading.Lock()
_ORIG_SUBPROCESS_RUN = subprocess.run


class AgyPrintAbort(subprocess.TimeoutExpired):
    """Raised when a print-mode `agy` run times out or is cancelled mid-turn."""

    def __init__(
        self, cmd: Sequence[str], timeout: float, *, cancelled: bool = False,
        conversation_id: Optional[str] = None, cleaned_up: bool = False, output: str = "", stderr: str = "",
    ) -> None:
        super().__init__(list(cmd), timeout, output=output, stderr=stderr)
        self.cancelled, self.conversation_id, self.cleaned_up = cancelled, conversation_id, cleaned_up
        self.message = "Cancelled while running agy print-mode task" if cancelled else f"Timed out after {int(timeout)}s"


def aborted_registry_path() -> str:
    """Return path to the persisted aborted print-mode conversation registry."""
    override = os.environ.get("OMO_ABORTED_AGY_CONVS_PATH", "").strip()
    return os.path.expanduser(override) if override else os.path.join(omo_config.omo_home(), "cache", "aborted-agy-convs.json")


def _finite_ts(val: object) -> Optional[float]:  # noqa: OBJECT_OK
    if isinstance(val, bool) or not isinstance(val, (int, float)): return None
    try: out = float(val)
    except (TypeError, ValueError, OverflowError): return None
    return out if math.isfinite(out) else None


def _load_aborted_map(path: str, now: float) -> Dict[str, Dict[str, object]]:  # noqa: OBJECT_OK
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    out: Dict[str, Dict[str, object]] = {}  # noqa: OBJECT_OK
    for cid, entry in raw.items():
        if isinstance(cid, str) and cid.strip() and isinstance(entry, dict):
            ts = _finite_ts(entry.get("ts"))
            if ts is not None and (now - ts) <= ABORTED_TTL_SEC:
                out[cid] = entry
    return out


def _aborted_entry_path(reg_path: str, conv_id: str) -> str:
    return os.path.join(os.path.dirname(reg_path), "aborted-agy-convs", f"{hashlib.sha256(conv_id.encode('utf-8', errors='replace')).hexdigest()[:24]}.json")


def _try_write_json(path: str, payload: Dict[str, object]) -> bool:  # noqa: OBJECT_OK
    try:
        hook_state.atomic_write_json(path, payload)
        return True
    except OSError:
        return False


def record_aborted_conversation(conv_id: str, reason: str = "timeout", now: Optional[float] = None) -> bool:
    """Persist an aborted print-mode `agy` conversation ID atomically (lock-free sidecar + JSON map)."""
    cid = str(conv_id or "").strip()
    if not cid:
        return False
    cur, path = (time.time() if now is None else float(now)), aborted_registry_path()
    entry: Dict[str, object] = {"ts": round(cur, 3), "reason": str(reason or "timeout")}  # noqa: OBJECT_OK
    sidecar_ok = _try_write_json(_aborted_entry_path(path, cid), {"cid": cid, **entry})
    with _ABORTED_LOCK:
        data = _load_aborted_map(path, cur)
        data[cid] = entry
        if len(data) > ABORTED_MAX_ENTRIES:
            data = dict(sorted(data.items(), key=lambda kv: _finite_ts(kv[1].get("ts")) or 0.0)[-ABORTED_MAX_ENTRIES:])
        _try_write_json(path, data)
    return sidecar_ok


def get_aborted_conversation(conv_id: str, now: Optional[float] = None) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    """Return recorded abort metadata for `conv_id` if present and within TTL."""
    cid, path = str(conv_id or "").strip(), aborted_registry_path()
    if not cid:
        return None
    cur, ep = (time.time() if now is None else float(now)), _aborted_entry_path(path, cid)
    if os.path.isfile(ep):
        try:
            with open(ep, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError):
            raw = None
        ts = _finite_ts(raw.get("ts")) if isinstance(raw, dict) else None
        if isinstance(raw, dict) and ts is not None and (cur - ts) <= ABORTED_TTL_SEC:
            return {"ts": ts, "reason": str(raw.get("reason") or "timeout")}
    return _load_aborted_map(path, cur).get(cid) if os.path.isfile(path) else None


def clear_aborted_conversation(conv_id: str) -> None:
    """Remove `conv_id` from the aborted print-mode registry when resumed explicitly."""
    cid, path = str(conv_id or "").strip(), aborted_registry_path()
    if not cid:
        return
    ep = _aborted_entry_path(path, cid)
    if os.path.isfile(ep):
        try:
            os.remove(ep)
        except OSError as exc:
            ep = str(exc)
    if not os.path.isfile(path):
        return
    with _ABORTED_LOCK:
        data = _load_aborted_map(path, time.time())
        if cid in data:
            data.pop(cid, None)
            _try_write_json(path, data)


def _resolve_conversation_service(env: Optional[Mapping[str, str]] = None) -> Optional[Tuple[str, str]]:
    src = env if env is not None else os.environ
    addr = str(src.get("ANTIGRAVITY_LS_ADDRESS") or os.environ.get("ANTIGRAVITY_LS_ADDRESS") or "").strip()
    token = str(src.get("ANTIGRAVITY_CSRF_TOKEN") or os.environ.get("ANTIGRAVITY_CSRF_TOKEN") or "").strip()
    if addr and token:
        return addr, token
    srv_path = os.environ.get("OMO_AGY_CLI_SERVER_JSON", "").strip() or os.path.join(
        os.path.expanduser("~"), ".gemini", "antigravity-cli", "daemon", "cli-server.json"
    )
    try:
        with open(srv_path, "r", encoding="utf-8") as fh:
            meta = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(meta, dict):
        return None
    port, csrf = meta.get("port"), str(meta.get("csrfToken") or "").strip()
    return (f"127.0.0.1:{port}", csrf) if (isinstance(port, int) and port > 0 and csrf) else None


def delete_agy_conversation(conv_id: str, env: Optional[Mapping[str, str]] = None) -> bool:
    """Delete an aborted print-mode conversation via Antigravity's official ConversationService API."""
    import urllib.error, urllib.request  # noqa: E401, PLC0415
    cid = str(conv_id or "").strip()
    ep = _resolve_conversation_service(env) if cid else None
    if ep is None:
        return False
    addr, token = ep
    req = urllib.request.Request(
        f"http://{addr}/product.v1.ConversationService/DeleteConversation",
        data=json.dumps({"conversationId": cid}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connect-Protocol-Version": "1", "x-antigravity-csrf-token": token},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=HTTP_CLEANUP_TIMEOUT_SEC) as resp:
            return 200 <= int(getattr(resp, "status", 0) or 0) < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def extract_conversation_id(text: str) -> Optional[str]:
    """Extract the first `conversation_id` / `session_id` emitted in `agy` stream-json output."""
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line.startswith("{"): continue
        try: obj = json.loads(line)
        except ValueError: continue
        if not isinstance(obj, dict): continue
        for holder in (obj, obj.get("result") if isinstance(obj.get("result"), dict) else None):
            if not isinstance(holder, dict): continue
            for key in ("conversation_id", "conversationId", "session_id", "sessionId"):
                val = holder.get(key)
                if isinstance(val, str) and val.strip(): return val.strip()
    return None


def _graceful_stop(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None: return
    try:
        ctrl_break = getattr(signal, "CTRL_BREAK_EVENT", None) if os.name == "nt" else None
        proc.send_signal(ctrl_break) if ctrl_break is not None else proc.terminate()
    except (OSError, ValueError):
        if proc.poll() is not None: return
    deadline = time.monotonic() + GRACEFUL_TERM_WAIT_SEC
    while time.monotonic() < deadline:
        if proc.poll() is not None: return
        time.sleep(0.1)
    try: proc.kill(); proc.wait(timeout=2.0)
    except (OSError, subprocess.SubprocessError): return


def _cleanup_aborted(cid: Optional[str], resume_id: Optional[str], reason: str, env: Optional[Mapping[str, str]], pre_recorded: bool = False) -> bool:
    if not cid or not (pre_recorded or record_aborted_conversation(cid, reason=reason)):
        return False
    return False if resume_id else delete_agy_conversation(cid, env=env)


def run_agy_print(
    cmd: Sequence[str], stdin_text: str, cwd: str, timeout_seconds: int, env: Dict[str, str],
    *, resume_id: Optional[str] = None, subprocess_mod: object = subprocess,  # noqa: OBJECT_OK
) -> Tuple[int, Optional[str], str, str]:
    """Run `agy` print-mode with live conversation-ID capture, graceful stop, and orphan cleanup."""
    import agent_cache  # noqa: PLC0415
    resume_id = (resume_id or "").strip() or None
    sub_run = getattr(subprocess_mod, "run", _ORIG_SUBPROCESS_RUN)
    if sub_run is not _ORIG_SUBPROCESS_RUN:
        try:
            proc = sub_run(list(cmd), input=stdin_text, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=int(timeout_seconds), env=env)
        except subprocess.TimeoutExpired as exc:
            raw_out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else str(exc.stdout or "")
            cid = extract_conversation_id(raw_out) or resume_id
            raise AgyPrintAbort(cmd, float(timeout_seconds), conversation_id=cid, cleaned_up=_cleanup_aborted(cid, resume_id, "timeout", env), output=raw_out) from exc
        sid, out_txt = agent_cache.parse_json_result(proc.stdout)
        return proc.returncode, sid, out_txt or (proc.stderr or "").strip(), (proc.stderr or "").strip()

    popen_kw: Dict[str, object] = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "cwd": cwd, "env": env, "text": True, "encoding": "utf-8", "errors": "replace"}  # noqa: OBJECT_OK
    if os.name == "nt":
        popen_kw["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    proc = getattr(subprocess_mod, "Popen", subprocess.Popen)(list(cmd), **popen_kw)
    stdout_lines: List[str] = []
    stderr_chunks: List[str] = []
    cid_box: List[Optional[str]] = [resume_id]
    cid_lock, cid_ready = threading.Lock(), threading.Event()
    abort_state: Dict[str, Optional[str]] = {"reason": None}
    if resume_id: cid_ready.set()

    def _read_out() -> None:
        if proc.stdout is None: return
        try:
            for line in proc.stdout:
                stdout_lines.append(line)
                if cid_box[0] is None:
                    found = extract_conversation_id(line)
                    if found:
                        with cid_lock:
                            cid_box[0] = found
                            late_reason = abort_state["reason"]
                        cid_ready.set()
                        if late_reason:
                            _cleanup_aborted(found, resume_id, late_reason, env)
        except (OSError, ValueError): return

    def _read_err() -> None:
        if proc.stderr is None: return
        try: stderr_chunks.append(proc.stderr.read())
        except (OSError, ValueError): return

    t_out, t_err = threading.Thread(target=_read_out, daemon=True), threading.Thread(target=_read_err, daemon=True)
    t_out.start(); t_err.start()
    if proc.stdin is not None:
        try: proc.stdin.write(stdin_text); proc.stdin.close()
        except (BrokenPipeError, OSError): stderr_chunks.append("")

    deadline, abort_reason = time.monotonic() + max(1.0, float(timeout_seconds)), None
    while proc.poll() is None:
        if rpc.is_request_cancelled(): abort_reason = "cancelled"; break
        if time.monotonic() >= deadline: abort_reason = "timeout"; break
        time.sleep(0.1)

    if abort_reason is not None:
        pre_recorded = False
        try:
            if cid_box[0] is None: cid_ready.wait(timeout=1.0)
            cur_cid = cid_box[0]
            pre_recorded = bool(cur_cid and record_aborted_conversation(cur_cid, reason=abort_reason))
        finally:
            _graceful_stop(proc)
        t_out.join(timeout=2.0); t_err.join(timeout=1.0)
        out_raw, err_raw = "".join(stdout_lines), "".join(stderr_chunks)
        with cid_lock:
            cid = cid_box[0] or extract_conversation_id(out_raw) or resume_id
            if not cid:
                abort_state["reason"] = abort_reason
        cleaned = _cleanup_aborted(cid, resume_id, abort_reason, env, pre_recorded=pre_recorded) if cid else False
        raise AgyPrintAbort(cmd, float(timeout_seconds), cancelled=(abort_reason == "cancelled"), conversation_id=cid, cleaned_up=cleaned, output=out_raw, stderr=err_raw)

    t_out.join(timeout=2.0)
    t_err.join(timeout=2.0)
    out_raw, err_raw = "".join(stdout_lines), "".join(stderr_chunks)
    sid, out_txt = agent_cache.parse_json_result(out_raw)
    return int(proc.returncode or 0), sid or cid_box[0], out_txt or err_raw.strip(), err_raw.strip()
