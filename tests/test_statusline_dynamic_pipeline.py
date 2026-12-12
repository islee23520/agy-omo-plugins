from __future__ import annotations

import hashlib
import io
import json
import os
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
STATUSLINE_DIR = REPO_ROOT / "statusline"
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
for p in (str(STATUSLINE_DIR), str(SCRIPTS_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

import dag_store  # noqa: E402
import omo_workspace_scan as ws_scan  # noqa: E402
import statusline  # noqa: E402
import statusline_anim  # noqa: E402
import statusline_ctl  # noqa: E402
import statusline_dash  # noqa: E402
import statusline_dynamic  # noqa: E402
import statusline_graph  # noqa: E402
import statusline_prefs  # noqa: E402
import statusline_web  # noqa: E402
import title as sl_title  # noqa: E402


def _init_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, no_color: str = "1") -> tuple[Path, Path, Path]:
    surf = tmp_path / "surface"
    surf.mkdir(parents=True, exist_ok=True)
    prefs = tmp_path / "prefs.json"
    snap = tmp_path / "last.json"
    focus = tmp_path / "focus.json"
    settings = tmp_path / "settings.json"
    monkeypatch.setenv("OMO_STATUSLINE_PREFS_PATH", str(prefs))
    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(snap))
    monkeypatch.setenv("OMO_STATUSLINE_FOCUS_PATH", str(focus))
    monkeypatch.setenv("OMO_AGY_SETTINGS_PATH", str(settings))
    monkeypatch.setenv("OMO_AGENT_READINESS_PATH", str(tmp_path / "no-readiness.json"))
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "empty-mem"))
    monkeypatch.delenv("HC_TERMINAL_ID", raising=False)
    if no_color:
        monkeypatch.setenv("NO_COLOR", no_color)
    else:
        monkeypatch.delenv("NO_COLOR", raising=False)
        monkeypatch.setenv("TERM", "xterm-256color")
    return surf, prefs, settings


