"""Модуль 5а. Хранение результатов в SQLite (Миронов И. С.)."""
from __future__ import annotations
import json, sqlite3, datetime
from contextlib import contextmanager
from pathlib import Path
from unicodedata import normalize
from .analytics import accepted, DEFAULT_SCALE

DB_PATH = Path(__file__).resolve().parent.parent / "antiplagiat.db"
SQLITE_MAX_INT = 2**63 - 1

@contextmanager
def _con():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        con.executescript("""
        PRAGMA foreign_keys = ON;
        CREATE TABLE IF NOT EXISTS checks(
            id INTEGER PRIMARY KEY, name TEXT, created TEXT, n_works INT, seconds REAL, result TEXT
        );
        CREATE TABLE IF NOT EXISTS check_numbers(
            singleton INTEGER PRIMARY KEY CHECK(singleton=1), max_deleted INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS marks(
            check_id INTEGER REFERENCES checks(id) ON DELETE CASCADE,
            student TEXT, mark INTEGER CHECK(mark BETWEEN 2 AND 5),
            PRIMARY KEY(check_id, student)
        );
        CREATE TABLE IF NOT EXISTS cohorts(
            key TEXT PRIMARY KEY, name TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS plans(
            id INTEGER PRIMARY KEY,
            cohort TEXT NOT NULL REFERENCES cohorts(key),
            discipline TEXT NOT NULL, discipline_key TEXT NOT NULL, labs TEXT NOT NULL,
            UNIQUE(cohort, discipline_key)
        );
        CREATE TABLE IF NOT EXISTS plan_versions(
            plan_id INTEGER PRIMARY KEY REFERENCES plans(id),
            revision INTEGER NOT NULL DEFAULT 0, locked INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS grade_scales(
            plan_id INTEGER PRIMARY KEY REFERENCES plans(id) ON DELETE CASCADE,
            three INTEGER NOT NULL, four INTEGER NOT NULL, five INTEGER NOT NULL,
            revision INTEGER NOT NULL,
            CHECK(0 < three AND three < four AND four < five AND five <= 100)
        );
        CREATE TABLE IF NOT EXISTS roster(
            cohort TEXT NOT NULL REFERENCES cohorts(key), student TEXT NOT NULL,
            PRIMARY KEY(cohort, student)
        );
        CREATE TABLE IF NOT EXISTS roster_versions(
            cohort TEXT PRIMARY KEY REFERENCES cohorts(key), revision INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS decisions(
            check_id INTEGER NOT NULL REFERENCES checks(id) ON DELETE CASCADE,
            student TEXT NOT NULL, decision TEXT NOT NULL, points INTEGER,
            PRIMARY KEY(check_id, student),
            CHECK((decision='pass' AND typeof(points)='integer' AND points>=0)
                  OR (decision='fail' AND points IS NULL))
        );
        """)
        with con:
            yield con
    finally:
        con.close()


def _roster_changed(con, cohort):
    # Даже после удаления и повторного добавления того же имени старый выбор недействителен.
    con.execute("""
        INSERT INTO roster_versions VALUES (?, 1)
        ON CONFLICT(cohort) DO UPDATE SET revision=revision+1
    """, (cohort,))


def _add_students(con, cohort, students):
    # Похожие написания не склеиваем. Сопоставление подтверждает преподаватель.
    existing = {normalize("NFC", row[0]) for row in con.execute(
        "SELECT student FROM roster WHERE cohort=?", (cohort,))}
    names = {normalize("NFC", s) for s in students} - existing
    if any(not name.strip() or "\0" in name for name in names):
        raise ValueError("Проверьте имена студентов в списке группы.")
    added = con.executemany("""
        INSERT INTO roster(cohort, student) VALUES (?, ?)
        ON CONFLICT(cohort, student) DO NOTHING
    """, ((cohort, name) for name in names)).rowcount
    if added:
        _roster_changed(con, cohort)
    return added


