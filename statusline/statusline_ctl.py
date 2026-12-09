#!/usr/bin/env python3
"""Interactive terminal controller and CLI for live statusline quota preferences."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from typing import Dict, List, Optional, Tuple, Union

_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

import statusline_prefs  # noqa: E402
from statusline_prefs import (  # noqa: E402
    BOOL_PREF_KEYS, CYCLE_MODES, CYCLE_WINDOWS, DEFAULTS, TOGGLE_KEYS,
    VALID_MODES, VALID_WINDOWS, JsonMap, PrefsMap,
)

BAR_CYCLE: Tuple[int, ...] = (0, 3, 5, 8)
MUTATING_ACTS: Tuple[str, ...] = ("mode", "window", "toggle", "set", "reset", "sync")


def _parse_bool(raw: str) -> Optional[bool]:
    v = raw.strip().lower()
    return True if v in ("1", "true", "on", "yes", "y") else (False if v in ("0", "false", "off", "no", "n") else None)


def _apply_one_kv(updated: PrefsMap, raw_k: str, raw_v: str) -> Optional[str]:
    k, v = raw_k.strip().lower(), raw_v.strip().lower()
    if k in ("mode", "quota_mode"):
        if v not in VALID_MODES:
            return f"invalid mode {raw_v!r}; expected one of: {', '.join(VALID_MODES)}"
        updated["quota_mode"] = v
    elif k in ("window", "quota_window"):
        if v not in VALID_WINDOWS:
            return f"invalid window {raw_v!r}; expected one of: {', '.join(VALID_WINDOWS)}"
        updated["quota_window"] = v
    elif k == "5h":
        b = _parse_bool(v)
        if b is None:
            return f"invalid boolean for 5h: {raw_v!r}"
        updated["quota_window"] = "all" if b else "weekly"
    elif k in ("bar", "bar_width"):
        n = 0 if v == "auto" else (int(v) if v.isdigit() or (v.startswith("-") and v[1:].isdigit()) else -1)
        if not (0 <= n <= 12):
            return f"invalid bar_width {raw_v!r}; expected 0..12 or auto"
        updated["bar_width"] = n
    else:
        field = k if k in BOOL_PREF_KEYS else (f"show_{k}" if f"show_{k}" in BOOL_PREF_KEYS else "")
        b = _parse_bool(v) if field else None
        if not field or b is None:
            return f"unknown setting {raw_k!r}" if not field else f"invalid boolean for {raw_k!r}: {raw_v!r}"
        updated[field] = b
    return None


def _apply_set_pairs(prefs: PrefsMap, spec: str) -> Tuple[bool, PrefsMap, str]:
    tokens = [t for t in str(spec or "").split() if t.strip()]
    if len(tokens) == 2 and "=" not in tokens[0] and "=" not in tokens[1]:
        tokens = [f"{tokens[0]}={tokens[1]}"]
    if not tokens:
        return False, prefs, "expected `set key=value` (e.g. `quota_window=weekly bar_width=6 show_gemini=off`)"
    updated, applied = dict(prefs), []
    for tok in tokens:
        if "=" not in tok:
            return False, prefs, f"expected key=value, got {tok!r}"
        raw_k, raw_v = tok.split("=", 1)
        err = _apply_one_kv(updated, raw_k, raw_v)
        if err:
            return False, prefs, err
        applied.append(f"{raw_k.strip().lower()}={raw_v.strip().lower()}")
    return True, statusline_prefs.save_prefs(updated), ", ".join(applied)


def apply_action(action: str, value: str = "") -> Tuple[bool, PrefsMap, str]:
    """Apply a `mode`, `window`, `toggle`, `set`, `reset`, or `show` control action to saved prefs."""
    act, val, prefs = (action or "show").strip().lower(), value.strip().lower(), statusline_prefs.load_prefs()
    if act == "show":
        return True, prefs, "ok"
    if act == "reset":
        return True, statusline_prefs.save_prefs(DEFAULTS), "reset to defaults"
    if act == "mode":
        return _apply_set_pairs(prefs, f"quota_mode={val}")
    if act == "window":
        if val in ("", "cycle"):
            cur = str(prefs.get("quota_window") or "weekly")
            val = CYCLE_WINDOWS[(CYCLE_WINDOWS.index(cur) + 1) % len(CYCLE_WINDOWS)] if cur in CYCLE_WINDOWS else "weekly"
        return _apply_set_pairs(prefs, f"quota_window={val}")
    if act == "set":
        return _apply_set_pairs(prefs, value)
    if act == "toggle":
        if val == "quota":
            return _apply_set_pairs(prefs, f"quota_mode={'bars' if prefs.get('quota_mode') == 'off' else 'off'}")
        if val == "window":
            return apply_action("window", "cycle")
        field = val if val in BOOL_PREF_KEYS else (f"show_{val}" if f"show_{val}" in BOOL_PREF_KEYS else "")
        if not field:
            return False, prefs, f"invalid toggle {value!r}; expected one of: {', '.join(TOGGLE_KEYS)}"
        prefs[field] = not bool(prefs.get(field, True))
        saved = statusline_prefs.save_prefs(prefs)
        return True, saved, f"{field}={saved[field]}"
    return False, prefs, f"unknown action {action!r}"


def _sync_prefs_to_fleet() -> List[Dict[str, Union[str, bool]]]:
    for sdir in (os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "omo-native", "scripts"), os.path.join(os.path.dirname(_THIS_DIR), "plugins", "omo-native", "scripts")):
        if os.path.isfile(os.path.join(sdir, "hc_fleet_config.py")) and sdir not in sys.path:
            sys.path.insert(0, sdir)
    try:
        import hc_fleet_config  # noqa: PLC0415
        import hc_fleet_transport  # noqa: PLC0415
        machines = hc_fleet_transport.list_machines()
    except (ImportError, OSError, ValueError, subprocess.SubprocessError):
        return []
    out: List[Dict[str, Union[str, bool]]] = []
    for m in machines:
        name = str(m.get("name") or "")
        if not name or m.get("state") != "connected":
            continue
        try:
            out.append({"machine": name, "synced": bool(hc_fleet_config.sync_statusline_prefs_remote(name, local_path=statusline_prefs.prefs_path()))})
        except (OSError, ValueError, subprocess.SubprocessError, hc_fleet_transport.FleetDeployError):
            out.append({"machine": name, "synced": False})
    return out


def _preview_payload() -> JsonMap:
    cols = shutil.get_terminal_size((120, 24)).columns
    sample: JsonMap = {
        "terminal_width": cols,
        "quota": {"gemini-5h": {"remaining_fraction": 0.82, "reset_in_seconds": 11700}, "gemini-weekly": {"remaining_fraction": 0.46, "reset_in_seconds": 302400}, "3p-weekly": {"remaining_fraction": 0.88, "reset_in_seconds": 241200}},
        "context_window": {"used_percentage": 42, "context_window_size": 1000000, "total_input_tokens": 73000, "total_output_tokens": 387000},
    }
    sp = statusline_prefs.snapshot_path()
    if os.path.isfile(sp):
        try:
            with open(sp, "r", encoding="utf-8", errors="ignore") as f:
                snap = json.load(f)
            if isinstance(snap, dict) and isinstance(snap.get("quota"), dict) and snap["quota"]:
                sample["quota"] = snap["quota"]
                if isinstance(snap.get("context_window"), dict):
                    sample["context_window"] = snap["context_window"]
        except (OSError, ValueError, TypeError):
            return sample
    return sample


def _render_preview() -> str:
    import statusline  # noqa: PLC0415

    return statusline.render(_preview_payload())


def _read_key() -> str:
    if os.name == "nt":
        try:
            import msvcrt  # noqa: PLC0415
            return str(msvcrt.getwch())
        except (ImportError, OSError):
            return input().strip()[:1] if not sys.stdin.closed else "q"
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
            return input().strip()[:1] if not sys.stdin.closed else "q"
    try:
        return input().strip()[:1]
    except EOFError:
        return "q"


def _draw_screen(msg: str) -> None:
    p = statusline_prefs.load_prefs()
    flags = " ".join(f"{k}={'on' if p[f'show_{k}'] else 'off'}" for k in ("gemini", "3p", "codex", "claude", "agents", "omo", "mem", "ctx", "tok", "cost", "reset"))
    bw_lbl = "auto" if not int(p.get("bar_width") or 0) else str(p.get("bar_width"))
    hdr = "\u001b[2J\u001b[H" if (sys.stdout.isatty() and not statusline_prefs.no_color()) else ""
    lines = [
        hdr, f"Statusline Quota Control  ({statusline_prefs.prefs_path()})",
        f"Mode: {p['quota_mode']}  |  Window: {p['quota_window']}  |  Bar: {bw_lbl}", f"Flags: {flags}", f"Last: {msg}",
        "─" * 72, _render_preview() or "(nothing enabled — press [1] bars or [r] reset)", "─" * 72,
        "[1] bars [2] compact [3] detail [4] off [tab/n] mode [w] window [b] bar",
        "[g] gemini [p] 3p [x] codex [l] claude [a] agents [o] omo [m] mem",
        "[c] ctx [t] tok [$] cost [d] reset-timer [f] fleet-sync [r] reset [q] quit",
    ]
    sys.stdout.write("\n".join(x for x in lines if x is not None) + "\n")
    sys.stdout.flush()


def run_interactive() -> int:
    """Run an interactive terminal menu that updates `statusline-prefs.json` live."""
    keymap: Dict[str, Tuple[str, str]] = {
        "1": ("mode", "bars"), "2": ("mode", "compact"), "3": ("mode", "detail"), "4": ("mode", "off"),
        "w": ("window", "cycle"), "g": ("toggle", "gemini"), "p": ("toggle", "3p"), "x": ("toggle", "codex"),
        "l": ("toggle", "claude"), "a": ("toggle", "agents"), "o": ("toggle", "omo"), "m": ("toggle", "mem"),
        "c": ("toggle", "ctx"), "t": ("toggle", "tok"), "$": ("toggle", "cost"), "d": ("toggle", "reset"), "r": ("reset", ""),
    }
    msg = "ready (updates running `agy` within ~300ms)"
    while True:
        _draw_screen(msg)
        ch = _read_key()
        if not ch or ch.lower() == "q" or ch in ("\x03", "\x04", "\x1b"):
            return 0
        low = ch.lower()
        if ch in ("\t", "n", "N"):
            cur = str(statusline_prefs.load_prefs().get("quota_mode") or "bars")
            nxt = CYCLE_MODES[(CYCLE_MODES.index(cur) + 1) % len(CYCLE_MODES)] if cur in CYCLE_MODES else "bars"
            _, _, msg = apply_action("mode", nxt)
        elif low == "b":
            cur_b = int(statusline_prefs.load_prefs().get("bar_width") or 0)
            nxt_b = BAR_CYCLE[(BAR_CYCLE.index(cur_b) + 1) % len(BAR_CYCLE)] if cur_b in BAR_CYCLE else 0
            _, _, msg = apply_action("set", f"bar_width={nxt_b}")
        elif low == "f":
            res = _sync_prefs_to_fleet()
            ok_cnt = sum(1 for r in res if r.get("synced"))
            msg = f"fleet synced ({ok_cnt}/{len(res)})" if res else "no connected hc machines"
        elif low in keymap:
            act, val = keymap[low]
            _, _, msg = apply_action(act, val)
        else:
            msg = f"ignored key {ch!r}"


def run_cli(argv: List[str]) -> int:
    """Handle `agy-omo statusline` / `agy-omo sl` subcommands or launch interactive mode."""
    as_json = "--json" in argv
    explicit_fleet = "--fleet" in argv
    no_fleet = "--no-fleet" in argv or "--local-only" in argv
    args = [a for a in argv if a not in ("--json", "--fleet", "--no-fleet", "--local-only")]
    act = "show"
    if not args:
        if not as_json and sys.stdin.isatty() and sys.stdout.isatty():
            return run_interactive()
        ok, prefs, msg = True, statusline_prefs.load_prefs(), "ok"
    else:
        raw_act = args[0].lower()
        if raw_act == "sync":
            act, ok, prefs, msg = "sync", True, statusline_prefs.load_prefs(), "fleet sync"
        elif raw_act in VALID_MODES and len(args) == 1:
            act, ok, prefs, msg = "mode", *apply_action("mode", raw_act)
        elif raw_act in VALID_WINDOWS and len(args) == 1:
            act, ok, prefs, msg = "window", *apply_action("window", raw_act)
        elif "=" in args[0] and raw_act != "set":
            act, ok, prefs, msg = "set", *apply_action("set", " ".join(args))
        elif raw_act == "set":
            act, ok, prefs, msg = "set", *apply_action("set", " ".join(args[1:]))
        else:
            act = raw_act
            ok, prefs, msg = apply_action(act, args[1] if len(args) > 1 else "")

    should_sync = ok and act in MUTATING_ACTS and (explicit_fleet or (not no_fleet and bool(shutil.which("hc")) and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1" and not os.environ.get("PYTEST_CURRENT_TEST", "").strip() and not os.environ.get("OMO_STATUSLINE_PREFS_PATH", "").strip()))
    fleet_res = _sync_prefs_to_fleet() if should_sync else []
    if as_json:
        print(json.dumps({"ok": ok, "message": msg, "prefs_path": statusline_prefs.prefs_path(), "prefs": prefs, "fleet_sync": fleet_res}, indent=2, ensure_ascii=False))
        return 0 if ok else 1
    if not ok:
        sys.stderr.write(f"[agy-omo statusline] {msg}\n")
        return 1
    preview = _render_preview()
    ftxt = f" | fleet={sum(1 for r in fleet_res if r.get('synced'))}/{len(fleet_res)}" if fleet_res else ""
    sys.stdout.write(f"[agy-omo statusline] {msg} | quota_mode={prefs['quota_mode']} | quota_window={prefs['quota_window']}{ftxt}\n")
    if preview:
        sys.stdout.write(preview + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(sys.argv[1:]))
