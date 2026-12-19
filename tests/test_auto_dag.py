from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "plugins" / "omo-native" / "scripts" / "agy_omo.py"


def cli(tmp: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run([sys.executable, "-IB", str(CLI), "dag", *args], cwd=tmp,
                          capture_output=True, text=True, timeout=15,
                          env=dict(os.environ, HOME=str(tmp), USERPROFILE=str(tmp)))


def test_isolated_cli_roundtrip(tmp_path: Path) -> None:
    task = tmp_path / "sample.py"
    task.write_text("print(1)", encoding="utf8")
    saved = cli(tmp_path, "save", "--name", "audit", "--script", str(task))
    assert saved.returncode == 0, saved.stderr
    assert json.loads(cli(tmp_path, "list").stdout)["dags"][0]["name"] == "audit"
    assert json.loads(cli(tmp_path, "show", "--name", "audit").stdout)["script"] == "print(1)"
    args = ("--key", "job", "--id", "a", "--fingerprint", "abc")
    assert cli(tmp_path, "node-set", *args, "--status", "completed", "--result-json", "42").returncode == 0
    assert json.loads(cli(tmp_path, "node-check", *args).stdout)["result"] == 42
    assert json.loads(cli(tmp_path, "invalidate", "--key", "job", "--nodes", "a").stdout)["removed"] == ["a"]


@pytest.mark.parametrize("deps,error", [(["missing"], "unknown"), (["b"], "cycle")])
def test_bad_graph_never_starts(tmp_path: Path, deps: list[str], error: str) -> None:
    spec = {"key": "bad", "nodes": [
        {"id": "a", "prompt": "read", "dependsOn": deps},
        {"id": "b", "prompt": "join", "dependsOn": ["a"]},
    ]}
    (tmp_path / "g.json").write_text(json.dumps(spec), encoding="utf8")
    r = cli(tmp_path, "run", "--file", "g.json")
    assert r.returncode != 0 and error in r.stderr.lower()
    assert not (tmp_path / ".omo/dags/runs/bad.json").exists()


def test_transport_selects_hc_when_available(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import dag_run

    monkeypatch.delenv("OMO_DISABLE_HC_LANES", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    command = ["agy", "--no-server"]
    assert dag_run.transport(command, tmp_path, 60) == command
    exe = tmp_path / ("hc.exe" if os.name == "nt" else "hc")
    exe.touch(mode=0o755)
    wrapped = dag_run.transport(command, tmp_path, 60)
    assert wrapped[:2] == [str(exe), "exec"] and wrapped[-2:] == command
    monkeypatch.setenv("OMO_DISABLE_HC_LANES", "1")
    assert dag_run.transport(command, tmp_path, 60) == command


@pytest.mark.parametrize("exit_code", [1, 0])
def test_hc_failure_or_missing_receipt_never_replays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, exit_code: int
) -> None:
    import agent_routing
    import dag_run
    import harness_probe
    from dag_store import DagStoreError

    monkeypatch.delenv("OMO_DISABLE_HC_LANES", raising=False)
    monkeypatch.setenv("AGY_OMO_CONFIG_PATH", str(tmp_path / "agy.jsonc"))
    monkeypatch.setenv("OMO_CONFIG_PATH", str(tmp_path / "omo.jsonc"))
    (tmp_path / "agy.jsonc").write_text('{"routing_strategy":"agy-native-first"}', encoding="utf8")
    (tmp_path / "input.json").write_text('{"key":"once","nodes":[{"id":"a","prompt":"task"}]}', encoding="utf8")
    monkeypatch.setattr(harness_probe, "find_binary", lambda name: name)
    monkeypatch.setattr(agent_routing, "find_binary", lambda name: name)
    monkeypatch.setattr(agent_routing, "probe_harnesses", lambda **kw: {"agy": {"installed": True, "usable": True}})
    monkeypatch.setattr(dag_run.shutil, "which", lambda name: name)
    calls = []

    def failed(cmd, **kwargs):
        calls.append(cmd[:2])
        return subprocess.CompletedProcess(cmd, exit_code, '{"status":"SUCCESS"}', "")

    monkeypatch.setattr(dag_run.subprocess, "run", failed)
    with pytest.raises(DagStoreError, match="workflow failed"):
        dag_run.launch("input.json", str(tmp_path), 60)
    assert calls == [["hc", "exec"]]
    assert not list(tmp_path.glob("agy-graph-*"))
    assert not list((tmp_path / ".omo/dags/runs").glob("*.lock"))


def test_real_wave_handoff_cache_and_failure(tmp_path: Path) -> None:
    from dag_run import Node, execute, waves
    from dag_store import DagCache

    tasks: list[Node] = [{"id": k, "category": "quick", "tier": "flash", "agent": "quick", "prompt": k,
              "dependsOn": ["a", "b"] if k == "join" else []} for k in ("join", "a", "b")]
    cache = DagCache("test", cwd=tmp_path)
    seen = []

    async def child(prompt: str, **kwargs: str) -> str:
        seen.append(prompt)
        await asyncio.sleep(0)
        if "fail" in prompt:
            raise RuntimeError("failed task")
        if "join" in prompt:
            assert "first-result" in prompt and "second-result" in prompt
            return "combined"
        return "first-result" if prompt == "a" else "second-result"

    async def parallel(nodes, fn):
        return list(await asyncio.gather(*(fn(node) for node in nodes)))

    def run() -> None:
        asyncio.run(execute(waves(tasks), cache, child, parallel))

    run()
    assert cache.summary()["nodes"]["join"]["result"] == "combined"
    run()
    assert len(seen) == 3
    tasks[1]["prompt"] = "fail"
    with pytest.raises(RuntimeError, match="failed task"):
        run()
    assert len(seen) == 4
    assert cache.summary()["nodes"]["join"]["status"] == "skipped"
