from __future__ import annotations

import importlib.util
import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
BROWSER_SKILL = REPO_ROOT / "plugins" / "omo-bundle" / "skills" / "browser" / "SKILL.md"

if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import native_substrate  # noqa: E402
import prompt_router  # noqa: E402
import visualize_mcp  # noqa: E402

TOUCHED_FILES = (
    BUNDLE_SCRIPTS / "bsk_mcp.py",
    NATIVE_SCRIPTS / "visualize_mcp.py",
    NATIVE_SCRIPTS / "prompt_router.py",
    NATIVE_SCRIPTS / "prompt_router_data.py",
    NATIVE_SCRIPTS / "native_substrate.py",
    BROWSER_SKILL,
)

BSK_TOOLS = (
    "bsk_session",
    "bsk_tabs",
    "bsk_page",
    "bsk_inspect",
    "bsk_interact",
    "bsk_assist",
    "bsk_debug",
    "bsk_plan",
    "bsk_record",
    "bsk_video",
    "bsk_ledger",
)


def _load_bsk_mcp():
    spec = importlib.util.spec_from_file_location("test_bsk_mcp_mod", str(BUNDLE_SCRIPTS / "bsk_mcp.py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_touched_files_have_zero_omowright_or_omo_ai_root_references() -> None:
    for path in TOUCHED_FILES:
        text = path.read_text(encoding="utf-8")
        low = text.lower()
        assert "omowright" not in low, f"unexpected omowright reference in {path.relative_to(REPO_ROOT)}"
        assert "오모라이트" not in text, f"unexpected Korean omowright reference in {path.relative_to(REPO_ROOT)}"
        assert "omo_ai_root" not in low, f"unexpected OMO_AI_ROOT reference in {path.relative_to(REPO_ROOT)}"


def test_browser_skill_clean_room_mit_contract() -> None:
    raw = BROWSER_SKILL.read_bytes()
    assert len(raw) <= 22_800
    text = raw.decode("utf-8")
    assert text.startswith("---\nname: browser\ndescription:")
    assert "<!-- clean-room: agy-omo-plugins v4.0.0 MIT -->" in text
    assert "https://raw.githubusercontent.com/Tencent/BrowserSkill/main/install.sh" in text
    assert "https://raw.githubusercontent.com/Tencent/BrowserSkill/main/install.ps1" in text
    assert "agy-omo browser doctor" in text
    assert "focused: false" in text
    for tool in BSK_TOOLS:
        assert tool in text, f"missing {tool} in browser SKILL.md"


def test_bsk_mcp_fallback_reports_mit_install_when_bsk_absent(tmp_path: Path) -> None:
    env = dict(
        os.environ,
        HOME=str(tmp_path),
        PATH=os.path.dirname(sys.executable),
        BSK_BIN="",
        OMO_AI_ROOT=str(tmp_path / "nonexistent"),
    )
    reqs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "bsk_status", "arguments": {}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", str(BUNDLE_SCRIPTS / "bsk_mcp.py")],
        input="\n".join(json.dumps(r) for r in reqs) + "\n",
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert proc.returncode == 0, proc.stderr
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    assert [r["id"] for r in responses] == [1, 2, 3]
    assert responses[0]["result"]["serverInfo"]["name"] == "omo-bundle-bsk-fallback"
    assert [t["name"] for t in responses[1]["result"]["tools"]] == ["bsk_status"]

    msg = responses[2]["result"]["content"][0]["text"]
    assert "https://raw.githubusercontent.com/Tencent/BrowserSkill/main/install.sh" in msg
    assert "https://raw.githubusercontent.com/Tencent/BrowserSkill/main/install.ps1" in msg
    assert "agy-omo browser doctor" in msg
    assert "omowright" not in msg.lower()


def test_bsk_mcp_execs_bsk_mcp_when_binary_present(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_bsk = tmp_path / "bsk"
    fake_bsk.write_text("#!/bin/sh\necho ok\n", encoding="utf-8")
    fake_bsk.chmod(fake_bsk.stat().st_mode | stat.S_IXUSR)

    bsk_mod = _load_bsk_mcp()
    monkeypatch.setenv("BSK_BIN", str(fake_bsk))
    monkeypatch.setattr(bsk_mod, "IS_WIN", False)

    captured: Dict[str, object] = {}  # noqa: OBJECT_OK

    def fake_execve(path: str, argv: List[str], env: Dict[str, str]) -> None:
        captured["path"] = path
        captured["argv"] = argv
        captured["env"] = env

    monkeypatch.setattr(bsk_mod.os, "execve", fake_execve)
    bsk_mod.main()

    assert captured["path"] == str(fake_bsk)
    assert captured["argv"] == [str(fake_bsk), "mcp"]


def test_visualize_render_and_open_standalone_without_bun_or_omowright(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    clean_html = (
        "<!doctype html><html><head><style>"
        ":root{color-scheme:light dark;}"
        "body{font-family:system-ui;}"
        "</style></head><body><h1>Standalone Chart</h1><p>Zero bun required.</p></body></html>"
    )
    out_file = tmp_path / "standalone.html"

    monkeypatch.setenv("PATH", os.path.dirname(sys.executable))
    monkeypatch.setenv("OMO_AI_ROOT", str(tmp_path / "missing"))

    rendered = visualize_mcp.render_html(
        html=clean_html,
        output_path=str(out_file),
        capture_screenshots=True,
    )
    assert rendered["ok"] is True
    assert Path(str(rendered["path"])).is_file()
    assert str(rendered["fileUrl"]).startswith("file://")
    assert rendered["screenshots"]["captured"] is False
    assert "omowright" not in str(rendered["screenshots"]["reason"]).lower()

    dry = visualize_mcp.open_html(str(out_file), open_browser=False)
    assert dry["ok"] is True
    assert dry["opened"] is False
    assert str(dry["fileUrl"]).startswith("file://")

    monkeypatch.setattr(visualize_mcp, "IS_WIN", False)
    monkeypatch.setattr(visualize_mcp.sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    headless = visualize_mcp.open_html(str(out_file), open_browser=True)
    assert headless["ok"] is True
    assert headless["opened"] is False

    monkeypatch.setattr(visualize_mcp.sys, "platform", "darwin")
    monkeypatch.setattr(visualize_mcp.shutil, "which", lambda _cmd, *_a, **_kw: None)
    opened_urls: List[str] = []
    monkeypatch.setattr(visualize_mcp.webbrowser, "open", lambda u: opened_urls.append(u) or True)
    launched = visualize_mcp.open_html(str(out_file), open_browser=True)
    assert launched["ok"] is True
    assert launched["opened"] is True
    assert opened_urls == [str(launched["fileUrl"])]


def test_prompt_router_and_substrate_tos_guards_intact_without_omowright() -> None:
    for blocked_prompt in ("use ultimate-browsing to scrape", "run ultimate-browser now"):
        routed = prompt_router.route_prompt(blocked_prompt, "conv-tos")
        assert routed is not None
        assert "Original upstream execution is disabled" in routed
        assert "bsk_assist" in routed
        assert "omowright" not in routed.lower()

    bsk_route = prompt_router.route_prompt("inspect signed-in tab with browser-skill", "conv-bsk")
    assert bsk_route is not None
    assert "omo-bundle_bsk" in bsk_route
    assert "focused: false" in bsk_route
    assert "bsk_assist" in bsk_route
    assert "omowright" not in bsk_route.lower()
    assert prompt_router.extract_active_keywords("open tab via bsk") == ["BROWSER"]

    vqa_route = prompt_router.route_prompt("run visual-qa on checkout page", "conv-vqa")
    assert vqa_route is not None
    assert "omo-bundle_bsk" in vqa_route
    assert "omowright" not in vqa_route.lower()

    for skill_name in ("browser", "visual-qa"):
        sub = native_substrate.get_substrate(skill_name)
        assert sub is not None
        assert "omo-bundle_bsk" in sub.native_harness
        assert "omowright" not in sub.native_harness.lower()
        assert "omowright" not in sub.directive.lower()
