"""Регрессии v0.3 и проверки, перенесённые из модуля загрузки."""
import csv
import io
import json
import re
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path

import pymupdf
import pytest
from docx import Document
from fastapi.testclient import TestClient

from antiplagiat import analyzer, db, loader
from antiplagiat.app import app

ROOT = Path(__file__).resolve().parents[1]


def pack(entries):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as z:
        for path, content in entries:
            z.writestr(path, content)
    return data.getvalue()


def docx(text):
    stream = io.BytesIO()
    doc = Document()
    doc.add_paragraph(text)
    doc.save(stream)
    return stream.getvalue()


def pdf(text=None):
    with pymupdf.open() as doc:
        page = doc.new_page()
        if text:
            page.insert_text((30, 30), text)
        return doc.tobytes()


@pytest.mark.parametrize("entries,expected", [
    ([("A/main.py", "x=1"), ("A/report.txt", "valid report")], ["A"]),
    ([("Wrapper/A/main.py", "pass"), ("Wrapper/B/main.py", "pass")], ["A", "B"]),
    ([("Wrapper/A/main.py", "pass")], ["A"]),
    ([("A/src/main.py", "pass")], ["A"]),
    ([("Иванов_lab.py", "pass"), ("Петров_lab.py", "pass")], ["Иванов", "Петров"]),
    ([("./Петров/main.py", "pass")], ["Петров"]),
    ([("Петров/путь?.py", "pass")], ["Петров"]),
    ([("Студент/", "")], ["Студент"]),
    ([("Петров.zip", pack([("lab.py", "pass")]))], ["Петров"]),
])
def test_archive_layout(entries, expected):
    works, _, _, _ = loader.load_zip(pack(entries))
    assert [work.student for work in works] == expected


def test_cp866_zip_name_and_cp1251_code():
    name = "Петров/lab.py"
    payload = pack([("A" * len(name), "print('текст')".encode("cp1251"))])
    payload = payload.replace(("A" * len(name)).encode(), name.encode("cp866"))
    work, = analyzer.analyze(payload)["works"]
    assert work["student"] == "Петров"
    assert work["files"][0]["text"] == "print('текст')"


def test_rejections_and_duplicate_paths():
    payload = pack([
        ("A/a.py", "pass"), ("A.zip", pack([("a.py", "x=1"), ("../../escape.py", "pass")])),
        ("B/unsupported.xls", "bad"), ("B/empty.py", ""), ("B/bad.pdf", "bad"),
        ("B/__init__.py", "skip"), ("C.zip", "bad"),
    ])
    result = analyzer.analyze(payload)
    a, b, c = result["works"]
    assert len(a["files"]) == 2 and a["accepted"]
    assert len(b["errors"]) >= 4 and not b["accepted"] and not c["accepted"]
    assert b["report_status"] == "Текст не извлечён"
    assert any("недопустимый путь" in error for error in a["errors"])
    assert result["n_files"] == 2


def test_shared_nested_budget(monkeypatch):
    monkeypatch.setattr(loader, "MAX_FILES", 2)
    result = analyzer.analyze(pack([("A.zip", pack([("1.py", "x"), ("2.py", "y")]))]))
    assert not result["works"] and "лимит" in result["log"][0]


def test_nested_size_budget(monkeypatch):
    monkeypatch.setattr(loader, "MAX_UNPACKED", 1000)
    result = analyzer.analyze(pack([("A.zip", pack([("1.py", "print(1)\n" * 1000)]))]))
    assert not result["works"] and "лимит" in result["log"][0]


@pytest.mark.parametrize("key,value", [
    ("threshold_code", 101), ("threshold_text", -1), ("k", 0), ("window", True),
    ("shingle_size", 0), ("ignore", "src"), ("max_file_size_mb", 0), ("unknown", 1),
])
def test_invalid_config(key, value):
    with pytest.raises(ValueError):
        loader.configuration({key: value})


