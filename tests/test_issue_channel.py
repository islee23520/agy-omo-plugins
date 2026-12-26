from __future__ import annotations

import base64
import json
import re
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import issue_report_fmt as fmt  # noqa: E402
import issue_reporter as rep  # noqa: E402
import maintainer_dispatch as md  # noqa: E402


def test_redact_secrets_strips_tokens_keys_and_home_prefix() -> None:
    home = str(Path.home())
    raw = "\n".join([
        "ghp_1234567890abcdef1234567890",
        "github_pat_1234567890abcdef1234567890",
        "xoxb-1234567890-abcdef-secret",
        "sk-1234567890abcdef1234567890",
        "AIzaSyA1234567890abcdef1234567",
        "Authorization: Bearer abcdef1234567890",
        "api_key=supersecretvalue123",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----",
        f"path={home}/workspace/agy-omo-plugins",
    ])
    red = fmt.redact_secrets(raw)
    for leak in (
        "ghp_1234567890", "github_pat_123456", "xoxb-1234567890",
        "sk-1234567890", "AIzaSyA1234567890", "abcdef1234567890",
        "supersecretvalue123", "MIIE", home,
    ):
        assert leak not in red
    assert "~/workspace/agy-omo-plugins" in red
    assert "[REDACTED_PRIVATE_KEY]" in red


def test_collect_host_context_anonymizes_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fmt.platform, "node", lambda: "private-laptop.local")
    monkeypatch.setenv("HC_TERMINAL_ID", "t9z")
    monkeypatch.setenv("HC_MACHINE_NAME", "my-private-box")
    anon = fmt.collect_host_context(cwd="/tmp/secret-parent/my-repo", include_host=False)
    assert re.fullmatch(r"host-[0-9a-f]{8}", anon["host"])
    assert anon["hc_machine"] == anon["host"]
    assert anon["hc_terminal_id"] == "redacted"
    assert anon["cwd"] == "my-repo"
    assert "private-laptop" not in json.dumps(anon)
    assert "my-private-box" not in json.dumps(anon)
    assert "t9z" not in json.dumps(anon)

    explicit = fmt.collect_host_context(cwd="/tmp/my-repo", include_host=True)
    assert explicit["host"] == "private-laptop.local"
    assert explicit["hc_machine"] == "my-private-box"
    assert explicit["hc_terminal_id"] == "t9z"


def test_fingerprint_determinism_and_channel_metadata_roundtrip() -> None:
    fp1 = fmt.compute_fingerprint("CLI", " Broken   Flag ", "ValueError: bad\nline")
    fp2 = fmt.compute_fingerprint("cli", "broken flag", "valueerror: bad line")
    assert fp1 == fp2 and len(fp1) == 12
    ctx = {
        "host": "workstation-a.local",
        "hc_machine": "workstation-a",
        "os": "Darwin",
        "os_release": "24.0",
        "python": "3.9.6",
        "plugin_version": "2.30.0",
        "omo_ai_version": "5.1.164",
        "hc_terminal_id": "t1a",
        "cwd": "agy-omo-plugins",
    }
    body = fmt.render_issue_body(fp1, "cli", "sum", "repro", "exp", "act", "err", ctx)
    assert fmt.extract_fingerprint(body) == fp1
    assert fmt.parse_channel_metadata(body) == {
        "host": "workstation-a", "os": "Darwin", "terminal": "t1a",
        "plugin": "2.30.0", "omo": "5.1.164", "component": "cli",
    }


