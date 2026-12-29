#!/usr/bin/env python3
"""Cross-OS GitHub issue reporter for `hc` fleet sessions with redaction, dedup, and relay."""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import subprocess
import sys
from typing import Dict, Final, List, Optional, Tuple, Union

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import hook_state  # noqa: E402
import issue_report_fmt as fmt  # noqa: E402
import omo_paths  # noqa: E402

JsonObj = Dict[str, Union[str, int, bool, None, List[str]]]


class ReportPayload(TypedDict):
    repo: str
    title: str
    component: str
    summary: str
    repro: str
    expected: str
    actual: str
    logs: str
    labels: List[str]
    assignees: List[str]
    no_dedup: bool
    fingerprint: str
    ctx: Dict[str, str]


class SubmitResult(TypedDict, total=False):
    ok: bool
    action: str
    issue_number: int
    url: str
    fingerprint: str
    relayed_via: str
    error: str


def _parse_json_obj(raw: str) -> JsonObj:
    try:
        loaded = json.loads(raw) if raw.strip().startswith("{") else {}
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


def _load_relay_preference() -> List[str]:
    env_raw = os.environ.get("AGY_OMO_RELAY_MACHINES", "").strip()
    if env_raw:
        return [x.strip() for x in env_raw.split(",") if x.strip()]
    cfg_path = os.environ.get("AGY_OMO_MAINTAINER_CONFIG", "").strip() or os.path.join(omo_paths.omo_home(), "maintainer-channel.json")
    if os.path.isfile(os.path.expanduser(cfg_path)):
        try:
            with open(os.path.expanduser(cfg_path), "r", encoding="utf-8") as fh:
                loaded = json.load(fh)
            raw = loaded.get("relay_machines") if isinstance(loaded, dict) else None
            if isinstance(raw, list):
                return [str(x).strip() for x in raw if str(x).strip()]
        except (OSError, ValueError):
            return []
    return []


def _check_gh_auth() -> Tuple[bool, str]:
    rc, out, err = fmt.run_gh_cli(["auth", "status"], timeout=15)
    if rc == 0:
        login = _parse_json_obj(out).get("login")
        return True, str(login) if isinstance(login, str) and login else "authenticated"
    return False, (err or out or "no GitHub token")[:240]


