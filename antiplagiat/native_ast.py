"""Перевод ограниченного подмножества C++ и Java в узлы модели.

Никаких компиляторов, генерации исполняемого текста или загрузки классов.
Неподдерживаемое дерево отклоняется целиком, в том числе недостижимый код.
"""
import ast
import re
from dataclasses import dataclass, field as data_field

from . import ast_compare
from .probe_model import MAX_SOURCE, MAX_NODES, Unsupported

OPS = {"+": ast.Add, "-": ast.Sub, "*": ast.Mult, "/": ast.FloorDiv, "%": ast.Mod}
TESTS = {"==": ast.Eq, "!=": ast.NotEq, "<": ast.Lt, ">": ast.Gt, "<=": ast.LtE, ">=": ast.GtE}
COMMENTS = {"comment", "line_comment", "block_comment"}
MATH = {"abs": 1, "min": 2, "max": 2}
TYPES = {"int": "int", "bool": "bool", "boolean": "bool", "char": "char",
         "size_t": "size", "std::size_t": "size", "void": "void",
         "std::string": "text", "string": "text", "String": "text",
         "vector<int>": "array", "std::vector<int>": "array", "int[]": "array",
         "List<Integer>": "array", "ArrayList<Integer>": "array"}


@dataclass
class Routine:
    fn: ast.FunctionDef
    lang: str
    params: tuple
    returns: str
    types: dict
    loop_values: set = data_field(default_factory=set)
    bookkeeping: set = data_field(default_factory=set)


def children(node):
    return [child for child in node.named_children if child.type not in COMMENTS]


def only(node):
    parts = children(node)
    if len(parts) != 1:
        raise Unsupported
    return parts[0]


def field(node, name):
    child = node.child_by_field_name(name)
    if child is None:
        raise Unsupported
    return child


def at(node, expr):
    expr.lineno = node.start_point[0] + 1
    expr.col_offset = node.start_point[1]
    return expr


def name(value, store=False):
    return ast.Name(id=value, ctx=ast.Store() if store else ast.Load())


