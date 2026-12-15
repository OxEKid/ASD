"""Модуль 3. Синтаксический анализ структуры программ (AST).
Ответственный: Иванов Н. С.

Строит синтаксическое дерево и сравнивает функции по структуре, а не по тексту:
имена переменных и функций не учитываются, порядок функций в файле не важен,
порядок операторов внутри функции сохраняется.
Python разбирается стандартным модулем ast, C++ и Java библиотекой tree-sitter.
"""
from __future__ import annotations
import ast
import builtins
from dataclasses import dataclass, field
from collections import Counter
from difflib import SequenceMatcher
from threading import local

from . import operations

@dataclass
class Func:
    name: str
    file: str
    line: int
    end: int
    shape: list[str]
    operations: dict = field(default_factory=dict)
    outline: list = field(default_factory=list)


def _record(out, outline, kind, depth):
    out.append(kind)
    if outline is not None and len(outline) < 24:
        outline.append("  " * depth + kind)

# ------------------------------------------------------------------ Python
def _shape_py(node: ast.AST, outline=None) -> list[str]:
    out = []
    # Обход в глубину сохраняет соседство узлов одного выражения.
    stack = [(node, 0)]
    while stack:
        n, depth = stack.pop()
        stack.extend((child, depth + 1) for child in reversed(list(ast.iter_child_nodes(n))))
        if isinstance(n, (ast.Load, ast.Store, ast.Del)):
            continue
        t = type(n).__name__
        if isinstance(n, ast.Constant):
            t = "Const:" + type(n.value).__name__
        elif isinstance(n, (ast.BinOp, ast.AugAssign)):
            t += ":" + type(n.op).__name__
        elif isinstance(n, ast.Compare):
            t += ":" + ",".join(type(o).__name__ for o in n.ops)
        elif isinstance(n, ast.Call):
            if isinstance(n.func, ast.Name) and n.func.id in vars(builtins):
                t += ":" + n.func.id
            elif isinstance(n.func, ast.Attribute):
                t += ":" + n.func.attr
        _record(out, outline, t, depth)
    return out

def _strip_docstrings(tree):
    for n in ast.walk(tree):
        body = getattr(n, "body", None)
        if isinstance(body, list) and body and isinstance(body[0], ast.Expr) \
                and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
            n.body = body[1:] or [ast.Pass()]

def _normalize_py(tree):
    """Привести распространённые варианты записи к единой форме для сравнения."""
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(body, list):
            continue
        for i, stmt in enumerate(body):
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.value, ast.BinOp):
                target, expr = stmt.targets[0], stmt.value
                if isinstance(target, ast.Name) and isinstance(expr.left, ast.Name) and target.id == expr.left.id:
                    body[i] = ast.copy_location(ast.AugAssign(target, expr.op, expr.right), stmt)
        if not isinstance(node, ast.While) or node.orelse or not body:
            continue
        guard = body[0]
        if (isinstance(guard, ast.If) and not guard.orelse and len(guard.body) == 1
                and isinstance(guard.body[0], ast.Break)):
            test = guard.test
            if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not):
                keep = test.operand
            else:
                keep = ast.copy_location(ast.UnaryOp(ast.Not(), test), test)
            if isinstance(node.test, ast.Constant) and node.test.value is True:
                node.test = keep
            else:
                node.test = ast.BoolOp(ast.And(), [node.test, keep])
            node.body = body[1:] or [ast.Pass()]


def _functions_py(src: str, path: str) -> list[Func]:
    try:
        tree = ast.parse(src)
    except (SyntaxError, RecursionError, ValueError):
        return []
    _strip_docstrings(tree)
    _normalize_py(tree)
    names = operations.imports(tree)
    res = []
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            outline = []
            res.append(Func(n.name, path, n.lineno, n.end_lineno, _shape_py(n, outline),
                            operations.extract(n.body, names), outline))
    top = [n for n in tree.body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Import, ast.ImportFrom))]
    outline = []
    shape = [x for n in top for x in _shape_py(n, outline)]
    if len(shape) >= 8:   # код вне функций сравниваем как отдельный блок
        res.append(Func("<основной код>", path, top[0].lineno, getattr(top[-1], "end_lineno", 0),
                        shape, operations.extract(top, names), outline))
    return res

