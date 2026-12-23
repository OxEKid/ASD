"""Модуль 5б. Веб-интерфейс на FastAPI (Миронов И. С.).
Запуск:  python -m antiplagiat serve   (откроется http://127.0.0.1:8000)
"""
from __future__ import annotations
import csv
import hashlib
import io
import re
from decimal import Decimal
from itertools import zip_longest
from pathlib import Path
from typing import Literal
from unicodedata import normalize
from urllib.parse import urlencode
from fastapi import FastAPI, File, Form, UploadFile, HTTPException
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel, StrictStr
from jinja2 import Environment, FileSystemLoader, select_autoescape
from starlette.concurrency import run_in_threadpool
from . import analyzer, db, gradebook, loader, __version__
from .analytics import AttemptComparator, accepted, comparison_context, group_summary, plan_summary, report_summary
from .report_preview import previews
from .report_language import inspect_text

env = Environment(loader=FileSystemLoader(Path(__file__).parent / "templates"), autoescape=select_autoescape())


def percentage(value, digits=2):
    if value is None:
        return "Нет сравнения"
    number = f"{value * 100:.{digits}f}"
    if digits:
        number = number.rstrip("0").rstrip(".")
    return number.replace(".", ",") + " %"


def tree_diagram(nodes):
    """Ветки для сохранённого фрагмента обхода в глубину с отступом в два пробела."""
    depths = [(len(node) - len(node.lstrip())) // 2 for node in nodes]
    lines, prefix = [], []
    for i, depth in enumerate(depths):
        if depth == 0:
            prefix.clear()
            lines.append(nodes[i])
            continue
        prefix = prefix[:depth - 1]
        next_depth = next((d for d in depths[i+1:] if d <= depth), 0)
        sibling = next_depth == depth
        lines.append("".join(prefix) + ("├─ " if sibling else "└─ ") + nodes[i].lstrip())
        prefix.append("│  " if sibling else "   ")
    return "\n".join(lines)


def threshold_percent(value):
    """Показываем также знаки после сотых, если они меняют решение на границе."""
    if value is None:
        return "Нет сравнения"
    number = format(Decimal(str(value)) * 100, "f")
    if "." in number:
        number = number.rstrip("0").rstrip(".")
    return number.replace(".", ",") + " %"


env.filters["threshold_pct"] = threshold_percent
env.filters["pct"] = percentage
env.filters["tree_diagram"] = tree_diagram
env.globals["accepted"] = accepted
def level(v):
    if v is None: return "na"
    return "hi" if v >= 0.6 else "mid" if v >= 0.35 else "lo"
env.filters["level"] = level
env.filters["pair_id"] = lambda pair: "pair-" + hashlib.sha256(repr(pair).encode()).hexdigest()
env.globals["version"] = __version__
env.globals["query"] = lambda **params: urlencode(params)


def student_anchor(name: str) -> str:
    return "student-" + hashlib.sha256(name.encode("utf-8")).hexdigest()


env.globals["student_anchor"] = student_anchor


def match_url(match):
    a, b = match["cid_a"], match["cid_b"]
    params = {"a": match["a"], "b": match["b"]}
    if a == b:
        return f"/check/{a}/pair?" + urlencode(params)
    return "/groups/pair?" + urlencode(dict(params, left=a, right=b))

env.globals["match_url"] = match_url

app = FastAPI(title="Антиплагиат", version=__version__)
NameMode = Literal["group", "full"]

def render(name, **kw):
    return HTMLResponse(env.get_template(name).render(**kw))


def missing_check():
    return HTMLResponse(env.get_template("missing_check.html").render(), status_code=404)


def upload_page(plan_id=None, lab="", error=None):
    plans = db.all_plans()
    # JSON.parse в браузере округляет целые числа больше 2**53.
    for plan in plans:
        for item in plan["labs"]:
            item["maximum"] = str(item["maximum"])
    return HTMLResponse(env.get_template("index.html").render(
        checks=db.all_checks(), plans=plans, plan_id=plan_id, lab=lab, error=error,
    ), status_code=400 if error else 200)


@app.get("/", response_class=HTMLResponse)
def index(plan_id: int | None = None, lab: str = "", plan_version: str | None = None):
    if plan_id is not None:
        plan = requested_plan(plan_id)
        if plan_version is not None and plan_version != plan["plan_version"]:
            return upload_page(plan_id, error=db.PLAN_CHANGED)
        if lab and not any(item["name"] == lab for item in plan["labs"]):
            return upload_page(plan_id, error="Выберите лабораторную работу из плана.")
    return upload_page(plan_id, lab)


async def submission(uploads, depth):
    """Веб-форма и предпросмотр передают одни и те же материалы загрузчику."""
    if len(uploads) > loader.MAX_FILES:
        raise ValueError("Слишком много файлов. Разделите загрузку на несколько частей.")
    archives = [f for f in uploads if (f.filename or "").lower().endswith(".zip")]
    if archives and len(uploads) != 1:
        raise ValueError("Загрузите один общий ZIP или выберите отдельные файлы без ZIP.")
    files = []
    remaining = loader.MAX_UPLOAD
    for upload in uploads:
        data = await upload.read(remaining + 1)
        remaining -= len(data)
        if remaining < 0:
            raise ValueError("Размер загрузки превышает 48 МиБ. Выберите меньше файлов.")
        files.append((upload.filename or "", data))
    if archives:
        return data, files[0][0], depth
    packed = await run_in_threadpool(loader.collect_files, files)
    title = files[0][0] if len(files) == 1 else f"Работы студентов · файлов {len(files)}"
    return packed, title, 0


@app.post("/upload")
async def upload(archive: list[UploadFile] = File(...),
                 code_threshold: float | None = Form(None, ge=0, le=100),
                 text_threshold: float | None = Form(None, ge=0, le=100),
                 group: str = Form("", max_length=80),
                 lab: str = Form("", max_length=80),
                 plan_id: int | None = Form(None),
                 plan_version: str | None = Form(None),
                 example: bool = Form(False),
                 match: list[str] = Form(default_factory=list),
                 confirmed_file: list[str] = Form(default_factory=list),
                 roster_version: str | None = Form(None),
                 name_mode: NameMode | None = Form(None),
                 static_only: bool = Form(False),
                 student_depth: int | None = Form(None, ge=0)):
    # Встроенный пример остаётся быстрым даже со старыми полями формы из ведомости.
    if example:
        plan_id, group, lab, match = None, "", "", []
    plan = requested_plan(plan_id) if plan_id is not None else None
    if plan:
        if plan_version is not None and plan_version != plan["plan_version"]:
            return upload_page(plan_id, error=db.PLAN_CHANGED)
        if not any(item["name"] == lab for item in plan["labs"]):
            return upload_page(plan_id, error="Выберите лабораторную работу из плана.")
    elif bool(group.strip()) != bool(lab.strip()):
        return upload_page(error="Укажите группу и лабораторную работу.")
    try:
        if plan and roster_version is not None:
            db.check_roster(plan, roster_version)
        data, title, student_depth = await submission(archive, student_depth)
    except ValueError as exc:
        return upload_page(plan_id, lab, str(exc))
    review = gradebook.MaterialReview(plan_id, confirmed_file) if plan else None
    result = await run_in_threadpool(analyzer.analyze, data, {
        "code_threshold": loader.percent_fraction(code_threshold) if code_threshold is not None else None,
        "text_threshold": loader.percent_fraction(text_threshold) if text_threshold is not None else None,
    }, student_depth=student_depth, use_behavior=not static_only, keep_suffixes=name_mode == "full", review=review)
    if review and review.stale():
        return upload_page(plan_id, lab, "Материалы изменились. Повторите предпросмотр и подтвердите файлы заново.")
    if result["layout"]["ambiguous"]:
        names = ", ".join(w["student"] for w in result["works"])
        return upload_page(plan_id, lab, f"Уточните уровень папок студентов. На предложенном уровне: {names}. "
                                         "Выберите ZIP, проверьте список и укажите уровень явно.")
    if not result["works"]:
        return upload_page(plan_id, lab, "Не удалось принять работы. " + " ".join(result["log"][:3]))
    if plan:
        if result["layout"].get("suffixes") and name_mode is None:
            return upload_page(plan_id, lab, "Уточните имена студентов. Выберите, убрать ли служебные окончания.")
        result.update(grading="brs", plan_id=plan_id, lab=lab)
    else:
        result.update(grading="quick", group=group.strip() or None, lab=lab.strip() or None)
    try:
        from_preview = bool(plan and roster_version is not None)
        if match or plan:
            roster = [normalize("NFC", s) for s in plan["students"]] if plan else []
            await run_in_threadpool(gradebook.match_students, result, match, roster,
                                    confirm_similar=from_preview)
        # Версия списка включает версию плана. Для прямой загрузки берём её до анализа.
        version = roster_version if from_preview else plan["roster_version"] if plan else None
        cid = await run_in_threadpool(db.save, title, result, roster_version=version)
    except ValueError as exc:
        return upload_page(plan_id, lab, str(exc))
    return RedirectResponse(f"/check/{cid}", status_code=303)


@app.post("/upload/preview")
async def preview(archive: list[UploadFile] = File(...), student_depth: int | None = Form(None, ge=0),
                  confirmed_file: list[str] = Form(default_factory=list),
                  name_mode: NameMode | None = Form(None),
                  plan_version: str | None = Form(None),
                  plan_id: int | None = Form(None), example: bool = Form(False)):
    plan = requested_plan(plan_id) if plan_id is not None and not example else None
    if plan and plan_version is not None and plan_version != plan["plan_version"]:
        return {"students": [], "errors": [db.PLAN_CHANGED], "accepted": 0}
    roster = [normalize("NFC", s) for s in plan["students"]] if plan else []
    try:
        data, _, student_depth = await submission(archive, student_depth)
    except ValueError as exc:
        return {"students": [], "errors": [str(exc)], "accepted": 0}
    review = gradebook.MaterialReview(plan_id, confirmed_file) if plan else None
    works, config, log, _, layout = await run_in_threadpool(
        loader.read_submission, data, student_depth, keep_suffixes=name_mode == "full", review=review)
    peers = gradebook.batch_peers(w.student for w in works) if plan else {}
    items = [dict(student=w.student, batch_peer=peers.get(w.student),
                  report=w.report_name, files=[f.path for f in w.code],
                  excerpt=(w.report_text or (w.code[0].text if w.code else ""))[:160] if plan else "",
                  errors=w.errors) for w in works]
    await run_in_threadpool(gradebook.suggest_students, items, roster)
    return dict(layout, students=[w.student for w in works], items=items, errors=log, roster=roster,
                warnings=review.warnings if review else [],
                plan_version=plan["plan_version"] if plan else None,
                roster_version=plan["roster_version"] if plan else None,
                accepted=sum(bool(w.code or w.report_name) for w in works),
                reports=sum(bool(w.report_name) for w in works), sources=sum(len(w.code) for w in works),
                code_threshold=config["code_threshold"], text_threshold=config["text_threshold"])

@app.get("/check/{cid}", response_class=HTMLResponse)
def check(cid: int):
    c = db.get(cid)
    if not c:
        return missing_check()
    students = [w["student"] for w in c["works"]]
    matrix = {(p["a"], p["b"]): p for p in c["pairs"]}
    matrix.update({(p["b"], p["a"]): p for p in c["pairs"]})
    checks = lab_checks(c)
    cross = cross_matches(c, checks=checks)
    matches = {student: [] for student in students}
    for pair in c["pairs"]:
        if pair["flag"]:
            ref = dict(a=pair["a"], b=pair["b"], score=pair["score"], cid_a=cid, cid_b=cid)
            matches[pair["a"]].append(ref)
            matches[pair["b"]].append(ref)
    for pair in cross:
        student = pair["a"] if pair["cid_a"] == cid else pair["b"]
        matches[student].append(pair)
    return render("check.html", c=c, students=students, matrix=matrix,
                  marks=db.marks() if not c.get("grading") else {},
                  decisions=db.decisions() if c.get("grading") == "brs" else {},
                  current=current_attempts(checks) if c.get("grading") == "brs" else {},
                  matches=matches, cross=cross)


def lab_checks(check):
    if check.get("grading") == "quick" or not check.get("group") or not check.get("lab") or not check.get("id"):
        return []
    scope = db.plan_checks(check["plan_id"]) if check.get("grading") == "brs" else db.group_checks(check["group"])
    return [c for c in scope
            if (c.get("lab") or "").strip().casefold() == check["lab"].strip().casefold()]


def current_attempts(checks):
    """БД отдаёт проверки по возрастанию номера. Отказ не замещает принятую работу."""
    return {w["student"]: c["id"] for c in checks for w in c["works"] if accepted(w)}


def cross_matches(check, details=False, *, checks=None):
    if checks is None:
        checks = lab_checks(check)
    if len(checks) < 2:
        return []
    cid = check["id"]
    summary = group_summary(checks, {}, detail_check=cid if details else None)
    return [p for p in summary["flags"] if p["cid_a"] != p["cid_b"] and cid in (p["cid_a"], p["cid_b"])]


@app.get("/check/{cid}/work", response_class=HTMLResponse)
def view_work(cid: int, student: str):
    c = db.get(cid)
    if not c:
        return missing_check()
    work = next((w for w in c["works"] if w["student"] == student), None)
    if not work:
        raise HTTPException(404, "В этой загрузке нет работы выбранного студента.")
    history, current = [], None
    if c.get("grading") == "brs":
        checks = lab_checks(c)
        current = current_attempts(checks).get(student)
        decisions = db.decisions()
        for check in reversed(checks):
            for w in check["works"]:
                if w["student"] == student:
                    history.append(dict(cid=check["id"], created=check["created"], accepted=accepted(w),
                                        decision=decisions.get((check["id"], student))))
    return render("work.html", c=c, work=work, history=history, current=current)


@app.get("/demo")
def demo():
    return FileResponse(Path(__file__).parent.parent / "demo" / "demo_LR3.zip",
                        filename="demo_LR3.zip")


@app.get("/demo/reports")
def demo_reports():
    return FileResponse(Path(__file__).parent.parent / "demo" / "demo_reports.zip",
                        filename="demo_reports.zip")


@app.get("/demo/behavior")
def demo_behavior():
    return FileResponse(Path(__file__).parent.parent / "demo" / "demo_behavior.zip",
                        filename="demo_behavior.zip")


@app.get("/demo/languages")
def demo_languages():
    return FileResponse(Path(__file__).parent.parent / "demo" / "demo_languages.zip",
                        filename="demo_languages.zip")


@app.get("/check/{cid}/reports", response_class=HTMLResponse)
def reports(cid: int):
    c = db.get(cid)
    if not c:
        raise HTTPException(404)
    return render("reports.html", c=c, summary=report_summary(c))


@app.get("/check/{cid}/export")
def export_check(cid: int):
    from .report import render_static

    c = db.get(cid)
    if not c:
        raise HTTPException(404)
    return HTMLResponse(render_static(c, c["name"], all_pairs=True), headers={
        "Content-Disposition": f'attachment; filename="check-{cid}.html"',
    })


def parse_points(points: str) -> int | None:
    if not points:
        return None
    if not points.isascii() or not points.isdecimal() or len(points) > len(str(db.SQLITE_MAX_INT)):
        raise ValueError("Введите целое неотрицательное число баллов.")
    return int(points)


class Score(BaseModel):
    student: StrictStr
    points: StrictStr


@app.post("/check/{cid}/scores")
def save_scores(cid: int, rows: list[Score]):
    try:
        scores = [(row.student, parse_points(row.points)) for row in rows if row.points != ""]
        if not scores:
            raise ValueError("Введите баллы хотя бы одному студенту.")
        if not db.set_scores(cid, scores):
            raise HTTPException(404, "Проверка удалена или не найдена.")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    return {"saved": len(scores)}


@app.post("/check/{cid}/decision")
def save_decision(cid: int, student: str = Form(...), decision: str = Form(...),
                  points: str = Form(""), back: str = Form("")):
    try:
        saved = db.set_decision(cid, student, "" if decision == "reset" else decision, parse_points(points))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if not saved:
        return missing_check()
    query = f"?back={back}" if re.fullmatch(r"[a-f0-9]{32}", back) else ""
    return RedirectResponse(f"/check/{cid}{query}#{student_anchor(student)}", status_code=303)


@app.post("/check/{cid}/mark")
def save_mark(cid: int, student: str = Form(...), mark: str = Form("")):
    c = db.get(cid)
    if not c:
        return missing_check()
    if not any(w["student"] == student for w in c["works"]):
        raise HTTPException(404)
    if mark and not any(w["student"] == student and accepted(w) for w in c["works"]):
        raise HTTPException(400, "Сдача отклонена. Оценивать можно принятую работу.")
    if mark not in {"", "2", "3", "4", "5"}:
        raise HTTPException(400, "Оценка должна быть от 2 до 5")
    if not db.set_mark(cid, student, int(mark) if mark else None):
        return missing_check()
    return RedirectResponse(f"/check/{cid}#marks", status_code=303)


@app.post("/check/{cid}/group")
def assign_group(cid: int, group: str = Form(..., max_length=80)):
    group = group.strip()
    if not group:
        raise HTTPException(400, "Введите название учебной группы")
    if not db.set_group(cid, group):
        return missing_check()
    return RedirectResponse(f"/check/{cid}", status_code=303)

@app.post("/check/{cid}/lab")
def assign_lab(cid: int, lab: str = Form(..., max_length=80)):
    lab = lab.strip()
    if not lab:
        raise HTTPException(400, "Введите название лабораторной")
    if not db.set_lab(cid, lab):
        return missing_check()
    return RedirectResponse(f"/check/{cid}", status_code=303)


def plans_page(**draft):
    plans = db.all_plans()
    if not draft.get("editing"):
        decisions = db.decisions()
        for plan in plans:
            data = plan_summary(plan, db.summary_checks(plan["id"]), decisions)
            plan["stats"] = {key: data[key] for key in ("ready", "pending_count", "flagged")}
    return HTMLResponse(env.get_template("plans.html").render(plans=plans, **draft),
                        status_code=400 if draft.get("error") else 200)


@app.get("/plans", response_class=HTMLResponse)
def plans():
    return plans_page()


@app.post("/plans")
def create_plan(group: str = Form(""), discipline: str = Form(""),
                lab: list[str] = Form(default_factory=list),
                maximum: list[str] = Form(default_factory=list),
                students: str = Form(""), roster: UploadFile | None = File(None)):
    try:
        labs = gradebook.parse_labs(lab, maximum)
        names = gradebook.parse_students(students, roster)
        pid = db.create_plan(group, discipline, labs, names)
    except ValueError as exc:
        return plans_page(error=str(exc), group=group, discipline=discipline, students=students,
                          rows=list(zip_longest(lab, maximum, fillvalue="")), reselect=bool(roster))
    return RedirectResponse(f"/plans/{pid}", status_code=303)


def requested_plan(plan_id):
    plan = db.get_plan(plan_id)
    if not plan:
        raise HTTPException(404, "План не найден.")
    return plan


def dashboard(plan, **context):
    checks = db.summary_checks(plan["id"])
    summary = plan_summary(plan, checks, db.decisions())
    return HTMLResponse(env.get_template("plan.html").render(
        plan=plan, plans=db.all_plans(), summary=summary, checks=checks,
        empty_students=db.empty_students(plan), defaults=db.DEFAULT_SCALE, **context,
    ), status_code=400 if any(context.get(k) for k in ("error", "remove_error", "plan_error", "scale_error")) else 200)


@app.get("/plans/{plan_id}", response_class=HTMLResponse)
def show_plan(plan_id: int, added: int | None = None, removed: bool = False,
              tab: str = "gradebook", saved: bool = False):
    if added is not None or removed:
        tab = "roster"
    return dashboard(requested_plan(plan_id), added=added, removed=removed, tab=tab, saved=saved)


@app.post("/plans/{plan_id}/scale")
def save_scale(plan_id: int, three: str = Form(""), four: str = Form(""),
               five: str = Form(""), revision: str = Form("")):
    requested_plan(plan_id)
    try:
        fields = (three, four, five)
        if not all(re.fullmatch(r"[0-9]{1,3}", s) for s in fields) or not re.fullmatch(r"[0-9]{1,19}", revision):
            raise ValueError("Укажите три целых порога от 1 до 100 %.")
        db.set_scale(plan_id, tuple(map(int, fields)), int(revision))
    except ValueError as exc:
        return dashboard(requested_plan(plan_id), tab="scale", scale_error=str(exc))
    return RedirectResponse(f"/plans/{plan_id}?tab=scale&saved=1", status_code=303)


@app.get("/plans/{plan_id}/edit", response_class=HTMLResponse)
def edit_plan(plan_id: int):
    plan = requested_plan(plan_id)
    if plan["locked"] or db.plan_checks(plan_id):
        return dashboard(plan, plan_error=db.PLAN_LOCKED)
    return plans_page(editing=plan, discipline=plan["discipline"],
                      rows=[(lab["name"], lab["maximum"]) for lab in plan["labs"]])


@app.post("/plans/{plan_id}/edit")
def save_plan(plan_id: int, plan_version: str = Form(""), discipline: str = Form(""),
              lab: list[str] = Form(default_factory=list),
              maximum: list[str] = Form(default_factory=list)):
    plan = requested_plan(plan_id)
    try:
        if plan_version != plan["plan_version"] or plan["locked"]:
            raise db.PlanConflict(db.PLAN_LOCKED if plan["locked"] else db.PLAN_CHANGED)
        db.update_plan(plan_id, plan_version, discipline, gradebook.parse_labs(lab, maximum))
    except db.PlanConflict as exc:
        return dashboard(requested_plan(plan_id), plan_error=str(exc))
    except ValueError as exc:
        return plans_page(editing=plan, error=str(exc), discipline=discipline,
                          rows=list(zip_longest(lab, maximum, fillvalue="")))
    return RedirectResponse(f"/plans/{plan_id}", status_code=303)


@app.post("/plans/{plan_id}/students")
def add_students(plan_id: int, students: str = Form(""), roster: UploadFile | None = File(None),
                 roster_version: str | None = Form(None)):
    plan = requested_plan(plan_id)
    try:
        names = gradebook.parse_students(students, roster)
        if not names:
            raise ValueError("Введите имена или выберите файл со списком группы.")
        added = db.add_students(plan_id, names, roster_version)
    except ValueError as exc:
        return dashboard(plan, error=str(exc), students=students, reselect=bool(roster))
    return RedirectResponse(f"/plans/{plan_id}?added={added}", status_code=303)


@app.post("/plans/{plan_id}/students/remove")
def remove_student(plan_id: int, student: str = Form(""), confirm: str = Form(""),
                   roster_version: str = Form("")):
    try:
        if confirm != "remove":
            raise ValueError("Подтвердите удаление записи из всех ведомостей группы.")
        db.remove_empty_student(plan_id, student, roster_version)
    except ValueError as exc:
        return dashboard(requested_plan(plan_id), remove_error=str(exc))
    return RedirectResponse(f"/plans/{plan_id}?removed=true", status_code=303)


@app.get("/plans/{plan_id}/export")
def export_plan(plan_id: int):
    plan = requested_plan(plan_id)
    summary = plan_summary(plan, db.summary_checks(plan_id), db.decisions())
    return Response(gradebook.export_csv(plan, summary), media_type="text/csv", headers={
        "Content-Disposition": f'attachment; filename="plan-{plan_id}.csv"',
    })


@app.get("/groups", response_class=HTMLResponse)
def groups(group: str | None = None):
    names = sorted({c["cohort"] for c in db.all_checks() if c["cohort"] and c["grading"] is None},
                   key=str.casefold)
    if group is not None and group not in names:
        raise HTTPException(404)
    selected = group or (names[0] if names else None)
    checks = db.group_checks(selected) if selected else []
    return render("groups.html", groups=names, selected=selected, checks=checks,
                  summary=group_summary(checks, db.marks()))


@app.get("/groups/export")
def export_group(group: str):
    checks = db.group_checks(group)
    if not checks:
        raise HTTPException(404)
    summary = group_summary(checks, db.marks())
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";")
    writer.writerow(["Группа", "Студент", "Работ в группе", "Сдано", "Оценено",
                     "Работ с совпадениями без оценки", "Рекомендация", "Статус"])
    for row in summary["rows"]:
        # Имена приходят из ZIP и формы. В Excel они должны оставаться текстом.
        names = [("'" + name) if name.lstrip().startswith(("=", "+", "-", "@")) else name
                 for name in (group, row["student"])]
        writer.writerow([*names, len(summary["labs"]), row["submitted"], row["marked"],
                         row["pending"], row["grade"], row["status"]])
    return Response(output.getvalue().encode("utf-8-sig"), media_type="text/csv", headers={
        "Content-Disposition": 'attachment; filename="group-grades.csv"',
    })

