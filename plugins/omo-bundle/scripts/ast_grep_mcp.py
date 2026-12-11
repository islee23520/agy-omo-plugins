#!/usr/bin/env python3
"""Cross-platform stdio MCP launcher for OmO's bundled ast-grep MCP server."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading

HOME = os.path.expanduser("~")
IS_WIN = os.name == "nt"
VALID_TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
SAFE_NOTIFICATIONS = frozenset({"notifications/initialized"})


def find_runtime():
    bun_names = ["bun.exe", "bun"] if IS_WIN else ["bun"]
    for name in bun_names:
        p = os.path.join(HOME, ".bun", "bin", name)
        if os.path.isfile(p) and (IS_WIN or os.access(p, os.X_OK)):
            return p
    for cmd in ("bun", "node"):
        found = shutil.which(cmd)
        if found:
            return found
    if not IS_WIN:
        for p in ("/opt/homebrew/bin/bun", "/opt/homebrew/bin/node", "/usr/local/bin/node"):
            if os.path.isfile(p) and os.access(p, os.X_OK):
                return p
    return None


def find_cli():
    override = os.environ.get("OMO_AI_ROOT", "").strip()
    roots = [override] if override else []
    roots.append(os.path.join(HOME, ".bun", "install", "global", "node_modules", "omo-ai"))
    for root in roots:
        cli = os.path.join(root, "plugin", "runtime", "ast-grep-mcp", "cli.js")
        if os.path.isfile(cli):
            return cli
    return None


def _configure_stdio():
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, AttributeError) as exc:
                sys.stderr.write(f"ast-grep stdio reconfigure skipped ({stream_name}): {exc}\n")


def serve_fallback(reason):
    _configure_stdio()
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
        if method == "initialize":
            res = {
                "protocolVersion": (msg.get("params") or {}).get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "omo-bundle-ast-grep-fallback", "version": "1.0.0"},
            }
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {
                "tools": [
                    {
                        "name": "ast_grep_status",
                        "description": "Reports why OmO's bundled ast-grep MCP is unavailable on this machine.",
                        "inputSchema": {"type": "object", "properties": {}},
                    }
                ]
            }
        elif method == "tools/call":
            res = {"isError": True, "content": [{"type": "text", "text": reason}]}
        else:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}) + "\n")
            sys.stdout.flush()
            continue
        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}) + "\n")
        sys.stdout.flush()


def _should_forward_client(raw_line):
    stripped = raw_line.strip()
    if not stripped:
        return False
    try:
        obj = json.loads(stripped.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        return True
    if isinstance(obj, dict) and "id" not in obj and isinstance(obj.get("method"), str):
        return obj["method"] in SAFE_NOTIFICATIONS
    return True


def _filter_server(raw_line):
    stripped = raw_line.strip()
    if not stripped or not stripped.startswith(b"{"):
        return raw_line
    try:
        obj = json.loads(stripped.decode("utf-8", errors="replace"))
    except (ValueError, UnicodeDecodeError):
        return raw_line
    if not isinstance(obj, dict):
        return raw_line
    if "id" in obj and obj.get("id") is None and "error" in obj:
        return None
    res = obj.get("result")
    if isinstance(res, dict) and isinstance(res.get("tools"), list):
        tools = res["tools"]
        filtered = [
            t
            for t in tools
            if isinstance(t, dict)
            and isinstance(t.get("name"), str)
            and VALID_TOOL_NAME_RE.match(t["name"])
            and VALID_TOOL_NAME_RE.match(f"mcp_omo-bundle_ast-grep_{t['name']}")
        ]
        if len(filtered) != len(tools):
            new_res = dict(res)
            new_res["tools"] = filtered
            new_obj = dict(obj)
            new_obj["result"] = new_res
            return (json.dumps(new_obj, ensure_ascii=False) + "\n").encode("utf-8")
    return raw_line


def _run_proxy(cmd, env):
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None, env=env)
    assert proc.stdin is not None and proc.stdout is not None
    child_in, child_out = proc.stdin, proc.stdout
    in_fd, out_buf = sys.stdin.fileno(), sys.stdout.buffer

    done = threading.Event()
    stdin_eof = threading.Event()

    def pump_in():
        buf = b""
        try:
            while True:
                chunk = os.read(in_fd, 65536)
                if not chunk:
                    if buf and _should_forward_client(buf):
                        child_in.write(buf)
                        child_in.flush()
                    break
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    line += b"\n"
                    if _should_forward_client(line):
                        child_in.write(line)
                        child_in.flush()
        except (BrokenPipeError, OSError):
            sys.stderr.flush()
        finally:
            try:
                child_in.close()
            except OSError:
                sys.stderr.flush()
            stdin_eof.set()
            done.set()

    def pump_out():
        try:
            while True:
                line = child_out.readline()
                if not line:
                    break
                out_line = _filter_server(line)
                if out_line is not None:
                    out_buf.write(out_line)
                    out_buf.flush()
        except (BrokenPipeError, OSError):
            sys.stderr.flush()
        finally:
            done.set()

    t_in = threading.Thread(target=pump_in, daemon=True)
    t_out = threading.Thread(target=pump_out, daemon=True)
    t_in.start()
    t_out.start()
    done.wait()
    if stdin_eof.is_set():
        t_out.join(timeout=3.0)
    else:
        try:
            child_in.close()
        except OSError:
            sys.stderr.flush()
    try:
        return proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        proc.terminate()
        try:
            return proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            return proc.wait()


def main():
    runtime = find_runtime()
    cli = find_cli()
    if not runtime or not cli:
        serve_fallback("OmO bundled ast-grep-mcp not available (missing bun/node or ~/.bun/install/global/node_modules/omo-ai).")
        return
    extra_dirs = [os.path.join(HOME, ".local", "bin"), os.path.join(HOME, ".bun", "bin")]
    if not IS_WIN:
        extra_dirs.extend(["/opt/homebrew/bin", "/usr/local/bin"])
    path_parts = [d for d in extra_dirs if os.path.isdir(d)] + [os.environ.get("PATH", "")]
    env = dict(os.environ, PATH=os.pathsep.join(p for p in path_parts if p))
    env.setdefault("OMO_AST_GREP_IDLE_TIMEOUT_MS", "0")
    sys.exit(_run_proxy([runtime, cli, "mcp"], env))


if __name__ == "__main__":
    main()
