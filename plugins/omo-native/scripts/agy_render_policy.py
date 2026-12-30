#!/usr/bin/env python3
"""Antigravity CLI (`agy`) rendering mode (`altScreenMode`) policy & external dynamic override.

Default when `omo-native` is installed: `"altScreenMode": "always"` (fullscreen).
Users or external host/companion apps can dynamically update `~/.omo/agy-render.json`
(or run `agy-omo render set <fullscreen|default|never> --source external`) and every
session load (`SessionStart`), install, self-update, and fleet deploy
reconciles `~/.gemini/antigravity-cli/settings.json` to match.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
import time
from typing import Dict, Final, List, Optional, Sequence, Tuple

_SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import omo_paths  # noqa: E402

SCHEMA_VERSION: Final[int] = 1
DEFAULT_ALT_SCREEN_MODE: Final[str] = "always"
VALID_ALT_SCREEN_MODES: Final[Tuple[str, ...]] = ("always", "default", "never")
VALID_SOURCES: Final[Tuple[str, ...]] = ("plugin-default", "external", "user")
_SAFE_SOURCE_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
MODE_ALIASES: Final[Dict[str, str]] = {
    "fullscreen": "always", "full": "always", "alt": "always", "alt-screen": "always", "always": "always",
    "inline": "default", "auto": "default", "default": "default",
    "never": "never", "off": "never", "no-alt": "never",
}


def _now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def normalize_mode(raw: Optional[str]) -> Optional[str]:
    """Normalize user/external/schema rendering mode aliases to official `altScreenMode` enum."""
    if not isinstance(raw, str):
        return None
    return MODE_ALIASES.get(raw.strip().lower())


def normalize_source(raw: Optional[str], default: str = "user") -> str:
    """Normalize writer source, accepting built-in roles or safe lowercase external app IDs."""
    cleaned = raw.strip().lower() if isinstance(raw, str) else ""
    if cleaned in VALID_SOURCES or (cleaned and _SAFE_SOURCE_RE.fullmatch(cleaned)):
        return cleaned
    return default


def _is_within_real_root(root: str, target: str) -> bool:
    try:
        r_root, r_target = os.path.realpath(os.path.expanduser(root)), os.path.realpath(os.path.expanduser(target))
        return os.path.commonpath([r_root, r_target]) == r_root
    except (OSError, ValueError):
        return False


def policy_path(home: Optional[str] = None) -> str:
    """Resolve `~/.omo/agy-render.json` (honoring explicit `home` or `AGY_RENDER_CONFIG_PATH`)."""
    override = os.environ.get("AGY_RENDER_CONFIG_PATH", "").strip()
    if home:
        base = os.path.abspath(os.path.expanduser(home))
        if override:
            cand = os.path.abspath(os.path.expanduser(override))
            if _is_within_real_root(base, cand):
                return cand
        return os.path.join(base, ".omo", "agy-render.json")
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return os.path.join(omo_paths.omo_home(), "agy-render.json")


def settings_path(home: Optional[str] = None) -> str:
    """Resolve `~/.gemini/antigravity-cli/settings.json`."""
    if home:
        return os.path.join(os.path.abspath(os.path.expanduser(home)), ".gemini", "antigravity-cli", "settings.json")
    override = os.environ.get("OMO_AGY_SETTINGS_PATH", "").strip()
    if override:
        return os.path.abspath(os.path.expanduser(override))
    return os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "settings.json")


def _read_json_dict(path: str) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            raw = fh.read().strip()
        loaded = json.loads(raw) if raw else None
        return loaded if isinstance(loaded, dict) else None
    except (OSError, ValueError, RecursionError):
        return None


def _atomic_write_json(path: str, payload: Dict[str, object]) -> None:  # noqa: OBJECT_OK
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.tmp-{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, ensure_ascii=False)
            fh.write("\n")
        for attempt in range(3):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if os.name != "nt" or attempt == 2:
                    raise
                time.sleep(0.01 * (attempt + 1))
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def _read_policy_checked(pp: str) -> Tuple[str, Optional[Dict[str, object]], Optional[str]]:  # noqa: OBJECT_OK
    try:
        os.lstat(pp)
    except FileNotFoundError:
        return "missing", None, None
    except OSError as exc:
        return "error", None, f"policy_stat_error: {exc}"
    try:
        with open(pp, "r", encoding="utf-8-sig") as fh:
            raw_text = fh.read().strip()
        loaded = json.loads(raw_text) if raw_text else None
    except (OSError, ValueError, RecursionError) as exc:
        return "error", None, f"unreadable_or_invalid_policy: {exc}"
    if not isinstance(loaded, dict):
        return "error", None, "invalid_policy_shape"
    mode = normalize_mode(str(loaded.get("altScreenMode") or loaded.get("mode") or ""))
    if mode is None:
        return "error", None, "invalid_altScreenMode"
    src = normalize_source(str(loaded.get("source") or "plugin-default"), default="user")
    return "ok", {
        "version": SCHEMA_VERSION, "altScreenMode": mode, "source": src,
        "updatedAt": str(loaded.get("updatedAt") or ""), "exists": True, "path": pp,
    }, None


def resolve_desired_mode_checked(home: Optional[str] = None, path: Optional[str] = None) -> Tuple[str, Optional[str]]:
    """Return `(status, mode)` where status is `ok`, `missing`, or `error` (never masks errors as `always`)."""
    pp = os.path.abspath(os.path.expanduser(path)) if path else policy_path(home=home)
    if home and not _is_within_real_root(home, pp):
        return "error", None
    status, parsed, _ = _read_policy_checked(pp)
    if status == "error":
        return "error", None
    return status, (str(parsed["altScreenMode"]) if parsed else DEFAULT_ALT_SCREEN_MODE)


def load_render_policy(home: Optional[str] = None, path: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Load `~/.omo/agy-render.json` or return the plugin fullscreen default (`always`)."""
    pp = os.path.abspath(os.path.expanduser(path)) if path else policy_path(home=home)
    if home and not _is_within_real_root(home, pp):
        return {"version": SCHEMA_VERSION, "altScreenMode": DEFAULT_ALT_SCREEN_MODE, "source": "plugin-default", "updatedAt": "", "exists": True, "path": pp, "error": "policy_path_escapes_home"}
    status, parsed, err = _read_policy_checked(pp)
    if status == "ok" and parsed is not None:
        return parsed
    out: Dict[str, object] = {  # noqa: OBJECT_OK
        "version": SCHEMA_VERSION, "altScreenMode": DEFAULT_ALT_SCREEN_MODE,
        "source": "plugin-default", "updatedAt": "", "exists": status == "error", "path": pp,
    }
    if err:
        out["error"] = err
    return out


