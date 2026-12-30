#!/usr/bin/env python3
"""Generic runtime discovery of local/external MCP capabilities for PreInvocation hooks.

Discovers active user-configured external MCP servers and optional local routing rules
(`~/.omo/capability-routing.json`) strictly at runtime from the local machine —
never hardcoding private repositories, server names, or proprietary integrations
inside the public plugin.
"""
from __future__ import annotations

import argparse, json, os, re, sys  # noqa: E401
from typing import Dict, Final, List, Optional, Sequence, Set, Tuple

_SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path: sys.path.insert(0, _SCRIPT_DIR)

import omo_config  # noqa: E402
import omo_paths  # noqa: E402

BUILTIN_SERVER_PREFIXES: Final[Tuple[str, ...]] = ("omo-native_", "omo-bundle_")
BUILTIN_PLUGIN_DIRS: Final[frozenset[str]] = frozenset({"omo-native", "omo-bundle"})
TRIVIAL_ACK_RE: Final[re.Pattern[str]] = re.compile(r"^(?:ok|okay|yes|yep|y|no|nope|n|sure|go|proceed|continue|thanks|thx|ㅇㅇ|ㅇ|네|예|응|좋아|고|진행)[.!?\s]*$", re.IGNORECASE)

ROLE_TOOL_PATTERNS: Final[Tuple[Tuple[str, re.Pattern[str]], ...]] = (
    ("skill_catalog", re.compile(r"(?:^(?:search|load|list|get|find|read)_[a-z0-9_]*skills?(?:_[a-z0-9_]+)?$|skills?_(?:search|load|list|get|find|read))", re.IGNORECASE)),
    ("knowledge_base", re.compile(r"(?:^kb_[a-z0-9_]+$|(?:^|_)rag_[a-z0-9_]+$|(?:search|query|read)_(?:docs?|knowledge)|(?:docs?|knowledge)_(?:search|query|read))", re.IGNORECASE)),
    ("design_audit", re.compile(r"(?:rubric|design_audit|visual_audit|ui_audit|a11y_audit|layout_check|style_lint)", re.IGNORECASE)),
    ("image_gen", re.compile(r"(?:^(?:generate|edit|create)_image$|^list_image_models$|image_gen)", re.IGNORECASE)),
    ("secrets_vault", re.compile(r"(?:secret|vault|credential|keychain)", re.IGNORECASE)),
    ("external_memory", re.compile(r"(?:^memory_(?:recall|retain|reflect|search|store)$)", re.IGNORECASE)),
)
ROLE_DESC_PATTERNS: Final[Tuple[Tuple[str, re.Pattern[str]], ...]] = (
    ("skill_catalog", re.compile(r"\b(?:skill\s+(?:catalog|registry|index|file)|search\s+skills?|load\s+(?:a\s+)?skill)\b", re.IGNORECASE)),
    ("knowledge_base", re.compile(r"\b(?:knowledge\s+base|autorag|search\s+(?:project\s+)?documents?|runbook\s+search|document\s+retrieval)\b", re.IGNORECASE)),
    ("design_audit", re.compile(r"\b(?:design\s+rubric|visual\s+audit|ui\s+audit|audit\s+(?:ui|rendered)\s+states?|layout\s+audit)\b", re.IGNORECASE)),
    ("image_gen", re.compile(r"\b(?:generate\s+(?:an?\s+)?image|edit\s+(?:an?\s+)?image|image\s+generation)\b", re.IGNORECASE)),
    ("secrets_vault", re.compile(r"\b(?:secret\s+vault|retrieve\s+secrets?|manage\s+secrets?|credential\s+store)\b", re.IGNORECASE)),
    ("external_memory", re.compile(r"\b(?:recall\s+memor\w*|retain\s+memor\w*|persistent\s+memory)\b", re.IGNORECASE)),
)
CONTEXT_PATTERNS: Final[Dict[str, re.Pattern[str]]] = {
    "ui_design": re.compile(r"(?:\b(?:ui|ux|frontend|dashboard|visual(?:ize|ization)?|html|css|svg|chart|diagram|deck|slide|brand|layout|design|redesign|polish|mockup|wireframe)\b|디자인|리디자인|화면|대시보드|시각화|프론트엔드|차트|레이아웃|브랜드|예쁘게|다듬)", re.IGNORECASE),
    "docs_kb": re.compile(r"(?:\b(?:spec|architecture|runbook|policy|announcement|proposal|official|compliance|submission|guide|decision|research|audit|doc(?:ument|s)?)\b|문서|공고|공문|신청서|제출|반려|양식|인증|허가|정책|가이드|런북|아키텍처|명세|조사|규정)", re.IGNORECASE),
    "secrets": re.compile(r"(?:\b(?:secret|token|api[_\s-]?key|credential|vault|password)\b|시크릿|토큰|인증키|자격증명|비밀번호)", re.IGNORECASE),
    "image": re.compile(r"(?:\b(?:image|illustration|icon|banner|poster|thumbnail|logo|photo)\b|이미지|일러스트|배너|아이콘|포스터|썸네일|로고)", re.IGNORECASE),
}
ROLE_ADVICE: Final[Dict[str, str]] = {
    "skill_catalog": "Query local skill-catalog MCP before selecting tools or starting work so task-specific workflows/rules are loaded first.",
    "knowledge_base": "Search local knowledge-base/AutoRAG MCP for authoritative specs, runbooks, announcements, and prior decisions before acting.",
    "design_audit": "Use local design/visual-audit MCP to lock rubrics, run code checks, and audit rendered UI states before finishing.",
    "secrets_vault": "Retrieve or store credentials via local secrets/vault MCP instead of plaintext files or desktop GUI prompts.",
    "image_gen": "Use local image-generation MCP when creating or editing visual assets.",
}