def _plan_fields(discipline, labs):
    if len(discipline) > 80:
        raise ValueError("Название дисциплины должно быть не длиннее 80 символов.")
    discipline = discipline.strip()
    if not discipline or "\0" in discipline:
        raise ValueError("Укажите название дисциплины.")
    if not labs:
        raise ValueError("Добавьте хотя бы одну лабораторную работу.")
    names, ordered = set(), []
    for lab in labs:
        name, maximum = (lab.get("name") or "").strip(), lab.get("maximum")
        if len(name) > 80:
            raise ValueError("Название лабораторной должно быть не длиннее 80 символов.")
        if not name or "\0" in name or name.casefold() in names:
            raise ValueError("У каждой лабораторной должно быть своё непустое название.")
        if type(maximum) is not int or maximum < 0:
            raise ValueError("Максимум баллов должен быть целым неотрицательным числом.")
        if maximum > SQLITE_MAX_INT:
            raise ValueError("Слишком большой максимум баллов.")
        names.add(name.casefold())
        ordered.append(dict(name=name, maximum=maximum))
    return discipline, discipline.casefold(), json.dumps(ordered, ensure_ascii=False)


def create_plan(group: str, discipline: str, labs: list[dict], students=()) -> int:
    if len(group) > 80 or not group.strip() or "\0" in group:
        raise ValueError("Укажите группу длиной до 80 символов.")
    fields = _plan_fields(discipline, labs)
    group = group.strip()
    cohort = group.casefold()
    with _con() as con:
        con.execute("INSERT INTO cohorts VALUES (?, ?) ON CONFLICT(key) DO NOTHING", (cohort, group))
        cur = con.execute("""
            INSERT INTO plans(cohort, discipline, discipline_key, labs) VALUES (?, ?, ?, ?)
            ON CONFLICT(cohort, discipline_key) DO NOTHING
        """, (cohort, *fields))
        if not cur.rowcount:
            raise ValueError("У этой группы уже есть план по выбранной дисциплине.")
        _add_students(con, cohort, students)
        return cur.lastrowid


def _plans(con, plan_id=None):
    rows = con.execute("""
        SELECT p.id, c.name AS cohort, p.discipline, p.labs, coalesce(v.revision, 0) AS revision,
               coalesce(pv.revision, 0) AS plan_revision, coalesce(pv.locked, 0) AS locked,
               s.three, s.four, s.five, coalesce(s.revision, 0) AS scale_revision,
               (SELECT json_group_array(student) FROM roster WHERE cohort=p.cohort) AS students
        FROM plans p JOIN cohorts c ON c.key=p.cohort
        LEFT JOIN grade_scales s ON s.plan_id=p.id
        LEFT JOIN roster_versions v ON v.cohort=p.cohort
        LEFT JOIN plan_versions pv ON pv.plan_id=p.id
        WHERE ? IS NULL OR p.id=?
        ORDER BY p.cohort, p.discipline_key
    """, (plan_id, plan_id))
    return [dict(id=r["id"], group=r["cohort"], discipline=r["discipline"],
                 scale=(r["three"], r["four"], r["five"]) if r["three"] else DEFAULT_SCALE,
                 scale_revision=r["scale_revision"],
                 plan_version=f"{r['id']}-{r['plan_revision']}", locked=bool(r["locked"]),
                 roster_version=f"{r['id']}-{r['plan_revision']}-{r['revision']}",
                 labs=json.loads(r["labs"]), students=sorted(json.loads(r["students"]), key=str.casefold))
            for r in rows]


def all_plans() -> list[dict]:
    with _con() as con:
        return _plans(con)


def set_scale(plan_id, scale, revision):
    if (len(scale) != 3 or any(type(n) is not int for n in scale)
            or not 1 <= scale[0] < scale[1] < scale[2] <= 100):
        raise ValueError("Укажите три возрастающих порога от 1 до 100 %.")
    with _con() as con:
        con.execute("BEGIN IMMEDIATE")
        plan = _get_plan(con, plan_id)
        if not plan or plan["scale_revision"] != revision:
            raise ValueError("Шкала изменилась в другой вкладке. Проверьте обновлённые пороги.")
        con.execute("""
            INSERT INTO grade_scales(plan_id,three,four,five,revision) VALUES(?,?,?,?,1)
            ON CONFLICT(plan_id) DO UPDATE SET three=excluded.three, four=excluded.four,
                five=excluded.five, revision=revision+1
        """, (plan_id, *scale))


