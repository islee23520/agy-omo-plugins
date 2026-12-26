#!/usr/bin/env python3
"""Scan Antigravity CLI `cli-*.log` files (local & remote `hc`) and aggregate plugin error events."""
from __future__ import annotations

import ast, builtins, datetime, hashlib, io, json, lzma, os, re, shutil, subprocess, sys, time, tokenize
from typing import Dict, Final, Iterable, List, Optional, Sequence, Tuple, Union

SCRIPT_DIR: Final[str] = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path: sys.path.insert(0, SCRIPT_DIR)

import omo_paths  # noqa: E402
import plugin_error_log as pel  # noqa: E402

JsonMap = pel.JsonMap
_CLI_HOOK_RE: Final[re.Pattern[str]] = re.compile(r"jsonhook__(omo-[A-Za-z0-9_-]+)", re.I); _CLI_MCP_RE: Final[re.Pattern[str]] = re.compile(r"\b(omo-(?:native|bundle)_[A-Za-z0-9_-]+)\b"); _CLI_TS_RE: Final[re.Pattern[str]] = re.compile(r"^([IWEF])(\d{2})(\d{2})\s+(\d{2}):(\d{2}):(\d{2})\.(\d+)\s+\d+\s+\S+:\d+\]")
_KNOWN_HOOKS: Final[frozenset[str]] = frozenset({"omo-native", "omo-bundle", "omo-native-session-start", "omo-native-pre-tool", "omo-native-post-tool", "omo-native-pre-invoke", "omo-native-goal-stop"}); _KNOWN_MCPS: Final[frozenset[str]] = frozenset({"omo-native_agents", "omo-native_computer", "omo-native_lsp", "omo-native_sessions", "omo-native_relay", "omo-native_visualize", "omo-native_fap", "omo-native_context7", "omo-native_grep_app", "omo-bundle_bsk", "omo-bundle_ast-grep", "omo-bundle_omo-memory"})
_VALID_CLI_COMPS: Final[frozenset[str]] = frozenset({"statusline", "hook:omo", "hook:stderr", "mcp:omo", *(f"hook:{h}" for h in _KNOWN_HOOKS), *(f"mcp:{m}" for m in _KNOWN_MCPS)}); _CLI_EVENTS: Final[frozenset[str]] = frozenset({"cli_statusline_error", "cli_hook_failed", "cli_hook_timeout", "cli_hook_stderr", "cli_mcp_error"})
_SEV_RANK: Final[Dict[str, int]] = {"error": 0, "warn": 1, "slow": 2, "info": 3, "debug": 4}; _VALID_OSES: Final[frozenset[str]] = frozenset({"windows", "macos", "linux", "darwin", "posix", "unknown"}); _FP_HEX_RE: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{16}$"); _PY_KW: Final[frozenset[str]] = frozenset({"in", "not", "and", "or", "is", "if", "else", "for", "from", "import", "as", "return", "yield", "raise", "except", "elif", "lambda", "with", "del", "global", "nonlocal", "assert", "while", "try", "finally", "pass", "break", "continue", "def", "class"})

