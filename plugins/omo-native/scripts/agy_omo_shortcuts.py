#!/usr/bin/env python3
"""Short `agy-omo <subcommand>` standalone aliases for native helpers.

Keeps Antigravity CLI Active Tasks concise (e.g. `agy-omo gh ...`,
`agy-omo query ...`, `agy-omo browser ...`, `agy-omo lsp ...`,
`agy-omo desktop ...`, `agy-omo loop ...`) with zero external runtime
coupling.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Dict, Final, List, Optional, Tuple

_SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import omo_paths  # noqa: E402

IS_WIN: Final[bool] = os.name == "nt"

PY_SCRIPT_MAP: Final[Dict[str, str]] = {
    "gh": "gh_shortcut.py",
    "github": "gh_shortcut.py",
    "query": "query_shortcut.py",
    "sessions": "sessions_cli.py",
    "lsp": "lsp_installer.py",
    "desktop": "engine_installer.py",
    "loop": "ulw_loop.py",
    "ulw": "ulw_loop.py",
    "ledger": "omo_ledger.py",
    "dag": "dag_store.py",
    "palace": "palace_diff_render.py",
    "reload": "hot_reload_lanes.py",
    "fleet": "deploy_hc_fleet.py",
    "lanes": "hc_lifecycle.py",
    "init-deep": "init_deep_advisor.py",
    "omo": "omo_installer.py",
    "upstream": "omo_upstream_adapter.py",
    "omo-skills": "omo_skills_installer.py",
    "orchestrator": "orchestrator_ctl.py",
    "orch": "orchestrator_ctl.py",
    "metrics": "orchestrator_metrics.py",
    "bench": "orchestrator_metrics.py",
    "gui": "gui_hub_ctl.py",
    "logs": "fleet_log_collector.py",
    "conflicts": "install_conflicts.py",
    "restore": "install_backup.py",
    "report-issue": "issue_reporter.py",
    "dispatch-issue": "maintainer_dispatch.py",
    "permissions": "macos_permissions.py",
    "trust": "full_permissions.py",
    "render": "agy_render_policy.py",
    "context": "context_efficiency.py",
    "compact": "compact_ctl.py",
    "capabilities": "runtime_capability_discovery.py",
    "caps": "runtime_capability_discovery.py",
    "wt-prune": "worktree_hygiene.py",
    "worktree": "worktree_hygiene.py",
    "self-update": "plugin_update_ctl.py",
    "auto-update": "plugin_update_ctl.py",
    "harnesses": "fleet_harness_ctl.py",
    "auth": "fleet_harness_ctl.py",
}

SHORTCUT_NAMES: Final[frozenset[str]] = frozenset(PY_SCRIPT_MAP.keys()) | frozenset({
    "browser",
    "bsk",
    "fap",
    "memory",
    "unpublished",
})

_FAP_EVAL_RUNNER: Final[str] = (
    'const sdk = await import(process.env.OMO_FAP_SDK);'
    'const { connect, brief, REPORT_SCHEMA, parseReport, op_list, harness, eventLine, LEVELS, PRESETS } = sdk;'
    'const AsyncFn = Object.getPrototypeOf(async function () {}).constructor;'
    'const fn = new AsyncFn("sdk", "connect", "brief", "REPORT_SCHEMA", "parseReport", "op_list", "harness", "eventLine", "LEVELS", "PRESETS", process.env.OMO_FAP_CODE);'
    'const res = await fn(sdk, connect, brief, REPORT_SCHEMA, parseReport, op_list, harness, eventLine, LEVELS, PRESETS);'
    'if (res !== undefined) console.log(typeof res === "string" ? res : JSON.stringify(res, null, 2));'
)

_BSK_INSTALL_GUIDE: Final[str] = (
    "Install official MIT BrowserSkill (Tencent/BrowserSkill):\n"
    "  macOS/Linux: curl -fsSL https://raw.githubusercontent.com/Tencent/BrowserSkill/main/install.sh | sh\n"
    "  Windows:     irm https://raw.githubusercontent.com/Tencent/BrowserSkill/main/install.ps1 | iex\n"
    "Chrome extension setup:\n"
    "  1. Load/enable the official Tencent/BrowserSkill Chrome extension in chrome://extensions\n"
    "  2. Run `agy-omo browser doctor` to verify the `bsk` binary\n"
    "  3. Use `omo-bundle_bsk` MCP (`bsk_session`, `bsk_page`, `bsk_assist`) or native `/browser`"
)


def _err(msg: str, rc: int = 1) -> int:
    sys.stderr.write(f"[agy-omo] ERROR: {msg}\n")
    return rc


def _find_bun() -> Optional[str]:
    return omo_paths.find_bun()


def _find_bsk() -> Optional[str]:
    env_bin = os.environ.get("BSK_BIN", "").strip()
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    home = os.path.expanduser("~")
    names = ("bsk.exe", "bsk") if IS_WIN else ("bsk",)
    candidates: List[str] = []
    for name in names:
        candidates.append(os.path.join(home, ".local", "bin", name))
        if not IS_WIN:
            candidates.append(os.path.join("/opt/homebrew/bin", name))
            candidates.append(os.path.join("/usr/local/bin", name))
    for path in candidates:
        if os.path.isfile(path) and (IS_WIN or os.access(path, os.X_OK)):
            return path
    path_env = omo_paths.extended_env()["PATH"]
    for name in names:
        found = shutil.which(name, path=path_env)
        if found:
            return found
    return None


def _dispatch_browser(rest: List[str]) -> int:
    sub = rest[0].strip().lower() if rest else ""
    if sub == "eval":
        return _err(
            "Deprecated `agy-omo browser eval` script mode has been removed. "
            "Use `omo-bundle_bsk` MCP tools (`bsk_session`, `bsk_page`, `bsk_interact`, `bsk_assist`) "
            "or Antigravity native `/browser` instead.",
            rc=2,
        )
    if sub == "doctor":
        bsk = _find_bsk()
        report = {
            "ok": bool(bsk),
            "installed": bool(bsk),
            "binary": bsk,
            "repo": "Tencent/BrowserSkill",
            "license": "MIT",
            "install_hint": _BSK_INSTALL_GUIDE,
        }
        sys.stdout.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        return 0
    if sub == "install":
        sys.stdout.write(_BSK_INSTALL_GUIDE + "\n")
        return 0
    bsk = _find_bsk()
    if not bsk:
        return _err(f"BrowserSkill CLI (`bsk`) not found on PATH.\n{_BSK_INSTALL_GUIDE}", rc=1)
    return subprocess.call([bsk, *rest], env=omo_paths.extended_env())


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
        return _dispatch_browser(rest)

    if key == "fap":
        return _dispatch_fap(rest, script_dir)

    return _err(f"Unknown shortcut command: {cmd}", rc=2)
