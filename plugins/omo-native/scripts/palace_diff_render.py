#!/usr/bin/env python3
"""Self-contained HTML generator and CLI for `/palace` (memfs) and `/side-panel-diff`."""
from __future__ import annotations

import argparse
import html
import os
import re
import subprocess
import sys
from typing import Final, List, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_paths  # noqa: E402
import visualize_mcp  # noqa: E402

HOME: str = os.path.expanduser("~")
MAX_DIFF_BYTES: Final[int] = 204800
EMOJI_RE: Final[re.Pattern[str]] = re.compile(r"[\U0001F300-\U0001FAFF]")
SLOP_WORDS_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(delve|seamless(?:ly)?|cutting-edge|game-?changer|next-?gen(?:eration)?|revolutionize)\b",
    re.IGNORECASE,
)

BASE_CSS: Final[str] = (
    ":root{color-scheme:light dark;--bg:#ffffff;--fg:#111827;--muted:#6b7280;--card:#f8fafc;--border:#d1d5db;"
    "--add-bg:#dcfce7;--add-fg:#14532d;--del-bg:#fee2e2;--del-fg:#7f1d1d;--hunk:#2563eb;}"
    "@media(prefers-color-scheme:dark){:root{--bg:#0f172a;--fg:#f1f5f9;--muted:#94a3b8;--card:#1e293b;"
    "--border:#334155;--add-bg:#052e16;--add-fg:#86efac;--del-bg:#450a0a;--del-fg:#fca5a5;--hunk:#60a5fa;}}"
    "body{margin:0;padding:24px;font-family:ui-sans-serif,system-ui,sans-serif;background:var(--bg);color:var(--fg);line-height:1.5;}"
    "main{max-width:1120px;margin:0 auto;}h1{font-size:1.35rem;margin:0 0 8px;}h2{font-size:1rem;margin:18px 0 8px;}"
    ".meta{color:var(--muted);font-size:0.875rem;margin-bottom:16px;}"
    ".card{background:var(--card);border:1px solid var(--border);border-radius:8px;padding:12px 14px;margin-bottom:12px;}"
    "pre{margin:0;white-space:pre-wrap;word-break:break-word;font-family:ui-monospace,monospace;font-size:0.82rem;}"
    ".add{background:var(--add-bg);color:var(--add-fg);display:block;}.del{background:var(--del-bg);color:var(--del-fg);display:block;}"
    ".hunk{color:var(--hunk);font-weight:600;display:block;}"
)


class RenderReport(TypedDict, total=False):
    ok: bool
    mode: str
    path: str
    fileUrl: str
    opened: bool
    error: str


def _safe_text(text: str) -> str:
    cleaned = EMOJI_RE.sub("", text)
    cleaned = SLOP_WORDS_RE.sub("[filtered]", cleaned)
    return html.escape(cleaned, quote=True)


def _wrap_html(title: str, subtitle: str, sections_html: str) -> str:
    return (
        "<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">\n"
        f"<title>{_safe_text(title)}</title>\n<style>{BASE_CSS}</style>\n</head>\n"
        f"<body><main><h1>{_safe_text(title)}</h1>"
        f"<p class=\"meta\">{_safe_text(subtitle)}</p>{sections_html}</main></body>\n</html>\n"
    )


def _discover_memfs_repos() -> List[Tuple[str, str]]:
    mem_home = os.environ.get("OMO_MEMORY_HOME", "").strip()
    if mem_home:
        base = os.path.abspath(os.path.expanduser(mem_home))
    elif os.environ.get("OMO_HOME", "").strip():
        base = os.path.join(omo_paths.omo_home(), "memory")
    else:
        base = os.path.join(HOME, ".omo", "memory")
    agents_dir = os.path.join(base, "agents")
    if not os.path.isdir(agents_dir):
        return []
    repos: List[Tuple[str, str]] = []
    for entry in sorted(os.listdir(agents_dir)):
        repo = os.path.join(agents_dir, entry, "repo")
        if os.path.isdir(repo):
            repos.append((entry, repo))
    return repos


