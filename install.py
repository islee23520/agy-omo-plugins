#!/usr/bin/env python3
"""Standalone installer for the Antigravity (agy) OmO Plugin Suite (`omo-native` + `omo-bundle`).

Supports `--profile {auto,standalone,lite,standard,full}` (`standalone` default,
`--lite` for minimal `omo-native`), `--target-home <dir>` hermetic installs,
preflight conflict detection/auto-fix, dynamic MCP rendering, and snapshot restore.
"""
from __future__ import annotations

import argparse, importlib.util, json, os, platform, shutil, subprocess, sys  # noqa: E401
from typing import Dict, Final, Optional, Set, Tuple

HOME: Final[str] = os.path.expanduser("~")
IS_WIN: bool = os.name == "nt"
REPO_ROOT: Final[str] = os.path.dirname(os.path.abspath(__file__))
GEMINI_CFG_DIR: Final[str] = os.path.join(HOME, ".gemini", "config")
PLUGINS_DIR: Final[str] = os.path.join(GEMINI_CFG_DIR, "plugins")
AGY_CLI_DIR: Final[str] = os.path.join(HOME, ".gemini", "antigravity-cli")
NATIVE_SCRIPTS_DIR: Final[str] = os.path.join(REPO_ROOT, "plugins", "omo-native", "scripts")
if NATIVE_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, NATIVE_SCRIPTS_DIR)

import full_permissions as fp, install_backup, install_conflicts, install_profile, install_tree, native_core_bin, omo_paths  # noqa: E401, E402


class InstallError(Exception):
    """Raised when installing prerequisites or plugins fails."""


def omo_ai_root() -> str: return omo_paths.resolve_omo_root()
def get_omo_version() -> str | None: return omo_paths.resolve_omo_version()
def find_bun() -> str | None: return omo_paths.find_bun()


def check_prereqs(home: Optional[str] = None) -> dict[str, object]:  # noqa: OBJECT_OK
    """Check standalone prerequisites (`python3`, repo trees) and optional CLI tools."""
    base_home = home or HOME
    py_ok = sys.version_info >= (3, 8)
    repo_ok = os.path.isdir(os.path.join(REPO_ROOT, "plugins", "omo-native")) and os.path.isdir(os.path.join(REPO_ROOT, "plugins", "omo-bundle"))
    omo_ver = get_omo_version()
    omo_skills = os.path.isdir(os.path.join(omo_ai_root(), "plugin", "skills"))
    return {
        "ok": bool(py_ok and repo_ok), "standalone": True, "python_version": platform.python_version(), "repo_root": REPO_ROOT,
        "omo_ai_installed": bool(omo_ver and omo_skills), "omo_ai_version": omo_ver, "omo_ai_root": omo_ai_root(), "bun": find_bun(),
        "agy": shutil.which("agy") or os.path.isfile(os.path.join(base_home, ".local", "bin", "agy.exe" if IS_WIN else "agy")),
        "codex": bool(shutil.which("codex")), "claude": bool(shutil.which("claude")), "omo": bool(shutil.which("omo")), "hc": bool(shutil.which("hc")),
    }


def _copy_plugin_tree(src_dir: str, dst_dir: str, pname: str = "", skip_global_skills: Optional[Set[str]] = None) -> None:
    install_tree.copy_plugin_tree(src_dir, dst_dir, is_win=IS_WIN, pname=pname, skip_global_skills=skip_global_skills)