_REMOTE_SCAN_TAIL: Final[str] = (
    "\nimport datetime as _dt\n"
    "def _run_remote_cli_scan():\n"
    "    since, ldir, out, errs, sized = float(sys.argv[1]) if len(sys.argv) > 1 else 0.0, os.path.expanduser('~/.gemini/antigravity-cli/log'), [], [], []\n"
    "    ts_re, hk_re, mcp_re = re.compile(r'^[IWEF](\\d{2})(\\d{2})\\s+(\\d{2}):(\\d{2}):(\\d{2})\\.(\\d+)\\s+\\d+\\s+\\S+:\\d+\\]'), re.compile(r'jsonhook__(omo-[A-Za-z0-9_-]+)', re.I), re.compile(r'\\b(omo-(?:native|bundle)_[A-Za-z0-9_-]+)\\b')\n"
    "    k_hk, k_mcp, er = {'omo-native', 'omo-bundle', *(f'omo-native-{x}' for x in 'session-start pre-tool post-tool pre-invoke goal-stop'.split())}, {*(f'omo-native_{x}' for x in 'agents computer lsp sessions relay visualize fap context7 grep_app'.split()), *(f'omo-bundle_{x}' for x in 'bsk ast-grep omo-memory'.split())}, lambda p, x: errs.append(f'{p}: {type(x).__name__}')\n"
    "    try:\n        with os.scandir(ldir) as _it: _fps = [_e.path for _e in _it if (nm := _e.name.lower()).startswith('cli-') and nm.endswith('.log')]\n"
    "    except (FileNotFoundError, NotADirectoryError): _fps = []\n    except OSError as exc: _fps = []; er('cli-log-dir', exc)\n"
    "    for fp in _fps:\n        try: sized.append((os.path.getmtime(fp), fp))\n        except OSError as exc: er('cli-log', exc)\n"
    "    for mt, fp in sorted(sized, reverse=True)[:12]:\n        if mt < since: continue\n        try:\n            yr, recs, cur, cur_len, cur_clip = _dt.datetime.fromtimestamp(mt).year, [], [], 0, False\n            with open(fp, 'r', encoding='utf-8', errors='replace') as fh:\n                for raw in fh:\n                    ln = raw.rstrip('\\r\\n')\n                    if ts_re.match(ln) or (not cur and ln): (recs.append(('\\n'.join(cur), cur_clip)) if cur else None); seg = ln[:8192]; cur, cur_len, cur_clip = [seg], len(seg), (len(ln) > 8192)\n                    elif cur: rem = 8192 - cur_len - 1; (cur.append(ln[:rem]), (cur_len := cur_len + 1 + len(ln[:rem])), (cur_clip := cur_clip or (len(ln) > rem))) if rem > 0 else (cur_clip := True)\n            if cur: recs.append(('\\n'.join(cur), cur_clip))\n"
    "            for rec, clipped in recs:\n                low, comp, ev, lvl = rec.lower(), '', '', 'error'\n                if 'handleuserinput' in low or 'input_loop.go' in low: continue\n                if 'statusline_runner.go' in low and 'failed' in low: comp, ev = 'statusline', 'cli_statusline_error'\n                elif 'jsonhook__omo-' in low and 'failed' in low: hm = hk_re.search(rec); hb = (hm.group(1).split('_', 1)[0].lower() if hm else ''); comp, ev = (f'hook:{hb}' if hb in k_hk else 'hook:omo'), ('cli_hook_timeout' if 'timed out' in low else 'cli_hook_failed')\n                elif 'command_hook_executor.go' in low and ('omo-native' in low or 'omo-bundle' in low): comp, ev, lvl = 'hook:stderr', 'cli_hook_stderr', 'warn'\n                elif ('omo-native_' in low or 'omo-bundle_' in low) and 'signal: hangup' not in low and any(w in low for w in ('failed', 'unexpected', 'exit status', 'leftover', 'timeout')): mm = mcp_re.search(rec); mb = (mm.group(1).lower() if mm else ''); comp, ev = (f'mcp:{mb}' if mb in k_mcp else 'mcp:omo'), 'cli_mcp_error'; lvl = 'warn' if ('failed to write server states' in low or 'signal: terminated' in low) else 'error'\n                else: continue\n                m, ts = ts_re.match(rec), mt\n                if m:\n                    try: g = m.groups(); a = [*map(int, g[:5]), int(g[5][:6].ljust(6, '0'))]; ts = _dt.datetime(yr, *a).timestamp(); ts = _dt.datetime(yr - 1, *a).timestamp() if ts > mt + 86400 else ts\n                    except (ValueError, OverflowError, OSError): ts = mt\n                if ts >= since: out.append({'file': 'cli-log', 'ts': round(ts, 6), 'component': comp, 'event': ev, 'level': lvl, 'line': redact_text(rec, 0, clipped).strip()[:500]})\n        except OSError as exc: er('cli-log', exc)\n    out.sort(key=lambda x: x['ts']); print(json.dumps({'os': 'windows' if os.name == 'nt' else ('macos' if sys.platform == 'darwin' else 'linux'), 'lines': out[-300:], 'errors': errs[:10]}, ensure_ascii=False))\n_run_remote_cli_scan()\n"
)


def _load_redactor_parts() -> Tuple[str, str, str]:
    with open(os.path.join(SCRIPT_DIR, "log_redactor_core.py"), "r", encoding="utf-8") as f0, open(os.path.join(SCRIPT_DIR, "log_redactor_shell.py"), "r", encoding="utf-8") as f1, open(os.path.join(SCRIPT_DIR, "log_redactor.py"), "r", encoding="utf-8") as f2: return f0.read(), f1.read(), f2.read()


def _strip_def_ann(ln: str) -> str:
    if (i := ln.find("(")) < 0: return ln
    d, j = 0, i
    while j < len(ln) and (d := d + (1 if ln[j] == "(" else (-1 if ln[j] == ")" else 0))) > 0: j += 1
    if j >= len(ln): return ln
    out, sig, k, n = [], ln[i + 1:j], 0, len(ln[i + 1:j])
    while k < n:
        if sig[k] != ":": out.append(sig[k]); k += 1; continue
        k, bd = k + 1, 0
        while k < n and (bd > 0 or sig[k] not in ",="): bd += 1 if sig[k] in "[(" else (-1 if sig[k] in "])" else 0); k += 1
        out.append(" ") if (k < n and sig[k] == "=") else None
    return ln[:i + 1] + "".join(out) + re.sub(r"^\) -> [^:]+:", "):", ln[j:])


