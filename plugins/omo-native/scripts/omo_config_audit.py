#!/usr/bin/env python3
"""Startup `omo.jsonc` diagnostics (`config-startup`) and `git-master-attribution` directives."""
from __future__ import annotations

import json
import os
import re
from typing import Final, List, Optional

import omo_config

CURATED_AGENT_KEYS: Final[frozenset[str]] = frozenset({
    "explore",
    "librarian",
    "plan-consultant",
    "plan-reviewer",
    "omo-native-code-reviewer",
    "omo-native-qa-executor",
    "omo-native-gate-reviewer",
    "omo-senpi-code-reviewer",
    "omo-senpi-qa-executor",
    "omo-senpi-gate-reviewer",
    "gate-reviewer",
    "qa-executor",
    "dream",
    "reflection",
    "facts",
    "kibitzer",
    "multimodal-looker",
})
RETIRED_MODEL_PROFILES: Final[frozenset[str]] = frozenset({"recommended"})
CO_AUTHOR_TRAILER: Final[str] = "Co-authored-by: sisyphus-dev-ai <sisyphus-dev-ai@users.noreply.github.com>"
ENV_PAIR_RE: Final[re.Pattern[str]] = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")


def _parse_env_prefix(prefix: str) -> List[str]:
    pairs: List[str] = []
    for tok in prefix.strip().split():
        m = ENV_PAIR_RE.match(tok)
        if m:
            pairs.append(f"{m.group(1)}={m.group(2)}")
    return pairs


def get_git_master_settings(path: Optional[str] = None, cwd: Optional[str] = None) -> dict[str, object]:  # noqa: OBJECT_OK
    """Return normalized `git_master` attribution and env-prefix settings from `omo.jsonc`."""
    cfg, _ = omo_config.load_omo_config(path=path, cwd=cwd)
    g = cfg.get("git_master") if isinstance(cfg.get("git_master"), dict) else {}
    inc = bool(g["include_co_authored_by"]) if isinstance(g.get("include_co_authored_by"), bool) else False
    cf = g.get("commit_footer")
    footer: Optional[str] = (
        "Ultraworked with [omo](https://github.com/code-yeongyu/oh-my-openagent)" if cf is True
        else (cf.strip() if isinstance(cf, str) and cf.strip() else None)
    )
    env_p = g.get("git_env_prefix")
    return {"include_co_authored_by": inc, "commit_footer": footer, "git_env_prefix": env_p.strip() if isinstance(env_p, str) else ""}


def format_git_master_directives(cwd: Optional[str] = None, path: Optional[str] = None) -> Optional[str]:
    """Build `<git_env_prefix>` / `<commit_attribution>` blocks from `omo.jsonc` `git_master`."""
    if omo_config.is_hook_disabled("git-master-attribution", path=path, cwd=cwd):
        return None
    gm = get_git_master_settings(path=path, cwd=cwd)
    inc = bool(gm.get("include_co_authored_by"))
    footer = gm.get("commit_footer")
    footer_s = footer if isinstance(footer, str) and footer.strip() else None
    env_p = str(gm.get("git_env_prefix") or "").strip()

    blocks: List[str] = []
    if env_p:
        pairs = _parse_env_prefix(env_p)
        env_note = f" ({', '.join(pairs)})" if pairs else ""
        blocks.append(
            f"<git_env_prefix>\nRun git with `{env_p}`{env_note} in its environment for the user's git hooks: "
            f"`{env_p} git ...`.\n</git_env_prefix>"
        )
    if footer_s or inc:
        parts = [f"{env_p} git" if env_p else "git"]
        if inc:
            parts.append("-c trailer.ifexists=addIfDifferent")
        parts.append('commit -m "{Commit Message}"')
        if footer_s:
            parts.append(f'-m "{footer_s}"')
        if inc:
            parts.append(f'--trailer "{CO_AUTHOR_TRAILER}"')
        cmd_ex = " ".join(parts)
        if inc:
            body = (
                f"Every commit you create carries `{CO_AUTHOR_TRAILER}` exactly once"
                + (f" and ends its body with {footer_s}" if footer_s else "")
                + f": `{cmd_ex}`. After a squash, amend once with a fresh `-m` so one copy remains."
            )
        else:
            body = f"Every commit you create ends its body with {footer_s} and carries no Co-authored-by trailer: `{cmd_ex}`."
        blocks.append(f"<commit_attribution>\n{body}\n</commit_attribution>")
    return "\n\n".join(blocks) if blocks else None