def enable_plugins_in_config(include_bundle: bool = True, gemini_cfg_dir: Optional[str] = None) -> None:
    """Enable `swarm`, `omo-native` (and `omo-bundle` unless `lite`) in `<gemini_cfg_dir>/config.json`."""
    cfg_dir = gemini_cfg_dir or GEMINI_CFG_DIR
    os.makedirs(cfg_dir, exist_ok=True)
    cfg_path = os.path.join(cfg_dir, "config.json")
    cfg: dict[str, object] = {}  # noqa: OBJECT_OK
    if os.path.isfile(cfg_path):
        with open(cfg_path, encoding="utf-8") as f:
            raw = f.read().strip()
            loaded = json.loads(raw) if raw else None
            if isinstance(loaded, dict): cfg = loaded
    plugins = cfg.setdefault("plugins", {})
    if not isinstance(plugins, dict): plugins = cfg["plugins"] = {}
    for name in (("swarm", "omo-native", "omo-bundle") if include_bundle else ("swarm", "omo-native")):
        entry = plugins.setdefault(name, {})
        if not isinstance(entry, dict): entry = plugins[name] = {}
        entry["enabled"] = True
    if not include_bundle and isinstance(plugins.get("omo-bundle"), dict):
        plugins["omo-bundle"]["enabled"] = False
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False); f.write("\n")


def install_hc_templates(home: Optional[str] = None, isolated: bool = False) -> tuple[str, list[str]]:
    """Copy `herdr-core` Markdown templates to the target OS config directory."""
    base_home = home or HOME
    src_dir = os.path.join(REPO_ROOT, "templates", "herdr-core")
    if IS_WIN:
        appdata = os.path.join(base_home, "AppData", "Roaming") if isolated else (os.environ.get("APPDATA") or os.path.join(base_home, "AppData", "Roaming"))
        dst_dir = os.path.join(appdata, "herdr-core", "templates")
    else:
        dst_dir = os.path.join(base_home, ".config", "herdr-core", "templates")
    return dst_dir, install_tree.copy_hc_templates(src_dir, dst_dir)


def install_statusline(
    preserve_agy_statusline: bool = False, native_core: bool = False, home: Optional[str] = None, agy_cli_dir: Optional[str] = None,
) -> str | None:
    """Install cross-platform `statusline.py` (helpers first, entrypoint last) and configure `settings.json`."""
    base_home, cli_dir = home or HOME, agy_cli_dir or AGY_CLI_DIR
    src_dir = os.path.join(REPO_ROOT, "statusline")
    if not os.path.isfile(os.path.join(src_dir, "statusline.py")): return None
    os.makedirs(cli_dir, exist_ok=True)
    for fn in (*install_tree.STATUSLINE_HELPER_FILES, "statusline.py", *(() if IS_WIN else ("statusline.sh",))):
        src_f = os.path.join(src_dir, fn)
        if os.path.isfile(src_f):
            dst_f = os.path.join(cli_dir, fn)
            install_tree.atomic_copy2(src_f, dst_f)
            if not IS_WIN and fn in ("statusline.py", "statusline.sh", "title.py", "claude_statusline_bridge.py"): os.chmod(dst_f, 0o755)
    for stale_rel in install_tree.STALE_STATUSLINE_FILES:
        stale_p = os.path.join(cli_dir, *stale_rel.split("/"))
        if os.path.isfile(stale_p): os.remove(stale_p)
    if not preserve_agy_statusline:
        fp.update_json_file(os.path.join(cli_dir, "settings.json"), lambda obj: fp.merge_agy_statusline(obj, fp.statusline_config_for_os("windows" if IS_WIN else "unix", native_core=native_core)))
    install_tree.wire_local_claude_statusline(base_home, cli_dir, IS_WIN)
    prefs_p = os.path.join(cli_dir, "statusline-prefs.json")
    if not os.path.isfile(prefs_p):
        defaults: dict[str, object] = {}  # noqa: OBJECT_OK
        sp_spec = importlib.util.spec_from_file_location("_sl_prefs_seed", os.path.join(src_dir, "statusline_prefs.py"))
        if sp_spec and sp_spec.loader:
            sys.path.insert(0, src_dir)
            try:
                sp_mod = importlib.util.module_from_spec(sp_spec); sp_spec.loader.exec_module(sp_mod); defaults = dict(getattr(sp_mod, "DEFAULTS", {}))
            finally:
                if src_dir in sys.path: sys.path.remove(src_dir)
        fp.update_json_file(prefs_p, lambda o: o or defaults)
    return os.path.join(cli_dir, "statusline.py")


