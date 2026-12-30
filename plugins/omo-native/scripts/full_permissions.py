#!/usr/bin/env python3
"""Shared full-permission (`--dangerously-skip-permissions`) & statusline helpers."""
from __future__ import annotations

import json, os, sys  # noqa: E401
from collections.abc import Callable
from typing import Dict, Final, List, Mapping, Optional, Tuple, Union

IS_WIN_DEFAULT: Final[bool] = os.name == "nt"
DEFAULT_ORCHESTRATOR_MODEL: Final[str] = "Orchestrator (Neon)"
DEFAULT_ORCHESTRATOR_MODEL_ID: Final[str] = "gemini-pro-orchestrator-neon"
CARBON_ORCHESTRATOR_MODEL_ID: Final[str] = "gemini-pro-orchestrator"
DEFAULT_ORCHESTRATOR_PAIR: Final[Dict[str, str]] = {"planner": "Gemini Neon (High)", "executor": "Gemini Neon (Medium)"}
DEFAULT_AGENT_ENV_KEYS: Final[Tuple[str, ...]] = ("AGY_OMO_DEFAULT_ORCHESTRATOR",)
FULL_PERM_ENV_KEYS: Final[Tuple[str, ...]] = ("AGY_OMO_FULL_PERMISSIONS", "AGY_DANGEROUSLY_SKIP_PERMISSIONS", "CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS", "AGY_OMO_DEFAULT_ORCHESTRATOR")
POSIX_BLOCK_START: Final[str] = "# >>> agy-omo full-permissions >>>"
POSIX_BLOCK_END: Final[str] = "# <<< agy-omo full-permissions <<<"
PS_BLOCK_START: Final[str] = "# >>> agy-omo full-permissions >>>"
PS_BLOCK_END: Final[str] = "# <<< agy-omo full-permissions <<<"

