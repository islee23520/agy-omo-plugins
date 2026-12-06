#!/usr/bin/env python3
"""Shared full-permission (`--dangerously-skip-permissions`) & statusline helpers."""
from __future__ import annotations

import json
import os
import sys
from collections.abc import Callable
from typing import Dict, Final, List, Mapping, Optional, Tuple, Union

IS_WIN_DEFAULT: Final[bool] = os.name == "nt"
DEFAULT_ORCHESTRATOR_MODEL: Final[str] = "Orchestrator (Neon)"
DEFAULT_ORCHESTRATOR_MODEL_ID: Final[str] = "gemini-pro-orchestrator-neon"
CARBON_ORCHESTRATOR_MODEL_ID: Final[str] = "gemini-pro-orchestrator"
FULL_PERM_ENV_KEYS: Final[Tuple[str, ...]] = ("AGY_OMO_FULL_PERMISSIONS", "AGY_DANGEROUSLY_SKIP_PERMISSIONS", "CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS", "AGY_OMO_DEFAULT_ORCHESTRATOR")
POSIX_BLOCK_START: Final[str] = "# >>> agy-omo full-permissions >>>"
POSIX_BLOCK_END: Final[str] = "# <<< agy-omo full-permissions <<<"
PS_BLOCK_START: Final[str] = "# >>> agy-omo full-permissions >>>"
PS_BLOCK_END: Final[str] = "# <<< agy-omo full-permissions <<<"

_TRUTHY: Final[frozenset[str]] = frozenset({"1", "true", "yes", "on"})
_FALSY: Final[frozenset[str]] = frozenset({"0", "false", "no", "off"})
_AGY_ALLOW_RULES: Final[Tuple[str, ...]] = ("read_file(*)", "write_file(*)", "read_url(*)", "execute_url(*)", "download_url(*)", "command(*)", "mcp(*)")

JsonScalar = Union[str, int, float, bool, None]
JsonMap = Dict[str, Union[JsonScalar, List[str], Dict[str, Union[JsonScalar, List[str], Dict[str, JsonScalar]]]]]
StatusLineCfg = Dict[str, Union[str, bool]]


def is_full_permissions_enabled(
    target: str = "agy",
    env: Optional[Mapping[str, str]] = None,
    default: bool = False,
) -> bool:
    """Return True when full-permission env vars enable skip-permissions for `target`."""
    src = os.environ if env is None else env
    specific_key = "CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS" if target == "claude" else "AGY_DANGEROUSLY_SKIP_PERMISSIONS"
    for key in (specific_key, "AGY_OMO_FULL_PERMISSIONS"):
        raw = src.get(key)
        if raw is not None and str(raw).strip():
            val = str(raw).strip().lower()
            if val in _TRUTHY:
                return True
            if val in _FALSY:
                return False
    return default


def statusline_config_for_os(os_kind: str) -> StatusLineCfg:
    """Return the Antigravity CLI `statusLine` config object for `os_kind`."""
    # Omit inner double quotes on Windows: hc/Go cmd /c escapes `"` as `\"`.
    cmd = r"python -X utf8 -I %USERPROFILE%\.gemini\antigravity-cli\statusline.py" if os_kind == "windows" else "~/.gemini/antigravity-cli/statusline.py"
    return {"type": "command", "command": cmd, "enabled": True, "stack_with_default": True}


def upsert_managed_block(
    existing: str,
    block: str,
    markers: Tuple[str, str] = (POSIX_BLOCK_START, POSIX_BLOCK_END),
) -> str:
    """Insert or replace an idempotent marker-delimited block in a shell profile."""
    start_m, end_m = markers
    body = block.rstrip("\n")
    s_idx = existing.find(start_m)
    e_idx = existing.find(end_m, s_idx) if s_idx != -1 else -1
    if s_idx != -1 and e_idx != -1:
        after = e_idx + len(end_m)
        if after < len(existing) and existing[after] == "\r":
            after += 1
        if after < len(existing) and existing[after] == "\n":
            after += 1
        prefix = existing[:s_idx].rstrip("\r\n")
        suffix = existing[after:].lstrip("\r\n")
        return "\n\n".join([p for p in (prefix, body, suffix) if p]) + "\n"
    stripped = existing.rstrip("\r\n")
    return (stripped + "\n\n" + body + "\n") if stripped else (body + "\n")


