"""Загрузка работ и настроек из ZIP без извлечения файлов на диск."""
from __future__ import annotations

import csv
import io
import json
import re
import stat
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import PurePosixPath, PureWindowsPath
from unicodedata import normalize

from . import text_compare
from .tokens import IDE_FILES

CODE_EXT = {".py": "python", ".cpp": "cpp", ".cc": "cpp", ".c": "cpp",
            ".h": "cpp", ".hpp": "cpp", ".java": "java"}
REPORT_EXT = {".docx", ".pdf", ".txt"}
TEMPLATE_DIRS = {"_template", "_templates", "_шаблон", "_шаблоны"}
JUNK = {"__macosx", ".ds_store", "thumbs.db", "desktop.ini"}
DEFAULT_CONFIG = {
    "k": 5, "window": 4, "shingle": 4, "code_threshold": 0.50, "text_threshold": 0.40,
    "template_share": 0.5, "ignore": ["__pycache__", ".idea", ".vscode", "cmake-build-debug"],
    "max_file_size_mb": 20,
}
MAX_FILES = 4000
MAX_UNPACKED = 128 * 1024**2
MAX_UPLOAD = 48 * 1024**2
META = {"config.json", "labels.csv"}
FLAT_SERVICE_SUFFIX = re.compile(
    r"(?:lab|лаб)\d*|(?:lr|лр|part|часть)\d+|main|code|код|src|utils|helpers?|solution|решение|report|otchet|отч[её]т",
    re.I,
)


@dataclass
class CodeFile:
    path: str
    lang: str
    text: str


@dataclass
class Template:
    code: list[CodeFile] = field(default_factory=list)
    reports: list[str] = field(default_factory=list)


@dataclass
class Work:
    student: str
    code: list[CodeFile] = field(default_factory=list)
    report_name: str | None = None
    report_text: str = ""
    report_status: str = "Отчёт отсутствует"
    errors: list[str] = field(default_factory=list)


@dataclass
class Budget:
    files: int = 0
    size: int = 0

    def reserve(self, infos):
        self.files += len(infos)
        self.size += sum(info.file_size for info in infos)
        if self.files > MAX_FILES or self.size > MAX_UNPACKED:
            raise ArchiveLimit("Превышен лимит числа записей или распакованного объёма ZIP")


class ArchiveLimit(ValueError):
    pass


def percent_fraction(value):
    """Проценты формы и старого config.json. 96,42 % должно дать ровно тот же float, что 0.9642."""
    return float(Decimal(str(value)) / 100)


def configuration(raw):
    if not isinstance(raw, dict):
        raise ValueError("config.json должен содержать объект")
    cfg = dict(DEFAULT_CONFIG)
    allowed = set(cfg) | {"threshold_code", "threshold_text", "shingle_size", "labels"}
    unknown = set(raw) - allowed
    if unknown:
        raise ValueError(f"неизвестные параметры: {', '.join(sorted(unknown))}")
    for old, new in (("threshold_code", "code_threshold"), ("threshold_text", "text_threshold"),
                     ("shingle_size", "shingle")):
        if old in raw and new not in raw:
            value = raw[old]
            if type(value) not in (int, float):
                raise ValueError(f"{old}: ожидается число")
            cfg[new] = percent_fraction(value) if old.startswith("threshold") else value
    cfg.update({key: raw[key] for key in cfg if key in raw})
    for key in ("code_threshold", "text_threshold", "template_share", "max_file_size_mb"):
        value = cfg[key]
        lower = 0.000001 if key == "max_file_size_mb" else 0
        upper = 20 if key == "max_file_size_mb" else 1
        if type(value) not in (int, float) or not lower <= value <= upper:
            raise ValueError(f"{key}: допустим диапазон {lower}–{upper}")
    for key in ("k", "window", "shingle"):
        if type(cfg[key]) is not int or not 1 <= cfg[key] <= 128:
            raise ValueError(f"{key}: ожидается целое число от 1 до 128")
    if not isinstance(cfg["ignore"], list) or not all(isinstance(x, str) for x in cfg["ignore"]):
        raise ValueError("ignore: ожидается список имён")
    return cfg


