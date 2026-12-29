#!/usr/bin/env python3
"""Official macOS TCC permissions status & one-click guided grant helper.

Uses strictly official Apple Framework APIs (`ApplicationServices`, `CoreGraphics`,
`CoreFoundation`) and System Settings URL schemes (`x-apple.systempreferences:`).
Never modifies TCC databases or bypasses macOS security; clean no-op on non-macOS.
"""
from __future__ import annotations

import argparse, ctypes, json, os, platform, subprocess, sys, time  # noqa: E401
from typing import Callable, Dict, Final, List, Mapping, Optional, Sequence, Set, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

SETTINGS_URLS: Final[Dict[str, str]] = {
    "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
    "screen_recording": "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture",
    "automation": "x-apple.systempreferences:com.apple.preference.security?Privacy_Automation",
}
PANE_ALIASES: Final[Dict[str, str]] = {
    "all": "all", "accessibility": "accessibility", "screen": "screen_recording",
    "screen_recording": "screen_recording", "automation": "automation",
}
_SSH_ENV_VARS: Final[Tuple[str, ...]] = ("SSH_CONNECTION", "SSH_TTY", "SSH_CLIENT")
_AUTO_ENV_VARS: Final[Tuple[str, ...]] = (
    "CI", "GITHUB_ACTIONS", "OMO_IN_FLEET_DEPLOY", "DORI_LANE", "AGY_HEADLESS", "OMO_NON_INTERACTIVE",
)
_TERMINAL_RULES: Final[Tuple[Tuple[Tuple[str, ...], str, Tuple[str, ...]], ...]] = (
    (("doriterm",), "Doriterm", ("Doriterm.app",)), (("ghostty",), "Ghostty", ("Ghostty.app",)),
    (("iterm", "iterm.app", "iterm2"), "iTerm", ("iTerm.app",)), (("wezterm",), "WezTerm", ("WezTerm.app",)),
    (("kitty",), "Kitty", ("kitty.app", "Kitty.app")), (("alacritty",), "Alacritty", ("Alacritty.app",)),
    (("warp",), "Warp", ("Warp.app",)), (("antigravity",), "Antigravity", ("Antigravity.app",)),
    (("cursor",), "Cursor", ("Cursor.app",)), (("vscode", "visual studio code", "code"), "Visual Studio Code", ("Visual Studio Code.app",)),
    (("apple_terminal", "com.apple.terminal", "terminal"), "Terminal", ("Terminal.app",)),
)
APP_SEARCH_DIRS: Tuple[str, ...] = ("/Applications", "/System/Applications/Utilities")
MACOS_CUA_APP_PATH: str = "/Applications/CuaDriver.app"
POLL_INTERVAL_SECONDS: float = 1.5


def check_accessibility(prompt: bool = False) -> Optional[bool]:
    """Probe macOS Accessibility trust via official `ApplicationServices` APIs."""
    if sys.platform != "darwin": return None
    try:
        app = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        if prompt:
            try:
                cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
                k_opt, k_true = ctypes.c_void_p.in_dll(app, "kAXTrustedCheckOptionPrompt"), ctypes.c_void_p.in_dll(cf, "kCFBooleanTrue")
                kcb = ctypes.addressof(ctypes.c_void_p.in_dll(cf, "kCFTypeDictionaryKeyCallBacks"))
                vcb = ctypes.addressof(ctypes.c_void_p.in_dll(cf, "kCFTypeDictionaryValueCallBacks"))
                vp_ptr = ctypes.POINTER(ctypes.c_void_p)
                cf.CFDictionaryCreate.argtypes, cf.CFDictionaryCreate.restype = [ctypes.c_void_p, vp_ptr, vp_ptr, ctypes.c_long, ctypes.c_void_p, ctypes.c_void_p], ctypes.c_void_p
                cf.CFRelease.argtypes, cf.CFRelease.restype = [ctypes.c_void_p], None
                opts = cf.CFDictionaryCreate(None, ctypes.byref(k_opt), ctypes.byref(k_true), 1, kcb, vcb)
                if opts:
                    try:
                        app.AXIsProcessTrustedWithOptions.argtypes, app.AXIsProcessTrustedWithOptions.restype = [ctypes.c_void_p], ctypes.c_bool
                        return bool(app.AXIsProcessTrustedWithOptions(opts))
                    finally: cf.CFRelease(opts)
            except (OSError, AttributeError, ValueError, ctypes.ArgumentError): pass
        app.AXIsProcessTrusted.argtypes, app.AXIsProcessTrusted.restype = [], ctypes.c_bool
        return bool(app.AXIsProcessTrusted())
    except (OSError, AttributeError, ValueError): return None


