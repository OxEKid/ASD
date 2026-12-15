"""Новые синтетические задачи, отдельно от набора ОПД. Исходники читаются как текст."""
from pathlib import Path

import pytest

from antiplagiat import analyzer, db, loader
from antiplagiat.analytics import group_summary
from test_v03 import client, docx, pack, pdf


# В каждой тройке исходный вариант, его ручное преобразование и другая реализация.
CASES = {
    "checksum": (
        "def checksum(s):\n c=5\n for b in s:\n  c=(c*33+b)%251\n return c",
        "def digest(data):\n def step(k,h):\n  if k==len(data): return h\n  return step(k+1,(h*33+data[k])%251)\n return step(0,5)",
        "from functools import reduce\ndef checksum(s):\n return reduce(lambda x,y: (33*x+y)%251, s, 5)",
    ),
    "file_extension": (
        "def ext(p):\n base=p.strip().casefold()\n return base.endswith('.png')",
        "def image(name):\n name=name.strip()\n name=name.casefold()\n if name.endswith('.png'):\n  return True\n return False",
        "import re\ndef ext(path):\n return bool(re.search(r'\\.png\\s*$',path,re.I))",
    ),
    "discount": (
        "def discount(price):\n if price>=250: return price*0.9\n return price",
        "def net(x):\n if x<250: return x\n return x*0.9",
        "def net(price):\n return price - (price/10 if price>249 else 0)",
    ),
    "count_events": (
        "def measure(events):\n score=0\n for event in events:\n  if event=='warn': score+=3\n  if event=='fatal': score+=8\n return score",
        "def severity(values):\n points=0\n for code in values:\n  if code=='fatal': points=points+8\n  elif code=='warn': points=points+3\n return points",
        "def measure(data):\n return data.count('warn')*3+data.count('fatal')*8",
    ),
    "border": (
        "def border(n):\n return '+' + '-' * n + '+'",
        "def draw(width):\n line='-' * width\n return '+'+line+'+'",
        "def border(n):\n return ''.join(['+',*['-']*n,'+'])",
    ),
    "factorial": (
        "def fact(n):\n product=1\n while n>1:\n  product*=n\n  n-=1\n return product",
        "def factorial(k):\n if k<=1: return 1\n return k*factorial(k-1)",
        "import math\ndef factorial(n):\n return math.factorial(n)",
    ),
    "fahrenheit": (
        "def convert(x):\n return x*9/5+32",
        "def fahrenheit(c):\n y=c*9\n y=y/5\n return y+32",
        "def convert(v):\n return 1.8*v+32",
    ),
    "initials": (
        "def label(code):\n return code.strip().upper().replace(' ', '_')",
        "def clean(s):\n clean_str=s.strip()\n capital=clean_str.upper()\n return capital.replace(' ', '_')",
        "import re\ndef label(s):\n return re.sub(' ', '_', s.upper().strip(' \\t\\r\\n'))",
    ),
}
# Функции с одинаковым каркасом, но разными операциями и назначением.
NEGATIVES = [
    ("from math import ceil\ndef cost(n): return ceil(n)",
     "from math import cos\ndef curve(n): return cos(n)"),
    ("def part(s): return s.removeprefix('abc')", "def tail(s): return s.removesuffix('abc')"),
    ("def square(x): return x*x", "def double(x): return x+x"),
    ("def decode(b): return b.decode('utf-8')", "def encode(s): return s.encode('utf-8')"),
    ("def charge(x): return x*5+12", "def scale(a): return a/60-1"),
]


def code_pair(first, second):
    result = analyzer.analyze(pack([("Лев/first.py", first), ("Нина/second.py", second)]))
    return result["pairs"][0]


@pytest.mark.parametrize("first,second", NEGATIVES)
def test_boilerplate_alone_is_insufficient(first, second):
    assert not code_pair(first, second)["flag"]


def test_additional_examples():
    found = false_alarms = 0
    for original, rewrite, independent in CASES.values():
        found += code_pair(original, rewrite)["flag"]
        false_alarms += code_pair(original, independent)["flag"]
    assert found >= 6 and false_alarms <= 2


def test_same_two_calls_do_not_override_unrelated_program_shapes():
    short = "def page(xs):\n return sorted(set(xs))"
    other = ("def ranked(paths):\n for record in paths:\n  for field in record:\n"
             "   yield set(field)\n   if record:\n    for label in sorted(record):\n"
             "     yield label\n   else:\n    break")
    pair = code_pair(short, other)
    assert pair["details"]["operations"]["shared"] == 2 and not pair["flag"]


