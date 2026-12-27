#!/usr/bin/env python3
"""Remote host cleanup, CLI shim/statusline deploy, and Antigravity settings merge."""
from __future__ import annotations

import json, os  # noqa: E401
from typing import Final, List, Optional

import full_permissions as fp
import install_tree
from full_permissions import JsonMap, StatusLineCfg
from hc_fleet_transport import (HOME, PLUGIN_ROOT, FleetDeployError, detect_remote_home, merge_json_remote, remote_read, remote_write, render_python_commands, run_hc)

AGY_CLI_ROOT: Final[str] = os.path.join(HOME, ".gemini", "antigravity-cli")
REPO_ROOT_FALLBACK: Final[str] = os.path.dirname(os.path.dirname(PLUGIN_ROOT))

LEGACY_BUNDLE_DUPES: Final[List[str]] = [
    "agents", "skills/computer-use", "skills/hc-orchestration", "skills/mass-ulw", "skills/ulw-loop", "skills/omo-relay", "skills/visualize",
    "skills/ultimate-browsing", "skills/ultimate-browser", "skills/give-me-tips", "skills/onboarding", "skills/x-search",
    "scripts/computer_use_mcp.py", "scripts/lsp_mcp.py", "scripts/sessions_mcp.py", "scripts/dag_store.py", "scripts/ulw_loop.py",
    "scripts/doctor.py", "scripts/deploy_hc_fleet.py", "scripts/hook_session.py", "scripts/hook_pre_tool.py",
    "scripts/hook_post_tool.py", "scripts/hook_pre_invoke.py", "scripts/hook_stop.py",
]


def _resolve_statusline_bytes(fname: str) -> Optional[bytes]:
    for base in (os.path.join(REPO_ROOT_FALLBACK, "statusline"), AGY_CLI_ROOT):
        cand = os.path.join(base, fname)
        if os.path.isfile(cand):
            with open(cand, "rb") as f: return f.read()
    return None


def cleanup_legacy_bundle(machine: str, os_kind: str) -> None:
    """Remove legacy `omo-bundle` paths superseded by `omo-native`."""
    py_cmd = "python" if os_kind == "windows" else "python3"
    one_liner = (
        "import os, shutil; b = os.path.expanduser('~/.gemini/config/plugins/omo-bundle'); "
        f"targets = {LEGACY_BUNDLE_DUPES!r}; "
        "[os.unlink(p) if os.path.islink(p) else (shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) "
        "else (os.remove(p) if os.path.isfile(p) else None)) for p in (os.path.join(b, r) for r in targets)]; "
        f"s = os.path.expanduser('~/.gemini/antigravity-cli'); [os.remove(p) for p in (os.path.join(s, *r.split('/')) for r in {install_tree.STALE_STATUSLINE_FILES!r}) if os.path.isfile(p)]"
    )
    run_hc(["exec", "--on", machine, f'{py_cmd} -c "{one_liner}"'], timeout=20)

    def trim_bundle_mcp(obj: JsonMap) -> JsonMap:
        servers = obj.get("mcpServers")
        if isinstance(servers, dict):
            for k in ("computer", "lsp", "sessions", "context7", "grep_app"): servers.pop(k, None)
        return obj

    merge_json_remote(machine, ".gemini/config/plugins/omo-bundle/mcp_config.json", trim_bundle_mcp)


def collect_bundle_files(bundle_root: str) -> List[str]:
    """Walk `omo-bundle` returning portable files (excluding compiled `skills/*` except `skills/browser`)."""
    out: List[str] = []
    if not os.path.isdir(bundle_root):
        return out
    for cur_dir, dirnames, filenames in os.walk(bundle_root):
        rel_dir = os.path.relpath(cur_dir, bundle_root).replace(os.sep, "/")
        dirnames[:] = sorted(d for d in dirnames if d not in ("__pycache__", ".git", ".pytest_cache") and not (rel_dir == "." and d == "bin"))
        if rel_dir == "skills":
            dirnames[:] = [d for d in dirnames if d == "browser"]
        for fn in sorted(filenames):
            if fn.endswith((".pyc", ".pyo")) or fn in (".DS_Store", ".linked-omo-skills.json", "hooks.json", "mcp_config.json"):
                continue
            rel = fn if rel_dir == "." else f"{rel_dir}/{fn}"
            out.append(rel)
    return sorted(out)


def render_bundle_os_file(bundle_root: str, rel_path: str, os_kind: str) -> Optional[bytes]:
    """Render bundle hooks and MCP launchers for the destination OS."""
    src = os.path.join(bundle_root, rel_path)
    if not os.path.isfile(src): return None
    with open(src, encoding="utf-8") as f: return render_python_commands(f.read(), os_kind)


