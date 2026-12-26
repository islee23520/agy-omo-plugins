#!/usr/bin/env python3
"""Secret, header, path, host, PII, and embedded/escaped JSON redaction + fingerprinting."""
from __future__ import annotations

from bisect import bisect_right; import hashlib, json, os, platform, re, socket, sys  # noqa: E401, E402
from typing import Callable, Dict, Final, List, Mapping, Optional, Sequence, Tuple, Union

if ("log_redactor_core" not in sys.modules or "log_redactor_shell" not in sys.modules) and "__file__" in globals():
    _HERE = os.path.dirname(os.path.abspath(__file__)); (sys.path.insert(0, _HERE) if _HERE not in sys.path else None)

import log_redactor_core as _c, log_redactor_shell as _sh  # noqa: E401, E402

JsonVal = Union[None, bool, int, float, str, list, dict]; JsonMap = Dict[str, JsonVal]
_SENSITIVE_KEY_RE = _c._SENSITIVE_KEY_RE; anonymize_host = _c.anonymize_host
_FP_NORM_RE: Final[Tuple[Tuple[re.Pattern[str], str], ...]] = ((re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}[\.\dZ+-]*", re.I), "<ts>"), (re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I), "<uuid>"), (re.compile(r"0x[0-9a-f]+", re.I), "<hex>"), (re.compile(r"\b\d+(?:\.\d+)?(?:ms|s)\b", re.I), "<dur>"), (re.compile(r"\bpid\s*[=:]?\s*\d+\b", re.I), "pid=<n>"), (re.compile(r"\.go:\d+\]"), ".go:<n>]"), (re.compile(r"tmp-[A-Za-z0-9._-]+"), "tmp-<x>"))


def _trim_path_end(s: str, start: int, end: int, for_span: bool = False, last_b: int = -2, last_c: int = -2) -> int:
    last_sep, (last_b, last_c) = max(s.rfind("/", start, end), s.rfind("\\", start, end)), ((s.rfind("]"), s.rfind("}")) if last_b == -2 else (last_b, last_c))
    if last_sep < start or (last_b <= last_sep and last_c <= last_sep): return end
    dec, pos, fails, first_fail, n = json.JSONDecoder(), last_sep + 1, 0, -1, len(s); na, nb = s.find("{", pos, end), s.find("[", pos, end)
    while pos < end and 0 <= (j := (r := _c._step_json_start(s, pos, na, nb))[0]) < end:
        na, nb = r[1], r[2]
        if j <= last_sep + 1 or not (s[j - 1].isspace() or s[j - 1] in ":=,;|([{") or (s[j] == "[" and (j >= last_b or j + 1 >= n or s[j + 1] not in ' \t\r\n]{["-0123456789tfn')) or (s[j] == "{" and (j >= last_c or j + 1 >= n or s[j + 1] not in ' \t\r\n}"')): pos = j + 1; continue
        try: obj, j_end = dec.raw_decode(s, j)
        except (RecursionError, ValueError) as exc:
            first_fail, fails = (j if first_fail == -1 else first_fail), fails + 1
            if isinstance(exc, RecursionError) or fails >= 64: return (j if isinstance(exc, RecursionError) else first_fail) if for_span else end
            pos = j + 1; continue
        if isinstance(obj, (dict, list)) and (j_end > end or (j_end == end and _c._POST_JSON_OK.match(s, j_end))) and (t := last_sep + 1 + len(s[last_sep + 1:j].rstrip(" \t\r\n,;"))) > last_sep + 1: return t
        pos = max(j + 1, j_end)
    return end


def _decode_sens_keys(text: str) -> str:
    out: List[str] = []; emit, scan, n = 0, 0, (len(text) if ("\\u" in text and '"' in text) else 0)
    while scan < n and (q := text.find('"', scan)) != -1:
        if (q - len(text[:q].rstrip("\\"))) % 2 == 1: scan = q + 1; continue
        qe, found = _c._q_end(text, q + 1, n, '"', True); scan = qe + 1
        if found and (k := scan + len(text[scan:]) - len(text[scan:].lstrip(" \t\r\n"))) < n and text[k] in ":=" and "\\u" in text[q + 1:qe]:
            try: dec_k = json.loads(text[q:scan])
            except ValueError: dec_k = None
            if isinstance(dec_k, str) and (_SENSITIVE_KEY_RE.search(dec_k) or _c._HOST_KEY_RE.search(dec_k)): out.extend((text[emit:q], json.dumps(dec_k, ensure_ascii=False))); emit = scan
    return "".join(out) + text[emit:] if out else text


def _hdr_extent(s: str, val_start: int, q: str, n: int, dec: Optional[json.JSONDecoder], na: int = -1, nb: int = -1, lb: int = -1, lc: int = -1, trunc: bool = False) -> Tuple[int, str, int, int]:
    _le = lambda st: _c._q_end(s, st, n, q, False, False, True, trunc) if q else ((n if (nl := s.find("\n", st)) == -1 else nl), False)
    tail, closed = _le(val_start); p, fails = val_start, 0
    while True:
        if tail >= n or closed:
            e, cq = (tail + 1, s[tail]) if closed else (tail, "")
            if closed and e < n and not s[e].isspace() and s[e] not in "\r\n;|&]),}<>" and (s[e] not in _c._PS_Q or not _c._is_outer_close(s, e, n) or (e + 1 < n and s[e + 1] not in "\r\n" and (je := _c._q_end(s, e + 1, n, s[e], False, False, True, trunc))[1] and s[e + 1:je[0]].lstrip()[:1] not in ";|&-")): e = _sh._read_sh_word(s, e, n, True, trunc)[0]
            return e, cq, na, nb
        while dec is not None and p < tail and 0 <= (k := (r := _c._step_json_start(s, p, na, nb))[0]) < tail:
            na, nb = r[1], r[2]
            if (k >= lb if s[k] == "[" else k >= lc): return n, "", na, nb
            try: _, ke = dec.raw_decode(s, k)
            except (RecursionError, ValueError) as exc:
                if isinstance(exc, RecursionError) or _c._close_delim(s, k, tail, False) < 0 or (fails := fails + 1) >= 64: return n, "", na, nb
                p = k + 1; continue
            p = max(k + 1, ke)
            if ke > tail:
                tail, closed = _le(ke)
                if tail >= n or closed: break
        if tail >= n or closed: continue
        if tail + 1 < n and s[tail + 1].isspace() and s[tail + 1] not in "\r\n": p = tail + 1; tail, closed = _le(p); continue
        return tail, "", na, nb


