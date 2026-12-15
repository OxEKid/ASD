"""Одинаковый смысл результатов в карточке пары и полном HTML."""
import re

from antiplagiat import analyzer, db
from test_v03 import client, pack, upload


REPORT = "В отчёте приведены измерения температуры"
TEMPLATE = "Выданный шаблон · исключён из сравнения"


def pair_pages(client, url):
    live = client.get(url + "/pair", params={"a": "B", "b": "A"})
    offline = client.get(url + "/export")
    assert live.status_code == offline.status_code == 200
    return live.text, offline.text


def test_code_against_report_keeps_links_and_materials(client):
    url = upload(client, "", "", [("A/main.py", "x = 34"), ("B/report.txt", REPORT)])
    check = client.get(url).text
    assert "Нет сопоставимых пар" in check and f'href="{url}/pair?a=A&amp;b=B"' in check
    live, offline = pair_pages(client, url)
    anchor, = re.findall(r'id="(pair-[a-f0-9]+)"', offline)
    assert f'href="#{anchor}"' in offline
    for html in (live, offline):
        assert "<h2>Нет сравнения</h2>" in html
        assert "Исходники приняты только у «A»" in html and "Текст отчёта доступен только у «B»" in html
        assert "x = 34" in html and REPORT in html
        for absent in ("Нужен разбор", "Как получился процент", "Нет общих фрагментов",
                       "Длина шингла", "0 из 1 строк", "совпавшие строки подсвечены"):
            assert absent not in html


def test_single_work_has_no_pair_table(client):
    url = upload(client, "", "", [("A/main.py", "pass")])
    for html in (client.get(url).text, client.get(url + "/export").text):
        assert "минимум двух студентов" in html and 'id="pair-table"' not in html


def test_zero_code_and_short_reports(client):
    url = upload(client, "", "", [
        ("A/base.py", "pass"), ("B/base.py", "x=1"), ("A/a.txt", REPORT), ("B/b.txt", "мало слов"),
    ])
    for html in pair_pages(client, url):
        assert "Итог по коду — 0 %" in html and "Код по токенам · 0 %" in html
        assert "0 из 1 строк" in html and TEMPLATE not in html
        assert ">Нет</div>" in html and "Нужен разбор" in html
        assert "недостаточно текста для сравнения" in html and "мало слов" in html
        assert "Длина шингла" not in html and "Нет общих фрагментов" not in html


def test_zero_report_and_code_without_tokens(client):
    url = upload(client, "", "", [
        ("A/base.py", "# только комментарий"), ("B/base.py", "x=1"),
        ("A/a.txt", REPORT), ("B/b.txt", "Таблица содержит четыре числа"),
    ])
    for html in pair_pages(client, url):
        assert "0 / 1 × 100 ≈ 0 %" in html and "Нет общих фрагментов" in html
        assert "нет токенов кода" in html and "только комментарий" in html
        assert "после исключения шаблонов" not in html.lower()
        assert "0 из 1 строк" not in html and TEMPLATE not in html


def test_only_comments_and_short_reports_without_template(client):
    url = upload(client, "", "", [
        ("A/base.py", "# комментарий"), ("B/base.py", "# заметка"),
        ("A/a.txt", "Вывод"), ("B/b.txt", "Итоги"),
    ])
    for html in pair_pages(client, url):
        assert "<h2>Нет сравнения</h2>" in html and "нет токенов кода" in html
        assert "недостаточно текста для сравнения" in html
        assert "после исключения шаблонов" not in html.lower() and "структуре AST" not in html
        assert TEMPLATE not in html and "Как получился процент" not in html


def test_ast_comparison_without_token_comparison(client):
    code = "def twice(x):\n    return x * 2"
    url = upload(client, "", "", [
        ("_template/base.py", "async " + code), ("A/base.py", code), ("B/base.py", code),
    ])
    for html in pair_pages(client, url):
        assert "Структура кода · 100 %" in html and "Итог по коду — 100 %" in html
        assert "нет отпечатков токенов" in html and "0 из 2 строк" not in html
        assert TEMPLATE not in html and "async def" not in html


def test_template_only_and_saved_check_without_template_source(client):
    files = [("_template/base.py", "x=1"), ("A/base.py", "x=1"), ("B/other.py", "x=1")]
    url = upload(client, "", "", files)
    for html in pair_pages(client, url):
        assert html.count(TEMPLATE) == 2 and "<h2>Нет сравнения</h2>" in html
        assert "Нужен разбор" not in html and "0 из 1 строк" not in html
    legacy = analyzer.analyze(pack(files))
    legacy.pop("template_source")
    cid = db.save("old.zip", legacy)
    for html in pair_pages(client, f"/check/{cid}"):
        assert TEMPLATE not in html and "0 из 1 строк" not in html


def test_only_exact_template_marked_among_comparable_files(client):
    url = upload(client, "", "", [
        ("_template/base.py", "x=1"), ("A/base.py", "x=1"), ("B/base.py", "x=2"),
        ("A/main.py", "pass"), ("B/main.py", "pass"),
    ])
    for html in pair_pages(client, url):
        assert html.count(TEMPLATE) == 1 and "Итог по коду — 100 %" in html
        assert html.count("1 из 1 строк") == 2 and html.count('class="ln m"') == 2
        assert "x=1" in html and "x=2" in html


def test_cross_upload_uses_both_template_sources_without_displaying_them(client):
    a = upload(client, "4516", "ЛР3", [
        ("_template/a.py", "pass"), ("A/base.py", "x=1"), ("A/main.py", "print(8)"),
    ])
    b = upload(client, "4516", "ЛР3", [
        ("_template/b.py", "x=1"), ("_template/secret.py", "# скрытый материал"),
        ("B/base.py", "pass"), ("B/main.py", "print(8)"),
    ])
    live = client.get("/groups/pair", params=dict(left=1, right=2, a="A", b="B"))
    for html in (live.text, client.get(a + "/export").text, client.get(b + "/export").text):
        assert html.count(TEMPLATE) == 2 and html.count("1 из 1 строк") == 2
        assert "скрытый материал" not in html and "secret.py" not in html
