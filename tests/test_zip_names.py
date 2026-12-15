"""Как имена файлов и папок связаны со студентами и их пересдачами."""
import json

import pytest

from antiplagiat import db, loader
from antiplagiat.app import student_anchor
from test_v03 import client, pack, pdf, plan_rows, record_points


@pytest.mark.parametrize("folder", [None, "", "Работы/"])
@pytest.mark.parametrize("students,ext", [
    (["Лира_Анна", "Лира_Иван"], "py"),
    (["АСД_ЛР6_Орлов_4516", "АСД_ЛР6_Соколов_4516"], "pdf"),
])
def test_full_student_names_from_preview_to_retake(client, folder, students, ext):
    pid = db.create_plan("4516", "Алгоритмы", [dict(name="ЛР6", maximum=5)])
    content = (pdf("Results of a practical assignment with several examples") if ext == "pdf"
               else b"def area(width, height):\n    return width * height")

    def submit(names):
        entries = [(f"{student}.{ext}", content) for student in names]
        if folder is not None:
            entries = [("works.zip", pack([(folder + name, raw) for name, raw in entries]))]
        files = [("archive", entry) for entry in entries]
        preview = client.post("/upload/preview", files=files, data={"plan_id": pid}).json()
        assert preview["students"] == names and preview["accepted"] == len(names)
        assert not preview["errors"] and not preview["ambiguous"]
        response = client.post("/upload", files=files, data={"plan_id": pid, "lab": "ЛР6"},
                               follow_redirects=False)
        assert response.status_code == 303
        return response.headers["location"]

    first = submit(students)
    result = db.get(1)
    assert [w["student"] for w in result["works"]] == students and not result["log"]
    pair, = result["pairs"]
    assert [pair["a"], pair["b"]] == students
    assert pair["text" if ext == "pdf" else "code_total"] == 1
    assert list(plan_rows(client, pid)) == students
    record_points(client, first, students[0], 5)
    record_points(client, first, students[1], 4)
    submit(students[:1])
    rows = plan_rows(client, pid)
    assert list(rows) == students
    assert rows[students[0]]["ЛР6 (макс. 5)"] == "Не проверено"
    assert rows[students[1]]["ЛР6 (макс. 5)"] == "Зачтено · 4/5"


def test_legacy_suffixes_group_files_and_warn_once(client):
    entries = [("Иванов_main.py", "pass"), ("Иванов_report.txt", "valid report"),
               ("Иванов_utils.py", "pass"), ("Иванов_lab.py", "pass"),
               ("Sidorov_lab3.cpp", "int x;"), ("Лира_Анна_ЛР6.py", "pass"),
               ("Лира_Анна_отчёт.txt", "second report")]
    files = {"archive": ("works.zip", pack(entries))}
    preview = client.post("/upload/preview", files=files).json()
    assert preview["students"] == ["Sidorov", "Иванов", "Лира_Анна"]
    assert preview["accepted"] == 3 and preview["sources"] == 5 and preview["reports"] == 2
    assert preview["items"][1]["files"] == ["Иванов_lab.py", "Иванов_main.py", "Иванов_utils.py"]
    assert preview["items"][1]["report"] == "Иванов_report.txt"
    warning, = preview["errors"]
    assert "_main" in warning and "папк" in warning
    assert client.post("/upload", files=files, follow_redirects=False).status_code == 303
    assert db.get(1)["log"] == [warning]
    for path, raw in entries:
        work, = loader.load_zip(pack([(path, raw)]))[0]
        assert work.student == path.rsplit("_", 1)[0]


def test_only_flat_files_lose_reserved_suffixes():
    data = pack([("Иванов_ЛР.py", "pass"), ("Иванов_ЛР.txt", "valid report"),
                 ("Иванов_А.Б.py", "pass"), ("Лира_Анна.zip", pack([("X_main.py", "pass")])),
                 ("Лира_main/Иванов_report.txt", "second report")])
    works, _, log, _ = loader.load_zip(data)
    assert not log
    assert [w.student for w in works] == ["Иванов_А.Б", "Иванов_ЛР", "Лира_main", "Лира_Анна"]
    assert works[1].code and works[1].report_name == "Иванов_ЛР.txt"


@pytest.mark.parametrize("ext", ["py", "txt"])
def test_unknown_folder_requires_depth_for_distinct_flat_names(ext):
    data = pack([("Архив/Лира_Анна.py", "pass"), (f"Архив/Лира_Иван.{ext}", "pass")])
    assert loader.read_submission(data)[-1]["ambiguous"]
    assert [w.student for w in loader.read_submission(data, 1)[0]] == ["Лира_Анна", "Лира_Иван"]
    assert [w.student for w in loader.read_submission(data, 0)[0]] == ["Архив"]


def test_wrapped_retake_without_report_keeps_the_same_name():
    code = ("Работы/Иванов.py", "pass")
    for files in [[code, ("Работы/Иванов_report.txt", "valid report")], [code]]:
        work, = loader.load_zip(pack(files))[0]
        assert work.student == "Иванов" and work.code[0].path == "Иванов.py"