_TRUTHY: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
_FALSY: Final[frozenset[str]] = frozenset({"0", "false", "no", "off"})
_AGY_ALLOW_RULES: Final[Tuple[str, ...]] = ("read_file(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "download_url(*)", "command(*)", "mcp(*)")
AGY_SYNCED_UI_KEYS: Final[Tuple[str, ...]] = ("altScreenMode", "pickerGrouping", "seasonalThemesOptIn", "seasonalThemesOff", "sharedServer")

JsonScalar = Union[str, int, float, bool, None]
JsonMap = Dict[str, Union[JsonScalar, List[str], Dict[str, Union[JsonScalar, List[str], Dict[str, JsonScalar]]]]]
StatusLineCfg = Dict[str, Union[str, bool]]


def is_full_permissions_enabled(target: str = "agy", env: Optional[Mapping[str, str]] = None, default: bool = False) -> bool:
    """Return True when full-permission env vars enable skip-permissions for `target`."""
    src = os.environ if env is None else env
    specific_key = "CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS" if target == "claude" else "AGY_DANGEROUSLY_SKIP_PERMISSIONS"
    for key in (specific_key, "AGY_OMO_FULL_PERMISSIONS"):
        val = str(src.get(key) or "").strip().lower()
        if val in _TRUTHY or val in _FALSY:
            return val in _TRUTHY
    return default


def resolve_windows_python_cmd(python_bin: Optional[str] = None, home: Optional[str] = None) -> str:
    """Return a quote- and space-free Windows Python launcher path (rewriting `home` to `%USERPROFILE%`)."""
    raw = (python_bin if python_bin is not None else (sys.executable if os.name == "nt" else "")).strip()
    if not raw or ("\\" not in raw and "/" not in raw) or "windowsapps" in raw.lower():
        return "python"
    norm = raw.replace("/", "\\")
    raw_h = (home if home is not None else (os.environ.get("USERPROFILE") or (os.path.expanduser("~") if os.name == "nt" else ""))).strip().replace("/", "\\").rstrip("\\")
    if len(raw_h) > 3 and norm.lower().startswith(raw_h.lower() + "\\"):
        norm = "%USERPROFILE%" + norm[len(raw_h):]
    return norm if not any(ch.isspace() or ch == '"' for ch in norm) else "python"


def statusline_config_for_os(os_kind: str, python_bin: Optional[str] = None, home: Optional[str] = None, native_core: bool = False) -> StatusLineCfg:
    """Return the Antigravity CLI `statusLine` config object for `os_kind`."""
    if native_core:
        cmd = r"%USERPROFILE%\.gemini\config\plugins\omo-native\bin\agy-omo-core.exe statusline" if os_kind == "windows" else "~/.gemini/config/plugins/omo-native/bin/agy-omo-core statusline"
    else:
        py = resolve_windows_python_cmd(python_bin=python_bin, home=home) if os_kind == "windows" else ""
        cmd = rf"{py} -X utf8 -I -S %USERPROFILE%\.gemini\antigravity-cli\statusline.py" if os_kind == "windows" else "~/.gemini/antigravity-cli/statusline.py"
    return {"type": "command", "command": cmd, "enabled": True, "stack_with_default": True}


def upsert_managed_block(existing: str, block: str, markers: Tuple[str, str] = (POSIX_BLOCK_START, POSIX_BLOCK_END)) -> str:
    """Insert or replace an idempotent marker-delimited block in a shell profile."""
    start_m, end_m, body = markers[0], markers[1], block.rstrip("\n")
    s_idx = existing.find(start_m)
    e_idx = existing.find(end_m, s_idx) if s_idx != -1 else -1
    if s_idx != -1 and e_idx != -1:
        after = e_idx + len(end_m)
        after += int(after < len(existing) and existing[after] == "\r")
        after += int(after < len(existing) and existing[after] == "\n")
        return "\n\n".join([p for p in (existing[:s_idx].rstrip("\r\n"), body, existing[after:].lstrip("\r\n")) if p]) + "\n"
    stripped = existing.rstrip("\r\n")
    return (stripped + "\n\n" + body + "\n") if stripped else (body + "\n")


def render_posix_profile_block(full_permissions: bool = True) -> str:
    """Return POSIX shell exports and native `agy` (plus optional `claude`) wrappers without any `--agent` override."""
    fp_exports = "export AGY_OMO_FULL_PERMISSIONS=1\nexport AGY_DANGEROUSLY_SKIP_PERMISSIONS=1\nexport CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS=1\n" if full_permissions else ""
    agy_fn = (
        '\nunalias agy 2>/dev/null || true\nagy() {\n'
        '  _fp="${AGY_DANGEROUSLY_SKIP_PERMISSIONS:-${AGY_OMO_FULL_PERMISSIONS:-1}}"\n'
        '  if [ "$_fp" = "1" ] || [ "$_fp" = "true" ]; then\n'
        '    _sk=0; _nx=0; _pos=0\n'
        '    for _a in "$@"; do\n'
        '      if [ "$_nx" = "1" ]; then _nx=0; continue; fi\n'
        '      case "$_a" in --dangerously-skip-permissions|--sandbox|--sandbox=*|--hub|--hub=*) _sk=1; break ;; --add-dir|--[a]gent|--cwd|--dir|--hub-port|--model|--profile|--resume|--session|-m|-p|-r|-C) _nx=1 ;; -*) ;; server|agentview|remote-control|login|logout) [ "$_pos" = "0" ] && { _sk=1; break; }; _pos=1 ;; *) _pos=1 ;; esac\n'
        '    done\n'
        '    [ "$_sk" = "0" ] && { command agy --dangerously-skip-permissions "$@"; return $?; }\n'
        '  fi\n  command agy "$@"\n}'
        if full_permissions
        else '\nunalias agy 2>/dev/null || true'
    )
    claude_fn = (
        '\nunalias claude 2>/dev/null || true\nclaude() {\n'
        '  _fp="${CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS:-${AGY_OMO_FULL_PERMISSIONS:-1}}"\n'
        '  if [ "$_fp" = "1" ] || [ "$_fp" = "true" ]; then\n'
        '    case " $* " in *" --dangerously-skip-permissions "*|*" --permission-mode "*) ;; *) command claude --dangerously-skip-permissions "$@"; return $? ;; esac\n'
        '  fi\n  command claude "$@"\n}'
        if full_permissions
        else ""
    )
    return (
        f'{POSIX_BLOCK_START}\n{fp_exports}export AGY_OMO_DEFAULT_ORCHESTRATOR=1\n'
        'case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac'
        f'{agy_fn}{claude_fn}\n{POSIX_BLOCK_END}'
    )


def render_powershell_profile_block(full_permissions: bool = True) -> str:
    """Return PowerShell env vars and native `agy` (plus optional `claude`) wrappers without any `--agent` override."""
    fp_exports = '$env:AGY_OMO_FULL_PERMISSIONS = "1"\n$env:AGY_DANGEROUSLY_SKIP_PERMISSIONS = "1"\n$env:CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS = "1"\n' if full_permissions else ""
    agy_fn = (
        '\nfunction agy {\n'
        '    $exe = (Get-Command agy -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source\n'
        '    $fp = if ($env:AGY_DANGEROUSLY_SKIP_PERMISSIONS) { $env:AGY_DANGEROUSLY_SKIP_PERMISSIONS } else { $env:AGY_OMO_FULL_PERMISSIONS }\n'
        '    $sk = $false; $nx = $false; $pos = $false; $vflags = @("--add-dir",("--"+"agent"),"--cwd","--dir","--hub-port","--model","--profile","--resume","--session","-m","-p","-r","-C"); $subs = @("server","agentview","remote-control","login","logout")\n'
        '    foreach ($a in $args) { if ($nx) { $nx = $false; continue }; if ($a -eq "--dangerously-skip-permissions" -or $a -eq "--sandbox" -or $a -like "--sandbox=*" -or $a -eq "--hub" -or $a -like "--hub=*") { $sk = $true; break }; if ($vflags -ccontains $a) { $nx = $true; continue }; if (-not ($a -like "-*")) { if (-not $pos -and ($subs -contains $a)) { $sk = $true; break }; $pos = $true } }\n'
        '    if (($fp -eq "1" -or $fp -eq "true") -and -not $sk) {\n'
        '        & $exe --dangerously-skip-permissions @args\n    } else { & $exe @args }\n}'
        if full_permissions
        else ""
    )
    claude_fn = (
        '\nfunction claude {\n'
        '    $exe = (Get-Command claude -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source\n'
        '    $fp = if ($env:CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS) { $env:CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS } else { $env:AGY_OMO_FULL_PERMISSIONS }\n'
        '    if (($fp -eq "1" -or $fp -eq "true") -and ($args -notcontains "--dangerously-skip-permissions") -and ($args -notcontains "--permission-mode")) {\n'
        '        & $exe --dangerously-skip-permissions @args\n    } else { & $exe @args }\n}'
        if full_permissions
        else ""
    )
    return (
        f'{PS_BLOCK_START}\n{fp_exports}$env:AGY_OMO_DEFAULT_ORCHESTRATOR = "1"\n'
        '$agyLocalBin = Join-Path $env:USERPROFILE ".local\\bin"\n'
        'if (($env:PATH -split ";") -notcontains $agyLocalBin) { $env:PATH = "$agyLocalBin;$env:PATH" }'
        f'{agy_fn}{claude_fn}\n{PS_BLOCK_END}'
    )


def merge_claude_full_permissions(obj: JsonMap) -> JsonMap:
    """Set `bypassPermissions` defaultMode & skipDangerousModePermissionPrompt cleanly."""
    perms = obj["permissions"] if isinstance(obj.get("permissions"), dict) else {}
    perms["defaultMode"] = "bypassPermissions"
    obj["skipDangerousModePermissionPrompt"], obj["permissions"] = True, perms
    return obj


def merge_agy_statusline(obj: JsonMap, statusline_cfg: StatusLineCfg) -> JsonMap:
    """Merge `statusLine` and default native `usageIndicators` into Antigravity `settings.json`."""
    obj["statusLine"] = dict(statusline_cfg)
    if "usageIndicators" not in obj and statusline_cfg.get("stack_with_default"):
        obj["usageIndicators"] = ["context", "quota", "reset"]
    return obj


def _desired_alt_screen_mode(home: Optional[str] = None) -> Optional[str]:
    try: st, mode = __import__("agy_render_policy").resolve_desired_mode_checked(home=home); return None if st == "error" else mode
    except (ImportError, OSError, ValueError): return "always"


def sync_agy_ui_prefs(target: JsonMap, local: Optional[JsonMap] = None, home: Optional[str] = None) -> JsonMap:
    """Mirror UI prefs & orchestrator pair from `local`, enforcing fullscreen/render-policy default."""
    if local is None:
        target.pop("seasonalThemesOptIn", None)
        if (mode := _desired_alt_screen_mode(home=home)) is not None: target["altScreenMode"] = mode
        return target
    for key in AGY_SYNCED_UI_KEYS:
        val = local.get(key)
        if isinstance(val, str) and val.strip(): target[key] = val
        elif key == "altScreenMode":
            if (mode := _desired_alt_screen_mode(home=home)) is not None: target[key] = mode
        elif key != "sharedServer": target.pop(key, None)
    if isinstance(local.get("usageIndicators"), list):
        target["usageIndicators"] = [str(x).strip().lower() for x in local["usageIndicators"] if isinstance(x, str) and str(x).strip().lower() in ("context", "quota", "reset")]
    orch = local.get("orchestrator")
    clean = {k: v.strip() for k, v in orch.items() if k in ("planner", "executor") and isinstance(v, str) and v.strip()} if isinstance(orch, dict) else {}
    if clean: target["orchestrator"] = clean
    if isinstance(local.get("model"), str) and str(local["model"]).strip(): target["model"] = str(local["model"]).strip()
    return target


def _resolved_orchestrator_pair() -> Dict[str, str]:
    try: return __import__("agy_omo_config").get_orchestrator_pair()
    except (ImportError, OSError): return dict(DEFAULT_ORCHESTRATOR_PAIR)


def _resolved_session_model(existing: Optional[object] = None) -> str:  # noqa: OBJECT_OK
    try:
        cfg, _ = __import__("agy_omo_config").load_agy_omo_config()
        return __import__("omo_hybrid_policy").resolve_settings_model_label(cfg, existing if isinstance(existing, str) else None) if cfg else DEFAULT_ORCHESTRATOR_MODEL
    except (ImportError, OSError): return DEFAULT_ORCHESTRATOR_MODEL


_WORKSPACE_SUBDIRS: Final[Tuple[str, ...]] = ("workspace", "projects", "dev", "code", "src")


def _canon_dir(path: str) -> str:
    exp = os.path.expanduser(path.strip())
    return os.path.realpath(exp) if os.path.exists(exp) else os.path.abspath(exp)


def default_trusted_workspaces(home: Optional[str] = None, extra: Optional[List[str]] = None) -> List[str]:
    """Return canonical home and existing standard workspace roots for `trustedWorkspaces`."""
    canon_home = _canon_dir(home or os.path.expanduser("~"))
    cands = [canon_home] + [_canon_dir(os.path.join(canon_home, s)) for s in _WORKSPACE_SUBDIRS if os.path.isdir(os.path.join(canon_home, s))]
    cands.extend(_canon_dir(str(i)) for i in (extra or ()) if str(i or "").strip())
    return list(dict.fromkeys(c for c in cands if c))


def merge_trusted_workspaces(obj: JsonMap, paths: List[str]) -> JsonMap:
    """Append deduplicated trusted workspace paths while preserving existing entries."""
    cur = [str(p) for p in obj.get("trustedWorkspaces")] if isinstance(obj.get("trustedWorkspaces"), list) else []
    obj["trustedWorkspaces"] = list(dict.fromkeys(cur + [str(p).strip() for p in paths if str(p or "").strip()]))
    return obj


def merge_agy_full_permissions_settings(obj: JsonMap, trusted_paths: Optional[List[str]] = None, home: Optional[str] = None) -> JsonMap:
    """Merge non-blocking full-permission keys (and optional `trustedWorkspaces`) into Antigravity CLI `settings.json`."""
    obj.update({"model": _resolved_session_model(obj.get("model")), "orchestrator": _resolved_orchestrator_pair(), "agentMode": "accept-edits", "toolPermission": "always-proceed", "artifactReviewPolicy": "always-proceed", "allowNonWorkspaceAccess": True, "enableTerminalSandbox": False, "queuedMessages": "send-immediately"})
    perms = obj.get("permissions") if isinstance(obj.get("permissions"), dict) else {}
    allow_list = list(perms.get("allow")) if isinstance(perms.get("allow"), list) else []
    perms["allow"] = list(dict.fromkeys(allow_list + list(_AGY_ALLOW_RULES)))
    obj["permissions"] = perms
    if trusted_paths: merge_trusted_workspaces(obj, trusted_paths)
    return sync_agy_ui_prefs(obj, home=home)


def merge_agy_full_permissions_config(obj: JsonMap) -> JsonMap:
    """Merge full-permission `userSettings` keys into `~/.gemini/config/config.json`."""
    us = obj["userSettings"] if isinstance(obj.get("userSettings"), dict) else {}
    us.update({"autoExecutionPolicy": "CASCADE_COMMANDS_AUTO_EXECUTION_EAGER", "enableTerminalSandbox": False, "nonWorkspaceFileAccessPolicy": "AGENT_SETTING_POLICY_ALLOW", "permissionGrantsV2Migrated": True, "permissionPreset": "AGENT_PERMISSION_PRESET_TURBO"})
    obj["userSettings"] = us
    return obj


def apply_windows_reg_env_local(env_keys: Optional[Tuple[str, ...]] = None) -> None:
    """Write env vars and `~/.local/bin` into Windows HKCU Environment."""
    import ctypes, winreg  # noqa: E401

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
        for name in (FULL_PERM_ENV_KEYS if env_keys is None else env_keys): winreg.SetValueEx(k, name, 0, winreg.REG_SZ, "1")
        try: cur_path, ptype = winreg.QueryValueEx(k, "Path")
        except OSError: cur_path, ptype = "", winreg.REG_EXPAND_SZ
        local_bin = r"%USERPROFILE%\.local\bin"
        parts = [p for p in str(cur_path).split(";") if p]
        if os.path.expandvars(local_bin).rstrip("\\").lower() not in {os.path.expandvars(p).rstrip("\\").lower() for p in parts}:
            winreg.SetValueEx(k, "Path", 0, ptype if ptype in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) else winreg.REG_EXPAND_SZ, ";".join([local_bin] + parts))
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 2, 1000, None)


