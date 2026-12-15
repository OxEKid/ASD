"""Воспроизводимые следы промежуточных вычислений без запуска исходников."""
import ast
import operator
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import lru_cache

from . import native_ast
from .probe_model import (COMPARE, Model, Returned, Skip, Stop, Unsupported, bounded,
                          check_function, predicates, sequence)


class Steps(Model):
    """Учитываем порядок действий внутри одного примера и исходную строку."""
    def __init__(self, routine, args, guards):
        super().__init__(routine.fn, args, guards)
        self.routine = routine
        self.actions = defaultdict(list)
        self.functions = {routine.fn.name: (routine.fn, {})}
        self.frames = 0
        self.site = None
        self.loop_values = routine.loop_values

    def expr(self, node):
        parent = self.site
        self.site = node
        try:
            return super().expr(node)
        finally:
            self.site = parent

    def observe(self, action, line, *data):
        self.tick()
        # У счётчика цикла и переменной результата могут быть одинаковые
        # операторы даже на одной строке. Последовательности разделяем по узлам.
        if self.site not in self.routine.bookkeeping:
            # Записи коллекций сопоставляем как общий поток. Его может
            # создавать одна групповая операция или несколько отдельных.
            site = None if action in WRITES else self.site
            self.actions[action, site].append((repr(data), line))

    def push(self, target, key, line, value=None):
        super().push(target, key, line, value)
        if type(target) is dict:
            self.observe("значение по ключу", line, key, value)

    def arithmetic(self, left, op, right, line):
        if type(left) is int and type(right) is int:
            if isinstance(op, (ast.Mult, ast.Add)):
                left, right = sorted((left, right))
            self.observe(type(op).__name__, line, left, right)

    def combine(self, left, op, right, node):
        if type(left) is int and type(right) is int:
            self.arithmetic(left, op, right, node.lineno)
            return bounded({ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
                            ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}[type(op)](left, right))
        return super().combine(left, op, right, node)

    def compare(self, node):
        # Операторы с обратной ветвью дают одну и ту же проверку границы.
        left = self.expr(node.left)
        for op, b in zip(node.ops, node.comparators):
            right = self.expr(b)
            if isinstance(op, (ast.Is, ast.IsNot)) and left is not None and right is not None:
                raise Unsupported
            if (isinstance(op, (ast.Lt, ast.Gt, ast.LtE, ast.GtE, ast.Eq, ast.NotEq))
                    and type(left) in (str, int) and type(right) is type(left)):
                group = "равенство" if isinstance(op, (ast.Eq, ast.NotEq)) else "сравнение порядка"
                self.observe(group, node.lineno, *sorted((left, right)))
            if not COMPARE[type(op)](left, right):
                return False
            left = right
        return True

    def builtin(self, name, args, line):
        if name == "sum" and len(args) == 1:
            total = 0
            for value in sequence(args[0]):
                if type(value) is not int:
                    raise TypeError
                self.arithmetic(total, ast.Add(), value, line)
                total = bounded(total + value)
            return total
        return super().builtin(name, args, line)

    def call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id in self.functions:
            fn, scope = self.functions[node.func.id]
            # Вызовы ограничены кадрами и общим бюджетом шагов всей пробы.
            if self.frames >= 12 or len(node.args) != len(fn.args.args):
                raise Unsupported
            values = [self.expr(arg) for arg in node.args]
            old = self.env
            self.env = dict(scope)
            self.env.update({arg.arg: value for arg, value in zip(fn.args.args, values)})
            self.frames += 1
            try:
                self.block(fn.body)
            except Returned as output:
                return output.args[0]
            finally:
                self.env = old
                self.frames -= 1
            return None
        return super().call(node)

    def _value(self, node):
        if isinstance(node, ast.List) and node.elts:
            result = super()._value(node)
            if any(isinstance(part, ast.Subscript) for part in node.elts):
                for i, value in enumerate(result):
                    self.observe("запись в список", node.lineno, i, value)
            return result
        if isinstance(node, ast.Subscript) and not isinstance(node.slice, ast.Slice):
            data, index = self.expr(node.value), self.expr(node.slice)
            val = data[index]
            if isinstance(node.slice, (ast.Constant, ast.UnaryOp)) and type(index) is int:
                self.observe("чтение позиции", node.lineno, index, val)
            return bounded(val)
        return super()._value(node)

    def bind(self, target, value):
        if target in self.loop_values:
            self.observe("перебор значений", target.lineno, value)
        super().bind(target, value)

    def block(self, statements):
        for node in statements:
            parent = self.site
            self.site = node
            try:
                self.statement(node)
            finally:
                self.site = parent

    def statement(self, node):
        if isinstance(node, ast.FunctionDef):
            if node not in self.fn.body or self.frames:
                raise Unsupported
            self.functions[node.name] = (node, self.env)
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Subscript):
            obj = self.expr(node.target.value)
            key = self.expr(node.target.slice)
            if type(obj) is not dict:
                raise Unsupported
            self.push(obj, key, node.lineno, self.combine(obj[key], node.op, self.expr(node.value), node))
        else:
            super().block([node])
            if isinstance(node, ast.Assign) and len(node.targets) == 1:
                target = node.targets[0]
                if isinstance(target, ast.Name) and isinstance(node.value, ast.Name):
                    value = self.env[target.id]
                    if type(value) in (int, str):
                        self.observe("сохранение значения", node.lineno, value)


