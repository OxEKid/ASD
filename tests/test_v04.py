import csv
import io
import re
from html import unescape
from pathlib import Path

from fastapi.testclient import TestClient

from antiplagiat import analyzer, db, loader, tokens
from antiplagiat.analytics import group_summary
from antiplagiat.app import app
from test_v03 import legacy_upload, pack


def test_student_layouts_and_empty_folders():
    cases = [
        ([("Петров/lab3/main.py", "pass")], ["Петров"]),
        ([("ЛР3/Иванов_lab.py", "pass"), ("ЛР3/Петров_lab.py", "pass")], ["Иванов", "Петров"]),
        ([("Петров/", ""), ("Иванов/ЛР3/lab.py", "pass")], ["Иванов", "Петров"]),
    ]
    for entries, expected in cases:
        assert [w.student for w in loader.load_zip(pack(entries))[0]] == expected


def test_preview_and_explicit_depth(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path/"db.sqlite")
    client = TestClient(app)
    files = {"archive": ("works.zip", pack([("Контейнер/Студент/main.py", "pass")]))}
    for depth, name in [(0, "Контейнер"), (1, "Студент")]:
        r = client.post("/upload/preview", files=files, data={"student_depth": depth})
        assert r.status_code == 200 and r.json()["students"] == [name]
    assert not db.all_checks()
    data = {"group": "4516", "lab": "ЛР3"}
    assert client.post("/upload", files=files, data=data, follow_redirects=False).status_code != 303
    r = client.post("/upload", files=files, data=dict(data, student_depth=1), follow_redirects=False)
    assert r.status_code == 303 and db.get(1)["works"][0]["student"] == "Студент"


def test_old_empty_mark_preserved_only_in_history():
    old = {"id": 3, "lab": "ЛР3", "pairs": [], "works": [
        {"student":"А", "files":[{"path":"lab.py","text":"  \n"}], "report_text":""}]}
    row, = group_summary([old], {(3, "А"): 5})["rows"]
    assert row["grade"] is None and row["rejected"] == 1
    assert row["cells"][0]["history"][0]["mark"] == 5


def test_current_pairs_across_attempts(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "DB_PATH", tmp_path/"db.sqlite")
    client = TestClient(app)
    code = "def twice(x):\n    return x * 2"
    def submit(students):
        url = legacy_upload("4516", "ЛР3", [(s+"/a.py",v) for s,v in students])
        return int(url.split("/")[-1])
    submit([(s, code) for s in ["А","Б","В","Г"]])
    def count():
        return group_summary(db.group_checks("4516"), db.marks())["flagged"]
    assert count() == 6
    submit([("А","pass")])
    assert count() == 3
    current = submit([("А",code)])
    assert count() == 6
    html = client.get("/groups", params={"group":"4516"}).text
    links = re.findall(r'href="(/groups/pair\?[^"]+)"',html)
    assert links and 'class="ln m"' in client.get(unescape(links[0])).text
    assert "/groups/pair?" in client.get(f"/check/{current}").text
    offline = client.get(f"/check/{current}/export").text
    assert offline.count('id="cross-match-') == 3 and 'class="ln m"' in offline
    assert 'href="/groups/pair?' not in offline
    rows = list(csv.DictReader(io.StringIO(client.get("/groups/export",params={"group":"4516"})
                            .content.decode("utf-8-sig")),delimiter=";"))
    assert all(r["Статус"] == "Разобрать совпадения" for r in rows)


def test_retake_templates_and_lab_boundaries():
    template = "Перечислите этапы работы с учебной программой"
    def check(cid, lab, files):
        return dict(analyzer.analyze(pack(files)), id=cid, group="4516", lab=lab)
    original = check(1, "ЛР3", [("А/a.txt",template),("_template/task.txt",template)])
    second = check(2, "ЛР3", [("Б/b.txt",template)])
    other_lab = check(3, "ЛР4", [("В/c.txt",template)])
    assert group_summary([original, second, other_lab], {})["flagged"] == 0
    no_template = check(4, "ЛР3", [("А/a.txt",template)])
    assert group_summary([original, second, other_lab, no_template], {})["flagged"] == 1


def test_token_score_reports_similarity_of_both_works():
    features = {i: {"code.py": {1}} for i in range(10)}
    subset = {i: features[i] for i in range(2)}
    score = tokens.compare_files(subset, features)
    assert 0 < score["similarity"] < 0.5 and score["lines_a"]


def test_opd_acceptance():
    base = Path(__file__).parent / "data/opd"
    labels = loader.read_labels((base/"labels.csv").read_text(encoding="utf-8-sig"))
    q = analyzer.analyze((base/"works.zip").read_bytes(), labels=labels)["quality"]
    assert sum(q[k] for k in ("tp","fn","fp","tn")) == 40
    assert q["precision"] >= 0.90 and q["recall"] >= 0.75


def test_ast_recognizes_equivalent_loop_spelling():
    a = "def step(n):\n while n > 0:\n  n -= 2\n return n"
    b = "def walk(x):\n while True:\n  if not (x > 0):\n   break\n  x = x - 2\n return x"
    pair, = analyzer.analyze(pack([("A/a.py",a),("B/b.py",b)]))["pairs"]
    assert pair["ast"] == 1
