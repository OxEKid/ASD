"""Конечная модель выражений и циклов для небольших учебных функций.

Дерево остаётся данными. Имена из программы не разрешаются в окружении
процесса. Все допустимые операции и типы значений перечислены явно.
"""
import ast
import operator
from collections import defaultdict


class Unsupported(Exception):
    """Фрагмент или расход ресурсов за пределами модели."""


class Returned(Exception):
    pass


class Skip(Exception):
    pass


class Stop(Exception):
    pass


class Cursor:
    def __init__(self, values):
        self.rest = iter(values)


SCALARS = (str, int, bool, type(None))
MAX_ITEMS = 48
MAX_STEPS = 640
MAX_NODES = 180
MAX_SOURCE = 6000
STRING = {
    "lower": str.lower, "upper": str.upper, "casefold": str.casefold,
    "strip": str.strip, "lstrip": str.lstrip, "rstrip": str.rstrip,
    "isalpha": str.isalpha, "isalnum": str.isalnum, "isdigit": str.isdigit,
    "isspace": str.isspace, "startswith": str.startswith, "endswith": str.endswith,
    "split": str.split, "replace": str.replace,
}
ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
              ast.Mod: operator.mod, ast.FloorDiv: operator.floordiv}
COMPARE = {
    ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
    ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b, ast.Is: operator.is_, ast.IsNot: operator.is_not,
}
BUILTINS = {"abs", "len", "min", "max", "sum", "all", "any", "sorted", "reversed",
            "iter", "next", "list", "tuple", "dict", "set", "zip", "enumerate", "range"}
METHODS = {"append", "extend", "add", "fromkeys", "get", "setdefault",
           "keys", "values", "sort", "join"} | STRING.keys()
ALLOWED = {
    ast.FunctionDef, ast.arguments, ast.arg, ast.Name, ast.Load, ast.Store,
    ast.Constant, ast.List, ast.Tuple, ast.Dict, ast.Set, ast.Subscript, ast.Slice,
    ast.Assign, ast.AugAssign, ast.Expr, ast.If, ast.IfExp, ast.For, ast.While,
    ast.Break, ast.Continue, ast.Pass, ast.Return, ast.Call, ast.Attribute,
    ast.Compare, ast.BinOp, ast.UnaryOp, ast.USub, ast.UAdd, ast.Not, ast.BoolOp,
    ast.And, ast.Or, ast.ListComp, ast.SetComp, ast.comprehension,
    *ARITHMETIC, *COMPARE,
}


def bounded(value):
    if type(value) is int and value.bit_length() > 32:
        raise Unsupported
    if type(value) in (str, tuple, list, range, dict, set) and len(value) > MAX_ITEMS:
        raise Unsupported
    return value


def scalar(value):
    if type(value) not in SCALARS:
        raise Unsupported
    return bounded(value)


def item(value):
    if type(value) is tuple:
        for part in bounded(value):
            scalar(part)
        return value
    return scalar(value)


def check_function(source, *, local_calls=False):
    if len(source) > MAX_SOURCE:
        raise Unsupported
    module = ast.parse(source)
    if len(module.body) != 1 or not isinstance(module.body[0], ast.FunctionDef):
        raise Unsupported
    fn = module.body[0]
    args = fn.args
    if (fn.decorator_list or args.vararg or args.kwarg or args.defaults or args.kwonlyargs
            or args.posonlyargs or len(args.args) not in (1, 2)):
        raise Unsupported
    nodes = list(ast.walk(fn))
    local_names = set()
    if local_calls:
        for nested in nodes:
            if isinstance(nested, ast.FunctionDef):
                params = nested.args
                if (nested.name in local_names or nested.name in BUILTINS or nested.decorator_list
                        or params.vararg or params.kwarg or params.defaults or params.kwonlyargs
                        or params.posonlyargs or len(params.args) > 3):
                    raise Unsupported
                local_names.add(nested.name)
    attributes = {n.func for n in nodes if isinstance(n, ast.Call)}
    for index, n in enumerate(nodes):
        if index >= MAX_NODES or type(n) not in ALLOWED:
            raise Unsupported
        if isinstance(n, ast.Constant):
            scalar(n.value)
        if isinstance(n, ast.Call):
            if isinstance(n.func, ast.Name):
                if n.func.id not in BUILTINS and n.func.id not in local_names:
                    raise Unsupported
            elif not isinstance(n.func, ast.Attribute):
                raise Unsupported
        if isinstance(n, ast.Attribute) and (n not in attributes or n.attr not in METHODS):
            raise Unsupported
        if isinstance(n, (ast.For, ast.While)) and n.orelse:
            raise Unsupported
        if isinstance(n, ast.comprehension) and n.is_async:
            raise Unsupported
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n.id in BUILTINS | local_names:
            raise Unsupported
        if local_calls and isinstance(n, ast.arg) and n.arg in BUILTINS | local_names:
            raise Unsupported
    if fn.name in BUILTINS or any(arg.arg in BUILTINS for arg in args.args):
        raise Unsupported
    return fn


