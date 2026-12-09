#!/usr/bin/env python3
"""Bridge helper for `omo-memory` memfs projection and post-edit comment checks inside `omo-native`."""
from __future__ import annotations

import os
import re
import sys
import tempfile
from typing import Final, List, Optional

HOME: Final[str] = os.path.expanduser("~")
CODE_EXTS: Final[frozenset[str]] = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs",
    ".java", ".kt", ".swift", ".c", ".cpp", ".h", ".cs", ".rb", ".sh",
})
AI_SLOP_COMMENT: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?://|#)\s*(?:Step\s+\d+:|Initialize\s+\w+|Set\s+up\s+\w+|Return\s+the\s+result|Check\s+if\s+|Loop\s+through\s+|Define\s+(?:the|a)\s+|Import\s+(?:required|necessary)\s+|Helper\s+function\s+to\s+)",
    re.IGNORECASE,
)


def _bundle_scripts_dir() -> str:
    env_dir = os.environ.get("OMO_BUNDLE_SCRIPTS_DIR", "").strip()
    if env_dir and os.path.isdir(env_dir):
        return env_dir
    sibling = os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "omo-bundle", "scripts"))
    if os.path.isdir(sibling):
        return sibling
    return os.path.join(HOME, ".gemini", "config", "plugins", "omo-bundle", "scripts")


def project_memfs(cwd: str, state: dict, compacted: bool) -> Optional[str]:
    """Project git-backed `omo-memory` XML blocks into `PreInvocation` when initialized or compacted."""
    bdir = _bundle_scripts_dir()
    if not os.path.isfile(os.path.join(bdir, "omo_memory_core.py")):
        return None
    if bdir not in sys.path:
        sys.path.append(bdir)
    try:
        import omo_memory_core as mem_core  # noqa: E402

        identity = mem_core.resolve_identity(cwd=cwd or HOME)
        if not identity.get("exists"):
            auto_init = os.environ.get("OMO_MEMORY_AUTO_INIT", "1").strip() != "0"
            git_root = mem_core.find_git_root(cwd) if cwd else None
            probe = os.path.realpath(git_root or cwd or HOME)
            tmp_root = os.path.realpath(tempfile.gettempdir())
            in_tmp = (
                probe == tmp_root or probe.startswith(tmp_root + os.sep)
                or probe in ("/tmp", "/private/tmp")
                or probe.startswith(("/tmp/", "/private/tmp/"))
            )
            has_custom_mem = bool(os.environ.get("OMO_MEMORY_HOME", "").strip())
            if auto_init and git_root and (has_custom_mem or not in_tmp):
                mem_core.init_repo(identity)
                identity = mem_core.resolve_identity(cwd=cwd or HOME)
        if not identity.get("exists"):
            return None
        sha = mem_core.head_sha(identity["repo"])
        mem_key = f"{identity['agent_id']}:{sha}" if sha else None
        if mem_key and (compacted or state.get("omoMemoryKey") != mem_key):
            state["omoMemoryKey"] = mem_key
            return mem_core.render_projection(identity) or None
    except (ImportError, OSError, KeyError) as exc:
        sys.stderr.write(f"omo-native memfs projection skipped: {exc}\n")
    return None


def check_ai_slop_comments(files: List[str]) -> Optional[str]:
    """Detect redundant narrating comments in recently edited code files."""
    code_files = [f for f in files if os.path.isfile(f) and os.path.splitext(f)[1].lower() in CODE_EXTS]
    if not code_files:
        return None
    findings: List[str] = []
    for fpath in code_files[:6]:
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as f:
                for idx, line in enumerate(f, 1):
                    if idx > 400 or len(findings) >= 5:
                        break
                    if AI_SLOP_COMMENT.search(line):
                        findings.append(f"{os.path.basename(fpath)}:{idx}: {line.strip()[:80]}")
        except OSError:
            continue
        if len(findings) >= 5:
            break
    if findings:
        return (
            "[omo-native comment-checker] Detected redundant narrating comment(s) in edited file(s):\n- "
            + "\n- ".join(findings)
            + "\nRemove comments that merely restate obvious code."
        )
    return None