class Translator:
    def __init__(self, source, lang):
        self.src = source.encode("utf-8")
        self.lang = lang
        self.types = {}
        self.readonly = set()

    def text(self, node):
        return self.src[node.start_byte:node.end_byte].decode("utf-8")

    def compact(self, node):
        return re.sub(r"\s+", "", self.text(node))

    def type_of(self, node):
        value = TYPES.get(self.compact(field(node, "type")))
        if not value:
            raise Unsupported
        return value

    def declare(self, ident, kind):
        if ident.type != "identifier":
            raise Unsupported
        var = self.text(ident)
        if var in self.types:
            # Не моделируем затенение имён в разных блоках.
            raise Unsupported
        self.types[var] = kind
        return var

    def variable(self, node):
        value = self.text(node)
        if node.type != "identifier" or value not in self.types:
            raise Unsupported
        return value

    def parameters(self, params):
        result = []
        for p in children(params):
            if p.type not in ("parameter_declaration", "formal_parameter"):
                raise Unsupported
            kind = self.type_of(p)
            token = field(p, "declarator" if self.lang == "cpp" else "name")
            by_reference = token.type == "reference_declarator"
            if by_reference:
                token = only(token)
            if token.type == "array_declarator" and token.child_by_field_name("size") is None:
                if kind != "int":
                    raise Unsupported
                kind, token = "array", only(token)
                by_reference = True
            if p.child_by_field_name("dimensions") is not None:
                raise Unsupported
            var = self.declare(token, kind)
            if kind not in ("int", "text", "array"):
                raise Unsupported
            const = any(self.text(x) == "const" for x in children(p))
            if by_reference and kind != "array" and not const:
                raise Unsupported
            if const or kind == "text" or (self.lang == "cpp" and kind == "array" and not by_reference):
                self.readonly.add(var)
            result.append(ast.arg(arg=var))
        if not 1 <= len(result) <= 2:
            raise Unsupported
        return result

    def routine(self):
        parser = ast_compare._parser(self.lang)
        if parser is None:
            raise Unsupported
        root = parser.parse(self.src).root_node
        if root.has_error:
            raise Unsupported
        if self.lang == "cpp":
            parts = [n for n in children(root) if n.type not in ("preproc_include", "using_declaration")]
            if any(n.type != "function_definition" for n in parts):
                raise Unsupported
            method = self.select_method(parts)
            declarator = field(method, "declarator")
            if declarator.type != "function_declarator":
                raise Unsupported
            identifier = field(declarator, "declarator")
        else:
            classes = [n for n in children(root) if n.type not in ("import_declaration", "package_declaration")]
            if len(classes) != 1 or classes[0].type != "class_declaration":
                raise Unsupported
            parts = children(field(classes[0], "body"))
            if any(n.type != "method_declaration" for n in parts):
                raise Unsupported
            method = self.select_method(parts)
            identifier = field(method, "name")
            declarator = method
        if identifier.type != "identifier":
            raise Unsupported
        returns = self.type_of(method)
        args = self.parameters(field(declarator, "parameters"))
        params = tuple(self.types[p.arg] for p in args)
        if returns == "size" or (returns == "void" and "array" not in params):
            raise Unsupported
        statements = self.statements(field(method, "body"))
        fn = at(method, ast.FunctionDef(
            name=self.text(identifier),
            args=ast.arguments(posonlyargs=[], args=args, kwonlyargs=[], kw_defaults=[], defaults=[]),
            body=statements, decorator_list=[]))
        if sum(1 for _ in ast.walk(fn)) > MAX_NODES:
            raise Unsupported
        return Routine(fn, self.lang, params, returns, self.types)

    def select_method(self, parts):
        helpers, drivers = [], []
        for node in parts:
            target = field(field(node, "declarator"), "declarator") if self.lang == "cpp" else field(node,"name")
            (drivers if self.text(target) == "main" else helpers).append(node)
        if len(helpers) != 1 or len(drivers) > 1:
            raise Unsupported
        if drivers:
            # Разбирается только единственная вычислительная функция,
            # которую main действительно вызывает.
            target = field(field(helpers[0], "declarator"), "declarator") if self.lang == "cpp" else field(helpers[0],"name")
            stack = [field(drivers[0], "body")]
            while stack:
                node = stack.pop()
                if node.type in ("call_expression", "method_invocation") and not (
                        self.lang == "java" and node.child_by_field_name("object") is not None):
                    call_name = field(node, "function" if self.lang == "cpp" else "name")
                    if self.text(call_name) == self.text(target):
                        break
                stack.extend(children(node))
            else:
                raise Unsupported
        return helpers[0]

    def call(self, node):
        args = [self.expr(c) for c in children(field(node, "arguments"))]
        if self.lang == "java":
            target = field(node, "object")
            method = self.text(field(node, "name"))
            direct = self.text(target) == "Math" and "Math" not in self.types
        else:
            fn = field(node, "function")
            direct = fn.type in ("identifier", "qualified_identifier")
            if direct:
                method = self.compact(fn).removeprefix("std::")
            else:
                if fn.type != "field_expression" or "->" in self.text(fn):
                    raise Unsupported
                target, method = field(fn, "argument"), self.text(field(fn, "field"))
        if direct:
            if MATH.get(method) != len(args):
                raise Unsupported
            return ast.Call(func=name(method), args=args, keywords=[])
        var = self.variable(target)
        kind = self.types[var]
        if not args and ((kind == "text" and method == "length")
                         or (method == "size" and kind in ("array", "text"))):
            value = ast.Call(func=name("len"), args=[name(var)], keywords=[])
            value.size_type = self.lang == "cpp"
            return value
        if method in ("get", "at", "charAt") and len(args) == 1 and kind in ("array", "text"):
            return ast.Subscript(value=name(var), slice=args[0], ctx=ast.Load())
        if method in ("push_back", "add") and len(args) == 1 and kind == "array" and var not in self.readonly:
            return ast.Call(func=ast.Attribute(value=name(var), attr="append", ctx=ast.Load()),
                            args=args, keywords=[])
        raise Unsupported

    def expr(self, node):
        return at(node, self._expr(node))

    def _expr(self, n):
        k = n.type
        if k in ("parenthesized_expression", "condition_clause"):
            return self.expr(only(n))
        if k == "identifier":
            var = self.variable(n)
            value = name(var)
            value.size_type = self.types[var] == "size"
            return value
        if k == "cast_expression" and self.compact(field(n, "type")) == "int":
            value = self.expr(field(n, "value"))
            if not isinstance(value, (ast.Call, ast.Name)) or not getattr(value, "size_type", False):
                raise Unsupported
            value.size_type = False
            return value
        if k in ("true", "false"):
            return ast.Constant(k == "true")
        if k in ("decimal_integer_literal", "number_literal"):
            raw = self.text(n)
            if not re.fullmatch(r"-?(0|[1-9][0-9]{0,9})", raw) or not -(2**31) <= int(raw) < 2**31:
                raise Unsupported
            return ast.Constant(int(raw))
        if k in ("char_literal", "character_literal"):
            raw = self.text(n)
            if len(raw) != 3 or not raw[1].isascii():
                raise Unsupported
            return ast.Constant(raw[1])
        if k in ("method_invocation", "call_expression"):
            return self.call(n)
        if k == "field_access" and self.text(field(n, "field")) == "length":
            var = self.variable(field(n, "object"))
            if self.types[var] != "array":
                raise Unsupported
            return ast.Call(func=name("len"), args=[name(var)], keywords=[])
        if k in ("subscript_expression", "array_access"):
            if k == "array_access":
                base, index = field(n, "array"), field(n, "index")
            else:
                base, index = field(n, "argument"), only(field(n, "indices"))
            var = self.variable(base)
            if self.types[var] not in ("array", "text"):
                raise Unsupported
            return ast.Subscript(value=name(var), slice=self.expr(index), ctx=ast.Load())
        if k == "binary_expression":
            left, right = self.expr(field(n, "left")), self.expr(field(n, "right"))
            op = self.text(field(n, "operator"))
            if op in OPS:
                result = ast.BinOp(left=left, op=OPS[op](), right=right)
                result.size_type = getattr(left, "size_type", False) or getattr(right, "size_type", False)
                return result
            if op in TESTS:
                return ast.Compare(left=left, ops=[TESTS[op]()], comparators=[right])
            if op in ("&&", "||"):
                return ast.BoolOp(op=ast.And() if op == "&&" else ast.Or(), values=[left, right])
        if k == "unary_expression":
            op = {"-": ast.USub, "+": ast.UAdd, "!": ast.Not}.get(self.text(field(n, "operator")))
            if op:
                return ast.UnaryOp(op=op(), operand=self.expr(only(n)))
        if k in ("ternary_expression", "conditional_expression"):
            return ast.IfExp(test=self.expr(field(n,"condition")), body=self.expr(field(n,"consequence")),
                             orelse=self.expr(field(n,"alternative")))
        raise Unsupported

    def declaration(self, node):
        kind = self.type_of(node)
        if kind == "void":
            raise Unsupported
        result = []
        for decl in children(node):
            if decl == field(node, "type") or decl.type in ("modifiers", "type_qualifier"):
                continue
            if decl.type in ("init_declarator", "variable_declarator"):
                ident = field(decl, "name" if self.lang == "java" else "declarator")
                raw = field(decl, "value")
                if (kind == "array" and self.lang == "java"
                        and self.compact(raw) in ("newArrayList<>()", "newArrayList<Integer>()")):
                    value = ast.List(elts=[], ctx=ast.Load())
                else:
                    value = self.expr(raw)
            elif decl.type == "identifier" and kind == "array" and self.lang == "cpp":
                ident, value = decl, ast.List(elts=[], ctx=ast.Load())
            else:
                raise Unsupported
            target = name(self.declare(ident, kind), True)
            result.append(at(decl, ast.Assign(targets=[target], value=value)))
        if not result:
            raise Unsupported
        return result

    def change(self, n):
        if n.type == "update_expression":
            target = field(n, "argument") if self.lang == "cpp" else only(n)
            var = self.variable(target)
            if var in self.readonly or self.types[var] not in ("int", "size"):
                raise Unsupported
            op = ast.Add() if any(c.type=="++" for c in n.children) else ast.Sub()
            return at(n, ast.AugAssign(target=name(var, True), op=op, value=ast.Constant(1)))
        if n.type == "assignment_expression":
            left, right = field(n, "left"), self.expr(field(n, "right"))
            target = self.expr(left)
            if isinstance(target, ast.Name):
                var = target.id
            elif isinstance(target, ast.Subscript):
                var = target.value.id
            else:
                raise Unsupported
            if var in self.readonly:
                raise Unsupported
            if isinstance(target, ast.Name) and self.types[var] == "array":
                raise Unsupported
            target.ctx = ast.Store()
            op = self.text(field(n, "operator"))
            if op == "=":
                return at(n, ast.Assign(targets=[target], value=right))
            if isinstance(target, ast.Subscript) and op in {k+"=" for k in OPS}:
                # Индексы без побочных эффектов, вызовы с изменением списка запрещены.
                if any(isinstance(c, ast.Attribute) for c in ast.walk(target)):
                    raise Unsupported
                value = at(n, ast.BinOp(left=self.expr(left), op=OPS[op[0]](), right=right))
                return at(n, ast.Assign(targets=[target], value=value))
            if isinstance(target, ast.Name) and op in {k+"=" for k in OPS}:
                return at(n, ast.AugAssign(target=target, op=OPS[op[0]](), value=right))
        if n.type in ("method_invocation", "call_expression"):
            return at(n, ast.Expr(value=self.expr(n)))
        raise Unsupported

    def statements(self, node, update=()):
        kind = node.type
        if kind in ("block", "compound_statement", "else_clause"):
            return [stmt for child in children(node) for stmt in self.statements(child, update)]
        if kind in ("declaration", "local_variable_declaration"):
            return self.declaration(node)
        if kind == "expression_statement":
            return [self.change(only(node))]
        if kind == "return_statement":
            return [at(node, ast.Return(value=self.expr(only(node)) if children(node) else None))]
        if kind == "continue_statement" and not children(node):
            return [*update, at(node, ast.Continue())]
        if kind == "break_statement" and not children(node):
            return [at(node, ast.Break())]
        if kind == "if_statement":
            alt = node.child_by_field_name("alternative")
            return [at(node, ast.If(test=self.expr(field(node, "condition")),
                                     body=self.statements(field(node, "consequence"), update),
                                     orelse=self.statements(alt, update) if alt else []))]
        if kind in ("for_range_loop", "enhanced_for_statement"):
            java = self.lang == "java"
            data = self.expr(field(node, "value" if java else "right"))
            ident = field(node, "name" if java else "declarator")
            target = at(ident, name(self.declare(ident, self.type_of(node)), True))
            return [at(node, ast.For(target=target, iter=data, body=self.statements(field(node, "body")),
                                      orelse=[]))]
        if kind in ("for_statement", "while_statement"):
            start, step = [], []
            if kind == "for_statement":
                init = field(node, "init" if self.lang == "java" else "initializer")
                start = self.declaration(init) if init.type in ("declaration", "local_variable_declaration") else [self.change(init)]
                step = [self.change(field(node, "update"))]
                if any(c.type == "," for c in node.children):
                    raise Unsupported
            cond = self.expr(field(node, "condition"))
            body = self.statements(field(node, "body"), step)
            return [*start, at(node, ast.While(test=cond, body=body+step, orelse=[]))]
        raise Unsupported


def translate(source, lang):
    if lang not in ("cpp", "java") or len(source) > MAX_SOURCE:
        raise Unsupported
    return Translator(source, lang).routine()
