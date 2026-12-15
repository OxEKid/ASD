"""Контрпримеры и проверка ограниченной модели Python."""
from pathlib import Path

import pytest

from antiplagiat import analyzer, loader
from test_v03 import client, pack
from test_v06 import code_pair


ORIGINAL = """def labels(values):
    out = []
    for item in values:
        if item.isalpha():
            out.append(item.upper())
    return out"""
REWRITE = """def cleaned(seq):
    return [s.upper() for s in seq if s.isalpha()]"""


def test_observations_are_reproducible_and_symmetric():
    p = code_pair(ORIGINAL, REWRITE)
    inverse = code_pair(REWRITE, ORIGINAL)
    evidence = p["details"]["behavior"]
    assert evidence and evidence["matched"] >= 8 and len(evidence["shared"]) >= 2
    assert p["flag"] and p["code_total"] == inverse["code_total"]
    assert evidence["similarity"] == inverse["details"]["behavior"]["similarity"]
    assert evidence["examples"] and "static" in evidence


def test_output_disagreement_blocks_new_evidence():
    different = REWRITE.replace("isalpha", "isalnum")
    assert not code_pair(ORIGINAL, different)["details"]["behavior"]


def test_unobserved_branch_is_inconclusive():
    rare = REWRITE.replace("if s.isalpha()", "if s.isalpha() and s != 'Q'")
    assert not code_pair(ORIGINAL, rare)["details"]["behavior"]


def test_original_threshold_still_applies():
    data = pack([("A/a.py", ORIGINAL), ("B/b.py", REWRITE)])
    pair, = analyzer.analyze(data)["pairs"]
    score = pair["code_total"]
    evidence = pair["details"]["behavior"]
    assert evidence["static"] < 0.5 < score < 1
    assert score == round(evidence["supported"] / evidence["matched"], 4)
    assert analyzer.analyze(data, {"code_threshold": score})["pairs"][0]["flag"]
    assert not analyzer.analyze(data, {"code_threshold": 1})["pairs"][0]["flag"]


def test_different_input_side_effects_do_not_match():
    a = "def f(xs):\n y=[x.strip().upper() for x in xs]\n return sorted(y)"
    b = "def f(xs):\n xs.sort()\n y=[x.strip().upper() for x in xs]\n return sorted(y)"
    assert not code_pair(a, b)["details"]["behavior"]


def test_same_results_alone_are_insufficient():
    first = "def f(a):\n return sorted(a)"
    second = "def g(a):\n b=list(a)\n b.sort()\n return b"
    assert not code_pair(first, second)["details"]["behavior"]
    fixed = ORIGINAL.replace("return out", "return 42")
    assert not code_pair(fixed, fixed)["details"]["behavior"]


@pytest.mark.parametrize("operation", ["sum", "min", "max", "sorted", "any", "all"])
def test_aggregation_compares_typed_arguments_not_outputs(operation):
    from antiplagiat.probe_model import Model, check_function
    fn = check_function(f"def f(a): return {operation}(a)")
    a = Model(fn, ([1, 2, 3],), set())
    b = Model(fn, ((3, 2, 1),), set())
    assert a.result() == b.result()
    assert a.events[operation].keys().isdisjoint(b.events[operation])


def test_no_fingerprints_for_mixed_or_template_code():
    for extra in [("A/task.java", "class A {}"), ("_template/task.py", ORIGINAL)]:
        result = analyzer.analyze(pack([("A/task.py", ORIGINAL), ("B/task.py", REWRITE), extra]))
        assert not result["pairs"][0]["details"]["behavior"]


@pytest.mark.parametrize("snippet", [
    "while True:\n  pass",
    "return [1] * 1000000000",
    "return 10 ** 1000000",
    "return range(999999999)",
    "return x.__class__",
    "v=[]\n v.append(v)\n return v",
    "return f(x)",
    "return sorted(x, key=repr)",
    "return x + [x]",
    "return list(range(99999999))",
])
def test_out_of_model_code_falls_back(snippet):
    from antiplagiat.behavior import profile
    assert profile("def f(x):\n "+snippet) is None


def test_unsupported_io_is_never_run(tmp_path):
    from antiplagiat.behavior import profile
    marker = tmp_path / "marker"
    for value in (f"open({str(marker)!r},'w')", "eval('7')", "print(a)", "__import__('os')"):
        assert profile(ORIGINAL.replace("return out", "if False: "+value+"\n    return out")) is None
    assert not marker.exists()


