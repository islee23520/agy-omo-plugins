#!/usr/bin/env python3
"""Universal `/<skill>` and `$<skill>` resolver with ToS guards and progressive mounting."""
from __future__ import annotations

import hashlib
import os
import re
from typing import Dict, Final, List, NamedTuple, Optional, Tuple

import native_substrate
import omo_config
import omo_config_audit
from prompt_router_data import ROUTED_SLASH_NAMES, sanitize_prompt_for_triggers

HOME: Final[str] = os.path.expanduser("~")
SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
NATIVE_SKILLS_DIR: Final[str] = os.path.join(os.path.dirname(SCRIPT_DIR), "skills")
BUNDLE_SKILLS_DIR: Final[str] = os.path.join(HOME, ".gemini", "config", "plugins", "omo-bundle", "skills")
GLOBAL_SKILL_ROOTS: Final[Tuple[str, ...]] = (
    os.path.join(HOME, ".gemini", "config", "skills"),
    os.path.join(HOME, ".agents", "skills"),
)
BUILTIN_SKILLS_DIRS: Final[Tuple[str, ...]] = (
    os.path.join(HOME, ".gemini", "antigravity-cli", "builtin", "skills"),
    os.path.join(HOME, ".gemini", "antigravity-cli", "builtin", "contrib", "skills"),
)
BUILTIN_SKILLS_DIR: str = BUILTIN_SKILLS_DIRS[0]

MAX_SKILLS_PER_TURN: Final[int] = 4
INLINE_SKILL_MAX_BYTES: Final[int] = 4096
MAX_MOUNT_BYTES: Final[int] = 6144
TURN_INLINE_BUDGET_BYTES: Final[int] = MAX_MOUNT_BYTES
POINTER_PREVIEW_CHARS: Final[int] = 900

SKILL_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_.:/-])([/$])(?:([a-z0-9][a-z0-9-]*):)?([a-z][a-z0-9-]{1,48})(?![A-Za-z0-9_/-])",
    re.IGNORECASE,
)

SKILL_ALIASES: Final[Dict[str, str]] = {
    "ulw": "ultrawork", "ulwcheat": "ulw-cheat", "mass-ulw": "agy-dag", "massulw": "agy-dag",
    "ulw-mass": "agy-dag", "ulwmass": "agy-dag", "mulw": "agy-dag", "meth": "agy-dag", "dag": "agy-dag",
    "ulw-loop": "agy-goal-loop", "ulwloop": "agy-goal-loop", "ulwplan": "ulw-plan",
    "ulwexecute": "ulw-execute", "ulw-exec": "ulw-execute", "ulwexec": "ulw-execute",
    "ulwresearch": "ulw-research", "hyper-plan": "hyperplan",
    "team": "teammode", "team-mode": "teammode", "teamwork-mode": "teammode",
    "reviewwork": "review-work", "visualqa": "visual-qa", "webreader": "web-reader",
    "computer": "computer-use", "omo-relay": "omo-relay-native", "omorelay": "omo-relay-native",
    "bunshin": "omo-relay-native", "remote": "omo-relay-native",
    "hc": "hc-orchestration", "herdr": "hc-orchestration", "herdr-core": "hc-orchestration",
    "doriterm": "hc-orchestration", "orch": "orchestrator",
}

OMO_COMPAT_DELTA: Final[str] = (
    "[OmO -> Antigravity Native Harness Enhancement]\n"
    "- `task(...)` -> follow effective `[omo-native dispatch]` / `omo-native_agents.route(category=...)` (native `invoke_subagent` under `agy-native-first`, interactive `hc` child lanes under `hc-cross-harness`); `team_create` -> native `teamwork` (`invoke_subagent(TypeName=\"teamwork\")`), native `swarm` board (when active/requested), or parallel `invoke_subagent(..., Workspace=\"branch\"|\"share\")` + selective `hc` lanes\n"
    "- `todo` -> `update_steps`; `ask_user_question` -> `ask_question` (`/grill-me`); `tool.monitor` -> `manage_task`/`schedule`/`automation`; `eval` -> `run_command`/`run_workflow`\n"
    "- `ulw-loop` -> complements native `/goal` via `ulw_loop.py`; `omo-relay` -> `omo-native_relay`; `visualize` -> native `generative_ui` (App) + `omo-native_visualize` (CLI/offline)\n"
    "- `browser` -> native `/browser` + `omo-bundle_bsk` (`focused: false`, `bsk_assist` human handoff)"
)


class SkillMatch(NamedTuple):
    namespace: str
    name: str
    path: str
    tier: str
    body: str
    sha16: str


class MountRequest(NamedTuple):
    last_input: str
    roots: List[str]
    mounted: Dict[str, str]
    compacted: bool


