"""Сверка экрана, CSV и истории на временной базе без реальных сдач."""
import csv
import io
from urllib.parse import urlencode

import pytest

from antiplagiat import analyzer, db
from antiplagiat.app import student_anchor
from test_brs_storage import labs, submit
from test_v03 import client, pack


def exported(client, pid):
    response = client.get(f"/plans/{pid}/export")
    assert response.status_code == 200 and response.content.startswith(b"\xef\xbb\xbf")
    return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig")), delimiter=";"))


def test_create_and_extend_plan_roster(client):
    page = client.get("/plans").text
    assert 'href="/groups"' in page and 'name="maximum" min="0" step="1" required' in page
    form = dict(group="4516", discipline="Алгоритмы", lab=["ЛР1", "ЛР2"], maximum=["12", "0"],
                students="Иванов_Сергей\nИванов_Андрей")
    file = ("группа.csv", '\ufeff"Сергей_Иванов"\r\nПетрова\r\n'.encode())
    page = client.post("/plans", data=form, files={"roster": file})
    assert page.status_code == 200 and page.url.path == "/plans/1"
    assert db.get_plan(1)["labs"] == labs(12, 0)
    assert 'href="/?' + urlencode({"plan_id": 1, "lab": "ЛР2"}).replace("&", "&amp;") in page.text
    assert len(exported(client, 1)) == 4
    assert not db.all_checks()
    assert 'href="/plans/1"' in client.get("/plans").text
    assert client.post("/plans", data=form).status_code == 400
    second = db.create_plan("4516", "Физика", labs(8))
    response = client.post(f"/plans/{second}/students", files={"roster": ("доп.txt", "Анна\nПетрова".encode())})
    assert response.status_code == 200 and "Добавлено студентов 1" in response.text
    assert db.get_plan(1)["students"] == db.get_plan(second)["students"]
    assert len(exported(client, second)) == 5
    assert all(row["ЛР1 (макс. 12)"] == "Не сдано" for row in exported(client, 1))


@pytest.mark.parametrize("changes", [
    dict(group=" "), dict(discipline=""), dict(lab=["ЛР1", " "]), dict(lab=["ЛР1", "лр1"]),
    dict(lab=["ЛР1"]), dict(maximum=["1"]), dict(lab=["", "ЛР2"], maximum=["1", ""]),
    dict(maximum=["", "0"]), dict(maximum=["0.5", "0"]), dict(maximum=["-1", "3"]),
    dict(maximum=[str(2**63), "2"]), dict(students="Саша\n Саша "),
    dict(lab=[], maximum=[]),
])
def test_invalid_plan_rejected_as_a_whole(client, changes):
    form = dict(group="4516", discipline="ОПД", lab=["ЛР1", "ЛР2"], maximum=["12", "0"])
    response = client.post("/plans", data={**form, **changes})
    assert response.status_code == 400 and 'role="alert"' in response.text
    assert not db.all_plans()


@pytest.mark.parametrize("file, message", [
    (("a.csv", b"A;B"), "один столбец"),
    (("a.csv", b"A,B"), "один столбец"),
    (("a.txt", b"\xff"), "UTF-8"),
    (("a.txt", b" "), "пуст"),
    (("a.txt", b"x" * (1024**2+1)), "1 МиБ"),
    (("a.csv", b"John\nJohn\n"), "тёзок"),
    (("a.txt", b"Kate"), "тёзок"),
])
def test_reject_bad_roster_without_partial_additions(client, file, message):
    pid = db.create_plan("4516", "ОПД", labs(1), ["Анна"])
    response = client.post(f"/plans/{pid}/students", data={"students": "Kate"}, files={"roster": file})
    assert response.status_code == 400 and message in response.text
    assert db.get_plan(pid)["students"] == ["Анна"]


