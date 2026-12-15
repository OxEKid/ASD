"""Десятичный процент из формы и config.json должен совпадать с долей в расчёте."""
import pytest

from antiplagiat import db, loader
from test_v03 import client, pack


@pytest.mark.parametrize("percent,flag", [("96.41", True), ("96.42", True), ("96.43", False)])
def test_exact_percentage_boundary(client, percent, flag):
    code = """def distance(point, samples):
    nearest = None
    for sample in samples:
        gap = abs(sample - point)
        if nearest is None or gap < nearest:
            nearest = gap
    return nearest
"""
    other = code.replace("return nearest", "return nearest if nearest else 1")
    archive = pack([("А/demo.py", code), ("Б/demo.py", other)])
    response = client.post("/upload", files={"archive": ("works.zip", archive)},
                           data=dict(code_threshold=percent, text_threshold=percent, static_only="true"))
    assert response.status_code == 200
    check = db.get(1)
    pair, = check["pairs"]
    assert pair["code_total"] == .9642 and pair["flag"] is flag
    legacy = loader.configuration(dict(threshold_code=float(percent), threshold_text=float(percent)))
    for key in ("code_threshold", "text_threshold"):
        assert legacy[key] == check["config"][key] == float(percent + "e-2")
    assert ("Ниже порога" in response.text) == (not flag)
    report = client.get("/check/1/export").text
    assert ("Ниже порога" in report) == (not flag)


def test_threshold_precision_in_page_and_html(client):
    line = "В отчёте приведены параметры модели и результаты измерений последовательности величин."
    archive = pack([("А/a.txt", line), ("Б/b.txt", line)])
    page = client.post("/upload", files={"archive": ("works.zip", archive)},
                       data=dict(text_threshold="19.511"))
    assert page.status_code == 200
    for path in ("/check/1", "/check/1/reports", "/check/1/export"):
        assert "19,511 %" in client.get(path).text
