#!/usr/bin/env python3
"""Bounded cross-OS process-tree runner and headless JSON adapter for `@google/gemini-cli`."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from typing import Callable, Dict, Final, List, Mapping, Optional, Sequence, Tuple

import harness_registry as hr

GRACEFUL_TERM_WAIT_SEC: Final[float] = 2.0
GEMINI_LOCKDOWN_FLAGS: Final[Tuple[str, ...]] = ("-e", "none", "--allowed-mcp-server-names", "__none__")


class HeadlessCliError(ValueError):
    """Raised when headless CLI safety or launch preconditions fail."""


def _terminate_process_tree(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            ctrl_break = getattr(signal, "CTRL_BREAK_EVENT", None)
            if ctrl_break is not None:
                proc.send_signal(ctrl_break)
            else:
                proc.terminate()
        except (OSError, ValueError):
            if proc.poll() is not None:
                return
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except (OSError, ProcessLookupError):
            try:
                proc.terminate()
            except OSError:
                return
    deadline = time.monotonic() + GRACEFUL_TERM_WAIT_SEC
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return
        time.sleep(0.05)
    if os.name == "nt":
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL, capture_output=True, timeout=5, creationflags=flags,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            sys.stderr.write(f"headless_cli_runner taskkill warning: {exc}\n")
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except (OSError, ProcessLookupError) as exc:
            sys.stderr.write(f"headless_cli_runner killpg warning: {exc}\n")
    try:
        proc.kill()
        proc.wait(timeout=2.0)
    except (OSError, subprocess.SubprocessError):
        return


def run_bounded_headless(
    cmd: Sequence[str],
    stdin_text: str,
    cwd: str,
    timeout_seconds: int,
    env: Mapping[str, str],
    *,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Tuple[int, str, str, bool, bool]:
    """Run a headless CLI with stdin delivery and guaranteed process-tree teardown on timeout/cancel."""
    popen_kw: Dict[str, object] = {  # noqa: OBJECT_OK
        "stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
        "cwd": cwd, "env": dict(env), "text": True, "encoding": "utf-8", "errors": "replace",
    }
    if os.name == "nt":
        popen_kw["creationflags"] = (
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        )
    else:
        popen_kw["start_new_session"] = True
    proc = subprocess.Popen(list(cmd), **popen_kw)
    stdout_chunks: List[str] = []
    stderr_chunks: List[str] = []

    def _drain(stream: object, bucket: List[str]) -> None:  # noqa: OBJECT_OK
        reader = getattr(stream, "read", None)
        if not callable(reader):
            return
        try:
            bucket.append(str(reader() or ""))
        except (OSError, ValueError):
            return

    t_out = threading.Thread(target=_drain, args=(proc.stdout, stdout_chunks), daemon=True)
    t_err = threading.Thread(target=_drain, args=(proc.stderr, stderr_chunks), daemon=True)
    t_out.start()
    t_err.start()
    if proc.stdin is not None:
        try:
            proc.stdin.write(stdin_text)
            proc.stdin.close()
        except (BrokenPipeError, OSError) as exc:
            stderr_chunks.append(f"stdin write warning: {exc}\n")

    deadline = time.monotonic() + max(0.2, float(timeout_seconds))
    timed_out, cancelled, finished = False, False, False
    try:
        while proc.poll() is None:
            if cancel_check is not None and cancel_check():
                cancelled = True
                break
            if time.monotonic() >= deadline:
                timed_out = True
                break
            time.sleep(0.05)
        if timed_out or cancelled:
            _terminate_process_tree(proc)
        finished = True
    finally:
        if not finished:
            _terminate_process_tree(proc)
    t_out.join(timeout=2.0)
    t_err.join(timeout=2.0)
    rc = int(proc.returncode) if proc.returncode is not None else (130 if cancelled else 124)
    return rc, "".join(stdout_chunks), "".join(stderr_chunks), timed_out, cancelled


def _parse_gemini_json(stdout: str) -> Tuple[Optional[str], str, Optional[str]]:
    raw = (stdout or "").strip()
    if not raw:
        return None, "", None
    try:
        obj = json.loads(raw)
    except ValueError:
        idx = raw.find("{")
        if idx < 0:
            return None, raw, None
        try:
            obj = json.loads(raw[idx:])
        except ValueError:
            return None, raw, None
    if not isinstance(obj, dict):
        return None, raw, None
    sid = obj.get("session_id") or obj.get("sessionId")
    sid_str = sid.strip() if isinstance(sid, str) and sid.strip() else None
    err_obj = obj.get("error")
    err_msg: Optional[str] = None
    if isinstance(err_obj, dict) and isinstance(err_obj.get("message"), str):
        err_msg = err_obj["message"].strip()
    elif isinstance(err_obj, str) and err_obj.strip():
        err_msg = err_obj.strip()
    resp = obj.get("response") or obj.get("text") or obj.get("output")
    resp_str = resp.strip() if isinstance(resp, str) else ""
    return sid_str, resp_str, err_msg


def build_gemini_headless_argv(
    bin_path: str,
    read_only: bool,
    unsafe: bool,
    model: Optional[str],
    resume_id: Optional[str],
    lockdown_flags: Sequence[str] = GEMINI_LOCKDOWN_FLAGS,
) -> List[str]:
    """Build non-interactive JSON argv for `@google/gemini-cli` with verified trust lockdown flags."""
    if not lockdown_flags:
        raise HeadlessCliError("Refusing to pass --skip-trust without verified extension/MCP lockdown flags.")
    mode = "plan" if read_only else ("yolo" if unsafe else "auto_edit")
    cmd = [bin_path, *lockdown_flags, "--approval-mode", mode, "--skip-trust", "-o", "json"]
    if model:
        cmd.extend(["-m", model])
    if resume_id:
        cmd.extend(["-r", resume_id])
    cmd.extend(["-p", ""])
    return cmd


def run_gemini_headless(
    bin_path: str,
    work_dir: str,
    prompt: str,
    read_only: bool,
    unsafe: bool,
    model: Optional[str],
    resume_id: Optional[str],
    timeout_seconds: int,
    env: Mapping[str, str],
    *,
    cancel_check: Optional[Callable[[], bool]] = None,
    home: Optional[str] = None,
    lockdown_flags: Sequence[str] = GEMINI_LOCKDOWN_FLAGS,
) -> Tuple[int, Optional[str], str, str]:
    """Execute `@google/gemini-cli` in one-shot headless JSON mode via stdin."""
    if not hr.is_gemini_auth_ready(home=home, env=env):
        msg = "gemini CLI auth marker missing (run `gemini` to sign in or set GEMINI_API_KEY)."
        return 41, None, msg, msg
    cmd = build_gemini_headless_argv(bin_path, read_only, unsafe, model, resume_id, lockdown_flags=lockdown_flags)
    child_env = hr.scrub_child_env(env, "gemini")
    rc, out_raw, err_raw, timed_out, cancelled = run_bounded_headless(
        cmd, prompt, work_dir, timeout_seconds, child_env, cancel_check=cancel_check,
    )
    if timed_out:
        raise subprocess.TimeoutExpired(cmd, timeout_seconds, output=out_raw, stderr=err_raw)
    if cancelled:
        return 130, None, "Cancelled while running gemini headless task.", err_raw.strip()
    sid, resp_txt, err_msg = _parse_gemini_json(out_raw)
    if rc == 41:
        unauth = err_msg or "gemini CLI unauthenticated (exit 41)."
        return 41, sid, unauth, err_raw.strip() or unauth
    final_out = resp_txt or err_msg or out_raw.strip() or err_raw.strip()
    return rc, sid, final_out, (err_raw.strip() or (err_msg or ""))