def install_cli_shim(home: Optional[str] = None) -> str:
    """Install the `agy-omo` launcher script into `<home>/.local/bin`."""
    bin_dir = os.path.join(home or HOME, ".local", "bin")
    os.makedirs(bin_dir, exist_ok=True)
    if IS_WIN:
        dst = os.path.join(bin_dir, "agy-omo.cmd")
        with open(dst, "w", encoding="utf-8") as f:
            f.write('@echo off\r\npython -X utf8 -I "%USERPROFILE%\\.gemini\\config\\plugins\\omo-native\\scripts\\agy_omo.py" %*\r\n')
        return dst
    dst = os.path.join(bin_dir, "agy-omo")
    with open(dst, "w", encoding="utf-8") as f:
        f.write('#!/usr/bin/env sh\nexec python3 -X utf8 -I "$HOME/.gemini/config/plugins/omo-native/scripts/agy_omo.py" "$@"\n')
    os.chmod(dst, 0o755)
    return dst


def probe_usable_agents(plugins_dir: Optional[str] = None, home: Optional[str] = None, agy_cli_dir: Optional[str] = None) -> dict[str, dict[str, object]]:  # noqa: OBJECT_OK
    """Run local external-agent readiness detection without leaking writes outside `home`."""
    scripts_dir = os.path.join(plugins_dir or PLUGINS_DIR, "omo-native", "scripts")
    if scripts_dir not in sys.path: sys.path.insert(0, scripts_dir)
    import agent_cache, external_agents as ea, harness_probe  # noqa: E401

    if home is None: return ea.probe_harnesses(live_check=False)
    prev = (agent_cache.HOME, agent_cache.READINESS_CACHE_PATH, harness_probe.HOME)
    try:
        agent_cache.HOME = harness_probe.HOME = home
        agent_cache.READINESS_CACHE_PATH = os.path.join(agy_cli_dir or os.path.join(home, ".gemini", "antigravity-cli"), "cache", "agent-readiness.json")
        return ea.probe_harnesses(live_check=False)
    finally:
        agent_cache.HOME, agent_cache.READINESS_CACHE_PATH, harness_probe.HOME = prev


def _resolve_target_paths(target_home_arg: Optional[str]) -> Tuple[str, str, str, str, str, Dict[str, str], bool]:
    if not target_home_arg:
        omo_h = os.environ.get("OMO_HOME", "").strip() or os.path.join(HOME, ".omo")
        return HOME, GEMINI_CFG_DIR, PLUGINS_DIR, AGY_CLI_DIR, omo_h, dict(os.environ, OMO_HOME=omo_h), False
    th = os.path.abspath(os.path.expanduser(target_home_arg))
    gem_dir = os.path.join(th, ".gemini", "config")
    plug_dir, cli_dir, omo_h = os.path.join(gem_dir, "plugins"), os.path.join(th, ".gemini", "antigravity-cli"), os.path.join(th, ".omo")
    env_omo = os.environ.get("OMO_HOME", "").strip()
    if env_omo:
        cand = os.path.abspath(os.path.expanduser(env_omo))
        try:
            if os.path.commonpath([os.path.realpath(th), os.path.realpath(cand)]) == os.path.realpath(th): omo_h = cand
        except ValueError: pass
    sub_env = dict(os.environ, HOME=th, USERPROFILE=th, OMO_HOME=omo_h)
    if IS_WIN:
        sub_env["APPDATA"], sub_env["LOCALAPPDATA"] = os.path.join(th, "AppData", "Roaming"), os.path.join(th, "AppData", "Local")
    return th, gem_dir, plug_dir, cli_dir, omo_h, sub_env, True


