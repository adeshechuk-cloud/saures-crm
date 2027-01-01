"""Verify native staff, invitations, and hierarchy with synthetic permissions."""

import argparse
import csv
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from playwright.sync_api import expect, sync_playwright

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument(
    "--build-root",
    type=Path,
    required=True,
    help="Directory containing built crm/ and frontend/",
)
parser.add_argument("--screenshots", type=Path)
args = parser.parse_args()
crm = args.build_root / "crm"
app = (
    Path(__file__).resolve().parents[2] / "SAURES-CRM-frappe/app/saures_crm/saures_crm"
)
out = args.screenshots
if out:
    out.mkdir(parents=True, exist_ok=True)
host = "https://preview.invalid"
manager = "anna@example.invalid"
employee = "ivan@example.invalid"
protected = "olga@example.invalid"
settings = {
    "name": "FCRM Settings",
    "doctype": "FCRM Settings",
    "brand_name": "SAURES CRM",
    "brand_logo": "/assets/saures_crm/images/saures.svg",
    "favicon": "/assets/saures_crm/images/saures-mark.webp",
    "enable_sales_hierarchy": 1,
}
people = [
    {
        "name": name,
        "email": email,
        "full_name": full,
        "first_name": full.split()[0],
        "last_name": full.split()[-1],
        "enabled": 1,
        "user_type": "System User",
        "language": "ru",
        "role": role,
        "roles": [role],
    }
    for name, email, full, role in (
        (
            "Administrator",
            "admin@example.invalid",
            "Администратор SAURES",
            "System Manager",
        ),
        (protected, protected, "Ольга Соколова", "System Manager"),
        (manager, manager, "Анна Орлова", "Sales Manager"),
        (employee, employee, "Иван Белов", "Sales User"),
        (
            "alexey@example.invalid",
            "alexey@example.invalid",
            "Алексей Миронов",
            "Sales User",
        ),
        ("vera@example.invalid", "vera@example.invalid", "Вера Смирнова", "Sales User"),
    )
]
nodes = [
    {"name": "TREE-1", "user": manager, "reports_to": None, "is_group": 1},
    {"name": "TREE-2", "user": employee, "reports_to": "TREE-1", "is_group": 0},
    {
        "name": "TREE-3",
        "user": "alexey@example.invalid",
        "reports_to": "TREE-1",
        "is_group": 0,
    },
    {
        "name": "TREE-4",
        "user": "vera@example.invalid",
        "reports_to": None,
        "is_group": 0,
    },
]
translations = {
    key: value
    for key, value in re.findall(
        r'msgid "([^"\n]+)"\nmsgstr "([^"\n]+)"', (crm / "locale/ru.po").read_text()
    )
    if value
}
with (app / "translations/ru.csv").open() as file:
    translations.update(
        {entry[0]: entry[1] for entry in csv.reader(file) if len(entry) > 1}
    )


def fixture(browser, user):
    context = browser.new_context(
        viewport={"width": 1440, "height": 950}, locale="ru-RU", service_workers="block"
    )
    context.add_cookies([{"url": host, "name": "user_id", "value": user}])
    boot = {
        "translated_messages": translations,
        "timezone": {"system": "Europe/Moscow", "user": "Europe/Moscow"},
        "lang": "ru",
        "user": user,
        "site_name": "preview.invalid",
        "sysdefaults": {
            "date_format": "dd-mm-yyyy",
            "time_format": "HH:mm:ss",
            "currency": "RUB",
        },
        "crm_settings": {},
        "boot": {},
        "frappe": {"session": {"user": user}},
        "csrf_token": "synthetic",
    }
    index = re.sub(
        r"{% for key in boot %}.*?{% endfor %}",
        lambda _: "Object.assign(window," + json.dumps(boot) + ")",
        (crm / "public/frontend/index.html").read_text(),
        flags=re.DOTALL,
    )
    errors = []
    mutations = []

    def serve(route):
        url = urlsplit(route.request.url)
        path = unquote(url.path)
        if url.hostname != "preview.invalid":
            return route.abort()
        if path.startswith("/assets/"):
            _, _, library, name = path.split("/", 3)
            root = {"crm": crm / "public", "saures_crm": app / "public"}.get(library)
            if (
                root
                and (root / name).is_file()
                and (root / name).resolve().is_relative_to(root.resolve())
            ):
                return route.fulfill(path=root / name)
            return route.abort()
        if path.startswith("/api/"):
            key = path.split("/")[-1].split(".")[-1]
            params = route.request.post_data_json or {
                name: values[0]
                for name, values in parse_qs(url.query, keep_blank_values=True).items()
            }
            if key in {
                "insert",
                "set_value",
                "delete",
                "remove_crm_roles_from_user",
                "add_existing_users",
                "invite_by_email",
                "update_hierarchy",
            }:
                mutations.append(key)
                return route.fulfill(
                    status=403, json={"message": "Synthetic fixture refuses changes"}
                )
            payload = {
                "get_users": [people, people],
                "get_user_info": people,
                "get_unread_count": 0,
                "is_whatsapp_enabled": False,
                "is_whatsapp_installed": False,
            }.get(key, [])
            if key == "get":
                payload = settings if params.get("doctype") == "FCRM Settings" else {}
            elif key == "get_list":
                doctype = params.get("doctype")
                if doctype == "CRM Sales Hierarchy":
                    payload = nodes
                elif doctype == "CRM Invitation":
                    payload = [
                        {"name": "INV-001", "email": "new.person@example.invalid"}
                    ]
            elif key == "getdoctype":
                doctype = params.get("doctype", "User")
                payload = {
                    "docs": [{"name": doctype, "fields": []}],
                    "user_settings": "{}",
                }
            return route.fulfill(json={"message": payload})
        if path.startswith("/crm"):
            return route.fulfill(body=index, content_type="text/html")
        return route.abort()

    context.route("**/*", serve)
    page = context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(f"{host}/crm/", wait_until="domcontentloaded")
    page.get_by_role("button", name=re.compile(r"^(Настройки|Settings)$")).last.click(
        timeout=15000
    )
    dialog = page.get_by_role("dialog").first
    expect(dialog).to_be_visible()
    return context, page, dialog, errors, mutations