def _validate_prompt_append(agent_name: str, val: object, cwd: Optional[str]) -> Optional[str]:  # noqa: OBJECT_OK
    if not isinstance(val, str) or not val.strip().startswith("file://"):
        return None
    raw_ref = val.strip()[7:]
    if not raw_ref:
        return f'agents."{agent_name}".prompt_append has an empty file:// URI'
    base_roots = [os.path.join(os.path.expanduser("~"), ".omo"), os.path.join(os.path.expanduser("~"), ".senpi")]
    if cwd and os.path.isdir(cwd):
        base_roots.insert(0, os.path.abspath(cwd))
    real_roots = [os.path.realpath(r) for r in base_roots]
    cands = [raw_ref] if os.path.isabs(raw_ref) else [os.path.join(r, raw_ref) for r in base_roots]
    for cand in cands:
        if os.path.isfile(cand):
            rp = os.path.realpath(cand)
            if any(rp == rr or rp.startswith(rr + os.sep) for rr in real_roots):
                return None
            return f'agents."{agent_name}".prompt_append file:// resolves outside allowed config/project directories: {val.strip()}'
    return f'agents."{agent_name}".prompt_append file:// target could not be resolved: {val.strip()}'


def audit_startup_config(cwd: Optional[str] = None, path: Optional[str] = None) -> List[str]:
    """Inspect global + project `omo.jsonc` for OmO `config-startup` diagnostics."""
    cfg, warn = omo_config.load_omo_config(path=path, cwd=cwd)
    issues: List[str] = []
    if warn:
        issues.append(f"configuration parse error: {warn}")

    cats = cfg.get("categories")
    agents = cfg.get("agents")
    agents_map = agents if isinstance(agents, dict) else {}
    known_agents = set(CURATED_AGENT_KEYS) | set(str(k) for k in agents_map.keys())
    if isinstance(cats, dict):
        for key, val in sorted(cats.items()):
            if key in known_agents:
                agent_entry = agents_map.get(key)
                has_agent_models = isinstance(agent_entry, dict) and (
                    agent_entry.get("model") is not None or agent_entry.get("models") is not None
                )
                if not has_agent_models:
                    models_val = val.get("models") if isinstance(val, dict) else None
                    if models_val is None and isinstance(val, dict) and val.get("model") is not None:
                        models_val = [val.get("model")]
                    hint = json.dumps(models_val, ensure_ascii=False) if models_val is not None else "[...]"
                    issues.append(
                        f'categories."{key}" is not read for subagent spawns; move to `"agents": {{"{key}": {{"models": {hint}}}}}`'
                    )

    prof = cfg.get("model_profile")
    custom_profs = cfg.get("model_profiles")
    if isinstance(prof, str) and prof.strip().lower() in RETIRED_MODEL_PROFILES:
        if not (isinstance(custom_profs, dict) and prof.strip() in custom_profs):
            issues.append(
                f'model_profile "{prof.strip()}" is retired; defaulting to Daily Normal. Remove it from omo.jsonc to silence this.'
            )

    for list_key in ("disabled_hooks", "disabled_skills", "enabled_skills", "exclude_models"):
        raw_val = cfg.get(list_key)
        if raw_val is not None and not isinstance(raw_val, list):
            issues.append(f"`{list_key}` in omo.jsonc must be a JSON array, got {type(raw_val).__name__}")
    for aname, aentry in sorted(agents_map.items()):
        if isinstance(aentry, dict) and aentry.get("prompt_append") is not None:
            pa_err = _validate_prompt_append(str(aname), aentry.get("prompt_append"), cwd)
            if pa_err:
                issues.append(pa_err)
    return issues


def format_startup_config_notice(cwd: Optional[str] = None, path: Optional[str] = None) -> Optional[str]:
    """Render `[omo-native config-startup]` warning message for `SessionStart`, or `None`."""
    if omo_config.is_hook_disabled("config-startup", path=path, cwd=cwd):
        return None
    issues = audit_startup_config(cwd=cwd, path=path)
    if not issues:
        return None
    lines = "\n".join(f"- {item}" for item in issues[:8])
    return f"[omo-native config-startup] Detected `omo.jsonc` configuration issue(s):\n{lines}"


