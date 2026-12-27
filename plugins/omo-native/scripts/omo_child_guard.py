#!/usr/bin/env python3
"""Mechanical containment guard and cross-OS launcher for isolated `omo` (Senpi) `hc` child lanes."""
from __future__ import annotations

import argparse
import os
import signal
import subprocess
import sys
from typing import Dict, Final, Iterable, List, Mapping, Optional, Sequence, Tuple

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

import agy_omo_config  # noqa: E402
import harness_probe  # noqa: E402
import harness_registry as hr  # noqa: E402
import hook_state  # noqa: E402
import omo_model_policy as mp  # noqa: E402

TOS_BLOCKED_OMO_SKILLS: Final[Tuple[str, ...]] = ("ultimate-browsing", "ultimate-browser")
LEDGER_CONTENDING_SKILLS: Final[Tuple[str, ...]] = ("ulw-plan", "ulw-execute", "ulw-loop", "ultrawork")
BLOCKED_OMO_SKILLS: Final[Tuple[str, ...]] = TOS_BLOCKED_OMO_SKILLS
BLOCKED_OMO_TOOLS: Final[Tuple[str, ...]] = ("schedule_prompt",)
READ_ONLY_OMO_TOOLS: Final[str] = "read,grep,find,ls"
MAX_CHILD_DEPTH: Final[int] = 1
_HARNESS_TO_PROVIDERS: Final[Dict[str, Tuple[str, ...]]] = {
    "claude": ("anthropic-subscription", "anthropic", "anthropic-api", "claude-code"),
    "codex": ("chatgpt-subscription", "openai"),
    "agy": ("google", "google-vertex"),
}
_DEFAULT_SAFE_PROVIDERS: Final[Tuple[str, ...]] = (
    "chatgpt-subscription", "openai", "anthropic-subscription", "anthropic", "anthropic-api", "google", "google-vertex",
)


class OmoContainmentError(RuntimeError):
    """Raised when mechanical containment invariants for a child `omo` lane cannot be guaranteed."""


def check_recursion_depth(env: Mapping[str, str], max_depth: int = MAX_CHILD_DEPTH) -> int:
    """Validate `AGY_CHILD_DEPTH` is strictly below `max_depth`, failing closed on recursion."""
    raw = str(env.get("AGY_CHILD_DEPTH") or "0").strip()
    try:
        depth = max(0, int(raw))
    except ValueError:
        depth = max_depth
    if depth >= max_depth:
        raise OmoContainmentError(f"Refusing recursive omo child launch at AGY_CHILD_DEPTH={depth} (max={max_depth}).")
    return depth


def effective_allowed_providers(
    cwd: Optional[str] = None,
    disabled_harnesses: Optional[Iterable[str]] = None,
    host_allowed: Optional[Sequence[str]] = None,
) -> List[str]:
    """Compute allowed providers honoring host `task.allowedProviders` minus `disabled_harnesses`."""
    dis = {
        str(x).strip().lower()
        for x in (agy_omo_config.get_disabled_harnesses(cwd=cwd) if disabled_harnesses is None else disabled_harnesses)
        if isinstance(x, str) and str(x).strip()
    }
    if "omo" in dis:
        raise OmoContainmentError("`omo` harness is disabled in `agy-omo.jsonc` (`cross_harness.disabled_harnesses`).")
    banned = {p for h in dis for p in _HARNESS_TO_PROVIDERS.get(h, ())}
    base_raw = list(host_allowed) if host_allowed is not None else (mp.get_allowed_providers(cwd=cwd) or list(_DEFAULT_SAFE_PROVIDERS))
    allowed = [str(p).strip() for p in base_raw if isinstance(p, str) and str(p).strip() and str(p).strip().lower() not in banned]
    if not allowed:
        raise OmoContainmentError("No allowed providers remain for isolated `omo` child after applying `disabled_harnesses`.")
    return allowed


