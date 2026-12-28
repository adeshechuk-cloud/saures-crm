"""Run in Chrome against the isolated REC-04 fixture, with a private QA login file."""
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:18819"


def users(page):
    page.goto(BASE + "/crm/dashboard", wait_until="domcontentloaded")
    skip = page.get_by_text(re.compile("^(Skip setup|Пропустить настройку)$"))
    menu = page.get_by_text("Настройки", exact=True)
    expect(skip.or_(menu).first).to_be_visible(timeout=60000)
    if skip.first.is_visible():
        skip.first.click()
        page.get_by_role("dialog").get_by_text(re.compile("Skip setup|Пропустить настройку")).click()
        expect(skip.first).not_to_be_visible()
    menu.first.click()
    dialog = page.get_by_role("dialog").first
    dialog.get_by_text(re.compile("^(Users|Пользователи|Сотрудники)$")).first.click()
    expect(dialog.get_by_text("Новые сотрудники получают права администратора CRM.")).to_be_visible()
    expect(dialog.locator("select:visible")).to_have_count(0)
    expect(dialog.get_by_text(re.compile("^(Admin|Manager|Sales User|Администратор|Менеджер)$"))).to_have_count(0)
    dialog.get_by_text(re.compile("^(New|Создать|Новый|Добавить)$")).first.click()
    page.get_by_text(re.compile("Add Existing User|Добавить существующего")).first.click()
    expect(page.get_by_text("При добавлении в CRM выбранные пользователи получат права администратора.")).to_be_visible()
    expect(page.get_by_role("dialog").last.locator("select:visible")).to_have_count(0)
    page.keyboard.press("Escape")
    dialog.get_by_text(re.compile("^(Invite User|Пригласить пользователя|Пригласить сотрудника)$")).first.click()
    expect(dialog.locator("textarea")).to_be_visible()
    expect(dialog.locator("select:visible")).to_have_count(0)
    print("Users, add existing, invitation: role controls absent", flush=True)


def history(page, path, count):
    page.goto(BASE + path, wait_until="domcontentloaded")
    feed = page.locator(".sc-timeline")
    expect(feed).to_be_visible(timeout=60000)
    rows = feed.locator("article")
    expect(rows).to_have_count(min(count, 50), timeout=60000)
    if count > 50:
        feed.get_by_text("Показать ещё").click()
        expect(rows).to_have_count(count, timeout=60000)
    keys = rows.evaluate_all("rows => rows.map(r=>r.dataset.historyKind+'-'+r.dataset.historyName)")
    assert len(keys) == len(set(keys))
    for label in ("WestCall", "Почта", "Telegram", "Telegram Business", "MAX", "Заметка", "Задача", "Файл"):
        expect(feed.get_by_text(label, exact=True).first).to_be_visible()
    feed.get_by_text("Расшифровка", exact=True).click()
    expect(feed.get_by_text("Подтверждаю встречу в четверг.")).to_be_visible()
    assert feed.locator("audio").evaluate("async a=>{await a.play(); a.pause(); return a.duration}") == 1
    for filename in ("meeting.txt", "plan.txt"):
        with page.expect_download() as download:
            feed.get_by_text("Скачать · " + filename, exact=True).first.click()
        assert download.value.path().read_bytes() == "Согласование даты встречи".encode()
    print(path, count, "events, audio, transcript and both attachments OK", flush=True)
    return feed


def sources(page, feed):
    links = {kind: feed.locator(f'[data-history-kind="{kind}"] a').first.get_attribute("href")
             for kind in ("call", "task", "note", "mail", "message")}
    for kind, text in (("call", "70000000001"), ("task", "Подтвердить встречу"),
                       ("note", "Дата встречи"), ("mail", "Предлагаю обсудить договор поставки."),
                       ("message", "Встреча в четверг")):
        page.goto(BASE + links[kind], wait_until="domcontentloaded")
        expect(page.locator("body")).to_contain_text(text, timeout=40000)
        print("source", kind, "OK", flush=True)


def main():
    password_file, cp, lead, deal = sys.argv[1:]
    auth = Path(password_file)
    assert auth.stat().st_mode & 0o077 == 0
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(locale="ru-RU", service_workers="block", viewport={"width": 1440, "height": 960})
        ctx.set_default_timeout(25000)
        ctx.route("**/*", lambda route: route.continue_() if route.request.url.startswith(BASE + "/") else route.abort())
        ctx.route_web_socket(re.compile(r"^wss?://(?!127\.0\.0\.1:18819/)"), lambda ws: ws.close())
        response = ctx.request.post(BASE + "/api/method/login", form={
            "usr": "Administrator", "pwd": json.loads(auth.read_text())["password"]}, timeout=90000)
        assert response.ok, response.status
        errors = []
        page = ctx.new_page()
        page.on("pageerror", lambda e: errors.append(e.name))
        page.on("response", lambda r: errors.append((r.status, urlsplit(r.url).path)) if r.status >= 400 else None)
        try:
            users(page)
            history(page, "/saures?counterparty=" + cp, 65)
            history(page, "/crm/deals/" + deal, 8)
            feed = history(page, "/crm/leads/" + lead, 8)
            sources(page, feed)
            assert not errors, errors
        finally:
            print("Errors", errors, flush=True)
            ctx.request.get(BASE + "/api/method/logout")
            browser.close()


if __name__ == "__main__":
    main()