def prune_remote_orphans(machine: str, os_kind: str, expected_native: List[str], expected_bundle: List[str]) -> None:
    """Remove deleted files in remote `omo-native/scripts` & `omo-bundle/scripts` without touching compiled artifacts."""
    py_cmd = "python" if os_kind == "windows" else "python3"
    keep_nat = {r[len("scripts/"):].replace("\\", "/") for r in expected_native if r.startswith("scripts/")}
    keep_bun = {r[len("scripts/"):].replace("\\", "/") for r in expected_bundle if r.startswith("scripts/")}
    one_liner = (
        "import os; n=os.path.expanduser('~/.gemini/config/plugins/omo-native/scripts'); "
        "b=os.path.expanduser('~/.gemini/config/plugins/omo-bundle/scripts'); "
        f"kn=set({sorted(keep_nat)!r}); kb=set({sorted(keep_bun)!r}); "
        "[([os.remove(os.path.join(r,f)) for f in fs if not f.endswith(('.pyc','.pyo')) and (f if r==d else os.path.relpath(r,d).replace(os.sep,'/')+'/'+f) not in k], "
        "os.rmdir(r) if (r!=d and not os.listdir(r)) else None) "
        "for d,k in ((n,kn),(b,kb)) if os.path.isdir(d) "
        "for r,_,fs in os.walk(d,topdown=False) "
        "if '__pycache__' not in os.path.relpath(r,d).split(os.sep)]"
    )
    run_hc(["exec", "--on", machine, f'{py_cmd} -c "{one_liner}"'], timeout=20)


