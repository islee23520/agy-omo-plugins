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

import external_agents as ea  # noqa: E402
import full_permissions as fp  # noqa: E402
import hook_state  # noqa: E402
import install_tree  # noqa: E402
import omo_agents_sync  # noqa: E402
import omo_harness_catalog  # noqa: E402
import omo_model_policy as mp  # noqa: E402
import omo_sync  # noqa: E402
import tool_updates  # noqa: E402

IS_WIN: Final[bool] = os.name == "nt"
AGY_SUBCOMMANDS: Final[frozenset[str]] = frozenset({
    "acp", "agent", "agents", "changelog", "conversations", "help", "install",
    "mcp", "mic-serve", "models", "plugin", "plugins", "remote-control", "update", "usage",
})
META_FLAGS: Final[frozenset[str]] = frozenset({"--version", "-v", "-h", "--help"})


def _should_default_orchestrator(args: list[str]) -> bool:
    for a in args:
        if a == "--agent" or str(a).startswith("--agent="):
            return False
    first_pos = next((a for a in args if not str(a).startswith("-")), None)
    if first_pos in AGY_SUBCOMMANDS:
        return False
    if any(a in META_FLAGS for a in args):
        return False
    return True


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


def cmd_start(extra_args: list[str], no_update_check: bool = False, auto_update: bool = False, safe: bool = False) -> int:
    """Check readiness and launch `agy`."""
    harnesses = ea.probe_harnesses(live_check=False)
    if not (harnesses.get("omo") or {}).get("usable"):
        sys.stderr.write(
            "[agy-omo] WARNING: `omo.dev` (`omo-ai`) is not installed. "
            "Install it with `bun add -g omo-ai` so bundled skills, MCPs, and engines work.\n"
        )

    upd = None if no_update_check else _check_update(timeout=2.0)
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

    launch_args = list(extra_args)
    if _should_default_orchestrator(launch_args):
        has_model = "--model" in launch_args or any(str(a).startswith("--model=") for a in launch_args)
        if not has_model:
            launch_args = ["--model", fp.DEFAULT_ORCHESTRATOR_MODEL_ID, *launch_args]
    if not safe and fp.is_full_permissions_enabled("agy", default=True):
        if "--dangerously-skip-permissions" not in launch_args and "--sandbox" not in launch_args:
            launch_args = ["--dangerously-skip-permissions", *launch_args]

    cmd = [agy_bin, *launch_args]
    if not IS_WIN:
        os.execv(agy_bin, cmd)
    return subprocess.call(cmd)