def _list_relay_machines() -> List[str]:
    hc_bin = shutil.which("hc", path=omo_paths.extended_env()["PATH"])
    if not hc_bin:
        return []
    try:
        proc = subprocess.run([hc_bin, "machine", "ls", "--json"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10)
        data = json.loads(proc.stdout) if proc.returncode == 0 else {}
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    machines = data.get("machines") if isinstance(data, dict) else None
    if not isinstance(machines, list):
        return []
    connected = sorted({str(m.get("name")) for m in machines if isinstance(m, dict) and m.get("state") == "connected" and m.get("name")})
    prefs = _load_relay_preference()
    preferred = [name for name in prefs if name in connected]
    return preferred + [name for name in connected if name not in preferred]


def _find_duplicate_issue(repo: str, fingerprint: str) -> Optional[Tuple[int, str]]:
    rc, out, _ = fmt.run_gh_cli(["api", "rest"], payload={"path": f"repos/{repo}/issues", "query": {"state": "open", "labels": "auto-reported", "per_page": 100}}, timeout=20)
    if rc != 0:
        return None
    try:
        loaded = json.loads(out)
    except ValueError:
        return None
    items = loaded.get("items") or [] if isinstance(loaded, dict) else loaded
    if not isinstance(items, list):
        return None
    marker = f"{fmt.FP_PREFIX} {fingerprint} -->"
    for item in items:
        if not isinstance(item, dict) or item.get("pull_request"):
            continue
        body = str(item.get("body") or "")
        if (marker in body or fmt.extract_fingerprint(body) == fingerprint) and isinstance(item.get("number"), int):
            return int(item["number"]), str(item.get("html_url") or item.get("url") or "")
    return None


def submit_report_local(payload: ReportPayload) -> SubmitResult:
    """Create or deduplicate-comment a GitHub Issue using the local standalone `gh` CLI wrapper."""
    repo, fp = payload["repo"], payload["fingerprint"]
    if not payload["no_dedup"]:
        dup = _find_duplicate_issue(repo, fp)
        if dup is not None:
            num, url = dup
            body = fmt.render_duplicate_comment(payload["summary"], payload["logs"], payload["ctx"])
            rc, out, err = fmt.run_gh_cli(["issue", "comment"], payload={"repo": repo, "number": num, "body": body})
            if rc != 0:
                return {"ok": False, "error": f"issue comment failed: {err or out}", "fingerprint": fp}
            parsed_c = _parse_json_obj(out)
            return {"ok": True, "action": "commented", "issue_number": num, "url": str(parsed_c.get("html_url") or parsed_c.get("url") or url), "fingerprint": fp}

    body = fmt.render_issue_body(fp, payload["component"], payload["summary"], payload["repro"], payload["expected"], payload["actual"], payload["logs"], payload["ctx"])
    labels: List[str] = []
    for lbl in ["bug", "auto-reported", *payload["labels"]]:
        if lbl and lbl not in labels:
            labels.append(lbl)
    create_payload: JsonObj = {"repo": repo, "title": fmt.redact_secrets(payload["title"]).strip()[:180], "body": body, "labels": labels}
    if payload.get("assignees"):
        create_payload["assignees"] = [a for a in payload["assignees"] if a]
    rc, out, err = fmt.run_gh_cli(["issue", "create"], payload=create_payload)
    if rc != 0 and ("label" in (err + out).lower() or "assignee" in (err + out).lower()):
        rc, out, err = fmt.run_gh_cli(["issue", "create"], payload={"repo": repo, "title": create_payload["title"], "body": body})
    if rc != 0:
        return {"ok": False, "error": f"issue create failed: {err or out}", "fingerprint": fp}
    parsed = _parse_json_obj(out)
    res: SubmitResult = {"ok": True, "action": "created", "url": str(parsed.get("html_url") or parsed.get("url") or ""), "fingerprint": fp}
    if isinstance(parsed.get("number"), int):
        res["issue_number"] = int(parsed["number"])
    return res


def relay_via_hc(payload: ReportPayload) -> SubmitResult:
    """Relay a sanitized report payload to a connected `hc` machine with GitHub auth."""
    hc_bin = shutil.which("hc", path=omo_paths.extended_env()["PATH"])
    if not hc_bin:
        return {"ok": False, "error": "No local GitHub auth and `hc` binary is unavailable for relay."}
    relays = _list_relay_machines()
    if not relays:
        return {"ok": False, "error": "No local GitHub auth and no connected `hc` relay machines found."}
    encoded = base64.b64encode(json.dumps(payload, ensure_ascii=False).encode("utf-8")).decode("ascii")
    remote_cmd = 'export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"; ' + f'python3 -X utf8 -I "$HOME/.gemini/config/plugins/omo-native/scripts/issue_reporter.py" --no-relay --payload-b64 {encoded}'
    last_err = ""
    for host in relays:
        try:
            proc = subprocess.run([hc_bin, "exec", "--on", host, "--", "bash", "-lc", remote_cmd], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)
        except (OSError, subprocess.SubprocessError) as exc:
            last_err = str(exc)
            continue
        parsed = _parse_json_obj(proc.stdout)
        if proc.returncode == 0 and parsed.get("ok") is True:
            result: SubmitResult = {"ok": True, "action": str(parsed.get("action") or "created"), "url": str(parsed.get("url") or ""), "fingerprint": str(parsed.get("fingerprint") or payload["fingerprint"]), "relayed_via": host}
            if isinstance(parsed.get("issue_number"), int):
                result["issue_number"] = int(parsed["issue_number"])
            return result
        last_err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:240]
    return {"ok": False, "error": f"All hc relay attempts failed: {last_err}", "fingerprint": payload["fingerprint"]}


def _cmd_status(repo: str) -> int:
    auth_ok, auth_detail = _check_gh_auth()
    relays, open_count = _list_relay_machines(), 0
    if auth_ok:
        rc, out, _ = fmt.run_gh_cli(["issue", "list"], payload={"repo": repo, "state": "open", "labels": ["auto-reported"], "limit": 50})
        if rc == 0:
            items = _parse_json_obj(out).get("items")
            open_count = len(items) if isinstance(items, list) else 0
    cfg_path = os.environ.get("AGY_OMO_MAINTAINER_CONFIG") or os.path.join(omo_paths.omo_home(), "maintainer-channel.json")
    out_obj = {"ok": auth_ok or bool(relays), "repo": repo, "gh_auth": auth_ok, "gh_auth_detail": auth_detail, "relay_available": bool(relays), "relay_machines": relays, "maintainer_config_exists": os.path.isfile(cfg_path), "open_auto_reported_count": open_count}
    print(json.dumps(out_obj, indent=2, ensure_ascii=False))
    return 0 if out_obj["ok"] else 1


