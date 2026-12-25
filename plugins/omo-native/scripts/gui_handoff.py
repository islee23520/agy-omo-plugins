#!/usr/bin/env python3
"""Official `ConversationService` query, `antigravity://` handoff builder, and OS opener."""
from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, Final, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

MIN_SIDEBAR_APP_VERSION: Final[Tuple[int, int, int]] = (2, 43, 0)
MIN_SIDEBAR_APP_STR: Final[str] = "2.43.0"
_SEMVER_RE: Final[re.Pattern[str]] = re.compile(r"(\d+)\.(\d+)(?:\.(\d+))?")
_LOCAL_HOSTS: Final[frozenset[str]] = frozenset({"localhost", "127.0.0.1", "::1"})


class DesktopAppInfo(TypedDict):
    installed: bool
    path: str
    version: str
    versionKnown: bool
    sidebarSupported: bool
    sidebarStatus: str
    minSidebarVersion: str
    updateHint: str


class HandoffResult(TypedDict):
    ok: bool
    url: str
    prompt: str
    conversationId: str
    title: str
    cwd: str
    opened: bool
    openMessage: str


def parse_semver(raw: str) -> Optional[Tuple[int, int, int]]:
    """Parse a major.minor[.patch] version tuple from `raw`, or return `None`."""
    m = _SEMVER_RE.search(str(raw or ""))
    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)) if m else None


def _read_electron_pkg_version(app_exe: str) -> str:
    base = os.path.dirname(os.path.realpath(app_exe))
    for cand in (
        os.path.join(base, "resources", "app", "package.json"),
        os.path.join(os.path.dirname(base), "resources", "app", "package.json"),
    ):
        if os.path.isfile(cand):
            try:
                doc = json.load(open(cand, "r", encoding="utf-8-sig"))
                ver = str(doc.get("version") or "").strip() if isinstance(doc, dict) else ""
                if ver:
                    return ver
            except (OSError, ValueError):
                continue
    return ""


def _detect_macos_app(env_app: str) -> Tuple[str, str]:
    cands = [os.path.expanduser(env_app)] if env_app else ["/Applications/Antigravity.app", os.path.expanduser("~/Applications/Antigravity.app")]
    for cand in cands:
        if not (cand and os.path.isdir(cand)):
            continue
        version = ""
        plist_p = os.path.join(cand, "Contents", "Info.plist")
        if os.path.isfile(plist_p):
            try:
                with open(plist_p, "rb") as f:
                    info = plistlib.load(f)
                if isinstance(info, dict):
                    version = str(info.get("CFBundleShortVersionString") or info.get("CFBundleVersion") or "").strip()
            except (OSError, ValueError, plistlib.InvalidFileException):
                version = ""
        return cand, version
    return "", ""


def _detect_non_macos_app(env_app: str) -> Tuple[str, str]:
    if os.name == "nt":
        localapp = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        cands = [os.path.expanduser(env_app)] if env_app else [os.path.join(localapp, "Programs", "Antigravity", "Antigravity.exe"), r"C:\Program Files\Antigravity\Antigravity.exe"]
    else:
        cands = [os.path.expanduser(env_app)] if env_app else [shutil.which("antigravity") or "", "/opt/Antigravity/antigravity", "/usr/bin/antigravity"]
    hit = next((c for c in cands if c and os.path.isfile(c)), "")
    return (hit, _read_electron_pkg_version(hit)) if hit else ("", "")