def _min_remote_py(src: str) -> str:
    fsm, fse, fss, lines = getattr(tokenize, "FSTRING_MIDDLE", -1), getattr(tokenize, "FSTRING_END", -1), getattr(tokenize, "FSTRING_START", -1), []
    for ln in src.splitlines():
        if not (st := ln.strip()) or st.startswith(("#", "from __future__ import", 'if ("log_redactor_core" not in', 'if "log_redactor_core" not in', "_HERE =", "if _HERE not in", "_FP_NORM_RE:", "from typing import")) or (st.startswith('"""') and st.endswith('"""') and len(st) > 6): continue
        ln = re.sub(r":\s*(?:Final|Dict|List|Tuple|Optional|Sequence|Callable|_sh\._ShCache)(?:\[[^\n=]+\])?(?=\s*=)", "", re.sub(r"\s+#\s+noqa:.*$", "", ln.rstrip()))
        if not (ln := re.sub(r"(?:^|(?<=; ))(?:JsonVal|JsonMap|_ShHit|_ShCache)\s*=\s*[^;\n]+;?\s*", "", ln)).strip(): continue
        lines.append(_strip_def_ann(ln) if ln.lstrip().startswith("def ") else ln)
    out: List[str] = []; ind, prev_t, prev_s = 0, -1, ""
    for tt, ts, _st, _en, _l in tokenize.generate_tokens(io.StringIO("\n".join(lines) + "\n").readline):
        if tt in (tokenize.COMMENT, tokenize.NL, tokenize.ENCODING, tokenize.ENDMARKER): continue
        if tt in (tokenize.INDENT, tokenize.DEDENT): ind += 1 if tt == tokenize.INDENT else -1; continue
        if tt == tokenize.NEWLINE: out.append("\n"); prev_t, prev_s = tt, "\n"; continue
        ts = ts.replace("{", "{{").replace("}", "}}") if tt == fsm else ts
        if not out or out[-1] == "\n": out.append(" " * ind)
        elif prev_t not in (fss, fsm) and tt not in (fsm, fse) and ((prev_t in (tokenize.NAME, tokenize.NUMBER) and tt in (tokenize.NAME, tokenize.NUMBER)) or (prev_s in _PY_KW and (ts[:1].isalnum() or ts[:1] in "_\"'")) or (ts in _PY_KW and (prev_s[-1:].isalnum() or prev_s[-1:] in "_\"')]}"))): out.append(" ")
        out.append(ts); prev_t, prev_s = tt, ts
    return "".join(out)


def _ren_fstr(tok_s: str, cmap: Dict[str, str]) -> str:
    pe = tok_s.find(tok_s[-1]); out, i, n = [tok_s[:pe + 1]], pe + 1, len(tok_s) - 1
    while i < n:
        if (c := tok_s[i]) == "{" and (i + 1 >= n or tok_s[i + 1] != "{"):
            d, j, iq = 1, i + 1, ""
            while j < n and d > 0: ch = tok_s[j]; j, iq, d = (j + 2, iq, d) if (iq and ch == "\\" and j + 1 < n) else ((j + 1, "" if ch == iq else iq, d) if iq else (j + 1, ch if ch in "\"'" else "", d + (1 if ch == "{" else (-1 if ch == "}" else 0))))
            ex, eo, pt, pv = tok_s[i + 1:j - 1], [], -1, ""
            for tt, ts, _st, _en, _ in tokenize.generate_tokens(io.StringIO(ex).readline):
                if tt in (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING, tokenize.ENDMARKER): continue
                ts = cmap[ts] if (tt == tokenize.NAME and pv != "." and ts in cmap) else ts
                if eo and ((pt in (tokenize.NAME, tokenize.NUMBER) and tt in (tokenize.NAME, tokenize.NUMBER)) or (pv in _PY_KW and (ts[:1].isalnum() or ts[:1] in "_\"'")) or (ts in _PY_KW and (pv[-1:].isalnum() or pv[-1:] in "_\"')]}"))): eo.append(" ")
                eo.append(ts); pt, pv = tt, ts
            out.append("{" + "".join(eo) + "}"); i = j; continue
        step = 2 if (c in "{}" and i + 1 < n and tok_s[i + 1] == c) else 1; out.append(tok_s[i:i + step]); i += step
    return "".join(out) + tok_s[n:]


_PACK_CACHE: Dict[Tuple[str, str, str], Tuple[str, str]] = {}


def _fold_py(raw: str) -> str:
    blk = re.compile(r"^(?:def|class|if|elif|else|for|while|try|except|finally|with|import|from)\b")
    for _ in range(3):
        jl: List[str] = []
        for ln in raw.splitlines():
            if not (st := ln.lstrip(" ")): continue
            if jl and (len(ln) - len(st)) == (len(jl[-1]) - len(jl[-1].lstrip(" "))) and not blk.match(jl[-1].lstrip(" ")) and not blk.match(st): jl[-1] += ";" + st
            else: jl.append(ln)
        fl: List[str] = []; fi = 0
        while fi < len(jl):
            ln = jl[fi]; ind = len(ln) - len(ln.lstrip(" "))
            if ln.endswith(":") and fi + 1 < len(jl) and (ni := len(jl[fi + 1]) - len(jl[fi + 1].lstrip(" "))) > ind and (fi + 2 >= len(jl) or len(jl[fi + 2]) - len(jl[fi + 2].lstrip(" ")) <= ind) and not blk.match((ns := jl[fi + 1][ni:])) and not ns.startswith("global "): fl.append(ln + ns); fi += 2; continue
            fl.append(ln); fi += 1
        raw = "\n".join(fl)
    return raw


