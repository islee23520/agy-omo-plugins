from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
NO_EXCUSE_CHECKER = (
    Path.home()
    / ".gemini"
    / "config"
    / "plugins"
    / "omo-bundle"
    / "skills"
    / "programming"
    / "scripts"
    / "python"
    / "check-no-excuse-rules.py"
)

V240_PYTHON_FILES = (
    "plugins/omo-native/scripts/omo_catalog_data.py",
    "plugins/omo-native/scripts/omo_harness_catalog.py",
    "plugins/omo-native/scripts/omo_js_extract.py",
    "plugins/omo-native/scripts/agent_frontmatter.py",
    "plugins/omo-native/scripts/omo_agent_specs.py",
    "plugins/omo-native/scripts/omo_agents_sync.py",
    "plugins/omo-native/scripts/agent_routing.py",
    "plugins/omo-native/scripts/engine_installer.py",
    "plugins/omo-native/scripts/computer_use_mcp.py",
    "plugins/omo-native/scripts/omo_sync_audit.py",
    "plugins/omo-native/scripts/omo_sync.py",
    "plugins/omo-native/scripts/hook_state.py",
    "plugins/omo-native/scripts/shell_safety.py",
    "plugins/omo-native/scripts/surface_guards.py",
    "plugins/omo-native/scripts/hook_pre_tool.py",
    "plugins/omo-native/scripts/hook_post_tool.py",
    "plugins/omo-native/scripts/claim_receipt.py",
    "plugins/omo-native/scripts/hook_stop.py",
    "plugins/omo-native/scripts/init_deep_advisor.py",
    "plugins/omo-native/scripts/hook_session_start.py",
    "plugins/omo-native/scripts/prompt_router.py",
    "plugins/omo-native/scripts/skill_resolver.py",
    "plugins/omo-native/scripts/hook_pre_invoke.py",
    "plugins/omo-native/scripts/palace_diff_render.py",
    "plugins/omo-native/scripts/hot_reload_lanes.py",
    "plugins/omo-native/scripts/doctor.py",
    "plugins/omo-native/scripts/hc_fleet_config.py",
    "plugins/omo-native/scripts/hc_fleet_transport.py",
    "plugins/omo-native/scripts/deploy_hc_fleet.py",
    "plugins/omo-native/scripts/full_permissions.py",
    "plugins/omo-native/scripts/agy_omo.py",
    "plugins/omo-native/scripts/external_agents.py",
    "plugins/omo-native/scripts/hc_lanes.py",
    "statusline/statusline.py",
    "install.py",
    "plugins/omo-native/skills/get-unpublished-changes/scripts/unpublished_changes.py",
    "plugins/omo-bundle/scripts/link_omo_skills.py",
    "plugins/omo-bundle/scripts/hook_stop.py",
    "plugins/omo-bundle/scripts/hook_pre_invoke.py",
)


def _all_plugin_scripts() -> list[Path]:
    return sorted(
        list((REPO_ROOT / "plugins").rglob("*.py"))
        + [REPO_ROOT / "install.py", REPO_ROOT / "statusline" / "statusline.py"]
    )


def test_all_plugin_python_files_parse_under_python_38_floor() -> None:
    failures: list[str] = []
    for path in _all_plugin_scripts():
        src = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(src, filename=str(path), feature_version=(3, 8))
        except SyntaxError as exc:
            failures.append(f"{path}: Py3.8 SyntaxError: {exc}")
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr in ("removeprefix", "removesuffix"):
                failures.append(f"{path}:{node.lineno}: str.{node.attr} requires Python 3.9+")
            if isinstance(node, ast.keyword) and node.arg == "slots":
                failures.append(f"{path}:{node.lineno}: dataclass slots=True requires Python 3.10+")
            if isinstance(node, ast.Name) and node.id == "StrEnum":
                failures.append(f"{path}:{node.lineno}: StrEnum requires Python 3.11+")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "isinstance":
                if len(node.args) >= 2 and isinstance(node.args[1], ast.BinOp) and isinstance(node.args[1].op, ast.BitOr):
                    failures.append(f"{path}:{node.lineno}: isinstance(..., A | B) fails on Python <3.10")
    assert failures == []


def test_v240_modules_pass_no_excuse_checker_with_zero_violations() -> None:
    if not NO_EXCUSE_CHECKER.is_file():
        return
    targets = [str(REPO_ROOT / rel) for rel in V240_PYTHON_FILES]
    proc = subprocess.run(
        [sys.executable, str(NO_EXCUSE_CHECKER), *targets],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"no-excuse violations:\n{proc.stdout}\n{proc.stderr}"
