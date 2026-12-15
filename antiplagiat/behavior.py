"""Сопоставление ограниченных наблюдений. Ни имена файлов, ни разметка не нужны."""
import ast
from collections import Counter, defaultdict
from dataclasses import dataclass

from .probe_model import Model, Skip, Stop, Unsupported, check_function, predicates


# Одинаковая сетка для всех функций соответствующей арности. В ней есть пустые
# входы, повторы, знаки, регистр, пропуски, разные длины и порядок элементов.
NUMBERS = (0, 1, -1, 2, 3, 5, 6, 9, 10, 12, 17, -8, 24, 35, 101)
WORDS = ("", "b", " A", "aB", "aA", "B7", "!!", "Ab a", "B2b", "a-b-c",
         "A  a", "aB!a", "тЕсТ", "Ёж", "3, 2", " x.Y ", "AbcCBA", "z#Y", " K\t4 b")
SERIES = ((), (3,), (-1,), (1, 2), (2, 1), (3, 3), (0, 1, -1),
          (2, 1, 2), (2, 2, 2, 2), (4, 3, 2, 1), (1, 2, 3, 4), (0, 5, 0, 2, 1),
          (1, 0, 2, 0, 1), (-2, -1, 0, 1, 3), (3, 1, 0, -1, -3),
          ("b", "A", "a"), ("k", "k", "s", "k"), ("", "A", " z ", "2"))
MIN_VALID = 8
MIN_REPEATS = 3


def probes(arity):
    if arity == 1:
        for value in (*NUMBERS, *WORDS):
            yield (value,)
        for seq in SERIES:
            yield (list(seq),)
        return
    for group in (NUMBERS, WORDS):
        for i, value in enumerate(group):
            yield value, group[(i + 3) % len(group)]
    for i, seq in enumerate(SERIES):
        yield list(seq), list(SERIES[(i + 4) % len(SERIES)])
        yield list(seq), list(reversed(seq))
        yield list(seq), i % 4
        yield list(seq), list(seq[1:])


@dataclass
class Profile:
    arity: int
    answers: tuple
    valid: int
    events: dict
    varied_flow: bool


def _informative(facts):
    return (len({i for i, _ in facts}) >= MIN_REPEATS
            and len({value for _, value in facts}) >= 2)


def profile(source):
    try:
        fn = check_function(source)
        arity = len(fn.args.args)
        guards, covered = predicates(fn), set()
        answers = []
        events = defaultdict(dict)
        valid = changed = 0
        distinct = set()
        for i, args in enumerate(probes(arity)):
            inputs = repr(args)
            model = Model(fn, args, guards)
            try:
                result = model.result()
            except (TypeError, IndexError, KeyError, ValueError, ZeroDivisionError, StopIteration) as exc:
                # Несовместимый вход не служит свидетельством совпадения.
                answers.append(("invalid", type(exc).__name__))
                continue
            # Одинаковая выдача при разном изменении входных данных не эквивалентна.
            after = repr(args)
            answers.append((result, after if inputs != after else None))
            covered.update(model.paths)
            valid += 1
            if result[1] not in {repr(x) for x in args}:
                changed += 1
            distinct.add(result)
            for name, facts in model.events.items():
                events[name].update({(i, value): line for value, line in facts.items()})
        if len(covered) != 2 * len(guards):
            return None
        if valid < MIN_VALID or changed < MIN_REPEATS or len(distinct) < 2:
            return None
        actions = {name: facts for name, facts in events.items() if _informative(facts)}
        if len(actions) < 2:
            return None
        flow = any(isinstance(n, (ast.For, ast.While, ast.If, ast.IfExp, ast.comprehension))
                   for n in ast.walk(fn))
        return Profile(arity, tuple(answers), valid, actions, flow)
    except (SyntaxError, Unsupported, RecursionError, ValueError, OverflowError, Skip, Stop):
        return None


def _examples(profile, supported):
    examples, types, outputs = [], set(), set()
    options = []
    for i, args in enumerate(probes(profile.arity)):
        if i not in supported:
            continue
        result = profile.answers[i][0][1]
        if len(result) <= 96:
            options.append((tuple(type(arg) for arg in args), repr(args), result))
    for first_pass in (True, False):
        for kind, args, result in sorted(options, key=lambda x: abs(len(x[1]) - 16)):
            if len(examples) == 4:
                break
            if (kind not in types if first_pass else result not in outputs):
                types.add(kind)
                outputs.add(result)
                examples.append((args, result))
    return examples


def compare(first, second, static):
    if (static is None or not first or not second or first.arity != second.arity
            or not (first.varied_flow or second.varied_flow) or first.answers != second.answers):
        return None
    shared, support = [], Counter()
    for name in sorted(first.events.keys() & second.events.keys()):
        left, right = first.events[name], second.events[name]
        facts = left.keys() & right.keys()
        if _informative(facts):
            indexes = {i for i, _ in facts}
            support.update(indexes)
            lines = Counter((left[key], right[key]) for key in facts)
            a, b = min(lines, key=lambda pair: (-lines[pair], pair))
            shared.append(dict(name=name, a=a, b=b, count=len(indexes)))
    supported = {i for i, count in support.items() if count >= 2}
    if len(supported) < MIN_REPEATS:
        return None
    return dict(static=static, similarity=round(len(supported) / first.valid, 4),
                matched=first.valid, attempted=len(first.answers), shared=shared,
                supported=len(supported), examples=_examples(first, supported))
