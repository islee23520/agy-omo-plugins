#!/usr/bin/env python3
"""Shell-word lexer and subprocess `Command '...'` / Python argv unwrapper for `log_redactor`."""
from __future__ import annotations

import ast, json, os, re, sys
from typing import Callable, Final, List, Optional, Sequence, Tuple, Union

if "log_redactor_core" not in sys.modules and "__file__" in globals():
    _HERE = os.path.dirname(os.path.abspath(__file__))
    if _HERE not in sys.path: sys.path.insert(0, _HERE)

import log_redactor_core as _c  # noqa: E402

JsonVal = Union[None, bool, int, float, str, list, dict]; _CPE_TAIL_RE: Final[re.Pattern[str]] = re.compile(r"'\s+(?:returned non-zero exit status\b|died with\b|timed out after\b)"); _CLI_SEP_RE: Final[re.Pattern[str]] = re.compile(_c._CLI_SEP)
_DQ_ESC_RE: Final[re.Pattern[str]] = re.compile(r'(?:\\|`)\r?\n|\\(["\\$`])|`(["`\u201c\u201d\u201e])'); _OPT_NAME_RE: Final[re.Pattern[str]] = _c._OPT_NAME_RE; _ENV_NAME_RE: Final[re.Pattern[str]] = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SHELL_BINS: Final[frozenset[str]] = frozenset("sh bash zsh dash ash ksh fish".split()) | frozenset(b + e for b in "cmd powershell pwsh".split() for e in ("", ".exe"))
_Q_CMD_BINS: Final[frozenset[str]] = _SHELL_BINS | frozenset(b + e for b in "curl wget gh hc git ssh python python3 node bun".split() for e in ("", ".exe"))
_SH_BIN_RE: Final[re.Pattern[str]] = re.compile(r"(?i)(?<![A-Za-z0-9_.-])(?:sh|bash|zsh|dash|ash|ksh|fish|cmd(?:\.exe)?|powershell(?:\.exe)?|pwsh(?:\.exe)?)(?=['\"\u2018-\u201e\s])")
_Q_CMD_OPT_RE: Final[re.Pattern[str]] = re.compile(r"(?<!\S)(?:--[A-Za-z0-9_.'\"\u2018-\u201e\\^`\r\n-]*['\"\u2018-\u201e\\^`]|-[A-Za-z'\"\u2018-\u201e\\^`]*['\"\u2018-\u201e\\^`][A-Za-z'\"\u2018-\u201e\\^`]*)")
_ShHit = Tuple[int, int, int, str, int]; _ShCache = List[Union[None, bool, _ShHit]]


def _is_kv_before(s: str, pos: int, idx: int) -> int:
    k = idx - 1
    while k >= pos and s[k].isspace(): k -= 1
    if k < pos: return -1
    if s[k] in ":=":
        k2 = k - 1
        while k2 >= pos and s[k2].isspace(): k2 -= 1
        if k2 < pos: return -1
        q = s[k2] if s[k2] in "'\"" else ""; k2 -= 1 if q else 0; esc = q == '"' and k2 >= pos and s[k2] == "\\"; k2 -= 1 if esc else 0; end_id = k2 + 1
        while k2 >= pos and (s[k2].isalnum() or s[k2] in "_.-"): k2 -= 1
        if k2 + 1 < end_id and (not q or (k2 >= pos and s[k2] == q)) and (not esc or (k2 - 1 >= pos and s[k2 - 1] == "\\")):
            start = (k2 - 1 if esc else k2) if q else (k2 + 1)
            if not (start - 1 >= pos and (s[start - 1].isalnum() or s[start - 1] in "_.-")) and (_c._SENSITIVE_KEY_RE.search(s[k2 + 1:end_id]) or _c._HOST_KEY_RE.search(s[k2 + 1:end_id])): return start
        if q and (ko := s.rfind(q, max(pos, end_id - 64), end_id)) != -1 and "\n" not in s[ko:end_id] and (not esc or (ko > pos and s[ko - 1] == "\\")) and (_c._SENSITIVE_KEY_RE.search(s[ko + 1:end_id]) or _c._HOST_KEY_RE.search(s[ko + 1:end_id])): return ko - 1 if esc else ko
        return im.start() if (not q and (im := _c._ID_KEY_END_RE.search(s, max(pos, end_id - 64), end_id)) is not None) else -1
    if k >= idx - 1: return -1
    end_id = k + 1
    while k >= pos and (s[k].isalnum() or s[k] in "_.-"): k -= 1
    tok = s[k + 1:end_id]; return (k + 1) if (tok.startswith("--") and len(tok) > 2 and tok[2].isalpha() and _c._SENSITIVE_KEY_RE.search(tok[2:])) else -1


