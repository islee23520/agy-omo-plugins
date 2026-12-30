#!/usr/bin/env python3
"""Generic runtime discovery of local/external MCP capabilities for PreInvocation hooks.

Discovers user-configured external MCP servers and optional local routing rules
(`~/.omo/capability-routing.json`) strictly at runtime from the local machine —
never hardcoding private repositories, server names, or proprietary integrations
inside the public plugin.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Dict, Final, Iterable, List, Optional, Sequence, Set, Tuple

_SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import omo_config  # noqa: E402
import omo_paths  # noqa: E402

BUILTIN_SERVER_PREFIXES: Final[Tuple[str, ...]] = ("omo-native_", "omo-bundle_")
TRIVIAL_ACK_RE: Final[re.Pattern[str]] = re.compile(
    r"^(?:ok|okay|yes|yep|y|no|nope|n|sure|go|proceed|continue|thanks|thx|ㅇㅇ|ㅇ|네|예|응|좋아|고|진행)[.!?\s]*$",
    re.IGNORECASE,
)

ROLE_TOOL_PATTERNS: Final[Tuple[Tuple[str, re.Pattern[str]], ...]] = (
    ("skill_catalog", re.compile(r"^(?:search|load|list|get|find|read)_skills?(?:_file)?$", re.IGNORECASE)),
    ("knowledge_base", re.compile(r"^(?:kb_(?:search|grep|read|rules|list_projects|status)|(?:auto)?rag_(?:search|query|read)|(?:search|query)_(?:docs|knowledge))$", re.IGNORECASE)),
    ("design_audit", re.compile(r"(?:auto_rubric|rubric|audit_states|check_code|eval_judge|eval_epoch|design_audit|visual_audit)", re.IGNORECASE)),
    ("image_gen", re.compile(r"^(?:generate|edit|create)_image$|^list_image_models$", re.IGNORECASE)),
    ("secrets_vault", re.compile(r"^(?:secret_(?:get|list|set|status)|op_item_(?:get|list|create|edit)|op_vaults|vault_(?:get|list))$", re.IGNORECASE)),
    ("external_memory", re.compile(r"^memory_(?:recall|retain|reflect)$", re.IGNORECASE)),
)

CONTEXT_PATTERNS: Final[Dict[str, re.Pattern[str]]] = {
    "ui_design": re.compile(r"(?:\b(?:ui|ux|frontend|dashboard|visual(?:ize|ization)?|html|css|svg|chart|diagram|deck|slide|brand|layout|design|mockup|wireframe)\b|디자인|화면|대시보드|시각화|프론트엔드|차트|레이아웃|브랜드)", re.IGNORECASE),
    "docs_kb": re.compile(r"(?:\b(?:spec|architecture|runbook|policy|announcement|proposal|official|compliance|guide|decision|research|audit|doc(?:ument|s)?)\b|문서|공고|공문|신청서|정책|가이드|런북|아키텍처|명세|조사|규정)", re.IGNORECASE),
    "secrets": re.compile(r"(?:\b(?:secret|token|api[_\s-]?key|credential|1password|vault|password)\b|시크릿|토큰|인증키|자격증명|비밀번호)", re.IGNORECASE),
    "image": re.compile(r"(?:\b(?:image|illustration|icon|banner|poster|thumbnail|logo|photo)\b|이미지|일러스트|배너|아이콘|포스터|썸네일|로고)", re.IGNORECASE),
}

ROLE_ADVICE: Final[Dict[str, str]] = {
    "skill_catalog": "Query local skill-catalog MCP before selecting tools or starting work so task-specific workflows/rules are loaded first.",
    "knowledge_base": "Search local knowledge-base/AutoRAG MCP for authoritative specs, runbooks, announcements, and prior decisions before acting.",
    "design_audit": "Use local design/visual-audit MCP to lock rubrics, run code checks, and audit rendered UI states before finishing.",
    "secrets_vault": "Retrieve or store credentials via local secrets/vault MCP instead of plaintext files or desktop GUI prompts.",
    "image_gen": "Use local image-generation MCP when creating or editing visual assets.",
}


def _read_json_dict(path: str) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    if not path or os.path.islink(path) or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            raw = fh.read().strip()
        loaded = json.loads(raw) if raw else None
        return loaded if isinstance(loaded, dict) else None
    except (OSError, ValueError, RecursionError):
        return None


def _mcp_schema_dir(home: Optional[str] = None) -> str:
    override = os.environ.get("AGY_MCP_SCHEMA_DIR", "").strip()
    if override and not home:
        return os.path.abspath(os.path.expanduser(override))
    base = os.path.abspath(os.path.expanduser(home)) if home else os.path.expanduser("~")
    return os.path.join(base, ".gemini", "antigravity-cli", "mcp")


def _routing_config_path(home: Optional[str] = None) -> str:
    override = os.environ.get("AGY_CAPABILITY_ROUTING_PATH", "").strip()
    if override and not home:
        return os.path.abspath(os.path.expanduser(override))
    base = os.path.join(os.path.abspath(os.path.expanduser(home)), ".omo") if home else omo_paths.omo_home()
    return os.path.join(base, "capability-routing.json")


def _configured_mcp_status(home: Optional[str] = None, cwd: Optional[str] = None) -> Tuple[Set[str], Set[str]]:
    """Return `(enabled_servers, disabled_servers)` from local Antigravity MCP configs."""
    base = os.path.abspath(os.path.expanduser(home)) if home else os.path.expanduser("~")
    cands = [
        os.path.join(base, ".gemini", "config", "mcp_config.json"),
        os.path.join(base, ".gemini", "antigravity-cli", "mcp_config.json"),
    ]
    if cwd:
        cands.append(os.path.join(os.path.abspath(cwd), ".gemini", "mcp_config.json"))
    enabled: Set[str] = set()
    disabled: Set[str] = set()
    for cfg_path in cands:
        data = _read_json_dict(cfg_path)
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers, dict):
            continue
        for name, spec in servers.items():
            sname = str(name or "").strip()
            if not sname or sname.startswith(BUILTIN_SERVER_PREFIXES):
                continue
            if isinstance(spec, dict) and spec.get("disabled") is True:
                disabled.add(sname); enabled.discard(sname)
            else:
                enabled.add(sname); disabled.discard(sname)
    return enabled, disabled


def _classify_tools(tools: Iterable[str]) -> List[str]:
    roles: List[str] = []
    tlist = [str(t) for t in tools if isinstance(t, str) and t]
    for role, pat in ROLE_TOOL_PATTERNS:
        if any(pat.search(t) for t in tlist):
            roles.append(role)
    return roles


def discover_external_capabilities(
    home: Optional[str] = None,
    cwd: Optional[str] = None,
    mcp_dir: Optional[str] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Discover local external MCP servers and classify them by generic functional roles."""
    sdir = os.path.abspath(os.path.expanduser(mcp_dir)) if mcp_dir else _mcp_schema_dir(home=home)
    enabled_cfg, disabled_cfg = _configured_mcp_status(home=home, cwd=cwd)
    servers: Dict[str, Dict[str, object]] = {}  # noqa: OBJECT_OK
    if os.path.isdir(sdir) and not os.path.islink(sdir):
        try:
            entries = sorted(os.listdir(sdir))
        except OSError:
            entries = []
        for entry in entries:
            if not entry or entry.startswith(BUILTIN_SERVER_PREFIXES) or entry in disabled_cfg:
                continue
            epath = os.path.join(sdir, entry)
            if os.path.islink(epath) or not os.path.isdir(epath):
                continue
            try:
                tools = sorted(os.path.splitext(f)[0] for f in os.listdir(epath) if f.endswith(".json") and not os.path.islink(os.path.join(epath, f)))
            except OSError:
                tools = []
            if not tools:
                continue
            roles = _classify_tools(tools)
            servers[entry] = {"name": entry, "tools": tools, "roles": roles or ["external_tool"], "configured": entry in enabled_cfg}
    by_role: Dict[str, List[Dict[str, object]]] = {}  # noqa: OBJECT_OK
    for info in servers.values():
        for role in (info.get("roles") or []):
            by_role.setdefault(str(role), []).append(info)
    return {"schema_dir": sdir, "servers": servers, "by_role": by_role}


