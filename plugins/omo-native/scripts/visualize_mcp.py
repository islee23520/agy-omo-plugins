#!/usr/bin/env python3
"""Pure-stdlib stdio MCP server for local self-contained HTML visualization & linting."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import webbrowser
from typing import Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import mcp_jsonrpc_server as rpc  # noqa: E402
from harness_probe import IS_WIN  # noqa: E402
from visualize_lint import lint_html  # noqa: E402, F401
from visualize_lint import run_draft_guard as _run_draft_guard  # noqa: E402, F401

JsonVal = Union[str, bool, int, List[str], Dict[str, str], Dict[str, object]]  # noqa: OBJECT_OK


class UnknownToolError(Exception):
    """Raised when an MCP client calls an unknown tool name."""


TOOLS: Final[List[Dict[str, object]]] = [  # noqa: OBJECT_OK
    {
        "name": "visualize_lint",
        "description": "Validate a self-contained HTML page using draft-guard, external-network blocking, and theme checks.",
        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    },
    {
        "name": "visualize_render",
        "description": "Write and validate a self-contained HTML visualization page (`<cwd>/.omo/visualize/<slug>.html`), failing if draft-guard or external-network checks fail.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "html": {"type": "string"},
                "sourcePath": {"type": "string"},
                "outputPath": {"type": "string"},
                "title": {"type": "string"},
                "cwd": {"type": "string"},
                "captureScreenshots": {"type": "boolean"},
            },
        },
    },
    {
        "name": "visualize_open",
        "description": "Validate an HTML visualization page and return its `file://` URI (optionally opening in OS browser).",
        "inputSchema": {"type": "object", "properties": {"path": {"type": "string"}, "openBrowser": {"type": "boolean"}}, "required": ["path"]},
    },
]


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", str(value or "visual").strip()).strip(".-").lower()
    return slug[:64] or "visual"


def _is_headless_linux() -> bool:
    return sys.platform.startswith("linux") and not (
        os.environ.get("DISPLAY", "").strip() or os.environ.get("WAYLAND_DISPLAY", "").strip()
    )


def _open_in_os_browser(target: str, file_url: str) -> bool:
    """Open a local HTML artifact in the OS default browser; dry-run False on headless Linux."""
    if _is_headless_linux():
        return False
    try:
        if IS_WIN and hasattr(os, "startfile"):
            os.startfile(target)
            return True
        if sys.platform == "darwin" and shutil.which("open"):
            subprocess.Popen(["open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        if sys.platform.startswith("linux") and shutil.which("xdg-open"):
            subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True
        return bool(webbrowser.open(file_url))
    except OSError:
        return bool(webbrowser.open(file_url))


def _attempt_screenshots(html_path: str, file_url: str) -> Dict[str, Union[bool, str, List[str]]]:
    """Report clean screenshot guidance without requiring Bun or external browser wrappers."""
    return {
        "captured": False,
        "reason": "Automated capture delegated to native `/browser` or MIT `omo-bundle_bsk` (`bsk_inspect` screenshot).",
        "path": html_path,
        "fileUrl": file_url,
    }


def render_html(
    html: Optional[str] = None,
    source_path: Optional[str] = None,
    output_path: Optional[str] = None,
    title: Optional[str] = None,
    cwd: Optional[str] = None,
    capture_screenshots: bool = False,
) -> Dict[str, object]:  # noqa: OBJECT_OK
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

    dest = os.path.abspath(os.path.expanduser(output_path)) if output_path else os.path.join(os.path.abspath(os.path.expanduser(cwd or os.getcwd())), ".omo", "visualize", f"{_slugify(title or 'chart')}.html")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "w", encoding="utf-8") as f:
        f.write(content)
    lint = lint_html(dest)
    file_url = str(lint.get("fileUrl") or "")
    out: Dict[str, object] = {"ok": bool(lint.get("ok")), "path": dest, "fileUrl": file_url, "lint": lint}  # noqa: OBJECT_OK
    if capture_screenshots and lint.get("ok"):
        out["screenshots"] = _attempt_screenshots(dest, file_url)
    return out


def open_html(path: str, open_browser: bool = False) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Validate an HTML artifact and optionally open it in the default OS browser."""
    lint = lint_html(path)
    if not lint.get("ok"):
        return {"ok": False, "opened": False, "lint": lint}
    target = str(lint["path"])
    file_url = str(lint["fileUrl"])
    opened = _open_in_os_browser(target, file_url) if open_browser else False
    return {"ok": True, "path": target, "fileUrl": file_url, "opened": opened, "lint": lint}


def _handle_call(name: str, args: Dict[str, object]) -> Tuple[bool, Dict[str, object]]:  # noqa: OBJECT_OK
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
    rpc.serve_stdio("omo-native-visualize", "1.1.0", TOOLS, lambda n, a, _c="": _handle_call(n, a))


if __name__ == "__main__":
    main()
