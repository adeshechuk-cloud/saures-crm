"""Profile selection in an isolated site, with a stubbed SpeechKit availability check.
See stage7-ui.py for the browser session file format. Use a fresh browser context.
"""
import json
from pathlib import Path
import runpy
import sys
from urllib.parse import parse_qs

from playwright.sync_api import expect, sync_playwright

ui = runpy.run_path(str(Path(__file__).with_name("stage7-ui.py")))
BASE = ui["BASE"]
REQUEST = BASE + "/api/method/saures_crm.speech.request"


def section(page, name):
    page.goto(BASE + "/crm/call-logs?open=" + name)
    block = page.get_by_role("dialog").locator("section").filter(has_text="Расшифровка ·").last
    expect(block).to_be_visible()
    return block


def submit(page, name, previous):
    block = section(page, name)
    selector = block.get_by_role("combobox")
    expected = ["en-US"] if previous else ["ru-RU", "en-US"]
    expect(selector).to_be_visible()
    expect(selector).to_have_text(expected[0])
    selector.click()
    options = page.get_by_role("option")
    expect(options).to_have_text(expected)
    page.get_by_role("option", name="en-US", exact=True).click()
    expect(selector).to_have_text("en-US")
    button = block.get_by_role("button", name="Расшифровать разговор")
    prompts, calls = [], []

    def prompt(dialog):
        prompts.append(dialog.message)
        dialog.dismiss() if len(prompts) == 1 else dialog.accept()

    def capture(req):
        if req.url == REQUEST:
            calls.append(req)

    page.on("dialog", prompt)
    page.on("request", capture)
    try:
        button.click()
        assert len(prompts) == 1 and "en-US" in prompts[0] and "0,1515 ₽" in prompts[0]
        assert not calls
        with page.expect_response(lambda r: r.url == REQUEST) as response:
            button.click()
        assert response.value.ok and response.value.json()["message"]["status"] == "queued"
        expect(block.locator("h3")).to_have_text("Расшифровка · Ожидает обработки")
        expect(selector).to_have_count(0)
        if previous:
            expect(block.get_by_text("Тестовая фраза", exact=True).first).to_be_visible()
        assert len(calls) == 1 and len(prompts) == 2 and prompts[0] == prompts[1]
        req, = calls
        assert req.method == "POST"
        if "application/json" in req.headers.get("content-type", ""):
            args = json.loads(req.post_data)
        else:
            args = {k: v[0] for k, v in parse_qs(req.post_data).items()}
        assert args["language"] == "en-US" and args["name"] == name and str(args["confirm"]) == "1"
        print("PASS select / dismiss / confirm / queued", expected, flush=True)
    finally:
        page.remove_listener("dialog", prompt)
        page.remove_listener("request", capture)


def history(page, name, previous):
    block = section(page, name)
    expect(block.locator("h3")).to_have_text("Расшифровка · Завершена")
    block.get_by_placeholder("Найти в тексте").fill("phrase")
    expect(block.locator("mark")).to_have_text("phrase")
    records = block.locator("details")
    expect(records).to_have_count(2 if previous else 1)
    for record in records.all():
        record.locator("summary").click()
    expect(block.get_by_text("v3/async/general/en-US/WAV", exact=False).first).to_be_visible()
    if previous:
        expect(block.get_by_role("combobox")).to_have_count(0)
        expect(block.get_by_text("Тестовая фраза", exact=True).first).to_be_visible()
        expect(block.get_by_text("v3/async/general/ru-RU/WAV", exact=False).first).to_be_visible()
    else:
        expect(block.get_by_role("combobox")).to_have_text("ru-RU")
    print("PASS history and search", records.count(), flush=True)


if __name__ == "__main__":
    mode, filename, old, fresh = sys.argv[1:]
    auth = Path(filename)
    assert auth.stat().st_mode & 0o077 == 0
    expect.set_options(timeout=90000)
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(base_url=BASE, locale="ru-RU", service_workers="block",
                                  viewport={"width": 1440, "height": 960})
        ctx.set_default_timeout(180000)
        ctx.route("**/*", ui["guard"])
        ctx.route_web_socket(ui["re"].compile(r"^wss?://(?!127\.0\.0\.1:18807/)"), lambda ws: ws.close())
        ctx.add_cookies([dict(name="sid", value=auth.read_text().strip(), url=BASE)])
        ping = ctx.request.get(BASE + "/api/method/ping", max_redirects=0)
        if not ping.ok or ping.headers.get("x-saures-qa") != "stage7-offline":
            raise RuntimeError("Isolated QA backend required")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(e.name))
        page.on("response", lambda r: errors.append((r.status, ui["urlsplit"](r.url).path))
                if r.status >= 400 else None)
        try:
            if mode == "base":
                ui["check_settings"](page)
                ui["check_calls"](page, old)
            else:
                test = {"submit": submit, "history": history}[mode]
                test(page, fresh, False)
                test(page, old, True)
            assert not errors, errors
            print("PASS", mode, browser.version)
        finally:
            if errors:
                print("Errors", errors, flush=True)
            browser.close()