def load_local_routing_rules(home: Optional[str] = None, path: Optional[str] = None) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    """Load optional git-untracked user routing rules from `~/.omo/capability-routing.json`."""
    rpath = os.path.abspath(os.path.expanduser(path)) if path else _routing_config_path(home=home)
    data = _read_json_dict(rpath)
    rules = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(rules, list):
        return []
    out: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    for idx, item in enumerate(rules[:32]):
        if not isinstance(item, dict):
            continue
        advice = str(item.get("advice") or "").strip()
        kws = [str(k).strip().lower() for k in (item.get("match_keywords") or []) if isinstance(k, str) and str(k).strip()]
        srvs = [str(s).strip() for s in (item.get("servers") or []) if isinstance(s, str) and str(s).strip()]
        if advice and (kws or srvs):
            out.append({"id": str(item.get("id") or f"rule-{idx}"), "match_keywords": kws, "servers": srvs, "advice": advice[:240]})
    return out


def _format_role_line(role: str, entries: Sequence[Dict[str, object]]) -> str:  # noqa: OBJECT_OK
    pat = next((p for r, p in ROLE_TOOL_PATTERNS if r == role), None)
    parts: List[str] = []
    for ent in entries[:3]:
        raw_tools = [str(t) for t in (ent.get("tools") or [])]
        ordered = sorted(raw_tools, key=lambda t: (0 if (pat and pat.search(t)) else 1, 0 if ("search" in t or "read" in t or "load" in t or "get" in t) else 1, t))[:4]
        parts.append(f"`{ent['name']}` ({', '.join(ordered)})" if ordered else f"`{ent['name']}`")
    return f"- `{role}` [{'; '.join(parts)}]: {ROLE_ADVICE.get(role, 'Consult when relevant.')}"