def check_screen_recording(prompt: bool = False) -> Optional[bool]:
    """Probe macOS Screen Recording trust via official `CoreGraphics` APIs."""
    if sys.platform != "darwin": return None
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        fn = cg.CGRequestScreenCaptureAccess if prompt else cg.CGPreflightScreenCaptureAccess
        fn.argtypes, fn.restype = [], ctypes.c_bool
        return bool(fn())
    except (OSError, AttributeError, ValueError): return None


def _find_bundle(bundle_names: Sequence[str], search_dirs: Sequence[str]) -> Optional[str]:
    for base in search_dirs:
        for bname in bundle_names:
            cand = os.path.join(base, bname)
            if os.path.exists(cand): return os.path.abspath(cand)
    return None


def discover_permission_targets(
    env: Optional[Mapping[str, str]] = None, home: Optional[str] = None,
) -> List[Dict[str, str]]:
    """Locate existing terminal `.app` bundles, `Antigravity.app`, `CuaDriver.app`, and `cua-driver`."""
    cur_env = os.environ if env is None else env
    base_home = os.path.abspath(os.path.expanduser(home)) if home else os.path.expanduser("~")
    search_dirs = [os.path.join(base_home, "Applications"), *APP_SEARCH_DIRS]
    targets: List[Dict[str, str]] = []
    seen: Set[str] = set()

    def _add(kind: str, label: str, path: Optional[str]) -> None:
        if path and os.path.exists(path):
            real = os.path.abspath(path)
            if real not in seen:
                seen.add(real); targets.append({"kind": kind, "label": label, "path": real})

    hints = " ".join(str(cur_env.get(k) or "").strip().lower() for k in ("TERM_PROGRAM", "__CFBundleIdentifier", "LC_TERMINAL"))
    if hints.strip():
        for keys, label, bundles in _TERMINAL_RULES:
            if any(k in hints for k in keys): _add("terminal", label, _find_bundle(bundles, search_dirs)); break
    _add("desktop_app", "Antigravity", _find_bundle(("Antigravity.app",), search_dirs))
    _add("desktop_app", "CuaDriver", MACOS_CUA_APP_PATH if os.path.exists(MACOS_CUA_APP_PATH) else _find_bundle(("CuaDriver.app",), search_dirs))

    omo_raw = str(cur_env.get("OMO_HOME") or "").strip()
    omo_root = os.path.abspath(os.path.expanduser(omo_raw)) if omo_raw else os.path.join(base_home, ".omo")
    hosts = ("darwin-arm64", "darwin-x64") if platform.machine().lower() in ("arm64", "aarch64") else ("darwin-x64", "darwin-arm64")
    for host in hosts:
        cua_bin = os.path.join(omo_root, "engines", "cua-driver", host, "cua-driver")
        if os.path.isfile(cua_bin): _add("desktop_binary", "cua-driver", cua_bin); break
    return targets