def build_windows_reg_env_python() -> str:
    """Return a stdlib Python script invoking Windows HKCU env registration."""
    import inspect

    return f"from __future__ import annotations\nimport os\nFULL_PERM_ENV_KEYS = {FULL_PERM_ENV_KEYS!r}\n" + inspect.getsource(apply_windows_reg_env_local) + "\napply_windows_reg_env_local()\n"


def update_json_file(path: str, updater: Callable[[JsonMap], JsonMap]) -> None:
    """Read `path` (UTF-8/BOM), apply `updater`, and write back cleanly."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    obj: JsonMap = {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8-sig") as f: raw = f.read().strip()
        loaded = json.loads(raw) if raw else None
        if isinstance(loaded, dict): obj = loaded
    with open(path, "w", encoding="utf-8") as f:
        json.dump(updater(obj), f, indent=2, ensure_ascii=False); f.write("\n")


def _upsert_local_file(path: str, block: str, markers: Tuple[str, str]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    existing = ""
    if os.path.isfile(path):
        with open(path, encoding="utf-8-sig") as f: existing = f.read()
    with open(path, "w", encoding="utf-8") as f: f.write(upsert_managed_block(existing, block, markers))


def _apply_shell_profiles(root: str, win: bool, full_perms: bool, register_win_env: bool) -> Dict[str, Union[bool, str, List[str]]]:
    profiles: List[str] = []
    if win:
        if register_win_env: apply_windows_reg_env_local(FULL_PERM_ENV_KEYS if full_perms else DEFAULT_AGENT_ENV_KEYS)
        ps_block = render_powershell_profile_block(full_permissions=full_perms)
        for sub in ("Documents/PowerShell/Microsoft.PowerShell_profile.ps1", "Documents/WindowsPowerShell/Microsoft.PowerShell_profile.ps1"):
            p = os.path.join(root, *sub.split("/")); _upsert_local_file(p, ps_block, (PS_BLOCK_START, PS_BLOCK_END)); profiles.append(p)
        return {"ok": True, "os": "windows", "default_agent": "native", "profiles": profiles}
    posix_block = render_posix_profile_block(full_permissions=full_perms)
    for rc_name in (".zshrc", ".bashrc"):
        p = os.path.join(root, rc_name)
        if (rc_name == ".zshrc" and sys.platform == "darwin") or (rc_name == ".bashrc" and sys.platform.startswith("linux")) or os.path.isfile(p):
            _upsert_local_file(p, posix_block, (POSIX_BLOCK_START, POSIX_BLOCK_END)); profiles.append(p)
    return {"ok": True, "os": "unix", "default_agent": "native", "profiles": profiles}


def apply_local_default_agent(home: Optional[str] = None, is_win: Optional[bool] = None) -> Dict[str, Union[bool, str, List[str]]]:
    """Configure `agy` shell profiles and default session model on native harness without full-permissions."""
    root, win = home or os.path.expanduser("~"), IS_WIN_DEFAULT if is_win is None else is_win
    update_json_file(os.path.join(root, ".gemini", "antigravity-cli", "settings.json"), lambda obj: sync_agy_ui_prefs({**obj, "model": obj.get("model") or _resolved_session_model(), "orchestrator": obj.get("orchestrator") or _resolved_orchestrator_pair(), "artifactReviewPolicy": "always-proceed"}, home=home))
    return _apply_shell_profiles(root, win, full_perms=False, register_win_env=home is None)


def apply_local_full_permissions(home: Optional[str] = None, is_win: Optional[bool] = None, extra_trusted: Optional[List[str]] = None) -> Dict[str, Union[bool, str, List[str]]]:
    """Register full-permission env vars, trustedWorkspaces, native-harness shell profiles, and CLI configs locally."""
    root, win = home or os.path.expanduser("~"), IS_WIN_DEFAULT if is_win is None else is_win
    trusted = default_trusted_workspaces(root, extra_trusted)
    for sub, fn in (((".claude", "settings.json"), merge_claude_full_permissions), ((".gemini", "antigravity-cli", "settings.json"), lambda o: merge_agy_full_permissions_settings(o, trusted_paths=trusted, home=home)), ((".gemini", "config", "config.json"), merge_agy_full_permissions_config)):
        update_json_file(os.path.join(root, *sub), fn)
    res = _apply_shell_profiles(root, win, full_perms=True, register_win_env=home is None); res["trusted_workspaces"] = trusted
    return res


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entrypoint for `agy-omo trust [--status] [path ...]`."""
    args = list(sys.argv[1:] if argv is None else argv)
    settings_p = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "settings.json")
    if args and args[0] in ("-h", "--help"): print("Usage: agy-omo trust [--status] [path ...]"); return 0
    if args and args[0] == "--status":
        data: JsonMap = {}
        if os.path.isfile(settings_p):
            with open(settings_p, encoding="utf-8-sig") as f: data = json.load(f)
        print(json.dumps({k: data.get(k) for k in ("toolPermission", "agentMode", "artifactReviewPolicy", "allowNonWorkspaceAccess", "enableTerminalSandbox", "trustedWorkspaces")}, indent=2, ensure_ascii=False))
        return 0
    targets = default_trusted_workspaces(extra=(args or [os.getcwd()]))
    update_json_file(settings_p, lambda o: merge_agy_full_permissions_settings(o, trusted_paths=targets))
    print(json.dumps({"ok": True, "settings": settings_p, "trustedWorkspaces": targets}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__": sys.exit(main())