@app.get("/groups/pair", response_class=HTMLResponse)
def group_pair(left: int, right: int, a: str, b: str):
    first, second = db.get(left), db.get(right)
    if (not first or not second or not first.get("group") or not first.get("lab")
            or first.get("grading") == "quick" or first.get("grading") != second.get("grading")
            or first.get("plan_id") != second.get("plan_id")
            or first["group"] != second.get("group")
            or first["lab"].strip().casefold() != (second.get("lab") or "").strip().casefold()
            or a == b):
        raise HTTPException(404)
    entries = []
    for check, student in ((first, a), (second, b)):
        work = next((w for w in check["works"] if w["student"] == student and accepted(w)), None)
        if work is None:
            raise HTTPException(404)
        entries.append((check, work))
    pair = AttemptComparator().compare(*entries)
    result = comparison_context(*entries, pair)
    return render("pair.html", c=result, v=pair_view(result, a, b), attempts=[left, right])


def pair_view(c: dict, a: str, b: str) -> dict:
    p = next((p for p in c["pairs"] if {p["a"], p["b"]} == {a, b}), None)
    if p is None:
        raise HTTPException(404)
    a, b = p["a"], p["b"]
    works = {w["student"]: w for w in c["works"]}
    templates = {(f["lang"], f["text"]) for f in c.get("template_source", {}).get("code", [])}

    def files(student, lines):
        out = []
        for f in works[student]["files"]:
            marked = set(lines.get(f["path"], []))
            rows = [(i, l, i in marked) for i, l in enumerate(f["text"].splitlines(), 1)]
            out.append({"path": f["path"], "lang": f["lang"], "rows": rows,
                        "template": (f["lang"], f["text"]) in templates,
                        "n": sum(1 for r in rows if r[2]), "total": len(rows)})
        return out
    details = p["details"]
    reports = []
    for student, spans in zip((a, b), details.get("report_spans", ([], []))):
        work = works[student]
        text = work.get("report_text", "")
        notes = work.get("report_notes")
        if notes is None and (details.get("report_counts") or {}).get("lemmatized"):
            notes = inspect_text(text)
        upload = c.get("sources", {}).get(student, {"name": c.get("name"), "id": c.get("id")})
        reports.append(dict(work, upload=upload, previews=previews(text, spans, notes or {})))
    return {"p": p, "a": a, "b": b, "fa": files(a, details["lines_a"]),
            "fb": files(b, details["lines_b"]), "reports": reports,
            "group": c.get("group"), "discipline": c.get("discipline"), "lab": c.get("lab")}

@app.get("/check/{cid}/pair", response_class=HTMLResponse)
def pair(cid: int, a: str, b: str):
    c = db.get(cid)
    if not c: raise HTTPException(404)
    return render("pair.html", c=c, v=pair_view(c, a, b))

@app.post("/check/{cid}/delete")
def delete(cid: int):
    if not db.delete(cid):
        return missing_check()
    return RedirectResponse("/", status_code=303)
