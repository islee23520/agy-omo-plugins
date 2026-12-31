#!/usr/bin/env python3
"""Per-machine CLI install/login/update status Producer (`agy-omo harnesses`) & official fleet installer."""
from __future__ import annotations

import argparse, concurrent.futures, json, os, shutil, subprocess, sys, time  # noqa: E401
from typing import Dict, Final, List, Optional, Sequence, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path: sys.path.insert(0, SCRIPT_DIR)

import agy_omo_config as aoc  # noqa: E402
import harness_probe as hp  # noqa: E402
import harness_registry as hr  # noqa: E402
import hc_fleet_transport as hft  # noqa: E402
import hook_state  # noqa: E402
import omo_paths  # noqa: E402
import tool_updates as tu  # noqa: E402

JsonVal = Union[None, bool, int, float, str, list, dict]
JsonMap = Dict[str, JsonVal]
SCHEMA_VERSION: Final[int] = 1
HARNESS_ORDER: Final[Tuple[str, ...]] = ("agy", "codex", "claude", "omo", "grok", "gemini")
INSTALLABLE_TOOLS: Final[Tuple[str, ...]] = ("gemini", "grok", "omo", "codex", "claude")

_LOGIN_CMDS: Final[Dict[str, Tuple[List[str], List[str]]]] = {
    "agy": (["agy", "login"], ["agy", "login"]),
    "codex": (["codex", "login"], ["codex", "login", "--device-auth"]),
    "claude": (["claude", "login"], ["claude", "login"]),
    "omo": (["omo", "login"], ["omo", "login"]),
    "grok": (["grok", "login"], ["grok", "login", "--device-auth"]),
    "gemini": (["gemini"], ["gemini"]),
}
_INSTALL_HINTS: Final[Dict[str, Optional[str]]] = {
    "agy": None,
    "codex": "npm install -g @openai/codex",
    "claude": "npm install -g @anthropic-ai/claude-code",
    "omo": "curl -fsSL https://get.omo.dev/install.sh | bash",
    "grok": None,
    "gemini": "npm install -g @google/gemini-cli",
}
_UPDATE_HINTS: Final[Dict[str, JsonVal]] = {
    "agy": None,
    "codex": ["codex", "update"],
    "claude": ["claude", "update"],
    "omo": ["omo", "update"],
    "grok": ["grok", "update"],
    "gemini": "npm install -g @google/gemini-cli@latest",
}


