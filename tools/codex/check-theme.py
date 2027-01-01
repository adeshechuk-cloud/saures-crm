"""Offline regression for SAURES styles. Requires Chromium, Playwright and Jinja2."""

import hashlib
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from jinja2 import Template
from playwright.sync_api import expect, sync_playwright

APP = (
    Path(__file__).resolve().parents[2] / "SAURES-CRM-frappe/app/saures_crm/saures_crm"
)
PUBLIC = APP / "public"
SITE = "https://preview.invalid"
STAGES = [
    {"name": name, "type": kind, "custom_saures_label": name, "color": "blue"}
    for name, kind in [("Договор", "Open"), ("Успех", "Won"), ("Отказ", "Lost")]
]
PIPE = {
    "kind": "CRM Deal",
    "active": 1,
    "is_default": 1,
    "name": "base",
    "title": "Основная",
    "stages": STAGES,
}
TOTALS = [
    {"status": "Договор", "currency": "RUB", "amount": 248000, "count": 1},
    {"status": "Договор", "currency": "EUR", "amount": 40, "count": 1},
    {"status": "Успех", "currency": "RUB", "amount": 82000, "count": 1},
    {"status": "Отказ", "currency": "RUB", "amount": 9000, "count": 1},
]
CLIENT = dict.fromkeys(
    [
        "legal_name",
        "inn",
        "kpp",
        "ogrn",
        "legal_address",
        "actual_address",
        "phone",
        "email",
        "city",
        "website",
        "source",
        "responsible",
        "description",
        "primary_contact",
    ]
)
CLIENT.update(
    name="CP-1",
    display_name="Аквапроект",
    category="Партнёр",
    kind="Организация",
    modified="2027-01-08",
)
DATA = {
    "list_counterparties": {
        "categories": ["Партнёр"],
        "users": [],
        "sources": [],
        "rows": [CLIENT],
        "next_page": None,
    },
    "catalog": {"pipelines": [PIPE], "can_create": []},
    "board": {
        "fields": [],
        "totals": TOTALS,
        "rows": [
            {
                "status": "Договор",
                "name": "DEAL-137",
                "creation": "2026-12-29 10:00:00",
                "custom_saures_project": "Поставка",
                "net_total": 248000,
                "currency": "RUB",
            }
        ],
    },
}


DATA["get_counterparty"] = {
    "counterparty": CLIENT,
    "users": [],
    "categories": [],
    "sources": [],
    "leads": [],
    "tasks": [],
    "deals": DATA["board"]["rows"],
    "comments": [],
    "history": [],
    "contacts": [],
    "limit": 50,
}
DATA["interactions"] = {"events": []}


def serve(route):
    url = urlsplit(route.request.url)
    if url.hostname != "preview.invalid":
        return route.abort()
    if url.path == "/saures":
        source = (APP / "www/saures.html").read_text()
        version = hashlib.sha256(
            (PUBLIC / "js/counterparties.js").read_bytes()
        ).hexdigest()[:12]
        assert f"counterparties.js?v={version}" in source
        body = Template(source.split("\n", 1)[1]).render(can_crm=True, csrf="synthetic")
        return route.fulfill(
            content_type="text/html; charset=utf-8",
            body=(
                '<!doctype html><html lang="ru"><link rel="stylesheet" href="/assets/saures_crm/css/brand.css">'
                + body
                + "</html>"
            ),
        )
    if url.path.startswith("/assets/saures_crm/"):
        path = (PUBLIC / url.path.removeprefix("/assets/saures_crm/")).resolve()
        if path.is_relative_to(PUBLIC) and path.is_file():
            return route.fulfill(path=path)
    if url.path.startswith("/api/method/"):
        return route.fulfill(json={"message": DATA[url.path.split(".")[-1]]})
    return route.abort()


def check(page):
    errors = []
    page.on("pageerror", lambda error: errors.append(error))
    page.route("**/*", serve)
    page.goto(SITE + "/saures")
    expect(page.locator("#sc-rows .sc-category")).to_have_text("Партнёр")
    expect(page.locator("#sc-new")).to_be_hidden()
    assert page.locator("#sc-rows button").bounding_box()["height"] >= 40
    page.get_by_text("Колонки", exact=True).click()
    column = page.locator("#sc-columns-menu input").last
    column.uncheck()
    expect(page.locator("#sc-rows td:last-child")).to_be_hidden()
    column.check()
    page.get_by_text("Колонки", exact=True).click()
    page.locator("#sc-rows button").click()
    expect(page.locator(".sc-related a").first).to_have_attribute(
        "href", "/crm/deals/DEAL-137"
    )
    expect(page.locator(".sc-quick")).to_be_visible()
    page.locator('.sc-quick [data-kind="task"]').click()
    expect(page.locator('.sc-timeline select[name="event_type"]')).to_have_value("task")
    page.locator("#sc-back").click()
    page.goto(SITE + "/saures?tab=deals")
    expect(page.locator("nav a[aria-current]")).to_have_text("Сделки")
    expect(page.locator(".sc-won strong")).to_have_text("82 000 ₽")
    expect(page.locator(".sc-active strong")).to_have_text("248 000 ₽ / 40 €")
    expect(page.locator(".sc-metric strong").last).to_have_text("1")
    expect(page.locator(".sc-board article a")).to_have_attribute(
        "href", "/crm/deals/DEAL-137"
    )
    expect(page.locator(".sc-board .sc-amount")).to_have_text("248 000 ₽")
    expect(page.locator(".sc-board .sc-pipeline-date")).to_have_text(
        "Создано 29.12.2026"
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.get_by_text("Список", exact=True).click()
    expect(page.locator(".sc-stack .sc-amount")).to_have_text("248 000 ₽")
    page.get_by_text("Канбан", exact=True).click()
    expect(page.locator(".sc-board article")).to_be_visible()
    page.locator(".sc-pipeline-toolbar").get_by_text("Фильтры", exact=True).click()
    expect(page.locator(".sc-pipeline-advanced")).to_be_visible()
    for width in (375, 681, 700, 768, 1024, 1440):
        page.set_viewport_size({"width": width, "height": 950})
        assert page.locator(".sc-pipeline-toolbar").evaluate(
            "el => el.scrollWidth <= el.clientWidth"
        ), width
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            width
        )
    assert not errors, errors


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(
            browser.new_page(
                viewport={"width": 375, "height": 812}, service_workers="block"
            )
        )
        browser.close()
        print("OK: реестр, категории, навигация, суммы по валютам, канбан и список")
