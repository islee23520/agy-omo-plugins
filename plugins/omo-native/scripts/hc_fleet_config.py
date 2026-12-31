#!/usr/bin/env python3
"""Remote host cleanup, target-side MCP render, CLI shim/statusline deploy, and settings merge."""
from __future__ import annotations

import json, os  # noqa: E401
from typing import Final, List, Optional

import full_permissions as fp
import install_tree
from full_permissions import JsonMap, StatusLineCfg
from hc_fleet_transport import HOME, PLUGIN_ROOT, FleetDeployError, detect_remote_home, merge_json_remote, remote_read, remote_write, render_python_commands, run_hc
_ORIG_RR, _ORIG_RW = remote_read, remote_write

AGY_CLI_ROOT: Final[str] = os.path.join(HOME, ".gemini", "antigravity-cli")
REPO_ROOT_FALLBACK: Final[str] = os.path.dirname(os.path.dirname(PLUGIN_ROOT))
LEGACY_BUNDLE_DUPES: Final[List[str]] = install_tree.LEGACY_BUNDLE_DUPES
_BUNDLE_EXCLUDED_FILES: Final[frozenset[str]] = frozenset({".DS_Store", ".linked-omo-skills.json", ".synced-omo-agents.json", ".install-profile.json", "hooks.json", "mcp_config.json", "omowright_run.mjs", "link_omo_skills.py", "skill_compiler.py"})


def _resolve_statusline_bytes(fname: str, source_repo_dir: Optional[str] = None) -> Optional[bytes]:
    bases = ([os.path.join(source_repo_dir, "statusline")] if source_repo_dir else []) + [os.path.join(REPO_ROOT_FALLBACK, "statusline"), AGY_CLI_ROOT]
    for base in bases:
        cand = os.path.join(base, fname)
        if os.path.isfile(cand):
            with open(cand, "rb") as f: return f.read()
    return None


def _run_remote_py_json(machine: str, os_kind: str, script: str, label: str, timeout: int = 30) -> JsonMap:
    py_cmd = "python" if os_kind == "windows" else "python3"
    res = run_hc(["exec", "--on", machine, "--stdin", f"{py_cmd} -X utf8 -I -"], input_bytes=script.encode("utf-8"), timeout=timeout)
    out = res.stdout.decode("utf-8", errors="replace").strip()
    err = res.stderr.decode("utf-8", errors="replace").strip()
    if res.returncode != 0:
        raise FleetDeployError(f"{label} failed on {machine}: {err or out}")
    try:
        parsed = json.loads(out)
    except ValueError as exc:
        raise FleetDeployError(f"{label} returned invalid JSON on {machine}: {out[:200]}") from exc
    if not isinstance(parsed, dict) or parsed.get("ok") is not True:
        raise FleetDeployError(f"{label} returned non-ok receipt on {machine}: {out[:200]}")
    return parsed


def cleanup_legacy_bundle(machine: str, os_kind: str, is_lite: bool = False) -> JsonMap:
    """Run fail-closed remote cleanup of legacy bundle/native links, manifests, dupes, and retired templates."""
    bundle_expr = "None" if is_lite else "os.path.join(plugins, 'omo-bundle')"
    script = (
        "import json, os, sys; home = os.path.expanduser('~'); plugins = os.path.join(home, '.gemini', 'config', 'plugins')\n"
        "sys.path.insert(0, os.path.join(plugins, 'omo-native', 'scripts')); import install_tree\n"
        "tmpl = os.path.join(os.environ.get('APPDATA') or os.path.join(home, 'AppData', 'Roaming'), 'herdr-core', 'templates') if os.name == 'nt' else os.path.join(home, '.config', 'herdr-core', 'templates')\n"
        f"print(json.dumps(install_tree.cleanup_local_legacy_bundle({bundle_expr}, templates_dst=tmpl, native_dst=os.path.join(plugins, 'omo-native'), agy_cli_dir=os.path.join(home, '.gemini', 'antigravity-cli')), ensure_ascii=False))\n"
    )
    return _run_remote_py_json(machine, os_kind, script, "Remote lite cleanup" if is_lite else "Remote legacy cleanup", timeout=30)


