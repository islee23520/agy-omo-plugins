#!/usr/bin/env python3
"""Graceful streaming runner and official-API orphan cleanup for `agy` print-mode calls."""
from __future__ import annotations

import json, os, signal, subprocess, threading, time, urllib.error, urllib.request  # noqa: E401
from typing import Dict, Final, List, Mapping, Optional, Sequence, Tuple

import agent_cache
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


def _load_aborted_map(path: str, now: float) -> Dict[str, Dict[str, object]]:  # noqa: OBJECT_OK
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    return {
        cid: entry for cid, entry in raw.items()
        if isinstance(cid, str) and cid.strip() and isinstance(entry, dict)
        and isinstance(entry.get("ts"), (int, float)) and (now - float(entry["ts"])) <= ABORTED_TTL_SEC
    }


def record_aborted_conversation(conv_id: str, reason: str = "timeout", now: Optional[float] = None) -> None:
    """Record a timed-out or cancelled print-mode `agy` conversation ID for zero-gap restart blocking."""
    cid = str(conv_id or "").strip()
    if not cid:
        return
    cur, path = (time.time() if now is None else float(now)), aborted_registry_path()
    with _ABORTED_LOCK:
        data = _load_aborted_map(path, cur)
        data[cid] = {"ts": round(cur, 3), "reason": str(reason or "timeout")}
        if len(data) > ABORTED_MAX_ENTRIES:
            data = dict(sorted(data.items(), key=lambda kv: float(kv[1].get("ts") or 0.0))[-ABORTED_MAX_ENTRIES:])
        try:
            hook_state.atomic_write_json(path, data)
        except OSError:
            return


def get_aborted_conversation(conv_id: str, now: Optional[float] = None) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    """Return recorded abort metadata for `conv_id` if present and within TTL."""
    cid, path = str(conv_id or "").strip(), aborted_registry_path()
    if not cid or not os.path.isfile(path):
        return None
    return _load_aborted_map(path, time.time() if now is None else float(now)).get(cid)


def clear_aborted_conversation(conv_id: str) -> None:
    """Remove `conv_id` from the aborted print-mode registry when resumed explicitly."""
    cid, path = str(conv_id or "").strip(), aborted_registry_path()
    if not cid or not os.path.isfile(path):
        return
    with _ABORTED_LOCK:
        data = _load_aborted_map(path, time.time())
        if cid not in data:
            return
        data.pop(cid, None)
        try:
            hook_state.atomic_write_json(path, data)
        except OSError:
            return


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
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            continue
        if not isinstance(obj, dict):
            continue
        for holder in (obj, obj.get("result") if isinstance(obj.get("result"), dict) else None):
            if not isinstance(holder, dict):
                continue
            for key in ("conversation_id", "conversationId", "session_id", "sessionId"):
                val = holder.get(key)
                if isinstance(val, str) and val.strip():
                    return val.strip()
    return None


def _graceful_stop(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    try:
        ctrl_break = getattr(signal, "CTRL_BREAK_EVENT", None) if os.name == "nt" else None
        proc.send_signal(ctrl_break) if ctrl_break is not None else proc.terminate()
    except (OSError, ValueError):
        if proc.poll() is not None:
            return
    deadline = time.monotonic() + GRACEFUL_TERM_WAIT_SEC
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.1)
    try:
        proc.kill()
        proc.wait(timeout=2.0)
    except (OSError, subprocess.SubprocessError):
        return


def _cleanup_aborted(cid: Optional[str], resume_id: Optional[str], reason: str, env: Optional[Mapping[str, str]]) -> bool:
    if not cid:
        return False
    record_aborted_conversation(cid, reason=reason)
    return False if resume_id else delete_agy_conversation(cid, env=env)


def run_agy_print(
    cmd: Sequence[str], stdin_text: str, cwd: str, timeout_seconds: int, env: Dict[str, str],
    *, resume_id: Optional[str] = None, subprocess_mod: object = subprocess,  # noqa: OBJECT_OK
) -> Tuple[int, Optional[str], str, str]:
    """Run `agy` print-mode with live conversation-ID capture, graceful stop, and orphan cleanup."""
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

    def _read_out() -> None:
        if proc.stdout is None:
            return
        try:
            for line in proc.stdout:
                stdout_lines.append(line)
                if cid_box[0] is None:
                    found = extract_conversation_id(line)
                    if found:
                        cid_box[0] = found
        except (OSError, ValueError):
            return

    def _read_err() -> None:
        if proc.stderr is None:
            return
        try:
            stderr_chunks.append(proc.stderr.read())
        except (OSError, ValueError):
            return

    t_out, t_err = threading.Thread(target=_read_out, daemon=True), threading.Thread(target=_read_err, daemon=True)
    t_out.start()
    t_err.start()
    if proc.stdin is not None:
        try:
            proc.stdin.write(stdin_text)
            proc.stdin.close()
        except (BrokenPipeError, OSError):
            stderr_chunks.append("")

    deadline, abort_reason = time.monotonic() + max(1.0, float(timeout_seconds)), None
    while proc.poll() is None:
        if rpc.is_request_cancelled():
            abort_reason = "cancelled"
            break
        if time.monotonic() >= deadline:
            abort_reason = "timeout"
            break
        time.sleep(0.1)

    if abort_reason is not None:
        _graceful_stop(proc)
        t_out.join(timeout=0.5)
        t_err.join(timeout=0.5)
        out_raw, err_raw = "".join(stdout_lines), "".join(stderr_chunks)
        cid = cid_box[0] or extract_conversation_id(out_raw) or resume_id
        cleaned = _cleanup_aborted(cid, resume_id, abort_reason, env)
        raise AgyPrintAbort(cmd, float(timeout_seconds), cancelled=(abort_reason == "cancelled"), conversation_id=cid, cleaned_up=cleaned, output=out_raw, stderr=err_raw)

    t_out.join(timeout=2.0)
    t_err.join(timeout=2.0)
    out_raw, err_raw = "".join(stdout_lines), "".join(stderr_chunks)
    sid, out_txt = agent_cache.parse_json_result(out_raw)
    return int(proc.returncode or 0), sid or cid_box[0], out_txt or err_raw.strip(), err_raw.strip()