def _get_plan(con, plan_id):
    if type(plan_id) is not int or not 1 <= plan_id <= SQLITE_MAX_INT:
        return None
    plans = _plans(con, plan_id)
    return plans[0] if plans else None


def get_plan(plan_id: int) -> dict | None:
    with _con() as con:
        return _get_plan(con, plan_id)


PLAN_CHANGED = "План изменился. Обновите страницу и проверьте дисциплину, работы и максимумы."
PLAN_LOCKED = "После первой сохранённой попытки изменить план нельзя. Учитываются и ошибки загрузки."


class PlanConflict(ValueError):
    """Открытая форма больше не подходит для сохранения."""


def update_plan(plan_id, version, discipline, labs):
    fields = _plan_fields(discipline, labs)
    with _con() as con:
        con.execute("BEGIN IMMEDIATE")
        plan = _get_plan(con, plan_id)
        if not plan or version != plan["plan_version"]:
            raise PlanConflict(PLAN_CHANGED)
        # В прежней БД попытки уже могли сохраниться без отметки в plan_versions.
        if plan["locked"] or con.execute("""
            SELECT 1 FROM checks WHERE json_extract(result, '$.grading')='brs'
            AND json_extract(result, '$.plan_id')=? LIMIT 1
        """, (plan_id,)).fetchone():
            raise PlanConflict(PLAN_LOCKED)
        cur = con.execute("""
            UPDATE OR IGNORE plans SET discipline=?, discipline_key=?, labs=? WHERE id=?
        """, (*fields, plan_id))
        if not cur.rowcount:
            raise ValueError("У этой группы уже есть план по выбранной дисциплине.")
        con.execute("""
            INSERT INTO plan_versions(plan_id, revision) VALUES (?, 1)
            ON CONFLICT(plan_id) DO UPDATE SET revision=revision+1
        """, (plan_id,))


def _lock_plan(con, plan_id):
    con.execute("""
        INSERT INTO plan_versions(plan_id, locked) VALUES (?, 1)
        ON CONFLICT(plan_id) DO UPDATE SET locked=1
    """, (plan_id,))


def check_roster(plan, version):
    if plan and isinstance(version, str) and not version.startswith(plan["plan_version"] + "-"):
        raise ValueError(PLAN_CHANGED)
    if not plan or plan["roster_version"] != version:
        raise ValueError("Список группы изменился. Обновите страницу и снова проверьте имена.")


def add_students(plan_id: int, students, roster_version=None) -> int:
    with _con() as con:
        con.execute("BEGIN IMMEDIATE")
        plan = _get_plan(con, plan_id)
        if not plan:
            raise ValueError("План не найден.")
        if roster_version is not None:
            check_roster(plan, roster_version)
        return _add_students(con, plan["group"].casefold(), students)


def _students_with_attempts(con, cohort):
    # Учитываем также отклонённые работы. Автором остаётся выбранная запись группы.
    return {row[0] for row in con.execute("""
        SELECT DISTINCT json_extract(w.value, '$.student')
        FROM checks c JOIN plans p ON p.id=json_extract(c.result, '$.plan_id')
        JOIN json_each(c.result, '$.works') w
        WHERE p.cohort=? AND json_extract(c.result, '$.grading')='brs'
    """, (cohort,))}


def empty_students(plan):
    with _con() as con:
        used = _students_with_attempts(con, plan["group"].casefold())
        return [name for name in plan["students"] if name not in used]


def remove_empty_student(plan_id, student, roster_version):
    with _con() as con:
        con.execute("BEGIN IMMEDIATE")
        plan = _get_plan(con, plan_id)
        check_roster(plan, roster_version)
        cohort = plan["group"].casefold()
        if student not in plan["students"]:
            raise ValueError("Выберите студента из списка группы.")
        if student in _students_with_attempts(con, cohort):
            raise ValueError("У студента есть попытки в этой группе. Запись сохранена.")
        con.execute("DELETE FROM roster WHERE cohort=? AND student=?", (cohort, student))
        _roster_changed(con, cohort)