def next_cpe(s: str, p: int, n: int) -> Optional[Tuple[int, int, int, int]]:
    """Find next `Command '<inner>' (returned non-zero exit status|died with|timed out after)` span in O(n)."""
    while p < n:
        i = s.find("Command '", p)
        if i == -1: return None
        if i > 0 and (s[i - 1].isalnum() or s[i - 1] == "_"): p = i + 9; continue
        tm = _CPE_TAIL_RE.search(s, i + 9); return None if tm is None else (i, i + 9, tm.start(), tm.end())
    return None


def _redact_py_seq(raw: str, depth: int, redact_fn: Callable[[str, int], str], redact_seq_fn: Callable[[Sequence[JsonVal], int, Callable[[JsonVal, int], JsonVal]], List[JsonVal]]) -> Optional[str]:
    if len(raw) > 8192 or raw[:1] not in "[(" or raw[-1:] not in "])" or " ," in raw or "\n," in raw or "\r," in raw: return None
    try: val = ast.literal_eval(raw)
    except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError): return None
    if not isinstance(val, (list, tuple)) or not val or not all(isinstance(x, (str, bytes)) for x in val): return None
    is_bytes = [isinstance(x, bytes) for x in val]
    strs: List[JsonVal] = [x.decode("utf-8", errors="replace") if isinstance(x, bytes) else x for x in val]
    red = redact_seq_fn(strs, depth, lambda v, d: redact_fn(v, d) if isinstance(v, str) else v)
    rebuilt: List[Union[str, bytes]] = [(str(x).encode("utf-8", errors="replace") if is_b else str(x)) for x, is_b in zip(red, is_bytes)]
    return repr(tuple(rebuilt) if isinstance(val, tuple) else rebuilt)


def redact_cpe_inner(inner: str, depth: int, redact_fn: Callable[..., str], redact_seq_fn: Callable[[Sequence[JsonVal], int, Callable[[JsonVal, int], JsonVal]], List[JsonVal]], sh_depth: int = 0) -> str:
    """Redact the inner payload of `subprocess.CalledProcessError` / `TimeoutExpired`."""
    if sh_depth >= 3: return "<redacted>"
    seq = _redact_py_seq(inner, depth, lambda s, _d: redact_fn(s, depth, False, sh_depth + 1), redact_seq_fn)
    return seq if seq is not None else redact_fn(inner, depth, False, sh_depth + 1)


def try_py_argv(s: str, idx: int, lb: int, depth: int, redact_fn: Callable[[str, int], str], redact_seq_fn: Callable[[Sequence[JsonVal], int, Callable[[JsonVal, int], JsonVal]], List[JsonVal]]) -> Optional[Tuple[int, str]]:
    """Parse and redact a standalone Python list argv (`['sh', ...]` / `[b'curl', ...]`) when JSON fails."""
    n = len(s)
    if idx >= lb or s[idx] != "[" or idx + 1 >= n: return None
    j = idx + 1
    while j < n and s[j] in " \t\r\n": j += 1
    if j >= n or not (s[j] in "\"'" or _c._bp_len(s, j, n)): return None
    lim = min(lb + 1, idx + 8192)
    while j < lim:
        c = s[j]
        if c in "\"'":
            je, ok = _c._q_end(s, j + 1, lim, c, False, True)
            if not ok: return None
            j = je + 1; continue
        if c == "]": red = _redact_py_seq(s[idx:j + 1], depth, redact_fn, redact_seq_fn); return (j + 1, red) if red is not None else None
        if c == "[": return None
        j += 1
    return None


def _has_quote_in_word(s: str, start: int, n: int) -> bool:
    for k in range(start, min(n, start + 64)):
        if s[k] in _c._PS_SQ: return True
        if s[k] in "\r\n;|&)" or s[k].isspace(): return False
    return False