def test_literal_change_partially_preserves_operation():
    source = "def count(xs):\n total=0\n for v in xs:\n  if v:\n   total += 7\n return total"
    pair = code_pair(source, source.replace("7", "8"))
    assert pair["flag"] and 0 < pair["code_total"] < 1
    details = pair["details"]["operations"]
    assert details["shared"] == 0 and details["partial"] == 1
    assert details["similarity"] == 0.5


def test_repeated_operation_form_has_one_to_one_matching():
    a = "def process(x):\n return x*2, x*3, x*4"
    b = "def other(x):\n return x*3, x*5"
    first, second = code_pair(a, b), code_pair(b, a)
    ops = first["details"]["operations"]
    assert ops["shared"] == 1 and ops["partial"] == 1 and ops["similarity"] == 0.6
    assert first["code_total"] == second["code_total"]


def test_direct_reports_and_optional_code(client):
    files = [("archive", ("Иванов_И.pdf", pdf("Shared long report for a practical assignment"))),
             ("archive", ("Иванов_П.docx", docx("Shared long report for a practical assignment"))),
             ("archive", ("Иванов_И.py", b"pass"))]
    preview = client.post("/upload/preview", files=files).json()
    assert preview["students"] == ["Иванов_И", "Иванов_П"]
    assert preview["reports"] == 2 and preview["sources"] == 1
    assert not preview["errors"] and not db.all_checks()
    saved = client.post("/upload", files=files, data={"group":"4516","lab":"ПР5"}, follow_redirects=False)
    assert saved.status_code == 303
    check = db.get(1)
    assert check["pairs"][0]["text"] == 1 and not check["log"]
    assert check["works"][0]["files"][0]["path"] == "Иванов_И.py"


def test_preview_scan_and_plain_pdf_archive(client):
    raw = pack([("Катя.pdf",pdf()),("Михаил.pdf",pdf("One ordinary report with original figures."))])
    response = client.post("/upload/preview", files={"archive":("reports.zip",raw)}).json()
    assert response["reports"] == 1 and response["accepted"] == 1
    assert any("Катя" in error and "текст" in error.lower() for error in response["errors"])
    result = analyzer.analyze(raw)
    assert not result["works"][1]["errors"] and not result["works"][0]["accepted"]


def test_wrong_mixed_selection_and_name_collision(client):
    for items in [
        [("A.pdf", b"file"), ("x.zip", pack([("A/a.py","pass")]))],
        [("same.txt",b"report one"), ("same.txt",b"report two")],
        [("../wrong.txt",b"unsafe")],
        [("_template.txt",b"reserved")],
    ]:
        files = [("archive", item) for item in items]
        response = client.post("/upload/preview", files=files)
        assert response.json()["errors"] and not response.json()["students"]
        assert client.post("/upload",files=files,follow_redirects=False).status_code != 303
    assert not db.all_checks()


@pytest.mark.parametrize("ext,source,node", [
    ("py", "def area(w,h):\n return w*h", "FunctionDef"),
    ("cpp", "int area(int w,int h){return w*h;}", "function_definition"),
    ("java", "class Box { int area(int w,int h){return w*h;} }", "method_declaration"),
])
def test_real_tree_preview_and_export(client, ext, source, node):
    files = [("archive", (student + "." + ext, source)) for student in ("Первый", "Второй")]
    response = client.post("/upload", files=files, follow_redirects=False)
    assert response.status_code == 303
    result = db.get(1)
    for work in result["works"]:
        tree = work["tree"]
        assert tree["nodes"][0] == node and tree["line"] == 1
        assert any(line.startswith("    ") for line in tree["nodes"])
        assert tree["total"] >= len(tree["nodes"]) > 1
    for page in [client.get("/check/1/pair",params={"a":"Первый","b":"Второй"}),
                 client.get("/check/1/export")]:
        assert node in page.text and page.text.count('<pre class="tree">') == 2
        assert "├─ " in page.text and "└─ " in page.text
        assert ("Общие операции и строки кода" in page.text) == (ext == "py")


