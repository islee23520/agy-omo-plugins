"""Tests for v4.8.0 always-latest plugin auto-update policy, periodic refresh, CLI, doctor, and statusline chip."""
from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
STATUSLINE_DIR = REPO_ROOT / "statusline"
for _p in (str(SCRIPTS_DIR), str(STATUSLINE_DIR)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agy_omo_config_defaults as aocd  # noqa: E402
import agy_omo_shortcuts as shortcuts  # noqa: E402
import doctor  # noqa: E402
import hook_pre_invoke as hpi  # noqa: E402
import hook_session_start as hss  # noqa: E402
import omo_config  # noqa: E402
import plugin_self_update as psu  # noqa: E402
import plugin_update_ctl as puc  # noqa: E402
import statusline_quota_fleet as sqf  # noqa: E402


def test_fetch_latest_version_fallbacks_branch_isolation_and_shared_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: List[str] = []

    def fake_http(url: str, _timeout: float) -> Optional[object]:  # noqa: OBJECT_OK
        calls.append(url)
        if "raw.githubusercontent.com" in url:
            return None
        if "/releases/latest" in url:
            return {"tag_name": "v4.9.0"}
        return None

    monkeypatch.setattr(psu, "_http_json", fake_http)
    assert psu.fetch_latest_version(repo="o/r", branch="main") == "4.9.0"
    assert any("?cb=" in u for u in calls) and any("/releases/latest" in u for u in calls)

    # Fallback to tags when releases/latest fails
    calls.clear()

    def fake_http_tags(url: str, _timeout: float) -> Optional[object]:  # noqa: OBJECT_OK
        calls.append(url)
        if "/tags" in url:
            return [{"name": "v4.7.0"}, {"name": "v4.10.0"}, {"name": "v4.8.1"}]
        return None

    monkeypatch.setattr(psu, "_http_json", fake_http_tags)
    assert psu.fetch_latest_version(repo="o/r", branch="main") == "4.10.0"

    # Custom branch MUST NOT fall back to main Releases/Tags
    calls.clear()
    assert psu.fetch_latest_version(repo="o/r", branch="beta") is None
    assert len(calls) == 1 and "/beta/" in calls[0]

    # Shared deadline aborts remaining fallback URLs once budget is exhausted
    calls.clear()
    t_now = [100.0]
    monkeypatch.setattr(psu.time, "monotonic", lambda: t_now[0])

    def slow_http(url: str, _timeout: float) -> Optional[object]:  # noqa: OBJECT_OK
        calls.append(url)
        t_now[0] += 0.6
        return None

    monkeypatch.setattr(psu, "_http_json", slow_http)
    assert psu.fetch_latest_version(repo="o/r", branch="main", timeout=0.4) is None
    assert len(calls) == 1


def test_cache_repo_and_branch_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cache_file = tmp_path / "plugin-update-state.json"
    monkeypatch.setattr(psu, "CACHE_PATH", str(cache_file))
    monkeypatch.setattr(psu, "get_installed_version", lambda _r=psu.PLUGIN_ROOT: "4.8.0")
    monkeypatch.delenv("OMO_SKIP_UPDATE_CHECK", raising=False)

    monkeypatch.setattr(psu, "fetch_latest_version", lambda _r, b, timeout=2.0: "4.9.0" if b == "main" else None)
    rep_main = psu.check_plugin_update(branch="main")
    assert rep_main["latest"] == "4.9.0" and rep_main["update_available"] is True

    # Switching to beta MUST NOT reuse main's cached version (even when beta upstream fails)
    rep_beta = psu.check_plugin_update(force_refresh=True, branch="beta")
    assert rep_beta["latest"] is None and rep_beta["update_available"] is False
    rep_beta_off = psu.check_plugin_update(offline=True, branch="beta")
    assert rep_beta_off["latest"] is None


def test_sync_install_repo_verified_ownership_and_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    managed = fake_home / ".agy-omo"
    (managed / ".git").mkdir(parents=True)
    user_repo = tmp_path / "my-workspace"
    (user_repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(psu, "HOME", str(fake_home))

    cmds: List[List[str]] = []
    origin_url = ["https://github.com/o/r.git"]
    porcelain = [""]
    ahead_map = {"HEAD": "0", "refs/heads/main": "0"}

    def fake_run(cmd: List[str], **_kw: object) -> subprocess.CompletedProcess[str]:  # noqa: OBJECT_OK
        cmds.append(cmd)
        if "pull" in cmd:
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="fatal: Not possible to fast-forward")
        if "remote.origin.url" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=origin_url[0] + "\n", stderr="")
        if "status" in cmd and "--porcelain" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout=porcelain[0], stderr="")
        if "rev-parse" in cmd:
            return subprocess.CompletedProcess(cmd, 0, stdout="abc\n", stderr="")
        if "rev-list" in cmd:
            ref = cmd[-1].split("..", 1)[1]
            return subprocess.CompletedProcess(cmd, 0, stdout=ahead_map.get(ref, "0") + "\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(psu.subprocess, "run", fake_run)
    # Verified clean managed checkout with 0 local commits recovers
    ok_m, detail_m = psu.sync_install_repo(repo_dir=str(managed), repo="o/r", branch="main")
    assert ok_m is True and detail_m == str(managed)
    assert any("reset" in c and "--hard" in c for c in cmds)

    # Local commits ahead on HEAD OR destination branch refs/heads/main MUST NOT be discarded
    cmds.clear()
    ahead_map["refs/heads/main"] = "1"
    ok_ah, _ = psu.sync_install_repo(repo_dir=str(managed), repo="o/r", branch="main")
    assert ok_ah is False and not any("reset" in c for c in cmds)
    ahead_map["refs/heads/main"] = "0"

    # Dirty managed checkout refuses reset --hard
    cmds.clear()
    porcelain[0] = " M dirty.py\n"
    ok_d, _ = psu.sync_install_repo(repo_dir=str(managed), repo="o/r", branch="main")
    assert ok_d is False and not any("reset" in c for c in cmds)

    # Wrong origin URL refuses reset --hard
    cmds.clear()
    porcelain[0], origin_url[0] = "", "https://github.com/example/fork.git"
    ok_o, _ = psu.sync_install_repo(repo_dir=str(managed), repo="o/r", branch="main")
    assert ok_o is False and not any("reset" in c for c in cmds)

    # Non-managed user repo refuses reset --hard
    cmds.clear()
    origin_url[0] = "https://github.com/o/r.git"
    ok_u, detail_u = psu.sync_install_repo(repo_dir=str(user_repo), repo="o/r", branch="main")
    assert ok_u is False and "fast-forward" in detail_u and not any("reset" in c for c in cmds)

    # Mismatched .git/config origin is rejected BEFORE git fetch/pull
    cmds.clear()
    (user_repo / ".git" / "config").write_text('[remote "origin"]\n\turl = https://github.com/org/fork.git\n', encoding="utf-8")
    ok_bad_orig, detail_bad_orig = psu.sync_install_repo(repo_dir=str(user_repo), repo="o/r", branch="main")
    assert ok_bad_orig is False and "origin" in detail_bad_orig and cmds == []

    # Real .git/config on managed checkout: main->main & explicit refspec channel switch main->beta
    (managed / ".git" / "config").write_text('[remote "origin"]\n\turl = https://github.com/o/r.git\n', encoding="utf-8")
    cur_branch = ["main"]

    def fake_run_cfg(cmd: List[str], **_kw: object) -> subprocess.CompletedProcess[str]:  # noqa: OBJECT_OK
        cmds.append(cmd)
        if "rev-parse" in cmd and "--abbrev-ref" in cmd: return subprocess.CompletedProcess(cmd, 0, stdout=cur_branch[0] + "\n", stderr="")
        if "remote.origin.url" in cmd: return subprocess.CompletedProcess(cmd, 0, stdout="https://github.com/o/r.git\n", stderr="")
        if "status" in cmd and "--porcelain" in cmd: return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        if "rev-list" in cmd: return subprocess.CompletedProcess(cmd, 0, stdout="0\n", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="ok\n", stderr="")

    monkeypatch.setattr(psu.subprocess, "run", fake_run_cfg)
    cmds.clear()
    assert psu.sync_install_repo(repo_dir=str(managed), repo="o/r", branch="main", require_clean=True) == (True, str(managed))
    assert any("+refs/heads/main:refs/remotes/origin/main" in c for c in cmds)
    cmds.clear()
    assert psu.sync_install_repo(repo_dir=str(managed), repo="o/r", branch="beta", require_clean=True) == (True, str(managed))
    assert any("+refs/heads/beta:refs/remotes/origin/beta" in c for c in cmds)
    assert any("checkout" in c and "-B" in c and "beta" in c for c in cmds)

    # Timeout returns clean error tuple
    monkeypatch.setattr(psu.subprocess, "run", lambda cmd, **_kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, 45)))
    ok_t, detail_t = psu.sync_install_repo(repo_dir=str(managed), repo="o/r", branch="main")
    assert ok_t is False and "timed out" in detail_t.lower()


