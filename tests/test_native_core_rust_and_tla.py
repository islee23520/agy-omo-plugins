from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import hook_state  # noqa: E402
import native_core_bin  # noqa: E402
import omo_paths  # noqa: E402

RUST_BIN = REPO_ROOT / "crates" / "agy-omo-core" / "target" / "release" / (
    "agy-omo-core.exe" if os.name == "nt" else "agy-omo-core"
)


def test_normalize_target_tag_matrix() -> None:
    assert native_core_bin.normalize_target_tag("Darwin", "arm64") == "darwin-arm64"
    assert native_core_bin.normalize_target_tag("Darwin", "x86_64") == "darwin-x86_64"
    assert native_core_bin.normalize_target_tag("Linux", "x86_64") == "linux-x86_64"
    assert native_core_bin.normalize_target_tag("Linux", "aarch64") == "linux-arm64"
    assert native_core_bin.normalize_target_tag("Windows", "AMD64") == "windows-x86_64"
    assert native_core_bin.normalize_target_tag("FreeBSD", "riscv64") is None


def test_render_hooks_for_os_idempotent_across_targets() -> None:
    raw_hooks = (REPO_ROOT / "plugins" / "omo-native" / "hooks.json").read_text(encoding="utf-8")

    unix_native = native_core_bin.render_hooks_for_os(raw_hooks, "unix", has_native_bin=True).decode("utf-8")
    parsed_unix = json.loads(unix_native)
    assert parsed_unix["omo-native-pre-tool"]["PreToolUse"][0]["hooks"][0]["command"] == "./bin/agy-omo-core hook pre-tool"
    assert parsed_unix["omo-native-post-tool"]["PostToolUse"][0]["hooks"][0]["command"] == "./bin/agy-omo-core hook post-tool"
    assert parsed_unix["omo-native-goal-stop"]["Stop"][0]["command"] == "./bin/agy-omo-core hook stop"
    assert parsed_unix["omo-native-pre-invoke"]["PreInvocation"][0]["command"] == "python3 -X utf8 -I ./scripts/hook_pre_invoke.py"

    win_native = native_core_bin.render_hooks_for_os(unix_native, "windows", has_native_bin=True).decode("utf-8")
    parsed_win = json.loads(win_native)
    assert parsed_win["omo-native-pre-tool"]["PreToolUse"][0]["hooks"][0]["command"] == r".\bin\agy-omo-core.exe hook pre-tool"
    assert parsed_win["omo-native-post-tool"]["PostToolUse"][0]["hooks"][0]["command"] == r".\bin\agy-omo-core.exe hook post-tool"
    assert parsed_win["omo-native-goal-stop"]["Stop"][0]["command"] == r".\bin\agy-omo-core.exe hook stop"
    assert parsed_win["omo-native-pre-invoke"]["PreInvocation"][0]["command"] == "python -X utf8 -I ./scripts/hook_pre_invoke.py"

    win_py = native_core_bin.render_hooks_for_os(unix_native, "windows", has_native_bin=False).decode("utf-8")
    parsed_win_py = json.loads(win_py)
    assert parsed_win_py["omo-native-pre-tool"]["PreToolUse"][0]["hooks"][0]["command"] == "python -X utf8 -I ./scripts/hook_pre_tool.py"
    assert parsed_win_py["omo-native-post-tool"]["PostToolUse"][0]["hooks"][0]["command"] == "python -X utf8 -I ./scripts/hook_post_tool.py"
    assert parsed_win_py["omo-native-goal-stop"]["Stop"][0]["command"] == "python -X utf8 -I ./scripts/hook_stop.py"

    unix_py = native_core_bin.render_hooks_for_os(win_native, "unix", has_native_bin=False).decode("utf-8")
    parsed_unix_py = json.loads(unix_py)
    assert parsed_unix_py["omo-native-pre-tool"]["PreToolUse"][0]["hooks"][0]["command"] == "python3 -X utf8 -I ./scripts/hook_pre_tool.py"
    assert parsed_unix_py["omo-native-post-tool"]["PostToolUse"][0]["hooks"][0]["command"] == "python3 -X utf8 -I ./scripts/hook_post_tool.py"
    assert parsed_unix_py["omo-native-goal-stop"]["Stop"][0]["command"] == "python3 -X utf8 -I ./scripts/hook_stop.py"


