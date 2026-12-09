#!/usr/bin/env python3
"""Interactive terminal controller and CLI for live statusline quota preferences."""
from __future__ import annotations

import json
import os
import shutil
import sys
from typing import Dict, List, Optional, Tuple

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import statusline_prefs  # noqa: E402
from statusline_prefs import CYCLE_MODES, VALID_MODES, JsonMap  # noqa: E402


def _load_snapshot(path: str) -> Optional[JsonMap]:
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            snap = json.load(f)
        return snap if isinstance(snap, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def _preview_payload() -> JsonMap:
    cols = shutil.get_terminal_size((120, 24)).columns
    sample: JsonMap = {
        "terminal_width": cols,
        "quota": {
            "gemini-5h": {"remaining_fraction": 0.82, "reset_in_seconds": 11700},
            "gemini-weekly": {"remaining_fraction": 0.46, "reset_in_seconds": 302400},
            "3p-weekly": {"remaining_fraction": 0.88, "reset_in_seconds": 241200},
        },
        "context_window": {"used_percentage": 42, "context_window_size": 1000000, "total_input_tokens": 73000, "total_output_tokens": 387000},
    }
    snap = _load_snapshot(statusline_prefs.snapshot_path())
    if snap and isinstance(snap.get("quota"), dict) and snap["quota"]:
        sample["quota"] = snap["quota"]
        if isinstance(snap.get("context_window"), dict):
            sample["context_window"] = snap["context_window"]
    return sample


def _render_preview() -> str:
    import statusline  # noqa: PLC0415

    return statusline.render(_preview_payload())


def _read_key_fallback() -> str:
    try:
        return input().strip()[:1]
    except EOFError:
        return "q"


def _read_key() -> str:
    if os.name == "nt":
        try:
            import msvcrt  # noqa: PLC0415

            return str(msvcrt.getwch())
        except (ImportError, OSError):
            return _read_key_fallback()
    if sys.stdin.isatty():
        try:
            import termios  # noqa: PLC0415
            import tty  # noqa: PLC0415

            fd = sys.stdin.fileno()
            old = termios.tcgetattr(fd)
            try:
                tty.setcbreak(fd)
                return sys.stdin.read(1)
            finally:
                termios.tcsetattr(fd, termios.TCSADRAIN, old)
        except (ImportError, OSError, AttributeError):
            return _read_key_fallback()
    return _read_key_fallback()


def _draw_screen(msg: str) -> None:
    p = statusline_prefs.load_prefs()
    flags = " ".join(f"{k}={'on' if p[f'show_{k}'] else 'off'}" for k in ("agents", "omo", "mem", "ctx", "tok"))
    preview = _render_preview()
    lines = [
        "\u001b[2J\u001b[H" if (sys.stdout.isatty() and not statusline_prefs.no_color()) else "",
        f"Statusline Quota Control  ({statusline_prefs.prefs_path()})",
        f"Mode: {p['quota_mode']}  |  {flags}",
        f"Last: {msg}",
        "─" * 68,
        preview or "(nothing enabled — press [1] bars or [r] reset)",
        "─" * 68,
        "[1] bars  [2] compact  [3] detail  [4] off  [tab/n] cycle",
        "[a] agents  [o] omo  [m] mem  [c] ctx  [t] tok  [r] reset  [q] quit",
    ]
    sys.stdout.write("\n".join(x for x in lines if x is not None) + "\n")
    sys.stdout.flush()


def run_interactive() -> int:
    """Run an interactive terminal menu that updates `statusline-prefs.json` live."""
    keymap: Dict[str, Tuple[str, str]] = {
        "1": ("mode", "bars"), "2": ("mode", "compact"), "3": ("mode", "detail"), "4": ("mode", "off"),
        "a": ("toggle", "agents"), "o": ("toggle", "omo"), "m": ("toggle", "mem"),
        "c": ("toggle", "ctx"), "t": ("toggle", "tok"), "r": ("reset", ""),
    }
    msg = "ready (updates running `agy` within ~300ms)"
    while True:
        _draw_screen(msg)
        ch = _read_key()
        if not ch or ch.lower() == "q" or ch in ("\x03", "\x04", "\x1b"):
            return 0
        if ch in ("\t", "n", "N"):
            cur = str(statusline_prefs.load_prefs().get("quota_mode") or "bars")
            nxt = CYCLE_MODES[(CYCLE_MODES.index(cur) + 1) % len(CYCLE_MODES)] if cur in CYCLE_MODES else "bars"
            _, _, msg = statusline_prefs.apply_action("mode", nxt)
        elif ch.lower() in keymap:
            act, val = keymap[ch.lower()]
            _, _, msg = statusline_prefs.apply_action(act, val)
        else:
            msg = f"ignored key {ch!r}"


def run_cli(argv: List[str]) -> int:
    """Handle `agy-omo statusline` / `agy-omo sl` subcommands or launch interactive mode."""
    as_json = "--json" in argv
    args = [a for a in argv if a != "--json"]
    if not args:
        if not as_json and sys.stdin.isatty() and sys.stdout.isatty():
            return run_interactive()
        ok, prefs, msg = True, statusline_prefs.load_prefs(), "ok"
    else:
        act = args[0].lower()
        val = args[1] if len(args) > 1 else ""
        if act in VALID_MODES and not val:
            act, val = "mode", act
        ok, prefs, msg = statusline_prefs.apply_action(act, val)
    if as_json:
        print(json.dumps({"ok": ok, "message": msg, "prefs_path": statusline_prefs.prefs_path(), "prefs": prefs}, indent=2, ensure_ascii=False))
        return 0 if ok else 1
    if not ok:
        sys.stderr.write(f"[agy-omo statusline] {msg}\n")
        return 1
    preview = _render_preview()
    sys.stdout.write(f"[agy-omo statusline] {msg} | quota_mode={prefs['quota_mode']}\n")
    if preview:
        sys.stdout.write(preview + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(sys.argv[1:]))
