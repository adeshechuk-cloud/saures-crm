"""Browser checks against the isolated synthetic QA site, after stage8-qa.py."""
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:18808"


def guard(route):
    url = urlsplit(route.request.url)
    if url.scheme == "http" and url.netloc == "127.0.0.1:18808":
        route.continue_()
    else:
        route.abort()


def check_settings(page, tag):
    page.goto(BASE + "/crm/dashboard", wait_until="domcontentloaded")
    setup = page.get_by_text("Skip setup", exact=True)
    menu = page.get_by_text("Настройки", exact=True)
    expect(setup.or_(menu).first).to_be_visible()
    if setup.first.is_visible():
        page.get_by_text("Skip setup", exact=True).click()
        page.get_by_role("dialog").get_by_text("Skip setup", exact=True).click()
        expect(setup.first).not_to_be_visible(timeout=20000)
    page.get_by_text("Настройки", exact=True).first.click()
    dialog = page.get_by_role("dialog")
    for label, index in (("Telegram", 0), ("MAX", 2)):
        dialog.get_by_text(label, exact=True).last.click()
        expect(dialog.get_by_text(label + " · Боты", exact=True)).to_be_visible()
        card = dialog.locator("section").filter(has_text=tag + str(index))
        expect(card).to_contain_text("Токен · Сохранён")
        card.get_by_role("button", name="Изменить", exact=True).click()
        expect(dialog.locator('input[name="token"]')).to_have_value("")
        dialog.get_by_role("button", name="Отмена", exact=True).click()
        print("Settings", label, flush=True)
    dialog.get_by_text("Электронная почта", exact=True).last.click()
    expect(dialog.get_by_text("Электронная почта · IMAP / SMTP")).to_be_visible()
    for label, heading in (("WestCall", "WestCall · Облачная АТС"),
                           ("Yandex SpeechKit", "Yandex SpeechKit")):
        dialog.get_by_text(label, exact=True).last.click()
        expect(dialog.get_by_text(heading, exact=True).first).to_be_visible()
    print("Mail, WestCall, SpeechKit settings", flush=True)


def check_dialogs(page, tag, name, cp=None):
    page.goto(BASE + "/saures?tab=messengers", wait_until="domcontentloaded")
    grid = page.locator(".sc-messengers")
    links = grid.locator('a[href*="dialog="]')
    search = grid.locator('input[name="search"]')
    channel = grid.locator('select[name="channel"]')
    account = grid.locator('select[name="account"]')
    expect(search).to_be_visible()
    search.fill(tag)
    expect(links).to_have_count(8)
    for label in ("MAX", "Telegram"):
        channel.select_option(label=label)
        expect(links).to_have_count(4)
        assert all(label in row for row in links.all_text_contents())
    account.select_option(label="Telegram · " + tag + "0")
    expect(links).to_have_count(2)
    grid.locator('.sc-unread input').check()
    expect(links).to_have_count(1)
    expect(links.first).to_contain_text("Новых в CRM")
    print("Channels, accounts, search, unread", flush=True)
    page.goto(BASE + "/saures?tab=messengers&dialog=" + name, wait_until="domcontentloaded")
    thread = page.locator(".sc-thread")
    expect(thread.locator("article")).to_have_count(50)
    if cp:
        page.get_by_role("button", name="Загрузить предыдущие").click()
    expect(thread.locator("article")).to_have_count(51 if cp else 50)
    expect(thread.locator("img")).to_have_count(0)
    expect(thread).to_contain_text("<img src=x onerror=alert(1)>")
    expect(thread).to_contain_text("Изменено")
    expect(thread).to_contain_text("Вложение")
    if cp:
        expect(thread).to_contain_text("Ответ на")
    thread.get_by_role("button", name="Ответить").last.click()
    expect(grid.get_by_text("Отменить", exact=True)).to_be_visible()
    grid.get_by_text("Отменить", exact=True).click()
    expect(grid.get_by_text("Отменить", exact=True)).to_have_count(0)
    print("Thread, literal text, reply composer", flush=True)
    thread.locator("article").first.scroll_into_view_if_needed()
    page.screenshot(path=str(Path(__file__).with_name("stage8-thread.png" if cp else "stage8-inbox.png")))
    if not cp:
        return
    grid.locator('a[href*="counterparty="]').first.click()
    expect(page).to_have_url(re.compile("counterparty=" + re.escape(cp)))
    expect(page.locator("article.sc-event").first).to_be_visible()
    page.screenshot(path=str(Path(__file__).with_name("stage8-history.png")))
    print("Counterparty history", flush=True)


def main():
    auth = Path(sys.argv[1])
    assert auth.stat().st_mode & 0o077 == 0
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(base_url=BASE, locale="ru-RU", service_workers="block",
                                  viewport={"width": 1440, "height": 960})
        ctx.set_default_timeout(30000)
        ctx.route("**/*", guard)
        ctx.route_web_socket(re.compile(r"^wss?://(?!127\.0\.0\.1:18808/)"), lambda ws: ws.close())
        ctx.add_cookies([dict(name="sid", value=auth.read_text().strip(), url=BASE)])
        page = ctx.new_page()
        page.on("pageerror", lambda err: errors.append(err.name))
        page.on("response", lambda r: errors.append((r.status, urlsplit(r.url).path))
                if r.status >= 400 else None)
        try:
            check_settings(page, sys.argv[2])
            check_dialogs(page, *sys.argv[2:5])
        finally:
            print("Errors", json.dumps(errors), flush=True)
            page.close()
            ctx.unroute_all(behavior="ignoreErrors")
            ctx.close()
            browser.close()
        assert not errors


if __name__ == "__main__":
    main()
