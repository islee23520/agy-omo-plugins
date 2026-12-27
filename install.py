#!/usr/bin/env python3
"""Installer for the Antigravity (agy) OmO Plugin Suite (`omo-native` + `omo-bundle`).

Supports `--profile {auto,lite,standard,full}` (`--lite` for Zero-OmO),
preflight conflict detection/auto-fix, dynamic MCP rendering, and snapshot restore.
"""
from __future__ import annotations

import argparse, importlib.util, json, os, shutil, subprocess, sys  # noqa: E401
from typing import Final, Optional, Set

HOME: Final[str] = os.path.expanduser("~")
IS_WIN: bool = os.name == "nt"
REPO_ROOT: Final[str] = os.path.dirname(os.path.abspath(__file__))
GEMINI_CFG_DIR: Final[str] = os.path.join(HOME, ".gemini", "config")
PLUGINS_DIR: Final[str] = os.path.join(GEMINI_CFG_DIR, "plugins")
AGY_CLI_DIR: Final[str] = os.path.join(HOME, ".gemini", "antigravity-cli")
NATIVE_SCRIPTS_DIR: Final[str] = os.path.join(REPO_ROOT, "plugins", "omo-native", "scripts")
if NATIVE_SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, NATIVE_SCRIPTS_DIR)

import full_permissions as fp  # noqa: E402
import install_backup  # noqa: E402
import install_conflicts  # noqa: E402
import install_profile  # noqa: E402
import install_tree  # noqa: E402
import native_core_bin  # noqa: E402
import omo_paths  # noqa: E402


class InstallError(Exception):
    """Raised when installing prerequisites or plugins fails."""


def omo_ai_root() -> str:
    """Resolve the active global `omo-ai` installation directory."""
    return omo_paths.resolve_omo_root()


def get_omo_version() -> str | None:
    """Return installed `omo-ai` version from `package.json`, or `None`."""
    return omo_paths.resolve_omo_version()


def find_bun() -> str | None:
    """Locate the `bun` binary if installed."""
    return omo_paths.find_bun()


def check_prereqs() -> dict[str, object]:  # noqa: OBJECT_OK
    """Check prerequisite binaries (`omo-ai`, `bun`, `agy`, `codex`, `claude`, `hc`)."""
    omo_ver = get_omo_version()
    omo_skills = os.path.isdir(os.path.join(omo_ai_root(), "plugin", "skills"))
    return {
        "omo_ai_installed": bool(omo_ver and omo_skills), "omo_ai_version": omo_ver, "omo_ai_root": omo_ai_root(),
        "bun": find_bun(), "agy": shutil.which("agy") or os.path.isfile(os.path.join(HOME, ".local", "bin", "agy.exe" if IS_WIN else "agy")),
        "codex": bool(shutil.which("codex")), "claude": bool(shutil.which("claude")), "hc": bool(shutil.which("hc")),
    }


def install_or_upgrade_omo(bun_bin: str | None) -> None:
    """Install or upgrade global `omo-ai` via `bun`."""
    if not bun_bin:
        raise InstallError("`bun` binary not found. Install Bun (https://bun.sh) and omo.dev (`bun add -g omo-ai`) first.")
    env = dict(os.environ, PATH=os.path.dirname(bun_bin) + os.pathsep + os.environ.get("PATH", ""))
    res = subprocess.run([bun_bin, "add", "-g", "omo-ai@latest"], env=env, text=True)
    if res.returncode != 0:
        raise InstallError(f"`bun add -g omo-ai@latest` failed with exit code {res.returncode}")


def _copy_plugin_tree(src_dir: str, dst_dir: str, pname: str = "", skip_global_skills: Optional[Set[str]] = None) -> None:
    install_tree.copy_plugin_tree(src_dir, dst_dir, is_win=IS_WIN, pname=pname, skip_global_skills=skip_global_skills)