def resolve_desired_mode(home: Optional[str] = None, fallback: str = DEFAULT_ALT_SCREEN_MODE) -> str:
    """Return the effective `altScreenMode` from `~/.omo/agy-render.json` (default: `always`)."""
    pol = load_render_policy(home=home)
    return normalize_mode(str(pol.get("altScreenMode") or "")) or (normalize_mode(fallback) or DEFAULT_ALT_SCREEN_MODE)


def save_render_policy(
    mode: str, source: str = "user", home: Optional[str] = None, path: Optional[str] = None,
    reconcile: bool = True,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Persist `~/.omo/agy-render.json` and optionally reconcile `settings.json` immediately."""
    norm = normalize_mode(mode)
    if norm is None:
        raise ValueError(f"Unsupported rendering mode {mode!r}; expected one of {VALID_ALT_SCREEN_MODES} or fullscreen/inline/auto.")
    src = normalize_source(source, default="user")
    pp = os.path.abspath(os.path.expanduser(path)) if path else policy_path(home=home)
    if home and not _is_within_real_root(home, pp):
        return {"ok": False, "policy_saved": False, "settings_applied": False, "altScreenMode": norm, "source": src, "policy_path": pp, "error": "policy_path_escapes_home"}
    doc: Dict[str, object] = {"version": SCHEMA_VERSION, "altScreenMode": norm, "source": src, "updatedAt": _now_iso()}  # noqa: OBJECT_OK
    _atomic_write_json(pp, doc)
    res: Dict[str, object] = {"ok": True, "policy_saved": True, "settings_applied": False, **doc, "policy_path": pp}  # noqa: OBJECT_OK
    if reconcile:
        rec = reconcile_agy_settings(home=home, policy_file=pp, ensure_policy_file=False)
        applied = bool(rec.get("ok"))
        res["reconciled"], res["settings_applied"], res["ok"] = rec, applied, applied
    return res


def reconcile_agy_settings(
    home: Optional[str] = None, settings_file: Optional[str] = None,
    policy_file: Optional[str] = None, ensure_policy_file: bool = True,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Reconcile `~/.gemini/antigravity-cli/settings.json` `altScreenMode` against `~/.omo/agy-render.json`."""
    pp = os.path.abspath(os.path.expanduser(policy_file)) if policy_file else policy_path(home=home)
    sp = os.path.abspath(os.path.expanduser(settings_file)) if settings_file else settings_path(home=home)
    if home and (not _is_within_real_root(home, pp) or not _is_within_real_root(home, sp)):
        return {"ok": False, "changed": False, "policy_path": pp, "settings_path": sp, "error": "path_escapes_home"}
    p_status, parsed, p_err = _read_policy_checked(pp)
    if p_status == "error":
        return {"ok": False, "changed": False, "policy_path": pp, "settings_path": sp, "error": p_err or "policy_read_error"}
    desired = str(parsed["altScreenMode"]) if parsed else DEFAULT_ALT_SCREEN_MODE
    source = str(parsed["source"]) if parsed else "plugin-default"
    policy_created = False
    if ensure_policy_file and p_status == "missing":
        try:
            _atomic_write_json(pp, {"version": SCHEMA_VERSION, "altScreenMode": desired, "source": source, "updatedAt": _now_iso()})
            policy_created = True
        except OSError:
            pass
    try:
        os.lstat(sp)
        sp_exists = True
    except FileNotFoundError:
        sp_exists = False
    except OSError as exc:
        return {"ok": False, "changed": False, "altScreenMode": desired, "source": source, "policy_path": pp, "settings_path": sp, "error": f"settings_stat_error: {exc}"}
    cur = _read_json_dict(sp) if sp_exists else {}
    if cur is None:
        return {"ok": False, "changed": False, "altScreenMode": desired, "source": source, "policy_path": pp, "settings_path": sp, "error": "unparseable_settings_json"}
    prev = cur.get("altScreenMode")
    if prev == desired:
        return {"ok": True, "changed": False, "previous": prev, "altScreenMode": desired, "source": source, "policy_created": policy_created, "policy_path": pp, "settings_path": sp}
    cur["altScreenMode"] = desired
    try:
        _atomic_write_json(sp, cur)
    except OSError as exc:
        return {"ok": False, "changed": False, "previous": prev, "altScreenMode": desired, "source": source, "policy_path": pp, "settings_path": sp, "error": str(exc)}
    return {"ok": True, "changed": True, "previous": prev, "altScreenMode": desired, "source": source, "policy_created": policy_created, "policy_path": pp, "settings_path": sp}


def resolve_remote_render_mode(
    remote_policy_bytes: Optional[bytes],
    local_policy: Optional[Dict[str, object]] = None,  # noqa: OBJECT_OK
    remote_status: str = "auto",
) -> Tuple[Optional[str], str, bool]:
    """Choose remote `altScreenMode`, `source`, and seed flag; preserve existing state on error and never leak local overrides."""
    _ = local_policy
    st = ("missing" if remote_policy_bytes is None else "ok") if remote_status == "auto" else remote_status
    if st == "error":
        return None, "error", False
    if st == "missing":
        return DEFAULT_ALT_SCREEN_MODE, "plugin-default", True
    if not remote_policy_bytes:
        return None, "error", False
    try:
        raw = json.loads(remote_policy_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None, "error", False
    if not isinstance(raw, dict):
        return None, "error", False
    rmode = normalize_mode(str(raw.get("altScreenMode") or raw.get("mode") or ""))
    if not rmode:
        return None, "error", False
    return rmode, normalize_source(str(raw.get("source") or "plugin-default"), default="user"), False


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for `agy-omo render [status|fullscreen|always|default|inline|never|set|reconcile]`."""
    parser = argparse.ArgumentParser(prog="agy-omo render", description="Manage Antigravity CLI altScreenMode policy (~/.omo/agy-render.json).")
    parser.add_argument("action", nargs="?", default="status", help="status | reconcile | set | fullscreen | always | default | inline | never")
    parser.add_argument("mode", nargs="?", default=None, help="Target mode when action is 'set'.")
    parser.add_argument("--source", default="user", help="Config writer source (plugin-default, external, user, or lowercase app id).")
    parser.add_argument("--home", default=None, help="Override home directory.")
    args = parser.parse_args(argv)
    act = str(args.action or "status").strip().lower()
    if act == "status":
        pol = load_render_policy(home=args.home)
        cur = (_read_json_dict(settings_path(home=args.home)) or {}).get("altScreenMode")
        ok = "error" not in pol
        out = {"ok": ok, "policy": pol, "settings_altScreenMode": cur, "in_sync": ok and cur == pol["altScreenMode"], "settings_path": settings_path(home=args.home)}
        print(json.dumps(out, indent=2, ensure_ascii=False)); return 0 if ok else 1
    if act == "reconcile":
        rec = reconcile_agy_settings(home=args.home)
        print(json.dumps(rec, indent=2, ensure_ascii=False)); return 0 if rec.get("ok") else 1
    target = args.mode if act == "set" else act
    try:
        res = save_render_policy(str(target or ""), source=args.source, home=args.home, reconcile=True)
    except ValueError as exc:
        sys.stderr.write(f"[agy-omo render] {exc}\n"); return 2
    print(json.dumps(res, indent=2, ensure_ascii=False)); return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
