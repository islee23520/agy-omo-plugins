from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
QUALITY_GATE = REPO_ROOT / "tests" / "quality_ast_gate.py"


def _all_audited_python_files() -> list[Path]:
    return sorted(
        list((REPO_ROOT / "plugins").rglob("*.py"))
        + list((REPO_ROOT / "statusline").glob("*.py"))
        + [REPO_ROOT / "install.py", QUALITY_GATE]
    )


def _run_quality_gate(*targets: Path, max_pure_loc: int | None = None) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, str(QUALITY_GATE)]
    if max_pure_loc is not None:
        cmd.extend(["--max-pure-loc", str(max_pure_loc)])
    cmd.extend(str(p) for p in targets)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30)


def test_all_audited_python_files_pass_quality_ast_gate() -> None:
    targets = _all_audited_python_files()
    assert targets
    assert QUALITY_GATE in targets
    proc = _run_quality_gate(*targets)
    assert proc.returncode == 0, f"quality_ast_gate violations:\n{proc.stdout}\n{proc.stderr}"
    assert proc.stdout.strip() == ""


def test_quality_ast_gate_pure_loc_limit_and_docstring_exclusion(tmp_path: Path) -> None:
    header = (
        '"""Module docstring.\n'
        'Line two of docstring.\n'
        '"""\n'
        "\n"
        "# comment line\n"
    )
    ok_body = "\n".join(f"v_{i} = {i}" for i in range(1, 251)) + "\n"
    ok_file = tmp_path / "ok_250.py"
    ok_file.write_text(header + ok_body, encoding="utf-8")
    ok_proc = _run_quality_gate(ok_file)
    assert ok_proc.returncode == 0, ok_proc.stdout

    bad_file = tmp_path / "bad_251.py"
    bad_file.write_text(header + ok_body + "v_251 = 251\n", encoding="utf-8")
    bad_proc = _run_quality_gate(bad_file)
    assert bad_proc.returncode != 0
    expected_line = 5 + 251
    assert f"{bad_file}:{expected_line} [PURE_LOC]" in bad_proc.stdout


@pytest.mark.parametrize(
    ("name", "source", "expected_line", "expected_rule"),
    [
        (
            "bare_except.py",
            "try:\n    x = 1\nexcept:\n    x = 2\n",
            3,
            "BARE_EXCEPT",
        ),
        (
            "broad_except.py",
            "try:\n    x = 1\nexcept Exception:\n    x = 2\n",
            3,
            "BROAD_EXCEPT",
        ),
        (
            "isinstance_bitor.py",
            "def f(x):\n    return isinstance(x, int | str)\n",
            2,
            "PY38_UNION_TYPE_ARG",
        ),
        (
            "issubclass_bitor.py",
            "def f(c):\n    return issubclass(c, int | str)\n",
            2,
            "PY38_UNION_TYPE_ARG",
        ),
        (
            "removeprefix.py",
            "def f(s: str) -> str:\n    return s.removeprefix('a')\n",
            2,
            "PY38_STR_METHOD",
        ),
        (
            "removesuffix.py",
            "def f(s: str) -> str:\n    return s.removesuffix('z')\n",
            2,
            "PY38_STR_METHOD",
        ),
        (
            "dataclass_slots.py",
            "from dataclasses import dataclass\n\n@dataclass(slots=True)\nclass Item:\n    x: int\n",
            3,
            "PY38_DATACLASS_SLOTS",
        ),
        (
            "strenum.py",
            "from enum import StrEnum\n\nclass Kind(StrEnum):\n    A = 'a'\n",
            1,
            "PY38_STRENUM",
        ),
        (
            "fstring_backslash.py",
            'def f(xs: list[str]) -> str:\n    return f"{\'\\\\n\'.join(xs)}"\n',
            2,
            "PY38_FSTRING_BACKSLASH",
        ),
        (
            "py312_type_stmt.py",
            "x = 1\ntype Alias = int\n",
            2,
            "PY38_SYNTAX",
        ),
        (
            "object_escape.py",
            "def f(x: object) -> None:\n    pass\n",
            1,
            "OBJECT_ESCAPE",
        ),
        (
            "dict_escape.py",
            "def f() -> dict:\n    return {}\n",
            1,
            "DICT_ESCAPE",
        ),
    ],
)
def test_quality_ast_gate_rejects_synthetic_violations(
    tmp_path: Path, name: str, source: str, expected_line: int, expected_rule: str
) -> None:
    target = tmp_path / name
    target.write_text(source, encoding="utf-8")
    proc = _run_quality_gate(target)
    assert proc.returncode != 0, f"expected violation for {name}, got pass"
    assert f"{target}:{expected_line} [{expected_rule}]" in proc.stdout