def _pack_remote_scanner() -> Tuple[str, str]:
    if (hit := _PACK_CACHE.get(_RED_PARTS)) is not None: return hit
    p0, p1, p2 = (_min_remote_py(s) for s in (_RED_PARTS[0], _RED_PARTS[1], _RED_PARTS[2].split("\ndef sanitize_val(")[0] + _REMOTE_SCAN_TAIL))
    p1 = re.sub(r"(?m)^import (?:ast,json,os,re,sys|log_redactor_core as _c)\n", "", p1).replace("_c.", "")
    p2 = re.sub(r"(?m)^(?:from bisect import bisect_right;|import hashlib,json,os,platform,re,socket,sys|import log_redactor_core as _c,log_redactor_shell as _sh|_SENSITIVE_KEY_RE=_c\._SENSITIVE_KEY_RE;anonymize_host=_c\.anonymize_host|import datetime as _dt)\n", "", p2).replace("_c.", "").replace("_sh.", "").replace("Mapping", "dict")
    raw = re.sub(r"(frozenset\()?\{([^{}\n]+)\}(\))?", lambda m: ("set('" + " ".join(w) + "'.split())") if (bool(m.group(1)) == bool(m.group(3)) and len(w := re.findall(r"['\"]([A-Za-z0-9_.:/-]+)['\"]", m.group(2))) >= 4 and sum(len(x) + 3 for x in w) >= len(m.group(2)) - 2) else m.group(0), re.sub(r":(?:Final|Dict|List|Tuple|Optional|Sequence|Callable)\[[^\n=]+\](?==)", "", "\n".join((p0, p1, p2)))).replace("frozenset(", "set(")
    tree = ast.parse(raw); kw = {k.arg for n in ast.walk(tree) if isinstance(n, ast.Call) for k in n.keywords if k.arg}; top = ({n.name for n in tree.body if isinstance(n, ast.FunctionDef)} | {tg.id for n in tree.body if isinstance(n, ast.Assign) for tg in n.targets if isinstance(tg, ast.Name)}) - kw; used_all = set(re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", raw)) | {"_R", "_I", "F", "T", "N", "lzma"}; al = [x for x in ([c for c in "ABCDEGHJKLMOPQSUVWXYZ"] + [f"_{c}" for c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"] + [f"_{a}{b}" for a in "abcdefghijklmnopqrstuvwxyz" for b in "abcdefghijklmnopqrstuvwxyz0123456789"]) if x not in used_all]; cm = {**{k: al[i] for i, k in enumerate(sorted(top, key=lambda x: (-raw.count(x), x)))}, "False": "F", "True": "T", "None": "N"}; bi = set(dir(builtins)) | {"re", "os", "sys", "ast", "json", "hashlib", "platform", "socket", "datetime", "_dt", "R", "I", "F", "T", "N", "lzma", "bisect_right", "threading"} | set(cm.values()) | top | kw; pool = [c for c in "abcdefghijklmnopqrstuvwxyzABCDEGHJKLMOPQSUVWXYZ"] + [f"{a}{b}" for a in "abcdefghijklmnopqrstuvwxyz" for b in "0123456789"]; fn_maps: Dict[int, Dict[str, str]] = {}; reps: Dict[int, List[Tuple[int, int, str]]] = {}; prev_s = ""
    for n in tree.body:
        if not isinstance(n, ast.FunctionDef): continue
        gl = {n.name} | {nm for sub in ast.walk(n) if isinstance(sub, (ast.Global, ast.Nonlocal)) for nm in sub.names}; used_in = {sub.arg for sub in ast.walk(n) if isinstance(sub, ast.arg)} | {sub.id for sub in ast.walk(n) if isinstance(sub, ast.Name)} | {sub.name for sub in ast.walk(n) if isinstance(sub, (ast.ExceptHandler, ast.FunctionDef)) and sub.name}; cands = sorted([k for k in ({sub.arg for sub in ast.walk(n) if isinstance(sub, ast.arg)} | {sub.id for sub in ast.walk(n) if isinstance(sub, ast.Name) and isinstance(sub.ctx, ast.Store)} | {sub.name for sub in ast.walk(n) if isinstance(sub, (ast.ExceptHandler, ast.FunctionDef)) and sub.name}) - (gl | bi) if len(k) >= 2], key=lambda k: (-sum(1 for sub in ast.walk(n) if isinstance(sub, ast.Name) and sub.id == k), k)); free = [p for p in pool if p not in used_in and p not in bi and p not in gl]; lm = {k: free[i] for i, k in enumerate(cands) if i < len(free)}
        for ln_no in range(n.lineno, (n.end_lineno or n.lineno) + 1): fn_maps[ln_no] = lm
    fss, fse, fd = getattr(tokenize, "FSTRING_START", -1), getattr(tokenize, "FSTRING_END", -1), 0
    for tt, ts, st, en, _ in tokenize.generate_tokens(io.StringIO(raw).readline):
        if tt in (fss, fse): fd += 1 if tt == fss else -1
        elif tt == tokenize.NAME and prev_s != "." and (nv := (fn_maps.get(st[0], {}).get(ts) or cm.get(ts))): reps.setdefault(st[0], []).append((st[1], en[1], nv))
        elif tt == tokenize.STRING and not fd and st[0] == en[0] and (nv := (_ren_fstr(ts, {**cm, **fn_maps.get(st[0], {})}) if "f" in ts[:2].lower() else (f'"{ts[1:-1]}"' if (ts.startswith("'") and ts.endswith("'") and not ts.startswith("'''") and '"' not in ts) else (f'r"{ts[2:-1]}"' if (ts.startswith("r'") and ts.endswith("'") and not ts.startswith("r'''") and '"' not in ts) else ts)))) != ts: reps.setdefault(st[0], []).append((st[1], en[1], nv))
        prev_s = ts if tt not in (tokenize.NL, tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING) else prev_s
    raw = _fold_py(re.sub(r"([)\]}\"'])[ ]+(if|else|elif|and|or|in|not|for|is)\b", r"\1\2", re.sub(r"\b(return|if|elif|while|for|in|not|and|or|is)[ ]+([(\[\{\"'])", r"\1\2", "".join((ln if not (rs := reps.get(idx)) else "".join([ln[p0:c0] + r for (p0, (c0, _, r)) in zip([0] + [c1 for _, c1, _ in rs], rs)]) + ln[rs[-1][1]:]) for idx, ln in enumerate(raw.splitlines(keepends=True), 1)).replace("import hashlib,json,platform,re\n", "from bisect import bisect_right\nimport ast,datetime as _dt,hashlib,json,os,platform,re,socket,sys\nR=re.compile;I=isinstance;F,T,N=False,True,None\n", 1).replace("re.compile(", "R(").replace("isinstance(", "I("))))
    lz = lzma.compress(raw.encode("utf-8"), format=lzma.FORMAT_ALONE, filters=[{"id": lzma.FILTER_LZMA1, "dict_size": 1 << 20, "lc": 3, "lp": 0, "pb": 0, "mode": lzma.MODE_NORMAL, "nice_len": 273, "mf": lzma.MF_BT4, "depth": 10000}])
    src = lz + b"\x00" * ((-len(lz)) % 7); enc = "".join(chr(0x4E00 + ((v >> (14 * k)) & 0x3FFF)) for j in range(0, len(src), 7) for v in (int.from_bytes(src[j:j + 7], "big"),) for k in range(4))
    res = (enc, f"import lzma;p='{enc}';b=b''.join(sum((ord(c)-0x4e00)<<(14*k)for k,c in enumerate(p[j:j+4])).to_bytes(7,'big')for j in range(0,len(p),4))[:{len(lz)}];exec(lzma.decompress(b))"); _PACK_CACHE[_RED_PARTS] = res; return res