def _detect_domains(prompt: str) -> List[str]:
    return [dom for dom, pat in CONTEXT_PATTERNS.items() if pat.search(prompt)]


def format_pre_decision_advisory(
    prompt: str,
    state: Dict[str, object],  # noqa: OBJECT_OK
    cwd: Optional[str] = None,
    compacted: bool = False,
    home: Optional[str] = None,
    mcp_dir: Optional[str] = None,
) -> Optional[str]:
    """Emit a compact, deduplicated pre-decision hint for runtime-discovered local MCPs."""
    if compacted:
        state["runtimeCapAdvised"] = []
    text = (prompt or "").strip()
    if not text or len(text) < 6 or TRIVIAL_ACK_RE.match(text):
        return None
    if omo_config.is_hook_disabled("runtime-capabilities", cwd=cwd):
        return None
    disc = discover_external_capabilities(home=home, cwd=cwd, mcp_dir=mcp_dir)
    by_role = disc.get("by_role") if isinstance(disc.get("by_role"), dict) else {}
    servers = disc.get("servers") if isinstance(disc.get("servers"), dict) else {}
    rules = load_local_routing_rules(home=home)
    if not servers and not rules:
        return None

    advised = {str(x) for x in (state.get("runtimeCapAdvised") or []) if isinstance(x, str)}
    domains = _detect_domains(text)
    lines: List[str] = []
    newly_advised: List[str] = []

    if "base" not in advised and (by_role.get("skill_catalog") or by_role.get("knowledge_base")):
        for role in ("skill_catalog", "knowledge_base"):
            if by_role.get(role):
                lines.append(_format_role_line(role, by_role[role]))
        newly_advised.append("base")

    domain_roles = (("ui_design", "design_audit"), ("docs_kb", "knowledge_base"), ("secrets", "secrets_vault"), ("image", "image_gen"))
    for dom, role in domain_roles:
        if dom in domains and dom not in advised and by_role.get(role):
            if not (role == "knowledge_base" and "base" in newly_advised):
                lines.append(_format_role_line(role, by_role[role]))
            newly_advised.append(dom)

    low = text.lower()
    for rule in rules:
        rkey = f"rule:{rule['id']}"
        if rkey in advised:
            continue
        kws = rule.get("match_keywords") or []
        req_srvs = rule.get("servers") or []
        if req_srvs and not any(s in servers for s in req_srvs):
            continue
        if not kws or any(k in low for k in kws):
            srv_tag = f" [{', '.join(f'`{s}`' for s in req_srvs)}]" if req_srvs else ""
            lines.append(f"- `local-rule:{rule['id']}`{srv_tag}: {rule['advice']}")
            newly_advised.append(rkey)

    if not lines:
        return None
    advised.update(newly_advised)
    state["runtimeCapAdvised"] = sorted(advised)
    return "[omo-native runtime-capabilities] Before selecting tools or starting this task, consult relevant runtime-discovered local MCP capabilities:\n" + "\n".join(lines)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint for `agy-omo capabilities [status|route --prompt "..."]`."""
    parser = argparse.ArgumentParser(prog="agy-omo capabilities", description="Inspect runtime-discovered local external MCP capabilities.")
    parser.add_argument("action", nargs="?", default="status", choices=("status", "route"))
    parser.add_argument("--prompt", default="", help="Sample prompt for `route` simulation.")
    parser.add_argument("--cwd", default=os.getcwd())
    parser.add_argument("--home", default=None)
    args = parser.parse_args(argv)
    if args.action == "route":
        st: Dict[str, object] = {}  # noqa: OBJECT_OK
        adv = format_pre_decision_advisory(args.prompt, st, cwd=args.cwd, home=args.home)
        print(json.dumps({"ok": True, "domains": _detect_domains(args.prompt), "advisory": adv}, indent=2, ensure_ascii=False))
        return 0
    disc = discover_external_capabilities(home=args.home, cwd=args.cwd)
    rules = load_local_routing_rules(home=args.home)
    summary = {
        "ok": True,
        "schema_dir": disc["schema_dir"],
        "server_count": len(disc["servers"]),
        "roles": {r: [e["name"] for e in ents] for r, ents in disc["by_role"].items()},
        "local_rules_count": len(rules),
        "routing_config_path": _routing_config_path(home=args.home),
    }
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