def _bind_plan(con, result, roster_version):
    plan = _get_plan(con, result.get("plan_id"))
    if not plan:
        raise ValueError("План не найден.")
    if roster_version is not None:
        check_roster(plan, roster_version)
    lab = next((item for item in plan["labs"] if item["name"] == result.get("lab")), None)
    if lab is None:
        raise ValueError("Выберите лабораторную работу из плана.")
    # В прежней БД ключи попыток и оценок могут быть в NFD.
    # Сохраняем исходный ключ, не меняя историю.
    original = {}
    for student in plan["students"]:
        original.setdefault(normalize("NFC", student), []).append(student)
    aliases = {}
    for work in result["works"]:
        name = work["student"]
        canonical = normalize("NFC", name)
        choices = original.get(canonical, [canonical])
        if len(choices) > 1:
            raise ValueError(f"В старом списке несколько одинаковых имён «{canonical}». Проверьте записи в группе.")
        if name != choices[0]:
            aliases[name] = choices[0]
    if aliases:
        result = dict(result, works=[dict(w, student=aliases.get(w["student"], w["student"]))
                                     for w in result["works"]],
                      pairs=[dict(p, a=aliases.get(p["a"], p["a"]), b=aliases.get(p["b"], p["b"]))
                             for p in result["pairs"]])
    students = [work["student"] for work in result["works"]]
    if len(set(students)) != len(students):
        raise ValueError("Две работы одной загрузки нельзя отнести к одному студенту.")
    _add_students(con, plan["group"].casefold(), students)
    _lock_plan(con, plan["id"])
    return dict(result, group=plan["group"], discipline=plan["discipline"], maximum=lab["maximum"])


def save(name: str, result: dict, *, roster_version=None) -> int:
    with _con() as con:
        if result.get("grading") == "brs":
            con.execute("BEGIN IMMEDIATE")
            result = _bind_plan(con, result, roster_version)
        elif result.get("grading") not in (None, "quick") or result.get("plan_id") is not None:
            raise ValueError("Проверьте режим загрузки и выбранный план.")
        # Номер из старой вкладки нельзя выдать повторно. Выбираем и записываем его
        # одним запросом, сохраняя исходную таблицу checks в старых базах.
        cur = con.execute("""
            INSERT INTO checks(id, name, created, n_works, seconds, result)
            SELECT coalesce(max(id), 0) + 1, ?, ?, ?, ?, ? FROM (
                SELECT max(id) AS id FROM checks
                UNION ALL SELECT max_deleted FROM check_numbers
            )
        """, (name, datetime.datetime.now().strftime("%d.%m.%Y %H:%M"), len(result["works"]),
              result["seconds"], json.dumps(result, ensure_ascii=False)))
        return cur.lastrowid

def get(check_id: int) -> dict | None:
    if not 0 < check_id <= SQLITE_MAX_INT:
        return None
    with _con() as con:
        r = con.execute("SELECT * FROM checks WHERE id=?", (check_id,)).fetchone()
    if not r:
        return None
    d = json.loads(r["result"]); d.update(id=r["id"], name=r["name"], created=r["created"])
    return d

def all_checks() -> list[dict]:
    with _con() as con:
        return [dict(r) for r in con.execute("""
            SELECT id, name, created, n_works, seconds, json_extract(result, '$.group') AS cohort,
                   json_extract(result, '$.lab') AS lab, json_extract(result, '$.grading') AS grading,
                   json_extract(result, '$.plan_id') AS plan_id, json_extract(result, '$.discipline') AS discipline
            FROM checks ORDER BY id DESC
        """)]

def group_checks(group: str) -> list[dict]:
    """Только архивные проверки со старой шкалой 2–5."""
    with _con() as con:
        rows = con.execute("""
            SELECT id, name, created, result FROM checks
            WHERE json_extract(result, '$.group') = ? AND json_extract(result, '$.grading') IS NULL
            ORDER BY id
        """, (group,)).fetchall()
        return [dict(json.loads(r["result"]), id=r["id"], name=r["name"], created=r["created"])
                for r in rows]

