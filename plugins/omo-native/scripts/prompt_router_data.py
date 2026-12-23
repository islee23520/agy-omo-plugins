#!/usr/bin/env python3
"""Static `omo.dev`-compatible trigger patterns, prompt sanitizer, and slash routes."""
from __future__ import annotations

import os
import re
from typing import Final, List

IS_WIN: Final[bool] = os.name == "nt"

BL: Final[str] = r"(?<![A-Za-z0-9가-힣_-])(?<![A-Za-z0-9가-힣_.-][/\\])"
# Allow optional Korean postposition after English trigger words (e.g., `massulw로`, `ulw를`)
# while blocking identifier/path continuations (`method`, `my_ulw_var`, `foo/ulw/bar`).
BR: Final[str] = r"(?:(?:으로|로|을|를|은|는|이|가|와|과|도|만)(?![가-힣A-Za-z0-9_/-])|(?![A-Za-z0-9가-힣_/-]))"

_MASS_CORE: Final[str] = r"(?:mass[\s_-]*ulw|ulw[\s_-]*mass|mulw|meth)"
_ULW_OR_MASS: Final[str] = rf"(?:{_MASS_CORE}|ulw)"

# Prompt sanitizer matching `omo.js` (`Qfe` + `Xfe`): ignores code blocks, inline code,
# blockquotes, quoted strings, URLs, and explicit negation clauses (`don't use ulw`, `no massulw`).
_FENCE_RE: Final[re.Pattern[str]] = re.compile(r"^ {0,3}(`{3,}|~{3,})[^\n]*(?:\n|$)", re.MULTILINE)
_INLINE_CODE_RE: Final[re.Pattern[str]] = re.compile(r"(?<!`)(`+)(?!`)[\s\S]*?(?<!`)\1(?!`)")
_BLOCKQUOTE_RE: Final[re.Pattern[str]] = re.compile(r"^ {0,3}>[^\n]*", re.MULTILINE)
_DQUOTE_RE: Final[re.Pattern[str]] = re.compile(r'"[^"\n]*"|\u201C[^\u201D\n]*\u201D')
_SQUOTE_RE: Final[re.Pattern[str]] = re.compile(r"(?<![\w'])'[^'\n]{1,200}'(?![\w])|\u2018[^\u2019\n]{1,200}\u2019")
_URL_RE: Final[re.Pattern[str]] = re.compile(r"(?<![a-z0-9+.-])[a-z][a-z0-9+.-]*://[^\s<>\"'`]+", re.IGNORECASE)
_NEG_VERB_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:do\s+not|don['\u2019]t|dont|never)\s+(?:load|use|run|invoke|start|trigger|arm|enable)"
    r"\b[^.;:!?\n]*?(?=[.;:!?\n]|\s(?:but|then|instead|however)\b|\s[\u2014\u2013-]\s|$)",
    re.IGNORECASE,
)
_NEG_KW_CORE: Final[str] = r"(?:(?:mass[\s_-]?)?(?:ultrawork|ulw)(?:[\s_-]?(?:loop|plan|research|exec(?:ute)?|mass))?|mulw|meth)\b"
_NEG_KW_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:avoid(?:ing)?|skip(?:ping)?|without|instead\s+of|no|not|never|do\s+not|don['\u2019]t|dont)\s+"
    rf"(?:(?:using|use\s+of|the|an?)\s+)?{_NEG_KW_CORE}"
    rf"(?:(?:\s*,\s*{_NEG_KW_CORE})*\s*,?\s*(?:or|and|nor|/)\s*{_NEG_KW_CORE})?",
    re.IGNORECASE,
)


def _blank(match: re.Match[str]) -> str:
    return re.sub(r"[^\r\n]", "\0", match.group(0))