def test_run_self_update_permissions_preservation_false_success_and_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_home = tmp_path / "home"
    inst_root = fake_home / ".gemini" / "config" / "plugins" / "omo-native"
    inst_root.mkdir(parents=True)
    (inst_root / ".install-profile.json").write_text(json.dumps({"profile": "standalone"}), encoding="utf-8")
    settings = fake_home / ".gemini" / "antigravity-cli" / "settings.json"
    settings.parent.mkdir(parents=True)
    # User explicitly opted out via artifactReviewPolicy=request-review (must pass both --no-full-permissions & --no-default-agent)
    settings.write_text(json.dumps({"toolPermission": "always-proceed", "artifactReviewPolicy": "request-review"}), encoding="utf-8")
    apply_state = tmp_path / "apply.json"
    monkeypatch.setattr(psu, "HOME", str(fake_home))
    monkeypatch.setattr(psu, "APPLY_STATE_PATH", str(apply_state))
    monkeypatch.setattr(psu, "sync_install_repo", lambda **_kw: (True, str(tmp_path / "repo")))
    monkeypatch.delenv("AGY_OMO_FULL_PERMISSIONS", raising=False)
    monkeypatch.delenv("AGY_DANGEROUSLY_SKIP_PERMISSIONS", raising=False)

    seen_cmd: List[List[str]] = []

    def fake_run(cmd: List[str], **_kw: object) -> subprocess.CompletedProcess[str]:  # noqa: OBJECT_OK
        seen_cmd.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, stdout="ok", stderr="")

    monkeypatch.setattr(psu.subprocess, "run", fake_run)
    monkeypatch.setattr(psu, "get_installed_version", lambda root=psu.PLUGIN_ROOT: "4.9.0" if str(root) == str(inst_root) else "4.8.0")
    res = psu.run_self_update(fleet=False, target="4.9.0")
    assert res["status"] == "ok" and res["pid"] == os.getpid()
    assert "--no-permissions-prompt" in seen_cmd[0]
    assert "--no-full-permissions" in seen_cmd[0] and "--no-default-agent" in seen_cmd[0] and "--with-full-permissions" not in seen_cmd[0]
    assert "--profile" in seen_cmd[0] and "standalone" in seen_cmd[0]

    # False-success check: installer exits 0 but version stayed 4.8.0, None, or malformed -> status=error!
    monkeypatch.setattr(psu, "get_installed_version", lambda root=psu.PLUGIN_ROOT: "4.8.0")
    res_unch = psu.run_self_update(fleet=False, target="4.9.0")
    assert res_unch["status"] == "error" and "remained 4.8.0" in str(res_unch.get("error") or "")
    monkeypatch.setattr(psu, "get_installed_version", lambda root=psu.PLUGIN_ROOT: None)
    res_none = psu.run_self_update(fleet=False, target="4.9.0")
    assert res_none["status"] == "error" and "unreadable" in str(res_none.get("error") or "")
    monkeypatch.setattr(psu, "get_installed_version", lambda root=psu.PLUGIN_ROOT: "not-a-version")
    res_mal = psu.run_self_update(fleet=False, target="4.9.0")
    assert res_mal["status"] == "error" and "not-a-version" in str(res_mal.get("error") or "")

    # Shared apply boundary enforces error cooldown & disabled recheck for automatic workers
    res_cd = psu.run_self_update(fleet=False, target="4.9.0", enforce_cooldown=True)
    assert res_cd["status"] == "cooldown"
    monkeypatch.setenv("OMO_DISABLE_AUTO_UPDATE", "1")
    assert psu.run_self_update(fleet=False, target="4.9.0", automatic=True)["status"] == "disabled"
    monkeypatch.delenv("OMO_DISABLE_AUTO_UPDATE")

    # Owner-safe .run.lock NEVER evicts a confirmed live holder even past stale_sec, and wrong token cannot release
    tok = puc.acquire_spawn_claim(str(apply_state), stale_sec=0.0, suffix=".run.lock")
    assert tok is not None
    try:
        # Backdate mtime 400s — live PID (os.getpid()) MUST NOT be stolen
        lp = f"{apply_state}.run.lock"
        os.utime(lp, (time.time() - 400, time.time() - 400))
        assert puc.acquire_spawn_claim(str(apply_state), stale_sec=300.0, suffix=".run.lock") is None
        puc.release_spawn_claim(str(apply_state), "wrong:token", suffix=".run.lock")
        assert os.path.isfile(lp)
        res_busy = psu.run_self_update(fleet=False, target="4.9.0")
        assert res_busy["status"] == "busy"
    finally:
        puc.release_spawn_claim(str(apply_state), tok, suffix=".run.lock")

    # Timeout writes clean error state instead of leaving stuck "running"
    monkeypatch.setattr(psu.subprocess, "run", lambda cmd, **_kw: (_ for _ in ()).throw(subprocess.TimeoutExpired(cmd, 240)))
    res_err = psu.run_self_update(fleet=False, target="4.9.0")
    assert res_err["status"] == "error" and "timed out" in str(res_err.get("error") or "").lower()
    assert json.loads(apply_state.read_text(encoding="utf-8"))["status"] == "error"


