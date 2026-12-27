#!/usr/bin/env python3
"""Short `agy-omo <subcommand>` aliases for OmO bundled and native helpers.

Keeps Antigravity CLI Active Tasks concise (e.g. `agy-omo gh ...`,
`agy-omo gh eval`, `agy-omo browser ...`, `agy-omo loop ...`) instead of
inlining multi-line `bun -e` imports or long `~/.gemini/...` paths.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
from typing import Dict, Final, List, Optional, Tuple

_SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import omo_paths  # noqa: E402

SHORTCUT_NAMES: Final[frozenset[str]] = frozenset({
    "gh",
    "github",
    "browser",
    "bsk",
    "sessions",
    "loop",
    "ulw",
    "ledger",
    "dag",
    "palace",
    "sync",
    "reload",
    "fleet",
    "unpublished",
    "query",
    "memory",
    "init-deep",
    "fap",
    "omo-skills",
    "omo-isolated",
    "orchestrator",
    "orch",
    "gui",
    "logs",
    "conflicts",
    "restore",
    "report-issue",
    "dispatch-issue",
})

PY_SCRIPT_MAP: Final[Dict[str, str]] = {
    "loop": "ulw_loop.py",
    "ulw": "ulw_loop.py",
    "ledger": "omo_ledger.py",
    "dag": "dag_store.py",
    "palace": "palace_diff_render.py",
    "sync": "omo_sync.py",
    "reload": "hot_reload_lanes.py",
    "fleet": "deploy_hc_fleet.py",
    "init-deep": "init_deep_advisor.py",
    "omo-skills": "omo_skills_installer.py",
    "omo-isolated": "omo_child_guard.py",
    "orchestrator": "orchestrator_ctl.py",
    "orch": "orchestrator_ctl.py",
    "gui": "gui_hub_ctl.py",
    "logs": "fleet_log_collector.py",
    "conflicts": "install_conflicts.py",
    "restore": "install_backup.py",
    "report-issue": "issue_reporter.py",
    "dispatch-issue": "maintainer_dispatch.py",
}

_GH_EVAL_RUNNER: Final[str] = (
    'const { client, surface, createClient } = await import(process.env.OMO_GH_SDK);'
    'const AsyncFn = Object.getPrototypeOf(async function () {}).constructor;'
    'const fn = new AsyncFn("client", "surface", "createClient", process.env.OMO_GH_CODE);'
    'const res = await fn(client, surface, createClient);'
    'if (res !== undefined) console.log(typeof res === "string" ? res : JSON.stringify(res, null, 2));'
)

_FAP_EVAL_RUNNER: Final[str] = (
    'const sdk = await import(process.env.OMO_FAP_SDK);'
    'const { connect, brief, REPORT_SCHEMA, parseReport, op_list, harness, eventLine, LEVELS, PRESETS } = sdk;'
    'const AsyncFn = Object.getPrototypeOf(async function () {}).constructor;'
    'const fn = new AsyncFn("sdk", "connect", "brief", "REPORT_SCHEMA", "parseReport", "op_list", "harness", "eventLine", "LEVELS", "PRESETS", process.env.OMO_FAP_CODE);'
    'const res = await fn(sdk, connect, brief, REPORT_SCHEMA, parseReport, op_list, harness, eventLine, LEVELS, PRESETS);'
    'if (res !== undefined) console.log(typeof res === "string" ? res : JSON.stringify(res, null, 2));'
)


def _err(msg: str, rc: int = 1) -> int:
    sys.stderr.write(f"[agy-omo] ERROR: {msg}\n")
    return rc


def _find_bun() -> Optional[str]:
    return omo_paths.find_bun()


def _find_omo_ai_root() -> Optional[str]:
    root, method = omo_paths.resolve_omo_install()
    return root if method != "missing" else None


def _find_omowright_run(script_dir: str) -> Optional[str]:
    home = os.path.expanduser("~")
    candidates = (
        os.path.join(home, ".gemini", "config", "plugins", "omo-bundle", "scripts", "omowright_run.mjs"),
        os.path.join(os.path.dirname(os.path.dirname(script_dir)), "omo-bundle", "scripts", "omowright_run.mjs"),
    )
    return next((c for c in candidates if os.path.isfile(c)), None)


def _read_eval_code(args: List[str], usage: str) -> Tuple[str, int]:
    code = ""
    if args and args[0] == "-f":
        if len(args) < 2 or not args[1].strip():
            return "", _err(usage, rc=2)
        try:
            with open(args[1], encoding="utf-8") as f:
                code = f.read()
        except OSError as exc:
            return "", _err(f"Failed to read {args[1]}: {exc}")
    elif len(args) == 1 and args[0] != "-":
        code = args[0]
    elif args and args[0] != "-":
        return "", _err(usage, rc=2)
    elif not sys.stdin.isatty():
        code = sys.stdin.read()
    if not code.strip():
        return "", _err(usage, rc=2)
    return code, 0


def _run_gh_eval(bun: str, omo_root: str, args: List[str]) -> int:
    sdk_ts = os.path.join(omo_root, "plugin", "skills", "github", "scripts", "sdk.ts")
    if not os.path.isfile(sdk_ts):
        return _err(f"OmO GitHub SDK not found at {sdk_ts}.")
    code, rc = _read_eval_code(args, "Usage: agy-omo gh eval [-f <script.ts> | <code> | < stdin]")
    if rc != 0:
        return rc
    env = omo_paths.extended_env()
    env["OMO_AI_ROOT"] = omo_root
    env["OMO_GH_SDK"] = Path(sdk_ts).resolve().as_uri()
    env["OMO_GH_CODE"] = code
    return subprocess.call([bun, "-e", _GH_EVAL_RUNNER], env=env)


def _run_fap_eval(bun: str, fap_root: str, args: List[str]) -> int:
    sdk_ts = os.path.join(fap_root, "scripts", "sdk.ts")
    if not os.path.isfile(sdk_ts):
        return _err(f"FAP SDK not found at {sdk_ts}.")
    code, rc = _read_eval_code(args, "Usage: agy-omo fap eval [-f <script.ts> | <code> | < stdin]")
    if rc != 0:
        return rc
    env = omo_paths.extended_env()
    env["OMO_FAP_SDK"] = Path(sdk_ts).resolve().as_uri()
    env["OMO_FAP_CODE"] = code
    return subprocess.call([bun, "-e", _FAP_EVAL_RUNNER], env=env)


def _dispatch_fap(rest: List[str], script_dir: str) -> int:
    if rest and rest[0] in ("status", "install", "update"):
        return _run_py(os.path.join(script_dir, "fap_installer.py"), rest, "fap")
    if script_dir not in sys.path:
        sys.path.insert(0, script_dir)
    import fap_installer

    if not fap_installer.is_local_fap_supported():
        return _err(f"{fap_installer.platform_unsupported_reason()} Run `agy-omo fap status` for details.")
    bun = _find_bun() or fap_installer.find_bun()
    if not bun:
        return _err("`bun` binary not found on PATH or ~/.bun/bin.")
    fap_root = fap_installer.find_fap_drivers_root()
    if not fap_root:
        return _err("`fap-drivers` not found. Run: agy-omo fap install")
    bun_ver = fap_installer._read_bun_version(bun)
    if not omo_paths.bun_meets_min(bun_ver, fap_installer.BUN_MIN_VERSION):
        return _err(fap_installer.bun_unsupported_reason(bun_ver))
    if rest and rest[0] == "eval":
        return _run_fap_eval(bun, fap_root, rest[1:])
    cli_ts = os.path.join(fap_root, "scripts", "cli.ts")
    if not os.path.isfile(cli_ts):
        return _err(f"FAP CLI not found at {cli_ts}.")
    return subprocess.call([bun, cli_ts, *rest], env=omo_paths.extended_env())


def _run_py(target: str, rest: List[str], label: str) -> int:
    if not os.path.isfile(target):
        return _err(f"{label} script not found at {target}.")
    return subprocess.call([sys.executable, "-X", "utf8", "-I", target, *rest])


def dispatch_shortcut(cmd: str, rest: List[str], script_dir: str) -> int:
    """Execute a short `agy-omo <subcommand>` wrapper cleanly."""
    key = (cmd or "").strip().lower()
    if key in PY_SCRIPT_MAP:
        return _run_py(os.path.join(script_dir, PY_SCRIPT_MAP[key]), rest, key)

    if key == "memory":
        home = os.path.expanduser("~")
        cands = (
            os.path.join(os.path.dirname(os.path.dirname(script_dir)), "omo-bundle", "scripts", "omo_memory_admin.py"),
            os.path.join(home, ".gemini", "config", "plugins", "omo-bundle", "scripts", "omo_memory_admin.py"),
        )
        target = next((c for c in cands if os.path.isfile(c)), cands[0])
        return _run_py(target, rest, key)

    if key == "unpublished":
        target = os.path.join(
            os.path.dirname(script_dir),
            "skills",
            "get-unpublished-changes",
            "scripts",
            "unpublished_changes.py",
        )
        return _run_py(target, rest, key)

    if key in ("browser", "bsk"):
        bun = _find_bun()
        if not bun:
            return _err("`bun` binary not found on PATH or ~/.bun/bin.")
        runner = _find_omowright_run(script_dir)
        if not runner:
            return _err("omowright_run.mjs not found in omo-bundle.")
        return subprocess.call([bun, runner, *rest], env=omo_paths.extended_env())

    if key == "fap":
        return _dispatch_fap(rest, script_dir)

    omo_root = _find_omo_ai_root()
    if not omo_root:
        return _err("`omo-ai` installation not found (checked OMO_AI_ROOT and ~/.bun global tree).")

    if key == "query":
        target = os.path.join(omo_root, "plugin", "skills", "data-scientist", "scripts", "quick-query.py")
        return _run_py(target, rest, key)

    bun = _find_bun()
    if not bun:
        return _err("`bun` binary not found on PATH or ~/.bun/bin.")

    if key in ("gh", "github"):
        if rest and rest[0] == "eval":
            return _run_gh_eval(bun, omo_root, rest[1:])
        cli_ts = os.path.join(omo_root, "plugin", "skills", "github", "scripts", "cli.ts")
        if not os.path.isfile(cli_ts):
            return _err(f"OmO GitHub CLI not found at {cli_ts}.")
        env = omo_paths.extended_env()
        env["OMO_AI_ROOT"] = omo_root
        return subprocess.call([bun, cli_ts, *rest], env=env)

    if key == "sessions":
        cli_ts = os.path.join(omo_root, "plugin", "skills", "coding-agent-sessions", "scripts", "cli.ts")
        if not os.path.isfile(cli_ts):
            return _err(f"OmO sessions CLI not found at {cli_ts}.")
        env = omo_paths.extended_env()
        env["OMO_AI_ROOT"] = omo_root
        return subprocess.call([bun, cli_ts, *rest], env=env)

    return _err(f"Unknown shortcut command: {cmd}", rc=2)
