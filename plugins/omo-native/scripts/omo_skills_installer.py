#!/usr/bin/env python3
"""Cross-platform locator, installer, and FAP `defaults.json` wirer for `omo-skills`."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from typing import Dict, Final, List, Optional, Sequence, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import omo_paths  # noqa: E402

HOME: Final[str] = os.path.expanduser("~")
IS_WIN: Final[bool] = os.name == "nt"
DEFAULT_OMO_SKILLS_REPO: Final[str] = "https://github.com/sisyphuslabs/omo-skills.git"
DEFAULT_DEST: Final[str] = os.path.join(HOME, ".local", "share", "omo-skills")
FAP_DEFAULTS_ALLOWED_KEYS: Final[frozenset[str]] = frozenset({"skills", "preamble", "harnesses", "exclude_harnesses"})
PLATFORM_UNSUPPORTED_REASON: Final[str] = (
    "`omo-skills` is a POSIX `sh` zero-copy handover bridge for non-`omo` FAP child agents. "
    "On Windows, `agy` uses compiled `omo-bundle` skills and `omo-native_relay` over `hc`."
)


def is_supported() -> bool:
    return not IS_WIN


def unsupported_reason() -> str:
    return PLATFORM_UNSUPPORTED_REASON


def find_omo_skills_repo() -> Optional[str]:
    override = os.environ.get("OMO_SKILLS_ROOT", "").strip()
    roots = ([os.path.expanduser(override)] if override else []) + [
        os.path.join(HOME, ".local", "share", "omo-skills"),
        os.path.join(HOME, ".agents", "skills", "omo-skills"),
    ]
    for root in roots:
        if os.path.isfile(os.path.join(root, "skills", "omo-skills", "SKILL.md")) or os.path.isfile(os.path.join(root, "SKILL.md")):
            return root
    return None


def find_omo_skills_bin() -> Optional[str]:
    found = shutil.which("omo-skills", path=omo_paths.extended_env()["PATH"])
    if found:
        return found
    cand = os.path.join(HOME, ".local", "bin", "omo-skills")
    return cand if os.path.isfile(cand) else None


def resolve_project_memory_dir(cwd: Optional[str] = None) -> Optional[str]:
    try:
        import omo_memory_bridge  # noqa: PLC0415

        libs = omo_memory_bridge._load_mem_libs()
        if libs is None:
            return None
        ident = libs[0].resolve_identity(cwd=os.path.abspath(cwd or os.getcwd()))
        if isinstance(ident, dict) and ident.get("exists"):
            repo = str(ident.get("repo") or "").strip()
            return repo if repo and os.path.isdir(repo) else None
    except (ImportError, OSError, KeyError, TypeError) as exc:
        sys.stderr.write(f"omo-skills memory dir probe skipped: {exc}\n")
    return None


def _fap_defaults_path(override: Optional[str] = None) -> str:
    return os.path.expanduser(override) if override else os.path.join(HOME, ".config", "fap-drivers", "defaults.json")


def inspect_fap_defaults(defaults_path: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    path = _fap_defaults_path(defaults_path)
    if not os.path.isfile(path):
        return {"path": path, "exists": False, "valid": None, "warning": None, "omo_skills_wired": False, "unknown_keys": []}
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        return {"path": path, "exists": True, "valid": False, "warning": f"invalid defaults.json: {exc}", "omo_skills_wired": False, "unknown_keys": []}
    if not isinstance(data, dict):
        return {"path": path, "exists": True, "valid": False, "warning": "invalid defaults.json: expected JSON object", "omo_skills_wired": False, "unknown_keys": []}
    unknown = sorted(k for k in data if k not in FAP_DEFAULTS_ALLOWED_KEYS)
    warns = [f"unknown key(s): {', '.join(unknown)}"] if unknown else []
    for lkey in ("skills", "harnesses", "exclude_harnesses"):
        if lkey in data and not (isinstance(data[lkey], list) and all(isinstance(s, str) and s.strip() for s in data[lkey])):
            warns.append(f"{lkey} must be an array of nonempty strings")
    if "preamble" in data and not (isinstance(data["preamble"], str) and data["preamble"].strip()):
        warns.append("preamble must be a nonempty string")
    skills = data.get("skills")
    return {
        "path": path, "exists": True, "valid": not warns, "warning": "; ".join(warns) if warns else None,
        "omo_skills_wired": isinstance(skills, list) and "omo-skills" in skills, "unknown_keys": unknown,
    }


def _atomic_write_json(path: str, payload: Dict[str, object]) -> None:  # noqa: OBJECT_OK
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def sync_fap_defaults(enable: bool = True, defaults_path: Optional[str] = None, preamble: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    if not is_supported():
        return {"ok": False, "unsupported_os": True, "error": PLATFORM_UNSUPPORTED_REASON}
    path = _fap_defaults_path(defaults_path)
    skill_md = os.path.join(HOME, ".agents", "skills", "omo-skills", "SKILL.md")
    if enable and not os.path.isfile(skill_md):
        return {"ok": False, "path": path, "error": f"Refusing to wire missing skill: {skill_md}"}
    existing: Dict[str, object] = {}  # noqa: OBJECT_OK
    if os.path.isfile(path):
        info = inspect_fap_defaults(path)
        if not info["valid"]:
            return {"ok": False, "path": path, "error": f"Refusing to rewrite invalid defaults.json: {info['warning']}"}
        with open(path, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        existing = dict(loaded) if isinstance(loaded, dict) else {}
    raw_skills = existing.get("skills")
    skills = [str(s) for s in raw_skills] if isinstance(raw_skills, list) else []
    if enable:
        if "omo-skills" not in skills:
            skills.append("omo-skills")
        existing["skills"] = skills
        if preamble and preamble.strip():
            existing["preamble"] = preamble.strip()
    else:
        kept = [s for s in skills if s != "omo-skills"]
        if kept:
            existing["skills"] = kept
        else:
            existing.pop("skills", None)
    _atomic_write_json(path, existing)
    return {"ok": True, "path": path, "enabled": enable, "skills": existing.get("skills") or []}


def _run_cmd(cmd: List[str], timeout: int = 30, env: Optional[Dict[str, str]] = None) -> Tuple[bool, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=env)
        return proc.returncode == 0, (proc.stdout or proc.stderr).strip() if proc.returncode == 0 else (proc.stderr or proc.stdout).strip()
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)


def status(cwd: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    supported, repo, bin_path = is_supported(), find_omo_skills_repo(), find_omo_skills_bin()
    agent_link = os.path.join(HOME, ".agents", "skills", "omo-skills")
    installed = bool(bin_path and os.path.isfile(os.path.join(agent_link, "SKILL.md")))
    ok_sha, sha = _run_cmd(["git", "-C", repo, "rev-parse", "--short", "HEAD"], timeout=5) if (repo and os.path.isdir(os.path.join(repo, ".git"))) else (False, "")
    return {
        "supported": supported, "installed": installed, "usable": bool(supported and installed),
        "platform_reason": None if supported else PLATFORM_UNSUPPORTED_REASON,
        "repo": repo, "bin": bin_path, "git_head": sha if (ok_sha and sha) else None,
        "project_memory_dir": resolve_project_memory_dir(cwd),
        "skill_links": [
            {"path": p, "exists": os.path.lexists(p), "skill_md": os.path.isfile(os.path.join(p, "SKILL.md"))}
            for p in (agent_link, os.path.join(HOME, ".claude", "skills", "omo-skills"), os.path.join(HOME, ".codex", "skills", "omo-skills"))
        ],
        "fap_defaults": inspect_fap_defaults(), "upstream_repo": DEFAULT_OMO_SKILLS_REPO,
    }


def _run_sh_installer(target_dir: str, uninstall_flag: bool = False) -> Tuple[bool, str]:
    sh_bin, installer = shutil.which("sh"), os.path.join(target_dir, "install.sh")
    if not sh_bin or not os.path.isfile(installer):
        return False, "Missing `sh` binary or install.sh in omo-skills repo."
    cmd = [sh_bin, installer, "--uninstall"] if uninstall_flag else [sh_bin, installer]
    return _run_cmd(cmd, timeout=30, env=omo_paths.extended_env())


def install_or_update(repo_url: str = DEFAULT_OMO_SKILLS_REPO, dest: Optional[str] = None, wire_fap_defaults: bool = True) -> Dict[str, object]:  # noqa: OBJECT_OK
    if not is_supported():
        return {"ok": False, "unsupported_os": True, "error": PLATFORM_UNSUPPORTED_REASON}
    target_dir, git_bin = (os.path.expanduser(dest) if dest else DEFAULT_DEST), shutil.which("git")
    if not git_bin:
        return {"ok": False, "error": "`git` binary not found on PATH."}
    if os.path.isdir(os.path.join(target_dir, ".git")):
        ok_g, g_msg = _run_cmd([git_bin, "-C", target_dir, "pull", "--ff-only"], timeout=120)
        action = "updated"
    elif os.path.exists(target_dir) and os.listdir(target_dir):
        return {"ok": False, "error": f"Destination exists and is not a git repo: {target_dir}"}
    else:
        os.makedirs(os.path.dirname(target_dir), exist_ok=True)
        ok_g, g_msg = _run_cmd([git_bin, "clone", repo_url, target_dir], timeout=180)
        action = "installed"
    if not ok_g:
        return {"ok": False, "action": action, "error": g_msg or "git operation failed"}
    ok_sh, sh_msg = _run_sh_installer(target_dir, uninstall_flag=False)
    if not ok_sh:
        return {"ok": False, "action": action, "error": f"install.sh failed: {sh_msg}"}
    fap_res = sync_fap_defaults(enable=True) if wire_fap_defaults else None
    rep = status()
    return {"ok": bool(rep.get("installed") and (fap_res is None or fap_res.get("ok"))), "action": action, "fap_defaults_sync": fap_res, "status": rep}


def uninstall(dest: Optional[str] = None) -> Dict[str, object]:  # noqa: OBJECT_OK
    if not is_supported():
        return {"ok": False, "unsupported_os": True, "error": PLATFORM_UNSUPPORTED_REASON}
    unwire = sync_fap_defaults(enable=False)
    target_dir = os.path.expanduser(dest) if dest else (find_omo_skills_repo() or DEFAULT_DEST)
    sh_ok, sh_msg = _run_sh_installer(target_dir, uninstall_flag=True) if os.path.isdir(target_dir) else (True, "not cloned")
    return {"ok": bool(unwire.get("ok") and sh_ok), "fap_defaults_sync": unwire, "uninstall_detail": sh_msg}


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Manage `sisyphuslabs/omo-skills` POSIX handover bridge.")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("status").add_argument("--cwd", default=None)
    for name in ("install", "update"):
        p = sub.add_parser(name)
        p.add_argument("--repo", default=DEFAULT_OMO_SKILLS_REPO)
        p.add_argument("--dest", default=None)
        p.add_argument("--no-fap-defaults", action="store_true")
    p_sy = sub.add_parser("sync")
    p_sy.add_argument("--cwd", default=None)
    p_sy.add_argument("--dest", default=None)
    sub.add_parser("uninstall").add_argument("--dest", default=None)
    args = parser.parse_args(list(argv) if argv is not None else None)
    cmd = args.cmd or "status"
    cwd_arg = getattr(args, "cwd", None)
    if cmd == "status":
        print(json.dumps(status(cwd=cwd_arg), indent=2, ensure_ascii=False))
        return 0
    if cmd in ("install", "update"):
        res = install_or_update(repo_url=args.repo, dest=args.dest, wire_fap_defaults=not args.no_fap_defaults)
    elif cmd == "sync" and not is_supported():
        res = {"ok": False, "unsupported_os": True, "error": PLATFORM_UNSUPPORTED_REASON}
    elif cmd == "sync":
        repo = os.path.expanduser(args.dest) if args.dest else find_omo_skills_repo()
        sh_ok, sh_err = _run_sh_installer(repo, uninstall_flag=False) if (repo and os.path.isfile(os.path.join(repo, "install.sh"))) else (True, "")
        fap_res, st = (sync_fap_defaults(enable=True) if sh_ok else {"ok": False, "error": sh_err}), status(cwd=cwd_arg)
        env = omo_paths.extended_env()
        if st.get("project_memory_dir"):
            env["OMO_MEMORY_DIR"] = str(st["project_memory_dir"])
        ok_w, w_out = _run_cmd([str(st["bin"]), "where"], timeout=5, env=env) if (sh_ok and st.get("bin")) else (False, "")
        res = {"ok": bool(sh_ok and fap_res.get("ok") and st.get("installed")), "fap_defaults_sync": fap_res, "where": w_out if ok_w else None, "status": st}
    else:
        res = uninstall(dest=args.dest)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