def _detect_auth_method(name: str, auth_ready: bool) -> str:
    if not auth_ready: return "none"
    e = os.environ
    if name == "codex" and (e.get("OPENAI_API_KEY") or e.get("CODEX_API_KEY")): return "api_key"
    if name == "claude" and e.get("ANTHROPIC_API_KEY"): return "api_key"
    if name == "omo" and any(str(e.get(k) or "").strip() for k in hr._OMO_AUTH_ENV): return "api_key"
    if name == "grok" and any(str(e.get(k) or "").strip() for k in hr._GROK_AUTH_ENV): return "api_key"
    if name == "gemini" and any(str(e.get(k) or "").strip() for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY")): return "api_key"
    return "oauth"


def _clean_ver(raw: object) -> Optional[str]:  # noqa: OBJECT_OK
    if not isinstance(raw, str) or not raw.strip(): return None
    return tu._extract_version_str(raw) or raw.strip()[:48]


def collect_local_status(refresh: bool = False, offline: bool = False) -> JsonMap:
    """Collect passive per-harness install/auth/update status on the current machine (zero secret reads)."""
    probed = hp.probe_harnesses(live_check=refresh)
    upd = tu.check_all(force_refresh=refresh, offline=offline)
    upd_tools = upd.get("tools") if isinstance(upd.get("tools"), dict) else {}
    disabled = set(aoc.get_disabled_harnesses())
    harnesses: Dict[str, JsonMap] = {}
    for name in HARNESS_ORDER:
        info = probed.get(name) if isinstance(probed.get(name), dict) else {}
        ue = upd_tools.get(name) if isinstance(upd_tools.get(name), dict) else {}
        installed = bool(info.get("cliInstalled") if name == "omo" else info.get("installed"))
        is_dis = name in disabled or bool(info.get("disabled"))
        auth_ready = bool(info.get("authReady")) if (installed and not is_dis) else False
        ver = ue.get("installed") or (_clean_ver(info.get("version")) if not is_dis else None)
        if installed and not is_dis and not ver and isinstance(info.get("path"), str): ver = _clean_ver(hp._probe_version(str(info["path"])))
        lat = ue.get("latest") if (installed and not is_dis) else None
        upd_avail = bool(ue.get("update_available")) if (installed and not is_dis) else False
        login_cmd, remote_login = _LOGIN_CMDS[name]
        harnesses[name] = {
            "installed": installed, "version": ver, "latest": lat, "updateAvailable": upd_avail,
            "authReady": auth_ready, "authMethod": _detect_auth_method(name, auth_ready),
            "disabled": is_dis, "usable": bool(info.get("usable")) and not is_dis,
            "reason": str(info.get("reason") or ("disabled in agy-omo.jsonc" if is_dis else ("ready" if (installed and auth_ready) else ("not installed" if not installed else "auth marker missing")))),
            "loginCommand": list(login_cmd), "remoteLoginCommand": list(remote_login),
            "updateCommand": _UPDATE_HINTS[name], "installCommand": _INSTALL_HINTS[name],
        }
    return {"machine": "local", "os": "windows" if os.name == "nt" else "unix", "state": "connected", "harnesses": harnesses}


def _probe_remote_machine_status(machine: str, state: str, refresh: bool, offline: bool) -> JsonMap:
    if state != "connected":
        return {"machine": machine, "os": "unknown", "state": state, "harnesses": {}}
    try:
        os_kind = hft.detect_os(machine)
        py_cmd = "python" if os_kind == "windows" else "python3"
        script = (
            "import json,os,sys; h=os.path.expanduser('~')\n"
            "sys.path.insert(0,os.path.join(h,'.gemini','config','plugins','omo-native','scripts'))\n"
            f"import fleet_harness_ctl as fhc; d=fhc.collect_local_status(refresh={bool(refresh)!r},offline={bool(offline)!r})\n"
            f"d['machine']={machine!r}; print(json.dumps(d,ensure_ascii=False))\n"
        )
        res = hft.run_hc(["exec", "--on", machine, "--stdin", "--timeout", "35", "--", py_cmd, "-X", "utf8", "-I", "-"], input_bytes=script.encode("utf-8"), timeout=40)
        out = res.stdout.decode("utf-8", errors="replace").strip()
        parsed = json.loads(out) if (res.returncode == 0 and out.startswith("{")) else None
        if isinstance(parsed, dict) and isinstance(parsed.get("harnesses"), dict):
            parsed["machine"], parsed["os"], parsed["state"] = machine, os_kind, "connected"
            return parsed
        err = (res.stderr or res.stdout).decode("utf-8", errors="replace").strip()[-240:]
        return {"machine": machine, "os": os_kind, "state": "error", "error": err or f"exit {res.returncode}", "harnesses": {}}
    except (hft.FleetDeployError, OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"machine": machine, "os": "unknown", "state": "error", "error": str(exc)[:240], "harnesses": {}}


def collect_fleet_status(refresh: bool = False, offline: bool = False, include_fleet: bool = False, only: Optional[Sequence[str]] = None) -> JsonMap:
    """Return `schemaVersion: 1` per-machine harness install/auth/update status for local + optional `hc` fleet."""
    only_set = {m.strip() for m in (only or ()) if m and m.strip()}
    machines_out: List[JsonMap] = []
    if not only_set or "local" in only_set:
        machines_out.append(collect_local_status(refresh=refresh, offline=offline))
    if include_fleet:
        if not hp.find_binary("hc"):
            return {"ok": False, "schemaVersion": SCHEMA_VERSION, "checkedAt": int(time.time()), "machines": machines_out, "error": "hc binary not found for --fleet status"}
        try: listed = hft.list_machines()
        except (hft.FleetDeployError, OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "schemaVersion": SCHEMA_VERSION, "checkedAt": int(time.time()), "machines": machines_out, "error": str(exc)}
        targets = [m for m in listed if m.get("name") and (not only_set or str(m["name"]) in only_set)]
        if targets:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(6, len(targets))) as pool:
                futs = [pool.submit(_probe_remote_machine_status, str(m["name"]), str(m.get("state") or "unknown"), refresh, offline) for m in targets]
                for fut in futs: machines_out.append(fut.result())
    seen_names = {str(m.get("machine") or "") for m in machines_out}
    for req_m in sorted(only_set - seen_names):
        machines_out.append({"machine": req_m, "os": "unknown", "state": "not_found", "error": "machine not found in hc fleet", "harnesses": {}})
    all_ok = bool(machines_out) and all(m.get("state") == "connected" for m in machines_out)
    return {"ok": all_ok, "schemaVersion": SCHEMA_VERSION, "checkedAt": int(time.time()), "machines": machines_out}