def _run_fleet_deploy(
    deploy_p: str, profile: str, sub_env: Optional[Dict[str, str]] = None, preserve_permissions: bool = False,
    with_omo: bool = False, no_omo: bool = False,
) -> dict[str, object]:  # noqa: OBJECT_OK
    try: return install_tree.run_auto_fleet_deploy(deploy_p, source_repo_dir=REPO_ROOT, profile=profile, extra_env=sub_env, preserve_permissions=preserve_permissions, with_omo=with_omo, no_omo=no_omo)
    except TypeError: return {"ran": True, "returncode": 1, "error": "fleet deploy helper does not support preserve_permissions"} if preserve_permissions else install_tree.run_auto_fleet_deploy(deploy_p, profile=profile)


def _maybe_run_fleet_deploy(
    no_fleet: bool, hc_ready: bool, plug_dir: str, profile: str, omo_h: str, sub_env: Optional[Dict[str, str]] = None, preserve_permissions: bool = False,
    with_omo: bool = False, no_omo: bool = False,
) -> Optional[dict[str, object]]:  # noqa: OBJECT_OK
    if no_fleet or os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() == "1":
        return None
    import deploy_hc_fleet  # noqa: PLC0415

    hosts_p = None if os.environ.get("OMO_FLEET_HOSTS_PATH", "").strip() else os.path.join(omo_h, "fleet-hosts.json")
    try:
        expected_hosts = deploy_hc_fleet.load_expected_hosts(hosts_p)
    except (deploy_hc_fleet.FleetDeployError, OSError, ValueError) as exc:
        return {"ran": True, "returncode": 1, "error": str(exc)}
    deploy_p = os.path.join(plug_dir, "omo-native", "scripts", "deploy_hc_fleet.py")
    if not hc_ready:
        if expected_hosts:
            return {"ran": True, "returncode": 1, "error": "hc binary missing while expected fleet hosts are configured", "expected_hosts": expected_hosts}
        return None
    res = _run_fleet_deploy(deploy_p, profile, sub_env=sub_env, preserve_permissions=preserve_permissions, with_omo=with_omo, no_omo=no_omo)
    if expected_hosts and isinstance(res, dict) and res.get("skipped") == "hc_or_deploy_script_missing":
        return {"ran": True, "returncode": 1, "error": "hc binary or deploy_hc_fleet.py missing while expected fleet hosts are configured", "expected_hosts": expected_hosts}
    return res


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Standalone installer for omo-native + omo-bundle Antigravity plugins.")
    p.add_argument("--target-home", default=None, help="Install hermetically into an isolated home directory.")
    p.add_argument("--profile", choices=install_profile.VALID_PROFILES, default=None, help="Install profile: auto, standalone (default), lite, standard, or full.")
    p.add_argument("--lite", action="store_true", help="Shorthand for --profile lite (minimal omo-native only).")
    p.add_argument("--check", action="store_true", help="Check prerequisites without modifying files.")
    p.add_argument("--check-conflicts", action="store_true", help="Scan for conflicts without modifying files.")
    p.add_argument("--fix-conflicts", dest="fix_conflicts", action="store_true", default=True)
    p.add_argument("--no-fix-conflicts", dest="fix_conflicts", action="store_false")
    p.add_argument("--skip-conflicting-mcps", action="store_true")
    p.add_argument("--restore", nargs="?", const="latest", default=None)
    for fl in ("--with-hc-templates", "--no-hc-templates", "--with-statusline", "--force-statusline", "--install-cli", "--with-full-permissions", "--no-full-permissions", "--with-fap", "--with-omo-skills", "--with-omo", "--no-omo", "--no-default-agent", "--no-permissions-prompt"):
        p.add_argument(fl, action="store_true")
    p.add_argument("--no-fleet", "--local-only", dest="no_fleet", action="store_true")
    p.add_argument("--stay-legacy", action="store_true", help="Skip automatic migration to islee23520/gild/agent.")
    return p


