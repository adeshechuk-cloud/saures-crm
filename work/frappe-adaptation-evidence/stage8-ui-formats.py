"""Chromium check for a fresh synthetic 18812 site and two seeded bot accounts."""
from base64 import b64decode
from hashlib import sha256
from time import sleep
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:18812"
CHANNELS = ("Telegram", "MAX")
FORMATS = {
    "txt": "text/plain", "pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg",
    "jpeg": "image/jpeg", "mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg",
    "mp4": "video/mp4", "webm": "video/webm",
}
IMAGES = {"png", "jpg", "jpeg"}
expect.set_options(timeout=60000)


def sync(page):
    page.goto(BASE + "/crm/dashboard", wait_until="domcontentloaded")
    setup = page.get_by_text("Skip setup", exact=True)
    menu = page.get_by_text("Настройки", exact=True)
    expect(setup.or_(menu).first).to_be_visible(timeout=60000)
    if setup.first.is_visible():
        setup.first.click()
        page.get_by_role("dialog").get_by_text("Skip setup", exact=True).click()
        expect(setup.first).not_to_be_visible(timeout=60000)
    menu.first.click()
    dialog = page.get_by_role("dialog")
    for channel in CHANNELS:
        dialog.get_by_text(channel, exact=True).last.click()
        expect(dialog.get_by_text(channel + " · Боты", exact=True)).to_be_visible()
        card = dialog.locator("section").filter(has_text="UI " + channel)
        expect(card).to_have_count(1)
        if not card.get_by_role("button", name="Синхронизировать").count():
            card.get_by_role("button", name="Проверить подключение", exact=True).click()
            expect(card).to_contain_text("Авторизация · Проверена")
            card.get_by_role("button", name="Включить", exact=True).click()
        action = card.get_by_role("button", name="Синхронизировать", exact=True)
        with page.expect_response(lambda r: r.url.endswith("messenger.sync")) as pending:
            action.click()
        result = pending.value.json()["message"]
        assert result["synced"] and not result.get("error")
        print("SYNC", channel, flush=True)


def open_dialog(page, channel):
    page.goto(BASE + "/saures?tab=messengers", wait_until="domcontentloaded")
    link = page.locator('.sc-messengers a[href*="dialog="]').filter(has_text="UI " + channel)
    expect(link).to_have_count(1)
    link.click()
    thread = page.locator(".sc-thread")
    expect(thread.locator("article").filter(has_text="Входящее")).to_have_count(10)
    expect(page.locator('input[type="file"]')).to_be_visible()
    return thread


def row_for(thread, name):
    return thread.locator("article").filter(has_text=re.compile(r"\b" + re.escape(name) + r"\b"))


def send(page, thread, ext, raw):
    name = "out." + ext
    row = row_for(thread, name)
    if row.count():
        expect(row).to_have_count(1)
        expect(row).to_contain_text("Принято провайдером")
        print("EXISTING", ext, flush=True)
        return
    if "--verify" in sys.argv:
        raise AssertionError("Missing outgoing file " + name)
    row_for(thread, "in." + ext).get_by_role("button", name="Ответить", exact=True).click()
    field = page.locator('input[type="file"]')
    field.set_input_files(dict(name=name, mimeType=FORMATS[ext], buffer=raw))
    page.get_by_role("textbox", name="Текст сообщения").fill("Проверка " + ext)
    with page.expect_response(lambda r: r.url.endswith("messenger.send")) as pending:
        page.get_by_role("button", name="Отправить", exact=True).click()
    result = pending.value.json()["message"]
    assert result["status"] == "Принято провайдером", (ext, result["status"])
    expect(row).to_have_count(1)
    expect(row).to_contain_text("Принято провайдером")
    expect(row).to_contain_text("Ответ на")
    expect(field).to_have_value("")
    print("SENT", ext, flush=True)
    sleep(1.05)


def preview_file(page, row, ext, raw):
    row.get_by_role("button", name="Просмотреть", exact=True).click()
    view = row.locator(".sc-preview")
    expect(view).to_be_visible()
    expect(view.locator("iframe, object, embed, script")).to_have_count(0)
    if ext == "txt":
        text = view.locator("pre")
        expect(text).to_be_visible()
        assert text.text_content() == raw.decode("utf-8")
        assert not text.locator("*").count()
    elif ext in IMAGES or ext in ("pdf", "mp4"):
        image = view.locator("img")
        expect(image).to_be_visible()
        assert image.evaluate("async el => { await el.decode(); return el.src.startsWith('blob:') && el.naturalWidth > 0; }")
        if ext == "pdf":
            expect(view).to_contain_text("Страница 1 из 2")
            assert image.evaluate("el => el.naturalWidth < el.naturalHeight")
            view.get_by_role("button", name="Далее").click()
            expect(view).to_contain_text("Страница 2 из 2")
            assert image.evaluate("async el => { await el.decode(); return el.naturalWidth > el.naturalHeight; }")
            view.get_by_role("button", name="Назад").click()
            expect(view).to_contain_text("Страница 1 из 2")
        if ext == "mp4":
            expect(view).to_contain_text("Фрагмент без звука")
    else:
        player = view.locator("video" if ext == "webm" else "audio")
        expect(player).to_be_visible()
        outcome = player.evaluate("""async el => {
            if (!el.controls || el.autoplay || !el.paused || !el.src.startsWith('blob:')) return 'controls'
            const played = new Promise(resolve => {
                el.addEventListener('playing', () => resolve(true), {once:true})
                setTimeout(() => resolve(false), 5000)
            })
            await el.play()
            const started = await played
            const result = started && el.duration > 0 && !el.error
            el.pause()
            return result
        }""")
        assert outcome is True, (ext, outcome)
    row.get_by_role("button", name="Закрыть просмотр", exact=True).click()
    expect(view).to_be_hidden()
    expect(view.locator("audio,video,img,pre")).to_have_count(0)


