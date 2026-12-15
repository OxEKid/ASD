"""План, попытки и ведомость на временной SQLite, включая прежнюю схему."""
import json
import sqlite3

import pytest

from antiplagiat import analyzer, db
from antiplagiat.analytics import group_summary, plan_summary
from test_v03 import pack


@pytest.fixture(autouse=True)
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "brs.sqlite")


def labs(*maxima):
    return [dict(name=f"ЛР{i}", maximum=value) for i, value in enumerate(maxima, 1)]


def submit(pid, lab=1, student="Анна", accepted=True):
    return db.save("сдача.zip", dict(
        grading="brs", plan_id=pid, lab=f"ЛР{lab}", seconds=0,
        works=[dict(student=student, accepted=accepted)], pairs=[],
    ))


def statement(pid):
    return plan_summary(db.get_plan(pid), db.plan_checks(pid), db.decisions())


@pytest.mark.parametrize("maxima, scores, total, maximum, percent, passed, complete", [
    ([12, 10, 5, 8, 5], [12], 12, 40, "30 %", 1, False),
    ([12, 10, 5, 8, 0], [8, 0, 1, 4, 0], 13, 35, "37,1 %", 5, True),
    ([12, 10, 5, 8, 0], [12, 10, 5, 8], 35, 35, "100 %", 4, False),
    ([0, 0], [0], 0, 0, "—", 1, False),
    ([0, 0], [0, 0], 0, 0, "—", 2, True),
])
def test_full_plan(maxima, scores, total, maximum, percent, passed, complete):
    pid = db.create_plan("4516", "ОПД", labs(*maxima))
    for number, score in enumerate(scores, 1):
        cid = submit(pid, number)
        assert db.set_decision(cid, "Анна", "pass", score)
    summary = statement(pid)
    row, = summary["rows"]
    assert (row["total"], summary["maximum"], row["percent"]) == (total, maximum, percent)
    assert row["passed"] == passed and row["complete"] is complete
    assert row["missing"] == [f"ЛР{i}" for i in range(passed + 1, len(maxima) + 1)]
    assert not row["pending"]
    assert [c["points"] for c in row["cells"]] == scores + [None] * (len(maxima) - passed)
    assert summary["ready"] == int(complete)


def test_five_states_and_no_decision_by_default():
    pid = db.create_plan("4516", "ОПД", labs(0, 5, 3, 2, 4), ["Анна", "Игорь"])
    first = submit(pid)
    assert statement(pid)["rows"][0]["pending"] == ["ЛР1"]
    assert db.set_decision(first, "Анна", "pass", 0)
    assert db.set_decision(submit(pid, 2), "Анна", "fail")
    submit(pid, 3)
    rejected = submit(pid, 5, accepted=False)
    with pytest.raises(ValueError):
        db.set_decision(rejected, "Анна", "pass", 2)
    anna, igor = statement(pid)["rows"]
    assert [c["status"] for c in anna["cells"]] == [
        "Зачтено", "Не зачтено", "Не проверено", "Не сдано", "Ошибка загрузки"]
    assert anna["missing"] == ["ЛР2", "ЛР4", "ЛР5"] and anna["pending"] == ["ЛР3"]
    assert anna["total"] == 0 and anna["passed"] == 1 and not anna["complete"]
    assert len(igor["missing"]) == 5 and not igor["pending"] and not igor["complete"]
    assert db.set_decision(first, "Анна", "")
    assert statement(pid)["rows"][0]["pending"] == ["ЛР1", "ЛР3"]
    assert (first, "Анна") not in db.decisions()


