#!/usr/bin/env python3
"""Deterministic OmO -> Antigravity (`agy`) Skill Compiler with 24 KB splitting."""
from __future__ import annotations

import re
from typing import Dict, Final, List, Optional, Tuple

ADAPTER_VERSION: Final[str] = "2.5.0"
STAMP_PREFIX: Final[str] = "<!-- agy-omo-adapter:"
MAX_SKILL_FILE_BYTES: Final[int] = 22800

ORCHESTRATION_SKILLS: Final[frozenset[str]] = frozenset({
    "ultrawork",
    "ulw-plan",
    "ulw-execute",
    "ulw-loop",
    "mass-ulw",
    "hyperplan",
    "ulw-research",
    "review-work",
    "refactor",
    "remove-ai-slops",
    "visual-qa",
    "init-deep",
})

SKILL_BINDINGS: Final[Dict[str, str]] = {
    "ultrawork": "`agentToolkit` -> complements native `/goal` via `agy-omo loop` (`ulw_loop.py`) + `update_steps` + `omo-native` Stop hook.",
    "ulw-loop": "`agentToolkit`/`OMO_AGENT_TOOLKIT_SDK_ROOT` -> complements native `/goal` via `agy-omo loop` (`create-goals`, `checkpoint`, `record-evidence`, `stop`).",
    "ulw-execute": "`.omo/boulder.json` / `.omo/ulw-execute/ledger.jsonl` -> `agy-omo ledger` + `update_steps` + native `swarm`/`run_workflow` or `Workspace=\"branch\"`.",
    "ulw-plan": "Complement native `/plan` & `/grill-me` (`ask_question`) with `plan-consultant`/`plan-reviewer` and `.omo/plans/` -> `.omo/boulder.json` via `agy-omo ledger`.",
    "hyperplan": "Run adversarial cross-critique via native `swarm` or parallel `invoke_subagent(..., Workspace=\"inherit\")` and hand off Phase 6 to `invoke_subagent(TypeName=\"plan-consultant\", Model=\"pro\")`.",
    "debugging": "Complement native `/boost` with hypothesis-driven debugging, `ultrabrain`/`deep-high`, and locking regression tests.",
    "init-deep": "Fan out directory discovery/writing with `run_workflow` / parallel `invoke_subagent` + `agy-omo dag` (`dag_store.py`, `agy-dag` skill).",
    "github": "ALWAYS use the short CLI `agy-omo gh <subcommand>` (wraps OmO's typed `github/scripts/cli.ts`, e.g. `agy-omo gh pr checks --repo o/n --number 123`, `--pick`, `--json`, `--<field>-file`). Never inline long `bun -e 'const { client } = await import(\"/.../omo-ai/...\")'` commands — for multi-step SDK scripts use `agy-omo gh eval <<'EOF'` (pre-injects `client`, `surface`, `createClient`); `tool.monitor` -> `manage_task`/`schedule`.",
    "visual-qa": "Pair native `/browser` (DevTools traces/screenshots) with `omo-bundle_bsk` (`focused: false`, `bsk_assist`) + `agy-omo browser eval` (`connectPipe`); Desktop -> `omo-native_computer`; Media -> `multimodal-looker`.",
    "review-work": "Run manual surface QA first (native `/browser` / `omo-bundle_bsk` / `agy-omo browser` / CLI), then spawn ONE `gate-reviewer` (`Model=\"pro\"`).",
    "coding-agent-sessions": "Query cross-harness transcripts via `omo-native_sessions` MCP or `agy-omo sessions` alongside native `conversations` API for live `agy` threads.",
    "ast-grep": "Use `omo-bundle_ast-grep` MCP (`search`, `rewrite`, `scan`) directly.",
    "lsp-setup": "Use `omo-native_lsp` MCP (`status`, `diagnostics`, `goto_definition`, `find_references`, `symbols`, `rename`, `format`, `install_decision`).",
    "data-scientist": "Run DuckDB/Polars scripts via `agy-omo query` or scoped scripts under `scripts/`.",
    "frontend": "Pair native `generative_ui` (Antigravity App widgets) with `omo-native_visualize` (`visualize_lint`, `visualize_render`, `visualize_open`) for offline CLI/HTML previews.",
}