def read_labels(raw):
    reader = csv.DictReader(io.StringIO(raw, newline=""), strict=True)
    out = {}
    try:
        fields = reader.fieldnames or []
        columns = set(fields)
        by_pair = {"pair_id", "expected"} <= columns
        by_student = {"student_a", "student_b", "label"} <= columns
        if len(columns) != len(fields) or not (by_pair or by_student):
            raise ValueError("разметка пропущена. В заголовке нужны столбцы "
                             "student_a,student_b,label или pair_id,expected без повторов")
        for row in reader:
            if by_pair:
                a, _, b = (row["pair_id"] or "").partition("-")
                label = row["expected"]
            else:
                a, b, label = row["student_a"], row["student_b"], row["label"]
            if a and b and label is not None:
                key = "|".join(sorted(normalize("NFC", s.strip()) for s in (a, b)))
                out[key] = label.strip() in {"1", "copy", "заимствование"}
    except csv.Error as exc:
        raise ValueError("разметка пропущена. Проверьте формат CSV и кавычки в полях") from exc
    return out


def _name(info):
    name = info.orig_filename
    if not info.flag_bits & 0x800:
        name = name.encode("cp437").decode("cp866")
    # Приводим к NFC до определения папок, авторов и вложенных архивов.
    name = normalize("NFC", name).replace("\\", "/")
    while name.startswith("./"):
        name = name[2:]
    return name


def _safe(name):
    parts = name.rstrip("/").split("/")
    return (not PureWindowsPath(name).anchor
            and all(part and not part.endswith((".", " "))
                    and not PureWindowsPath(part).is_reserved()
                    and not any(ord(c) < 32 or c in '<>:"|?*' for c in part) for part in parts))


def _decode(data):
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("не удалось прочитать текст в UTF-8 или Windows-1251")


def _entries(archive, budget):
    infos = archive.infolist()
    budget.reserve(infos)
    return [(_name(info), info) for info in infos]


def _reserved(stem):
    # Начальное подчёркивание допустимо в имени, но «_main.py» не называет автора.
    return (stem.lower() in TEMPLATE_DIRS | JUNK or stem in DEFAULT_CONFIG["ignore"]
            or stem == "_" or stem.startswith("_") and bool(FLAT_SERVICE_SUFFIX.fullmatch(stem[1:])))


def _flat_student(stem):
    """Отделяем только последнюю служебную часть, даже если файл сдан один."""
    base, _, suffix = stem.rpartition("_")
    return base if base and FLAT_SERVICE_SUFFIX.fullmatch(suffix) and _safe(base) and not _reserved(base) else stem


def archive_layout(entries, depth):
    """Общая обёртка ZIP; самостоятельные пустые папки тоже обозначают студентов."""
    paths = {name.rstrip("/") for name, _ in entries if _safe(name)
             and not any(part.lower() in JUNK for part in name.split("/"))}
    parents = {parent.as_posix() for path in paths for parent in PurePosixPath(path).parents}
    names = [path.split("/") for path in paths - parents]
    prefix = []
    ambiguous = False
    while names and len({parts[0] for parts in names}) == 1 and all(len(parts) >= 2 for parts in names):
        head = names[0][0]
        rest = [parts[1:] for parts in names]
        if depth is not None:
            if len(prefix) >= depth:
                break
            prefix.append(head)
            names = rest
            continue
        if head.lower() in TEMPLATE_DIRS:
            break
        explicit = any(p[0].lower() in TEMPLATE_DIRS
                       or (len(p) == 1 and PurePosixPath(p[0]).suffix.lower() == ".zip") for p in rest)
        wrapper = re.match(r"^(?:wrapper|group|группа|сдача|работы|отч[её]ты|лр|lr|lab)(?:$|[\d _-])", head, re.I)
        files = [PurePosixPath(p[0]) for p in rest if len(p) == 1]
        meta = any(path.name in META for path in files)
        code = {_flat_student(path.stem) for path in files if path.suffix.lower() in CODE_EXT}
        reports = {path.stem for path in files if path.suffix.lower() in REPORT_EXT}
        if not (explicit or (wrapper and (not files or code or reports or meta))):
            internal = {"src", "source", "code", "reports", "docs", "include", "lib", "tests"}
            flat = {path.stem for path in files if "_" in path.stem}
            authors = code | {_flat_student(stem) for stem in reports}
            named = {name for name in authors if not FLAT_SERVICE_SUFFIX.fullmatch(name)}
            # Настройки могут принадлежать самому проекту. Несколько файлов
            # вроде main.py и utils.py тоже типичны для одной работы.
            ambiguous = (meta or len(flat) > 1 or len(reports) > 1 or len(named) > 1
                         or (not files and any(p[0].lower() not in internal for p in rest))
                         or (len(code) > 1 and not all(FLAT_SERVICE_SUFFIX.fullmatch(s) for s in code)))
            break
        prefix.append(head)
        names = rest
    if depth is not None and depth != len(prefix):
        raise ValueError("На выбранном уровне нет общей папки. Проверьте структуру ZIP.")
    return prefix, {"depth": len(prefix), "ambiguous": ambiguous}


