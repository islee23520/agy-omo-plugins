#!/usr/bin/env python3
"""Bridge helper for `omo-memory` memfs projection and post-edit comment checks inside `omo-native`."""
from __future__ import annotations

import datetime, json, os, re, subprocess, sys, tempfile, time  # noqa: E401
from typing import Callable, Dict, Final, List, Optional, Tuple, Union

import hook_state, omo_comment_checker as cc, omo_config, omo_paths  # noqa: E401

HOME: Final[str] = os.path.expanduser("~")
PLUGIN_ROOT: str = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SHA_HEX_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-fA-F]{40}(?:[0-9a-fA-F]{24})?$")
_MEM_ERRS = (ImportError, OSError, KeyError, ValueError, TypeError, subprocess.SubprocessError)
CODE_EXTS, AI_SLOP_COMMENT, COMMENT_DIRECTIVE_RE = cc.CODE_EXTS, cc.AI_SLOP_COMMENT, cc.COMMENT_DIRECTIVE_RE
_find_comment_checker_bin, _run_comment_checker_bin = cc.find_comment_checker_bin, cc.run_comment_checker_bin


def _is_lite_profile() -> bool:
    for p in (os.path.join(PLUGIN_ROOT, ".install-profile.json"), os.path.join(os.path.expanduser("~"), ".gemini", "config", "plugins", "omo-native", ".install-profile.json")):
        if not os.path.isfile(p): continue
        try:
            with open(p, "r", encoding="utf-8") as f: data = json.load(f)
            return isinstance(data, dict) and str(data.get("profile") or "").strip().lower() == "lite"
        except (OSError, json.JSONDecodeError): continue
    return False


def _fast_head_sha(repo: str) -> Optional[str]:
    """Read `<repo>/.git/HEAD` (branch ref, `packed-refs`, or detached SHA) without spawning `git`."""
    gdir = os.path.join(repo, ".git")
    if not os.path.isdir(gdir): return None
    try:
        with open(os.path.join(gdir, "HEAD"), "r", encoding="utf-8") as hf: head = hf.readline().rstrip("\r\n")
        if _SHA_HEX_RE.match(head): return head.lower()
        ref = head[5:].replace("\\", "/") if head.startswith("ref: ") else ""
        if not ref or ref.startswith("/") or ".." in ref.split("/"): return None
        try:
            with open(os.path.join(gdir, *ref.split("/")), "r", encoding="utf-8") as rf: sha = rf.readline().rstrip("\r\n")
            return sha.lower() if _SHA_HEX_RE.match(sha) else None
        except FileNotFoundError:
            ref_b, packed = ref.encode("utf-8"), os.path.join(gdir, "packed-refs")
        if os.path.isfile(packed):
            with open(packed, "rb") as pf:
                for line in pf:
                    parts = line.rstrip(b"\r\n").split(b" ", 1) if line and line[0] not in (35, 94) else []
                    if len(parts) == 2 and parts[1] == ref_b and _SHA_HEX_RE.match(parts[0].decode("ascii", "ignore")):
                        return parts[0].decode("ascii").lower()
    except (OSError, UnicodeError, ValueError): return None
    return None


def _resolve_head_sha(mem_core: object, repo: str) -> Optional[str]:  # noqa: OBJECT_OK
    fn = getattr(mem_core, "head_sha", None)
    if fn is not None and getattr(fn, "__module__", "") not in ("omo_memory_git", "omo_memory_core"):
        return fn(repo)
    sha = _fast_head_sha(repo)
    return sha if sha is not None else (fn(repo) if fn is not None else None)


def _bundle_scripts_dir() -> str:
    env_dir = os.environ.get("OMO_BUNDLE_SCRIPTS_DIR", "").strip()
    if env_dir: return os.path.abspath(os.path.expanduser(env_dir))
    sibling = os.path.abspath(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "omo-bundle", "scripts"))
    return sibling if os.path.isdir(sibling) else os.path.join(HOME, ".gemini", "config", "plugins", "omo-bundle", "scripts")


def _load_mem_libs() -> Optional[Tuple[object, object]]:  # noqa: OBJECT_OK
    bdir = _bundle_scripts_dir()
    if not os.path.isfile(os.path.join(bdir, "omo_memory_core.py")): return None
    if bdir not in sys.path: sys.path.append(bdir)
    try:
        import omo_memory_core as mem_core  # noqa: E402
        import omo_memory_recall as mem_recall  # noqa: E402

        return mem_core, mem_recall
    except ImportError as exc:
        sys.stderr.write(f"omo-native memfs import skipped: {exc}\n"); return None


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


