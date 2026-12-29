"""Tests for `omo_paths` precedence, standalone sync, memory write locking, and engine resolution."""
from __future__ import annotations

import builtins
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"

for _p in (str(NATIVE_SCRIPTS), str(BUNDLE_SCRIPTS)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agy_omo_config  # noqa: E402
import engine_installer  # noqa: E402
import omo_config  # noqa: E402
import omo_memory_core as core  # noqa: E402
import omo_memory_doctor  # noqa: E402
import omo_memory_git  # noqa: E402
import omo_paths  # noqa: E402


def _make_plugin_dir(root: Path, *, with_skills: bool = False) -> Path:
    target = root / "plugin" / "skills" if with_skills else root / "plugin"
    target.mkdir(parents=True, exist_ok=True)
    return root


def _clear_omo_env(monkeypatch: pytest.MonkeyPatch, fake_home: Path, empty_path: Path) -> None:
    for var in ("OMO_AI_ROOT", "OMO_HOME", "OMO_CONFIG_PATH", "AGY_OMO_CONFIG_PATH", "OMO_MEMORY_HOME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setenv("USERPROFILE", str(fake_home))
    monkeypatch.setenv("PATH", str(empty_path))


def _make_executable(path: Path, content: str = "#!/bin/sh\nexit 0\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    if os.name != "nt":
        path.chmod(0o755)
    return path


class TestOmoPathsPrecedence:
    def test_omo_ai_root_env_exists_returns_env(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_home = tmp_path / "home"
        empty_path = tmp_path / "bin"
        empty_path.mkdir()
        _clear_omo_env(monkeypatch, fake_home, empty_path)
        env_root = tmp_path / "custom-omo"
        _make_plugin_dir(env_root)
        _make_plugin_dir(fake_home / ".omo" / "binary-runtime" / "9.9.9")
        _make_plugin_dir(fake_home / ".bun" / "install" / "global" / "node_modules" / "omo-ai")
        monkeypatch.setenv("OMO_AI_ROOT", str(env_root))

        root, method = omo_paths.resolve_omo_install()
        assert (root, method) == (os.path.abspath(str(env_root)), "env")

    def test_omo_ai_root_env_missing_never_falls_through(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_home = tmp_path / "home"
        empty_path = tmp_path / "bin"
        empty_path.mkdir()
        _clear_omo_env(monkeypatch, fake_home, empty_path)
        _make_plugin_dir(fake_home / ".omo" / "binary-runtime" / "2.0.0")
        _make_plugin_dir(fake_home / ".bun" / "install" / "global" / "node_modules" / "omo-ai")
        missing_root = tmp_path / "does-not-exist"
        monkeypatch.setenv("OMO_AI_ROOT", str(missing_root))

        root, method = omo_paths.resolve_omo_install()
        assert (root, method) == (os.path.abspath(str(missing_root)), "missing")

    def test_install_json_standalone_beats_higher_runtime_subdir(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_home = tmp_path / "home"
        empty_path = tmp_path / "bin"
        empty_path.mkdir()
        _clear_omo_env(monkeypatch, fake_home, empty_path)
        omo_dir = fake_home / ".omo"
        pinned = _make_plugin_dir(omo_dir / "binary-runtime" / "1.2.3")
        _make_plugin_dir(omo_dir / "binary-runtime" / "9.9.9")
        _make_plugin_dir(fake_home / ".bun" / "install" / "global" / "node_modules" / "omo-ai")
        (omo_dir / "install.json").write_text(json.dumps({"method": "standalone", "version": "1.2.3"}), encoding="utf-8")

        root, method = omo_paths.resolve_omo_install()
        assert (root, method) == (str(pinned), "standalone")

    def test_binary_runtime_picks_highest_semver_over_lex_order(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_home = tmp_path / "home"
        empty_path = tmp_path / "bin"
        empty_path.mkdir()
        _clear_omo_env(monkeypatch, fake_home, empty_path)
        rt = fake_home / ".omo" / "binary-runtime"
        _make_plugin_dir(rt / "1.5.0")
        highest = _make_plugin_dir(rt / "1.10.0")
        (rt / "99.0.0").mkdir(parents=True)
        (rt / "not-a-version" / "plugin").mkdir(parents=True)

        root, method = omo_paths.resolve_omo_install()
        assert (root, method) == (str(highest), "standalone")

    def test_unpinned_stale_binary_runtime_loses_to_bun_global(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_home = tmp_path / "home"
        empty_path = tmp_path / "bin"
        empty_path.mkdir()
        _clear_omo_env(monkeypatch, fake_home, empty_path)
        _make_plugin_dir(fake_home / ".omo" / "binary-runtime" / "5.1.59")
        bun_global = _make_plugin_dir(fake_home / ".bun" / "install" / "global" / "node_modules" / "omo-ai")

        assert omo_paths.resolve_omo_install() == (str(bun_global), "bun")

    def test_bun_primary_and_cache_fallback(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_home = tmp_path / "home"
        empty_path = tmp_path / "bin"
        empty_path.mkdir()
        _clear_omo_env(monkeypatch, fake_home, empty_path)

        cache_bun = _make_plugin_dir(fake_home / ".cache" / ".bun" / "install" / "global" / "node_modules" / "omo-ai")
        assert omo_paths.resolve_omo_install() == (str(cache_bun), "bun")

        primary_bun = _make_plugin_dir(fake_home / ".bun" / "install" / "global" / "node_modules" / "omo-ai")
        assert omo_paths.resolve_omo_install() == (str(primary_bun), "bun")

    def test_path_symlink_walk_up_three_parents(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_home = tmp_path / "home"
        bin_dir = tmp_path / "bin"
        bin_dir.mkdir()
        _clear_omo_env(monkeypatch, fake_home, bin_dir)
        pkg_root = _make_plugin_dir(tmp_path / "pkg-omo", with_skills=True)
        real_bin = _make_executable(pkg_root / "bin" / "omo")
        sym = bin_dir / "omo"
        try:
            sym.symlink_to(real_bin)
        except OSError:
            pytest.skip("symlinks unavailable in this environment")
        monkeypatch.setattr(omo_paths, "extended_env", lambda extra_dirs=(): {"PATH": str(bin_dir)})

        root, method = omo_paths.resolve_omo_install()
        assert (root, method) == (str(pkg_root.resolve()), "path")

    def test_none_present_returns_none_missing(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        fake_home = tmp_path / "home"
        empty_path = tmp_path / "bin"
        empty_path.mkdir()
        _clear_omo_env(monkeypatch, fake_home, empty_path)
        monkeypatch.setattr(omo_paths, "extended_env", lambda extra_dirs=(): {"PATH": str(empty_path)})

        assert omo_paths.resolve_omo_install() == (None, "missing")


def test_omo_home_and_explicit_overrides(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_home = tmp_path / "home"
    custom_home = tmp_path / "custom-omo-home"
    empty_path = tmp_path / "bin"
    empty_path.mkdir()
    _clear_omo_env(monkeypatch, fake_home, empty_path)

    assert omo_paths.omo_home() == os.path.join(str(fake_home), ".omo")

    monkeypatch.setenv("OMO_HOME", str(custom_home))
    assert omo_paths.omo_home() == os.path.abspath(str(custom_home))
    assert omo_config.config_path() == os.path.join(os.path.abspath(str(custom_home)), "omo.jsonc")
    assert agy_omo_config.config_path() == os.path.join(os.path.abspath(str(custom_home)), "agy-omo.jsonc")
    assert omo_memory_git.memory_root() == os.path.join(os.path.abspath(str(custom_home)), "memory")

    explicit_cfg = tmp_path / "explicit-omo.jsonc"
    explicit_agy = tmp_path / "explicit-agy.jsonc"
    explicit_mem = tmp_path / "explicit-mem"
    monkeypatch.setenv("OMO_CONFIG_PATH", str(explicit_cfg))
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(explicit_agy))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(explicit_mem))

    assert omo_config.config_path() == str(explicit_cfg)
    assert agy_omo_config.config_path() == str(explicit_agy)
    assert omo_memory_git.memory_root() == os.path.abspath(str(explicit_mem))


def test_omo_paths_byte_identical_and_bundle_isolated_import(tmp_path: Path) -> None:
    native_bytes = (NATIVE_SCRIPTS / "omo_paths.py").read_bytes()
    bundle_bytes = (BUNDLE_SCRIPTS / "omo_paths.py").read_bytes()
    assert native_bytes == bundle_bytes

    probe = (
        "import sys; "
        f"sys.path.insert(0, {str(BUNDLE_SCRIPTS)!r}); "
        "import omo_memory_git, omo_memory_admin, omo_paths; "
        "res = omo_memory_admin.resolved_sleeptime_settings(); "
        "assert not any('omo-native' in p for p in sys.path), sys.path; "
        "assert 'omo_config' not in sys.modules, list(sys.modules); "
        "assert isinstance(res, dict) and res.get('ok') is True, res; "
        "assert omo_paths.__file__.startswith("
        f"{str(BUNDLE_SCRIPTS)!r}); "
        "assert omo_memory_git.omo_paths is omo_paths; "
        "assert omo_memory_admin.omo_paths is omo_paths; "
        "print('ISOLATED_OK')"
    )
    iso_env = dict(os.environ, HOME=str(tmp_path), OMO_HOME=str(tmp_path / ".omo"), OMO_MEMORY_HOME=str(tmp_path / "mem"))
    iso_env.pop("OMO_CONFIG_PATH", None)
    iso_env.pop("AGY_OMO_CONFIG_PATH", None)
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", "-c", probe],
        env=iso_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "ISOLATED_OK" in proc.stdout


def test_od3_config_precedence_omo_config_and_memory_admin(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import omo_memory_admin  # noqa: PLC0415

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    omo_dir = tmp_path / "omo-home"
    omo_dir.mkdir()
    mem_home = tmp_path / "mem-home"
    proj = tmp_path / "proj"
    (proj / ".git").mkdir(parents=True)
    (proj / ".omo").mkdir(parents=True)
    _clear_omo_env(monkeypatch, fake_home, tmp_path / "empty-bin")
    monkeypatch.setenv("OMO_HOME", str(omo_dir))
    monkeypatch.setenv("OMO_MEMORY_HOME", str(mem_home))
    omo_config._SINGLE_CONFIG_CACHE.clear()

    global_omo = omo_dir / "omo.jsonc"
    global_omo_raw = (
        "{\n"
        "  // legacy read-only global omo.jsonc\n"
        '  "memory": {"nudge": {"enabled": true, "every_user_turns": 20}, "dream": {"min_hours_between": 48},},\n'
        '  "disabled_hooks": ["legacy-hook"],\n'
        '  "task": {"model_concurrency": {"gpt-6.3-astra": 1, "gpt-6.2-sol": 4}, "allowedProviders": ["openai"],},\n'
        '  "categories": {"ultrabrain": {"models": ["openai/gpt-6.3-astra"]}, "deep": {"models": ["openai/gpt-6.2-sol"]}},\n'
        '  "agents": {"explore": {"models": ["legacy-explore"]}},\n'
        "}\n"
    )
    global_omo.write_text(global_omo_raw, encoding="utf-8")

    global_agy = omo_dir / "agy-omo.jsonc"
    global_agy.write_text(
        "{\n"
        "  /* global agy-omo.jsonc beats global omo.jsonc */\n"
        '  "memory": {"nudge": {"every_user_turns": 12},},\n'
        '  "disabled_hooks": ["global-agy-hook"],\n'
        '  "task": {"model_concurrency": {"gpt-6.3-astra": 0}},\n'
        '  "categories": {"ultrabrain": {"models": ["gemini-4-carbon-high"]}},\n'
        "}\n",
        encoding="utf-8",
    )

    ident = core.resolve_identity(cwd=str(proj))
    g_cfg, g_warn = omo_config.load_omo_config()
    assert g_warn is None
    assert g_cfg["memory"]["nudge"] == {"enabled": True, "every_user_turns": 12}  # type: ignore[index]
    assert g_cfg["memory"]["dream"] == {"min_hours_between": 48}  # type: ignore[index]
    assert omo_config.get_disabled_hooks() == ["global-agy-hook"]
    assert g_cfg["task"]["model_concurrency"] == {"gpt-6.3-astra": 0, "gpt-6.2-sol": 4}  # type: ignore[index]
    assert g_cfg["task"]["allowedProviders"] == ["openai"]  # type: ignore[index]
    assert omo_config.get_target_models("ultrabrain")[0]["model"] == "gemini-4-carbon-high"
    assert omo_config.get_target_models("deep")[0]["model"] == "openai/gpt-6.2-sol"

    g_sl = omo_memory_admin.resolved_sleeptime_settings(ident)
    assert g_sl["settings"]["nudge"] == {"enabled": True, "every_user_turns": 12}
    assert g_sl["settings"]["dream"] == {"min_hours_between": 48}

    proj_omo = proj / ".omo" / "omo.jsonc"
    proj_omo.write_text(
        '{"memory": {"nudge": {"every_user_turns": 8}, "facts": {"enabled": false}}, "disabled_hooks": ["proj-omo-hook"]}',
        encoding="utf-8",
    )
    p1_cfg, p1_warn = omo_config.load_omo_config(cwd=str(proj))
    assert p1_warn is None
    assert p1_cfg["memory"]["nudge"] == {"enabled": True, "every_user_turns": 8}  # type: ignore[index]
    assert p1_cfg["memory"]["facts"] == {"enabled": False}  # type: ignore[index]
    assert omo_config.get_disabled_hooks(cwd=str(proj)) == ["proj-omo-hook"]
    p1_sl = omo_memory_admin.resolved_sleeptime_settings(ident, cwd=str(proj))
    assert p1_sl["settings"]["nudge"] == {"enabled": True, "every_user_turns": 8}
    assert p1_sl["settings"]["facts"] == {"enabled": False}

    proj_agy = proj / ".omo" / "agy-omo.jsonc"
    proj_agy.write_text(
        '{\n  // project agy-omo wins over project omo\n  "memory": {"nudge": {"every_user_turns": 4},},\n  "disabled_hooks": ["proj-agy-hook"],\n  "agents": {"explore": {"models": ["proj-agy-explore"]}},\n}\n',
        encoding="utf-8",
    )
    p2_cfg, p2_warn = omo_config.load_omo_config(cwd=str(proj))
    assert p2_warn is None
    assert p2_cfg["memory"]["nudge"] == {"enabled": True, "every_user_turns": 4}  # type: ignore[index]
    assert p2_cfg["memory"]["facts"] == {"enabled": False}  # type: ignore[index]
    assert p2_cfg["memory"]["dream"] == {"min_hours_between": 48}  # type: ignore[index]
    assert omo_config.get_disabled_hooks(cwd=str(proj)) == ["proj-agy-hook"]
    assert omo_config.get_target_models("explore", cwd=str(proj))[0]["model"] == "proj-agy-explore"
    p2_sl = omo_memory_admin.resolved_sleeptime_settings(ident, cwd=str(proj))
    assert p2_sl["settings"]["nudge"] == {"enabled": True, "every_user_turns": 4}
    assert p2_sl["settings"]["facts"] == {"enabled": False}
    assert p2_sl["settings"]["dream"] == {"min_hours_between": 48}

    explicit_cfg = tmp_path / "explicit.jsonc"
    explicit_cfg.write_text('{"memory": {"nudge": {"every_user_turns": 2}}, "disabled_hooks": ["explicit-hook"]}', encoding="utf-8")
    ex_cfg, ex_warn = omo_config.load_omo_config(path=str(explicit_cfg), cwd=str(proj))
    assert ex_warn is None
    assert ex_cfg["memory"]["nudge"] == {"every_user_turns": 2}  # type: ignore[index]
    assert omo_config.get_disabled_hooks(path=str(explicit_cfg), cwd=str(proj)) == ["explicit-hook"]
    monkeypatch.setenv("OMO_CONFIG_PATH", str(explicit_cfg))
    assert omo_memory_admin.resolved_sleeptime_settings(ident, cwd=str(proj))["settings"]["nudge"] == {"every_user_turns": 2}
    assert global_omo.read_text(encoding="utf-8") == global_omo_raw


def test_find_bun_posix_homebrew_fallback_and_semver_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert omo_paths.parse_semver("1.4.5") == (1, 4, 5)
    assert omo_paths.parse_semver("1.5.1-canary.0") == (1, 5, 1)
    assert omo_paths.parse_semver(None) is None
    assert omo_paths.bun_meets_min("1.4.5") is False
    assert omo_paths.bun_meets_min("1.5.0") is True
    assert omo_paths.bun_meets_min("1.5.1-canary.0") is True
    assert omo_paths.bun_meets_min(None) is False

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    monkeypatch.setenv("HOME", str(fake_home))
    monkeypatch.setattr(omo_paths.os, "name", "posix")
    monkeypatch.setattr(omo_paths.shutil, "which", lambda _name, path=None: None)
    monkeypatch.setattr(
        omo_paths,
        "_is_exec",
        lambda p: p == "/opt/homebrew/bin/bun",
    )
    assert omo_paths.find_bun() == "/opt/homebrew/bin/bun"


def test_repair_skill_frontmatter_holds_repo_write_lock_before_writing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mem_home = tmp_path / "memory"
    monkeypatch.setenv("OMO_MEMORY_HOME", str(mem_home))
    ident = core.resolve_identity(agent_id="lock-test-agent")
    core.init_repo(ident)
    repo = Path(str(ident["repo"]))
    skill_md = repo / "skills" / "sample-skill" / "SKILL.md"
    skill_md.parent.mkdir(parents=True, exist_ok=True)
    skill_md.write_text("# Missing frontmatter\n\nBody text.\n", encoding="utf-8")

    state: Dict[str, Any] = {"lock_held": False, "entered": 0, "exited": 0, "write_checked": False}
    real_lock = core.RepoWriteLock

    class _SpyLock(real_lock):
        def __enter__(self) -> "_SpyLock":
            res = super().__enter__()
            state["lock_held"] = True
            state["entered"] += 1
            return res

        def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
            state["lock_held"] = False
            state["exited"] += 1
            super().__exit__(exc_type, exc, tb)

    real_open: Callable[..., Any] = builtins.open
    target_norm = os.path.normcase(os.path.realpath(str(skill_md)))

    def _spy_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
        if "w" in mode and isinstance(file, (str, os.PathLike)):
            cand_norm = os.path.normcase(os.path.realpath(os.fspath(file)))
            if cand_norm == target_norm:
                assert state["lock_held"] is True, "SKILL.md was written before acquiring RepoWriteLock"
                state["write_checked"] = True
        return real_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(core, "RepoWriteLock", _SpyLock)
    monkeypatch.setattr(builtins, "open", _spy_open)

    result = omo_memory_doctor.repair_skill_frontmatter(ident)
    assert result["repaired"] == ["sample-skill"]
    assert result["skipped"] == []
    assert state["entered"] == 1
    assert state["exited"] == 1
    assert state["lock_held"] is False
    assert state["write_checked"] is True
    assert "name: sample-skill" in skill_md.read_text(encoding="utf-8")


def test_engine_installer_has_no_default_version_and_pins_mit_cua_driver() -> None:
    assert not hasattr(engine_installer, "DEFAULT_VERSION")
    assert engine_installer.CUA_DRIVER_REPO == "trycua/cua"
    assert engine_installer.CUA_DRIVER_TAG == "cua-driver-rs-v0.88.0"
    for host in ("darwin-arm64", "darwin-x64", "linux-arm64", "linux-x64", "win32-arm64", "win32-x64"):
        asset, digest = engine_installer.CUA_DRIVER_ASSETS[host]
        assert asset.startswith("cua-driver-rs-0.88.0-")
        assert len(digest) == 64
    src = (NATIVE_SCRIPTS / "engine_installer.py").read_text(encoding="utf-8")
    assert "oh-my-openagent" not in src
