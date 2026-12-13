#!/usr/bin/env python3
"""Deterministic extractor for OmO 5.1.99 agent, category, and persona definitions."""
from __future__ import annotations

import os
import re
import sys
from typing import Dict, List, NamedTuple, Optional, Tuple

if sys.version_info >= (3, 8):
    from typing import TypedDict
else:  # pragma: no cover
    from typing_extensions import TypedDict

from omo_catalog_data import CATEGORY_AGENT_NAMES, CURATED_AGENT_NAMES, MEMORY_PERSONA_NAMES

_CATEGORY_UPSTREAM_ALIASES: Dict[str, str] = {"deep-high": "deep", "deep-low": "deep"}


class ExtractedAgent(TypedDict, total=False):
    description: str
    prompt: str
    callerGuidance: str


class PersonaSpec(NamedTuple):
    file_name: str
    default_desc: str


def sanitize_text(text: str) -> str:
    """Apply OmO->agy policy sanitization (remove CAPTCHA/cloak-bypass wording)."""
    out = text.replace("CAPTCHA, ", "browser/UI flows (with human handoff for login/OTP/CAPTCHA), ")
    out = out.replace("`ultimate-browsing`", "`omo-bundle_bsk` (`focused: false`)")
    return out.strip()


def _decode_unicode_escape(src: str, idx: int) -> Tuple[str, int]:
    """Decode `u{...}` or `uXXXX` escape starting right after `\\u`."""
    n = len(src)
    if idx + 1 < n and src[idx + 1] == "{":
        end_brace = src.find("}", idx + 2)
        if end_brace != -1:
            try:
                return chr(int(src[idx + 2 : end_brace], 16)), end_brace
            except ValueError:
                return "u", idx
    elif idx + 4 < n:
        try:
            return chr(int(src[idx + 1 : idx + 5], 16)), idx + 4
        except ValueError:
            return "u", idx
    return "u", idx


def parse_js_string_literal(src: str, start_idx: int) -> Optional[Tuple[str, int]]:
    """Decode a JS single-quoted, double-quoted, or backtick literal from `start_idx`."""
    n = len(src)
    if start_idx < 0 or start_idx >= n or src[start_idx] not in ("'", '"', "`"):
        return None
    quote = src[start_idx]
    out: List[str] = []
    i = start_idx + 1
    while i < n:
        ch = src[i]
        if ch == "\\":
            i += 1
            if i >= n:
                break
            esc = src[i]
            if esc == "n":
                out.append("\n")
            elif esc == "r":
                out.append("\r")
            elif esc == "t":
                out.append("\t")
            elif esc in ("\\", "'", '"', "`", "$"):
                out.append(esc)
            elif esc == "x" and i + 2 < n:
                try:
                    out.append(chr(int(src[i + 1 : i + 3], 16)))
                    i += 2
                except ValueError:
                    out.append(esc)
            elif esc == "u":
                ch_u, new_i = _decode_unicode_escape(src, i)
                out.append(ch_u)
                i = new_i
            else:
                out.append(esc)
            i += 1
            continue
        if ch == quote:
            return "".join(out), i + 1
        out.append(ch)
        i += 1
    return None


def extract_js_object(src: str, open_brace_idx: int) -> str:
    """Slice a single `{...}` JS object literal while respecting string literals."""
    n = len(src)
    if open_brace_idx < 0 or open_brace_idx >= n or src[open_brace_idx] != "{":
        return ""
    depth = 0
    i = open_brace_idx
    while i < n:
        ch = src[i]
        if ch in ("'", '"', "`"):
            parsed = parse_js_string_literal(src, i)
            if parsed:
                i = parsed[1]
                continue
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[open_brace_idx : i + 1]
        i += 1
    return src[open_brace_idx : open_brace_idx + 12000]


def extract_field_string(chunk: str, field: str) -> Optional[str]:
    """Extract `field:<string-literal>` from a single JS object snippet."""
    pattern_q = rf'(?:^|[,{{])\s*{re.escape(field)}\s*:\s*([\'"])'
    m = re.search(pattern_q, chunk)
    if m:
        parsed = parse_js_string_literal(chunk, m.start(1))
        return parsed[0] if parsed else None
    pattern_bt = rf'(?:^|[,{{])\s*{re.escape(field)}\s*:\s*(`)'
    m_bt = re.search(pattern_bt, chunk)
    if m_bt:
        parsed = parse_js_string_literal(chunk, m_bt.start(1))
        return parsed[0] if parsed else None
    return None


def extract_js_vars(task_js: str) -> Dict[str, str]:
    """Extract `<Category_Context` string variables from `omo-task.js`."""
    vars_map: Dict[str, str] = {}
    pattern = r'(?:var|,)\s*([a-zA-Z_$][a-zA-Z0-9_$]*)\s*=\s*([`"\']<Category_Context)'
    for m in re.finditer(pattern, task_js):
        parsed = parse_js_string_literal(task_js, m.start(2))
        if parsed:
            vars_map[m.group(1)] = parsed[0]
    return vars_map