def _project_with_identity(mem_core: object, identity: Dict[str, Union[str, bool]], sha: Optional[str], state: dict, compacted: bool) -> Optional[str]:  # noqa: OBJECT_OK
    nonce, rc_path = "", os.path.join(str(identity["runtime"]), "recompile.json")
    if os.path.isfile(rc_path):
        try:
            with open(rc_path, "r", encoding="utf-8", errors="replace") as rf: rc_data = json.load(rf)
            if isinstance(rc_data, dict): nonce = str(rc_data.get("nonce") or "")
        except (OSError, json.JSONDecodeError): nonce = ""
    mem_key = f"{identity['agent_id']}:{sha}:{nonce}" if sha else None
    if compacted: state.pop("omoMemoryKey", None)
    if mem_key and state.get("omoMemoryKey") != mem_key:
        rendered = mem_core.render_projection(identity, sha=sha) or None
        if rendered: state["omoMemoryKey"] = mem_key
        return rendered
    return None


def _memory_cfg(cwd: str) -> Dict[str, object]:  # noqa: OBJECT_OK
    cfg, _ = omo_config.load_omo_config(cwd=cwd)
    mcfg = cfg.get("memory")
    return mcfg if isinstance(mcfg, dict) else {}


def project_memfs(cwd: str, state: dict, compacted: bool) -> Optional[str]:
    """Project git-backed `omo-memory` XML blocks into `PreInvocation` when initialized or compacted."""
    if _is_lite_profile() or _memory_cfg(cwd).get("enabled") is False: return None
    if compacted: state.pop("omoMemoryKey", None)
    libs = _load_mem_libs()
    if libs is None: return None
    try:
        identity = _resolve_active_identity(libs[0], cwd, auto_create=True)
        return _project_with_identity(libs[0], identity, _resolve_head_sha(libs[0], str(identity["repo"])), state, compacted) if identity else None
    except _MEM_ERRS as exc: sys.stderr.write(f"omo-native memfs projection skipped: {exc}\n"); return None


def track_memfs_file_read(cwd: str, file_path: str) -> None:
    """Record direct `read_file` access to committed `$MEMORY_DIR` files into usage ledgers."""
    if not file_path: return
    mem_root = omo_paths.omo_memory_home()
    if not os.path.normcase(os.path.realpath(file_path)).startswith(os.path.normcase(os.path.realpath(mem_root)) + os.sep): return
    libs = _load_mem_libs()
    if libs is None: return
    mem_core, mem_recall = libs
    try:
        identity = _resolve_active_identity(mem_core, cwd, auto_create=False)
        if not identity: return
        repo_real, target_real = os.path.realpath(str(identity["repo"])), os.path.realpath(file_path)
        if target_real.startswith(repo_real + os.sep): mem_recall.record_usage(identity, os.path.relpath(target_real, repo_real).replace("\\", "/"))
    except (_MEM_ERRS + (mem_core.MemoryError,)) as exc: sys.stderr.write(f"omo-native memfs usage track skipped: {exc}\n")


def record_mounted_skills(cwd: str, skill_names: List[str]) -> None:
    """Batch-record newly mounted non-builtin skills into `runtime/skills-usage.json`."""
    if not skill_names or _is_lite_profile() or _memory_cfg(cwd).get("enabled") is False: return
    libs = _load_mem_libs()
    if libs is None: return
    try:
        ident = _resolve_active_identity(libs[0], cwd, auto_create=False)
        if ident and hasattr(libs[1], "record_skills_usage"): libs[1].record_skills_usage(ident, skill_names)
    except (_MEM_ERRS + (libs[0].MemoryError,)) as exc: sys.stderr.write(f"omo-native memfs skill usage skipped: {exc}\n")


def _dream_overdue(dream_state: dict, min_hours: float) -> bool:
    last = str(dream_state.get("lastDreamAt") or "").strip()
    if not last: return True
    try:
        dt = datetime.datetime.fromisoformat(last.replace("Z", "+00:00"))
        dt = dt.replace(tzinfo=datetime.timezone.utc) if dt.tzinfo is None else dt
        return (datetime.datetime.now(datetime.timezone.utc) - dt).total_seconds() >= min_hours * 3600.0
    except ValueError: return True


def _load_advised(path: str) -> Dict[str, float]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f: data = json.load(f)
        return {str(k): float(v) for k, v in data.items() if isinstance(v, (int, float))} if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError): return {}


def _can_emit_auto_nudges(is_subagent: bool, is_interactive: Optional[bool] = None) -> bool:
    if is_subagent or is_interactive is False: return False
    dh = __import__("dori_handshake")
    sub_fn = getattr(dh, "is_subagent_session", None)
    return not (callable(sub_fn) and sub_fn(None)) and bool(dh.is_interactive_session())


def _release_acks(acks: List[Callable[..., None]]) -> None:
    for fn in acks:
        try: fn(True)
        except (OSError, TypeError, ValueError): pass


