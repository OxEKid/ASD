"""Сводка отчётов, ведомость БРС и архивные рекомендации по шкале 2–5."""
from collections import defaultdict
from itertools import combinations
from . import analyzer

DEFAULT_SCALE = (60, 75, 90)


def recommend(total, maximum, missing, pending, scale):
    """Рекомендация по принятой работе без округления на границе."""
    if pending:
        return "Проверить"
    if missing:
        return "Досдать"
    if not maximum:
        return "Зачёт"
    return str(2 + sum(total * 100 >= threshold * maximum for threshold in scale))


def report_summary(check):
    works = {w["student"]: w for w in check["works"]}
    scores = defaultdict(list)
    for pair in check["pairs"]:
        if pair["text"] is not None:
            scores[pair["a"]].append(pair)
            scores[pair["b"]].append(pair)
    threshold = check["config"]["text_threshold"]
    rows = []
    for work in check["works"]:
        comparisons = scores[work["student"]]
        closest = max(comparisons, key=lambda pair: pair["text"], default=None)
        if work.get("report_status") == "Текст не извлечён":
            status = "Текст не извлечён"
        elif not work["report"]:
            status = "Отчёт отсутствует"
        elif not work["report_text"].strip():
            status = "Текст не извлечён"
        elif not comparisons:
            status = "Принят, нет сопоставимой пары"
        else:
            status = "Сравнён"
        peers = []
        for pair in comparisons:
            peer = pair["b"] if pair["a"] == work["student"] else pair["a"]
            peers.append(dict(student=peer, report=works[peer]["report"], pair=pair))
        notes = work.get("report_notes", {}).get("symbols", [])
        text = work.get("report_text", "")
        examples = [dict(context=text[max(0, start-12):min(len(text), end+12)],
                         point=f"U+{ord(text[start]):04X}", kind=kind)
                    for start, end, kind in notes[:5]]
        rows.append(dict(work, status=status, closest=closest, compared=len(comparisons),
                         peers=sorted(peers, key=lambda x: x["student"].casefold()),
                         unusual=len(notes), examples=examples,
                         flagged=sum(pair["text"] >= threshold for pair in comparisons)))
    pairs = sorted((p for p in check["pairs"] if p["text"] is not None),
                   key=lambda p: p["text"], reverse=True)
    return {
        "rows": rows,
        "pairs": pairs,
        "submitted": sum(bool(row["report_text"].strip()) for row in rows),
        "compared": sum(bool(row["compared"]) for row in rows),
        "flagged": sum(p["text"] >= threshold for p in pairs),
    }




def accepted(work):
    """Старые проверки сохраняют принятый код и извлечённый текст."""
    if "accepted" in work:
        return work["accepted"]
    code = (f.get("text") or "" for f in work.get("files", []))
    return bool((work.get("report_text") or "").strip()) or any(s.strip() and "\0" not in s for s in code)


class AttemptComparator:
    """Повторно использует разбор каждой работы при сравнении разных загрузок."""
    def __init__(self):
        self.templates = {}
        self.prepared = {}

    def compare(self, left, right):
        newer = max((left, right), key=lambda entry: entry[0]["id"])[0]
        config = newer["config"]
        sources = {}
        for check, work in (left, right):
            source = check.get("template_source", {})
            if source.get("code") or source.get("reports"):
                sources[check["id"]] = source
        modern = newer.get("report_method") == "ru_lemma_v1"
        use_traces = newer.get("code_method") == analyzer.CODE_METHOD
        use_behavior = use_traces or newer.get("code_method") == "python_behavior_v1"
        use_operations = use_behavior or newer.get("code_method") == "python_operations_v1"
        policy = (config["k"], config["window"], config["shingle"], modern,
                  use_operations, use_behavior, use_traces, tuple(sorted(sources)))
        if policy not in self.templates:
            self.templates[policy] = analyzer.exclusions(config, sources.values(), modern)
        features = []
        for check, work in (left, right):
            key = (check["id"], work["student"], policy)
            if key not in self.prepared:
                self.prepared[key], _ = analyzer.prepare_work(
                    work, config, self.templates[policy], modern, use_operations, use_behavior, use_traces)
            features.append(self.prepared[key])
        return analyzer.compare_pair(left[1]["student"], right[1]["student"], *features, config)


