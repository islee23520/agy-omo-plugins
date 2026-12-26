#!/usr/bin/env python3
"""GoNow -> configurable local-policy `hc` maintainer session dispatcher."""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import socket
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

HANDLED_LABELS: Final[frozenset[str]] = frozenset({"gonow:dispatched", "gonow:in-progress", "gonow:deployed", "wontfix"})
HcInfo = Dict[str, Union[str, int, bool, None, Dict[str, str]]]
IssueObj = Dict[str, Union[str, int, bool, None, List[str]]]
DispatchOut = Dict[str, Union[str, int, bool, List[str]]]
_STR_KEYS: Final[Tuple[str, ...]] = ("repo", "target_machine", "preferred_terminal", "fallback_terminal_name", "conversation_id", "repo_cwd", "agy_bin")


class ChannelConfig(TypedDict):
    repo: str
    allowed_authors: List[str]
    target_machine: str
    preferred_terminal: str
    fallback_terminal_name: str
    conversation_id: str
    repo_cwd: str
    keep_terminal: bool
    agy_bin: str
    relay_machines: List[str]


def default_config() -> ChannelConfig:
    """Return neutral defaults with zero personal hostnames, paths, or session IDs."""
    return {
        "repo": fmt.DEFAULT_REPO, "allowed_authors": [], "target_machine": "",
        "preferred_terminal": "", "fallback_terminal_name": "agy-omo-maintainer",
        "conversation_id": "", "repo_cwd": "", "keep_terminal": True,
        "agy_bin": "agy-omo", "relay_machines": [],
    }


def config_path() -> str:
    env_p = os.environ.get("AGY_OMO_MAINTAINER_CONFIG", "").strip()
    return os.path.expanduser(env_p) if env_p else os.path.join(omo_paths.omo_home(), "maintainer-channel.json")


def load_config() -> ChannelConfig:
    cfg, path = default_config(), config_path()
    if not os.path.isfile(path):
        return cfg
    try:
        with open(path, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"warning: failed to read {path}: {exc}\n")
        return cfg
    if not isinstance(loaded, dict):
        return cfg
    for key in _STR_KEYS:
        if isinstance(loaded.get(key), str) and str(loaded[key]).strip():
            cfg[key] = str(loaded[key]).strip()
    for lkey in ("allowed_authors", "relay_machines"):
        if isinstance(loaded.get(lkey), list):
            cfg[lkey] = [str(x).strip() for x in loaded[lkey] if str(x).strip()]
    if isinstance(loaded.get("keep_terminal"), bool):
        cfg["keep_terminal"] = bool(loaded["keep_terminal"])
    return cfg


