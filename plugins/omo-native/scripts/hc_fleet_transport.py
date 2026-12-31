#!/usr/bin/env python3
"""Remote `hc` file/exec transport and host-specific template/config rendering."""
from __future__ import annotations

import json, os, re, subprocess, time
from collections.abc import Callable
from typing import Final

from agent_cache import codex_tier_candidates, configured_codex_tier_slug, split_codex_fast_slug

HOME: Final[str] = os.path.expanduser("~")
PLUGIN_ROOT: Final[str] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_REMOTE_OS_CACHE: dict[str, str] = {}
_REMOTE_HOME_CACHE: dict[str, str] = {}


class FleetDeployError(Exception):
    """Raised when fleet discovery, file transfer, or remote execution fails."""


def run_hc(args: list[str], input_bytes: bytes | None = None, timeout: int = 30) -> subprocess.CompletedProcess[bytes]:
    """Run an `hc` CLI command and return raw byte output."""
    return subprocess.run(["hc", *args], input=input_bytes, capture_output=True, timeout=timeout)


_MACHINE_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$"); _MACHINE_STATE_RE: Final[re.Pattern[str]] = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")


def is_valid_machine_entry(entry: object) -> bool:  # noqa: OBJECT_OK
    """Validate one canonical `hc machine ls` entry (no padding, control chars, or malformed states)."""
    return isinstance(entry, dict) and isinstance(entry.get("name"), str) and bool(_MACHINE_NAME_RE.fullmatch(entry["name"])) and isinstance(entry.get("state"), str) and bool(_MACHINE_STATE_RE.fullmatch(entry["state"]))


