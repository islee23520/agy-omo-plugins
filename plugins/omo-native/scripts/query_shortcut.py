#!/usr/bin/env python3
"""Clean-room MIT SQL/data query helper over local `duckdb` CLI or `uv run --with duckdb`."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from typing import Dict, Final, List, Optional, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import omo_paths  # noqa: E402

ToolInfo = Dict[str, Union[bool, str, None]]
DoctorReport = Dict[str, Union[bool, str, ToolInfo]]

INSTALL_GUIDANCE: Final[str] = (
    "Neither `duckdb` CLI nor `uv` was found on PATH.\n"
    "Install one of:\n"
    "  macOS:             brew install duckdb\n"
    "  Windows:           winget install DuckDB.cli\n"
    "  macOS/Linux (uv):  curl -LsSf https://astral.sh/uv/install.sh | sh\n"
    "  Windows (uv):      powershell -ExecutionPolicy ByPass -c \"irm https://astral.sh/uv/install.ps1 | iex\""
)

_UV_DUCKDB_RUNNER: Final[str] = """
import csv, json, sys, duckdb
data_file, sql, fmt = sys.argv[1], sys.argv[2], sys.argv[3]
con = duckdb.connect(":memory:")
if data_file:
    esc = data_file.replace("\\\\", "/").replace("'", "''")
    con.execute("CREATE OR REPLACE TEMP VIEW data AS SELECT * FROM '" + esc + "'")
res = con.execute(sql)
if res.description is None:
    sys.exit(0)
cols = [d[0] for d in res.description]
rows = res.fetchall()
if fmt == "json":
    print(json.dumps([dict(zip(cols, r)) for r in rows], default=str, ensure_ascii=False))
elif fmt == "csv":
    w = csv.writer(sys.stdout, lineterminator="\\n")
    w.writerow(cols)
    w.writerows(rows)
else:
    widths = [max([len(str(c))] + [len(str(r[i])) for r in rows]) for i, c in enumerate(cols)]
    print(" | ".join(str(c).ljust(widths[i]) for i, c in enumerate(cols)))
    print("-+-".join("-" * w for w in widths))
    for r in rows:
        print(" | ".join(str(r[i]).ljust(widths[i]) for i, _ in enumerate(cols)))
""".strip()


def probe_tools() -> DoctorReport:
    env_path = omo_paths.extended_env()["PATH"]
    duckdb_bin = shutil.which("duckdb", path=env_path)
    uv_bin = shutil.which("uv", path=env_path)
    py_bin = shutil.which("python3", path=env_path) or shutil.which("python", path=env_path) or sys.executable
    polars_local = importlib.util.find_spec("polars") is not None
    backend = "duckdb" if duckdb_bin else ("uv-duckdb" if uv_bin else "missing")
    return {
        "ok": backend != "missing",
        "backend": backend,
        "duckdb": {"available": bool(duckdb_bin), "path": duckdb_bin},
        "uv": {"available": bool(uv_bin), "path": uv_bin},
        "python3": {"available": bool(py_bin), "path": py_bin, "version": platform.python_version()},
        "polars": {"available": polars_local, "via_uv": bool(uv_bin)},
        "install_hint": "" if backend != "missing" else INSTALL_GUIDANCE,
    }


def _resolve_inputs(sql_opt: Optional[str], positional: List[str]) -> Tuple[Optional[str], Optional[str], Optional[str]]:
    if sql_opt is not None:
        if len(positional) > 1:
            return None, None, "Expected at most one <data_file> when -c/--sql is provided."
        return (positional[0] if positional else None), sql_opt, None
    if not positional:
        return None, None, "Provide --doctor, -c \"<sql>\", <sql_file>, or <data_file> \"<sql>\"."
    if len(positional) == 1:
        arg = positional[0]
        if os.path.isfile(arg):
            if arg.lower().endswith(".sql"):
                try:
                    with open(arg, "r", encoding="utf-8") as fh:
                        return None, fh.read(), None
                except OSError as exc:
                    return None, None, f"Failed to read SQL file {arg}: {exc}"
            return arg, "SELECT * FROM data LIMIT 20;", None
        return None, arg, None
    if len(positional) == 2:
        data_file, query_arg = positional[0], positional[1]
        if os.path.isfile(query_arg) and query_arg.lower().endswith(".sql"):
            try:
                with open(query_arg, "r", encoding="utf-8") as fh:
                    return data_file, fh.read(), None
            except OSError as exc:
                return None, None, f"Failed to read SQL file {query_arg}: {exc}"
        return data_file, query_arg, None
    return None, None, "Too many positional arguments. Expected <sql_file> or <data_file> \"<sql>\"."


def execute_query(sql: str, data_file: Optional[str] = None, fmt: str = "table", timeout: int = 120) -> Tuple[int, str, str]:
    abs_data: Optional[str] = None
    if data_file:
        abs_data = os.path.abspath(data_file)
        if not os.path.isfile(abs_data):
            return 2, "", f"Data file not found: {data_file}"
    env = omo_paths.extended_env()
    duckdb_bin = shutil.which("duckdb", path=env["PATH"])
    uv_bin = shutil.which("uv", path=env["PATH"])
    if duckdb_bin:
        full_sql = sql
        if abs_data:
            esc = abs_data.replace("\\", "/").replace("'", "''")
            full_sql = f"CREATE OR REPLACE TEMP VIEW data AS SELECT * FROM '{esc}';\n{sql}"
        cmd = [duckdb_bin, ":memory:"]
        if fmt == "json":
            cmd.append("-json")
        elif fmt == "csv":
            cmd.append("-csv")
        cmd.extend(["-c", full_sql])
    elif uv_bin:
        cmd = [uv_bin, "run", "--quiet", "--with", "duckdb", "python", "-c", _UV_DUCKDB_RUNNER, abs_data or "", sql, fmt]
    else:
        return 127, "", INSTALL_GUIDANCE
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout)
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "", str(exc)


def _make_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agy-omo query", description="Run ad-hoc SQL queries on CSV/JSON/Parquet via duckdb or uv.")
    p.add_argument("--doctor", action="store_true", help="Report availability of duckdb, uv, python3, and polars as JSON.")
    p.add_argument("-c", "--sql", default=None, help="Inline SQL query to execute.")
    p.add_argument("--format", choices=("table", "csv", "json"), default="table", help="Output format.")
    p.add_argument("--timeout", type=int, default=120, help="Query timeout in seconds.")
    p.add_argument("args", nargs="*", help="<sql_file> or <data_file> \"<sql>\"")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    hook_state.configure_stdio()
    ns = _make_parser().parse_args(sys.argv[1:] if argv is None else argv)
    if ns.doctor:
        print(json.dumps(probe_tools(), indent=2, ensure_ascii=False))
        return 0
    data_file, sql, err = _resolve_inputs(ns.sql, list(ns.args))
    if err or sql is None:
        sys.stderr.write((err or "No SQL query provided.") + "\n")
        return 2
    rc, out, qerr = execute_query(sql, data_file=data_file, fmt=ns.format, timeout=ns.timeout)
    if out:
        sys.stdout.write(out + ("" if out.endswith("\n") else "\n"))
    if qerr:
        sys.stderr.write(qerr + ("" if qerr.endswith("\n") else "\n"))
    return rc


if __name__ == "__main__":
    sys.exit(main())
