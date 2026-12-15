"""Ввод обязательных работ, список группы и выгрузка ведомости БРС."""
import csv
import hashlib
import io
import json
import re
from difflib import get_close_matches
from pathlib import Path
from unicodedata import normalize

from . import db

ROSTER_LIMIT = 1024 * 1024


def _suspicion(text):
    if re.search(r"[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f\ufffd]", text):
        return "Есть управляющие или нечитаемые символы"
    first = text.lstrip()[0]  # Загрузчик уже исключил пустой текст.
    if not text.strip(first + " \r\n\t\f") and text.count(first) >= 4:
        return "Повторяется один символ"
    # Повторяющийся блок байтов тоже может читаться как обычные буквы.
    # Проверяем весь материал, чтобы строка-разделитель не скрыла полезный текст.
    body = text.strip()
    for width in range(2, min(16, len(body) // 4) + 1):
        count, tail = divmod(len(body), width)
        if not tail and body.startswith(body[:width] * 4) and body == body[:width] * count:
            return "Повторяется один и тот же фрагмент"
    if not re.search(r"[^\W_]", text):
        return "Нет букв и цифр"


class MaterialReview:
    """Повторяем проверку при сохранении, до выбора отчёта и сравнения работ."""

    def __init__(self, plan_id, confirmations):
        self.plan_id = plan_id
        self.confirmations = set(confirmations)
        self.warnings = []

    def check(self, student, path, text):
        reason = _suspicion(text)
        if not reason:
            return
        identity = json.dumps([self.plan_id, student, path]).encode()
        digest = hashlib.sha256(identity)
        digest.update(text.encode())
        token = digest.hexdigest()
        confirmed = token in self.confirmations
        self.warnings.append(dict(student=student, path=path, reason=reason, token=token,
                                  excerpt=repr(text.strip()[:160]), confirmed=confirmed))
        if not confirmed:
            raise ValueError(f"{reason}. Файл пропущен без подтверждения.")

    def stale(self):
        return bool(self.confirmations - {item["token"] for item in self.warnings})


def parse_labs(names, maxima):
    if len(names) != len(maxima):
        raise ValueError("Для каждой лабораторной укажите название и максимум баллов.")
    labs = []
    for number, (name, value) in enumerate(zip(names, maxima), 1):
        if not name.strip() or len(name) > 80:
            raise ValueError(f"Строка {number}. Укажите название длиной до 80 символов.")
        if not value.isascii() or not value.isdecimal() or len(value) > len(str(db.SQLITE_MAX_INT)):
            raise ValueError(f"Строка {number}. Введите целое число баллов от 0 до {db.SQLITE_MAX_INT}.")
        labs.append(dict(name=name, maximum=int(value)))
    return labs


def _file_names(upload):
    suffix = Path(upload.filename).suffix.lower()
    if suffix not in (".csv", ".txt"):
        raise ValueError("Загрузите список группы в файле TXT или CSV.")
    data = upload.file.read(ROSTER_LIMIT + 1)
    if len(data) > ROSTER_LIMIT:
        raise ValueError("Список группы больше 1 МиБ. Разделите его на части.")
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("Сохраните список группы в кодировке UTF-8.") from None
    if not content.strip():
        raise ValueError("Файл со списком группы пуст.")
    if suffix == ".txt":
        return content.splitlines()
    names = []
    try:
        for row in csv.reader(io.StringIO(content, newline=""), delimiter=";", strict=True):
            if not row:
                continue
            if len(row) != 1 or any(c in row[0] for c in ",\n\r"):
                raise ValueError("В CSV нужен один столбец без заголовка, по одному имени в строке.")
            names.append(row[0])
    except csv.Error:
        raise ValueError("Проверьте кавычки и формат списка CSV.") from None
    if not any(name.strip() for name in names):
        raise ValueError("Файл со списком группы пуст.")
    return names


def parse_students(text, upload):
    lines = text.splitlines()
    if upload and upload.filename:
        lines.extend(_file_names(upload))
    students = set()
    for line in lines:
        name = normalize("NFC", line.strip())
        if not name:
            continue
        if name in students:
            raise ValueError(f"Имя «{name}» повторяется. Для полных тёзок добавьте разные номера.")
        students.add(name)
    return students


def _name_key(name):
    # Только для подсказки. В базе остаются точные написания, включая номера тёзок.
    return " ".join(sorted(re.findall(r"[^\W_]+", normalize("NFC", name).casefold().replace("ё", "е"))))


def batch_peers(names):
    """По одному примеру другого написания на каждое спорное имя в загрузке."""
    first, peers = {}, {}
    for name in names:
        key = _name_key(name)
        other = first.setdefault(key, name)
        if key and name != other:
            peers.setdefault(other, name)
            peers[name] = other
    return peers


def suggest_students(items, roster):
    by_key = {}
    known = set(roster)
    for name in roster:
        by_key.setdefault(_name_key(name), []).append(name)
    for item in items:
        name = item["student"]
        key = _name_key(name)
        suggestions = []
        if name not in known and key:
            suggestions = by_key.get(key, [])
            if not suggestions and 5 <= len(key) <= 100:
                for other in get_close_matches(key, by_key, n=3, cutoff=.84):
                    suggestions.extend(by_key[other])
        item["suggestions"] = suggestions


def match_students(result, choices, roster, *, confirm_similar=False):
    """Переносим только явные решения по именам из этой загрузки и списка группы."""
    known = set(roster)
    incoming = {w["student"] for w in result["works"]}
    peers = batch_peers(incoming) if result["grading"] == "brs" else {}
    mapping = {}
    for raw in choices:
        if not raw:
            continue
        try:
            pair = json.loads(raw)
        except (ValueError, RecursionError):
            raise ValueError("Проверьте сопоставление имён.") from None
        if not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str):
            raise ValueError("Проверьте сопоставление имён.")
        source, target = pair
        separate = target is None and (confirm_similar or source in peers)
        if (source not in incoming or source in mapping or
                source in known and not (source in peers and separate) or
                not separate and (not isinstance(target, str) or target not in known)):
            raise ValueError("Имена изменились. Повторите предпросмотр и выберите студента из списка группы.")
        mapping[source] = source if separate else target
    if peers.keys() - mapping.keys():
        raise ValueError("В загрузке есть похожие имена. Подтвердите каждого автора. "
                         "Для одной работы соберите файлы в папке одного студента в ZIP.")
    if confirm_similar:
        undecided = [dict(student=name) for name in incoming - known - mapping.keys()]
        suggest_students(undecided, roster)
        if any(item["suggestions"] for item in undecided):
            raise ValueError("В группе есть похожие имена. Выберите студента или «Оставить отдельно».")
    if len({mapping.get(name, name) for name in incoming}) != len(incoming):
        raise ValueError("Две работы одной загрузки нельзя отнести к одному студенту.")
    for work in result["works"]:
        name = work["student"]
        if name in mapping and mapping[name] != name:
            work.update(original_student=name, student=mapping[name])
    for pair in result["pairs"]:
        for side in ("a", "b"):
            pair[side] = mapping.get(pair[side], pair[side])


def _excel_text(value):
    # Имена, дисциплины и даже названия работ могут начинаться со знака формулы.
    return "'" + value if value.lstrip().startswith(("=", "+", "-", "@")) else value


def export_csv(plan, summary):
    output = io.StringIO(newline="")
    writer = csv.writer(output, delimiter=";")
    labs = summary["labs"]
    titles = [f"{lab['name']} (макс. {lab['maximum']})" for lab in labs]
    writer.writerow(["Группа", "Дисциплина", "Студент", *map(_excel_text, titles),
                     "Баллы", "Процент баллов", "Зачтено", "Досдать", "Проверить", "Рекомендация"])
    for row in summary["rows"]:
        results = [cell["status"] if cell["points"] is None else f"Зачтено · {cell['points']}/{lab['maximum']}"
                   for lab, cell in zip(labs, row["cells"])]
        # «1 из 5» сохраняет смысл при открытии CSV в Excel без превращения в дату.
        writer.writerow(map(_excel_text, [
            plan["group"], plan["discipline"], row["student"], *results,
            f"{row['total']} из {summary['maximum']}", row["percent"], f"{row['passed']} из {len(labs)}",
            ", ".join(row["missing"]) or "—", ", ".join(row["pending"]) or "—",
            row["recommendation"],
        ]))
    return output.getvalue().encode("utf-8-sig")