def test_retake_after_corruption_preserves_decision_and_matching_history():
    pid = db.create_plan("4516", "ОПД", labs(12))
    text = "Общие итоги измерений в нескольких независимых опытах приведены в таблице."

    def report(student, data):
        result = analyzer.analyze(pack([(student + "/report.txt", data)]))
        return db.save("отчёт.zip", dict(result, grading="brs", plan_id=pid, lab="ЛР1"))

    first = report("Анна", text)
    report("Борис", text)
    db.set_decision(first, "Анна", "pass", 9)
    before = statement(pid)
    assert before["flagged"] == 1 and before["ready"] == 1
    rejected = report("Анна", bytes(128))
    after = statement(pid)
    assert before["flags"] == after["flags"]
    anna = after["rows"][0]
    assert anna["total"] == 9 and anna["complete"]
    cell, = anna["cells"]
    assert cell["matches"] == after["flags"] and cell["current"]["cid"] == first
    assert cell["history"][-1]["cid"] == rejected and not cell["history"][-1]["accepted"]

    new = report("Анна", "Фрагмент другого документа о выборе сортов яблок для зимнего хранения.")
    db.set_decision(first, "Анна", "pass", 12)
    latest = statement(pid)
    assert latest["flagged"] == 0
    anna = latest["rows"][0]
    assert anna["pending"] == ["ЛР1"] and anna["total"] == 0 and not anna["complete"]
    assert anna["cells"][0]["history"][0]["points"] == 12
    assert db.set_decision(new, "Анна", "fail")
    assert statement(pid)["rows"][0]["missing"] == ["ЛР1"]
    assert db.delete(new) and (new, "Анна") not in db.decisions()
    assert statement(pid)["rows"][0]["total"] == 12
    assert not db.set_decision(new, "Анна", "pass", 1)
    assert submit(pid) > new


def test_roster_across_disciplines_and_no_implicit_name_merge():
    first = db.create_plan("Группа А", "ОПД", labs(12), ["Иванов_Сергей"])
    second = db.create_plan("группа а", "Физика", labs(4))
    other = db.create_plan("Группа Б", "ОПД", labs(8))
    assert db.add_students(second, ["Иванов_Сергей", "Сергей_Иванов", "Иванов Сергей"]) == 2
    assert db.add_students(first, ["иванов_сергей", "Иванов  Сергей"]) == 2
    cid = submit(first, student="Иванов_Сергей")
    db.set_decision(cid, "Иванов_Сергей", "pass", 12)
    submit(second)
    assert len(db.all_plans()) == 3
    assert db.get_plan(first)["students"] == db.get_plan(second)["students"]
    assert len(db.get_plan(first)["students"]) == 6
    assert db.get_plan(other)["students"] == []
    assert not statement(other)["rows"] and not db.group_checks("Группа А")
    assert statement(first)["ready"] == 1 and statement(second)["ready"] == 0
    assert db.get(cid)["group"] == "Группа А" and db.get(cid)["maximum"] == 12
    assert db.get(cid)["discipline"] == "ОПД"
    assert [c["plan_id"] for c in db.all_checks()] == [second, first]
    with pytest.raises(ValueError):
        db.create_plan(" группа А ", "опд", labs(1), ["Потерянная запись"])
    assert len(db.get_plan(first)["students"]) == 6


def test_same_report_is_compared_only_within_its_plan_and_lab():
    first = db.create_plan("4516", "ОПД", labs(7, 5))
    second = db.create_plan("4516", "Физика", labs(3))
    other = db.create_plan("4517", "ОПД", labs(4))
    text = "Для всех измерений был предусмотрен один порядок вычисления погрешности."

    def submit_report(pid, lab, student):
        result = analyzer.analyze(pack([(student + "/report.txt", text)]))
        return db.save("отчёт.zip", dict(result, grading="brs", plan_id=pid, lab=lab))

    cid = submit_report(first, "ЛР1", "Анна")
    db.set_decision(cid, "Анна", "pass", 7)
    submit_report(first, "ЛР2", "Борис")
    submit_report(second, "ЛР1", "Борис")
    submit_report(other, "ЛР1", "Борис")
    checks = db.plan_checks(first) + db.plan_checks(second) + db.plan_checks(other)
    for pid in (first, second, other):
        summary = plan_summary(db.get_plan(pid), checks, db.decisions())
        assert not summary["flags"]
        assert sum(r["total"] for r in summary["rows"]) == (7 if pid == first else 0)
    submit_report(first, "ЛР1", "Борис")
    assert statement(first)["flagged"] == 1 and not statement(second)["flags"]