def test_smooth_animation_engine_shimmer_pulse_and_flow_edge(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    surf, _, _ = _init_env(tmp_path, monkeypatch, no_color="")
    sh = statusline_anim.shimmer_text("⚡ ultraworking...", 4, (245, 180, 45), (255, 250, 185), bold=True)
    assert "\u001b[1;38;2;" in sh
    assert statusline_prefs.strip_ansi(sh) == "⚡ ultraworking..."

    pg = statusline_anim.pulse_glyph("▶", 6, (200, 150, 40), (255, 240, 150), bold=True)
    assert "\u001b[1;38;2;" in pg and statusline_prefs.strip_ansi(pg) == "▶"

    for style in ("smooth", "minimal", "off"):
        for st in ("completed", "failed", "pending", "running"):
            edge = statusline_anim.flow_edge(5, st, anim_style=style)
            assert statusline_prefs.vis_width(edge) == 3

    bar_on = statusline_anim.shimmer_bar(4, 6, 3, (240, 190, 65), (255, 248, 185), active=True, anim_style="smooth")
    assert statusline_prefs.strip_ansi(bar_on) == "[████░░]"

    t0 = 1_700_000_000.0
    assert statusline_anim.next_smooth_phase(str(surf), "conv-off", t0, active=True, anim_style="off") == 0
    off_hash = hashlib.sha256(b"conv-off").hexdigest()[:24]
    assert not (surf / off_hash / "anim_state.json").exists()

    assert statusline_anim.PHASE_MOD == 12
    p0 = statusline_anim.next_smooth_phase(str(surf), "conv-s", t0, active=True, anim_style="smooth")
    p_hold = statusline_anim.next_smooth_phase(str(surf), "conv-s", t0 + 0.04, active=True, anim_style="smooth")
    p1 = statusline_anim.next_smooth_phase(str(surf), "conv-s", t0 + 0.10, active=True, anim_style="smooth")
    p2 = statusline_anim.next_smooth_phase(str(surf), "conv-s", t0 + 5.00, active=True, anim_style="smooth")
    assert (p0, p_hold, p1, p2) == (0, 0, 1, 2)

    monkeypatch.setenv("NO_COLOR", "1")
    assert statusline_anim.shimmer_text("working", 2, (1, 2, 3), (4, 5, 6)) == "working"
    assert statusline_ctl.run_cli(["anim", "off"]) == 0
    assert statusline_prefs.load_prefs()["anim_style"] == "off"
    assert statusline_ctl.run_cli(["anim", "smooth"]) == 0


def test_official_telemetry_chips_and_title_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _, _, settings = _init_env(tmp_path, monkeypatch, no_color="1")
    statusline_ctl.run_cli(["set", "show_ctx=on"])
    payload = {
        "terminal_width": 140,
        "conversation_id": "conv-tel",
        "conversation_title": "Build Pipeline Studio",
        "cwd": str(tmp_path),
        "model": {"display_name": "Gemini 4 Neon (High)"},
        "agent_state": "working",
        "tool_confirmation_pending": True,
        "pending_input_count": 2,
        "cycle_mode": "plan",
        "vim": {"mode": "NORMAL"},
        "sandbox": {"enabled": True},
        "exceeds_200k_tokens": True,
        "artifact_count": 3,
        "vcs": {"type": "git", "branch": "feat/pipeline", "dirty": True},
        "context_window": {"used_percentage": 64.0, "context_window_size": 1000000},
    }
    default_rendered = statusline.render(payload)
    for expected in ("WORKING", "⚠ CONFIRM", "queued:2", "Ctx 64%"):
        assert expected in default_rendered
    for hidden in ("mode:plan", "VIM:NORMAL", "sandbox:ON", ">200k", "art:3", "⎇ feat/pipeline*"):
        assert hidden not in default_rendered

    statusline_ctl.run_cli(["set", "show_ctx=on", "show_meta=on", "show_vcs=on"])
    rendered = statusline.render(payload)
    for expected in ("WORKING", "⚠ CONFIRM", "queued:2", "mode:plan", "VIM:NORMAL", "sandbox:ON", ">200k", "art:3", "⎇ feat/pipeline*", "Ctx 64%"):
        assert expected in rendered
    assert any(ch in rendered for ch in ("█", "▓", "▒", "░"))

    t_out = sl_title.render_title(payload)
    assert "\u001b[" not in t_out and "\n" not in t_out
    assert "Build Pipeline Studio" in t_out and "Gemini 4 Neon (High)" in t_out

    assert statusline_ctl.run_cli(["title", "on"]) == 0
    cfg = json.loads(settings.read_text(encoding="utf-8"))
    assert cfg["title"]["enabled"] is True and "title.py" in cfg["title"]["command"]
    assert statusline_ctl.run_cli(["title", "off"]) == 0
    assert json.loads(settings.read_text(encoding="utf-8"))["title"]["enabled"] is False


def test_dag_deps_wave_inference_styles_focus_and_workflow_meta(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    surf, _, _ = _init_env(tmp_path, monkeypatch, no_color="1")
    statusline_prefs.save_prefs({**statusline_prefs.load_prefs(), "show_subagents": True})  # opt in to native subagent rows
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    cid = "conv-pipe"

    # DagCache persists deps -> topological waves computed cleanly (even with cycle guard)
    dc = dag_store.DagCache("release-pipe", cwd=str(repo), name="release-pipe", conv_id=cid)
    dc.declare_nodes([
        {"id": "scan", "route": "explore", "model": "gemini-4-hydrogen"},
        {"id": "lint", "route": "quick", "model": "gemini-4-hydrogen", "deps": ["scan"]},
        {"id": "test", "route": "deep-low", "model": "gpt-6.2-sol", "deps": ["scan"]},
        {"id": "gate", "route": "gate-reviewer", "model": "claude-opus-5-5", "deps": ["lint", "test"]},
    ])
    fp_scan = dc.fingerprint("scan")
    dc.set("scan", fp_scan, "ok", status="completed")
    dc.mark_running("lint", route="quick", model="gemini-4-hydrogen")
    dc.mark_running("test", route="deep-low", model="gpt-6.2-sol")

    saved_nodes = json.loads(Path(dc.path).read_text(encoding="utf-8"))["nodes"]
    assert saved_nodes["gate"]["deps"] == ["lint", "test"]

    waves = statusline_graph.compute_waves(list(saved_nodes.items()))
    assert [w for w, _ in waves] == [1, 2, 3]
    assert statusline_graph.compute_waves([("a", {"deps": ["b"]}), ("b", {"deps": ["a"]})])

    # Workflow Script metadata extraction (`parallel` -> `⇉`, `pipeline` -> `→`)
    ws_scan.track_workflow_start_from_args(str(surf), cid, {
        "Description": "Parallel Audit",
        "Script": 'phase("Discover")\nawait agent("find", role="Finder")\nphase("Verify")\nawait parallel(xs, lambda x: agent(x, role="Checker"))\n',
    })

    payload = {
        "cwd": str(repo),
        "conversation_id": cid,
        "subagents": [{"name": "explore-1", "model": "Gemini 4 Hydrogen", "role": "Check files", "status": "running"}],
    }
    assert statusline_ctl.run_cli(["focus", "release-pipe:gate"]) == 0
    for style in ("flow", "graph", "compact", "tree"):
        assert statusline_ctl.run_cli(["pipeline", style]) == 0
        for w in (45, 60, 80, 100, 140):
            avail = max(24, w - 2)
            out = statusline.render({**payload, "terminal_width": w})
            assert out
            for ln in out.splitlines():
                assert statusline_prefs.vis_width(ln) <= avail, f"style={style} w={w} overflowed: {ln!r}"
        wide = statusline.render({**payload, "terminal_width": 140})
        assert "★ release-pipe:gate" in wide
        if style == "graph":
            assert "W2" in wide and "←lint,test" in wide
        wf_only = statusline.render({**payload, "cwd": str(tmp_path), "terminal_width": 140})
        assert "[Verify ⇉]" in wf_only
        if style == "graph":
            assert "◉ orch" in wf_only

    assert statusline_ctl.run_cli(["pipeline", "off"]) == 0
    off_out = statusline.render({**payload, "terminal_width": 120})
    assert "release-pipe running" not in off_out
    assert statusline_ctl.run_cli(["focus", "clear"]) == 0


def test_dashboard_and_live_web_studio_end_to_end(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _init_env(tmp_path, monkeypatch, no_color="1")
    repo = tmp_path / "repo-ui"
    (repo / ".git").mkdir(parents=True)
    cid = "conv-ui"
    dc = dag_store.DagCache("ui-dag", cwd=str(repo), name="ui-dag", conv_id=cid)
    dc.declare_nodes([
        {"id": "step1", "route": "explore"},
        {"id": "step2", "route": "deep-low", "deps": ["step1"]},
    ])
    dc.set("step1", dc.fingerprint("s1"), "done", status="completed")

    monkeypatch.setenv("OMO_STATUSLINE_SNAPSHOT_PATH", str(tmp_path / "last.json"))
    statusline.render({"cwd": str(repo), "conversation_id": cid, "agent_state": "working", "terminal_width": 120})

    st = statusline_dash.collect_live_state(cwd=str(repo))
    assert len(st["dags"]) == 1
    for tab in (0, 1, 2):
        lines, sels = statusline_dash.build_dashboard_lines(st, tab=tab, cursor=0, show_detail=True, msg="ok", cols=100, anim_phase=3)
        assert lines
        if tab == 1:
            assert len(sels) == 2

    html_path = statusline_web.generate_html(out_path=str(tmp_path / "studio.html"), cwd=str(repo), open_browser=False)
    html_text = Path(html_path).read_text(encoding="utf-8")
    assert "<svg id='dagSvg'" in html_text and "@keyframes flowDash" in html_text and "prefers-reduced-motion" in html_text

    # Live HTTP server: token-protected POST /api/action + GET /api/state
    ready_info: dict[str, str] = {}
    done_evt = threading.Event()

    def _on_ready(url: str, token: str) -> None:
        ready_info["url"] = url
        ready_info["token"] = token
        done_evt.set()

    srv_thread = threading.Thread(
        target=statusline_web.serve_live,
        kwargs={"port": 0, "cwd": str(repo), "open_browser": False, "duration_sec": 3.0, "ready_cb": _on_ready},
        daemon=True,
    )
    srv_thread.start()
    assert done_evt.wait(timeout=3.0)
    url, token = ready_info["url"], ready_info["token"]

    with urllib.request.urlopen(url + "api/state", timeout=2.0) as resp:
        assert resp.status == 200 and json.loads(resp.read().decode("utf-8"))["prefs"]["pipeline_style"] == "flow"

    bad_req = urllib.request.Request(url + "api/action", data=b'{"action":"pipeline","value":"graph"}', headers={"Content-Type": "application/json"}, method="POST")
    with pytest.raises(urllib.error.HTTPError) as exc_info:
        urllib.request.urlopen(bad_req, timeout=2.0)
    assert exc_info.value.code == 403

    for body in (
        {"action": "pipeline", "value": "graph"},
        {"action": "anim", "value": "minimal"},
        {"action": "focus", "target": "ui-dag:step2"},
        {"action": "invalidate_node", "path": str(dc.path), "node": "step1"},
    ):
        req = urllib.request.Request(
            url + "api/action",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-SL-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            assert resp.status == 200
            out = json.loads(resp.read().decode("utf-8"))
    assert out["prefs"]["pipeline_style"] == "graph"
    assert out["prefs"]["anim_style"] == "minimal"
    assert out["focus"]["node"] == "step2"
    assert "step1" not in json.loads(Path(dc.path).read_text(encoding="utf-8"))["nodes"]
    srv_thread.join(timeout=4.0)


def test_real_git_branch_instant_sl_pre_invoke_and_bg_studio(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for mod_nm in ("hook_pre_invoke", "hook_state", "hot_reload_lanes", "sl_instant"):
        mod = sys.modules.get(mod_nm)
        if mod is not None and not str(getattr(mod, "__file__", "")).startswith(str(SCRIPTS_DIR)):
            sys.modules.pop(mod_nm, None)
    import hook_pre_invoke  # noqa: PLC0415
    import hook_state  # noqa: PLC0415
    import hot_reload_lanes  # noqa: PLC0415

    surf, prefs_p, _ = _init_env(tmp_path, monkeypatch, no_color="1")
    statusline_ctl.run_cli(["set", "show_vcs=on"])
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(surf))
    monkeypatch.setenv("OMO_STATUSLINE_STUDIO_STATE_PATH", str(tmp_path / "studio.json"))

    # 1. Real git branch resolution from `.git/HEAD` & linked worktree `gitdir:`
    repo = tmp_path / "repo-git"
    (repo / ".git" / "refs" / "heads").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/feat/real-branch\n", encoding="utf-8")
    out_br = statusline.render({"terminal_width": 120, "cwd": str(repo), "vcs": {"type": "git", "dirty": True}})
    assert "⎇ feat/real-branch*" in out_br and "⎇ git" not in out_br

    wt = tmp_path / "wt-git"
    wt.mkdir()
    wt_gitdir = repo / ".git" / "worktrees" / "wt-git"
    wt_gitdir.mkdir(parents=True)
    (wt_gitdir / "HEAD").write_text("ref: refs/heads/wt-branch\n", encoding="utf-8")
    (wt / ".git").write_text(f"gitdir: {wt_gitdir}\n", encoding="utf-8")
    out_wt = statusline.render({"terminal_width": 120, "cwd": str(wt), "vcs": {"type": "git"}})
    assert "⎇ wt-branch" in out_wt

    # 2. Zero-latency PreInvocation `/sl`, `/omo-native:sl`, `/pipeline` execution + interactive panel
    cid = "conv-inst"
    dc = dag_store.DagCache("inst-dag", cwd=str(repo), name="inst-dag", conv_id=cid)
    dc.declare_nodes([{"id": "n1", "route": "explore"}, {"id": "n2", "route": "deep-low", "deps": ["n1"]}])
    dc.mark_running("n1")

    def _run_pre(prompt: str, idx: int) -> str:
        res = hook_pre_invoke.process_pre_invoke({
            "conversationId": cid, "cwd": str(repo), "workspacePaths": [str(repo)],
            "lastUserInput": prompt, "invocationNum": 0, "initialNumSteps": idx,
        })
        steps = res.get("injectSteps") or []
        return str((steps[0].get("systemMessage") or {}).get("systemMessage") or "") if steps else ""

    assert "instant-applied" in _run_pre("/sl graph", 1)
    assert json.loads(prefs_p.read_text(encoding="utf-8"))["pipeline_style"] == "graph"
    assert "instant-applied" in _run_pre("/omo-native:sl anim minimal", 2)
    assert json.loads(prefs_p.read_text(encoding="utf-8"))["anim_style"] == "minimal"
    assert "instant-applied" in _run_pre("/pipeline compact", 3)
    assert json.loads(prefs_p.read_text(encoding="utf-8"))["pipeline_style"] == "compact"
    assert "instant-applied" in _run_pre("/sl focus inst-dag:n2", 4)
    assert statusline_dynamic.load_focus(cid)["node"] == "n2"
    assert "instant-applied" in _run_pre("/sl focus clear", 5)
    assert statusline_dynamic.load_focus(cid) is None

    panel = _run_pre("/omo-native:sl", 6)
    assert "[omo-native /sl interactive-panel]" in panel
    assert "inst-dag:n1" in panel and "ask_question" in panel

    # 3. Background live studio daemon lifecycle (spawn -> reuse -> stop)
    st1 = statusline_web.start_live_bg(port=0, cwd=str(repo), open_browser=False)
    try:
        assert st1["running"] is True and st1["reused"] is False and str(st1["url"]).startswith("http://127.0.0.1:")
        st2 = statusline_web.start_live_bg(port=0, cwd=str(repo), open_browser=False)
        assert st2["running"] is True and st2["reused"] is True and st2["pid"] == st1["pid"]
    finally:
        stopped = statusline_web.stop_live_bg()
        assert stopped["running"] is False
        assert statusline_web.studio_status()["running"] is False

    # 4. Hot-reload message version matches plugin.json
    ver = json.loads((REPO_ROOT / "plugins" / "omo-native" / "plugin.json").read_text(encoding="utf-8"))["version"]
    assert f"v{ver}" in hot_reload_lanes.DEFAULT_MESSAGE


def test_detached_probes_always_pass_close_fds_true_on_windows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import statusline_hc_lanes  # noqa: PLC0415
    import statusline_quota_cache  # noqa: PLC0415

    calls: list[dict[str, object]] = []

    def _fake_popen(cmd: list[str], **kw: object) -> object:
        calls.append({"cmd": list(cmd), **kw})
        return None

    monkeypatch.setenv("OMO_ALLOW_HC_PROBE_IN_TEST", "1")
    monkeypatch.setenv("OMO_ALLOW_BG_PROBE_IN_TEST", "1")
    monkeypatch.setattr(statusline_hc_lanes, "_find_hc_bin", lambda: "hc.exe")
    monkeypatch.setattr(statusline_hc_lanes.os, "name", "nt")
    monkeypatch.setattr(statusline_hc_lanes.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(statusline_quota_cache.os, "name", "nt")
    monkeypatch.setattr(statusline_quota_cache.subprocess, "Popen", _fake_popen)

    now = 1_800_000_000.0
    assert statusline_hc_lanes._spawn_hc_refresh(str(tmp_path / "hc.json"), "t1", now) is True
    assert statusline_quota_cache._maybe_spawn_refresh(str(tmp_path / "q.json"), "--codex", now, 60.0, 30.0) is True
    assert len(calls) == 2
    for call in calls:
        assert call["close_fds"] is True
        assert call["stdin"] == subprocess.DEVNULL
        assert call["stdout"] == subprocess.DEVNULL
        assert call["stderr"] == subprocess.DEVNULL
        assert (int(call["creationflags"]) & 0x08000200) == 0x08000200
        assert (int(call["creationflags"]) & 0x00000008) == 0


def test_atomic_write_json_cleans_temp_file_on_replace_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _raise_perm(_src: str, _dst: str) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(os, "replace", _raise_perm)
    for fn, target in (
        (statusline_prefs._atomic_write_json, tmp_path / "prefs.json"),
        (statusline_anim._atomic_write_json, tmp_path / "anim.json"),
    ):
        with pytest.raises(PermissionError):
            fn(str(target), {"ok": True})
    assert list(tmp_path.glob("*.tmp-*")) == []


def test_statusline_main_returns_zero_on_unexpected_render_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(statusline, "render", lambda _data: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(sys, "stdin", io.StringIO('{"agent_state": "working"}'))
    assert statusline.main() == 0
    captured = capsys.readouterr()
    assert captured.err == ""
