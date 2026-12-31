#!/usr/bin/env python3
"""Startup version & update checker for installed active CLIs (`claude`, `codex`, `omo`, `grok`, `gemini`)."""
from __future__ import annotations

import argparse, json, os, re, sys, threading, time, urllib.error, urllib.request  # noqa: E401
from typing import Callable, Dict, Final, List, Optional, Tuple, TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path: sys.path.insert(0, SCRIPT_DIR)

import agy_omo_config, harness_probe, hook_state, omo_paths  # noqa: E401, E402

HOME: Final[str] = os.path.expanduser("~")
CACHE_PATH: str = os.path.join(HOME, ".gemini", "antigravity-cli", "cache", "tool-updates-state.json")
DEFAULT_TTL_SECONDS: Final[int] = 1800
CLAUDE_NATIVE_LATEST_URL: Final[str] = (
    "https://storage.googleapis.com/claude-code-dist-86c565f3-f756-42ad-8dfa-d59b1c096819/claude-code-releases/latest"
)
CLAUDE_NPM_LATEST_URL: Final[str] = "https://registry.npmjs.org/@anthropic-ai/claude-code/latest"
CODEX_NPM_LATEST_URL: Final[str] = "https://registry.npmjs.org/@openai/codex/latest"
GEMINI_NPM_LATEST_URL: Final[str] = "https://registry.npmjs.org/@google/gemini-cli/latest"
OMO_CHANNEL_LATEST_URL: Final[str] = "https://get.omo.dev/channels/latest"
TRACKED_TOOLS: Final[Tuple[str, ...]] = ("claude", "codex", "omo", "grok", "gemini")
_SEMVER_RE: Final[re.Pattern[str]] = re.compile(r"(\d+\.\d+(?:\.\d+)*)")
_CLAUDE_SHARE_RE: Final[re.Pattern[str]] = re.compile(r"\.local[/\\]share[/\\]claude[/\\]versions[/\\](\d+\.\d+(?:\.\d+)*)")
_CODEX_STAND_RE: Final[re.Pattern[str]] = re.compile(r"\.codex[/\\]packages[/\\]standalone[/\\]releases[/\\](\d+\.\d+(?:\.\d+)*)")


class ToolUpdateEntry(TypedDict):
    installed: Optional[str]
    latest: Optional[str]
    update_available: bool
    method: str
    path: Optional[str]


class ToolUpdatesReport(TypedDict):
    checked_at: int
    from_cache: bool
    tools: Dict[str, ToolUpdateEntry]
    outdated: List[str]


def _extract_version_str(raw: Optional[str]) -> Optional[str]:
    m = _SEMVER_RE.search(raw.strip()) if isinstance(raw, str) and raw.strip() else None
    return m.group(1) if m else None


def parse_semver(raw: Optional[str]) -> Optional[Tuple[int, ...]]:
    """Extract the first numeric dotted version string into an integer tuple."""
    ver = _extract_version_str(raw)
    return tuple(int(p) for p in ver.split(".")) if ver else None


def _extract_omo_version_str(raw: Optional[str]) -> Optional[str]:
    import omo_installer  # noqa: PLC0415

    return omo_installer._extract_valid_semver(raw)


def is_update_available(installed: Optional[str], latest: Optional[str]) -> bool:
    """Return True only when both versions parse and `latest > installed` (prerelease-aware)."""
    cmp_res = omo_paths.compare_semver(installed, latest)
    if cmp_res is not None:
        return cmp_res < 0
    inst_t, lat_t = parse_semver(installed), parse_semver(latest)
    return bool(inst_t is not None and lat_t is not None and lat_t > inst_t)


def _detect_pkg_method(path_str: str, real_str: str, default_method: str, is_claude: bool) -> str:
    combined = f"{path_str}\n{real_str}".lower().replace("\\", "/")
    if os.name != "nt" and path_str == ("/usr/bin/claude" if is_claude else "/usr/bin/codex"):
        if not is_claude:
            return "pacman"
        try:
            with open(path_str, "r", encoding="utf-8", errors="replace") as f:
                if "DISABLE_UPDATES=1" in f.read(1024):
                    return "pacman"
        except OSError:
            return "pacman"
    if os.name == "nt" and path_str.lower().endswith((".cmd", ".bat")):
        try:
            with open(path_str, "r", encoding="utf-8", errors="replace") as f:
                combined = f"{combined}\n{f.read(1024).lower().replace(chr(92), '/')}"
        except OSError as exc:
            sys.stderr.write(f"[omo-native] warning: failed to read {path_str}: {exc}\n")
    for method, needles in (
        ("homebrew", ("cellar", "caskroom")),
        ("bun", (".bun",)),
        ("npm", ("node_modules", "/npm/", "nvm", "npm")),
        ("homebrew", ("homebrew",)),
    ):
        if any(tok in combined for tok in needles):
            return method
    if is_claude and (".local/share/claude" in combined or ".local/bin" in combined):
        return "native"
    if not is_claude and ".codex/packages/standalone" in combined:
        return "standalone"
    return default_method


