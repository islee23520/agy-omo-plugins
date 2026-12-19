#!/usr/bin/env python3
"""Installer for the Antigravity (agy) OmO Plugin Suite (`omo-native` + `omo-bundle`).

IMPORTANT: `omo.dev` (`omo-ai`) is a mandatory prerequisite for this suite.
By default this installer checks for an existing `omo-ai` installation and aborts
with installation instructions if missing; pass `--install-omo` to install it via `bun`.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from typing import Final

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
import install_tree  # noqa: E402


class InstallError(Exception):
    """Raised when installing prerequisites or plugins fails."""


def omo_ai_root() -> str:
    """Resolve the active global `omo-ai` installation directory."""
    override = os.environ.get("OMO_AI_ROOT", "").strip()
    return override or os.path.join(HOME, ".bun", "install", "global", "node_modules", "omo-ai")


def get_omo_version() -> str | None:
    """Return installed `omo-ai` version from `package.json`, or `None`."""
    pkg = os.path.join(omo_ai_root(), "package.json")
    try:
        with open(pkg, encoding="utf-8") as f:
            ver = json.load(f).get("version")
        return ver.strip() if isinstance(ver, str) and ver.strip() else None
    except (OSError, json.JSONDecodeError):
        return None


def find_bun() -> str | None:
    """Locate the `bun` binary if installed."""
    names = ("bun.exe", "bun") if IS_WIN else ("bun",)
    for name in names:
        p = os.path.join(HOME, ".bun", "bin", name)
        if os.path.isfile(p) and (IS_WIN or os.access(p, os.X_OK)):
            return p
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    if not IS_WIN:
        for p in ("/opt/homebrew/bin/bun", "/usr/local/bin/bun"):
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    return None


def check_prereqs() -> dict[str, object]:  # noqa: OBJECT_OK
    """Check prerequisite binaries (`omo-ai`, `bun`, `agy`, `codex`, `claude`, `hc`)."""
    omo_ver = get_omo_version()
    omo_skills = os.path.isdir(os.path.join(omo_ai_root(), "plugin", "skills"))
    return {
        "omo_ai_installed": bool(omo_ver and omo_skills),
        "omo_ai_version": omo_ver,
        "omo_ai_root": omo_ai_root(),
        "bun": find_bun(),
        "agy": shutil.which("agy") or os.path.isfile(os.path.join(HOME, ".local", "bin", "agy.exe" if IS_WIN else "agy")),
        "codex": bool(shutil.which("codex")),
        "claude": bool(shutil.which("claude")),
        "hc": bool(shutil.which("hc")),
    }


def install_or_upgrade_omo(bun_bin: str | None) -> None:
    """Install or upgrade global `omo-ai` via `bun`."""
    if not bun_bin:
        raise InstallError("`bun` binary not found. Install Bun (https://bun.sh) and omo.dev (`bun add -g omo-ai`) first.")
    env = dict(os.environ, PATH=os.path.dirname(bun_bin) + os.pathsep + os.environ.get("PATH", ""))
    res = subprocess.run([bun_bin, "add", "-g", "omo-ai@latest"], env=env, text=True)
    if res.returncode != 0:
        raise InstallError(f"`bun add -g omo-ai@latest` failed with exit code {res.returncode}")


def _copy_plugin_tree(src_dir: str, dst_dir: str, pname: str = "") -> None:
    install_tree.copy_plugin_tree(src_dir, dst_dir, is_win=IS_WIN, pname=pname)


def enable_plugins_in_config() -> None:
    """Enable `swarm`, `omo-native`, and `omo-bundle` in `~/.gemini/config/config.json`."""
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
    for name in ("swarm", "omo-native", "omo-bundle"):
        entry = plugins.setdefault(name, {})
        if not isinstance(entry, dict):
            entry = plugins[name] = {}
        entry["enabled"] = True
    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")


def install_hc_templates() -> tuple[str, list[str]]:
    """Copy `herdr-core` Markdown templates to the OS config directory."""
    src_dir = os.path.join(REPO_ROOT, "templates", "herdr-core")
    appdata = os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming") if IS_WIN else ""
    dst_dir = os.path.join(appdata, "herdr-core", "templates") if IS_WIN else os.path.join(HOME, ".config", "herdr-core", "templates")
    return dst_dir, install_tree.copy_hc_templates(src_dir, dst_dir)


def install_statusline() -> str | None:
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
    sl_cfg = fp.statusline_config_for_os("windows" if IS_WIN else "unix")
    fp.update_json_file(os.path.join(AGY_CLI_DIR, "settings.json"), lambda obj: fp.merge_agy_statusline(obj, sl_cfg))
    install_tree.wire_local_claude_statusline(HOME, AGY_CLI_DIR, IS_WIN)
    prefs_p = os.path.join(AGY_CLI_DIR, "statusline-prefs.json")
    if not os.path.isfile(prefs_p):
        fp.update_json_file(prefs_p, lambda o: o or {"quota_mode": "bars", "quota_window": "weekly", "bar_width": 0, "show_gemini": True, "show_3p": True, "show_codex": True, "show_claude": True, "show_other_agents": True, "show_agents": True, "show_copilot": True, "show_gemini_cli": True, "show_cursor": True, "show_opencode": True, "show_amp": True, "show_cost": True, "show_reset": True, "show_ctx": False, "show_tok": False, "show_omo": True, "show_mem": True})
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Install omo-native + omo-bundle Antigravity plugins (requires omo.dev / omo-ai).")
    parser.add_argument("--check", action="store_true", help="Check omo.dev (omo-ai) prerequisite without modifying files.")
    parser.add_argument("--install-omo", action="store_true", help="Install/upgrade global omo-ai via bun if missing.")
    parser.add_argument("--upgrade-omo", action="store_true", help="Run omo_sync.py --upgrade instead of --sync.")
    parser.add_argument("--with-hc-templates", action="store_true", help="Install 16 herdr-core (hc) agent templates (auto-enabled when hc is installed).")
    parser.add_argument("--no-hc-templates", action="store_true", help="Skip installing herdr-core (hc) agent templates.")
    parser.add_argument("--with-statusline", action="store_true", help="Install cross-platform statusline.py and configure settings.json.")
    parser.add_argument("--install-cli", action="store_true", help="Install `agy-omo` launcher into ~/.local/bin/.")
    parser.add_argument("--with-full-permissions", action="store_true", help="Register full-permission env vars, shell profiles, and CLI configs.")
    parser.add_argument("--no-full-permissions", action="store_true", help="Skip full-permission registration even when requested.")
    parser.add_argument("--with-fap", action="store_true", help="Install or update `sisyphuslabs/fap-drivers` and link skill directories.")
    parser.add_argument("--no-default-agent", action="store_true", help="Skip configuring shell profiles and default Orchestrator (Neon) model.")
    parser.add_argument("--no-fleet", "--local-only", dest="no_fleet", action="store_true", help="Skip automatic `hc` fleet deployment after local install.")
    args = parser.parse_args()

    prereqs = check_prereqs()
    if args.check:
        print(json.dumps(prereqs, indent=2, ensure_ascii=False))
        return 0 if prereqs["omo_ai_installed"] else 2

    if not prereqs["omo_ai_installed"]:
        if args.install_omo or args.upgrade_omo:
            bun_val = prereqs["bun"]
            install_or_upgrade_omo(bun_val if isinstance(bun_val, str) else None)
            prereqs = check_prereqs()
        else:
            sys.stderr.write(
                "[ERROR] `omo.dev` (`omo-ai`) is required before installing this plugin suite.\n"
                f"Expected at: {prereqs['omo_ai_root']}\n\n"
                "Install omo.dev first:\n"
                "  1) Install Bun & omo-ai:  bun add -g omo-ai\n"
                "     (or official script: curl -fsSL https://omo.dev/install.sh | bash)\n"
                "  2) Re-run:                python3 install.py\n"
                "  Or let this script install it: python3 install.py --install-omo\n"
            )
            return 2

    os.makedirs(PLUGINS_DIR, exist_ok=True)
    for pname in ("omo-native", "omo-bundle"):
        _copy_plugin_tree(os.path.join(REPO_ROOT, "plugins", pname), os.path.join(PLUGINS_DIR, pname), pname=pname)
    enable_plugins_in_config()

    extras: dict[str, object] = {}  # noqa: OBJECT_OK
    if (args.with_hc_templates or prereqs["hc"]) and not args.no_hc_templates:
        tdir, tfiles = install_hc_templates()
        extras["hc_templates"] = {"dir": tdir, "count": len(tfiles)}
    if args.with_statusline:
        sl = install_statusline()
        if sl:
            extras["statusline"] = sl
    if args.install_cli:
        extras["cli"] = install_cli_shim()
    scripts_dir = os.path.join(PLUGINS_DIR, "omo-native", "scripts")
    if scripts_dir not in sys.path:
        sys.path.insert(0, scripts_dir)
    import agy_omo_config
    cfg_path, cfg_created = agy_omo_config.ensure_default_agy_omo_config()
    extras["agy_omo_config"] = {"path": cfg_path, "created": cfg_created}
    import fap_installer
    if args.with_fap:
        extras["fap_drivers"] = fap_installer.install_or_update()
    else:
        extras["fap_drivers"] = fap_installer.status()
    if args.with_full_permissions and not args.no_full_permissions:
        extras["full_permissions"] = fp.apply_local_full_permissions()
    elif not args.no_default_agent:
        extras["default_agent"] = fp.apply_local_default_agent()

    sync_script = os.path.join(PLUGINS_DIR, "omo-native", "scripts", "omo_sync.py")
    sync_flag = "--upgrade" if args.upgrade_omo else "--sync"
    sync_res = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", sync_script, sync_flag],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=dict(os.environ, OMO_IN_FLEET_DEPLOY="1"),
    )
    if sync_res.returncode != 0:
        sys.stderr.write(sync_res.stderr or sync_res.stdout)
        return sync_res.returncode

    if not args.no_fleet and prereqs["hc"] and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1":
        extras["fleet_deploy"] = install_tree.run_auto_fleet_deploy(os.path.join(PLUGINS_DIR, "omo-native", "scripts", "deploy_hc_fleet.py"), upgrade_omo=args.upgrade_omo)

    doctor_script = os.path.join(PLUGINS_DIR, "omo-native", "scripts", "doctor.py")
    doc_res = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", doctor_script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    usable = probe_usable_agents()
    summary_parts = [f"{k}={'OK' if (usable.get(k) or {}).get('usable') else (usable.get(k) or {}).get('reason', 'off')}" for k in ("omo", "codex", "claude", "agy", "hc")]
    sys.stderr.write("[agy-omo] Usable tools: " + " | ".join(summary_parts) + "\n")

    report: dict[str, object] = {  # noqa: OBJECT_OK
        "ok": doc_res.returncode == 0, "omo_ai_version": get_omo_version(), "extras": extras, "usable_agents": usable,
        "omo_sync": json.loads(sync_res.stdout) if sync_res.stdout.strip().startswith("{") else sync_res.stdout,
        "doctor": json.loads(doc_res.stdout) if doc_res.stdout.strip().startswith("{") else doc_res.stdout,
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return doc_res.returncode


if __name__ == "__main__":
    sys.exit(main())
