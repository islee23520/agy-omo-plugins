#!/usr/bin/env python3
"""PreInvocation hook for `omo-bundle`:
1. Git-backed OmO memory projection (`omo-memory`).
2. Portable keyword/skill routing (suppresses routes owned by `omo-native` when active).
3. Post-edit AI-slop comment checker & one-time `gh` CLI -> `github` skill reminder.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
from typing import Dict, Final, List, Optional, Tuple, Union

HOME: Final[str] = os.path.expanduser("~")
IS_WIN: Final[bool] = os.name == "nt"
SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

CODE_EXTS: Final[frozenset[str]] = frozenset({
    ".py", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".go", ".rs",
    ".java", ".kt", ".swift", ".c", ".cpp", ".h", ".cs", ".rb", ".sh",
})

OVERLAPPING_SKILLS: Final[frozenset[str]] = frozenset({
    "ultrawork", "mass-ulw", "ulw-loop", "ulw-plan", "ulw-research",
    "omo-relay-native", "omo-native_visualize", "memory-discipline",
})

KEYWORD_ROUTES: Final[Tuple[Tuple[re.Pattern[str], str, str], ...]] = (
    (re.compile(r"(?<![A-Za-z0-9_-])(?:ultrawork|ulw)(?![A-Za-z0-9_-])", re.IGNORECASE), "ultrawork", "Read and follow the `ultrawork` skill from OmO's bundled skills."),
    (re.compile(r"(?<![A-Za-z0-9_-])mass-ulw(?![A-Za-z0-9_-])", re.IGNORECASE), "mass-ulw", "Read and follow the `mass-ulw` skill for dependency-DAG parallel execution."),
    (re.compile(r"(?<![A-Za-z0-9_-])ulw-plan(?![A-Za-z0-9_-])", re.IGNORECASE), "ulw-plan", "Read and follow the `ulw-plan` skill for exploration-first decision-complete planning."),
    (re.compile(r"(?<![A-Za-z0-9_-])ulw-loop(?![A-Za-z0-9_-])", re.IGNORECASE), "ulw-loop", "Read and follow the `ulw-loop` skill for checkpointed goal-loop execution."),
    (re.compile(r"(?<![A-Za-z0-9_-])ulw-research(?![A-Za-z0-9_-])", re.IGNORECASE), "ulw-research", "Read and follow the `ulw-research` skill for multi-angle cited research."),
    (re.compile(r"(?<![A-Za-z0-9_-])omo-relay(?![A-Za-z0-9_-])", re.IGNORECASE), "omo-relay-native", "Use `omo-native_relay` MCP (`relay_*`) over `hc` (`omo-relay-native` skill) instead of OmO cloud relay."),
    (re.compile(r"(?<![A-Za-z0-9_-])(?:visualize|show_html_page|desktop_html_preview)(?![A-Za-z0-9_-])", re.IGNORECASE), "omo-native_visualize", "Use `omo-native_visualize` MCP (`visualize_lint`, `visualize_render`, `visualize_open`) instead of OmO desktop HTML preview."),
    (re.compile(r"(?:(?<![A-Za-z0-9_-])(?:omowright|browserskill|browser-skill|bsk)(?![A-Za-z0-9_-])|오모라이트|브라우저\s*스킬)", re.IGNORECASE), "browser", "Read and follow the `browser` skill (`omo-bundle_bsk` MCP tools or `omowright_run.mjs`) to drive Chrome BrowserSkill (`focused: false`)."),
    (re.compile(r"^\s*/(?:memfs|people|agreements|remember)\b", re.IGNORECASE), "memory-discipline", "Use `omo-bundle_omo-memory` MCP tools (`omo_memory`, `omo_memory_read`, `omo_memory_search`, `omo_memory_people`, `omo_memory_status`) for OmO's git-backed persistent memory."),
)

AI_SLOP_COMMENT: Final[re.Pattern[str]] = re.compile(
    r"^\s*(?://|#)\s*(?:Step\s+\d+:|Initialize\s+\w+|Set\s+up\s+\w+|Return\s+the\s+result|Check\s+if\s+|Loop\s+through\s+|Define\s+(?:the|a)\s+|Import\s+(?:required|necessary)\s+|Helper\s+function\s+to\s+)",
    re.IGNORECASE,
)

StateValue = Union[str, int, bool, List[str]]


def _is_omo_native_enabled() -> bool:
    env_flag = os.environ.get("OMO_NATIVE_ENABLED", "").strip().lower()
    if env_flag in ("1", "true", "yes"):
        return True
    if env_flag in ("0", "false", "no"):
        return False
    cfg_path = os.path.join(HOME, ".gemini", "config", "config.json")
    native_dir = os.path.join(HOME, ".gemini", "config", "plugins", "omo-native")
    try:
        if os.path.isfile(cfg_path):
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = json.load(f)
            plugins = cfg.get("plugins") if isinstance(cfg, dict) else None
            entry = plugins.get("omo-native") if isinstance(plugins, dict) else None
            if isinstance(entry, dict) and isinstance(entry.get("enabled"), bool):
                return bool(entry["enabled"])
    except (OSError, json.JSONDecodeError):
        return os.path.isfile(os.path.join(native_dir, "plugin.json"))
    return os.path.isfile(os.path.join(native_dir, "plugin.json"))


def state_path(conv_id: str) -> str:
    import tempfile

    base = os.path.join(tempfile.gettempdir(), "omo-bundle-state")
    os.makedirs(base, mode=0o700, exist_ok=True)
    key = hashlib.sha256((conv_id or "default").encode("utf-8")).hexdigest()[:24]
    return os.path.join(base, f"{key}.json")


def load_state(path: str) -> Dict[str, StateValue]:
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(path: str, data: Dict[str, StateValue]) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    try:
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if not IS_WIN or attempt == 4:
                    raise
                time.sleep(0.02 * (attempt + 1))
    except OSError:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError as rm_exc:
                sys.stderr.write(f"omo-bundle cleanup warning: {rm_exc}\n")
        raise


def check_comments(files: List[str]) -> Optional[str]:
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
        return "[omo-bundle comment-checker] Detected redundant narrating comment(s) in edited file(s):\n- " + "\n- ".join(findings) + "\nRemove comments that merely restate obvious code."
    return None


def _detect_compaction(transcript_path: str, state: Dict[str, StateValue]) -> bool:
    if not transcript_path or not os.path.isfile(transcript_path):
        return False
    try:
        size = os.path.getsize(transcript_path)
        if size <= 0 or size == state.get("lastCompactMarkerSize"):
            return False
        start = max(0, size - 65536)
        with open(transcript_path, "rb") as f:
            f.seek(start)
            offset = start
            if start > 0:
                offset += len(f.readline())
            raw_lines = f.readlines()
        state["lastCompactMarkerSize"] = size
        latest_step, latest_pos, plain_pos, saw_json = -1, -1, -1, False
        for raw_bytes in raw_lines:
            line_pos = offset
            offset += len(raw_bytes)
            s = raw_bytes.strip()
            if s.startswith(b"{"):
                try:
                    obj = json.loads(s.decode("utf-8", errors="ignore"))
                except json.JSONDecodeError:
                    obj = None
                if isinstance(obj, dict):
                    saw_json = True
                    if str(obj.get("type") or "").upper() in ("CHECKPOINT", "COMPACTION", "CONTEXT_COMPACTION"):
                        sidx = obj.get("step_index")
                        if isinstance(sidx, int) and sidx > latest_step:
                            latest_step = sidx
                        latest_pos = line_pos
            elif b"Context compacted" in raw_bytes or b"COMPACTION" in raw_bytes:
                plain_pos = line_pos
        if latest_step >= 0 and latest_step > int(state.get("lastCompactStep") or -1):
            state["lastCompactStep"] = latest_step
            return True
        eff_pos = latest_pos if saw_json else max(latest_pos, plain_pos)
        if latest_step < 0 and eff_pos > int(state.get("lastCompactPos") or -1):
            state["lastCompactPos"] = eff_pos
            return True
    except OSError:
        return False
    return False


def process_pre_invoke(payload: Dict[str, StateValue]) -> Dict[str, List[Dict[str, Dict[str, str]]]]:
    conv_id = str(payload.get("conversationId") or "default")
    last_input = str(payload.get("lastUserInput") or "")
    sp = state_path(conv_id)
    state = load_state(sp)
    dirty = False
    messages: List[str] = []

    compacted = _detect_compaction(str(payload.get("transcriptPath") or ""), state)
    init_steps = payload.get("initialNumSteps")
    prev_steps = state.get("lastInitialNumSteps")
    if isinstance(init_steps, int):
        if isinstance(prev_steps, int) and init_steps < prev_steps:
            compacted = True
        if prev_steps != init_steps:
            state["lastInitialNumSteps"] = init_steps
            dirty = True

    try:
        import omo_memory_core as mem_core  # noqa: E402

        ws = payload.get("workspacePaths")
        first_ws = str(ws[0]) if isinstance(ws, list) and ws else ""
        cwd = str(payload.get("cwd") or first_ws or HOME)
        identity = mem_core.resolve_identity(cwd=cwd)
        if identity.get("exists"):
            sha = mem_core.head_sha(identity["repo"])
            mem_key = f"{identity['agent_id']}:{sha}" if sha else None
            if mem_key and (compacted or state.get("omoMemoryKey") != mem_key):
                proj = mem_core.render_projection(identity)
                if proj:
                    messages.append(proj)
                state["omoMemoryKey"] = mem_key
                dirty = True
    except (ImportError, OSError, KeyError) as exc:
        sys.stderr.write(f"omo-bundle memfs projection skipped: {exc}\n")

    if last_input.strip():
        prompt_hash = hashlib.sha256(last_input.encode("utf-8")).hexdigest()[:16]
        if state.get("lastPromptHash") != prompt_hash:
            state["lastPromptHash"] = prompt_hash
            dirty = True
            native_active = _is_omo_native_enabled()
            matched = []
            for regex, skill_name, hint in KEYWORD_ROUTES:
                if native_active and skill_name in OVERLAPPING_SKILLS:
                    continue
                if regex.search(last_input):
                    matched.append(f"- `{skill_name}`: {hint}")
            if matched:
                messages.append("[omo-bundle skill-router] Triggered OmO skill pointer(s) for this prompt:\n" + "\n".join(matched))

    edited = state.pop("editedFiles", None)
    if isinstance(edited, list) and edited:
        dirty = True
        note = check_comments([str(x) for x in edited])
        if note:
            messages.append(note)

    if state.pop("ghPending", False) and not state.get("ghReminded"):
        state["ghReminded"] = True
        dirty = True
        messages.append("[omo-bundle github-cli-reminder] Prefer OmO's short typed CLI `agy-omo gh <subcommand>` (or `agy-omo gh eval`) for PR/Issue/CI operations (`~/.gemini/config/plugins/omo-bundle/skills/github/SKILL.md`).")

    if dirty:
        try:
            save_state(sp, state)
        except OSError as exc:
            sys.stderr.write(f"omo-bundle hook_pre_invoke state warning: {exc}\n")

    if not messages:
        return {}
    return {"injectSteps": [{"systemMessage": {"systemMessage": "\n\n".join(messages)}}]}


def main() -> None:
    for stream_name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (OSError, AttributeError) as exc:
                sys.stderr.write(f"warning: reconfigure {stream_name}: {exc}\n")
    try:
        payload = json.load(sys.stdin)
        out = process_pre_invoke(payload) if isinstance(payload, dict) else {}
        print(json.dumps(out, ensure_ascii=False))
    except Exception as exc:  # noqa: BROAD_EXCEPT_OK
        sys.stderr.write(f"omo-bundle hook_pre_invoke warning: {exc}\n")
        print("{}")


if __name__ == "__main__":
    main()
