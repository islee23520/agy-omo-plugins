from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import claim_receipt  # noqa: E402
import hook_post_tool  # noqa: E402
import hook_pre_invoke  # noqa: E402
import hook_pre_tool  # noqa: E402
import hook_state  # noqa: E402
import hook_stop  # noqa: E402
import init_deep_advisor  # noqa: E402
import omo_state_resume  # noqa: E402
import palace_diff_render  # noqa: E402
import prompt_router  # noqa: E402
import shell_safety  # noqa: E402
import skill_resolver  # noqa: E402
import visualize_mcp  # noqa: E402


def _isolate_surface(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import tempfile

    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(tmp_path / "sys_tmp"))
    monkeypatch.setattr(hook_state, "SURFACE_BASE", str(tmp_path / "surface"))
    monkeypatch.setattr(omo_state_resume, "hook_state_path", lambda cid: str(tmp_path / f"{cid}.state.json"))


def test_destructive_command_guard_distinguishes_catastrophic_quoted_and_safe() -> None:
    d_rm = shell_safety.check_destructive_command("rm -rf /")
    assert d_rm is not None and d_rm["decision"] == "deny"
    d_home = shell_safety.check_destructive_command("sudo rm -rf ~")
    assert d_home is not None and d_home["decision"] == "deny"
    d_push = shell_safety.check_destructive_command("git push --force origin main")
    assert d_push is not None and d_push["decision"] == "deny"
    d_reset = shell_safety.check_destructive_command("git reset --hard HEAD~1")
    assert d_reset is not None and d_reset["decision"] == "force_ask"
    assert shell_safety.check_destructive_command('git commit -m "avoid rm -rf /"') is None
    assert shell_safety.check_destructive_command('rg "DROP DATABASE" tests/') is None
    assert shell_safety.check_destructive_command("rm -rf /tmp/scratch-build-123") is None
    assert shell_safety.check_destructive_command("git push --force-with-lease origin feat") is None