def sync_claude_statusline_remote(name: str, os_kind: str) -> bool:
    """Wire remote `.claude/settings.json` `statusLine` to our bridge, preserving any existing user command."""
    raw = remote_read(name, ".claude/settings.json")
    try:
        loaded = json.loads(raw.decode("utf-8-sig", errors="replace")) if (raw and raw.strip()) else {}
    except ValueError:
        return False
    if not isinstance(loaded, dict):
        return False
    remote_home: Optional[str] = None
    if os_kind == "windows":
        try:
            remote_home = detect_remote_home(name, "windows")
        except (FleetDeployError, OSError):
            remote_home = None
    updated, prev_cmd = install_tree.merge_claude_statusline_settings(loaded, os_kind, home=remote_home)
    if prev_cmd:
        remote_write(name, ".gemini/antigravity-cli/claude-statusline-chain.json", (json.dumps({"command": prev_cmd}, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    new_blob = (json.dumps(updated, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if raw != new_blob:
        remote_write(name, ".claude/settings.json", new_blob)
    return True


def deploy_cli_shim_and_statusline(name: str, os_kind: str, native_core: bool = False) -> Optional[StatusLineCfg]:
    """Install OS-specific `agy-omo` wrapper shim and cross-platform `statusline.py` (helpers first)."""
    sl_py_bytes = _resolve_statusline_bytes("statusline.py")
    sl_extras = [(fn, _resolve_statusline_bytes(fn)) for fn in install_tree.STATUSLINE_HELPER_FILES]
    is_win = os_kind == "windows"
    shim_rel = ".local/bin/agy-omo.cmd" if is_win else ".local/bin/agy-omo"
    shim_body = ('@echo off\r\npython -X utf8 -I "%USERPROFILE%\\.gemini\\config\\plugins\\omo-native\\scripts\\agy_omo.py" %*\r\n' if is_win else '#!/usr/bin/env sh\nexec python3 -X utf8 -I "$HOME/.gemini/config/plugins/omo-native/scripts/agy_omo.py" "$@"\n').encode("utf-8")
    remote_write(name, shim_rel, shim_body)
    chmod_targets = ['"$HOME/.local/bin/agy-omo"', '"$HOME/.gemini/config/plugins/omo-native/scripts/agy_omo.py"']
    if is_win and sl_py_bytes is None and remote_read(name, ".gemini/antigravity-cli/statusline.py") is None:
        return None
    for fname, blob in sl_extras:
        if blob is not None:
            remote_write(name, f".gemini/antigravity-cli/{fname}", blob)
            if not is_win and fname in ("claude_statusline_bridge.py", "title.py"):
                chmod_targets.append(f'"$HOME/.gemini/antigravity-cli/{fname}"')
    if sl_py_bytes is not None:
        remote_write(name, ".gemini/antigravity-cli/statusline.py", sl_py_bytes)
        chmod_targets.append('"$HOME/.gemini/antigravity-cli/statusline.py"')
    if not is_win:
        sl_sh_bytes = _resolve_statusline_bytes("statusline.sh")
        if sl_sh_bytes is not None:
            remote_write(name, ".gemini/antigravity-cli/statusline.sh", sl_sh_bytes)
            chmod_targets.append('"$HOME/.gemini/antigravity-cli/statusline.sh"')
        chmod_res = run_hc(["exec", "--on", name, "chmod +x " + " ".join(chmod_targets)], timeout=15)
        if chmod_res.returncode != 0:
            raise FleetDeployError(f"chmod statusline failed on {name}: {chmod_res.stderr.decode('utf-8', errors='replace').strip()}")
        if sl_py_bytes is None and remote_read(name, ".gemini/antigravity-cli/statusline.py") is None:
            return {"type": "command", "command": "~/.gemini/antigravity-cli/statusline.sh", "enabled": True, "stack_with_default": True}
    sync_claude_statusline_remote(name, os_kind)
    win_py, win_home = None, None
    if not os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        sync_statusline_prefs_remote(name)
        if is_win:
            try:
                pr = run_hc(["exec", "--on", name, "--", "python", "-c", "import json,os,sys; print(json.dumps([sys.executable, os.environ.get('USERPROFILE','')]))"], timeout=10)
                pair = json.loads(pr.stdout.decode("utf-8", errors="replace").strip()) if pr.returncode == 0 else None
                if isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, str) for x in pair):
                    win_py, win_home = pair[0], pair[1]
            except (FleetDeployError, OSError, ValueError):
                win_py, win_home = None, None
    return fp.statusline_config_for_os("windows" if is_win else "unix", python_bin=win_py, home=win_home, native_core=native_core)


def sync_statusline_prefs_remote(name: str, local_path: Optional[str] = None) -> bool:
    """Sync local `statusline-prefs.json` to remote `name` if present and changed."""
    src = os.path.expanduser(local_path) if local_path else os.path.join(AGY_CLI_ROOT, "statusline-prefs.json")
    if not os.path.isfile(src):
        return False
    with open(src, "rb") as f: payload = f.read()
    if remote_read(name, ".gemini/antigravity-cli/statusline-prefs.json") != payload:
        remote_write(name, ".gemini/antigravity-cli/statusline-prefs.json", payload)
    return True


def _load_local_agy_settings(local_path: Optional[str] = None) -> Optional[JsonMap]:
    if local_path is None and os.environ.get("PYTEST_CURRENT_TEST", "").strip():
        return None
    src = os.path.expanduser(local_path) if local_path else os.path.join(AGY_CLI_ROOT, "settings.json")
    try:
        if not os.path.isfile(src): return None
        with open(src, encoding="utf-8-sig") as f: loaded = json.load(f)
        return loaded if isinstance(loaded, dict) else None
    except (OSError, ValueError):
        return None


def _upsert_remote_text(name: str, rel_path: str, block: str, markers: tuple[str, str]) -> None:
    raw = remote_read(name, rel_path)
    remote_write(name, rel_path, fp.upsert_managed_block(raw.decode("utf-8-sig", errors="replace") if raw is not None else "", block, markers).encode("utf-8"))


def _sync_omo_file_remote(name: str, filename: str, local_path: Optional[str] = None) -> bool:
    src = os.path.expanduser(local_path) if local_path else os.path.join(HOME, ".omo", filename)
    if not os.path.isfile(src):
        return False
    with open(src, "rb") as f: payload = f.read()
    rel = f".omo/{filename}"
    prev = remote_read(name, rel)
    if prev != payload:
        if prev is not None:
            remote_write(name, f"{rel}.bak-agy-sync", prev)
        remote_write(name, rel, payload)
    return True


def sync_omo_jsonc_remote(name: str, local_path: Optional[str] = None) -> bool:
    """Sync local `~/.omo/omo.jsonc` to remote `name` (backing up prior file if changed)."""
    return _sync_omo_file_remote(name, "omo.jsonc", local_path=local_path)


def sync_agy_omo_jsonc_remote(name: str, local_path: Optional[str] = None) -> bool:
    """Sync local `~/.omo/agy-omo.jsonc` to remote `name` (backing up prior file if changed)."""
    return _sync_omo_file_remote(name, "agy-omo.jsonc", local_path=local_path)


def sync_agy_omo_key_remote(name: str, key: str, value_json: str) -> bool:
    """Update one top-level key in remote `.omo/agy-omo.jsonc`, aborting on indeterminate reads."""
    import hc_fleet_transport, omo_config, omo_session_sync as oss  # noqa: E401

    rel = ".omo/agy-omo.jsonc"
    st, prev = hc_fleet_transport.remote_read_checked(name, rel) if remote_read is hc_fleet_transport.remote_read else ("ok", remote_read(name, rel))
    if st == "error" or (remote_read is not hc_fleet_transport.remote_read and prev is None):
        return False
    updated = oss.upsert_jsonc_key(prev.decode("utf-8-sig", errors="replace") if (prev and prev.strip()) else "{}\n", key, value_json)
    parsed = json.loads(omo_config.strip_jsonc(updated))
    if not isinstance(parsed, dict) or parsed.get(key) != json.loads(value_json):
        raise FleetDeployError(f"Failed to verify remote key {key} on {name}")
    payload = updated.encode("utf-8")
    if prev != payload:
        if prev is not None:
            remote_write(name, f"{rel}.bak-agy-sync", prev)
        remote_write(name, rel, payload)
    return True


def sync_dori_config_remote(name: str, local_agy_path: Optional[str] = None) -> bool:
    """Align remote `.dori/config.json` `defaultModel` (if present and `agy`-backed) to local `agy-omo.jsonc`."""
    import agy_omo_config, omo_session_sync as oss  # noqa: E401

    prev = remote_read(name, ".dori/config.json")
    updated = oss.render_updated_dori_config(prev, agy_omo_config.load_agy_omo_config(local_agy_path)[0])
    if updated is None:
        return False
    if updated != prev and prev is not None:
        remote_write(name, ".dori/config.json.bak-agy-sync", prev)
        remote_write(name, ".dori/config.json", updated)
    return True


def deploy_full_permissions_env(name: str, os_kind: str) -> None:
    """Register full-permission Claude settings, shell profiles, and OS env vars on `name`."""
    merge_json_remote(name, ".claude/settings.json", fp.merge_claude_full_permissions)
    if os_kind == "windows":
        reg_res = run_hc(["exec", "--on", name, "--stdin", "python -X utf8 -"], input_bytes=fp.build_windows_reg_env_python().encode("utf-8"), timeout=20)
        if reg_res.returncode != 0:
            raise FleetDeployError(f"Windows HKCU env setup failed on {name}: {(reg_res.stderr or reg_res.stdout).decode('utf-8', errors='replace').strip()}")
        ps_block = fp.render_powershell_profile_block()
        for rel_ps in ("Documents/PowerShell/Microsoft.PowerShell_profile.ps1", "Documents/WindowsPowerShell/Microsoft.PowerShell_profile.ps1"):
            _upsert_remote_text(name, rel_ps, ps_block, (fp.PS_BLOCK_START, fp.PS_BLOCK_END))
        return
    posix_block = fp.render_posix_profile_block()
    _upsert_remote_text(name, ".zshrc", posix_block, (fp.POSIX_BLOCK_START, fp.POSIX_BLOCK_END))
    if remote_read(name, ".bashrc") is not None:
        _upsert_remote_text(name, ".bashrc", posix_block, (fp.POSIX_BLOCK_START, fp.POSIX_BLOCK_END))


def merge_agy_configs(
    name: str, status_line_cfg: Optional[StatusLineCfg], local_settings_path: Optional[str] = None,
    preserve_permissions: bool = False,
) -> None:
    """Merge Antigravity CLI settings/plugins on `name`; `preserve_permissions=True` skips permission escalation."""
    local_settings = _load_local_agy_settings(local_settings_path)

    def update_settings(obj: JsonMap) -> JsonMap:
        if preserve_permissions:
            if isinstance(local_settings, dict):
                obj.update({k: (v.strip() if isinstance(v, str) else dict(v)) for k, v in local_settings.items() if (k == "model" and isinstance(v, str) and v.strip()) or (k == "orchestrator" and isinstance(v, dict))})
            return obj
        fp.merge_agy_full_permissions_settings(obj)
        fp.sync_agy_ui_prefs(obj, local_settings)
        return fp.merge_agy_statusline(obj, status_line_cfg) if status_line_cfg is not None else obj

    def update_config(obj: JsonMap) -> JsonMap:
        plugins = obj.setdefault("plugins", {}) if isinstance(obj.get("plugins"), dict) else {}
        obj["plugins"] = plugins
        for pname in ("swarm", "omo-native", "omo-bundle"):
            entry = plugins.get(pname) if isinstance(plugins.get(pname), dict) else {}
            entry["enabled"] = True
            plugins[pname] = entry
        return obj if preserve_permissions else fp.merge_agy_full_permissions_config(obj)

    merge_json_remote(name, ".gemini/antigravity-cli/settings.json", update_settings)
    if not preserve_permissions:
        merge_json_remote(name, ".gemini/config/config.json", update_config)