def test_quality_ast_gate_dual_interpreter_fstring_parity(tmp_path: Path) -> None:
    """Verify both current Python (3.12+) and system /usr/bin/python3 (3.9.x) pass legal f-strings and catch bad ones identically."""
    good = tmp_path / "good_fstrings.py"
    good.write_text(
        'from __future__ import annotations\n'
        'def fmt(x: str, u: str) -> tuple[str, str, str, str]:\n'
        '    return f"hello\\n{x}", rf"C:\\Users\\{u}", f"{x:^10}\\tline2", rf"{x:\\>8}"\n',
        encoding="utf-8",
    )
    bad = tmp_path / "bad_fstring.py"
    bad.write_text('def bad(xs: list[str]) -> str:\n    return f"{\'\\\\n\'.join(xs)}"\n', encoding="utf-8")
    bad_cont = tmp_path / "bad_fstring_cont.py"
    bad_cont.write_text('def bad_c(x: int) -> str:\n    return f"{x \\\n}"\n', encoding="utf-8")

    interpreters = [sys.executable]
    sys_py = Path("/usr/bin/python3")
    if sys_py.is_file() and os.access(sys_py, os.X_OK) and str(sys_py.resolve()) != str(Path(sys.executable).resolve()):
        interpreters.append(str(sys_py))

    for interp in interpreters:
        g_proc = subprocess.run([interp, str(QUALITY_GATE), str(good)], capture_output=True, text=True, timeout=30)
        assert g_proc.returncode == 0, f"{interp} false positive on legal f-strings:\n{g_proc.stdout}\n{g_proc.stderr}"
        for bad_f in (bad, bad_cont):
            b_proc = subprocess.run([interp, str(QUALITY_GATE), str(bad_f)], capture_output=True, text=True, timeout=30)
            assert b_proc.returncode != 0 and "[PY38_FSTRING_BACKSLASH]" in b_proc.stdout, f"{interp} missed {bad_f.name}:\n{b_proc.stdout}"


def test_quality_ast_gate_honors_explicit_noqa_excuses(tmp_path: Path) -> None:
    src = (
        "from __future__ import annotations\n"
        "\n"
        "def accept(val: object) -> dict:  # noqa: OBJECT_OK, DICT_OK\n"
        "    try:\n"
        "        return {'v': val}\n"
        "    except Exception:  # noqa: BROAD_EXCEPT_OK\n"
        "        return {}\n"
    )
    target = tmp_path / "excused.py"
    target.write_text(src, encoding="utf-8")
    proc = _run_quality_gate(target)
    assert proc.returncode == 0, proc.stdout


def _validate_plugins_strict() -> None:
    agy_bin = shutil.which("agy")
    if not agy_bin:
        if os.environ.get("ALLOW_MISSING_AGY_VALIDATE") == "1":
            return
        pytest.fail("agy CLI not found on PATH (set ALLOW_MISSING_AGY_VALIDATE=1 only in headless CI).")
    for pname in ("omo-native", "omo-bundle"):
        proc = subprocess.run(
            [agy_bin, "plugin", "validate", str(REPO_ROOT / "plugins" / pname), "--strict", "--json"],
            capture_output=True,
            text=True,
            timeout=20,
        )
        assert proc.returncode == 0, f"{pname} strict validate failed:\n{proc.stdout}\n{proc.stderr}"
        payload = json.loads(proc.stdout)
        assert payload.get("findings") == [], f"{pname} strict validate findings: {payload.get('findings')}"


def test_repo_plugins_pass_agy_strict_validate() -> None:
    _validate_plugins_strict()


def test_agy_strict_validate_fails_closed_when_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(shutil, "which", lambda _cmd: None)
    monkeypatch.delenv("ALLOW_MISSING_AGY_VALIDATE", raising=False)
    with pytest.raises(pytest.fail.Exception):
        _validate_plugins_strict()
    monkeypatch.setenv("ALLOW_MISSING_AGY_VALIDATE", "1")
    _validate_plugins_strict()


def test_omo_paths_byte_identical_across_plugins() -> None:
    native_bytes = (REPO_ROOT / "plugins" / "omo-native" / "scripts" / "omo_paths.py").read_bytes()
    bundle_bytes = (REPO_ROOT / "plugins" / "omo-bundle" / "scripts" / "omo_paths.py").read_bytes()
    assert native_bytes == bundle_bytes


def test_agy_print_mode_and_stale_restart_guard_invariants() -> None:
    """Prevent zombie server-restart quota storms from ever regressing."""
    scripts_dir = REPO_ROOT / "plugins" / "omo-native" / "scripts"
    allow_direct = {"agy_print_runner.py", "dag_run.py"}
    bad_raw_agy: list[str] = []
    for path in (REPO_ROOT / "plugins").rglob("*.py"):
        if path.name in allow_direct:
            continue
        src = path.read_text(encoding="utf-8")
        if "--input-format" in src and "stream-json" in src:
            tree = ast.parse(src, filename=str(path))
            uses_runner = "run_agy_print" in src
            calls_sub_run = any(
                isinstance(n, ast.Call)
                and isinstance(n.func, ast.Attribute)
                and n.func.attr == "run"
                and isinstance(n.func.value, ast.Name)
                and n.func.value.id == "subprocess"
                for n in ast.walk(tree)
            )
            if not uses_runner and calls_sub_run:
                bad_raw_agy.append(str(path.relative_to(REPO_ROOT)))
    assert bad_raw_agy == [], f"agy print-mode must route through agy_print_runner.run_agy_print: {bad_raw_agy}"

    ea_src = (scripts_dir / "external_agents.py").read_text(encoding="utf-8")
    assert "agy_print_runner.run_agy_print(" in ea_src
    assert '"--print-timeout"' in ea_src

    pre_src = (scripts_dir / "hook_pre_invoke.py").read_text(encoding="utf-8")
    assert "detect_stale_server_restart(" in pre_src and "is_guard_active(" in pre_src

    stop_src = (scripts_dir / "hook_stop.py").read_text(encoding="utf-8")
    assert "stale_restart_guard" in stop_src and "is_guard_active(" in stop_src

    ss_src = (scripts_dir / "hook_session_start.py").read_text(encoding="utf-8")
    assert "activate_guard(" not in ss_src, "SessionStart must never activate stale_restart_guard (protects manual agy -r resume)"