def test_legacy_quick_and_plan_are_disjoint():
    old = dict(group="4516", lab="ЛР1", works=[dict(student="Анна", report_text="Текст")],
               seconds=0, pairs=[])
    with sqlite3.connect(db.DB_PATH) as con:
        con.execute("CREATE TABLE checks(id INTEGER PRIMARY KEY, name TEXT, created TEXT, "
                    "n_works INT, seconds REAL, result TEXT)")
        con.execute("CREATE TABLE marks(check_id INTEGER REFERENCES checks(id), student TEXT, "
                    "mark INTEGER, PRIMARY KEY(check_id, student))")
        con.execute("INSERT INTO checks VALUES (7, 'old.zip', 'old', 1, 0, ?)", (json.dumps(old),))
        con.execute("INSERT INTO marks VALUES (7, 'Анна', 4)")
    pid = db.create_plan("4516", "ОПД", labs(2))
    quick = db.save("quick.zip", dict(old, grading="quick"))
    recent = submit(pid)
    assert [r["id"] for r in db.group_checks("4516")] == [7]
    assert [r["id"] for r in db.plan_checks(pid)] == [recent]
    assert db.marks() == {(7, "Анна"): 4} and not db.decisions()
    assert group_summary(db.group_checks("4516"), db.marks())["rows"][0]["grade"] == 4
    assert statement(pid)["rows"][0]["pending"] == ["ЛР1"]
    for cid in (7, quick):
        with pytest.raises(ValueError):
            db.set_decision(cid, "Анна", "pass", 1)
    for cid in (recent, quick):
        assert not db.set_mark(cid, "Анна", 4)
        assert not db.set_group(cid, "4517") and not db.set_lab(cid, "ЛР2")
    db.set_decision(recent, "Анна", "pass", 0)
    assert db.set_mark(7, "Анна", 5) and db.marks() == {(7, "Анна"): 5}
    assert statement(pid)["rows"][0]["total"] == 0 and statement(pid)["ready"] == 1
    assert db.delete(7) and not db.marks() and statement(pid)["ready"] == 1


def test_invalid_inputs_leave_no_partial_records():
    for plan in ([], labs(-1), labs(0.5), labs(True), labs(None), labs("2"), labs(2**63),
                 [dict(name=" ", maximum=0)], [*labs(1), dict(name=" лр1 ", maximum=2)]):
        with pytest.raises(ValueError):
            db.create_plan("4516", "ОПД", plan)
    with pytest.raises(ValueError):
        db.create_plan("4516", "ОПД", labs(1), ["Анна", " "])
    assert not db.all_plans()
    pid = db.create_plan("4516", "ОПД", labs(1))
    with pytest.raises(ValueError):
        submit(pid, 2)
    with pytest.raises(ValueError):
        submit(pid + 1)
    with pytest.raises(ValueError):
        db.save("test", dict(grading="brs", plan_id=pid, lab="ЛР1", seconds=0,
                            works=[{"student": "А"}, {"student": "А"}], pairs=[]))
    assert not db.get_plan(pid)["students"] and not db.all_checks()
    cid = submit(pid)
    db.set_decision(cid, "Анна", "pass", 1)
    for decision, points in [("pass", value) for value in (None, "", True, 0.5, -1, 2)] + [
        ("fail", 0), ("", 1), ("other", None)]:
        with pytest.raises(ValueError):
            db.set_decision(cid, "Анна", decision, points)
    with pytest.raises(ValueError):
        db.set_decision(cid, "Борис", "pass", 1)
    assert db.decisions() == {(cid, "Анна"): dict(decision="pass", points=1)}
    empty = plan_summary(dict(db.get_plan(pid), labs=[]), [], {})
    assert not empty["rows"][0]["complete"] and not empty["ready"]