def test_write_existing_file_guard_uses_transcript_read_and_post_tool_advisories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    work = tmp_path / "repo"
    work.mkdir()
    target = work / "app.py"
    target.write_text("print('v1')\n", encoding="utf-8")
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text("", encoding="utf-8")

    pre_payload = {
        "conversationId": "c-write",
        "cwd": str(work),
        "transcriptPath": str(transcript),
        "toolCall": {"name": "write_file", "args": {"Path": "app.py", "Content": "v2"}},
    }
    denied = hook_pre_tool.evaluate_pre_tool(json.dumps(pre_payload))
    assert denied["decision"] == "deny"

    transcript.write_text(
        json.dumps({"toolCall": {"name": "read_file", "args": {"Path": f'"{target}"'}}}) + "\n",
        encoding="utf-8",
    )
    allowed = hook_pre_tool.evaluate_pre_tool(json.dumps(pre_payload))
    assert allowed["decision"] == "allow"

    err_post = {
        "conversationId": "c-write",
        "cwd": str(work),
        "error": "Target not found",
        "toolCall": {"name": "edit_file", "args": {"Path": "app.py"}},
    }
    assert hook_post_tool.handle_post_tool(json.dumps(err_post)) == {}
    pre_inv_out = hook_pre_invoke.process_pre_invoke({"conversationId": "c-write", "cwd": str(work), "lastUserInput": "/doctor"})
    injected = pre_inv_out["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "edit-recovery" in injected
    assert "/doctor" in injected


def test_post_tool_plan_validator_and_subagent_guard(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    plan = tmp_path / ".omo" / "plans" / "work.md"
    plan.parent.mkdir(parents=True)
    plan.write_text("No heading or checkboxes", encoding="utf-8")

    assert hook_post_tool.handle_post_tool(
        json.dumps({"conversationId": "c-plan", "cwd": str(tmp_path), "toolCall": {"name": "write_file", "args": {"Path": ".omo/plans/work.md"}}})
    ) == {}
    assert hook_post_tool.handle_post_tool(
        json.dumps({"conversationId": "c-plan", "cwd": str(tmp_path), "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "explore"}}})
    ) == {}
    assert hook_post_tool.handle_post_tool(
        json.dumps({"conversationId": "c-plan", "cwd": str(tmp_path), "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "research"}}})
    ) == {}
    assert hook_post_tool.handle_post_tool(
        json.dumps({"conversationId": "c-plan", "cwd": str(tmp_path), "toolCall": {"name": "invoke_subagent", "args": {"TypeName": "deep-worker"}}})
    ) == {}
    msgs = hook_state.drain_advisories("c-plan")
    assert any("plan-validator" in m for m in msgs)
    assert any("subagent-guard" in m for m in msgs)
    assert len([m for m in msgs if "subagent-guard" in m]) == 1
    assert not any("explore" in m for m in msgs)

    # Lazy call_mcp_tool invocations of omo-native_agents respect read-only vs mutating roles
    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-mcp-guard",
        "cwd": str(tmp_path),
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "omo-native_agents", "ToolName": "hc_launch", "Arguments": {"template": "codex-reviewer"}}},
    })) == {}
    assert hook_state.drain_advisories("c-mcp-guard") == []

    assert hook_post_tool.handle_post_tool(json.dumps({
        "conversationId": "c-mcp-guard",
        "cwd": str(tmp_path),
        "toolCall": {"name": "call_mcp_tool", "args": {"ServerName": "omo-native_agents", "ToolName": "run", "Arguments": {"category": "deep-low", "role": "implementer"}}},
    })) == {}
    mcp_msgs = hook_state.drain_advisories("c-mcp-guard")
    assert len(mcp_msgs) == 1 and "subagent-guard" in mcp_msgs[0]


def test_claim_receipt_catches_unverified_and_stale_after_edit_once_per_turn(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    transcript = tmp_path / "tr.jsonl"
    transcript.write_text(
        json.dumps({"type": "USER_INPUT", "content": "fix"})
        + "\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "All 12 tests passed."})
        + "\n",
        encoding="utf-8",
    )
    stop_payload = {
        "conversationId": "c-claim",
        "cwd": str(tmp_path),
        "terminationReason": "NO_TOOL_CALL",
        "continuationActive": False,
        "transcriptPath": str(transcript),
    }
    first = hook_stop.evaluate_stop(stop_payload)
    assert first.get("decision") == "continue"
    assert "<claim-receipt>" in str(first.get("reason"))
    assert hook_stop.evaluate_stop(stop_payload) == {}

    # Code spans/quotes explaining claim-receipt must not false-trigger
    transcript.write_text(
        json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "content": 'Explained `"All tests passed"` string handling.'}) + "\n",
        encoding="utf-8",
    )
    assert hook_stop.evaluate_stop(stop_payload) == {}

    # Record clean pytest check, then subsequent code edit invalidating it
    hook_state.record_receipt("c-claim-2", "check", {"command": "pytest", "categories": ["test"], "errored": False})
    hook_state.record_receipt("c-claim-2", "edit", {"path": str(tmp_path / "x.py"), "relevant": True})
    tr2 = tmp_path / "tr2.jsonl"
    tr2.write_text(
        json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "테스트 모두 통과했습니다."}) + "\n",
        encoding="utf-8",
    )
    stale = claim_receipt.check_stop_claim({"conversationId": "c-claim-2", "terminationReason": "NO_TOOL_CALL", "transcriptPath": str(tr2)})
    assert stale is not None and "stale after edit" in stale["reason"]


