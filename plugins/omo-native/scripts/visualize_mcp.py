#!/usr/bin/env python3
"""Pure-stdlib stdio MCP server replacing OmO's `visualize` (`show_html_page` / `desktop_html_preview`)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.parse
from typing import Final

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from harness_probe import HOME, IS_WIN, _extended_env, find_binary  # noqa: E402
from omo_harness_catalog import omo_ai_root  # noqa: E402

EXTERNAL_RESOURCE_RE: Final[re.Pattern[str]] = re.compile(
    r"""(?:<(?:script|link|img|iframe|source)\b[^>]*\b(?:src|href)\s*=\s*["']https?://|@import\s+(?:url\()?["']?https?://|url\(\s*["']?https?://)""",
    re.IGNORECASE,
)
EMOJI_ICON_RE: Final[re.Pattern[str]] = re.compile(r"[\U0001F300-\U0001FAFF]")
PROMO_SLOP_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:delve|seamless(?:ly)?|cutting-edge|game-?changer|next-?gen(?:eration)?|revolutionize)\b",
    re.IGNORECASE,
)


class UnknownToolError(Exception):
    """Raised when an MCP client calls an unknown tool name."""


TOOLS = [
    {
        "name": "visualize_lint",
        "description": "Validate a self-contained HTML visualization page using OmO's `check-draft-guard.ts`, external-network blocking, and theme checks.",
        "inputSchema": {
            "type": "object",
            "properties": {"path": {"type": "string", "description": "Path to the HTML file to lint."}},
            "required": ["path"],
        },
    },
    {
        "name": "visualize_render",
        "description": "Write and validate a self-contained HTML visualization page (`<cwd>/.omo/visualize/<slug>.html`), failing if draft-guard or external-network checks fail.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "html": {"type": "string", "description": "Full self-contained HTML document string."},
                "sourcePath": {"type": "string", "description": "Existing HTML file path to copy/validate instead of inline html."},
                "outputPath": {"type": "string", "description": "Optional explicit destination file path."},
                "title": {"type": "string", "description": "Page slug/title used for default output filename."},
                "cwd": {"type": "string", "description": "Workspace root for `.omo/visualize/` output."},
                "captureScreenshots": {"type": "boolean", "description": "When true, attempt light/dark desktop & 390px screenshots via omowright."},
            },
        },
    },
    {
        "name": "visualize_open",
        "description": "Validate an HTML visualization page and return its `file://` URI (optionally opening in the OS browser when `openBrowser=true`).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "openBrowser": {"type": "boolean", "description": "Default false; set true to open in the local browser."},
            },
            "required": ["path"],
        },
    },
]


def _draft_guard_script() -> str | None:
    cand = os.path.join(omo_ai_root(), "plugin", "skills", "frontend", "scripts", "perfection", "check-draft-guard.ts")
    return cand if os.path.isfile(cand) else None


def _run_draft_guard(html_path: str, text: str) -> tuple[bool, list[dict[str, object]], str]:  # noqa: OBJECT_OK
    bun_bin = find_binary("bun")
    dg_script = _draft_guard_script()
    if bun_bin and dg_script:
        try:
            proc = subprocess.run(
                [bun_bin, dg_script, "--json", html_path],
                capture_output=True,
                text=True,
                timeout=20,
                env=_extended_env(),
            )
            raw = (proc.stdout or "").strip()
            findings = json.loads(raw) if raw.startswith("[") else []
            if not isinstance(findings, list):
                findings = []
            return proc.returncode == 0, findings, "bun:check-draft-guard.ts"
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
            pass

    fallback_findings: list[dict[str, object]] = []  # noqa: OBJECT_OK
    for idx, line in enumerate(text.splitlines(), 1):
        if EMOJI_ICON_RE.search(line):
            fallback_findings.append({"file": html_path, "line": idx, "rule": "emoji-icon", "excerpt": line.strip()[:120]})
        if PROMO_SLOP_RE.search(line):
            fallback_findings.append({"file": html_path, "line": idx, "rule": "promo-copy", "excerpt": line.strip()[:120]})
    return len(fallback_findings) == 0, fallback_findings, "python-fallback"


def lint_html(path: str) -> dict[str, object]:  # noqa: OBJECT_OK
    """Run draft-guard, no-network, and theme checks against an HTML file."""
    target = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(target):
        return {"ok": False, "path": target, "errors": [{"code": "not_found", "message": f"File not found: {target}"}], "warnings": [], "draftGuard": []}

    with open(target, encoding="utf-8", errors="replace") as f:
        text = f.read()

    errors: list[dict[str, object]] = []  # noqa: OBJECT_OK
    warnings: list[str] = []

    if not text.strip():
        errors.append({"code": "empty_document", "message": "HTML file is empty."})

    for idx, line in enumerate(text.splitlines(), 1):
        if EXTERNAL_RESOURCE_RE.search(line):
            errors.append(
                {
                    "code": "external_network_resource",
                    "line": idx,
                    "message": "External http(s) script/link/img/@import resource found; inline all assets for offline visualization.",
                    "excerpt": line.strip()[:160],
                }
            )

    dg_ok, dg_findings, dg_engine = _run_draft_guard(target, text)
    if not dg_ok:
        errors.append(
            {
                "code": "draft_guard_failed",
                "message": f"Draft guard reported {len(dg_findings)} violation(s).",
                "findings": dg_findings,
            }
        )

    lower = text.lower()
    if "color-scheme" not in lower:
        warnings.append("Missing `:root { color-scheme: light dark; }` for dual-theme fallback.")
    if "<html" not in lower and "<svg" not in lower:
        warnings.append("Document lacks top-level <html> or <svg> root tag.")

    return {
        "ok": len(errors) == 0,
        "path": target,
        "fileUrl": "file://" + urllib.parse.quote(target),
        "engine": dg_engine,
        "errors": errors,
        "warnings": warnings,
        "draftGuard": dg_findings,
    }


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(value or "visual").strip()).strip(".-").lower()
    return slug[:64] or "visual"