def strip_markdown_frontmatter(text: str) -> Tuple[Dict[str, str], str]:
    """Split optional leading YAML frontmatter (`name`, `description`) and markdown body."""
    stripped = text.lstrip("\ufeff")
    if not stripped.startswith("---\n"):
        return {}, stripped
    end = stripped.find("\n---\n", 4)
    if end == -1:
        return {}, stripped
    fm_block = stripped[4:end]
    body = stripped[end + 5 :].lstrip("\n")
    meta: Dict[str, str] = {}
    for line in fm_block.splitlines():
        if ":" in line and not line.startswith(" "):
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta, body


def _extract_curated(task_js: str) -> Tuple[Dict[str, ExtractedAgent], List[str]]:
    extracted: Dict[str, ExtractedAgent] = {}
    warnings: List[str] = []
    for name in CURATED_AGENT_NAMES:
        marker = f'name:"{name}",description:'
        idx = task_js.find(marker)
        if idx == -1:
            warnings.append(f"Curated agent '{name}' not found in omo-task.js")
            continue
        open_idx = task_js.rfind("{", max(0, idx - 8), idx + 1)
        snippet = extract_js_object(task_js, open_idx) if open_idx != -1 else task_js[idx : idx + 20000]
        desc = extract_field_string(snippet, "description") or f"OmO curated agent: {name}"
        prompt = extract_field_string(snippet, "prompt") or ""
        if not prompt:
            warnings.append(f"Curated agent '{name}' prompt extraction empty")
        extracted[name] = {"description": sanitize_text(desc), "prompt": sanitize_text(prompt)}
    return extracted, warnings


def _resolve_js_ident(task_js: str, ident: str, js_vars: Dict[str, str]) -> Optional[str]:
    if ident in js_vars:
        return js_vars[ident]
    pat = rf'(?:^|[,;\s{{])(?:var|let|const)?\s*{re.escape(ident)}\s*=\s*([`"\'])'
    for m in re.finditer(pat, task_js):
        parsed = parse_js_string_literal(task_js, m.start(1))
        if parsed and parsed[0]:
            js_vars[ident] = parsed[0]
            return parsed[0]
    return None


def extract_from_omo_task(
    task_js_path: str, var_candidates: Optional[Dict[str, Tuple[str, ...]]] = None
) -> Tuple[Dict[str, ExtractedAgent], List[str]]:
    """Extract curated agent and category definitions dynamically from `omo-task.js`."""
    if not os.path.isfile(task_js_path):
        return {}, [f"omo-task.js not found at {task_js_path}"]

    with open(task_js_path, encoding="utf-8", errors="ignore") as f:
        task_js = f.read()

    js_vars = extract_js_vars(task_js)
    extracted, warnings = _extract_curated(task_js)
    cand_map = var_candidates or {}

    for cat in CATEGORY_AGENT_NAMES:
        m = re.search(rf'\{{name:"{re.escape(cat)}",config:', task_js)
        if not m and cat in _CATEGORY_UPSTREAM_ALIASES:
            m = re.search(rf'\{{name:"{re.escape(_CATEGORY_UPSTREAM_ALIASES[cat])}",config:', task_js)
        if not m:
            warnings.append(f"Category '{cat}' not found in omo-task.js")
            continue
        snippet = extract_js_object(task_js, m.start())
        desc = extract_field_string(snippet, "description") or f"OmO category specialist: {cat}"
        guidance = extract_field_string(snippet, "callerGuidance") or ""
        prompt = ""
        id_m = re.search(r'(?:^|[,{])\s*promptAppend\s*:\s*([a-zA-Z_$][a-zA-Z0-9_$]*)\s*(?:[,}])', snippet)
        if id_m:
            prompt = _resolve_js_ident(task_js, id_m.group(1), js_vars) or ""
        if not prompt:
            prompt = extract_field_string(snippet, "promptAppend") or ""
        if not prompt:
            for var_name in cand_map.get(cat, ()):
                resolved = _resolve_js_ident(task_js, var_name, js_vars)
                if resolved:
                    prompt = resolved
                    break
        if not prompt:
            warnings.append(f"Category '{cat}' promptAppend extraction empty")
        extracted[cat] = {
            "description": sanitize_text(desc),
            "callerGuidance": sanitize_text(guidance),
            "prompt": sanitize_text(prompt),
        }
    return extracted, warnings


def extract_personas(
    ext_dir: str, specs: Dict[str, PersonaSpec]
) -> Tuple[Dict[str, ExtractedAgent], List[str]]:
    """Extract the 4 memory persona definitions from `omo-ai/plugin/extensions/*-persona.md`."""
    extracted: Dict[str, ExtractedAgent] = {}
    warnings: List[str] = []
    for name in MEMORY_PERSONA_NAMES:
        spec = specs[name]
        fpath = os.path.join(ext_dir, spec.file_name)
        if not os.path.isfile(fpath):
            warnings.append(f"Persona file missing: {fpath}")
            continue
        with open(fpath, encoding="utf-8", errors="ignore") as f:
            raw = f.read()
        meta, body = strip_markdown_frontmatter(raw)
        desc = meta.get("description") or spec.default_desc
        extracted[name] = {"description": sanitize_text(desc), "prompt": sanitize_text(body)}
    return extracted, warnings
