"""v4.1.0 static customization token budget & permanent DO-NOT-TAKE (KILL) CI guards."""
from __future__ import annotations

import ast
import json
import re
import sys
from pathlib import Path
from typing import Dict, Final, List, Tuple

REPO_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
NATIVE_ROOT: Final[Path] = REPO_ROOT / "plugins" / "omo-native"
BUNDLE_ROOT: Final[Path] = REPO_ROOT / "plugins" / "omo-bundle"
NATIVE_SCRIPTS: Final[Path] = NATIVE_ROOT / "scripts"
BUNDLE_SCRIPTS: Final[Path] = BUNDLE_ROOT / "scripts"
STATUSLINE_DIR: Final[Path] = REPO_ROOT / "statusline"
for _p in (str(NATIVE_SCRIPTS), str(BUNDLE_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agent_frontmatter  # noqa: E402
import doctor  # noqa: E402
import fabric_subsystems  # noqa: E402
import install_profile  # noqa: E402
import prompt_router  # noqa: E402
import skill_resolver  # noqa: E402

MAX_NATIVE_RULES_BYTES: Final[int] = 7_500
MAX_BUNDLE_RULES_BYTES: Final[int] = 1_600
MAX_SKILL_DESC_CHARS: Final[int] = 160
MAX_AGENT_DESC_CHARS: Final[int] = 180
MAX_STATIC_BUDGET_CHARS: Final[int] = 42_000  # 10,500 est. tokens hard CI cap
TARGET_STATIC_BUDGET_TOKENS: Final[int] = 9_500
EST_PATH_OVERHEAD_PER_ITEM: Final[int] = 75

REQUIRED_NATIVE_RULE_TOKENS: Final[Tuple[str, ...]] = (
    '"artifactReviewPolicy": "always-proceed"',
    "RequestFeedback: false",
    "ask_question",
    "12 MCP servers",
    "claim-receipt",
    "SubagentModelTierGuard",
    "omo-hybrid",
    "quota_balance",
    "disabled_harnesses",
    "ultimate-browser",
    "Co-Authored-By",
    ".omo/",
    "doom-loop",
    "post-edit-syntax",
    "edit-recovery",
)

CLOUD_ONLY_CLIENT_TOKENS: Final[Tuple[str, ...]] = (
    "omo-device-account",
    "omo-device-service",
    "omo-memory-sync",
    "omo-telemetry-otlp",
    "omo-telemetry-posthog",
    "omo-telemetry-recovery",
    "omo-feedback",
    "omo-wake",
    "omo-onboarding-scan",
)

BYPASS_EXEC_PATTERNS: Final[Tuple[Tuple[str, re.Pattern[str]], ...]] = (
    ("stealth_bypass_flag", re.compile(r"--(?:cloak|stealth|bypass-captcha|solve-captcha|evade-waf)\b", re.IGNORECASE)),
    ("captcha_solver_api", re.compile(r"\b(?:2captcha|anticaptcha|capsolver|turnstile_solver|hcaptcha_solver)\b", re.IGNORECASE)),
    ("browser_cookie_dump", re.compile(r"\b(?:browser_cookie3|rookiepy|steal_cookies|dump_chrome_cookies)\b", re.IGNORECASE)),
)


def _extract_frontmatter_and_description(md_path: Path) -> Tuple[str, str]:
    raw = md_path.read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", raw, re.DOTALL)
    assert m is not None, f"Missing YAML frontmatter in {md_path}"
    fm = m.group(1)
    lines = fm.splitlines()
    for idx, line in enumerate(lines):
        if not line.startswith("description:"):
            continue
        val = line[len("description:") :].strip()
        if val in (">-", ">", "|", "|-"):
            parts: List[str] = []
            for sub in lines[idx + 1 :]:
                if sub.startswith(("  ", "\t")):
                    parts.append(sub.strip())
                elif sub.strip() == "":
                    parts.append("")
                else:
                    break
            return fm, " ".join(p for p in parts if p)
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ('"', "'"):
            try:
                decoded = json.loads(val) if val[0] == '"' else val[1:-1]
                return fm, str(decoded)
            except ValueError:
                return fm, val[1:-1]
        return fm, val
    raise AssertionError(f"Missing description: field in {md_path}")


def test_static_customization_token_budget_and_rule_invariants() -> None:
    native_rules_path = NATIVE_ROOT / "rules" / "AGENTS.md"
    bundle_rules_path = BUNDLE_ROOT / "rules" / "AGENTS.md"
    native_bytes = native_rules_path.stat().st_size
    bundle_bytes = bundle_rules_path.stat().st_size
    assert native_bytes <= MAX_NATIVE_RULES_BYTES, (
        f"omo-native/rules/AGENTS.md is {native_bytes} B > {MAX_NATIVE_RULES_BYTES} B"
    )
    assert bundle_bytes <= MAX_BUNDLE_RULES_BYTES, (
        f"omo-bundle/rules/AGENTS.md is {bundle_bytes} B > {MAX_BUNDLE_RULES_BYTES} B"
    )

    native_rules_text = native_rules_path.read_text(encoding="utf-8")
    bundle_rules_text = bundle_rules_path.read_text(encoding="utf-8")
    for tok in REQUIRED_NATIVE_RULE_TOKENS:
        assert tok in native_rules_text, f"Missing required operational invariant {tok!r} in omo-native/rules/AGENTS.md"
    for tok in ("omo-bundle_bsk", "focused: false", "bsk_assist", "omo-bundle_ast-grep", "omo-bundle_omo-memory", "Co-Authored-By"):
        assert tok in bundle_rules_text, f"Missing required bundle invariant {tok!r} in omo-bundle/rules/AGENTS.md"

    native_skills = sorted((NATIVE_ROOT / "skills").glob("*/SKILL.md"))
    bundle_skills = sorted((BUNDLE_ROOT / "skills").glob("*/SKILL.md"))
    agents = sorted((NATIVE_ROOT / "agents").glob("*.md"))
    assert len(native_skills) == 40
    assert len(bundle_skills) == 23
    assert len(agents) == 31

    skill_violations: List[str] = []
    skill_fm_chars = 0
    for sk in (*native_skills, *bundle_skills):
        fm, desc = _extract_frontmatter_and_description(sk)
        skill_fm_chars += len(fm)
        if not desc or len(desc) > MAX_SKILL_DESC_CHARS:
            skill_violations.append(f"{sk.relative_to(REPO_ROOT)}: len={len(desc)} > {MAX_SKILL_DESC_CHARS}")
    assert not skill_violations, "Skill description budget violations:\n" + "\n".join(skill_violations)

    agent_violations: List[str] = []
    agent_fm_chars = 0
    for ag in agents:
        fm, desc = _extract_frontmatter_and_description(ag)
        agent_fm_chars += len(fm)
        if not desc or len(desc) > MAX_AGENT_DESC_CHARS:
            agent_violations.append(f"{ag.relative_to(REPO_ROOT)}: len={len(desc)} > {MAX_AGENT_DESC_CHARS}")
    assert not agent_violations, "Agent description budget violations:\n" + "\n".join(agent_violations)

    raw_total_chars = len(native_rules_text) + len(bundle_rules_text) + skill_fm_chars + agent_fm_chars
    total_with_paths_chars = raw_total_chars + (len(native_skills) + len(bundle_skills) + len(agents)) * EST_PATH_OVERHEAD_PER_ITEM
    est_tokens_raw = raw_total_chars // 4
    est_tokens_with_paths = total_with_paths_chars // 4
    assert total_with_paths_chars <= MAX_STATIC_BUDGET_CHARS, (
        f"Combined static customization budget {total_with_paths_chars} chars (~{est_tokens_with_paths} tok) "
        f"exceeds hard CI cap {MAX_STATIC_BUDGET_CHARS} chars ({MAX_STATIC_BUDGET_CHARS // 4} tok)"
    )
    assert est_tokens_with_paths <= TARGET_STATIC_BUDGET_TOKENS, (
        f"Combined static customization budget ~{est_tokens_with_paths} tok (raw ~{est_tokens_raw} tok) "
        f"exceeds v4.1 target <= {TARGET_STATIC_BUDGET_TOKENS} tok"
    )


def test_do_not_take_kill_guards() -> None:
    # 1. Zero Hashline tool registration, MCP server, or agent tool
    for cfg_path in (NATIVE_ROOT / "mcp_config.json", BUNDLE_ROOT / "mcp_config.json"):
        raw = cfg_path.read_text(encoding="utf-8")
        data = json.loads(raw)
        servers = data.get("mcpServers") or {}
        assert isinstance(servers, dict)
        for name, spec in servers.items():
            low_name = name.lower()
            spec_str = json.dumps(spec).lower()
            assert "hashline" not in low_name and "hashline" not in spec_str, f"Forbidden Hashline MCP in {cfg_path}: {name}"
            # 2. Zero Exa paid MCP
            assert low_name != "exa" and "exa.ai" not in spec_str and "mcp-exa" not in spec_str, (
                f"Forbidden Exa paid MCP in {cfg_path}: {name}"
            )
    for py_path in (*NATIVE_SCRIPTS.glob("*.py"), *BUNDLE_SCRIPTS.glob("*.py")):
        low = py_path.read_text(encoding="utf-8", errors="ignore").lower()
        assert "hashline" not in low, f"Forbidden Hashline reference in {py_path.relative_to(REPO_ROOT)}"
        assert "exa.ai" not in low, f"Forbidden Exa endpoint in {py_path.relative_to(REPO_ROOT)}"

    # 3. Zero mainAgent: true in any agent card or plugin.json
    for manifest in (NATIVE_ROOT / "plugin.json", BUNDLE_ROOT / "plugin.json"):
        mdata = json.loads(manifest.read_text(encoding="utf-8"))
        assert mdata.get("mainAgent") is not True, f"Forbidden mainAgent: true in {manifest}"
    for ag in sorted((NATIVE_ROOT / "agents").glob("*.md")):
        fm, _body = agent_frontmatter.parse_agent_markdown(ag.read_text(encoding="utf-8"))
        assert fm.get("mainAgent") is not True, f"Forbidden mainAgent: true in {ag.name}"
        tools = fm.get("tools") or []
        assert all("hashline" not in str(t).lower() for t in tools), f"Forbidden hashline tool in {ag.name}"

    # 4. Zero WAF/CAPTCHA bypass or cookie-dump execution; ultimate-browser stays redirected
    for py_path in (*NATIVE_SCRIPTS.glob("*.py"), *BUNDLE_SCRIPTS.glob("*.py")):
        text = py_path.read_text(encoding="utf-8", errors="ignore")
        for label, pat in BYPASS_EXEC_PATTERNS:
            assert pat.search(text) is None, f"Forbidden ToS bypass pattern ({label}) in {py_path.relative_to(REPO_ROOT)}"
    mounted_text, _mounted_map = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest(
            last_input="run /ultimate-browser on example.com",
            roots=[str(REPO_ROOT)],
            mounted={},
            compacted=False,
        )
    )
    assert mounted_text is not None and ("redirect" in mounted_text.lower() or "browser" in mounted_text.lower())
    assert "bypass" in mounted_text.lower() or "prohibited" in mounted_text.lower() or "permitted" in mounted_text.lower()
    routed_ub = prompt_router.route_prompt("use ultimate-browsing to inspect page", "conv-tos-guard")
    assert routed_ub is None or "bypass" in routed_ub.lower() or "redirect" in routed_ub.lower() or "browser" in routed_ub.lower()

    # 5. Zero OmO Cloud sync / device-account / telemetry / wake / feedback client implementations
    for py_path in (*NATIVE_SCRIPTS.glob("*.py"), *BUNDLE_SCRIPTS.glob("*.py")):
        if py_path.name == "omo_catalog_data.py":
            # omo_catalog_data.py explicitly marks upstream cloud modules as cloud_only_classified (excluded)
            continue
        text = py_path.read_text(encoding="utf-8", errors="ignore").lower()
        for tok in CLOUD_ONLY_CLIENT_TOKENS:
            assert tok not in text, f"Forbidden OmO cloud client token {tok!r} in {py_path.relative_to(REPO_ROOT)}"

    # 6. Zero omo-ai runtime dependency + Wave 1 scripts registered in fabric_subsystems & doctor
    sub = fabric_subsystems.audit_subsystems()
    assert sub["ok"] is True, sub
    assert "doom_loop_guard.py" in fabric_subsystems.SUBSYSTEM_OWNERS["hooks"]
    assert "post_edit_syntax.py" in fabric_subsystems.SUBSYSTEM_OWNERS["hooks"]
    assert "doom_loop_guard" in doctor.REQUIRED_SCRIPTS
    assert "post_edit_syntax" in doctor.REQUIRED_SCRIPTS
    ready = install_profile.detect_mcp_readiness(omo_ai_root="/nonexistent", omo_ai_installed=False)
    assert ready["omo-memory"] is True and ready["sessions"] is True

    # 7. Zero tomllib imports across plugin/statusline Python scripts (Py3.8 floor)
    tomllib_hits: List[str] = []
    for folder in (NATIVE_SCRIPTS, BUNDLE_SCRIPTS, STATUSLINE_DIR):
        for py_path in sorted(folder.glob("*.py")):
            tree = ast.parse(py_path.read_text(encoding="utf-8"), filename=str(py_path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == "tomllib" or alias.name.startswith("tomllib."):
                            tomllib_hits.append(f"{py_path.relative_to(REPO_ROOT)}:{node.lineno}")
                elif isinstance(node, ast.ImportFrom) and node.module:
                    if node.module == "tomllib" or node.module.startswith("tomllib."):
                        tomllib_hits.append(f"{py_path.relative_to(REPO_ROOT)}:{node.lineno}")
    assert not tomllib_hits, "Forbidden Python 3.11+ tomllib import (breaks Py3.8 floor):\n" + "\n".join(tomllib_hits)

    # 8. Zero quota_bucket coupling in routing / quota_balance scripts (statusline-only!)
    routing_files = (
        NATIVE_SCRIPTS / "agent_routing.py",
        NATIVE_SCRIPTS / "quota_allocator.py",
        NATIVE_SCRIPTS / "omo_hybrid_policy.py",
        NATIVE_SCRIPTS / "external_agents.py",
        NATIVE_SCRIPTS / "omo_model_policy.py",
        NATIVE_SCRIPTS / "agy_omo_config.py",
    )
    for rf in routing_files:
        text = rf.read_text(encoding="utf-8")
        assert "quota_bucket" not in text, f"model.quota_bucket must stay statusline-only; found in {rf.name}"