def _scrub_headers(s: str, trunc: bool = False) -> str:
    out: List[str] = []; p, n, hm = 0, len(s), (_c._HDR_START_RE.search(s, 0) if (":" in s or ("=" in s and ("digest" in (sl := s.lower()) or "aws4" in sl))) else None)
    while hm is not None: hend, cq, _, _ = _hdr_extent(s, hm.end(), hm.group("q") or "", n, None, -1, -1, -1, -1, trunc); out.extend((s[p:hm.end()], "<redacted>", cq)); p = hend; hm = _c._HDR_START_RE.search(s, p)
    return "".join(out) + s[p:] if out else s


def _next_esc_str(s: str, p: int, n: int, es_s: List[int], es_m: List[Tuple[int, int]]) -> Optional[Tuple[int, int, str]]:
    while p < n and (q := s.find('"', p)) != -1:
        if (q - len(s[:q].rstrip("\\"))) % 2 == 1: p = q + 1; continue
        qe, found = _c._q_end(s, q + 1, n, '"', True)
        if not found or qe - q > 8192 or ('\\"' not in s[q + 1:qe] and not ('\\\\' in s[q + 1:qe] and "Command '" in s[q + 1:qe])): p = (qe + 1) if not found else (q + 1); continue
        try: inner = json.loads(s[q:qe + 1])
        except ValueError: inner = None
        if isinstance(inner, str) and not _in_spans(es_s, es_m, q, qe + 1): return q, qe + 1, inner
        p = qe + 1
    return None


def _merge_spans(raw: List[Tuple[int, int]]) -> Tuple[List[int], List[Tuple[int, int]]]:
    merged: List[Tuple[int, int]] = []; [merged.__setitem__(-1, (merged[-1][0], max(merged[-1][1], b))) if (merged and a <= merged[-1][1]) else merged.append((a, b)) for a, b in sorted(raw)]
    return [a for a, _ in merged], merged


def _in_spans(starts: List[int], merged: List[Tuple[int, int]], lo: int, hi: int, strict_hi: bool = False) -> bool: i = bisect_right(starts, lo) - 1; return i >= 0 and (hi < merged[i][1] if strict_hi else hi <= merged[i][1])


def build_host_matcher(raw_hosts: Sequence[str], skip_generic: bool = False) -> Tuple[Optional[re.Pattern[str]], Dict[str, str]]:
    cmap = {c.lower(): anonymize_host(c) for raw in raw_hosts for hs in [(raw or "").strip()] if hs for c in (hs, hs.split(".", 1)[0] if "." in hs else "") if c and c.lower() not in (_c._GENERIC_HOSTS if skip_generic else ("local", "unknown")) and not re.fullmatch(r"host-[0-9a-f]{8}", c, re.I)}
    return (re.compile(rf"(?:{_c._PH_RE}|(?<![A-Za-z0-9])(?:{'|'.join([*(re.escape(h) for h in sorted(cmap, key=len, reverse=True) if len(h) > 13), r'host-[0-9a-f]{8}', *(re.escape(h) for h in sorted(cmap, key=len, reverse=True) if len(h) <= 13)])})(?![A-Za-z0-9]))", re.I), cmap) if cmap else (None, {})


def _host_pats() -> Tuple[Optional[re.Pattern[str]], Dict[str, str]]: return build_host_matcher([platform.node(), socket.gethostname()], True)


def _redact_leaf(text: str, oq: str = "", uq: bool = False, host_pats: Optional[Tuple[Optional[re.Pattern[str]], Dict[str, str]]] = None, truncated: bool = False, ic: bool = False, br: int = 0, depth: int = 0, sh_depth: int = 0) -> str:
    out = str(text or ""); out = out.encode("utf-8", errors="replace").decode("utf-8") if not out.isascii() else out; ol, has_url = out.lower(), ("://" in out)
    for pat, repl in ((_c._PRE_KV_PATS[0],) if "PRIVATE KEY" in out else ()) + (_c._PRE_KV_PATS[1:6] if has_url else ()) + (_c._PRE_KV_PATS[6:] if any(k in ol for k in ("#t=", "aiza", "gh", "github_pat_", "sk-", "xox", "xapp-", "bearer", "basic")) else ()): out = pat.sub(repl, out)
    if truncated and has_url: out = _c._TRUNC_URL_RE.sub(r"\1<redacted>", out)
    if has_url: out = _c._PRIV_HTTP_HOST_RE.sub(lambda m: m.group(1) + (_c._anon_host_str(m.group(2), True) or m.group(2)), _c._DB_URL_HOST_RE.sub(lambda m: m.group(1) + ",".join(_c._anon_host_str(h) or h for h in m.group(2).split(",")), out))
    if ("%" in out or "&#" in out or "&amp" in ol) and "?" in out: out = _c._URL_PCT_Q_RE.sub(lambda m: (m.group(1) + "<redacted>") if ((m.group(1).startswith("?") or ((qp := out.rfind("?", 0, m.start())) != -1 and not any(ch in out[qp + 1:m.start()] for ch in " \t\r\n\"'<>"))) and ((dk := re.sub(r"%([0-9A-Fa-f]{2})", lambda x: chr(int(x.group(1), 16)), m.group(2) or m.group(3))).lower() in ("sig", "signature", "sas", "hmac", "auth") or _SENSITIVE_KEY_RE.search(dk))) else m.group(0), out)
    if any(k in ol for k in ("sudo", "doas", "wsl", "hc")) or (any(c in ol for c in "sdwh") and any(ch in out for ch in "\"'\\^`\u2018\u2019\u201c\u201d")): out = _c._scrub_wrap_cmds(out)
    if "@" in out or "ssh" in ol or "scp" in ol or "sftp" in ol or ("s" in ol and any(ch in out for ch in "\"'\\^`\u2018\u2019\u201c\u201d")): out = _c._scrub_ssh(out)
    if any(k in ol for k in ("dial", "read", "write", "connect", "lookup", "getaddrinfo", "ping", "resolve", "host", "server", "name", "***")): out = _c._NET_DIAG_HOST_RE.sub(lambda m: (m.group(1) + m.group(2) + "->".join(_c._anon_host_str(p, True) or p for p in m.group(3).split("->"))) if m.group(1) else ((m.group(4) + (_c._anon_host_str(m.group(5), True) or m.group(5)) + ((m.group(6) + (_c._anon_host_str(m.group(7), True) or m.group(7))) if m.group(6) else "")) if m.group(4) else (m.group(8) + (((_c._anon_host_str(m.group(9), True) or m.group(9)) + " ") if m.group(9) else "") + m.group(10) + (_c._anon_host_str(m.group(11), True) or m.group(11)))), out)
    out = _c._scrub_all_kv(_scrub_headers(out, truncated), oq, uq, ic, br, truncated)
    if br == 0: out = _sh.scrub_shell_opts(out, ic, depth, redact_text, oq, sh_depth, truncated)
    has_sl = "/" in out or "\\" in out
    for pat, repl in ((_c._POST_KV_PATS[0],) if "-" in out else ()) + ((_c._POST_KV_PATS[1],) if "@" in out else ()) + ((_c._POST_KV_PATS[2],) if "." in out else ()) + ((_c._POST_KV_PATS[3],) if ":" in out else ()) + ((_c._POST_KV_PATS[4:] + _c._QUOTED_PATH_PATS) if has_sl else ()): out = pat.sub(repl, out)
    if has_sl and ("/" in out or "\\" in out):
        for pat, repl in _c._UNQUOTED_PATH_PATS: out = pat.sub(lambda m, _s=out, _r=repl, _lb=out.rfind("]"), _lc=out.rfind("}"): _r + _s[_trim_path_end(_s, m.start(), m.end(), False, _lb, _lc):m.end()], out)
    out = _c._TID_PATS[1][0].sub(_c._TID_PATS[1][1], _c._TID_PATS[0][0].sub(_c._TID_PATS[0][1], _scrub_hc_cmds(_c._scrub_cli_fnames(out)))); hpat, hmap = _host_pats() if host_pats is None else host_pats
    return hpat.sub(lambda m: hmap.get(m.group(0).lower(), m.group(0)), out) if (hpat is not None and any(h in out.lower() for h in hmap)) else out