@pytest.mark.parametrize("folder,entries,depth,students", [
    ("4516", [("Анна.py", "def twice(x): return x*2"), ("Борис.py", "def twice(x): return x*2")],
     1, ["Анна", "Борис"]),
    ("Борис", [("main.py", "pass"), ("config.json", '{"threshold_code":70}')], 0, ["Борис"]),
    ("Борис", [("main.py", "pass"), ("utils.py", "pass")], None, ["Борис"]),
])
def test_zip_depth_from_preview_to_gradebook(client, folder, entries, depth, students):
    files = {"archive": ("works.zip", pack([(f"{folder}/{name}", raw) for name, raw in entries]))}
    pid = db.create_plan("4516", "Алгоритмы", [dict(name="ЛР3", maximum=5)])
    form = {"plan_id": pid, "lab": "ЛР3"}
    preview = client.post("/upload/preview", files=files).json()
    assert preview["students"] == [folder] and preview["depth"] == 0
    if depth is not None:
        assert preview["ambiguous"]
        response = client.post("/upload", files=files, data=form, follow_redirects=False)
        assert "Уточните уровень папок" in response.text and not db.all_checks()
        form["student_depth"] = depth
        preview = client.post("/upload/preview", files=files, data=form).json()
    assert not preview["ambiguous"] and preview["students"] == students
    assert preview["accepted"] == len(students) and preview["code_threshold"] == .5
    assert client.post("/upload", files=files, data=form, follow_redirects=False).status_code == 303
    result = db.get(1)
    assert [w["student"] for w in result["works"]] == list(plan_rows(client, pid)) == students
    assert result["n_files"] == preview["sources"] == sum(name.endswith(".py") for name, _ in entries)
    if len(students) == 2:
        pair, = result["pairs"]
        assert [pair["a"], pair["b"]] == students and pair["code_total"] == 1
    else:
        assert not result["pairs"]


def test_config_in_common_folder_applies_only_at_its_level():
    entries = [("config.json", '{"threshold_code":70}'), ("А/main.py", "pass")]
    for folder, depth in [("Работы", None), ("Архив", 1)]:
        data = pack([(f"{folder}/{name}", raw) for name, raw in entries])
        works, cfg, log, _, layout = loader.read_submission(data, depth)
        assert not log and not layout["ambiguous"] and layout["depth"] == 1
        assert cfg["code_threshold"] == .7 and [w.student for w in works] == ["А"]


@pytest.mark.parametrize("folder", [None, "", "Работы/"])
def test_choose_authors_before_retake(client, folder):
    student = "Иванов_Сергей"
    pid = db.create_plan("4516", "Алгоритмы", [dict(name="ЛР1", maximum=12)], [student])
    data = dict(plan_id=pid, lab="ЛР1")
    response = client.post("/upload", files={"archive": (student + ".py", "pass")}, data=data,
                           follow_redirects=False)
    record_points(client, response.headers["location"], student, 12)
    entries = [(student + "_main.py", "pass"), (student + "_report.txt", "valid report")]
    if folder is not None:
        entries = [("works.zip", pack([(folder + name, raw) for name, raw in entries]))]
    files = [("archive", item) for item in entries]

    def preview(**params):
        return client.post("/upload/preview", files=files, data=dict(data, **params)).json()

    first = preview()
    assert first["suffixes"] == ["_main", "_report"] and first["students"] == [student]
    for mode in [{}, dict(name_mode="unknown"), dict(roster_version=first["roster_version"])]:
        assert client.post("/upload", files=files, data=dict(data, **mode), follow_redirects=False).status_code >= 400
    assert len(db.all_checks()) == 1 and plan_rows(client, pid)[student]["Баллы"] == "12 из 12"
    full = preview(name_mode="full")
    assert full["students"] == [student + "_main", student + "_report"] and not full["errors"]
    grouped = preview(name_mode="group")
    assert grouped == first and not grouped["items"][0]["suggestions"]
    form = dict(data, name_mode="group", roster_version=grouped["roster_version"])
    stale = json.dumps([full["students"][0], student])
    assert client.post("/upload", files=files, data=dict(form, match=stale)).status_code == 400
    assert client.post("/upload", files=files, data=form, follow_redirects=False).status_code == 303
    result = db.get(2)
    work, = result["works"]
    item, = grouped["items"]
    assert work["student"] == item["student"] == student and not result["pairs"]
    assert work["report"] == item["report"] == student + "_report.txt"
    assert [f["path"] for f in work["files"]] == item["files"] == [student + "_main.py"]
    rows = plan_rows(client, pid)
    assert list(rows) == [student] and rows[student]["Проверить"] == "ЛР1"
    page = client.get(f"/plans/{pid}").text
    assert "Попытки · 2" in page and "Зачтено 12/12" in page and f"/check/2#{student_anchor(student)}" in page