def cmd_config(target: str = "status", value: str | None = None, fleet: bool | None = None) -> int:
    """Inspect or configure `~/.omo/omo.jsonc` Astra delegation policy (`off` | `restrained`)."""
    t = (target or "status").strip().lower()
    if t == "astra" and value and value.strip().lower() in mp.VALID_ASTRA_MODES:
        policy = mp.set_astra_mode(value)
        out: dict[str, object] = {"ok": True, "policy": policy, "routing": ea.routing_table()}  # noqa: OBJECT_OK
        use_fleet = bool(ea.find_binary("hc") and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1") if fleet is None else fleet
        if use_fleet:
            import hc_fleet_config
            import hc_fleet_transport
            import hot_reload_lanes

            out["fleet_config_sync"] = [
                {"machine": str(m["name"]), "synced": hc_fleet_config.sync_omo_jsonc_remote(str(m["name"]))}
                for m in hc_fleet_transport.list_machines()
                if m.get("name") and m.get("state") == "connected"
            ]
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
    out = {"ok": True, "catalog": omo_harness_catalog.build_catalog(), "agents_audit": omo_agents_sync.audit_agents()}
    out["ok"] = bool(out["catalog"].get("ok") and out["agents_audit"].get("ok"))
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
        repo_dir = os.path.join(os.path.expanduser("~"), ".agy-omo")
        if os.path.isdir(os.path.join(repo_dir, ".git")):
            subprocess.run(["git", "-C", repo_dir, "pull", "--ff-only"], check=False)
            installer = os.path.join(repo_dir, "install.py")
            if os.path.isfile(installer):
                subprocess.run([sys.executable, installer, "--with-hc-templates", "--with-statusline", "--install-cli", "--with-full-permissions", "--no-fleet"], check=True)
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


def main() -> int:
    hook_state.configure_stdio()
    argv = sys.argv[1:]
    known = {"start", "status", "doctor", "probe", "route", "config", "harness", "sync-agents", "update", "-h", "--help"}
    start_flags = ("--no-update-check", "--auto-update", "--omo", "--omo-orchestrator", "--carbon", "--safe")
    if not argv or (argv[0] not in known and argv[0] not in start_flags):
        return cmd_start(argv)
    if argv[0] in start_flags:
        argv = ["start", *argv]

    parser = argparse.ArgumentParser(prog="agy-omo", description="Antigravity (agy) OmO-like companion CLI.")
    sub = parser.add_subparsers(dest="cmd")
    p_start = sub.add_parser("start", help="Check omo.dev/agents and launch agy (default).")
    p_start.add_argument("--no-update-check", action="store_true")
    p_start.add_argument("--auto-update", action="store_true")
    p_start.add_argument("--omo", "--omo-orchestrator", dest="omo_agent", action="store_true", help="Legacy compatibility alias (native agy harness already runs OmO enhancements without `--agent`).")
    p_start.add_argument("--carbon", action="store_true", help="Launch agy on Orchestrator (Carbon) frontier planner tier.")
    p_start.add_argument("--safe", action="store_true", help="Do not pass `--dangerously-skip-permissions` automatically.")
    sub.add_parser("status", help="Show omo-ai sync status, usable agents, and OmO 5.1.99 routing.")
    sub.add_parser("doctor", help="Run full omo-native doctor report.")
    p_probe = sub.add_parser("probe", help="Probe usable harnesses (codex, claude, agy 3P Claude, hc, omo.dev).")
    p_probe.add_argument("--live", action="store_true")
    p_probe.add_argument("--clear-cooldown", action="store_true")
    p_route = sub.add_parser("route", help="Show host-resolved OmO category routing.")
    p_route.add_argument("--category", default=None)
    p_cfg = sub.add_parser("config", help="Inspect or toggle `~/.omo/omo.jsonc` Astra policy (`astra off|restrained|status`).")
    p_cfg.add_argument("target", nargs="?", default="status", choices=["status", "astra"])
    p_cfg.add_argument("value", nargs="?", default="status", choices=["status", "off", "restrained"])
    p_cfg.add_argument("--fleet", action="store_true", help="Sync updated `~/.omo/omo.jsonc` across connected hc machines (default when hc is installed).")
    p_cfg.add_argument("--no-fleet", "--local-only", dest="no_fleet", action="store_true", help="Skip automatic hc fleet config sync.")
    sub.add_parser("harness", help="Show full OmO 5.1.99 subsystem classification & native agent parity audit.")
    sub.add_parser("sync-agents", help="Recompile native agy agents from installed omo-ai.")
    p_upd = sub.add_parser("update", help="Upgrade omo-ai and sync plugins (auto-deploys to hc fleet by default).")
    p_upd.add_argument("--fleet", action="store_true")
    p_upd.add_argument("--no-fleet", "--local-only", dest="no_fleet", action="store_true")
    p_upd.add_argument("--repo", action="store_true")

    args, rest = parser.parse_known_args(argv)
    if args.cmd in (None, "start"):
        extra = list(rest)
        has_model = "--model" in extra or any(str(a).startswith("--model=") for a in extra)
        if getattr(args, "carbon", False) and not has_model:
            extra = ["--model", fp.CARBON_ORCHESTRATOR_MODEL_ID, *extra]
            has_model = True
        if getattr(args, "omo_agent", False):
            sys.stderr.write("[agy-omo] Note: native agy harness already enables all OmO enhancements without `--agent omo`.\n")
            if not has_model:
                extra = ["--model", fp.DEFAULT_ORCHESTRATOR_MODEL_ID, *extra]
        start_kw = {
            "no_update_check": getattr(args, "no_update_check", False),
            "auto_update": getattr(args, "auto_update", False),
        }
        if getattr(args, "safe", False):
            start_kw["safe"] = True
        return cmd_start(extra, **start_kw)
    if args.cmd == "status":
        return cmd_status()
    if args.cmd == "doctor":
        return subprocess.call([sys.executable, "-I", os.path.join(SCRIPT_DIR, "doctor.py")])
    if args.cmd == "probe":
        return cmd_probe(live=args.live, clear_cd=args.clear_cooldown)
    if args.cmd == "route":
        return cmd_route(category=args.category)
    if args.cmd == "config":
        return cmd_config(target=args.target, value=args.value, fleet=(False if args.no_fleet else (True if args.fleet else None)))
    if args.cmd == "harness":
        return cmd_harness()
    if args.cmd == "sync-agents":
        return cmd_sync_agents()
    if args.cmd == "update":
        return cmd_update(fleet=(False if args.no_fleet else (True if args.fleet else None)), pull_repo=args.repo)
    return 1


if __name__ == "__main__":
    sys.exit(main())
