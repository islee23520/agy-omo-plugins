#!/usr/bin/env python3
"""Pure-stdlib stdio MCP server replacing OmO's `visualize` (`show_html_page` / `desktop_html_preview`)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
from harness_probe import HOME, IS_WIN, _extended_env, find_binary  # noqa: E402
from visualize_lint import lint_html  # noqa: E402, F401
from visualize_lint import run_draft_guard as _run_draft_guard  # noqa: E402, F401

JsonVal = Union[str, bool, int, List[str], Dict[str, str], Dict[str, object]]  # noqa: OBJECT_OK


class UnknownToolError(Exception):
    """Raised when an MCP client calls an unknown tool name."""


TOOLS: Final[List[Dict[str, object]]] = [  # noqa: OBJECT_OK
    {
        "name": "visualize_lint",
        "description": "Validate a self-contained HTML page using OmO's `check-draft-guard.ts`, external-network blocking, and theme checks.",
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


def _attempt_screenshots(html_path: str) -> Dict[str, Union[bool, str, List[str]]]:
    omowright = os.path.join(HOME, ".gemini", "config", "plugins", "omo-bundle", "scripts", "omowright_run.mjs")
    bun_bin = find_binary("bun")
    if not (bun_bin and os.path.isfile(omowright)):
        return {"captured": False, "reason": "omowright_run.mjs or bun unavailable"}
    out_dir = os.path.dirname(html_path)
    stem = os.path.splitext(os.path.basename(html_path))[0]
    js = (
        f"const target = {json.dumps('file://' + html_path)};"
        f"const outBase = {json.dumps(os.path.join(out_dir, stem))};"
        "const s = await omowright.connectPipe({ headless: true });"
        "const files = [];"
        "try {"
        "  for (const [tag, scheme, w, h] of [['desktop-light','light',1280,800],['desktop-dark','dark',1280,800],['mobile-light','light',390,844],['mobile-dark','dark',390,844]]) {"
        "    await s.page.setViewportSize({ width: w, height: h });"
        "    await s.page.emulateMedia({ colorScheme: scheme });"
        "    await s.navigate(target, { waitUntil: 'load' });"
        "    const shot = `${outBase}-${tag}.png`;"
        "    await s.page.screenshot({ path: shot, fullPage: true });"
        "    files.push(shot);"
        "  }"
        "  console.log(JSON.stringify({ captured: true, files }));"
        "} finally { await s.stop(); }"
    )
    try:
        proc = subprocess.run(
            [bun_bin, omowright, "eval", js],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
            env=_extended_env(),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            parsed = json.loads(proc.stdout.strip().splitlines()[-1])
            if isinstance(parsed, dict) and parsed.get("captured"):
                return parsed
        return {"captured": False, "reason": (proc.stderr or proc.stdout or "capture failed")[:240]}
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as exc:
        return {"captured": False, "reason": str(exc)[:240]}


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
    out: Dict[str, object] = {"ok": bool(lint.get("ok")), "path": dest, "fileUrl": lint.get("fileUrl"), "lint": lint}  # noqa: OBJECT_OK
    if capture_screenshots and lint.get("ok"):
        out["screenshots"] = _attempt_screenshots(dest)
    return out


def open_html(path: str, open_browser: bool = False) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Validate an HTML artifact and optionally open it in the default OS browser."""
    lint = lint_html(path)
    if not lint.get("ok"):
        return {"ok": False, "opened": False, "lint": lint}
    target = str(lint["path"])
    opened = False
    if open_browser:
        if IS_WIN and hasattr(os, "startfile"):
            os.startfile(target)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.Popen(["xdg-open", target], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        opened = True
    return {"ok": True, "path": target, "fileUrl": lint["fileUrl"], "opened": opened, "lint": lint}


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
    hook_state.configure_stdio()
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
        method, params = msg.get("method"), msg.get("params") or {}
        if method == "initialize":
            res: Dict[str, object] = {"protocolVersion": params.get("protocolVersion", "2025-06-18"), "capabilities": {"tools": {"listChanged": False}}, "serverInfo": {"name": "omo-native-visualize", "version": "1.0.0"}}  # noqa: OBJECT_OK
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            try:
                is_err, payload = _handle_call(str(params.get("name") or ""), params.get("arguments") or {})
                res = {"isError": is_err, "content": [{"type": "text", "text": json.dumps(payload, indent=2, ensure_ascii=False)}]}
            except (UnknownToolError, ValueError, TypeError, OSError, subprocess.SubprocessError) as exc:
                res = {"isError": True, "content": [{"type": "text", "text": json.dumps({"ok": False, "error": str(exc)})}]}
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\n")
            sys.stdout.flush()
            continue
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