def render_posix_profile_block() -> str:
    """Return POSIX shell exports and `agy`/`claude` wrappers with skip-permissions + default orchestrator."""
    return f"""{POSIX_BLOCK_START}
export AGY_OMO_FULL_PERMISSIONS=1
export AGY_DANGEROUSLY_SKIP_PERMISSIONS=1
export CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS=1
export AGY_OMO_DEFAULT_ORCHESTRATOR=1
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac
unalias agy 2>/dev/null || true
agy() {{
  _fp="${{AGY_DANGEROUSLY_SKIP_PERMISSIONS:-${{AGY_OMO_FULL_PERMISSIONS:-1}}}}"
  _or="${{AGY_OMO_DEFAULT_ORCHESTRATOR:-1}}"
  _f1=""; _f2=""; _f3=""
  case "$_fp" in 1|true) case " $* " in *" --dangerously-skip-permissions "*|*" --sandbox "*) ;; *) _f1="--dangerously-skip-permissions" ;; esac ;; esac
  case "$_or" in 1|true) case " $* " in *" --agent "*|*" --agent="*|*" -h "*|*" --help "*|*" -v "*|*" --version "*) ;; *)
    case " ${{1:-}} " in *" acp "*|*" agent "*|*" agents "*|*" changelog "*|*" conversations "*|*" help "*|*" install "*|*" mcp "*|*" mic-serve "*|*" models "*|*" plugin "*|*" plugins "*|*" remote-control "*|*" update "*|*" usage "*) ;; *) _f2="--agent"; _f3="omo-orchestrator" ;; esac ;; esac ;; esac
  command agy ${{_f1:+"$_f1"}} ${{_f2:+"$_f2"}} ${{_f3:+"$_f3"}} "$@"
}}
unalias claude 2>/dev/null || true
claude() {{
  _fp="${{CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS:-${{AGY_OMO_FULL_PERMISSIONS:-1}}}}"
  if [ "$_fp" = "1" ] || [ "$_fp" = "true" ]; then
    case " $* " in *" --dangerously-skip-permissions "*|*" --permission-mode "*) ;; *) command claude --dangerously-skip-permissions "$@"; return $? ;; esac
  fi
  command claude "$@"
}}
{POSIX_BLOCK_END}"""