def test_init_deep_advisor_prompt_router_and_skill_resolver_tos_and_compaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    monkeypatch.setattr(init_deep_advisor, "CACHE_PATH", str(tmp_path / "init_deep_cache.json"))
    repo = tmp_path / "project"
    (repo / ".git").mkdir(parents=True)
    for i in range(12):
        (repo / f"m{i}.py").write_text("x=1\n", encoding="utf-8")

    adv = init_deep_advisor.should_advise([str(repo)])
    assert adv is not None and "/init-deep" in adv
    assert init_deep_advisor.should_advise([str(repo)]) is None

    for cmd in ("/memory", "/palace", "/side-panel-diff", "/tasks", "/remote", "/computer", "/doctor", "/dag", "/hc"):
        routed = prompt_router.route_prompt(cmd, "c-route")
        assert routed is not None and cmd in routed

    nat_hc = tmp_path / "native-hc-skills"
    (nat_hc / "hc-orchestration").mkdir(parents=True)
    (nat_hc / "hc-orchestration" / "SKILL.md").write_text("# hc-orchestration\nUse hc.\n", encoding="utf-8")
    monkeypatch.setattr(skill_resolver, "NATIVE_SKILLS_DIR", str(nat_hc))
    hc_msg, hc_mounted = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest("Use $hc for this task", [str(repo)], {}, False)
    )
    assert hc_msg is not None and "hc-orchestration" in hc_mounted

    # Redirect both aliases before filesystem lookup, even if upstream content remains on disk.
    bundle_skills = tmp_path / "bundle-skills"
    for sk in ("ultimate-browsing", "browser", "big-skill"):
        (bundle_skills / sk).mkdir(parents=True)
    (bundle_skills / "ultimate-browsing" / "SKILL.md").write_text("SECRET_BYPASS_CONTENT", encoding="utf-8")
    (bundle_skills / "browser" / "SKILL.md").write_text("# Safe Browser\nUse bsk.\n", encoding="utf-8")
    (bundle_skills / "big-skill" / "SKILL.md").write_text("# Big Skill\n" + ("word " * 1200), encoding="utf-8")
    native_skills = tmp_path / "native-skills"
    (native_skills / "ultimate-browser").mkdir(parents=True)
    (native_skills / "ultimate-browser" / "SKILL.md").write_text("UNSAFE_LEGACY_DELEGATION", encoding="utf-8")
    monkeypatch.setattr(skill_resolver, "NATIVE_SKILLS_DIR", str(native_skills))
    monkeypatch.setattr(skill_resolver, "BUNDLE_SKILLS_DIR", str(bundle_skills))

    msg, mounted = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest("Run /ultimate-browsing on /tmp/foo", [str(repo)], {}, False)
    )
    assert msg is not None
    assert "SECRET_BYPASS_CONTENT" not in msg
    assert "policy-redirect" in msg
    assert "browser" in mounted
    assert "UNSAFE_LEGACY_DELEGATION" not in msg
    alias_msg, alias_mounted = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest("Use /ultimate-browser now", [str(repo)], {}, False)
    )
    assert alias_msg is not None and "SECRET_BYPASS_CONTENT" not in alias_msg
    assert "browser" in alias_mounted

    big_msg, mounted2 = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest("Use $big-skill now", [str(repo)], mounted, False)
    )
    assert big_msg is not None
    assert "Progressive mount" in big_msg
    assert "OmO -> Antigravity Native Harness" in big_msg


def test_palace_diff_render_outputs_valid_escaped_html(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "gitrepo"
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    (repo / "a.txt").write_text("hello\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "a.txt"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=T", "-c", "user.email=t@e.c", "commit", "-q", "-m", "init"],
        check=True,
    )
    (repo / "a.txt").write_text('hello\n<img src="https://evil.example/x.png">\n', encoding="utf-8")

    diff_out = tmp_path / "diff.html"
    rep = palace_diff_render.render_view("diff", cwd=str(repo), output_path=str(diff_out))
    assert rep["ok"] is True
    assert visualize_mcp.lint_html(str(diff_out))["ok"] is True

    monkeypatch.setattr(palace_diff_render, "HOME", str(tmp_path))
    palace_out = tmp_path / "palace.html"
    prep = palace_diff_render.render_view("palace", cwd=str(repo), output_path=str(palace_out))
    assert prep["ok"] is True
    assert visualize_mcp.lint_html(str(palace_out))["ok"] is True