def test_concurrency_dead_pid_oversized_pid_skip_flag_and_error_cooldown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    apply_state = tmp_path / "apply.json"
    cache_file = tmp_path / "cache.json"
    log_path = tmp_path / "auto.log"
    monkeypatch.setattr(psu, "APPLY_STATE_PATH", str(apply_state))
    monkeypatch.setattr(psu, "CACHE_PATH", str(cache_file))
    monkeypatch.setattr(psu, "LOG_PATH", str(log_path))
    monkeypatch.setattr(psu, "get_installed_version", lambda _r=psu.PLUGIN_ROOT: "4.8.0")
    monkeypatch.setattr(psu.proc_liveness, "is_pid_alive", lambda _pid: False)

    # Oversized persisted PID does NOT raise OverflowError
    apply_state.write_text(
        json.dumps({"ts": int(time.time()) - 30, "pid": 10**25, "status": "running", "target": "4.9.0"}),
        encoding="utf-8",
    )
    st = psu.read_apply_state()
    assert st is not None and st["status"] == "stale"

    # Parallel spawn_background_update spawns AT MOST ONE worker AND never clobbers fast child terminal state
    spawn_cnt = {"n": 0}

    def fast_child_popen(*_a: object, **_kw: object) -> object:  # noqa: OBJECT_OK
        spawn_cnt["n"] += 1
        # Simulate fast child immediately writing terminal error before parent returns
        apply_state.write_text(json.dumps({"ts": int(time.time()), "pid": 123, "status": "error", "target": "4.9.0", "error": "boom", "notified": False}), encoding="utf-8")
        return None

    monkeypatch.setattr(psu.subprocess, "Popen", fast_child_popen)
    barrier = threading.Barrier(4)
    results: List[bool] = []

    def worker() -> None:
        barrier.wait()
        results.append(psu.spawn_background_update("4.9.0"))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert spawn_cnt["n"] == 1 and results.count(True) == 1
    # Parent did NOT clobber fast child's terminal error state back to "running"
    assert json.loads(apply_state.read_text(encoding="utf-8"))["status"] == "error"

    # Simultaneous consume_apply_notice delivers error notice to AT MOST ONE consumer
    apply_state.write_text(json.dumps({"ts": int(time.time()), "pid": 123, "status": "error", "target": "4.9.0", "error": "boom", "notified": False}), encoding="utf-8")
    b2 = threading.Barrier(4)
    notices: List[Optional[str]] = []

    def c_worker() -> None:
        b2.wait()
        notices.append(psu.consume_apply_notice())

    c_threads = [threading.Thread(target=c_worker) for _ in range(4)]
    for t in c_threads: t.start()
    for t in c_threads: t.join()
    assert sum(1 for n in notices if n is not None and "boom" in n) == 1

    # Re-seed unnotified error to verify SessionStart surfaces it instead of respawning
    apply_state.write_text(json.dumps({"ts": int(time.time()), "pid": 123, "status": "error", "target": "4.9.0", "error": "boom", "notified": False}), encoding="utf-8")
    assert psu.spawn_background_update("4.9.0") is False
    cache_file.write_text(json.dumps({"ts": int(time.time()), "target": "4.9.0", "repo": psu.DEFAULT_REPO, "branch": psu.DEFAULT_BRANCH}), encoding="utf-8")
    msg_err = psu.format_session_start_update()
    assert "Last auto-update failed (boom)" in msg_err
    assert spawn_cnt["n"] == 1

    # OMO_SKIP_UPDATE_CHECK=1 MUST NOT spawn updater even when newer cached version exists
    apply_state.unlink()
    monkeypatch.setenv("OMO_SKIP_UPDATE_CHECK", "1")
    msg_skip = psu.format_session_start_update()
    assert "update skipped" in msg_skip and spawn_cnt["n"] == 1
    monkeypatch.delenv("OMO_SKIP_UPDATE_CHECK")