def _scrub_hc_cmds(s: str) -> str:
    out: List[str] = []; pos, n = 0, (len(s) if "hc" in s.lower() else 0)
    for m in (_c._HC_CMD_HEAD_RE.finditer(s) if n else ()):
        if m.start() < pos: continue
        j, q, eq, end_lim = m.end(), "", False, min(n, m.start() + 4096)
        while j < end_lim:
            if (c := s[j]) in "\r\n":
                k = j + (2 if c == "\r" and j + 1 < end_lim and s[j + 1] == "\n" else 1); k2, p0 = k + len(s[k:end_lim]) - len(s[k:end_lim].lstrip(" \t")), j - 1 - (len(s[m.end():j]) - len(s[m.end():j].rstrip(" \t"))); ps = next((x for x in range(p0, max(m.end() - 1, p0 - 32), -1) if s[x].isspace() or s[x] in ";&|"), max(m.end() - 1, p0 - 32)); ptok, k3 = (s[ps + 1:p0 + 1].strip("\"'\\") if p0 >= m.end() else ""), k2 + (2 if s[k2:k2 + 2] in ('\\"', "\\'") else (1 if k2 < end_lim and s[k2] in "\"'" else 0))
                if not ((p0 >= m.end() and s[p0] in "\\^`") or (k2 < end_lim and s[k2] not in "\r\n" and (k2 > k or (ptok.startswith("-") and "=" not in ptok and ptok.lstrip("-").lower() in _c._HC_VAL_OPTS))) or (k3 < end_lim and (s[k3] == "-" or _c._HC_TID_TOK_RE.match(s, k3) is not None))): break
                q, eq, j = "", False, k2; continue
            if q and ((eq and c == "\\" and j + 1 < end_lim and s[j + 1] == '"') or (not eq and c == "\\" and q == '"' and j + 1 < end_lim and s[j + 1] not in "\r\n")): q, eq, j = ("", False, j + 2) if eq else (q, eq, j + 2); continue
            if not q and c in ";&|": break
            q, eq, j = (("" if (not eq and c in (q if q in "\"'" else (_c._PS_DQ if q in _c._PS_DQ else _c._PS_SQ))) else q), eq, j + 1) if q else ((('"', True, j + 2) if s[j + 1] == '"' else (q, eq, j + 2)) if (c == "\\" and j + 1 < end_lim and s[j + 1] not in "\r\n") else ((c, False, j + 1) if c in _c._PS_Q else (q, eq, j + 1)))
        out.extend((s[pos:m.start()], _c._HC_TID_TOK_RE.sub("<terminal>", s[m.start():j]))); pos = j
    out2, pos, lim, s, n = [], 0, 0, ("".join(out) + s[pos:] if out else s), (len(s) if (n and "[" in s) else 0)
    for m in (_c._HC_ARGV_HEAD_RE.finditer(s) if (n and "[" in s) else ()):
        if m.start() < lim: continue
        j, q, eq, qs, sub_p, end_lim = m.end(), "", False, 0, -1, min(len(s), m.start() + 4096)
        while j < end_lim and ((c := s[j]) != "]" or q): sub_p, q, eq, qs, j = (((((j + 2) if (sub_p == -1 and s[qs:j].lower() in _c._HC_SUBCMDS) else sub_p), "", False, qs, j + 2) if eq else (sub_p, q, eq, qs, j + 2)) if (q and ((eq and c == "\\" and j + 1 < end_lim and s[j + 1] == q) or (not eq and c == "\\" and j + 1 < end_lim and s[j + 1] not in "\r\n"))) else (((((j + 1) if (sub_p == -1 and s[qs:j].lower() in _c._HC_SUBCMDS) else sub_p), "", eq, qs, j + 1) if c == q else (sub_p, q, eq, qs, j + 1)) if q else ((sub_p, c, (j > 0 and s[j - 1] == "\\"), j + 1, j + 1) if c in "\"'" else (sub_p, q, eq, qs, j + 1))))
        lim = j + (1 if j < end_lim and s[j] == "]" else 0); pos = lim if (sub_p != -1 and (out2.extend((s[pos:sub_p], _c._HC_TID_TOK_RE.sub("<terminal>", s[sub_p:lim]))) or True)) else pos
    return "".join(out2) + s[pos:] if out2 else s


