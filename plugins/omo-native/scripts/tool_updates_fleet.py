#!/usr/bin/env python3
"""Local and `hc` fleet upgrade runner for `omo-ai`, `claude`, and `codex`."""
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

import harness_probe  # noqa: E402
import hc_fleet_transport  # noqa: E402
import omo_sync  # noqa: E402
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
            bun = omo_sync.find_bun() or "bun"
            return [[bun, "add", "-g", "@anthropic-ai/claude-code@latest"]]
        if method == "npm":
            npm = _find_npm() or "npm"
            return [[npm, "install", "-g", "@anthropic-ai/claude-code@latest"]]
        return [[bin_path, "update"]]
    if method == "pacman":
        return [["sudo", "-n", "pacman", "-Sy", "--noconfirm", "openai-codex"]]
    if method == "homebrew":
        return [["brew", "upgrade", "--cask", "codex"], ["brew", "upgrade", "codex"]]
    if method == "bun":
        bun = omo_sync.find_bun() or "bun"
        return [[bun, "add", "-g", "@openai/codex@latest"]]
    if method == "npm":
        npm = _find_npm() or "npm"
        return [[npm, "install", "-g", "@openai/codex@latest"]]
    return [[bin_path, "update"]]


def _upgrade_omo_local() -> ToolUpgradeResult:
    before = omo_sync.get_installed_omo_version()
    try:
        res = omo_sync.run_upgrade()
        after = res.get("upgraded_to")
        after_s = after if isinstance(after, str) else omo_sync.get_installed_omo_version()
        status = "upgraded" if before != after_s and res.get("upgrade_ran") else "up_to_date"
        return {"tool": "omo-ai", "status": status, "method": "bun", "before": before, "after": after_s}
    except (omo_sync.OmoSyncError, OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"tool": "omo-ai", "status": "error", "method": "bun", "before": before, "after": before, "error": str(exc)}


