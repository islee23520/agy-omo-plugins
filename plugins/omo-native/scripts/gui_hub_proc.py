#!/usr/bin/env python3
"""Private `0700`/`0600` (POSIX) & SID-validated DACL (Windows) storage, locking, and exact PID guards."""
from __future__ import annotations

import contextlib, json, os, shlex, stat, subprocess, sys, tempfile, time  # noqa: E401
from typing import Final, Iterator, List, Mapping, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import proc_liveness  # noqa: E402

_PUBLIC_TMP_DIRS: Final[frozenset[str]] = frozenset({"/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp"})
_PY_NOARG_FLAGS: Final[frozenset[str]] = frozenset("BEIOPqsSuv")
JsonVal = Union[None, bool, int, float, str, list, dict]


def _is_world_writable_dir(path: str) -> bool:
    if os.name == "nt":
        return False
    rp = os.path.realpath(path)
    if rp in _PUBLIC_TMP_DIRS:
        return True
    try:
        return bool(stat.S_IMODE(os.stat(rp).st_mode) & 0o002)
    except OSError:
        return False


def _is_win_reparse(path: str) -> bool:
    if os.name != "nt":
        return False
    if os.path.islink(path):
        return True
    try:
        import ctypes  # noqa: PLC0415

        k32 = ctypes.windll.kernel32
        attrs = int(k32.GetFileAttributesW(str(path)))
        if attrs == -1:
            err = int(k32.GetLastError())
            return err not in (2, 3)
        return bool(attrs & 0x0400)
    except (OSError, AttributeError):
        return True


def _harden_win_acl(path: str, is_dir: bool) -> Tuple[bool, str]:
    if _is_win_reparse(path):
        return False, "refusing Windows reparse point / symlink for hub secret storage"
    inh = "'ContainerInherit,ObjectInherit', 'None'" if is_dir else "'None', 'None'"
    escaped = str(path).replace("'", "''")
    ps_script = (
        f"$p='{escaped}'; $sid=[Security.Principal.WindowsIdentity]::GetCurrent().User; "
        "$acl=Get-Acl -LiteralPath $p; $acl.SetAccessRuleProtection($true,$false); "
        "foreach($r in @($acl.Access)){ $acl.RemoveAccessRule($r) | Out-Null }; "
        f"$rule=New-Object Security.AccessControl.FileSystemAccessRule($sid,'FullControl',{inh},'Allow'); "
        "$acl.ResetAccessRule($rule); Set-Acl -LiteralPath $p -AclObject $acl; "
        "$v=(Get-Acl -LiteralPath $p).Access; "
        "$bad=@($v | Where-Object { $_.IdentityReference.Translate([Security.Principal.SecurityIdentifier]).Value -ne $sid.Value }); "
        "if($v.Count -lt 1 -or $bad.Count -gt 0){ exit 3 }"
    )
    try:
        res = subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True, text=True, timeout=10.0)
        return (True, "") if res.returncode == 0 else (False, f"Windows SID DACL enforcement failed: {(res.stderr or res.stdout).strip()}")
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Windows SID DACL error: {exc}"


def ensure_private_hub_dir(state_path: str) -> Tuple[bool, str, str]:
    """Ensure a dedicated owner-only directory (`0700` POSIX / SID-validated DACL Windows) for hub logs."""
    base_dir = os.path.dirname(os.path.abspath(state_path))
    if os.name != "nt" and _is_world_writable_dir(base_dir):
        return False, "", "refusing world-writable directory (e.g. /tmp) for hub state/token logs"
    if os.name == "nt" and _is_win_reparse(base_dir):
        return False, "", "refusing reparse point base directory for hub state/token logs"
    hub_dir = os.path.join(base_dir, "hub-private")
    try:
        os.makedirs(hub_dir, mode=0o700, exist_ok=True)
        if os.name == "nt":
            ok_acl, acl_err = _harden_win_acl(hub_dir, is_dir=True)
            return (True, hub_dir, "") if ok_acl else (False, "", acl_err)
        os.chmod(hub_dir, 0o700)
        st = os.stat(hub_dir)
        if st.st_uid != os.getuid() or (stat.S_IMODE(st.st_mode) & 0o077) != 0:
            return False, "", f"hub private dir permissions not owner-only: {oct(stat.S_IMODE(st.st_mode))}"
    except OSError as exc:
        return False, "", f"failed to enforce 0700 hub directory: {exc}"
    return True, hub_dir, ""


