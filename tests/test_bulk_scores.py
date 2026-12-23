"""Совместное сохранение баллов в рамках одной загрузки."""
import sqlite3
from pathlib import Path

import pytest

from antiplagiat import db
from test_brs_dashboard import exported
from test_brs_storage import labs, submit
from test_v03 import client


@pytest.fixture
def check(client):
    pid = db.create_plan("4516", "Код", labs(12))
    archive = Path(__file__).parents[1] / "demo" / "demo_reports.zip"
    response = client.post("/upload", files={"archive": (archive.name, archive.read_bytes())},
                           data={"plan_id": pid, "lab": "ЛР1"})
    assert response.status_code == 200 and 'id="save-scores"' in response.text
    return pid, db.all_checks()[0]["id"]


def save(client, cid, *rows):
    return client.post(f"/check/{cid}/scores", json=[
        {"student": student, "points": value} for student, value in rows
    ])


def test_save_edit_and_export(client, check):
    pid, cid = check
    assert save(client, cid, ("Анна", "6"), ("Борис", "7"), ("Вера", "8")).json() == {"saved": 3}
    page = client.get(f"/check/{cid}").text
    for value in (6, 7, 8):
        assert f"Зачтено · {value}/12" in page
    assert save(client, cid, ("Анна", "0"), ("Борис", ""), ("Вера", "11")).json() == {"saved": 2}
    rows = {r["Студент"]: r for r in exported(client, pid)}
    for student, points, grade in [("Анна", 0, "2"), ("Борис", 7, "2"), ("Вера", 11, "5")]:
        assert rows[student]["Баллы"] == f"{points} из 12"
        assert rows[student]["Зачтено"] == "1 из 1"
        assert rows[student]["Рекомендация"] == grade
        assert db.decisions()[cid, student]["points"] == points


def test_empty_does_not_pass_or_reset(client, check):
    pid, cid = check
    assert save(client, cid, ("Анна", "6"), ("Борис", "7"), ("Вера", "")).is_success
    assert (cid, "Вера") not in db.decisions()
    assert db.set_decision(cid, "Борис", "fail")
    assert save(client, cid, ("Анна", "8"), ("Борис", "")).is_success
    assert db.decisions()[cid, "Борис"]["decision"] == "fail"
    assert save(client, cid, ("Анна", "")).status_code == 400
    assert db.decisions()[cid, "Анна"]["points"] == 8


@pytest.mark.parametrize("bad", ["13", "-1", "3.2", "1/2", " 4", "1e1", "７", "0" * 20, None, True, 1.5])
def test_bad_row_cancels_every_change(client, check, bad):
    _, cid = check
    db.set_decision(cid, "Анна", "pass", 1)
    before = db.decisions()
    response = save(client, cid, ("Анна", "9"), ("Борис", "8"), ("Вера", bad))
    assert response.status_code in (400, 422)
    assert db.decisions() == before


def test_only_accepted_students_once(client, check):
    pid, cid = check
    for invalid in ("Анна", "Чужой"):
        assert save(client, cid, ("Анна", "2"), (invalid, "4")).status_code == 400
    rejected = submit(pid, accepted=False)
    assert save(client, rejected, ("Анна", "6")).status_code == 400
    assert save(client, 999, ("Анна", "6")).status_code == 404
    assert not db.decisions()


def test_db_error_rolls_back_first_write(client, check):
    _, cid = check
    with sqlite3.connect(db.DB_PATH) as con:
        con.execute("""CREATE TRIGGER stop_second BEFORE INSERT ON decisions
                       WHEN NEW.student = 'Борис' BEGIN SELECT RAISE(ABORT, 'stop'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="stop"):
        db.set_scores(cid, [("Анна", 6), ("Борис", 7)])
    assert not db.decisions()


def test_attempt_and_zero_point_lab(client, check):
    pid, old = check
    response = client.post("/upload", files={"archive": ("Анна.txt", "Исправленный отчёт по работе.")},
                           data={"plan_id": pid, "lab": "ЛР1"})
    assert response.status_code == 200
    new = db.all_checks()[0]["id"]
    assert new != old
    assert save(client, new, ("Анна", "12")).is_success
    assert save(client, old, ("Анна", "3"), ("Борис", "9")).is_success
    rows = {r["Студент"]: r for r in exported(client, pid)}
    assert rows["Анна"]["Баллы"] == "12 из 12"
    assert rows["Борис"]["Баллы"] == "9 из 12"
    assert db.decisions()[old, "Анна"]["points"] == 3
    other = db.create_plan("4516", "Защита", labs(0))
    zero = submit(other)
    assert save(client, zero, ("Анна", "1")).status_code == 400
    assert save(client, zero, ("Анна", "0")).is_success
    assert next(r for r in exported(client, other) if r["Студент"] == "Анна")["Рекомендация"] == "Зачёт"
