"""Isolated SAURES synthetic mail UI checks. No credential values or request bodies in reports."""
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit

from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:18806"
TAG = "qa635aa3c2ed"
REPORT = Path(__file__).with_suffix(".json")
results = {}
failures = []
errors = []


def check(number, test):
    key = f"MAIL-{number:02}"
    try:
        detail = test()
        results[key] = {"status": "PASS", "detail": detail}
    except Exception as exc:
        results[key] = {"status": "FAIL", "reason": type(exc).__name__,
                        "step": sys.exc_info()[2].tb_next.tb_lineno}
    print(key, results[key], flush=True)
    REPORT.write_text(json.dumps({"checks": results, "errors": errors, "http": failures},
                                 ensure_ascii=False, indent=2))


def request(path, **fields):
    response = context.request.get(BASE + path, params=fields, max_redirects=0)
    assert response.ok, response.status
    result = response.json()
    return result.get("message", result.get("data"))


def post(method, **fields):
    response = context.request.post(BASE + "/api/method/" + method, data=fields,
                                    headers={"X-Frappe-CSRF-Token": token}, max_redirects=0)
    assert response.ok, response.status
    return response.json()["message"]


def doc(doctype, name):
    return request("/api/resource/" + quote(doctype) + "/" + quote(str(name), safe=""))


def button(label, parent=None):
    return (parent or page).get_by_role("button", name=label, exact=True)


def text(label):
    return page.get_by_text(label, exact=True).first


def goto(path):
    page.goto(BASE + path, wait_until="domcontentloaded")


def center():
    goto("/crm/dashboard")
    text("Настройки").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text("Интеграции", exact=True)).to_be_visible()
    dialog.get_by_text("Электронная почта", exact=True).last.click()
    expect(dialog.get_by_text("Электронная почта · IMAP / SMTP", exact=True)).to_be_visible()
    expect(dialog.get_by_text("Добавить почтовый ящик", exact=True)).to_be_visible()
    return "Настройки → Интеграции → Электронная почта"


def services():
    dialog = page.get_by_role("dialog")
    for label in ("WestCall · Телефония", "Yandex SpeechKit · Расшифровка звонков",
                  "Telegram", "MAX"):
        expect(dialog.get_by_text(label + " · Недоступно в текущей версии", exact=True)).to_be_visible()
    assert not dialog.get_by_role("button", name=re.compile("Подключить")).count()
    for box in boxes:
        if box["email"] == TAG + "ui@example.invalid":
            continue
        title = box["title"] + " · " + box["email"]
        heading = dialog.get_by_text(title, exact=True)
        expect(heading).to_be_visible()
        section = heading.locator("..")
        assert box["enabled"] and box["status"] == "connected"
        expect(section.get_by_text("Подключено · Включён", exact=True)).to_be_visible()
        expect(section.get_by_text("IMAP OK · SMTP OK", exact=True)).to_be_visible()
    return "4 недоступных сервиса и 2 проверенных ящика, статусы сверены с API"


def configure():
    import secrets
    center()
    dialog = page.get_by_role("dialog")
    title = TAG + " UI"
    address = TAG + "ui@example.invalid"
    existing = next((row for row in boxes if row["email"] == address), None)
    if existing:
        assert existing["has_password"] and not existing["enabled"]
        assert existing["responsible"] == "Administrator" and existing["status"] == "unchecked"
        expect(dialog.get_by_text(title + " · " + address, exact=True)).to_be_visible()
        return {"status": existing["status"], "responsible": existing["responsible"],
                "detail": "Повторная сверка созданного ящика"}
    button("Добавить почтовый ящик").click()
    fields = [title, address, "Проверка", "imap.example.invalid", "smtp.example.invalid", address]
    for index, value in enumerate(fields):
        dialog.locator("input").nth(index).fill(value)
    dialog.get_by_role("combobox").first.click()
    page.get_by_role("option", name="Administrator", exact=True).click()
    dialog.locator('input[type=password]').fill(secrets.token_urlsafe(24))
    with page.expect_response(lambda r: r.url.endswith(".mail_accounts.save")) as saved:
        button("Сохранить", dialog).click()
    assert saved.value.ok
    result = saved.value.json()["message"]
    row = next(item for item in post("saures_crm.mail_accounts.list_accounts") if item["name"] == result["name"])
    assert row["email"] == address and row["has_password"] and not row["enabled"]
    assert row["responsible"] == "Administrator" and row["status"] == "unchecked"
    expect(dialog.get_by_text(title + " · " + address, exact=True)).to_be_visible()
    return {"status": row["status"], "responsible": row["responsible"]}


