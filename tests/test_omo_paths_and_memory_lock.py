"""Tests for `omo_paths` precedence, standalone sync, memory write locking, and engine resolution."""
from __future__ import annotations

import builtins
import json
import os
import shutil
import subprocess
import sys
import urllib.error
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
import omo_sync  # noqa: E402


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


def test_omo_sync_run_upgrade_skips_bun_on_standalone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_home = tmp_path / "home"
    empty_path = tmp_path / "bin"
    empty_path.mkdir()
    _clear_omo_env(monkeypatch, fake_home, empty_path)
    omo_dir = fake_home / ".omo"
    rt = _make_plugin_dir(omo_dir / "binary-runtime" / "5.1.164")
    (rt / "package.json").write_text(json.dumps({"version": "5.1.164"}), encoding="utf-8")
    (omo_dir / "install.json").write_text(json.dumps({"method": "standalone", "version": "5.1.164"}), encoding="utf-8")

    calls: List[List[str]] = []

    def _forbid_bun_add(cmd: List[str], *args: Any, **kwargs: Any) -> Any:
        calls.append(list(cmd))
        raise AssertionError(f"subprocess.run should not be called for standalone upgrade: {cmd}")

    monkeypatch.setattr(omo_sync.subprocess, "run", _forbid_bun_add)
    monkeypatch.setattr(omo_sync, "fetch_latest_npm_version", lambda timeout=10: "5.1.999")
    monkeypatch.setattr(
        omo_sync,
        "run_sync",
        lambda latest_version=None: {"mode": "sync", "latest_version": latest_version},
    )

    result = omo_sync.run_upgrade(force=False)
    assert result["upgrade_ran"] is False
    assert result["upgrade_skipped"] == "standalone"
    assert result["install_method"] == "standalone"
    assert result["upgraded_from"] == "5.1.164"
    assert result["upgraded_to"] == "5.1.164"
    assert calls == []


def test_omo_paths_byte_identical_and_bundle_isolated_import() -> None:
    native_bytes = (NATIVE_SCRIPTS / "omo_paths.py").read_bytes()
    bundle_bytes = (BUNDLE_SCRIPTS / "omo_paths.py").read_bytes()
    assert native_bytes == bundle_bytes

    probe = (
        "import sys; "
        f"sys.path.insert(0, {str(BUNDLE_SCRIPTS)!r}); "
        "import link_omo_skills, ast_grep_mcp, omo_memory_git; "
        "assert not any('omo-native' in p for p in sys.path), sys.path; "
        "assert link_omo_skills.omo_paths.__file__.startswith("
        f"{str(BUNDLE_SCRIPTS)!r}); "
        "assert ast_grep_mcp.omo_paths is link_omo_skills.omo_paths; "
        "assert omo_memory_git.omo_paths is link_omo_skills.omo_paths; "
        "print('ISOLATED_OK')"
    )
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-I", "-c", probe],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "ISOLATED_OK" in proc.stdout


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


def test_engine_installer_has_no_default_version_and_resolves_latest(monkeypatch: pytest.MonkeyPatch) -> None:
    assert not hasattr(engine_installer, "DEFAULT_VERSION")

    asset = "senpi-desktop-engine-darwin-arm64"
    fake_sha = "a" * 64
    fetched_urls: List[str] = []

    def _fake_fetch_bytes(url: str) -> bytes:
        fetched_urls.append(url)
        return f"{fake_sha}  {asset}\n".encode("utf-8")

    monkeypatch.setattr(engine_installer, "_fetch_latest_release_version", lambda: "9.8.7")
    monkeypatch.setattr(engine_installer, "fetch_bytes", _fake_fetch_bytes)

    resolved_ver, base_url, expected_sha = engine_installer._resolve_release_checksums("", asset)
    assert resolved_ver == "9.8.7"
    assert base_url.endswith("/v9.8.7")
    assert expected_sha == fake_sha
    assert any("/v9.8.7/senpi-desktop-engine-checksums.txt" in u for u in fetched_urls)

    def _unreachable() -> Optional[str]:
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(engine_installer, "_fetch_latest_release_version", _unreachable)
    with pytest.raises(engine_installer.EngineInstallError, match="latest release version"):
        engine_installer._resolve_release_checksums("", asset)


def test_omowright_run_mjs_standalone_omo_home_precedence(tmp_path: Path) -> None:
    bun_bin = shutil.which("bun") or omo_paths.find_bun()
    if not bun_bin:
        pytest.skip("bun not installed")

    fake_home = tmp_path / "home"
    fake_home.mkdir()
    omo_home = tmp_path / "custom-omo"
    for ver in ("1.2.3", "2.0.0"):
        scripts_dir = omo_home / "binary-runtime" / ver / "plugin" / "skills" / "browser" / "scripts"
        scripts_dir.mkdir(parents=True)
        (scripts_dir / "omowright.mjs").write_text("export async function loadOmowright() { return { omowright: {} }; }\n", encoding="utf-8")
        (scripts_dir / "browser-doctor.mjs").write_text(
            f"console.log('PICKED:' + {json.dumps(ver)});\n",
            encoding="utf-8",
        )
    (omo_home / "install.json").write_text(json.dumps({"method": "standalone", "version": "1.2.3"}), encoding="utf-8")

    bun_scripts = fake_home / ".bun" / "install" / "global" / "node_modules" / "omo-ai" / "plugin" / "skills" / "browser" / "scripts"
    bun_scripts.mkdir(parents=True)
    (bun_scripts / "omowright.mjs").write_text("export async function loadOmowright() { return { omowright: {} }; }\n", encoding="utf-8")
    (bun_scripts / "browser-doctor.mjs").write_text("console.log('PICKED:bun');\n", encoding="utf-8")

    env = dict(os.environ)
    env.pop("OMO_AI_ROOT", None)
    env["HOME"] = str(fake_home)
    env["USERPROFILE"] = str(fake_home)
    env["OMO_HOME"] = str(omo_home)

    script = BUNDLE_SCRIPTS / "omowright_run.mjs"
    proc = subprocess.run(
        [bun_bin, str(script), "doctor"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    assert proc.returncode == 0, f"stdout={proc.stdout}\nstderr={proc.stderr}"
    assert "PICKED:1.2.3" in proc.stdout

    (omo_home / "install.json").unlink()
    proc2 = subprocess.run(
        [bun_bin, str(script), "doctor"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    assert proc2.returncode == 0, f"stdout={proc2.stdout}\nstderr={proc2.stderr}"
    assert "PICKED:bun" in proc2.stdout

    shutil.rmtree(fake_home / ".bun")
    proc3 = subprocess.run(
        [bun_bin, str(script), "doctor"],
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=15,
    )
    assert proc3.returncode == 0, f"stdout={proc3.stdout}\nstderr={proc3.stderr}"
    assert "PICKED:2.0.0" in proc3.stdout
