"""Local 18808 browser checks. Arguments are private sid path, Telegram and MAX dialog IDs."""
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:18808"
RAW = "Пример вложения\n".encode()


def check(page, name, is_max, downloads):
    page.goto(BASE + "/saures?tab=messengers&dialog=" + name, wait_until="domcontentloaded")
    thread = page.locator(".sc-thread")
    files = thread.locator("article").filter(has_text="file.txt")
    expect(files).to_have_count(2)
    assert not downloads
    for label in ("Входящее", "Исходящее"):
        row = files.filter(has_text=label)
        expect(row).to_contain_text("text/plain")
        expect(row).to_contain_text("SHA-256")
        expect(row.get_by_role("button", name="Просмотреть")).to_have_count(0)
        button = row.get_by_role("button", name="Скачать", exact=True)
        for _ in range(2):
            with page.expect_download() as pending:
                button.click()
            saved = pending.value
            assert saved.url.startswith("blob:") and saved.suggested_filename == "file.txt"
            assert saved.path().read_bytes() == RAW
            saved.delete()
    assert len(downloads) == 2
    if is_max:
        preview = thread.locator("article").filter(has_text="preview.png")
        preview.get_by_role("button", name="Просмотреть").click()
        image = preview.locator("img")
        expect(image).to_be_visible()
        assert image.evaluate("el => el.src.startsWith('blob:') && el.naturalWidth === 2")
        assert len(downloads) == 3
    field = page.locator('input[type="file"]')
    field.set_input_files(dict(name="local.txt", mimeType="text/plain", buffer=RAW))
    assert field.evaluate("el => el.files[0].name") == "local.txt"
    page.get_by_role("button", name="Убрать вложение").click()
    assert field.evaluate("el => el.files.length") == 0
    print("OK", "MAX" if is_max else "Telegram", "download, cache, local selection", flush=True)


def main():
    sid = Path(sys.argv[1])
    assert sid.stat().st_mode & 0o077 == 0
    errors, downloads = [], []

    def guard(route):
        url = urlsplit(route.request.url)
        if url.scheme != "http" or url.netloc != "127.0.0.1:18808":
            route.abort()
        elif url.path.endswith(".send"):
            errors.append("Unexpected send")
            route.abort()
        else:
            if url.path.endswith(".download"):
                downloads.append(url.path)
            route.continue_()

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(base_url=BASE, locale="ru-RU", service_workers="block",
                                  viewport={"width": 1440, "height": 960}, accept_downloads=True)
        ctx.set_default_timeout(20000)
        ctx.route("**/*", guard)
        ctx.route_web_socket(re.compile(r"^wss?://(?!127\.0\.0\.1:18808/)"), lambda ws: ws.close())
        ctx.add_cookies([dict(name="sid", value=sid.read_text().strip(), url=BASE)])
        page = ctx.new_page()
        page.on("pageerror", lambda err: errors.append(err.name))
        page.on("response", lambda r: errors.append((r.status, urlsplit(r.url).path))
                if r.status >= 400 else None)
        try:
            for index, name in enumerate(sys.argv[2:4]):
                downloads.clear()
                check(page, name, index == 1, downloads)
        finally:
            print("Errors", errors, flush=True)
            page.close()
            ctx.unroute_all(behavior="ignoreErrors")
            ctx.close()
            browser.close()
        assert not errors


if __name__ == "__main__":
    main()