def _has_symlink_within(root: str, target: str) -> bool:
    """Return True if `target` or any ancestor below `root` is a symlink or escapes `root`."""
    cur, stop = os.path.abspath(target), os.path.abspath(root)
    try:
        if os.path.commonpath([stop, cur]) != stop: return True
    except ValueError: return True
    while True:
        if os.path.islink(cur): return True
        if cur == stop: return False
        parent = os.path.dirname(cur)
        if parent == cur: return False
        cur = parent


def _read_json_dict(path: str, root: Optional[str] = None) -> Optional[Dict[str, object]]:  # noqa: OBJECT_OK
    if not path or os.path.islink(path) or (root and _has_symlink_within(root, path)) or not os.path.isfile(path): return None
    try:
        with open(path, "r", encoding="utf-8-sig") as fh: raw = fh.read().strip()
        loaded = json.loads(raw) if raw else None
        return loaded if isinstance(loaded, dict) else None
    except (OSError, ValueError, RecursionError): return None


def _mcp_schema_dir(home: Optional[str] = None) -> str:
    override = os.environ.get("AGY_MCP_SCHEMA_DIR", "").strip()
    if override and not home: return os.path.abspath(os.path.expanduser(override))
    return os.path.join(os.path.abspath(os.path.expanduser(home)) if home else os.path.expanduser("~"), ".gemini", "antigravity-cli", "mcp")


def _routing_config_path(home: Optional[str] = None) -> str:
    override = os.environ.get("AGY_CAPABILITY_ROUTING_PATH", "").strip()
    if override and not home: return os.path.abspath(os.path.expanduser(override))
    base = os.path.join(os.path.abspath(os.path.expanduser(home)), ".omo") if home else omo_paths.omo_home()
    return os.path.join(base, "capability-routing.json")


def _configured_mcp_status(home: Optional[str] = None, cwd: Optional[str] = None) -> Tuple[Set[str], Set[str]]:
    """Return `(enabled_servers, disabled_servers)` in ascending precedence: plugins < global < CLI < project."""
    base = os.path.abspath(os.path.expanduser(home)) if home else os.path.expanduser("~")
    cands: List[Tuple[str, str, str]] = []
    pdir = os.path.join(base, ".gemini", "config", "plugins")
    if os.path.isdir(pdir) and not _has_symlink_within(base, pdir):
        try:
            for plug in sorted(os.listdir(pdir)):
                plug_dir = os.path.join(pdir, plug)
                if plug and plug not in BUILTIN_PLUGIN_DIRS and not os.path.islink(plug_dir) and os.path.isdir(plug_dir):
                    cands.append((f"{plug}_", os.path.join(plug_dir, "mcp_config.json"), base))
        except OSError: pass
    cands.extend([("", os.path.join(base, ".gemini", "config", "mcp_config.json"), base), ("", os.path.join(base, ".gemini", "antigravity-cli", "mcp_config.json"), base)])
    if cwd:
        croot = os.path.abspath(cwd)
        cands.append(("", os.path.join(croot, ".gemini", "mcp_config.json"), croot))
    enabled, disabled = set(), set()
    for prefix, cfg_path, root in cands:
        data = _read_json_dict(cfg_path, root=root)
        servers = data.get("mcpServers") if isinstance(data, dict) else None
        if not isinstance(servers, dict): continue
        for name, spec in servers.items():
            raw_name = str(name or "").strip()
            sname = f"{prefix}{raw_name}" if raw_name else ""
            if not sname or sname.startswith(BUILTIN_SERVER_PREFIXES) or not isinstance(spec, dict): continue
            if spec.get("disabled") is True: disabled.add(sname); enabled.discard(sname)
            else: enabled.add(sname); disabled.discard(sname)
    return enabled, disabled