def test_config_position_and_donor_scale():
    config = ("config.json", json.dumps({"ignore": ["skip"], "threshold_code": 70, "shingle_size": 5}))
    source = [("A/a.py", "x=1"), ("A/skip/b.py", "x=2")]
    first = analyzer.analyze(pack([config, *source]))
    last = analyzer.analyze(pack([*source, config]))
    assert first["config"] == last["config"]
    assert first["config"]["code_threshold"] == .7 and first["config"]["shingle"] == 5
    assert first["works"] == last["works"] and first["n_files"] == 1


def test_file_size_and_no_input():
    result = analyzer.analyze(pack([("A/main.py", "x = 1\n" * 100),
                                   ("config.json", '{"max_file_size_mb":0.0001}')]))
    assert not result["works"][0]["accepted"]
    assert "размера" in result["log"][0]
    assert analyzer.analyze(b"not zip")["n_files"] == 0


def test_multifile_order_and_missing_score():
    files = [("a.py", "x=1"), ("b.py", "import math"), ("c.py", "print(x)"), ("d.py", "pass")]
    entries = [("A/" + name, content) for name, content in files]
    entries += [("B/" + name, content) for name, content in reversed(files)]
    entries.extend([("C/a.py", "return"), ("D/report.txt", "report words")])
    result = analyzer.analyze(pack(entries))
    ab, ac, ad = (next(p for p in result["pairs"] if (p["a"], p["b"]) == key)
                  for key in [("A", "B"), ("A", "C"), ("A", "D")])
    assert len(result["pairs"]) == 6 and all(p["a"] < p["b"] for p in result["pairs"])
    assert ab["code"] == 1 and len(ab["details"]["lines_b"]) == 4
    assert ac["code"] == 0 and ad["code_total"] is None


def test_majority_is_not_a_template():
    shared = "Один и тот же оригинальный абзац с выводами"
    base = [("A/a.txt", shared), ("B/b.txt", shared)]
    for entries in (base, base + [("C/c.txt", "Другой текст отчёта с результатами измерения")]):
        result = analyzer.analyze(pack(entries))
        ab = next(p for p in result["pairs"] if (p["a"], p["b"]) == ("A", "B"))
        assert ab["text"] == 1 and ab["details"]["report_spans"] == [[[0, len(shared)]], [[0, len(shared)]]]
    result = analyzer.analyze(pack(base + [("_template/t.txt", shared)]))
    assert result["pairs"][0]["text"] is None


def test_report_formats_and_valid_duplicate_selection():
    good = "The method uses enough words to compare reports accurately"
    entries = [("A/a.docx", b"bad"), ("A/z.docx", docx(good)),
               ("B/text.pdf", pdf(good)), ("C/blank.pdf", pdf()), ("D/main.py", "pass")]
    for order in (entries, entries[::-1]):
        result = analyzer.analyze(pack(order))
        a, b, c, d = result["works"]
        assert a["report"] == "z.docx" and a["report_status"] == b["report_status"] == "Принят"
        assert c["report_status"] == "Текст не извлечён" and not c["accepted"]
        assert d["report_status"] == "Отчёт отсутствует"
        assert result["pairs"][0]["text"] == 1


def test_short_txt_and_code_with_damaged_txt():
    short, mixed = analyzer.analyze(pack([
        ("Аня/отчёт.txt", "Да"),
        ("Иван/main.py", "x = 1"),
        ("Иван/отчёт.txt", b"text\0more"),
    ]))["works"]
    assert short["accepted"] and short["report_text"] == "Да"
    assert mixed["accepted"] and mixed["files"][0]["path"] == "main.py"
    assert not mixed["report"] and mixed["report_status"] == "Текст не извлечён"
    assert any("нулевой байт" in error for error in mixed["errors"])


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "test.db")
    return TestClient(app)