def test_load_relay_preference_env_and_config(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    cfg = tmp_path / "maintainer-channel.json"
    monkeypatch.setenv("AGY_OMO_MAINTAINER_CONFIG", str(cfg))
    monkeypatch.delenv("AGY_OMO_RELAY_MACHINES", raising=False)
    assert rep._load_relay_preference() == []

    cfg.write_text(json.dumps({"relay_machines": ["relay-a", "relay-b"]}), encoding="utf-8")
    assert rep._load_relay_preference() == ["relay-a", "relay-b"]

    monkeypatch.setenv("AGY_OMO_RELAY_MACHINES", "env-relay-1, env-relay-2")
    assert rep._load_relay_preference() == ["env-relay-1", "env-relay-2"]


def test_issue_reporter_dry_run_and_loop_guard(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.delenv("AGY_OMO_MAINTAINER_FIXING", raising=False)
    rc = rep.main(["--dry-run", "--title", "bad ghp_1234567890abcdef123456", "--component", "cli", "--summary", "sk-1234567890abcdef123456"])
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["action"] == "dry_run"
    assert "ghp_" not in out["title"] and "sk-" not in out["body"]
    assert "terminal=redacted" in out["body"]
    assert "auto-reported" in out["labels"]

    monkeypatch.setenv("AGY_OMO_MAINTAINER_FIXING", "1")
    assert rep.main(["--dry-run", "--title", "loop test"]) == 2
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert rep.main(["--dry-run", "--force", "--title", "loop test"]) == 0
    assert json.loads(capsys.readouterr().out)["action"] == "dry_run"


def test_issue_reporter_dedup_comments_instead_of_creating(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: List[List[str]] = []
    fp = fmt.compute_fingerprint("hooks", "Hook crash", "KeyError: x")

    def fake_gh(args: List[str], payload: Optional[Dict[str, object]] = None, timeout: int = 30) -> Tuple[int, str, str]:
        calls.append(args)
        if args == ["api", "rest"]:
            return 0, json.dumps({"items": [{"number": 42, "html_url": "https://github.com/o/r/issues/42", "body": f"{fmt.FP_PREFIX} {fp} -->"}]}), ""
        if args == ["issue", "comment"]:
            assert payload is not None and payload["number"] == 42
            return 0, json.dumps({"url": "https://github.com/o/r/issues/42#c1"}), ""
        raise AssertionError(f"Unexpected gh call: {args}")

    monkeypatch.setattr(fmt, "run_gh_cli", fake_gh)
    res = rep.submit_report_local({
        "repo": "o/r", "title": "Hook crash", "component": "hooks",
        "summary": "again", "repro": "", "expected": "", "actual": "", "logs": "KeyError: x",
        "labels": [], "assignees": [], "no_dedup": False, "fingerprint": fp,
        "ctx": {"hc_machine": "linux-node", "os": "Linux", "hc_terminal_id": "redacted", "plugin_version": "2.30.0", "omo_ai_version": "5.1.164"},
    })
    assert res["ok"] is True and res["action"] == "commented" and res["issue_number"] == 42
    assert ["issue", "create"] not in calls


def test_issue_reporter_creates_new_issue_without_default_assignee(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: Dict[str, object] = {}

    def fake_gh(args: List[str], payload: Optional[Dict[str, object]] = None, timeout: int = 30) -> Tuple[int, str, str]:
        if args == ["api", "rest"]:
            return 0, json.dumps({"items": []}), ""
        if args == ["issue", "create"]:
            captured["payload"] = payload
            return 0, json.dumps({"number": 77, "url": "https://github.com/o/r/issues/77"}), ""
        raise AssertionError(f"Unexpected gh call: {args}")

    monkeypatch.setattr(fmt, "run_gh_cli", fake_gh)
    res = rep.submit_report_local({
        "repo": "o/r", "title": "MCP timeout", "component": "mcp",
        "summary": "hangs", "repro": "run", "expected": "fast", "actual": "timeout", "logs": "timeout",
        "labels": ["fleet"], "assignees": [], "no_dedup": False, "fingerprint": "abcdef012345",
        "ctx": {"hc_machine": "win-node", "os": "Windows", "hc_terminal_id": "redacted", "plugin_version": "2.30.0", "omo_ai_version": "5.1.164"},
    })
    assert res["ok"] is True and res["action"] == "created" and res["issue_number"] == 77
    assert captured["payload"]["labels"] == ["bug", "auto-reported", "fleet"]
    assert "assignees" not in captured["payload"]


def test_issue_reporter_hc_relay_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    seen_cmd: List[str] = []
    monkeypatch.setattr(rep.shutil, "which", lambda _name, **_kw: "/usr/bin/hc")
    monkeypatch.setattr(rep, "_list_relay_machines", lambda: ["relay-a", "workstation-a"])

    def fake_run(cmd: List[str], **_kw: object) -> object:
        seen_cmd.extend(cmd)
        b64 = cmd[-1].split("--payload-b64 ", 1)[1]
        assert json.loads(base64.b64decode(b64).decode("utf-8"))["title"] == "isolated-node bug"

        class Proc:
            returncode = 0
            stdout = json.dumps({"ok": True, "action": "created", "issue_number": 9, "url": "https://example/9", "fingerprint": "111122223333"})
            stderr = ""

        return Proc()

    monkeypatch.setattr(rep.subprocess, "run", fake_run)
    res = rep.relay_via_hc({
        "repo": "o/r", "title": "isolated-node bug", "component": "cli",
        "summary": "s", "repro": "", "expected": "", "actual": "", "logs": "",
        "labels": [], "assignees": [], "no_dedup": False, "fingerprint": "111122223333", "ctx": {},
    })
    assert res["ok"] is True and res["relayed_via"] == "relay-a" and res["issue_number"] == 9
    assert seen_cmd[0:4] == ["/usr/bin/hc", "exec", "--on", "relay-a"]


def _patch_cfg(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(md, "load_config", lambda: {
        "repo": "owner/repo",
        "allowed_authors": ["owner"],
        "target_machine": "workstation-a",
        "preferred_terminal": "t1a",
        "fallback_terminal_name": "agy-omo-maintainer",
        "conversation_id": "conv-123",
        "repo_cwd": "/repo",
        "keep_terminal": True,
        "agy_bin": "agy-omo",
        "relay_machines": ["relay-a"],
    })


def test_dispatch_rejects_unconfigured_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(md, "load_config", md.default_config)
    rc, res = md.dispatch_issue(1)
    assert rc == 2 and res["status"] == "unconfigured_channel"


def test_dispatch_rejects_untrusted_author_and_skips_handled(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_cfg(monkeypatch)
    hc_calls: List[List[str]] = []
    monkeypatch.setattr(md, "_run_hc", lambda args, **_kw: hc_calls.append(args) or (0, "", ""))

    monkeypatch.setattr(md, "_fetch_issue", lambda _r, _n: ({"number": 1, "author": "stranger", "state": "open", "labels": []}, ""))
    rc, res = md.dispatch_issue(1)
    assert rc == 2 and res["status"] == "rejected_untrusted_author"
    assert hc_calls == []

    monkeypatch.setattr(md, "_fetch_issue", lambda _r, _n: ({"number": 2, "author": "owner", "state": "open", "labels": ["gonow:dispatched"]}, ""))
    rc2, res2 = md.dispatch_issue(2)
    assert rc2 == 0 and res2["status"] == "already_handled"


def test_dispatch_offline_does_not_label(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_cfg(monkeypatch)
    gh_calls: List[List[str]] = []
    monkeypatch.setattr(md, "_fetch_issue", lambda _r, _n: ({"number": 3, "author": "owner", "state": "open", "labels": [], "title": "t"}, ""))
    monkeypatch.setattr(md, "_is_local_target", lambda _m: False)
    monkeypatch.setattr(md, "_machine_connected", lambda _m: False)
    monkeypatch.setattr(fmt, "run_gh_cli", lambda args, **_kw: gh_calls.append(args) or (0, "{}", ""))
    rc, res = md.dispatch_issue(3)
    assert rc == 3 and res["status"] == "target_offline"
    assert gh_calls == []


def test_dispatch_three_tiers(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_cfg(monkeypatch)
    monkeypatch.setattr(md, "_is_local_target", lambda _m: False)
    monkeypatch.setattr(md, "_machine_connected", lambda _m: True)
    monkeypatch.setattr(md, "_fetch_issue", lambda _r, _n: ({"number": 5, "author": "owner", "state": "open", "labels": [], "title": "Bug", "url": "https://x/5"}, ""))

    hc_calls: List[List[str]] = []
    gh_calls: List[Tuple[List[str], object]] = []
    monkeypatch.setattr(md, "_run_hc", lambda args, **_kw: hc_calls.append(args) or (0, "{}", ""))
    monkeypatch.setattr(fmt, "run_gh_cli", lambda args, payload=None, **_kw: gh_calls.append((args, payload)) or (0, "{}", ""))

    monkeypatch.setattr(md, "_hc_get", lambda addr: {"state": "live", "keep": True, "foreground": {"name": "agy"}} if addr == "workstation-a/t1a" else None)
    rc1, res1 = md.dispatch_issue(5)
    assert rc1 == 0 and res1["mode"] == "sent_preferred_terminal" and res1["target"] == "workstation-a/t1a"
    assert hc_calls[0][0:3] == ["send", "--json", "workstation-a/t1a"]
    assert gh_calls[0][0] == ["issue", "edit"] and gh_calls[0][1]["addLabels"] == ["gonow:dispatched"]
    assert gh_calls[1][0] == ["issue", "comment"]
    cbody = str(gh_calls[1][1]["body"])
    assert "workstation-a" not in cbody and "t1a" not in cbody and "/maintainer` (`sent_preferred_terminal`)" in cbody

    hc_calls.clear()
    monkeypatch.setattr(md, "_hc_get", lambda addr: {"state": "live", "status": {"app": "antigravity"}} if addr == "workstation-a/agy-omo-maintainer" else {"state": "finished"})
    rc2, res2 = md.dispatch_issue(5)
    assert rc2 == 0 and res2["mode"] == "sent_fallback_terminal" and res2["target"] == "workstation-a/agy-omo-maintainer"
    assert hc_calls[0][0:3] == ["send", "--json", "workstation-a/agy-omo-maintainer"]

    hc_calls.clear()
    monkeypatch.setattr(md, "_hc_get", lambda _addr: None)
    monkeypatch.setattr(md, "_conversation_db_exists", lambda _cfg, _local: True)
    rc3, res3 = md.dispatch_issue(5)
    assert rc3 == 0 and res3["mode"] == "spawned_maintainer_session"
    assert "--on" in hc_calls[0] and "--keep" in hc_calls[0] and "--conversation" in hc_calls[0]

    hc_calls.clear()
    monkeypatch.setattr(md, "_conversation_db_exists", lambda _cfg, _local: False)
    rc4, _ = md.dispatch_issue(5)
    assert rc4 == 0 and "--conversation" not in hc_calls[0]
