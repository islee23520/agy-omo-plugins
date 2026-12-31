#!/usr/bin/env python3
"""Binary discovery, auth checks, and live readiness probing for external coding harnesses."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Final

import agent_cache
import agy_omo_config
import harness_registry as hr
import omo_paths
from agent_cache import (
    CLAUDE_COOLDOWN_SECONDS,
    CODEX_TIER_CANDIDATES,
    HOME,
    READINESS_CACHE_PATH,
    clear_cooldown,
    get_active_cooldown,
    load_codex_cached_models,
    normalize_codex_model_and_tier,
    record_harness_cooldown,
    resolve_codex_model,
    split_codex_fast_slug,
)

IS_WIN: Final[bool] = os.name == "nt"
DEFAULT_AGY_CLAUDE_3P_MODELS: Final[list[str]] = [
    "claude-opus-5-5-high", "claude-opus-5-5-medium", "claude-opus-5-5-low",
    "claude-sonnet-5-5-high", "claude-sonnet-5-5-medium", "claude-sonnet-5-5-low",
]

__all__ = [
    "CLAUDE_COOLDOWN_SECONDS", "CODEX_TIER_CANDIDATES", "HOME", "IS_WIN", "READINESS_CACHE_PATH",
    "_extended_env", "_probe_version", "clear_cooldown", "find_binary", "get_active_cooldown",
    "list_hc_templates", "load_codex_cached_models", "normalize_codex_model_and_tier", "probe_harnesses", "record_harness_cooldown",
    "resolve_codex_model", "split_codex_fast_slug",
]


def _extra_bin_dirs() -> list[str]:
    if IS_WIN:
        appdata = os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming")
        localapp = os.environ.get("LOCALAPPDATA") or os.path.join(HOME, "AppData", "Local")
        return [
            os.path.join(HOME, ".local", "bin"), os.path.join(appdata, "npm"), r"C:\nvm4w\nodejs",
            os.path.join(localapp, "Programs", "herdr-core"), os.path.join(localapp, "Microsoft", "WinGet", "Links"),
        ]
    return [os.path.join(HOME, ".local", "bin"), os.path.join(HOME, ".bun", "bin"), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"]


def _extended_env() -> dict[str, str]:
    if not IS_WIN:
        return omo_paths.extended_env(tuple(d for d in _extra_bin_dirs() if os.path.isdir(d)))
    cur_parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    seen = {os.path.normcase(os.path.normpath(p)) for p in cur_parts}
    extra: list[str] = []
    for d in _extra_bin_dirs():
        norm = os.path.normcase(os.path.normpath(d))
        if os.path.isdir(d) and norm not in seen:
            seen.add(norm)
            extra.append(d)
    return dict(os.environ, PATH=os.pathsep.join(cur_parts + extra))


def find_binary(name: str) -> str | None:
    """Locate an executable on the extended PATH or standard OS locations."""
    env = _extended_env()
    if IS_WIN:
        # Honor PATH directory precedence and PATHEXT so shims earlier in PATH beat later stale .exe installs.
        found = shutil.which(name, path=env["PATH"])
        if found:
            return found
        pathext = {e.strip().lower() for e in env.get("PATHEXT", "").split(";") if e.strip()}
        exts = [".exe", ".cmd", ".bat", ""]
        extra_which_exts = [e for e in (".exe", ".cmd", ".bat") if e not in pathext]
    else:
        exts = [""]
        extra_which_exts = [""]
    for ext in extra_which_exts:
        found = shutil.which(name + ext, path=env["PATH"])
        if found:
            return found
    for d in _extra_bin_dirs():
        for ext in exts:
            cand = os.path.join(d, name + ext)
            if os.path.isfile(cand) and (IS_WIN or os.access(cand, os.X_OK)):
                return cand
    if IS_WIN and name == "agy":
        winget_pkg = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.join(HOME, "AppData", "Local"), "Microsoft", "WinGet", "Packages")
        if os.path.isdir(winget_pkg):
            for entry in os.listdir(winget_pkg):
                if "AntigravityCLI" in entry:
                    cand = os.path.join(winget_pkg, entry, "agy.exe")
                    if os.path.isfile(cand):
                        return cand
    return None


def list_hc_templates() -> list[str]:
    """List installed herdr-core template names."""
    tdir = (
        os.path.join(os.environ.get("APPDATA") or os.path.join(HOME, "AppData", "Roaming"), "herdr-core", "templates")
        if IS_WIN
        else os.path.join(HOME, ".config", "herdr-core", "templates")
    )
    return sorted(os.path.splitext(f)[0] for f in os.listdir(tdir) if f.endswith(".md")) if os.path.isdir(tdir) else []


def _codex_auth_ready() -> bool:
    return bool(os.path.isfile(os.path.join(HOME, ".codex", "auth.json")) or os.environ.get("OPENAI_API_KEY") or os.environ.get("CODEX_API_KEY") or load_codex_cached_models())


def _claude_auth_ready() -> bool:
    if os.path.isfile(os.path.join(HOME, ".claude", ".credentials.json")) or os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return True
    claude_json = os.path.join(HOME, ".claude.json")
    if os.path.isfile(claude_json):
        try:
            with open(claude_json, encoding="utf-8", errors="replace") as f:
                data = json.load(f)
            if isinstance(data, dict) and data.get("oauthAccount"):
                return True
        except (OSError, json.JSONDecodeError):
            return False
    if sys.platform == "darwin":
        try:
            return subprocess.run(["security", "find-generic-password", "-s", "Claude Code-credentials"], stdin=subprocess.DEVNULL, capture_output=True, timeout=1.5).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False
    return False


def _agy_auth_ready() -> bool:
    cli_dir = Path(HOME) / ".gemini" / "antigravity-cli"
    return (cli_dir / "installation_id").is_file() or (cli_dir / "settings.json").is_file()


def _probe_version(bin_path: str) -> str | None:
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if IS_WIN else 0
        res = subprocess.run(
            [bin_path, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=(1.5 if IS_WIN else 3),
            env=_extended_env(),
            creationflags=flags,
        )
        out = (res.stdout or res.stderr or "").strip().splitlines()
        return out[0][:120] if out else None
    except (OSError, subprocess.SubprocessError):
        return None


def _probe_agy_claude3p_models(agy_bin: str) -> list[str]:
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if IS_WIN else 0
        res = subprocess.run(
            [agy_bin, "models"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=(4 if IS_WIN else 10),
            env=_extended_env(),
            creationflags=flags,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    models = []
    for line in (res.stdout or "").splitlines():
        tok = re.sub(r"\x1b\[[0-9;]*[A-Za-z]|\r", "", line).strip().split()[:1]
        if tok and tok[0].startswith(("claude-opus-", "claude-sonnet-")):
            models.append(tok[0])
    return sorted(set(models))


def probe_harnesses(live_check: bool = False) -> dict[str, dict[str, object]]:  # noqa: OBJECT_OK
    """Probe usability of `omo`, `codex`, `claude`, `agy`, `gemini`, `grok`, and `hc` on this machine."""
    omo_root = omo_paths.resolve_omo_root()
    omo_ver = omo_paths.resolve_omo_version()
    omo_ok = bool(omo_ver and os.path.isdir(os.path.join(omo_root, "plugin", "skills")))

    disabled = set(agy_omo_config.get_disabled_harnesses())
    codex_bin, claude_bin, agy_bin, gemini_bin, omo_bin, grok_bin, hc_bin = (find_binary(n) for n in ("codex", "claude", "agy", "gemini", "omo", "grok", "hc"))
    codex_auth = _codex_auth_ready() if (codex_bin and "codex" not in disabled) else False
    claude_auth = _claude_auth_ready() if (claude_bin and "claude" not in disabled) else False
    claude_cd = get_active_cooldown("claude") if "claude" not in disabled else None
    agy_auth = _agy_auth_ready() if (agy_bin and "agy" not in disabled) else False
    gemini_auth = hr.is_gemini_auth_ready(home=HOME) if (gemini_bin and "gemini" not in disabled) else False
    omo_auth = hr.is_omo_auth_ready(home=HOME) if (omo_bin and "omo" not in disabled) else False
    grok_auth = hr.is_grok_auth_ready(home=HOME) if (grok_bin and "grok" not in disabled) else False
    omo_cli_usable = bool(omo_bin and omo_ok and omo_auth)
    agy_models = _probe_agy_claude3p_models(agy_bin) if (live_check and agy_bin and "agy" not in disabled) else list(DEFAULT_AGY_CLAUDE_3P_MODELS)

    harnesses: dict[str, dict[str, object]] = {  # noqa: OBJECT_OK
        "omo": {"installed": omo_ok, "optional": True, "cliInstalled": bool(omo_bin), "authReady": omo_auth, "usable": omo_cli_usable, "version": omo_ver, "path": omo_bin, "reason": "ready (optional)" if omo_cli_usable else ("not installed (optional)" if not omo_ok else ("omo binary not installed (optional)" if not omo_bin else "auth marker missing (optional)"))},
        "codex": {"installed": bool(codex_bin), "usable": bool(codex_bin and codex_auth), "path": codex_bin, "authReady": codex_auth, "models": {t: resolve_codex_model(t) for t in ("astra", "sol", "luna")} if codex_bin else {}, "reason": "ready" if (codex_bin and codex_auth) else ("not installed" if not codex_bin else "auth marker missing")},
        "claude": {"installed": bool(claude_bin), "usable": bool(claude_bin and claude_auth and not claude_cd), "path": claude_bin, "authReady": claude_auth, "cooldown": claude_cd, "reason": f"cooldown ({claude_cd['remainingSeconds']}s left)" if claude_cd else ("ready" if (claude_bin and claude_auth) else ("not installed" if not claude_bin else "auth marker missing"))},
        "agy": {"installed": bool(agy_bin), "usable": bool(agy_bin and agy_auth and agy_models), "path": agy_bin, "authReady": agy_auth, "claude3pModels": agy_models if (agy_bin and agy_auth) else [], "reason": "ready (3P Claude quota)" if (agy_bin and agy_auth and agy_models) else ("not installed" if not agy_bin else "auth marker missing")},
        "gemini": {"installed": bool(gemini_bin), "usable": bool(gemini_bin and gemini_auth), "path": gemini_bin, "authReady": gemini_auth, "transport": "headless-json", "reason": "ready (headless JSON / OAuth)" if (gemini_bin and gemini_auth) else ("not installed" if not gemini_bin else "auth marker missing")},
        "grok": {"installed": bool(grok_bin), "usable": bool(grok_bin and grok_auth), "path": grok_bin, "authReady": grok_auth, "transport": "hc-tui", "reason": "ready" if (grok_bin and grok_auth) else ("not installed" if not grok_bin else "auth marker missing")},
        "hc": {"installed": bool(hc_bin), "usable": bool(hc_bin), "path": hc_bin, "templates": list_hc_templates(), "reason": "ready" if hc_bin else "not installed"},
    }
    for d_name in disabled:
        if d_name in harnesses:
            harnesses[d_name]["usable"] = False
            harnesses[d_name]["disabled"] = True
            harnesses[d_name]["reason"] = "disabled in agy-omo.jsonc"
    cache_data = agent_cache.load_readiness_cache()
    prev_h = cache_data.get("harnesses") if isinstance(cache_data.get("harnesses"), dict) else {}
    if live_check:
        for k in ("codex", "claude", "agy", "gemini", "grok", "hc"):
            p = harnesses[k].get("path")
            if isinstance(p, str) and k not in disabled:
                harnesses[k]["version"] = _probe_version(p)
    else:
        for k in ("codex", "claude", "agy", "gemini", "grok", "hc"):
            old_ent = prev_h.get(k)
            if isinstance(old_ent, dict) and isinstance(old_ent.get("version"), str):
                harnesses[k]["version"] = old_ent["version"]
    now = time.time()
    in_pytest_default = bool(os.environ.get("PYTEST_CURRENT_TEST", "").strip()) and agent_cache.READINESS_CACHE_PATH == READINESS_CACHE_PATH
    changed = any((prev_h.get(k) or {}).get("usable") != harnesses[k].get("usable") or (prev_h.get(k) or {}).get("reason") != harnesses[k].get("reason") for k in harnesses if isinstance(prev_h.get(k), dict) or harnesses[k].get("disabled"))
    should_persist = live_check or (not in_pytest_default and (changed or not cache_data.get("checkedAt") or (now - float(cache_data.get("checkedAt") or 0)) >= 300))
    if should_persist:
        cache_data["checkedAt"] = int(now)
        cache_data["harnesses"] = harnesses
        agent_cache.save_readiness_cache(cache_data)
    return harnesses
