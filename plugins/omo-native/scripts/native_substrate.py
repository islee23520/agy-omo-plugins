#!/usr/bin/env python3
"""Canonical mapping attaching OmO skills to Antigravity (`agy`) native skills & harnesses."""
from __future__ import annotations

import os
from typing import Dict, Final, List, NamedTuple, Optional, Tuple

HOME: Final[str] = os.path.expanduser("~")
BUILTIN_ROOTS: Tuple[str, ...] = (
    os.path.join(HOME, ".gemini", "antigravity-cli", "builtin", "skills"),
    os.path.join(HOME, ".gemini", "antigravity-cli", "builtin", "contrib", "skills"),
)


class NativeSubstrate(NamedTuple):
    native_harness: str
    builtin_skills: Tuple[str, ...]
    directive: str


NATIVE_SUBSTRATE_MAP: Final[Dict[str, NativeSubstrate]] = {
    "teammode": NativeSubstrate(
        'native `teamwork` (`invoke_subagent(TypeName="teamwork")`) + native `swarm` board (`@verifier`) + default `hc` lanes',
        ("native_swarm_coordination", "swarm_pane"),
        'Attach to Antigravity\'s native team harness first: dispatch `invoke_subagent(TypeName="teamwork")` for multi-milestone/repo-scale adversarial teams or use the native `swarm` tool + live board (`native_swarm_coordination`) for broad parallel slices; default worker/reviewer execution to interactive `hc` Codex/Claude child lanes (`omo-native_agents`) alongside OmO cognitive tiering and ONE `gate-reviewer`.',
    ),
    "agy-dag": NativeSubstrate(
        "native `run_workflow` (`/run-workflow`) + `schedule` / `/automation` + default `hc` lanes",
        ("run-workflow",),
        "Attach to Antigravity's native `run_workflow` harness (`run-workflow` builtin skill) and layer `DagCache` (`dag_store.py`) fingerprint resume + default `hc` child-lane routing (`omo-native_agents`) on top.",
    ),
    "agy-goal-loop": NativeSubstrate(
        "native `/goal` continuation + native `teamwork`/`swarm`/`run_workflow` + default `hc` lanes",
        ("native_swarm_coordination", "run-workflow"),
        "Attach to Antigravity's native `/goal` loop and native `teamwork`/`swarm`/`run_workflow` primitives; default delegated work to `hc` child lanes (`omo-native_agents`) and layer durable `.omo/ulw-loop/` checkpointing (`ulw_loop.py`), `Stop` continuation, and `claim-receipt` on top.",
    ),
    "ultrawork": NativeSubstrate(
        "native `/goal` continuation + native `teamwork`/`swarm`/`run_workflow` + default `hc` lanes",
        ("native_swarm_coordination", "run-workflow"),
        "Run on top of Antigravity's native `/goal` + `teamwork`/`swarm`/`run_workflow` harness; default delegated tasks to interactive `hc` child lanes (`omo-native_agents`) and layer OmO `ultrawork` discipline, durable `.omo/ulw-loop/` goals (`ulw_loop.py`), and `claim-receipt` on top.",
    ),
    "ulw-cheat": NativeSubstrate(
        "native `/goal` + `/plan` + `swarm` + `run_workflow` + `hc` interactive lanes",
        ("native_swarm_coordination", "run-workflow"),
        "Run the modular core-philosophy `ulwcheat` (마법프롬트) workflow: load `ulw-cheat/SKILL.md` and selectively read its `references/` playbooks matching the task & provided references, driving 1:1 ideal-state/gap closure, native `/goal` + `agy-omo loop`, fine-grained parallel `quick` lanes, and real-surface QA.",
    ),
    "ulw-plan": NativeSubstrate(
        "native `/plan` (`Implementation Plan` artifact, `exit_plan_mode`) + native `/grill-me` (`ask_question`)",
        (),
        "Attach planning to Antigravity's native `/plan` & `/grill-me` harness (codebase-first discovery, one-at-a-time `ask_question` with `(Recommended)`, reviewable Plan artifact) and layer `plan-consultant`/`plan-reviewer` (`pro`/Claude Opus) + `.omo/plans/` Boulder tracking on top.",
    ),
    "ulw-execute": NativeSubstrate(
        'native `swarm` board / `run_workflow` + `Workspace="branch"|"share"` + default `hc` lanes + `update_steps`',
        ("native_swarm_coordination", "run-workflow"),
        "Attach parallel plan execution to Antigravity's native `swarm` board or `run_workflow` DAG (isolated `share`/`branch` workspaces) with interactive `hc` child lanes (`omo-native_agents`) as default workers, and layer `.omo/boulder.json` + `omo_ledger.py` evidence receipts on top.",
    ),
    "hyperplan": NativeSubstrate(
        "native `swarm` board (cross-critique) + native `/plan` artifact + `hc` lanes",
        ("native_swarm_coordination",),
        'Attach adversarial cross-critique to Antigravity\'s native `swarm` board (or `hc` Codex/Claude lanes / parallel `invoke_subagent`) and formalize surviving decisions via native Plan artifact + `plan-consultant` (`Model="pro"`) handoff.',
    ),
    "ulw-research": NativeSubstrate(
        "built-in `research` subagent + native `swarm` / `run_workflow` fan-out + `hc` lanes",
        ("native_swarm_coordination",),
        "Attach broad investigation tracks to Antigravity's built-in `research` subagent and native `swarm` board / `hc` Codex+Claude child-lane fan-out; layer OmO claim-graph gating and `web-reader` on top.",
    ),
    "frontend": NativeSubstrate(
        "native `generative_ui` (App HTML widgets) + `/browser` + `document_deliverables`",
        ("generative_ui", "document_deliverables"),
        "Attach interactive HTML widgets in Antigravity App to native `generative_ui` and Office/PDF outputs to `document_deliverables`; pair with `omo-native_visualize` for offline CLI lint/preview.",
    ),
    "visualize": NativeSubstrate(
        "native `generative_ui` (App HTML widgets) + CLI `/diff` + `omo-native_visualize` MCP",
        ("generative_ui",),
        "Attach interactive App visuals to native `generative_ui` and pair with `omo-native_visualize` (`visualize_lint`/`render`/`open`) + `palace_diff_render.py` for offline CLI HTML views.",
    ),
    "coding-agent-sessions": NativeSubstrate(
        "native `conversations` API (`ConversationService`) + `omo-native_sessions` MCP",
        ("conversations",),
        "Attach live local Antigravity conversation lifecycle ops to native `conversations` and pair with `omo-native_sessions` MCP for cross-harness transcript search/read.",
    ),
    "debugging": NativeSubstrate(
        "native `/boost` multi-round challenge/verify pipeline + `hc` `ultrabrain`/`deep-high` lanes",
        (),
        "Attach hard root-cause debugging to Antigravity's native `/boost` challenge-and-verify paradigm and default delegated diagnostic/fix tracks to interactive `hc` child lanes (`omo-native_agents`), layering hypothesis-driven debugging + locking regression tests on top.",
    ),
    "refactor": NativeSubstrate(
        "native `swarm` (disjoint slices + `@verifier`) / `teamwork` + default `hc` lanes + CLI `/diff`",
        ("native_swarm_coordination",),
        "Attach multi-file refactors to Antigravity's native `swarm` board (or native `teamwork` for repo-scale migrations) and CLI `/diff`; default worker/reviewer execution to interactive `hc` child lanes (`omo-native_agents`) with clean decomposition and single-gate verification.",
    ),
    "init-deep": NativeSubstrate(
        "native `run_workflow` fan-out + native `agy-customizations` (`AGENTS.md` hierarchy)",
        ("run-workflow", "agy-customizations"),
        "Attach hierarchical `AGENTS.md` generation to native `run_workflow` + `agy-customizations` discovery rules and layer OmO `init-deep` conventions + `DagCache` on top.",
    ),
    "browser": NativeSubstrate(
        "native `/browser` (App built-in / CLI Chrome DevTools MCP) + `omo-bundle_bsk` / `omowright`",
        (),
        "Use native `/browser` freely for DevTools traces, Lighthouse, and quick checks; pair with attached `omo-bundle_bsk` (`focused: false`, `bsk_assist` human handoff) and `omowright_run.mjs` for signed-in Chrome tabs (no cloak/CAPTCHA bypass).",
    ),
    "visual-qa": NativeSubstrate(
        "native `/browser` (DevTools) + `omo-bundle_bsk` / `omowright` + `multimodal-looker`",
        (),
        "Pair native `/browser` DevTools screenshots/traces with attached `omo-bundle_bsk` (`focused: false`, `bsk_assist`), `omowright_run.mjs`, `omo-native_computer`, and `multimodal-looker`.",
    ),
    "review-work": NativeSubstrate(
        "native CLI `/diff` & `/browser` manual QA + single `gate-reviewer` / `hc` reviewer lane (`pro`)",
        (),
        "Verify changes on the real surface using native `/diff`, `/browser` (or `omo-bundle_bsk`), and live commands first, then launch ONE skeptical `gate-reviewer` (or `codex-reviewer`/`claude-reviewer` `hc` lane).",
    ),
    "data-scientist": NativeSubstrate(
        "native `run_command` + `document_deliverables` (for `.xlsx`/`.pdf` outputs)",
        ("document_deliverables",),
        "Pair DuckDB/Polars scripts with native `document_deliverables` whenever producing spreadsheets (`.xlsx`) or PDFs.",
    ),
    "fap": NativeSubstrate(
        "native `omo-native_fap` MCP + `agy-omo fap` + `hc` mesh (`fap.device(...)`)",
        (),
        "Run structured background threads locally or across connected Doriterm/`hc` mesh machines through `omo-native_fap` MCP, `agy-omo fap <cmd>`, or `agy-omo fap eval` backed by `sisyphuslabs/fap-drivers` (`islee23520/fap` spec).",
    ),
}