def enable_plugins_in_config(include_bundle: bool = True) -> None:
    """Enable `swarm`, `omo-native` (and `omo-bundle` unless `lite`) in `~/.gemini/config/config.json`."""
    os.makedirs(GEMINI_CFG_DIR, exist_ok=True)
    cfg_path = os.path.join(GEMINI_CFG_DIR, "config.json")
    cfg: dict[str, object] = {}  # noqa: OBJECT_OK
    if os.path.isfile(cfg_path):
        with open(cfg_path, encoding="utf-8") as f:
            raw = f.read().strip()
            loaded = json.loads(raw) if raw else None
            if isinstance(loaded, dict):
                cfg = loaded
    plugins = cfg.setdefault("plugins", {})
    if not isinstance(plugins, dict):
        plugins = cfg["plugins"] = {}
    targets = ("swarm", "omo-native", "omo-bundle") if include_bundle else ("swarm", "omo-native")
    for name in targets:
        entry = plugins.setdefault(name, {})
        if not isinstance(entry, dict):
            entry = plugins[name] = {}
        entry["enabled"] = True
    if not include_bundle and isinstance(plugins.get("omo-bundle"), dict):
        plugins["omo-bundle"]["enabled"] = False
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")


def install_hc_templates() -> tuple[str, list[str]]:
    """Copy `herdr-core` Markdown templates to the OS config directory."""
    src_dir = os.path.join(REPO_ROOT, "templates", "herdr-core")
    appdata = os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming") if IS_WIN else ""
    dst_dir = os.path.join(appdata, "herdr-core", "templates") if IS_WIN else os.path.join(HOME, ".config", "herdr-core", "templates")
    return dst_dir, install_tree.copy_hc_templates(src_dir, dst_dir)


def install_statusline(preserve_agy_statusline: bool = False, native_core: bool = False) -> str | None:
    """Install cross-platform `statusline.py` (helpers first, entrypoint last) and configure `settings.json`."""
    src_dir = os.path.join(REPO_ROOT, "statusline")
    if not os.path.isfile(os.path.join(src_dir, "statusline.py")):
        return None
    os.makedirs(AGY_CLI_DIR, exist_ok=True)
    for fn in (*install_tree.STATUSLINE_HELPER_FILES, "statusline.py", *(() if IS_WIN else ("statusline.sh",))):
        src_f = os.path.join(src_dir, fn)
        if os.path.isfile(src_f):
            dst_f = os.path.join(AGY_CLI_DIR, fn)
            install_tree.atomic_copy2(src_f, dst_f)
            if not IS_WIN and fn in ("statusline.py", "statusline.sh", "title.py", "claude_statusline_bridge.py"):
                os.chmod(dst_f, 0o755)
    for stale_rel in install_tree.STALE_STATUSLINE_FILES:
        stale_p = os.path.join(AGY_CLI_DIR, *stale_rel.split("/"))
        if os.path.isfile(stale_p): os.remove(stale_p)
    if not preserve_agy_statusline:
        fp.update_json_file(os.path.join(AGY_CLI_DIR, "settings.json"), lambda obj: fp.merge_agy_statusline(obj, fp.statusline_config_for_os("windows" if IS_WIN else "unix", native_core=native_core)))
    install_tree.wire_local_claude_statusline(HOME, AGY_CLI_DIR, IS_WIN)
    prefs_p = os.path.join(AGY_CLI_DIR, "statusline-prefs.json")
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
    return os.path.join(AGY_CLI_DIR, "statusline.py")


def install_cli_shim() -> str:
    """Install the `agy-omo` launcher script into `~/.local/bin`."""
    bin_dir = os.path.join(HOME, ".local", "bin")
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