@pytest.mark.parametrize("labels", [
    "pair_id,label\nАнна-Иван,1",
    "first,second,label\nАнна,Иван,1",
    'pair_id,expected\nАнна-Иван,1\n"незакрытое поле',
])
def test_invalid_embedded_labels_do_not_interrupt_comparison(client, labels):
    source = "def twice(x): return x*2"
    files = {"archive": ("works.zip", pack([("Анна/main.py", source), ("Иван/main.py", source),
                                           ("labels.csv", labels)]))}
    preview = client.post("/upload/preview", files=files)
    assert preview.status_code == 200 and preview.json()["accepted"] == 2
    warning, = preview.json()["errors"]
    assert "labels.csv" in warning
    if not labels.startswith("pair_id,expected"):
        assert "pair_id,expected" in warning and "student_a,student_b,label" in warning
    assert client.post("/upload", files=files, follow_redirects=False).status_code == 303
    result = db.get(1)
    assert result["log"] == [warning] and result["quality"] is None
    pair, = result["pairs"]
    assert pair["code_total"] == 1 and "label" not in pair


def test_labels_by_column_name():
    assert loader.read_labels("label,student_b,student_a\n1,Иван,Анна") == {"Анна|Иван": True}
    assert loader.read_labels("scenario,expected,pair_id,task\nтест,0,Иван-Анна,1") == {"Анна|Иван": False}


def legacy_upload(group, lab, entries):
    """Архивная проверка до БРС. Новых проверок такого типа в интерфейсе нет."""
    result = analyzer.analyze(pack(entries))
    result.update(group=group, lab=lab)
    return "/check/" + str(db.save("works.zip", result))


def upload(client, group, lab, entries):
    data = {}
    if group:
        plan = next((p for p in db.all_plans() if p["group"] == group), None)
        pid = plan["id"] if plan else db.create_plan(group, "Программирование", [dict(name=lab, maximum=5)])
        data.update(plan_id=pid, lab=lab)
    response = client.post("/upload", data=data,
                           files={"archive": ("works.zip", pack(entries))}, follow_redirects=False)
    assert response.status_code == 303, response.text
    return response.headers["location"]


def mark(client, url, student, score, status=303):
    response = client.post(url + "/mark", data={"student": student, "mark": score}, follow_redirects=False)
    assert response.status_code == status


def grades(client, group):
    data = client.get("/groups/export", params={"group": group})
    assert data.status_code == 200 and data.content.startswith(b"\xef\xbb\xbf")
    return {r["Студент"]: r for r in csv.DictReader(io.StringIO(data.content.decode("utf-8-sig")), delimiter=";")}


def record_points(client, url, student, score):
    response = client.post(url + "/decision", data=dict(student=student, decision="pass", points=score),
                           follow_redirects=False)
    assert response.status_code == 303


def plan_rows(client, pid):
    data = client.get(f"/plans/{pid}/export")
    assert data.status_code == 200 and data.content.startswith(b"\xef\xbb\xbf")
    return {r["Студент"]: r for r in csv.DictReader(io.StringIO(data.content.decode("utf-8-sig")), delimiter=";")}


