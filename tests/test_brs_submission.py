"""От предпросмотра до решения преподавателя. Только искусственные работы."""
import json

import pytest

from antiplagiat import cli, db
from test_v03 import client, legacy_upload, pack, plan_rows, record_points


LAB = "ЛР1"
CODE = b"def twice(x):\n    return x * 2"
STUDENT = "Иванов_Сергей"
REVERSED = "Сергей_Иванов"


def plan(group="4516", discipline="Базы данных", maximum=12, roster=()):
    return db.create_plan(group, discipline, [dict(name=LAB, maximum=maximum)], roster)


def send(client, pid, *names, choices=(), code=CODE):
    files = [("archive", (s + ".py", code)) for s in names]
    data = dict(plan_id=pid, lab=LAB, match=[json.dumps(choice) for choice in choices])
    return client.post("/upload", files=files, data=data, follow_redirects=False)


@pytest.mark.parametrize("name", [REVERSED, "иванов Сергей", "Иванов_Серей"])
def test_preview_requires_a_choice(client, name):
    pid = plan(roster=[STUDENT, "Иванов_Андрей"])
    other = plan("4517", roster=["Иванов_Серёжа"])
    files = {"archive": (name + ".py", CODE)}
    preview = client.post("/upload/preview", files=files, data=dict(plan_id=pid)).json()
    assert preview["students"] == [name] and preview["items"][0]["suggestions"] == [STUDENT]
    assert preview["roster"] == db.get_plan(pid)["students"]
    assert client.post("/upload/preview", files=files, data=dict(plan_id=other)).json()["roster"] == ["Иванов_Серёжа"]
    assert not db.all_checks()
    assert send(client, pid, name).status_code == 303
    rows = plan_rows(client, pid)
    assert len(rows) == 3 and rows[name]["Проверить"] == LAB and rows[STUDENT]["Досдать"] == LAB
    assert send(client, pid, name, choices=[(name, STUDENT)]).status_code == 400


def test_explicit_match_preserves_original_and_pair_direction(client):
    pid = plan(roster=[STUDENT, "Иванов_Андрей"])
    response = send(client, pid, REVERSED, "Петрова", choices=[(REVERSED, STUDENT)])
    assert response.status_code == 303
    check = db.get(1)
    assert check["works"][1]["student"] == STUDENT and check["works"][1]["original_student"] == REVERSED
    pair, = check["pairs"]
    assert (pair["a"], pair["b"]) == ("Петрова", STUDENT)
    assert pair["flag"] and pair["code_total"] == 1
    url = response.headers["location"]
    page = client.get(url).text
    assert "В загрузке — " + REVERSED in page and "Не проверено" in page
    assert f'href="/plans/{pid}"' in page and 'name="mark"' not in page
    assert "Базы данных" in client.get("/").text and "Базы данных" in client.get(url + "/export").text
    assert client.get(url + "/pair", params=dict(a=STUDENT, b="Петрова")).status_code == 200
    assert client.get(url + "/pair", params=dict(a=REVERSED, b="Петрова")).status_code == 404
    record_points(client, url, STUDENT, 12)
    rows = plan_rows(client, pid)
    assert REVERSED not in rows and rows[STUDENT]["Баллы"] == "12 из 12"
    assert rows["Иванов_Андрей"]["ЛР1 (макс. 12)"] == "Не сдано"


@pytest.mark.parametrize("choices", [
    [(REVERSED, "Из другой группы")], [("Лишний", STUDENT)],
    [(REVERSED, STUDENT), ("Б", STUDENT)], [(REVERSED, STUDENT), (REVERSED, "В")],
    [(REVERSED, "А")], [("А", STUDENT)], [None], [dict(source=REVERSED, target=STUDENT)],
])
def test_inconsistent_match_saves_nothing(client, choices):
    pid = plan(roster=[STUDENT, "А", "В"])
    plan("4517", roster=["Из другой группы"])
    assert send(client, pid, REVERSED, "А", "Б", choices=choices).status_code == 400
    assert not db.all_checks() and REVERSED not in db.get_plan(pid)["students"]


@pytest.mark.parametrize("maximum", [0, 12])
def test_points_and_attempts(client, maximum):
    pid = plan(maximum=maximum)
    assert send(client, pid, "Юля", "Иван").status_code == 303
    url = "/check/1/decision"
    page = client.get("/check/1").text
    assert f'name="points" data-maximum="{maximum}" pattern="[0-9]{{1,19}}" required' in page
    assert "Не проверено" in page and not db.decisions()
    record_points(client, "/check/1", "Иван", 0)
    assert f"Зачтено · 0/{maximum}" in client.get("/check/1").text
    for value in ["", " ", "-1", str(maximum + 1), "1.0", "1e1", "1_0", "1/5", "1 5", "1a5"]:
        data = dict(student="Иван", decision="pass", points=value)
        assert client.post(url, data=data).status_code == 400
        assert db.decisions()[1, "Иван"]["points"] == 0
    for action in ["fail", "reset"]:
        assert client.post(url, data=dict(student="Иван", decision=action, points="0")).status_code == 400
        assert client.post(url, data=dict(student="Иван", decision=action), follow_redirects=False).status_code == 303
        status = "Не зачтено" if action == "fail" else "Не проверено"
        assert plan_rows(client, pid)["Иван"][f"ЛР1 (макс. {maximum})"] == status
    record_points(client, "/check/1", "Иван", maximum)
    before = plan_rows(client, pid)
    damaged = {"archive": ("Иван.py", b"")}
    preview = client.post("/upload/preview", data=dict(plan_id=pid), files=damaged).json()
    assert preview["accepted"] == 0 and preview["students"] == ["Иван"]
    assert send(client, pid, "Иван", code=b"").status_code == 303
    assert "Ошибка загрузки" in client.get("/check/2").text
    assert client.post("/check/2/decision", data=dict(student="Иван", decision="fail")).status_code == 400
    assert plan_rows(client, pid) == before and "/check/1/pair?" in client.get(f"/plans/{pid}").text
    assert send(client, pid, "Иван").status_code == 303
    assert client.post(url, data=dict(student="Иван", decision="fail"), follow_redirects=False).status_code == 303
    assert plan_rows(client, pid)["Иван"]["Проверить"] == LAB
    assert "/groups/pair?" in client.get(f"/plans/{pid}").text