def _signals_with_identity(
    mem_core: object, mem_recall: object, identity: Dict[str, Union[str, bool]], sha: str,  # noqa: OBJECT_OK
    cwd: str, conv_id: str, prompt_text: str, state: dict, compacted: bool,
    mcfg: Optional[Dict[str, object]] = None, is_new_turn: bool = True, is_subagent: bool = False, is_interactive: Optional[bool] = None, defer_ack: Optional[List[Callable[..., None]]] = None,  # noqa: OBJECT_OK
) -> List[str]:
    cfg_m = _memory_cfg(cwd) if mcfg is None else mcfg
    if cfg_m.get("enabled") is False: return []
    mem_key, out, local_acks = f"{identity['agent_id']}:{sha}", [], ([] if defer_ack is not None else None)
    if compacted: state.pop("agreementsAlertKey", None)

    rcfg = cfg_m.get("recall") if isinstance(cfg_m.get("recall"), dict) else {}
    if rcfg.get("enabled", True) is not False and not omo_config.is_hook_disabled("kibitzer-recall", cwd=cwd):
        try:
            try: out.extend(mem_recall.collect_recalled_memories(identity, conv_id, prompt_text, max_items=2, sha=sha, defer_ack=local_acks))
            except TypeError: out.extend(mem_recall.collect_recalled_memories(identity, conv_id, prompt_text, max_items=2, sha=sha))
        except (_MEM_ERRS + (mem_core.MemoryError,)) as exc: sys.stderr.write(f"omo-native memfs recall skipped: {exc}\n")

    try:
        if state.get("agreementsAlertKey") != mem_key:
            try:
                out.extend(mem_recall.find_needs_human_agreements(identity, sha=sha))
                state["agreementsAlertKey"] = mem_key
            except _MEM_ERRS as exc: sys.stderr.write(f"omo-native memfs agreements skipped: {exc}\n")

        if cfg_m.get("auto_nudges") is False or not _can_emit_auto_nudges(is_subagent, is_interactive=is_interactive):
            if defer_ack is not None and local_acks: defer_ack.extend(local_acks)
            return out
        has_turn = bool(is_new_turn and prompt_text.strip())
        ncfg = cfg_m.get("nudge") if isinstance(cfg_m.get("nudge"), dict) else {}
        every = max(1, int(ncfg.get("every_user_turns") or 10))
        if sha and state.get("memLastHead") != sha: state["memLastHead"], state["memTurnsSinceSave"] = sha, 0
        if has_turn:
            turns = int(state.get("memTurnsSinceSave") or 0) + 1; state["memTurnsSinceSave"] = turns
            if ncfg.get("enabled", True) is not False and turns % every == 0: out.append(f"- {turns} user turns since your last memory save. Save durable facts now, or decide nothing qualifies.")
            fcfg = cfg_m.get("facts") if isinstance(cfg_m.get("facts"), dict) else {}
            if fcfg.get("enabled", True) is not False and (compacted or turns % max(1, int(fcfg.get("every_user_turns") or 15)) == 0):
                out.append("[omo-native memory-lifecycle] Facts extraction due: call `omo_memory_prepare_run(persona='facts')` then `invoke_subagent(TypeName='facts')` in the background.")
        rfcfg = cfg_m.get("reflection") if isinstance(cfg_m.get("reflection"), dict) else {}
        if rfcfg.get("enabled", True) is not False:
            tcfg = rfcfg.get("trigger") if isinstance(rfcfg.get("trigger"), dict) else {}
            sc, on_c = (int(tcfg["step_count"]) if isinstance(tcfg.get("step_count"), int) else 25), (tcfg.get("on_compaction", True) is not False)
            steps = int(state.get("memStepsSinceReflection") or 0) + (1 if has_turn else 0)
            if (compacted and on_c) or (has_turn and sc > 0 and steps >= sc):
                state["memStepsSinceReflection"] = 0
                out.append("[omo-native memory-lifecycle] Reflection trigger due: call `omo_memory_prepare_run(persona='reflection')` then `invoke_subagent(TypeName='reflection')` in the background.")
            elif has_turn: state["memStepsSinceReflection"] = steps
        dcfg = cfg_m.get("dream") if isinstance(cfg_m.get("dream"), dict) else {}
        if dcfg.get("enabled", True) is not False and not state.get("dreamAdvised") and sha:
            try:
                min_h, adv_p, now = max(1.0, float(dcfg.get("min_hours_between") or 24)), os.path.join(os.path.dirname(str(identity["repo"])), "advised.json"), time.time()
                advised = _load_advised(adv_p)
                if (now - float(advised.get("dream_ts") or 0.0)) >= min_h * 3600.0 and _dream_overdue(mem_recall.load_runtime_ledgers(identity).get("dream_state") or {}, min_h):
                    total_notes, sys_tok = mem_core.quick_memory_counts(identity, sha) if hasattr(mem_core, "quick_memory_counts") else (int((st := mem_core.memory_status(identity, include_log=False)).get("total_notes") or 0), int(st.get("system_tokens_est") or 0))
                    if total_notes >= 8 or sys_tok >= 4000:
                        state["dreamAdvised"], advised["dream_ts"] = True, now; hook_state.atomic_write_json(adv_p, advised)
                        out.append("[omo-native memory-lifecycle] Dream consolidation overdue: run `omo_memory_prepare_run(persona='dream')` -> `invoke_subagent(TypeName='dream')` to consolidate & audit memfs.")
            except _MEM_ERRS as exc: sys.stderr.write(f"omo-native memfs dream check skipped: {exc}\n")
    except Exception:  # noqa: BROAD_EXCEPT_OK
        if local_acks: _release_acks(local_acks)
        raise
    if defer_ack is not None and local_acks: defer_ack.extend(local_acks)
    return out


