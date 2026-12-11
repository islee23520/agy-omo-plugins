#!/usr/bin/env python3
"""Antigravity (`agy`) OmO-like companion CLI (`agy-omo`).

Checks `omo.dev` (`omo-ai`) prerequisites, probes usable external agents
(`codex`, `claude`, `agy` 3P Claude quota, `hc`), checks for `omo-ai` updates
on startup (prompting interactively if TTY), and launches `agy` or manages sync.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from typing import Final

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import agy_omo_config  # noqa: E402
import agy_omo_shortcuts  # noqa: E402
import external_agents as ea  # noqa: E402
import full_permissions as fp  # noqa: E402
import hook_state  # noqa: E402
import install_tree  # noqa: E402
import omo_agents_sync  # noqa: E402
import omo_harness_catalog  # noqa: E402
import omo_model_policy as mp  # noqa: E402
import omo_sync  # noqa: E402
import plugin_self_update  # noqa: E402
import todo_resume  # noqa: E402
import tool_updates  # noqa: E402

IS_WIN: Final[bool] = os.name == "nt"
AGY_SUBCOMMANDS: Final[frozenset[str]] = frozenset({
    "acp", "agent", "agents", "changelog", "conversations", "help", "install",
    "mcp", "mic-serve", "models", "plugin", "plugins", "remote-control", "update", "usage",
})
META_FLAGS: Final[frozenset[str]] = frozenset({"--version", "-v", "-h", "--help"})


def _should_default_orchestrator(args: list[str]) -> bool:
    if any(a == "--agent" or str(a).startswith("--agent=") for a in args):
        return False
    first_pos = next((a for a in args if not str(a).startswith("-")), None)
    return first_pos not in AGY_SUBCOMMANDS and not any(a in META_FLAGS for a in args)


def _print_banner(harnesses: dict[str, dict[str, object]], update_info: dict[str, object] | None = None) -> None:  # noqa: OBJECT_OK
    omo = harnesses.get("omo") or {}
    codex = harnesses.get("codex") or {}
    claude = harnesses.get("claude") or {}
    agy = harnesses.get("agy") or {}
    hc = harnesses.get("hc") or {}
    codex_models = codex.get("models")
    sol = codex_models.get("sol") if isinstance(codex_models, dict) else None
    templates = hc.get("templates")
    hc_count = len(templates) if isinstance(templates, list) else 0
    hc_state = f"{hc_count}(opt-out)" if os.environ.get("OMO_DISABLE_HC_LANES", "").strip() == "1" else f"{hc_count}(default)"

    parts = [
        f"omo.dev={omo.get('version') if omo.get('usable') else 'MISSING'}",
        f"codex={(sol or 'ready') if codex.get('usable') else 'off'}",
        f"claude={'ready' if claude.get('usable') else claude.get('reason', 'off')}",
        f"agy3p={'ready' if agy.get('usable') else 'off'}",
        f"hc={hc_state if hc.get('usable') else 'off'}",
    ]
    sys.stderr.write("[agy-omo] " + " | ".join(parts) + "\n")
    if update_info:
        import tool_updates_fleet

        for line in tool_updates_fleet.banner_update_lines(update_info):
            sys.stderr.write(line)


def _check_update(timeout: float = 2.0) -> dict[str, object]:  # noqa: OBJECT_OK
    rep = tool_updates.check_all(timeout=timeout)
    omo_entry = rep["tools"].get("omo-ai") or {}
    return {"installed": omo_entry.get("installed"), "latest": omo_entry.get("latest"), "update_available": bool(omo_entry.get("update_available")), "tools": rep["tools"], "outdated": rep["outdated"]}


def cmd_start(extra_args: list[str], no_update_check: bool = False, auto_update: bool = False, safe: bool = False, no_auto_resume: bool = False) -> int:
    """Check readiness and launch `agy`."""
    harnesses = ea.probe_harnesses(live_check=False)
    if not (harnesses.get("omo") or {}).get("usable"):
        sys.stderr.write(
            "[agy-omo] WARNING: `omo.dev` (`omo-ai`) is not installed. "
            "Install it with `bun add -g omo-ai` so bundled skills, MCPs, and engines work.\n"
        )

    upd = None if no_update_check else _check_update(timeout=2.0)
    if not no_update_check:
        plugin_self_update.maybe_auto_update_on_launch(timeout=2.0)
    _print_banner(harnesses, upd)

    if upd and upd.get("update_available"):
        do_upgrade = auto_update
        if not do_upgrade and sys.stdin.isatty() and sys.stderr.isatty():
            try:
                ans = input(f"[agy-omo] Update omo-ai {upd['installed']} -> {upd['latest']} now? [y/N]: ").strip().lower()
                do_upgrade = ans in ("y", "yes")
            except EOFError:
                do_upgrade = False
        if do_upgrade:
            out = omo_sync.run_upgrade()
            audit = out.get("audit")
            status = audit.get("status") if isinstance(audit, dict) else None
            sys.stderr.write(f"[agy-omo] Upgraded omo-ai to {out.get('upgraded_to')} (status={status}).\n")
            if ea.find_binary("hc"):
                install_tree.run_auto_fleet_deploy(os.path.join(SCRIPT_DIR, "deploy_hc_fleet.py"), upgrade_omo=True)

    agy_info = harnesses.get("agy") or {}
    agy_bin = agy_info.get("path") if isinstance(agy_info.get("path"), str) else ea.find_binary("agy")
    if not agy_bin:
        sys.stderr.write("[agy-omo] ERROR: `agy` CLI not found on PATH.\n")
        return 1

    launch_args = [a for a in extra_args if a != "--no-auto-resume"]
    if not no_auto_resume and "--no-auto-resume" not in extra_args:
        rp = todo_resume.resolve_auto_resume_prompt(launch_args, os.getcwd())
        if rp:
            launch_args = [*launch_args, "-i", rp]
            sys.stderr.write("[agy-omo] Auto-resuming interrupted session tasks via `-i`.\n")
    if _should_default_orchestrator(launch_args) and not any(a == "--model" or str(a).startswith("--model=") for a in launch_args):
        launch_args = ["--model", agy_omo_config.get_orchestrator_model() or fp.DEFAULT_ORCHESTRATOR_MODEL_ID, *launch_args]
    if not safe and fp.is_full_permissions_enabled("agy", default=True):
        if "--dangerously-skip-permissions" not in launch_args and "--sandbox" not in launch_args:
            launch_args = ["--dangerously-skip-permissions", *launch_args]

    cmd = [agy_bin, *launch_args]
    if not IS_WIN:
        os.execv(agy_bin, cmd)
    return subprocess.call(cmd)


def cmd_config(target: str = "status", value: str | None = None, fleet: bool | None = None) -> int:
    """Inspect or configure `~/.omo/omo.jsonc` Astra delegation policy (`open` | `off`)."""
    raw_val = (value or "").strip().lower()
    if (target or "status").strip().lower() == "astra" and (raw_val in mp.VALID_ASTRA_MODES or raw_val in mp.ASTRA_MODE_ALIASES):
        policy = mp.set_astra_mode(raw_val)
        out: dict[str, object] = {"ok": True, "policy": policy, "routing": ea.routing_table()}  # noqa: OBJECT_OK
        use_fleet = bool(ea.find_binary("hc") and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1") if fleet is None else fleet
        if use_fleet:
            import hc_fleet_config
            import hc_fleet_transport
            import hot_reload_lanes

            out["fleet_config_sync"] = [{"machine": str(m["name"]), "synced": hc_fleet_config.sync_omo_jsonc_remote(str(m["name"]))} for m in hc_fleet_transport.list_machines() if m.get("name") and m.get("state") == "connected"]
            out["hot_reload_lanes"] = hot_reload_lanes.hot_reload_lanes()
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0
    print(json.dumps({"ok": True, "policy": mp.get_astra_policy(), "routing": ea.routing_table()}, indent=2, ensure_ascii=False))
    return 0


def cmd_status() -> int:
    """Print `omo-ai` sync state, local agent readiness, model policy, and OmO routing."""
    out = {"omo_sync": omo_sync.run_check(offline=False), "tool_updates": tool_updates.check_all(timeout=2.0), "harnesses": ea.probe_harnesses(live_check=False), "hc_orchestration": ea.hc_lanes.hc_orchestration_status(ea.find_binary("hc")), "model_policy": mp.get_astra_policy(), "routing": ea.routing_table()}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


def cmd_probe(live: bool = False, clear_cd: bool = False) -> int:
    """Print local harness readiness probe results."""
    if clear_cd:
        ea.clear_cooldown()
    print(json.dumps({"ok": True, "harnesses": ea.probe_harnesses(live_check=live)}, indent=2, ensure_ascii=False))
    return 0


def cmd_route(category: str | None = None) -> int:
    """Resolve and print OmO 5.1.99 category routing."""
    res = ea.resolve_route(category=category, fallback="cross") if category else {"ok": True, "routes": ea.routing_table()}
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def cmd_harness() -> int:
    """Print full OmO 5.1.99 harness classification and native agent parity audit."""
    cat, aud = omo_harness_catalog.build_catalog(), omo_agents_sync.audit_agents()
    out = {"ok": bool(cat.get("ok") and aud.get("ok")), "catalog": cat, "agents_audit": aud}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out["ok"] else 1


def cmd_sync_agents() -> int:
    """Compile and synchronize all OmO 5.1.99 native agents into `omo-native/agents`."""
    res = omo_agents_sync.sync_agents()
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def cmd_update(fleet: bool | None = None, pull_repo: bool = False) -> int:
    """Upgrade `omo-ai` and synchronize local plugins (auto-deploying to `hc` fleet by default)."""
    if pull_repo:
        plugin_self_update.run_self_update(fleet=False)
    out: dict[str, object] = {"local": omo_sync.run_upgrade()}  # noqa: OBJECT_OK
    use_fleet = bool(ea.find_binary("hc")) if fleet is None else fleet
    if use_fleet:
        fd = install_tree.run_auto_fleet_deploy(os.path.join(SCRIPT_DIR, "deploy_hc_fleet.py"), upgrade_omo=True)
        out["fleet_deploy"] = fd
        if fd.get("ran") and fd.get("returncode") != 0:
            print(json.dumps(out, indent=2, ensure_ascii=False))
            return 1
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


def _run_start_cmd(args: argparse.Namespace, rest: list[str]) -> int:
    extra = list(rest)
    has_model = "--model" in extra or any(str(a).startswith("--model=") for a in extra)
    if getattr(args, "carbon", False) and not has_model:
        extra, has_model = ["--model", agy_omo_config.get_orchestrator_model("daily-heavy") or fp.CARBON_ORCHESTRATOR_MODEL_ID, *extra], True
    if getattr(args, "omo_agent", False):
        sys.stderr.write("[agy-omo] Note: native agy harness already enables all OmO enhancements without `--agent omo`.\n")
        if not has_model:
            extra = ["--model", agy_omo_config.get_orchestrator_model() or fp.DEFAULT_ORCHESTRATOR_MODEL_ID, *extra]
    start_kw = {"no_update_check": getattr(args, "no_update_check", False), "auto_update": getattr(args, "auto_update", False)}
    for flag in ("safe", "no_auto_resume"):
        if getattr(args, flag, False):
            start_kw[flag] = True
    return cmd_start(extra, **start_kw)


def _cmd_statusline(rest: list[str]) -> int:
    """Interactive statusline quota controller (`agy-omo statusline` / `agy-omo sl`)."""
    repo_sl = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(SCRIPT_DIR))), "statusline")
    for cand in (os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli"), repo_sl):
        if os.path.isfile(os.path.join(cand, "statusline_ctl.py")):
            if cand not in sys.path:
                sys.path.insert(0, cand)
            import statusline_ctl  # noqa: PLC0415

            return statusline_ctl.run_cli(rest)
    sys.stderr.write("[agy-omo] ERROR: statusline_ctl.py not found.\n")
    return 1


def main() -> int:
    hook_state.configure_stdio()
    argv = sys.argv[1:]
    if argv and argv[0] in agy_omo_shortcuts.SHORTCUT_NAMES:
        return agy_omo_shortcuts.dispatch_shortcut(argv[0], argv[1:], SCRIPT_DIR)
    if argv and argv[0] in ("statusline", "sl"):
        return _cmd_statusline(argv[1:])
    if len(argv) >= 2 and argv[0] == "config" and argv[1] in ("statusline", "sl", "agy"):
        return agy_omo_config.run_cli(argv[2:]) if argv[1] == "agy" else _cmd_statusline(argv[2:])
    known = {"start", "status", "statusline", "sl", "doctor", "probe", "route", "config", "harness", "sync-agents", "update", "-h", "--help"}
    start_flags = ("--no-update-check", "--auto-update", "--omo", "--omo-orchestrator", "--carbon", "--safe", "--no-auto-resume")
    if not argv or (argv[0] not in known and argv[0] not in start_flags):
        return cmd_start(argv)
    if argv[0] in start_flags:
        argv = ["start", *argv]

    parser = argparse.ArgumentParser(prog="agy-omo", description="Antigravity (agy) OmO-like companion CLI.")
    sub = parser.add_subparsers(dest="cmd")
    p_start = sub.add_parser("start", help="Check omo.dev/agents and launch agy (default).")
    for fl in ("--no-update-check", "--auto-update", "--carbon", "--safe", "--no-auto-resume"):
        p_start.add_argument(fl, action="store_true")
    p_start.add_argument("--omo", "--omo-orchestrator", dest="omo_agent", action="store_true", help="Legacy compatibility alias.")
    for name in ("status", "statusline", "doctor", "harness", "sync-agents"):
        sub.add_parser(name)
    p_probe = sub.add_parser("probe", help="Probe usable harnesses (codex, claude, agy 3P Claude, hc, omo.dev).")
    p_probe.add_argument("--live", action="store_true")
    p_probe.add_argument("--clear-cooldown", action="store_true")
    p_route = sub.add_parser("route", help="Show host-resolved OmO category routing.")
    p_route.add_argument("--category", default=None)
    p_cfg = sub.add_parser("config", help="Inspect or toggle `~/.omo/omo.jsonc` Astra policy (`astra open|off|status`).")
    p_cfg.add_argument("target", nargs="?", default="status", choices=["status", "astra"])
    p_cfg.add_argument("value", nargs="?", default="status", choices=["status", "open", "off", "restrained"])
    p_cfg.add_argument("--fleet", action="store_true")
    p_cfg.add_argument("--no-fleet", "--local-only", dest="no_fleet", action="store_true")
    p_upd = sub.add_parser("update", help="Upgrade omo-ai and sync plugins (auto-deploys to hc fleet by default).")
    for fl, kw in (("--fleet", {}), ("--no-fleet", {"dest": "no_fleet"}), ("--repo", {})):
        p_upd.add_argument(fl, **({"action": "store_true", **kw}))
    p_upd.add_argument("--local-only", dest="no_fleet", action="store_true")

    args, rest = parser.parse_known_args(argv)
    if args.cmd in (None, "start"):
        return _run_start_cmd(args, rest)
    dispatch = {
        "status": cmd_status,
        "doctor": lambda: subprocess.call([sys.executable, "-I", os.path.join(SCRIPT_DIR, "doctor.py")]),
        "probe": lambda: cmd_probe(live=args.live, clear_cd=args.clear_cooldown),
        "route": lambda: cmd_route(category=args.category),
        "config": lambda: cmd_config(target=args.target, value=args.value, fleet=(False if args.no_fleet else (True if args.fleet else None))),
        "harness": cmd_harness,
        "sync-agents": cmd_sync_agents,
        "update": lambda: cmd_update(fleet=(False if args.no_fleet else (True if args.fleet else None)), pull_repo=args.repo),
    }
    return dispatch[args.cmd]() if args.cmd in dispatch else 1


if __name__ == "__main__":
    sys.exit(main())