def check_file(page, thread, direction, ext, raw, downloads):
    name = direction + "." + ext
    row = row_for(thread, name)
    expect(row).to_have_count(1)
    expect(row).to_contain_text("Входящее" if direction == "in" else "Исходящее")
    expect(row).to_contain_text(FORMATS[ext])
    expect(row).to_contain_text(str(len(raw)) + " Б")
    preview = row.get_by_role("button", name="Просмотреть", exact=True)
    expect(row.locator("img, audio, video, iframe, object, embed")).to_have_count(0)
    before = len(downloads)
    if '--previews' in sys.argv:
        preview_file(page, row, ext, raw)
    elif ext in IMAGES:
        preview.click()
        image = row.locator("img")
        expect(image).to_be_visible()
        assert image.evaluate("async el => { await el.decode(); return el.src.startsWith('blob:') && el.naturalWidth === 16 && el.naturalHeight === 16; }")
    else:
        expect(preview).to_have_count(0)
    for _ in range(2):
        with page.expect_download() as pending:
            row.get_by_role("button", name="Скачать", exact=True).click()
        saved = pending.value
        assert saved.url.startswith("blob:") and saved.suggested_filename == name
        assert saved.path().read_bytes() == raw
        saved.delete()
    assert len(downloads) == before + 1
    expect(row).to_contain_text(sha256(raw).hexdigest())
    if ext not in IMAGES:
        expect(row.locator("img, audio, video, iframe, object, embed")).to_have_count(0)
    print("CHECK", name, "preview" if ext in IMAGES or "--previews" in sys.argv else "download-only", sha256(raw).hexdigest(), flush=True)


def exercise(page, samples, downloads):
    for channel in CHANNELS:
        before = len(downloads)
        thread = open_dialog(page, channel)
        print("DIALOG", channel, flush=True)
        assert len(downloads) == before
        for ext, raw in samples.items():
            send(page, thread, ext, raw)
        assert len(downloads) == before
        expect(thread.locator("article")).to_have_count(20)
        for direction in ("in", "out"):
            for ext, raw in samples.items():
                check_file(page, thread, direction, ext, raw, downloads)
        assert len(downloads) - before == 20
        print("COMPLETE", channel, flush=True)


def main():
    key = Path(sys.argv[1])
    assert key.stat().st_mode & 0o077 == 0
    errors, downloads = [], []

    def guard(route):
        url = urlsplit(route.request.url)
        if url.scheme != "http" or url.netloc != "127.0.0.1:18812":
            errors.append("Blocked external request")
            route.abort()
        else:
            if url.path.endswith("messenger.download"):
                downloads.append(url.path)
            route.continue_()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(base_url=BASE, locale="ru-RU", service_workers="block",
                                  viewport={"width": 1440, "height": 960}, accept_downloads=True)
        ctx.set_default_timeout(60000)
        ctx.route("**/*", guard)
        ctx.route_web_socket(re.compile(r"^wss?://(?!127\.0\.0\.1:18812/)"), lambda ws: ws.close())
        page = ctx.new_page()
        page.on("pageerror", lambda err: errors.append(err.name))
        page.on("response", lambda r: errors.append((r.status, urlsplit(r.url).path))
                if r.status >= 400 else None)
        try:
            response = ctx.request.post(BASE + "/api/method/login",
                                        form=dict(usr="Administrator", pwd=key.read_text().strip()),
                                        max_redirects=0)
            assert response.ok
            if "--resume" not in sys.argv and "--verify" not in sys.argv:
                sync(page)
            assert not downloads
            samples = {ext: b64decode(data, validate=True)
                       for ext, data in json.loads(key.with_name("samples.json").read_text()).items()}
            assert set(samples) == set(FORMATS)
            exercise(page, samples, downloads)
        finally:
            print("Errors", errors, flush=True)
            page.close()
            ctx.unroute_all(behavior="ignoreErrors")
            ctx.close()
            browser.close()
        assert not errors


if __name__ == "__main__":
    main()