def collect_memory_turn_signals(
    cwd: str, conv_id: str, prompt_text: str, state: dict, compacted: bool, is_new_turn: bool = True, is_subagent: bool = False, is_interactive: Optional[bool] = None
) -> List[str]:
    """Emit Kibitzer recall, agreement alerts, and opt-in sleeptime advisories for a turn."""
    mcfg = _memory_cfg(cwd)
    if _is_lite_profile() or mcfg.get("enabled") is False: return []
    if compacted: state.pop("agreementsAlertKey", None)
    libs = _load_mem_libs()
    if libs is None: return []
    try:
        identity = _resolve_active_identity(libs[0], cwd, auto_create=False)
        return _signals_with_identity(libs[0], libs[1], identity, _resolve_head_sha(libs[0], str(identity["repo"])) or "", cwd, conv_id, prompt_text, state, compacted, mcfg=mcfg, is_new_turn=is_new_turn, is_subagent=is_subagent, is_interactive=is_interactive) if identity else []
    except (_MEM_ERRS + (libs[0].MemoryError,)) as exc: sys.stderr.write(f"omo-native memfs signals skipped: {exc}\n"); return []


def collect_turn_memory(
    cwd: str, conv_id: str, prompt_text: str, state: dict, compacted: bool, is_new_turn: bool = True, is_subagent: bool = False, is_interactive: Optional[bool] = None, defer_ack: Optional[List[Callable[[], None]]] = None
) -> List[str]:
    """Resolve memfs identity + HEAD once and return combined projection and turn signals."""
    mcfg = _memory_cfg(cwd)
    if _is_lite_profile() or mcfg.get("enabled") is False: return []
    if compacted:
        state.pop("omoMemoryKey", None); state.pop("agreementsAlertKey", None)
    libs = _load_mem_libs()
    if libs is None: return []
    mem_core, mem_recall = libs
    out: List[str] = []
    mem_errs = _MEM_ERRS + (mem_core.MemoryError,)
    try:
        identity = _resolve_active_identity(mem_core, cwd, auto_create=True)
        if not identity: return []
        sha = _resolve_head_sha(mem_core, str(identity["repo"]))
    except mem_errs as exc:
        sys.stderr.write(f"omo-native memfs resolve skipped: {exc}\n"); return []
    try:
        proj = _project_with_identity(mem_core, identity, sha, state, compacted)
        if proj: out.append(proj)
    except mem_errs as exc:
        sys.stderr.write(f"omo-native memfs projection skipped: {exc}\n")
    try:
        out.extend(_signals_with_identity(mem_core, mem_recall, identity, sha or "", cwd, conv_id, prompt_text, state, compacted, mcfg=mcfg, is_new_turn=is_new_turn, is_subagent=is_subagent, is_interactive=is_interactive, defer_ack=defer_ack))
    except mem_errs as exc:
        sys.stderr.write(f"omo-native memfs signals skipped: {exc}\n")
    return out


def check_ai_slop_comments(
    files: List[str], old_text: Optional[str] = None, new_text: Optional[str] = None, edit_pairs: Optional[List[Tuple[str, str]]] = None
) -> Optional[str]:
    """Detect redundant narrating comments in recently edited code files (opt-in binary, diff-only regex fallback)."""
    return cc.check_ai_slop_comments(files, old_text=old_text, new_text=new_text, find_bin=_find_comment_checker_bin, edit_pairs=edit_pairs)


def check_ai_slop_comments_once(
    conv_id: str, target: Union[str, List[str]], old_text: Optional[str] = None, new_text: Optional[str] = None, edit_pairs: Optional[List[Tuple[str, str]]] = None
) -> Optional[str]:
    """Run `check_ai_slop_comments` at most once per `(file, diff_or_file_hash)` per user turn."""
    return cc.check_ai_slop_comments_once(conv_id, target, old_text=old_text, new_text=new_text, find_bin=_find_comment_checker_bin, edit_pairs=edit_pairs)