def _maybe_migrate_to_gild(args: argparse.Namespace) -> Optional[int]:
    """Automatically migrate existing agy-omo-plugins users to islee23520/gild (agent/)."""
    if (
        args.stay_legacy or args.target_home or args.check or args.check_conflicts or args.restore is not None
        or os.environ.get("PYTEST_CURRENT_TEST", "").strip() or os.environ.get("AGY_OMO_STAY_LEGACY", "").strip() == "1"
    ):
        return None
    repo = os.environ.get("GILD_AGENT_REPO", "").strip() or "islee23520/gild"
    branch = os.environ.get("GILD_AGENT_BRANCH", "").strip() or "main"
    tdir = os.path.expanduser(os.environ.get("GILD_AGENT_DIR", "").strip() or os.path.join(HOME, ".gild-agent"))
    try:
        if os.path.isdir(os.path.join(tdir, ".git")):
            subprocess.run(["git", "-C", tdir, "fetch", "origin", branch], check=False, capture_output=True, timeout=45)
            subprocess.run(["git", "-C", tdir, "pull", "--ff-only", "origin", branch], check=False, capture_output=True, timeout=45)
        else:
            os.makedirs(os.path.dirname(os.path.abspath(tdir)), exist_ok=True)
            cloned = False
            for url in (f"https://github.com/{repo}.git", f"git@github.com:{repo}.git"):
                if subprocess.run(["git", "clone", "--branch", branch, "--depth", "1", url, tdir], capture_output=True, timeout=90).returncode == 0:
                    cloned = True
                    break
            if not cloned:
                return None
        gild_installer = os.path.join(tdir, "agent", "install.py")
        if not os.path.isfile(gild_installer):
            return None
        sys.stderr.write(f"[agy-omo -> gild] Migrating automatically to {repo} ({tdir}/agent/install.py)...\n")
        forwarded = [a for a in sys.argv[1:] if a != "--stay-legacy"]
        res = subprocess.run([sys.executable, "-X", "utf8", "-I", gild_installer, *forwarded], env={**os.environ, "GILD_AGENT_DIR": tdir})
        return int(res.returncode)
    except (OSError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"[agy-omo -> gild] Automatic migration skipped ({exc}); continuing legacy install.\n")
        return None