def render_powershell_profile_block() -> str:
    """Return PowerShell env vars and `agy`/`claude` wrappers with skip-permissions + default orchestrator."""
    return f"""{PS_BLOCK_START}
$env:AGY_OMO_FULL_PERMISSIONS = "1"
$env:AGY_DANGEROUSLY_SKIP_PERMISSIONS = "1"
$env:CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS = "1"
$env:AGY_OMO_DEFAULT_ORCHESTRATOR = "1"
$agyLocalBin = Join-Path $env:USERPROFILE ".local\\bin"
if (($env:PATH -split ";") -notcontains $agyLocalBin) {{ $env:PATH = "$agyLocalBin;$env:PATH" }}
function agy {{
    $exe = (Get-Command agy -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    $fp = if ($env:AGY_DANGEROUSLY_SKIP_PERMISSIONS) {{ $env:AGY_DANGEROUSLY_SKIP_PERMISSIONS }} else {{ $env:AGY_OMO_FULL_PERMISSIONS }}
    $or = if ($env:AGY_OMO_DEFAULT_ORCHESTRATOR) {{ $env:AGY_OMO_DEFAULT_ORCHESTRATOR }} else {{ "1" }}
    $ex = @()
    if (($fp -eq "1" -or $fp -eq "true") -and ($args -notcontains "--dangerously-skip-permissions") -and ($args -notcontains "--sandbox")) {{ $ex += "--dangerously-skip-permissions" }}
    $subs = @("acp","agent","agents","changelog","conversations","help","install","mcp","mic-serve","models","plugin","plugins","remote-control","update","usage")
    if (($or -eq "1" -or $or -eq "true") -and ($args -notcontains "--agent") -and -not ($args | Where-Object {{ $_ -like "--agent=*" }}) -and -not ($args | Where-Object {{ $_ -in @("-h","--help","-v","--version") }}) -and -not ($args.Count -gt 0 -and $subs -contains [string]$args[0])) {{
        $ex += @("--agent", "omo-orchestrator")
    }}
    & $exe @ex @args
}}
function claude {{
    $exe = (Get-Command claude -CommandType Application -ErrorAction Stop | Select-Object -First 1).Source
    $fp = if ($env:CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS) {{ $env:CLAUDE_DANGEROUSLY_SKIP_PERMISSIONS }} else {{ $env:AGY_OMO_FULL_PERMISSIONS }}
    if (($fp -eq "1" -or $fp -eq "true") -and ($args -notcontains "--dangerously-skip-permissions") -and ($args -notcontains "--permission-mode")) {{
        & $exe --dangerously-skip-permissions @args
    }} else {{ & $exe @args }}
}}
{PS_BLOCK_END}"""


def merge_claude_full_permissions(obj: JsonMap) -> JsonMap:
    """Set `bypassPermissions` defaultMode & skipDangerousModePermissionPrompt cleanly."""
    obj["skipDangerousModePermissionPrompt"] = True
    perms = obj.get("permissions")
    if not isinstance(perms, dict):
        perms = {}
        obj["permissions"] = perms
    perms["defaultMode"] = "bypassPermissions"
    return obj


def merge_agy_statusline(obj: JsonMap, statusline_cfg: StatusLineCfg) -> JsonMap:
    """Merge `statusLine` configuration into Antigravity CLI `settings.json`."""
    obj["statusLine"] = dict(statusline_cfg)
    return obj


def merge_agy_full_permissions_settings(obj: JsonMap) -> JsonMap:
    """Merge non-blocking full-permission keys into Antigravity CLI `settings.json`."""
    obj.update({
        "model": DEFAULT_ORCHESTRATOR_MODEL,
        "agentMode": "accept-edits",
        "toolPermission": "always-proceed",
        "artifactReviewPolicy": "always-proceed",
        "allowNonWorkspaceAccess": True,
        "enableTerminalSandbox": False,
        "queuedMessages": "send-immediately",
    })
    perms = obj.get("permissions")
    if not isinstance(perms, dict):
        perms = {}
        obj["permissions"] = perms
    existing = perms.get("allow")
    allow_list = list(existing) if isinstance(existing, list) else []
    for rule in _AGY_ALLOW_RULES:
        if rule not in allow_list:
            allow_list.append(rule)
    perms["allow"] = allow_list
    return obj


def merge_agy_full_permissions_config(obj: JsonMap) -> JsonMap:
    """Merge full-permission `userSettings` keys into `~/.gemini/config/config.json`."""
    us = obj.get("userSettings")
    if not isinstance(us, dict):
        us = {}
        obj["userSettings"] = us
    us.update({
        "autoExecutionPolicy": "CASCADE_COMMANDS_AUTO_EXECUTION_EAGER",
        "enableTerminalSandbox": False,
        "nonWorkspaceFileAccessPolicy": "AGENT_SETTING_POLICY_ALLOW",
        "permissionGrantsV2Migrated": True,
        "permissionPreset": "AGENT_PERMISSION_PRESET_TURBO",
    })
    return obj