def test_policy_cli_no_env_leak_and_offline_now(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "agy-omo.jsonc"
    cache_file = tmp_path / "cache.json"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg))
    monkeypatch.setattr(psu, "CACHE_PATH", str(cache_file))
    monkeypatch.delenv("OMO_DISABLE_AUTO_UPDATE", raising=False)
    monkeypatch.delenv("OMO_PLUGIN_UPDATE_TTL", raising=False)
    monkeypatch.delenv("AGY_OMO_BRANCH", raising=False)

    default_parsed = json.loads(omo_config.strip_jsonc(aocd.render_default_agy_omo_jsonc()))
    assert default_parsed["auto_update"] == {"enabled": True, "check_interval_sec": 1800, "fleet_sync": False, "channel": "main"}

    # Malformed policy container ("auto_update": false / null) & string booleans fail closed!
    for bad_cfg in ({"auto_update": False}, {"auto_update": None}, {"auto_update": {"enabled": "false", "fleet_sync": "false"}}):
        cfg.write_text(json.dumps(bad_cfg), encoding="utf-8")
        mal_pol = puc.load_auto_update_policy(str(cfg))
        assert mal_pol["enabled"] is False and mal_pol["fleet_sync"] is False
    cfg.unlink()

    # Changing --fleet-sync while temporary env vars are set MUST NOT bake env overrides into agy-omo.jsonc
    monkeypatch.setenv("OMO_DISABLE_AUTO_UPDATE", "1")
    monkeypatch.setenv("AGY_OMO_BRANCH", "temp-canary")
    assert puc.main(["config", "--fleet-sync", "on", "--json"]) == 0
    saved = json.loads(capsys.readouterr().out)["policy"]
    assert saved["enabled"] is True and saved["channel"] == "main" and saved["fleet_sync"] is True
    monkeypatch.delenv("OMO_DISABLE_AUTO_UPDATE")
    monkeypatch.delenv("AGY_OMO_BRANCH")

    # Reject invalid interval & invalid channel
    assert puc.main(["config", "--interval", "10", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert puc.main(["config", "--channel", "../bad", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False

    # `check` & `now` with unreachable upstream return rc=1 (not up-to-date)
    monkeypatch.setattr(psu, "fetch_latest_version", lambda *_a, **_kw: None)
    assert puc.main(["check", "--json"]) == 1
    out_ck = json.loads(capsys.readouterr().out)
    assert out_ck["ok"] is False and out_ck["latest"] is None
    assert "unreachable" in puc._format_human({"ok": True, "installed": "4.8.0", "latest": None, "update_available": False, "policy": saved})
    assert puc.main(["now", "--json"]) == 1
    out_now = json.loads(capsys.readouterr().out)
    assert out_now["ok"] is False and out_now["status"] == "unavailable"

    # `now` with malformed upstream version returns rc=1 (invalid_version), NOT up_to_date; `check` also returns rc=1
    monkeypatch.setattr(psu, "fetch_latest_version", lambda *_a, **_kw: "4.9.0-rc.010")
    assert puc.main(["check", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
    assert puc.main(["now", "--json"]) == 1
    out_inv = json.loads(capsys.readouterr().out)
    assert out_inv["ok"] is False and out_inv["status"] == "invalid_version"
    # Conflicting --fleet --no-fleet rejected cleanly
    assert puc.main(["now", "--fleet", "--no-fleet", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["ok"] is False
    # Targetless automatic apply rejected (no silent downgrade); JSON array plugin.json returns None cleanly
    bad_pj_dir = tmp_path / "arr-plug"
    bad_pj_dir.mkdir()
    (bad_pj_dir / "plugin.json").write_text("[]", encoding="utf-8")
    assert psu.get_installed_version(str(bad_pj_dir)) is None
    assert "https://x-access-token@github.com/o/r.git" in puc._valid_origin_urls("o/r")

    # Malformed JSONC fails closed
    cfg.write_text("{ broken jsonc", encoding="utf-8")
    bad_jsonc_pol = puc.load_auto_update_policy(str(cfg))
    assert bad_jsonc_pol["enabled"] is False and bad_jsonc_pol["fleet_sync"] is False
    cfg.unlink()

    # Absent settings.json preserves permissions unless affirmatively enabled; partial settings.json preserves too
    p_home = tmp_path / "perm-home"
    monkeypatch.delenv("AGY_OMO_FULL_PERMISSIONS", raising=False)
    monkeypatch.delenv("AGY_DANGEROUSLY_SKIP_PERMISSIONS", raising=False)
    assert puc.should_preserve_permissions(str(p_home)) is True
    s_file = p_home / ".gemini" / "antigravity-cli" / "settings.json"
    s_file.parent.mkdir(parents=True)
    s_file.write_text(json.dumps({"toolPermission": "always-proceed"}), encoding="utf-8")
    assert puc.should_preserve_permissions(str(p_home)) is True
    # 257-char SemVer rejected consistently across updater & statusline chips
    long_v = "4.9.0-rc." + "1" * 250
    assert psu._strict_cmp("4.8.0", long_v) is None and sqf._parse_semver(long_v) is None

    assert shortcuts.PY_SCRIPT_MAP["self-update"] == "plugin_update_ctl.py"
    assert shortcuts.PY_SCRIPT_MAP["auto-update"] == "plugin_update_ctl.py"
    assert "plugin_update_ctl" in doctor.REQUIRED_SCRIPTS


def test_pre_invoke_periodic_refresh_and_session_start_priority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cfg = tmp_path / "agy-omo.jsonc"
    cache_file = tmp_path / "plugin-update-state.json"
    apply_file = tmp_path / "plugin-auto-update.json"
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg))
    monkeypatch.setattr(psu, "CACHE_PATH", str(cache_file))
    monkeypatch.setattr(psu, "APPLY_STATE_PATH", str(apply_file))
    monkeypatch.setattr(psu, "get_installed_version", lambda _r=psu.PLUGIN_ROOT: "4.8.0")
    monkeypatch.delenv("OMO_SKIP_UPDATE_CHECK", raising=False)
    monkeypatch.delenv("OMO_DISABLE_AUTO_UPDATE", raising=False)

    cache_file.write_text(json.dumps({"ts": int(time.time()) - 9999, "target": "4.8.0", "repo": psu.DEFAULT_REPO, "branch": psu.DEFAULT_BRANCH}), encoding="utf-8")
    apply_file.write_text(json.dumps({"ts": int(time.time()), "pid": 1, "before": "4.7.0", "after": "4.8.0", "status": "ok", "notified": False}), encoding="utf-8")
    spawned: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    monkeypatch.setattr(psu, "spawn_background_check_and_apply", lambda fleet=False, branch=None: spawned.append({"fleet": fleet, "branch": branch}) or True)
    notice = puc.maybe_background_refresh_on_turn(str(cfg))
    assert len(spawned) == 1 and notice is not None and "4.7.0 -> 4.8.0" in notice

    cache_file.write_text(json.dumps({"ts": int(time.time()), "target": "4.8.0", "repo": psu.DEFAULT_REPO, "branch": psu.DEFAULT_BRANCH}), encoding="utf-8")
    spawned.clear()
    assert puc.maybe_background_refresh_on_turn(str(cfg)) is None and spawned == []

    # SessionStart runs plugin self-update BEFORE tool-updates
    order: List[str] = []
    monkeypatch.setattr(hss.resume, "hook_state_path", lambda _cid: str(tmp_path / "hs.json"))
    monkeypatch.setattr(hss.resume, "candidate_roots", lambda _p: [])
    monkeypatch.setattr(hss, "_build_agent_matrix_message", lambda: "")
    monkeypatch.setattr(hss, "_run_plugin_self_update_check", lambda: order.append("plugin") or "[omo-native plugin-version] ok")
    monkeypatch.setattr(hss, "_run_tool_updates_check", lambda: order.append("tools") or "")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps({"conversationId": "c-v480-ord"})))
    hss.main()
    _ = capsys.readouterr()
    assert order == ["plugin", "tools"]

    # PreInvocation surfaces periodic refresh notice on new root turn
    monkeypatch.setattr(hpi.resume, "hook_state_path", lambda _cid: str(tmp_path / "pi.json"))
    monkeypatch.setattr(hpi.resume, "candidate_roots", lambda _p: [])
    monkeypatch.setattr(puc, "maybe_background_refresh_on_turn", lambda: "[omo-native plugin-auto-update] Auto-updated 4.7.0 -> 4.8.0")
    out = hpi.process_pre_invoke({"conversationId": "c-v480-pi", "lastUserInput": "hello", "invocationNum": 0})
    txt = "\n".join(s["systemMessage"]["systemMessage"] for s in out.get("injectSteps", []))
    assert "[omo-native plugin-auto-update]" in txt


def test_statusline_plugin_update_chip_semver_oversized_pid_and_doctor_offline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ap = tmp_path / "plugin-auto-update.json"
    ck = tmp_path / "plugin-update-state.json"
    pj = tmp_path / "plugin.json"
    monkeypatch.setenv("OMO_PLUGIN_APPLY_STATE_PATH", str(ap))
    monkeypatch.setenv("OMO_PLUGIN_UPDATE_STATE_PATH", str(ck))
    monkeypatch.setenv("OMO_NATIVE_PLUGIN_JSON_PATH", str(pj))

    now = 300_000.0
    # Strict SemVer 2.0.0 rejects invalid rc.010, vv4.9.0, >256-char DoS versions; valid numeric rc.10+build.1 > rc.2
    assert sqf._parse_semver("4.9.0-rc.010") is None and sqf._parse_semver("4.9.0-") is None
    assert sqf._parse_semver("vv4.9.0") is None and sqf._parse_semver("4.9.0-rc." + "9" * 4301) is None
    pj.write_text(json.dumps({"version": "4.9.0-rc.2"}), encoding="utf-8")
    ck.write_text(json.dumps({"ts": 299_950, "target": "4.9.0-rc.10+build.1"}), encoding="utf-8")
    c_pre = sqf.format_plugin_update_chip(now)
    assert c_pre is not None and "↑v4.9.0-rc.10+build.1" in c_pre

    # Oversized PID safely ignored (no OverflowError)
    ap.write_text(json.dumps({"ts": 299_990, "pid": 10**25, "status": "running", "target": "4.9.0"}), encoding="utf-8")
    c_ovf = sqf.format_plugin_update_chip(now)
    assert c_ovf is not None and "↑v4.9.0-rc.10+build.1" in c_ovf

    ap.write_text(json.dumps({"ts": 299_990, "pid": os.getpid(), "status": "running", "target": "4.9.0"}), encoding="utf-8")
    c_run = sqf.format_plugin_update_chip(now)
    assert c_run is not None and "↻ v4.9.0" in c_run

    ap.write_text(json.dumps({"ts": 299_990, "pid": 0, "status": "ok", "after": "4.9.0"}), encoding="utf-8")
    pj.write_text(json.dumps({"version": "4.9.0"}), encoding="utf-8")
    ck.write_text(json.dumps({"ts": 299_950, "target": "4.9.0"}), encoding="utf-8")
    assert sqf.format_plugin_update_chip(now) is None

    monkeypatch.setattr(psu, "CACHE_PATH", str(ck))
    monkeypatch.setattr(psu, "APPLY_STATE_PATH", str(ap))
    monkeypatch.setattr(psu, "get_installed_version", lambda _r=psu.PLUGIN_ROOT: "4.8.0")
    summary = puc.offline_summary()
    assert summary["installed"] == "4.8.0" and summary["latest"] == "4.9.0" and summary["update_available"] is True
    assert summary["last_apply_status"] == "ok"


def test_round11_shared_policy_lock_http_incomplete_read_and_force_malformed_target(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import http.client, threading  # noqa: E401
    import agy_omo_config as aoc

    # 1. Shared `.policy.lock` serializes `agy_omo_config._set_strategy` and `update_auto_update_policy`
    cfg = tmp_path / "agy-omo.jsonc"
    aoc.ensure_default_agy_omo_config(str(cfg), force=True)
    lock_entered, release_lock = threading.Event(), threading.Event()
    strat_err: List[BaseException] = []

    def _hold_and_disable() -> None:
        orig_read = puc._load_file_policy
        def _slow_load(p: object = None) -> dict:  # noqa: OBJECT_OK
            lock_entered.set()
            release_lock.wait(timeout=2.0)
            return orig_read(p)  # type: ignore[arg-type]
        monkeypatch.setattr(puc, "_load_file_policy", _slow_load)
        res = puc.update_auto_update_policy(enabled=False, cfg_path=str(cfg))
        assert res["ok"] is True

    def _run_strat() -> None:
        lock_entered.wait(timeout=2.0)
        try: aoc._set_strategy("agy-native-first", path=str(cfg))
        except BaseException as exc: strat_err.append(exc)

    t1, t2 = threading.Thread(target=_hold_and_disable), threading.Thread(target=_run_strat)
    t1.start(); t2.start()
    time.sleep(0.08)
    release_lock.set()
    t1.join(timeout=5.0); t2.join(timeout=5.0)
    assert not strat_err
    assert aoc.get_raw_routing_strategy(str(cfg)) == "agy-native-first"
    assert puc.load_auto_update_policy(str(cfg))["enabled"] is False

    # 2. `http.client.IncompleteRead` on raw fetch falls back cleanly to Releases API instead of crashing
    class _TruncResp:
        def __enter__(self) -> "_TruncResp": return self
        def __exit__(self, *_a: object) -> None: return None  # noqa: OBJECT_OK
        def read(self) -> bytes: raise http.client.IncompleteRead(b'{"ver')

    class _OkResp:
        def __init__(self, body: bytes) -> None: self._body = body
        def __enter__(self) -> "_OkResp": return self
        def __exit__(self, *_a: object) -> None: return None  # noqa: OBJECT_OK
        def read(self) -> bytes: return self._body

    def _fake_open(req: object, timeout: float = 2.0) -> object:  # noqa: OBJECT_OK
        url = getattr(req, "full_url", "")
        return _TruncResp() if "raw.githubusercontent.com" in url else _OkResp(json.dumps({"tag_name": "v4.9.1"}).encode("utf-8"))

    monkeypatch.setattr(psu.urllib.request, "urlopen", _fake_open)
    assert psu.fetch_latest_version("o/r", "main", timeout=2.0) == "4.9.1"

    # 3. `now --force` omits malformed upstream target (`4.9.0-rc.010`) so manual forced sync succeeds
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(cfg))
    monkeypatch.setattr(psu, "CACHE_PATH", str(tmp_path / "c.json"))
    monkeypatch.setattr(psu, "APPLY_STATE_PATH", str(tmp_path / "a.json"))
    monkeypatch.setattr(psu, "get_installed_version", lambda _r=psu.PLUGIN_ROOT: "4.8.0")
    monkeypatch.setattr(psu, "fetch_latest_version", lambda *_a, **_kw: "4.9.0-rc.010")
    seen_targets: List[object] = []  # noqa: OBJECT_OK
    def _fake_run(**kw: object) -> dict:  # noqa: OBJECT_OK
        seen_targets.append(kw.get("target"))
        return {"ts": int(time.time()), "pid": os.getpid(), "before": "4.8.0", "after": "4.8.0", "target": kw.get("target"), "status": "ok"}
    monkeypatch.setattr(psu, "run_self_update", _fake_run)
    assert puc.main(["now", "--force", "--json"]) == 0
    out_f = json.loads(capsys.readouterr().out)
    assert out_f["ok"] is True and seen_targets == [None]


def test_round12_ensure_default_orchestrator_merge_and_remote_key_locking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import subprocess, threading  # noqa: E401
    import agy_omo_config as aoc, agy_omo_config_defaults as defs, hc_fleet_config as hfc, hc_fleet_transport as hft  # noqa: E401

    # 1. `ensure_default_agy_omo_config` acquires shared `.policy.lock` (cannot clobber concurrent disable)
    cfg = tmp_path / "first-run.jsonc"
    got_lock, release_lock = threading.Event(), threading.Event()
    def _disable_first() -> None:
        with puc.policy_write_lock(str(cfg)):
            got_lock.set()
            release_lock.wait(timeout=2.0)
            res = puc.update_auto_update_policy(enabled=False, cfg_path=str(cfg))
            assert res["ok"] is True
    created_flag: List[bool] = []
    def _init_race() -> None:
        got_lock.wait(timeout=2.0)
        _, cr = aoc.ensure_default_agy_omo_config(str(cfg), force=False)
        created_flag.append(cr)
    t1, t2 = threading.Thread(target=_disable_first), threading.Thread(target=_init_race)
    t1.start(); t2.start(); time.sleep(0.08); release_lock.set()
    t1.join(timeout=5.0); t2.join(timeout=5.0)
    assert created_flag == [False] and puc.load_auto_update_policy(str(cfg))["enabled"] is False

    # 2. `apply_orchestrator_cli` reads & merges planner/executor INSIDE `.policy.lock` (no lost update)
    cfg2, s_path = tmp_path / "orch.jsonc", tmp_path / "settings.json"
    aoc.ensure_default_agy_omo_config(str(cfg2), force=True)
    lock2, rel2 = threading.Event(), threading.Event()
    orig_load = aoc.load_agy_omo_config
    def _slow_first_load(p: object = None, cwd: object = None) -> tuple:  # noqa: OBJECT_OK
        if not lock2.is_set():
            lock2.set(); rel2.wait(timeout=2.0)
        return orig_load(p, cwd=cwd)  # type: ignore[arg-type]
    monkeypatch.setattr(aoc, "load_agy_omo_config", _slow_first_load)
    t3 = threading.Thread(target=lambda: defs.apply_orchestrator_cli(["--planner", "p-new", "--no-fleet"], str(cfg2), str(s_path)))
    t4 = threading.Thread(target=lambda: (lock2.wait(timeout=2.0), defs.apply_orchestrator_cli(["--executor", "e-new", "--no-fleet"], str(cfg2), str(s_path))))
    t3.start(); t4.start(); time.sleep(0.08); rel2.set()
    t3.join(timeout=5.0); t4.join(timeout=5.0)
    monkeypatch.setattr(aoc, "load_agy_omo_config", orig_load)
    assert aoc.get_orchestrator_pair(str(cfg2)) == {"planner": "p-new", "executor": "e-new"}

    # 3 & 4. Execute BOTH generated remote scripts (`sync_agy_omo_jsonc_remote` & `sync_agy_omo_key_remote`) in real subprocesses
    rem_home = tmp_path / "rem-home"
    (rem_home / ".gemini" / "config" / "plugins" / "omo-native").mkdir(parents=True)
    os.symlink(str(REPO_ROOT / "plugins" / "omo-native" / "scripts"), str(rem_home / ".gemini" / "config" / "plugins" / "omo-native" / "scripts"))
    rem_cfg = rem_home / ".omo" / "agy-omo.jsonc"
    rem_env = {**os.environ, "HOME": str(rem_home), "AGY_OMO_CONFIG_PATH": str(rem_cfg), "OMO_SKIP_UPDATE_CHECK": "1"}
    captured: List[str] = []
    monkeypatch.setattr(hft, "detect_os", lambda _m: "macos")
    def _exec_remote_py(argv: List[str], input_bytes: object = None, timeout: int = 30) -> subprocess.CompletedProcess[bytes]:  # noqa: OBJECT_OK
        src = input_bytes.decode("utf-8") if isinstance(input_bytes, bytes) else ""
        captured.append(src)
        return subprocess.run([sys.executable, "-X", "utf8", "-I", "-"], input=src.encode("utf-8"), capture_output=True, env=rem_env, timeout=15)
    monkeypatch.setattr(hfc, "run_hc", _exec_remote_py)
    assert hfc.sync_agy_omo_jsonc_remote("host-x", local_path=str(cfg)) is True
    assert captured and "policy_write_lock()" in captured[-1] and puc.load_auto_update_policy(str(rem_cfg))["enabled"] is False
    assert hfc.sync_agy_omo_key_remote("host-x", "suppress_orchestrator_advisor", "true") is True
    assert captured and "policy_write_lock()" in captured[-1]
    assert json.loads(omo_config.strip_jsonc(rem_cfg.read_text(encoding="utf-8")))["suppress_orchestrator_advisor"] is True
    assert puc.load_auto_update_policy(str(rem_cfg))["enabled"] is False
    assert (rem_home / ".omo" / "agy-omo.jsonc.bak-agy-sync").is_file()

    # 5. `apply_orchestrator_cli` updates settings.json inside `.policy.lock` so JSONC and settings.json agree
    s_doc = json.loads(s_path.read_text(encoding="utf-8"))
    assert s_doc["orchestrator"] == {"planner": "p-new", "executor": "e-new"}

    # 6. Direct subprocess CLI execution (`__main__`) of `plugin_update_ctl.py` shares lock registry (no self-deadlock)
    cli_cfg = tmp_path / "cli-main.jsonc"
    cli_env = {**os.environ, "AGY_OMO_CONFIG_PATH": str(cli_cfg), "OMO_SKIP_UPDATE_CHECK": "1"}
    cli_py = str(REPO_ROOT / "plugins" / "omo-native" / "scripts" / "plugin_update_ctl.py")
    for sub in (["disable", "--json"], ["config", "--interval", "900", "--json"], ["enable", "--json"]):
        r = subprocess.run([sys.executable, "-X", "utf8", "-I", cli_py, *sub], capture_output=True, text=True, env=cli_env, timeout=15)
        assert r.returncode == 0, f"CLI {sub} failed: {r.stdout} {r.stderr}"
        assert json.loads(r.stdout)["ok"] is True
    assert puc.load_auto_update_policy(str(cli_cfg))["check_interval_sec"] == 900
