"""Регрессии на уровне импорта, ведомости, страницы и CSV."""
import sqlite3
from unicodedata import normalize

import pytest

from antiplagiat import analytics, analyzer, db, gradebook, loader
from test_v03 import client, pack
from test_brs_storage import labs, submit
from test_brs_dashboard import exported


@pytest.mark.parametrize("name", ["Семёнов_Пётр", "Андрей", "Широкий_Сергей"])
def test_same_unicode_author_in_folder_and_roster(client, name):
    decomposed = normalize("NFD", name)
    pid = db.create_plan("4516", "Код", labs(10), [name])
    zipfile = pack([(name+"/main.py", "print(42)"),
                    (decomposed+"/report.txt", "Ход работы и выводы")])
    data = {"plan_id":pid, "student_depth":0, "lab":"ЛР1"}
    files = {"archive":("Сдача.zip", zipfile)}
    pre = client.post("/upload/preview", files=files, data=data).json()
    assert pre["students"] == [name] and pre["sources"] == pre["reports"] == 1
    assert not pre["items"][0]["suggestions"]
    response = client.post("/upload", files=files, data=dict(data, roster_version=pre["roster_version"]))
    assert response.status_code == 200 and db.get_plan(pid)["students"] == [name]
    assert len(exported(client, pid)) == 1 and not db.get(1)["pairs"]


def test_match_unicode_across_separate_files_and_nested_zip(client):
    name = "Пётр_Сергей"
    other = normalize("NFD", name)
    data = loader.collect_files([(name+".txt", b"report"), (other+".py", b"pass")])
    work, = analyzer.analyze(data)["works"]
    assert work["student"] == name and work["report"] and len(work["files"]) == 1
    nested = pack([(other+".zip",pack([("lab.py","pass")])),(name+"/notes.txt","report")])
    assert len(analyzer.analyze(nested, student_depth=0)["works"]) == 1
    with pytest.raises(ValueError):
        loader.collect_files([(name+".py", b"first"), (other+".py", b"second")])


def test_different_people_are_not_merged(client):
    nfd = normalize("NFD", "Фёдор")
    first = db.create_plan("4516", "А", labs(2), [nfd,"Федор","Фёдор_2"])
    assert db.add_students(first, ["Фёдор"]) == 0
    assert set(db.get_plan(first)["students"]) == {"Фёдор","Федор","Фёдор_2"}
    with pytest.raises(ValueError):
        gradebook.parse_students("Фёдор\n"+nfd, None)


def test_old_roster_keeps_attempts(client):
    pid = db.create_plan("4516", "Б", labs(10))
    nfd = normalize("NFD", "Семёнов_Пётр")
    with sqlite3.connect(db.DB_PATH) as con:
        con.execute("INSERT INTO roster VALUES (?,?)", ("4516",nfd))
    assert db.add_students(pid, ["Семёнов_Пётр"]) == 0
    cid = submit(pid, student=nfd)
    db.set_decision(cid, nfd, "pass", 8)
    resp = client.post("/upload", data=dict(plan_id=pid,lab="ЛР1"),
                       files={"archive":("Семёнов_Пётр.txt","Новый вариант работы")})
    assert resp.status_code == 200
    row, = exported(client, pid)
    assert row["Проверить"] == "ЛР1" and db.decisions()[cid,nfd]["points"] == 8
    assert len(db.get_plan(pid)["students"]) == 1


@pytest.mark.parametrize("score,maximum,expected", [
    (100,100,"5"), (90,100,"5"), (89,100,"4"), (75,100,"4"), (74,100,"3"),
    (60,100,"3"), (59,100,"2"), (0,100,"2"), (0,0,"Зачёт"), (8999,10000,"4"),
])
def test_exact_boundaries_not_rounded_display(client, score, maximum, expected):
    pid = db.create_plan("4516", "Б", labs(maximum))
    cid = submit(pid)
    db.set_decision(cid, "Анна", "pass", score)
    assert exported(client,pid)[0].get("Рекомендация") == expected
    html = client.get(f"/plans/{pid}").text
    assert f'data-grade="{expected}"' in html