def main() -> int:
    args = _build_parser().parse_args()
    mig_rc = _maybe_migrate_to_gild(args)
    if mig_rc is not None:
        return mig_rc
    native_src = os.path.join(REPO_ROOT, "plugins", "omo-native")
    t_home, gem_dir, plug_dir, cli_dir, omo_h, sub_env, isolated = _resolve_target_paths(args.target_home)
    if isolated:
        import agy_render_policy as _arp  # noqa: PLC0415

        esc = next((p for p in (os.path.join(t_home, ".omo"), install_backup.default_backup_root(t_home), omo_h, gem_dir, cli_dir, os.path.join(cli_dir, "settings.json"), plug_dir, os.path.join(t_home, ".claude")) if not _arp._is_within_real_root(t_home, p)), None)
        if esc: print(json.dumps({"ok": False, "error": "target_home_symlink_escape", "path": esc}, indent=2, ensure_ascii=False)); return 1
    if args.restore is not None: res = install_backup.restore_backup(install_backup.default_backup_root(t_home), snapshot_id=args.restore, allowed_root=(t_home if isolated else None)); print(json.dumps(res, indent=2, ensure_ascii=False)); return 0 if res.get("ok") else 1
    if args.check_conflicts: rep = install_conflicts.scan_conflicts(t_home, gem_dir, cli_dir, plug_dir, is_win=IS_WIN, native_src_dir=native_src); print(json.dumps(rep, indent=2, ensure_ascii=False)); return 0 if rep.get("ok") else 1
    prereqs = check_prereqs(home=t_home)
    if args.check: print(json.dumps(prereqs, indent=2, ensure_ascii=False)); return 0 if prereqs["ok"] else 1
    profile, fallback_msg = install_profile.resolve_profile(args.profile, bool(prereqs.get("omo_ai_installed")), lite_flag=args.lite)
    if fallback_msg: sys.stderr.write(fallback_msg)
    pf = install_profile.preflight_install(t_home, gem_dir, cli_dir, plug_dir, IS_WIN, native_src, args.fix_conflicts, args.skip_conflicting_mcps)
    os.makedirs(plug_dir, exist_ok=True)
    skip_skills = pf["skip_global_skills"] if isinstance(pf["skip_global_skills"], set) else set()
    for pname in (("omo-native",) if profile == "lite" else ("omo-native", "omo-bundle")):
        _copy_plugin_tree(os.path.join(REPO_ROOT, "plugins", pname), os.path.join(plug_dir, pname), pname=pname, skip_global_skills=skip_skills if pname == "omo-native" else None)
    native_bin = native_core_bin.install_local_native_core(REPO_ROOT, os.path.join(plug_dir, "omo-native"), IS_WIN)
    enable_plugins_in_config(include_bundle=(profile != "lite"), gemini_cfg_dir=gem_dir) if isolated else (enable_plugins_in_config(include_bundle=False) if profile == "lite" else enable_plugins_in_config())

    skip_mcps = pf["skip_mcps"] if isinstance(pf["skip_mcps"], list) else []
    profile_info = install_profile.apply_post_copy_profile(plug_dir, profile, str(prereqs["omo_ai_root"]), bool(prereqs["omo_ai_installed"]), skip_mcps, IS_WIN, home=str(pf["scoped_home"]))
    extras: dict[str, object] = {"profile": profile_info, "conflicts": pf["conflicts"], "backup": pf["backup"], "native_core": native_bin}  # noqa: OBJECT_OK
    if (args.with_hc_templates or prereqs["hc"]) and not args.no_hc_templates:
        tdir, tfiles = install_hc_templates(home=t_home, isolated=True) if isolated else install_hc_templates()
        extras["hc_templates"] = {"dir": tdir, "count": len(tfiles)}
    if args.with_statusline:
        preserve_sl = bool(pf.get("preserve_statusline")) and not args.force_statusline
        sl = install_statusline(preserve_agy_statusline=preserve_sl, native_core=bool(native_bin), home=t_home, agy_cli_dir=cli_dir) if isolated else install_statusline(preserve_agy_statusline=preserve_sl, native_core=bool(native_bin))
        if sl: extras["statusline"] = sl
        if preserve_sl:
            extras["statusline_preserved"] = {"preserved": True, "reason": "Custom Antigravity statusLine in settings.json was preserved; pass --force-statusline to replace it.", "chain_file": os.path.join(cli_dir, "agy-statusline-chain.json")}
    if args.install_cli: extras["cli"] = install_cli_shim(home=t_home) if isolated else install_cli_shim()

    scripts_dir = os.path.join(plug_dir, "omo-native", "scripts")
    if scripts_dir not in sys.path: sys.path.append(scripts_dir)
    import agy_omo_config, agy_render_policy, context_efficiency, fap_installer, macos_permissions, omo_installer, omo_skills_installer  # noqa: E401

    cfg_path, cfg_created = agy_omo_config.ensure_default_agy_omo_config(path=os.path.join(omo_h, "agy-omo.jsonc"))
    extras["agy_omo_config"] = {"path": cfg_path, "created": cfg_created}
    want_omo = omo_installer.resolve_setup_omo_policy(with_omo=args.with_omo, no_omo=args.no_omo, cfg_path=cfg_path)
    extras["omo"] = omo_installer.maybe_install_during_setup(with_omo=want_omo, no_omo=not want_omo, cfg_path=cfg_path, home=t_home, isolated=isolated)
    extras["fap_drivers"], extras["omo_skills"] = (fap_installer.install_or_update() if args.with_fap else fap_installer.status()), (omo_skills_installer.install_or_update(wire_fap_defaults=True) if args.with_omo_skills else omo_skills_installer.status())
    prev_omo_env, prev_rp_env, preserve_perms = os.environ.get("OMO_HOME"), os.environ.get("AGY_RENDER_CONFIG_PATH"), bool(args.no_full_permissions or (args.no_default_agent and not args.with_full_permissions))
    r_pol, r_set = (os.path.join(omo_h, "agy-render.json"), os.path.join(cli_dir, "settings.json")) if isolated else (agy_render_policy.policy_path(), agy_render_policy.settings_path())
    try:
        if isolated: os.environ["OMO_HOME"], os.environ["AGY_RENDER_CONFIG_PATH"] = omo_h, r_pol
        if not preserve_perms: extras["full_permissions"] = fp.apply_local_full_permissions(home=t_home, is_win=IS_WIN) if isolated else fp.apply_local_full_permissions()
        elif not args.no_default_agent: extras["default_agent"] = fp.apply_local_default_agent(home=t_home, is_win=IS_WIN) if isolated else fp.apply_local_default_agent()
        try: os.lstat(r_set); r_st = "present"
        except FileNotFoundError: r_st = "missing"
        except OSError as exc: r_st = f"settings_stat_error: {exc}"
        if r_st not in ("present", "missing"): extras["render_policy"] = {"ok": False, "changed": False, "settings_path": r_set, "policy_path": r_pol, "error": r_st}
        elif not args.no_default_agent or r_st == "present": extras["render_policy"] = agy_render_policy.reconcile_agy_settings(home=(t_home if isolated else None), settings_file=r_set, policy_file=r_pol)
        extras["stale_mcp_prune"] = context_efficiency.prune_stale_mcp_caches(home=t_home)
    finally:
        if isolated:
            for k, v in (("OMO_HOME", prev_omo_env), ("AGY_RENDER_CONFIG_PATH", prev_rp_env)): os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v)

    fleet_res = _maybe_run_fleet_deploy(args.no_fleet, bool(prereqs["hc"]), plug_dir, profile, omo_h, sub_env=sub_env, preserve_permissions=preserve_perms, with_omo=want_omo, no_omo=not want_omo)
    if fleet_res is not None:
        extras["fleet_deploy"] = fleet_res

    doctor_script = os.path.join(plug_dir, "omo-native", "scripts", "doctor.py")
    doc_res = subprocess.run([sys.executable, "-X", "utf8", "-I", doctor_script], capture_output=True, text=True, encoding="utf-8", errors="replace", env=sub_env)
    usable = probe_usable_agents(plugins_dir=plug_dir, home=t_home, agy_cli_dir=cli_dir) if isolated else probe_usable_agents()
    summary_parts = [f"{k}={'OK' if (usable.get(k) or {}).get('usable') else (usable.get(k) or {}).get('reason', 'off')}" for k in ("omo", "codex", "claude", "agy", "hc")]
    sys.stderr.write("[agy-omo] Usable tools: " + " | ".join(summary_parts) + "\n")
    fleet_info, omo_info, render_info = extras.get("fleet_deploy"), extras.get("omo"), extras.get("render_policy")
    bad_extra = (isinstance(omo_info, dict) and omo_info.get("action") == "error") or (isinstance(render_info, dict) and render_info.get("ok") is False)
    fleet_failed = isinstance(fleet_info, dict) and bool(fleet_info.get("ran")) and int(fleet_info.get("returncode") or 0) != 0
    print(json.dumps({"ok": (doc_res.returncode == 0) and not fleet_failed and not bad_extra, "profile": profile, "target_home": t_home, "omo_ai_version": get_omo_version(), "extras": extras, "usable_agents": usable, "doctor": json.loads(doc_res.stdout) if doc_res.stdout.strip().startswith("{") else doc_res.stdout}, indent=2, ensure_ascii=False))
    macos_permissions.maybe_prompt_after_install(isolated=isolated, no_prompt=args.no_permissions_prompt, env=sub_env, home=t_home)
    return doc_res.returncode if doc_res.returncode != 0 else ((int(fleet_info.get("returncode") or 1) if isinstance(fleet_info, dict) else 1) if fleet_failed else (1 if bad_extra else 0))


if __name__ == "__main__":
    sys.exit(main())
