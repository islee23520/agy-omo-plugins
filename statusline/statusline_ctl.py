#!/usr/bin/env python3
"""Interactive terminal controller and CLI for live statusline & pipeline preferences."""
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

import statusline_dynamic, statusline_native_dedupe, statusline_prefs  # noqa: E401, E402
from statusline_prefs import (  # noqa: E402
    CYCLE_ANIM_STYLES, CYCLE_MODES, CYCLE_PIPELINE_STYLES, CYCLE_WINDOWS, DEFAULTS, TOGGLE_KEYS,
    VALID_ANIM_STYLES, VALID_MODES, VALID_PIPELINE_STYLES, VALID_WINDOWS, JsonMap, PrefsMap,
)

BAR_CYCLE: Tuple[int, ...] = (0, 3, 5, 8)
MUTATING_ACTS: Tuple[str, ...] = ("mode", "window", "pipeline", "anim", "toggle", "set", "reset", "sync", "dedupe", "native")


def _parse_bool(raw: str) -> Optional[bool]:
    v = raw.strip().lower()
    return True if v in ("1", "true", "on", "yes", "y") else (False if v in ("0", "false", "off", "no", "n") else None)


def _title_action(val: str, prefs: PrefsMap) -> Tuple[bool, PrefsMap, str]:
    spath = os.environ.get("OMO_AGY_SETTINGS_PATH", "").strip() or os.path.join(os.path.dirname(statusline_prefs.prefs_path()), "settings.json")
    obj: Dict[str, object] = {}  # noqa: OBJECT_OK
    if os.path.isfile(spath):
        try:
            with open(spath, "r", encoding="utf-8-sig") as f:
                loaded = json.loads(f.read() or "{}")
            obj = loaded if isinstance(loaded, dict) else {}
        except (OSError, ValueError):
            return False, prefs, f"failed to read {spath}"
    cur_t = obj.get("title")
    cur_on = isinstance(cur_t, dict) and bool(cur_t.get("enabled", True)) and bool(cur_t.get("command"))
    if val in ("", "status"):
        return True, prefs, f"title={'on' if cur_on else 'off'}"
    nxt = (not cur_on) if val == "toggle" else _parse_bool(val)
    if nxt is None:
        return False, prefs, f"invalid title action {val!r}; expected on|off|toggle|status"
    cmd = r"python -X utf8 -I %USERPROFILE%\.gemini\antigravity-cli\title.py" if os.name == "nt" else "~/.gemini/antigravity-cli/title.py"
    obj["title"] = {"type": "command", "command": cmd, "enabled": bool(nxt)}
    statusline_prefs._atomic_write_json(spath, obj)
    return True, prefs, f"title={'on' if nxt else 'off'}"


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
    elif k in ("pipeline", "pipeline_style", "graph"):
        if v not in VALID_PIPELINE_STYLES:
            return f"invalid pipeline_style {raw_v!r}; expected one of: {', '.join(VALID_PIPELINE_STYLES)}"
        updated["pipeline_style"] = v
    elif k in ("anim", "anim_style"):
        if v not in VALID_ANIM_STYLES:
            return f"invalid anim_style {raw_v!r}; expected one of: {', '.join(VALID_ANIM_STYLES)}"
        updated["anim_style"] = v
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
        field = statusline_prefs.resolve_bool_field(k)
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
        return False, prefs, "expected `set key=value` (e.g. `pipeline_style=graph anim_style=smooth`)"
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
    """Apply a `mode`, `window`, `pipeline`, `anim`, `focus`, `title`, `toggle`, `set`, `reset`, or `show` action."""
    act, val, prefs = (action or "show").strip().lower(), value.strip().lower(), statusline_prefs.load_prefs()
    if act == "show":
        return True, prefs, "ok"
    if act == "reset":
        return True, statusline_prefs.save_prefs(DEFAULTS), "reset to defaults"
    if act == "mode":
        if val in ("", "cycle"):
            cur = str(prefs.get("quota_mode") or "bars")
            val = CYCLE_MODES[(CYCLE_MODES.index(cur) + 1) % len(CYCLE_MODES)] if cur in CYCLE_MODES else "bars"
        return _apply_set_pairs(prefs, f"quota_mode={val}")
    if act in ("bar", "bar_width"):
        if val in ("", "cycle"):
            cur_bw = int(prefs.get("bar_width") or 0)
            nxt_bw = BAR_CYCLE[(BAR_CYCLE.index(cur_bw) + 1) % len(BAR_CYCLE)] if cur_bw in BAR_CYCLE else 0
            return _apply_set_pairs(prefs, f"bar_width={nxt_bw}")
        return _apply_set_pairs(prefs, f"bar_width={val}")
    if act == "window":
        if val in ("", "cycle"):
            cur = str(prefs.get("quota_window") or "weekly")
            val = CYCLE_WINDOWS[(CYCLE_WINDOWS.index(cur) + 1) % len(CYCLE_WINDOWS)] if cur in CYCLE_WINDOWS else "weekly"
        return _apply_set_pairs(prefs, f"quota_window={val}")
    if act in ("pipeline", "graph"):
        if val in ("", "cycle"):
            cur = str(prefs.get("pipeline_style") or "flow")
            val = CYCLE_PIPELINE_STYLES[(CYCLE_PIPELINE_STYLES.index(cur) + 1) % len(CYCLE_PIPELINE_STYLES)] if cur in CYCLE_PIPELINE_STYLES else "flow"
        return _apply_set_pairs(prefs, f"pipeline_style={val}")
    if act == "anim":
        if val in ("", "cycle"):
            cur = str(prefs.get("anim_style") or "smooth")
            val = CYCLE_ANIM_STYLES[(CYCLE_ANIM_STYLES.index(cur) + 1) % len(CYCLE_ANIM_STYLES)] if cur in CYCLE_ANIM_STYLES else "smooth"
        return _apply_set_pairs(prefs, f"anim_style={val}")
    if act == "focus":
        if val in ("", "clear", "off", "none"):
            statusline_dynamic.clear_focus()
            return True, prefs, "focus cleared"
        statusline_dynamic.save_focus(value.strip())
        return True, prefs, f"focus={value.strip()}"
    if act in ("dedupe", "native"):
        return statusline_native_dedupe.handle_ctl_action(act, val, prefs)
    if act == "title":
        return _title_action(val, prefs)
    if act == "set":
        return _apply_set_pairs(prefs, value)
    if act == "toggle":
        if val == "quota":
            return _apply_set_pairs(prefs, f"quota_mode={'bars' if prefs.get('quota_mode') == 'off' else 'off'}")
        if val == "window":
            return apply_action("window", "cycle")
        if val == "pipeline":
            return apply_action("pipeline", "off" if prefs.get("pipeline_style") != "off" else "flow")
        if val == "anim":
            return apply_action("anim", "off" if prefs.get("anim_style") != "off" else "smooth")
        field = statusline_prefs.resolve_bool_field(val)
        if not field:
            return False, prefs, f"invalid toggle {value!r}; expected one of: {', '.join(TOGGLE_KEYS)}"
        prefs[field] = not bool(prefs.get(field, True))
        saved = statusline_prefs.save_prefs(prefs)
        return True, saved, f"{field}={saved[field]}"
    field = statusline_prefs.resolve_bool_field(act)
    if field:
        return apply_action("toggle", act) if not val else _apply_set_pairs(prefs, f"{act}={val}")
    return False, prefs, f"unknown action {action!r}"