def _save_config(cfg: ChannelConfig) -> str:
    path = config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(f"{path}.tmp", "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
    os.replace(f"{path}.tmp", path)
    return path


def _hc_bin() -> Optional[str]:
    return shutil.which("hc", path=omo_paths.extended_env()["PATH"])


def _run_hc(args: List[str], timeout: int = 20) -> Tuple[int, str, str]:
    hc = _hc_bin()
    if not hc:
        return 127, "", "hc binary not found"
    try:
        proc = subprocess.run([hc, *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "", str(exc)


def _is_local_target(target_machine: str) -> bool:
    target = (target_machine or "").strip().lower()
    if not target or target == "local":
        return target == "local"
    node, host = (platform.node() or "").strip().lower(), (socket.gethostname() or "").strip().lower()
    names = {node, node.split(".")[0], host, host.split(".")[0]}
    return target in names or any(n.startswith(target + "-") or n.startswith(target + ".") for n in names if n)


def _machine_connected(target_machine: str) -> bool:
    if _is_local_target(target_machine):
        return True
    rc, out, _ = _run_hc(["machine", "ls", "--json"], timeout=10)
    try:
        data = json.loads(out) if rc == 0 else {}
    except ValueError:
        return False
    machines = data.get("machines") if isinstance(data, dict) else None
    target = target_machine.strip().lower()
    return isinstance(machines, list) and any(
        isinstance(m, dict) and m.get("state") == "connected"
        and target in {str(m.get("name") or "").lower(), str(m.get("host") or "").lower()}
        for m in machines
    )


def _terminal_addr(machine: str, term: str, is_local: bool) -> str:
    return term if is_local else f"{machine}/{term}"


def _hc_get(addr: str) -> Optional[HcInfo]:
    rc, out, _ = _run_hc(["get", addr, "--json"], timeout=10)
    try:
        data = json.loads(out) if rc == 0 and out.startswith("{") else None
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _is_live_agy(info: Optional[HcInfo]) -> bool:
    if not isinstance(info, dict) or info.get("state") != "live":
        return False
    fg, st = info.get("foreground"), info.get("status")
    fg_name = str(fg.get("name") or "").lower() if isinstance(fg, dict) else ""
    app_name = str(st.get("app") or "").lower() if isinstance(st, dict) else ""
    return fg_name == "agy" or app_name == "antigravity"


def _conversation_db_exists(cfg: ChannelConfig, is_local: bool) -> bool:
    if not cfg["conversation_id"]:
        return False
    rel = f".gemini/antigravity-cli/conversations/{cfg['conversation_id']}.db"
    if is_local:
        return os.path.isfile(os.path.join(os.path.expanduser("~"), rel))
    rc, out, _ = _run_hc(["exec", "--on", cfg["target_machine"], "--", "bash", "-lc", f'test -f "$HOME/{rel}" && echo YES'], timeout=10)
    return rc == 0 and "YES" in out


def build_fix_prompt(cfg: ChannelConfig, number: int, title: str, url: str, author: str) -> str:
    """Build the single-block maintainer directive sent to the configured `hc` session."""
    return (
        f"[GoNow Auto-Dispatch | AGY_OMO_MAINTAINER_FIXING=1] GitHub Issue #{number} on `{cfg['repo']}`\n"
        f"- Title: {title}\n- URL: {url}\n- Author: `{author}` (allowlisted)\nInstructions:\n"
        f"1. Read full issue with `agy-omo gh issue view {number} --repo {cfg['repo']} --comments 10` and add label `gonow:in-progress`.\n"
        "2. Set `AGY_OMO_MAINTAINER_FIXING=1` while fixing (never auto-report duplicate issues during this fix turn).\n"
        "3. Reproduce with a regression test, fix cleanly (Py3.8+, `<= 250` pure LOC, `python3 -I`, cross-OS), and verify with `pytest -q` and `agy plugin validate --strict`.\n"
        "4. Bump both `plugin.json` versions, commit (NO `Co-Authored-By`), tag `vX.Y.Z`, push `origin main --tags`, and run `python3 install.py --with-statusline --install-cli`.\n"
        f"5. Comment the release SHA/tag and anonymized fleet deploy summary on #{number} (no hostnames, terminal IDs, UUIDs, or personal paths), swap `gonow:in-progress` -> `gonow:deployed`, and close #{number}."
    )


def _fetch_issue(repo: str, number: int) -> Tuple[Optional[IssueObj], str]:
    rc, out, err = fmt.run_gh_cli(["issue", "view"], payload={"repo": repo, "number": number, "comments": 0})
    if rc != 0:
        return None, err or out or "issue view failed"
    try:
        data = json.loads(out)
    except ValueError:
        return None, f"Invalid JSON from issue view: {out[:160]}"
    return (data, "") if isinstance(data, dict) else (None, "Unexpected issue view payload")


def dispatch_issue(number: int, dry_run: bool = False, force: bool = False) -> Tuple[int, DispatchOut]:
    """Validate, route, wake/reuse the single maintainer `hc` session, and label the GitHub Issue."""
    cfg = load_config()
    if not (cfg["allowed_authors"] and cfg["target_machine"] and cfg["repo_cwd"]):
        return 2, {"ok": False, "status": "unconfigured_channel", "error": "Configure ~/.omo/maintainer-channel.json via `agy-omo dispatch-issue init` first."}
    issue, err = _fetch_issue(cfg["repo"], number)
    if issue is None:
        return 1, {"ok": False, "status": "issue_fetch_failed", "issue": number, "error": err}
    author = str(issue.get("author") or "").strip()
    if author not in cfg["allowed_authors"]:
        return 2, {"ok": False, "status": "rejected_untrusted_author", "issue": number, "author": author}
    labels = [str(x) for x in (issue.get("labels") or [])] if isinstance(issue.get("labels"), list) else []
    state = str(issue.get("state") or "").lower()
    if not force and (state != "open" or any(lbl in HANDLED_LABELS for lbl in labels)):
        return 0, {"ok": True, "status": "already_handled", "issue": number, "state": state, "labels": labels}
    is_local = _is_local_target(cfg["target_machine"])
    if not _machine_connected(cfg["target_machine"]):
        return 3, {"ok": False, "status": "target_offline", "issue": number, "machine": cfg["target_machine"]}

    prompt = build_fix_prompt(cfg, number, str(issue.get("title") or ""), str(issue.get("url") or f"https://github.com/{cfg['repo']}/issues/{number}"), author)
    fb_addr = _terminal_addr(cfg["target_machine"], cfg["fallback_terminal_name"], is_local)
    pref_addr = _terminal_addr(cfg["target_machine"], cfg["preferred_terminal"], is_local) if cfg["preferred_terminal"] else ""
    pref_info = _hc_get(pref_addr) if pref_addr else None
    if pref_addr and _is_live_agy(pref_info):
        mode, target_addr = "sent_preferred_terminal", pref_addr
        if not dry_run and cfg["keep_terminal"] and not pref_info.get("keep"):
            _run_hc(["keep", pref_addr], timeout=10)
        send_cmd = ["send", "--json", pref_addr, prompt]
    elif _is_live_agy(_hc_get(fb_addr)):
        mode, target_addr, send_cmd = "sent_fallback_terminal", fb_addr, ["send", "--json", fb_addr, prompt]
    else:
        mode, target_addr = "spawned_maintainer_session", fb_addr
        send_cmd = ["run"] + ([] if is_local else ["--on", cfg["target_machine"]]) + ["--bg", "--outlive-parent", "--keep", "--name", cfg["fallback_terminal_name"], "--cwd", cfg["repo_cwd"], "--label", "where=agy-omo-plugins / Maintainer", "--label", "channel=agy-omo-maintainer", "--", cfg["agy_bin"]]
        if _conversation_db_exists(cfg, is_local):
            send_cmd.extend(["--conversation", cfg["conversation_id"]])
        send_cmd.extend(["-i", prompt])
    if not dry_run:
        rc, out, serr = _run_hc(send_cmd, timeout=25)
        if rc != 0:
            return 1, {"ok": False, "status": "hc_dispatch_failed", "target": target_addr, "error": serr or out}
        fmt.run_gh_cli(["issue", "edit"], payload={"repo": cfg["repo"], "number": number, "addLabels": ["gonow:dispatched"]})
        fmt.run_gh_cli(["issue", "comment"], payload={"repo": cfg["repo"], "number": number, "body": f"GoNow dispatched this issue to `{fmt.anonymize_host(cfg['target_machine'])}/maintainer` (`{mode}`)."})
    return 0, {"ok": True, "status": "dry_run" if dry_run else "dispatched", "issue": number, "mode": mode, "target": target_addr}


def _cmd_init(args: argparse.Namespace) -> int:
    cfg = load_config()
    for attr, key in (("machine", "target_machine"), ("terminal", "preferred_terminal"), ("fallback_name", "fallback_terminal_name"), ("conversation", "conversation_id"), ("cwd", "repo_cwd"), ("repo", "repo"), ("agy_bin", "agy_bin")):
        if getattr(args, attr, None):
            cfg[key] = getattr(args, attr)
    if args.allow_author:
        cfg["allowed_authors"] = [a.strip() for a in args.allow_author if a.strip()]
    if args.relay_machine:
        cfg["relay_machines"] = [m.strip() for m in args.relay_machine if m.strip()]
    saved, synced, blob = _save_config(cfg), [], json.dumps(cfg, indent=2, ensure_ascii=False).encode("utf-8")
    for m in args.sync_to or []:
        hc = _hc_bin()
        ok = bool(hc) and subprocess.run([hc, "file", "write", "--on", m, ".omo/maintainer-channel.json"], input=blob, capture_output=True, timeout=15).returncode == 0
        synced.append({"machine": m, "ok": ok})
    print(json.dumps({"ok": True, "path": saved, "config": cfg, "synced": synced}, indent=2, ensure_ascii=False))
    return 0 if all(bool(s["ok"]) for s in synced) else 1


def _cmd_status() -> int:
    cfg = load_config()
    if not cfg["target_machine"]:
        print(json.dumps({"ok": False, "configured": False, "config_path": config_path(), "config_exists": os.path.isfile(config_path())}, indent=2, ensure_ascii=False))
        return 1
    is_local, connected = _is_local_target(cfg["target_machine"]), _machine_connected(cfg["target_machine"])
    pref_addr = _terminal_addr(cfg["target_machine"], cfg["preferred_terminal"], is_local) if cfg["preferred_terminal"] else ""
    fb_addr = _terminal_addr(cfg["target_machine"], cfg["fallback_terminal_name"], is_local)
    pref_info = _hc_get(pref_addr) if (connected and pref_addr) else None
    fb_info = _hc_get(fb_addr) if connected else None
    print(json.dumps({"ok": connected, "configured": True, "config_path": config_path(), "config_exists": os.path.isfile(config_path()), "target_machine": cfg["target_machine"], "is_local_target": is_local, "target_connected": connected, "preferred_terminal": {"address": pref_addr, "live_agy": _is_live_agy(pref_info), "state": (pref_info or {}).get("state"), "keep": (pref_info or {}).get("keep")}, "fallback_terminal": {"address": fb_addr, "live_agy": _is_live_agy(fb_info), "state": (fb_info or {}).get("state"), "keep": (fb_info or {}).get("keep")}}, indent=2, ensure_ascii=False))
    return 0 if connected else 1


def main(argv: Optional[List[str]] = None) -> int:
    hook_state.configure_stdio()
    p = argparse.ArgumentParser(prog="agy-omo dispatch-issue", description="Dispatch allowlisted GitHub issues to the configured maintainer hc session.")
    sub = p.add_subparsers(dest="cmd")
    p_init = sub.add_parser("init")
    for fl in ("--machine", "--terminal", "--fallback-name", "--conversation", "--cwd", "--repo", "--agy-bin"):
        p_init.add_argument(fl, default=None)
    for fl in ("--allow-author", "--relay-machine", "--sync-to"):
        p_init.add_argument(fl, action="append", default=[])
    sub.add_parser("status")
    p_disp = sub.add_parser("dispatch")
    p_disp.add_argument("--issue", type=int, required=True)
    p_disp.add_argument("--dry-run", action="store_true")
    p_disp.add_argument("--force", action="store_true")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)
    if args.cmd == "init":
        return _cmd_init(args)
    if args.cmd == "dispatch":
        rc, res = dispatch_issue(args.issue, dry_run=bool(args.dry_run), force=bool(args.force))
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return rc
    return _cmd_status()


if __name__ == "__main__":
    sys.exit(main())