def test_native_core_bin_fails_closed_on_build_timeout_stale_version_and_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        native_core_bin.hc_fleet_transport,
        "run_hc",
        lambda *args, **kwargs: (_ for _ in ()).throw(subprocess.TimeoutExpired("hc", 15)),
    )
    assert native_core_bin.detect_remote_target_tag("win-box", "windows") is None
    assert native_core_bin.detect_remote_target_tag("nix-box", "unix") is None

    assert native_core_bin.CORE_VERSION == "4.8.0"
    assert native_core_bin._version_matches("agy-omo-core 4.2.1\n", "4.8.0") is False
    assert native_core_bin._version_matches("agy-omo-core 3.5.7\n", None) is False
    assert native_core_bin._version_matches("agy-omo-core 4.8.0\n", "4.8.0") is True

    # Stale 3.10.3 binary is rejected and install_local_native_core falls back cleanly to Python hooks.json
    dst_plug = tmp_path / "stale-plug"
    dst_plug.mkdir()
    raw_hooks = (REPO_ROOT / "plugins" / "omo-native" / "hooks.json").read_text(encoding="utf-8")
    (dst_plug / "hooks.json").write_text(raw_hooks, encoding="utf-8")
    stale_exe = tmp_path / "stale-3103"
    stale_exe.write_text("#!/bin/sh\necho 'agy-omo-core 3.10.3'\n", encoding="utf-8")
    if os.name != "nt":
        stale_exe.chmod(0o755)
    with monkeypatch.context() as mp:
        mp.setattr(native_core_bin, "ensure_local_binary", lambda _r, **_kw: str(stale_exe))
        assert native_core_bin.install_local_native_core(str(REPO_ROOT), str(dst_plug), is_win=False) is None
    fb_hooks = json.loads((dst_plug / "hooks.json").read_text(encoding="utf-8"))
    assert "hook_pre_tool.py" in fb_hooks["omo-native-pre-tool"]["PreToolUse"][0]["hooks"][0]["command"]
    assert "hook_post_tool.py" in fb_hooks["omo-native-post-tool"]["PostToolUse"][0]["hooks"][0]["command"]

    cache_root = tmp_path / "cache"
    tag = native_core_bin.local_target_tag() or "darwin-arm64"
    stale_bin = cache_root / tag / native_core_bin.binary_filename("windows" if tag.startswith("windows-") else "unix")
    stale_bin.parent.mkdir(parents=True)
    stale_bin.write_bytes(b"stale-binary")
    fake_repo = tmp_path / "repo"
    (fake_repo / "crates" / "agy-omo-core" / "src").mkdir(parents=True)
    assert native_core_bin.CORE_VERSION == native_core_bin.expected_core_version(str(REPO_ROOT))
    (fake_repo / "crates" / "agy-omo-core" / "Cargo.toml").write_text('[package]\nname = "x"\nversion = "3.6.0"\n', encoding="utf-8")
    (fake_repo / "crates" / "agy-omo-core" / "src" / "main.rs").write_text("fn main(){}\n", encoding="utf-8")
    (fake_repo / "plugins" / "omo-native").mkdir(parents=True)
    (fake_repo / "plugins" / "omo-native" / "plugin.json").write_text('{"version":"3.6.0"}\n', encoding="utf-8")
    monkeypatch.setattr(native_core_bin.shutil, "which", lambda name: "/fake/cargo" if name == "cargo" else None)
    monkeypatch.setattr(
        native_core_bin.subprocess,
        "run",
        lambda *args, **kwargs: (_ for _ in ()).throw(subprocess.TimeoutExpired("cargo", 180)),
    )
    assert native_core_bin.ensure_local_binary(str(fake_repo), cache_root=str(cache_root)) is None
    assert not stale_bin.exists()

    assert native_core_bin.expected_core_version(str(tmp_path / "missing-repo")) is None
    assert native_core_bin.ensure_local_binary(str(tmp_path / "missing-repo"), cache_root=str(cache_root)) is None
    calls = {"hc": 0, "write": 0}
    monkeypatch.setattr(native_core_bin, "expected_core_version", lambda repo_root=None: None)
    monkeypatch.setattr(
        native_core_bin.hc_fleet_transport,
        "run_hc",
        lambda *args, **kwargs: (calls.__setitem__("hc", calls["hc"] + 1) or SimpleNamespace(returncode=0, stdout=b"Linux\nx86_64\n")),
    )
    monkeypatch.setattr(
        native_core_bin.hc_fleet_transport,
        "remote_write",
        lambda *args, **kwargs: calls.__setitem__("write", calls["write"] + 1),
    )
    assert native_core_bin.deploy_remote_binary("peer-box", "unix", cache_root=str(cache_root)) is False
    assert calls == {"hc": 0, "write": 0}


def test_semver_audit_standalone_and_invalid_version_guards(tmp_path: Path) -> None:
    assert omo_paths.parse_semver("not-a-semver") is None
    assert omo_paths.parse_semver("4.0.0") == (4, 0, 0)
    assert omo_paths.compare_semver("4.0.0", "3.10.3") > 0
    assert omo_paths.compare_semver("3.10.3", "4.0.0") < 0
    assert omo_paths.compare_semver("4.0.0", "4.0.0") == 0

    rt_dir = tmp_path / "binary-runtime"
    (rt_dir / "1.0.0-rc.1" / "plugin").mkdir(parents=True)
    (rt_dir / "1.0.0" / "plugin").mkdir(parents=True)
    (rt_dir / "backup-9.0.0-old" / "plugin").mkdir(parents=True)
    assert omo_paths._scan_standalone(str(rt_dir)) == str(rt_dir / "1.0.0")