def checked_int(value, lang):
    if type(value) is not int:
        raise Unsupported
    if lang == "java":
        return (value + 2**31) % 2**32 - 2**31
    if not -(2**31) <= value < 2**31:
        raise Unsupported
    return value


class OutsideArray(Exception):
    """Длина или индекс не подходят массиву именно на этой пробе."""


class NativeSteps(Steps):
    """Целочисленная арифметика, индексация и ограничения типов C++ и Java."""
    def __init__(self, routine, args, guards):
        super().__init__(routine, args, guards)
        self.arguments = args

    def call(self, node):
        if isinstance(node.func, ast.Name) and node.func.id in ("min", "max", "abs"):
            args = [self.expr(part) for part in node.args]
            if any(type(x) is not int for x in args):
                raise Unsupported
            return checked_int(self.builtin(node.func.id, args, node.lineno), self.routine.lang)
        return Model.call(self, node)

    def combine(self, left, op, right, node):
        if type(left) is not int or type(right) is not int:
            raise Unsupported
        if getattr(node, "size_type", False) and min(left, right) < 0:
            raise Unsupported
        self.arithmetic(left, op, right, node.lineno)
        if isinstance(op, (ast.Mod, ast.FloorDiv)):
            if not right or (self.routine.lang == "cpp" and left == -(2**31) and right == -1):
                raise Unsupported
            quotient = abs(left) // abs(right)
            if (left < 0) != (right < 0):
                quotient = -quotient
            value = quotient if isinstance(op, ast.FloorDiv) else left - quotient * right
        else:
            value = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}[type(op)](left, right)
        if value < 0 and getattr(node, "size_type", False):
            raise Unsupported
        return checked_int(value, self.routine.lang)

    def compare(self, node):
        a = self.expr(node.left)
        b = self.expr(node.comparators[0])
        if (type(a) is not type(b) or type(a) not in (int, str, bool)
                or (type(a) is str and (len(a) != 1 or len(b) != 1))):
            raise Unsupported
        unsigned = getattr(node.left, "size_type", False) or getattr(node.comparators[0], "size_type", False)
        if unsigned and (type(a) is not int or min(a, b) < 0):
            raise Unsupported
        op = node.ops[0]
        group = "равенство" if isinstance(op, (ast.Eq, ast.NotEq)) else "сравнение порядка"
        self.observe(group, node.lineno, *sorted((a, b)))
        return COMPARE[type(op)](a, b)

    def _value(self, node):
        if isinstance(node, ast.Subscript):
            data, i = self.expr(node.value), self.expr(node.slice)
            if type(i) is not int:
                raise Unsupported
            if not 0 <= i < len(data):
                raise OutsideArray
            if isinstance(node.slice, ast.Constant):
                self.observe("чтение позиции", node.lineno, i, data[i])
            return data[i]
        value = super()._value(node)
        if isinstance(node, ast.UnaryOp) and type(value) is int:
            return checked_int(value, self.routine.lang)
        return value

    def bind(self, target, value):
        if isinstance(target, ast.Name):
            typ = self.routine.types[target.id]
            if typ == "array":
                # У локальной копии вектора и ссылки на массив разные семантики.
                if type(value) is not list or value or any(value is obj for obj in self.env.values()):
                    raise Unsupported
            elif typ == "size" and (type(value) is not int or not 0 <= value < 2**31):
                raise Unsupported
            elif typ == "int" and type(value) is not int:
                raise Unsupported
            elif typ == "bool" and type(value) is not bool:
                raise Unsupported
            elif typ == "char" and (type(value) is not str or len(value) != 1):
                raise Unsupported
            elif typ == "text" and type(value) is not str:
                raise Unsupported
        if isinstance(target, ast.Subscript):
            values, i = self.expr(target.value), self.expr(target.slice)
            if type(values) is not list or type(i) is not int or type(value) is not int:
                raise Unsupported
            if not 0 <= i < len(values):
                raise OutsideArray
            self.observe("запись в список", target.lineno, i, value)
            values[i] = value
            return
        super().bind(target, value)

    def result(self):
        tag, value = super().result()
        if self.routine.returns == "void" and tag == "NoneType":
            return "void", repr(self.arguments)
        expected = {"int":"int", "array":"list", "bool":"bool", "text":"str", "char":"str"}
        if tag != expected.get(self.routine.returns):
            raise Unsupported
        return tag, value

