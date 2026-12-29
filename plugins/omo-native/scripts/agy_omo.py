#!/usr/bin/env python3
"""Antigravity (`agy`) standalone companion CLI (`agy-omo`).

Probes usable external agents (`codex`, `claude`, `agy` 3P Claude quota, `hc`),
checks for CLI tool updates on startup, and launches `agy` or manages plugins.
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

import agent_frontmatter  # noqa: E402
import agy_omo_config  # noqa: E402
import agy_omo_shortcuts  # noqa: E402
import external_agents as ea  # noqa: E402
import full_permissions as fp  # noqa: E402
import hook_state  # noqa: E402
import install_tree  # noqa: E402
import omo_harness_catalog  # noqa: E402
import plugin_self_update  # noqa: E402
import todo_resume  # noqa: E402
import tool_updates  # noqa: E402

IS_WIN: Final[bool] = os.name == "nt"
AGY_SUBCOMMANDS: Final[frozenset[str]] = frozenset({
    "acp", "agent", "agents", "agentview", "changelog", "conversations", "help", "install",
    "login", "logout", "mcp", "mic-serve", "models", "plugin", "plugins", "remote-control",
    "server", "update", "usage",
})
META_FLAGS: Final[frozenset[str]] = frozenset({"--version", "-v", "-h", "--help"})
AGY_VALUE_FLAGS: Final[frozenset[str]] = frozenset({
    "--add-dir", "--agent", "--cwd", "--dir", "--hub-port", "--model", "--profile",
    "--resume", "--session", "-m", "-p", "-r", "-C",
})


def _is_hub_mode(args: list[str]) -> bool:
    return any(str(a) == "--hub" or (str(a).startswith("--hub=") and str(a).split("=", 1)[1].strip().lower() not in ("0", "false", "no")) for a in args)


def _first_positional(args: list[str]) -> str | None:
    skip = False
    for s in (str(a) for a in args):
        if skip or s in AGY_VALUE_FLAGS:
            skip = (not skip) and (s in AGY_VALUE_FLAGS)
            continue
        if s == "--":
            return None
        if not s.startswith("-"):
            return s
    return None


def _should_default_orchestrator(args: list[str]) -> bool:
    if _is_hub_mode(args) or any(a == "--agent" or str(a).startswith("--agent=") for a in args):
        return False
    return _first_positional(args) not in AGY_SUBCOMMANDS and not any(a in META_FLAGS for a in args)


def _print_banner(harnesses: dict[str, dict[str, object]], update_info: dict[str, object] | None = None) -> None:  # noqa: OBJECT_OK
    codex, claude, agy, hc = (harnesses.get(k) or {} for k in ("codex", "claude", "agy", "hc"))
    sol = (codex.get("models") or {}).get("sol") if isinstance(codex.get("models"), dict) else None
    hc_count = len(hc.get("templates")) if isinstance(hc.get("templates"), list) else 0
    hc_state = f"{hc_count}(opt-out)" if os.environ.get("OMO_DISABLE_HC_LANES", "").strip() == "1" else f"{hc_count}(default)"
    parts = [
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
    return {"update_available": bool(rep["outdated"]), "tools": rep["tools"], "outdated": rep["outdated"]}


def cmd_start(extra_args: list[str], no_update_check: bool = False, auto_update: bool = False, safe: bool = False, no_auto_resume: bool = False) -> int:
    """Check readiness and launch `agy`."""
    _ = auto_update
    harnesses = ea.probe_harnesses(live_check=False)
    upd = None if no_update_check else _check_update(timeout=2.0)
    if not no_update_check:
        plugin_self_update.maybe_auto_update_on_launch(timeout=2.0)
    _print_banner(harnesses, upd)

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
    has_sandbox = any(str(a) == "--sandbox" or str(a).startswith("--sandbox=") for a in launch_args)
    is_non_chat_sub = _first_positional(launch_args) in AGY_SUBCOMMANDS and _first_positional(launch_args) != "models"
    if not safe and not _is_hub_mode(launch_args) and not is_non_chat_sub and fp.is_full_permissions_enabled("agy", default=True):
        if "--dangerously-skip-permissions" not in launch_args and not has_sandbox:
            launch_args = ["--dangerously-skip-permissions", *launch_args]

    cmd = [agy_bin, *launch_args]
    if not IS_WIN:
        os.execv(agy_bin, cmd)
    return subprocess.call(cmd)


def cmd_status() -> int:
    """Print local agent audit, CLI tool versions, harness readiness, and category routing."""
    out = {"agents_audit": agent_frontmatter.audit_agents_dir(), "tool_updates": tool_updates.check_all(timeout=2.0), "harnesses": ea.probe_harnesses(live_check=False), "hc_orchestration": ea.hc_lanes.hc_orchestration_status(ea.find_binary("hc")), "routing": ea.routing_table()}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


def cmd_probe(live: bool = False, clear_cd: bool = False) -> int:
    """Print local harness readiness probe results."""
    if clear_cd:
        ea.clear_cooldown()
    print(json.dumps({"ok": True, "harnesses": ea.probe_harnesses(live_check=live)}, indent=2, ensure_ascii=False))
    return 0


def cmd_route(category: str | None = None) -> int:
    """Resolve and print standalone category routing."""
    res = ea.resolve_route(category=category, fallback="cross") if category else {"ok": True, "routes": ea.routing_table()}
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


def cmd_harness() -> int:
    """Print standalone v4.0 harness classification and native agent frontmatter audit."""
    cat, aud = omo_harness_catalog.build_catalog(), agent_frontmatter.audit_agents_dir()
    out = {"ok": bool(cat.get("ok") and aud.get("ok")), "catalog": cat, "agents_audit": aud}
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out["ok"] else 1


def cmd_update(fleet: bool | None = None, pull_repo: bool = False) -> int:
    """Refresh plugin checkout (optional), check tool updates, and deploy to `hc` fleet."""
    out: dict[str, object] = {}  # noqa: OBJECT_OK
    if pull_repo:
        out["repo_update"] = plugin_self_update.run_self_update(fleet=False)
    repo_failed = pull_repo and isinstance(out.get("repo_update"), dict) and out["repo_update"].get("status") == "error"
    out["agents_audit"] = agent_frontmatter.audit_agents_dir()
    out["tool_updates"] = tool_updates.check_all(force_refresh=True, timeout=3.0)
    use_fleet = bool(ea.find_binary("hc")) if fleet is None else fleet
    if use_fleet:
        fd = install_tree.run_auto_fleet_deploy(os.path.join(SCRIPT_DIR, "deploy_hc_fleet.py"))
        out["fleet_deploy"] = fd
        if fd.get("ran") and fd.get("returncode") != 0:
            print(json.dumps(out, indent=2, ensure_ascii=False))
            return 1
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 1 if repo_failed else 0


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
    if argv and argv[0] == "config":
        if argv[1:2] in (["statusline"], ["sl"]):
            return _cmd_statusline(argv[2:])
        if argv[1:2] in (["orchestrator"], ["orch"]):
            import orchestrator_ctl  # noqa: PLC0415

            return orchestrator_ctl.run_cli(argv[2:])
        return agy_omo_config.run_cli(argv[2:] if argv[1:2] == ["agy"] else argv[1:])
    known = {"start", "status", "statusline", "sl", "doctor", "probe", "route", "harness", "update", "-h", "--help"}
    start_flags = ("--no-update-check", "--auto-update", "--omo", "--omo-orchestrator", "--carbon", "--safe", "--no-auto-resume")
    if not argv or (argv[0] not in known and argv[0] not in start_flags):
        return cmd_start(argv)
    if argv[0] in start_flags:
        argv = ["start", *argv]

    parser = argparse.ArgumentParser(prog="agy-omo", description="Antigravity (agy) standalone companion CLI.")
    sub = parser.add_subparsers(dest="cmd")
    p_start = sub.add_parser("start", help="Check agents and launch agy (default).")
    for fl in ("--no-update-check", "--auto-update", "--carbon", "--safe", "--no-auto-resume"):
        p_start.add_argument(fl, action="store_true")
    p_start.add_argument("--omo", "--omo-orchestrator", dest="omo_agent", action="store_true", help="Legacy compatibility alias.")
    for name in ("status", "statusline", "doctor", "harness"):
        sub.add_parser(name)
    p_probe = sub.add_parser("probe", help="Probe usable harnesses (codex, claude, agy 3P Claude, hc).")
    p_probe.add_argument("--live", action="store_true")
    p_probe.add_argument("--clear-cooldown", action="store_true")
    p_route = sub.add_parser("route", help="Show host-resolved category routing.")
    p_route.add_argument("--category", default=None)
    p_upd = sub.add_parser("update", help="Check tool updates and sync plugins (auto-deploys to hc fleet by default).")
    for fl, kw in (("--fleet", {}), ("--no-fleet", {"dest": "no_fleet"}), ("--repo", {})):
        p_upd.add_argument(fl, **({"action": "store_true", **kw}))
    p_upd.add_argument("--local-only", dest="no_fleet", action="store_true")

    args, rest = parser.parse_known_args(argv)
    if args.cmd in (None, "start"):
        return _run_start_cmd(args, rest)
    dispatch = {
        "status": cmd_status,
        "doctor": lambda: subprocess.call([sys.executable, "-X", "utf8", "-I", os.path.join(SCRIPT_DIR, "doctor.py"), *rest]),
        "probe": lambda: cmd_probe(live=args.live, clear_cd=args.clear_cooldown),
        "route": lambda: cmd_route(category=args.category),
        "harness": cmd_harness,
        "update": lambda: cmd_update(fleet=(False if args.no_fleet else (True if args.fleet else None)), pull_repo=args.repo),
    }
    return dispatch[args.cmd]() if args.cmd in dispatch else 1


if __name__ == "__main__":
    sys.exit(main())