_RED_PARTS: Final[Tuple[str, str, str]] = _load_redactor_parts(); _REMOTE_CLI_SCAN_PY: Final[str] = f"from __future__ import annotations\nimport sys as _rsys, types as _rtypes\n_rcmod = _rtypes.ModuleType('log_redactor_core')\nexec({_RED_PARTS[0]!r}, _rcmod.__dict__)\n_rsys.modules['log_redactor_core'] = _rcmod\n_rsmod = _rtypes.ModuleType('log_redactor_shell')\nexec({_RED_PARTS[1]!r}, _rsmod.__dict__)\n_rsys.modules['log_redactor_shell'] = _rsmod\n" + _RED_PARTS[2].replace("from __future__ import annotations\n", "", 1) + _REMOTE_SCAN_TAIL


def _iter_cli_records_ex(lines: Iterable[str]) -> List[Tuple[str, bool]]:
    recs: List[Tuple[str, bool]] = []; cur: List[str] = []; cur_len, cur_clip = 0, False
    for raw in lines:
        if _CLI_TS_RE.match((ln := raw.rstrip("\r\n"))) or (not cur and ln): (recs.append(("\n".join(cur), cur_clip)) if cur else None); seg = ln[:8192]; cur, cur_len, cur_clip = [seg], len(seg), (len(ln) > 8192)
        elif cur and (rem := 8192 - cur_len - 1) > 0: seg = ln[:rem]; cur.append(seg); cur_len, cur_clip = cur_len + 1 + len(seg), (cur_clip or len(ln) > rem)
        elif cur: cur_clip = True
    return recs + ([("\n".join(cur), cur_clip)] if cur else [])


def _iter_cli_records(lines: Iterable[str]) -> List[str]: return [r for r, _ in _iter_cli_records_ex(lines)]


def _parse_cli_line_ts(line: str, fallback_ts: float) -> float:
    if (m := _CLI_TS_RE.match(line)) is None: return fallback_ts
    try:
        yr, a = datetime.datetime.fromtimestamp(fallback_ts).year, [int(m.group(2)), int(m.group(3)), int(m.group(4)), int(m.group(5)), int(m.group(6)), int(m.group(7)[:6].ljust(6, "0"))]
        ts = datetime.datetime(yr, *a).timestamp(); return datetime.datetime(yr - 1, *a).timestamp() if ts > fallback_ts + 86400.0 else ts
    except (ValueError, OverflowError, OSError): return fallback_ts


def _scrub_host(text: str, raw_host: Union[str, Sequence[str]]) -> str: hp, hm = pel._red.build_host_matcher([raw_host] if isinstance(raw_host, str) else raw_host); out = pel.redact_text(text); return hp.sub(lambda m: hm.get(m.group(0).lower(), m.group(0)), out) if hp is not None else out