def upgrade_local_tool(tool: str) -> ToolUpgradeResult:
    """Upgrade one tool (`omo-ai`, `claude`, or `codex`) on the local host."""
    if tool == "omo-ai":
        return _upgrade_omo_local()
    if tool not in ("claude", "codex"):
        return {"tool": tool, "status": "error", "error": f"Unsupported tool: {tool}"}

    local = tool_updates.detect_local_tools()
    before, method, bin_path = local[tool]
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

    after, _, _ = tool_updates.detect_local_tools()[tool]
    if rc != 0:
        return {
            "tool": tool,
            "status": "error",
            "method": method,
            "before": before,
            "after": after,
            "error": out or f"exit code {rc}",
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
        upstream = tool_updates.fetch_latest_versions(timeout=3.0).get(tool)
        result["latest_upstream"] = upstream
        if upstream and after and tool_updates.is_update_available(after, upstream):
            result["status"] = "pacman_repo_behind"
    return result


def _remote_upgrade_cmd(os_kind: str, tools: List[str]) -> str:
    tools_args = " ".join(tools)
    fallback = "claude update" if "claude" in tools else "echo missing tool_updates.py >&2 && exit 1"
    if os_kind == "windows":
        script = r"%USERPROFILE%\.gemini\config\plugins\omo-native\scripts\tool_updates.py"
        return (
            f'if exist "{script}" ('
            f'python -X utf8 -I "{script}" --upgrade {tools_args} --local-only'
            f') else ({fallback})'
        )
    path_prefix = 'export PATH="$HOME/.local/bin:$HOME/.bun/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"; '
    script_u = '"$HOME/.gemini/config/plugins/omo-native/scripts/tool_updates.py"'
    return (
        path_prefix
        + f'if [ -f {script_u} ]; then python3 -I {script_u} --upgrade {tools_args} --local-only; '
        + f'else {fallback}; fi'
    )


def upgrade_remote_machine(machine_info: Dict[str, object], tools: List[str]) -> MachineUpgradeResult:  # noqa: OBJECT_OK
    """Run tool upgrades on a remote `hc` machine and parse structured results."""
    name = str(machine_info.get("name") or "unknown")
    if machine_info.get("state") != "connected":
        probe = hc_fleet_transport.run_hc(["exec", "--on", name, "echo ok"], timeout=15)
        if probe.returncode != 0:
            why = str(machine_info.get("why") or probe.stderr.decode("utf-8", errors="replace").strip())
            return {"machine": name, "status": "unreachable", "reason": why}

    try:
        os_kind = hc_fleet_transport.detect_os(name)
        res = hc_fleet_transport.run_hc(["exec", "--on", name, _remote_upgrade_cmd(os_kind, tools)], timeout=240)
    except (hc_fleet_transport.FleetDeployError, OSError, subprocess.SubprocessError) as exc:
        return {"machine": name, "status": "error", "error": str(exc)}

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
    """Format `[agy-omo]` banner update lines for `omo-ai`, `claude`, and `codex`."""
    lines: List[str] = []
    if update_info.get("update_available"):
        lines.append(f"[agy-omo] omo-ai update available: {update_info.get('installed')} -> {update_info.get('latest')}\n")
    tools_map = update_info.get("tools")
    if isinstance(tools_map, dict):
        for tool_name in ("claude", "codex"):
            info = tools_map.get(tool_name)
            if isinstance(info, dict) and info.get("update_available"):
                lines.append(f"[agy-omo] {tool_name} update available: {info.get('installed')} -> {info.get('latest')} ({info.get('method')})\n")
    return lines


def upgrade_fleet(
    tools: List[str], include_local: bool = True, only: Optional[List[str]] = None
) -> FleetUpgradeReport:
    """Upgrade specified tools locally and across connected `hc` fleet machines."""
    wanted = [t for t in tools if t in tool_updates.TRACKED_TOOLS]
    local_res: Dict[str, ToolUpgradeResult] = {}
    if include_local:
        for t in wanted:
            local_res[t] = upgrade_local_tool(t)

    machines = hc_fleet_transport.list_machines()
    if only:
        allow = set(only)
        machines = [m for m in machines if m.get("name") in allow]

    fleet_res: List[MachineUpgradeResult] = []
    if machines:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(machines))) as pool:
            futs = [pool.submit(upgrade_remote_machine, m, wanted) for m in machines]
            for fut in futs:
                fleet_res.append(fut.result())

    errors: List[str] = [f"local:{t}" for t, r in local_res.items() if r.get("status") == "error"]
    for mr in fleet_res:
        if mr.get("status") == "error":
            errors.append(f"fleet:{mr.get('machine', 'unknown')}")
    return {"tools_requested": wanted, "local": local_res, "fleet": fleet_res, "errors": errors}


def run_fleet_upgrade_orchestrated(
    wanted: List[str], only: Optional[List[str]] = None
) -> Tuple[Dict[str, object], int]:  # noqa: OBJECT_OK
    """Upgrade non-omo tools via `upgrade_fleet` and `omo-ai` via local + single `deploy_hc_fleet` pass."""
    import install_tree

    other = [t for t in wanted if t != "omo-ai"]
    report: Dict[str, object] = (  # noqa: OBJECT_OK
        dict(upgrade_fleet(other, include_local=True, only=only))
        if other
        else {"tools_requested": list(wanted), "local": {}, "fleet": [], "errors": []}
    )
    errors = list(report.get("errors") or [])
    if "omo-ai" in wanted:
        local_map = dict(report.get("local") or {})
        local_omo = upgrade_local_tool("omo-ai")
        local_map["omo-ai"] = local_omo
        report["local"] = local_map
        report["tools_requested"] = list(wanted)
        if local_omo.get("status") == "error":
            errors.append("local:omo-ai")
        fd = install_tree.run_auto_fleet_deploy(os.path.join(SCRIPT_DIR, "deploy_hc_fleet.py"), upgrade_omo=True, only=only)
        report["fleet_deploy"] = fd
        if fd.get("ran") and fd.get("returncode") != 0:
            errors.append("fleet_deploy")
    report["errors"] = errors
    return report, (1 if errors else 0)