def open_private_log(log_path: str) -> Tuple[Optional[int], str]:
    """Open `log_path` strictly owner-only (`0600` POSIX / SID-validated DACL Windows, no symlink) or fail closed."""
    if os.name == "nt" and _is_win_reparse(log_path):
        return None, "refusing reparse point for hub log"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(log_path, flags, 0o600)
    except OSError as exc:
        return None, f"failed to create 0600 hub log: {exc}"
    if os.name == "nt":
        ok_acl, acl_err = _harden_win_acl(log_path, is_dir=False)
        if not ok_acl:
            os.close(fd)
            return None, acl_err
        return fd, ""
    try:
        os.fchmod(fd, 0o600)
        st = os.fstat(fd)
        if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o600:
            os.close(fd)
            return None, f"hub log permissions not 0600: {oct(stat.S_IMODE(st.st_mode))}"
    except OSError as exc:
        try:
            os.close(fd)
        except OSError as close_exc:
            sys.stderr.write(f"hub log close warning: {close_exc}\n")
        return None, f"failed to enforce 0600 hub log: {exc}"
    return fd, ""


def write_private_json_strict(path: str, payload: Mapping[str, JsonVal]) -> Tuple[bool, str]:
    """Atomically write JSON with strict owner-only permissions (`0600` POSIX / SID-validated DACL Windows)."""
    parent = os.path.dirname(os.path.abspath(path))
    if os.name != "nt" and _is_world_writable_dir(parent):
        return False, "refusing world-writable directory for private state file"
    if os.name == "nt" and (_is_win_reparse(parent) or _is_win_reparse(path)):
        return False, "refusing reparse point for private state file"
    try:
        os.makedirs(parent, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=f".{os.path.basename(path)}.", suffix=".tmp", dir=parent)
        fd_owned = True
        try:
            if os.name != "nt":
                os.fchmod(fd, 0o600)
                st = os.fstat(fd)
                if st.st_uid != os.getuid() or stat.S_IMODE(st.st_mode) != 0o600:
                    raise OSError(f"state file mode not 0600: {oct(stat.S_IMODE(st.st_mode))}")
            fd_owned = False
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(dict(payload), fh, indent=2, ensure_ascii=False); fh.write("\n")
            if os.name == "nt":
                ok_acl, acl_err = _harden_win_acl(tmp, is_dir=False)
                if not ok_acl: raise OSError(acl_err)
        except (OSError, ValueError, TypeError):
            if fd_owned: os.close(fd)
            if os.path.exists(tmp): os.remove(tmp)
            raise
        import hook_state  # noqa: PLC0415

        hook_state.atomic_replace(tmp, path)
        return True, ""
    except OSError as exc:
        return False, str(exc)