def _redact_seq(items: Sequence[JsonVal], depth: int, item_fn: Callable[[JsonVal, int], JsonVal]) -> List[JsonVal]:
    _whead = lambda x: ("env" if ("=" in x and not x.startswith(("=", "-")) and x.split("=", 1)[0].isidentifier()) else (b if (b := _c._cbase(x)) in _c._WRAP_SPEC else "")); _sh_cp = lambda x: x in _c._SH_CF_KW or ("=" in x and not x.startswith(("=", "-")) and x.split("=", 1)[0].isidentifier())
    it0 = items[0].lstrip("(") if (items and isinstance(items[0], str)) else ""; out: List[JsonVal] = []; prev_flag, cmd0_b, ssh_seen, ssh_done, ssh_eo, in_rem, skip_rd = "", (_c._cbase(it0) if it0 else ""), False, False, False, False, False; w_cmd = _whead(it0) if it0 else ""; cmd_pos = bool(items and isinstance(items[0], str) and not w_cmd and (not it0 or _sh_cp(it0) or _c._SH_REDIR_RE.fullmatch(it0)))
    ssh_i, ssh_cmd = _c._unwrap_ssh_argv(items); is_curl, is_ssh, is_scp, cmd_b, sub_i = any(isinstance(x, str) and _c._cbase(x.lstrip("(")) == "curl" for x in items[:10]), ssh_i >= 0, ssh_cmd == "scp", (ssh_cmd if ssh_i >= 0 else cmd0_b), (next((k for k in range(1, min(len(items) - 1, 7)) if isinstance(items[k], str) and items[k].lower() in _c._HC_SUBCMDS), -1) if (len(items) >= 3 and cmd0_b == "hc") else -1)

    def _step_tok(idx_cur: int, t: str, in_tail: bool = False) -> None:
        nonlocal ssh_i, ssh_cmd, is_scp, cmd_b, ssh_seen, ssh_done, ssh_eo, prev_flag, w_cmd, cmd_pos, is_curl
        if in_tail and prev_flag: prev_flag = ""; return
        if in_tail and not ssh_done:
            if not ssh_eo and (t == "--" or (t.startswith("-") and len(t) >= 2 and not t.startswith("--") and (pf := _c._parse_ssh_flag(t, cmd_b)) is not None)): ssh_eo, ssh_done, prev_flag = (True if t == "--" else ssh_eo), (ssh_done if t == "--" else (not is_scp and not ssh_seen and "V" in pf[0][1:] if not pf[1] else ssh_done)), ("" if (t == "--" or not pf[1] or pf[2]) else (f"s:{pf[1]}" if (pf[1] in "oJ" or (cmd_b == "ssh" and pf[1] in "lb")) else ("s:F" if (cmd_b == "ssh" and pf[1] in "LRDW") else "s:-"))); return
            if ssh_seen and not is_scp: ssh_done, cmd_pos = True, True
            else: ssh_seen = (not is_scp); return
        at_c = bool((in_tail or idx_cur > 0) and ((not w_cmd and cmd_pos) or (w_cmd and (w_cmd in ("_next", "timeout_dur") or not (t.startswith("-") or (w_cmd == "hc" and (t.lower() in ("exec", "run", "file", "write") or t.lower() in _c._HC_SUBCMDS)) or (w_cmd in ("env", "sudo", "doas") and "=" in t and not t.startswith("=")))))))
        if (at_c or (not in_tail and idx_cur == 0)) and t.startswith("(") and not (t := t.lstrip("(")): return
        if (at_c or (not in_tail and idx_cur == 0)) and not w_cmd and (rm := _c._SH_REDIR_RE.fullmatch(t)): prev_flag = "" if rm.group(1) else "skip"; return
        if is_ssh and at_c and (sc := _c._ssh_tok_cmd(t)) and w_cmd not in ("timeout_dur", "timeout"): ssh_i, ssh_cmd, is_scp, cmd_b, ssh_seen, ssh_done, ssh_eo, prev_flag, w_cmd, cmd_pos = idx_cur, sc, (sc == "scp"), sc, False, False, False, "", "", False; return
        if at_c: is_curl, w_cmd = (is_curl or _c._cbase(t) == "curl"), ("_next" if (w_cmd in ("timeout_dur", "timeout") and not t.startswith("-")) else ("" if (not in_tail and is_ssh and idx_cur == ssh_i) else _whead(t))); cmd_pos = (not w_cmd) and _sh_cp(t)
        if not in_tail and idx_cur == ssh_i: prev_flag, w_cmd, cmd_pos = "", "", False; return
        if w_cmd and w_cmd not in ("_next", "timeout_dur") and (t == "--" or (w_cmd == "wsl" and t in ("-e", "--exec"))): w_cmd, prev_flag = ("timeout_dur" if w_cmd == "timeout" else "_next"), ""; return
        if w_cmd and w_cmd not in ("_next", "timeout_dur") and t.startswith("-"):
            if (w_cmd == "hc" and t == "--on") or (w_cmd in ("sudo", "doas", "wsl") and not t.startswith("--") and len(t) >= 2 and next((k for k in range(1, len(t)) if t[k] in _c._WRAP_SPEC[w_cmd][0]), -1) == len(t) - 1) or _c._wrap_takes_arg(t, _c._WRAP_SPEC[w_cmd][0], _c._WRAP_SPEC[w_cmd][1]): prev_flag = "host" if ((w_cmd == "hc" and t.lower() == "--on") or (w_cmd == "sudo" and (t.lower() == "--host" or (not t.startswith("--") and t[-1] == "h")))) else ("acct" if ((w_cmd == "sudo" and (t.lower() in ("--user", "--other-user") or (not t.startswith("--") and t[-1] in "uU"))) or (w_cmd == "wsl" and (t.lower() == "--user" or (not t.startswith("--") and t[-1] == "u"))) or (w_cmd == "doas" and not t.startswith("--") and t[-1] == "u")) else "skip"); return
        if (cm0 := _c._parse_curl_u(t, is_curl) if (len(t) >= 2 and t[0] == "-" and not t.startswith("--")) else None) is not None and not cm0[1]: prev_flag = "user"
        else: fl0 = t[2:].lower() if (t.startswith("--") and len(t) > 2 and t[2].isalpha() and "=" not in t) else ""; prev_flag = "acct" if (fl0 and _c._ACCT_KEY_RE.search(fl0)) else ("sens" if (fl0 and _SENSITIVE_KEY_RE.search(fl0)) else ("host" if (fl0 and _c._HOST_KEY_RE.search(fl0)) else ""))

    def _adv_tail(idx_cur: int, tail_txt: str, reset: bool = True) -> None:
        nonlocal prev_flag, w_cmd, ssh_done, cmd_pos, skip_rd, in_rem; j, m, in_rem = 0, len(tail_txt), True; w_cmd, prev_flag, ssh_done, cmd_pos, skip_rd = ("", "", True, True, False) if reset else (w_cmd, prev_flag, ssh_done, cmd_pos, skip_rd)
        while j < m:
            if not skip_rd and (rd := _c._skip_sh_redirs(tail_txt, j, m))[0] > j: j, skip_rd = rd
            elif (rw := _c._read_ssh_word(tail_txt, j, m)) is None: j += 1
            elif skip_rd: j, skip_rd = rw[1], False
            else: j = rw[1]; (None if (j < m and tail_txt[j] in "<>" and (not (wt := rw[3].lstrip("(") if rw[3].startswith("(") else rw[3]) or wt.isdigit() or wt == "&")) else _step_tok(idx_cur, rw[3], True))

    for idx, v in enumerate(items):
        rem_arg = in_rem or (is_ssh and idx > ssh_i and not ssh_done and ssh_seen and not is_scp and not prev_flag.startswith("s:")); fs, ls = _c._unq_sh_seps(v) if (rem_arg and isinstance(v, str)) else (-1, -1); hd, rst, rd_pre = ((v[:fs], v[fs:], "") if (fs != -1 and isinstance(v, str)) else (v, "", ""))
        _emit = lambda r: (out.append((rd_pre + str(r) + str(item_fn(rst, depth + 1))) if (fs != -1 or rd_pre) else r), _adv_tail(idx, v[ls:]) if (ls != -1 and isinstance(v, str)) else None)
        if rem_arg and isinstance(hd, str):
            if skip_rd: skip_rd, in_rem = False, True; _emit(item_fn(hd, depth + 1)); continue
            if (hd_r := hd.lstrip("(") if hd.startswith("(") else hd) and (rd := _c._skip_sh_redirs(hd_r, 0, len(hd_r)))[0] > 0:
                if rd[0] >= len(hd_r): skip_rd, in_rem = rd[1], True; _emit(item_fn(hd, depth + 1)); continue
                k_sp = len(hd) - len(hd_r) + rd[0]; k_sp2 = k_sp + len(hd[k_sp:]) - len(hd[k_sp:].lstrip(" \t")); rd_pre, hd, in_rem = str(item_fn(hd[:k_sp2], depth + 1)), hd[k_sp2:], True
        if is_ssh and idx > ssh_i and isinstance(v, str) and isinstance(hd, str):
            if prev_flag.startswith("s:"): fl = prev_flag[2:]; prev_flag = ""; sc_hd = item_fn(_c._scrub_ssh_fv(fl, hd), depth + 1) if fl in ("o", "J", "F") else ((_c._scrub_ssh_fv(fl, hd) or item_fn(hd, depth + 1)) if fl in ("l", "b") else item_fn(hd, depth + 1)); _emit(sc_hd); continue
            if not ssh_done:
                if not ssh_eo and hd.startswith("-") and len(hd) >= 2:
                    if hd == "--": ssh_eo = True; _emit(hd); continue
                    if not hd.startswith("--") and (pf := _c._parse_ssh_flag(hd, cmd_b)) is not None and not (rem_arg and pf[2] and pf[2][0] in " \t<>"):
                        if not pf[1] or not pf[2]: ssh_done, prev_flag = (not is_scp and not ssh_seen and "V" in pf[0][1:] if not pf[1] else ssh_done), ("" if not pf[1] else (f"s:{pf[1]}" if (pf[1] in "oJ" or (cmd_b == "ssh" and pf[1] in "lb")) else ("s:F" if (cmd_b == "ssh" and pf[1] in "LRDW") else "s:-"))); _emit(hd); continue
                        fl = pf[1] if (pf[1] in "oJ" or (cmd_b == "ssh" and pf[1] in "lbLRDW")) else ""; _emit(pf[0] + (("<redacted>" if fl == "l" else (_c._anon_host_str(pf[2], True) or str(item_fn(pf[2], depth + 1)))) if fl in ("l", "b") else str(item_fn(_c._scrub_ssh_fv(fl, pf[2]) if fl else pf[2], depth + 1)))); continue
                    if not (rem_arg and (" " in hd or "\t" in hd or ">" in hd or ("<" in hd and not any(t in hd for t in _c._PH_TAGS)))): _emit(item_fn(hd, depth + 1)); continue
                elif ssh_seen and not is_scp: ssh_done, cmd_pos, in_rem = True, True, True
                elif (sr := _c._scrub_ssh_pos(hd, cmd_b)): ssh_seen = (not is_scp); _emit(sr); continue
                else: ssh_seen, ssh_done, cmd_pos, in_rem = (not is_scp), (not is_scp), (ls != -1), (in_rem or not is_scp)
        if prev_flag and isinstance(v, str) and isinstance(hd, str):
            if prev_flag == "skip" or not _c._is_next_opt(hd, prev_flag == "host", is_curl):
                nv = item_fn(hd, depth + 1) if prev_flag == "skip" else ("<redacted>" if (prev_flag == "sens" or (prev_flag == "user" and _c._is_user_val(hd))) else (_c._user_repl(hd) if (prev_flag == "acct" and _c._USER_NONCRED_RE.match(hd) is None) else (_anon_host_val(hd, depth + 1) if prev_flag == "host" else None)))
                if nv is not None: prev_flag = ""; _emit(nv); continue
            prev_flag = ""
        if sub_i != -1 and idx > sub_i and isinstance(v, str) and _c._HC_TID_FULL_RE.fullmatch(v.strip()): out.append("<terminal>"); continue
        if w_cmd in ("sudo", "doas", "wsl") and isinstance(hd, str) and hd.startswith("-") and not hd.startswith("--") and len(hd) >= 2 and (wi := next((k for k in range(1, len(hd)) if hd[k] in _c._WRAP_SPEC[w_cmd][0]), -1)) != -1 and wi < len(hd) - 1 and hd[wi] in ("u" if w_cmd == "wsl" else "uUh") and not (rem_arg and hd[wi + 1] in " \t<>"): av = hd[wi + 1:]; _emit((hd[:wi + 1] + (_c._anon_host_str(av) or av)) if hd[wi] == "h" else ((hd[:wi + 1] + _c._user_repl(av)) if _c._USER_NONCRED_RE.match(av) is None else item_fn(hd, depth + 1))); continue
        if isinstance(hd, str) and len(hd) >= 2 and hd[0] == "-" and not hd.startswith("--") and (cm := _c._parse_curl_u(hd, is_curl)) is not None and cm[1] and not (rem_arg and cm[1][0] in " \t<>") and _c._is_user_val(cm[1]): _emit(f"-{cm[0]}<redacted>"); continue
        if isinstance(hd, str) and hd.startswith("--") and "=" in hd:
            fk, fv = hd[2:].split("=", 1); flk = fk.lower(); hr = _c._anon_host_str(fv) if ((w_cmd == "hc" and flk == "on") or (w_cmd == "sudo" and flk == "host") or _c._HOST_KEY_RE.search(fk)) else ""; is_id = ((w_cmd == "sudo" and flk in ("user", "other-user")) or (w_cmd == "wsl" and flk == "user") or (_SENSITIVE_KEY_RE.search(fk) and (flk not in ("user", "proxy-user") or _c._USER_NONCRED_RE.match(fv) is None)))
            if hr or (is_id and (_c._USER_NONCRED_RE.match(fv) is None or flk not in ("user", "proxy-user"))): _emit(f"--{fk}={hr or (_c._user_repl(fv) if (flk in ('user', 'other-user') or _c._ACCT_KEY_RE.search(fk)) else '<redacted>')}"); continue
        is_mfrag = rem_arg and isinstance(hd, str) and (" " in hd or "\t" in hd or ">" in hd or ("<" in hd and not any(t in hd for t in _c._PH_TAGS)))
        ctx_p = (cmd_b if (is_ssh and not ssh_done) else (w_cmd if w_cmd in ("sudo", "doas", "wsl", "hc") else "")) if is_mfrag else ""
        sc_v = (str(item_fn(f"{ctx_p} {hd}", depth + 1))[len(ctx_p) + 1:] if ctx_p else str(item_fn(hd, depth + 1))) if (rd_pre or ctx_p) else item_fn(v, depth + 1)
        out.append((rd_pre + str(sc_v) + (str(item_fn(rst, depth + 1)) if fs != -1 else "")) if (rd_pre or (ctx_p and fs != -1)) else sc_v)
        if isinstance(v, str): (_adv_tail(idx, v[ls:], True) if (rem_arg and ls != -1) else (_adv_tail(idx, hd, False) if (is_mfrag and isinstance(hd, str) and ((not w_cmd and cmd_pos) or bool(w_cmd) or is_curl or not ssh_done)) else _step_tok(idx, hd if isinstance(hd, str) else v, False)))
    return out