# ------------------------------------------------------------------ C++ / Java (tree-sitter)
_PARSER_CACHE = local()
def _parser(lang: str):
    if not hasattr(_PARSER_CACHE, "parsers"):
        _PARSER_CACHE.parsers = {}
    parsers = _PARSER_CACHE.parsers
    if lang not in parsers:
        try:
            from tree_sitter import Language, Parser
            mod = __import__("tree_sitter_cpp" if lang == "cpp" else "tree_sitter_java")
            parsers[lang] = Parser(Language(mod.language()))
        except Exception:
            parsers[lang] = None
    return parsers[lang]

_FUNC_NODES = {"cpp": {"function_definition"}, "java": {"method_declaration", "constructor_declaration"}}
_SKIP = {"comment", "line_comment", "block_comment"}

def _shape_ts(node, outline=None) -> list[str]:
    out, stack = [], [(node, 0)]
    while stack:
        n, depth = stack.pop()
        if n.type in _SKIP:
            continue
        if n.is_named:
            _record(out, outline, n.type, depth)
        elif n.type in {"+", "-", "*", "/", "%", "<", ">", "<=", ">=", "==", "!=", "&&", "||", "+=", "-=", "++", "--"}:
            _record(out, outline, n.type, depth)
        stack.extend((child, depth + 1) for child in reversed(n.children))
    return out

def _func_name(n, src: bytes) -> str:
    d = n.child_by_field_name("declarator") or n.child_by_field_name("name")
    while d is not None and d.child_by_field_name("declarator") is not None:
        d = d.child_by_field_name("declarator")
    return src[d.start_byte:d.end_byte].decode("utf-8", "replace") if d is not None else "?"

def _functions_ts(src: str, path: str, lang: str) -> list[Func]:
    p = _parser(lang)
    if p is None:
        return []
    b = src.encode("utf-8")
    root = p.parse(b).root_node
    res, stack = [], [root]
    while stack:
        n = stack.pop()
        if n.type in _FUNC_NODES[lang]:
            outline = []
            res.append(Func(_func_name(n, b), path, n.start_point[0] + 1, n.end_point[0] + 1,
                            _shape_ts(n, outline), outline=outline))
            continue
        stack.extend(n.children)
    return res

def functions(src: str, lang: str, path: str) -> list[Func]:
    if lang == "python":
        return _functions_py(src, path)
    return _functions_ts(src, path, lang)

def available(lang: str) -> bool:
    return lang == "python" or _parser(lang) is not None

# ------------------------------------------------------------------ сравнение
def _grams(shape: list[str], n: int = 4) -> Counter:
    return Counter(tuple(shape[i:i+n]) for i in range(max(1, len(shape) - n + 1)))

def func_similarity(a: Func, b: Func) -> float:
    """Доля узлов в общих упорядоченных блоках длиной от четырёх."""
    first, second = sorted((a.shape, b.shape))
    if first == second:
        return 1.0
    if not (a._g.keys() & b._g.keys()):
        return 0.0
    if len(first) * len(second) > 250_000:
        # Ограничиваем стоимость выравнивания крупных функций.
        return 2 * sum((a._g & b._g).values()) / (sum(a._g.values()) + sum(b._g.values()))
    blocks = SequenceMatcher(None, first, second, autojunk=False).get_matching_blocks()
    covered = sum(block.size for block in blocks if block.size >= 4)
    return 2 * covered / (len(first) + len(second))

def compare(fa: list[Func], fb: list[Func], min_ratio: float = 0.7) -> dict:
    """Каждой функции ищем самую похожую в другой работе, поэтому порядок функций не важен."""
    fa = [f for f in fa if len(f.shape) >= 6]
    fb = [f for f in fb if len(f.shape) >= 6]
    if not fa or not fb:
        return {"similarity": None, "pairs": []}
    for f in fa + fb:
        if not hasattr(f, "_g"):
            f._g = _grams(f.shape)
    def best(src, dst):
        total = weight = 0.0
        found = []
        for f in src:
            r, g = max(((func_similarity(f, g), g) for g in dst), key=lambda x: x[0])
            total += r * len(f.shape); weight += len(f.shape)
            found.append((r, f, g))
        return total / weight, found
    sa, pa = best(fa, fb)
    sb, _ = best(fb, fa)
    pairs = [{"a": f.name, "a_file": f.file, "a_lines": [f.line, f.end],
              "b": g.name, "b_file": g.file, "b_lines": [g.line, g.end], "ratio": round(r, 3)}
             for r, f, g in sorted(pa, key=lambda x: -x[0]) if r >= min_ratio]
    return {"similarity": round(min(sa, sb), 4), "pairs": pairs,
            "directional": [round(sa, 4), round(sb, 4)]}