@contextlib.contextmanager
def hub_lock(state_path: str) -> Iterator[Tuple[bool, str]]:
    """Serialize concurrent hub start/stop operations using an owner-only lock file."""
    ok, hub_dir, err = ensure_private_hub_dir(state_path)
    if not ok:
        yield False, err
        return
    lock_path = os.path.join(hub_dir, ".hub.lock")
    if os.name != "nt":
        import fcntl  # noqa: PLC0415

        fd, open_err = open_private_log(lock_path)
        if fd is None:
            yield False, open_err
            return
        try:
            deadline = time.monotonic() + 5.0
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        yield False, "timed out waiting for hub lifecycle lock"
                        return
                    time.sleep(0.05)
            yield True, ""
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)
        return
    deadline, fd_win = time.monotonic() + 5.0, None
    while time.monotonic() < deadline:
        try:
            fd_win = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            break
        except FileExistsError:
            try:
                if (time.time() - os.path.getmtime(lock_path)) > 30.0:
                    os.remove(lock_path)
            except OSError:
                time.sleep(0.05)
            time.sleep(0.05)
        except OSError as exc:
            yield False, str(exc)
            return
    if fd_win is None:
        yield False, "timed out waiting for hub lifecycle lock"
        return
    try:
        os.close(fd_win)
        yield True, ""
    finally:
        try:
            os.remove(lock_path)
        except OSError as exc:
            sys.stderr.write(f"hub lock cleanup warning: {exc}\n")


def _read_process_cmdline(pid: int) -> Optional[str]:
    try:
        cmd = ["powershell", "-NoProfile", "-Command", f"(Get-CimInstance Win32_Process -Filter 'ProcessId={int(pid)}').CommandLine"] if os.name == "nt" else ["ps", "-p", str(int(pid)), "-o", "command="]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=3.0)
        return res.stdout.strip() if res.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _norm_exe_name(tok: str) -> str:
    base = os.path.basename(tok.strip().strip("\"'")).lower()
    return base[:-4] if base.endswith((".exe", ".cmd", ".bat")) else base


def _cmdline_tokens(cmdline: str) -> List[str]:
    try:
        return shlex.split(cmdline, posix=(os.name != "nt"))
    except ValueError:
        return cmdline.split()


def _extract_target_args(tokens: List[str], want: str) -> Optional[List[str]]:
    if not want: return None
    idx = 0
    if _norm_exe_name(tokens[0]) == "env":
        idx = 1
        while idx < len(tokens) and "=" in tokens[idx] and not tokens[idx].startswith("-"):
            idx += 1
        if idx >= len(tokens) or tokens[idx].startswith("-"): return None
    exe = _norm_exe_name(tokens[idx])
    if exe == want: return tokens[idx + 1:]
    if exe.startswith("python"):
        idx += 1
        while idx < len(tokens) and tokens[idx].startswith("-"):
            fl = tokens[idx]
            if len(fl) < 2 or fl.startswith("--") or any(ch not in _PY_NOARG_FLAGS for ch in fl[1:]): return None
            idx += 1
        return tokens[idx + 1:] if idx < len(tokens) and _norm_exe_name(tokens[idx]) == want else None
    if exe in ("sh", "bash", "zsh"):
        idx += 1
        return tokens[idx + 1:] if idx < len(tokens) and not tokens[idx].startswith(("-", "+")) and _norm_exe_name(tokens[idx]) == want else None
    return None


def verify_hub_process(pid: int, port: int, cmd_hint: str = "") -> str:
    """Return `'verified'`, `'mismatch'`, or `'unknown'` using exact executable, `--hub`, and `--hub-port` tokens."""
    if pid <= 0 or not proc_liveness.is_pid_alive(pid): return "mismatch"
    want = _norm_exe_name(cmd_hint) if cmd_hint and cmd_hint.strip() else ""
    if port <= 0 or not want: return "unknown"
    cmdline = _read_process_cmdline(pid)
    tokens = _cmdline_tokens(cmdline) if (cmdline and cmdline.strip()) else []
    if not tokens: return "mismatch" if not proc_liveness.is_pid_alive(pid) else "unknown"
    args = _extract_target_args(tokens, want)
    if args is None or not any(t.lower() in ("--hub", "--hub=true", "--hub=1", "--hub=yes") for t in args):
        return "mismatch"
    p_str = str(port)
    if not any((t == f"--hub-port={p_str}") or (t == "--hub-port" and i + 1 < len(args) and args[i + 1] == p_str) for i, t in enumerate(args)):
        return "mismatch"
    return "verified"
