#!/usr/bin/env python3
"""Local and `hc` fleet upgrade runner for `claude`, `codex`, and optional `omo`."""
from __future__ import annotations

import concurrent.futures
import json
import os
import shutil
import subprocess
import sys
from typing import Dict, Final, List, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import agy_omo_config  # noqa: E402
import harness_probe  # noqa: E402
import hc_fleet_transport  # noqa: E402
import omo_paths  # noqa: E402
import tool_updates  # noqa: E402


class ToolUpgradeResult(TypedDict, total=False):
    tool: str
    status: str
    method: str
    before: Optional[str]
    after: Optional[str]
    latest_upstream: Optional[str]
    output: str
    error: str


class MachineUpgradeResult(TypedDict, total=False):
    machine: str
    status: str
    os: str
    tools: Dict[str, ToolUpgradeResult]
    reason: str
    error: str


class FleetUpgradeReport(TypedDict):
    tools_requested: List[str]
    local: Dict[str, ToolUpgradeResult]
    fleet: List[MachineUpgradeResult]
    errors: List[str]


def _find_npm() -> Optional[str]:
    return harness_probe.find_binary("npm")


def _run_cmd(cmd: List[str], timeout: int = 180) -> Tuple[int, str]:
    env = harness_probe._extended_env()
    if os.name == "nt" and len(cmd) >= 2 and cmd[1] == "update":
        # Prefer Windows bsdtar (System32\tar.exe) over Git\usr\bin GNU tar during self-updates.
        sys32 = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
        sys32_norm = os.path.normcase(os.path.normpath(sys32))
        parts = [
            p for p in env.get("PATH", "").split(os.pathsep)
            if p and os.path.normcase(os.path.normpath(p)) != sys32_norm
        ]
        env["PATH"] = os.pathsep.join([sys32, *parts])
    res = subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    out = "\n".join(s for s in (res.stdout.strip(), res.stderr.strip()) if s).strip()
    return res.returncode, out[-600:] if len(out) > 600 else out


def _upgrade_commands(tool: str, method: str, bin_path: str) -> List[List[str]]:
    if tool == "claude":
        if method == "pacman":
            return [["sudo", "-n", "pacman", "-Sy", "--noconfirm", "claude-code"]]
        if method == "homebrew":
            return [["brew", "upgrade", "--cask", "claude-code"], ["brew", "upgrade", "claude-code"]]
        if method == "bun":
            bun = omo_paths.find_bun() or "bun"
            return [[bun, "add", "-g", "@anthropic-ai/claude-code@latest"]]
        if method == "npm":
            npm = _find_npm() or "npm"
            return [[npm, "install", "-g", "@anthropic-ai/claude-code@latest"]]
        return [[bin_path, "update"]]
    if tool == "omo":
        if method == "bun": return [[omo_paths.find_bun() or "bun", "add", "-g", "--trust", "omo-ai@latest"]]
        if method == "npm": return [[_find_npm() or "npm", "install", "-g", "omo-ai@latest"]]
        return [[bin_path, "update"]]
    if tool == "grok":
        return [[bin_path, "update"]]
    if tool == "gemini":
        if method == "homebrew": return [["brew", "upgrade", "gemini-cli"]]
        if method == "bun": return [[omo_paths.find_bun() or "bun", "add", "-g", "@google/gemini-cli@latest"]]
        return [[_find_npm() or "npm", "install", "-g", "@google/gemini-cli@latest"]]
    if method == "pacman":
        return [["sudo", "-n", "pacman", "-Sy", "--noconfirm", "openai-codex"]]
    if method == "homebrew":
        return [["brew", "upgrade", "--cask", "codex"], ["brew", "upgrade", "codex"]]
    if method == "bun":
        bun = omo_paths.find_bun() or "bun"
        return [[bun, "add", "-g", "@openai/codex@latest"]]
    if method == "npm":
        npm = _find_npm() or "npm"
        return [[npm, "install", "-g", "@openai/codex@latest"]]
    return [[bin_path, "update"]]


def _detect_one_tool(tool: str) -> Tuple[Optional[str], str, Optional[str]]:
    import inspect  # noqa: PLC0415

    fn = tool_updates.detect_local_tools
    local = fn((tool,)) if "tools" in inspect.signature(fn).parameters else fn()
    return local.get(tool, (None, "native", None))


