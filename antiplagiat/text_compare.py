"""Модуль 4. Сравнение текстовых отчётов.
Ответственный: Каныгин К. К.

Собственный конвейер обработки отчётов:
  1. извлечение текста из DOCX (python-docx), PDF (PyMuPDF) и TXT;
  2. нормализация: один регистр, без пунктуации и лишних пробелов;
  3. исключение абзацев из предоставленных преподавателем шаблонов;
  4. разбиение на шинглы (перекрывающиеся фрагменты из n слов);
  5. отпечатки шинглов через hashlib и сравнение наборов отпечатков.
"""
from __future__ import annotations
import hashlib, io, re, zipfile
from collections import Counter
from dataclasses import dataclass
from xml.etree import ElementTree as ET
from . import report_language

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

def extract_text(name: str | None, data: bytes | None) -> str:
    if not name or data is None:
        return ""
    low = name.lower()
    try:
        if low.endswith(".docx"):
            try:
                import docx  # python-docx
                d = docx.Document(io.BytesIO(data))
                parts = [p.text for p in d.paragraphs]
                for t in d.tables:
                    for row in t.rows:
                        parts.append(" ".join(c.text for c in row.cells))
                return "\n".join(p for p in parts if p.strip())
            except ImportError:
                root = ET.fromstring(zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml"))
                paras = ["".join(t.text or "" for t in p.iter(W + "t")) for p in root.iter(W + "p")]
                return "\n".join(p for p in paras if p.strip())
        if low.endswith(".pdf"):
            try:
                import pymupdf
            except ImportError:
                try:
                    import fitz as pymupdf
                except ImportError:
                    from pypdf import PdfReader
                    return "\n".join((pg.extract_text() or "") for pg in PdfReader(io.BytesIO(data)).pages)
            with pymupdf.open(stream=data, filetype="pdf") as doc:
                return "\n".join(page.get_text() for page in doc)
        if low.endswith(".txt"):
            for enc in ("utf-8-sig", "cp1251"):
                try:
                    return data.decode(enc)
                except UnicodeDecodeError:
                    pass
    except Exception:
        return ""
    return ""

def _norm(s: str) -> str:
    return " ".join(re.findall(r"[a-zа-яё0-9]+", s.lower().replace("ё", "е")))

def paragraphs(text: str) -> list[str]:
    return [p for p in (_norm(x) for x in re.split(r"\n+", text)) if p]

def find_templates(all_texts: list[str], share: float = 0.5, template_texts: list[str] = ()) -> set[str]:
    """Шаблонные абзацы: из файлов шаблонов и те, что встречаются у доли работ >= share."""
    res = {p for t in template_texts for p in paragraphs(t)}
    if len(all_texts) >= 3:
        cnt = Counter(p for t in all_texts for p in set(paragraphs(t)))
        res |= {p for p, c in cnt.items() if c / len(all_texts) >= share}
    return res

def _fp(sh: tuple) -> int:
    return int.from_bytes(hashlib.md5(" ".join(sh).encode()).digest()[:8], "big")

def words(text: str, templates: set[str]) -> list[str]:
    return [w for p in paragraphs(text) if p not in templates for w in p.split()]

def positioned_words(text, templates, modern=True):
    words, positions = [], []
    section = 0
    pattern = report_language.WORD if modern else re.compile(r"[a-zа-яё0-9]+", re.I)
    for line in re.finditer(r"[^\n]+", text):
        begin = len(words)
        for word in pattern.finditer(line.group()):
            raw = word.group()
            words.append(report_language.normal_word(raw) if modern else raw.lower().replace("ё", "е"))
            positions.append((line.start() + word.start(), line.start() + word.end(), section))
        if templates and " ".join(words[begin:]) in templates:
            del words[begin:]
            del positions[begin:]
            section += 1
    return words, positions


def supplied_templates(reports, modern):
    if not modern:
        return find_templates([], template_texts=reports)
    result = set()
    for report in reports:
        for line in report.split("\n"):
            normalized = " ".join(report_language.normal_word(w.group())
                                  for w in report_language.WORD.finditer(line))
            if normalized:
                result.add(normalized)
    return result


@dataclass
class ReportIndex:
    words: list
    positions: list
    hashes: list
    unique: set
    original: str
    size: int
    modern: bool


def build_index(words, positions, n, original="", modern=True):
    hashes = []
    for i in range(len(words) - n + 1):
        # Шингл не может пересечь исключённый абзац-шаблон.
        if modern and positions and positions[i][2] != positions[i+n-1][2]:
            hashes.append(None)
        else:
            hashes.append(_fp(words[i:i+n]))
    return ReportIndex(words, positions, hashes, set(hashes) - {None}, original, n, modern)


def matched_ranges(index, common):
    ranges = []
    for start, digest in enumerate(index.hashes):
        if digest not in common:
            continue
        end = start + index.size
        if ranges and start < ranges[-1][1]:
            ranges[-1][1] = end
        else:
            ranges.append([start, end])
    return ranges


def compare_indexes(left, right):
    common = left.unique & right.unique
    counts = dict(left=len(left.unique), right=len(right.unique), shared=len(common), size=left.size,
                  lemmatized=left.modern)
    denominator = min(counts["left"], counts["right"])
    result = {"similarity": round(len(common) / denominator, 4) if denominator else None,
              "counts": counts, "fragments": [], "spans": [[], []]}
    if not common:
        return result
    for side, index in enumerate((left, right)):
        ranges = matched_ranges(index, common)
        if index.positions:
            spans = result["spans"][side]
            for start, end in ranges:
                # Для сохранённых старых настроек диапазон может пересекать шаблон.
                for i in range(start, end):
                    begin, finish, section = index.positions[i]
                    if i == start or section != index.positions[i-1][2]:
                        spans.append([begin, finish])
                    else:
                        spans[-1][1] = finish
        if side == 0:
            longest = sorted((r for r in ranges if r[1]-r[0] >= 6),
                             key=lambda r: r[1]-r[0], reverse=True)[:8]
            for start, end in longest:
                if index.original:
                    begin, finish = index.positions[start][0], index.positions[end-1][1]
                    snippet = index.original[begin:min(finish, begin+360)]
                    if finish - begin > 360:
                        snippet += "…"
                else:
                    snippet = " ".join(index.words[start:end])
                result["fragments"].append(snippet)
    return result


def compare(wa: list[str], wb: list[str], n: int = 4, positions=None) -> dict:
    pa, pb = positions or ([], [])
    return compare_indexes(build_index(wa, pa, n), build_index(wb, pb, n))
