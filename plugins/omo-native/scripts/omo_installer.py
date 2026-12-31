#!/usr/bin/env python3
"""Optional OmO (`omo` CLI) status checker, opt-in installer/updater, and config toggle."""
from __future__ import annotations

import argparse, concurrent.futures, json, os, shutil, subprocess, sys, tempfile, urllib.error, urllib.request  # noqa: E401
from typing import Dict, Final, List, Mapping, Optional, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import agy_omo_config, harness_probe, hook_state, omo_config, omo_paths  # noqa: E401, E402

IS_WIN: Final[bool] = os.name == "nt"
OMO_CHANNEL_LATEST_URL: Final[str] = "https://get.omo.dev/channels/latest"
OMO_INSTALL_SH_URL: Final[str] = "https://get.omo.dev/install.sh"
OMO_INSTALL_PS1_URL: Final[str] = "https://get.omo.dev/install.ps1"
_SUCCESS_ACTIONS: Final[frozenset[str]] = frozenset({"installed", "upgraded", "up_to_date"})


def _extract_valid_semver(raw: Optional[str]) -> Optional[str]:
    if not isinstance(raw, str) or not raw.strip(): return None
    for tok in raw.strip().split():
        cand = tok.strip("(),;:")
        if omo_paths.compare_semver(cand, cand) == 0: return cand[1:] if cand[:1] in ("v", "V") else cand
    return None


def _is_newer(installed: Optional[str], latest: Optional[str]) -> bool:
    cmp_res = omo_paths.compare_semver(installed, latest)
    return cmp_res is not None and cmp_res < 0


def _parse_bool_env(name: str) -> Optional[bool]:
    raw = os.environ.get(name, "").strip().lower()
    return True if raw in ("1", "true", "yes", "on") else (False if raw in ("0", "false", "no", "off") else None)


def is_omo_install_enabled(cfg_path: Optional[str] = None, cwd: Optional[str] = None) -> bool:
    """Return True when opt-in `omo` installation is enabled via env or `agy-omo.jsonc`."""
    env_flag = _parse_bool_env("AGY_OMO_WITH_OMO")
    if env_flag is not None: return env_flag
    cfg, _ = agy_omo_config.load_agy_omo_config(path=cfg_path, cwd=cwd)
    if not isinstance(cfg, Mapping): return False
    inst = cfg.get("install")
    if isinstance(inst, Mapping) and isinstance(inst.get("with_omo"), bool): return bool(inst["with_omo"])
    omo_sec = cfg.get("omo")
    return next((bool(omo_sec[k]) for k in ("auto_install", "install", "with_omo") if isinstance(omo_sec, Mapping) and isinstance(omo_sec.get(k), bool)), False)


def resolve_setup_omo_policy(with_omo: bool = False, no_omo: bool = False, cfg_path: Optional[str] = None) -> bool:
    """Resolve effective opt-in `omo` install policy once for local setup and fleet propagation."""
    return False if no_omo else (True if with_omo else is_omo_install_enabled(cfg_path=cfg_path))


def _scoped_env(home: Optional[str]) -> Dict[str, str]:
    env = harness_probe._extended_env()
    if home is not None:
        env["HOME"] = env["USERPROFILE"] = home
        env["OMO_HOME"], env["OMO_INSTALL_DIR"], env["OMO_NO_MODIFY_PATH"] = os.path.join(home, ".omo"), os.path.join(home, ".local", "bin"), "1"
        env["BUN_INSTALL"], env["NPM_CONFIG_PREFIX"] = os.path.join(home, ".bun"), os.path.join(home, ".npm-global")
        if IS_WIN:
            env["APPDATA"], env["LOCALAPPDATA"] = os.path.join(home, "AppData", "Roaming"), os.path.join(home, "AppData", "Local")
    return env


def find_omo_binary(home: Optional[str] = None) -> Optional[str]:
    """Locate installed `omo` CLI binary on PATH or standard user bin dirs."""
    if home is not None:
        names = ("omo.exe", "omo.cmd", "omo") if IS_WIN else ("omo",)
        for d in (os.path.join(home, ".local", "bin"), os.path.join(home, ".bun", "bin"), os.path.join(home, ".npm-global", "bin")):
            for nm in names:
                cand = os.path.join(d, nm)
                if os.path.isfile(cand) and (IS_WIN or os.access(cand, os.X_OK)): return cand
        return None
    return harness_probe.find_binary("omo") or find_omo_binary(home=os.path.expanduser("~"))


