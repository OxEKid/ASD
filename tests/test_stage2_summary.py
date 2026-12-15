"""Расчёты дашборда на искусственных данных в памяти."""
import pytest

from antiplagiat import analytics


def plan(students, *maxima):
    labs = [dict(name=f"ЛР{i}", maximum=m) for i, m in enumerate(maxima, 1)]
    return dict(id=1, students=list(students), labs=labs)


def check(cid, lab, students, rejected="", pairs=()):
    works = [dict(student=s, accepted=s not in rejected, files=[]) for s in students]
    return dict(id=cid, grading="brs", plan_id=1, lab=f"ЛР{lab}", works=works, pairs=pairs,
                config=dict(k=5, window=4, shingle=4, code_threshold=.9, text_threshold=.4))


def test_progress_follows_plan_and_counts_current_works():
    course = plan("АБВГДЕЖ", 10, 0)
    checks = [
        check(1, 2, "АБ"), check(2, 1, "АБВГДЕ", rejected="Е"),
        check(3, 1, "А", rejected="А"), check(4, 2, "А"),
        dict(check(5, 1, "Ж"), plan_id=2),
    ]
    decisions = {
        (1, "А"): dict(decision="pass", points=0), (1, "Б"): dict(decision="pass", points=0),
        (2, "А"): dict(decision="pass", points=0), (2, "Б"): dict(decision="pass", points=8),
        (2, "В"): dict(decision="pass", points=9), (2, "Г"): dict(decision="fail"),
    }
    summary = analytics.plan_summary(course, checks, decisions)
    assert summary["progress"] == [
        dict(counts={"Зачтено": 3, "Не проверено": 1, "Не зачтено": 1, "Ошибка загрузки": 1, "Не сдано": 1},
             graded=3, total=17, average="5,67"),
        dict(counts={"Зачтено": 1, "Не проверено": 1, "Не зачтено": 0, "Ошибка загрузки": 0, "Не сдано": 5},
             graded=1, total=0, average="0"),
    ]
    assert summary["pending_count"] == 2
    assert summary["missing_count"] == 8
    assert summary["ready"] == 1
    assert summary["matched_students"] == 0


def test_no_students_keeps_all_labs_and_states():
    summary = analytics.plan_summary(plan("", 0, 10), [], {})
    counts = {"Зачтено": 0, "Не проверено": 0, "Не зачтено": 0, "Ошибка загрузки": 0, "Не сдано": 0}
    assert summary["progress"] == [dict(counts=counts, graded=0, total=0, average="—")] * 2
    assert summary["pending_count"] == summary["missing_count"] == summary["ready"] == 0


@pytest.mark.parametrize("scores, expected", [
    ([0, 1], "0,5"), ([0, 10, 5, 10, 10, 6, 6, 8], "6,88"), ([10, 10], "10"),
    ([2**63 - 1, 2**63 - 2], "9223372036854775806,5"),
])
def test_average_format_and_precision(scores, expected):
    students = [str(i) for i in range(len(scores))]
    decisions = {(1, s): dict(decision="pass", points=p) for s, p in zip(students, scores)}
    summary = analytics.plan_summary(plan(students, max(scores)), [check(1, 1, students)], decisions)
    lab, = summary["progress"]
    assert (lab["total"], lab["graded"], lab["average"]) == (sum(scores), len(scores), expected)


def test_archived_pairs_use_separate_thresholds_and_unique_participants(monkeypatch):
    def unexpected(*args):
        pytest.fail("Повторное сравнение сохранённой пары")

    monkeypatch.setattr(analytics.analyzer, "compare_pair", unexpected)
    pairs = [
        dict(a="Б", b="А", flag=True, score=.8, code_total=.8, text=.4),
        dict(a="А", b="В", flag=True, score=.9, code_total=.9, text=.5),
        dict(a="Б", b="В", flag=False, score=.8, code_total=.8, text=None),
    ]
    other = dict(a="А", b="Б", flag=True, score=.7, code_total=.7, text=None,
                 details=dict(code_threshold=.7, text_threshold=0))
    checks = [check(1, 1, "АБВ", pairs=pairs), check(2, 2, "АБ", pairs=[other]),
              check(3, 1, "А", rejected="А")]
    summary = analytics.plan_summary(plan("АБВГ", 1, 1), checks, {})
    assert summary["flagged"] == 3
    assert summary["matched_students"] == 3
    flags = summary["flags"]
    assert [(p["lab"], p["a"], p["b"], p["code_total"], p["text"], p["code_hit"], p["text_hit"])
            for p in flags] == [
        ("ЛР1", "А", "Б", .8, .4, False, True),
        ("ЛР1", "А", "В", .9, .5, True, True),
        ("ЛР2", "А", "Б", .7, None, True, False),
    ]
    assert summary["rows"][0]["cells"][0]["matches"] == flags[:2]
    assert summary["rows"][1]["cells"][0]["matches"] == flags[:1]


def test_different_uploads_compare_once_with_newer_thresholds(monkeypatch):
    old = check(1, 1, "АБ", pairs=[dict(a="А", b="Б", flag=True, score=.9, code_total=.9, text=None)])
    old["config"].update(code_threshold=0, text_threshold=1)
    new = check(2, 1, "А")
    for work in old["works"] + new["works"]:
        work["report_text"] = "Результаты измерений приведены в таблице для каждой серии испытаний."
    calls = []
    compare = analytics.analyzer.compare_pair

    def count_calls(a, b, left, right, config):
        calls.append((a, b, config))
        return compare(a, b, left, right, config)

    monkeypatch.setattr(analytics.analyzer, "compare_pair", count_calls)
    summary = analytics.plan_summary(plan("АБ", 10), [new, old], {})
    assert calls == [("А", "Б", new["config"])]
    assert summary["flags"] == [
        dict(a="А", b="Б", cid_a=2, cid_b=1, lab="ЛР1", score=1, code_total=None, text=1,
             code_hit=False, text_hit=True)
    ]
    assert summary["matched_students"] == 2
    for row in summary["rows"]:
        assert row["cells"][0]["matches"] == summary["flags"]