def sanitize_prompt_for_triggers(text: str) -> str:
    """Strip code spans, quotes, URLs, and negation clauses before trigger matching."""
    out = text
    pos = 0
    while True:
        m = _FENCE_RE.search(out, pos)
        if m is None:
            break
        fence = m.group(1)
        close_re = re.compile(rf"^ {{0,3}}{re.escape(fence[0])}{{{len(fence)},}}[ \t]*\r?$", re.MULTILINE)
        cm = close_re.search(out, m.end())
        end = cm.end() if cm is not None else len(out)
        segment = out[m.start():end]
        out = out[:m.start()] + re.sub(r"[^\r\n]", "\0", segment) + out[end:]
        pos = end
    for pat in (_INLINE_CODE_RE, _BLOCKQUOTE_RE, _DQUOTE_RE, _SQUOTE_RE, _URL_RE, _NEG_VERB_RE, _NEG_KW_RE):
        out = pat.sub(_blank, out)
    return out


ULW_RE: Final[re.Pattern[str]] = re.compile(rf"{BL}(?:ultrawork|ulw){BR}", re.IGNORECASE)
MASS_ULW_RE: Final[re.Pattern[str]] = re.compile(rf"{BL}{_MASS_CORE}{BR}", re.IGNORECASE)
ULW_CHEAT_RE: Final[re.Pattern[str]] = re.compile(rf"(?:{BL}ulw[\s_-]*cheat{BR}|{BL}마법\s*프롬(?:프)?트{BR})", re.IGNORECASE)
ULW_LOOP_RE: Final[re.Pattern[str]] = re.compile(rf"{BL}{_ULW_OR_MASS}[\s_-]*loop{BR}", re.IGNORECASE)
ULW_PLAN_RE: Final[re.Pattern[str]] = re.compile(rf"{BL}{_ULW_OR_MASS}[\s_-]*plan{BR}", re.IGNORECASE)
ULW_EXEC_RE: Final[re.Pattern[str]] = re.compile(rf"{BL}{_ULW_OR_MASS}[\s_-]*exec(?:ute)?{BR}", re.IGNORECASE)
ULW_RESEARCH_RE: Final[re.Pattern[str]] = re.compile(rf"{BL}{_ULW_OR_MASS}[\s_-]*research{BR}", re.IGNORECASE)


def strip_compound_ulw(cleaned: str) -> str:
    """Blank compound `ulw-*` / `mass-ulw` spans so bare `ULW_RE` does not double-fire."""
    out = cleaned
    for pat in (ULW_CHEAT_RE, ULW_RESEARCH_RE, ULW_PLAN_RE, ULW_EXEC_RE, ULW_LOOP_RE, MASS_ULW_RE):
        out = pat.sub(_blank, out)
    return out
