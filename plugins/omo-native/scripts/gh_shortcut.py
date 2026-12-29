#!/usr/bin/env python3
"""Clean-room MIT wrapper over host GitHub CLI (`gh`) with redaction and safety guards."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
from typing import Dict, Final, List, Mapping, Optional, Sequence, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import log_redactor  # noqa: E402
import omo_paths  # noqa: E402

GhResult = Tuple[int, str, str]
JsonScalar = Union[str, int, bool, None]
JsonPayload = Mapping[str, Union[JsonScalar, List[str], Dict[str, JsonScalar]]]
_PENDING_ST: Final[frozenset[str]] = frozenset({"PENDING", "QUEUED", "IN_PROGRESS", "WAITING", "EXPECTED", "REQUESTED"})
_FAILED_ST: Final[frozenset[str]] = frozenset({"FAILURE", "ERROR", "CANCELLED", "TIMED_OUT", "ACTION_REQUIRED", "STALE", "STARTUP_FAILURE"})
_METHODS: Final[frozenset[str]] = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD"})
_AUTH_RE: Final[re.Pattern[str]] = re.compile(r"\b(?:account|as)\s+([A-Za-z0-9][A-Za-z0-9-]*)\b")
_TOKEN_PATS: Final[Tuple[Tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9_]{12,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{16,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"(?i)(Authorization\s*:\s*(?:Bearer|token)\s+)[^\s\"',;]+"), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"(?i)\b((?:GITHUB|GH)_TOKEN\s*[=:]\s*)[^\s\"',;]+"), r"\1[REDACTED_GH_TOKEN]"),
)


def find_gh() -> Optional[str]:
    return shutil.which("gh", path=omo_paths.extended_env()["PATH"])


def redact_tokens(text: str) -> str:
    out = text or ""
    for pat, repl in _TOKEN_PATS:
        out = pat.sub(repl, out)
    return out


def redact_error(text: str) -> str:
    return redact_tokens(log_redactor.redact_text(text or ""))


def run_gh_cli(args: Sequence[str], cwd: Optional[str] = None, input_text: Optional[str] = None, timeout: int = 60) -> GhResult:
    gh_bin = find_gh()
    if not gh_bin:
        return 127, "", "GitHub CLI (`gh`) not found on PATH. Install from https://cli.github.com/"
    env = omo_paths.extended_env()
    env.update({"GH_PAGER": "cat", "NO_COLOR": "1", "CLICOLOR": "0"})
    try:
        proc = subprocess.run([gh_bin, *args], cwd=cwd, input=input_text, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "", redact_error(str(exc))
    out = redact_error(proc.stdout) if proc.returncode != 0 else redact_tokens(proc.stdout)
    return proc.returncode, out.strip(), redact_error(proc.stderr).strip()


def run_api_rest(
    method: str,
    path: str,
    query: Optional[Mapping[str, JsonScalar]] = None,
    body_json: Optional[str] = None,
    fields: Sequence[str] = (),
    raw_fields: Sequence[str] = (),
    headers: Sequence[str] = (),
    timeout: int = 60,
) -> GhResult:
    target = path.lstrip("/")
    if query:
        pairs = [(str(k), str(v)) for k, v in query.items() if v is not None]
        if pairs:
            target = f"{target}{'&' if '?' in target else '?'}{urllib.parse.urlencode(pairs)}"
    cmd: List[str] = ["api", "-X", method.upper(), target]
    for flag, vals in (("-H", headers), ("-F", fields), ("-f", raw_fields)):
        for val in vals:
            cmd.extend([flag, val])
    if body_json is not None:
        cmd.extend(["--input", "-"])
    return run_gh_cli(cmd, input_text=body_json, timeout=timeout)


def _load_json(raw: str, expect: str) -> Optional[Union[Dict[str, object], List[object]]]:  # noqa: OBJECT_OK
    if not raw.strip().startswith(expect):
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    return data if (isinstance(data, dict) if expect == "{" else isinstance(data, list)) else None


def _norm_url(raw: str) -> str:
    data = _load_json(raw, "{")
    if isinstance(data, dict) and data.get("html_url"):
        data["url"] = data["html_url"]
        return json.dumps(data, ensure_ascii=False)
    return raw


def run_typed_gh(args: Sequence[str], payload: Optional[JsonPayload] = None, timeout: int = 30) -> GhResult:
    cmd, p = list(args), (payload or {})
    if cmd == ["auth", "status"]:
        rc, out, err = run_gh_cli(["auth", "status"], timeout=timeout)
        if rc != 0:
            return rc, out, err
        m = _AUTH_RE.search(f"{out}\n{err}")
        return 0, json.dumps({"login": m.group(1) if m else "authenticated"}), ""
    if cmd == ["api", "rest"]:
        q, body = p.get("query"), p.get("body")
        return run_api_rest(str(p.get("method") or "GET"), str(p.get("path") or ""), query=q if isinstance(q, dict) else None, body_json=json.dumps(body, ensure_ascii=False) if isinstance(body, dict) else None, timeout=timeout)
    repo, num = str(p.get("repo") or "").strip(), p.get("number")
    if cmd == ["issue", "comment"] and repo and num is not None:
        rc, out, err = run_api_rest("POST", f"repos/{repo}/issues/{num}/comments", body_json=json.dumps({"body": str(p.get("body") or "")}, ensure_ascii=False), timeout=timeout)
        return rc, (_norm_url(out) if rc == 0 else out), err
    if cmd == ["issue", "create"] and repo:
        req: Dict[str, Union[str, List[str]]] = {"title": str(p.get("title") or ""), "body": str(p.get("body") or "")}
        for k in ("labels", "assignees"):
            if isinstance(p.get(k), list):
                req[k] = [str(x) for x in p[k] if x]
        rc, out, err = run_api_rest("POST", f"repos/{repo}/issues", body_json=json.dumps(req, ensure_ascii=False), timeout=timeout)
        return rc, (_norm_url(out) if rc == 0 else out), err
    if cmd == ["issue", "list"] and repo:
        qmap: Dict[str, JsonScalar] = {"state": str(p.get("state") or "open"), "per_page": int(p.get("limit") or 50)}
        if isinstance(p.get("labels"), list) and p["labels"]:
            qmap["labels"] = ",".join(str(x) for x in p["labels"] if x)
        rc, out, err = run_api_rest("GET", f"repos/{repo}/issues", query=qmap, timeout=timeout)
        items = _load_json(out, "[") if rc == 0 else None
        return (0, json.dumps({"items": [x for x in items if isinstance(x, dict) and not x.get("pull_request")]}, ensure_ascii=False), "") if isinstance(items, list) else (rc, out, err)
    if cmd == ["issue", "view"] and repo and num is not None:
        rc, out, err = run_api_rest("GET", f"repos/{repo}/issues/{num}", timeout=timeout)
        item = _load_json(out, "{") if rc == 0 else None
        if isinstance(item, dict):
            user = item.get("user") if isinstance(item.get("user"), dict) else {}
            lbls = [str(l.get("name")) for l in (item.get("labels") or []) if isinstance(l, dict) and l.get("name")]
            return 0, json.dumps({"number": item.get("number"), "title": item.get("title"), "state": item.get("state"), "url": item.get("html_url") or item.get("url"), "author": user.get("login") or "", "labels": lbls, "body": item.get("body") or ""}, ensure_ascii=False), ""
        return rc, out, err
    if cmd == ["issue", "edit"] and repo and num is not None and isinstance(p.get("addLabels"), list) and p["addLabels"]:
        return run_api_rest("POST", f"repos/{repo}/issues/{num}/labels", body_json=json.dumps({"labels": [str(x) for x in p["addLabels"] if x]}, ensure_ascii=False), timeout=timeout)
    return run_gh_cli(cmd, timeout=timeout)


def _emit(out: str, err: str) -> None:
    if out:
        sys.stdout.write(out + ("" if out.endswith("\n") else "\n"))
    if err:
        sys.stderr.write(err + ("" if err.endswith("\n") else "\n"))


def _cmd_pr_wait(argv: List[str]) -> int:
    p = argparse.ArgumentParser(prog="agy-omo gh pr-wait")
    p.add_argument("number"); p.add_argument("--repo", "-R", default="")
    p.add_argument("--timeout", type=float, default=600.0); p.add_argument("--interval", type=float, default=10.0)
    ns = p.parse_args(argv)
    deadline, last_items = time.monotonic() + max(0.0, ns.timeout), []
    while True:
        rc, out, err = run_gh_cli(["pr", "checks", ns.number, "--json", "name,state,bucket"] + (["-R", ns.repo] if ns.repo else []), timeout=30)
        parsed = _load_json(out, "[")
        if not isinstance(parsed, list):
            _emit(out, err or "Failed to read PR checks.")
            return rc or 1
        last_items = parsed
        pending = [c for c in parsed if isinstance(c, dict) and (str(c.get("bucket") or "").lower() == "pending" or (not c.get("bucket") and str(c.get("state") or "").upper() in _PENDING_ST))]
        if not pending:
            failed = [c for c in parsed if isinstance(c, dict) and (str(c.get("bucket") or "").lower() in ("fail", "cancel") or (not c.get("bucket") and str(c.get("state") or "").upper() in _FAILED_ST))]
            print(json.dumps({"ok": not failed, "status": "failed" if failed else ("passed" if parsed else "no_checks"), "pr": ns.number, "checks": parsed}, ensure_ascii=False))
            return 1 if failed else 0
        rem = deadline - time.monotonic()
        if rem <= 0:
            print(json.dumps({"ok": False, "status": "timeout", "pr": ns.number, "checks": last_items}, ensure_ascii=False))
            return 124
        time.sleep(min(max(0.01, ns.interval), rem))


def _cmd_run_wait(argv: List[str]) -> int:
    p = argparse.ArgumentParser(prog="agy-omo gh run-wait")
    p.add_argument("run_id"); p.add_argument("--repo", "-R", default="")
    p.add_argument("--timeout", type=float, default=600.0); p.add_argument("--interval", type=float, default=10.0)
    ns = p.parse_args(argv)
    deadline, last_data = time.monotonic() + max(0.0, ns.timeout), {}
    while True:
        rc, out, err = run_gh_cli(["run", "view", ns.run_id, "--json", "status,conclusion,url,name"] + (["-R", ns.repo] if ns.repo else []), timeout=30)
        if rc != 0:
            _emit(out, err)
            return rc
        data = _load_json(out, "{")
        if not isinstance(data, dict):
            _emit(out, "Invalid JSON from gh run view.")
            return 1
        last_data = data
        status, concl = str(data.get("status") or "").lower(), str(data.get("conclusion") or "").lower()
        if status == "completed":
            ok = concl in ("success", "neutral", "skipped")
            print(json.dumps({"ok": ok, "run_id": ns.run_id, "status": status, "conclusion": concl, "data": data}, ensure_ascii=False))
            return 0 if ok else 1
        rem = deadline - time.monotonic()
        if rem <= 0:
            print(json.dumps({"ok": False, "run_id": ns.run_id, "status": "timeout", "data": last_data}, ensure_ascii=False))
            return 124
        time.sleep(min(max(0.01, ns.interval), rem))


def _cmd_pr_merge(argv: List[str]) -> int:
    p = argparse.ArgumentParser(prog="agy-omo gh pr-merge")
    p.add_argument("number"); p.add_argument("--match-head-sha", required=True); p.add_argument("--repo", "-R", default="")
    for fl in ("--squash", "--merge", "--rebase", "--delete-branch", "--auto"):
        p.add_argument(fl, action="store_true")
    ns = p.parse_args(argv)
    rc, out, err = run_gh_cli(["pr", "view", ns.number, "--json", "headRefOid,state,url"] + (["-R", ns.repo] if ns.repo else []), timeout=30)
    if rc != 0:
        _emit(out, err)
        return rc
    info = _load_json(out, "{")
    actual = str(info.get("headRefOid") or "").strip() if isinstance(info, dict) else ""
    expected = ns.match_head_sha.strip()
    if not actual or actual.lower() != expected.lower():
        sys.stderr.write(json.dumps({"ok": False, "error": "headRefOid mismatch", "expected": expected, "actual": actual}, ensure_ascii=False) + "\n")
        return 1
    mcmd = ["pr", "merge", ns.number, "--match-head-sha", actual] + (["-R", ns.repo] if ns.repo else [])
    for fl, on in (("--squash", ns.squash), ("--merge", ns.merge), ("--rebase", ns.rebase), ("--delete-branch", ns.delete_branch), ("--auto", ns.auto)):
        if on:
            mcmd.append(fl)
    rc2, out2, err2 = run_gh_cli(mcmd, timeout=60)
    _emit(out2, err2)
    return rc2


def _cmd_api_rest(argv: List[str]) -> int:
    if not argv:
        sys.stderr.write("usage: agy-omo gh api rest <METHOD> <PATH> [--body-json <json> | --field k=v ...]\n")
        return 2
    method, rest = (argv[0].upper(), argv[1:]) if argv[0].upper() in _METHODS else ("GET", argv)
    p = argparse.ArgumentParser(prog="agy-omo gh api rest")
    p.add_argument("path"); p.add_argument("--body-json", default=None)
    for fl in ("--field", "--raw-field", "--query", "--header"):
        p.add_argument(fl, action="append", default=[])
    ns = p.parse_args(rest)
    qmap: Dict[str, JsonScalar] = {k: v for item in ns.query if "=" in item for k, v in [item.split("=", 1)]}
    rc, out, err = run_api_rest(method, ns.path, query=qmap or None, body_json=ns.body_json, fields=ns.field, raw_fields=ns.raw_field, headers=ns.header)
    _emit(out, err)
    return rc


def main(argv: Optional[List[str]] = None) -> int:
    hook_state.configure_stdio()
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        rc, out, err = run_gh_cli(["--help"], timeout=15)
        _emit(out, err)
        return rc
    if args[0] == "pr-wait":
        return _cmd_pr_wait(args[1:])
    if args[0] == "run-wait":
        return _cmd_run_wait(args[1:])
    if args[0] == "pr-merge":
        return _cmd_pr_merge(args[1:])
    if len(args) >= 2 and args[0] == "api" and args[1] == "rest":
        return _cmd_api_rest(args[2:])
    rc, out, err = run_gh_cli(args)
    _emit(out, err)
    return rc


if __name__ == "__main__":
    sys.exit(main())