def upgrade_local_tool(tool: str, offline: bool = False) -> ToolUpgradeResult:
    """Upgrade one installed & active tool (`claude`, `codex`, `omo`, `grok`, or `gemini`) locally."""
    if tool not in tool_updates.TRACKED_TOOLS:
        return {"tool": tool, "status": "error", "error": f"Unsupported tool: {tool}"}
    if tool in set(agy_omo_config.get_disabled_harnesses()):
        return {"tool": tool, "status": "disabled", "before": None, "after": None}

    before, method, bin_path = _detect_one_tool(tool)
    if not bin_path:
        return {"tool": tool, "status": "not_installed", "method": method, "before": None, "after": None}

    cmds = _upgrade_commands(tool, method, bin_path)
    rc, out = 1, ""
    try:
        for cmd in cmds:
            if not shutil.which(cmd[0], path=harness_probe._extended_env()["PATH"]) and not os.path.isfile(cmd[0]):
                out = f"command not found: {cmd[0]}"
                continue
            rc, out = _run_cmd(cmd)
            if rc == 0:
                break
    except (OSError, subprocess.SubprocessError) as exc:
        return {"tool": tool, "status": "error", "method": method, "before": before, "after": before, "error": str(exc)}

    after, _, after_bin = _detect_one_tool(tool)
    if rc != 0:
        return {
            "tool": tool,
            "status": "error",
            "method": method,
            "before": before,
            "after": after,
            "error": out or f"exit code {rc}",
        }
    if tool == "omo" and (not after_bin or not after):
        return {
            "tool": tool,
            "status": "error",
            "method": method,
            "before": before,
            "after": after,
            "error": "post-upgrade verification failed: omo binary or version missing",
        }

    status = "upgraded" if (after and before and tool_updates.is_update_available(before, after)) else "up_to_date"
    result: ToolUpgradeResult = {
        "tool": tool,
        "status": status,
        "method": method,
        "before": before,
        "after": after,
        "output": out,
    }
    if method == "pacman" and status == "up_to_date":
        upstream = tool_updates._read_cache()[1].get(tool) if offline else tool_updates.fetch_latest_versions(timeout=3.0, tools=(tool,)).get(tool)
        result["latest_upstream"] = upstream
        if upstream and after and tool_updates.is_update_available(after, upstream):
            result["status"] = "pacman_repo_behind"
    return result


def _remote_upgrade_cmd(os_kind: str, tools: List[str], offline: bool = False) -> str:
    tools_args = (" " + " ".join(tools)) if tools else ""
    off_arg = " --offline" if offline else ""
    fallback = "claude update" if "claude" in tools else "echo missing tool_updates.py >&2 && exit 1"
    if os_kind == "windows":
        script = r"%USERPROFILE%\.gemini\config\plugins\omo-native\scripts\tool_updates.py"
        return (
            f'if exist "{script}" ('
            f'python -X utf8 -I "{script}" --upgrade{tools_args}{off_arg} --local-only'
            f') else ({fallback})'
        )
    path_prefix = 'export PATH="$HOME/.local/bin:$HOME/.bun/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"; '
    script_u = '"$HOME/.gemini/config/plugins/omo-native/scripts/tool_updates.py"'
    return (
        path_prefix
        + f'if [ -f {script_u} ]; then python3 -I {script_u} --upgrade{tools_args}{off_arg} --local-only; '
        + f'else {fallback}; fi'
    )