def build_isolated_omo_config(
    cwd: Optional[str] = None,
    disabled_harnesses: Optional[Iterable[str]] = None,
    host_allowed: Optional[Sequence[str]] = None,
    block_ulw: bool = False,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Build mechanically contained `omo.jsonc` payload (memfs off, ToS skills off, providers pinned)."""
    allowed = effective_allowed_providers(cwd=cwd, disabled_harnesses=disabled_harnesses, host_allowed=host_allowed)
    disabled_skills = list(TOS_BLOCKED_OMO_SKILLS) + (list(LEDGER_CONTENDING_SKILLS) if block_ulw else [])
    return {
        "memory": {"enabled": False},
        "telemetry": {"enabled": False},
        "disabled_skills": disabled_skills,
        "task": {"allowedProviders": allowed},
    }


def _link_runtime_dir(src: str, dst: str) -> None:
    if os.path.lexists(dst) or not os.path.isdir(src):
        return
    try:
        os.symlink(src, dst, target_is_directory=True)
    except OSError as exc:
        sys.stderr.write(f"omo_child_guard runtime link skipped ({os.path.basename(dst)}): {exc}\n")


def _install_safe_web_reader_skill(target_home: str) -> None:
    plugin_root = os.path.dirname(SCRIPT_DIR)
    src = os.path.join(plugin_root, "skills", "web-reader", "SKILL.md")
    if not os.path.isfile(src):
        return
    dst = os.path.join(target_home, "skills", "web-reader", "SKILL.md")
    try:
        with open(src, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read()
        hook_state.atomic_write_text(dst, content)
    except OSError as exc:
        sys.stderr.write(f"omo_child_guard web-reader mount skipped: {exc}\n")


def prepare_isolated_omo_home(
    base_dir: Optional[str] = None,
    cwd: Optional[str] = None,
    home: Optional[str] = None,
    disabled_harnesses: Optional[Iterable[str]] = None,
    host_allowed: Optional[Sequence[str]] = None,
    block_ulw: bool = False,
) -> str:
    """Create or refresh isolated `OMO_HOME` containing only contained `omo.jsonc` (zero credential copy)."""
    user_home = home or os.path.expanduser("~")
    target = os.path.abspath(base_dir) if base_dir else os.path.join(user_home, ".omo", "cache", "omo-child-home")
    os.makedirs(target, exist_ok=True)
    if os.name != "nt":
        for sub in ("binary-runtime", "engines"):
            _link_runtime_dir(os.path.join(user_home, ".omo", sub), os.path.join(target, sub))
    cfg = build_isolated_omo_config(cwd=cwd, disabled_harnesses=disabled_harnesses, host_allowed=host_allowed, block_ulw=block_ulw)
    hook_state.atomic_write_json(os.path.join(target, "omo.jsonc"), cfg)
    _install_safe_web_reader_skill(target)
    return target


def build_isolated_omo_env(
    env: Mapping[str, str],
    isolated_home: str,
    *,
    home: Optional[str] = None,
    max_depth: int = MAX_CHILD_DEPTH,
) -> Dict[str, str]:
    """Scrub `PI_*`/`SENPI_*`/`OMO_*` (preventing exit 78) and pin isolated `OMO_HOME` + existing agent auth dir."""
    check_recursion_depth(env, max_depth=max_depth)
    out = hr.scrub_child_env(env, "omo")
    user_home = home or os.path.expanduser("~")
    out["OMO_HOME"] = os.path.abspath(isolated_home)
    out["OMO_CODING_AGENT_DIR"] = os.path.join(user_home, ".omo", "agent")
    return out


def verify_omo_containment_support(omo_bin: str, env: Optional[Mapping[str, str]] = None) -> bool:
    """Verify installed `omo` CLI accepts `--no-session` and `--exclude-tools schedule_prompt` cleanly."""
    cmd = [omo_bin, "--no-session", "--exclude-tools", ",".join(BLOCKED_OMO_TOOLS), "--version"]
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0
        proc = subprocess.run(
            cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=8, env=dict(env) if env is not None else harness_probe._extended_env(), creationflags=flags,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def build_isolated_omo_argv(
    omo_bin: str,
    *,
    read_only: bool = False,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    extra_args: Sequence[str] = (),
) -> List[str]:
    """Build mechanically contained `omo` argv with `--no-session` and `--exclude-tools schedule_prompt`."""
    cmd = [omo_bin, "--no-session", "--exclude-tools", ",".join(BLOCKED_OMO_TOOLS)]
    if read_only:
        cmd.extend(["--tools", READ_ONLY_OMO_TOOLS])
    if model:
        cmd.extend(["--model", model])
    if effort:
        cmd.extend(["--thinking", effort])
    cmd.extend(extra_args)
    return cmd


def _kill_win_tree(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    try:
        ctrl_break = getattr(signal, "CTRL_BREAK_EVENT", None)
        if ctrl_break is not None:
            proc.send_signal(ctrl_break)
        proc.wait(timeout=2.0)
        return
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        sys.stderr.write(f"omo_child_guard ctrl_break warning: {exc}\n")
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL, capture_output=True, timeout=5, creationflags=flags)
    except (OSError, subprocess.SubprocessError) as exc:
        sys.stderr.write(f"omo_child_guard taskkill warning: {exc}\n")


def launch_isolated_omo(
    *,
    read_only: bool = False,
    model: Optional[str] = None,
    effort: Optional[str] = None,
    cwd: Optional[str] = None,
    extra_args: Sequence[str] = (),
    base_dir: Optional[str] = None,
    block_ulw: bool = False,
) -> int:
    """Validate all 6 containment invariants and launch isolated `omo` (POSIX `execvpe` / Windows process group)."""
    omo_bin = harness_probe.find_binary("omo")
    if not omo_bin:
        raise OmoContainmentError("`omo` CLI binary not found on PATH.")
    env = harness_probe._extended_env()
    iso_home = prepare_isolated_omo_home(base_dir=base_dir, cwd=cwd or os.getcwd(), block_ulw=block_ulw)
    child_env = build_isolated_omo_env(env, iso_home)
    if not verify_omo_containment_support(omo_bin, env=child_env):
        raise OmoContainmentError("Installed `omo` binary failed containment flag verification (`--no-session --exclude-tools`).")
    argv = build_isolated_omo_argv(omo_bin, read_only=read_only, model=model, effort=effort, extra_args=extra_args)
    if os.name != "nt":
        os.execvpe(omo_bin, argv, child_env)
    proc = subprocess.Popen(argv, cwd=cwd or os.getcwd(), env=child_env, creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    done = False
    try:
        rc = proc.wait()
        done = True
        return int(rc)
    finally:
        if not done:
            _kill_win_tree(proc)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint invoked by `agy-omo omo-isolated` and `templates/herdr-core/omo-isolated.md`."""
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if raw_args and raw_args[0] == "launch":
        raw_args = raw_args[1:]
    parser = argparse.ArgumentParser(description="Launch mechanically isolated OmO/Senpi child lane.")
    parser.add_argument("--read-only", action="store_true")
    parser.add_argument("--no-ulw", action="store_true")
    parser.add_argument("--model", default=None)
    parser.add_argument("--effort", default=None)
    parser.add_argument("--cwd", default=None)
    parser.add_argument("--isolated-home", default=None)
    args, extra = parser.parse_known_args(raw_args)
    try:
        return launch_isolated_omo(
            read_only=args.read_only, model=args.model, effort=args.effort,
            cwd=args.cwd, extra_args=extra, base_dir=args.isolated_home, block_ulw=args.no_ulw,
        )
    except OmoContainmentError as exc:
        sys.stderr.write(f"[omo-child-guard] BLOCKED: {exc}\n")
        return 2


if __name__ == "__main__":
    sys.exit(main())