def test_plan_selection_and_comparison_scope(client):
    pid = plan()
    another = plan(discipline="Программирование")
    page = client.get("/", params=dict(plan_id=pid, lab=LAB)).text
    assert "selected>4516 · Базы данных" in page and "selected>ЛР1 · 12 б." in page
    files = {"archive": ("А.py", CODE)}
    assert client.post("/upload", data=dict(plan_id=pid, lab="ЛР2"), files=files).status_code == 400
    assert client.post("/upload", data=dict(plan_id=999, lab=LAB), files=files).status_code == 404
    assert not db.all_checks()
    assert send(client, pid, "А").status_code == 303
    assert send(client, another, "Б").status_code == 303
    legacy_upload("4516", LAB, [("В.py", CODE)])
    assert "/groups/pair?" not in client.get("/check/1").text
    assert send(client, pid, "Г").status_code == 303
    offline = client.get("/check/1/export").text
    assert offline.count('id="cross-match-') == 1 and "Базы данных" in offline
    assert "Программирование" not in offline and 'href="/groups/pair?' not in offline
    assert 'href="/plans/1"' in client.get("/groups/pair", params=dict(left=1, right=4, a="А", b="Г")).text
    for action, data in [("mark", dict(student="А", mark=5)), ("group", dict(group="X")), ("lab", dict(lab="Y"))]:
        assert client.post("/check/1/" + action, data=data).status_code >= 400
    assert not db.marks() and db.get(1)["lab"] == LAB and db.get(1)["group"] == "4516"


def test_builtin_example_ignores_selected_lab_and_keeps_both_disciplines(client):
    pid = plan()
    other = plan(discipline="Физика")
    assert send(client, pid, "Анна", "Глеб").status_code == 303
    record_points(client, "/check/1", "Анна", 12)
    assert db.get(1)["pairs"] and plan_rows(client, pid)["Анна"]["Баллы"] == "12 из 12"

    def snapshot():
        return [(db.get_plan(p), db.plan_checks(p), client.get(f"/plans/{p}/export").content)
                for p in (pid, other)], db.decisions()

    before = snapshot()
    page = client.get("/", params=dict(plan_id=pid, lab=LAB)).text
    assert 'name="example"' in page and 'data-demo="/demo/reports"' in page
    files = {"archive": ("demo_reports.zip", client.get("/demo/reports").content)}
    # Даже если браузер сохранил выбранную ЛР и прежнее сопоставление.
    data = dict(example="true", plan_id=pid, lab=LAB, match=json.dumps(["Борис", "Глеб"]))
    preview = client.post("/upload/preview", files=files, data=data).json()
    assert preview["roster"] == [] and set(preview["students"]) == {"Анна", "Борис", "Вера"}
    result = client.post("/upload", files=files, data=data)
    assert result.status_code == 200 and "Быстрая проверка" in result.text
    assert db.get(2)["grading"] == "quick" and snapshot() == before

    # Тот же архив, выбранный вручную для учебной группы, поддерживает БРС.
    training = plan(group="Показ")
    result = client.post("/upload", files=files, data=dict(plan_id=training, lab=LAB))
    record_points(client, result.url.path, "Анна", 12)
    assert plan_rows(client, training)["Анна"]["Баллы"] == "12 из 12"
    assert snapshot()[0] == before[0]


def test_quick_http_cli_and_archive_are_isolated(client, tmp_path):
    archive = tmp_path / "test.zip"
    archive.write_bytes(pack([("Иван.py", CODE)]))
    legacy_upload("4516", LAB, [("В.py", CODE)])
    assert cli.main(["check", str(archive), "--group", "4516", "--lab", LAB, "-o", str(tmp_path / "a.html")]) == 0
    for data in [dict(plan_id=""), dict(group="4516", lab=LAB, grading="legacy")]:
        page = client.post("/upload", files={"archive": ("test.zip", archive.read_bytes())}, data=data)
        assert page.status_code == 200 and "Быстрая проверка" in page.text
        assert 'id="marks"' not in page.text and "/groups/pair?" not in page.text
    for cid in [2, 3, 4]:
        assert db.get(cid)["grading"] == "quick"
        assert client.post(f"/check/{cid}/mark", data=dict(student="Иван", mark=5)).status_code >= 400
        assert client.post(f"/check/{cid}/decision", data=dict(student="Иван", decision="fail")).status_code == 400
    assert len(db.group_checks("4516")) == 1 and not db.marks() and not db.decisions()