def detect_omo_method(bin_path: Optional[str]) -> str:
    """Classify installed `omo` CLI package source (`native` | `bun` | `npm` | `missing`)."""
    if not bin_path: return "missing"
    low = f"{bin_path}\n{os.path.realpath(bin_path)}".lower().replace("\\", "/")
    if ".bun" in low: return "bun"
    if any(tok in low for tok in ("node_modules", "/npm/", "/.npm-global/", "nvm")): return "npm"
    return "native"


def _probe_omo_version(bin_path: str, home: Optional[str] = None) -> Optional[str]:
    try:
        res = subprocess.run([bin_path, "--version"], env=_scoped_env(home), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
    except (OSError, subprocess.SubprocessError): return None
    return _extract_valid_semver(res.stdout) if res.returncode == 0 else None


def installed_omo_version(bin_path: Optional[str] = None, home: Optional[str] = None) -> Optional[str]:
    """Return installed `omo` SemVer from a successful, scoped `omo --version` run."""
    target = bin_path or find_omo_binary(home=home)
    return _probe_omo_version(target, home=home) if target else None


def fetch_latest_version(timeout: float = 2.0) -> Optional[str]:
    """Fetch latest published `omo` CLI SemVer from official `get.omo.dev/channels/latest`."""
    if os.environ.get("OMO_SKIP_UPDATE_CHECK", "").strip() == "1": return None
    req = urllib.request.Request(OMO_CHANNEL_LATEST_URL, headers={"User-Agent": "agy-omo-plugins/4.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return _extract_valid_semver(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError): return None


def status(
    check_latest: bool = False, timeout: float = 2.0, cfg_path: Optional[str] = None, home: Optional[str] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Report current `omo` CLI installation, version, optional update availability, and opt-in setting."""
    bin_path = find_omo_binary(home=home)
    ver = installed_omo_version(bin_path=bin_path, home=home)
    latest = fetch_latest_version(timeout=timeout) if check_latest else None
    hint = (
        'powershell -ExecutionPolicy Bypass -c "irm https://get.omo.dev/install.ps1 | iex" (or: agy-omo omo install)'
        if IS_WIN else "curl -fsSL https://get.omo.dev/install.sh | bash (or: agy-omo omo install)"
    )
    return {
        "installed": bool(bin_path), "binary": bin_path, "version": ver, "latest": latest,
        "update_available": bool(ver and latest and _is_newer(ver, latest)),
        "method": detect_omo_method(bin_path), "configured_auto_install": is_omo_install_enabled(cfg_path=cfg_path),
        "install_hint": hint,
    }


def _download_text(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "agy-omo-plugins/4.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp: return resp.read().decode("utf-8", errors="replace")


def _run_cmd(cmd: List[str], env: Optional[Dict[str, str]] = None, timeout: int = 180) -> Tuple[int, str]:
    res = subprocess.run(cmd, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    out = "\n".join(s for s in (res.stdout.strip(), res.stderr.strip()) if s).strip()
    return res.returncode, out[-600:] if len(out) > 600 else out


def _fresh_install_omo(home: Optional[str] = None, timeout: int = 180) -> Tuple[int, str]:
    env = _scoped_env(home)
    script_text = _download_text(OMO_INSTALL_PS1_URL if IS_WIN else OMO_INSTALL_SH_URL, timeout=30)
    fd, tmp_path = tempfile.mkstemp(prefix="agy-omo-install-", suffix=".ps1" if IS_WIN else ".sh")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh: fh.write(script_text)
        if IS_WIN:
            ps = shutil.which("pwsh", path=env["PATH"]) or shutil.which("powershell", path=env["PATH"]) or "powershell"
            cmd = [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", tmp_path]
        else: cmd = [shutil.which("bash", path=env["PATH"]) or "/bin/bash", tmp_path]
        return _run_cmd(cmd, env=env, timeout=timeout)
    finally:
        try: os.unlink(tmp_path)
        except OSError: pass


def _maybe_adapt_upstream(home: Optional[str]) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    if home is not None: return None
    try: return __import__("omo_upstream_adapter").adapt()
    except (ImportError, OSError, ValueError): return None


def install_or_update(
    force: bool = False, timeout: int = 180, home: Optional[str] = None, cfg_path: Optional[str] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Install `omo` via official `get.omo.dev` installer if missing, or upgrade it if installed."""
    before_st = status(check_latest=not force, timeout=2.0, cfg_path=cfg_path, home=home)
    bin_path, before_ver, latest, method = (before_st.get(k) if isinstance(before_st.get(k), str) else None for k in ("binary", "version", "latest", "method"))
    pre_cmp = omo_paths.compare_semver(before_ver, latest) if (before_ver and latest) else None
    if bin_path and not force and pre_cmp is not None and pre_cmp >= 0:
        adapted_u = _maybe_adapt_upstream(home)
        return {**before_st, "ok": True, "action": "up_to_date", "before": before_ver, "after": before_ver, **({"upstream_adapt": adapted_u} if adapted_u else {})}
    try:
        if not bin_path: rc, out, attempted = *_fresh_install_omo(home=home, timeout=timeout), "install"
        else:
            cmd = ([omo_paths.find_bun() or "bun", "add", "-g", "--trust", "omo-ai@latest"] if method == "bun" else ([harness_probe.find_binary("npm") or "npm", "install", "-g", "omo-ai@latest"] if method == "npm" else [bin_path, "update"]))
            rc, out, attempted = *_run_cmd(cmd, env=_scoped_env(home), timeout=timeout), "upgrade"
    except (urllib.error.URLError, OSError, subprocess.SubprocessError) as exc:
        return {**before_st, "ok": False, "action": "error", "before": before_ver, "after": before_ver, "error": str(exc)}
    after_st = status(check_latest=False, cfg_path=cfg_path, home=home)
    after_ver = after_st["version"] if isinstance(after_st.get("version"), str) else None
    if rc != 0:
        return {**after_st, "ok": False, "action": "error", "before": before_ver, "after": after_ver, "error": out or f"exit code {rc}"}
    if not after_st.get("installed") or not after_ver or omo_paths.compare_semver(after_ver, after_ver) != 0:
        return {**after_st, "ok": False, "action": "error", "before": before_ver, "after": after_ver, "error": "post-install/upgrade verification failed: omo binary or valid version missing"}
    post_cmp = omo_paths.compare_semver(after_ver, latest) if latest else 0
    if latest and (post_cmp is None or post_cmp < 0):
        return {**after_st, "ok": False, "action": "error", "before": before_ver, "after": after_ver, "latest": latest, "error": f"omo remained behind latest ({after_ver} < {latest})"}
    action = "installed" if attempted == "install" else ("upgraded" if (before_ver and _is_newer(before_ver, after_ver)) else "up_to_date")
    adapted = _maybe_adapt_upstream(home)
    return {**after_st, "ok": True, "action": action, "before": before_ver, "after": after_ver, "output": out, **({"upstream_adapt": adapted} if adapted else {})}


def maybe_install_during_setup(
    with_omo: bool = False, no_omo: bool = False, cfg_path: Optional[str] = None, home: Optional[str] = None, isolated: bool = False,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Hook for `install.py`: install/update `omo` when opted-in (flag/env/config), else return status."""
    want, scoped_home = resolve_setup_omo_policy(with_omo=with_omo, no_omo=no_omo, cfg_path=cfg_path), (home if isolated else None)
    return install_or_update(home=scoped_home, cfg_path=cfg_path) if want else {**status(check_latest=False, cfg_path=cfg_path, home=scoped_home), "action": "skipped"}


def _remote_script_exec(machine: str, os_kind: str, subargs: str, timeout: int = 240) -> Tuple[int, Optional[Dict[str, object]], str]:  # noqa: OBJECT_OK
    import hc_fleet_transport  # noqa: PLC0415

    if os_kind == "windows":
        sc = r"%USERPROFILE%\.gemini\config\plugins\omo-native\scripts\omo_installer.py"
        res = hc_fleet_transport.run_hc(["exec", "--on", machine, f'python -X utf8 -I "{sc}" {subargs}'], timeout=timeout)
    else:
        sc = '"$HOME/.gemini/config/plugins/omo-native/scripts/omo_installer.py"'
        cmd = f'export PATH="$HOME/.local/bin:$HOME/.bun/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"; python3 -X utf8 -I {sc} {subargs}'
        res = hc_fleet_transport.run_hc(["exec", "--on", machine, "--", "sh", "-c", cmd], timeout=timeout)
    out, err = res.stdout.decode("utf-8", errors="replace").strip(), res.stderr.decode("utf-8", errors="replace").strip()
    try: parsed = json.loads(out) if out.startswith("{") else None
    except json.JSONDecodeError: parsed = None
    return res.returncode, (parsed if isinstance(parsed, dict) else None), (err or out)[-300:]


def set_omo_install_enabled(enabled: bool, cfg_path: Optional[str] = None, sync_fleet: bool = True) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Persist `install.with_omo` locally and merge only that key on each connected `hc` host."""
    import omo_session_sync as oss  # noqa: PLC0415

    with __import__("plugin_update_ctl").policy_write_lock(cfg_path):
        target, _ = agy_omo_config.ensure_default_agy_omo_config(cfg_path, force=False)
        with open(target, "r", encoding="utf-8-sig") as fh: raw = fh.read()
        cur_cfg, _ = agy_omo_config.load_agy_omo_config(target)
        inst = {**(dict(cur_cfg["install"]) if isinstance(cur_cfg.get("install"), Mapping) else {}), "with_omo": bool(enabled)}
        updated = oss.upsert_jsonc_key(raw, "install", json.dumps(inst, ensure_ascii=False)); json.loads(omo_config.strip_jsonc(updated))
        hook_state.atomic_write_text(target, updated)
    synced, sync_ok = [], True
    if sync_fleet and harness_probe.find_binary("hc") and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1":
        import hc_fleet_transport  # noqa: PLC0415

        try: machines = hc_fleet_transport.list_machines()
        except (hc_fleet_transport.FleetDeployError, OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "path": target, "with_omo": bool(enabled), "fleet_sync": [{"error": str(exc)}]}
        verb = "enable" if enabled else "disable"
        for m in machines:
            if not (m.get("name") and m.get("state") == "connected"): continue
            m_name = str(m["name"])
            try:
                rc, doc, raw_err = _remote_script_exec(m_name, hc_fleet_transport.detect_os(m_name), f"{verb} --local-only", timeout=45)
                ok_m = rc == 0 and isinstance(doc, dict) and doc.get("ok") is True and doc.get("with_omo") is bool(enabled)
                entry: Dict[str, object] = {"machine": m_name, "synced": ok_m}  # noqa: OBJECT_OK
                if not ok_m: entry["error"] = raw_err or f"remote {verb} returned rc={rc}"
                synced.append(entry); sync_ok = sync_ok and ok_m
            except (hc_fleet_transport.FleetDeployError, OSError, subprocess.SubprocessError) as exc:
                synced.append({"machine": m_name, "synced": False, "error": str(exc)}); sync_ok = False
    return {"ok": sync_ok, "path": target, "with_omo": bool(enabled), "fleet_sync": synced}


def deploy_remote_omo(machine: str, os_kind: str, force: bool = False) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Run `omo_installer.py install --local-only` on a single remote `hc` host with strict receipt check."""
    import hc_fleet_transport  # noqa: PLC0415

    try: rc, doc, raw_err = _remote_script_exec(machine, os_kind, "install --local-only" + (" --force" if force else ""), timeout=240)
    except (hc_fleet_transport.FleetDeployError, OSError, subprocess.SubprocessError) as exc:
        return {"machine": machine, "os": os_kind, "ok": False, "action": "error", "error": str(exc)}
    act = doc.get("action") if isinstance(doc, dict) else None
    if rc == 0 and isinstance(doc, dict) and doc.get("ok") is True and isinstance(act, str) and act in _SUCCESS_ACTIONS:
        return {"machine": machine, "os": os_kind, **doc}
    err_msg = str(doc.get("error")) if isinstance(doc, dict) and doc.get("error") else (raw_err or f"invalid remote omo receipt (rc={rc})")
    return {"machine": machine, "os": os_kind, **(doc or {}), "ok": False, "action": "error", "error": err_msg}


def install_or_update_fleet(force: bool = False, only: Optional[List[str]] = None) -> Tuple[Dict[str, object], int]:  # noqa: OBJECT_OK
    """Install/update `omo` locally and across connected `hc` fleet hosts with explicit `--only` validation."""
    import hc_fleet_transport  # noqa: PLC0415

    try: discovered = hc_fleet_transport.list_machines()
    except (hc_fleet_transport.FleetDeployError, OSError, subprocess.SubprocessError) as exc:
        return {"ok": False, "action": "error", "error": f"fleet discovery failed: {exc}", "local": None, "fleet": []}, 1
    local_res = None if only else install_or_update(force=force)
    by_name = {str(m["name"]): m for m in discovered if isinstance(m, dict) and m.get("name")}
    targets = list(dict.fromkeys(only)) if only else list(by_name.keys())
    fleet_res, connected = [], []
    for host in targets:
        if host not in by_name:
            fleet_res.append({"machine": host, "ok": False, "status": "missing", "action": "error", "error": "requested host not found in hc machine ls"})
        elif by_name[host].get("state") != "connected":
            fleet_res.append({"machine": host, "ok": False, "status": "unreachable", "action": "error", "error": str(by_name[host].get("why") or "host not connected")})
        else: connected.append(host)

    def _run_host(host: str) -> Dict[str, object]:  # noqa: OBJECT_OK
        try: return deploy_remote_omo(host, hc_fleet_transport.detect_os(host), force=force)
        except (hc_fleet_transport.FleetDeployError, OSError, subprocess.SubprocessError) as exc:
            return {"machine": host, "ok": False, "action": "error", "error": str(exc)}

    if connected:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(connected))) as pool:
            fleet_res.extend(f.result() for f in [pool.submit(_run_host, h) for h in connected])
    fleet_ok = all(r.get("ok") is True for r in fleet_res) if only else all((r.get("ok") is True) or r.get("status") == "unreachable" for r in fleet_res)
    ok = ((local_res is None) or (local_res.get("ok") is True)) and fleet_ok
    return {"ok": ok, "local": local_res, "fleet": fleet_res}, (0 if ok else 1)


def main(argv: Optional[List[str]] = None) -> int:
    hook_state.configure_stdio()
    p = argparse.ArgumentParser(description="Check, toggle opt-in auto-install, or install/update OmO CLI (`omo`).")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("status", help="Show `omo` CLI installation and update status.").add_argument("--refresh", action="store_true")
    for nm in ("install", "update"):
        sp = sub.add_parser(nm, help=f"{nm.title()} `omo` CLI locally or across connected `hc` fleet.")
        sp.add_argument("--force", action="store_true"); sp.add_argument("--fleet", action="store_true")
        sp.add_argument("--local-only", "--no-fleet", dest="local_only", action="store_true"); sp.add_argument("--only", nargs="+", default=None)
    for nm in ("enable", "disable"):
        sub.add_parser(nm, help=f"{nm.title()} opt-in `install.with_omo` in `~/.omo/agy-omo.jsonc`.").add_argument("--local-only", "--no-fleet", dest="local_only", action="store_true")
    args = p.parse_args(argv)
    if args.cmd in (None, "status"):
        print(json.dumps(status(check_latest=bool(getattr(args, "refresh", False))), indent=2, ensure_ascii=False)); return 0
    if args.cmd in ("enable", "disable"):
        res = set_omo_install_enabled(args.cmd == "enable", sync_fleet=not args.local_only)
        print(json.dumps(res, indent=2, ensure_ascii=False)); return 0 if res.get("ok") is True else 1
    if args.only and args.local_only:
        print(json.dumps({"ok": False, "action": "error", "error": "--only cannot be combined with --local-only"}, indent=2, ensure_ascii=False)); return 1
    if args.only or args.fleet or (not args.local_only and harness_probe.find_binary("hc") and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1"):
        rep, rc = install_or_update_fleet(force=args.force, only=args.only)
        print(json.dumps(rep, indent=2, ensure_ascii=False)); return rc
    res = install_or_update(force=args.force)
    print(json.dumps(res, indent=2, ensure_ascii=False)); return 0 if res.get("ok") is True else 1


if __name__ == "__main__":
    sys.exit(main())