def _probe_cli_tool(name: str, share_re: re.Pattern[str], default_method: str, is_claude: bool) -> Tuple[Optional[str], str, Optional[str]]:
    bin_path = harness_probe.find_binary(name)
    if not bin_path:
        return None, default_method, None
    real_p = os.path.realpath(bin_path)
    method = _detect_pkg_method(bin_path, real_p, default_method, is_claude=is_claude)
    m = share_re.search(real_p)
    ver = m.group(1) if m else _extract_version_str(harness_probe._probe_version(bin_path))
    return ver, method, bin_path


def _probe_omo_tool() -> Tuple[Optional[str], str, Optional[str]]:
    import omo_installer  # noqa: PLC0415

    bin_path = harness_probe.find_binary("omo")
    if not bin_path:
        return None, "native", None
    real_p = os.path.realpath(bin_path)
    low = f"{bin_path}\n{real_p}".lower().replace("\\", "/")
    method = "bun" if ".bun" in low else ("npm" if any(t in low for t in ("node_modules", "/npm/", "nvm")) else "native")
    ver = omo_installer._probe_omo_version(bin_path)
    return ver, method, bin_path


def _probe_grok_tool() -> Tuple[Optional[str], str, Optional[str]]:
    bin_path = harness_probe.find_binary("grok")
    if not bin_path: return None, "native", None
    return _extract_version_str(harness_probe._probe_version(bin_path)), "native", bin_path


def _probe_gemini_tool() -> Tuple[Optional[str], str, Optional[str]]:
    bin_path = harness_probe.find_binary("gemini")
    if not bin_path: return None, "npm", None
    real_p = os.path.realpath(bin_path)
    return _extract_version_str(harness_probe._probe_version(bin_path)), _detect_pkg_method(bin_path, real_p, "npm", is_claude=False), bin_path


def detect_local_tools(tools: Optional[Tuple[str, ...]] = None) -> Dict[str, Tuple[Optional[str], str, Optional[str]]]:
    """Return `(installed_version, install_method, bin_path)` for requested tracked external CLIs."""
    probes: Dict[str, Callable[[], Tuple[Optional[str], str, Optional[str]]]] = {
        "claude": lambda: _probe_cli_tool("claude", _CLAUDE_SHARE_RE, "native", True),
        "codex": lambda: _probe_cli_tool("codex", _CODEX_STAND_RE, "standalone", False),
        "omo": _probe_omo_tool,
        "grok": _probe_grok_tool,
        "gemini": _probe_gemini_tool,
    }
    wanted = tuple(k for k in (tools if tools is not None else TRACKED_TOOLS) if k in probes)
    return {k: probes[k]() for k in wanted}