def list_machines() -> list[dict[str, object]]:  # noqa: OBJECT_OK
    """List connected and known machines reported by `hc machine ls --json`."""
    res = run_hc(["machine", "ls", "--json"], timeout=15)
    if res.returncode != 0: raise FleetDeployError(res.stderr.decode("utf-8", errors="replace").strip())
    try: data = json.loads(res.stdout.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as exc: raise FleetDeployError("invalid JSON from hc machine ls") from exc
    if not isinstance(data, dict) or not isinstance(data.get("machines"), list): raise FleetDeployError("malformed machine list from hc machine ls")
    machines = data["machines"]
    if not all(is_valid_machine_entry(m) for m in machines): raise FleetDeployError("malformed machine entry from hc machine ls")
    return list(machines)


_WIN_ABS_PROFILE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:[A-Za-z]:[\\/][^<>\"|?*\x00-\x1f\x7f]+|\\\\[^\\/:*?\"<>|\x00-\x1f\x7f]+[\\/][^\\/:*?\"<>|\x00-\x1f\x7f]+(?:[\\/][^<>\"|?*\x00-\x1f\x7f]*)?)$"
)
_CTRL_CHAR_RE: Final[re.Pattern[str]] = re.compile(r"[\x00-\x1f\x7f]")


def detect_remote_home(machine: str, os_kind: str) -> str:
    """Resolve and cache the home/profile directory on remote `hc` targets."""
    cached = _REMOTE_HOME_CACHE.get(machine)
    if cached:
        return cached
    if os_kind == "windows":
        res = run_hc(["exec", "--on", machine, "cmd /c echo %USERPROFILE%"], timeout=15)
        try: raw = res.stdout.decode("utf-8") if res.returncode == 0 else ""
        except UnicodeDecodeError as exc: raise FleetDeployError(f"Non-UTF-8 %USERPROFILE% on {machine}: {exc}") from exc
        home = raw[:-2] if raw.endswith("\r\n") else (raw[:-1] if raw.endswith("\n") else raw)
        if not home or home != home.strip() or _CTRL_CHAR_RE.search(home) or "%" in home or not _WIN_ABS_PROFILE_RE.fullmatch(home):
            raise FleetDeployError(f"Could not resolve %USERPROFILE% on {machine}: {res.stderr.decode('utf-8', errors='replace').strip() or home}")
        _REMOTE_HOME_CACHE[machine] = home
        return home
    res = run_hc(["exec", "--on", machine, "--", "sh", "-c", 'printf %s "$HOME"'], timeout=15)
    try: home = res.stdout.decode("utf-8") if res.returncode == 0 else ""
    except UnicodeDecodeError as exc: raise FleetDeployError(f"Non-UTF-8 $HOME on {machine}: {exc}") from exc
    if not home or not home.startswith("/") or home != home.strip() or _CTRL_CHAR_RE.search(home):
        raise FleetDeployError(f"Could not resolve $HOME on {machine}: {res.stderr.decode('utf-8', errors='replace').strip() or home}")
    _REMOTE_HOME_CACHE[machine] = home
    return home


def _resolve_remote_path(machine: str, rel_path: str, verify_posix_home: bool = False) -> str:
    if rel_path.startswith("/") or re.match(r"^[A-Za-z]:[/\\]", rel_path):
        return rel_path
    os_kind = _REMOTE_OS_CACHE.get(machine) or detect_os(machine)
    if os_kind == "windows":
        home = detect_remote_home(machine, "windows").rstrip("/\\")
        win_rel = rel_path.replace("/", "\\").lstrip("\\")
        return f"{home}\\{win_rel}"
    if verify_posix_home:
        home = detect_remote_home(machine, os_kind).rstrip("/")
        return f"{home}/{rel_path.lstrip('/')}"
    cached = _REMOTE_HOME_CACHE.get(machine, "")
    if cached.startswith("/"):
        return f"{cached.rstrip('/')}/{rel_path.lstrip('/')}"
    return rel_path


_REMOTE_EXACT_MISSING_LINE_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:(?:error|hc(?:\s+file\s+read)?)\s*:\s*)*"
    r"(?:(?:failed to (?:read|open)|cannot (?:read|open))\s+(?P<path>(?:[\"'`]?[A-Za-z]:)?[^:\r\n]+?)\s*:\s*"
    r"(?:no such file or directory|file not found|(?:the system )?cannot find the (?:file|path) specified|file does not exist)"
    r"|no\s+file\s+(?P<nf_path>(?:[\"'`]?[A-Za-z]:)?[^:\r\n]+?))"
    r"(?:\.?\s*\((?:os error|errno)\s*(?:2|3)\))?\.?$",
    re.IGNORECASE,
)


def _unquote_path(raw: str, is_win: bool) -> str:
    s = raw.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'`":
        s = s[1:-1]
    return s.replace("\\", "/") if is_win else s


def _is_abs_path(p: str, is_win: bool) -> bool:
    return (bool(re.match(r"^[A-Za-z]:/", p)) or p.startswith("//")) if is_win else p.startswith("/")


def _matches_missing_path(diag_raw: str, target: str, is_win: bool) -> bool:
    d, t = _unquote_path(diag_raw, is_win), _unquote_path(target, is_win)
    if not d or not t or _is_abs_path(d, is_win) != _is_abs_path(t, is_win):
        return False
    if not _is_abs_path(d, is_win):
        while d.startswith("./") and not d.startswith(".//"):
            d = d[2:]
        while t.startswith("./") and not t.startswith(".//"):
            t = t[2:]
    return (d.lower() == t.lower()) if is_win else (d == t)