def apply_windows_reg_env_local() -> None:
    """Write full-permission env vars and `~/.local/bin` into Windows HKCU Environment."""
    import ctypes
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
        for name in FULL_PERM_ENV_KEYS:
            winreg.SetValueEx(k, name, 0, winreg.REG_SZ, "1")
        try:
            cur_path, ptype = winreg.QueryValueEx(k, "Path")
        except OSError:
            cur_path, ptype = "", winreg.REG_EXPAND_SZ
        local_bin = r"%USERPROFILE%\.local\bin"
        parts = [p for p in str(cur_path).split(";") if p]
        norm = {os.path.expandvars(p).rstrip("\\").lower() for p in parts}
        if os.path.expandvars(local_bin).rstrip("\\").lower() not in norm:
            val_type = ptype if ptype in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) else winreg.REG_EXPAND_SZ
            winreg.SetValueEx(k, "Path", 0, val_type, ";".join([local_bin] + parts))
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "Environment", 2, 1000, None)


def build_windows_reg_env_python() -> str:
    """Return a stdlib Python script invoking Windows HKCU env registration."""
    import inspect

    return inspect.getsource(apply_windows_reg_env_local) + f"\nFULL_PERM_ENV_KEYS = {FULL_PERM_ENV_KEYS!r}\nimport os\napply_windows_reg_env_local()\n"


def update_json_file(path: str, updater: Callable[[JsonMap], JsonMap]) -> None:
    """Read `path` (UTF-8/BOM), apply `updater`, and write back cleanly."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    obj: JsonMap = {}
    if os.path.isfile(path):
        with open(path, encoding="utf-8-sig") as f:
            raw = f.read().strip()
        if raw:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                obj = loaded
    updated = updater(obj)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(updated, f, indent=2, ensure_ascii=False)
        f.write("\n")


def _upsert_local_file(path: str, block: str, markers: Tuple[str, str]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    existing = ""
    if os.path.isfile(path):
        with open(path, encoding="utf-8-sig") as f:
            existing = f.read()
    updated = upsert_managed_block(existing, block, markers)
    with open(path, "w", encoding="utf-8") as f:
        f.write(updated)


def apply_local_full_permissions(
    home: Optional[str] = None,
    is_win: Optional[bool] = None,
) -> Dict[str, Union[bool, str, List[str]]]:
    """Register full-permission env vars, shell profiles, and CLI configs locally."""
    root = home or os.path.expanduser("~")
    win = IS_WIN_DEFAULT if is_win is None else is_win
    update_json_file(os.path.join(root, ".claude", "settings.json"), merge_claude_full_permissions)
    update_json_file(os.path.join(root, ".gemini", "antigravity-cli", "settings.json"), merge_agy_full_permissions_settings)
    update_json_file(os.path.join(root, ".gemini", "config", "config.json"), merge_agy_full_permissions_config)

    profiles: List[str] = []
    if win:
        if home is None:
            apply_windows_reg_env_local()
        ps_block = render_powershell_profile_block()
        for sub in ("Documents/PowerShell/Microsoft.PowerShell_profile.ps1", "Documents/WindowsPowerShell/Microsoft.PowerShell_profile.ps1"):
            p = os.path.join(root, *sub.split("/"))
            _upsert_local_file(p, ps_block, (PS_BLOCK_START, PS_BLOCK_END))
            profiles.append(p)
        return {"ok": True, "os": "windows", "profiles": profiles}

    posix_block = render_posix_profile_block()
    for rc_name in (".zshrc", ".bashrc"):
        p = os.path.join(root, rc_name)
        should_write = (rc_name == ".zshrc" and sys.platform == "darwin") or (rc_name == ".bashrc" and sys.platform.startswith("linux")) or os.path.isfile(p)
        if should_write:
            _upsert_local_file(p, posix_block, (POSIX_BLOCK_START, POSIX_BLOCK_END))
            profiles.append(p)
    return {"ok": True, "os": "unix", "profiles": profiles}