@pytest.mark.parametrize("maxima, scores, total, percent, credit, color", [
    ([12, 10, 5, 8, 5], [12], "12/40", "30 %", "1/5", "not-all"),
    ([12, 10, 5, 8, 0], [8, 0, 1, 4, 0], "13/35", "37,1 %", "5/5", "all-passed"),
    ([12, 10, 5, 8, 0], [12, 10, 5, 8], "35/35", "100 %", "4/5", "not-all"),
    ([0], [0], "0/0", "—", "1/1", "all-passed"),
])
def test_html_matches_csv(client, maxima, scores, total, percent, credit, color):
    pid = db.create_plan("4516", "ОПД", labs(*maxima))
    for number, score in enumerate(scores, 1):
        assert db.set_decision(submit(pid, number), "Анна", "pass", score)
    page = client.get(f"/plans/{pid}").text
    assert f'data-label="Баллы"><strong>{total}</strong>' in page
    assert f'data-label="Процент">{percent}</td>' in page
    assert f'class="badge {color}">{credit} · ' in page
    row, = exported(client, pid)
    assert row["Баллы"] == total.replace("/", " из ")
    assert row["Зачтено"] == credit.replace("/", " из ")
    assert row["Процент баллов"] == percent
    for index, maximum in enumerate(maxima):
        score = f"{scores[index]}/{maximum}" if index < len(scores) else None
        assert row[f"ЛР{index+1} (макс. {maximum})"] == (f"Зачтено · {score}" if score else "Не сдано")
        assert f'ЛР{index+1} · макс. {maximum}' in page
        if score:
            assert f"<strong>{score}</strong> Зачтено" in page


def test_statuses_and_attempt_links(client):
    pid = db.create_plan("4516", "ОПД", labs(0, 1, 2, 3, 4), ["Анна", "Борис"])
    first = submit(pid)
    assert db.set_decision(first, "Анна", "pass", 0)
    broken = submit(pid, accepted=False)
    assert db.set_decision(submit(pid, 2), "Анна", "fail")
    submit(pid, 3)
    submit(pid, 5, accepted=False)
    page = client.get(f"/plans/{pid}").text
    anna, boris = exported(client, pid)
    states = ["Зачтено · 0/0", "Не зачтено", "Не проверено", "Не сдано", "Ошибка загрузки"]
    assert [anna[f"ЛР{i+1} (макс. {i})"] for i in range(5)] == states
    assert all(state.split(" · ")[0] in page for state in states)
    assert anna["Досдать"] == "ЛР2, ЛР4, ЛР5" and anna["Проверить"] == "ЛР3"
    assert boris["Досдать"] == "ЛР1, ЛР2, ЛР3, ЛР4, ЛР5" and boris["Проверить"] == "—"
    anchor = student_anchor("Анна")
    assert f'href="/check/{first}#{anchor}"' in page
    assert f'href="/check/{broken}/work?{urlencode(dict(student="Анна"))}"' in page
    assert 'data-label="Досдать">ЛР2, ЛР4, ЛР5' in page and 'data-label="Проверить">ЛР3' in page
    submit(pid)
    assert exported(client, pid)[0]["Проверить"] == "ЛР1, ЛР3"


def test_csv_and_html_quote_names(client):
    pid = db.create_plan("=1+2", "+тест", [dict(name="@лаб", maximum=0)], ["-А;Б", "<b>имя</b>"])
    row, _ = exported(client, pid)
    assert (row["Группа"], row["Дисциплина"], row["Студент"]) == ("'=1+2", "'+тест", "'-А;Б")
    assert row["'@лаб (макс. 0)"] == "Не сдано" and row["Досдать"] == "'@лаб"
    assert "&lt;b&gt;имя&lt;/b&gt;" in client.get(f"/plans/{pid}").text


def test_comparison_links_and_legacy_archive(client):
    pid = db.create_plan("4516", "ОПД", labs(1))
    other = db.create_plan("4516", "Физика", labs(2))
    report = "Результаты серии измерений отражены в общей таблице экспериментальных данных."

    def upload(student, **settings):
        data = analyzer.analyze(pack([(student + "/report.txt", report)]))
        return db.save("сдача.zip", dict(data, group="4516", lab="ЛР1", **settings))

    a = upload("А", grading="brs", plan_id=pid)
    b = upload("Б", grading="brs", plan_id=pid)
    other_b = upload("Б", grading="brs", plan_id=other)
    quick_a, quick_b = (upload(name, grading="quick") for name in ("А", "Б"))
    assert client.get("/groups", params={"group": "4516"}).status_code == 404
    archived = upload("Б")
    assert db.set_mark(archived, "Б", 4)
    archive = client.get("/groups", params={"group": "4516"}).text
    assert "Архив 2–5" in archive and f'href="/check/{archived}"' in archive
    assert f'href="/check/{a}"' not in archive
    path = "/groups/pair?" + urlencode(dict(a="А", b="Б", left=a, right=b))
    assert path.replace("&", "&amp;") in client.get(f"/plans/{pid}").text
    assert client.get(path).status_code == 200
    for left, right in [(a, other_b), (a, archived), (quick_a, quick_b)]:
        assert client.get("/groups/pair", params=dict(a="А", b="Б", left=left, right=right)).status_code == 404
    assert client.get("/plans/99").status_code == client.get("/plans/99/export").status_code == 404