def build_palace_html(agent_filter: Optional[str] = None) -> str:
    """Build self-contained HTML Memory Palace from local `~/.omo/memory/agents/*/repo`."""
    repos = _discover_memfs_repos()
    if agent_filter:
        repos = [pair for pair in repos if pair[0] == agent_filter]
    if not repos:
        empty = "<div class=\"card\"><p>No local OmO memfs repository found under ~/.omo/memory/agents/.</p></div>"
        return _wrap_html("OmO Memory Palace", "Local git-backed memory blocks", empty)

    cards: List[str] = []
    for agent_id, repo in repos:
        for block in ("system", "notes", "reference", "people", "skills"):
            bdir = os.path.join(repo, block)
            if not os.path.isdir(bdir):
                continue
            for root_dir, _, files in sorted(os.walk(bdir)):
                for fname in sorted(files):
                    if not fname.endswith(".md"):
                        continue
                    fpath = os.path.join(root_dir, fname)
                    rel = os.path.relpath(fpath, repo)
                    try:
                        with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                            body = f.read()[:6000]
                    except OSError:
                        continue
                    cards.append(
                        f"<section class=\"card\"><h2>{_safe_text(agent_id)} / {_safe_text(rel)}</h2>"
                        f"<pre>{_safe_text(body)}</pre></section>"
                    )
    content = "".join(cards) or "<div class=\"card\"><p>Memory repository is empty.</p></div>"
    return _wrap_html("OmO Memory Palace", f"Agents indexed: {len(repos)}", content)


def _format_diff_lines(diff_text: str) -> str:
    raw_bytes = diff_text.encode("utf-8", errors="replace")
    truncated = len(raw_bytes) > MAX_DIFF_BYTES
    clipped = raw_bytes[:MAX_DIFF_BYTES].decode("utf-8", errors="ignore")
    lines_html: List[str] = []
    for line in clipped.splitlines():
        esc = _safe_text(line)
        if line.startswith("+") and not line.startswith("+++"):
            lines_html.append(f"<span class=\"add\">{esc}</span>")
        elif line.startswith("-") and not line.startswith("---"):
            lines_html.append(f"<span class=\"del\">{esc}</span>")
        elif line.startswith("@@") or line.startswith("diff --git"):
            lines_html.append(f"<span class=\"hunk\">{esc}</span>")
        else:
            lines_html.append(esc + "\n")
    banner = "<div class=\"card\"><strong>Notice:</strong> Diff truncated at 200 KB limit.</div>" if truncated else ""
    return f"{banner}<section class=\"card\"><pre>{''.join(lines_html)}</pre></section>"


def build_diff_html(cwd: str) -> str:
    """Build self-contained HTML side-panel diff view from `git status` and `git diff HEAD`."""
    status_proc = subprocess.run(["git", "-C", cwd, "status", "--short"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    diff_proc = subprocess.run(["git", "-C", cwd, "diff", "HEAD"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15)
    status_txt = (status_proc.stdout or "").strip() or "(working tree clean)"
    diff_txt = diff_proc.stdout or ""
    status_card = f"<section class=\"card\"><h2>Git Status</h2><pre>{_safe_text(status_txt)}</pre></section>"
    diff_card = (
        _format_diff_lines(diff_txt) if diff_txt.strip() else "<section class=\"card\"><p>No diff against HEAD.</p></section>"
    )
    return _wrap_html("OmO Side Panel Diff", f"Workspace: {cwd}", status_card + diff_card)


def render_view(mode: str, cwd: Optional[str] = None, output_path: Optional[str] = None) -> RenderReport:
    """Render and lint `palace` or `diff` HTML via `visualize_mcp`."""
    base_cwd = os.path.abspath(os.path.expanduser(cwd or os.getcwd()))
    if mode == "palace":
        page = build_palace_html()
        title = "memory-palace"
    elif mode == "diff":
        page = build_diff_html(base_cwd)
        title = "side-panel-diff"
    else:
        return {"ok": False, "mode": mode, "error": f"Unknown mode: {mode}"}
    res = visualize_mcp.render_html(html=page, output_path=output_path, title=title, cwd=base_cwd)
    return {
        "ok": bool(res.get("ok")),
        "mode": mode,
        "path": str(res.get("path") or ""),
        "fileUrl": str(res.get("fileUrl") or ""),
        "error": str(res.get("error") or ""),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Render local Memory Palace or Side-Panel Diff HTML.")
    parser.add_argument("--mode", choices=("palace", "diff"), required=True)
    parser.add_argument("--cwd", default=None)
    parser.add_argument("--output", default=None)
    parser.add_argument("--open", action="store_true")
    args = parser.parse_args()
    import json

    out = render_view(args.mode, cwd=args.cwd, output_path=args.output)
    if args.open and out.get("ok") and out.get("path"):
        opened = visualize_mcp.open_html(out["path"], open_browser=True)
        out["opened"] = bool(opened.get("opened"))
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