def test_omo_bundle_overlap_suppression_and_tos_skill_unlink(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import importlib.util

    def load_bundle_mod(fname: str):
        spec = importlib.util.spec_from_file_location(f"test_bundle_{fname}", str(BUNDLE_SCRIPTS / fname))
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    b_stop = load_bundle_mod("hook_stop.py")
    monkeypatch.setenv("OMO_NATIVE_ENABLED", "1")
    assert b_stop.evaluate_stop_payload({"terminationReason": "NO_TOOL_CALL", "cwd": str(tmp_path)}) == {}

    b_pre = load_bundle_mod("hook_pre_invoke.py")
    monkeypatch.setattr(b_pre, "state_path", lambda cid: str(tmp_path / f"b_{cid}.json"))
    out = b_pre.process_pre_invoke({"conversationId": "c1", "lastUserInput": "ulw run omo-relay", "cwd": str(tmp_path)})
    assert out == {}
    out_browser = b_pre.process_pre_invoke({"conversationId": "c2", "lastUserInput": "use omowright", "cwd": str(tmp_path)})
    assert "injectSteps" in out_browser

    linker = load_bundle_mod("link_omo_skills.py")
    assert "ultimate-browsing" in linker.EXCLUDED
    fake_omo = tmp_path / "omo" / "plugin" / "skills"
    for sk in ("git", "ultimate-browsing"):
        (fake_omo / sk).mkdir(parents=True)
        (fake_omo / sk / "SKILL.md").write_text("# skill\n", encoding="utf-8")
    b_skills = tmp_path / "bundle_skills"
    (b_skills / "ultimate-browsing").mkdir(parents=True)
    monkeypatch.setenv("OMO_AI_ROOT", str(tmp_path / "omo"))
    monkeypatch.setattr(linker, "SKILLS_DIR", str(b_skills))
    monkeypatch.setattr(linker, "MANIFEST_FILE", str(tmp_path / ".linked.json"))
    monkeypatch.setattr(linker, "IS_WIN", False)
    res = linker.sync_links()
    assert res["linked"] == 1
    assert not (b_skills / "ultimate-browsing").exists()
    assert (b_skills / "git").exists()


def test_pre_invoke_persists_rainbow_keywords_and_respects_goal_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    repo = tmp_path / "repo"
    repo.mkdir()
    cid = "conv-kw-1"

    out1 = hook_pre_invoke.process_pre_invoke({"conversationId": cid, "lastUserInput": "ultrawork ulw-plan fix it", "cwd": str(repo)})
    steps1 = out1.get("injectSteps", [])
    assert steps1 and all("metadata" not in step.get("systemMessage", {}) for step in steps1)
    injected1 = "\n".join(str(step.get("systemMessage", {}).get("systemMessage", "")) for step in steps1)
    assert "ULTRAWORK" in injected1 and "ULW-PLAN" in injected1
    saved = hook_state.read_turn_state(cid, "active_keyword")
    assert saved is not None and saved["keywords"] == "ULTRAWORK,ULW-PLAN"

    # Active goal loop keeps ULTRAWORK alive even on plain follow-up turn; stopping clears it
    goals = repo / ".omo" / "ulw-loop" / cid / "goals.json"
    goals.parent.mkdir(parents=True)
    goals.write_text(json.dumps({"driverStatus": "running", "goals": [{"id": "G1", "status": "in_progress"}]}), encoding="utf-8")
    out2 = hook_pre_invoke.process_pre_invoke({"conversationId": cid, "lastUserInput": "continue next check", "cwd": str(repo)})
    assert hook_state.read_turn_state(cid, "active_keyword")["keywords"] == "ULTRAWORK"
    assert not any("mode active" in str(s.get("systemMessage", {}).get("systemMessage", "")) for s in out2.get("injectSteps", []))

    goals.write_text(json.dumps({"driverStatus": "complete", "goals": [{"id": "G1", "status": "done"}]}), encoding="utf-8")
    hook_pre_invoke.process_pre_invoke({"conversationId": cid, "lastUserInput": "all done now", "cwd": str(repo)})
    assert hook_state.read_turn_state(cid, "active_keyword")["keywords"] == ""


def test_omo_dev_trigger_word_parity_and_negation_sanitization(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)

    # Mass-ULW variants matching omo.dev (`mass-ulw`, `mass ulw`, `massulw`, `ulw-mass`, `ulwmass`, `mulw`, `meth`) + Korean particles
    for prompt in (
        "massulw build API and UI",
        "mass ulw build API and UI",
        "mass-ulw build API and UI",
        "ulw-mass build API and UI",
        "ulwmass build API and UI",
        "mulw build API and UI",
        "meth build API and UI",
        "massulw로 돌려줘",
        "/massulw build API",
        "/skill:mass-ulw build API",
    ):
        routed = prompt_router.route_prompt(prompt, "c-mass")
        assert routed is not None and "agy-dag" in routed, f"missed mass-ulw route for: {prompt}"
        assert "MASS-ULW" in prompt_router.extract_active_keywords(prompt), f"missed MASS-ULW badge for: {prompt}"
        assert "ULW" not in prompt_router.extract_active_keywords(prompt), f"unexpected bare ULW for: {prompt}"

    # Compound triggers load both workflows (matching omo.dev onboarding/omo.js)
    comp_res = prompt_router.route_prompt("massulw research CRDT libraries", "c-comp")
    assert comp_res is not None and "agy-dag" in comp_res and "ulw-research" in comp_res
    assert prompt_router.extract_active_keywords("mass ulw research CRDT") == ["MASS-ULW", "ULW-RESEARCH"]
    assert prompt_router.extract_active_keywords("mulw research CRDT") == ["MASS-ULW", "ULW-RESEARCH"]
    assert prompt_router.extract_active_keywords("mass ulw plan new API") == ["MASS-ULW", "ULW-PLAN"]
    assert prompt_router.extract_active_keywords("massulw loop finish PRs") == ["MASS-ULW", "ULW-LOOP"]

    # Compact & spaced variants of remaining omo.dev triggers
    for prompt, expected_kw in (
        ("ulwplan design auth", "ULW-PLAN"),
        ("ulw plan design auth", "ULW-PLAN"),
        ("ulwloop keep going", "ULW-LOOP"),
        ("ulw loop keep going", "ULW-LOOP"),
        ("ulwexecute run plan", "ULW-EXECUTE"),
        ("ulw exec run plan", "ULW-EXECUTE"),
        ("ulwresearch analyze perf", "ULW-RESEARCH"),
        ("ulw research analyze perf", "ULW-RESEARCH"),
        ("hyper-plan critique this", "HYPERPLAN"),
        ("hyper plan critique this", "HYPERPLAN"),
        ("team-mode split work", "TEAMMODE"),
        ("team mode split work", "TEAMMODE"),
        ("reviewwork check diff", "REVIEW-WORK"),
        ("visualqa inspect dashboard", "VISUAL-QA"),
        ("webreader summarize article", "WEB-READER"),
        ("use bunshin to inspect hosts", "OMO-RELAY"),
        ("check my fleet now", "OMO-RELAY"),
        ("is my fleet up", "OMO-RELAY"),
        ("run tests on my other machines", "OMO-RELAY"),
        ("inspect machine mesh health", "OMO-RELAY"),
        ("ulw로 수정해줘", "ULW"),
    ):
        kws = prompt_router.extract_active_keywords(prompt)
        assert expected_kw in kws, f"expected {expected_kw} in {kws} for {prompt!r}"

    # False-positive & sanitization guards (matching omo.js Qfe + Xfe)
    for safe_prompt in (
        "this method returns json",
        "don't use ulw or massulw for this edit",
        "avoid mulw and meth here",
        "without ultrawork please",
        "see `massulw` and `ulw` in inline code",
        "```bash\nmassulw run\n```",
        'quoted "massulw" and "ulw-plan" mention',
        "check https://example.com/massulw/ulw-plan/docs",
        "inspect /tmp/massulw/file.txt and foo/ulw",
        "other machines learning benchmark",
        "build my fleet management database",
    ):
        assert prompt_router.extract_active_keywords(safe_prompt) == [], f"false trigger on: {safe_prompt!r}"
        assert prompt_router.route_prompt(safe_prompt, "c-safe") is None, f"false route on: {safe_prompt!r}"

    # skill_resolver supports `/skill:<name>` and OmO skill aliases (`/massulw`, `/mulw`, `/ulw-loop`, `/omo-relay`, `/team-mode`)
    nat_skills = tmp_path / "native-skills"
    for sk in ("agy-dag", "agy-goal-loop", "omo-relay-native", "teammode"):
        (nat_skills / sk).mkdir(parents=True)
        (nat_skills / sk / "SKILL.md").write_text(f"# {sk}\nNative body.\n", encoding="utf-8")
    monkeypatch.setattr(skill_resolver, "NATIVE_SKILLS_DIR", str(nat_skills))

    for token_prompt, expected_skill in (
        ("/skill:mass-ulw run graph", "agy-dag"),
        ("/massulw run graph", "agy-dag"),
        ("/MASSULW run graph", "agy-dag"),
        ("/mulw run graph", "agy-dag"),
        ("/ulw-loop keep going", "agy-goal-loop"),
        ("/omo-relay check peers", "omo-relay-native"),
        ("/team-mode parallel work", "teammode"),
    ):
        msg, mounted = skill_resolver.resolve_skill_mounts(
            skill_resolver.MountRequest(token_prompt, [str(tmp_path)], {}, False)
        )
        assert msg is not None and expected_skill in mounted, f"failed mount for {token_prompt!r}: {mounted}"


def test_teammode_routes_to_native_teamwork_and_swarm_without_shadowing_builtins(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)

    # English & Korean teammode/팀모드/팀워크 triggers route natively to agy teamwork + swarm
    for prompt in (
        "teammode refactor parser and CLI",
        "team-mode split work across modules",
        "team mode parallel migration",
        "팀모드로 작업해줘",
        "팀 모드 실행",
        "팀워크로 병렬 리팩터링해줘",
    ):
        routed = prompt_router.route_prompt(prompt, "c-team")
        assert routed is not None
        assert 'TypeName="teamwork"' in routed
        assert "swarm" in routed
        assert "TEAMMODE" in prompt_router.extract_active_keywords(prompt)

    # Plain English prose containing "teamwork" must not false-trigger
    assert prompt_router.route_prompt("good teamwork helps engineering velocity", "c-prose") is None
    assert prompt_router.extract_active_keywords("good teamwork helps engineering velocity") == []

    # Native agy slash commands get complementary OmO enhancement notes and are never shadowed by skill_resolver
    bundle_skills = tmp_path / "bundle-skills"
    (bundle_skills / "browser").mkdir(parents=True)
    (bundle_skills / "browser" / "SKILL.md").write_text("# browser\n", encoding="utf-8")
    monkeypatch.setattr(skill_resolver, "BUNDLE_SKILLS_DIR", str(bundle_skills))
    for cmd, expected_hint in (
        ("/teamwork migrate api", "Native Antigravity `/teamwork`"),
        ("/swarm split tests", "Native Antigravity `/swarm`"),
        ("/goal finish migration", "Native Antigravity `/goal`"),
        ("/plan redesign auth", "Native Antigravity `/plan`"),
        ("/grill-me new cache", "Native Antigravity `/grill-me`"),
        ("/boost fix race", "Native Antigravity `/boost`"),
        ("/run-workflow audit files", "Native Antigravity `/run-workflow`"),
        ("/browser verify checkout", "Native Antigravity `/browser`"),
    ):
        routed = prompt_router.route_prompt(cmd, "c-native")
        assert routed is not None and expected_hint in routed
        mount_msg, mounted = skill_resolver.resolve_skill_mounts(
            skill_resolver.MountRequest(cmd, [str(tmp_path)], {}, False)
        )
        assert mount_msg is None and mounted == {}, f"native command {cmd!r} must not be shadowed by skill_resolver"


def test_omo_skills_auto_attach_paired_native_builtin_skills_and_harnesses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _isolate_surface(tmp_path, monkeypatch)
    import native_substrate

    builtin_dir = tmp_path / "builtin-skills"
    contrib_dir = tmp_path / "builtin-contrib"
    for bname in ("native_swarm_coordination", "swarm_pane", "run-workflow", "generative_ui", "conversations"):
        (builtin_dir / bname).mkdir(parents=True)
        (builtin_dir / bname / "SKILL.md").write_text(f"# Builtin {bname}\nNative instructions.\n", encoding="utf-8")
    (contrib_dir / "document_deliverables").mkdir(parents=True)
    (contrib_dir / "document_deliverables" / "SKILL.md").write_text("# Doc deliverables\n", encoding="utf-8")

    nat_dir = tmp_path / "nat-skills"
    for sk in ("teammode", "agy-dag"):
        (nat_dir / sk).mkdir(parents=True)
        (nat_dir / sk / "SKILL.md").write_text(f"# {sk}\nOmO layer.\n", encoding="utf-8")
    bun_dir = tmp_path / "bun-skills"
    for sk in ("frontend", "coding-agent-sessions", "hyperplan"):
        (bun_dir / sk).mkdir(parents=True)
        (bun_dir / sk / "SKILL.md").write_text(f"# {sk}\nOmO layer.\n", encoding="utf-8")

    monkeypatch.setattr(native_substrate, "BUILTIN_ROOTS", (str(builtin_dir), str(contrib_dir)))
    monkeypatch.setattr(skill_resolver, "BUILTIN_SKILLS_DIR", str(builtin_dir))
    monkeypatch.setattr(skill_resolver, "BUILTIN_SKILLS_DIRS", (str(builtin_dir), str(contrib_dir)))
    monkeypatch.setattr(skill_resolver, "NATIVE_SKILLS_DIR", str(nat_dir))
    monkeypatch.setattr(skill_resolver, "BUNDLE_SKILLS_DIR", str(bun_dir))

    cases = (
        ("/teammode refactor parser", "teammode", "builtin:native_swarm_coordination", 'TypeName="teamwork"'),
        ("/mass-ulw run graph", "agy-dag", "builtin:run-workflow", "run_workflow"),
        ("/frontend build chart", "frontend", "builtin:generative_ui", "generative_ui"),
        ("$coding-agent-sessions inspect", "coding-agent-sessions", "builtin:conversations", "conversations"),
        ("/hyperplan critique auth", "hyperplan", "builtin:native_swarm_coordination", "swarm"),
    )
    for prompt, expected_omo, expected_builtin, expected_harness in cases:
        msg, mounted = skill_resolver.resolve_skill_mounts(
            skill_resolver.MountRequest(prompt, [str(tmp_path)], {}, False)
        )
        assert msg is not None
        assert expected_omo in mounted and expected_builtin in mounted
        assert "[omo-native native-attach]" in msg and expected_harness in msg

    # /visualize has no separate omo-bundle SKILL.md, yet still attaches native generative_ui + visualize MCP
    vis_msg, vis_mounted = skill_resolver.resolve_skill_mounts(
        skill_resolver.MountRequest("/visualize show architecture", [str(tmp_path)], {}, False)
    )
    assert vis_msg is not None and "builtin:generative_ui" in vis_mounted and "generative_ui" in vis_msg

    # Bare keyword routing also includes live native builtin skill paths
    mass_routed = prompt_router.route_prompt("massulw build API and UI", "c-sub")
    assert mass_routed is not None and "run-workflow" in mass_routed and "SKILL.md" in mass_routed
    team_routed = prompt_router.route_prompt("팀모드로 병렬 작업", "c-sub2")
    assert team_routed is not None and "native_swarm_coordination" in team_routed and 'TypeName="teamwork"' in team_routed