def plan_checks(plan_id: int) -> list[dict]:
    with _con() as con:
        rows = con.execute("""
            SELECT id, name, created, result FROM checks
            WHERE json_extract(result, '$.grading') = 'brs' AND json_extract(result, '$.plan_id') = ?
            ORDER BY id
        """, (plan_id,))
        return [dict(json.loads(r["result"]), id=r["id"], name=r["name"], created=r["created"])
                for r in rows]

def summary_checks(plan_id: int) -> list[dict]:
    """Данные для plan_summary. Тексты нужны лишь для активных пар из разных загрузок."""
    with _con() as con:
        con.execute("BEGIN")
        con.create_function("has_report", 1, lambda text: bool((text or "").strip()))
        # В старых работах нет признака accepted. К ним применяем то же правило, что в аналитике.
        con.create_function("was_accepted", 1, lambda raw: accepted(json.loads(raw)))
        rows = con.execute("""
            SELECT id, name, created, json_extract(result,'$.lab') AS lab,
                   json_extract(result,'$.config') AS config,
                   (SELECT json_group_array(json_object(
                       'student',json_extract(w.value,'$.student'),
                       'accepted',coalesce(json_extract(w.value,'$.accepted'),was_accepted(w.value)),
                       'file_count',coalesce(json_array_length(w.value,'$.files'),0),
                       'has_report',has_report(json_extract(w.value,'$.report_text'))))
                    FROM json_each(result,'$.works') w) AS works,
                   (SELECT json_group_array(json(p.value)) FROM json_each(result,'$.pairs') p
                    WHERE json_extract(p.value,'$.flag')) AS pairs
            FROM checks WHERE json_extract(result,'$.grading')='brs'
            AND json_extract(result,'$.plan_id')=? ORDER BY id
        """, (plan_id,))
        checks, latest = {}, {}
        for row in rows:
            cid = row["id"]
            works = json.loads(row["works"])
            checks[cid] = dict(id=cid, name=row["name"], created=row["created"], lab=row["lab"],
                               grading="brs", plan_id=plan_id, works=works, pairs=json.loads(row["pairs"]),
                               config=json.loads(row["config"] or "{}"))
            for work in works:
                work["accepted"] = bool(work["accepted"])
                work["has_report"] = bool(work["has_report"])
                if work["accepted"]:
                    latest.setdefault(row["lab"].strip().casefold(), {})[work["student"]] = cid

        for students in latest.values():
            ids = set(students.values())
            if len(ids) < 2:
                continue
            for cid in ids:
                # Один запрос на загрузку, а не на каждую пару. Старые попытки остаются краткими.
                check = checks[cid]
                row = con.execute("""
                    SELECT json_extract(result,'$.code_method'), json_extract(result,'$.report_method'),
                           json_extract(result,'$.template_source'),
                           (SELECT json_group_array(json(w.value)) FROM json_each(result,'$.works') w
                            WHERE w.key IN (SELECT value FROM json_each(?)))
                    FROM checks WHERE id=?
                """, (json.dumps([i for i, w in enumerate(check["works"])
                                   if students.get(w["student"]) == cid]), cid)).fetchone()
                check.update(code_method=row[0], report_method=row[1], template_source=json.loads(row[2] or "{}"))
                active = {w["student"]: w for w in json.loads(row[3])}
                check["works"] = [active.get(w["student"], w) for w in check["works"]]
        return list(checks.values())


def set_group(check_id: int, group: str) -> bool:
    with _con() as con:
        return bool(con.execute("""
            UPDATE checks SET result=json_set(result, '$.group', ?) WHERE id=?
            AND json_extract(result, '$.grading') IS NULL
        """, (group, check_id)).rowcount)

def set_lab(check_id: int, lab: str) -> bool:
    with _con() as con:
        return bool(con.execute("""
            UPDATE checks SET result=json_set(result, '$.lab', ?) WHERE id=?
            AND json_extract(result, '$.grading') IS NULL
        """, (lab, check_id)).rowcount)