def open_mail():
    goto("/crm/dashboard")
    text("Почта").click()
    page.wait_for_url("**/crm/mail")
    expect(button("Написать письмо")).to_be_enabled()
    goto("/crm/mail?id=" + quote(first["name"]))
    expect(page.locator("article").get_by_text(first["body"], exact=True)).to_be_visible()
    expect(button("Ответить всем")).to_be_visible()
    expect(button("Переслать")).to_be_visible()


def create_lead():
    global lead
    if first["doctype"] == "CRM Lead":
        lead = first["reference"]
        record = doc("CRM Lead", lead)
        assert record["first_name"] == "UI " + TAG
        assert record["custom_saures_counterparty"] == first["counterparty"]
        return {"lead": lead, "mail": first["name"], "detail": "Повторная сверка ранее созданного лида"}
    assert first["doctype"] == "Saures Counterparty"
    open_mail()
    button("Создать лид").click()
    dialog = page.get_by_role("dialog")
    expect(dialog.get_by_text("Создать · Лид", exact=True)).to_be_visible()
    title = "UI " + TAG
    dialog.locator("input").first.fill(title)
    expect(dialog.get_by_text(first["counterparty"], exact=False).first).to_be_visible()
    dialog.get_by_role("combobox").last.click()
    page.get_by_role("option").first.click()
    with page.expect_response(lambda r: r.url.endswith(".mail.link")) as linked:
        button("Создать и связать", dialog).click()
    assert linked.value.ok
    row = linked.value.json()["message"]
    assert row["doctype"] == "CRM Lead" and row["name"] == first["name"]
    lead = row["reference"]
    record = doc("CRM Lead", lead)
    assert record["first_name"] == title and record["custom_saures_counterparty"] == first["counterparty"]
    assert post("saures_crm.mail.list_mail", id=first["name"])[0]["reference"] == lead
    return {"lead": lead, "mail": first["name"]}


def create_task():
    if not lead:
        open_mail()
    previous = request("/api/resource/CRM%20Task", filters=json.dumps({"title": first["subject"] + " · " + first["name"]}))
    if previous:
        assert len(previous) == 1
        task = doc("CRM Task", previous[0]["name"])
        assert task["reference_docname"] == first["counterparty"]
        assert task["reference_doctype"] == "Saures Counterparty"
        assert task["custom_saures_counterparty"] == first["counterparty"]
        assert task["title"] == first["subject"] + " · " + first["name"]
        return {"task": task["name"], "reference": task["reference_docname"],
                "detail": "Повторная сверка задачи, созданной через форму предыдущего прогона"}
    button("Создать задачу").click()
    dialog = page.get_by_role("dialog")
    title = first["subject"] + " · " + first["name"]
    expect(dialog.locator("input").first).to_have_value(title)
    with page.expect_response(lambda r: r.url.endswith("frappe.client.insert")) as inserted:
        dialog.get_by_role("button", name=re.compile("^Создать$|^Create$")).click()
    assert inserted.value.ok
    task = doc("CRM Task", inserted.value.json()["message"]["name"])
    assert task["title"] == title
    assert task["reference_docname"] == (lead or first["reference"])
    assert task["reference_doctype"] == ("CRM Lead" if lead else first["doctype"])
    assert task["custom_saures_counterparty"] == first["counterparty"]
    return {"task": task["name"], "reference": task["reference_docname"]}


def card(row):
    route = "leads" if row["doctype"] == "CRM Lead" else "deals"
    goto("/crm/" + route + "/" + quote(row["reference"]))
    expect(page.get_by_text(row["reference"], exact=False).first).to_be_visible()
    page.get_by_text(re.compile("^(Письма|Emails)$")).first.click()
    expect(button("Написать письмо")).to_be_visible()
    page.locator("button").filter(has_text=row["subject"]).first.click()
    expect(page.locator("article").get_by_text(row["body"], exact=True)).to_be_visible()
    expect(button("Вся переписка")).to_be_visible()
    return row["reference"]