def _build_cli_event(comp: str, level: str, event: str, line: str, os_tag: str, host_label: str, filename: str, ts: float, truncated: bool = False) -> JsonMap:
    msg = pel.redact_text(re.sub(r"^[IWEF]\d{4}\s+\d{2}:\d{2}:\d{2}\.\d+\s+\d+\s+", "", line.strip()), truncated=truncated)[:500]; safe_fn = os.path.basename(filename) if filename else ""
    return {"ts": round(ts, 6), "iso": datetime.datetime.fromtimestamp(ts, tz=datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "host": pel.anonymize_host(host_label), "machine": host_label, "os": os_tag, "component": comp, "level": level, "event": event, "fingerprint": pel.compute_fingerprint(comp, event, msg), "message": msg, "source": f"cli-log:{safe_fn}" if safe_fn else "cli-log"}


def parse_cli_log_line(line: str, os_tag: str, host_label: str, filename: str = "", fallback_ts: Optional[float] = None, explicit_ts: Optional[float] = None, truncated: bool = False) -> Optional[JsonMap]:
    """Classify one Antigravity CLI `cli-*.log` record into the canonical plugin error schema."""
    low = line.lower(); comp, event, level = "", "", "error"
    if "handleuserinput" in low or "input_loop.go" in low: return None
    if "statusline_runner.go" in low and "failed" in low: comp, event = "statusline", "cli_statusline_error"
    elif "jsonhook__omo-" in low and "failed" in low: hm = _CLI_HOOK_RE.search(line); hb = hm.group(1).split("_", 1)[0].lower() if hm else ""; comp, event = (f"hook:{hb}" if hb in _KNOWN_HOOKS else "hook:omo"), ("cli_hook_timeout" if "timed out" in low else "cli_hook_failed")
    elif "command_hook_executor.go" in low and ("omo-native" in low or "omo-bundle" in low): comp, event, level = "hook:stderr", "cli_hook_stderr", "warn"
    elif ("omo-native_" in low or "omo-bundle_" in low) and "signal: hangup" not in low and any(w in low for w in ("failed", "unexpected", "exit status", "leftover", "timeout")): mm = _CLI_MCP_RE.search(line); mb = mm.group(1).lower() if mm else ""; comp, event, level = (f"mcp:{mb}" if mb in _KNOWN_MCPS else "mcp:omo"), "cli_mcp_error", ("warn" if ("failed to write server states" in low or "signal: terminated" in low) else "error")
    else: return None
    return _build_cli_event(comp, level, event, line, os_tag, host_label, filename, explicit_ts if explicit_ts is not None else _parse_cli_line_ts(line, fallback_ts if fallback_ts is not None else time.time()), truncated=truncated)


def scan_local_cli_logs(log_dir: Optional[str] = None, since_ts: float = 0.0, host_label: str = "local", errors_out: Optional[List[str]] = None) -> List[JsonMap]:
    """Scan recent local Antigravity CLI `cli-*.log` files, assembling multiline records before filtering/redacting."""
    ldir, sized, os_tag, out = (log_dir or os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "log")), [], pel._os_tag(), []
    try:
        with os.scandir(ldir) as it: paths = [e.path for e in it if e.name.lower().startswith("cli-") and e.name.lower().endswith(".log")]
    except (FileNotFoundError, NotADirectoryError): return []
    except OSError as exc: (errors_out.append(f"cli-log-dir: {type(exc).__name__}") if errors_out is not None else None); return []
    for fp in paths:
        try: sized.append((os.path.getmtime(fp), fp))
        except OSError as exc: (errors_out.append(f"cli-log: {type(exc).__name__}") if errors_out is not None else None)
    for mt, fp in sorted(sized, reverse=True)[:12]:
        if mt < since_ts: continue
        try:
            with open(fp, "r", encoding="utf-8", errors="replace") as fh: out.extend(rec for rec_txt, clipped in _iter_cli_records_ex(fh) if (rec := parse_cli_log_line(rec_txt, os_tag, host_label, os.path.basename(fp), fallback_ts=mt, truncated=clipped)) and float(rec.get("ts") or 0.0) >= since_ts)
        except OSError as exc: (errors_out.append(f"cli-log: {type(exc).__name__}") if errors_out is not None else None)
    out.sort(key=lambda x: float(x.get("ts") or 0.0)); return out[-300:]