def marks() -> dict[tuple[int, str], int]:
    with _con() as con:
        return {(r["check_id"], r["student"]): r["mark"]
                for r in con.execute("SELECT check_id, student, mark FROM marks")}

def _begin_check_update(con, check_id: int):
    if not 0 < check_id <= SQLITE_MAX_INT:
        return None
    # После чтения формы проверку могли удалить. До записи удерживаем блокировку.
    con.execute("BEGIN IMMEDIATE")
    return con.execute("SELECT result FROM checks WHERE id=?", (check_id,)).fetchone()

def set_mark(check_id: int, student: str, mark: int | None) -> bool:
    with _con() as con:
        row = _begin_check_update(con, check_id)
        if not row or json.loads(row["result"]).get("grading") is not None:
            return False
        if mark is None:
            con.execute("DELETE FROM marks WHERE check_id=? AND student=?", (check_id, student))
        else:
            con.execute("""
                INSERT INTO marks(check_id, student, mark) VALUES (?, ?, ?)
                ON CONFLICT(check_id, student) DO UPDATE SET mark=excluded.mark
            """, (check_id, student, mark))
        return True


def decisions() -> dict[tuple[int, str], dict]:
    with _con() as con:
        return {(r["check_id"], r["student"]): dict(decision=r["decision"], points=r["points"])
                for r in con.execute("SELECT check_id, student, decision, points FROM decisions")}


def set_decision(check_id: int, student: str, decision: str, points: int | None = None) -> bool:
    """Решение относится к конкретной попытке. Сброс удаляет только его."""
    return _save_decisions(check_id, [(student, decision, points)])


def set_scores(check_id: int, scores: list[tuple[str, int]]) -> bool:
    """Все баллы одной загрузки сохраняются вместе или отклоняются целиком."""
    return _save_decisions(check_id, [(name, "pass", points) for name, points in scores])


def _save_decisions(check_id: int, changes: list[tuple[str, str, int | None]]) -> bool:
    with _con() as con:
        row = _begin_check_update(con, check_id)
        if not row:
            return False
        check = json.loads(row["result"])
        if check.get("grading") != "brs":
            raise ValueError("Баллы можно выставлять только за работы из плана.")
        eligible = {w["student"] for w in check["works"] if accepted(w)}
        seen = set()
        for student, decision, points in changes:
            if student not in eligible:
                raise ValueError("Решение можно принять только по принятой работе студента.")
            if student in seen:
                raise ValueError(f"Студент {student} указан дважды.")
            seen.add(student)
            if decision == "pass":
                maximum = check["maximum"]
                if type(points) is not int or not 0 <= points <= maximum:
                    raise ValueError(f"{student} — укажите целое число баллов от 0 до {maximum}.")
            elif decision not in ("fail", "") or points is not None:
                raise ValueError("Выберите решение. Баллы указывают только для зачтённой работы.")

        for student, decision, points in changes:
            if decision == "":
                con.execute("DELETE FROM decisions WHERE check_id=? AND student=?", (check_id, student))
            else:
                con.execute("""
                    INSERT INTO decisions(check_id, student, decision, points) VALUES (?, ?, ?, ?)
                    ON CONFLICT(check_id, student) DO UPDATE SET decision=excluded.decision, points=excluded.points
                """, (check_id, student, decision, points))
        return True

def delete(check_id: int) -> bool:
    with _con() as con:
        row = _begin_check_update(con, check_id)
        if not row:
            return False
        # При удалении последней проверки из прежней БД сохраняем факт первой сдачи.
        check = json.loads(row["result"])
        if check.get("grading") == "brs":
            _lock_plan(con, check["plan_id"])
        # В старых базах у marks может не быть ON DELETE CASCADE.
        con.execute("DELETE FROM marks WHERE check_id=?", (check_id,))
        con.execute("DELETE FROM checks WHERE id=?", (check_id,))
        con.execute("""
            INSERT INTO check_numbers(singleton, max_deleted) VALUES (1, ?)
            ON CONFLICT(singleton) DO UPDATE SET max_deleted=max(max_deleted, excluded.max_deleted)
        """, (check_id,))
        return True