def test_groups_resubmissions_grading_and_csv(client):
    first = legacy_upload("4516", "ЛР3", [("Петров/lab.py", "x=1"), ("Иванова/lab.py", "pass")])
    other = legacy_upload("4517", "ЛР3", [("Петров/lab.py", "return")])
    mark(client, first, "Петров", 2)
    mark(client, first, "Иванова", 4)
    mark(client, other, "Петров", 3)
    second = legacy_upload("4516", "ЛР3", [("Петров/lab.py", "x=2")])
    assert grades(client, "4516")["Петров"]["Рекомендация"] == ""
    assert grades(client, "4516")["Иванова"]["Рекомендация"] == "4"
    mark(client, second, "Петров", 5)
    assert grades(client, "4516")["Петров"]["Рекомендация"] == "5"
    rejected = legacy_upload("4516", "ЛР3", [("Петров/lab.py", ""), ("Смирнов/report.pdf", "bad")])
    mark(client, rejected, "Петров", 2, status=400)
    assert "полностью отклонена" in client.get(rejected).text
    assert grades(client, "4516")["Петров"]["Рекомендация"] == "5"
    assert grades(client, "4516")["Смирнов"]["Рекомендация"] == ""
    lab4 = legacy_upload("4516", "ЛР4", [("Петров/lab.py", "x=3")])
    mark(client, lab4, "Петров", 4)
    rows = grades(client, "4516")
    assert rows["Петров"]["Рекомендация"] == "5"
    assert rows["Петров"]["Оценено"] == rows["Петров"]["Работ в группе"] == "2"
    assert rows["Иванова"]["Статус"] == "Уточнить отсутствующие сдачи"
    assert grades(client, "4517")["Петров"]["Рекомендация"] == "3"
    assert db.marks()[(int(first.rsplit("/", 1)[1]), "Петров")] == 2
    web = client.get("/groups", params={"group": "4516"}).text
    assert "ЛР4" in web and "Сдача отклонена" in web and "Готово к выставлению" in web


def test_binary_txt_retake_preserves_grade_and_match(client):
    code = "def twice(x):\n    return x * 2"
    first = legacy_upload("4516", "ЛР3", [("Аня/main.py", code), ("Иван/main.py", code)])
    mark(client, first, "Иван", 5)
    before = grades(client, "4516")
    assert before["Иван"]["Рекомендация"] == "5"
    assert before["Аня"]["Работ с совпадениями без оценки"] == "1"

    rejected = legacy_upload("4516", "ЛР3", [("Иван/отчёт.txt", bytes(128))])
    assert "нулевой байт" in client.get(rejected).text
    mark(client, rejected, "Иван", 2, status=400)
    assert grades(client, "4516") == before


def test_stale_forms_cannot_change_another_check(client):
    entries = [("Петров/lab.py", "x=1")]
    old = legacy_upload("4516", "ЛР3", entries)
    mark(client, old, "Петров", 4)
    assert client.post(old + "/delete", follow_redirects=False).status_code == 303
    assert not db.marks()
    current = legacy_upload("4516", "ЛР4", entries)
    assert current != old
    assert client.get(old).status_code == 404
    mark(client, current, "Петров", 5)
    cid = int(current.rsplit("/", 1)[1])
    for action, data in [
        ("mark", {"student": "Петров", "mark": "2"}),
        ("mark", {"student": "Петров", "mark": ""}),
        ("group", {"group": "4517"}),
        ("lab", {"lab": "ЛР5"}),
        ("delete", {}),
    ]:
        response = client.post(old + "/" + action, data=data, follow_redirects=False)
        assert response.status_code == 404
        assert "Проверка не найдена" in response.text and 'href="/"' in response.text
        assert db.marks() == {(cid, "Петров"): 5}
        assert db.get(cid)["group"] == "4516" and db.get(cid)["lab"] == "ЛР4"
    mark(client, current, "Петров", "")
    assert not db.marks()
    for key, value in [("group", "4517"), ("lab", "ЛР5")]:
        response = client.post(current + "/" + key, data={key: value}, follow_redirects=False)
        assert response.status_code == 303 and db.get(cid)[key] == value
    assert client.post(current + "/delete", follow_redirects=False).status_code == 303
    assert not db.all_checks()


@pytest.mark.parametrize("score", ["", "5"])
def test_check_deleted_during_grading(client, monkeypatch, score):
    url = legacy_upload("4516", "ЛР3", [("Петров/lab.py", "x=1")])
    original = db.set_mark

    def delete_before_save(cid, student, value):
        db.delete(cid)
        return original(cid, student, value)

    monkeypatch.setattr(db, "set_mark", delete_before_save)
    mark(client, url, "Петров", score, status=404)
    assert not db.marks()


