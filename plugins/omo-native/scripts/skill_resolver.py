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
TURN_INLINE_BUDGET_BYTES: Final[int] = 6144
POINTER_PREVIEW_CHARS: Final[int] = 900

SKILL_TOKEN_RE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_.:/-])([/$])(?:([a-z0-9][a-z0-9-]*):)?([a-z][a-z0-9-]{1,48})(?![A-Za-z0-9_/-])",
    re.IGNORECASE,
)

SKILL_ALIASES: Final[Dict[str, str]] = {
    "ulw": "ultrawork",
    "ulwcheat": "ulw-cheat",
    "mass-ulw": "agy-dag",
    "massulw": "agy-dag",
    "ulw-mass": "agy-dag",
    "ulwmass": "agy-dag",
    "mulw": "agy-dag",
    "meth": "agy-dag",
    "dag": "agy-dag",
    "ulw-loop": "agy-goal-loop",
    "ulwloop": "agy-goal-loop",
    "ulwplan": "ulw-plan",
    "ulwexecute": "ulw-execute",
    "ulw-exec": "ulw-execute",
    "ulwexec": "ulw-execute",
    "ulwresearch": "ulw-research",
    "hyper-plan": "hyperplan",
    "team": "teammode",
    "team-mode": "teammode",
    "teamwork-mode": "teammode",
    "reviewwork": "review-work",
    "visualqa": "visual-qa",
    "webreader": "web-reader",
    "computer": "computer-use",
    "omo-relay": "omo-relay-native",
    "omorelay": "omo-relay-native",
    "bunshin": "omo-relay-native",
    "remote": "omo-relay-native",
    "hc": "hc-orchestration",
    "herdr": "hc-orchestration",
    "herdr-core": "hc-orchestration",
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


def _render_skill_block(match: SkillMatch, inline_budget_left: int) -> Tuple[str, int]:
    body_bytes = len(match.body.encode("utf-8", errors="replace"))
    if body_bytes <= INLINE_SKILL_MAX_BYTES and body_bytes <= inline_budget_left:
        return (
            f"[omo-native skill-mount] Mounted `{match.name}` ({match.tier}: `{match.path}`):\n\n{match.body.strip()}",
            body_bytes,
        )
    snippet = match.body[:POINTER_PREVIEW_CHARS].rstrip()
    last_nl = snippet.rfind("\n")
    if last_nl > 200:
        snippet = snippet[:last_nl]
    msg = (
        f"[omo-native skill-mount] Progressive mount for `{match.name}` ({match.tier}, {body_bytes}B):\n"
        f"- Read full instructions via `read_file(Path=\"{match.path}\")` before executing.\n"
        f"- Summary preview:\n{snippet}"
    )
    return msg, 0


def _attach_native_substrate(
    skill_name: str, mounted: Dict[str, str], budget_left: int, cwd: Optional[str] = None
) -> Tuple[List[str], int]:
    """Attach paired Antigravity native harness directive and co-mount builtin skill(s)."""
    builtin_roots = (BUILTIN_SKILLS_DIR, BUILTIN_SKILLS_DIRS[1])
    sub = native_substrate.get_substrate(skill_name)
    if sub is None:
        return [], budget_left
    out: List[str] = []
    note = native_substrate.format_attachment_note(skill_name, builtin_roots, cwd=cwd)
    if note:
        out.append(note)
    for bname in sub.builtin_skills:
        bmatch = _lookup_skill("builtin", bname, [])
        if bmatch is None:
            continue
        mkey = f"builtin:{bname}"
        if mounted.get(mkey) == bmatch.sha16:
            continue
        mounted[mkey] = bmatch.sha16
        rendered, spent = _render_skill_block(bmatch, budget_left)
        budget_left -= spent
        out.append(rendered)
    return out, budget_left


def resolve_skill_mounts(req: MountRequest) -> Tuple[Optional[str], Dict[str, str]]:
    """Resolve `/<skill>` & `$<skill>` tokens with Pre-FS ToS guards, budget limits, and native substrate auto-attachment."""
    mounted = {} if req.compacted else dict(req.mounted)
    tokens = _extract_tokens(req.last_input)
    if not tokens:
        return None, mounted

    blocks: List[str] = []
    need_compat_header = False
    budget_left = TURN_INLINE_BUDGET_BYTES
    processed = 0
    first_root = req.roots[0] if req.roots else None

    for ns, name in tokens:
        if processed >= MAX_SKILLS_PER_TURN:
            break
        if omo_config.is_skill_disabled(name, cwd=first_root):
            blocks.append(
                f"[omo-native skill-disabled] `/{name}` is unavailable: the `{name}` skill is disabled by `disabled_skills` / `enabled_skills` in `omo.jsonc`."
            )
            processed += 1
            continue
        redirect = _policy_redirect(name, req.roots)
        if redirect is not None:
            notice, fallback_match = redirect
            blocks.append(notice)
            if fallback_match and mounted.get(fallback_match.name) != fallback_match.sha16:
                mounted[fallback_match.name] = fallback_match.sha16
                rendered, spent = _render_skill_block(fallback_match, budget_left)
                budget_left -= spent
                blocks.append(rendered)
            processed += 1
            continue

        match = _lookup_skill(ns, name, req.roots)
        if match is None:
            sub_blocks, budget_left = _attach_native_substrate(name, mounted, budget_left, cwd=first_root)
            if sub_blocks:
                blocks.extend(sub_blocks)
                processed += 1
            continue
        if mounted.get(match.name) == match.sha16:
            blocks.append(f"[omo-native skill-mount] `{match.name}` already mounted in this session (`{match.path}`).")
            processed += 1
            continue
        mounted[match.name] = match.sha16
        if match.tier != "builtin":
            sub_blocks, budget_left = _attach_native_substrate(match.name, mounted, budget_left, cwd=first_root)
            blocks.extend(sub_blocks)
        rendered, spent = _render_skill_block(match, budget_left)
        budget_left -= spent
        blocks.append(rendered)
        if match.name in ("git", "git-master"):
            gm_dir = omo_config_audit.format_git_master_directives(cwd=first_root)
            if gm_dir:
                blocks.append(gm_dir)
        if match.tier == "omo-bundle" and match.name != "browser":
            need_compat_header = True
        processed += 1

    if not blocks:
        return None, mounted
    if need_compat_header:
        blocks.insert(0, OMO_COMPAT_DELTA)
    return "\n\n".join(blocks), mounted
