"""Переходы между планами, фильтры, данные для сводки и полной выгрузки."""
import re
from urllib.parse import urlencode

import pytest

from antiplagiat import analytics, analyzer, db
from antiplagiat.app import student_anchor
from test_brs_dashboard import exported
from test_brs_storage import labs, submit
from test_stage2_attempt import NAME, save
from test_v03 import client, pack


def test_plan_links_and_statuses_follow_real_attempts(client):
    pid = db.create_plan("Г", "Д", labs(5, 0), [NAME, "Другой"])
    other = db.create_plan("Г", "<Другая>", labs(10))
    cid = save(pid, solo=True)
    failed = save(pid, solo=True, rejected=True)
    submit(other, student=NAME)
    html = client.get(f"/plans/{pid}").text
    assert f'<body data-plan="{pid}">' in html and f'value="{other}"' in html and "&lt;Другая&gt;" in html
    assert "second_source" not in html and "onerror=bad()" not in html
    assert f'/check/{cid}#{student_anchor(NAME)}' in html
    assert f'/check/{failed}/work?{urlencode(dict(student=NAME))}' in html
    assert 'data-filters="review missing' in html
    assert 'data-lab="0" data-status="review"' in html
    assert 'data-lab="1" data-status="absent"' in html
    assert html.count('class="segment ') == 10
    assert f'href="/plans/{pid}/export">Вся ведомость CSV' in html
    assert "Без баллов" in html and "С баллами 0" in html
    assert f'<body data-plan="{pid}">' in client.get(f"/check/{cid}").text


@pytest.mark.parametrize("token", ["a3" * 16, "//another.invalid", "0" * 33, "a" * 31 + "/", "?plan_id=2"])
def test_decision_returns_only_to_its_check(client, token):
    pid = db.create_plan("Г", "Д", labs(5))
    cid = save(pid, solo=True)
    data = dict(student=NAME, decision="pass", points="0", back=token)
    r = client.post(f"/check/{cid}/decision", data=data, follow_redirects=False)
    query = "?back=" + token if re.fullmatch("[a-f0-9]{32}", token) else ""
    assert r.headers["location"] == f"/check/{cid}{query}#{student_anchor(NAME)}"
    assert client.post(f"/check/{2**63}/decision", data=data).status_code == 404
    assert client.get(f"/check/{2**63}").status_code == 404
    assert client.get(f"/plans/{2**63}").status_code == 404
    assert client.post(f"/check/{cid}/decision", data=dict(data, student="Чужой")).status_code == 400
    assert exported(client, pid)[0]["ЛР1 (макс. 5)"] == "Зачтено · 0/5"


def test_compact_data_matches_full_summary_even_after_retake(client):
    pid = db.create_plan("Г", "Д", labs(8, 1))
    report = "Проверяем совпадение последовательности слов на двух независимых примерах отчётов."
    def upload(lab, *names):
        result = analyzer.analyze(pack([(s + "/r.txt", report) for s in names]))
        return db.save("отчёты.zip", dict(result, lab=lab, grading="brs", plan_id=pid))

    first = upload("ЛР1", "А", "Б")
    upload("ЛР2", "А", "Б")
    db.set_decision(first, "Б", "pass", 8)
    def compare():
        plan, scores = db.get_plan(pid), db.decisions()
        checks = db.summary_checks(pid)
        summary = analytics.plan_summary(plan, checks, scores)
        assert summary == analytics.plan_summary(plan, db.plan_checks(pid), scores)
        assert summary["flagged"] == 2 and summary["matched_students"] == 2
        page = client.get(f"/plans/{pid}").text
        assert report not in page and page.count('class="match"') == 2
        assert 'Код Нет сравнения' in page and 'class="hit">Текст 100 %' in page
        return checks
    assert report not in str(compare())
    upload("ЛР1", "Б")
    submit(pid, student="Б", accepted=False)
    checks = compare()
    assert report in str(checks[0]["works"][0])
    assert report not in str(checks[0]["works"][1]) and report not in str(checks[1])
    assert "разные загрузки" in client.get(f"/plans/{pid}").text
    assert exported(client, pid)[1]["Проверить"] == "ЛР1, ЛР2"


def test_empty_plan_can_be_populated(client):
    pid = db.create_plan("Г", "Д", labs(0, 0))
    html = client.get(f"/plans/{pid}").text
    assert "В группе пока нет студентов" in html and 'href="#roster"' in html
    assert 'id="plan-switch"' in html and "Загрузить работы" in html
    assert 'class="total done"' not in html and html.count('class="progress-row"') == 2
    assert not exported(client, pid)