def _inspect_server_dir(epath: str) -> Tuple[List[str], List[str]]:
    """Read tool names and bounded descriptions from an MCP schema cache directory."""
    try: files = sorted(f for f in os.listdir(epath) if f.endswith(".json") and not os.path.islink(os.path.join(epath, f)))[:32]
    except OSError: return [], []
    tools, descs = [], []
    for fn in files:
        tools.append(os.path.splitext(fn)[0])
        doc = _read_json_dict(os.path.join(epath, fn))
        desc = str(doc.get("description") or "").strip()[:400] if isinstance(doc, dict) else ""
        if desc: descs.append(desc)
    return tools, descs


def _classify_server(tools: Sequence[str], descs: Sequence[str]) -> List[str]:
    roles = [role for role, pat in ROLE_TOOL_PATTERNS if any(pat.search(t) for t in tools)]
    for role, pat in ROLE_DESC_PATTERNS:
        if role not in roles and any(pat.search(d) for d in descs): roles.append(role)
    return roles


def discover_external_capabilities(
    home: Optional[str] = None, cwd: Optional[str] = None, mcp_dir: Optional[str] = None,
) -> Dict[str, object]:  # noqa: OBJECT_OK
    """Fail-closed discovery: only active configured external MCPs enter `servers`; unconfigured caches go to `stale_external_caches`."""
    base = os.path.abspath(os.path.expanduser(home)) if home else os.path.expanduser("~")
    sdir = os.path.abspath(os.path.expanduser(mcp_dir)) if mcp_dir else _mcp_schema_dir(home=home)
    enabled_cfg, disabled_cfg = _configured_mcp_status(home=home, cwd=cwd)
    servers: Dict[str, Dict[str, object]] = {}  # noqa: OBJECT_OK
    stale_caches: List[str] = []
    sdir_ok = os.path.isdir(sdir) and not os.path.islink(sdir) and not os.path.islink(os.path.dirname(sdir))
    if sdir_ok:
        try: sdir_in_base = os.path.commonpath([base, sdir]) == base
        except ValueError: sdir_in_base = False
        if sdir_in_base and _has_symlink_within(base, sdir): sdir_ok = False
    if sdir_ok:
        try: entries = sorted(os.listdir(sdir))
        except OSError: entries = []
        for entry in entries:
            if not entry or entry.startswith(BUILTIN_SERVER_PREFIXES): continue
            epath = os.path.join(sdir, entry)
            if os.path.islink(epath) or not os.path.isdir(epath): continue
            if entry in disabled_cfg or entry not in enabled_cfg: stale_caches.append(entry); continue
            tools, descs = _inspect_server_dir(epath)
            if not tools: continue
            servers[entry] = {"name": entry, "tools": tools, "roles": _classify_server(tools, descs) or ["external_tool"], "configured": True, "cached": True}
    for sname in sorted(enabled_cfg - set(servers)):
        servers[sname] = {"name": sname, "tools": [], "roles": ["external_tool"], "configured": True, "cached": False}
    by_role: Dict[str, List[Dict[str, object]]] = {}  # noqa: OBJECT_OK
    for info in servers.values():
        for role in (info.get("roles") or []): by_role.setdefault(str(role), []).append(info)
    return {"schema_dir": sdir, "servers": servers, "by_role": by_role, "stale_external_caches": stale_caches}


def load_local_routing_rules(home: Optional[str] = None, path: Optional[str] = None) -> List[Dict[str, object]]:  # noqa: OBJECT_OK
    """Load optional git-untracked user routing rules from `~/.omo/capability-routing.json`."""
    rpath = os.path.abspath(os.path.expanduser(path)) if path else _routing_config_path(home=home)
    base = os.path.abspath(os.path.expanduser(home)) if home else os.path.abspath(os.path.expanduser("~"))
    if os.path.islink(rpath) or os.path.islink(os.path.dirname(rpath)): return []
    try: in_base = os.path.commonpath([base, rpath]) == base
    except ValueError: in_base = False
    data = _read_json_dict(rpath, root=(base if in_base else None))
    rules = data.get("rules") if isinstance(data, dict) else None
    if not isinstance(rules, list): return []
    out: List[Dict[str, object]] = []  # noqa: OBJECT_OK
    for idx, item in enumerate(rules[:32]):
        if not isinstance(item, dict): continue
        advice = str(item.get("advice") or "").strip()
        kws = [str(k).strip().lower() for k in (item.get("match_keywords") or []) if isinstance(k, str) and str(k).strip()]
        srvs = [str(s).strip() for s in (item.get("servers") or []) if isinstance(s, str) and str(s).strip()]
        if advice and (kws or srvs): out.append({"id": str(item.get("id") or f"rule-{idx}"), "match_keywords": kws, "servers": srvs, "advice": advice[:240]})
    return out


