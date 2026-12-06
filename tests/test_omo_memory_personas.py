from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
BUNDLE_SCRIPTS = REPO_ROOT / "plugins" / "omo-bundle" / "scripts"
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))
if str(BUNDLE_SCRIPTS) not in sys.path:
    sys.path.append(str(BUNDLE_SCRIPTS))

import omo_memory_bridge  # noqa: E402
import omo_memory_core  # noqa: E402
import omo_memory_ops  # noqa: E402
import palace_diff_render  # noqa: E402


def test_record_fact_and_agreement_commit_to_git_and_reject_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    proj = tmp_path / "proj"
    proj.mkdir()
    ident = omo_memory_core.resolve_identity(cwd=str(proj))

    proj_fact = omo_memory_ops.record_fact(
        ident, scope="project", text="Service binds port 4321", date="2026-12-06", source="user", user_quote="yes"
    )
    assert proj_fact["ok"] is True
    assert proj_fact["file_path"] == "notes/facts/2026-12.md"

    person_fact = omo_memory_ops.record_fact(
        ident, scope="person", text="Prefers Korean summaries", date="2026-12-06", person={"name": "Alice", "aliases": ["Ali"]}
    )
    assert person_fact["ok"] is True
    assert person_fact["file_path"] == "people/alice/observations.md"
    assert omo_memory_core.people_info(ident, "Ali")["person"]["identity"] == "Alice"
    assert omo_memory_core.search_notes(ident, "4321")["count"] == 1

    with pytest.raises(omo_memory_core.MemoryError):
        omo_memory_ops.record_fact(ident, scope="project", text="token=sk-proj-secret1234567890abcdef")

    ag_new = omo_memory_ops.record_agreement(ident, "new", text="Never add Co-Authored-By", applies="global", date="2026-12-06")
    assert ag_new["ok"] is True and ag_new["count"] == 1
    ag_re = omo_memory_ops.record_agreement(ident, "reaffirm", agreement_id=str(ag_new["agreement_id"]), date="2026-12-06")
    assert ag_re["ok"] is True and ag_re["count"] == 2
    ag_text = (Path(ident["repo"]) / "system" / "agreements.md").read_text(encoding="utf-8")
    assert "count: 2" in ag_text


def test_audit_memfs_and_prepare_persona_run_artifacts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    proj = tmp_path / "proj"
    proj.mkdir()
    ident = omo_memory_core.resolve_identity(cwd=str(proj))
    omo_memory_core.init_repo(ident)
    repo = Path(ident["repo"])
    (repo / "notes" / "no-desc.md").parent.mkdir(parents=True, exist_ok=True)
    (repo / "notes" / "no-desc.md").write_text("# Orphan without frontmatter\nSee [[notes/missing-target]].\n", encoding="utf-8")
    (repo / "system" / "old.md").write_text("---\ndescription: \"old\"\nexpires: \"2020-01-01\"\n---\nStale\n", encoding="utf-8")

    tr = tmp_path / "transcript.jsonl"
    tr.write_text(
        json.dumps({"type": "USER_INPUT", "source": "USER", "content": "Remember to use pytest"}) + "\n"
        + json.dumps({"type": "PLANNER_RESPONSE", "source": "MODEL", "content": "Recorded."}) + "\n",
        encoding="utf-8",
    )

    prep = omo_memory_ops.prepare_persona_run(ident, persona="dream", cwd=str(proj), transcript_path=str(tr))
    assert prep["ok"] is True and prep["transcriptEntries"] == 2
    audit = json.loads(Path(str(prep["auditPath"])).read_text(encoding="utf-8"))
    assert audit["counts"].get("frontmatter_invalid", 0) >= 1
    assert audit["counts"].get("expired_system", 0) >= 1
    assert audit["counts"].get("link_dangling", 0) >= 1
    assert Path(str(prep["systemTokensPath"])).is_file()
    assert "$MEMORY_DIR=" in str(prep["personaContext"])
    assert "$DREAM_POLICY_PATH=" in str(prep["personaContext"])


def test_omo_memory_mcp_roundtrip_auto_init_and_palace_render(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OMO_MEMORY_HOME", str(tmp_path / "omo-mem"))
    monkeypatch.setenv("OMO_BUNDLE_SCRIPTS_DIR", str(BUNDLE_SCRIPTS))
    git_proj = tmp_path / "git-repo"
    (git_proj / ".git").mkdir(parents=True)

    state: dict[str, str] = {}
    proj_xml = omo_memory_bridge.project_memfs(str(git_proj), state, False)
    assert proj_xml is not None and "<self>" in proj_xml and "<memory_metadata>" in proj_xml

    iso_env = dict(os.environ, HOME=str(tmp_path), OMO_MEMORY_HOME=str(tmp_path / "omo-mem"))
    mcp_script = str(BUNDLE_SCRIPTS / "omo_memory_mcp.py")
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "omo_memory_record_fact", "arguments": {"scope": "project", "text": "Palace indexed fact", "cwd": str(git_proj)}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "omo_memory_record_agreement", "arguments": {"action": "new", "text": "Verify real behavior", "cwd": str(git_proj)}}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "omo_memory_prepare_run", "arguments": {"persona": "facts", "cwd": str(git_proj)}}},
    ]
    proc = subprocess.run(
        [sys.executable, "-I", mcp_script],
        input="\n".join(json.dumps(r) for r in requests) + "\n",
        env=iso_env,
        capture_output=True,
        text=True,
        timeout=15,
    )
    assert proc.returncode == 0
    replies = [json.loads(line) for line in proc.stdout.strip().splitlines() if line.strip()]
    tool_names = {t["name"] for t in replies[1]["result"]["tools"]}
    assert {"omo_memory_record_fact", "omo_memory_record_agreement", "omo_memory_prepare_run"}.issubset(tool_names)
    for idx in (2, 3, 4):
        assert not replies[idx]["result"].get("isError")

    monkeypatch.setattr(palace_diff_render, "HOME", str(tmp_path))
    mem_agent_repo = Path(omo_memory_core.resolve_identity(cwd=str(git_proj))["repo"])
    assert mem_agent_repo.is_dir()
    # Point palace discovery at the isolated memfs root
    (tmp_path / ".omo").mkdir(exist_ok=True)
    palace_link = tmp_path / ".omo" / "memory"
    if not palace_link.exists():
        palace_link.symlink_to(tmp_path / "omo-mem")
    palace = palace_diff_render.render_view("palace", cwd=str(git_proj), output_path=str(tmp_path / "palace.html"))
    assert palace["ok"] is True
    assert "Palace indexed fact" in (tmp_path / "palace.html").read_text(encoding="utf-8")
