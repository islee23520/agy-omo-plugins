from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
NATIVE_SCRIPTS = REPO_ROOT / "plugins" / "omo-native" / "scripts"
if str(NATIVE_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(NATIVE_SCRIPTS))

import ulw_loop_ops  # noqa: E402
import ulw_loop_store  # noqa: E402


def _run_ulw_cli(cwd: Path, *args: str, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    cmd = [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "ulw_loop.py"), *args, "--cwd", str(cwd)]
    return subprocess.run(cmd, capture_output=True, text=True, env=env, check=False)


def _run_agy_omo_loop(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, "-X", "utf8", "-I", str(NATIVE_SCRIPTS / "agy_omo.py"), "loop", *args, "--cwd", str(cwd)]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def _read_persisted_state(cwd: Path, session: str) -> tuple[dict, dict, list[dict]]:
    sdir = cwd / ".omo" / "ulw-loop" / session
    goals_doc = json.loads((sdir / "goals.json").read_text(encoding="utf-8"))
    rev = int(goals_doc["revision"])
    rev_doc = json.loads((sdir / "revisions" / f"{rev:08d}.json").read_text(encoding="utf-8"))
    lines = (sdir / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    return goals_doc, rev_doc, [json.loads(ln) for ln in lines if ln.strip()]


class TestUlwLoopRecordEvidenceArtifacts(unittest.TestCase):
    def test_cli_record_evidence_repeated_artifacts_persists_all_in_order_end_to_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            ordered_names = ["z_first.patch", "a_second.log", "m_third.json"]
            for name in ordered_names:
                (tmp_path / name).write_text(f"payload:{name}\n", encoding="utf-8")

            dori_env = {"DORI_LANE": "lane-artifacts"}
            created = _run_ulw_cli(tmp_path, "create-goals", "--session", "sess-repeat", "--brief", "repeated flags", extra_env=dori_env)
            self.assertEqual(created.returncode, 0, created.stderr)
            self.assertTrue(json.loads(created.stdout)["ok"])

            recorded = _run_ulw_cli(
                tmp_path, "record-evidence", "--session", "sess-repeat", "--goal-id", "G001", "--criterion-id", "C001",
                "--status", "pass", "--evidence", "Captured three ordered artifacts via repeated flags",
                "--artifacts", "z_first.patch", "--artifacts", "a_second.log", "--artifacts", "m_third.json",
                extra_env=dori_env,
            )
            self.assertEqual(recorded.returncode, 0, recorded.stderr)
            cli_payload = json.loads(recorded.stdout)
            self.assertTrue(cli_payload["ok"])
            self.assertEqual(cli_payload["result"]["criterion"]["artifacts"], ordered_names)

            goals_doc, rev_doc, ledger_entries = _read_persisted_state(tmp_path, "sess-repeat")
            self.assertEqual(goals_doc["goals"][0]["successCriteria"][0]["artifacts"], ordered_names)
            self.assertEqual(rev_doc["goals"][0]["successCriteria"][0]["artifacts"], ordered_names)
            self.assertEqual(ledger_entries[-1]["kind"], "evidence_captured")
            self.assertEqual(ledger_entries[-1]["artifacts"], ordered_names)

            receipt_doc = json.loads((tmp_path / ".omo" / "ulw-loop" / "sess-repeat" / "dori-receipt.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt_doc["artifacts"], ordered_names)

    def test_cli_record_evidence_empty_single_comma_mixed_and_missing_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for name in ("solo.log", "c_one.txt", "a_two.txt", "b_three.txt", "d_1.patch", "b_2.log", "a_3.json", "c_4.md"):
                (tmp_path / name).write_text(name, encoding="utf-8")

            self.assertEqual(_run_ulw_cli(tmp_path, "create-goals", "--session", "sess-modes", "--brief", "modes").returncode, 0)
            base_cmd = ("record-evidence", "--session", "sess-modes", "--goal-id", "G001", "--criterion-id", "C001", "--status", "pass")

            for empty_args in ((), ("--artifacts", ""), ("--artifacts", " ,  , "), ("--artifacts", "", "--artifacts", "   ")):
                res_empty = _run_ulw_cli(tmp_path, *base_cmd, "--evidence", "empty", *empty_args)
                self.assertEqual(res_empty.returncode, 0)
                self.assertEqual(json.loads(res_empty.stdout)["result"]["criterion"]["artifacts"], [])
                goals_doc, _, ledger_entries = _read_persisted_state(tmp_path, "sess-modes")
                self.assertEqual(goals_doc["goals"][0]["successCriteria"][0]["artifacts"], [])
                self.assertEqual(ledger_entries[-1]["artifacts"], [])

            res_single = _run_ulw_cli(tmp_path, *base_cmd, "--evidence", "single", "--artifacts", "solo.log")
            self.assertEqual(res_single.returncode, 0)
            self.assertEqual(json.loads(res_single.stdout)["result"]["criterion"]["artifacts"], ["solo.log"])

            res_csv = _run_ulw_cli(tmp_path, *base_cmd, "--evidence", "csv", "--artifacts", "c_one.txt, a_two.txt, b_three.txt")
            self.assertEqual(res_csv.returncode, 0)
            self.assertEqual(json.loads(res_csv.stdout)["result"]["criterion"]["artifacts"], ["c_one.txt", "a_two.txt", "b_three.txt"])

            res_mixed = _run_agy_omo_loop(
                tmp_path, *base_cmd, "--evidence", "mixed",
                "--artifacts", "d_1.patch, b_2.log", "--artifacts", "", "--artifacts", "./b_2.log", "--artifacts", "a_3.json, d_1.patch, c_4.md",
            )
            self.assertEqual(res_mixed.returncode, 0, res_mixed.stderr)
            want_mixed = ["d_1.patch", "b_2.log", "a_3.json", "c_4.md"]
            self.assertEqual(json.loads(res_mixed.stdout)["result"]["criterion"]["artifacts"], want_mixed)
            goals_doc, rev_doc, ledger_entries = _read_persisted_state(tmp_path, "sess-modes")
            self.assertEqual(goals_doc["goals"][0]["successCriteria"][0]["artifacts"], want_mixed)
            self.assertEqual(rev_doc["goals"][0]["successCriteria"][0]["artifacts"], want_mixed)
            self.assertEqual(ledger_entries[-1]["artifacts"], want_mixed)
            rev_before_fail = goals_doc["revision"]

            res_missing = _run_ulw_cli(tmp_path, *base_cmd, "--evidence", "missing", "--artifacts", "missing_first.patch", "--artifacts", "solo.log")
            self.assertEqual(res_missing.returncode, 1)
            err_payload = json.loads(res_missing.stdout)
            self.assertFalse(err_payload["ok"])
            self.assertEqual(err_payload["error"]["code"], "ULW_LOOP_EVIDENCE_ARTIFACT_MISSING")
            self.assertIn("missing_first.patch", err_payload["error"]["message"])
            goals_after_fail, _, _ = _read_persisted_state(tmp_path, "sess-modes")
            self.assertEqual(goals_after_fail["revision"], rev_before_fail)
            self.assertEqual(goals_after_fail["goals"][0]["successCriteria"][0]["artifacts"], want_mixed)

    def test_direct_python_api_compatibility_for_str_none_and_sequence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for name in ("x.log", "y.patch"):
                (tmp_path / name).write_text(name, encoding="utf-8")

            self.assertEqual(ulw_loop_store.resolve_artifacts(str(tmp_path), None), ([], None))
            self.assertEqual(ulw_loop_store.resolve_artifacts(str(tmp_path), ""), ([], None))
            self.assertEqual(ulw_loop_store.resolve_artifacts(str(tmp_path), "y.patch, x.log"), (["y.patch", "x.log"], None))
            self.assertEqual(ulw_loop_store.resolve_artifacts(str(tmp_path), ["y.patch", "x.log, y.patch"]), (["y.patch", "x.log"], None))
            self.assertEqual(ulw_loop_store.resolve_artifacts(str(tmp_path), ("x.log", "y.patch")), (["x.log", "y.patch"], None))

            create_ns = argparse.Namespace(session="sess-py", brief="py", when_to_stop=None, goals_json=None, force=False, cwd=str(tmp_path))
            out_create, rc_create = ulw_loop_ops.cmd_create_goals(create_ns)
            self.assertEqual(rc_create, 0)
            self.assertTrue(out_create["ok"])

            for raw_val, expected in ((None, []), ("y.patch,x.log", ["y.patch", "x.log"]), (["x.log", "y.patch"], ["x.log", "y.patch"])):
                rec_ns = argparse.Namespace(
                    session="sess-py", goal_id="G001", criterion_id="C001", status="pass",
                    evidence="ok", artifacts=raw_val, notes=None, cwd=str(tmp_path),
                )
                out_rec, rc_rec = ulw_loop_ops.cmd_record_evidence(rec_ns)
                self.assertEqual(rc_rec, 0)
                self.assertEqual(out_rec["result"]["criterion"]["artifacts"], expected)


if __name__ == "__main__":
    unittest.main()