def _http_get_text(url: str, timeout: float) -> Optional[str]:
    req = urllib.request.Request(url, headers={"User-Agent": "omo-native-update-check/1.0", "Accept": "application/json, text/plain"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace").strip()
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


def _fetch_npm_latest(url: str, timeout: float) -> Optional[str]:
    raw = _http_get_text(url, timeout)
    if not raw: return None
    try: data = json.loads(raw)
    except json.JSONDecodeError: return None
    return _extract_version_str(data.get("version")) if isinstance(data, dict) else None


def _fetch_grok_latest(timeout: float) -> Optional[str]:
    import subprocess  # noqa: PLC0415

    bin_path = harness_probe.find_binary("grok")
    if not bin_path: return None
    try:
        res = subprocess.run([bin_path, "update", "--check", "--json"], stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=max(0.05, float(timeout)), env=harness_probe._extended_env())
        data = json.loads(res.stdout) if (res.returncode == 0 and res.stdout.strip()) else None
        return _extract_version_str(data.get("latestVersion")) if isinstance(data, dict) else None
    except (OSError, subprocess.SubprocessError, ValueError): return None


def fetch_latest_versions(timeout: float = 2.0, tools: Optional[Tuple[str, ...]] = None) -> Dict[str, Optional[str]]:
    """Fetch latest published versions in parallel strictly for requested (installed & active) tools."""
    all_tasks: Dict[str, Callable[[float], Optional[str]]] = {
        "claude": lambda t: _extract_version_str(_http_get_text(CLAUDE_NATIVE_LATEST_URL, t)) or _fetch_npm_latest(CLAUDE_NPM_LATEST_URL, t),
        "codex": lambda t: _fetch_npm_latest(CODEX_NPM_LATEST_URL, t),
        "omo": lambda t: _extract_omo_version_str(_http_get_text(OMO_CHANNEL_LATEST_URL, t)),
        "grok": _fetch_grok_latest,
        "gemini": lambda t: _fetch_npm_latest(GEMINI_NPM_LATEST_URL, t),
    }
    wanted = tuple(k for k in (tools if tools is not None else TRACKED_TOOLS) if k in all_tasks)
    out: Dict[str, Optional[str]] = {k: None for k in wanted}
    if not wanted: return out
    deadline = time.monotonic() + max(0.05, float(timeout))
    def _worker(nm: str) -> None:
        try: out[nm] = all_tasks[nm](max(0.05, deadline - time.monotonic()))
        except (urllib.error.URLError, TimeoutError, OSError, ValueError): out[nm] = None
    threads = [threading.Thread(target=_worker, args=(nm,), daemon=True) for nm in wanted]
    for th in threads: th.start()
    for th in threads:
        rem = deadline - time.monotonic()
        if rem > 0: th.join(timeout=rem)
    return dict(out)


def _read_cache() -> Tuple[int, Dict[str, Optional[str]]]:
    try:
        with open(CACHE_PATH, encoding="utf-8") as f: data = json.load(f)
    except (OSError, json.JSONDecodeError): return 0, {}
    if not isinstance(data, dict): return 0, {}
    ts = int(data["checked_at"]) if isinstance(data.get("checked_at"), (int, float)) else 0
    latest_raw = data.get("latest")
    latest = {k: latest_raw[k].strip() for k in TRACKED_TOOLS if isinstance(latest_raw, dict) and isinstance(latest_raw.get(k), str) and latest_raw[k].strip()}
    return ts, latest


def _write_json_atomic(path: str, obj: Dict[str, object]) -> None:  # noqa: OBJECT_OK
    hook_state.atomic_write_text(path, json.dumps(obj, indent=2, ensure_ascii=False))


def _write_cache(checked_at: int, latest: Dict[str, Optional[str]]) -> None: _write_json_atomic(CACHE_PATH, {"checked_at": checked_at, "latest": latest})


def check_all(force_refresh: bool = False, offline: bool = False, timeout: float = 2.0) -> ToolUpdatesReport:
    """Check installed vs latest versions strictly for installed & non-disabled external CLIs."""
    import inspect  # noqa: PLC0415

    now, disabled = int(time.time()), set(agy_omo_config.get_disabled_harnesses())
    enabled_tools = tuple(k for k in TRACKED_TOOLS if k not in disabled)
    local = detect_local_tools(enabled_tools) if "tools" in inspect.signature(detect_local_tools).parameters else detect_local_tools()
    active_tools = tuple(k for k in enabled_tools if k in local and local[k][2])
    cached_ts, cached_latest = _read_cache()
    raw_ttl = os.environ.get("OMO_UPDATE_CHECK_TTL", "").strip()
    ttl = int(raw_ttl) if raw_ttl.isdigit() else DEFAULT_TTL_SECONDS
    cache_fresh = bool(not active_tools or (cached_ts and (now - cached_ts) < ttl and all(cached_latest.get(k) for k in active_tools)))
    from_cache, checked_at, latest = True, (cached_ts or now), dict(cached_latest)

    if active_tools and not (offline or os.environ.get("OMO_SKIP_UPDATE_CHECK", "").strip() == "1") and (force_refresh or not cache_fresh):
        fetched = fetch_latest_versions(timeout=timeout, tools=active_tools) if "tools" in inspect.signature(fetch_latest_versions).parameters else fetch_latest_versions(timeout=timeout)
        latest.update({k: v for k, v in fetched.items() if v and k in active_tools})
        from_cache, checked_at = False, now
        try: _write_cache(checked_at, latest)
        except OSError as exc: sys.stderr.write(f"[omo-native] warning: failed to write tool-updates cache: {exc}\n")

    tools: Dict[str, ToolUpdateEntry] = {}
    for name in active_tools:
        inst, method, path = local[name]
        lat = latest.get(name)
        tools[name] = {"installed": inst, "latest": lat, "update_available": bool(inst and is_update_available(inst, lat)), "method": method, "path": path}
    return {"checked_at": checked_at, "from_cache": from_cache, "tools": tools, "outdated": [k for k in active_tools if tools[k]["update_available"]]}


def format_session_start_message(report: ToolUpdatesReport, script_cmd_fn: Callable[[str, str], str]) -> Tuple[str, bool]:
    """Render `[omo-native tool-versions]` and `[omo-native tool-updates-prompt]` for installed tools only."""
    parts, outdated_lines = [], []
    for name in TRACKED_TOOLS:
        e = report["tools"].get(name)
        if not e or not e.get("installed"): continue
        inst, lat = e["installed"], e["latest"]
        if e["update_available"] and lat:
            parts.append(f"{name}={inst}->{lat} ({e['method']})")
            outdated_lines.append(f"- `{name}`: {inst} -> {lat} (method={e['method']})")
        else:
            parts.append(f"{name}={inst} ({'latest' if lat else 'latest=unknown'})")
    if not parts: return "", False
    lines = [f"[omo-native tool-versions] {', '.join(parts)} [{'cache' if report['from_cache'] else 'live'}]"]
    outdated = report["outdated"]
    if outdated:
        names_arg = " ".join(outdated)
        lines.append(
            f"[omo-native tool-updates-prompt] Updates available for: {', '.join(outdated)}.\n"
            + "\n".join(outdated_lines)
            + "\nACTION REQUIRED (interactive sessions — skip only if running headless `-p` without user interaction): "
            "On this first turn, call `ask_question` to ask whether to update now:\n"
            f"1. `(Recommended) 이 머신 + 연결된 hc 전체 머신 자동 업데이트 ({', '.join(outdated)})` -> run `{script_cmd_fn('tool_updates.py', f'--upgrade {names_arg} --fleet')}`\n"
            f"2. `지금 이 머신만 업데이트 ({', '.join(outdated)})` -> run `{script_cmd_fn('tool_updates.py', f'--upgrade {names_arg} --local-only')}`\n"
            "3. `이번 세션은 건너뛰기` -> proceed without updating.\n"
            "If approved, run the selected command via `run_command` and report before/after versions."
        )
    return "\n".join(lines), False


def _run_upgrade_cli(args: argparse.Namespace) -> int:
    import tool_updates_fleet

    use_fleet = bool(args.fleet or (not args.local_only and harness_probe.find_binary("hc") and os.environ.get("OMO_IN_FLEET_DEPLOY", "").strip() != "1"))
    disabled = set(agy_omo_config.get_disabled_harnesses())
    explicit = [t for t in args.upgrade if t in TRACKED_TOOLS and t not in disabled] if args.upgrade else []
    if args.upgrade and not explicit: print(json.dumps({"ok": False, "local": {}, "error": f"no eligible enabled tools in {args.upgrade!r}"}, indent=2, ensure_ascii=False)); return 1
    if use_fleet:
        fleet_res, rc = tool_updates_fleet.run_fleet_upgrade_orchestrated(explicit, only=args.only, **({"offline": True} if args.offline else {}))
        print(json.dumps(fleet_res, indent=2, ensure_ascii=False)); return rc
    wanted = explicit if args.upgrade else list(check_all(force_refresh=(not args.offline), offline=bool(args.offline))["outdated"])
    if not wanted: print(json.dumps({"ok": True, "local": {}, "message": "all installed active tools are up to date"}, indent=2, ensure_ascii=False)); return 0
    local_res = {t: tool_updates_fleet.upgrade_local_tool(t, **({"offline": True} if args.offline else {})) for t in wanted}
    print(json.dumps({"local": local_res}, indent=2, ensure_ascii=False))
    return 1 if any(v.get("status") == "error" for v in local_res.values()) else 0


def main() -> int:
    hook_state.configure_stdio()
    parser = argparse.ArgumentParser(description="Check and upgrade claude and codex locally or across hc fleet.")
    parser.add_argument("--check", action="store_true", help="Check installed vs latest versions (default).")
    parser.add_argument("--refresh", action="store_true", help="Ignore cache TTL and query registries live.")
    parser.add_argument("--offline", action="store_true", help="Skip network checks and use cache/local only.")
    parser.add_argument("--upgrade", nargs="*", metavar="TOOL", help="Upgrade specified tools (or all outdated if omitted).")
    parser.add_argument("--fleet", action="store_true", help="Also upgrade all connected hc machines (default when hc is installed).")
    parser.add_argument("--local-only", "--no-fleet", dest="local_only", action="store_true", help="Upgrade only the local host and skip connected hc machines.")
    parser.add_argument("--only", nargs="+", help="Restrict fleet upgrade to specific hc machine names.")
    args = parser.parse_args()
    if args.upgrade is not None:
        return _run_upgrade_cli(args)
    print(json.dumps(check_all(force_refresh=args.refresh, offline=args.offline), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
