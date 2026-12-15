"""Базовые тесты модулей (проверка качества: Миронов И. С.)."""
from pathlib import Path
from antiplagiat import tokens, ast_compare, text_compare, analyzer

ORIG = '''def total(arr):
    s = 0
    for x in arr:
        s += x
    return s

def biggest(arr):
    m = arr[0]
    for x in arr:
        if x > m:
            m = x
    return m
'''
# переименование переменных и перестановка функций
COPY = '''def maximum(values):
    best = values[0]
    for v in values:
        if v > best:
            best = v
    return best

def summa(values):
    acc = 0
    for v in values:
        acc += v
    return acc
'''
OTHER = '''def total(arr):
    return sum(arr)

def biggest(arr):
    return sorted(arr)[-1]
'''

def test_tokens_rename_does_not_hide_copy():
    a = tokens.tokenize_file(ORIG, "python", "a.py")
    b = tokens.tokenize_file(COPY, "python", "b.py")
    assert tokens.compare(a, b, k=4, window=2)["similarity"] >= 0.8

def test_comments_removed():
    t = tokens.tokenize_file("int a = 1; // comment\n/* block */ int b = 2;", "cpp", "x.cpp")
    assert [x.kind for x in t] == ["int", "ID", "=", "NUM", ";", "int", "ID", "=", "NUM", ";"]

def test_ast_order_independent():
    r = ast_compare.compare(ast_compare.functions(ORIG, "python", "a"), ast_compare.functions(COPY, "python", "b"))
    assert r["similarity"] == 1.0

def test_ast_independent_low():
    r = ast_compare.compare(ast_compare.functions(ORIG, "python", "a"), ast_compare.functions(OTHER, "python", "b"))
    assert (r["similarity"] or 0) < 0.5

def test_cpp_and_java_parsed():
    assert ast_compare.functions("int f(int a){return a+1;}", "cpp", "a.cpp")
    assert ast_compare.functions("class A{int f(){return 1;}}", "java", "A.java")

def test_text_shingles():
    w1 = "метод вставок простой и хорошо работает на небольших массивах".split()
    w2 = "метод вставок простой и хорошо работает на небольших массивах данных".split()
    assert text_compare.compare(w1, w2, 4)["similarity"] > 0.9

def test_demo_quality():
    data = (Path(__file__).parent.parent / "demo" / "demo_LR3.zip").read_bytes()
    r = analyzer.analyze(data)
    assert r["quality"]["recall"] >= 0.75 and r["quality"]["precision"] >= 0.9
