"""Операции из AST Python. Студенческий код разбирается без исполнения."""
import ast
import builtins
from collections import defaultdict
from math import sqrt


ARITHMETIC = {
    ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/", ast.FloorDiv: "//",
    ast.Mod: "%", ast.Pow: "**", ast.BitAnd: "&", ast.BitOr: "|", ast.BitXor: "^",
    ast.LShift: "<<", ast.RShift: ">>", ast.MatMult: "@",
}


def imports(tree):
    names = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.ImportFrom):
            for item in stmt.names:
                names[item.asname or item.name] = f"{stmt.module}.{item.name}"
        elif isinstance(stmt, ast.Import):
            for item in stmt.names:
                root = item.name.split(".")[0]
                names[item.asname or root] = item.name if item.asname else root
    return names


def _callee(call, names):
    target = call.func
    if isinstance(target, ast.Name):
        if target.id in names:
            return names[target.id]
        if target.id in vars(builtins):
            return target.id
    if isinstance(target, ast.Attribute):
        owner = target.value
        if isinstance(owner, ast.Name) and owner.id in names:
            return names[owner.id] + "." + target.attr
        return "." + target.attr
    return None


def _operand(node, typed):
    if isinstance(node, ast.Constant):
        if typed:
            return "<" + type(node.value).__name__ + ">"
        if isinstance(node.value, (str, bytes)) and len(node.value) > 80:
            return "<" + type(node.value).__name__ + ">"
        if isinstance(node.value, int) and node.value.bit_length() > 256:
            return "<int>"
        return repr(node.value)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "len":
        return "len(…)"
    return "_"


def _container(node):
    literal = {ast.List: "list", ast.Set: "set", ast.Dict: "dict", ast.Tuple: "tuple"}
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        if node.func.id in literal.values():
            return node.func.id
    return literal.get(type(node))


def _call(node, name, typed):
    arguments = [_operand(arg, typed) for arg in node.args]
    arguments.extend(f"{kw.arg}={_operand(kw.value, typed)}" for kw in node.keywords)
    return f"{name}({', '.join(arguments)})"


def _arithmetic(left, op, right, typed):
    return f"{_operand(left, typed)} {op} {_operand(right, typed)}"


def _comparison(left, op, right, containers, typed):
    if isinstance(op, (ast.In, ast.NotIn)):
        kind = containers.get(right.id) if isinstance(right, ast.Name) else _container(right)
        return "принадлежность · " + (kind or "коллекция")
    a, b = _operand(left, typed), _operand(right, typed)
    # Перестановка веток if/else может инвертировать проверку.
    if isinstance(op, (ast.Eq, ast.NotEq)):
        if {_operand(left, False), _operand(right, False)} == {"_", "0"}:
            return "проверка на ноль или пустоту"
        family = "равенство"
    elif isinstance(op, (ast.Is, ast.IsNot)):
        family = "идентичность"
    else:
        family = "порядок"
    return family + " · " + ", ".join(sorted((a, b)))


def extract(statements, names):
    """Первая строка каждой операции в текущей области видимости."""
    found, containers = {}, {}

    def record(line, describe, *args):
        # Храним и конкретные значения, и форму с типами на месте литералов.
        key = describe(*args, False), describe(*args, True)
        found.setdefault(key, line)

    stack = list(reversed(statements))
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        stack.extend(reversed(list(ast.iter_child_nodes(node))))
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    containers[target.id] = _container(node.value)
        elif isinstance(node, ast.Call):
            name = _callee(node, names)
            if name:
                record(node.lineno, _call, node, name)
        elif isinstance(node, (ast.BinOp, ast.AugAssign)):
            if isinstance(node, ast.BinOp):
                left, right = node.left, node.right
            else:
                left, right = node.target, node.value
            op = ARITHMETIC.get(type(node.op))
            if op:
                record(node.lineno, _arithmetic, left, op, right)
        elif isinstance(node, ast.Compare):
            left = node.left
            for op, right in zip(node.ops, node.comparators):
                record(node.lineno, _comparison, left, op, right, containers)
                left = right
        elif (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not)
              and isinstance(node.operand, ast.Name)):
            found.setdefault(("проверка на ноль или пустоту",) * 2, node.lineno)
    return found


def collect(functions):
    result = {}
    for fn in functions:
        for key, line in fn.operations.items():
            result.setdefault(key, (fn.file, line))
    return result


def compare(first, second, base):
    """Сверяем сходство формы программы с набором содержательных операций."""
    if base is None or not first or not second:
        return base, None
    same = first.keys() & second.keys()
    examples = [{"name": key[0], "a": first[key], "b": second[key]}
                for key in sorted(same, key=lambda key: (len(key[0]), key))[:8]]

    def unmatched(profile):
        by_form = defaultdict(list)
        for key in profile.keys() - same:
            by_form[key[1]].append(key)
        return by_form

    # Только оставшиеся операции. Одна строка с другим числом не должна
    # погасить сходство всего кода или совпасть с несколькими строками.
    left, right = unmatched(first), unmatched(second)
    partial = 0
    for form in sorted(left.keys() & right.keys()):
        partial += min(len(left[form]), len(right[form]))
        if len(examples) < 8:
            for a, b in zip(sorted(left[form]), sorted(right[form])):
                examples.append({"name": f"{a[0]} ↔ {b[0]}", "a": first[a], "b": second[b]})
                if len(examples) == 8:
                    break
    # Среднее двух коэффициентов Дайса, с учётом литералов и только их типов.
    dice = (2 * len(same) + partial) / (len(first) + len(second))
    # Одна общая операция без других подтверждений слишком неспецифична.
    score = sqrt(base * dice) if len(same) >= 2 else min(base, dice)
    return round(score, 4), {
        "base": base, "shared": len(same), "left": len(first), "right": len(second),
        "partial": partial, "similarity": round(dice, 4), "examples": examples,
        "complete": len(same) == len(first) == len(second),
    }
