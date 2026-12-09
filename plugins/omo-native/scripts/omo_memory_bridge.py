#!/usr/bin/env python3
"""Bridge helper for `omo-memory` memfs projection and post-edit comment checks inside `omo-native`."""
from __future__ import annotations

import datetime
import os
import re
import sys
import tempfile
from typing import Dict, Final, List, Optional, Tuple, Union

import omo_config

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


def _load_mem_libs() -> Optional[Tuple[object, object]]:  # noqa: OBJECT_OK
    bdir = _bundle_scripts_dir()
    if not os.path.isfile(os.path.join(bdir, "omo_memory_core.py")):
        return None
    if bdir not in sys.path:
        sys.path.append(bdir)
    try:
        import omo_memory_core as mem_core  # noqa: E402
        import omo_memory_recall as mem_recall  # noqa: E402

        return mem_core, mem_recall
    except ImportError as exc:
        sys.stderr.write(f"omo-native memfs import skipped: {exc}\n")
        return None


def _resolve_active_identity(mem_core: object, cwd: str, auto_create: bool = False) -> Optional[Dict[str, Union[str, bool]]]:  # noqa: OBJECT_OK
    identity = mem_core.resolve_identity(cwd=cwd or HOME)
    if auto_create and not identity.get("exists"):
        auto_init = os.environ.get("OMO_MEMORY_AUTO_INIT", "1").strip() != "0"
        git_root = mem_core.find_git_root(cwd) if cwd else None
        probe = os.path.realpath(git_root or cwd or HOME)
        tmp_root = os.path.realpath(tempfile.gettempdir())
        in_tmp = probe == tmp_root or probe.startswith(tmp_root + os.sep) or probe in ("/tmp", "/private/tmp") or probe.startswith(("/tmp/", "/private/tmp/"))
        has_custom_mem = bool(os.environ.get("OMO_MEMORY_HOME", "").strip())
        if auto_init and git_root and (has_custom_mem or not in_tmp):
            mem_core.init_repo(identity)
            identity = mem_core.resolve_identity(cwd=cwd or HOME)
    return identity if identity.get("exists") else None


def project_memfs(cwd: str, state: dict, compacted: bool) -> Optional[str]:
    """Project git-backed `omo-memory` XML blocks into `PreInvocation` when initialized or compacted."""
    libs = _load_mem_libs()
    if libs is None:
        return None
    mem_core, _ = libs
    try:
        identity = _resolve_active_identity(mem_core, cwd, auto_create=True)
        if not identity:
            return None
        sha = mem_core.head_sha(identity["repo"])
        mem_key = f"{identity['agent_id']}:{sha}" if sha else None
        if mem_key and (compacted or state.get("omoMemoryKey") != mem_key):
            state["omoMemoryKey"] = mem_key
            return mem_core.render_projection(identity) or None
    except (ImportError, OSError, KeyError) as exc:
        sys.stderr.write(f"omo-native memfs projection skipped: {exc}\n")
    return None


def track_memfs_file_read(cwd: str, file_path: str) -> None:
    """Record direct `read_file` access to committed `$MEMORY_DIR` files into usage ledgers."""
    libs = _load_mem_libs()
    if libs is None or not file_path:
        return
    mem_core, mem_recall = libs
    try:
        identity = _resolve_active_identity(mem_core, cwd, auto_create=False)
        if not identity:
            return
        repo_real = os.path.realpath(str(identity["repo"]))
        target_real = os.path.realpath(file_path)
        if target_real.startswith(repo_real + os.sep):
            rel = os.path.relpath(target_real, repo_real).replace("\\", "/")
            mem_recall.record_usage(identity, rel)
    except (OSError, ValueError, TypeError) as exc:
        sys.stderr.write(f"omo-native memfs usage track skipped: {exc}\n")