def scan_remote_cli_logs(machine: str, since_ts: float) -> Tuple[List[JsonMap], Optional[str]]:
    """Scan recent Antigravity CLI `cli-*.log` files on a connected `hc` machine with host-local timestamps."""
    if not (hc_bin := shutil.which("hc", path=omo_paths.extended_env()["PATH"])): return [], "hc binary unavailable for cli-log scan"
    _, one_liner = _pack_remote_scanner(); last_err = "remote cli-log scanner failed"
    for py in ("python", "python3"):
        try:
            proc = subprocess.run([hc_bin, "exec", "--on", machine, "--", py, "-X", "utf8", "-c", one_liner, str(int(since_ts))], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
            if proc.returncode == 0 and proc.stdout.strip().startswith("{"):
                data = json.loads(proc.stdout.strip()); raw_lines, raw_errs_in, raw_os_in = (data.get("lines"), data.get("errors", []), data.get("os", "unknown")) if isinstance(data, dict) else (None, None, None)
                if not isinstance(data, dict) or not isinstance(raw_lines, list) or not all(isinstance(ent, dict) and isinstance(ent.get("line"), str) and ent["line"].strip() and isinstance(ent.get("file"), str) and ent["file"].strip() and pel.safe_ts(ent.get("ts")) is not None and all(isinstance(ent[k], str) and ent[k].strip() for k in ("event", "level", "component") if k in ent) for ent in raw_lines) or not isinstance(raw_errs_in, list) or not all(isinstance(e, str) for e in raw_errs_in) or not (raw_os_in is None or isinstance(raw_os_in, str)): return [], f"remote cli-log scan malformed output ({py})"
                raw_os = (raw_os_in or "unknown").strip().lower(); os_tag = "windows" if raw_os in ("nt", "win32") else (raw_os if raw_os in _VALID_OSES else "unknown"); events = []
                for ent in raw_lines:
                    ev_n, lvl_n, comp_n, ln_s, fn_s, ts_v = str(ent.get("event") or ""), str(ent.get("level") or ""), str(ent.get("component") or ""), str(ent.get("line") or ""), str(ent.get("file") or ""), pel.safe_ts(ent.get("ts"))
                    rec = _build_cli_event(comp_n if comp_n in _VALID_CLI_COMPS else ("statusline" if ev_n == "cli_statusline_error" else ("mcp:omo" if ev_n == "cli_mcp_error" else "hook:omo")), lvl_n, ev_n, ln_s, os_tag, machine, fn_s, ts_v) if (ev_n in _CLI_EVENTS and lvl_n in ("error", "warn") and ts_v is not None) else parse_cli_log_line(ln_s, os_tag, machine, fn_s, explicit_ts=ts_v)
                    if rec and float(rec.get("ts") or 0.0) >= since_ts: events.append(rec)
                return events, ("; ".join([e for e in raw_errs_in if e][:5]) or None)
            last_err = f"remote cli-log scan failed ({py} exit={proc.returncode})"
        except subprocess.TimeoutExpired: last_err = f"remote cli-log scan timeout ({py})"
        except (ValueError, RecursionError): return [], f"remote cli-log scan invalid output ({py})"
        except (OSError, subprocess.SubprocessError) as exc: last_err = f"remote cli-log scan error ({type(exc).__name__})"
    return [], last_err


def aggregate_events(events: Sequence[JsonMap], anonymize: bool = True) -> List[JsonMap]:
    """Deduplicate and group error/slow events by `(component, fingerprint)` ordered by severity & count."""
    buckets: Dict[str, JsonMap] = {}
    for ev in events:
        raw_m = str(ev.get("machine") or ev.get("host") or "local"); scrub_ids = [x for x in (raw_m, str(ev.get("host") or "").strip()) if x]; _sc = lambda txt: _scrub_host(txt, scrub_ids) if anonymize else pel.redact_text(txt)
        comp, ev_name, msg_clean, src_raw = _sc(str(ev.get("component") or "unknown"))[:64], _sc(str(ev.get("event") or "error"))[:64], _sc(str(ev.get("message") or "")), str(ev.get("source") or "plugin-jsonl")
        raw_fp = str(ev.get("fingerprint") or "").strip().lower(); fp = raw_fp if _FP_HEX_RE.fullmatch(raw_fp) else pel.compute_fingerprint(comp, ev_name, msg_clean); key, ts = f"{comp}|{fp}", max(0.0, pel.safe_ts(ev.get("ts")) or 0.0)
        raw_os, raw_lvl = str(ev.get("os") or "unknown").strip().lower(), str(ev.get("level") or "error").strip().lower(); m_lbl, os_lbl, lvl_lbl, src_clean = (pel.anonymize_host(raw_m) if anonymize else raw_m), ("windows" if raw_os in ("nt", "win32") else (raw_os if raw_os in _VALID_OSES else "unknown")), (raw_lvl if raw_lvl in _SEV_RANK else "error"), ("plugin-jsonl" if src_raw == "plugin-jsonl" else (("cli-log" if anonymize else src_raw[:80]) if src_raw.startswith("cli-log") else "plugin-jsonl"))
        g = buckets.setdefault(key, {"fingerprint": fp, "component": comp, "level": lvl_lbl, "event": ev_name, "count": 0, "oses": [], "machines": [], "sources": [], "latestTs": 0.0, "latestIso": "", "maxElapsedMs": 0.0, "sampleMessage": "", "sampleTraceback": ""})
        g["level"], g["count"], g["maxElapsedMs"] = (lvl_lbl if _SEV_RANK.get(lvl_lbl, 9) < _SEV_RANK.get(str(g.get("level")), 9) else g["level"]), int(g["count"]) + 1, max(float(g["maxElapsedMs"]), pel.safe_ts(ev.get("elapsedMs")) or 0.0)
        for field, val in (("oses", os_lbl), ("machines", m_lbl), ("sources", src_clean)):
            if isinstance((lst := g[field]), list) and val and val not in lst: lst.append(val)
        if ts >= float(g["latestTs"]):
            g["latestTs"], g["latestIso"], g["sampleMessage"] = ts, (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts)) if ts > 0.0 else ""), msg_clean[:400]
            if ev.get("traceback"): g["sampleTraceback"] = _sc(str(ev.get("traceback")))[:1200]
    return sorted(buckets.values(), key=lambda x: (_SEV_RANK.get(str(x.get("level")), 9), -int(x.get("count") or 0), -float(x.get("latestTs") or 0.0)))


def _ev_sig(ev: JsonMap) -> str: return hashlib.sha256(f"{ev.get('source') or ''}|{ev.get('component') or ''}|{ev.get('fingerprint') or ''}|{pel.redact_text(str(ev.get('message') or ''))[:160]}".encode("utf-8", errors="replace")).hexdigest()[:16]
def _src_fam(ev: JsonMap) -> str: return "cli" if str(ev.get("source") or "").startswith("cli-log") else "plugin"
def _wm_for_rows(rows: Sequence[Tuple[float, JsonMap]]) -> Tuple[float, Dict[str, int]]:
    if not rows: return 0.0, {}
    lat, cnt = max(t for t, _ in rows), {}
    for t, e in rows:
        if t == lat: sig = _ev_sig(e); cnt[sig] = cnt.get(sig, 0) + 1
    return lat, cnt