def _build_payload(args: argparse.Namespace) -> ReportPayload:
    logs = args.logs or ""
    if args.logs_file:
        with open(args.logs_file, "r", encoding="utf-8", errors="replace") as fh:
            logs = (logs + "\n" + fh.read()).strip()
    redacted_logs, title = fmt.redact_secrets(logs), fmt.redact_secrets(args.title or "").strip()
    comp = (args.component or "other").strip().lower()
    comp = comp if comp in fmt.VALID_COMPONENTS else "other"
    return {
        "repo": args.repo, "title": title, "component": comp,
        "summary": fmt.redact_secrets(args.summary or ""), "repro": fmt.redact_secrets(args.repro or ""),
        "expected": fmt.redact_secrets(args.expected or ""), "actual": fmt.redact_secrets(args.actual or ""),
        "logs": redacted_logs, "labels": list(args.label or []), "assignees": list(args.assignee or []), "no_dedup": bool(args.no_dedup),
        "fingerprint": fmt.compute_fingerprint(comp, title, redacted_logs or args.actual or args.summary or ""),
        "ctx": fmt.collect_host_context(with_doctor=bool(args.with_doctor), include_host=bool(args.include_host)),
    }


def _make_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agy-omo report-issue", description="File sanitized fleet issues to GitHub.")
    for fl in ("--title", "--summary", "--repro", "--expected", "--actual", "--logs", "--logs-file", "--payload-b64"):
        p.add_argument(fl, default="")
    p.add_argument("--repo", default=fmt.DEFAULT_REPO)
    p.add_argument("--component", default="other", choices=fmt.VALID_COMPONENTS)
    p.add_argument("--state", default="open")
    p.add_argument("--label", action="append", default=[])
    p.add_argument("--assignee", action="append", default=[])
    for fl in ("--with-doctor", "--include-host", "--dry-run", "--no-dedup", "--no-relay", "--force"):
        p.add_argument(fl, action="store_true")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    hook_state.configure_stdio()
    raw = list(sys.argv[1:] if argv is None else argv)
    cmd = raw[0] if raw and raw[0] in ("status", "list") else "report"
    args = _make_parser().parse_args(raw[1:] if cmd != "report" else raw)
    if cmd == "status":
        return _cmd_status(args.repo)
    if cmd == "list":
        rc, out, err = fmt.run_gh_cli(["issue", "list"], payload={"repo": args.repo, "state": args.state, "labels": ["auto-reported"], "limit": 50})
        sys.stdout.write((out or err) + "\n")
        return rc
    if os.environ.get("AGY_OMO_MAINTAINER_FIXING", "").strip() == "1" and not args.force:
        print(json.dumps({"ok": False, "error": "Refused during maintainer fix turn (AGY_OMO_MAINTAINER_FIXING=1); pass --force to override."}))
        return 2
    payload: ReportPayload = json.loads(base64.b64decode(args.payload_b64).decode("utf-8")) if args.payload_b64 else _build_payload(args)
    if not payload.get("title"):
        print(json.dumps({"ok": False, "error": "--title is required."}))
        return 2
    if args.dry_run:
        body = fmt.render_issue_body(payload["fingerprint"], payload["component"], payload["summary"], payload["repro"], payload["expected"], payload["actual"], payload["logs"], payload["ctx"])
        print(json.dumps({"ok": True, "action": "dry_run", "title": payload["title"], "fingerprint": payload["fingerprint"], "labels": ["bug", "auto-reported", *payload["labels"]], "body": body}, indent=2, ensure_ascii=False))
        return 0
    auth_ok, _ = _check_gh_auth()
    res = submit_report_local(payload) if auth_ok else ({"ok": False, "error": "No local GitHub auth and --no-relay was set."} if (args.no_relay or args.payload_b64) else relay_via_hc(payload))
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
