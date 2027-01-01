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


def check_messengers(page):
    errors = []
    page.on("pageerror", lambda exc: errors.append(exc))
    page.route("**/*", serve)
    accounts = [
        {
            "name": "a",
            "title": "Продажи",
            "channel": "Telegram",
            "enabled": 1,
            "verified": 1,
        },
        {"name": "b", "title": "Офис", "channel": "MAX", "enabled": 1, "verified": 0},
    ]
    dialogs = [
        {
            "name": "one",
            "title": "Тест 1",
            "channel": "Telegram",
            "account": "a",
            "send_scope": "a" * 64,
        },
        {
            "name": "two",
            "title": "Тест 2",
            "channel": "MAX",
            "account": "b",
            "unread": 2,
            "send_scope": "b" * 64,
        },
    ]
    DATA.update(
        dialogs=dialogs,
        accounts=accounts,
        profiles=[],
        thread=[
            {
                "name": "msg",
                "direction": "in",
                "external_id": "123",
                "body": "Вопрос",
                "status": "Получено",
            },
            {
                "name": "msg2",
                "direction": "out",
                "body": "Ответ",
                "status": "Принято провайдером",
            },
        ],
    )
    page.goto(SITE + "/saures?tab=messengers")
    links = page.locator(".sc-dialogs a")
    expect(links).to_have_count(2)
    page.locator(".sc-unread input").check()
    expect(links).to_have_count(1)
    expect(links).to_contain_text("Тест 2")
    links.first.click()
    expect(page.locator(".sc-thread .sc-out")).to_contain_text("Ответ")
    expect(page.locator(".sc-chat-compose")).to_be_hidden()
    page.locator('.sc-dialog-filters select[name="channel"]').select_option("Telegram")
    expect(links).to_have_count(1)
    links.first.click()
    expect(page.locator(".sc-chat-compose")).to_be_visible()
    page.get_by_role("button", name="Ответить", exact=True).click()
    expect(page.locator(".sc-chat-compose p")).to_contain_text("Вопрос")
    page.get_by_role("button", name="Отменить", exact=True).click()
    file = page.locator(".sc-chat-file input")
    file.set_input_files(
        {"name": "пример.txt", "mimeType": "text/plain", "buffer": b"test"}
    )
    expect(page.locator(".sc-chat-file")).to_contain_text("пример.txt")
    page.get_by_role("button", name="Убрать вложение").click()
    assert file.evaluate("el => el.files.length") == 0
    expect(page.locator(".sc-chat-file")).to_contain_text("Прикрепить файл")
    for width in (390, 768, 1024, 1100, 1440):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), (
            width
        )
        assert page.locator(".sc-messengers > section").evaluate_all(
            "panels => panels.every(el => el.scrollWidth <= el.clientWidth)"
        ), width
    assert not errors, errors


def check_catalog(page):
    page.set_content("<main></main>")
    page.evaluate("""() => {
        const main = document.querySelector("main")
        window.actions = []
        window.pageStub = {
            wrapper: { addClass: cls => main.classList.add(cls) },
            set_title: title => document.title = title,
            main: { find: selector => main.querySelectorAll(selector), prepend: el => main.prepend(el) },
            add_inner_button: label => actions.push(label),
            add_menu_item: label => actions.push(label),
        }
        window.frappe = {
            listview_settings: {'CRM Product': { onload: () => actions.push("native") }},
            model: {can_read: name => name === "Saures Counterparty" && window.allowed},
            user: {has_role: role => role === "System Manager" && window.allowed}
        }
    }""")
    page.add_script_tag(path=str(PUBLIC / "js/product_list.js"))
    load = "frappe.listview_settings['CRM Product'].onload({page: pageStub})"
    page.evaluate(load)
    expect(page).to_have_title("Каталог товаров")
    expect(page.locator("main.saures-catalog")).to_have_count(1)
    expect(page.locator("nav")).to_have_count(0)
    assert page.evaluate("actions") == ["native"]
    page.evaluate("window.allowed = true")
    page.evaluate(load)
    assert page.evaluate("actions") == [
        "native",
        "native",
        "Импорт каталога",
        "Отменить импорт",
    ]
    page.evaluate(load)
    expect(page.locator("nav a")).to_have_attribute("href", "/saures")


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
    DATA["catalog"]["pipelines"].append(dict(PIPE, name="main", kind="CRM Lead"))
    DATA["board"] = {
        "rows": [
            {
                "name": "LEAD-1",
                "lead_name": "Запрос",
                "status": "Договор",
                "source_label": "Сайт",
            },
            {
                "name": "LEAD-2",
                "lead_name": "Заявка",
                "status": "Успех",
                "converted": 1,
            },
        ],
        "totals": [
            {"status": "Договор", "count": 1},
            {"status": "Успех", "count": 1, "converted": 1},
        ],
        "fields": [
            {"fieldname": "source_label", "fieldtype": "Data", "label": "Источник"}
        ],
    }
    page.goto(SITE + "/saures?tab=leads")
    rows = page.locator(".sc-lead-list tbody tr")
    expect(rows).to_have_count(2)
    expect(rows.first.locator("a")).to_have_attribute("href", "/crm/leads/LEAD-1")
    expect(rows.first).to_contain_text("Источник · Сайт")
    expect(rows.first.locator("button")).to_have_count(1)
    expect(rows.last.locator("button")).to_have_count(0)
    expect(page.locator(".sc-metric strong").nth(3)).to_have_text("50 %")
    DATA["catalog"]["can_create"] = ["CRM Deal"]
    page.reload()
    expect(rows.first.locator("button")).to_have_count(2)
    for width in (390, 768, 1024, 1440):
        page.set_viewport_size({"width": width, "height": 950})
        for action in rows.first.locator("button").all():
            box = action.bounding_box()
            assert box and 0 <= box["x"] <= width - box["width"], (width, box)
    page.get_by_text("Канбан", exact=True).click()
    expect(page.locator(".sc-board article")).to_have_count(2)
    page.get_by_text("Список", exact=True).click()
    expect(rows).to_have_count(2)
    assert not errors, errors


