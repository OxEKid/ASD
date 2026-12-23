"""Необязательная проверка в Microsoft Edge. Запуск из корня: python -m tools.check_board_edge."""
import csv
import io
import socket
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

import uvicorn
from playwright.sync_api import sync_playwright

from antiplagiat import db
from antiplagiat.app import app

REPORTS = Path(__file__).resolve().parents[1] / "demo" / "demo_reports.zip"


def create_plan(page, group):
    page.goto("/plans")
    if page.locator("#make-plan").is_visible():
        page.locator("#make-plan").click()
    form = page.locator("#new-plan")
    form.locator("[name=group]").fill(group)
    form.locator("[name=discipline]").fill("Практикум")
    form.locator("#add-lab").click()
    for i, (name, maximum) in enumerate([("Алгоритмы", "12"), ("Защита", "0")]):
        form.locator("[name=lab]").nth(i).fill(name)
        form.locator("[name=maximum]").nth(i).fill(maximum)
    form.locator("summary").click()
    form.locator("textarea").fill("Анна\nБорис\nВера\nГлеб")
    form.locator("button[type=submit]").click()
    page.wait_for_selector("#gradebook")
    return urlparse(page.url).path


def upload(page, plan, index, files):
    page.goto(plan)
    page.locator(".upload-menu summary").click()
    page.locator(".upload-menu nav a").nth(index).click()
    assert page.locator("[name=plan_id]").input_value() == plan.split("/")[-1]
    with page.expect_response("**/upload/preview") as preview:
        page.locator("[name=archive]").set_input_files(files)
    assert preview.value.ok
    page.locator("#submit").click()
    page.wait_for_selector("#marks")
    return urlparse(page.url).path


def grades(page, plan):
    response = page.request.get(plan + "/export")
    assert response.ok
    records = csv.DictReader(io.StringIO(response.body().decode("utf-8-sig")), delimiter=";")
    return {r["Студент"]: r for r in records}


def select_anna(page, plan, lab):
    page.goto(plan)
    page.locator('[data-tab="progress"]').click()
    page.locator(".segment.review").nth(lab).click()
    page.locator("#find-student").fill("аНнА")
    assert page.locator("#found").inner_text() == "Показано 1 из 4"
    page.locator("tr:visible .selected-lab > div > a").press("Enter")
    page.wait_for_selector("#marks tr:target")
    assert "Анна" in page.locator("tr:target .student-info").inner_text()
    assert 0 <= page.locator("tr:target").bounding_box()["y"] < page.viewport_size["height"]


def score(page, points):
    target = page.locator("#marks tr:target")
    target.locator("[name=points]").fill(str(points))
    with page.expect_navigation():
        target.get_by_role("button", name="Зачесть", exact=True).click()
    assert f"Зачтено · {points}/" in target.inner_text()