def _extract_tokens(text: str) -> List[Tuple[str, str]]:
    cleaned = sanitize_prompt_for_triggers(text)
    out: List[Tuple[str, str]] = []
    seen = set()
    for m in SKILL_TOKEN_RE.finditer(cleaned):
        sigil, ns, raw_name = m.group(1), (m.group(2) or "").lower(), m.group(3).lower()
        if not ns and sigil == "/" and raw_name in ROUTED_SLASH_NAMES:
            continue
        if ns == "skill":
            ns = ""
        elif ns and ns not in ("omo-native", "omo-bundle", "builtin", "workspace"):
            continue
        name = SKILL_ALIASES.get(raw_name, raw_name)
        key = (ns, name)
        if key not in seen:
            seen.add(key)
            out.append(key)
    return out


def _candidate_dirs(ns: str, roots: List[str]) -> List[Tuple[str, str]]:
    if ns == "omo-native":
        return [("omo-native", NATIVE_SKILLS_DIR)]
    if ns == "omo-bundle":
        return [("omo-bundle", BUNDLE_SKILLS_DIR)]
    if ns == "builtin":
        return [("builtin", d) for d in (BUILTIN_SKILLS_DIR, BUILTIN_SKILLS_DIRS[1])]
    dirs: List[Tuple[str, str]] = []
    for root in roots:
        for rel in (".agents/skills", ".agent/skills", ".gemini/skills"):
            dirs.append(("workspace", os.path.join(root, rel)))
    for gdir in GLOBAL_SKILL_ROOTS:
        dirs.append(("global", gdir))
    dirs.append(("omo-native", NATIVE_SKILLS_DIR))
    dirs.append(("omo-bundle", BUNDLE_SKILLS_DIR))
    dirs.append(("builtin", BUILTIN_SKILLS_DIR))
    dirs.append(("builtin", BUILTIN_SKILLS_DIRS[1]))
    return dirs


def _lookup_skill(ns: str, name: str, roots: List[str]) -> Optional[SkillMatch]:
    for tier, base_dir in _candidate_dirs(ns, roots):
        skill_md = os.path.join(base_dir, name, "SKILL.md")
        if not os.path.isfile(skill_md):
            continue
        try:
            with open(skill_md, "r", encoding="utf-8", errors="replace") as f:
                body = f.read()
        except OSError:
            continue
        sha16 = hashlib.sha256(body.encode("utf-8", errors="replace")).hexdigest()[:16]
        return SkillMatch(ns, name, skill_md, tier, body, sha16)
    return None


def _policy_redirect(name: str, roots: List[str]) -> Optional[Tuple[str, Optional[SkillMatch]]]:
    if name in ("ultimate-browser", "ultimate-browsing"):
        browser_match = _lookup_skill("omo-bundle", "browser", roots)
        notice = (
            "[omo-native policy-redirect] Original `ultimate-browsing` execution is disabled, "
            "including through hc child lanes or other agents. Use `browser` "
            "(`omo-bundle_bsk`, `focused: false`, `bsk_assist` human handoff) or `web-reader` "
            "for permitted access. Stop at access denials, WAF/anti-bot gates, or CAPTCHA; "
            "do not bypass them or extract/inject credentials."
        )
        return notice, browser_match
    return None


def _utf8_len(text: str) -> int:
    return len(text.encode("utf-8", errors="replace"))


def _render_skill_block(match: SkillMatch, max_bytes: int) -> Optional[str]:
    if max_bytes <= 0:
        return None
    body_bytes = _utf8_len(match.body)
    if body_bytes <= INLINE_SKILL_MAX_BYTES:
        inline = f"[omo-native skill-mount] Mounted `{match.name}` ({match.tier}: `{match.path}`):\n\n{match.body.strip()}"
        if _utf8_len(inline) <= max_bytes:
            return inline
    snippet = match.body[:POINTER_PREVIEW_CHARS].rstrip()
    last_nl = snippet.rfind("\n")
    if last_nl > 200:
        snippet = snippet[:last_nl]
    msg = (
        f"[omo-native skill-mount] Progressive mount for `{match.name}` ({match.tier}, {body_bytes}B):\n"
        f"- Read full instructions via `read_file(Path=\"{match.path}\")` before executing.\n"
        f"- Summary preview:\n{snippet}"
    )
    return msg if _utf8_len(msg) <= max_bytes else None


def _stage_builtin_mounts(
    builtin_names: Tuple[str, ...], mounted: Dict[str, str], avail: int, has_prior: bool
) -> Tuple[List[str], Dict[str, str]]:
    out: List[str] = []
    staged: Dict[str, str] = {}
    rem = avail
    for bname in builtin_names:
        bmatch = _lookup_skill("builtin", bname, [])
        if bmatch is None: continue
        mkey = f"builtin:{bname}"
        if mounted.get(mkey) == bmatch.sha16 or mkey in staged: continue
        sep = 2 if (has_prior or out) else 0
        rendered = _render_skill_block(bmatch, rem - sep)
        if rendered is None: continue
        rem -= sep + _utf8_len(rendered)
        out.append(rendered)
        staged[mkey] = bmatch.sha16
    return out, staged


