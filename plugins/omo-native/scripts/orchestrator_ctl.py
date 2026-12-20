#!/usr/bin/env python3
"""CLI, interactive menu, and zero-latency PreInvocation controller for Orchestrator settings."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from typing import Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import agy_omo_config  # noqa: E402
import agy_omo_config_defaults as defs  # noqa: E402
import full_permissions as fp  # noqa: E402
import omo_config  # noqa: E402

ORCH_CMD_RE: Final[re.Pattern[str]] = re.compile(r"^\s*/(?:(?:omo-native|skill):)?(orchestrator|orch)(?:\s+(.*))?$", re.IGNORECASE)

PLANNER_SPECS: Final[Tuple[Tuple[str, Tuple[str, ...]], ...]] = (
    ("Claude Opus 5.5 (High)", ("opus", "opus-high", "claude-opus", "claude-opus-5-5-high")),
    ("Claude Opus 5.5 (Medium)", ("opus-medium", "opus-med", "claude-opus-5-5-medium")),
    ("Claude Opus 5.5 (Low)", ("opus-low", "claude-opus-5-5-low")),
    ("Gemini Carbon (High)", ("carbon", "carbon-high", "gemini-4-carbon-high")),
    ("Gemini Carbon (Medium)", ("carbon-medium", "carbon-med", "gemini-4-carbon-medium")),
    ("Gemini Carbon (Low)", ("carbon-low", "gemini-4-carbon-low")),
    ("Gemini Neon (XHigh)", ("neon-xhigh", "gemini-4-neon-xhigh")),
    ("Gemini Neon (High)", ("neon", "neon-high", "gemini-4-neon-high")),
    ("Gemini Neon (Medium)", ("neon-medium", "neon-med", "gemini-4-neon-medium")),
    ("Gemini Neon (Low)", ("neon-low", "gemini-4-neon-low")),
)

EXECUTOR_SPECS: Final[Tuple[Tuple[str, Tuple[str, ...]], ...]] = (
    ("Gemini Helium (High)", ("helium", "helium-high", "gemini-helium-high")),
    ("Gemini Helium (XHigh)", ("helium-xhigh", "gemini-helium-xhigh")),
    ("Gemini Helium (Medium)", ("helium-medium", "helium-med", "gemini-helium-medium")),
    ("Gemini Helium (Low)", ("helium-low", "gemini-helium-low")),
    ("Claude Sonnet 5.5 (High)", ("sonnet", "sonnet-high", "claude-sonnet", "claude-sonnet-5-5-high")),
    ("Claude Sonnet 5.5 (Medium)", ("sonnet-medium", "sonnet-med", "claude-sonnet-5-5-medium")),
    ("Claude Sonnet 5.5 (Low)", ("sonnet-low", "claude-sonnet-5-5-low")),
    ("Gemini Neon (High)", ("neon", "neon-high", "gemini-4-neon-high")),
    ("Gemini Neon (Medium)", ("neon-medium", "neon-med", "gemini-4-neon-medium")),
    ("Gemini Neon (Low)", ("neon-low", "gemini-4-neon-low")),
    ("Gemini Hydrogen (High)", ("hydrogen", "hydrogen-high", "gemini-4-hydrogen-high")),
    ("Gemini Hydrogen (Medium)", ("hydrogen-medium", "hydrogen-med", "gemini-4-hydrogen-medium")),
    ("Gemini Hydrogen (Low)", ("hydrogen-low", "gemini-4-hydrogen-low")),
)


def _alias_index(specs: Tuple[Tuple[str, Tuple[str, ...]], ...]) -> Dict[str, str]:
    return {k: lbl for lbl, als in specs for k in (lbl.lower(), *(a.lower() for a in als))}


_PLANNER_INDEX: Final[Dict[str, str]] = _alias_index(PLANNER_SPECS)
_EXECUTOR_INDEX: Final[Dict[str, str]] = _alias_index(EXECUTOR_SPECS)


def resolve_role_model(raw: str, role: str) -> Optional[str]:
    """Resolve display label, CLI slug, or shorthand alias for `planner` or `executor`."""
    key = (raw or "").strip().lower()
    return (_PLANNER_INDEX if role == "planner" else _EXECUTOR_INDEX).get(key) if key else None


def _pair_of(res: Dict[str, object]) -> Dict[str, str]:  # noqa: OBJECT_OK
    raw = res.get("orchestrator")
    if isinstance(raw, dict):
        return {"planner": str(raw.get("planner") or ""), "executor": str(raw.get("executor") or "")}
    return dict(defs.DEFAULT_ORCHESTRATOR_PAIR)


def _settings_path(override: Optional[str] = None) -> str:
    raw = (override or "").strip() or os.environ.get("OMO_AGY_SETTINGS_PATH", "").strip()
    return os.path.expanduser(raw) if raw else os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "settings.json")


def _sync_fleet(cfg_path: str, settings_path: str) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    import hc_fleet_config
    import hc_fleet_transport

    out: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    for m in hc_fleet_transport.list_machines():
        if m.get("name") and m.get("state") == "connected":
            m_name = str(m["name"])
            hc_fleet_config.merge_agy_configs(m_name, None, local_settings_path=settings_path)
            out.append({"machine": m_name, "synced": hc_fleet_config.sync_agy_omo_jsonc_remote(m_name, cfg_path)})
    return out


def _save_pair(cfg_path: str, settings_path: str, pair: Dict[str, str], strategy: Optional[str] = None) -> str:
    target, _ = agy_omo_config.ensure_default_agy_omo_config(cfg_path, force=False)
    with open(target, "r", encoding="utf-8-sig") as f:
        updated = defs._upsert_jsonc_orchestrator(f.read(), pair)
    if strategy and agy_omo_config._STRATEGY_RE.search(updated):
        updated = agy_omo_config._STRATEGY_RE.sub(rf"\g<1>{strategy}\g<2>", updated, count=1)
    json.loads(omo_config.strip_jsonc(updated))
    with open(f"{target}.tmp", "w", encoding="utf-8") as f:
        f.write(updated)
    os.replace(f"{target}.tmp", target)
    fp.update_json_file(settings_path, lambda o: {**o, "model": o.get("model") or fp.DEFAULT_ORCHESTRATOR_MODEL, "orchestrator": dict(pair)})
    return target


def _apply_kv(key: str, val: str, pair: Dict[str, str]) -> Tuple[Optional[str], Optional[str]]:
    kl = key.strip().lower()
    if kl in ("planner", "executor"):
        res = resolve_role_model(val, kl)
        if not res:
            return None, f"invalid {kl} {val!r}"
        pair[kl] = res
        return None, None
    if kl == "strategy":
        sv = val.strip().lower()
        return (sv, None) if sv in defs.VALID_ROUTING_STRATEGIES else (None, f"invalid strategy {val!r}")
    return None, f"unknown key {key!r}; use planner, executor, or strategy"


def execute_action(argv: List[str], cfg_path: Optional[str] = None, settings_path: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Execute an orchestrator CLI action and return structured status payload."""
    c_path, s_path = agy_omo_config.config_path(cfg_path), _settings_path(settings_path)
    explicit_fleet, no_fleet = "--fleet" in argv, ("--no-fleet" in argv or "--local-only" in argv)
    args = [a for a in argv if a not in ("--json", "--fleet", "--no-fleet", "--local-only")]
    pair = defs.extract_orchestrator_pair(agy_omo_config.load_agy_omo_config(c_path)[0])
    strat = agy_omo_config.get_routing_strategy(c_path) or "agy-native-first"

    def _base(ok: bool, action: str, msg: str, synced: Optional[List[Dict[str, object]]] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
        return {
            "ok": ok, "action": action, "message": msg, "path": c_path, "settingsPath": s_path,
            "orchestrator": pair, "strategy": strat, "presets": defs.ORCHESTRATOR_PRESETS,
            "planners": [lbl for lbl, _ in PLANNER_SPECS], "executors": [lbl for lbl, _ in EXECUTOR_SPECS], "fleet_sync": synced or [],
        }

    head = args[0].lower() if args else "status"
    if head in ("status", "show", "presets", "list", "models"):
        return _base(True, "presets" if head == "list" else ("status" if head == "show" else head), "ok")
    if head == "sync":
        synced = _sync_fleet(c_path, s_path) if not no_fleet else []
        return _base(True, "sync", f"synced {len(synced)} machine(s)", synced)

    mutated, new_strat, preset_used = False, None, None
    if head == "reset":
        pair, new_strat, preset_used, mutated = dict(defs.DEFAULT_ORCHESTRATOR_PAIR), "agy-native-first", "neon-guide", True
    elif head == "strategy":
        if len(args) < 2 or args[1].lower() not in defs.VALID_ROUTING_STRATEGIES:
            return _base(False, "strategy", f"expected one of: {', '.join(defs.VALID_ROUTING_STRATEGIES)}")
        new_strat, mutated = args[1].lower(), True
    elif head in defs.ORCHESTRATOR_PRESETS and len(args) == 1:
        preset_used, pair, mutated = head, dict(defs.ORCHESTRATOR_PRESETS[head]), True
    elif len(args) == 2 and not args[0].startswith("-") and "=" not in args[0] and "=" not in args[1] and head != "set":
        p_res, e_res = resolve_role_model(args[0], "planner"), resolve_role_model(args[1], "executor")
        if not p_res or not e_res:
            return _base(False, "set", f"invalid planner/executor pair: {args[0]!r}, {args[1]!r}")
        pair, mutated = {"planner": p_res, "executor": e_res}, True
    else:
        toks, i = (args[1:] if head == "set" else args), 0
        while i < len(toks):
            t = toks[i]
            if t in ("--planner", "--executor", "--strategy") and i + 1 < len(toks):
                s_val, err = _apply_kv(t[2:], toks[i + 1], pair)
                if err:
                    return _base(False, "set", err)
                new_strat, mutated, i = s_val or new_strat, True, i + 2
            elif "=" in t:
                k, v = t.split("=", 1)
                s_val, err = _apply_kv(k, v, pair)
                if err:
                    return _base(False, "set", err)
                new_strat, mutated, i = s_val or new_strat, True, i + 1
            else:
                return _base(False, "set", f"unknown argument {t!r}; run `agy-omo orch presets` or `agy-omo orch models`")

    if not mutated:
        return _base(False, "set", "no changes specified")
    saved_cfg = _save_pair(c_path, s_path, pair, strategy=new_strat)
    strat = new_strat or strat
    do_sync = explicit_fleet or (not no_fleet and bool(shutil.which("hc")) and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1" and not os.environ.get("PYTEST_CURRENT_TEST", "").strip())
    synced = _sync_fleet(saved_cfg, s_path) if do_sync else []
    label = f"preset={preset_used}" if preset_used else (f"strategy={strat}" if new_strat and head == "strategy" else "updated")
    return _base(True, preset_used or head, label, synced)


def _pick_from_list(title: str, items: List[str], current: str) -> Optional[str]:
    sys.stdout.write(f"\n{title} (current: {current}):\n" + "".join(f"  [{i}] {'*' if lbl == current else ' '} {lbl}\n" for i, lbl in enumerate(items, 1)))
    choice = input("Select number (Enter to keep current): ").strip()
    return current if not choice else (items[int(choice) - 1] if choice.isdigit() and 1 <= int(choice) <= len(items) else None)


def run_interactive(cfg_path: Optional[str] = None, settings_path: Optional[str] = None, no_fleet: bool = False) -> int:
    """Interactive terminal configurator for Antigravity 2-phase Orchestrator settings."""
    st = execute_action(["status"], cfg_path=cfg_path, settings_path=settings_path)
    pair, strat = _pair_of(st), str(st["strategy"])
    preset_keys = ("neon-guide", "neon-heavy", "omo-guide", "claude-pure", "carbon-heavy", "neon-pure")
    alt_s = "hc-cross-harness" if strat == "agy-native-first" else "agy-native-first"
    sys.stdout.write(f"\n=== Antigravity Orchestrator Configurator ===\nActive: Planner={pair['planner']} | Executor={pair['executor']} | Strategy={strat}\n\n")
    for idx, k in enumerate(preset_keys, 1):
        p = defs.ORCHESTRATOR_PRESETS[k]
        sys.stdout.write(f"  [{idx}] {k:<13} Planner: {p['planner']:<24} | Executor: {p['executor']}\n")
    sys.stdout.write(f"  [7] custom        Pick Planner & Executor individually\n  [8] strategy      Switch routing_strategy -> {alt_s}\n  [9] sync          Push current settings to hc fleet\n  [q] quit\n")
    try:
        sel = input("\nChoice [1-9, q]: ").strip().lower()
    except EOFError:
        return 0
    if not sel or sel in ("q", "quit", "exit"):
        return 0
    extra = ["--no-fleet"] if no_fleet else []
    if sel.isdigit() and 1 <= int(sel) <= len(preset_keys):
        argv = [preset_keys[int(sel) - 1], *extra]
    elif sel == "7":
        p_pick = _pick_from_list("Planner model", [lbl for lbl, _ in PLANNER_SPECS], pair["planner"])
        e_pick = _pick_from_list("Executor model", [lbl for lbl, _ in EXECUTOR_SPECS], pair["executor"])
        if not p_pick or not e_pick:
            sys.stderr.write("[agy-omo orchestrator] Invalid selection.\n")
            return 1
        argv = ["--planner", p_pick, "--executor", e_pick, *extra]
    elif sel in ("8", "9"):
        argv = (["strategy", alt_s, *extra] if sel == "8" else ["sync", *extra])
    else:
        sys.stderr.write(f"[agy-omo orchestrator] Unknown choice: {sel}\n")
        return 1
    res = execute_action(argv, cfg_path=cfg_path, settings_path=settings_path)
    _print_human(res)
    return 0 if res.get("ok") else 1


def _print_human(res: Dict[str, object]) -> None:  # noqa: OBJECT_OK
    if not res.get("ok"):
        sys.stderr.write(f"[agy-omo orchestrator] ERROR: {res.get('message')}\n")
        return
    act, pair = str(res.get("action") or ""), _pair_of(res)
    if act == "presets":
        sys.stdout.write("".join(f"  {k:<13} planner={p['planner']} | executor={p['executor']}\n" for k, p in defs.ORCHESTRATOR_PRESETS.items()))
        return
    if act == "models":
        sys.stdout.write("Planners:\n  " + "\n  ".join(lbl for lbl, _ in PLANNER_SPECS) + "\nExecutors:\n  " + "\n  ".join(lbl for lbl, _ in EXECUTOR_SPECS) + "\n")
        return
    synced = res.get("fleet_sync")
    ftxt = f" | fleet={sum(1 for r in synced if isinstance(r, dict) and r.get('synced'))}/{len(synced)}" if isinstance(synced, list) and synced else ""
    sys.stdout.write(f"[agy-omo orchestrator] {res.get('message')} | planner={pair['planner']} | executor={pair['executor']} | strategy={res.get('strategy')}{ftxt}\n")


def maybe_handle_orch_command(last_input: str, _conv_id: str, _cwd: str) -> Optional[str]:
    """Handle `/orchestrator` or `/orch` instantly in PreInvocation or emit interactive panel."""
    m = ORCH_CMD_RE.match(last_input or "")
    if not m:
        return None
    rest = (m.group(2) or "").strip()
    if not rest:
        st = execute_action(["status", "--no-fleet"])
        pair = _pair_of(st)
        return (
            f"[omo-native /orchestrator interactive-panel] Current Antigravity 2-phase Orchestrator state:\n"
            f"- planner=`{pair['planner']}` | executor=`{pair['executor']}` | strategy=`{st['strategy']}`\n"
            "- Call `ask_question` immediately (1 focused question) offering presets: "
            "`(Recommended) neon-guide — Gemini Neon (High) + Gemini Helium (High)`, `neon-heavy — Gemini Neon (XHigh) + Gemini Helium (High)`, "
            "`omo-guide — Claude Opus 5.5 (High) + Gemini Helium (High)`, `claude-pure — Claude Opus 5.5 (High) + Claude Sonnet 5.5 (High)`, "
            "`carbon-heavy — Gemini Carbon (High) + Gemini Helium (High)`, or `routing_strategy` toggle (`agy-native-first` <-> `hc-cross-harness`), "
            "then apply via `agy-omo orch <choice>`."
        )
    try:
        tokens = shlex.split(rest)
    except ValueError:
        tokens = rest.split()
    no_fleet = "--no-fleet" in tokens or "--local-only" in tokens
    res = execute_action([*tokens, "--no-fleet"])
    if not res.get("ok"):
        return f"[omo-native /orchestrator instant-error] {res.get('message')}. Report concisely."
    pair, act, bg_note = _pair_of(res), str(res.get("action") or ""), ""
    if act not in ("status", "presets", "models") and not no_fleet and shutil.which("hc") and not os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        kw: Dict[str, Union[bool, int]] = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)} if os.name == "nt" else {"start_new_session": True}
        subprocess.Popen([sys.executable, "-X", "utf8", "-I", os.path.abspath(__file__), "sync"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True, **kw)
        bg_note = " (hc fleet sync running in background)"
    return f"[omo-native /orchestrator instant-applied] {res.get('message')}: planner=`{pair['planner']}`, executor=`{pair['executor']}`, strategy=`{res.get('strategy')}`{bg_note}. Confirm in 1 concise line without calling extra tools."


def run_cli(argv: List[str]) -> int:
    """Entrypoint for `agy-omo orch` / `agy-omo orchestrator`."""
    as_json, no_fleet = "--json" in argv, ("--no-fleet" in argv or "--local-only" in argv)
    clean = [a for a in argv if a not in ("--json", "--fleet", "--no-fleet", "--local-only")]
    if not clean and not as_json and sys.stdin.isatty() and sys.stdout.isatty():
        return run_interactive(no_fleet=no_fleet)
    res = execute_action(argv)
    print(json.dumps(res, indent=2, ensure_ascii=False)) if as_json else _print_human(res)
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(run_cli(sys.argv[1:]))