def upgrade_remote_machine(machine_info: Dict[str, object], tools: List[str], offline: bool = False) -> MachineUpgradeResult:  # noqa: OBJECT_OK
    """Run tool upgrades on a remote `hc` machine and parse structured results."""
    name, probing = str(machine_info.get("name") or "unknown"), False
    try:
        if machine_info.get("state") != "connected":
            probing = True
            probe = hc_fleet_transport.run_hc(["exec", "--on", name, "--timeout", "15", "--", "echo", "ok"], timeout=20)
            if probe.returncode != 0:
                why = str(machine_info.get("why") or probe.stderr.decode("utf-8", errors="replace").strip())
                return {"machine": name, "status": "unreachable", "reason": why}
            probing = False
        os_kind = hc_fleet_transport.detect_os(name)
        rem_cmd = _remote_upgrade_cmd(os_kind, tools, offline=offline)
        exec_argv = ["exec", "--on", name, "--timeout", "240", "--", *(["cmd", "/c", rem_cmd] if os_kind == "windows" else ["sh", "-lc", rem_cmd])]
        res = hc_fleet_transport.run_hc(exec_argv, timeout=255)
    except (hc_fleet_transport.FleetDeployError, OSError, subprocess.SubprocessError) as exc:
        return {"machine": name, "status": "unreachable" if probing else "error", "error": str(exc)}

    stdout = res.stdout.decode("utf-8", errors="replace").strip()
    stderr = res.stderr.decode("utf-8", errors="replace").strip()
    try:
        payload = json.loads(stdout) if stdout.startswith("{") else None
    except json.JSONDecodeError:
        payload = None

    if isinstance(payload, dict) and isinstance(payload.get("local"), dict):
        tool_map: Dict[str, ToolUpgradeResult] = payload["local"]
        has_err = res.returncode != 0 or any(v.get("status") == "error" for v in tool_map.values() if isinstance(v, dict))
        return {"machine": name, "status": "error" if has_err else "ok", "os": os_kind, "tools": tool_map}

    if res.returncode != 0:
        return {"machine": name, "status": "error", "os": os_kind, "error": (stderr or stdout)[-400:]}
    return {"machine": name, "status": "ok", "os": os_kind, "tools": {}}


def banner_update_lines(update_info: Dict[str, object]) -> List[str]:  # noqa: OBJECT_OK
    """Format `[agy-omo]` banner update lines for `claude`, `codex`, and `omo`."""
    lines: List[str] = []
    tools_map = update_info.get("tools")
    if isinstance(tools_map, dict):
        for tool_name in tool_updates.TRACKED_TOOLS:
            info = tools_map.get(tool_name)
            if isinstance(info, dict) and info.get("update_available"):
                lines.append(f"[agy-omo] {tool_name} update available: {info.get('installed')} -> {info.get('latest')} ({info.get('method')})\n")
    return lines


def upgrade_fleet(
    tools: List[str], include_local: bool = True, only: Optional[List[str]] = None, offline: bool = False
) -> FleetUpgradeReport:
    """Upgrade specified tools locally and across connected `hc` fleet machines."""
    wanted = [t for t in tools if t in tool_updates.TRACKED_TOOLS]
    local_wanted = wanted if wanted else list(tool_updates.check_all(force_refresh=(not offline), offline=offline)["outdated"])
    local_res: Dict[str, ToolUpgradeResult] = {}
    if include_local:
        for t in local_wanted:
            local_res[t] = upgrade_local_tool(t, **({"offline": True} if offline else {}))

    machines = hc_fleet_transport.list_machines()
    if only:
        allow = set(only)
        machines = [m for m in machines if m.get("name") in allow]

    fleet_res: List[MachineUpgradeResult] = []
    if machines:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(machines))) as pool:
            futs = [pool.submit(upgrade_remote_machine, m, wanted, offline) for m in machines]
            for fut in futs:
                fleet_res.append(fut.result())

    errors: List[str] = [f"local:{t}" for t, r in local_res.items() if r.get("status") == "error"]
    for mr in fleet_res:
        if mr.get("status") == "error":
            errors.append(f"fleet:{mr.get('machine', 'unknown')}")
    return {"tools_requested": wanted, "local": local_res, "fleet": fleet_res, "errors": errors}


def run_fleet_upgrade_orchestrated(
    wanted: List[str], only: Optional[List[str]] = None, offline: bool = False
) -> Tuple[Dict[str, object], int]:  # noqa: OBJECT_OK
    """Upgrade requested CLI tools locally and across connected `hc` fleet machines."""
    report: Dict[str, object] = dict(upgrade_fleet(wanted, include_local=True, only=only, offline=offline))  # noqa: OBJECT_OK
    errors = list(report.get("errors") or [])
    return report, (1 if errors else 0)