def _report(name, data, budget):
    ext = PurePosixPath(name).suffix.lower()
    if ext == ".docx":
        with zipfile.ZipFile(io.BytesIO(data)) as doc:
            budget.reserve(doc.infolist())
            if "word/document.xml" not in doc.namelist():
                raise ValueError("повреждённый DOCX")
    if ext == ".pdf" and not data.startswith(b"%PDF"):
        raise ValueError("повреждённый PDF")
    if ext == ".txt" and b"\0" in data:
        raise ValueError("TXT содержит нулевой байт. Сохраните отчёт как обычный текст в UTF-8")
    result = text_compare.extract_text(name, data)
    if not result.strip():
        if ext == ".pdf":
            raise ValueError("текст PDF не извлечён. Выберите PDF с доступным текстом или DOCX")
        raise ValueError("текст отчёта не извлечён")
    return result


def collect_files(files):
    """Те же правила имён, что для файлов в корне ZIP."""
    data = io.BytesIO()
    seen = set()
    with zipfile.ZipFile(data, "w") as archive:
        for name, raw in files:
            name = normalize("NFC", name)
            path = PurePosixPath(name)
            if not name or path.name != name or not _safe(name) or not _safe(path.stem):
                raise ValueError("В имени файла есть недопустимые символы. Укажите фамилию студента.")
            if _reserved(path.stem):
                raise ValueError(f"Имя «{path.stem}» служебное. Переименуйте файл по фамилии студента.")
            if path.suffix.lower() not in REPORT_EXT and path.suffix.lower() not in CODE_EXT:
                raise ValueError(f"Файл «{name}» не поддерживается. Выберите отчёты, исходники или один ZIP.")
            if name.casefold() in seen:
                raise ValueError(f"Два файла с именем «{name}». Переименуйте их или разложите по папкам в ZIP.")
            seen.add(name.casefold())
            archive.writestr(name, raw)
            if data.tell() > MAX_UPLOAD:
                raise ValueError("Суммарный размер превышает 48 МиБ. Загрузите работы частями.")
    if data.tell() > MAX_UPLOAD:
        raise ValueError("Суммарный размер превышает 48 МиБ. Загрузите работы частями.")
    return data.getvalue()