def comparison_context(left, right, pair):
    entries = [left, right]
    # При сравнении разных загрузок исключены шаблоны из обеих.
    code = [f for c, _ in entries for f in c.get("template_source", {}).get("code", [])]
    return dict(works=[w for _, w in entries], pairs=[pair], group=left[0].get("group"),
                discipline=left[0].get("discipline"), plan_id=left[0].get("plan_id"),
                template_source={"code": code},
                lab=left[0].get("lab"), name=f"{left[0].get('group') or ''} · {left[0].get('lab') or ''}",
                sources={w["student"]: {"name": c.get("name"), "id": c["id"]} for c, w in entries})


def _match_metrics(pair, check):
    """Пороги самой пары, а для старых записей — настройки её проверки."""
    details = pair.get("details", {})
    config = check.get("config", {})
    code, text = pair.get("code_total"), pair.get("text")
    code_limit = details.get("code_threshold", config.get("code_threshold"))
    text_limit = details.get("text_threshold", config.get("text_threshold"))
    return dict(code_total=code, text=text,
                code_hit=code is not None and code_limit is not None and code >= code_limit,
                text_hit=text is not None and text_limit is not None and text >= text_limit)


def _attempts(checks, detail_check=None):
    """Сравниваем последние принятые работы. Отклонённые остаются в истории."""
    labs = {}
    students = defaultdict(lambda: defaultdict(list))
    latest = defaultdict(dict)
    archived_flags = {}
    for check in sorted(checks, key=lambda item: item["id"]):
        cid = check["id"]
        lab = (check.get("lab") or "").strip()
        key = (check.get("plan_id"), lab.casefold()) if lab else ("legacy", cid)
        labs.setdefault(key, lab or f"Без лабораторной (№{cid})")
        for pair in check["pairs"]:
            if pair["flag"]:
                archived_flags[(cid, *sorted((pair["a"], pair["b"])))] = pair
        for work in check["works"]:
            student = work["student"]
            ok = accepted(work)
            if ok:
                latest[key][student] = (check, work)
            students[student][key].append(dict(
                cid=cid, accepted=ok,
                code=work.get("file_count", len(work.get("files", []))),
                report=work.get("has_report", bool(work.get("report_text", "").strip())),
            ))

    comparator = AttemptComparator()
    flagged_by_student = defaultdict(list)
    flags = []
    for key, entries in latest.items():
        for a, b in combinations(sorted(entries), 2):
            left, right = entries[a], entries[b]
            cid_a, cid_b = left[0]["id"], right[0]["id"]
            if cid_a == cid_b:
                pair = archived_flags.get((cid_a, a, b))
            else:
                pair = comparator.compare(left, right)
            if pair and pair["flag"]:
                ref = dict(a=a, b=b, cid_a=cid_a, cid_b=cid_b, score=pair["score"], lab=labs[key])
                if left[0].get("grading") == "brs":
                    ref.update(_match_metrics(pair, left[0] if cid_a >= cid_b else right[0]))
                if cid_a != cid_b and detail_check in (cid_a, cid_b):
                    ref["comparison"] = comparison_context(left, right, pair)
                flags.append(ref)
                flagged_by_student[key, a].append(ref)
                flagged_by_student[key, b].append(ref)
    return labs, students, flagged_by_student, flags


def _current(history):
    return next((attempt for attempt in reversed(history) if attempt["accepted"]), None)