def render_remote_profile_mcps(machine: str, os_kind: str, profile: str) -> JsonMap:
    """Execute `install_profile.apply_post_copy_profile` on the remote target host and return its receipt."""
    eff_profile = "lite" if profile == "lite" else "standalone"
    script = (
        "import json, os, sys; home = os.path.expanduser('~'); plugins = os.path.join(home, '.gemini', 'config', 'plugins')\n"
        "sys.path.insert(0, os.path.join(plugins, 'omo-native', 'scripts')); import install_profile\n"
        f"res = install_profile.apply_post_copy_profile(plugins, {eff_profile!r}, is_win=(os.name == 'nt')); res['ok'] = True; res['home'] = os.path.realpath(home)\n"
        "print(json.dumps(res, ensure_ascii=False))\n"
    )
    return _run_remote_py_json(machine, os_kind, script, "Remote MCP profile render", timeout=30)


def collect_bundle_files(bundle_root: str) -> List[str]:
    """Walk `omo-bundle` returning canonical tracked files (including all tracked `skills/*/SKILL.md`)."""
    if not os.path.isdir(bundle_root):
        return []
    stale_skills = set(install_tree.STALE_SKILL_NAMES)
    return [
        rel for rel in install_tree.collect_source_files(bundle_root, "omo-bundle")
        if os.path.basename(rel) not in _BUNDLE_EXCLUDED_FILES
        and not (rel.startswith("skills/") and rel.split("/")[1] in stale_skills)
    ]


def render_bundle_os_file(bundle_root: str, rel_path: str, os_kind: str) -> Optional[bytes]:
    """Render bundle hooks and MCP launchers for the destination OS."""
    src = os.path.join(bundle_root, rel_path)
    if not os.path.isfile(src): return None
    with open(src, encoding="utf-8") as f: return render_python_commands(f.read(), os_kind)


def prune_remote_orphans(
    machine: str, os_kind: str, expected_native: List[str], expected_bundle: Optional[List[str]] = None
) -> None:
    """Remove deleted files in remote `omo-native/scripts` (and `omo-bundle/scripts` unless `expected_bundle is None`)."""
    py_cmd = "python" if os_kind == "windows" else "python3"
    keep_nat = sorted({r[len("scripts/"):].replace("\\", "/") for r in expected_native if r.startswith("scripts/")})
    targets = [("~/.gemini/config/plugins/omo-native/scripts", keep_nat)]
    if expected_bundle is not None:
        targets.append(("~/.gemini/config/plugins/omo-bundle/scripts", sorted({r[len("scripts/"):].replace("\\", "/") for r in expected_bundle if r.startswith("scripts/")})))
    script = (
        "import os\n"
        f"for raw_d, k in {targets!r}:\n"
        "    d, ks = os.path.expanduser(raw_d), set(k)\n"
        "    if not os.path.isdir(d): continue\n"
        "    for r, _, fs in os.walk(d, topdown=False):\n"
        "        if '__pycache__' in os.path.relpath(r, d).split(os.sep): continue\n"
        "        for f in fs:\n"
        "            if not f.endswith(('.pyc', '.pyo')) and (f if r == d else os.path.relpath(r, d).replace(os.sep, '/') + '/' + f) not in ks: os.remove(os.path.join(r, f))\n"
        "        if r != d and not os.listdir(r): os.rmdir(r)\n"
    )
    res = run_hc(["exec", "--on", machine, "--stdin", f"{py_cmd} -X utf8 -I -"], input_bytes=script.encode("utf-8"), timeout=20)
    if res.returncode != 0:
        raise FleetDeployError(f"Remote orphan prune failed on {machine}: {res.stderr.decode('utf-8', errors='replace').strip()}")