def remote_read_checked(machine: str, rel_path: str) -> tuple[str, bytes | None]:
    """Read a remote file distinguishing `('ok', bytes)`, confirmed `('missing', None)`, and `('error', None)`."""
    try:
        is_win = (_REMOTE_OS_CACHE.get(machine) or detect_os(machine)) == "windows"
        target = _resolve_remote_path(machine, rel_path, verify_posix_home=True)
        res = run_hc(["file", "read", "--on", machine, target], timeout=20)
    except (FleetDeployError, OSError, subprocess.SubprocessError, ValueError):
        return "error", None
    if res.returncode == 0:
        return "ok", res.stdout
    try:
        dec_err = (res.stderr or b"").decode("utf-8")
        dec_out = (res.stdout or b"").decode("utf-8")
    except UnicodeDecodeError:
        return "error", None
    lines = [ln.strip() for raw in (dec_err, dec_out) for ln in raw.splitlines() if ln.strip()]
    if not lines:
        return "error", None
    if len(lines) == 1 and lines[0].startswith("{"):
        try:
            err = json.loads(lines[0]).get("error")
            if isinstance(err, dict) and err.get("kind") == "not_found":
                raw_msg = str(err.get("message") or "").strip()
                diag = re.sub(r"^(?:no\s+file|file\s+not\s+found|not\s+found)\s*:?\s*", "", raw_msg, flags=re.I)
                if _matches_missing_path(diag, target, is_win):
                    return "missing", None
        except (ValueError, RecursionError):
            return "error", None
        return "error", None
    for ln in lines:
        m = _REMOTE_EXACT_MISSING_LINE_RE.fullmatch(ln)
        if not m:
            return "error", None
        gp = m.group("path") or m.group("nf_path")
        if not gp or not _matches_missing_path(gp, target, is_win):
            return "error", None
    return "missing", None


def _default_remote_read(machine: str, rel_path: str) -> bytes | None:
    status, data = remote_read_checked(machine, rel_path)
    return data if status == "ok" else None


remote_read = _default_remote_read


_TRANSIENT_WIN_WRITE_MARKERS: Final[tuple[str, ...]] = ("os error 5", "os error 32", "access is denied", "액세스가 거부")


def remote_write(machine: str, rel_path: str, data_bytes: bytes) -> None:
    """Write bytes to a file on a remote `hc` machine relative to its home/profile directory."""
    target = _resolve_remote_path(machine, rel_path)
    last_err = ""
    for attempt in range(3):
        res = run_hc(["file", "write", "--on", machine, target], input_bytes=data_bytes, timeout=20)
        if res.returncode == 0:
            return
        last_err = res.stderr.decode("utf-8", errors="replace").strip()
        lowered = last_err.lower()
        if attempt < 2 and any(marker in lowered for marker in _TRANSIENT_WIN_WRITE_MARKERS):
            time.sleep(0.3 * (attempt + 1))
            continue
        break
    raise FleetDeployError(f"hc file write failed for {machine}:{target}: {last_err}")


