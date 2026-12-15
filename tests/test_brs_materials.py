"""Сомнительные файлы в ведомости. Все материалы искусственные."""
import json

import pytest

from antiplagiat import db
from test_brs_submission import CODE, LAB, REVERSED, STUDENT, plan, send
from test_v03 import client, pack, plan_rows, record_points


@pytest.mark.parametrize("zipped", [False, True])
@pytest.mark.parametrize("raw,fragment", [
    (b"\xff" * 4, "яяяя"),
    (b"\xfe\xff" * 8, "юя" * 8),
    (b"\xfe\xf0\xf8\xfa" * 4, "юршъ" * 4),
])
def test_unconfirmed_retake_preserves_grade_pair_and_csv(client, zipped, raw, fragment):
    pid = plan()
    assert send(client, pid, STUDENT, "Юля").status_code == 303
    record_points(client, "/check/1", STUDENT, 12)
    before = plan_rows(client, pid)
    assert before[STUDENT]["Баллы"] == "12 из 12"
    name = REVERSED if zipped else STUDENT
    files = {"archive": ("a.zip", pack([(name + "/a.txt", raw)])) if zipped else (name + ".txt", raw)}
    form = dict(plan_id=pid, lab=LAB)
    preview = client.post("/upload/preview", files=files, data=form).json()
    warning, = preview["warnings"]
    assert preview["accepted"] == 0 and fragment in warning["excerpt"] and not warning["confirmed"]
    if zipped:
        form.update(match=json.dumps([name, STUDENT]), roster_version=preview["roster_version"])
    rejected = client.post("/upload", files=files, data=form)
    assert "Ошибка загрузки" in rejected.text and "пропущен без подтверждения" in rejected.text
    work, = db.get(2)["works"]
    assert not work["accepted"] and work["student"] == STUDENT
    assert plan_rows(client, pid) == before and "/check/1/pair?" in client.get(f"/plans/{pid}").text
    form.update(confirmed_file=warning["token"])
    approved = client.post("/upload/preview", files=files, data=form).json()
    assert approved["accepted"] == 1 and approved["warnings"][0]["confirmed"]
    assert client.post("/upload", files=files, data=form, follow_redirects=False).status_code == 303
    work, = db.get(3)["works"]
    assert work["accepted"] and work["student"] == STUDENT and work["report_text"] == fragment
    assert plan_rows(client, pid)[STUDENT]["Проверить"] == LAB and db.decisions()[1, STUDENT]["points"] == 12


@pytest.mark.parametrize("text", ["да", "юяюя", "юяюяюяюя\nСодержательный отчёт", "Введение\n" + "=-" * 30])
def test_short_or_partially_repetitive_text_does_not_need_confirmation(client, text):
    form = dict(plan_id=plan(), lab=LAB)
    files = {"archive": ("Анна.txt", text.encode("cp1251"))}
    preview = client.post("/upload/preview", files=files, data=form).json()
    assert preview["accepted"] == 1 and not preview["warnings"]
    assert client.post("/upload", files=files, data=form, follow_redirects=False).status_code == 303
    assert db.get(1)["works"][0]["report_text"] == text


def test_confirmation_requires_same_file_plan_student_and_full_text(client):
    pid = plan()
    other = plan("Другая")
    text = b"x" * 200 + b"\x01"

    def files(path="Аня/a.txt", raw=text):
        return {"archive": ("a.zip", pack([(path, raw)]))}

    preview = client.post("/upload/preview", data=dict(plan_id=pid), files=files()).json()
    warning, = preview["warnings"]
    for target, changed in [(pid, files(raw=text + b"y")), (pid, files("Аня/b.txt")),
                            (pid, files("Оля/a.txt")), (other, files()), (pid, files(raw=b"OK"))]:
        form = dict(plan_id=target, lab=LAB, confirmed_file=warning["token"])
        assert client.post("/upload", data=form, files=changed).status_code == 400
    assert not db.all_checks()


def test_suspect_files_do_not_hide_good_parts_of_one_zip(client):
    form = dict(plan_id=plan(), lab=LAB)
    entries = [("Аня/a.txt", "ф ф ф ф"), ("Аня/z.txt", "Да".encode("cp1251")),
               ("Оля/a.txt", b"\xff" * 4), ("Оля/main.py", CODE),
               ("Юля/a.py", "�"), ("Юля/a.txt", "Я"),
               ("Иван/a.txt", b"x\0y"), ("Иван/a.docx", b"bad"), ("Иван/a.pdf", b"bad")]
    files = {"archive": ("a.zip", pack(entries))}
    preview = client.post("/upload/preview", files=files, data=form).json()
    assert preview["accepted"] == 3 and preview["reports"] == 2 and preview["sources"] == 1
    assert {w["student"] for w in preview["warnings"]} == {"Аня", "Оля", "Юля"}
    assert preview["items"][0]["excerpt"] == "Да"
    assert client.post("/upload", files=files, data=form, follow_redirects=False).status_code == 303
    anna, ivan, olga, julia = db.get(1)["works"]
    assert anna["report"] == "z.txt" and anna["report_text"] == "Да"
    assert not ivan["accepted"] and len(ivan["errors"]) == 3
    assert not olga["report"] and olga["files"][0]["path"] == "main.py"
    assert julia["report_text"] == "Я" and not julia["files"]


def test_quick_check_keeps_existing_decoding(client):
    files = {"archive": ("Аня.txt", b"\xff" * 4)}
    preview = client.post("/upload/preview", files=files).json()
    assert preview["accepted"] == 1 and not preview["warnings"]
    assert client.post("/upload", files=files, follow_redirects=False).status_code == 303
    assert db.get(1)["works"][0]["report_text"] == "яяяя"