NATIVE_SUBSTRATE_HEADERS: Final[Dict[str, str]] = {
    "ultrawork": "Attach to native `/goal` + `teamwork`/`swarm`/`run_workflow` (`~/.gemini/antigravity-cli/builtin/skills/native_swarm_coordination/SKILL.md` & `run-workflow/SKILL.md`) first, then layer OmO durable goals & verification on top.",
    "ulw-loop": "Attach to native `/goal` continuation first, then layer `.omo/ulw-loop/` durable checkpoints (`ulw_loop.py`) + `Stop` hook on top.",
    "ulw-plan": "Attach to native `/plan` (`Implementation Plan` artifact, `exit_plan_mode`) & `/grill-me` (`ask_question`) first, then layer `plan-consultant`/`plan-reviewer` + `.omo/plans/` Boulder state on top.",
    "ulw-execute": "Attach parallel plan execution to native `swarm` (`~/.gemini/antigravity-cli/builtin/skills/native_swarm_coordination/SKILL.md`) or `run_workflow` (`run-workflow/SKILL.md`) with isolated workspaces first, then layer `.omo/boulder.json` + `omo_ledger.py`.",
    "hyperplan": "Attach adversarial cross-critique to native `swarm` (`~/.gemini/antigravity-cli/builtin/skills/native_swarm_coordination/SKILL.md`) + native Plan artifact first, then hand off Phase 6 to `plan-consultant` (`pro`).",
    "ulw-research": "Attach multi-track discovery to built-in `research` + native `swarm` (`~/.gemini/antigravity-cli/builtin/skills/native_swarm_coordination/SKILL.md`) first, then layer OmO claim-graph gating & `web-reader`.",
    "refactor": "Attach multi-file refactors to native `swarm` (`~/.gemini/antigravity-cli/builtin/skills/native_swarm_coordination/SKILL.md`) / `teamwork` + CLI `/diff` first, then layer OmO decomposition & gate verification.",
    "init-deep": "Attach directory fan-out to native `run_workflow` (`~/.gemini/antigravity-cli/builtin/skills/run-workflow/SKILL.md`) & `agy-customizations` (`agy-customizations/SKILL.md`) first, then layer OmO `init-deep` conventions + `DagCache`.",
    "frontend": "Attach App HTML widgets to native `generative_ui` (`~/.gemini/antigravity-cli/builtin/skills/generative_ui/SKILL.md`) & Office/PDF outputs to `document_deliverables` (`builtin/contrib/skills/document_deliverables/SKILL.md`) first, pairing `omo-native_visualize` for CLI offline previews.",
    "coding-agent-sessions": "Attach local Antigravity conversation lifecycle ops to native `conversations` (`~/.gemini/antigravity-cli/builtin/skills/conversations/SKILL.md`) first, pairing `omo-native_sessions` MCP for cross-harness transcripts.",
    "debugging": "Attach hard root-cause debugging to native `/boost` challenge/verify workflow (or `ultrabrain`/`deep-high`) first, layering OmO hypothesis-driven debugging & regression tests on top.",
    "visual-qa": "Attach browser QA to native `/browser` (DevTools traces/screenshots) first, pairing `omo-bundle_bsk` (`focused: false`, `bsk_assist`), `omowright_run.mjs`, `omo-native_computer`, and `multimodal-looker`.",
    "review-work": "Attach manual verification to native CLI `/diff` & `/browser` (or `omo-bundle_bsk`) first, then spawn ONE skeptical `gate-reviewer` (`Model=\"pro\"`).",
    "data-scientist": "Attach Office/PDF outputs (`.xlsx`, `.pdf`) to native `document_deliverables` (`~/.gemini/antigravity-cli/builtin/contrib/skills/document_deliverables/SKILL.md`) alongside DuckDB/Polars scripts.",
}

CLOAK_CALL_RE: Final[re.Pattern[str]] = re.compile(r"connectCloakProfile\s*\([^)]*\)")
CLOAK_IDENT_RE: Final[re.Pattern[str]] = re.compile(r"\bconnectCloakProfile\b")