HYPERPLAN_RE: Final[re.Pattern[str]] = re.compile(rf"{BL}hyper[\s_-]*plan{BR}", re.IGNORECASE)
TEAMMODE_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:{BL}team[\s_-]*mode{BR}|{BL}teamwork[\s_-]*mode{BR}|{BL}팀\s*모드{BR}|{BL}팀워크(?:\s*모드)?{BR})",
    re.IGNORECASE,
)
REVIEW_WORK_RE: Final[re.Pattern[str]] = re.compile(rf"{BL}review[\s_-]*work{BR}", re.IGNORECASE)
VISUAL_QA_RE: Final[re.Pattern[str]] = re.compile(rf"{BL}visual[\s_-]*qa{BR}", re.IGNORECASE)
WEB_READER_RE: Final[re.Pattern[str]] = re.compile(rf"{BL}web[\s_-]*reader{BR}", re.IGNORECASE)
MEMORY_PALACE_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:{BL}memory[\s_-]*palace{BR}|{BL}메모리\s*팰리스{BR})", re.IGNORECASE
)
ULTIMATE_BROWSER_RE: Final[re.Pattern[str]] = re.compile(
    rf"{BL}ultimate[\s_-]*brows(?:er|ing){BR}", re.IGNORECASE
)
BROWSER_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:{BL}(?:omowright|browser[\s_-]*skill|bsk){BR}|{BL}(?:오모라이트|브라우저\s*스킬){BR})", re.IGNORECASE
)
OMO_RELAY_RE: Final[re.Pattern[str]] = re.compile(
    rf"{BL}(?:omo[\s_-]*relay|bunshin|machine[\s_-]*mesh|"
    r"(?:my|our)\s+fleets?(?=\s*(?:$|[,.;:!?)]|(?:and|or|now|then|today|please|is|are|up|down|via|with|from|to|on|in|for)\b))|"
    r"fleet[\s-]+(?:machines?|devices?|hosts?(?!\s+(?:a|an|the)\b)|nodes?|box(?:es)?)|"
    rf"(?:my|our)\s+other\s+(?:machines?|devices?|computers?|hosts?|boxes)(?!\s+learning)){BR}",
    re.IGNORECASE,
)
VISUALIZE_RE: Final[re.Pattern[str]] = re.compile(
    rf"{BL}(?:visualize|show_html_page|desktop_html_preview){BR}", re.IGNORECASE
)
CROSS_AGENT_RE: Final[re.Pattern[str]] = re.compile(
    rf"(?:{BL}(?:cross[\s_-]*agent|hc[\s_-]*orchestration|herdr[\s_-]*core|doriterm|codex-worker|codex-reviewer|claude-worker|claude-architect|claude-reviewer|codex|claude){BR}"
    rf"|{BL}(?:코덱스|클로드){BR})",
    re.IGNORECASE,
)
NATURAL_PLAN_INTENT_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:\b(?:make|write|create|draw|draft|build)\s+(?:me\s+)?(?:a|an|the)?\s*(?:work|implementation|action)?\s*plan\b"
    r"|\bplan\b[^.!?\n]{0,40}\bbefore\s+(?:you\s+)?(?:cod(?:e|ing)|implement|start|work)"
    r"|\bbefore\s+(?:you\s+)?(?:cod(?:e|ing)|implement|start)\b[^.!?\n]{0,40}\bplan\b"
    r"|\bplan\s+(?:it|this|that|the\s+work)\s+(?:out\s+)?first\b"
    r"|계획(?:서)?(?:부터|을|를|\s)*\s*(?:먼저\s*)?(?:세워|세우|짜|작성해|수립해)"
    r"|(?:먼저|우선)\s*계획(?:서)?(?:을|를)?\s*(?:세워|세우|짜|작성해|수립해))",
    re.IGNORECASE,
)

SLASH_CMD_RE: Final[re.Pattern[str]] = re.compile(r"^\s*/(?:skill:)?([a-z][a-z0-9-]{1,40})(?:\s+(.*))?$", re.IGNORECASE)

HIGHLIGHT_SLASH: Final[frozenset[str]] = frozenset({
    "dream", "reflect", "facts", "kibitzer", "palace", "memory", "remember", "memfs", "memory-repository",
    "memory-doctor", "recompile", "sleeptime", "people", "agreements", "side-panel-diff", "dag", "doctor",
    "remote", "hc", "team", "teamwork", "swarm", "boost", "goal", "plan", "grill-me", "sl", "quota-bar", "pipeline", "orchestrator", "orch", "report-issue",
})
KEYWORD_TTL_SECONDS: Final[int] = 1800


def py_cmd(script_name: str, args: str = "") -> str:
    """Format an OS-appropriate isolated UTF-8 Python invocation for an `omo-native` script."""
    suffix = f" {args}" if args else ""
    if IS_WIN:
        return f'python -X utf8 -I "%USERPROFILE%\\.gemini\\config\\plugins\\omo-native\\scripts\\{script_name}"{suffix}'
    return f"python3 -X utf8 -I ~/.gemini/config/plugins/omo-native/scripts/{script_name}{suffix}"


