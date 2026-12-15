"""Исправление пустых записей и повторная загрузка на временной БД."""
import json

import pytest

from antiplagiat import analyzer, db
from test_brs_submission import CODE, LAB, STUDENT, REVERSED, plan, send
from test_v03 import client, plan_rows, record_points


def removal(pid, name):
    return dict(student=name, roster_version=db.get_plan(pid)["roster_version"], confirm="remove")


@pytest.mark.parametrize("roster", [[], [STUDENT], [STUDENT, REVERSED]])
def test_reordered_names_in_same_batch_require_both_choices(client, roster):
    pid = plan(roster=roster)
    files = [("archive", (name + ".txt", "Один и тот же текст учебного отчёта для двух авторов"))
             for name in (STUDENT, REVERSED)]
    form = dict(plan_id=pid, lab=LAB)
    preview = client.post("/upload/preview", files=files, data=form).json()
    assert {w["student"]: w["batch_peer"] for w in preview["items"]} == {STUDENT: REVERSED, REVERSED: STUDENT}
    choices = [json.dumps([name, None]) for name in (STUDENT, REVERSED)]
    reviewed = dict(form, roster_version=preview["roster_version"])
    for data in [form, reviewed, dict(reviewed, match=choices[:1])]:
        assert client.post("/upload", files=files, data=data).status_code == 400
        assert not db.all_checks() and set(plan_rows(client, pid)) == set(roster)
    response = client.post("/upload", files=files, data=dict(reviewed, match=choices), follow_redirects=False)
    assert response.status_code == 303 and set(plan_rows(client, pid)) == {STUDENT, REVERSED}
    assert len(db.get(1)["pairs"]) == 1


def test_batch_peers_can_be_matched_to_different_people(client):
    first, second = STUDENT + "_01", STUDENT + "_02"
    pid = plan(roster=[first, second])
    assert send(client, pid, STUDENT, REVERSED, choices=[(STUDENT, first), (REVERSED, first)]).status_code == 400
    assert send(client, pid, STUDENT, REVERSED, choices=[(STUDENT, first), (REVERSED, second)]).status_code == 303
    assert {w["student"]: w["original_student"] for w in db.get(1)["works"]} == {first: STUDENT, second: REVERSED}
    assert set(plan_rows(client, pid)) == {first, second}
    assert send(client, pid, first, second).status_code == 303


def test_correct_duplicate_then_match_retake(client):
    pid = plan(roster=[STUDENT, STUDENT + "_02"])
    second = plan(discipline="Физика")
    other = plan(group="4517", roster=[REVERSED])
    assert send(client, pid, STUDENT).status_code == 303
    record_points(client, "/check/1", STUDENT, 12)
    original = db.get(1)
    files = {"archive": (REVERSED + ".py", CODE)}

    def preview():
        return client.post("/upload/preview", files=files, data=dict(plan_id=pid)).json()

    def upload(version, *target):
        data = dict(plan_id=pid, lab=LAB, roster_version=version)
        if target:
            data["match"] = json.dumps([REVERSED, target[0]])
        return client.post("/upload", files=files, data=data, follow_redirects=False)

    version = preview()["roster_version"]
    assert upload(version).status_code == 400
    assert REVERSED not in db.get_plan(pid)["students"]
    assert upload(version, None).status_code == 303
    assert "original_student" not in db.get(2)["works"][0]
    assert "/groups/pair?" in client.get(f"/plans/{pid}").text
    assert client.post("/check/2/delete", follow_redirects=False).status_code == 303
    stale = preview()
    assert not stale["items"][0]["suggestions"] and REVERSED in stale["roster"]
    remove = f"/plans/{second}/students/remove"
    data = removal(second, REVERSED)
    html = client.get(f"/plans/{second}").text
    assert f'action="{remove}"' in html and f'value="{REVERSED}"' in html
    assert 'name="confirm" value="remove" required' in html and f'value="{STUDENT}"' not in html
    for invalid in (dict(confirm=""), dict(confirm="false"), dict(roster_version=""), dict(student="Чужой")):
        assert client.post(remove, data={**data, **invalid}).status_code == 400
        assert REVERSED in plan_rows(client, pid)
    assert client.post(remove, data=data, follow_redirects=False).status_code == 303
    for p in (pid, second):
        assert set(plan_rows(client, p)) == {STUDENT, STUDENT + "_02"}
    assert REVERSED in plan_rows(client, other)
    assert upload(stale["roster_version"]).status_code == 400
    assert plan_rows(client, pid)[STUDENT]["Баллы"] == "12 из 12"
    new = preview()
    assert new["items"][0]["suggestions"] == [STUDENT]
    assert upload(new["roster_version"], STUDENT).status_code == 303
    work, = db.get(3)["works"]
    assert work["student"] == STUDENT and work["original_student"] == REVERSED
    assert db.get(1) == original and db.decisions()[1, STUDENT]["points"] == 12
    page = client.get(f"/plans/{pid}").text
    assert "/groups/pair?" not in page and "Попытки · 2" in page
    assert plan_rows(client, pid)[STUDENT]["Проверить"] == LAB
    assert REVERSED not in plan_rows(client, second)


@pytest.mark.parametrize("code", [CODE, b""])
def test_attempt_in_another_discipline_blocks_stale_remove(client, code):
    pid = plan(group="Группа", roster=[STUDENT])
    second = plan(group="группа", discipline="Физика")
    data = removal(pid, STUDENT)
    assert send(client, second, STUDENT, code=code).status_code == 303
    if code:
        record_points(client, "/check/1", STUDENT, 0)
    before = db.get(1), db.decisions(), plan_rows(client, second)
    response = client.post(f"/plans/{pid}/students/remove", data=data)
    assert response.status_code == 400 and "есть попытки" in response.text
    assert f'value="{STUDENT}"' not in response.text
    assert before == (db.get(1), db.decisions(), plan_rows(client, second))
    assert STUDENT in plan_rows(client, pid)


def test_removed_then_readded_names_invalidate_forms(client):
    pid = plan(roster=[STUDENT])
    url = f"/plans/{pid}/students"
    data = removal(pid, STUDENT)
    assert client.post(url + "/remove", data=data).status_code == 200
    assert client.post(url, data=dict(students=STUDENT, roster_version=data["roster_version"])).status_code == 400
    assert db.add_students(pid, [STUDENT]) == 1
    assert client.post(url + "/remove", data=data).status_code == 400
    files = {"archive": (REVERSED + ".py", CODE)}
    upload = dict(plan_id=pid, lab=LAB, match=json.dumps([REVERSED, STUDENT]), roster_version=data["roster_version"])
    assert client.post("/upload", files=files, data=upload).status_code == 400
    assert db.get_plan(pid)["students"] == [STUDENT] and not db.all_checks()


def test_removal_during_analysis_never_recreates_match(client, monkeypatch):
    pid = plan(roster=[STUDENT])
    analyze = analyzer.analyze

    def overlapping_upload(*args, **kwargs):
        result = analyze(*args, **kwargs)
        db.remove_empty_student(pid, STUDENT, db.get_plan(pid)["roster_version"])
        return result

    monkeypatch.setattr(analyzer, "analyze", overlapping_upload)
    response = send(client, pid, REVERSED, "Новый", choices=[(REVERSED, STUDENT)])
    assert response.status_code == 400 and "Список группы изменился" in response.text
    assert not db.get_plan(pid)["students"] and not db.all_checks()