def test_percentages_do_not_hide_threshold_crossings(client):
    # В каждом отчёте восемь шинглов из четырёх слов, из них пять общие.
    prefix = "red blue gold silver gray black green yellow "
    files = [("archive", ("Аня.txt", prefix + "brown orange plum")),
             ("archive", ("Лев.txt", prefix + "white pink ivory"))]
    result = client.post("/upload", files=files, data={"text_threshold": "62.51"})
    assert "62,5 %" in result.text and "62,51 %" in result.text
    assert db.get(1)["pairs"][0]["text"] == 0.625
    assert not db.get(1)["pairs"][0]["flag"]
    pair = client.get("/check/1/pair", params={"a": "Аня", "b": "Лев"})
    assert "62,5 %" in pair.text and "62,51 %" in pair.text


def test_labels_and_student_names_do_not_change_scores():
    root = Path(__file__).parent / "data/opd"
    payload = (root / "works.zip").read_bytes()
    labels = loader.read_labels((root / "labels.csv").read_text(encoding="utf-8-sig"))
    normal = analyzer.analyze(payload)
    entries = []
    aliases = {}
    for i, work in enumerate(normal["works"]):
        alias = f"Участник{1000 - i}"
        aliases[alias] = work["student"]
        entries.extend((f"{alias}/renamed{j}.py", source["text"]) for j, source in enumerate(work["files"]))
    reverse = {value: key for key, value in aliases.items()}
    flipped = {"|".join(sorted(reverse[s] for s in key.split("|"))): not value
               for key, value in labels.items()}
    altered = analyzer.analyze(pack(entries[::-1]), labels=flipped)
    def scores(result, mapping):
        return {tuple(sorted(mapping.get(p[k], p[k]) for k in ("a", "b"))):
                (p["code"], p["ast"], p["code_total"], p["flag"]) for p in result["pairs"]}
    assert len(normal["pairs"]) == 1770
    assert scores(normal, {}) == scores(altered, aliases)
    assert sum("label" in p for p in altered["pairs"]) == len(labels) == 40


def test_cross_upload_methods_and_old_records():
    a, _, b = CASES["initials"]
    def submitted(cid, student, source):
        data = analyzer.analyze(pack([(student + "/main.py", source)]))
        return dict(data, id=cid, group="4516", lab="ПР1")
    first, second = submitted(1, "Мария", a), submitted(2, "Олег", b)
    assert group_summary([first, second], {})["flagged"] == 0
    first.pop("code_method")
    assert group_summary([first, second], {})["flagged"] == 0
    second.pop("code_method")
    assert group_summary([first, second], {})["flagged"] == 1


def test_operation_examples_use_original_lines_and_escape_html(client):
    a = "def clean(s):\n s=s.strip()\n return s.replace('<tag>','')"
    b = "def rewrite(x):\n return x.strip().replace('<tag>','')"
    files = [("archive", ("Лев.py", a)), ("archive", ("Нина.py", b))]
    client.post("/upload", files=files)
    html = client.get("/check/1/export").text
    assert "&lt;tag&gt;" in html and "<tag>" not in html
    ops = db.get(1)["pairs"][0]["details"]["operations"]
    assert ops["shared"] == 2 and ops["complete"]
    replace = next(e for e in ops["examples"] if "replace" in e["name"])
    assert replace["a"][1] == 3 and replace["b"][1] == 2


def test_wrapped_flat_reports_preserve_initials_and_group_sources():
    data = pack([("Отчёты/Иванов_И.txt", "one long practical report"),
                 ("Отчёты/Иванов_И.py", "pass"),
                 ("Отчёты/Иванов_П.txt", "one long practical report")])
    result = analyzer.analyze(data)
    first, second = result["works"]
    assert first["student"] == "Иванов_И" and second["student"] == "Иванов_П"
    assert first["files"][0]["path"] == "Иванов_И.py" and not second["files"]
    assert result["pairs"][0]["text"] == 1 and not result["log"]


def test_augmented_assignment_and_synthetic_guard_do_not_break_analysis():
    source = "def f(stop):\n n=0\n while True:\n  if stop: break\n  n+=1\n return n"
    assert code_pair(source, source)["code_total"] == 1


def test_missing_features_and_mixed_languages_preserve_fallback():
    assert code_pair("pass", "pass")["code_total"] == 1
    assert code_pair("def broken(:", "def broken(:")["ast"] is None
    raw = pack([("A/code.cpp", "int f(int x){return x*2;}"), ("A/calc.py", "print(2)"),
                ("B/code.cpp", "int f(int y){return y*2;}"), ("B/calc.py", "print(2)")])
    pair, = analyzer.analyze(raw)["pairs"]
    assert pair["details"]["operations"] is None and pair["code_total"] == 1