def _read_sh_word(s: str, i: int, n: int, is_val: bool = False, trunc: bool = False, in_bt: int = 0) -> Tuple[int, str, bool, int]:
    """Read one shell word across adjacent quoted/unquoted segments and continuations in O(n)."""
    buf: List[str] = []; tail = ""; has_q, has_sep, has_eq, has_col, k_acct, segs = False, False, False, False, False, 0
    while i < n:
        c = s[i]
        if c in "\r\n;|&)" or c.isspace() or (c == "`" and in_bt and ((not is_val and (not has_sep or (k_acct and not has_col))) or (is_val and in_bt > 1 and not has_col) or i + 1 >= n or s[i + 1] in " \t\r\n;|&)]}>,`" or (s[i + 1] in "-./:" and i + 2 < n and s[i + 2] == "`") or (s[i + 1] in "\"'" and _c._is_outer_close(s, i + 1, n)))) or (c == ">" and not (tail and (tail + ">").endswith(_c._PH_ENDS))) or (c == "<" and not s.startswith(_c._PH_TAGS, i)): break
        if c in "\\^`" and i + 1 < n and s[i + 1] in "\r\n":
            if (is_val or has_sep) and (kp := _c._cont_next(s, i, n)) < 0: break
            i = kp if (is_val or has_sep) else (i + (3 if (s[i + 1] == "\r" and i + 2 < n and s[i + 2] == "\n") else 2)); continue
        if i + 1 < n and (c == "\\" or (c in "^`" and s[i + 1] != "\\" and not (s[i + 1] in _c._PS_Q and _c._is_esc_q_open(s, i, n, trunc)))):
            nxt_c = s[i + 1]; has_eq, k_acct = (True, (fk := "".join(buf)).startswith("--") and bool(_c._HOST_KEY_RE.search(fk[2:]) or _c._ACCT_KEY_RE.search(fk[2:]))) if (nxt_c == "=" and not has_eq) else (has_eq, k_acct)
            if nxt_c in ":=": has_sep, has_col = True, (has_col or nxt_c == ":")
            buf.append(nxt_c); tail = (tail + nxt_c)[-24:]; i += 2; segs += 1; continue
        if c in _c._PS_Q:
            if c in "'\u2019" and not is_val and not (buf and buf[0] == "-") and not has_sep and i > 0 and s[i - 1].isalnum() and i + 1 < n and s[i + 1].isalnum() and not _has_quote_in_word(s, i + 1, n): buf.append(c); tail = (tail + c)[-24:]; i += 1; segs += 1; continue
            has_q = True; segs += 1; je, found = _c._q_end(s, i + 1, n, c, False, False, i == 0 or s[i - 1] != "`", trunc)
            seg = s[i + 1:je] if not found else (_DQ_ESC_RE.sub(lambda m: m.group(1) or m.group(2) or "", s[i + 1:je]) if c in _c._PS_DQ else s[i + 1:je])
            if "=" in seg and not has_eq: has_eq = True; fk = "".join(buf) + seg.split("=", 1)[0]; k_acct = fk.startswith("--") and bool(_c._HOST_KEY_RE.search(fk[2:]) or _c._ACCT_KEY_RE.search(fk[2:]))
            if ":" in seg or "=" in seg: has_sep, has_col = True, (has_col or ":" in seg)
            buf.append(seg); tail = (tail + seg)[-24:]; i = je if not found else (je + 1)
            if not found: break
            continue
        if c == "=" and not has_eq: has_eq = True; fk = "".join(buf); k_acct = fk.startswith("--") and bool(_c._HOST_KEY_RE.search(fk[2:]) or _c._ACCT_KEY_RE.search(fk[2:]))
        if c in ":=": has_sep, has_col = True, (has_col or c == ":")
        buf.append(c); tail = (tail + c)[-24:]; i += 1; segs += 1
    return i, "".join(buf), has_q, segs


def _word_base(logical: str, raw: str) -> Tuple[str, str]:
    return logical.replace("\\", "/").rsplit("/", 1)[-1].lower(), raw.strip(_c._PS_Q).replace("\\", "/").rsplit("/", 1)[-1].lower()


def _is_sh_cmd_flag(word: str) -> bool:
    if word.lower() in ("/c", "/k", "-c", "-command", "--command"): return True
    return word.startswith("-") and not word.startswith("--") and len(word) >= 2 and word[1:].isalpha() and "c" in word[1:]


def _encode_sh_body(body: str, orig: str, vsegs: int) -> str:
    q0 = orig[0] if (vsegs == 1 and len(orig) >= 2 and orig[0] in "\"'" and orig[-1] == orig[0]) else ""
    if q0 == "'" and "'" not in body and "\n" not in body: return f"'{body}'"
    if q0 == '"' and "\n" not in body: return '"' + body.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return json.dumps(body, ensure_ascii=False)