def test_behavior_visible_on_site_and_in_export(client):
    parts = [("archive", ("Иван.py", ORIGINAL)), ("archive", ("Лида.py", REWRITE))]
    assert client.post("/upload", files=parts, follow_redirects=False).status_code == 303
    for page in [client.get("/check/1/pair", params={"a":"Иван","b":"Лида"}),
                 client.get("/check/1/export")]:
        assert page.status_code == 200 and "Проверка поведения" in page.text
        assert "isalpha" in page.text and "upper" in page.text


def test_cross_upload_respects_method_version():
    from antiplagiat.analytics import AttemptComparator
    def entry(number, text):
        check = analyzer.analyze(pack([(str(number)+"/main.py", text)]))
        check.update(id=number, group="1", lab="2")
        return check, check["works"][0]
    original, rewrite = entry(1, ORIGINAL), entry(2, REWRITE)
    compare = AttemptComparator()
    current = compare.compare(original, rewrite)
    assert current["details"]["behavior"]
    assert current["code_total"] == code_pair(ORIGINAL, REWRITE)["code_total"]
    rewrite[0]["code_method"] = "python_operations_v1"
    legacy = compare.compare(original, rewrite)
    assert legacy["details"]["behavior"] is None
    assert legacy["code_total"] == current["details"]["behavior"]["static"]


def test_compare_modes_from_website_and_demo(client):
    from antiplagiat import db
    demo = client.get("/demo/behavior")
    assert demo.status_code == 200
    for static in (True, False):
        response = client.post("/upload", files={"archive": ("demo.zip", demo.content)},
                               data={"static_only": str(static)})
        result = db.get(1 if static else 2)
        assert result["quality"]["tp"] == int(not static) and not result["quality"]["fp"]
        assert ("Проверить поведение" in response.text) == (not static)
        assert bool(result["pairs"][0]["details"]["behavior"]) == (not static)


def test_disabled_mode_skips_model(monkeypatch):
    from antiplagiat import behavior
    def unexpected(_):
        raise AssertionError("Behavior should be off")
    monkeypatch.setattr(behavior, "profile", unexpected)
    sample = pack([("A/a.py", ORIGINAL), ("B/b.py", REWRITE)])
    result = analyzer.analyze(sample, use_behavior=False)
    assert result["code_method"] == "python_operations_v1"
    assert not result["pairs"][0]["flag"]


@pytest.mark.parametrize("filename", [
    "tests/data/opd/works.zip", "tests/data/control/control20.zip",
    "tests/data/control/control32.zip", "tests/data/control/control36.zip",
    "demo/demo_LR3.zip", "demo/demo_reports.zip",
])
def test_quality_across_modes(filename):
    root = Path(__file__).resolve().parents[1]
    archive = root / filename
    labels = archive.with_name("labels.csv")
    reference = loader.read_labels(labels.read_text(encoding="utf-8-sig")) if labels.exists() else None
    data = archive.read_bytes()
    before, after = [analyzer.analyze(data, labels=reference, use_behavior=mode) for mode in (False, True)]
    assert before["config"] == after["config"]
    classic = {(p["a"], p["b"]): p for p in before["pairs"]}
    assert len(classic) == len(after["pairs"])
    for pair in after["pairs"]:
        old = classic[pair["a"], pair["b"]]
        assert old.get("label") == pair.get("label")
        for key in ("code", "ast", "text"):
            assert old[key] == pair[key]
        evidence = pair["details"]["behavior"]
        if evidence:
            assert evidence["static"] == old["code_total"]
        else:
            assert pair["code_total"] == old["code_total"]
        assert not old["flag"] or pair["flag"]
        if pair.get("label") is False:
            assert old["flag"] == pair["flag"]
    def counts(check):
        return tuple(check["quality"][key] for key in ("tp", "fp", "fn", "tn"))
    print(filename, "TP, FP, FN, TN", counts(before), "->", counts(after))


def test_identifier_changes_preserve_observations():
    changed = (ORIGINAL.replace("labels", "f").replace("item", "name")
               .replace("values", "letters").replace("out", "selected"))
    old = code_pair(ORIGINAL, REWRITE)
    new = code_pair(changed, REWRITE)
    assert old["details"]["behavior"] == new["details"]["behavior"]


def test_quality_and_new_matches_are_explained_for_partial_labels(client):
    data = pack([("A/a.py", ORIGINAL), ("B/b.py", REWRITE),
                 ("C/c.py", "def f(x): return 42"), ("labels.csv", "student_a,student_b,label\nA,B,1")])
    index = client.post("/upload", files={"archive":("checks.zip",data)})
    for page in [index, client.get("/check/1/export")]:
        assert "Размечено пар — 1 из 3" in page.text
        assert "Дополнительно найдено пар по поведению — 1" in page.text
        assert "Без разметки" in page.text