def test_tla_specs_manifest_and_model_checking() -> None:
    manifest_p = REPO_ROOT / "specs" / "tla" / "manifest.json"
    assert manifest_p.is_file()
    manifest = json.loads(manifest_p.read_text(encoding="utf-8"))
    models = manifest.get("models") or []
    assert len(models) >= 3
    for entry in models:
        spec_p = REPO_ROOT / entry["spec"]
        assert spec_p.is_file(), f"Missing TLA spec: {entry['spec']}"
        sources = entry.get("sources") or []
        assert sources, f"Model {entry['spec']} missing sources"
        for src in sources:
            assert (REPO_ROOT / src).is_file(), f"Missing source: {src}"

    tla_bin = shutil.which("tla")
    npx = shutil.which("npx")
    cmd_prefix: list[str] | None = None
    if tla_bin:
        cmd_prefix = [tla_bin]
    elif npx:
        probe = subprocess.run([npx, "--no-install", "tla", "--version"], capture_output=True, text=True, timeout=15)
        if probe.returncode == 0:
            cmd_prefix = [npx, "--no-install", "tla"]
    if cmd_prefix is not None:
        for entry in models:
            res = subprocess.run(
                [*cmd_prefix, str(REPO_ROOT / entry["spec"]), "-noTE"],
                capture_output=True,
                text=True,
                timeout=30,
            )
            assert res.returncode == 0, f"TLA spec failed ({entry['spec']}):\n{res.stdout}\n{res.stderr}"
            assert "No error has been found" in res.stdout