def check_statistics(page):
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.route("**/*", serve)
    leads = dict(PIPE, name="leads", kind="CRM Lead")
    DATA["catalog"] = {
        "pipelines": [PIPE, leads],
        "colors": ["blue", "red", "green"],
        "manage": False,
        "can_create": [],
    }
    DATA["dashboard"] = {
        "CRM Deal": [dict(v, custom_saures_pipeline="base") for v in TOTALS],
        "CRM Lead": [
            {
                "custom_saures_pipeline": "leads",
                "status": "Успех",
                "count": 1,
                "converted": 1,
            }
        ],
    }
    page.goto(SITE + "/saures?tab=dashboard")
    panels = page.locator(".sc-reports .sc-panel")
    expect(panels).to_have_count(2)
    expect(panels.first.locator(".sc-active strong")).to_have_text("248 000 ₽ / 40 €")
    for width in (390, 768, 1024, 1181, 1440):
        page.set_viewport_size({"width": width, "height": 950})
        assert page.evaluate("document.documentElement.scrollWidth") <= width
    select = page.locator("select[name=pipeline]")
    select.select_option("leads")
    page.get_by_text("Показать", exact=True).click()
    expect(panels).to_have_count(1)
    expect(panels).to_contain_text("100 %")
    leads["stages"] = STAGES + [{"name": "Новый", "type": "Open"}]
    DATA["dashboard"]["CRM Lead"].append(
        {"custom_saures_pipeline": "leads", "status": "Новый", "count": 3}
    )
    page.get_by_text("Обновить", exact=True).click()
    expect(panels.locator("li").last).to_contain_text("75 %")
    expect(panels.locator(".sc-metric strong").nth(3)).to_have_text("25 %")
    expect(select).to_have_value("leads")
    page.goto(SITE + "/saures?tab=pipelines")
    expect(page.get_by_text("Доступно системному администратору.")).to_be_visible()
    create = page.get_by_text("Создать воронку", exact=True)
    expect(create).to_have_count(0)
    DATA["catalog"]["manage"] = True
    DATA["options"] = {
        "CRM Lead Source": ["Сайт"],
        "CRM Lost Reason": [],
        "Saures Counterparty Category": [],
    }
    page.reload()
    expect(create).to_have_count(2)
    expect(page.locator(".sc-dictionaries form")).to_have_count(3)
    create.first.click()
    expect(page.locator("input[name=stage_title]")).to_have_count(3)
    assert not errors, errors


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        check(
            browser.new_page(
                viewport={"width": 375, "height": 812}, service_workers="block"
            )
        )
        check_catalog(browser.new_page())
        check_messengers(browser.new_page())
        check_statistics(browser.new_page())
        browser.close()
        print(
            "OK: реестр, лиды, каталог, мессенджеры, навигация, суммы по валютам, канбан, список, статистика и настройки воронок"
        )