def _anon_host_val(val: JsonVal, depth: int = 0) -> JsonVal:
    if (isinstance(val, float) and not (val == val and abs(val) != float("inf"))) or depth > 4: return None if isinstance(val, float) else "<redacted>"
    return (hr if (hr := _c._anon_host_str(val)) else (val.strip().lower() if _c._ANON_HOST_RE.fullmatch(val.strip()) else val)) if isinstance(val, str) else ([_anon_host_val(x, depth + 1) for x in val[:32]] if isinstance(val, (list, tuple)) else ({redact_text(str(k))[:64]: _anon_host_val(v, depth + 1) for k, v in val.items()} if isinstance(val, Mapping) else (val if (isinstance(val, (int, float, bool)) or val is None) else anonymize_host(str(val)))))


def _redact_json_node(val: JsonVal, depth: int = 0) -> JsonVal:
    if depth > 4: return "<redacted>" if (isinstance(val, (dict, list, tuple)) or (isinstance(val, str) and ("{" in val or "[" in val or '\\"' in val or "Command '" in val))) else (_redact_leaf(val, "", False, None, False, False, 0, 4)[:200] if isinstance(val, str) else val)
    if isinstance(val, dict): return {redact_text(str(k), depth + 1): ((_c._user_repl(v) if (isinstance(v, str) and _c._ACCT_KEY_RE.search(str(k))) else "<redacted>") if _SENSITIVE_KEY_RE.search(str(k)) else (_anon_host_val(v, depth + 1) if _c._HOST_KEY_RE.search(str(k)) else ("<terminal>" if (isinstance(v, str) and _c._TID_KEY_RE.fullmatch(str(k)) and _c._HC_TID_FULL_RE.fullmatch(v.strip())) else _redact_json_node(v, depth + 1)))) for k, v in val.items()}
    return (_redact_seq(val, depth, _redact_json_node) if val else []) if isinstance(val, list) else (redact_text(val, depth + 1) if isinstance(val, str) else val)