def sync_claude_statusline_remote(name: str, os_kind: str) -> bool:
    """Wire remote `.claude/settings.json` `statusLine` to our bridge, preserving any existing user command."""
    raw = remote_read(name, ".claude/settings.json")
    try: loaded = json.loads(raw.decode("utf-8-sig", errors="replace")) if (raw and raw.strip()) else {}
    except ValueError: return False
    if not isinstance(loaded, dict): return False
    remote_home: Optional[str] = None
    if os_kind == "windows":
        try: remote_home = detect_remote_home(name, "windows")
        except (FleetDeployError, OSError): remote_home = None
    updated, prev_cmd = install_tree.merge_claude_statusline_settings(loaded, os_kind, home=remote_home)
    if prev_cmd:
        remote_write(name, ".gemini/antigravity-cli/claude-statusline-chain.json", (json.dumps({"command": prev_cmd}, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    new_blob = (json.dumps(updated, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    if raw != new_blob: remote_write(name, ".claude/settings.json", new_blob)
    return True


def deploy_cli_shim_and_statusline(
    name: str, os_kind: str, native_core: bool = False, source_repo_dir: Optional[str] = None
) -> Optional[StatusLineCfg]:
    """Install OS-specific `agy-omo` wrapper shim and cross-platform `statusline.py` (helpers first)."""
    sl_py_bytes = _resolve_statusline_bytes("statusline.py", source_repo_dir=source_repo_dir)
    sl_extras = [(fn, _resolve_statusline_bytes(fn, source_repo_dir=source_repo_dir)) for fn in install_tree.STATUSLINE_HELPER_FILES]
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
        sl_sh_bytes = _resolve_statusline_bytes("statusline.sh", source_repo_dir=source_repo_dir)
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
    if not os.path.isfile(src): return False
    with open(src, "rb") as f: payload = f.read()
    if remote_read(name, ".gemini/antigravity-cli/statusline-prefs.json") != payload:
        remote_write(name, ".gemini/antigravity-cli/statusline-prefs.json", payload)
    return True


def _load_local_agy_settings(local_path: Optional[str] = None) -> Optional[JsonMap]:
    if local_path is None and os.environ.get("PYTEST_CURRENT_TEST", "").strip(): return None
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
    if not os.path.isfile(src): return False
    with open(src, "rb") as f: payload = f.read()
    rel = f".omo/{filename}"; prev = remote_read(name, rel)
    if prev != payload:
        if prev is not None: remote_write(name, f"{rel}.bak-agy-sync", prev)
        remote_write(name, rel, payload)
    return True


def sync_omo_jsonc_remote(name: str, local_path: Optional[str] = None) -> bool:
    """Sync local `~/.omo/omo.jsonc` to remote `name` (backing up prior file if changed)."""
    return _sync_omo_file_remote(name, "omo.jsonc", local_path=local_path)


def _run_remote_agy_locked(name: str, full_text: Optional[str] = None, key: Optional[str] = None, value_json: Optional[str] = None) -> bool:
    import hc_fleet_transport  # noqa: PLC0415

    script = f"import json,os,sys; sys.path.insert(0,os.path.join(os.path.expanduser('~'),'.gemini','config','plugins','omo-native','scripts')); import agy_omo_config as aoc,hook_state,omo_config,omo_session_sync as oss,plugin_update_ctl as puc; ft,key,vj={full_text!r},{key!r},{value_json!r}\n" + "with puc.policy_write_lock():\n t=aoc.config_path(); prev=''\n if os.path.exists(t):\n  with open(t,'r',encoding='utf-8-sig') as fh: prev=fh.read()\n upd=ft if ft is not None else oss.upsert_jsonc_key(prev if prev.strip() else '{}\\n',key,vj)\n if ft is None:\n  p=json.loads(omo_config.strip_jsonc(upd))\n  if not isinstance(p,dict) or p.get(key)!=json.loads(vj): print(json.dumps({'ok':False,'error':'verify'})); raise SystemExit(2)\n if prev!=upd:\n  if prev: hook_state.atomic_write_text(t+'.bak-agy-sync',prev)\n  hook_state.atomic_write_text(t,upd)\nprint(json.dumps({'ok':True}))\n"
    try: _run_remote_py_json(name, hc_fleet_transport.detect_os(name), script, f"Remote agy-omo {key or 'sync'}", timeout=30); return True
    except FleetDeployError as exc:
        if "verify" in str(exc): raise
        return False


def sync_agy_omo_jsonc_remote(name: str, local_path: Optional[str] = None) -> bool:
    """Sync local `~/.omo/agy-omo.jsonc` to remote `name` under the target host's `.policy.lock`."""
    if remote_read is not _ORIG_RR or remote_write is not _ORIG_RW: return _sync_omo_file_remote(name, "agy-omo.jsonc", local_path=local_path)
    src = os.path.expanduser(local_path) if local_path else os.path.join(HOME, ".omo", "agy-omo.jsonc")
    if not os.path.isfile(src): return False
    with open(src, "r", encoding="utf-8-sig") as f: return _run_remote_agy_locked(name, full_text=f.read())


def sync_agy_omo_key_remote(name: str, key: str, value_json: str) -> bool:
    """Update one top-level key in remote `.omo/agy-omo.jsonc` under the target host's `.policy.lock`."""
    if remote_read is _ORIG_RR and remote_write is _ORIG_RW: return _run_remote_agy_locked(name, key=key, value_json=value_json)
    import omo_config, omo_session_sync as oss  # noqa: E401

    if (prev := remote_read(name, ".omo/agy-omo.jsonc")) is None: return False
    upd = oss.upsert_jsonc_key(prev.decode("utf-8-sig", errors="replace") if prev.strip() else "{}\n", key, value_json); p = json.loads(omo_config.strip_jsonc(upd))
    if not isinstance(p, dict) or p.get(key) != json.loads(value_json): raise FleetDeployError(f"Failed to verify remote key {key} on {name}")
    if (pl := upd.encode("utf-8")) != prev: remote_write(name, ".omo/agy-omo.jsonc.bak-agy-sync", prev); remote_write(name, ".omo/agy-omo.jsonc", pl)
    return True


def sync_dori_config_remote(name: str, local_agy_path: Optional[str] = None) -> bool:
    """Align remote `.dori/config.json` `defaultModel` (if present and `agy`-backed) to local `agy-omo.jsonc`."""
    import agy_omo_config, omo_session_sync as oss  # noqa: E401

    prev = remote_read(name, ".dori/config.json"); updated = oss.render_updated_dori_config(prev, agy_omo_config.load_agy_omo_config(local_agy_path)[0])
    if updated is None: return False
    if updated != prev and prev is not None: remote_write(name, ".dori/config.json.bak-agy-sync", prev); remote_write(name, ".dori/config.json", updated)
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
    preserve_permissions: bool = False, remote_home: Optional[str] = None,
) -> None:
    """Merge Antigravity CLI settings/plugins on `name`; `preserve_permissions=True` skips permission escalation."""
    import agy_render_policy as arp, hc_fleet_transport as hft  # noqa: E401, PLC0415

    local_settings = _load_local_agy_settings(local_settings_path)
    trusted_paths = [remote_home] if isinstance(remote_home, str) and remote_home.strip() else None
    rw = remote_write if remote_write is not _ORIG_RW else hft.remote_write
    if remote_read is not _ORIG_RR or hft.remote_read is not _ORIG_RR:
        rr = remote_read if remote_read is not _ORIG_RR else hft.remote_read
        try: r_bytes = rr(name, ".omo/agy-render.json"); r_status = "missing" if r_bytes is None else "ok"
        except (FleetDeployError, OSError): r_status, r_bytes = "error", None
    else: r_status, r_bytes = hft.remote_read_checked(name, ".omo/agy-render.json")
    rmode, rsrc, seed_pol = arp.resolve_remote_render_mode(r_bytes, remote_status=r_status)

    def update_settings(obj: JsonMap) -> JsonMap:
        had_alt, prev_alt = ("altScreenMode" in obj), obj.get("altScreenMode")
        if preserve_permissions:
            if isinstance(local_settings, dict): obj.update({k: (v.strip() if isinstance(v, str) else dict(v)) for k, v in local_settings.items() if (k == "model" and isinstance(v, str) and v.strip()) or (k == "orchestrator" and isinstance(v, dict))})
            if rmode is not None: obj["altScreenMode"] = rmode
            return fp.merge_agy_statusline(obj, status_line_cfg) if status_line_cfg is not None else obj
        fp.merge_agy_full_permissions_settings(obj, trusted_paths=trusted_paths); fp.sync_agy_ui_prefs(obj, local_settings)
        if rmode is not None: obj["altScreenMode"] = rmode
        elif had_alt: obj["altScreenMode"] = prev_alt
        else: obj.pop("altScreenMode", None)
        return fp.merge_agy_statusline(obj, status_line_cfg) if status_line_cfg is not None else obj

    def update_config(obj: JsonMap) -> JsonMap:
        plugins = obj.setdefault("plugins", {}) if isinstance(obj.get("plugins"), dict) else {}
        obj["plugins"] = plugins
        for pname in ("swarm", "omo-native", "omo-bundle"):
            entry = plugins.get(pname) if isinstance(plugins.get(pname), dict) else {}; entry["enabled"] = True; plugins[pname] = entry
        return obj if preserve_permissions else fp.merge_agy_full_permissions_config(obj)

    merge_json_remote(name, ".gemini/antigravity-cli/settings.json", update_settings)
    if seed_pol: rw(name, ".omo/agy-render.json", (json.dumps({"version": 1, "altScreenMode": rmode, "source": rsrc, "updatedAt": arp._now_iso()}, indent=2) + "\n").encode("utf-8"))
    if not preserve_permissions or status_line_cfg is not None: merge_json_remote(name, ".gemini/config/config.json", update_config)
    if rmode is None: raise FleetDeployError(f"Remote render policy read/parse failed on {name}; existing altScreenMode preserved")