SLASH_COMMAND_ROUTES: Final[dict[str, str]] = {
    "memory": "Inspect committed memfs (`omo_memory_status`, `omo_memory_read`, `omo_memory_search`), or run subcommands via `omo_memory_admin` / `agy-omo memory` (`adopt`, `doctor [--fix] [--json]`, `unlock <lock> [--force]`).",
    "remember": "Call `omo-bundle_omo-memory` `omo_memory_record_fact` or `omo_memory` to commit durable facts (never secrets).",
    "memfs": "Manage git-backed memfs (`status|init|sync|repair|reset|backup|restore|diff|tokens`) via `omo_memory` / `omo_memory_admin` or `agy-omo memory memfs ...`.",
    "memory-repository": "Manage memfs remote mirror (`status|set <url>|unset|push`) via `omo_memory_admin(action='repo_*')` or `agy-omo memory repo ...`.",
    "memory-doctor": "Run deterministic memory health checks (repo, locks, tokens, projection, wikilinks, skill frontmatter) via `omo_memory_admin(action='doctor')` or `agy-omo memory doctor [--fix] [--json]`.",
    "recompile": "Bust OmO's memfs projection cache via `omo_memory_admin(action='recompile')` (or `agy-omo memory recompile`) so the next turn recompiles from HEAD.",
    "people": "Inspect or update people graph notes via `omo-bundle_omo-memory` (`omo_memory_people`, `omo_memory_record_fact`).",
    "agreements": "Manage `system/agreements.md` (`list | add [--project] <text> | ack <id> | drop <id>`) via `omo_memory(command='agreements', ...)` or `agy-omo memory agreements ...`.",
    "init": "Initialize memfs (`omo_memory(command='init')`) or project `AGENTS.md` (`init-deep` skill).",
    "dream": "Call `omo_memory_prepare_run(persona='dream', ...)` (supporting `--recent N`, `--conversation <ids>`, `--to <doc>`, `focus`), then `invoke_subagent(TypeName='dream')` passing `personaContext`.",
    "reflect": "Call `omo_memory_prepare_run(persona='reflection', ...)` (supporting `--recent N`, `--conversation <ids>`, `focus`), then `invoke_subagent(TypeName='reflection')` passing `personaContext`.",
    "sleeptime": "Show resolved sleeptime settings (`reflection`, `dream`, `nudge`, `facts`, `recall`, `projection`) via `omo_memory_admin(action='sleeptime')` or `agy-omo memory sleeptime`.",
    "facts": "Show facts ledger & inventory via `omo_memory_admin(action='facts_status')` / `agy-omo memory facts`, or run `omo_memory_prepare_run(persona='facts')` -> `invoke_subagent(TypeName='facts')` for `/facts retry`.",
    "kibitzer": "Call `omo_memory_prepare_run(persona='kibitzer')`, then `invoke_subagent(TypeName='kibitzer')` passing `personaContext` (strictly read-only).",
    "search": "Complement native `/codesearch` with memfs (`omo_memory_search`), past transcripts (`omo-native_sessions` `sessions_search`), and structural AST (`omo-bundle_ast-grep`).",
    "doctor": "Run `agy-omo doctor`, `agy-omo sync --check`, and `agy-omo memory doctor` to diagnose OmO Native adapters, memory repo, and fleet health.",
    "give-me-tips": "Explain any Antigravity or OmO feature/tip from live plugin scripts and settings (`give-me-tips` skill).",
    "onboarding": "Guide workspace setup: `agy-omo status`, memfs init, `init-deep`, `/sl`, and `hc` fleet sync (`onboarding` skill).",
    "tasks": "Complement native `/tasks` with `manage_task(Action='list')`, `manage_subagents(Action='list')`, and `.omo/` ledgers via `agy-omo ledger`.",
    "task-kill": "Terminate background tasks/subagents via `manage_task(Action='kill', ...)` or `manage_subagents(Action='kill', ...)`.",
    "dag": "Inspect or run dependency DAGs via native `run_workflow` + `agy-omo dag` (`agy-dag` skill).",
    "computer": "Drive desktop automation/capture via `omo-native_computer` MCP (`computer-use` skill; stop path is user-only).",
    "hc": "Interactive `hc` orchestration for configured external or cross-machine lanes (honoring `agy-native-first` vs `hc-cross-harness`): call `omo-native_agents` (`discover`, `route`, `run`, `hc_launch`, `hc_wait`, `hc_send`, `hc_kill`) or `omo-native_relay` (`relay_list_machines`, `relay_shell`, `relay_fanout`) — see `hc-orchestration` skill.",
    "team": 'Run `teammode` ON TOP OF Antigravity\'s native team harness: dispatch `invoke_subagent(TypeName="teamwork")` for multi-milestone/repo-scale adversarial teams, native `swarm` board (`@verifier`) for parallel slices, or interactive `hc` child lanes (`omo-native_agents`) + ONE `gate-reviewer`.',
    "remote": "List/run across connected `hc` fleet machines via `omo-native_relay` MCP (`relay_list_machines`, `relay_shell`, `relay_fanout`).",
    "palace": "Render self-contained HTML Memory Palace via `agy-omo palace --mode palace --open` (uses `omo-native_visualize` lint/open).",
    "side-panel-diff": "Complement native CLI `/diff` with a self-contained HTML diff viewer via `agy-omo palace --mode diff --open` (uses `omo-native_visualize` lint/open).",
    "feedback": "For local plugin diagnostics, run `agy-omo doctor` and inspect logs under `~/.gemini/antigravity-cli/log/` (native Antigravity `/feedback` panel remains unobstructed).",
    "bug": "Run `agy-omo doctor`, collect reproducible surface logs under `~/.gemini/antigravity-cli/log/`, and file via `agy-omo report-issue --with-doctor` so GoNow dispatches fixes to the maintainer session.",
    "report-issue": "File a sanitized, deduplicated `agy-omo-plugins` bug report to `islee23520/agy-omo-plugins` via `agy-omo report-issue --title ... --component ... --summary ... --with-doctor` (auto-relays via `hc` when local GitHub auth is absent; GoNow dispatches to the maintainer session for fix & fleet redeploy).",
    "sl": "Configure live statusline, pipeline graph, and smooth animation (`mode` `bars`/`compact`/`detail`/`off`, `window` `weekly`/`all`/`5h`, `pipeline` `flow`/`graph`/`compact`/`tree`/`off`, `anim` `smooth`/`minimal`/`off`, `focus <dag:node|clear>`, `dash`, `web [--live] [--open]`, `title <on|off>`, `refresh`, `set <k=v>`, `toggle` `state`/`vcs`/`topology`/`pipeline`/`anim`/providers, and `sync --fleet`): if args were given, run `agy-omo statusline <args>` via `run_command`; otherwise offer an interactive `ask_question` picker and apply via `agy-omo statusline ...`.",
    "quota-bar": "Configure live statusline quota bar & pipeline layout (`mode`, `window` `weekly`/`all`/`5h`, `pipeline` `flow`/`graph`/`compact`/`tree`/`off`, `anim` `smooth`/`minimal`/`off`, `focus`, `dash`, `web`, `title`, `refresh`, `bar_width`, `set <k=v>`, toggles, and `sync --fleet`): run `agy-omo statusline <args>` if specified, or ask via `ask_question` and update `statusline-prefs.json` live via `agy-omo statusline`.",
    "pipeline": "Inspect or style the statusline workflow/DAG pipeline graph (`agy-omo statusline pipeline <flow|graph|compact|tree|off>`, `agy-omo statusline focus <target|clear>`, `agy-omo statusline dash graph`, or `agy-omo statusline web --live --open`).",
    "orchestrator": "Configure Antigravity 2-phase Orchestrator (Planner + Executor), OmO Model Matching presets (`omo-guide`, `claude-pure`, `carbon-heavy`, `daily-normal`, `neon-pure`), routing strategy, and hc fleet sync: run `agy-omo orch <args>` or present an interactive `ask_question` selector.",
    "orch": "Configure Antigravity 2-phase Orchestrator (Planner + Executor), OmO Model Matching presets (`omo-guide`, `claude-pure`, `carbon-heavy`, `daily-normal`, `neon-pure`), routing strategy, and hc fleet sync: run `agy-omo orch <args>` or present an interactive `ask_question` selector.",
}

