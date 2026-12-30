"""Clean-room MIT Python AST quality and Python 3.8+ compatibility gate."""

from __future__ import annotations

import argparse
import ast
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Set, Tuple

DEFAULT_MAX_PURE_LOC = 250
_NOQA_RE = re.compile(r"#\s*noqa\s*:\s*([^\n]+)")
_TOKEN_RE = re.compile(r"[A-Z0-9_]+")
_BROAD_EXCEPTS = frozenset({"Exception", "BaseException"})
_WRAPPER_TYPES = frozenset({"Optional", "Tuple", "tuple", "List", "list", "Sequence", "Union"})
_DICT_TYPES = frozenset({"dict", "Dict"})
_PARAM_MAPPING_TYPES = frozenset({"dict", "Dict", "Mapping", "MutableMapping"})


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    rule: str
    message: str

    def format(self) -> str:
        return f"{self.path}:{self.line} [{self.rule}] {self.message}"


def _line_has_noqa(lines: Sequence[str], lineno: int, tag: str) -> bool:
    if lineno < 1 or lineno > len(lines):
        return False
    match = _NOQA_RE.search(lines[lineno - 1])
    return bool(match and tag in _TOKEN_RE.findall(match.group(1)))


def _range_has_noqa(lines: Sequence[str], start: int, end: int, tag: str) -> bool:
    hi = max(start, end)
    return any(_line_has_noqa(lines, ln, tag) for ln in range(start, hi + 1))


def _docstring_lines(tree: ast.AST) -> Set[int]:
    doc_lines: Set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.body and isinstance(node.body[0], ast.Expr):
                expr = node.body[0]
                if isinstance(expr.value, ast.Constant) and isinstance(expr.value.value, str):
                    end_ln = expr.end_lineno or expr.lineno
                    doc_lines.update(range(expr.lineno, end_ln + 1))
    return doc_lines


def _pure_line_numbers(source: str, tree: ast.AST) -> List[int]:
    doc_lines = _docstring_lines(tree)
    return [
        idx
        for idx, line in enumerate(source.splitlines(), 1)
        if idx not in doc_lines and line.strip() and not line.strip().startswith("#")
    ]


def count_pure_loc(source: str, tree: ast.AST) -> int:
    return len(_pure_line_numbers(source, tree))


def _caught_exception_names(exc_type: ast.AST) -> List[str]:
    if isinstance(exc_type, ast.Name):
        return [exc_type.id]
    if isinstance(exc_type, ast.Attribute):
        return [exc_type.attr]
    if isinstance(exc_type, ast.Tuple):
        out: List[str] = []
        for elt in exc_type.elts:
            out.extend(_caught_exception_names(elt))
        return out
    return []


def _contains_bitor(node: ast.AST) -> bool:
    return any(isinstance(sub, ast.BinOp) and isinstance(sub.op, ast.BitOr) for sub in ast.walk(node))


def _bare_dict_return_line(node: ast.AST) -> Optional[int]:
    if isinstance(node, ast.Name) and node.id in _DICT_TYPES:
        return node.lineno
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _bare_dict_return_line(node.left) or _bare_dict_return_line(node.right)
    if isinstance(node, ast.Subscript):
        if isinstance(node.value, ast.Name) and node.value.id in _PARAM_MAPPING_TYPES:
            return None
        if isinstance(node.value, ast.Name) and node.value.id in _WRAPPER_TYPES:
            return _bare_dict_return_line(node.slice)
        return None
    if isinstance(node, ast.Tuple):
        for elt in node.elts:
            hit = _bare_dict_return_line(elt)
            if hit is not None:
                return hit
    return None