def get_substrate(skill_name: str) -> Optional[NativeSubstrate]:
    """Return the native Antigravity harness/skill substrate for an OmO skill, if any."""
    return NATIVE_SUBSTRATE_MAP.get((skill_name or "").strip().lower())


def resolve_builtin_skill_path(builtin_name: str, builtin_roots: Optional[Tuple[str, ...]] = None) -> Optional[str]:
    """Locate a live Antigravity builtin `SKILL.md` across `builtin/skills` and `builtin/contrib/skills`."""
    roots = BUILTIN_ROOTS if builtin_roots is None else builtin_roots
    for base in roots:
        cand = os.path.join(base, builtin_name, "SKILL.md")
        if os.path.isfile(cand):
            return cand
    return None


def format_attachment_note(skill_name: str, builtin_roots: Optional[Tuple[str, ...]] = None) -> Optional[str]:
    """Render a concise `[omo-native native-attach]` directive linking live builtin skill paths."""
    sub = get_substrate(skill_name)
    if sub is None:
        return None
    paths: List[str] = []
    for bname in sub.builtin_skills:
        p = resolve_builtin_skill_path(bname, builtin_roots)
        if p:
            paths.append(f"`{bname}` (`{p}`)")
    lines = [
        f"[omo-native native-attach] `{skill_name}` runs ON TOP OF Antigravity's native substrate ({sub.native_harness}):",
        f"- {sub.directive}",
    ]
    if paths:
        lines.append("- Attached native builtin skill(s) (read via `read_file` before executing): " + ", ".join(paths))
    return "\n".join(lines)