NATIVE_AGY_ENHANCEMENT_ROUTES: Final[dict[str, str]] = {
    "teamwork": "Native Antigravity `/teamwork` harness active — keep Sentinel/Project Orchestrator/Critic/Challenger/Auditor native; enhance with OmO real-surface evidence checks, `.omo/` ledger continuity if present, and optional auxiliary Codex/Claude audit.",
    "swarm": "Native Antigravity `/swarm` harness active — coordinate named workers & `@verifier` on the live board (`native_swarm_coordination`), enhanced with OmO file-ownership isolation, real-surface verification, and optional cross-model checks.",
    "goal": "Native Antigravity `/goal` harness active — complement autonomous continuation with OmO real-surface evidence (`claim-receipt`) and optional `.omo/ulw-loop/` durable checkpointing (`agy-omo loop`) when restart/compaction resume is valuable.",
    "plan": "Native Antigravity `/plan` harness active — complement Implementation Plan artifacts with OmO `plan-consultant`/`plan-reviewer` (`pro`/Claude Opus) critique and `.omo/plans/` + `agy-omo ledger` Boulder tracking if executing via `ulw-execute`.",
    "grill-me": "Native Antigravity `/grill-me` interview active — explore code first (`research`/`explore`), ask one sharp `ask_question` at a time with `(Recommended)`, and surface hidden architectural risks (`plan-consultant`).",
    "boost": "Native Antigravity `/boost` deep reasoning active — complement multi-round challenge/verify workers with OmO hypothesis-driven `debugging` discipline and locking regression tests.",
    "run-workflow": "Native Antigravity `/run-workflow` active — complement dynamic Python workflows with OmO `DagCache` (`agy-omo dag`) fingerprint resume and OmO category `type_name` routing (`agy-dag` skill).",
    "browser": "Native Antigravity `/browser` subagent active — use built-in browser / Chrome DevTools MCP freely, and pair with `omo-bundle_bsk` (`focused: false`, `bsk_assist` human handoff) or `agy-omo browser` when attached signed-in Chrome tabs or cooperation sync are needed (no cloak/CAPTCHA bypass).",
}