@pytest.mark.skipif(not RUST_BIN.is_file(), reason="Release agy-omo-core binary not built yet")
def test_rust_and_python_hook_state_read_flag_interop_via_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    iso_tmp = tmp_path / "iso-tmp"
    iso_tmp.mkdir()
    surface_dir = tmp_path / "surface"
    surface_dir.mkdir()
    ws = tmp_path / "ws"
    ws.mkdir()
    target = ws / "app.py"
    target.write_text("print(1)\n", encoding="utf-8")

    env = dict(os.environ)
    env["HOME"] = str(tmp_path)
    env["OMO_SURFACE_BASE"] = str(surface_dir)
    env["OMO_NATIVE_SCRIPTS_DIR"] = str(SCRIPTS_DIR)
    env["TMPDIR"] = str(iso_tmp)
    env["TEMP"] = str(iso_tmp)
    env["TMP"] = str(iso_tmp)
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surface_dir))
    hook_state._READY_CONV_DIRS.clear()

    cid = "interop-conv-rust-python-001"
    post_payload = json.dumps({
        "conversationId": cid,
        "toolCall": {"name": "read_file", "args": {"Path": "", "TargetFile": str(target)}},
        "cwd": str(ws),
        "stepIdx": 1,
    })
    post_res = subprocess.run(
        [str(RUST_BIN), "hook", "post-tool"],
        input=post_payload,
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert post_res.returncode == 0
    assert hook_state.has_read_flag(cid, str(target)) is True

    pre_payload = json.dumps({
        "conversationId": cid,
        "toolCall": {"name": "write_file", "args": {"Path": "", "TargetFile": str(target), "Overwrite": True}},
        "cwd": str(ws),
    })
    pre_res = subprocess.run(
        [str(RUST_BIN), "hook", "pre-tool"],
        input=pre_payload,
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert pre_res.returncode == 0
    assert json.loads(pre_res.stdout)["decision"] == "allow"

    target2 = ws / "second.py"
    target2.write_text("print(2)\n", encoding="utf-8")
    hook_state.mark_read_flag(cid, str(target2))
    pre_payload2 = json.dumps({
        "conversationId": cid,
        "toolCall": {"name": "write_file", "args": {"Path": str(target2), "Overwrite": True}},
        "cwd": str(ws),
    })
    pre_res2 = subprocess.run(
        [str(RUST_BIN), "hook", "pre-tool"],
        input=pre_payload2,
        capture_output=True,
        text=True,
        env=env,
        timeout=10,
    )
    assert pre_res2.returncode == 0
    assert json.loads(pre_res2.stdout)["decision"] == "allow"


@pytest.mark.skipif(not RUST_BIN.is_file(), reason="Release agy-omo-core binary not built yet")
def test_rust_and_python_differential_shell_and_read_guard_parity(tmp_path: Path) -> None:
    iso_tmp = tmp_path / "iso-tmp"
    iso_tmp.mkdir()
    surface_dir = tmp_path / "surface"
    surface_dir.mkdir()
    ws = tmp_path / "ws"
    ws.mkdir()
    app_file = ws / "install.py"
    app_file.write_text("print('app')\n", encoding="utf-8")
    bak_file = ws / "install.py.bak"
    bak_file.write_text("print('bak')\n", encoding="utf-8")

    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(
        json.dumps({"type": "USER_INPUT", "content": f"please do not read_file {app_file}"}) + "\n"
        + json.dumps({"type": "TOOL_CALL", "name": "read_file", "args": {"Path": str(bak_file)}}) + "\n"
        + json.dumps({"type": "TOOL_CALL", "name": "read_file", "args": {"Path": str(app_file)}, "error": "permission denied"}) + "\n",
        encoding="utf-8",
    )

    env = dict(os.environ)
    env["HOME"] = str(tmp_path)
    env["OMO_SURFACE_BASE"] = str(surface_dir)
    env["OMO_NATIVE_SCRIPTS_DIR"] = str(SCRIPTS_DIR)
    env["TMPDIR"] = str(iso_tmp)
    env["TEMP"] = str(iso_tmp)
    env["TMP"] = str(iso_tmp)

    for write_args in ({"Path": str(app_file)}, {"Path": "", "TargetFile": str(app_file)}):
        bypass_payload = json.dumps({
            "conversationId": "diff-rw-bypass",
            "transcriptPath": str(transcript),
            "cwd": str(ws),
            "toolCall": {"name": "write_file", "args": write_args},
        })
        r_rw = subprocess.run([str(RUST_BIN), "hook", "pre-tool"], input=bypass_payload, capture_output=True, text=True, env=env, timeout=10)
        assert r_rw.returncode == 0
        assert json.loads(r_rw.stdout)["decision"] == "deny"

    empty_primary_cmd = json.dumps({
        "conversationId": "diff-shell-empty-primary",
        "cwd": str(ws),
        "toolCall": {"name": "run_command", "args": {"CommandLine": "", "command": "rm -rf /"}},
    })
    r_emp = subprocess.run([str(RUST_BIN), "hook", "pre-tool"], input=empty_primary_cmd, capture_output=True, text=True, env=env, timeout=10)
    assert r_emp.returncode == 0
    assert json.loads(r_emp.stdout)["decision"] == "deny"

    cmds = [
        "git status",
        "git diff --output=/tmp/pwn.txt",
        'git diff --"output"=/tmp/pwn.txt',
        'rg "--pre" sh foo',
        'rg --"pre"=sh foo',
        r"rg --\pre sh foo",
        "tree -o /tmp/out.txt",
        "hostname evil",
        "date -s 2020-01-01",
        "ls -la",
        "rm -rf /",
        "sudo rm -rf ~",
        "env FOO=1 rm -rf /",
        "sh -c 'rm -rf /'",
        "git push --force origin main",
        "git push -f origin master",
        "git push --force origin feature-x",
        "git reset --hard HEAD~1",
        "git commit -m 'feat: x\n\nCo-Authored-By: Bot <b@x.com>'",
        "git commit --trailer 'Co-Authored-By: Bot <b@x.com>' -m x",
        "python3 -c 'import browser_cookie3'",
        "echo ok > /tmp/out.txt",
        "ls && rm -rf /",
    ]
    for cmd in cmds:
        payload = json.dumps({
            "conversationId": "diff-shell-001",
            "cwd": str(ws),
            "toolCall": {"name": "run_command", "args": {"CommandLine": cmd}},
        })
        r_rust = subprocess.run([str(RUST_BIN), "hook", "pre-tool"], input=payload, capture_output=True, text=True, env=env, timeout=10)
        r_py = subprocess.run([sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "hook_pre_tool.py")], input=payload, capture_output=True, text=True, env=env, timeout=10)
        assert r_rust.returncode == 0 and r_py.returncode == 0
        assert json.loads(r_rust.stdout)["decision"] == json.loads(r_py.stdout)["decision"], f"mismatch for cmd={cmd}"


@pytest.mark.skipif(not RUST_BIN.is_file(), reason="Release agy-omo-core binary not built yet")
def test_rust_redactor_utf8_and_rfc6750_bearer() -> None:
    sample = "안녕하세요 🚀 Bearer   double~space_secret_999 token=ghp_123456789012345678901234567890123456 key=sk-ant-api03-abcdefghijklmnopqrstuvwx"
    res = subprocess.run(
        [str(RUST_BIN), "redact"],
        input=sample,
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert res.returncode == 0
    assert "안녕하세요 🚀 Bearer [REDACTED]" in res.stdout
    assert "space_secret_999" not in res.stdout
    assert "ghp_" not in res.stdout
    assert "sk-ant-" not in res.stdout


def test_tilde_omo_memory_home_expands_for_python_memfs_tracking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import agy_print_runner
    import omo_memory_bridge
    import surface_guards

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OMO_MEMORY_HOME", "~/custom/memory")
    mem_file = tmp_path / "custom" / "memory" / "agents" / "a1" / "repo" / "notes" / "tip.md"
    mem_file.parent.mkdir(parents=True)
    mem_file.write_text("# tip\n", encoding="utf-8")
    assert omo_paths.omo_memory_home() == str(tmp_path / "custom" / "memory")

    tracked: list[tuple[str, str]] = []
    monkeypatch.setattr(omo_memory_bridge, "track_memfs_file_read", lambda cwd, p: tracked.append((cwd, p)))
    surface_dir = tmp_path / "surf"
    monkeypatch.setenv("OMO_SURFACE_BASE", str(surface_dir))
    hook_state._READY_CONV_DIRS.clear()
    inp = surface_guards.HookToolInput(
        conv_id="tilde-mem-1",
        tool_name="read_file",
        args={"Path": str(mem_file)},
        cwd=str(tmp_path),
        transcript_path="",
        artifact_dir="",
        error="",
        step_idx=1,
    )
    surface_guards.process_post_tool(inp)
    assert tracked == [(str(tmp_path), str(mem_file))]

    reg = tmp_path / "aborted.json"
    monkeypatch.setenv("OMO_ABORTED_AGY_CONVS_PATH", str(reg))
    assert agy_print_runner.record_aborted_conversation("conv-lockfree-1", reason="timeout") is True
    assert agy_print_runner.get_aborted_conversation("conv-lockfree-1") is not None
    agy_print_runner.clear_aborted_conversation("conv-lockfree-1")
    assert agy_print_runner.get_aborted_conversation("conv-lockfree-1") is None


def test_native_core_statusline_subcommand_and_windows_atomic_swap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import full_permissions as fp  # noqa: PLC0415

    assert fp.statusline_config_for_os("windows", native_core=True)["command"] == r"%USERPROFILE%\.gemini\config\plugins\omo-native\bin\agy-omo-core.exe statusline"
    assert fp.statusline_config_for_os("unix", native_core=True)["command"] == "~/.gemini/config/plugins/omo-native/bin/agy-omo-core statusline"

    bin_path = native_core_bin.ensure_local_binary(str(REPO_ROOT))
    assert bin_path and Path(bin_path).is_file()
    env = dict(
        os.environ,
        NO_COLOR="1",
        OMO_STATUSLINE_PREFS_PATH=str(tmp_path / "prefs.json"),
        OMO_STATUSLINE_SNAPSHOT_PATH=str(tmp_path / "snap.json"),
        OMO_AGY_SETTINGS_PATH=str(tmp_path / "settings.json"),
        OMO_AGY_USAGE_CACHE_PATH=str(tmp_path / "usage.json"),
        OMO_AGY_ACCOUNT_CACHE_PATH=str(tmp_path / "acct.json"),
        OMO_CODEX_RATE_LIMITS_PATH=str(tmp_path / "codex.json"),
        OMO_CLAUDE_RATE_LIMITS_PATH=str(tmp_path / "claude.json"),
        OMO_OTHER_AGENTS_CACHE_PATH=str(tmp_path / "other.json"),
        OMO_SURFACE_BASE=str(tmp_path / "surf"),
        OMO_MEMORY_HOME=str(tmp_path / "mem"),
    )
    payload = json.dumps({
        "terminal_width": 100,
        "agent_state": "working",
        "quota": {"gemini-weekly": {"remaining_fraction": 0.77, "reset_in_seconds": 360000}},
    })
    res = subprocess.run([bin_path, "statusline"], input=payload, text=True, capture_output=True, env=env, timeout=5)
    assert res.returncode == 0 and res.stderr == ""
    assert "WORKING" in res.stdout and "G7d 77%" in res.stdout and "\x1b[" not in res.stdout
    bad = subprocess.run([bin_path, "statusline"], input="{not-json", text=True, capture_output=True, env=env, timeout=5)
    assert bad.returncode == 0

    # Verify Windows remote deploy stages `.new` and atomically swaps `.old`/`.exe`
    cache_root = tmp_path / "win-cache"
    win_bin = cache_root / "windows-x86_64" / "agy-omo-core.exe"
    win_bin.parent.mkdir(parents=True)
    win_bin.write_bytes(b"MZ-test")
    writes: list[str] = []
    execs: list[list[str]] = []
    monkeypatch.setattr(native_core_bin, "local_target_tag", lambda: "darwin-arm64")
    monkeypatch.setattr(native_core_bin, "detect_remote_target_tag", lambda _m, _o: "windows-x86_64")
    monkeypatch.setattr(native_core_bin.hc_fleet_transport, "remote_write", lambda _m, rel, _b: writes.append(rel))
    monkeypatch.setattr(
        native_core_bin.hc_fleet_transport,
        "run_hc",
        lambda args, **_kw: (execs.append(list(args)) or SimpleNamespace(returncode=0, stdout=f"agy-omo-core {native_core_bin.CORE_VERSION}\n".encode("utf-8"))),
    )
    assert native_core_bin.deploy_remote_binary("win-box", "windows", cache_root=str(cache_root)) is True
    assert writes == [".gemini/config/plugins/omo-native/bin/agy-omo-core.exe.new"]
    assert len(execs) == 1 and "os.replace(n,d)" in " ".join(execs[0])


def test_deploy_remote_binary_stale_cache_guard_never_clobbers_remote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache_root = tmp_path / "stale-cache"
    local_tag = native_core_bin.local_target_tag() or "darwin-arm64"
    local_os = "windows" if local_tag.startswith("windows-") else "unix"

    # 1. Same-arch stale cached binary fails local verification BEFORE any remote upload.
    same_bin = Path(native_core_bin.cached_binary_path(local_tag, cache_root=str(cache_root)))
    same_bin.parent.mkdir(parents=True, exist_ok=True)
    same_bin.write_text("#!/bin/sh\necho 'agy-omo-core 4.1.0'\n", encoding="utf-8")
    if os.name != "nt":
        same_bin.chmod(0o755)
    writes: list[str] = []
    execs: list[list[str]] = []
    monkeypatch.setattr(native_core_bin, "detect_remote_target_tag", lambda _m, _o: local_tag)
    monkeypatch.setattr(native_core_bin.hc_fleet_transport, "remote_write", lambda _m, rel, _b: writes.append(rel))
    monkeypatch.setattr(
        native_core_bin.hc_fleet_transport,
        "run_hc",
        lambda args, **_kw: (execs.append(list(args)) or SimpleNamespace(returncode=0, stdout=b"")),
    )
    assert native_core_bin.deploy_remote_binary("same-box", local_os, cache_root=str(cache_root)) is False
    assert writes == [] and execs == []

    # 2. Cross-arch sibling version.txt mismatch skips upload before touching remote host.
    cross_tag = "linux-x86_64" if local_tag != "linux-x86_64" else "darwin-arm64"
    cross_bin = Path(native_core_bin.cached_binary_path(cross_tag, cache_root=str(cache_root)))
    cross_bin.parent.mkdir(parents=True, exist_ok=True)
    cross_bin.write_bytes(b"ELF-stale")
    (cross_bin.parent / "version.txt").write_text("4.1.0\n", encoding="utf-8")
    monkeypatch.setattr(native_core_bin, "detect_remote_target_tag", lambda _m, _o: cross_tag)
    assert native_core_bin.deploy_remote_binary("cross-box", "unix", cache_root=str(cache_root)) is False
    assert writes == [] and execs == []

    # 3. Cross-arch without version.txt: remote --version mismatch removes `.new` and preserves live binary.
    (cross_bin.parent / "version.txt").unlink()
    if os.name != "nt":
        fake_remote_home = tmp_path / "remote-home"
        live_bin = fake_remote_home / ".gemini" / "config" / "plugins" / "omo-native" / "bin" / "agy-omo-core"
        live_bin.parent.mkdir(parents=True, exist_ok=True)
        live_bin.write_text("#!/bin/sh\necho 'LIVE-GOOD-BINARY'\n", encoding="utf-8")
        live_bin.chmod(0o755)
        cross_bin.write_text("#!/bin/sh\necho 'agy-omo-core 4.1.0'\n", encoding="utf-8")

        def real_sim_write(_m: str, rel: str, blob: bytes) -> None:
            writes.append(rel)
            dst = fake_remote_home / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(blob)

        def real_sim_hc(args: list[str], **_kw: object) -> subprocess.CompletedProcess[bytes]:  # noqa: OBJECT_OK
            execs.append(list(args))
            sh_idx = args.index("-c") + 1
            env = dict(os.environ, HOME=str(fake_remote_home))
            return subprocess.run(["sh", "-c", args[sh_idx]], capture_output=True, env=env, timeout=10)

        monkeypatch.setattr(native_core_bin.hc_fleet_transport, "remote_write", real_sim_write)
        monkeypatch.setattr(native_core_bin.hc_fleet_transport, "run_hc", real_sim_hc)
        assert native_core_bin.deploy_remote_binary("cross-box", "unix", cache_root=str(cache_root)) is False
        assert not (live_bin.parent / "agy-omo-core.new").exists()
        assert "LIVE-GOOD-BINARY" in live_bin.read_text(encoding="utf-8")

    # 4. Cross-arch Windows remote command verifies `.new` before swapping and removes `.new` on mismatch.
    win_tag = "windows-x86_64"
    win_bin = Path(native_core_bin.cached_binary_path(win_tag, cache_root=str(cache_root)))
    win_bin.parent.mkdir(parents=True, exist_ok=True)
    win_bin.write_bytes(b"MZ-stale")
    win_execs: list[list[str]] = []
    monkeypatch.setattr(native_core_bin, "local_target_tag", lambda: "darwin-arm64")
    monkeypatch.setattr(native_core_bin, "detect_remote_target_tag", lambda _m, _o: win_tag)
    monkeypatch.setattr(native_core_bin.hc_fleet_transport, "remote_write", lambda _m, _r, _b: None)
    monkeypatch.setattr(
        native_core_bin.hc_fleet_transport,
        "run_hc",
        lambda args, **_kw: (win_execs.append(list(args)) or SimpleNamespace(returncode=1, stdout=b"agy-omo-core 4.1.0\n", stderr=b"")),
    )
    assert native_core_bin.deploy_remote_binary("win-stale", "windows", cache_root=str(cache_root)) is False
    assert len(win_execs) == 2  # swap command + unconditional best-effort .new cleanup
    cmd_str = " ".join(win_execs[0])
    assert cmd_str.index("--version") < cmd_str.index("os.replace(n,d)")
    assert "os.remove(n)" in cmd_str
    assert "os.replace(o,d)" in cmd_str

    # 5. Invalid UTF-8 in sibling version.txt safely rejects cache instead of raising UnicodeDecodeError.
    bad_utf8_bin = Path(native_core_bin.cached_binary_path("linux-x86_64", cache_root=str(cache_root)))
    bad_utf8_bin.parent.mkdir(parents=True, exist_ok=True)
    bad_utf8_bin.write_bytes(b"ELF-bytes")
    (bad_utf8_bin.parent / "version.txt").write_bytes(b"\xff\xfe\x80\x81")
    monkeypatch.setattr(native_core_bin, "local_target_tag", lambda: "darwin-arm64")
    monkeypatch.setattr(native_core_bin, "detect_remote_target_tag", lambda _m, _o: "linux-x86_64")
    assert native_core_bin.deploy_remote_binary("bad-utf8", "unix", cache_root=str(cache_root)) is False

    # 6. Transport failure & timeout trigger unconditional `.new` cleanup on both Windows and Unix.
    (bad_utf8_bin.parent / "version.txt").unlink()
    for os_kind, tag in (("windows", "windows-x86_64"), ("unix", "linux-x86_64")):
        for exc_factory in (
            lambda: subprocess.TimeoutExpired(cmd=["hc"], timeout=15),
            lambda: native_core_bin.hc_fleet_transport.FleetDeployError("transport reset"),
        ):
            calls: list[list[str]] = []

            def fail_then_cleanup(args: list[str], **_kw: object) -> SimpleNamespace:  # noqa: OBJECT_OK
                calls.append(list(args))
                if len(calls) == 1:
                    raise exc_factory()
                return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

            monkeypatch.setattr(native_core_bin, "detect_remote_target_tag", lambda _m, _o, t=tag: t)
            monkeypatch.setattr(native_core_bin.hc_fleet_transport, "remote_write", lambda _m, _r, _b: None)
            monkeypatch.setattr(native_core_bin.hc_fleet_transport, "run_hc", fail_then_cleanup)
            assert native_core_bin.deploy_remote_binary("err-box", os_kind, cache_root=str(cache_root)) is False
            assert len(calls) == 2 and ".new" in " ".join(calls[1])

        # 6b. If remote_write creates `.new` and then raises TimeoutExpired or FleetDeployError on ack, cleanup still runs.
        for exc_factory in (
            lambda: subprocess.TimeoutExpired(cmd=["hc", "file", "write"], timeout=15),
            lambda: native_core_bin.hc_fleet_transport.FleetDeployError("ack lost"),
        ):
            rw_calls: list[list[str]] = []
            sim_home = tmp_path / f"rw-fail-{os_kind}-{len(rw_calls)}"
            rel_created: list[Path] = []

            def partial_remote_write(_m: str, rel: str, blob: bytes) -> None:
                p = sim_home / rel
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(blob)
                rel_created.append(p)
                raise exc_factory()

            def cleanup_hc(args: list[str], **_kw: object) -> SimpleNamespace:  # noqa: OBJECT_OK
                rw_calls.append(list(args))
                for p in rel_created:
                    if p.exists():
                        p.unlink()
                return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")

            monkeypatch.setattr(native_core_bin, "detect_remote_target_tag", lambda _m, _o, t=tag: t)
            monkeypatch.setattr(native_core_bin.hc_fleet_transport, "remote_write", partial_remote_write)
            monkeypatch.setattr(native_core_bin.hc_fleet_transport, "run_hc", cleanup_hc)
            assert native_core_bin.deploy_remote_binary("rw-err-box", os_kind, cache_root=str(cache_root)) is False
            assert len(rw_calls) == 1 and ".new" in " ".join(rw_calls[0])
            assert rel_created and not rel_created[0].exists()

    # 7. Real execution of Windows swap script verifies rollback restores `.old` -> live when `os.replace(n, d)` fails.
    exp_ver = native_core_bin.CORE_VERSION
    swap_code = native_core_bin._win_swap_script(exp_ver)
    win_home = tmp_path / "win-sim-home"
    bin_dir = win_home / ".gemini" / "config" / "plugins" / "omo-native" / "bin"
    bin_dir.mkdir(parents=True)
    live_exe = bin_dir / "agy-omo-core.exe"
    new_exe = bin_dir / "agy-omo-core.exe.new"
    live_exe.write_bytes(b"LIVE-V1")
    new_exe.write_bytes(b"CANDIDATE-V2")
    harness = (
        "import os, subprocess, types\n"
        f"os.environ['HOME'] = {str(win_home)!r}\n"
        f"os.environ['USERPROFILE'] = {str(win_home)!r}\n"
        f"subprocess.run = lambda *a, **kw: types.SimpleNamespace(returncode=0, stdout='agy-omo-core {exp_ver}\\n')\n"
        "_real_replace = os.replace\n"
        "def _flaky_replace(src, dst):\n"
        "    if src.endswith('.new'): raise PermissionError('locked')\n"
        "    return _real_replace(src, dst)\n"
        "os.replace = _flaky_replace\n"
        + swap_code
    )
    rb = subprocess.run([sys.executable, "-c", harness], capture_output=True, text=True, timeout=10)
    assert rb.returncode == 1
    assert live_exe.is_file() and live_exe.read_bytes() == b"LIVE-V1"
    assert not new_exe.exists()


@pytest.mark.skipif(not RUST_BIN.is_file(), reason="Release agy-omo-core binary not built yet")
def test_rust_and_python_differential_stop_hook_parity(tmp_path: Path) -> None:
    """Verify 100% output + persisted-state parity between `agy-omo-core hook stop` and `hook_stop.py`."""
    clean_ws = tmp_path / "clean-ws"
    clean_ws.mkdir()
    goal_ws = tmp_path / "goal-ws"
    gdir = goal_ws / ".omo" / "ulw-loop" / "conv-goal-1"
    gdir.mkdir(parents=True)
    (gdir / "goals.json").write_text(
        json.dumps({
            "driverStatus": "active",
            "revision": 1,
            "goals": [{"id": "G001", "title": "Finish", "status": "in_progress", "successCriteria": []}],
        }),
        encoding="utf-8",
    )

    cases = [
        ("empty-cid", {"conversationId": ""}),
        ("not-idle", {"conversationId": "c-idle", "terminationReason": "NO_TOOL_CALL", "fullyIdle": False}),
        ("will-retry", {"conversationId": "c-retry", "terminationReason": "NO_TOOL_CALL", "willRetry": True}),
        ("error-with-retry", {"conversationId": "c-err-retry", "terminationReason": "ERROR", "willRetry": True, "cwd": str(clean_ws)}),
        ("aborted-not-idle", {"conversationId": "c-abort", "terminationReason": "NO_TOOL_CALL", "aborted": True, "fullyIdle": False, "cwd": str(clean_ws)}),
        ("claim-without-receipt", {"conversationId": "c-claim", "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "All tests passed.", "cwd": str(clean_ws)}),
        ("deep-nested-claim", {"conversationId": "c-deep", "terminationReason": "NO_TOOL_CALL", "finalModelOutput": "All tests passed.", "extra": json.loads("[" * 132 + "0" + "]" * 132), "cwd": str(clean_ws)}),
        ("numeric-cid-error", {"conversationId": 7, "terminationReason": "ERROR", "cwd": str(clean_ws)}),
        ("clean-idle", {"conversationId": "c-clean", "terminationReason": "NO_TOOL_CALL", "cwd": str(clean_ws)}),
        ("active-goal-loop", {"conversationId": "conv-goal-1", "terminationReason": "NO_TOOL_CALL", "cwd": str(goal_ws)}),
        ("relative-goal-loop", {"conversationId": "conv-goal-1", "terminationReason": "NO_TOOL_CALL", "cwd": "."}),
        ("parent-dotdot-goal-loop", {"conversationId": "conv-goal-1", "terminationReason": "NO_TOOL_CALL", "cwd": str(tmp_path / "missing" / ".." / "goal-ws")}),
        ("pending-question", {"conversationId": "c-pq", "terminationReason": "NO_TOOL_CALL", "hasPendingQuestion": True, "cwd": str(clean_ws)}),
    ]

    def _norm_state_dir(base: Path) -> dict[str, object]:
        out: dict[str, object] = {}
        for p in sorted(base.rglob("*.json")):
            doc = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                doc = {k: ("<ts>" if k in ("ts", "updatedAt") else v) for k, v in doc.items()}
            out[p.relative_to(base).as_posix()] = doc
        return out

    for idx, (label, payload) in enumerate(cases):
        s_rust = tmp_path / f"surf-rust-{idx}"
        s_py = tmp_path / f"surf-py-{idx}"
        s_rust.mkdir()
        s_py.mkdir()
        base_env = dict(os.environ, HOME=str(tmp_path), OMO_NATIVE_SCRIPTS_DIR=str(SCRIPTS_DIR), AGY_OMO_DISABLE_ERROR_LOG="1")
        raw = json.dumps(payload)
        run_cwd = str(goal_ws) if label == "relative-goal-loop" else None
        r_rust = subprocess.run([str(RUST_BIN), "hook", "stop"], input=raw, capture_output=True, text=True, cwd=run_cwd, env={**base_env, "OMO_SURFACE_BASE": str(s_rust)}, timeout=10)
        r_py = subprocess.run([sys.executable, "-X", "utf8", "-I", str(SCRIPTS_DIR / "hook_stop.py")], input=raw, capture_output=True, text=True, cwd=run_cwd, env={**base_env, "OMO_SURFACE_BASE": str(s_py)}, timeout=10)
        assert r_rust.returncode == 0 and r_py.returncode == 0, (label, r_rust.stderr, r_py.stderr)
        rust_out, py_out = json.loads(r_rust.stdout), json.loads(r_py.stdout)
        assert rust_out == py_out, f"Stop output mismatch on {label}"
        assert _norm_state_dir(s_rust) == _norm_state_dir(s_py), f"Persisted-state mismatch on {label}"
        if label in ("active-goal-loop", "relative-goal-loop", "parent-dotdot-goal-loop"):
            assert rust_out.get("decision") == "continue", f"Expected goal continuation on {label}"
        if label in ("error-with-retry", "aborted-not-idle", "numeric-cid-error"):
            assert list(s_rust.rglob("interrupted.json")), f"Missing interrupted.json side effect on {label}"

    # Broken stdout pipe on fast-path MUST propagate non-zero exit status (P2-7)
    if os.name != "nt":
        rd_fd, wr_fd = os.pipe()
        os.close(rd_fd)
        try:
            r_pipe = subprocess.run(
                [str(RUST_BIN), "hook", "stop"],
                input=b'{"conversationId":""}',
                stdout=wr_fd,
                stderr=subprocess.PIPE,
                timeout=10,
            )
            assert r_pipe.returncode != 0
        finally:
            os.close(wr_fd)