@pytest.mark.parametrize("mark_key", [None, "INTEGER", "INTEGER REFERENCES checks(id)"])
def test_legacy_sqlite_migration(tmp_path, monkeypatch, mark_key):
    path = tmp_path / "v02.db"
    monkeypatch.setattr(db, "DB_PATH", path)
    result = analyzer.analyze(pack([("А/a.py", "x=1")]))
    result["group"] = "4516"
    for work in result["works"]:
        work.pop("accepted")
    with sqlite3.connect(path) as con:
        con.execute("CREATE TABLE checks(id INTEGER PRIMARY KEY,name TEXT,created TEXT,n_works INT,seconds REAL,result TEXT)")
        con.execute("INSERT INTO checks VALUES (7,'old.zip','old date',1,0,?)", (json.dumps(result),))
        if mark_key:
            con.execute(f"CREATE TABLE marks(check_id {mark_key},student TEXT,mark INTEGER, PRIMARY KEY(check_id, student))")
            con.execute("INSERT INTO marks VALUES (7,'А',4)")
    test_client = TestClient(app)
    assert "Без лабораторной" in test_client.get("/groups").text
    response = test_client.post("/check/7/lab", data={"lab": "ЛР3"}, follow_redirects=False)
    assert response.status_code == 303
    for _ in range(2):
        assert db.get(7)["lab"] == "ЛР3" and db.get(7)["name"] == "old.zip"
        assert grades(test_client, "4516")["А"]["Рекомендация"] == ("4" if mark_key else "")
    db.delete(7)
    assert not db.marks()
    first = db.save("new.zip", result)
    second = db.save("next.zip", result)
    assert 7 < first < second
    db.delete(second)
    db.delete(first)
    assert db.save("final.zip", result) > second


def test_reports_long_highlights_and_full_export(client):
    shared = "Отдельный длинный совпавший вывод о результатах вычислений"
    prefix = "до " * 8000 + "\n"
    url = upload(client, "4516", "ЛР3", [
        ("A/a.py", "x=1"), ("A/a.txt", prefix + shared),
        ("B/b.py", "x=1"), ("B/b.txt", ("нет " * 6000) + "\n" + shared),
        ("C/c.py", "pass"),
    ])
    page = client.get(url + "/pair", params={"a": "A", "b": "B"}).text
    assert page.count("<mark>") >= 2 and page.count(shared) >= 2
    assert "Фрагмент далее по тексту" in page and 'class="ln m"' in page
    assert "Отчёты по студентам" in client.get(url + "/reports").text
    offline = client.get(url + "/export").text
    anchors = re.findall(r'id="(pair-[a-f0-9]+)"', offline)
    assert len(anchors) == 3 and all(f'href="#{a}"' in offline for a in anchors)
    assert 'href="/check/' not in offline and offline.count("<mark>") >= 2


def test_cli_and_http_agree(client, tmp_path):
    entries = [("A/a.py", "pass"), ("B/b.py", "pass"), ("config.json", '{"threshold_code":70}')]
    url = upload(client, "4516", "ЛР3", entries)
    archive, html = tmp_path / "input.zip", tmp_path / "check.html"
    archive.write_bytes(pack(entries))
    command = [sys.executable, "-X", "utf8", "-m", "antiplagiat", "check", str(archive),
               "--group", "4516", "--lab", "ЛР3", "--no-save", "-o", str(html)]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, encoding="utf-8")
    assert result.returncode == 0 and "70 %" in html.read_text(encoding="utf-8")
    assert db.get(int(url.rsplit("/", 1)[1]))["pairs"][0]["code"] == 1
    assert "100 %" in html.read_text(encoding="utf-8")
    archive.write_bytes(pack([("A/a.py", "")]))
    assert subprocess.run(command, cwd=ROOT, capture_output=True).returncode == 2