# Фиксированные серии коротких входов для каждой сигнатуры.
INTS = (0, 1, -1, 2, -2, 3, 5, 6, 8, 9, -4, 4)
TEXT = ("", "b", " A", "aB", "aA", "B7", "!!", "Ab a", "B2b", "a-b-c",
        "A  a", "aB!a", "3, 2", " x.Y ", "AbcCBA", "z#Y", " K\t4 b")
SERIES = ((), (3,), (-1,), (1, 2), (2, 1), (3, 3), (0, 1, -1), (2, 1, 2),
          (2, 2, 2, 2), (4, 3, 2, 1), (1, 2, 3, 4), (0, 5, 0, 2, 1),
          (1, 0, 2, 0, 1), (-2, -1, 0, 1, 3), (3, 1, 0, -1, -3)) + tuple(
          tuple((seed * 7 + j * 11) % 25 - 12 for j in range(3 + seed % 6))
          for seed in range(24))
POOLS = {"int": INTS, "array": SERIES, "text": TEXT}


def inputs(signature):
    types, literals = signature
    if not types:
        raise Unsupported
    if types in (("array", "int"), ("int", "array")):
        # Второй параметр может означать длину, индекс, искомый элемент
        # или границу отбора. Не полагаемся на имена переменных.
        for i, a in enumerate(SERIES):
            values = [len(a), len(a) // 2, INTS[i % len(INTS)]]
            if a:
                values.append(a[i % len(a)])
            for n in dict.fromkeys(values):
                yield (list(a), n) if types[0] == "array" else (n, list(a))
        return
    if types == ("int", "int"):
        for x in INTS:
            for y in INTS:
                yield x, y
        return
    if types[0] == "any":
        groups = [("int",), ("text",), ("array",)] if len(types) == 1 else [
            ("int","int"), ("text","text"), ("array","array"), ("array","int")]
    else:
        groups = [types]
    for group in groups:
        first = POOLS[group[0]]
        if len(group) == 1:
            for x in first:
                yield (list(x) if type(x) is tuple else x,)
            continue
        second = POOLS[group[1]]
        for i in range(max(len(first),len(second))):
            a, b = first[i % len(first)], second[(i + 3) % len(second)]
            yield (list(a) if type(a) is tuple else a, list(b) if type(b) is tuple else b)
            if type(a) is tuple and type(b) is tuple:
                yield list(a), list(reversed(a))
                yield list(a), list(a[1:])
            if type(a) is tuple and a and type(b) is int:
                yield list(a), a[i % len(a)]
    if types == ("any",):
        for i, word in enumerate(TEXT):
            yield ([word, TEXT[(i+2) % len(TEXT)], " K ", word],)
        # Одно и то же правило для любого короткого строкового литерала.
        for marker in literals:
            for word in TEXT:
                yield ([marker+word, word, word+marker],)


@dataclass
class Trace:
    signature: tuple
    lang: str
    answers: tuple
    signals: dict
    success: int
    control: bool
    function: str
    line: int


def describe(source, lang):
    try:
        if lang == "python":
            fn = check_function(source, local_calls=True)
            routine = native_ast.Routine(fn, lang, ("any",)*len(fn.args.args), "", {})
            markers = tuple(sorted({n.value for n in ast.walk(fn) if isinstance(n, ast.Constant)
                                    and type(n.value) is str and 0 < len(n.value) <= 8}))
            if len(markers) > 4:
                return None
        else:
            routine = native_ast.translate(source, lang)
            fn, markers = routine.fn, ()
        signature = routine.params, markers
        # Технические действия обхода не являются признаками решения.
        nodes = list(ast.walk(fn))
        routine.loop_values = {n.target for n in nodes if isinstance(n, (ast.For, ast.comprehension))
                               and isinstance(n.iter, ast.Name)}
        indices = {n.slice.id for n in nodes if isinstance(n, ast.Subscript)
                   and isinstance(n.slice, ast.Name)}
        routine.bookkeeping = {n for n in nodes if isinstance(n, ast.AugAssign)
                               and isinstance(n.target, ast.Name) and n.target.id in indices}
        for loop in nodes:
            if isinstance(loop, ast.While) and any(isinstance(n, ast.Name) and n.id in indices
                                                   for n in ast.walk(loop.test)):
                routine.bookkeeping.update(ast.walk(loop.test))
        guards = predicates(fn)
        paths, answers, effects = {}, [], set()
        signals = defaultdict(dict)
        groups = defaultdict(list)
        cls = Steps if lang == "python" else NativeSteps
        for index, args in enumerate(inputs(signature)):
            original = repr(args)
            group = tuple(type(x) for x in args)
            model = cls(routine, args, guards)
            try:
                result = model.result()
            except OutsideArray:
                if len(args) != 2:
                    return None
                answers.append(None)
                continue
            except (TypeError, IndexError, KeyError, ValueError, ZeroDivisionError, StopIteration):
                if lang != "python":
                    return None
                answers.append(None)
                continue
            after = repr(args)
            answers.append((result, after if original != after else None))
            groups[group].append(index)
            changed = original != after
            produces_value = result[0] != "void" and result[1] not in {repr(x) for x in args}
            if (result[0] == "void" and changed) or produces_value:
                effects.add(index)
            paths[index] = model.paths
            for op, events in model.actions.items():
                signals[op][index] = (tuple(value for value, line in events), events[0][1])
        # Например, нулевой скаляр попадает в ветку «пусто» функции для списка.
        # Единичное принятие чужого типа не делает его рабочим доменом функции.
        informative = set()
        if not groups:
            return None
        for group in groups.values():
            if len(group) < 8:
                for i in group:
                    answers[i] = None
            elif len({answers[i] for i in group}) >= 2:
                # Постоянные ответы для целого типа аргументов проверяются
                # на противоречия, но не дают подтверждения и не меняют долю.
                informative.update(group)
        covered = set().union(*(paths[i] for i in informative))
        if len(informative & effects) < 3 or len(covered) != 2 * len(guards):
            informative.clear()
        refined = {k:{i:v for i,v in group.items() if i in informative}
                   for k,group in signals.items()}
        flow = any(isinstance(n, (ast.For, ast.While, ast.If, ast.IfExp, ast.comprehension))
                   for n in ast.walk(fn))
        return Trace(signature, lang, tuple(answers), {k:v for k,v in refined.items() if v},
                     len(informative), flow, fn.name, fn.lineno)
    except (SyntaxError, Unsupported, RecursionError, ValueError, OverflowError, Skip, Stop):
        return None


DISPLAY = {"Mult":"умножение", "Add":"сложение", "Sub":"вычитание",
           "FloorDiv":"целочисленное деление", "Mod":"остаток от деления"}
WRITES = {"запись в список", "новый ключ в хеш-таблице", "значение по ключу"}
CONTROL = {"перебор значений", "сравнение порядка", "равенство", "чтение позиции"}


@lru_cache(maxsize=32)
def input_labels(signature):
    return tuple(repr(args[0] if len(args) == 1 else args) for args in inputs(signature))


def describe_answer(answer):
    if answer is None:
        return "вход не подошёл модели"
    (tag, result), changed = answer
    if tag == "void":
        return "после вызова " + result
    return result + (" · после вызова " + changed if changed else "")


def explain(left, right):
    """Короткий контрпример для преподавателя. На оценку не влияет."""
    if left is None or right is None or left.signature != right.signature or left.answers == right.answers:
        return None
    trials = list(zip(left.answers, right.answers))
    comparable = sum(a is not None and b is not None for a, b in trials)
    if comparable < 8:
        return None
    labels = input_labels(left.signature)
    different = (i for i, (a, b) in enumerate(trials) if a != b)
    i = min(different, key=lambda j: (None in trials[j], len(labels[j])))
    a, b = trials[i]
    return dict(inputs=labels[i], left=describe_answer(a), right=describe_answer(b),
                partial=None in (a, b), comparable=comparable,
                equal=sum(a == b and a is not None for a, b in trials))


def walkthrough(profile, confirmed, matched):
    """Показываем реальные операнды общей пробы. Строки программы не вычисляются."""
    signs = {"Mult": "×", "Add": "+", "Sub": "−", "FloorDiv": "div", "Mod": "%"}
    labels = input_labels(profile.signature)
    for i in sorted(confirmed, key=lambda x: (len(labels[x]), x)):
        if len(labels[i]) > 64 or len(describe_answer(profile.answers[i])) > 96:
            continue
        rows = []
        for op in signs:
            events = matched.get(op, {}).get(i, ())
            if not 2 <= len(events) <= 5 or len(set(events)) < 2:
                continue
            # В следе арифметики хранятся только пары целых чисел.
            values = [event[1:-1].replace(", ", " " + signs[op] + " ") for event in events]
            rows.append((DISPLAY[op], " → ".join(values)))
        if len(rows) >= 2:
            return dict(inputs=labels[i], result=describe_answer(profile.answers[i]), rows=rows)
    return None


def compare(left, right, static):
    if (static is None or left is None or right is None or left.signature != right.signature
            or left.answers != right.answers or not (left.control or right.control)):
        return None
    # Разные существенные преобразования, даже при совпадении выхода,
    # не считаем эквивалентной записью одних и тех же действий.
    def core(profile):
        return {key for key,_ in profile.signals if key.startswith("str.") or key in
                ("abs", "sorted", "новый ключ в хеш-таблице", "значение по ключу", "Mult", "Mod", "FloorDiv")}
    if core(left) != core(right):
        return None
    shared, support, matched = [], Counter(), {}
    # Совпадения обхода и условия недостаточно. Должно совпасть также хотя бы
    # одно преобразование данных, накопление результата или запись.
    transformed = set()
    def grouped(profile):
        table = defaultdict(list)
        for (op,_), trials in profile.signals.items():
            table[op].append(trials)
        return table
    one, two = grouped(left), grouped(right)
    for op in sorted(one.keys() & two.keys()):
        best = None
        for a in one[op]:
            for b in two[op]:
                common = sorted(i for i in a.keys() & b.keys() if a[i][0] == b[i][0])
                if len(common) < 3 or len({a[i][0] for i in common}) < 2:
                    continue
                if best is None or len(common) > len(best[0]):
                    best = (common, a[common[0]][1], b[common[0]][1], a)
        if best:
            common, line_a, line_b, records = best
            if op in DISPLAY:
                matched[op] = {i: records[i][0] for i in common}
            support.update(common)
            if op not in CONTROL:
                transformed.update(common)
            shared.append({"name": DISPLAY.get(op,op), "a":line_a, "b":line_b, "count":len(common)})
    confirmed = {i for i in transformed if support[i] >= 2}
    if len(confirmed) < 3:
        return None
    examples = []
    for i, args in enumerate(input_labels(left.signature)):
        if i in confirmed and len(left.answers[i][0][1]) <= 96:
            examples.append((args, describe_answer(left.answers[i])))
            if len(examples) == 4:
                break
    return dict(static=static, similarity=round(len(confirmed)/left.success,4),
                matched=left.success, attempted=len(left.answers), supported=len(confirmed),
                shared=shared, examples=examples, ordered=True,
                walkthrough=walkthrough(left, confirmed, matched))
