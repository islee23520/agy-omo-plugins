"""Clean-room MIT v4.0 standalone independence, provenance, and zero-omo-ai contract tests."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, Final, List, Set, Tuple

import pytest

REPO_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
NATIVE_ROOT: Final[Path] = REPO_ROOT / "plugins" / "omo-native"
BUNDLE_ROOT: Final[Path] = REPO_ROOT / "plugins" / "omo-bundle"
NATIVE_SCRIPTS: Final[Path] = NATIVE_ROOT / "scripts"
BUNDLE_SCRIPTS: Final[Path] = BUNDLE_ROOT / "scripts"
for _p in (str(NATIVE_SCRIPTS), str(BUNDLE_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agent_frontmatter  # noqa: E402
import fabric_subsystems  # noqa: E402
import install_profile  # noqa: E402
import omo_effective_models  # noqa: E402
import omo_harness_catalog  # noqa: E402

PROVENANCE_MARKER: Final[str] = "<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->"
MAX_COMPONENT_BYTES: Final[int] = 22_800

LEGACY_TOKENS: Final[Tuple[str, ...]] = (
    "omo_js_extract",
    "omo_sync",
    "omo_agents_sync",
    "omo_child_guard",
    "link_omo_skills",
    "omowright_run.mjs",
    "check-no-excuse-rules.py",
    "oh-my-opencode",
    "senpi-desktop-engine",
    "omo-isolated.md",
    "omo-task.js",
)

# Narrow OD-1 / OD-4 allowlist: one-release legacy cleanup, upstream catalog key, optional pre-existing binary probe.
LEGACY_TOKEN_ALLOWLIST: Final[Dict[str, Set[str]]] = {
    "plugins/omo-native/scripts/install_tree.py": {"omo-isolated.md", "link_omo_skills", "omowright_run.mjs"},
    "plugins/omo-native/scripts/hc_fleet_config.py": {"link_omo_skills", "omowright_run.mjs"},
    "plugins/omo-native/scripts/omo_catalog_data.py": {"omo-task.js"},
    "plugins/omo-native/scripts/install_profile.py": {"senpi-desktop-engine"},
    "plugins/omo-native/scripts/engine_installer.py": {"senpi-desktop-engine"},
}

SYNTHETIC_PRIVATE_INFRA_RES: Final[Tuple[Tuple[str, re.Pattern[str]], ...]] = (
    (
        "abs_home_path",
        re.compile(
            r"(?:/Users/|/home/|[A-Za-z]:\\Users\\|[A-Za-z]:/Users/)"
            r"(?!(?:tester|user|example|runner|ubuntu|admin|you|alice|bob|dev|me|foo|bar|ci|x)(?:[/\\\"'\s,)}\]]|$)|[<${])"
            r"([A-Za-z0-9._-]{2,})",
            re.IGNORECASE,
        ),
    ),
    (
        "private_mcp_name",
        re.compile(r"\b(?:eng" + r"ram-(?:kb|memory|secrets)|gi" + r"sul)\b", re.IGNORECASE),
    ),
)


def _iter_product_files() -> List[Path]:
    files: List[Path] = []
    for root in (NATIVE_ROOT, BUNDLE_ROOT):
        for ext in ("*.py", "*.md", "*.json"):
            for path in sorted(root.rglob(ext)):
                if "__pycache__" in path.parts:
                    continue
                files.append(path)
    for top in ("install.py", "install.sh", "install.ps1"):
        p = REPO_ROOT / top
        if p.is_file():
            files.append(p)
    return files


def test_zero_legacy_sul_tokens_in_plugins_and_installers() -> None:
    violations: List[str] = []
    for path in _iter_product_files():
        rel = path.relative_to(REPO_ROOT).as_posix()
        allowed = LEGACY_TOKEN_ALLOWLIST.get(rel, set())
        text = path.read_text(encoding="utf-8", errors="ignore")
        for tok in LEGACY_TOKENS:
            if tok in text and tok not in allowed:
                violations.append(f"{rel}: unexpected legacy token {tok!r}")
    assert not violations, "Legacy SUL-1.0 / omo-ai runtime tokens remain:\n" + "\n".join(violations)


def test_clean_room_mit_provenance_and_not_gitignored_within_size_limit() -> None:
    newly_authored_agents = sorted(
        set(omo_harness_catalog.CURATED_AGENT_NAMES)
        | set(omo_harness_catalog.CATEGORY_AGENT_NAMES)
        | set(omo_harness_catalog.MEMORY_PERSONA_NAMES)
    )
    assert len(newly_authored_agents) == 21

    all_agent_files = sorted((NATIVE_ROOT / "agents").glob("*.md"))
    all_bundle_skills = sorted((BUNDLE_ROOT / "skills").glob("*/SKILL.md"))
    assert len(all_agent_files) == 31
    assert len(all_bundle_skills) == 23

    for name in newly_authored_agents:
        p = NATIVE_ROOT / "agents" / f"{name}.md"
        assert p.is_file(), f"Missing clean-room agent {p}"

    for skill_md in all_bundle_skills:
        raw = skill_md.read_text(encoding="utf-8")
        assert PROVENANCE_MARKER in raw, f"Missing MIT provenance marker in {skill_md}"
        assert skill_md.stat().st_size <= MAX_COMPONENT_BYTES, f"Oversized skill: {skill_md}"
        fm = re.match(r"^---\n([\s\S]*?)\n---\n", raw)
        assert fm is not None, f"Missing YAML frontmatter in {skill_md}"
        expected_name = skill_md.parent.name
        assert re.search(rf"^name:\s*{re.escape(expected_name)}\s*$", fm.group(1), re.MULTILINE)
        assert re.search(r"^description:\s*\S+", fm.group(1), re.MULTILINE)

    for agent_md in all_agent_files:
        raw = agent_md.read_text(encoding="utf-8")
        assert PROVENANCE_MARKER in raw, f"Missing MIT provenance marker in {agent_md}"
        assert agent_md.stat().st_size <= MAX_COMPONENT_BYTES, f"Oversized agent: {agent_md}"

    audit = agent_frontmatter.audit_agents_dir(agents_dir=str(NATIVE_ROOT / "agents"))
    assert audit["ok"] is True, f"Agent frontmatter audit failed: {audit}"

    rel_paths = [p.relative_to(REPO_ROOT).as_posix() for p in (*all_agent_files, *all_bundle_skills)]
    ign = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "check-ignore", "--", *rel_paths],
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert ign.returncode == 1 and not ign.stdout.strip(), f"Clean-room assets must not be gitignored:\n{ign.stdout}"


def test_standalone_runtime_and_mcps_succeed_without_omo_ai(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_AI_ROOT", "/nonexistent")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OMO_HOME", str(tmp_path / ".omo"))
    monkeypatch.delenv("OMO_CONFIG_PATH", raising=False)
    monkeypatch.delenv("AGY_OMO_CONFIG_PATH", raising=False)

    # 1. install.py --check
    chk = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "install.py"), "--check"],
        capture_output=True,
        text=True,
        env={**os.environ, "OMO_AI_ROOT": "/nonexistent"},
        timeout=15,
    )
    assert chk.returncode == 0, chk.stderr
    chk_data = json.loads(chk.stdout)
    assert chk_data["ok"] is True and chk_data["omo_ai_installed"] is False

    # 2. install_profile, omo_effective_models, fabric_subsystems
    assert install_profile.resolve_profile(None, False) == ("standalone", None)
    ready = install_profile.detect_mcp_readiness(
        omo_ai_root="/nonexistent", omo_ai_installed=False, home=str(tmp_path)
    )
    assert ready["omo-memory"] is True and ready["sessions"] is True

    omo_effective_models._CACHE.clear()
    ch = omo_effective_models.effective_chain("ultrabrain")
    assert ch.source == "omo-default" and ch.entries and ch.entries[0].model == "gpt-6.3-astra"
    assert fabric_subsystems.audit_subsystems()["ok"] is True
    assert fabric_subsystems.audit_mcp_configs()["ok"] is True

    # 3. Isolated standalone install + real doctor.py without omo-ai
    target_home = tmp_path / "isolated-home"
    inst = subprocess.run(
        [
            sys.executable, "-X", "utf8", "-I", str(REPO_ROOT / "install.py"),
            "--target-home", str(target_home), "--profile", "standalone",
            "--no-fleet", "--no-hc-templates", "--no-default-agent",
        ],
        capture_output=True,
        text=True,
        env={
            "HOME": str(target_home),
            "USERPROFILE": str(target_home),
            "OMO_AI_ROOT": "/nonexistent",
            "PATH": os.path.dirname(sys.executable),
            "OMO_IN_FLEET_DEPLOY": "1",
        },
        timeout=45,
    )
    assert inst.returncode == 0, f"stdout={inst.stdout}\nstderr={inst.stderr}"
    inst_data = json.loads(inst.stdout)
    assert inst_data["ok"] is True and inst_data["doctor"]["ok"] is True

    # 4. All 5 standalone/MIT MCP stdio servers initialize & list tools with OMO_AI_ROOT=/nonexistent
    reqs = (
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
        + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        + "\n"
    )
    mcp_env = {
        "HOME": str(tmp_path),
        "USERPROFILE": str(tmp_path),
        "PATH": os.path.dirname(sys.executable),
        "OMO_AI_ROOT": "/nonexistent",
        "AGY_LSP_BIN": "",
        "AGY_DESKTOP_MCP_BIN": "",
    }
    for script in (
        BUNDLE_SCRIPTS / "ast_grep_mcp.py",
        NATIVE_SCRIPTS / "sessions_mcp.py",
        BUNDLE_SCRIPTS / "bsk_mcp.py",
        NATIVE_SCRIPTS / "lsp_mcp.py",
        NATIVE_SCRIPTS / "computer_use_mcp.py",
    ):
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-I", str(script)],
            input=reqs,
            capture_output=True,
            text=True,
            env=mcp_env,
            timeout=10,
        )
        assert proc.returncode == 0, f"{script.name} failed: {proc.stderr}"
        lines = [ln for ln in proc.stdout.splitlines() if ln.strip()]
        assert len(lines) == 2, f"{script.name} bad stdio framing: {proc.stdout!r}"
        assert json.loads(lines[0])["result"]["serverInfo"]["name"]
        assert len(json.loads(lines[1])["result"]["tools"]) >= 1


def test_zero_private_infra_identifiers_in_tracked_files() -> None:
    ls = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "--cached", "--others", "--exclude-standard"],
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    hits: List[str] = []
    for rel in ls.stdout.splitlines():
        if not rel or rel.endswith((".svg", ".png", ".jpg", ".ico", ".lock")):
            continue
        p = REPO_ROOT / rel
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for idx, line in enumerate(text.splitlines(), 1):
            for kind, pat in SYNTHETIC_PRIVATE_INFRA_RES:
                if pat.search(line):
                    hits.append(f"{rel}:{idx} ({kind})")
    assert not hits, "Private-infra patterns matched in tracked or untracked candidate files:\n" + "\n".join(hits[:20])