def exercise(browser, address):
    context = browser.new_context(base_url=address, viewport={"width": 1280, "height": 800})
    page, second = context.new_page(), context.new_page()
    errors = []
    for tab in (page, second):
        tab.set_default_timeout(45000)
        tab.on("pageerror", lambda error: errors.append(str(error)))
    first = create_plan(page, "Показ 1")
    for section in ("history", "roster", "scale", "gradebook"):
        page.locator(f'[data-tab="{section}"]').click()
        assert page.locator("#" + section).is_visible()
    page.locator(".edit-plan").click()
    assert page.locator("#new-plan").is_visible()
    other = create_plan(second, "Показ 2")
    old_check = upload(page, first, 0, REPORTS)
    upload(second, other, 0, REPORTS)
    fields = second.locator("#marks input[name=points]")
    for field, value in zip(fields.all(), ["6", "7", "13"]):
        field.fill(value)
    second.locator("#save-scores").click()
    assert second.locator("#score-status[role=alert]").is_visible()
    assert [field.input_value() for field in fields.all()] == ["6", "7", "13"]
    assert grades(second, other)["Анна"]["Проверить"] == "Алгоритмы"
    fields.last.fill("8")
    with second.expect_response("**/scores") as saved:
        second.locator("#save-scores").click()
    assert saved.value.json() == {"saved": 3}
    second.reload()
    assert [field.input_value() for field in fields.all()] == ["6", "7", "8"]
    baseline = grades(second, other)
    page.goto(first)
    page.locator('[data-tab="matches"]').click()
    assert page.locator(".match").count() == 1
    page.locator(".match").click()
    assert page.locator("mark").count() > 0
    page.locator('.crumb a[href*="/plans/"]').click()
    assert urlparse(page.url).path == first
    select_anna(page, first, 0)
    points = page.locator("tr:target input[name=points]")
    for bad in ("1/2", "1 2", "1a2", "1.5", "1e1", "13", "-1"):
        points.fill("")
        points.press_sequentially(bad)
        assert points.input_value() == bad and not points.evaluate("e => e.checkValidity()")
    points.fill("12")
    draft = page.locator("#marks tr:not(:target) input[name=points]").first
    draft.fill("7")
    dialogs = []

    def cancel(dialog):
        dialogs.append(dialog.message)
        dialog.dismiss()

    page.once("dialog", cancel)
    page.locator("tr:target").get_by_role("button", name="Зачесть", exact=True).click()
    assert dialogs and draft.input_value() == "7"
    assert grades(page, first)["Анна"]["Проверить"] == "Алгоритмы"
    draft.fill("")
    score(page, 12)
    page.locator("tr:target .row-context a").click()
    assert page.locator("#find-student").input_value() == "аНнА"
    assert page.locator("#no-results").is_visible()
    page.locator("#no-results button").click()
    assert page.locator("#found").inner_text() == "Показано 4 из 4"
    assert page.locator("tr", has=page.locator("td:first-child", has_text="Анна")).locator(".not-all").count() == 1
    anna = grades(page, first)["Анна"]
    assert (anna["Баллы"], anna["Процент баллов"], anna["Зачтено"]) == ("12 из 12", "100 %", "1 из 2")
    assert anna["Рекомендация"] == "Досдать"
    page.locator('[data-grade="Досдать"] button').first.click()
    assert "Защита · без баллов · Не сдано" in page.locator("#grade-reason").inner_text()
    page.keyboard.press("Escape")
    page.set_viewport_size({"width": 390, "height": 810})
    upload(page, first, 1, REPORTS)
    select_anna(page, first, 1)
    score(page, 0)
    page.locator("tr:target .row-context a").click()
    page.locator(".search-tools [data-reset]").click()
    assert page.locator("tr", has=page.locator("td:first-child", has_text="Анна")).locator(".all-passed").count() == 1
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert grades(page, first)["Анна"]["Зачтено"] == "2 из 2"
    assert grades(page, first)["Анна"]["Рекомендация"] == "5"
    page.locator('[data-grade="5"] button').click()
    assert "от 90 %" in page.locator("#grade-reason").inner_text()
    page.locator("#grade-reason form button").click()
    print("Группы, пара, подсветка, очередь, поиск, возврат, 100 % при 1/2 и 0/0 при 2/2 проверены.")

    # В первой вкладке остаётся прежняя сдача. Во второй принимается новый отчёт.
    anna_row = page.locator("tr", has=page.locator("td:first-child", has_text="Анна"))
    anna_row.locator(".reveal-row").click()
    anna_row.locator("td[data-lab='0'] a").first.click()
    assert urlparse(page.url).path == old_check
    replacement = dict(name="Анна.txt", mimeType="text/plain",
                       buffer="Новый текст про сортировку массива целых чисел методом простого выбора.".encode())
    new_check = upload(second, first, 0, replacement)
    assert new_check != old_check
    before = grades(second, first)
    assert before["Анна"]["Проверить"] == "Алгоритмы"
    score(page, 3)
    assert "В ведомости" in page.locator("tr:target").inner_text()
    assert grades(page, first) == before
    select_anna(second, first, 0)
    assert urlparse(second.url).path == new_check
    second.locator("tr:target .student-info a").click()
    assert "Зачтено · 3/12" in second.locator(".attempts").inner_text()
    assert "Новый текст" in second.locator("pre").inner_text()
    second.locator('.crumb a[href*="/plans/"]').click()
    assert second.locator("#find-student").input_value() == "аНнА"
    assert second.locator(".match").count() == 1  # Осталась только вторая ЛР.
    second.locator("#plan-switch").select_option(other.split("/")[-1])
    second.wait_for_url("**" + other)
    assert not second.locator("#find-student").input_value()
    assert grades(second, other) == baseline and not errors, errors
    print("Пересдача, старая вкладка, история, материалы, активные пары, CSV и смена группы проверены.")
    second.locator(".upload-menu summary").click()
    second.locator(".upload-menu nav a").first.click()
    second.locator("#demo-open").click()
    held = []
    second.route("**/demo/reports", lambda route: held.append(route))
    with second.expect_request("**/demo/reports"):
        second.locator('[data-demo="/demo/reports"]').click()
    assert second.locator("#submit").is_disabled()
    held[0].continue_()
    second.locator("#submit").click()
    second.wait_for_selector("#pairs")
    assert not second.locator("#marks").count() and grades(second, other) == baseline
    assert not errors, errors
    print("Ожидание файла примера и изоляция быстрой проверки подтверждены.")
    context.close()


def main():
    original = db.DB_PATH
    with tempfile.TemporaryDirectory() as directory, socket.socket() as sock:
        db.DB_PATH = Path(directory) / "temporary.db"
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(.05)
            assert server.started, "Локальный сервер не запустился"
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel="msedge", headless=True, args=["--no-proxy-server"])
                print("Microsoft Edge", browser.version)
                exercise(browser, f"http://127.0.0.1:{sock.getsockname()[1]}")
                browser.close()
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            db.DB_PATH = original


if __name__ == "__main__":
    main()