def cards():
    rows = post("saures_crm.mail.list_mail", account=first["account"], folder="Received")
    refs = [card(next(row for row in rows if row["doctype"] == kind)) for kind in ("CRM Lead", "CRM Deal")]
    goto("/saures?counterparty=" + quote(first["counterparty"]))
    page.locator("#sc-card").get_by_text("Почта", exact=True).click()
    page.wait_for_url("**/crm/mail?**")
    expect(page.locator("button").filter(has_text=first["subject"]).first).to_be_visible()
    for row in page.locator("button").filter(has_text=first["subject"]).filter(has_text=first["sender"]).all():
        row.click()
        if page.locator("article").get_by_text(first["files"][0]["filename"], exact=False).count():
            break
    expect(page.locator("article").get_by_text(first["body"], exact=True)).to_be_visible()
    return refs + [first["counterparty"]]


def regression():
    rows = post("saures_crm.mail.list_mail", account=first["account"], folder="Received")
    for kind, route in (("CRM Lead", "leads"), ("CRM Deal", "deals")):
        row = next(item for item in rows if item["doctype"] == kind)
        goto("/crm/" + route + "/" + quote(row["reference"]))
        expect(page.get_by_text(row["reference"], exact=False).first).to_be_visible()
        page.get_by_text(re.compile("^(Комментарии|Comments)$")).first.click()
        expect(page.get_by_text(re.compile("^(Новый комментарий|New Comment|Добавить комментарий)$")).first).to_be_visible()
        page.get_by_text(re.compile("^(Задачи|Tasks)$")).nth(1).click()
        expect(page.get_by_text(re.compile("^(Новая задача|New Task|Создать задачу)$")).first).to_be_visible()
        record = doc(kind, row["reference"])
        assert record["custom_saures_counterparty"] == first["counterparty"]
    assert not errors
    return "Карточки лида и сделки, вкладки комментариев и задач, сохранена связь с контрагентом"


def route_guard(route):
    url = urlsplit(route.request.url)
    if url.scheme == "http" and url.netloc == "127.0.0.1:18806":
        route.continue_()
    else:
        route.abort()


if __name__ == "__main__":
    lead = None
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        context = browser.new_context(base_url=BASE, locale="ru-RU", service_workers="block",
                                      viewport={"width": 1440, "height": 960})
        context.set_default_timeout(12000)
        context.route("**/*", route_guard)
        context.route_web_socket(re.compile(r"^wss?://(?!127\.0\.0\.1:18806/)"), lambda ws: ws.close())
        auth = Path(sys.argv[1])
        assert auth.stat().st_mode & 0o077 == 0
        context.add_cookies([{"name": "sid", "value": auth.read_text().strip(), "url": BASE}])
        assert request("/api/method/frappe.auth.get_logged_user") == "Administrator"
        page = context.new_page()
        page.on("pageerror", lambda err: errors.append(err.name))
        page.on("response", lambda r: failures.append((r.status, urlsplit(r.url).path))
                if r.status >= 400 else None)
        goto("/crm/dashboard")
        token = page.evaluate("window.csrf_token")
        assert token
        boxes = [row for row in post("saures_crm.mail_accounts.list_accounts")
                 if row["email"].startswith(TAG)]
        assert len(boxes) >= 2
        main = next(row for row in boxes if row["email"].startswith(TAG + "@"))
        first = next(row for row in post("saures_crm.mail.list_mail", account=main["name"], folder="Received")
                     if row["files"] and "first." + TAG in row["message_id"])
        assert first["counterparty"]
        checks = ((1, center), (2, services), (3, configure), (40, create_lead), (41, create_task),
                  (42, cards), (58, regression))
        if len(sys.argv) > 2 and REPORT.exists():
            results.update(json.loads(REPORT.read_text())["checks"])
        for number, test in checks:
            if len(sys.argv) == 2 or str(number) in sys.argv[2:]:
                check(number, test)
        browser.close()