def local_watermark(events: Sequence[JsonMap], include_cli_logs: bool = True) -> Tuple[float, Dict[str, int], Dict[str, JsonMap]]:
    """Compute overall and per-source watermarks across local events for tie-safe summary merges."""
    by_fam: Dict[str, List[Tuple[float, JsonMap]]] = {f: [] for f in (("plugin", "cli") if include_cli_logs else ("plugin",))}; all_loc: List[Tuple[float, JsonMap]] = []
    for e in events:
        if e.get("machine") == "local": t = round(pel.safe_ts(e.get("ts")) or 0.0, 6); all_loc.append((t, e)); by_fam.setdefault(_src_fam(e), []).append((t, e))
    return (*_wm_for_rows(all_loc), {f: dict(zip(("latestTs", "counts"), _wm_for_rows(r))) for f, r in by_fam.items()})


def _filter_wm(rows: Sequence[JsonMap], cutoff: float, counts: Dict[str, int], has_wm: bool) -> List[JsonMap]:
    wm, out = dict(counts), []
    for e in rows:
        if (et := round(pel.safe_ts(e.get("ts")) or 0.0, 6)) > cutoff or (has_wm and et == cutoff and wm.get(_ev_sig(e), 0) <= 0): out.append(e)
        elif has_wm and et == cutoff: wm[_ev_sig(e)] -= 1
    return out


def clean_wm_counts(raw: pel.JsonVal) -> Dict[str, int]: return {k.lower(): v for k, v in raw.items() if isinstance(k, str) and _FP_HEX_RE.fullmatch(k.lower()) and isinstance(v, int) and not isinstance(v, bool) and v >= 0} if isinstance(raw, dict) else {}


def merge_local_into_snapshot(saved: JsonMap, local_events: Sequence[JsonMap], anonymize: bool = True) -> JsonMap:
    """Merge fresh local events into a saved fleet snapshot without double-counting."""
    out, scanned = dict(saved), ([m for m in saved["machinesScanned"] if isinstance(m, str) and m] if isinstance(saved.get("machinesScanned"), list) else []); has_local = ("local" in scanned) or (pel.anonymize_host("local") in scanned)
    tf = pel.safe_ts(saved.get("totalEvents")); saved_total, saved_groups, wms = (max(0, int(tf)) if tf is not None else 0), [dict(g) for g in (saved.get("groups") if isinstance(saved.get("groups"), list) else []) if isinstance(g, dict)], saved.get("localWatermarks")
    if not has_local or (saved_total == 0 and not saved_groups): fresh = list(local_events)
    elif isinstance(wms, dict):
        fresh = []
        for fam in ("plugin", "cli"):
            if not (f_evs := [e for e in local_events if _src_fam(e) == fam]): continue
            if not isinstance((ent := wms.get(fam)), dict): fresh.extend(f_evs); continue
            c_ts, c_cnt = round(max(0.0, pel.safe_ts(ent.get("latestTs")) or 0.0), 6), clean_wm_counts(ent.get("counts")); fresh.extend(f_evs if (c_ts == 0.0 and not c_cnt) else _filter_wm(f_evs, c_ts, c_cnt, True))
    else: lat = pel.safe_ts(saved.get("localLatestTs")); has_wm = lat is not None; fresh = _filter_wm(local_events, round(max(0.0, lat if has_wm else (pel.safe_ts(saved.get("collectedAt")) or 0.0)), 6), (clean_wm_counts(saved.get("localWatermarkCounts")) if has_wm else {}), has_wm)
    if not fresh: return out
    if not has_local: scanned.append("local")
    by_key = {f"{g.get('component') or 'unknown'}|{g.get('fingerprint') or ''}": g for g in saved_groups}
    for fg in aggregate_events(fresh, anonymize=anonymize):
        if (key := f"{fg.get('component') or 'unknown'}|{fg.get('fingerprint') or ''}") not in by_key: by_key[key] = fg; continue
        g = by_key[key]; gc, fc = pel.safe_ts(g.get("count")), pel.safe_ts(fg.get("count")); g["count"] = (max(0, int(gc)) if gc is not None else 0) + (max(0, int(fc)) if fc is not None else 0)
        g["level"], g["maxElapsedMs"] = (fg["level"] if _SEV_RANK.get(str(fg.get("level")), 9) < _SEV_RANK.get(str(g.get("level")), 9) else g["level"]), max(max(0.0, pel.safe_ts(g.get("maxElapsedMs")) or 0.0), max(0.0, pel.safe_ts(fg.get("maxElapsedMs")) or 0.0))
        for fld in ("oses", "machines", "sources"): g[fld] = list(dict.fromkeys([*(x for x in (g[fld] if isinstance(g.get(fld), list) else []) if isinstance(x, str) and x), *(x for x in (fg[fld] if isinstance(fg.get(fld), list) else []) if isinstance(x, str) and x)]))
        if (pel.safe_ts(fg.get("latestTs")) or 0.0) >= (pel.safe_ts(g.get("latestTs")) or 0.0): g.update({fld: fg[fld] for fld in ("latestTs", "latestIso", "sampleMessage", "sampleTraceback") if fg.get(fld)})
    merged = sorted(by_key.values(), key=lambda x: (_SEV_RANK.get(str(x.get("level")), 9), -int(pel.safe_ts(x.get("count")) or 0), -(pel.safe_ts(x.get("latestTs")) or 0.0)))
    out.update({"machinesScanned": scanned, "totalEvents": saved_total + len(fresh), "uniqueSignatures": len(merged), "groups": merged}); return out