def redact_text(text: str, depth: int = 0, truncated: bool = False, sh_depth: int = 0) -> str:
    """Scrub tokens, headers, UUIDs, emails, private IPs, paths, terminal IDs, and JSON secrets."""
    try: return _redact_text(text, depth, truncated, sh_depth)
    finally: _c._clear_tls() if (depth == 0 and sh_depth == 0) else None


def _redact_text(text: str, depth: int = 0, truncated: bool = False, sh_depth: int = 0) -> str:
    raw0 = str(text or ""); raw0 = raw0.encode("utf-8", errors="replace").decode("utf-8") if not raw0.isascii() else raw0; s = _scrub_hc_cmds(_c._scrub_cli_fnames(_decode_sens_keys(raw0))); s = _c._PRE_KV_PATS[0][0].sub(_c._PRE_KV_PATS[0][1], s) if "PRIVATE KEY-----" in s else s
    has_esc, has_cpe = ('\\"' in s or ('\\\\' in s and "Command '" in s)), "Command '" in s
    if ("{" not in s and "[" not in s and not has_esc and not has_cpe) or depth >= 4: return _redact_leaf(s, "", False, None, truncated, False, 0, depth, sh_depth) if ("{" not in s and "[" not in s and not has_esc and not has_cpe) else "<redacted>"
    hp, lb, lc = _host_pats(), s.rfind("]"), s.rfind("}")
    raw_spans = ([m.span() for p, _ in _c._QUOTED_PATH_PATS for m in p.finditer(s)] + [(m.start(), _trim_path_end(s, m.start(), m.end(), True, lb, lc)) for p, _ in _c._UNQUOTED_PATH_PATS for m in p.finditer(s)]) if ("/" in s or "\\" in s) else []
    sp_s, sp_m = _merge_spans(raw_spans); dec, out, pos, scan, n, fails, has_kv, cc = json.JSONDecoder(), [], 0, 0, len(s), 0, (":" in s or "=" in s or "--" in s), [-1, -1, 0]; hm = _c._HDR_START_RE.search(s, 0) if (":" in s or "=" in s) else None
    km, oq, uq, oq_p, ic, br = _c._next_sens_kv(s, 0, dec, "", False, 0, False, 0, truncated, cc) if has_kv else (None, "", False, 0, False, 0); ssh_raw: List[Tuple[int, int]] = []; (_c._scrub_ssh(s, -1, ssh_raw) if (has_esc and ("@" in s or any(k in (sl := s.lower()) for k in ("ssh", "scp", "sftp")) or ("s" in sl and any(ch in s for ch in "\"'\\^`\u2018\u2019\u201c\u201d")))) else None); es_s, es_m = _merge_spans(ssh_raw)
    eq, cm, sc_c, sh_hits, sh_i = (_next_esc_str(s, 0, n, es_s, es_m) if has_esc else None), (_sh.next_cpe(s, 0, n) if has_cpe else None), [None], _sh.sh_opt_hits(s, False, depth, None, "", sh_depth, truncated), 0; sc = _sh.next_sh_c(s, 0, n, sc_c) if any(ch in s for ch in _c._PS_Q) else None; poq, puq, pic, pbr, na, nb = "", False, False, 0, s.find("{", 0), s.find("[", 0)

    def _emit_pre(cut: int) -> None:
        nonlocal poq, puq, pic, pbr
        if cut > pos: seg = s[pos:cut]; o0, u0, b0 = poq, puq, pbr; out.append(seg if not seg.strip() else _redact_leaf(seg, o0, u0, hp, False, pic, b0, depth, sh_depth)); poq, puq, pic, pbr = _c._advance_ctx(seg, 0, len(seg), o0, u0, pic, b0)

    while scan < n:
        hm = _c._HDR_START_RE.search(s, scan) if (hm is not None and hm.start() < scan) else hm; eq = _next_esc_str(s, scan, n, es_s, es_m) if (eq is not None and eq[0] < scan) else eq
        cm = _sh.next_cpe(s, scan, n) if (cm is not None and cm[0] < scan) else cm; sc = _sh.next_sh_c(s, scan, n, sc_c) if (sc is not None and sc[0] < scan) else sc
        idx, na, nb = _c._step_json_start(s, scan, na, nb)
        cands = [x for x in (idx, hm.start() if hm is not None else -1, eq[0] if eq is not None else -1, cm[0] if cm is not None else -1, sc[0] if sc is not None else -1) if x != -1]
        tgt = min(cands) if cands else -1
        while km is not None and (km[0] < scan or (tgt != -1 and km[2] <= tgt and _c._CONN_KEY_RE.match(s, km[0]) is None)): km, oq, uq, oq_p, ic, br = _c._next_sens_kv(s, max(scan, km[2]), dec, oq, uq, oq_p, ic, br, truncated, cc)
        while sh_i < len(sh_hits) and (sh_hits[sh_i][0] < scan or (tgt != -1 and sh_hits[sh_i][2] <= tgt)): sh_i += 1
        sh = sh_hits[sh_i] if sh_i < len(sh_hits) else None
        km_ov_hm = km is not None and hm is not None and km[0] < hm.start() < km[2]; sh_ov_hm = sh is not None and hm is not None and sh[0] < hm.start() < sh[2]
        if hm is not None and not km_ov_hm and not sh_ov_hm and (idx == -1 or hm.start() < idx) and (eq is None or hm.start() <= eq[0]) and (cm is None or hm.start() <= cm[0]) and (sc is None or hm.start() <= sc[0]):
            hs, ve, q = hm.start(), hm.end(), (hm.group("q") or ""); hend, cq, na, nb = _hdr_extent(s, ve, q, n, dec, na, nb, lb, lc, truncated)
            _emit_pre(hs); out.append(f"{s[hs:ve]}<redacted>{cq}"); poq, puq, pic = ("", False, False) if "\n" in s[hs:hend] else (poq, puq, pic); pos = scan = hend; continue
        km_ov = km is not None and (((tgt == -1 or km[2] <= tgt) and _c._CONN_KEY_RE.match(s, km[0]) is not None) or (idx != -1 and km[0] < idx < km[2]) or km_ov_hm or (eq is not None and km[0] < eq[0] < km[2]) or (cm is not None and km[0] < cm[0] < km[2]) or (sc is not None and km[0] < sc[0] < km[2]))
        sh_ov = sh is not None and ((idx != -1 and sh[0] < idx < sh[2]) or sh_ov_hm or (eq is not None and sh[0] < eq[0] < sh[2]) or (cm is not None and sh[0] < cm[0] < sh[2]) or (sc is not None and sh[0] < sc[0] < sh[2]))
        if sh_ov and sh is not None and (not km_ov or (km is not None and sh[0] < km[0])) and not _in_spans(sp_s, sp_m, sh[0], sh[2]): _emit_pre(sh[1]); out.append(sh[3]); poq, puq, pic, pbr = _c._advance_ctx(sh[3], 0, len(sh[3]), poq, puq, pic, pbr); pos = scan = sh[2]; continue
        if km is not None and km_ov and not _in_spans(sp_s, sp_m, km[0], km[2]): ks, ke, ve, val, pq, cq, repl = km; _emit_pre(ks); em = s[ks:ke] + _c._fmt_kv_val(val, pq, cq, repl); out.append(em); poq, puq, pic, pbr = _c._advance_ctx(em, 0, len(em), poq, puq, pic, pbr); pos = scan = ve; continue
        if eq is not None and (idx == -1 or eq[0] < idx) and (cm is None or eq[0] < cm[0]) and (sc is None or eq[0] < sc[0]) and not _in_spans(sp_s, sp_m, eq[0], eq[1]): _emit_pre(eq[0]); out.append(json.dumps(redact_text(eq[2], depth + 1, False, sh_depth), ensure_ascii=False)); pos = scan = eq[1]; continue
        if cm is not None and (idx == -1 or cm[0] < idx) and (sc is None or cm[0] <= sc[0]) and not _in_spans(sp_s, sp_m, cm[0], cm[3]): _emit_pre(cm[0]); out.append(s[cm[0]:cm[1]] + _sh.redact_cpe_inner(s[cm[1]:cm[2]], depth, redact_text, _redact_seq, sh_depth) + s[cm[2]:cm[3]]); pos = scan = cm[3]; continue
        if sc is not None and (idx == -1 or sc[0] < idx) and not _in_spans(sp_s, sp_m, sc[0], sc[2]): _emit_pre(sc[1]); out.append(_sh.redact_sh_body(sc[3], s[sc[1]:sc[2]], sc[4], depth, redact_text, sh_depth)); pos = scan = sc[2]; continue
        if idx == -1: break
        if s[idx] == "[" and (im := _c._IPV6_BRK_RE.match(s, idx)) is not None: scan = im.end(); continue
        kv_s = _sh._is_kv_before(s, pos, idx) if has_kv else -1; is_kv = kv_s != -1
        if not is_kv and (_in_spans(sp_s, sp_m, idx, idx, True) or (idx > 0 and not (s[idx - 1].isspace() or s[idx - 1] in ":=,;|([{'\"")) or (idx + 1 < n and ((s[idx] == "{" and s[idx + 1] not in ' \t\r\n}"') or (s[idx] == "[" and s[idx + 1] not in ' \t\r\n]{["-0123456789tfn\'' and not _c._bp_len(s, idx + 1, n))))): scan = idx + 1; continue
        try: obj, end = dec.raw_decode(s, idx)
        except (ValueError, RecursionError) as exc:
            if not is_kv and isinstance(exc, ValueError) and fails < 64 and s[idx] == "[" and (py_hit := _sh.try_py_argv(s, idx, lb, depth, redact_text, _redact_seq)) is not None: _emit_pre(idx); out.append(py_hit[1]); pos = scan = py_hit[0]; continue
            if isinstance(exc, RecursionError) or is_kv or (fails := fails + 1) >= 64: return "".join(out) + (_redact_leaf(s[pos:idx], poq, puq, hp, False, pic, pbr, depth, sh_depth) if idx > pos else "") + "<redacted>"
            scan = idx + 1; continue
        if (in_sp := is_kv and _in_spans(sp_s, sp_m, idx, end, True)) or (not is_kv and end < n and s[end] in "/\\") or not isinstance(obj, (dict, list)): scan = end if in_sp else (idx + 1); continue
        _emit_pre(idx)
        if is_kv: ktxt = s[kv_s:idx].strip(" \t:=\\'\""); end, _ = _c._kv_val_end(s, end, n, dec, kv_s > 0 and (s[kv_s - 1] == "?" or (s[kv_s - 1] == "&" and puq)), poq, True, s[kv_s:kv_s + 2] == "--", ktxt.lower() in ("cookie", "set-cookie"), False, truncated)
        out.append("<redacted>" if is_kv else ("[]" if obj == [] else json.dumps(_redact_json_node(obj, depth), ensure_ascii=False))); pos = scan = end
    return "".join(out) + (_redact_leaf(s[pos:], poq, puq, hp, truncated, pic, pbr, depth, sh_depth) if pos < n else "")


