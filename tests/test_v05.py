import random
from html.parser import HTMLParser
from pathlib import Path

import pytest

from antiplagiat import analyzer, db, report_language, text_compare
from antiplagiat.analytics import AttemptComparator
from antiplagiat.report_preview import previews
from test_v03 import client, docx, pack, plan_rows, record_points, upload


FIRST = "Исследователи проверяли новые таблицы"
SECOND = "Исследователь проверяет новую таблицу"


def reports(a, b, *extra):
    return analyzer.analyze(pack([("А/первый.txt", a), ("Б/второй.txt", b), *extra]))


class Marks(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.mark = None
        self.marked = []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        if tag == "mark":
            self.mark = dict(attrs).get("class", "match")

    def handle_endtag(self, tag):
        if tag == "mark":
            self.mark = None

    def handle_data(self, data):
        if self.mark:
            self.marked.append((self.mark, data))


def test_inflection_counts_sources_and_directional_coverage(client):
    cid = upload(client, "4516", "ЛР3", [("А/первый.txt", FIRST), ("Б/второй.txt", SECOND+" по средам")])
    pair, = db.get(1)["pairs"]
    assert pair["text"] == 1
    assert pair["details"]["report_counts"] == dict(left=1, right=3, shared=1, size=4, lemmatized=True)
    for html in (client.get(cid+"/pair", params={"a":"Б", "b":"А"}).text, client.get(cid+"/export").text):
        assert all(t in html for t in ("первый.txt", "второй.txt", "works.zip", "загрузка №1", "4516", "ЛР3"))
        assert "1 / 1 × 100 ≈ 100 %" in html and "33 % шинглов второй" in html
        assert ("match", FIRST) in Marks(html).marked and ("match", SECOND) in Marks(html).marked
    summaries = client.get(cid+"/reports").text
    assert "Б · второй.txt (100 %)" in summaries and "А · первый.txt (100 %)" in summaries


@pytest.mark.parametrize("opening,closing,suffix,kind", [
    ("«", "»", " [2, с. 17]", "cited"), ("“", "”", ".", "quote"),
    ("„", "“", " [1–3]", "cited"), ('"', '"', " [2; 7]", "cited"),
    ("«", "»", " в таблице [1]", "quote"), ("«", "»", " (Иванов, 2022, с. 17)", "cited"),
    ("«", "»", "\n\n[1]", "quote"),
])
def test_only_overlapping_quotes_get_a_label(client, opening, closing, suffix, kind):
    a = f"Введение. {opening}{FIRST}{closing}{suffix}. «Новая гипотеза». Конец."
    cid = upload(client, "4516", "ЛР1", [("А/a.docx", docx(a)), ("Б/b.txt", SECOND)])
    html = client.get(cid+"/pair", params={"a":"А","b":"Б"}).text
    label = "Возможная цитата · " + ("рядом ссылка" if kind == "cited" else "в кавычках")
    assert html.count(label) == 1 and ("quoted", FIRST) in Marks(html).marked
    assert all("гипотеза" not in t for _, t in Marks(html).marked)
    pair, = db.get(1)["pairs"]
    assert pair["text"] == 1 and pair["flag"]
    record_points(client, cid, "А", 5)
    assert plan_rows(client, 1)["А"]["ЛР1 (макс. 5)"] == "Зачтено · 5/5"


@pytest.mark.parametrize("char", list(report_language.INVISIBLE))
def test_invisible_character_normalized_but_original_position_preserved(char):
    a = "Иссле"+char+"дователи проверяли новые таблицы"
    result = reports(a, SECOND)
    pair, = result["pairs"]
    work = result["works"][0]
    assert pair["text"] == 1 and work["report_notes"]["symbols"] == [(5, 6, "invisible")]
    assert pair["details"]["report_spans"][0] == [[0, len(a)]]
    parts = previews(a, pair["details"]["report_spans"][0], work["report_notes"])[0]
    assert "".join(p["text"] for p in parts) == a
    assert [p["point"] for p in parts if p["symbol"]] == [f"U+{ord(char):04X}"]


def test_mixed_scripts_and_unmatched_symbols_beyond_preview(client):
    a = "«Иcследователи проверяли новые таблицы» [1].\n" + "нет " * 6000 + "кoшка"
    cid = upload(client, "4516", "ЛР2", [("А/a.txt", a), ("Б/b.txt", SECOND)])
    html = client.get(cid+"/pair", params={"a":"А","b":"Б"}).text
    assert html.count('class="unusual"') == 2 and html.count('class="quote-tag"') == 1
    assert "U+0063" in html and "U+006F" in html and "Фрагмент далее по тексту" in html
    single = upload(client, "4517", "ЛР2", [("А/r.txt","кoшка и алго\u200bритм")])
    out = client.get(single+"/reports").text
    assert "Необычные символы · 2" in out and "U+200B" in out
    assert "Необычные символы · 2" in client.get(single+"/export").text


def test_clean_technical_text_has_no_symbol_warnings():
    sample = "Код Python и C++ использует UTF-8, TCP/IP, SQL-запрос и x86.\nЧистый русский текст."
    assert report_language.inspect_text(sample) == {"quotes": [], "symbols": []}
    assert report_language.inspect_text("обычное слово и «незакрытые кавычки")["quotes"] == []


def test_excluded_template_splits_shingles():
    text = "один два\nСлужебное задание\nтри четыре"
    pair, = reports(text, "один два три четыре", ("_template/task.txt","Служебное задание"))["pairs"]
    assert pair["text"] is None and pair["details"]["report_counts"]["left"] == 0
    assert pair["details"]["report_spans"] == [[], []]


def test_inflected_supplied_template_is_excluded():
    pair, = reports(FIRST, SECOND, ("_template/reference.txt", FIRST))["pairs"]
    assert pair["text"] is None
    counts = pair["details"]["report_counts"]
    assert counts["left"] == counts["right"] == 0


def test_mixed_word_without_visual_equivalent_keeps_spelling():
    word = "алгорiтм"
    assert report_language.inspect_text(word)["symbols"] == [(5, 6, "latin")]
    assert report_language.normal_word(word) == word


def test_public_report_demo(client):
    download = client.get("/demo/reports")
    assert download.status_code == 200 and download.content == (Path(__file__).parents[1]/"demo/demo_reports.zip").read_bytes()
    result = analyzer.analyze(download.content)
    assert result["quality"] == dict(tp=1, tn=2, fp=0, fn=0, precision=1, recall=1)
    assert len(result["works"][1]["report_notes"]["symbols"]) == 2
    assert result["works"][1]["report_notes"]["quotes"][0][2] == "cited"


def test_code_only_pair_explains_its_own_methods(client):
    source = "def step(value):\n while value > 0:\n  value -= 1\n return value"
    cid = upload(client, "4516", "ЛР3", [("А/a.py", source), ("Б/b.py", source)])
    html = client.get(cid + "/pair", params={"a": "А", "b": "Б"}).text
    counts = db.get(1)["pairs"][0]["details"]["token_counts"]
    assert counts["shared"] == counts["left"] == counts["right"] > 0
    assert "Код по токенам · 100 %" in html and "Структура кода · 100 %" in html
    assert "Общие фрагменты отчётов" not in html and "Длина шингла" not in html


@pytest.mark.parametrize("left,right,expected", [
    ("один два три четыре", "экран закрыт до полудня", 0.0),
    ("", "один два три четыре", None), ("один два три", "один два три", None),
    ("эхо эхо эхо эхо эхо", "эхо эхо эхо эхо", 1.0),
])
def test_zero_missing_and_repeated_shingles(left, right, expected):
    pair, = reports(left, right)["pairs"]
    assert pair["text"] == expected


def test_reference_model_on_seeded_random_text():
    rng = random.Random(4516)
    for _ in range(160):
        a, b = ([rng.choice("abcde") for _ in range(rng.randrange(16))] for _ in range(2))
        n = rng.randrange(1, 6)
        sets = [{tuple(w[i:i+n]) for i in range(len(w)-n+1)} for w in (a, b)]
        common = set.intersection(*sets)
        denominator = min(map(len, sets))
        expected = round(len(common)/denominator, 4) if denominator else None
        index = [text_compare.build_index(w, [(2*i, 2*i+1, 0) for i in range(len(w))], n) for w in (a,b)]
        score = text_compare.compare_indexes(*index)
        assert score["similarity"] == expected == text_compare.compare_indexes(*reversed(index))["similarity"]
        for w, spans in zip((a, b), score["spans"]):
            marked = {i for start, end in spans for i in range(start//2, (end+1)//2)}
            wanted = {j for i in range(len(w)-n+1) if tuple(w[i:i+n]) in common for j in range(i,i+n)}
            assert marked == wanted


def test_cross_upload_sources_and_legacy_history(client):
    a = upload(client, "4516", "ЛР2", [("А/a.txt", FIRST)])
    b = upload(client, "4516", "ЛР2", [("Б/b.txt", SECOND)])
    live = client.get("/groups/pair", params=dict(left=2, right=1, a="Б", b="А")).text
    for html in (live, client.get(a+"/export").text, client.get(b+"/export").text):
        assert all(t in html for t in ("загрузка №1", "загрузка №2", "a.txt", "b.txt", "1 / 1 × 100"))
    old = reports(FIRST, SECOND)
    old.pop("report_method")
    for work in old["works"]:
        work.pop("report_notes")
    pair, = old["pairs"]
    pair["text"] = 0.0
    pair["details"].pop("report_counts")
    cid = db.save("old.zip", old)
    page = client.get(f"/check/{cid}/pair", params=dict(a="А", b="Б")).text
    assert "числитель и знаменатель не записаны" in page and "1 / 1 ×" not in page
    assert db.get(cid)["pairs"][0]["text"] == 0
    before, after = dict(old, id=1), dict(old, id=2)
    compare = AttemptComparator()
    assert compare.compare((before, old["works"][0]), (after, old["works"][1]))["text"] == 0
    after["report_method"] = "ru_lemma_v1"
    assert compare.compare((before, old["works"][0]), (after, old["works"][1]))["text"] == 1


def test_report_text_escapes_markup_and_no_automatic_penalty(client):
    cid = upload(client, "4516", "ЛР2", [("А/a.txt", "<b>кoшка</b>"), ("Б/b.txt", SECOND)])
    html = client.get(cid+"/export").text
    assert "&lt;b&gt;" in html and "&lt;/b&gt;" in html
    assert not db.get(1)["pairs"][0]["flag"]