def section(dialog, names):
    dialog.locator("[data-page]").filter(
        has_text=re.compile(names, re.IGNORECASE)
    ).first.click()


def screen(page, path):
    if not out:
        return
    page.evaluate("document.fonts.ready")
    page.screenshot(path=out / path)


with sync_playwright() as playwright:
    browser = playwright.chromium.launch(
        executable_path="/usr/bin/chromium",
    )
    context, page, dialog, errors, mutations = fixture(browser, "Administrator")
    section(dialog, r"^Общи|General")
    expect(dialog.locator('[aria-current="page"]')).to_have_count(1)
    expect(dialog.get_by_text("Утренняя сводка", exact=True)).to_be_visible()
    screen(page, "general.png")
    section(dialog, r"^(Пользователи|Сотрудники|Users)$")
    staff = dialog.locator(".saures-staff").first
    expect(staff.get_by_role("heading", name="Сотрудники")).to_be_visible()
    expect(staff.locator('[data-role="System Manager"]')).to_have_text("Администратор")
    expect(staff.locator('[data-role="Sales Manager"]')).to_have_text("Руководитель")
    expect(staff.locator('[data-role="Sales User"]')).to_have_count(3)
    screen(page, "staff.png")
    staff.get_by_role("button", name="Добавить сотрудника").click()
    page.get_by_text(
        re.compile(
            r"Пригласить нового пользователя|Пригласить нового сотрудника|Invite New User",
            re.IGNORECASE,
        ),
        exact=False,
    ).last.click()
    invite = dialog.locator(".saures-staff-invite")
    expect(invite).to_be_visible()
    expect(invite.locator('[data-role="Sales User"]')).to_have_text(
        "Менеджер по продажам"
    )
    expect(
        invite.get_by_role("button", name=re.compile("Отправить|Send"))
    ).to_be_disabled()
    screen(page, "invite.png")
    assert not errors, errors
    assert not mutations, mutations
    context.close()

    context, page, dialog, errors, mutations = fixture(browser, manager)
    section(dialog, r"^(Пользователи|Сотрудники|Users)$")
    protected_row = dialog.locator(".saures-staff-row").filter(
        has_text="Ольга Соколова"
    )
    salesperson_row = dialog.locator(".saures-staff-row").filter(has_text="Иван Белов")
    expect(protected_row).to_be_visible()
    expect(protected_row.get_by_role("button")).to_have_count(0)
    expect(salesperson_row.get_by_role("button")).to_have_count(1)
    expect(dialog.get_by_role("button", name="Добавить сотрудника")).to_have_count(0)
    section(dialog, r"Иерархи|подчин|Sales Hierarchy|Роли")
    hierarchy = dialog.locator(".saures-staff-hierarchy")
    expect(hierarchy.get_by_text("Анна Орлова", exact=True)).to_be_visible()
    expect(hierarchy.get_by_text("Вера Смирнова", exact=True)).to_be_visible()
    expect(hierarchy.locator('[draggable="true"]')).to_have_count(0)
    expect(hierarchy.locator(".saures-staff-header button")).to_have_count(0)
    screen(page, "hierarchy.png")
    role_filter = hierarchy.get_by_role("combobox", name="Фильтр по роли")
    role_filter.click(timeout=6000)
    page.get_by_role("option", name="Руководитель", exact=True).click(timeout=6000)
    expect(hierarchy.get_by_text("Вера Смирнова", exact=True)).to_have_count(0)
    expect(hierarchy.get_by_text("Анна Орлова", exact=True)).to_be_visible()
    screen(page, "roles.png")
    assert not errors, errors
    assert not mutations, mutations
    context.close()
    context, page, dialog, errors, mutations = fixture(browser, employee)
    expect(dialog.get_by_role("heading", name="Профиль", exact=True)).to_be_visible()
    for label in ("Сотрудники", "Пригласить", "Общий", "Роли и подчинение"):
        expect(dialog.locator(f'[data-page="{label}"]')).to_have_count(0)
    screen(page, "settings.png")
    assert not errors and not mutations, (errors, mutations)
    context.close()
    browser.close()
    print(
        "PASS: actual API roles, fixed invitation role, native hierarchy filter, manager access limits, no writes"
    )