def detect_desktop_app() -> DesktopAppInfo:
    """Detect installed Antigravity Desktop App path, version, and v2.43+ sidebar support."""
    env_app = os.environ.get("OMO_ANTIGRAVITY_APP_PATH", "").strip()
    app_path, version = _detect_macos_app(env_app) if sys.platform == "darwin" else _detect_non_macos_app(env_app)
    parsed = parse_semver(version)
    version_known = parsed is not None
    supported = bool(parsed and parsed >= MIN_SIDEBAR_APP_VERSION)
    if not app_path:
        status = "not_installed"
        hint = "Antigravity Desktop App not found on this host; use `agy-omo gui hub` (local Web GUI) or Remote Control via antigravity.google.com."
    elif not version_known:
        status = "unknown"
        hint = f"Antigravity Desktop App found at `{app_path}` (version unknown); verify v{MIN_SIDEBAR_APP_STR}+ for Remote Control sidebar sync or use `agy-omo gui hub`."
    elif supported:
        status = "supported"
        hint = ""
    else:
        status = "unsupported"
        hint = f"Installed Antigravity App is v{version}; update to v{MIN_SIDEBAR_APP_STR}+ for paired CLI Remote Control sidebar sync, or use `agy-omo gui hub` right now."
    return {
        "installed": bool(app_path), "path": app_path, "version": version, "versionKnown": version_known,
        "sidebarSupported": supported, "sidebarStatus": status, "minSidebarVersion": MIN_SIDEBAR_APP_STR, "updateHint": hint,
    }


def fetch_current_conversation_meta() -> Dict[str, str]:
    """Query first-party local `ConversationService/GetConversation` (per builtin `conversations` skill)."""
    addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    token = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    if not (addr and token and cid):
        return {}
    host = addr.rsplit(":", 1)[0].strip("[]").lower() if ":" in addr else addr.lower()
    if host not in _LOCAL_HOSTS:
        return {}
    req = urllib.request.Request(
        f"http://{addr}/product.v1.ConversationService/GetConversation",
        data=json.dumps({"conversationId": cid}).encode("utf-8"),
        headers={"Content-Type": "application/json", "Connect-Protocol-Version": "1", "x-antigravity-csrf-token": token},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            doc = json.loads(resp.read().decode("utf-8", errors="replace"))
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    ann = doc.get("annotations") if isinstance(doc.get("annotations"), dict) else {}
    st = doc.get("state") if isinstance(doc.get("state"), dict) else {}
    return {"title": str(ann.get("title") or "").strip(), "summary": str(st.get("summary") or "").strip(), "runState": str(st.get("runState") or "").strip()}


def open_target(target: str = "", app_only: bool = False) -> Tuple[bool, str]:
    """Open a URL/deep-link or launch/focus Antigravity Desktop App cross-platform."""
    try:
        if sys.platform == "darwin":
            cmd = ["open", "-a", "Antigravity"] if app_only else ["open", target]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
            return res.returncode == 0, (res.stderr or res.stdout).strip() or "opened"
        if os.name == "nt":
            if app_only:
                app = detect_desktop_app()
                if not app["installed"]:
                    return False, "Antigravity Desktop App not found"
                subprocess.Popen([app["path"]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
                return True, "launched"
            getattr(os, "startfile")(target)
            return True, "opened"
        exe = detect_desktop_app()["path"] if app_only else (shutil.which("xdg-open") or "")
        if not exe:
            return False, "opener not found"
        subprocess.Popen([exe] if app_only else [exe, target], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        return True, "opened"
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def build_handoff_payload(custom_prompt: str = "", cwd: Optional[str] = None, open_app: bool = False) -> HandoffResult:
    """Build official `antigravity://open?prompt=...` deep link with active CLI context."""
    work_dir = os.path.abspath(cwd or os.getcwd())
    cid = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    meta = fetch_current_conversation_meta()
    title = meta.get("title") or ""
    lines = [f"Continue Antigravity CLI session in `{work_dir}`."]
    if cid:
        lines.append(f"- CLI conversation: `{cid}`" + (f" ({title})" if title else ""))
    if meta.get("summary") and not custom_prompt.strip():
        lines.append(f"- Context: {meta['summary'][:320]}")
    if custom_prompt.strip():
        lines.append(f"- Next task: {custom_prompt.strip()[:600]}")
    else:
        lines.append("- Inspect workspace state, git status, and `.omo/` plans/goals if present, then continue.")
    prompt_text = "\n".join(lines)[:1400]
    url = "antigravity://open?prompt=" + urllib.parse.quote(prompt_text, safe="")
    opened, msg = open_target(url, app_only=False) if open_app else (False, "not opened (--no-open)")
    return {"ok": True, "url": url, "prompt": prompt_text, "conversationId": cid, "title": title, "cwd": work_dir, "opened": opened, "openMessage": msg}