def split_frontmatter(raw_md: str) -> Tuple[str, str]:
    """Split optional leading YAML frontmatter (`--- ... ---`) from markdown body."""
    cleaned = raw_md.lstrip("\ufeff")
    if not cleaned.startswith("---\n") and not cleaned.startswith("---\r\n"):
        return "", cleaned
    norm = cleaned.replace("\r\n", "\n")
    end = norm.find("\n---\n", 4)
    if end == -1:
        return "", cleaned
    fm = norm[: end + 5]
    body = norm[end + 5 :].lstrip("\n")
    return fm, body


def sanitize_policy_text(text: str) -> Tuple[str, bool]:
    """Replace prohibited cloak API references with safe `connectBrowserSkill` guidance."""
    changed = False
    out = text
    if CLOAK_CALL_RE.search(out):
        out = CLOAK_CALL_RE.sub(
            'connectBrowserSkill({ focused: false }) /* [policy-override: no cloak/WAF bypass; use bsk_assist on gates] */',
            out,
        )
        changed = True
    if CLOAK_IDENT_RE.search(out):
        out = CLOAK_IDENT_RE.sub("connectBrowserSkill /* [policy-override: no cloak bypass] */", out)
        changed = True
    if "extract_cookies.py" in out:
        out = out.replace("extract_cookies.py", "[blocked-by-policy: no cookie extraction]")
        changed = True
    return out, changed


def build_adapter_block(skill_name: str, omo_version: str, sanitized_cloak: bool) -> str:
    """Render concise Antigravity native orchestration header for a compiled skill."""
    lines: List[str] = [
        f"{STAMP_PREFIX} v{ADAPTER_VERSION} omo={omo_version or 'unknown'} skill={skill_name} -->",
        "",
        "## Antigravity (`agy`) Native Harness & Skill Attachment",
    ]
    substrate = NATIVE_SUBSTRATE_HEADERS.get(skill_name)
    if substrate:
        lines.append(f"- **Native Substrate (Attach First)**: {substrate}")
    if sanitized_cloak:
        lines.append(
            "- **ToS Override**: Do NOT call Cloak/CAPTCHA bypasses or extract browser cookies; use `omo-bundle_bsk` (`focused: false`) + `bsk_assist` human handoff (or `web-reader` for public pages)."
        )
    if skill_name in ORCHESTRATION_SKILLS:
        lines.append(
            "- **AGY-Native-First & Selective `hc` Tiering**: Keep orchestration on native `agy` (`Orchestrator (Neon)` planner + `Helium` executor default); prefer native `invoke_subagent` / `teamwork` / `swarm` / `run_workflow` for default categories per `[omo-native dispatch]`, and use persistent interactive `hc` child lanes (`omo-native_agents` `run`/`hc_launch`, never `-p`/`codex exec`) only for configured cross-model, remote, or `hc-cross-harness` routes. Escalate `Model=\"pro\"` (`Carbon`) only for deep reasoning/review (`ultrabrain`, `architect`, `deep-high`, `gate-reviewer`, `plan-*`, `artistry`, `visual-engineering`); use `inherit` (`Neon`) for everyday impl and `flash`/`flash_lite` (`Hydrogen`) for QA/discovery."
        )
        lines.append(
            "- **Senpi -> AGY Native + Selective `hc` Harness**: `task(...)` -> follow effective `[omo-native dispatch]` (`invoke_subagent(..., Workspace=\"branch\"|\"share\"|\"inherit\")` under `agy-native-first`, or `omo-native_agents` `run`/`hc_launch` for external/remote routes); `team_create` -> native `teamwork` (`invoke_subagent(TypeName=\"teamwork\")`), native `swarm` board (`swarm` + `@verifier`), or parallel `invoke_subagent` + selective `hc` lanes; `task_send` -> `send_message`; `task_cancel` -> `manage_subagents`; `todo` -> `update_steps`; `ask_user_question`/`request_user_input` -> `ask_question` (`/grill-me`); `tool.monitor` -> `manage_task`/`schedule`/`automation`; `eval` -> `run_command`/`run_workflow`; `omo-senpi-*` -> `omo-native-*`."
        )
    binding = SKILL_BINDINGS.get(skill_name)
    if binding:
        lines.append(f"- **Skill Binding**: {binding}")
    elif skill_name not in ORCHESTRATION_SKILLS:
        lines.append(
            "- **Native Tools**: Use `read_file`, `edit_file`, `write_file`, `run_command`, `omo-native_lsp`, `omo-bundle_ast-grep`, and `omo-bundle_omo-memory`."
        )
    return "\n".join(lines)