def sanitize_val(val: JsonVal, depth: int = 0) -> JsonVal:
    """Recursively sanitize structured extra dicts/lists while scrubbing both keys and values."""
    if (isinstance(val, float) and not (val == val and abs(val) != float("inf"))) or depth > 4: return None if isinstance(val, float) else ("<redacted>" if (isinstance(val, (Mapping, list, tuple)) or (isinstance(val, str) and ("{" in val or "[" in val or '\\"' in val or "Command '" in val))) else (redact_text(val, 4)[:200] if isinstance(val, str) else val))
    if isinstance(val, (Mapping, list, tuple)): return _redact_seq(val[:32], depth, sanitize_val) if isinstance(val, (list, tuple)) else {redact_text(str(k))[:64]: ((_c._user_repl(v) if (isinstance(v, str) and _c._ACCT_KEY_RE.search(str(k))) else "<redacted>") if _SENSITIVE_KEY_RE.search(str(k)) else (_anon_host_val(v, depth + 1) if _c._HOST_KEY_RE.search(str(k)) else ("<terminal>" if (isinstance(v, str) and _c._TID_KEY_RE.fullmatch(str(k)) and _c._HC_TID_FULL_RE.fullmatch(v.strip())) else sanitize_val(v, depth + 1)))) for k, v in val.items()}
    return redact_text(val)[:400] if isinstance(val, str) else (val if (isinstance(val, (int, float, bool)) or val is None) else redact_text(str(val))[:400])


def compute_fingerprint(component: str, event: str, message: str) -> str:
    """Compute a stable 16-hex deduplication fingerprint for normalized error events."""
    norm = redact_text(message).strip().lower(); [norm := pat.sub(repl, norm) for pat, repl in _FP_NORM_RE]
    return hashlib.sha256(f"{component.strip().lower()}|{event.strip().lower()}|{' '.join(norm.split())[:240]}".encode("utf-8", errors="replace")).hexdigest()[:16]