def _points_percent(total, maximum):
    if not maximum:
        return "—"
    # Округляем до десятых долей процента, не теряя точность при делении.
    whole, decimal = divmod((1000 * total + maximum // 2) // maximum, 10)
    return f"{whole},{decimal} %" if decimal else f"{whole} %"


def _lab_progress(rows, index):
    counts = dict.fromkeys(("Зачтено", "Не проверено", "Не зачтено", "Ошибка загрузки", "Не сдано"), 0)
    total = graded = 0
    for row in rows:
        cell = row["cells"][index]
        counts[cell["status"]] += 1
        if cell["points"] is not None:
            graded += 1
            total += cell["points"]
    average = "—"
    if graded:
        whole, fraction = divmod((100 * total + graded // 2) // graded, 100)
        average = f"{whole},{fraction:02d}".rstrip("0").rstrip(",")
    return dict(counts=counts, graded=graded, total=total, average=average)


def plan_summary(plan, checks, decisions):
    """Одна ведомость для экрана и CSV, включая незагруженные лабораторные."""
    labs = plan["labs"]
    maximum = sum(lab["maximum"] for lab in labs)
    grades = dict.fromkeys(("5", "4", "3", "2", "Зачёт"), 0)
    relevant = [c for c in checks if c.get("grading") == "brs" and c.get("plan_id") == plan["id"]]
    _, students, flagged_by_student, flags = _attempts(relevant)
    for student in plan["students"]:
        students.setdefault(student, {})

    rows = []
    reports = 0
    for student, attempts in sorted(students.items(), key=lambda item: item[0].casefold()):
        cells, missing, pending = [], [], []
        total = passed = 0
        for lab in labs:
            key = (plan["id"], lab["name"].casefold())
            history = attempts.get(key, [])
            for attempt in history:
                decision = decisions.get((attempt["cid"], student), {})
                attempt.update(decision=decision.get("decision", ""), points=decision.get("points"))
            current = _current(history)
            points = None
            if current is None:
                status = "Ошибка загрузки" if history else "Не сдано"
                missing.append(lab["name"])
            else:
                reports += current["report"]
                if current["decision"] == "pass":
                    status = "Зачтено"
                    passed += 1
                    points = current["points"]
                    total += points
                elif current["decision"] == "fail":
                    status = "Не зачтено"
                    missing.append(lab["name"])
                else:
                    status = "Не проверено"
                    pending.append(lab["name"])
            cells.append(dict(history=history, current=current, matches=flagged_by_student[key, student],
                              status=status, points=points))
        recommendation = recommend(total, maximum, missing, pending, plan.get("scale", DEFAULT_SCALE))
        if recommendation in grades:
            grades[recommendation] += 1
        rows.append(dict(student=student, cells=cells, total=total, percent=_points_percent(total, maximum),
                         recommendation=recommendation,
                         passed=passed, complete=bool(labs) and passed == len(labs),
                         missing=missing, pending=pending))
    return dict(rows=rows, labs=labs, maximum=maximum, flagged=len(flags), flags=flags, reports=reports,
                progress=[_lab_progress(rows, i) for i in range(len(labs))],
                pending_count=sum(len(row["pending"]) for row in rows),
                missing_count=sum(len(row["missing"]) for row in rows),
                matched_students=len({flag[side] for flag in flags for side in ("a", "b")}),
                grades=grades, ready=sum(row["complete"] for row in rows))


def group_summary(checks, marks, detail_check=None):
    """Архивная шкала. Баллы БРС не участвуют в рекомендации 2–5."""
    labs, students, flagged_by_student, flags = _attempts(checks, detail_check)
    rows = []
    reports = 0
    for student, attempts in sorted(students.items(), key=lambda item: item[0].casefold()):
        cells = []
        for key in labs:
            history = attempts.get(key, [])
            for attempt in history:
                attempt["mark"] = marks.get((attempt["cid"], student))
            current = _current(history)
            matches = flagged_by_student[key, student]
            cell = dict(history=history, current=current, action=None, matches=matches)
            if current is None:
                cell["reason"] = "Сдача отклонена" if history else "Сдачи нет"
                cell["action"] = history[-1] if history else None
            else:
                reports += current["report"]
                if current["mark"] is None:
                    cell["reason"] = "Разобрать совпадения" if matches else "Выставить оценку"
                    cell["action"] = current
                else:
                    cell["reason"] = "Оценено"
            cells.append(cell)
        scores = [cell["current"]["mark"] for cell in cells
                  if cell["current"] and cell["current"]["mark"] is not None]
        pending = sum(cell["reason"] == "Разобрать совпадения" for cell in cells)
        missing = sum(cell["reason"] == "Сдачи нет" for cell in cells)
        rejected = sum(cell["reason"] == "Сдача отклонена" for cell in cells)
        grade = None
        if pending:
            status = "Разобрать совпадения"
        elif rejected:
            status = "Проверить отклонённые сдачи"
        elif missing:
            status = "Уточнить отсутствующие сдачи"
        elif len(scores) != len(labs):
            status = "Выставить оценки за работы"
        else:
            grade = (2 * sum(scores) + len(scores)) // (2 * len(scores))
            status = "Готово к выставлению"
        rows.append(dict(student=student, cells=cells, grade=grade, status=status,
                         marked=len(scores), pending=pending, missing=missing, rejected=rejected,
                         submitted=len(labs)-missing-rejected))

    distribution = {grade: sum(row["grade"] == grade for row in rows) for grade in range(2, 6)}
    return dict(rows=rows, labs=list(labs.values()), flagged=len(flags), flags=flags, reports=reports,
                distribution=distribution, ready=sum(distribution.values()))
