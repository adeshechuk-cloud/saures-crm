"""Run with the QA site's private SID file after synthetic worker fixtures exist."""
from pathlib import Path
import re
import sys
from urllib.parse import quote, urlsplit
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright

base = "http://127.0.0.1:18846"
cookie = Path(sys.argv[1])
assert cookie.stat().st_mode & 0o077 == 0
with sync_playwright() as pw:
    browser = pw.chromium.launch(channel="chrome", headless=True)
    context = browser.new_context(service_workers="block", locale="ru-RU")
    context.route("**/*", lambda route: route.continue_() if route.request.url.startswith(base + "/") else route.abort())
    context.route_web_socket(re.compile(r"^wss?://(?!127\.0\.0\.1:18846/)"), lambda ws: ws.close())
    context.add_cookies([dict(name="sid", value=cookie.read_text().strip(), url=base)])
    page = context.new_page()
    page.set_default_timeout(90000)
    expect.set_options(timeout=60000)
    page.goto(base + "/crm/mail")
    button = lambda label: page.get_by_role("button", name=label, exact=True)
    button("Настройки").or_(page.get_by_text("Skip setup", exact=True)).first.wait_for()
    if page.get_by_text("Skip setup", exact=True).is_visible() or "/setup" in page.url:
        page.get_by_text("Skip setup", exact=True).click()
        page.get_by_text("Skip setup", exact=True).last.click()
        page.wait_for_url(re.compile(r"/crm/(?!setup)"))
        page.goto(base + "/crm/mail")
    button("Настройки").last.click()
    expect(page.get_by_text("Электронная почта · IMAP / SMTP", exact=True)).to_be_visible()
    section = page.locator("section").filter(has=button("Тестовое письмо")).first
    section.get_by_role("button", name="Тестовое письмо", exact=True).click()
    recipient = section.get_by_text("Получатель тестового письма", exact=False).inner_text().split(" · ")[-1]
    assert recipient.endswith("@example.invalid")
    section.get_by_role("button", name="Отправить тестовое письмо", exact=True).click()
    link = section.get_by_role("link", name="Посмотреть статус тестового письма")
    expect(link).to_be_visible()
    msg_id = link.get_attribute("href").split("id=")[-1]
    link.click()
    expect(page.get_by_text("Проверка доставки SAURES CRM", exact=True).first).to_be_visible()
    headers = {"X-Frappe-CSRF-Token": page.evaluate("window.csrf_token")}

    def post(method, **data):
        res = context.request.post(base + "/api/method/saures_crm.mail." + method, data=data,
                                   headers=headers, max_redirects=0, timeout=60000)
        assert res.ok, res.status
        return res.json()["message"]

    sent = post("read", id=msg_id)
    assert sent["recipients"] == recipient and sent["status"] in ("Queued", "Sending", "Sent")
    incoming = next(m for m in post("list_mail", account=sent["account"], folder="Received") if not m["reference"])
    page.goto(base + "/crm/mail?id=" + quote(incoming["name"]))
    button("Создать контрагента").click()
    dialog = page.get_by_role("dialog")
    title = "Синтетический отправитель " + uuid4().hex[:8]
    dialog.locator("input[maxlength='140']").first.fill(title)
    button("Создать и связать").click()
    expect(dialog).to_have_count(0)
    saved = post("read", id=incoming["name"])
    assert saved["doctype"] == "Saures Counterparty" and saved["reference"]
    page.reload()
    expect(button("Изменить связь")).to_be_visible()
    assert post("read", id=incoming["name"])["reference"] == saved["reference"]
    assert not button("Создать контрагента").count()
    print("PASS UI queue confirmation, self-recipient, linked counterparty after reload")
    browser.close()
