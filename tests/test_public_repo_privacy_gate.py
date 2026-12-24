from __future__ import annotations

import json
import os
import platform
import re
import shutil
import socket
import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", re.IGNORECASE)
GENERIC_OS_WORDS = frozenset({"local", "localhost", "windows", "darwin", "linux", "macos", "unix", "posix", "home"})
PUBLIC_LINE_ALLOW_RE = re.compile(r"storage\.googleapis\.com/claude-code-dist-|agent-accounts[\"'],\s*[\"']bin|agent-accounts/bin|test_find_bin_and_extra_bin_dirs_include_")


def _collect_forbidden_tokens() -> list[tuple[str, str]]:
    tokens: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(kind: str, val: str) -> None:
        clean = val.strip()
        low = clean.lower()
        if not clean or len(clean) < 4 or low in GENERIC_OS_WORDS or low in seen:
            return
        seen.add(low)
        tokens.append((kind, clean))

    for raw_host in (platform.node(), socket.gethostname()):
        add("hostname", raw_host)
        if "." in raw_host:
            add("hostname_short", raw_host.split(".", 1)[0])

    user = (os.environ.get("USER") or os.environ.get("USERNAME") or "").strip()
    if user and len(user) >= 4 and user.lower() not in GENERIC_OS_WORDS:
        for prefix in (f"/Users/{user}", f"/home/{user}", f"C:\\Users\\{user}", f"C:/Users/{user}"):
            add("home_path", prefix)

    hc_bin = shutil.which("hc")
    if hc_bin:
        try:
            proc = subprocess.run([hc_bin, "machine", "ls", "--json"], capture_output=True, text=True, timeout=5)
            if proc.returncode == 0 and proc.stdout.strip():
                for m in (json.loads(proc.stdout) or {}).get("machines") or []:
                    if isinstance(m, dict) and m.get("name"):
                        add("hc_machine", str(m["name"]))
            ls_proc = subprocess.run([hc_bin, "ls", "--all", "--json"], capture_output=True, text=True, timeout=5)
            if ls_proc.returncode == 0 and ls_proc.stdout.strip():
                for t in (json.loads(ls_proc.stdout) or {}).get("terminals") or []:
                    if isinstance(t, dict) and t.get("address"):
                        addr = str(t["address"]).strip()
                        add("hc_terminal", addr)
                        if "/" in addr:
                            add("hc_terminal", addr.split("/", 1)[1])
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    return tokens


ABS_HOME_PATH_RE = re.compile(
    r"(?:/Users/|/home/|[A-Za-z]:\\Users\\|[A-Za-z]:/Users/)(?!(?:tester|user|example|runner|ubuntu|admin|you|alice|bob|dev|me|foo|bar|ci)(?:[/\\\"\'\s,)}\]]|$)|[<${])([A-Za-z0-9._-]{2,})",
    re.IGNORECASE,
)
_HC_TID = r"t(?=[0-9a-z]{3,4}\b)(?=[0-9a-z]*[0-9])[0-9a-z]{3,4}"
_HC_OPT = r"(?:--?(?:if|lines|timeout|on|name|cwd|label|format|since|limit)\s+[^\s]+|--?[a-z0-9_-]+(?:=[^\s]+)?)"
HC_LIVE_CMD_RE = re.compile(
    rf"(?:\bhc\s+(?:send|kill|rm|get|read|wait|status|focus|attach|rename|logs|stop|close)\b(?:\s+{_HC_OPT})*\s+(?:[a-z0-9_-]+/)?({_HC_TID})\b|"
    rf"\b[a-z][a-z0-9_-]{{1,24}}/({_HC_TID})\b|"
    rf'"address"\s*:\s*"(?:[a-z0-9_-]+/)?({_HC_TID})")',
    re.IGNORECASE,
)
_XDG_DISTRO = "oma" + "rchy"
TOKEN_EXEMPT_PATTERNS = (
    re.compile(r"https://storage\.googleapis\.com/claude-code-dist-[0-9a-f-]+/", re.IGNORECASE),
    re.compile(rf'"{_XDG_DISTRO}",\s*"agent-accounts",\s*"bin"|{_XDG_DISTRO}/agent-accounts/bin', re.IGNORECASE),
)


def _strip_allowed_tokens(line: str) -> str:
    cleaned = line
    for pat in TOKEN_EXEMPT_PATTERNS:
        cleaned = pat.sub("", cleaned)
    return cleaned


def test_tracked_files_contain_no_personal_infra_tokens_or_uuids() -> None:
    proc = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        capture_output=True, text=True, check=True,
    )
    tracked = sorted({item for item in proc.stdout.split("\0") if item.strip()})
    tokens = _collect_forbidden_tokens()
    tok_patterns = [
        (kind, re.compile(rf"\b{re.escape(tok)}\b", re.IGNORECASE) if kind == "hc_terminal" else None, tok.lower())
        for kind, tok in tokens
    ]
    leaks: list[str] = []

    for rel in tracked:
        path = REPO_ROOT / rel
        if not path.is_file() or path.suffix.lower() in {".png", ".jpg", ".jpeg", ".gif", ".ico", ".woff2", ".pdf"}:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for idx, line in enumerate(text.splitlines(), 1):
            scrubbed = _strip_allowed_tokens(line)
            norm_path_line = scrubbed.replace("\\\\", "\\")
            low = scrubbed.lower()
            for kind, pat, tok_low in tok_patterns:
                if (pat.search(scrubbed) if pat is not None else (tok_low in low)):
                    leaks.append(f"{rel}:{idx}: leaked {kind} token")
            for m in ABS_HOME_PATH_RE.finditer(norm_path_line):
                leaks.append(f"{rel}:{idx}: literal personal home path {m.group(0)}")
            for m in HC_LIVE_CMD_RE.finditer(scrubbed):
                tid = next((g for g in m.groups() if g), m.group(0))
                leaks.append(f"{rel}:{idx}: literal hc terminal id {tid}")
            for m in UUID_RE.finditer(scrubbed):
                leaks.append(f"{rel}:{idx}: literal UUIDv4 {m.group(0)}")
    assert leaks == [], "Public repo privacy violations:\n" + "\n".join(leaks)