def _try_commit(blocks: List[str], used: int, cand: List[str], adds_compat: bool) -> Optional[int]:
    if not cand:
        return None
    extra = (2 if blocks else 0) + (_utf8_len(OMO_COMPAT_DELTA) + 2 if adds_compat else 0) + _utf8_len("\n\n".join(cand))
    if used + extra > MAX_MOUNT_BYTES:
        return None
    blocks.extend(cand)
    return used + extra


def resolve_skill_mounts(req: MountRequest) -> Tuple[Optional[str], Dict[str, str]]:
    """Resolve `/<skill>` & `$<skill>` tokens with Pre-FS ToS guards, aggregate UTF-8 budget, and native substrates."""
    mounted = {} if req.compacted else dict(req.mounted)
    tokens = _extract_tokens(req.last_input)
    if not tokens:
        return None, mounted

    blocks: List[str] = []
    need_compat_header, used, processed = False, 0, 0
    first_root = req.roots[0] if req.roots else None
    builtin_roots = (BUILTIN_SKILLS_DIR, BUILTIN_SKILLS_DIRS[1])

    for ns, name in tokens:
        if processed >= MAX_SKILLS_PER_TURN:
            break
        sep_extra = 2 if blocks else 0
        if omo_config.is_skill_disabled(name, cwd=first_root):
            nxt = _try_commit(blocks, used, [f"[omo-native skill-disabled] `/{name}` is unavailable: the `{name}` skill is disabled by `disabled_skills` / `enabled_skills` in `omo.jsonc`."], False)
            if nxt is not None: used, processed = nxt, processed + 1
            continue
        redirect = _policy_redirect(name, req.roots)
        if redirect is not None:
            notice, fallback_match = redirect
            nxt = _try_commit(blocks, used, [notice], False)
            if nxt is not None:
                used, processed = nxt, processed + 1
                if fallback_match and mounted.get(fallback_match.name) != fallback_match.sha16:
                    rendered = _render_skill_block(fallback_match, MAX_MOUNT_BYTES - used - 2)
                    fb_nxt = _try_commit(blocks, used, [rendered], False) if rendered else None
                    if fb_nxt is not None:
                        used = fb_nxt
                        mounted[fallback_match.name] = fallback_match.sha16
            continue

        match = _lookup_skill(ns, name, req.roots)
        if match is None:
            sub = native_substrate.get_substrate(name)
            if sub is None: continue
            avail = MAX_MOUNT_BYTES - used - sep_extra
            note = native_substrate.format_attachment_note(name, builtin_roots, cwd=first_root)
            stage: List[str] = [note] if (note and _utf8_len(note) <= avail) else []
            rem = avail - (_utf8_len(stage[0]) if stage else 0)
            b_blocks, b_mounted = _stage_builtin_mounts(sub.builtin_skills, mounted, rem, bool(stage))
            stage.extend(b_blocks)
            nxt = _try_commit(blocks, used, stage, False)
            if nxt is not None:
                used, processed = nxt, processed + 1
                mounted.update(b_mounted)
            continue
        if mounted.get(match.name) == match.sha16:
            nxt = _try_commit(blocks, used, [f"[omo-native skill-mount] `{match.name}` already mounted in this session (`{match.path}`)."], False)
            if nxt is not None: used, processed = nxt, processed + 1
            continue

        adds_compat = match.tier == "omo-bundle" and match.name != "browser" and not need_compat_header
        avail = MAX_MOUNT_BYTES - used - sep_extra - (_utf8_len(OMO_COMPAT_DELTA) + 2 if adds_compat else 0)
        sub = native_substrate.get_substrate(match.name) if match.tier != "builtin" else None
        note = native_substrate.format_attachment_note(match.name, builtin_roots, cwd=first_root) if sub else None
        gm_dir = omo_config_audit.format_git_master_directives(cwd=first_root) if match.name in ("git", "git-master") else None
        fixed = (_utf8_len(note) + 2 if note else 0) + (_utf8_len(gm_dir) + 2 if gm_dir else 0)
        rendered = _render_skill_block(match, avail - fixed)
        if rendered is None:
            continue
        b_blocks, b_mounted = _stage_builtin_mounts(sub.builtin_skills, mounted, avail - fixed - _utf8_len(rendered), True) if sub else ([], {})
        stage = ([note] if note else []) + b_blocks + [rendered] + ([gm_dir] if gm_dir else [])
        nxt = _try_commit(blocks, used, stage, adds_compat)
        if nxt is not None:
            used, processed = nxt, processed + 1
            if adds_compat: need_compat_header = True
            mounted.update(b_mounted)
            mounted[match.name] = match.sha16

    if not blocks:
        return None, mounted
    if need_compat_header:
        blocks.insert(0, OMO_COMPAT_DELTA)
    return "\n\n".join(blocks), mounted
