"""Адресация решений и безопасный просмотр искусственных сдач на временной БД."""
import hashlib
from urllib.parse import urlencode

import pytest

from antiplagiat import db
from test_brs_storage import labs, submit
from test_v03 import client


NAME = 'Иван & "Плюс" + #?/%'
ANCHOR = "student-" + hashlib.sha256(NAME.encode()).hexdigest()


def materials(cid):
    return f"/check/{cid}/work?" + urlencode(dict(student=NAME))


def save(pid=None, *, rejected=False, solo=False):
    work = dict(student=NAME, files=[], report=None, report_text="", errors=[], accepted=not rejected)
    if rejected:
        work["errors"] = ["Пустой файл <b>тест.py</b>"]
    else:
        work.update(files=[dict(path="<i>main.py", lang="python", text="</code></pre><script>bad()</script>"),
                           dict(path="second.py", lang="python", text="second_source")],
                    report="отчёт.docx", report_text="Отчёт <img src=x onerror=bad()>")
    other = dict(student=NAME.lower(), report="другой.pdf", report_text="Чужой текст", files=[], errors=[])
    return db.save("работы.zip", dict(
        grading="brs" if pid else "quick", plan_id=pid, lab="ЛР1", seconds=0,
        works=[work] if solo else [other, work], pairs=[], n_files=(0 if rejected else 3) + int(not solo),
        config=dict(code_threshold=0.5, text_threshold=0.4), templates=dict(code_files=0, paragraphs=0),
    ))


@pytest.mark.parametrize("maximum", [0, 7])
def test_decision_returns_to_exact_student(client, maximum):
    pid = db.create_plan("Г", "Д", labs(maximum))
    cid = save(pid)
    page = client.get(f"/check/{cid}").text
    assert page.count(f'id="{ANCHOR}"') == 1
    assert page.count(f'href="{materials(cid)}"') == 2
    assert "0 баллов означает зачёт. Для пересдачи выберите" in page
    assert "second_source" not in page
    assert db.set_decision(cid, NAME.lower(), "pass", maximum)
    for action in ("pass", "fail", "reset"):
        data = dict(student=NAME, decision=action)
        if action == "pass":
            data["points"] = "0"
        response = client.post(f"/check/{cid}/decision", data=data, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == f"/check/{cid}#{ANCHOR}"
        assert db.decisions()[cid, NAME.lower()]["points"] == maximum
    assert (cid, NAME) not in db.decisions()


@pytest.mark.parametrize("quick", [True, False])
def test_materials_are_escaped_scoped_and_read_only(client, quick):
    pid = None if quick else db.create_plan("Г", "Д", labs(5))
    cid = save(pid)
    page = client.get(materials(cid))
    assert page.status_code == 200
    assert "Чужой текст" not in page.text and "другой.pdf" not in page.text
    assert "&lt;i&gt;main.py" in page.text and "second_source" in page.text
    assert "&lt;script&gt;bad()" in page.text and "<script>bad()" not in page.text
    assert "отчёт.docx" in page.text and "&lt;img src=x" in page.text and "<img src=x" not in page.text
    assert f'href="/check/{cid}#{ANCHOR}"' in page.text
    assert ("История попыток" in page.text) == (not quick)
    assert not db.decisions()
    assert client.get(f"/check/{cid}/work", params={"student": NAME.upper()}).status_code == 404
    assert "/work?" not in client.get(f"/check/{cid}/export").text
    assert db.delete(cid)
    assert client.get(materials(cid)).status_code == 404


def test_rejected_attempt_shows_cause_and_history_for_same_lab_only(client):
    pid = db.create_plan("Г", "Д", labs(5, 6))
    first = save(pid, solo=True)
    assert db.set_decision(first, NAME, "pass", 0)
    rejected = save(pid, solo=True, rejected=True)
    unrelated = [submit(pid, 2, NAME), submit(db.create_plan("Г", "Ф", labs(5)), student=NAME)]
    check = client.get(f"/check/{rejected}").text
    assert f'id="{ANCHOR}"' in check and f'href="/check/{first}#{ANCHOR}"' in check
    page = client.get(materials(rejected)).text
    assert "Пустой файл &lt;b&gt;тест.py&lt;/b&gt;" in page
    assert f'href="/plans/{pid}"' in page and f'href="{materials(first)}"' in page
    assert "Зачтено · 0/5" in page and page.count("Текущая попытка") == 1
    assert all(materials(cid) not in page for cid in unrelated)
    newest = save(pid, solo=True)
    old = client.get(materials(first)).text
    assert materials(rejected) in old and materials(newest) in old
    assert "second_source" in old and "отчёт.docx" in old
    assert "Не проверено" in old and "Зачтено · 0/5" in old
    assert f'href="/check/{first}#{ANCHOR}"' in old