def _iter_annotations(tree: ast.AST) -> List[Tuple[ast.AST, int]]:
    items: List[Tuple[ast.AST, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            anns: List[Optional[ast.expr]] = [node.returns]
            all_args = list(node.args.posonlyargs) + list(node.args.args) + list(node.args.kwonlyargs)
            all_args.extend(a for a in (node.args.vararg, node.args.kwarg) if a is not None)
            anns.extend(a.annotation for a in all_args)
            for ann in anns:
                if ann is not None:
                    items.append((ann, ann.end_lineno or ann.lineno))
        elif isinstance(node, ast.AnnAssign) and node.annotation is not None:
            items.append((node.annotation, node.annotation.end_lineno or node.annotation.lineno))
    return items


def _check_exceptions(tree: ast.AST, lines: Sequence[str], path_str: str) -> List[Violation]:
    out: List[Violation] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ExceptHandler):
            continue
        if node.type is None:
            out.append(Violation(path_str, node.lineno, "BARE_EXCEPT", "bare `except:` is forbidden; catch a specific exception"))
            continue
        caught = _caught_exception_names(node.type)
        if any(name in _BROAD_EXCEPTS for name in caught):
            end_ln = getattr(node.type, "end_lineno", None) or node.lineno
            if not _range_has_noqa(lines, node.lineno, end_ln, "BROAD_EXCEPT_OK"):
                out.append(Violation(path_str, node.lineno, "BROAD_EXCEPT", "broad `except Exception`/`BaseException` requires `# noqa: BROAD_EXCEPT_OK`"))
    return out


def _check_type_escapes(tree: ast.AST, lines: Sequence[str], path_str: str) -> List[Violation]:
    out: List[Violation] = []
    seen_obj: Set[int] = set()
    for ann, end_ln in _iter_annotations(tree):
        for sub in ast.walk(ann):
            if isinstance(sub, ast.Name) and sub.id == "object" and sub.lineno not in seen_obj:
                if not _range_has_noqa(lines, sub.lineno, max(sub.lineno, end_ln), "OBJECT_OK"):
                    seen_obj.add(sub.lineno)
                    out.append(Violation(path_str, sub.lineno, "OBJECT_ESCAPE", "unexcused `object` annotation requires `# noqa: OBJECT_OK`"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns is not None:
            hit_ln = _bare_dict_return_line(node.returns)
            if hit_ln is not None and not _range_has_noqa(lines, hit_ln, node.returns.end_lineno or hit_ln, "DICT_OK"):
                out.append(Violation(path_str, hit_ln, "DICT_ESCAPE", "unparameterized `dict` return annotation requires `# noqa: DICT_OK`"))
    return out


def _check_py38_compat(tree: ast.AST, source: str, path_str: str) -> List[Violation]:
    out: List[Violation] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in ("removeprefix", "removesuffix"):
            out.append(Violation(path_str, node.lineno, "PY38_STR_METHOD", f"str.{node.attr} requires Python 3.9+"))
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in ("isinstance", "issubclass"):
                if len(node.args) >= 2 and _contains_bitor(node.args[1]):
                    out.append(Violation(path_str, node.lineno, "PY38_UNION_TYPE_ARG", f"{node.func.id}(..., A | B) requires Python 3.10+"))
            is_dc = (isinstance(node.func, ast.Name) and node.func.id == "dataclass") or (
                isinstance(node.func, ast.Attribute) and node.func.attr == "dataclass"
            )
            if is_dc:
                for kw in node.keywords:
                    if kw.arg == "slots":
                        kw_ln = getattr(kw, "lineno", None) or node.lineno
                        out.append(Violation(path_str, kw_ln, "PY38_DATACLASS_SLOTS", "dataclass(slots=...) requires Python 3.10+"))
        elif (isinstance(node, ast.Name) and node.id == "StrEnum") or (
            isinstance(node, ast.Attribute) and node.attr == "StrEnum"
        ) or (isinstance(node, ast.ImportFrom) and any(alias.name == "StrEnum" for alias in node.names)):
            out.append(Violation(path_str, node.lineno, "PY38_STRENUM", "StrEnum requires Python 3.11+"))
        elif sys.version_info >= (3, 12) and isinstance(node, ast.JoinedStr):
            for val in node.values:
                if isinstance(val, ast.FormattedValue):
                    full_seg = ast.get_source_segment(source, val) or ""
                    if val.format_spec is not None:
                        spec_seg = ast.get_source_segment(source, val.format_spec) or ""
                        cut = full_seg.rfind(":" + spec_seg)
                        expr_seg = full_seg[:cut] if cut >= 0 else (ast.get_source_segment(source, val.value) or "")
                    else:
                        expr_seg = full_seg
                    if "\\" in expr_seg:
                        out.append(Violation(path_str, val.lineno, "PY38_FSTRING_BACKSLASH", "backslash in f-string expression requires Python 3.12+"))
    return out


def check_source(source: str, path: str = "<string>", max_pure_loc: int = DEFAULT_MAX_PURE_LOC) -> List[Violation]:
    try:
        tree = ast.parse(source, filename=path, feature_version=(3, 8))
    except SyntaxError as exc:
        msg = str(exc.msg or "")
        if "f-string expression part cannot include a backslash" in msg.lower():
            return [Violation(path, exc.lineno or 1, "PY38_FSTRING_BACKSLASH", "backslash in f-string expression requires Python 3.12+")]
        return [Violation(path, exc.lineno or 1, "PY38_SYNTAX", f"Python 3.8 SyntaxError: {msg}")]

    lines = source.splitlines()
    violations: List[Violation] = []
    pure_lines = _pure_line_numbers(source, tree)
    if len(pure_lines) > max_pure_loc and not _range_has_noqa(lines, 1, min(10, len(lines)), "SIZE_OK"):
        overflow_ln = pure_lines[max_pure_loc] if max_pure_loc < len(pure_lines) else 1
        violations.append(Violation(path, overflow_ln, "PURE_LOC", f"file has {len(pure_lines)} pure LOC (limit {max_pure_loc})"))

    violations.extend(_check_exceptions(tree, lines, path))
    violations.extend(_check_type_escapes(tree, lines, path))
    violations.extend(_check_py38_compat(tree, source, path))
    violations.sort(key=lambda v: (v.path, v.line, v.rule, v.message))
    return violations


def check_file(path: Path, max_pure_loc: int = DEFAULT_MAX_PURE_LOC) -> List[Violation]:
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return [Violation(str(path), 1, "IO_ERROR", str(exc))]
    return check_source(source, path=str(path), max_pure_loc=max_pure_loc)


def _expand_targets(raw_paths: Sequence[Path]) -> List[Path]:
    out: List[Path] = []
    for target in raw_paths:
        out.extend(sorted(target.rglob("*.py")) if target.is_dir() else [target])
    return out


def check_paths(paths: Sequence[Path], max_pure_loc: int = DEFAULT_MAX_PURE_LOC) -> List[Violation]:
    return [v for fp in _expand_targets(paths) for v in check_file(fp, max_pure_loc=max_pure_loc)]


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Clean-room MIT Python AST quality and Py3.8 gate.")
    parser.add_argument("--max-pure-loc", type=int, default=DEFAULT_MAX_PURE_LOC, help="Maximum allowed pure LOC per file.")
    parser.add_argument("paths", nargs="+", help="Python files or directories to audit.")
    args = parser.parse_args(argv)
    violations = check_paths([Path(p) for p in args.paths], max_pure_loc=args.max_pure_loc)
    for item in violations:
        print(item.format())
    return 1 if violations else 0


if __name__ == "__main__":
    raise SystemExit(main())
