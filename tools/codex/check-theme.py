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


def check_sale(page, out):
    """Drive real controls with a stateful, synthetic RPC fixture."""
    from urllib.parse import parse_qs

    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("dialog", lambda d: (errors.append(d.message), d.dismiss()))
    page.set_default_timeout(12000)
    lead, deal = "CRM Lead", "CRM Deal"
    cp = DATA["get_counterparty"]
    cp["can_create_lead"] = True
    cp["deals"] = []
    cp["leads"] = []
    client = cp["counterparty"]
    client["creation"] = "2027-01-08 10:11:12.345678"
    DATA["list_counterparties"]["rows"] = []
    DATA["list_fields"] = []

    def pipe(kind, labels):
        return dict(
            PIPE,
            kind=kind,
            name=kind,
            stages=[
                {"name": n, "type": t, "custom_saures_label": n, "color": "blue"}
                for n, t in zip(labels, ["Open", "Ongoing", "Won", "Lost"], strict=True)
            ],
        )

    DATA["catalog"] = {
        "pipelines": [
            pipe(lead, ["New", "Квалификация", "Конвертирован", "Отказ"]),
            pipe(deal, ["Предложение", "Договор", "Успех", "Отказ"]),
        ],
        "can_create": [lead, deal],
    }
    records = {}
    writes = []

    def fixture(route):
        req = route.request
        u = urlsplit(req.url)
        if u.hostname != "preview.invalid":
            return route.abort()
        if u.path == "/saures":
            source = (APP / "www/saures.html").read_text().split("\n", 1)[1]
            html = Template(source).render(
                can_crm=True,
                can_create=True,
                can_catalog=True,
                viewer_name="Анна Орлова",
                csrf="synthetic",
            )
            return route.fulfill(
                content_type="text/html",
                body='<!doctype html><html lang="ru"><meta charset="utf-8"><link rel="stylesheet" href="/assets/saures_crm/css/brand.css">'
                + html
                + "</html>",
            )
        if u.path == "/crm/deals/D-1":
            return route.fulfill(status=200, body="")
        key = u.path.split(".")[-1]
        if req.method == "POST" and key != "interactions":
            a = req.post_data_json
            writes.append(key)
            assert req.headers["x-frappe-csrf-token"] == "synthetic"
            if key == "create_counterparty":
                assert a["data"]["display_name"] == "Аквапроект" and a["request_id"]
                client.update(a["data"])
                DATA["list_counterparties"]["rows"] = [client]
                result = client
            elif key == "create_lead":
                assert (
                    a["counterparty"] == client["name"]
                    and a["request_id"]
                    and a["pipeline"] == lead
                    and a["status"] == "New"
                )
                result = records[lead] = {
                    "name": "L-1",
                    "lead_name": a["first_name"],
                    "custom_saures_counterparty": client["name"],
                    "organization_name": client["display_name"],
                    "status": a["status"],
                    "modified": "v1",
                }
            elif key == "move":
                row = records[a["doctype"]]
                assert (
                    a["name"] == row["name"]
                    and a["modified"] == row["modified"]
                    and a["pipeline"] == a["doctype"]
                )
                row.update(status=a["status"], modified=row["modified"] + "x")
                result = row
            elif key == "convert_to_deal":
                assert (
                    a["lead"] == records[lead]["name"]
                    and records[lead]["status"] == "Квалификация"
                )
                assert (
                    a["if_converted"] == "Return Existing"
                    and a["pipeline"] == deal
                    and a["deal"]["status"] == "Предложение"
                )
                records[lead].update(converted=1, status="Конвертирован")
                records[deal] = {
                    "name": "D-1",
                    "lead": a["lead"],
                    "custom_saures_project": records[lead]["lead_name"],
                    "organization_name": client["display_name"],
                    "custom_saures_counterparty": client["name"],
                    "status": a["deal"]["status"],
                    "modified": "v1",
                    "currency": "RUB",
                    "net_total": 0,
                }
                result = "D-1"
            else:
                raise AssertionError(key)
            return route.fulfill(json={"message": result})
        if key == "board":
            row = records[parse_qs(u.query)["doctype"][0]]
            DATA["board"] = {
                "fields": [],
                "rows": [row],
                "totals": [
                    {
                        "status": row["status"],
                        "count": 1,
                        "currency": "RUB",
                        "amount": 0,
                        "converted": row.get("converted", 0),
                    }
                ],
            }
        return serve(route)

    page.route("**/*", fixture)

    def snap(name):
        for width in (390, 768, 1024, 1440):
            page.set_viewport_size({"width": width, "height": 950})
            assert page.evaluate("document.documentElement.scrollWidth") <= width, (
                name,
                width,
            )
        if out:
            page.evaluate("document.fonts.ready")
            page.screenshot(path=out / (name + ".png"), full_page=True)

    def click(text):
        page.get_by_role("button", name=text, exact=True).click()

    def save():
        page.locator(".sc-form button[type=submit]").click()

    def move(status):
        click("Переместить")
        page.locator(".sc-form select[name=status]").select_option(status)
        snap("move-" + status)
        save()
        expect(page.locator(".sc-form")).to_have_count(0)

    if out:
        out.mkdir(parents=True, exist_ok=True)
    page.goto(SITE + "/saures")
    click("Создать контрагента")
    page.fill("input[name=display_name]", "Аквапроект")
    page.fill("input[name=legal_name]", "ООО «Аквапроект»")
    page.fill("input[name=email]", "sales@example.invalid")
    snap("company")
    save()
    expect(page.get_by_role("button", name="Создать лид", exact=True)).to_be_visible()
    expect(page.locator("#sc-card")).to_contain_text("08.01.2027 · 10:11")
    snap("client")
    click("Создать лид")
    page.fill("input[name=first_name]", "Оснащение жилого комплекса")
    expect(page.locator(".sc-form select[name=status]")).to_have_value("New")
    expect(page.locator(".sc-form select[name=status] option:checked")).to_have_text(
        "Новый"
    )
    snap("lead")
    save()
    expect(page.locator('#sc-card a[href="/crm/leads/L-1"]')).to_be_visible()
    snap("created")
    page.get_by_role("link", name="К списку лидов", exact=True).click()
    move("Квалификация")
    expect(page.locator(".sc-lead-list tbody")).to_contain_text("Квалификация")
    snap("qualified")
    click("Конвертировать")
    snap("convert")
    save()
    page.wait_for_url(SITE + "/crm/deals/D-1")
    page.goto(SITE + "/saures?tab=leads")
    expect(page.locator(".sc-lead-list tbody")).to_contain_text("Конвертирован")
    expect(page.get_by_role("button", name="Конвертировать")).to_have_count(0)
    page.locator('nav a[href="/saures?tab=deals"]').click()
    move("Договор")
    move("Успех")
    expect(page.locator(".sc-board .sc-deal-result")).to_be_in_viewport()
    expect(page.locator('.sc-board a[href="/crm/deals/D-1"]')).to_be_focused()
    page.reload()
    card = page.locator('.sc-board article:has(a[href="/crm/deals/D-1"])')
    expect(card.locator(".sc-deal-result")).to_have_text("Успешно закрыта")
    expect(card.locator("button")).to_have_count(0)
    expect(page.locator(".sc-metric strong").nth(2)).to_have_text("1")
    snap("won")
    assert writes == [
        "create_counterparty",
        "create_lead",
        "move",
        "convert_to_deal",
        "move",
        "move",
    ], writes
    assert not errors, errors


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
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
        check_sale(
            browser.new_page(locale="ru-RU", service_workers="block"), args.screenshots
        )
        browser.close()
        print(
            "OK: реестр, лиды, каталог, мессенджеры, навигация, суммы по валютам, канбан, список, статистика, настройки воронок и путь продажи на имитаторе"
        )