@pytest.mark.parametrize("zip_file", [False, True])
def test_preserve_distinct_students_and_reports(client, zip_file):
    names = ["_Аня", "Иванов_01_main", "Иванов_01_report", "Иванов_02_report"]
    entries = [(name + ".txt", name) for name in names]
    files = {"archive": ("works.zip", pack(entries))} if zip_file else [("archive", item) for item in entries]
    pid = db.create_plan("4516", "Алгоритмы", [dict(name="ЛР1", maximum=12)], names)
    data = dict(plan_id=pid, lab="ЛР1", name_mode="full")
    preview = client.post("/upload/preview", files=files, data=data).json()
    assert preview["students"] == names and preview["reports"] == len(names)
    data.update(roster_version=preview["roster_version"])
    assert client.post("/upload", files=files, data=data, follow_redirects=False).status_code == 303
    assert [w["report_text"] for w in db.get(1)["works"]] == list(plan_rows(client, pid)) == names


def test_suffix_mode_keeps_folders_nested_archives_and_templates(client):
    entries = [("Анна/main.py", "pass"), ("Анна_main.py", "pass"),
               ("Борис.zip", pack([("X_report.txt", "inside")])), ("Борис_report.txt", "outside"),
               ("_template/A_main.py", "pass"), ("_template.txt", "reserved"), ("_main.py", "pass")]
    files = {"archive": ("works.zip", pack(entries))}
    data = dict(name_mode="full")
    assert client.post("/upload", files=files, data=data, follow_redirects=False).status_code == 303
    result = db.get(1)
    assert [w["student"] for w in result["works"]] == ["Анна", "Анна_main", "Борис", "Борис_report"]
    assert result["templates"]["code_files"] == 1 and result["n_files"] == 4
    assert len(result["log"]) == 2 and all("служебное имя" in message for message in result["log"])


def test_unknown_wrapper_with_suffixes_requires_explicit_depth():
    data = pack([("4516/А_main.py", "pass"), ("4516/А_report.txt", "report")])
    assert loader.read_submission(data)[-1]["ambiguous"]
    assert [w.student for w in loader.read_submission(data, 1)[0]] == ["А"]
    assert [w.student for w in loader.read_submission(data, 0)[0]] == ["4516"]


@pytest.mark.parametrize("depth,authors", [(0, ["zipwrap"]), (1, ["Котов", "Орлова"])])
def test_mixed_authors_in_one_unknown_folder(client, depth, authors):
    entries = [("zipwrap/Котов.py", "pass"), ("zipwrap/Орлова.txt", "Учебный отчёт")]
    files = {"archive": ("works.zip", pack(entries))}
    pid = db.create_plan("4516", "Алгоритмы", [dict(name="ЛР1", maximum=12)])
    form = dict(plan_id=pid, lab="ЛР1")
    assert client.post("/upload/preview", files=files, data=form).json()["ambiguous"]
    assert client.post("/upload", files=files, data=form).status_code == 400
    assert not db.all_checks() and not plan_rows(client, pid)
    form.update(student_depth=depth)
    preview = client.post("/upload/preview", files=files, data=form).json()
    assert not preview["ambiguous"] and preview["students"] == authors
    assert client.post("/upload", files=files, data=form, follow_redirects=False).status_code == 303
    assert [w["student"] for w in db.get(1)["works"]] == list(plan_rows(client, pid)) == authors


@pytest.mark.parametrize("names", [("main.py", "report.txt"), ("Котов.py", "Котов.txt")])
def test_single_author_folder_with_report_needs_no_depth(names):
    data = pack([("Котов/" + names[0], "pass"), ("Котов/" + names[1], "Отчёт")])
    works, _, _, _, layout = loader.read_submission(data)
    assert not layout["ambiguous"] and [w.student for w in works] == ["Котов"]


def test_matching_follows_chosen_mode(client):
    pid = db.create_plan("4516", "Алгоритмы", [dict(name="ЛР1", maximum=12)], ["Иванов_Сергей"])
    files = {"archive": ("Сергей_Иванов_main.py", "pass")}
    form = dict(plan_id=pid, lab="ЛР1")
    full = client.post("/upload/preview", files=files, data=dict(form, name_mode="full")).json()
    assert full["items"][0]["suggestions"] == []
    form.update(name_mode="group")
    grouped = client.post("/upload/preview", files=files, data=form).json()
    assert grouped["items"][0]["suggestions"] == ["Иванов_Сергей"]
    form.update(roster_version=grouped["roster_version"])
    assert client.post("/upload", files=files, data=form).status_code == 400
    form.update(match=json.dumps(["Сергей_Иванов", "Иванов_Сергей"]))
    assert client.post("/upload", files=files, data=form, follow_redirects=False).status_code == 303
    work, = db.get(1)["works"]
    assert work["original_student"] == "Сергей_Иванов" and list(plan_rows(client, pid)) == [work["student"]]