def _install_cmds_for(tool: str) -> List[List[str]]:
    npm, bun, brew = hp.find_binary("npm"), omo_paths.find_bun(), hp.find_binary("brew")
    if tool == "gemini":
        cmds: List[List[str]] = []
        if npm: cmds.append([npm, "install", "-g", "@google/gemini-cli@latest"])
        if bun: cmds.append([bun, "add", "-g", "@google/gemini-cli@latest"])
        if brew and sys.platform == "darwin": cmds.append([brew, "install", "gemini-cli"])
        return cmds
    if tool == "codex":
        cmds = []
        if npm: cmds.append([npm, "install", "-g", "@openai/codex@latest"])
        if brew and sys.platform == "darwin": cmds.append([brew, "install", "--cask", "codex"])
        return cmds
    if tool == "claude":
        cmds = []
        if npm: cmds.append([npm, "install", "-g", "@anthropic-ai/claude-code@latest"])
        if brew and sys.platform == "darwin": cmds.append([brew, "install", "--cask", "claude-code"])
        return cmds
    return []


def install_local_tool(tool: str) -> JsonMap:
    """Install or update one official CLI (`gemini`, `grok`, `omo`, `codex`, `claude`) on this machine."""
    norm = (tool or "").strip().lower()
    if norm not in INSTALLABLE_TOOLS:
        return {"ok": False, "tool": norm, "status": "error", "error": f"Unsupported install tool {tool!r}; choose from {INSTALLABLE_TOOLS}"}
    if norm == "omo":
        import omo_installer  # noqa: PLC0415

        res = omo_installer.install_or_update()
        return {"ok": bool(res.get("ok")), "tool": "omo", "status": str(res.get("action") or "error"), "version": res.get("after") or res.get("version"), "error": res.get("error")}
    existing = hp.find_binary(norm)
    if norm == "grok":
        if not existing:
            return {"ok": False, "tool": "grok", "status": "manual_install_required", "error": "grok CLI is not installed; install official xAI Grok CLI first, then run `grok login`."}
        res_u = subprocess.run([existing, "update"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180, env=hp._extended_env())
        ver = _clean_ver(hp._probe_version(existing))
        return {"ok": res_u.returncode == 0, "tool": "grok", "status": "updated" if res_u.returncode == 0 else "error", "version": ver, "path": existing, "error": "" if res_u.returncode == 0 else (res_u.stderr or res_u.stdout)[-300:].strip()}
    if existing:
        return {"ok": True, "tool": norm, "status": "already_installed", "version": _clean_ver(hp._probe_version(existing)), "path": existing}
    cmds = _install_cmds_for(norm)
    if not cmds:
        return {"ok": False, "tool": norm, "status": "error", "error": f"No supported package manager (npm/bun/brew) found to install {norm}."}
    last_err = ""
    for cmd in cmds:
        try:
            proc = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240, env=hp._extended_env())
            if proc.returncode == 0:
                new_bin = hp.find_binary(norm)
                if new_bin:
                    return {"ok": True, "tool": norm, "status": "installed", "version": _clean_ver(hp._probe_version(new_bin)), "path": new_bin, "loginCommand": list(_LOGIN_CMDS[norm][0])}
            last_err = (proc.stderr or proc.stdout or f"exit {proc.returncode}")[-300:].strip()
        except (OSError, subprocess.SubprocessError) as exc:
            last_err = str(exc)[:300]
    return {"ok": False, "tool": norm, "status": "error", "error": last_err or f"failed to install {norm}"}


def _install_remote_tool(machine: str, tool: str) -> JsonMap:
    try:
        os_kind = hft.detect_os(machine)
        py_cmd = "python" if os_kind == "windows" else "python3"
        script = (
            "import json,os,sys; h=os.path.expanduser('~')\n"
            "sys.path.insert(0,os.path.join(h,'.gemini','config','plugins','omo-native','scripts'))\n"
            f"import fleet_harness_ctl as fhc; d=fhc.install_local_tool({tool!r}); d['machine']={machine!r}; print(json.dumps(d,ensure_ascii=False))\n"
        )
        res = hft.run_hc(["exec", "--on", machine, "--stdin", "--timeout", "250", "--", py_cmd, "-X", "utf8", "-I", "-"], input_bytes=script.encode("utf-8"), timeout=265)
        out = res.stdout.decode("utf-8", errors="replace").strip()
        parsed = json.loads(out) if (res.returncode == 0 and out.startswith("{")) else None
        if isinstance(parsed, dict) and isinstance(parsed.get("ok"), bool) and parsed.get("tool") == tool and parsed.get("machine") == machine:
            return parsed
        return {"ok": False, "machine": machine, "tool": tool, "status": "error", "error": (res.stderr or res.stdout).decode("utf-8", errors="replace").strip()[-300:] or f"invalid receipt (exit {res.returncode})"}
    except (hft.FleetDeployError, OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"ok": False, "machine": machine, "tool": tool, "status": "error", "error": str(exc)[:300]}