def read_submission(data: bytes, student_depth=None, *, keep_suffixes=False, review=None):
    cfg = configuration({})
    works, log, template = {}, [], Template()
    candidates = {}
    suffixes = set()
    budget = Budget()
    layout = {"depth": 0, "ambiguous": False}
    if len(data) > MAX_UPLOAD:
        return [], cfg, ["Слишком большой ZIP-архив"], template, layout

    def reject(message, work=None):
        log.append(message)
        if work is not None:
            work.errors.append(message)

    def visit(archive, entries, prefix=(), owner=None, container=""):
        for name, info in sorted(entries, key=lambda entry: (entry[0].casefold(), entry[0])):
            if not _safe(name) or stat.S_ISLNK(info.external_attr >> 16):
                pieces = name.split("/")
                if pieces[:len(prefix)] == list(prefix):
                    pieces = pieces[len(prefix):]
                first = pieces[0] if pieces else ""
                log_owner = owner
                if log_owner is None and "/" in name and _safe(first):
                    log_owner = works.setdefault(first, Work(first))
                reject(f"{name}: недопустимый путь", log_owner)
                continue
            parts = name.rstrip("/").split("/")
            if parts[:len(prefix)] != list(prefix):
                continue
            parts = parts[len(prefix):]
            if not parts or any(part.lower() in JUNK or part in cfg["ignore"] for part in parts):
                continue
            if owner is None and len(parts) == 1 and parts[0] in META:
                continue
            ext = PurePosixPath(parts[-1]).suffix.lower()
            is_dir = name.endswith("/")
            templated = owner is None and parts[0].lower() in TEMPLATE_DIRS
            if owner:
                student = owner.student
                path = container + "/".join(parts)
            elif len(parts) > 1 or is_dir:
                student = parts[0]
                path = "/".join(parts[1:])
            else:
                stem = PurePosixPath(parts[0]).stem
                student = stem
                if ext != ".zip":
                    if _reserved(stem):
                        reject(f"{name}: служебное имя файла. Укажите имя студента.")
                        continue
                    base = _flat_student(stem)
                    if base != stem:
                        suffixes.add(stem[len(base):])
                        if not keep_suffixes:
                            student = base
                path = parts[0]
                if "_" not in stem and ext not in CODE_EXT and ext not in REPORT_EXT | {".zip"}:
                    reject(f"{name}: неподдерживаемый файл в корне")
                    continue
            work = None if templated else works.setdefault(student, Work(student))
            if is_dir:
                continue
            if parts[-1].lower() in IDE_FILES:
                reject(f"{name}: файл IDE пропущен", work)
                continue
            is_report = ext in REPORT_EXT
            if is_report and work and work.report_status != "Принят":
                work.report_status = "Текст не извлечён"
            try:
                if ext not in CODE_EXT and not is_report and ext != ".zip":
                    raise ValueError("неподдерживаемый формат")
                if not 0 < info.file_size <= cfg["max_file_size_mb"] * 1024**2:
                    raise ValueError("пустой файл" if not info.file_size else "превышен лимит размера файла")
                raw = archive.read(info)
                if ext == ".zip":
                    if owner is not None or templated:
                        raise ValueError("разрешён один уровень вложенного ZIP студента")
                    with zipfile.ZipFile(io.BytesIO(raw)) as nested:
                        visit(nested, _entries(nested, budget), owner=work, container=path + "/")
                elif ext in CODE_EXT:
                    code = _decode(raw)
                    if not code.strip() or "\0" in code:
                        raise ValueError("пустой или повреждённый исходный код")
                    if review and work:
                        review.check(student, path, code)
                    destination = template.code if templated else work.code
                    if any(f.path == path for f in destination) and not templated:
                        index = 2
                        while any(f.path == f"{path} (копия {index})" for f in destination):
                            index += 1
                        path = f"{path} (копия {index})"
                    destination.append(CodeFile(path, CODE_EXT[ext], code))
                else:
                    report = _report(path, raw, budget)
                    if templated:
                        template.reports.append(report)
                    else:
                        if review:
                            work.report_status = "Отчёт пропущен"
                            review.check(student, path, report)
                        candidates.setdefault(student, []).append((path, report))
            except ArchiveLimit:
                raise
            except (ValueError, zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as exc:
                reject(f"{name}: {exc}", work)

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            entries = _entries(archive, budget)
            prefix, layout = archive_layout(entries, student_depth)
            for meta in sorted(META):
                path = "/".join([*prefix, meta])
                matches = [info for name, info in entries if name == path]
                if not matches:
                    continue
                try:
                    if len(matches) != 1 or matches[0].file_size > 1024**2:
                        raise ValueError("дубликат или слишком большой файл настроек")
                    raw = _decode(archive.read(matches[0]))
                    if meta == "config.json":
                        cfg = configuration(json.loads(raw))
                    else:
                        cfg["labels"] = read_labels(raw)
                except (ValueError, zipfile.BadZipFile, RuntimeError, OSError) as exc:
                    reject(f"{meta}: {exc}")
            visit(archive, entries, prefix)
    except (ValueError, zipfile.BadZipFile, OSError) as exc:
        return [], cfg, [f"Не удалось принять архив: {exc}"], Template(), layout

    if suffixes:
        layout["suffixes"] = sorted(suffixes)
        if not keep_suffixes:
            log.append(f"Из имён студентов убраны служебные окончания ({', '.join(layout['suffixes'])}). "
                       "Проверьте список. Если нужны разные правила, создайте в ZIP по папке на студента.")
    for student, work in works.items():
        reports = sorted(candidates.get(student, []))
        if reports:
            work.report_name, work.report_text = reports[0]
            work.report_status = "Принят"
            for path, _ in reports[1:]:
                reject(f"{student}: дополнительный отчёт {path} пропущен", work)
        if not work.code and not work.report_name and not work.errors:
            reject(f"{student}: в папке нет отчётов или исходников", work)
    return sorted(works.values(), key=lambda work: work.student), cfg, log, template, layout


def load_zip(data: bytes):
    return read_submission(data)[:4]

