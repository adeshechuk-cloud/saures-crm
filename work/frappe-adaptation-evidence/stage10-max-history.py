"""Offline browser regression. The loopback origin is fulfilled entirely by Playwright."""
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright


APP = Path(__file__).resolve().parents[2] / "SAURES-CRM-frappe/app/saures_crm/saures_crm"
ORIGIN = "http://127.0.0.1"
DIALOG = "max-dialog"
CP = "cp-qa"
THREAD = f"{ORIGIN}/saures?tab=messengers&dialog={DIALOG}"
CARD = f"{ORIGIN}/saures?counterparty={CP}"
TITLE = "Контрагент MAX"
TEXT = "Синтетическое сообщение MAX"


def page_source():
    template = (APP / "www/saures.html").read_text()
    body = template.split('{% block page_content %}')[1].split('{% endblock %}')[0]
    body = body.replace("{{ csrf | e }}", "synthetic").replace("{{ '1' if can_create else '0' }}", "0")
    body = body.replace("{{ '1' if can_crm else '0' }}", "1")
    body = body[:body.index("<header")] + body[body.index('<div id="sc-list"'):]
    scripts = template.split("{% block script %}")[1].split("{% endblock %}")[0]
    return "<!doctype html><meta charset=utf-8>" + body + scripts


def check(browser):
    context = browser.new_context(service_workers="block")
    page = context.new_page()
    page.set_default_timeout(6000)
    denied, errors, requests = [], [], []
    page.on("pageerror", lambda err: errors.append(str(err)))
    account = dict(name="max", channel="MAX", title="QA", verified=1, enabled=1)
    dialog = dict(name=DIALOG, account="max", title="Диалог MAX", channel="MAX", cp=CP,
                  peer="12345", unread=0, send_scope="a" * 64)
    message = dict(name="message-1", direction="in", body=TEXT, status="Получено", external_id="mid.1")
    cp = dict.fromkeys("legal_name inn kpp ogrn city phone email category responsible website legal_address "
                       "actual_address source description primary_contact".split())
    cp.update(name=CP, display_name=TITLE, kind="Физлицо", modified="2026-12-27")
    card = dict(counterparty=cp,
                categories=[], users=[], sources=[], contacts=[], leads=[], deals=[], tasks=[],
                comments=[], history=[], calls=[], limit=50, can_write=False)
    html = page_source()
    assets = {}
    for name in ("pipelines.js", "messengers.js", "counterparties.js"):
        assets[f"{ORIGIN}/assets/saures_crm/js/{name}"] = (APP / "public/js" / name).read_text()

    def serve(route):
        req = route.request
        if req.url in (THREAD, CARD) and req.method == "GET":
            return route.fulfill(body=html, content_type="text/html; charset=utf-8")
        if req.url in assets and req.method == "GET":
            return route.fulfill(body=assets[req.url], content_type="text/javascript; charset=utf-8")
        url = urlsplit(req.url)
        if req.url.startswith(ORIGIN + "/api/method/"):
            method = url.path.split("/api/method/")[1]
            requests.append(method)
            if method == "saures_crm.counterparty.api.get_counterparty" and req.method == "GET":
                if parse_qs(url.query) == {"name": [CP]}:
                    return route.fulfill(json={"message": card})
            if method.startswith("saures_crm.messenger.") and req.method == "POST":
                args = req.post_data_json
                if method.endswith(".dialogs") and args == {}:
                    return route.fulfill(json={"message": [dialog]})
                if method.endswith(".accounts") and args == {}:
                    return route.fulfill(json={"message": [account]})
                if method.endswith(".thread") and args == {"name": DIALOG, "offset": 0}:
                    return route.fulfill(json={"message": [message]})
                if method.endswith(".history") and args == {"name": CP, "doctype": "Saures Counterparty"}:
                    row = dict(message, channel="MAX", account="QA", title=dialog["title"], dialog=DIALOG)
                    return route.fulfill(json={"message": [row]})
        denied.append(req.url)
        return route.abort()

    context.route("**/*", serve)
    page.goto(THREAD)
    expect(page.locator(".sc-thread article p")).to_have_text(TEXT)
    page.get_by_role("link", name=TITLE, exact=True).click()
    expect(page).to_have_url(CARD)
    expect(page.locator("#sc-card h1")).to_have_text(TITLE)
    event = page.locator("#sc-card article.sc-event").filter(has_text=TEXT)
    expect(event).to_have_count(1)
    event.get_by_role("link", name="MAX · QA · Диалог MAX", exact=True).click()
    expect(page).to_have_url(THREAD)
    expect(page.locator(".sc-thread article p")).to_have_text(TEXT)
    expect(page.get_by_role("link", name=TITLE, exact=True)).to_be_visible()
    assert requests.count("saures_crm.messenger.history") == 1
    assert requests.count("saures_crm.messenger.thread") == 2
    assert not denied and not errors, (denied, errors)
    context.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        check(browser)
        print("PASS MAX dialog → counterparty → MAX dialog", browser.version)
        browser.close()