def _dream_overdue(dream_state: dict, min_hours: float) -> bool:
    last = str(dream_state.get("lastDreamAt") or "").strip()
    if not last:
        return True
    try:
        dt = datetime.datetime.fromisoformat(last.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return (datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds() >= min_hours * 3600.0
    except ValueError:
        return True


def collect_memory_turn_signals(cwd: str, conv_id: str, prompt_text: str, state: dict, compacted: bool) -> List[str]:
    """Emit Kibitzer recall, agreement alerts, save nudges, and sleeptime advisories for a turn."""
    libs = _load_mem_libs()
    if libs is None:
        return []
    mem_core, mem_recall = libs
    cfg, _ = omo_config.load_omo_config()
    mcfg = cfg.get("memory") if isinstance(cfg.get("memory"), dict) else {}
    if mcfg.get("enabled") is False:
        return []
    try:
        identity = _resolve_active_identity(mem_core, cwd, auto_create=False)
        if not identity:
            return []
        sha = mem_core.head_sha(identity["repo"]) or ""
        mem_key = f"{identity['agent_id']}:{sha}"
        out: List[str] = []

        rcfg = mcfg.get("recall") if isinstance(mcfg.get("recall"), dict) else {}
        if rcfg.get("enabled", True) is not False and not omo_config.is_hook_disabled("kibitzer-recall"):
            out.extend(mem_recall.collect_recalled_memories(identity, conv_id, prompt_text, max_items=2))

        if state.get("agreementsAlertKey") != mem_key or compacted:
            state["agreementsAlertKey"] = mem_key
            out.extend(mem_recall.find_needs_human_agreements(identity))

        ncfg = mcfg.get("nudge") if isinstance(mcfg.get("nudge"), dict) else {}
        every = max(1, int(ncfg.get("every_user_turns") or 10))
        if sha and state.get("memLastHead") != sha:
            state["memLastHead"], state["memTurnsSinceSave"] = sha, 0
        if prompt_text.strip():
            turns = int(state.get("memTurnsSinceSave") or 0) + 1
            state["memTurnsSinceSave"] = turns
            if ncfg.get("enabled", True) is not False and turns % every == 0:
                out.append(f"- {turns} user turns since your last memory save. Save durable facts now, or decide nothing qualifies.")

        rfcfg = mcfg.get("reflection") if isinstance(mcfg.get("reflection"), dict) else {}
        if rfcfg.get("enabled", True) is not False:
            tcfg = rfcfg.get("trigger") if isinstance(rfcfg.get("trigger"), dict) else {}
            sc = int(tcfg["step_count"]) if isinstance(tcfg.get("step_count"), int) else 25
            on_c = tcfg.get("on_compaction", True) is not False
            steps = int(state.get("memStepsSinceReflection") or 0) + 1
            if (compacted and on_c) or (sc > 0 and steps >= sc):
                state["memStepsSinceReflection"] = 0
                out.append("[omo-native memory-lifecycle] Reflection trigger due: call `omo_memory_prepare_run(persona='reflection')` then `invoke_subagent(TypeName='reflection')` in the background.")
            else:
                state["memStepsSinceReflection"] = steps

        dcfg = mcfg.get("dream") if isinstance(mcfg.get("dream"), dict) else {}
        if dcfg.get("enabled", True) is not False and not state.get("dreamAdvised"):
            ledgers = mem_recall.load_runtime_ledgers(identity)
            if _dream_overdue(ledgers.get("dream_state") or {}, float(dcfg.get("min_hours_between") or 24)):
                st = mem_core.memory_status(identity, include_log=False)
                if int(st.get("total_notes") or 0) >= 8 or int(st.get("system_tokens_est") or 0) >= 4000:
                    state["dreamAdvised"] = True
                    out.append("[omo-native memory-lifecycle] Dream consolidation overdue: run `omo_memory_prepare_run(persona='dream')` -> `invoke_subagent(TypeName='dream')` to consolidate & audit memfs.")
        return out
    except (ImportError, OSError, KeyError, ValueError, TypeError) as exc:
        sys.stderr.write(f"omo-native memfs signals skipped: {exc}\n")
        return []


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
