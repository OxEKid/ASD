"""Подготовка русских слов для поиска и пометки в координатах исходного отчёта."""
import re
from functools import lru_cache

from pymorphy3 import MorphAnalyzer


INVISIBLE = "\u00ad\u200b\u200c\u200d\u2060\ufeff"
WORD = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+(?:[" + INVISIBLE + r"]+[A-Za-zА-Яа-яЁё0-9]+)*")
RUSSIAN = re.compile(r"[а-яё]+")
CYRILLIC = re.compile(r"[А-Яа-яЁё]")
LATIN = re.compile(r"[A-Za-z]")
LOOKALIKE = str.maketrans("ABCEHKMOPTXYaceopxy", "АВСЕНКМОРТХУасеорху")
REMOVE_INVISIBLE = str.maketrans("", "", INVISIBLE)
QUOTE = re.compile(r'«([^«»]+)»|“([^“”]+)”|„([^„“”]+)[“”]|"([^"\n]+)"')
REFERENCE = re.compile(
    r"[ \t]*[,.;:]?[ \t]*(?:\[\s*\d+(?:\s*[,;–\-]\s*(?:[сc]\.\s*)?\d+)*\s*\]"
    r"|\([А-ЯЁA-Z][а-яёa-z-]+,\s*(?:19|20)\d{2}(?:,\s*[сc]\.\s*\d+)?\))"
)


@lru_cache(maxsize=1)
def morphology():
    return MorphAnalyzer(lang="ru")


@lru_cache(maxsize=32768)
def lemma(word):
    return morphology().parse(word)[0].normal_form.replace("ё", "е")


def russian_spelling(raw):
    """Исправляем только целое русское слово с однозначными графическими заменами."""
    clean = raw.translate(REMOVE_INVISIBLE)
    if not CYRILLIC.search(clean):
        return None
    clean = clean.translate(LOOKALIKE).lower()
    return clean if RUSSIAN.fullmatch(clean) else None


def normal_word(raw):
    word = russian_spelling(raw)
    if word is None:
        return raw.lower()
    # Технические последовательности произвольной длины не передаём морфоанализатору.
    return lemma(word) if len(word) <= 64 else word.replace("ё", "е")


def inspect_text(text):
    """Интервалы цитат и отдельных необычных символов; совпадения определяются отдельно."""
    quotes, symbols = [], []
    for match in QUOTE.finditer(text):
        start, end = match.span(match.lastindex)
        if "\n\n" in text[start:end] or not text[start:end].strip():
            continue
        cited = bool(REFERENCE.match(text, match.end()))
        quotes.append((start, end, "cited" if cited else "quote"))
    for match in WORD.finditer(text):
        raw = match.group()
        if not (LATIN.search(raw) or any(c in raw for c in INVISIBLE)):
            continue
        # Отдельная иностранная буква внутри преимущественно русского слова
        # заслуживает подсказки, даже если у неё нет кириллического аналога.
        if russian_spelling(raw) is None and not (1 <= len(LATIN.findall(raw)) <= 2
                and len(CYRILLIC.findall(raw)) >= 3 and not any(c.isdigit() for c in raw)):
            continue
        for offset, char in enumerate(raw, match.start()):
            if char in INVISIBLE:
                symbols.append((offset, offset + 1, "invisible"))
            elif LATIN.fullmatch(char):
                symbols.append((offset, offset + 1, "latin"))
    return {"quotes": quotes, "symbols": symbols}
