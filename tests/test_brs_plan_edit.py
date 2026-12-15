"""Редактирование до первой попытки. Все запросы идут во временную БД."""
import sqlite3

import pytest

from antiplagiat import analyzer, db
from test_brs_dashboard import exported
from test_brs_storage import labs, submit
from test_v03 import client


def draft(pid):
    return dict(plan_version=db.get_plan(pid)["plan_version"], discipline="Алгоритмы",
                lab=["Практика", "ЛР1"], maximum=["0", "15"])


FILES = {"archive": ("Анна.txt", "Текст отчёта".encode())}


def test_edit_preserves_group_and_updates_upload_and_csv(client):
    pid = db.create_plan("4516", "Опечатка", labs(12, 4, 1), ["Анна"])
    other = db.create_plan("4516", "Физика", labs(8))
    submit(other)
    before = db.get_plan(other), exported(client, other)
    url = f"/plans/{pid}/edit"
    assert f'href="{url}"' in client.get(f"/plans/{pid}").text
    page = client.get(url).text
    form = draft(pid)
    assert f'name="plan_version" value="{form["plan_version"]}"' in page
    assert 'value="Опечатка"' in page and 'value="ЛР3"' in page and 'value="12"' in page
    response = client.post(url, data=dict(form, group="Другая", students="Борис"))
    assert response.status_code == 200 and response.url.path == f"/plans/{pid}"
    assert "Алгоритмы" in response.text and "ЛР3" not in response.text
    assert (db.get_plan(other), exported(client, other)) == before
    row, = exported(client, pid)
    assert (row["Группа"], row["Дисциплина"], row["Студент"]) == ("4516", "Алгоритмы", "Анна")
    assert row["Практика (макс. 0)"] == row["ЛР1 (макс. 15)"] == "Не сдано"
    version = db.get_plan(pid)["plan_version"]
    data = dict(plan_id=pid, lab="ЛР1", plan_version=version)
    html = client.get("/", params=data).text
    assert f'data-version="{version}"' in html and "selected>ЛР1 · 15 б." in html
    preview = client.post("/upload/preview", data=data, files=FILES).json()
    assert preview["plan_version"] == version
    data.update(roster_version=preview["roster_version"])
    assert client.post("/upload", data=data, files=FILES, follow_redirects=False).status_code == 303
    check, = db.plan_checks(pid)
    assert (check["discipline"], check["lab"], check["maximum"]) == ("Алгоритмы", "ЛР1", 15)
    assert db.set_decision(check["id"], "Анна", "pass", 15)
    assert exported(client, pid)[0]["ЛР1 (макс. 15)"] == "Зачтено · 15/15"


@pytest.mark.parametrize("invalid", [
    dict(discipline=" "), dict(discipline="ФИЗИКА "), dict(discipline="а"*81),
    dict(lab=[" ЛР1 ", "лр1"]), dict(lab=["", "ЛР1"]), dict(lab=["а"*81, "ЛР1"]),
    dict(lab=[], maximum=[]), dict(maximum=["1"]), dict(maximum=["", "1"]),
    dict(maximum=["-1", "0"]), dict(maximum=["1.5", "0"]), dict(maximum=[str(2**63), "0"]),
    dict(plan_version=""), dict(plan_version="2-0"),
])
def test_invalid_edit_is_atomic(client, invalid):
    pid = db.create_plan("4516", "ОПД", labs(12))
    db.create_plan("4516", "Физика", labs(10))
    before = db.all_plans()
    response = client.post(f"/plans/{pid}/edit", data={**draft(pid), **invalid})
    assert response.status_code == 400 and 'role="alert"' in response.text
    assert db.all_plans() == before


def test_upper_limits_and_old_revision_after_reverting(client):
    pid = db.create_plan("4516", "ОПД", labs(12))
    url = f"/plans/{pid}/edit"
    old = draft(pid)
    maximum = str(db.SQLITE_MAX_INT)
    valid = dict(old, discipline="Д"*80, lab="Л"*80, maximum=maximum)
    assert client.post(url, data=valid).status_code == 200
    assert f'"maximum": "{maximum}"' in client.get("/").text
    db.update_plan(pid, draft(pid)["plan_version"], "ОПД", labs(12))
    assert client.post(url, data=old).status_code == 400
    assert db.get_plan(pid)["labs"] == labs(12)


@pytest.mark.parametrize("accepted", [True, False])
@pytest.mark.parametrize("legacy", [True, False])
def test_first_check_locks_edit_even_after_deletion(client, accepted, legacy):
    pid = db.create_plan("4516", "ОПД", labs(12))
    url = f"/plans/{pid}/edit"
    form = draft(pid)
    cid = submit(pid, accepted=accepted)
    if accepted:
        assert db.set_decision(cid, "Анна", "pass", 12)
    if legacy:
        with sqlite3.connect(db.DB_PATH) as con:
            con.execute("DROP TABLE plan_versions")
    before = db.get(cid), db.decisions(), exported(client, pid)
    assert client.get(url).status_code == 400
    assert client.post(url, data=form).status_code == 400
    with pytest.raises(db.PlanConflict):
        db.update_plan(pid, form["plan_version"], "Алгоритмы", labs(15))
    assert before == (db.get(cid), db.decisions(), exported(client, pid))
    assert db.delete(cid)
    assert "Изменить план" not in client.get(f"/plans/{pid}").text
    assert client.post(url, data=form).status_code == 400
    assert db.get_plan(pid)["labs"] == labs(12)


@pytest.mark.parametrize("discipline,maximum", [("ОПД", 15), ("Алгоритмы", 12)])
def test_stale_editor_upload_preview_and_link(client, discipline, maximum):
    pid = db.create_plan("4516", "ОПД", labs(12))
    form = draft(pid)
    data = dict(plan_id=pid, lab="ЛР1", plan_version=form["plan_version"])
    preview = client.post("/upload/preview", data=data, files=FILES).json()
    db.update_plan(pid, data["plan_version"], discipline, labs(maximum))
    assert client.post(f"/plans/{pid}/edit", data=form).status_code == 400
    assert client.get("/", params=data).status_code == 400
    stale = client.post("/upload/preview", data=data, files=FILES).json()
    assert not stale["students"] and "План изменился" in stale["errors"][0]
    assert client.post("/upload", data=data, files=FILES).status_code == 400
    del data["plan_version"]
    data["roster_version"] = preview["roster_version"]
    response = client.post("/upload", data=data, files=FILES)
    assert response.status_code == 400 and "План изменился" in response.text
    assert not db.all_checks() and not db.get_plan(pid)["students"]
    assert db.get_plan(pid)["labs"] == labs(maximum)
    assert db.get_plan(pid)["discipline"] == discipline


def test_direct_upload_rechecks_plan_during_analysis(client, monkeypatch):
    pid = db.create_plan("4516", "ОПД", labs(12))
    analyze = analyzer.analyze

    def concurrent_edit(*args, **kwargs):
        result = analyze(*args, **kwargs)
        db.update_plan(pid, draft(pid)["plan_version"], "ОПД", labs(15))
        return result

    monkeypatch.setattr(analyzer, "analyze", concurrent_edit)
    response = client.post("/upload", data=dict(plan_id=pid, lab="ЛР1"), files=FILES)
    assert response.status_code == 400 and "План изменился" in response.text
    assert not db.all_checks() and not db.get_plan(pid)["students"]