def merge_json_remote(
    machine: str,
    rel_path: str,
    updater: Callable[[dict[str, object]], dict[str, object]],  # noqa: OBJECT_OK
) -> dict[str, object]:  # noqa: OBJECT_OK
    """Read, transform, and atomically write a remote JSON object file, aborting on indeterminate reads."""
    if remote_read is _default_remote_read:
        st, raw = remote_read_checked(machine, rel_path)
        if st == "error":
            raise FleetDeployError(f"Failed to read remote JSON {machine}:{rel_path}; aborting overwrite")
    else:
        raw = remote_read(machine, rel_path)
        st = "ok" if raw is not None else "missing"
    obj: dict[str, object] = {}  # noqa: OBJECT_OK
    if st == "ok" and raw is not None:
        try:
            text = raw.decode("utf-8-sig").strip()
            loaded = json.loads(text) if text else None
        except (UnicodeDecodeError, ValueError, RecursionError) as exc:
            raise FleetDeployError(f"Invalid UTF-8/JSON in {machine}:{rel_path}: {exc}") from exc
        if not isinstance(loaded, dict):
            raise FleetDeployError(f"Expected JSON object in {machine}:{rel_path}")
        obj = loaded
    updated = updater(obj)
    payload = (json.dumps(updated, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    remote_write(machine, rel_path, payload)
    return updated


def detect_os(machine: str) -> str:
    """Detect and cache remote host OS family (`unix` or `windows`)."""
    cached = _REMOTE_OS_CACHE.get(machine)
    if cached:
        return cached
    res = run_hc(["exec", "--on", machine, "--", "uname", "-s"], timeout=15)
    if res.returncode == 0:
        out = res.stdout.decode("utf-8", errors="replace").strip().lower()
        if "darwin" in out or "linux" in out:
            _REMOTE_OS_CACHE[machine] = "unix"
            return "unix"
    res_win = run_hc(["exec", "--on", machine, "--", "cmd", "/c", "echo", "%OS%"], timeout=15)
    if res_win.returncode == 0 and "windows_nt" in res_win.stdout.decode("utf-8", errors="replace").lower():
        _REMOTE_OS_CACHE[machine] = "windows"
        return "windows"
    raise FleetDeployError(f"Could not detect OS on {machine}: {res.stderr.decode('utf-8', errors='replace').strip()}")


def probe_remote_codex_models(machine: str) -> set[str]:
    """Read cached Codex model slugs from a remote `hc` host."""
    raw = remote_read(machine, ".codex/models_cache.json")
    if not raw:
        return set()
    try:
        data = json.loads(raw.decode("utf-8", errors="replace"))
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return set()
    models = data.get("models") if isinstance(data, dict) else data
    if not isinstance(models, list):
        return set()
    return {str(m.get("slug")) for m in models if isinstance(m, dict) and m.get("slug")}


def pick_codex_slug(tier: str, cached_slugs: set[str]) -> str:
    """Choose the highest matching Codex model slug for a logical tier (`omo.jsonc` override wins)."""
    override = configured_codex_tier_slug(tier)
    if override:
        return split_codex_fast_slug(override)[0] or override
    cands = codex_tier_candidates(tier)
    cached_base = {split_codex_fast_slug(s)[0] or s for s in cached_slugs}
    if cached_base:
        for slug in cands:
            if slug in cached_base:
                return slug
    return split_codex_fast_slug(cands[0])[0] or cands[0]


def _format_codex_label(slug: str, tier_title: str) -> str:
    trimmed = slug[4:] if slug.startswith("gpt-") else slug
    version = trimmed.split("-", 1)[0]
    return f"GPT-{version} {tier_title}"


def render_template_for_host(tmpl_name: str, raw_bytes: bytes, cached_slugs: set[str]) -> bytes:
    """Adapt Codex `hc` template model slugs and labels for the target host catalog."""
    if not tmpl_name.startswith("codex-"):
        return raw_bytes
    text = raw_bytes.decode("utf-8", errors="replace")
    sol_slug = pick_codex_slug("sol", cached_slugs)
    astra_slug = pick_codex_slug("astra", cached_slugs)
    luna_slug = pick_codex_slug("luna", cached_slugs)
    text = re.sub(r"gpt-6(?:\.\d+)?-sol", sol_slug, text)
    text = re.sub(r"gpt-6(?:\.\d+)?-astra", astra_slug, text)
    text = re.sub(r"gpt-6(?:\.\d+)?-luna(?:-fast)?", luna_slug, text)
    text = re.sub(r"GPT-6(?:\.\d+)? Sol", _format_codex_label(sol_slug, "Sol"), text)
    text = re.sub(r"GPT-6(?:\.\d+)? Astra", _format_codex_label(astra_slug, "Astra"), text)
    return text.encode("utf-8")


def render_python_commands(text: str, os_kind: str) -> bytes:
    """Normalize command fields even when deploying from a Windows installation."""
    executable = "python" if os_kind == "windows" else "python3"
    return re.sub(r'("command"\s*:\s*")python3?(?=[" ])', rf"\g<1>{executable}", text).encode("utf-8")


def render_for_os(rel_path: str, os_kind: str) -> bytes:
    """Render native hooks and MCP launchers for the destination OS."""
    with open(os.path.join(PLUGIN_ROOT, rel_path), encoding="utf-8") as f:
        return render_python_commands(f.read(), os_kind)