def install_fleet_tool(tool: str, on_machine: Optional[str] = None, fleet: bool = False) -> JsonMap:
    """Install one official CLI locally, on a single `--on <machine>`, or across all connected `hc` machines."""
    norm = (tool or "").strip().lower()
    if norm not in INSTALLABLE_TOOLS:
        return {"ok": False, "tool": norm, "error": f"Unsupported install tool {tool!r}; choose from {INSTALLABLE_TOOLS}"}
    if on_machine and fleet:
        return {"ok": False, "tool": norm, "error": "conflicting flags: cannot combine --on and --fleet"}
    if on_machine and on_machine != "local":
        r = _install_remote_tool(on_machine, norm)
        return {"ok": r.get("ok") is True, "tool": norm, "results": [r]}
    results: List[JsonMap] = [{"machine": "local", **install_local_tool(norm)}]
    if fleet and not on_machine:
        if not hp.find_binary("hc"):
            return {"ok": False, "tool": norm, "results": results, "error": "hc binary not found for --fleet install"}
        try: machines = [str(m["name"]) for m in hft.list_machines() if m.get("name") and m.get("state") == "connected"]
        except (hft.FleetDeployError, OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "tool": norm, "results": results, "error": str(exc)}
        if machines:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(5, len(machines))) as pool:
                for fut in [pool.submit(_install_remote_tool, m, norm) for m in machines]: results.append(fut.result())
    return {"ok": all(r.get("ok") is True for r in results), "tool": norm, "results": results}


def _format_human(doc: JsonMap) -> str:
    if "machines" in doc and isinstance(doc["machines"], list):
        lines: List[str] = []
        for m in doc["machines"]:
            if not isinstance(m, dict): continue
            lines.append(f"[{m.get('machine')}] ({m.get('os')}, {m.get('state')})")
            hs = m.get("harnesses") if isinstance(m.get("harnesses"), dict) else {}
            for name in HARNESS_ORDER:
                h = hs.get(name) if isinstance(hs.get(name), dict) else {}
                st = "disabled" if h.get("disabled") else ("ready" if h.get("usable") else ("login-needed" if h.get("installed") else "not-installed"))
                upd = f" -> {h.get('latest')}" if h.get("updateAvailable") else ""
                ver = f" {h.get('version')}{upd}" if h.get("version") else ""
                lines.append(f"  - {name:6s}: {st:13s}{ver} (auth={h.get('authMethod', 'none')})")
        return "\n".join(lines) + "\n"
    return json.dumps(doc, indent=2, ensure_ascii=False) + "\n"


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for `agy-omo harnesses`."""
    hook_state.configure_stdio()
    p = argparse.ArgumentParser(prog="agy-omo harnesses", description="Inspect per-machine CLI login/update status and install official CLIs.")
    sub = p.add_subparsers(dest="cmd")
    p_st = sub.add_parser("status")
    for fl in ("--fleet", "--refresh", "--offline", "--json"): p_st.add_argument(fl, action="store_true")
    p_st.add_argument("--only", nargs="+", default=None)
    p_in = sub.add_parser("install")
    p_in.add_argument("tool", choices=list(INSTALLABLE_TOOLS))
    for fl in ("--fleet", "--json"): p_in.add_argument(fl, action="store_true")
    p_in.add_argument("--on", default=None)
    args = p.parse_args(argv)
    cmd = args.cmd or "status"
    doc = collect_fleet_status(refresh=bool(getattr(args, "refresh", False)), offline=bool(getattr(args, "offline", False)), include_fleet=bool(getattr(args, "fleet", False)), only=getattr(args, "only", None)) if cmd == "status" else install_fleet_tool(args.tool, on_machine=args.on, fleet=bool(args.fleet))
    print(json.dumps(doc, indent=2, ensure_ascii=False)) if bool(getattr(args, "json", False)) else sys.stdout.write(_format_human(doc))
    return 0 if doc.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