NATIVE_AGY_SLASH_COMMANDS: Final[frozenset[str]] = frozenset({
    "add-dir", "agents", "agy-customizations", "antigravity-guide", "artifact", "automation",
    "boost", "branch", "browser", "btw", "changelog", "clear", "codesearch", "compact", "config",
    "context", "conversation", "copy", "credits", "cs", "diff", "effort", "exit", "fork",
    "generative_ui", "goal", "grill-me", "help", "hooks", "keybindings", "learn", "logout", "mcp",
    "model", "new", "permissions", "plan", "plugin", "plugins", "quit", "quota", "record",
    "reload", "remote-control", "rename", "resume", "rewind", "run-workflow", "schedule",
    "settings", "skills", "statusline", "swarm", "switch", "teamwork", "title", "undo", "usage",
    "voice",
})

ROUTED_SLASH_NAMES: Final[frozenset[str]] = frozenset(SLASH_COMMAND_ROUTES.keys()) | NATIVE_AGY_SLASH_COMMANDS
ALL_ROUTED_COMMANDS: Final[frozenset[str]] = frozenset(SLASH_COMMAND_ROUTES.keys()) | frozenset(NATIVE_AGY_ENHANCEMENT_ROUTES.keys())
_INLINE_SLASH_GROUP_RE: Final[re.Pattern[str]] = re.compile(
    r"(?:^|(?<=[\s(\[{,;:!?]))((?:/(?:skill:)?[a-z][a-z0-9-]{1,40})+)(?=$|[\s)\]},.;:!?가-힣])",
    re.IGNORECASE,
)


def extract_routed_slash_commands(text: str) -> List[str]:
    """Extract leading, trailing, or glued known slash commands (e.g. `/boost`, `fix /boost/boost`) safely."""
    if not text or not text.strip():
        return []
    found: List[str] = []
    cmd_m = SLASH_CMD_RE.match(text)
    if cmd_m:
        lead = cmd_m.group(1).lower()
        if lead in ALL_ROUTED_COMMANDS:
            found.append(lead)
    cleaned = sanitize_prompt_for_triggers(text)
    for m in _INLINE_SLASH_GROUP_RE.finditer(cleaned):
        raw_parts = [p for p in m.group(1).split("/") if p]
        norm_parts = [p[6:].lower() if p.lower().startswith("skill:") else p.lower() for p in raw_parts]
        # Require EVERY segment in a slash chain to be a known routed command so Unix paths (`/tmp/memory`) never match.
        if norm_parts and all(p in ALL_ROUTED_COMMANDS for p in norm_parts):
            for name in norm_parts:
                if name not in found:
                    found.append(name)
    return found