def _is_q_cmd(body: str) -> bool:
    if not any(ch in body for ch in (" ", "\t", "\n")) or _c._SSH_OPT_VAL_RE.match(body) is not None: return False
    if _Q_CMD_OPT_RE.search(body) is not None: return True
    i, n, wrap, new_cmd = 0, len(body), False, True
    while i < n:
        while i < n and body[i] in " \t\r": i += 1
        if i >= n: break
        if body[i] in "\n;&|()": i += 1; wrap, new_cmd = False, True; continue
        we, w, _, _ = _read_sh_word(body, i, n, False)
        if we <= i: i += 1; continue
        i = we
        if not new_cmd: continue
        if "=" in w and not w.startswith("-") and _ENV_NAME_RE.match(w.split("=", 1)[0]): continue
        base = w.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if base in ("env", "sudo"): wrap = True; continue
        if wrap and w.startswith("-"): continue
        if base in _Q_CMD_BINS and i < n and body[i:].strip(): return True
        new_cmd = False
    return False


def _q_cmd_at(s: str, i: int, lim: int) -> Tuple[int, str]:
    c = s[i]; je, ok = _c._q_end(s, i + 1, lim, c, False, False, True); end = (je + 1) if ok else lim
    inner = _DQ_ESC_RE.sub(lambda m: m.group(1) or m.group(2) or "", s[i + 1:je if ok else lim]) if c in _c._PS_DQ else s[i + 1:je if ok else lim]
    return end, (inner if _is_q_cmd(inner) else "")


def _next_q_cmd(s: str, p: int, n: int, lim: Optional[int] = None) -> Optional[_ShHit]:
    i, stop = p, (n if lim is None else min(n, lim))
    while i < stop:
        c = s[i]
        if c == "\\" and i + 1 < n: i += 2; continue
        if c in _c._PS_Q:
            if i > 0 and (s[i - 1].isalnum() or s[i - 1] == "_"):
                if c in "'\u2019" and i + 1 < n and s[i + 1].isalnum() and not _has_quote_in_word(s, i + 1, n): i += 1; continue
                je, ok = _c._q_end(s, i + 1, n, c, False, False, True); i = (je + 1) if ok else n; continue
            end, inner = _q_cmd_at(s, i, n)
            if inner and not _c._is_echo_ctx(s, i): return i, i, end, inner, 1
            i = end; continue
        i += 1
    return None


def next_sh_c(s: str, p: int, n: int, sh_cache: Optional[_ShCache] = None) -> Optional[_ShHit]:
    """Find next top-level quoted `sh -c` / `cmd /c` / `powershell -Command` or quoted diagnostic command span in O(n)."""
    cached = sh_cache[0] if (sh_cache is not None and len(sh_cache) == 1) else None
    sh_hit: Optional[_ShHit] = cached if (isinstance(cached, tuple) and cached[0] >= p) else None
    if cached is not False and sh_hit is None:
        cur = p
        while cur < n:
            m = _SH_BIN_RE.search(s, cur)
            if m is None: break
            i = m.end() + (1 if m.end() < n and s[m.end()] in "\"'" else 0)
            for _ in range(4):
                sm = _CLI_SEP_RE.match(s, i)
                if sm is None or sm.end() >= n: break
                ws = sm.end(); we, word, _, _ = _read_sh_word(s, ws, n, False)
                if we <= ws: break
                if _is_sh_cmd_flag(word):
                    sm2 = _CLI_SEP_RE.match(s, we)
                    if sm2 is not None and sm2.end() < n:
                        vs = sm2.end(); ve, lval, vq, vsegs = _read_sh_word(s, vs, n, True)
                        if vq and ve > vs and lval: sh_hit = (m.start(), vs, ve, lval, vsegs); break
                    i = we; break
                if not (word.startswith("-") or word.startswith("/")): break
                i = we
            if sh_hit is not None: break
            cur = max(m.end(), i)
        if sh_cache is not None: sh_cache[0] = False if sh_hit is None else sh_hit
    q_hit = _next_q_cmd(s, p, n, None if sh_hit is None else sh_hit[0])
    return q_hit if (q_hit is not None and (sh_hit is None or q_hit[0] < sh_hit[0])) else sh_hit