def _attempt_screenshots(html_path: str) -> dict[str, object]:  # noqa: OBJECT_OK
    omowright = os.path.join(HOME, ".gemini", "config", "plugins", "omo-bundle", "scripts", "omowright_run.mjs")
    bun_bin = find_binary("bun")
    if not (bun_bin and os.path.isfile(omowright)):
        return {"captured": False, "reason": "omowright_run.mjs or bun unavailable"}
    return {"captured": False, "reason": f"Use `browser` skill with {omowright} on file://{html_path} for interactive 4-view capture."}


def render_html(
    html: str | None = None,
    source_path: str | None = None,
    output_path: str | None = None,
    title: str | None = None,
    cwd: str | None = None,
    capture_screenshots: bool = False,
) -> dict[str, object]:  # noqa: OBJECT_OK
    """Write self-contained HTML to disk, validate with `lint_html`, and return artifact metadata."""
    content = html
    if content is None and source_path:
        src = os.path.abspath(os.path.expanduser(source_path))
        if not os.path.isfile(src):
            return {"ok": False, "error": f"sourcePath not found: {src}"}
        with open(src, encoding="utf-8", errors="replace") as f:
            content = f.read()

    if not isinstance(content, str) or not content.strip():
        return {"ok": False, "error": "Provide non-empty `html` or readable `sourcePath`."}

    if output_path:
        dest = os.path.abspath(os.path.expanduser(output_path))
    else:
        base_cwd = os.path.abspath(os.path.expanduser(cwd or os.getcwd()))
        dest = os.path.join(base_cwd, ".omo", "visualize", f"{_slugify(title or 'chart')}.html")

    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        f.write(content)

    lint = lint_html(dest)
    out: dict[str, object] = {  # noqa: OBJECT_OK
        "ok": bool(lint.get("ok")),
        "path": dest,
        "fileUrl": lint.get("fileUrl"),
        "lint": lint,
    }
    if capture_screenshots and lint.get("ok"):
        out["screenshots"] = _attempt_screenshots(dest)
    return out


def open_html(path: str, open_browser: bool = False) -> dict[str, object]:  # noqa: OBJECT_OK
    """Validate an HTML artifact and optionally open it in the default OS browser."""
    lint = lint_html(path)
    if not lint.get("ok"):
        return {"ok": False, "opened": False, "lint": lint}

    target = str(lint["path"])
    opened = False
    if open_browser:
        if IS_WIN:
            os.startfile(target)  # type: ignore[attr-defined]
            opened = True
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            opened = True
        else:
            subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            opened = True
    return {"ok": True, "path": target, "fileUrl": lint["fileUrl"], "opened": opened, "lint": lint}


def _handle_call(name: str, args: dict[str, object]) -> tuple[bool, dict[str, object]]:  # noqa: OBJECT_OK
    if name == "visualize_lint":
        res = lint_html(str(args.get("path") or ""))
        return not bool(res.get("ok")), res
    if name == "visualize_render":
        res = render_html(
            html=args.get("html") if isinstance(args.get("html"), str) else None,
            source_path=args.get("sourcePath") if isinstance(args.get("sourcePath"), str) else None,
            output_path=args.get("outputPath") if isinstance(args.get("outputPath"), str) else None,
            title=args.get("title") if isinstance(args.get("title"), str) else None,
            cwd=args.get("cwd") if isinstance(args.get("cwd"), str) else None,
            capture_screenshots=bool(args.get("captureScreenshots", False)),
        )
        return not bool(res.get("ok")), res
    if name == "visualize_open":
        res = open_html(str(args.get("path") or ""), open_browser=bool(args.get("openBrowser", False)))
        return not bool(res.get("ok")), res
    raise UnknownToolError(f"Unknown tool: {name}")


def main() -> None:
    """Serve JSON-RPC 2.0 MCP requests over stdio."""
    for raw in sys.stdin:
        raw = raw.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except ValueError:
            continue
        mid = msg.get("id")
        if mid is None:
            continue
        method = msg.get("method")
        params = msg.get("params") or {}

        if method == "initialize":
            res: dict[str, object] = {  # noqa: OBJECT_OK
                "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "omo-native-visualize", "version": "1.0.0"},
            }
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") or {}
            try:
                is_err, payload = _handle_call(tname, targs)
                res = {"isError": is_err, "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}]}
            except (UnknownToolError, ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
                res = {"isError": True, "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}]}
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\n")
            sys.stdout.flush()
            continue

        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}, ensure_ascii=False) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