def sequence(value):
    if type(value) is Cursor:
        return list(value.rest)
    if type(value) in (str, tuple, list, dict, range):
        return list(bounded(value))
    raise TypeError


def predicates(fn):
    """Условия ветвлений, включая части цепочек с коротким замыканием."""
    nodes = set()
    for node in ast.walk(fn):
        if isinstance(node, (ast.If, ast.While, ast.IfExp)):
            nodes.add(node.test)
        elif isinstance(node, ast.comprehension):
            nodes.update(node.ifs)
        elif isinstance(node, ast.BoolOp):
            nodes.update(node.values)
    return nodes


class Model:
    def __init__(self, fn, args, guards):
        self.fn = fn
        self.env = {name.arg: value for name, value in zip(fn.args.args, args)}
        self.steps = MAX_STEPS
        self.events = defaultdict(dict)
        self.guards = guards
        self.paths = set()

    def tick(self):
        self.steps -= 1
        if self.steps < 0:
            raise Unsupported

    def observe(self, action, line, *data):
        self.tick()
        self.events[action].setdefault(repr(data), line)

    def push(self, target, key, line, value=None):
        # Только скаляры и плоские кортежи. Циклических ссылок быть не может.
        key = item(key)
        if type(target) is list:
            self.observe("запись в список", line, len(target), key)
            target.append(key)
        elif type(target) in (dict, set):
            if key not in target:
                self.observe("новый ключ в хеш-таблице", line, key)
            if type(target) is set:
                target.add(key)
            else:
                target[key] = item(value)
        else:
            raise TypeError
        bounded(target)

    def builtin(self, name, args, line):
        if name == "len":
            return len(*args)
        if name == "abs":
            result = abs(*args)
            self.observe(name, line, *args)
            return result
        if name == "range":
            return bounded(range(*args))
        if name in ("iter", "next"):
            if name == "iter" and len(args) == 1:
                return Cursor(sequence(args[0]))
            if name == "next" and args and type(args[0]) is Cursor:
                return next(args[0].rest, *args[1:])
            raise TypeError
        if name in ("zip", "enumerate"):
            if name == "zip":
                if len(args) > 4:
                    raise Unsupported
                rows = zip(*(sequence(a) for a in args))
            else:
                rows = enumerate(sequence(args[0]), *args[1:])
            return [item(row) for row in rows]
        if name in ("list", "tuple", "set", "dict") and len(args) <= 1:
            values = sequence(args[0]) if args else []
            if name == "tuple":
                return item(tuple(values))
            result = {"list": [], "set": set(), "dict": {}}[name]
            for x in values:
                if name == "dict":
                    k, v = x
                    self.push(result, k, line, v)
                else:
                    self.push(result, x, line)
            return result
        if name in ("min", "max", "sum", "any", "all", "sorted", "reversed"):
            if name in ("min", "max") and len(args) > 1:
                kind, values = "arguments", args
            elif len(args) == 1:
                kind = type(args[0]).__name__
                values = args[0] if type(args[0]) is set else sequence(args[0])
            else:
                raise Unsupported
            if name == "reversed":
                return Cursor(list(reversed(values)))
            operation = {"min": min, "max": max, "sum": sum,
                         "any": any, "all": all, "sorted": sorted}[name]
            if name == "sum" and any(type(x) not in (int, bool) for x in values):
                raise TypeError
            # Учитываем, над чем выполнена операция. Совпадение конечного
            # ответа проверяется отдельно и не должно засчитываться два раза.
            signature = sorted(map(repr, values)) if type(values) is set else values
            self.observe(name, line, kind, signature)
            return bounded(operation(values))
        raise Unsupported

    def method(self, receiver, name, args, line):
        if name in STRING:
            if type(receiver) is not str:
                raise TypeError
            for arg in args:
                scalar(arg)
            result = bounded(STRING[name](receiver, *args))
            self.observe("str." + name, line, receiver, *args)
            return result
        if name == "join" and type(receiver) is str and len(args) == 1:
            return bounded(receiver.join(sequence(args[0])))
        if name in ("append", "extend", "add") and len(args) == 1:
            if type(receiver) is not (set if name == "add" else list):
                raise TypeError
            if args[0] is receiver:
                raise Unsupported
            for value in sequence(args[0]) if name == "extend" else args:
                self.push(receiver, value, line)
            return None
        if name == "sort" and type(receiver) is list and not args:
            self.observe("sorted", line, "list", receiver)
            receiver.sort()
            return None
        if type(receiver) is dict:
            if name == "keys" and not args:
                return list(receiver)
            if name == "values" and not args:
                return list(receiver.values())
            if name == "get":
                return receiver.get(*args)
            if name == "setdefault" and len(args) in (1, 2):
                if args[0] not in receiver:
                    self.push(receiver, args[0], line, args[1] if len(args) == 2 else None)
                return receiver[args[0]]
        raise TypeError

    def call(self, node):
        target = node.func
        if isinstance(target, ast.Name):
            return self.builtin(target.id, [self.expr(x) for x in node.args], node.lineno)
        if (target.attr == "fromkeys" and isinstance(target.value, ast.Name)
                and target.value.id == "dict" and len(node.args) in (1, 2)):
            values = self.expr(node.args[0])
            default = self.expr(node.args[1]) if len(node.args) == 2 else None
            result = {}
            for value in sequence(values):
                self.push(result, value, node.lineno, default)
            return result
        owner = self.expr(target.value)
        return self.method(owner, target.attr, [self.expr(x) for x in node.args], node.lineno)

    def combine(self, left, op, right, node):
        if type(left) is type(right) is str and isinstance(op, ast.Add):
            return bounded(left + right)
        if type(left) not in (int, bool) or type(right) not in (int, bool):
            raise TypeError
        if not isinstance(node.value if isinstance(node, ast.AugAssign) else node.right, ast.Constant):
            self.observe(type(op).__name__, node.lineno, left, right)
        return bounded(ARITHMETIC[type(op)](left, right))

    def compare(self, node):
        a = node.left
        left = self.expr(a)
        for op, b in zip(node.ops, node.comparators):
            right = self.expr(b)
            if isinstance(op, (ast.Is, ast.IsNot)) and left is not None and right is not None:
                raise Unsupported
            if (isinstance(op, (ast.Lt, ast.Gt, ast.LtE, ast.GtE, ast.Eq, ast.NotEq))
                    and type(left) in SCALARS and type(right) in SCALARS
                    and not isinstance(a, ast.Constant) and not isinstance(b, ast.Constant)):
                action = "равенство" if isinstance(op, (ast.Eq, ast.NotEq)) else "сравнение порядка"
                self.observe(action, node.lineno, *sorted((repr(left), repr(right))))
            if not COMPARE[type(op)](left, right):
                return False
            a, left = b, right
        return True

    def expr(self, node):
        self.tick()
        value = self._value(node)
        if node in self.guards:
            self.paths.add((node, bool(value)))
        return value

    def _value(self, node):
        if isinstance(node, ast.Name):
            if node.id not in self.env:
                raise Unsupported
            return self.env[node.id]
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            values = bounded([item(self.expr(x)) for x in node.elts])
            if isinstance(node, ast.Tuple):
                return item(tuple(values))
            if isinstance(node, ast.Set):
                return set(values)
            return values
        if isinstance(node, ast.Dict):
            return bounded({item(self.expr(k)): item(self.expr(v))
                            for k, v in zip(node.keys, node.values)})
        if isinstance(node, ast.Subscript):
            seq = self.expr(node.value)
            if isinstance(node.slice, ast.Slice):
                s = node.slice
                idx = slice(*(self.expr(x) if x else None for x in (s.lower, s.upper, s.step)))
            else:
                idx = self.expr(node.slice)
            return bounded(seq[idx])
        if isinstance(node, ast.Call):
            return self.call(node)
        if isinstance(node, ast.BinOp):
            return self.combine(self.expr(node.left), node.op, self.expr(node.right), node)
        if isinstance(node, ast.UnaryOp):
            val = self.expr(node.operand)
            if isinstance(node.op, ast.Not):
                return not val
            return bounded(-val if isinstance(node.op, ast.USub) else +val)
        if isinstance(node, ast.Compare):
            return self.compare(node)
        if isinstance(node, ast.BoolOp):
            for term in node.values:
                value = self.expr(term)
                if bool(value) == isinstance(node.op, ast.Or):
                    break
            return value
        if isinstance(node, ast.IfExp):
            return self.expr(node.body if self.expr(node.test) else node.orelse)
        if isinstance(node, (ast.ListComp, ast.SetComp)) and len(node.generators) == 1:
            gen = node.generators[0]
            saved = self.env.copy()
            result = [] if isinstance(node, ast.ListComp) else set()
            for value in sequence(self.expr(gen.iter)):
                self.bind(gen.target, value)
                if all(self.expr(cond) for cond in gen.ifs):
                    self.push(result, self.expr(node.elt), node.lineno)
            self.env = saved
            return result
        raise Unsupported

    def bind(self, target, value):
        self.tick()
        if isinstance(target, ast.Name):
            self.env[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            values = sequence(value)
            if len(values) != len(target.elts):
                raise ValueError
            for name, part in zip(target.elts, values):
                self.bind(name, part)
        elif isinstance(target, ast.Subscript):
            container = self.expr(target.value)
            key = self.expr(target.slice)
            if type(container) is dict:
                self.push(container, key, target.lineno, value)
            elif type(container) is list:
                container[key] = item(value)
                self.observe("запись в список", target.lineno, key, value)
            else:
                raise Unsupported
        else:
            raise Unsupported

    def block(self, statements):
        for node in statements:
            self.tick()
            if isinstance(node, ast.Assign):
                value = self.expr(node.value)
                for target in node.targets:
                    self.bind(target, value)
            elif isinstance(node, ast.AugAssign):
                if not isinstance(node.target, ast.Name):
                    raise Unsupported
                self.bind(node.target, self.combine(self.expr(node.target), node.op,
                                                    self.expr(node.value), node))
            elif isinstance(node, ast.Expr):
                self.expr(node.value)
            elif isinstance(node, ast.If):
                self.block(node.body if self.expr(node.test) else node.orelse)
            elif isinstance(node, (ast.While, ast.For)):
                values = None
                if isinstance(node, ast.For):
                    values = iter(sequence(self.expr(node.iter)))
                while True:
                    self.tick()
                    if values is not None:
                        try:
                            value = next(values)
                        except StopIteration:
                            break
                        self.bind(node.target, value)
                    elif not self.expr(node.test):
                        break
                    try:
                        self.block(node.body)
                    except Skip:
                        continue
                    except Stop:
                        break
            elif isinstance(node, ast.Return):
                raise Returned(self.expr(node.value) if node.value else None)
            elif isinstance(node, ast.Continue):
                raise Skip
            elif isinstance(node, ast.Break):
                raise Stop
            elif not isinstance(node, ast.Pass):
                raise Unsupported

    def result(self):
        try:
            self.block(self.fn.body)
        except Returned as output:
            value = output.args[0]
            if type(value) not in (*SCALARS, tuple, list, dict, set):
                raise Unsupported
            if type(value) is set:
                return "set", repr(sorted(map(repr, value)))
            return type(value).__name__, repr(value)
        return "NoneType", "None"