def redact_sh_body(body: str, orig: str, vsegs: int, depth: int, redact_fn: Callable[..., str], sh_depth: int = 0) -> str:
    """Recursively redact a quoted shell `-c` body, failing closed to `<redacted>` if depth budget is exhausted."""
    if sh_depth >= 3: return _encode_sh_body("<redacted>", orig, vsegs)
    unclosed = not (len(orig) >= 2 and ((orig[0] == '"' and orig[-1] == '"') or (orig[0] in _c._PS_DQ[1:] and orig[-1] in _c._PS_DQ) or (orig[0] == "'" and orig[-1] == "'") or (orig[0] in _c._PS_SQ[1:] and orig[-1] in _c._PS_SQ)))
    red = redact_fn(body, depth, unclosed, sh_depth + 1)
    return orig if red == body else _encode_sh_body(red, orig, vsegs)


def sh_opt_hits(s: str, ic: bool = False, depth: int = 0, redact_fn: Optional[Callable[..., str]] = None, oq: str = "", sh_depth: int = 0, trunc: bool = False) -> List[Tuple[int, int, int, str]]:
    """Collect O(n) shell option/value (and optional `sh -c` / quoted command) spans `(opt_s, rep_s, end, repl)`."""
    if ("-" not in s and "/c" not in s.lower() and "/k" not in s.lower()) or not any(ch in s for ch in _c._PS_Q + "\\^`"): return []
    hits: List[Tuple[int, int, int, str]] = []; i, n, in_sh = 0, len(s), False
    if oq:
        je, found = _c._q_end(s, 0, n, oq, False, False)
        if not found: return []
        i = je + 1
    while i < n:
        c = s[i]
        if c in ";|&": ic, in_sh = False, False; i += 1; continue
        if c == "\n": cont = (s[i - 2] if (i >= 2 and s[i - 1] == "\r") else (s[i - 1] if i >= 1 else "")) in "\\^`" or (i + 1 < n and s[i + 1] in " \t"); ic, in_sh = (ic and cont), (in_sh and cont); i += 1; continue
        if c in "()\r" or c.isspace(): i += 1; continue
        if redact_fn is not None and c in _c._PS_Q:
            end, inner = _q_cmd_at(s, i, n)
            if inner and not _c._is_echo_ctx(s, i): repl = redact_sh_body(inner, s[i:end], 1, depth, redact_fn, sh_depth); (hits.append((i, i, end, repl)) if repl != s[i:end] else None); i = end; continue
        ws = i; bt = 1 if _c._in_bt(s, ws) else 0; we, word, _, _ = _read_sh_word(s, i, n, False, trunc, bt)
        if we <= ws: i += 1; continue
        if redact_fn is not None and not word.startswith("-"):
            qp = min([k for k in (s.find(ch, ws, we) for ch in _c._PS_Q) if k > ws and s[k - 1] in ":="] or [-1])
            end, inner = _q_cmd_at(s, qp, we) if qp != -1 else (0, "")
            if inner: repl = redact_sh_body(inner, s[qp:end], 1, depth, redact_fn, sh_depth); (hits.append((qp, qp, end, repl)) if repl != s[qp:end] else None); i = we; continue
        b1, b2 = _word_base(word, s[ws:we])
        if b1 in ("curl", "curl.exe") or b2 in ("curl", "curl.exe"): ic = True; i = we; continue
        if b1 in _SHELL_BINS or b2 in _SHELL_BINS: in_sh = True; i = we; continue
        if in_sh and _is_sh_cmd_flag(word):
            sm = _CLI_SEP_RE.match(s, we); vs0 = sm.end() if (sm is not None and sm.end() < n) else (we if (we < n and s[we] in "<>" and not (s[we] == "<" and s.startswith(_c._PH_TAGS, we))) else -1)
            if vs0 != -1:
                vs = (rm_h.end() if (rm_h := _c._HS_RE.match(s, rk, n)) is not None else rk) if (rk := _c._skip_sh_redirs(s, vs0, n, bool(bt))[0]) > vs0 else vs0; ve, lval, vq, vsegs = _read_sh_word(s, vs, n, True, trunc, 2 if bt else 0)
                if vq and ve > vs and lval:
                    if redact_fn is not None: repl = redact_sh_body(lval, s[vs:ve], vsegs, depth, redact_fn, sh_depth); (hits.append((ws, vs, ve, repl)) if repl != s[vs:ve] else None)
                    i = ve; continue
            i = we; continue
        if word.startswith("--") and "=" in word:
            fk, fv = word[2:].split("=", 1)
            if fv and fv not in ("<redacted>", "<email>") and _OPT_NAME_RE.match(fk) and ((_c._SENSITIVE_KEY_RE.search(fk) and (fk.lower() not in ("user", "proxy-user") or _c._USER_NONCRED_RE.match(fv) is None)) or (_c._HOST_KEY_RE.search(fk) and (hr := _c._anon_host_str(fv)))):
                q0, q1 = (s[ws], s[we - 1]) if (s[ws] in _c._PS_Q and s[we - 1] in _c._PS_Q) else ("", "")
                hits.append((ws, ws, we, f"{q0}--{fk}={hr if (_c._HOST_KEY_RE.search(fk) and not _c._SENSITIVE_KEY_RE.search(fk)) else (_c._user_repl(fv) if _c._ACCT_KEY_RE.search(fk) else '<redacted>')}{q1}")); i = we; continue
        cm = _c._parse_curl_u(word, ic) if (word.startswith("-") and not word.startswith("--")) else None
        if cm is not None and cm[1] and cm[1] != "<redacted>" and (_c._is_user_val(cm[1]) or cm[1].startswith("<redacted>")):
            q0 = s[ws] if s[ws] in _c._PS_Q else ""; q1 = s[we - 1] if (q0 and s[we - 1] in _c._PS_Q) else q0
            hits.append((ws, ws, we, f"{q0}-{cm[0]}<redacted>{q1}")); i = we; continue
        is_short_u, is_sep_sens = (cm is not None and not cm[1]), word.startswith("--") and "=" not in word and bool(_OPT_NAME_RE.match(word[2:])) and bool(_c._SENSITIVE_KEY_RE.search(word[2:]))
        is_sep_host = (not is_sep_sens) and word.startswith("--") and "=" not in word and bool(_OPT_NAME_RE.match(word[2:])) and bool(_c._HOST_KEY_RE.search(word[2:]))
        if is_short_u or is_sep_sens or is_sep_host:
            sm = _CLI_SEP_RE.match(s, we); vs0 = sm.end() if (sm is not None and sm.end() < n) else (we if (we < n and s[we] in "<>" and not (s[we] == "<" and s.startswith(_c._PH_TAGS, we))) else -1)
            if vs0 != -1:
                vs = (rm_h.end() if (rm_h := _c._HS_RE.match(s, rk, n)) is not None else rk) if (rk := _c._skip_sh_redirs(s, vs0, n, bool(bt))[0]) > vs0 else vs0; bt_v = (2 if (is_sep_host or (is_sep_sens and not is_short_u and not ic and _c._ACCT_KEY_RE.search(word[2:]))) else 1) if bt else 0; ve, lval, vq, vsegs = _read_sh_word(s, vs, n, True, trunc, bt_v)
                if ve > vs and lval and lval not in ("<redacted>", "<email>", ",") and not _c._is_next_opt(lval, is_sep_host, ic):
                    hr2 = _c._anon_host_str(lval) if is_sep_host else ""
                    ok_val = bool(hr2) or (is_sep_sens and (word[2:].lower() not in ("user", "proxy-user") or _c._USER_NONCRED_RE.match(s[vs:ve]) is None)) or (is_short_u and (_c._is_user_val(lval) or lval.startswith("<redacted>")) and _c._USER_NONCRED_RE.match(s[vs:ve]) is None)
                    if ok_val:
                        q0, q1 = (s[vs], s[ve - 1]) if (vq and vsegs == 1 and s[vs] in _c._PS_Q and s[ve - 1] in _c._PS_Q) else ("", "")
                        hits.append((ws, vs, ve, f"{q0}{hr2 or (_c._user_repl(lval) if (is_sep_sens and _c._ACCT_KEY_RE.search(word[2:])) else '<redacted>')}{q1}")); i = ve; continue
        i = we
    return hits


def scrub_shell_opts(s: str, ic: bool = False, depth: int = 0, redact_fn: Optional[Callable[..., str]] = None, oq: str = "", sh_depth: int = 0, trunc: bool = False) -> str:
    """Scrub shell options, values, and quoted `sh -c` bodies across split-quoted words in O(n)."""
    hits = sh_opt_hits(s, ic, depth, redact_fn, oq, sh_depth, trunc)
    if not hits: return s
    out: List[str] = []; pos = 0
    for _, rs, ve, repl in hits: out.extend((s[pos:rs], repl)); pos = ve
    return "".join(out) + s[pos:]