def validate_plan_markdown(conv_id: str, target: str) -> None:
    """Validate `.omo/plans/*.md` heading, checkboxes, and verification criteria."""
    import hook_state

    tag = f"planfmt_{hook_state.path_hash16(target)}"
    try:
        with open(target, "r", encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return
    issues: List[str] = []
    if not re.search(r"^#\s+.+", text, re.MULTILINE):
        issues.append("missing top-level `# Title` heading")
    if "- [ ]" not in text and "- [x]" not in text:
        issues.append("missing `- [ ]` task checkboxes")
    if not re.search(r"(?:Verification|Acceptance|Success\s+[Cc]riteria|검증)", text, re.IGNORECASE):
        issues.append("missing verification/success criteria section")
    if issues:
        hook_state.queue_advisory(conv_id, tag, f"[omo-native plan-validator] `{os.path.basename(target)}`: {'; '.join(issues)}.")
    else:
        hook_state.clear_advisories_for_tag(conv_id, tag)


def is_git_skill_path(target_path: str) -> bool:
    """Return True when `target_path` points to a `git` skill's `SKILL.md`."""
    norm = os.path.normpath(target_path).replace("\\", "/")
    parts = norm.split("/")
    return len(parts) >= 2 and parts[-1] == "SKILL.md" and parts[-2].lower() in ("git", "git-master")


def format_active_contract_reminder(roots: List[str], conv_id: str, cwd: Optional[str] = None) -> Optional[str]:
    """Emit mid-flight `<omo-senpi-ulw-execute>` or `<omo-senpi-ulw-loop>` anchor on follow-up user turns."""
    if not roots or not conv_id:
        return None
    import hook_stop
    import omo_state_resume as resume

    if not omo_config.is_hook_disabled("boulder-driver", cwd=cwd) and not omo_config.is_hook_disabled("ulw-execute-continuation", cwd=cwd):
        for root in roots:
            bp = os.path.join(root, ".omo", "boulder.json")
            if not os.path.isfile(bp):
                continue
            boulder = resume.load_hook_state(bp)
            work = hook_stop._matched_boulder_work(boulder, conv_id) if boulder else None
            status = str(work.get("status") or "").strip().lower() if work else ""
            if work and status not in hook_stop.DONE_STATUSES:
                plan_ref = str(work.get("active_plan") or work.get("activePlan") or work.get("plan_path") or "")
                return (
                    "<omo-senpi-ulw-execute>\n"
                    f"An active ulw-execute work plan (`{plan_ref or '.omo/boulder.json'}`) is bound to this session (`{conv_id}`).\n"
                    "Read `.omo/boulder.json`, the active plan file, and `.omo/ulw-execute/ledger.jsonl` as the source of truth; "
                    "continue evidence-bound execution until every top-level checkbox is `- [x]`.\n"
                    "</omo-senpi-ulw-execute>"
                )
    if not omo_config.is_hook_disabled("goal-driver", cwd=cwd) and not omo_config.is_hook_disabled("ulw-loop", cwd=cwd):
        safe_sid = resume.safe_name(conv_id)
        for root in roots:
            gp = os.path.join(root, ".omo", "ulw-loop", safe_sid, "goals.json")
            if not os.path.isfile(gp):
                continue
            doc = resume.load_hook_state(gp)
            if not doc or str(doc.get("driverStatus") or "").strip().lower() in hook_stop.LOOP_STOP_STATUSES:
                continue
            agg = doc.get("aggregateCompletion")
            if isinstance(agg, dict) and str(agg.get("status") or "").strip().lower() == "complete":
                continue
            return (
                "<omo-senpi-ulw-loop>\n"
                f"An active ulw-loop run is present under `.omo/ulw-loop/{safe_sid}/`.\n"
                "Inspect `goals.json` / `ulw_loop.py status` and continue evidence-bound execution until complete or safely checkpointed.\n"
                "</omo-senpi-ulw-loop>"
            )
    return None