def probe_usable_agents() -> dict[str, dict[str, object]]:  # noqa: OBJECT_OK
    """Run local external-agent readiness detection after installation."""
    scripts_dir = os.path.join(PLUGINS_DIR, "omo-native", "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import external_agents as ea

    return ea.probe_harnesses(live_check=False)


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Install omo-native + omo-bundle Antigravity plugins.")
    p.add_argument("--profile", choices=install_profile.VALID_PROFILES, default=None, help="Install profile: auto, lite (Zero-OmO), standard, or full.")
    p.add_argument("--lite", action="store_true", help="Shorthand for --profile lite (Zero-OmO, no omo-ai required).")
    p.add_argument("--check", action="store_true", help="Check prerequisites without modifying files.")
    p.add_argument("--check-conflicts", action="store_true", help="Scan for conflicts without modifying files.")
    p.add_argument("--fix-conflicts", dest="fix_conflicts", action="store_true", default=True, help="Apply safe non-destructive conflict resolutions (default).")
    p.add_argument("--no-fix-conflicts", dest="fix_conflicts", action="store_false", help="Disable automatic conflict resolution.")
    p.add_argument("--skip-conflicting-mcps", action="store_true", help="Skip MCPs that conflict with user MCP configs.")
    p.add_argument("--restore", nargs="?", const="latest", default=None, help="Restore snapshot backup (latest or snapshot ID).")
    for fl in ("--install-omo", "--upgrade-omo", "--with-hc-templates", "--no-hc-templates", "--with-statusline", "--force-statusline", "--install-cli", "--with-full-permissions", "--no-full-permissions", "--with-fap", "--with-omo-skills", "--no-default-agent"):
        p.add_argument(fl, action="store_true")
    p.add_argument("--no-fleet", "--local-only", dest="no_fleet", action="store_true")
    return p


def main() -> int:
    args = _build_parser().parse_args()
    native_src = os.path.join(REPO_ROOT, "plugins", "omo-native")
    if args.restore is not None:
        res = install_backup.restore_backup(install_backup.default_backup_root(HOME), snapshot_id=args.restore)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if args.check_conflicts:
        rep = install_conflicts.scan_conflicts(HOME, GEMINI_CFG_DIR, AGY_CLI_DIR, PLUGINS_DIR, is_win=IS_WIN, native_src_dir=native_src)
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0 if rep.get("ok") else 1

    prereqs = check_prereqs()
    if args.check:
        print(json.dumps(prereqs, indent=2, ensure_ascii=False))
        return 0 if prereqs["omo_ai_installed"] else 2

    profile, fallback_msg = install_profile.resolve_profile(args.profile, bool(prereqs["omo_ai_installed"]), lite_flag=args.lite)
    if fallback_msg:
        sys.stderr.write(fallback_msg)
    if profile != "lite" and not prereqs["omo_ai_installed"]:
        if args.install_omo or args.upgrade_omo:
            bun_val = prereqs["bun"]
            install_or_upgrade_omo(bun_val if isinstance(bun_val, str) else None)
            prereqs = check_prereqs()
        else:
            sys.stderr.write(
                f"[ERROR] `omo.dev` (`omo-ai`) is required before installing this plugin suite.\nExpected at: {prereqs['omo_ai_root']}\n\n"
                "Install omo.dev first (`bun add -g omo-ai`), run `python3 install.py --install-omo`, or use `--profile lite` for Zero-OmO.\n"
            )
            return 2

    pf = install_profile.preflight_install(HOME, GEMINI_CFG_DIR, AGY_CLI_DIR, PLUGINS_DIR, IS_WIN, native_src, args.fix_conflicts, args.skip_conflicting_mcps)
    os.makedirs(PLUGINS_DIR, exist_ok=True)
    skip_skills = pf["skip_global_skills"] if isinstance(pf["skip_global_skills"], set) else set()
    for pname in (("omo-native",) if profile == "lite" else ("omo-native", "omo-bundle")):
        _copy_plugin_tree(os.path.join(REPO_ROOT, "plugins", pname), os.path.join(PLUGINS_DIR, pname), pname=pname, skip_global_skills=skip_skills if pname == "omo-native" else None)
    native_bin = native_core_bin.install_local_native_core(REPO_ROOT, os.path.join(PLUGINS_DIR, "omo-native"), IS_WIN)
    enable_plugins_in_config(include_bundle=False) if profile == "lite" else enable_plugins_in_config()

    skip_mcps = pf["skip_mcps"] if isinstance(pf["skip_mcps"], list) else []
    scoped_home = str(pf["scoped_home"])
    profile_info = install_profile.apply_post_copy_profile(PLUGINS_DIR, profile, str(prereqs["omo_ai_root"]), bool(prereqs["omo_ai_installed"]), skip_mcps, IS_WIN, home=scoped_home)
    extras: dict[str, object] = {"profile": profile_info, "conflicts": pf["conflicts"], "backup": pf["backup"], "native_core": native_bin}  # noqa: OBJECT_OK
    if (args.with_hc_templates or prereqs["hc"]) and not args.no_hc_templates:
        tdir, tfiles = install_hc_templates()
        extras["hc_templates"] = {"dir": tdir, "count": len(tfiles)}
    if args.with_statusline:
        preserve_sl = bool(pf.get("preserve_statusline")) and not args.force_statusline
        sl = install_statusline(preserve_agy_statusline=preserve_sl, native_core=bool(native_bin))
        if sl:
            extras["statusline"] = sl
        if preserve_sl:
            extras["statusline_preserved"] = {
                "preserved": True,
                "reason": "Custom Antigravity statusLine in settings.json was preserved; pass --force-statusline to replace it.",
                "chain_file": os.path.join(AGY_CLI_DIR, "agy-statusline-chain.json"),
            }
    if args.install_cli:
        extras["cli"] = install_cli_shim()
    scripts_dir = os.path.join(PLUGINS_DIR, "omo-native", "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import agy_omo_config
    import fap_installer
    import omo_skills_installer
    cfg_path, cfg_created = agy_omo_config.ensure_default_agy_omo_config()
    extras["agy_omo_config"] = {"path": cfg_path, "created": cfg_created}
    extras["fap_drivers"] = fap_installer.install_or_update() if args.with_fap else fap_installer.status()
    extras["omo_skills"] = omo_skills_installer.install_or_update(wire_fap_defaults=True) if args.with_omo_skills else omo_skills_installer.status()
    if args.with_full_permissions and not args.no_full_permissions:
        extras["full_permissions"] = fp.apply_local_full_permissions()
    elif not args.no_default_agent:
        extras["default_agent"] = fp.apply_local_default_agent()

    if profile == "lite":
        omo_sync_out: object = {"skipped": "lite_profile"}  # noqa: OBJECT_OK
    else:
        sync_script = os.path.join(PLUGINS_DIR, "omo-native", "scripts", "omo_sync.py")
        sync_res = subprocess.run([sys.executable, "-X", "utf8", "-I", sync_script, "--upgrade" if args.upgrade_omo else "--sync"], capture_output=True, text=True, encoding="utf-8", errors="replace", env=dict(os.environ, OMO_IN_FLEET_DEPLOY="1"))
        if sync_res.returncode != 0:
            sys.stderr.write(sync_res.stderr or sync_res.stdout)
            return sync_res.returncode
        omo_sync_out = json.loads(sync_res.stdout) if sync_res.stdout.strip().startswith("{") else sync_res.stdout

    if not args.no_fleet and prereqs["hc"] and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1":
        deploy_p = os.path.join(PLUGINS_DIR, "omo-native", "scripts", "deploy_hc_fleet.py")
        extras["fleet_deploy"] = (
            install_tree.run_auto_fleet_deploy(deploy_p, upgrade_omo=args.upgrade_omo, profile=profile)
            if (args.profile is not None or args.lite)
            else install_tree.run_auto_fleet_deploy(deploy_p, upgrade_omo=args.upgrade_omo)
        )

    doctor_script = os.path.join(PLUGINS_DIR, "omo-native", "scripts", "doctor.py")
    doc_res = subprocess.run([sys.executable, "-X", "utf8", "-I", doctor_script], capture_output=True, text=True, encoding="utf-8", errors="replace")
    usable = probe_usable_agents()
    summary_parts = [f"{k}={'OK' if (usable.get(k) or {}).get('usable') else (usable.get(k) or {}).get('reason', 'off')}" for k in ("omo", "codex", "claude", "agy", "hc")]
    sys.stderr.write("[agy-omo] Usable tools: " + " | ".join(summary_parts) + "\n")
    report: dict[str, object] = {  # noqa: OBJECT_OK
        "ok": doc_res.returncode == 0, "profile": profile, "omo_ai_version": get_omo_version(), "extras": extras,
        "usable_agents": usable, "omo_sync": omo_sync_out,
        "doctor": json.loads(doc_res.stdout) if doc_res.stdout.strip().startswith("{") else doc_res.stdout,
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return doc_res.returncode


if __name__ == "__main__":
    sys.exit(main())