def permission_status(
    env: Optional[Mapping[str, str]] = None, home: Optional[str] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Return cross-platform structured macOS TCC permission status."""
    if sys.platform != "darwin":
        return {"applicable": False, "platform": sys.platform, "ready": True, "permissions": {}, "targets": []}
    acc, scr = check_accessibility(prompt=False), check_screen_recording(prompt=False)
    missing = [k for k, v in (("accessibility", acc), ("screen_recording", scr)) if v is False]
    return {
        "applicable": True, "platform": sys.platform, "ready": bool(acc is True and scr is True),
        "missing": missing, "permissions": {"accessibility": acc, "screen_recording": scr},
        "targets": discover_permission_targets(env=env, home=home), "settings_urls": dict(SETTINGS_URLS),
    }


def _interactive_skip_reason(
    env: Optional[Mapping[str, str]] = None, stdin_isatty: Optional[bool] = None,
    isolated: bool = False, no_prompt: bool = False, stderr_isatty: Optional[bool] = None,
) -> str:
    if sys.platform != "darwin": return "non_macos"
    if isolated: return "isolated_target_home"
    if no_prompt: return "no_prompt_flag"
    cur_env = os.environ if env is None else env
    if any(str(cur_env.get(k) or "").strip() for k in _SSH_ENV_VARS): return "ssh_session"
    if any(str(cur_env.get(k) or "").strip() for k in _AUTO_ENV_VARS): return "non_interactive_env"
    in_tty = sys.stdin.isatty() if stdin_isatty is None else bool(stdin_isatty)
    err_tty = sys.stderr.isatty() if stderr_isatty is None else bool(stderr_isatty)
    return "" if (in_tty and err_tty) else "non_tty"


def is_interactive_macos_gui(
    env: Optional[Mapping[str, str]] = None, stdin_isatty: Optional[bool] = None,
    isolated: bool = False, no_prompt: bool = False, stderr_isatty: Optional[bool] = None,
) -> bool:
    """Return True only for interactive local macOS GUI terminals (never SSH/CI/fleet/isolated)."""
    return _interactive_skip_reason(env, stdin_isatty, isolated, no_prompt, stderr_isatty) == ""


def _run_cmd(cmd: List[str], input_text: Optional[str] = None) -> bool:
    try:
        proc = subprocess.run(cmd, input=input_text, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError): return False


def _poll_until_granted(norm_pane: str, timeout: float) -> Tuple[Optional[bool], Optional[bool], bool]:
    deadline = time.monotonic() + max(0.0, float(timeout))
    acc, scr = check_accessibility(False), check_screen_recording(False)
    try:
        while True:
            done = (acc is True) if norm_pane == "accessibility" else ((scr is True) if norm_pane == "screen_recording" else (acc is True and scr is True))
            if done or time.monotonic() >= deadline: return acc, scr, done
            time.sleep(min(POLL_INTERVAL_SECONDS, max(0.05, deadline - time.monotonic())))
            acc, scr = check_accessibility(False), check_screen_recording(False)
    except KeyboardInterrupt: return acc, scr, False


def _reveal_actions(primary: Optional[str], reveal: bool, copy_path: bool) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    acts: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    if primary and reveal: acts.append({"action": "reveal_finder", "path": primary, "ok": _run_cmd(["open", "-R", primary])})
    if primary and copy_path: acts.append({"action": "copy_clipboard", "path": primary, "ok": _run_cmd(["pbcopy"], input_text=primary)})
    return acts


def _skipped_payload(reason: str, env: Optional[Mapping[str, str]] = None, home: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    st = permission_status(env=env, home=home)
    return {"applicable": True, "platform": sys.platform, "skipped": True, "skipped_reason": reason, "ready": bool(st.get("ready")), "permissions": st.get("permissions"), "targets": st.get("targets")}


def run_guided_grant(
    pane: str = "all", open_settings: bool = True, reveal: bool = True, copy_path: bool = True,
    wait: bool = False, timeout: float = 120.0, with_cua: bool = False,
    env: Optional[Mapping[str, str]] = None, home: Optional[str] = None,
    stdin_isatty: Optional[bool] = None, stderr_isatty: Optional[bool] = None, force: bool = False,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Trigger native macOS TCC prompts, open Privacy Settings, reveal target in Finder, and copy path."""
    if sys.platform != "darwin":
        return {"applicable": False, "platform": sys.platform, "ready": True, "actions": [], "permissions": {}, "targets": []}
    reason = "" if force else _interactive_skip_reason(env, stdin_isatty, False, False, stderr_isatty)
    if reason: return _skipped_payload(reason, env=env, home=home)
    norm = PANE_ALIASES.get(pane.strip().lower(), "all")
    acc, scr = check_accessibility(prompt=(norm in ("all", "accessibility"))), check_screen_recording(prompt=(norm in ("all", "screen_recording")))
    panes = [k for k, v in (("accessibility", acc), ("screen_recording", scr)) if v is not True] if norm == "all" else [norm]
    targets = discover_permission_targets(env=env, home=home)
    primary = targets[0]["path"] if targets else None
    actions: List[Dict[str, object]] = [  # noqa: OBJECT_OK
        {"action": "open_settings", "pane": p_key, "url": SETTINGS_URLS[p_key], "ok": _run_cmd(["open", SETTINGS_URLS[p_key]])}
        for p_key in (panes if open_settings else [])
    ] + _reveal_actions(primary, reveal, copy_path)
    cua_bin = next((t["path"] for t in targets if t.get("kind") == "desktop_binary"), None)
    if with_cua and cua_bin:
        actions.append({"action": "cua_permissions_grant", "path": cua_bin, "ok": _run_cmd([cua_bin, "permissions", "grant"])})

    msg = [f"[agy-omo] macOS Permissions Guided Setup: accessibility={acc}, screen_recording={scr}"]
    if panes: msg.append("  Opened System Settings: " + ", ".join(panes))
    if primary:
        msg.append(f"  Target: {primary}")
        if reveal: msg.append("  1) Drag the highlighted item from Finder into the System Settings list.")
        if copy_path: msg.append("  2) Or click '+' -> Cmd+Shift+G -> Cmd+V (path copied to clipboard).")
    if cua_bin and not with_cua: msg.append("  Tip: cua-driver detected; pass `--with-cua` or enable CuaDriver.app.")
    sys.stderr.write("\n".join(msg) + "\n")

    waited_ok = False
    if wait: acc, scr, waited_ok = _poll_until_granted(norm, timeout)
    ready = bool(acc is True and scr is True)
    return {
        "applicable": True, "platform": sys.platform, "ready": ready, "opened_panes": panes,
        "permissions": {"accessibility": acc, "screen_recording": scr}, "primary_target": primary,
        "targets": targets, "actions": actions, "waited": bool(wait), "granted": waited_ok if wait else ready,
    }


def maybe_prompt_after_install(
    isolated: bool = False, no_prompt: bool = False, env: Optional[Mapping[str, str]] = None,
    home: Optional[str] = None, stdin_isatty: Optional[bool] = None, stderr_isatty: Optional[bool] = None,
    input_fn: Optional[Callable[[], str]] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Safely offer one-click macOS permissions setup on local interactive GUI terminals only."""
    reason = _interactive_skip_reason(env, stdin_isatty, isolated, no_prompt, stderr_isatty)
    if reason: return {"prompted": False, "skipped_reason": reason}
    st = permission_status(env=env, home=home)
    missing = st.get("missing") if isinstance(st.get("missing"), list) else []
    if not missing: return {"prompted": False, "skipped_reason": "already_granted", "permissions": st.get("permissions")}
    targets = st.get("targets") if isinstance(st.get("targets"), list) else []
    t_paths = ", ".join(str(t.get("path")) for t in targets[:2] if isinstance(t, dict) and t.get("path"))
    sys.stderr.write(
        f"\n[agy-omo] Missing macOS permissions: {', '.join(str(m) for m in missing)}\n"
        + (f"[agy-omo] Detected target(s): {t_paths}\n" if t_paths else "")
        + "[agy-omo] Open macOS Privacy Settings & reveal app in Finder now? [y/N]: "
    )
    sys.stderr.flush()
    try: answer = (input_fn() if input_fn is not None else sys.stdin.readline()).strip().lower()
    except (EOFError, KeyboardInterrupt, OSError): answer = ""
    if answer in ("y", "yes"):
        return {"prompted": True, "accepted": True, "result": run_guided_grant(pane="all", env=env, home=home, stdin_isatty=stdin_isatty, stderr_isatty=stderr_isatty)}
    sys.stderr.write("Run 'agy-omo permissions grant' anytime.\n")
    return {"prompted": True, "accepted": False, "missing": missing}


def _emit(payload: Dict[str, object], as_json: bool) -> None:  # noqa: OBJECT_OK
    if as_json: print(json.dumps(payload, indent=2, ensure_ascii=False)); return
    if not payload.get("applicable", True): print(f"macOS permissions helper not applicable on {payload.get('platform')}."); return
    perms = payload.get("permissions") if isinstance(payload.get("permissions"), dict) else {}
    print(f"ready={payload.get('ready')} accessibility={perms.get('accessibility')} screen_recording={perms.get('screen_recording')}")
    for t in payload.get("targets") or []:
        if isinstance(t, dict): print(f"  target[{t.get('kind')}]: {t.get('path')}")


def main(argv: Optional[List[str]] = None) -> int:
    try: __import__("hook_state").configure_stdio()
    except ImportError: pass
    p = argparse.ArgumentParser(prog="agy-omo permissions", description="Official macOS TCC permissions status & guided grant helper.")
    p.add_argument("--json", action="store_true")
    sub = p.add_subparsers(dest="cmd")
    sub.add_parser("status").add_argument("--json", action="store_true")
    p_g = sub.add_parser("grant")
    p_g.add_argument("--pane", default="all", choices=tuple(PANE_ALIASES.keys()))
    p_g.add_argument("--wait", action="store_true"); p_g.add_argument("--timeout", type=float, default=120.0)
    for fl in ("--no-open", "--no-reveal", "--no-copy", "--with-cua", "--force", "--json"): p_g.add_argument(fl, action="store_true")
    p_o = sub.add_parser("open")
    p_o.add_argument("pane", nargs="?", default="accessibility", choices=tuple(PANE_ALIASES.keys()))
    for fl in ("--force", "--json"): p_o.add_argument(fl, action="store_true")
    p_r = sub.add_parser("reveal")
    for fl in ("--no-copy", "--force", "--json"): p_r.add_argument(fl, action="store_true")

    args = p.parse_args(argv)
    if args.cmd in (None, "status"): _emit(permission_status(), bool(args.json)); return 0
    if args.cmd == "grant":
        _emit(run_guided_grant(args.pane, not args.no_open, not args.no_reveal, not args.no_copy, args.wait, args.timeout, args.with_cua, force=bool(args.force)), bool(args.json)); return 0
    if args.cmd in ("open", "reveal"):
        if sys.platform != "darwin": _emit({"applicable": False, "platform": sys.platform, "ready": True, ("opened" if args.cmd == "open" else "targets"): []}, bool(args.json)); return 0
        reason = "" if args.force else _interactive_skip_reason()
        if reason: _emit(_skipped_payload(reason), bool(args.json)); return 0
        if args.cmd == "open":
            norm = PANE_ALIASES.get(args.pane, "accessibility")
            keys = list(SETTINGS_URLS.keys()) if norm == "all" else [norm]
            _emit({"applicable": True, "platform": sys.platform, "opened": [{"pane": k, "url": SETTINGS_URLS[k], "ok": _run_cmd(["open", SETTINGS_URLS[k]])} for k in keys]}, bool(args.json)); return 0
        targets = discover_permission_targets()
        primary = targets[0]["path"] if targets else None
        _emit({"applicable": True, "platform": sys.platform, "primary_target": primary, "targets": targets, "actions": _reveal_actions(primary, True, not args.no_copy)}, bool(args.json)); return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