def _sync_prefs_to_fleet(include_native_settings: bool = False) -> List[Dict[str, Union[str, bool]]]:
    return statusline_native_dedupe.sync_statusline_to_fleet(include_native_settings=include_native_settings)


def _refresh_all_data() -> Tuple[str, JsonMap]:
    import statusline_quota_probes as qp  # noqa: PLC0415

    ref = qp.refresh_all()
    return f"refreshed (codex={'ok' if ref.get('codex') else 'skip'}, agy={'ok' if ref.get('agy') else 'skip'})", ref


def _render_preview() -> str:
    import statusline  # noqa: PLC0415
    import statusline_quota_probes as qp  # noqa: PLC0415

    return statusline.render(qp.preview_payload())


def run_interactive(initial_tab: int = 0) -> int:
    """Launch the interactive TUI cockpit (`statusline_dash.run_dashboard`)."""
    import statusline_dash  # noqa: PLC0415

    return statusline_dash.run_dashboard(initial_tab=initial_tab)


def run_cli(argv: List[str]) -> int:
    """Handle `agy-omo statusline` / `agy-omo sl` subcommands or launch interactive cockpit."""
    as_json, explicit_fleet = "--json" in argv, "--fleet" in argv
    no_fleet = "--no-fleet" in argv or "--local-only" in argv
    once = "--once" in argv
    args = [a for a in argv if a not in ("--json", "--fleet", "--no-fleet", "--local-only", "--once")]
    act, ref_data = "show", None
    if not args:
        if not as_json and sys.stdin.isatty() and sys.stdout.isatty():
            return run_interactive()
        ok, prefs, msg = True, statusline_prefs.load_prefs(), "ok"
    else:
        raw_act = args[0].lower()
        if raw_act in ("dash", "cockpit", "tui"):
            import statusline_dash  # noqa: PLC0415
            tab = 1 if ("graph" in args[1:] or "pipeline" in args[1:]) else (2 if "settings" in args[1:] else 0)
            if once:
                return statusline_dash.render_once(tab=tab)
            return statusline_dash.run_dashboard(initial_tab=tab)
        if raw_act in ("web", "studio"):
            if not as_json and sys.stdin.isatty() and sys.stdout.isatty():
                return run_interactive(initial_tab=0)
            sys.stdout.write("[agy-omo statusline] TUI-only cockpit — run `agy-omo sl dash` in a terminal.\n")
            return 0
        if raw_act == "refresh":
            msg, ref_data = _refresh_all_data()
            act, ok, prefs = "refresh", True, statusline_prefs.load_prefs()
        elif raw_act == "sync":
            prefs = statusline_prefs.load_prefs()
            if not os.path.isfile(statusline_prefs.prefs_path()):
                prefs = statusline_prefs.save_prefs(prefs)
            act, ok, msg = "sync", True, "fleet sync"
        elif raw_act in VALID_MODES and len(args) == 1:
            act, ok, prefs, msg = "mode", *apply_action("mode", raw_act)
        elif raw_act in VALID_WINDOWS and len(args) == 1:
            act, ok, prefs, msg = "window", *apply_action("window", raw_act)
        elif raw_act == "graph" and len(args) == 1:
            act, ok, prefs, msg = "pipeline", *apply_action("pipeline", "graph")
        elif "=" in args[0] and raw_act != "set":
            act, ok, prefs, msg = "set", *apply_action("set", " ".join(args))
        elif raw_act == "set":
            act, ok, prefs, msg = "set", *apply_action("set", " ".join(args[1:]))
        elif raw_act == "focus":
            act, ok, prefs, msg = "focus", *apply_action("focus", " ".join(args[1:]))
        elif raw_act in ("dedupe", "native"):
            act, ok, prefs, msg = raw_act, *apply_action(raw_act, " ".join(args[1:]))
        elif statusline_prefs.resolve_bool_field(raw_act):
            act = "toggle" if len(args) == 1 else "set"
            ok, prefs, msg = apply_action(raw_act, args[1] if len(args) > 1 else "")
        else:
            act = raw_act
            ok, prefs, msg = apply_action(act, args[1] if len(args) > 1 else "")

    is_status_only = act in ("dedupe", "native") and (len(args) <= 1 or (len(args) == 2 and args[1].lower() == "status"))
    should_sync = ok and act in MUTATING_ACTS and not is_status_only and not no_fleet and (explicit_fleet or (bool(shutil.which("hc")) and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1" and not os.environ.get("PYTEST_CURRENT_TEST", "").strip() and not os.environ.get("OMO_STATUSLINE_PREFS_PATH", "").strip()))
    fleet_res = _sync_prefs_to_fleet(include_native_settings=act in ("dedupe", "native", "sync")) if should_sync else []
    if as_json:
        out_obj: Dict[str, Union[bool, str, PrefsMap, JsonMap, List[Dict[str, Union[str, bool]]]]] = {"ok": ok, "message": msg, "prefs_path": statusline_prefs.prefs_path(), "prefs": prefs, "native_dedupe": statusline_native_dedupe.compute_dedupe_plan({}, prefs), "fleet_sync": fleet_res}
        if ref_data is not None:
            out_obj["refresh"] = ref_data
        print(json.dumps(out_obj, indent=2, ensure_ascii=False))
        return 0 if ok else 1
    if not ok:
        sys.stderr.write(f"[agy-omo statusline] {msg}\n")
        return 1
    preview = _render_preview()
    ftxt = f" | fleet={sum(1 for r in fleet_res if r.get('synced'))}/{len(fleet_res)}" if fleet_res else ""
    sys.stdout.write(f"[agy-omo statusline] {msg} | quota_mode={prefs['quota_mode']} | quota_window={prefs['quota_window']} | pipeline={prefs['pipeline_style']} | anim={prefs['anim_style']}{ftxt}\n")
    if preview:
        sys.stdout.write(preview + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(run_cli(sys.argv[1:]))