def test_retake_and_required_zero_point_lab(client):
    pid = db.create_plan("Г", "Д", labs(10,0))
    def grade():
        return exported(client,pid)[0].get("Рекомендация")
    db.set_decision(submit(pid), "Анна", "pass", 10)
    assert grade() == "Досдать"
    cid = submit(pid,2)
    assert grade() == "Проверить"
    db.set_decision(cid, "Анна", "fail")
    assert grade() == "Досдать"
    db.set_decision(cid, "Анна", "pass", 0)
    assert grade() == "5"
    submit(pid,accepted=False)
    assert grade() == "5"
    submit(pid)
    assert grade() == "Проверить"


def test_scale_per_plan_and_stale_tabs(client):
    p,q = [db.create_plan("Г", name, labs(10)) for name in ("А","Б")]
    for pid in (p,q):
        db.set_decision(submit(pid), "Анна", "pass", 8)
    grading = dict(three=50,four=65,five=80,revision="0")
    url = f"/plans/{p}/scale"
    response = client.post(url, data=grading, follow_redirects=False)
    assert response.status_code == 303
    assert exported(client,p)[0]["Рекомендация"] == "5"
    assert exported(client,q)[0]["Рекомендация"] == "4"
    assert client.post(url,data=dict(grading,five=90)).status_code == 400
    assert exported(client,p)[0]["Баллы"] == "8 из 10"
    assert db.get_plan(p)["locked"]
    assert db.get_plan(p)["scale"] == (50,65,80)


@pytest.mark.parametrize("bad", [(-1,75,90),(0,75,90),(60,60,90),(90,80,70),(60,75,101),("a",75,90)])
def test_bad_scale_does_not_change_results(client,bad):
    pid = db.create_plan("Г", "А", labs(10))
    data = dict(zip(("three","four","five"), bad),revision="0")
    response = client.post(f"/plans/{pid}/scale", data=data)
    assert response.status_code == 400
    assert db.get_plan(pid)["scale"] == (60,75,90)


def test_analytics_in_list_and_totals(client):
    pid = db.create_plan("Г", "Код", labs(10), ["Анна","Лев","Пётр"])
    result = analyzer.analyze(pack([("Анна/a.py","print(1)"),("Лев/b.py","print(2)")]))
    cid = db.save("lr.zip", dict(result,grading="brs",plan_id=pid,lab="ЛР1"))
    db.set_decision(cid, "Анна", "pass",10)
    summary = analytics.plan_summary(db.get_plan(pid), db.summary_checks(pid), db.decisions())
    assert summary.get("grades") == {"5":1,"4":0,"3":0,"2":0,"Зачёт":0}
    page = client.get(f"/plans/{pid}?tab=scale").text
    assert "С рекомендацией 1 из 3" in page
    assert 'style="width:33.33' in page
    listing = client.get("/plans").text
    assert f'/plans/{pid}?view=review' in listing and f'/plans/{pid}?tab=matches' in listing


def test_explanation_for_zero_points_and_threshold(client):
    pid = db.create_plan("Г", "Защита", labs(10, 0))
    db.set_decision(submit(pid), "Анна", "pass", 9)
    url = f"/plans/{pid}"
    html = client.get(url).text
    assert 'aria-haspopup="dialog"' in html and 'id="grade-reason"' in html
    assert "Остались обязательные работы" in html
    db.set_decision(submit(pid, 2), "Анна", "pass", 0)
    assert "Для оценки 5 нужно от 90 %" in client.get(url).text
    db.set_scale(pid, (55, 75, 95), 0)
    assert "Для оценки 4 нужно от 75 %" in client.get(url).text


def test_two_old_keys_cannot_receive_another_attempt_by_guessing(client):
    name = "Сергей"
    pid = db.create_plan("Г", "Д", labs(5), [name])
    with sqlite3.connect(db.DB_PATH) as con:
        con.execute("INSERT INTO roster VALUES (?,?)", ("г", normalize("NFD", name)))
    response = client.post("/upload", data=dict(plan_id=pid, lab="ЛР1"),
                           files={"archive": (name + ".txt", "Первая сдача")})
    assert response.status_code == 400
    assert "несколько одинаковых имён" in response.text
    assert len(db.get_plan(pid)["students"]) == 2 and not db.all_checks()


def test_scale_empty_and_without_points(client):
    p = db.create_plan("Г", "Баллы", labs(5))
    assert "С рекомендацией 0 из 0" in client.get(f"/plans/{p}").text
    q = db.create_plan("Г", "Зачёт", labs(0), ["Анна"])
    db.set_decision(submit(q), "Анна", "pass", 0)
    assert "Зачёт получили 1 из 1" in client.get(f"/plans/{q}").text
