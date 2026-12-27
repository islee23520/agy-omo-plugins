#!/usr/bin/env python3
"""Cross-platform TTY lifecycle, signal teardown, and raw escape-drain input for the TUI cockpit."""
from __future__ import annotations

import os, select, signal, sys, time  # noqa: E401
from typing import Dict, List, Optional

_CSI_ARROWS: Dict[bytes, str] = {b"A": "UP", b"B": "DOWN", b"C": "RIGHT", b"D": "LEFT"}
_WIN_ARROWS: Dict[str, str] = {"H": "UP", "P": "DOWN", "K": "LEFT", "M": "RIGHT"}


def parse_escape_bytes(buf: bytes) -> str:
    """Decode a captured ESC sequence, draining unknown CSI/SS3/mouse/Alt bursts safely."""
    if not buf or buf[:1] != b"\x1b":
        return ""
    if len(buf) == 1:
        return "ESC"
    if len(buf) == 3 and buf[1:2] in (b"[", b"O"):
        return _CSI_ARROWS.get(buf[2:3], "")
    return ""


def _needs_more_escape(buf: bytes) -> bool:
    if len(buf) < 2:
        return True
    if buf[1:2] == b"[" and len(buf) < 512:
        tail = buf[2:]
        return not any(0x40 <= b <= 0x7E for b in tail)
    if buf[1:2] == b"O":
        return len(buf) < 3
    return False


def _read_posix_escape(fd: int, initial: bytes) -> str:
    buf = initial
    for _ in range(8):
        if not _needs_more_escape(buf):
            break
        if not select.select([fd], [], [], 0.02)[0]:
            break
        chunk = os.read(fd, 64)
        if not chunk:
            break
        buf += chunk
    return parse_escape_bytes(buf)


def poll_key(timeout: float = 0.04) -> str:
    """Poll one decoded keystroke across POSIX raw fd reads and Windows `msvcrt.getwch()`."""
    if os.name == "nt":
        import msvcrt  # noqa: PLC0415
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if msvcrt.kbhit():
                ch = str(msvcrt.getwch())
                if ch in ("\x00", "\xe0"):
                    return _WIN_ARROWS.get(str(msvcrt.getwch()), "")
                return ch
            time.sleep(0.01)
        return ""
    if not sys.stdin.isatty():
        return "q"
    try:
        fd = sys.stdin.fileno()
        if not select.select([fd], [], [], timeout)[0]:
            return ""
        data = os.read(fd, 64)
    except (OSError, ValueError):
        return "q"
    if not data:
        return "q"
    if data[:1] == b"\x1b":
        if len(data) == 1 and not select.select([fd], [], [], 0.02)[0]:
            return "ESC"
        return _read_posix_escape(fd, data)
    b0 = data[0]
    return chr(b0) if b0 < 0x80 else ""


def enable_windows_vt() -> bool:
    """Best-effort enable `ENABLE_VIRTUAL_TERMINAL_PROCESSING` on legacy Windows consoles."""
    if os.name != "nt":
        return True
    try:
        import ctypes  # noqa: PLC0415
        k32 = ctypes.windll.kernel32
        handle = k32.GetStdHandle(-11)
        if not handle or handle == -1:
            return False
        mode = ctypes.c_uint32(0)
        if not k32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(k32.SetConsoleMode(handle, mode.value | 0x0004))
    except (AttributeError, OSError):
        return False


def enter_tty(is_tty: bool) -> Optional[List[object]]:  # noqa: OBJECT_OK
    """Configure cbreak/VT mode and enter alternate screen buffer cleanly."""
    enable_windows_vt()
    old_tty: Optional[List[object]] = None  # noqa: OBJECT_OK
    if os.name != "nt" and sys.stdin.isatty():
        import termios, tty  # noqa: E401, PLC0415
        old_tty = termios.tcgetattr(sys.stdin.fileno())
        tty.setcbreak(sys.stdin.fileno())
    if is_tty:
        try:
            sys.stdout.write("\u001b[?25l\u001b[?1049h\u001b[2J")
            sys.stdout.flush()
        except OSError as exc:
            _ = exc
    return old_tty


def restore_tty(old_tty: Optional[List[object]], is_tty: bool, restored: List[bool]) -> None:  # noqa: OBJECT_OK
    """Idempotently restore cursor visibility, primary screen buffer, and POSIX termios."""
    if restored[0]:
        return
    restored[0] = True
    if is_tty:
        try:
            sys.stdout.write("\u001b[?25h\u001b[?1049l")
            sys.stdout.flush()
        except (OSError, ValueError) as exc:
            _ = exc
    if old_tty is not None:
        try:
            import termios  # noqa: PLC0415
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSANOW, old_tty)
        except (OSError, ValueError) as exc:
            _ = exc


def _raise_sig_exit(signum: int, _frame: object) -> None:  # noqa: OBJECT_OK
    raise SystemExit(128 + int(signum))


def install_exit_signals() -> Dict[int, object]:  # noqa: OBJECT_OK
    """Route `SIGTERM`/`SIGHUP` to `SystemExit` so `finally:` TTY teardown always executes."""
    prev: Dict[int, object] = {}  # noqa: OBJECT_OK
    sigs = [getattr(signal, nm) for nm in ("SIGTERM", "SIGHUP") if hasattr(signal, nm)]
    for sig in sigs:
        try:
            prev[int(sig)] = signal.getsignal(sig)
            signal.signal(sig, _raise_sig_exit)
        except (OSError, ValueError) as exc:
            _ = exc
    return prev


def restore_exit_signals(prev: Dict[int, object]) -> None:  # noqa: OBJECT_OK
    """Restore signal handlers captured by `install_exit_signals()`."""
    set_sig = getattr(signal, "signal")
    for sig_num, handler in prev.items():
        try:
            set_sig(sig_num, handler)
        except (OSError, ValueError) as exc:
            _ = exc