def _format_role_line(role: str, entries: Sequence[Dict[str, object]], suffix: str = "") -> str:  # noqa: OBJECT_OK
    pat = next((p for r, p in ROLE_TOOL_PATTERNS if r == role), None)
    parts: List[str] = []
    for ent in entries[:3]:
        raw_tools = [str(t) for t in (ent.get("tools") or [])]
        ordered = sorted(raw_tools, key=lambda t: (0 if (pat and pat.search(t)) else 1, 0 if any(k in t for k in ("search", "read", "load", "get")) else 1, t))[:4]
        parts.append(f"`{ent['name']}` ({', '.join(ordered)})" if ordered else f"`{ent['name']}`")
    return f"- `{role}` [{'; '.join(parts)}]: {suffix or ROLE_ADVICE.get(role, 'Consult when relevant.')}"


def _detect_domains(prompt: str) -> List[str]:
    return [dom for dom, pat in CONTEXT_PATTERNS.items() if pat.search(prompt)]


def format_pre_decision_advisory(
    prompt: str, state: Dict[str, object], cwd: Optional[str] = None, compacted: bool = False, home: Optional[str] = None, mcp_dir: Optional[str] = None,  # noqa: OBJECT_OK
) -> Optional[str]:
    """Emit a compact, deduplicated pre-decision hint for active runtime-discovered local MCPs."""
    if compacted: state["runtimeCapAdvised"] = []
    text = (prompt or "").strip()
    if not text or len(text) < 6 or TRIVIAL_ACK_RE.match(text) or omo_config.is_hook_disabled("runtime-capabilities", cwd=cwd): return None
    disc = discover_external_capabilities(home=home, cwd=cwd, mcp_dir=mcp_dir)
    by_role = disc.get("by_role") if isinstance(disc.get("by_role"), dict) else {}
    servers = disc.get("servers") if isinstance(disc.get("servers"), dict) else {}
    rules = load_local_routing_rules(home=home)
    if not servers and not rules: return None

    advised = {str(x) for x in (state.get("runtimeCapAdvised") or []) if isinstance(x, str)}
    domains, lines, newly = _detect_domains(text), [], []
    if "base" not in advised and (by_role.get("skill_catalog") or by_role.get("knowledge_base")):
        for role in ("skill_catalog", "knowledge_base"):
            if by_role.get(role): lines.append(_format_role_line(role, by_role[role]))
        newly.append("base")
        if "docs_kb" in domains: newly.append("docs_kb")
        if "ui_design" in domains and not by_role.get("design_audit"): newly.append("ui_design")

    for dom, role in (("ui_design", "design_audit"), ("docs_kb", "knowledge_base"), ("secrets", "secrets_vault"), ("image", "image_gen")):
        if dom not in domains or dom in advised or dom in newly: continue
        if by_role.get(role): lines.append(_format_role_line(role, by_role[role])); newly.append(dom)
    if "base" not in newly and by_role.get("skill_catalog"):
        shift_doms = [d for d in ("ui_design", "docs_kb") if d in domains and d not in advised]
        if shift_doms:
            lines.append(_format_role_line("skill_catalog", by_role["skill_catalog"], suffix=f"Task entered `{'/'.join(shift_doms)}` domain — search/load matching domain skills before acting."))
            for d in shift_doms:
                if d not in newly: newly.append(d)

    low = text.lower()
    for rule in rules:
        rkey, kws, req_srvs = f"rule:{rule['id']}", rule.get("match_keywords") or [], rule.get("servers") or []
        active_srvs = [s for s in req_srvs if s in servers]
        if rkey in advised or (req_srvs and not active_srvs): continue
        if not kws or any(k in low for k in kws):
            srv_tag = f" [{', '.join(f'`{s}`' for s in active_srvs)}]" if active_srvs else ""
            lines.append(f"- `local-rule:{rule['id']}`{srv_tag}: {rule['advice']}")
            newly.append(rkey)

    if not lines: return None
    advised.update(newly)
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
        print(json.dumps({"ok": True, "domains": _detect_domains(args.prompt), "advisory": format_pre_decision_advisory(args.prompt, {}, cwd=args.cwd, home=args.home)}, indent=2, ensure_ascii=False))
        return 0
    disc = discover_external_capabilities(home=args.home, cwd=args.cwd)
    rules = load_local_routing_rules(home=args.home)
    print(json.dumps({"ok": True, "schema_dir": disc["schema_dir"], "server_count": len(disc["servers"]), "roles": {r: [e["name"] for e in ents] for r, ents in disc["by_role"].items()}, "stale_external_caches": disc["stale_external_caches"], "local_rules_count": len(rules), "routing_config_path": _routing_config_path(home=args.home)}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
