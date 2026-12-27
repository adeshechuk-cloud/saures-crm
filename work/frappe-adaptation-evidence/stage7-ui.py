"""Browser checks against the isolated synthetic QA site, after stage7-qa.py."""
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:18807"


def guard(route):
    url = urlsplit(route.request.url)
    if url.scheme == "http" and url.netloc == "127.0.0.1:18807":
        route.continue_()
    else:
        route.abort()


def check_settings(page):
    page.goto(BASE + "/crm/dashboard")
    setup = page.get_by_text("Skip setup", exact=True)
    menu = page.get_by_text("Настройки", exact=True)
    expect(setup.or_(menu).first).to_be_visible()
    if setup.first.is_visible():
        page.get_by_text("Skip setup", exact=True).click()
        page.get_by_role("dialog").get_by_text("Skip setup", exact=True).click()
        expect(setup.first).not_to_be_visible()
    page.get_by_text("Настройки", exact=True).first.click()
    dialog = page.get_by_role("dialog")
    for label, heading in (("WestCall", "WestCall · Облачная АТС"),
                           ("Yandex SpeechKit", "Yandex SpeechKit")):
        dialog.get_by_text(label, exact=True).last.click()
        expect(dialog.get_by_text(heading, exact=True).first).to_be_visible()
        expect(dialog.get_by_text("Локальный контур · внешние запросы отключены.")).to_be_visible()
        expect(dialog.locator('input[type=password]')).to_have_value("")
        print("Settings", label, flush=True)
    dialog.get_by_text("Электронная почта", exact=True).last.click()
    expect(dialog.get_by_text("Электронная почта · IMAP / SMTP")).to_be_visible()
    expect(dialog.get_by_text("Добавить почтовый ящик")).to_be_visible()
    print("Mail", flush=True)


def check_calls(page, name):
    page.goto(BASE + "/crm/call-logs")
    expect(page.get_by_placeholder("Номер клиента")).to_be_visible()
    expect(page.get_by_text("Входящий", exact=True).first).to_be_visible()
    page.get_by_placeholder("Номер клиента").fill("000-00-01")
    page.get_by_role("button", name="Найти", exact=True).click()
    expect(page.get_by_text("Пропущенный", exact=True)).to_have_count(0)
    expect(page.get_by_text("Входящий", exact=True).first).to_be_visible()
    print("List", flush=True)
    page.goto(BASE + "/crm/call-logs?open=" + name)
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text("Расшифровка · Завершена")).to_be_visible()
    expect(dialog.get_by_text("Тестовая фраза", exact=True).first).to_be_visible()
    audio = dialog.locator("audio")
    expect(audio).to_be_visible()
    page.wait_for_function("document.querySelector('audio')?.duration === 1")
    audio.evaluate("el => el.play()")
    page.wait_for_function("document.querySelector('audio')?.currentTime > 0")
    audio.evaluate("el => {el.pause(); el.currentTime = 0.5}")
    page.wait_for_function("!document.querySelector('audio').seeking")
    assert audio.evaluate("el => el.paused && Math.abs(el.currentTime - 0.5) < 0.05")
    assert audio.evaluate("el => el.seekable.end(0) === 1")
    reply = page.context.request.get(BASE + "/api/method/saures_crm.telephony.audio?name=" + name,
                                     headers={"Range": "bytes=0-11"})
    assert reply.status == 206 and reply.body().startswith(b"RIFF") and len(reply.body()) == 12
    print("Playback, seek, transcript", flush=True)


def main():
    auth = Path(sys.argv[1])
    assert auth.stat().st_mode & 0o077 == 0
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(base_url=BASE, locale="ru-RU", service_workers="block",
                                  viewport={"width": 1440, "height": 960})
        ctx.set_default_timeout(10000)
        ctx.route("**/*", guard)
        ctx.route_web_socket(re.compile(r"^wss?://(?!127\.0\.0\.1:18807/)"), lambda ws: ws.close())
        ctx.add_cookies([dict(name="sid", value=auth.read_text().strip(), url=BASE)])
        page = ctx.new_page()
        page.on("pageerror", lambda err: errors.append(err.name))
        page.on("response", lambda r: errors.append((r.status, urlsplit(r.url).path))
                if r.status >= 400 else None)
        try:
            check_settings(page)
            if len(sys.argv) > 2:
                check_calls(page, sys.argv[2])
        finally:
            print("Errors", json.dumps(errors), flush=True)
            browser.close()
        assert not errors


if __name__ == "__main__":
    main()
