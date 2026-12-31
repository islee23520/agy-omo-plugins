"""Tests for v4.9.0 installed-only tool updates, Grok/Gemini orchestration, and fleet harness status/install."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Dict, List

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import agent_routing as ar  # noqa: E402
import agy_omo_config as aoc  # noqa: E402
import agy_omo_shortcuts as shortcuts  # noqa: E402
import doctor  # noqa: E402
import fleet_harness_ctl as fhc  # noqa: E402
import harness_probe as hp  # noqa: E402
import harness_registry as hr  # noqa: E402
import hc_lane_runner as hlr  # noqa: E402
import tool_updates as tu  # noqa: E402
import tool_updates_fleet as tuf  # noqa: E402


def test_tool_updates_only_checks_and_formats_installed_active_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_file = tmp_path / "tool-updates-v490.json"
    monkeypatch.setattr(tu, "CACHE_PATH", str(cache_file))
    monkeypatch.setattr(aoc, "get_disabled_harnesses", lambda *_a, **_kw: ["claude"])
    monkeypatch.setattr(
        tu,
        "detect_local_tools",
        lambda: {
            "claude": ("2.1.337", "native", "/bin/claude"),
            "codex": ("0.180.0", "standalone", "/bin/codex"),
            "omo": (None, "native", None),
            "grok": ("1.0.70", "native", "/bin/grok"),
            "gemini": ("0.74.0", "npm", "/bin/gemini"),
        },
    )
    requested_tools: List[tuple] = []

    def _fake_fetch(timeout: float = 2.0, tools: tuple = ()) -> Dict[str, str]:
        requested_tools.append(tuple(tools))
        return {"codex": "0.180.0", "grok": "1.0.122", "gemini": "0.74.1"}

    monkeypatch.setattr(tu, "fetch_latest_versions", _fake_fetch)
    rep = tu.check_all(force_refresh=True)
    # Disabled `claude` and uninstalled `omo` are NEVER fetched or included
    assert requested_tools == [("codex", "grok", "gemini")]
    assert set(rep["tools"].keys()) == {"codex", "grok", "gemini"}
    assert rep["outdated"] == ["grok", "gemini"]

    msg, _ = tu.format_session_start_message(rep, lambda s, a: f"python3 {s} {a}")
    assert "claude=missing" not in msg and "omo=missing" not in msg
    assert "grok=1.0.70->1.0.122" in msg and "gemini=0.74.0->0.74.1" in msg

    # Upgrading disabled tool returns status=disabled without spawning commands
    assert tuf.upgrade_local_tool("claude")["status"] == "disabled"
    assert tuf._upgrade_commands("grok", "native", "/bin/grok") == [["/bin/grok", "update"]]
    assert tuf._upgrade_commands("gemini", "homebrew", "/opt/homebrew/bin/gemini") == [["brew", "upgrade", "gemini-cli"]]
    assert tuf._upgrade_commands("gemini", "npm", "/usr/local/bin/gemini")[0][-1] == "@google/gemini-cli@latest"


def test_grok_and_gemini_harness_registry_routing_templates_and_argv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "grok" in hr.HARNESS_SPECS and "grok" in hr.REMOTE_PROBE_HARNESSES
    assert hr.harness_from_token("grok-4.6") == "grok" and hr.harness_from_token("grok-reviewer") == "grok"
    assert hr.parse_template_command("grok --permission-mode plan -m grok-4.6") == ("grok", "grok-4.6", "", "", True)
    assert hr.parse_template_command("grok --permission-mode acceptEdits -m grok-4.6") == ("grok", "grok-4.6", "", "", False)
    assert hr.parse_template_command("grok --always-approve --permission-mode plan -m grok-4.6")[4] is False
    assert hr.parse_template_command("gemini --approval-mode plan") == ("gemini", "", "", "", True)

    # Passive Grok auth check (env or ~/.grok/auth.json)
    g_home = tmp_path / "g-home"
    (g_home / ".grok").mkdir(parents=True)
    assert hr.is_grok_auth_ready(home=str(g_home), env={}) is False
    assert hr.is_grok_auth_ready(home=str(g_home), env={"XAI_API_KEY": "xai-test"}) is True
    (g_home / ".grok" / "auth.json").write_text('{"token": "ok"}', encoding="utf-8")
    assert hr.is_grok_auth_ready(home=str(g_home), env={}) is True

    # Interactive hc argv for grok & gemini
    assert hlr.build_interactive_argv("grok", "grok-4.6", "high", True, False, initial_prompt="audit") == [
        "grok", "--permission-mode", "plan", "-m", "grok-4.6", "--effort", "high", "audit"
    ]
    assert hlr.build_interactive_argv("gemini", "gemini-2.5-pro", None, False, False, initial_prompt="hi") == [
        "gemini", "--approval-mode", "auto_edit", "-m", "gemini-2.5-pro", "-i", "hi"
    ]

    # Routing explicit grok & secondary cross-fallback to grok when primary/secondary unavailable
    probe = {
        "codex": {"installed": False, "usable": False, "reason": "not installed"},
        "claude": {"installed": False, "usable": False, "reason": "disabled"},
        "agy": {"installed": False, "usable": False, "reason": "not installed"},
        "grok": {"installed": True, "usable": True, "reason": "ready"},
    }
    monkeypatch.setattr(ar, "find_binary", lambda n: f"/bin/{n}" if n == "grok" else None)
    r_exp = ar.resolve_route(harness="grok", role="reviewer", probe=probe)
    assert r_exp["ok"] is True and r_exp["harness"] == "grok" and r_exp["recommendedTemplate"] == "grok-reviewer"
    r_fb = ar.resolve_route(category="deep", harness="auto", fallback="cross", probe=probe)
    assert r_fb["ok"] is True and r_fb["harness"] == "grok" and r_fb["fallbackUsed"] is True

    # All 4 new hc templates exist with valid command headers
    for tname in ("grok.md", "grok-reviewer.md", "gemini.md", "gemini-reviewer.md"):
        assert (REPO_ROOT / "templates" / "herdr-core" / tname).is_file()


def test_fleet_harness_ctl_schema_v1_status_and_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert shortcuts.PY_SCRIPT_MAP["harnesses"] == "fleet_harness_ctl.py"
    assert "fleet_harness_ctl" in doctor.REQUIRED_SCRIPTS

    monkeypatch.setattr(aoc, "get_disabled_harnesses", lambda *_a, **_kw: ["claude"])
    monkeypatch.setattr(
        hp,
        "probe_harnesses",
        lambda live_check=False: {
            "agy": {"installed": True, "usable": True, "authReady": True, "version": "1.2.3", "path": "/bin/agy", "reason": "ready"},
            "codex": {"installed": True, "usable": True, "authReady": True, "version": "0.180.0", "path": "/bin/codex", "reason": "ready"},
            "claude": {"installed": False, "usable": False, "authReady": False, "disabled": True, "reason": "disabled in agy-omo.jsonc"},
            "omo": {"installed": True, "cliInstalled": True, "usable": True, "authReady": True, "version": "5.1.206", "path": "/bin/omo", "reason": "ready (optional)"},
            "grok": {"installed": True, "usable": False, "authReady": False, "version": "1.0.70", "path": "/bin/grok", "reason": "auth marker missing"},
            "gemini": {"installed": True, "usable": False, "authReady": False, "version": "0.74.1", "path": "/bin/gemini", "reason": "auth marker missing"},
        },
    )
    monkeypatch.setattr(
        tu,
        "check_all",
        lambda force_refresh=False, offline=False: {
            "checked_at": 1000,
            "from_cache": True,
            "tools": {
                "codex": {"installed": "0.180.0", "latest": "0.180.0", "update_available": False, "method": "standalone", "path": "/bin/codex"},
                "omo": {"installed": "5.1.206", "latest": "5.1.207", "update_available": True, "method": "native", "path": "/bin/omo"},
                "grok": {"installed": "1.0.70", "latest": "1.0.122", "update_available": True, "method": "native", "path": "/bin/grok"},
                "gemini": {"installed": "0.74.1", "latest": "0.74.1", "update_available": False, "method": "npm", "path": "/bin/gemini"},
            },
            "outdated": ["omo", "grok"],
        },
    )
    assert fhc.main(["status", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["ok"] is True and doc["schemaVersion"] == 1 and len(doc["machines"]) == 1
    hs = doc["machines"][0]["harnesses"]
    assert set(hs.keys()) == {"agy", "codex", "claude", "omo", "grok", "gemini"}
    assert hs["grok"]["installed"] is True and hs["grok"]["authReady"] is False and hs["grok"]["updateAvailable"] is True
    assert hs["grok"]["remoteLoginCommand"] == ["grok", "login", "--device-auth"]
    assert hs["gemini"]["loginCommand"] == ["gemini"] and hs["claude"]["disabled"] is True and hs["claude"]["latest"] is None

    # Local gemini install dispatches npm install -g @google/gemini-cli@latest cleanly
    installed_now = {"ok": False}
    monkeypatch.setattr(hp, "find_binary", lambda n: ("/usr/bin/npm" if n == "npm" else ("/usr/bin/gemini" if (n == "gemini" and installed_now["ok"]) else None)))
    monkeypatch.setattr(hp, "_probe_version", lambda _p: "0.74.1")
    seen_install_cmds: List[List[str]] = []

    def _fake_sub(cmd: List[str], **_kw: object) -> subprocess.CompletedProcess[str]:  # noqa: OBJECT_OK
        seen_install_cmds.append(list(cmd))
        installed_now["ok"] = True
        return subprocess.CompletedProcess(cmd, 0, "installed", "")

    monkeypatch.setattr(fhc.subprocess, "run", _fake_sub)
    inst_res = fhc.install_local_tool("gemini")
    assert inst_res["ok"] is True and inst_res["status"] == "installed" and inst_res["version"] == "0.74.1"
    assert seen_install_cmds == [["/usr/bin/npm", "install", "-g", "@google/gemini-cli@latest"]]

    # Round 2 hardening checks:
    # 1) `--on local --fleet` rejected; peer status error sets aggregate ok=False; malformed install receipt rejected
    assert fhc.install_fleet_tool("gemini", on_machine="local", fleet=True)["ok"] is False
    orig_detect = fhc.hft.detect_os
    monkeypatch.setattr(fhc.hft, "detect_os", lambda _m: "unix")
    seen_hc_argvs: List[List[str]] = []
    def _fake_bad_hc(argv: List[str], input_bytes: object = None, timeout: int = 30) -> subprocess.CompletedProcess[bytes]:  # noqa: OBJECT_OK
        seen_hc_argvs.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, b'{"ok": "false", "tool": "gemini", "machine": "peer-x"}\n', b"")
    monkeypatch.setattr(fhc.hft, "run_hc", _fake_bad_hc)
    bad_r = fhc.install_fleet_tool("gemini", on_machine="peer-x")
    assert bad_r["ok"] is False
    assert seen_hc_argvs and "--timeout" in seen_hc_argvs[0] and "--" in seen_hc_argvs[0] and "python3" in seen_hc_argvs[0]

    # 2) Reviewer policy: gemini-reviewer identity, --no-plan unsafe, Grok reviewer fallback, Gemini boolean env
    assert hr.harness_from_token("gemini-reviewer") == "gemini"
    assert hr.parse_template_command("grok --permission-mode plan --no-plan -m grok-4.6")[4] is False
    assert hr.is_gemini_auth_ready(home=str(tmp_path / "empty-g"), env={"GOOGLE_GENAI_USE_VERTEXAI": "false"}) is False
    assert hr.is_gemini_auth_ready(home=str(tmp_path / "empty-g"), env={"GOOGLE_GENAI_USE_VERTEXAI": "true"}) is True
    assert tu._detect_pkg_method("/opt/homebrew/bin/gemini", "/opt/homebrew/lib/node_modules/@google/gemini-cli/dist/index.js", "npm", False) == "npm"
    probe_ro = {"codex": {"installed": False, "usable": False}, "claude": {"installed": False, "usable": False}, "agy": {"installed": False, "usable": False}, "grok": {"installed": True, "usable": True}}
    monkeypatch.setattr(ar, "find_binary", lambda n: "/bin/grok" if n == "grok" else None)
    r_rev = ar.resolve_route(category="gate-reviewer", harness="auto", fallback="cross", probe=probe_ro)
    assert r_rev["ok"] is True and r_rev["harness"] == "grok" and r_rev["recommendedTemplate"] == "grok-reviewer"

    # 3) Round 3/4 regressions: Cellar vs npm ownership, cold detect_os argv split, missing hc / unknown --only, per-host remote upgrade argv & --offline
    assert tu._detect_pkg_method("/opt/homebrew/bin/gemini", "/opt/homebrew/Cellar/gemini-cli/0.74.1/libexec/lib/node_modules/@google/gemini-cli/dist/index.js", "npm", False) == "homebrew"
    fhc.hft._REMOTE_OS_CACHE.pop("cold-peer", None)
    monkeypatch.setattr(fhc.hft, "detect_os", orig_detect)
    cold_argvs: List[List[str]] = []
    def _cold_hc(argv: List[str], input_bytes: object = None, timeout: int = 30) -> subprocess.CompletedProcess[bytes]:  # noqa: OBJECT_OK
        cold_argvs.append(list(argv))
        if "uname" in argv: return subprocess.CompletedProcess(argv, 0, b"Linux\n", b"")
        return subprocess.CompletedProcess(argv, 0, b'{"ok": true, "tool": "gemini", "machine": "cold-peer", "status": "installed"}\n', b"")
    monkeypatch.setattr(fhc.hft, "run_hc", _cold_hc)
    assert fhc.install_fleet_tool("gemini", on_machine="cold-peer")["ok"] is True
    assert any(a[-2:] == ["uname", "-s"] for a in cold_argvs)
    monkeypatch.setattr(hp, "find_binary", lambda n: None if n == "hc" else "/bin/codex")
    assert fhc.collect_fleet_status(include_fleet=True)["ok"] is False
    assert fhc.collect_fleet_status(include_fleet=False, only=["local", "ghost-box"])["ok"] is False
    assert "--upgrade --offline --local-only" in tuf._remote_upgrade_cmd("unix", [], offline=True)
    # Explicit disabled tool rejected (rc=1, no unrelated upgrades); remote upgrade passes separate sh/-lc argv + --timeout
    import argparse  # noqa: PLC0415
    assert tu._run_upgrade_cli(argparse.Namespace(upgrade=["claude"], fleet=True, local_only=False, offline=True, only=None)) == 1
    _ = capsys.readouterr()
    rem_up_argvs: List[List[str]] = []
    monkeypatch.setattr(tuf.hc_fleet_transport, "detect_os", lambda _m: "unix")
    monkeypatch.setattr(tuf.hc_fleet_transport, "run_hc", lambda a, timeout=30: rem_up_argvs.append(list(a)) or subprocess.CompletedProcess(a, 0, b'{"local":{}}', b""))
    assert tuf.upgrade_remote_machine({"name": "peer-u", "state": "connected"}, [], offline=True)["status"] == "ok"
    assert rem_up_argvs and "--timeout" in rem_up_argvs[0] and "--" in rem_up_argvs[0] and "sh" in rem_up_argvs[0] and "-lc" in rem_up_argvs[0]
    # Unreachable probe timeout -> unreachable; probe success followed by upgrade timeout -> error
    monkeypatch.setattr(tuf.hc_fleet_transport, "run_hc", lambda *_a, **_k: (_ for _ in ()).throw(subprocess.TimeoutExpired("hc", 15)))
    assert tuf.upgrade_remote_machine({"name": "peer-down", "state": "disconnected"}, [])["status"] == "unreachable"
    def _probe_ok_upgrade_to(argv: List[str], timeout: int = 30) -> subprocess.CompletedProcess[bytes]:
        if argv[-2:] == ["echo", "ok"]: return subprocess.CompletedProcess(argv, 0, b"ok\n", b"")
        raise subprocess.TimeoutExpired("hc", 255)
    monkeypatch.setattr(tuf.hc_fleet_transport, "run_hc", _probe_ok_upgrade_to)
    assert tuf.upgrade_remote_machine({"name": "peer-rec", "state": "disconnected"}, [])["status"] == "error"