def _utf8_slice_lines(text: str, max_bytes: int) -> Tuple[str, str]:
    kept_lines: List[str] = []
    rest_lines: List[str] = []
    used = 0
    overflowed = False
    for line in text.splitlines(keepends=True):
        lb = len(line.encode("utf-8"))
        if not overflowed and (used + lb <= max_bytes or not kept_lines):
            kept_lines.append(line)
            used += lb
        else:
            overflowed = True
            rest_lines.append(line)
    return "".join(kept_lines).rstrip(), "".join(rest_lines).lstrip()


def _split_oversized_body(skill_name: str, header: str, body: str) -> Tuple[str, Optional[str]]:
    candidate = f"{header}\n\n{body}".rstrip() + "\n"
    if len(candidate.encode("utf-8")) <= MAX_SKILL_FILE_BYTES:
        return candidate, None

    reserve_pointer = 1200
    budget = max(4000, MAX_SKILL_FILE_BYTES - len(header.encode("utf-8")) - reserve_pointer)
    parts = re.split(r"(?=^##\s+)", body, flags=re.MULTILINE)

    kept_parts: List[str] = []
    overflow_parts: List[str] = []
    used = 0
    for idx, part in enumerate(parts):
        pb = len(part.encode("utf-8"))
        if idx == 0 and pb > budget:
            head_chunk, tail_chunk = _utf8_slice_lines(part, budget)
            kept_parts.append(head_chunk)
            if tail_chunk:
                overflow_parts.append(tail_chunk)
            used = len(head_chunk.encode("utf-8"))
        elif not overflow_parts and used + pb <= budget:
            kept_parts.append(part)
            used += pb
        else:
            overflow_parts.append(part)

    kept_text = "".join(kept_parts).rstrip()
    overflow_text = "".join(overflow_parts).lstrip()
    if not overflow_text:
        kept_text, overflow_text = _utf8_slice_lines(body, budget)

    headings = [m.group(1).strip() for m in re.finditer(r"^##\s+(.+)$", overflow_text, re.MULTILINE)][:12]
    toc_lines = [f"- {h}" for h in headings] if headings else ["- Detailed continuation sections"]
    pointer = (
        "\n\n## Extended Reference (`references/extended-guide.md`)\n"
        "Detailed checklists and extended sections were moved to [`references/extended-guide.md`](references/extended-guide.md) "
        "to stay under Antigravity's 24 KB `SKILL.md` budget. Read it via `read_file` before running those phases:\n"
        + "\n".join(toc_lines)
        + "\n"
    )
    final_md = f"{header}\n\n{kept_text}{pointer}"
    if len(final_md.encode("utf-8")) > MAX_SKILL_FILE_BYTES:
        tight_budget = max(2000, MAX_SKILL_FILE_BYTES - len(header.encode("utf-8")) - len(pointer.encode("utf-8")) - 128)
        kept_text, extra = _utf8_slice_lines(kept_text, tight_budget)
        if extra:
            overflow_text = f"{extra}\n\n{overflow_text}".strip()
        final_md = f"{header}\n\n{kept_text}{pointer}"

    ext_md = f"# {skill_name} — Extended Reference\n\n{overflow_text.rstrip()}\n"
    return final_md, ext_md


def compile_skill_markdown(
    skill_name: str, raw_md: str, omo_version: str = ""
) -> Tuple[str, Optional[str]]:
    """Compile upstream `SKILL.md` into `(compiled_skill_md, optional_extended_guide_md)`."""
    fm, body = split_frontmatter(raw_md)
    sanitized_body, changed = sanitize_policy_text(body)
    adapter = build_adapter_block(skill_name, omo_version, changed)
    header = f"{fm}\n{adapter}".strip() if fm else adapter
    return _split_oversized_body(skill_name, header, sanitized_body)


def has_valid_adapter_stamp(text: str, expected_version: str = ADAPTER_VERSION) -> bool:
    """Return True if compiled `SKILL.md` carries the expected adapter version stamp."""
    return f"{STAMP_PREFIX} v{expected_version} " in (text or "")
