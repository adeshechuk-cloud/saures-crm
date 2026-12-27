"""DATA-01..13. Use the local Playwright venv and the external stage4 synthetic QA directory.
Run after migration with --state-dir PATH. The first run inserts three tasks and invokes
only the internal reminder handler twice. --verify reads existing state after restart.
--reminders rechecks DATA-12 after a failure, reusing the saved tasks.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import threading
import traceback
from urllib.parse import urlsplit
from uuid import uuid4
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright, expect

spec = importlib.util.spec_from_file_location("stage4", Path(__file__).with_name("stage4-qa.py"))
qa = importlib.util.module_from_spec(spec)
spec.loader.exec_module(qa)
TASK = "CRM Task"
KEY = "custom_saures_request_id"
DONE = "custom_saures_completed_at"
OVERDUE = "custom_saures_overdue_for"
MINUTES = "custom_saures_reminder_minutes"
INSERT = "/api/method/frappe.client.insert"
VIEW = "/api/method/crm.api.doc.get_data"
CALENDAR = "/api/method/saures_crm.tasks.calendar_events"
results = {}


def test(number, fn):
    try:
        detail = fn()
        status = "PASS"
    except Exception as exc:
        status = "FAIL" if isinstance(exc, (AssertionError, subprocess.CalledProcessError)) else "BLOCKED"
        frames = [frame for frame in traceback.extract_tb(exc.__traceback__) if frame.filename == __file__]
        detail = f"{type(exc).__name__} L{frames[-1].lineno}"
        if isinstance(exc, AssertionError):
            detail += " " + str(exc)[:120]
    code = f"DATA-{number:02d}"
    results[code] = {"status": status, "detail": detail}
    print(code, status, detail, flush=True)
    report.write_text(json.dumps(results, ensure_ascii=False, indent=2))


def db():
    """Use a read-only MariaDB transaction and retrieve only this run's test records."""
    payload = """
import frappe, os, json, sys
os.chdir("sites")
frappe.init("saures-test.localhost")
frappe.connect()
frappe.db.sql("START TRANSACTION READ ONLY")
keys = json.loads(sys.argv[1])
items = frappe.db.sql('''SELECT name, title, description, assigned_to, due_date, status, priority,
    reference_doctype, reference_docname, custom_saures_counterparty, custom_saures_completed_at,
    reminded_for, custom_saures_overdue_for, custom_saures_reminder_minutes, custom_saures_request_id
    FROM `tabCRM Task` WHERE custom_saures_request_id IN (%s,%s,%s)''', keys, as_dict=True)
notices = frappe.db.sql('''SELECT notification_type_doc, to_user, message FROM `tabCRM Notification`
    WHERE type='Reminder' AND notification_type_doctype='CRM Task'
    AND notification_type_doc IN (%s,%s,%s) ORDER BY name''',
    [item.name for item in items], as_dict=True) if len(items) == 3 else []
print("TASKQA", json.dumps([items, notices, frappe.db.count("Email Queue")], default=str))
frappe.destroy()
"""
    output = subprocess.run(["docker", "exec", "-i", container, "env/bin/python", "-",
                             json.dumps(list(state["keys"].values()))], input=payload, text=True,
                            capture_output=True, check=True, timeout=40).stdout
    rows, notices, mail = json.loads(next(s[7:] for s in output.splitlines() if s.startswith("TASKQA ")))
    assert len(rows) == 3, "Количество записей задач"
    return {row[KEY]: row for row in rows}, notices, mail


def current(kind):
    return db()[0][state["keys"][kind]]


def create():
    args = dict(counterparty=ids["cp"], title=tag+" CP", request_id=state["keys"]["cp"])
    cp = sales.call(qa.C + "create_task", **args)
    assert sales.call(qa.C + "create_task", **args)["name"] == cp["name"]
    for kind, dt in (("lead", qa.LEAD), ("deal", qa.DEAL)):
        doc = dict(doctype=TASK, title=tag+" "+kind, status="Todo", priority="Medium",
                   reference_doctype=dt, reference_docname=ids[kind], assigned_to=seller["email"],
                   **{KEY: state["keys"][kind]})
        if kind == "lead":
            doc.update(due_date=str(today - timedelta(days=1)), all_day=1)
        else:
            doc.update(due_date=str(now + timedelta(minutes=45)), **{MINUTES: 90})
        if kind == "lead":
            barrier = threading.Barrier(2)
            with ThreadPoolExecutor(2) as pool:
                inserted = list(pool.map(lambda _: sales.req(INSERT, dict(doc=doc), sync=barrier)[1], range(2)))
            assert inserted[0]["name"] == inserted[1]["name"]
        else:
            inserted = [sales.call(INSERT, doc=doc)]
        assert sales.call(INSERT, doc=doc)["name"] == inserted[0]["name"]
        sales.req(INSERT, dict(doc={**doc, "title": tag+" changed"}), expected=qa.DENIED)
    rows = db()[0]
    for kind in state["keys"]:
        assert rows[state["keys"][kind]]["status"] == "Todo"
    assert rows[state["keys"]["cp"]]["due_date"] is None
    return "3 задачи, без автоматического срока у контрагента"


def edit():
    sales.put(TASK, name("cp"), title=tag+" CP edit", description="DEMO-QA", priority="High")
    row = current("cp")
    assert row["title"] == tag+" CP edit" and "DEMO-QA" in row["description"] and row["priority"] == "High"
    return "Изменены заголовок, описание и приоритет"


def assign():
    sales.put(TASK, name("cp"), assigned_to=seller["email"])
    for user in ("DEMO-missing@example.invalid", "Guest"):
        sales.req(qa.resource(TASK, name("cp")), {"assigned_to": user}, "PUT", qa.DENIED)
    assert current("cp")["assigned_to"] == seller["email"]
    return "Активный сотрудник принят, отсутствующий и Guest отклонены"


def reschedule():
    for day in (today + timedelta(days=1), today - timedelta(days=1)):
        sales.put(TASK, name("cp"), due_date=str(day), all_day=1)
        assert current("cp")["due_date"][:10] == str(day)
    return "Две смены даты, весь день"


def status():
    sales.put(TASK, name("cp"), status="In Progress")
    row = current("cp")
    assert row["status"] == "In Progress" and not row[DONE]
    return "Todo → In Progress"


def complete():
    for target in ("Done", "Todo", "Done"):
        sales.put(TASK, name("cp"), status=target)
        row = current("cp")
        assert row["status"] == target and bool(row[DONE]) == (target == "Done")
    return "Завершение и повторное открытие с проверкой даты"


def name(kind):
    return state["names"][kind]


def related(kind, dt):
    row = current(kind)
    assert row["reference_doctype"] == dt and row["reference_docname"] == ids[kind]
    assert row[qa.LINK] == ids["cp"]
    card = sales.query(qa.C + "get_counterparty", name=ids["cp"])
    assert str(row["name"]) in {str(item["name"]) for item in card["tasks"]}
    sales.req(qa.resource(TASK, row["name"]), {"reference_docname": "DEMO-missing"}, "PUT", qa.DENIED)
    assert current(kind)["reference_docname"] == ids[kind]
    return "Исходная ссылка и список контрагента, подмена отклонена"


def navigation():
    page = ctx.new_page()
    for kind in ("cp", "lead", "deal"):
        page.goto("/crm/tasks/view/list?open="+str(name(kind)), wait_until="domcontentloaded")
        page.get_by_placeholder("Заголовок", exact=True).first.wait_for(timeout=10000)
        page.locator("button").filter(has_text=re.compile("Открыть |Open ")).first.click(timeout=4000)
        page.wait_for_url("**/*"+ids[kind]+"*", timeout=4000)
    page.close()


def filters():
    rows = db()[0]
    for period, expected in (("late", {"lead"}), ("today", {"deal"} if now.date() ==
                              (now+timedelta(minutes=45)).date() else set()),
                             ("upcoming", set() if now.date() ==
                              (now+timedelta(minutes=45)).date() else {"deal"})):
        reply = sales.call(VIEW, doctype=TASK, filters={qa.LINK: ids["cp"]}, order_by="modified desc",
                           default_filters={"custom_saures_period": period}, page_length=100,
                           view={"view_type": "list"})
        found = {item["title"] for item in reply["data"]}
        assert {kind for kind in state["keys"] if rows[state["keys"][kind]]["title"] in found} == expected, period
    page = ctx.new_page()
    page.goto("/crm/tasks/view/list", wait_until="domcontentloaded")
    page.get_by_text("Просроченные задачи", exact=True).first.click()
    expect(page.get_by_text(tag+" lead", exact=True).first).to_be_visible(timeout=18000)
    assert tag+" CP edit" not in page.locator("body").inner_text()
    page.close()
    return "Просроченные, сегодня, предстоящие. Завершённая исключена"


def calendar():
    rows = db()[0]
    events = sales.query(CALENDAR, doctype=TASK, start=str(today-timedelta(days=2)),
                         end=str(today+timedelta(days=2)), filters=json.dumps({qa.LINK: ids["cp"]}))
    for kind in state["keys"]:
        item = next(event for event in events if str(event["name"]) == str(name(kind)))
        assert item["convert_to_user_tz"] == int(kind == "deal") and item["due_date"] == rows[state["keys"][kind]]["due_date"]
    page = ctx.new_page()
    page.goto("/crm/tasks/view/list", wait_until="domcontentloaded")
    page.get_by_text("Календарь", exact=True).first.click()
    page.wait_for_url("**/desk/crm-task/view/calendar/default")
    expect(page.locator(".fc-event").filter(has_text=tag+" deal").first).to_be_visible(timeout=20000)
    page.close()
    return "События с точным временем и на весь день, штатный календарь Desk"


def reminders():
    before = db()[2]
    for trial in range(2):
        command = subprocess.run(["docker", "exec", container, "bench", "--site", "saures-test.localhost",
                                  "execute", "saures_crm.tasks.send_reminders"], capture_output=True, timeout=45)
        if command.returncode:
            errors = re.findall(rb"^([A-Za-z]+(?:Error|Exception)):", command.stdout + command.stderr, re.M)
            raise AssertionError("bench execute: " + ", ".join(error.decode() for error in errors))
        rows, notices, mail = db()
        assert before == mail == 0, "Почтовая очередь"
        assert len(notices) == 2, f"Уведомлений {len(notices)}"
        for kind, text, field in (("lead", "Просрочена", OVERDUE), ("deal", "Предстоит", "reminded_for")):
            item = rows[state["keys"][kind]]
            assert item[field] == item["due_date"]
            assert any(str(note["notification_type_doc"]) == str(name(kind)) and
                       note["to_user"] == seller["email"] and text in note["message"] for note in notices)
    return "2 внутренних уведомления, повтор без дублей, Email Queue = 0"


def retries():
    rows, _, _ = db()
    assert len(rows) == 3 and {str(item["name"]) for item in rows.values()} == set(map(str, state["names"].values()))
    for kind in state["keys"]:
        assert len(sales.rows(TASK, {KEY: state["keys"][kind]})) == 1
    return "Повтор, параллельный запрос и изменение нагрузки с тем же UUID"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-dir", type=Path, required=True)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--verify", action="store_true")
    options.add_argument("--reminders", action="store_true")
    args = parser.parse_args()
    private = args.state_dir.resolve(strict=True)
    assert qa.REPO not in (private, *private.parents)
    file = private / "stage5-task-ids.json"
    report = private / "stage5-task-results.json"
    ids = json.loads((private/"qa-stage4-ids.json").read_text())
    seller = next(user for user in json.loads((private/"qa-users.json").read_text()) if user["role"] == "Sales User")
    owner = json.loads((qa.REPO/"SAURES-CRM-frappe/infra/.runtime/owner.json").read_text())
    assert re.fullmatch(r"saures-frappe-[a-f0-9]{12}", owner["project"])
    container = owner["project"]+"-backend-1"
    if args.verify:
        state = json.loads(file.read_text())
        assert db() == tuple(state["snapshot"])
        print("Состояние задач и уведомлений совпадает после перезапуска")
        raise SystemExit
    if args.reminders:
        state = json.loads(file.read_text())
        results = json.loads(report.read_text())
        test(12, reminders)
        state["snapshot"] = db()
        file.write_text(json.dumps(state))
        raise SystemExit
    if file.exists():
        raise SystemExit("Используйте --verify для повторной сверки")
    tag = "DEMO-QA5-"+uuid4().hex[:8]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        ctx = browser.new_context(base_url=qa.BASE, locale="ru-RU", service_workers="block",
                                  viewport={"width": 1440, "height": 960})
        ctx.set_default_timeout(18000)
        ctx.route("**/*", lambda r: r.continue_() if urlsplit(r.request.url).netloc ==
                  "127.0.0.1:18800" else r.abort())
        ctx.route_web_socket(re.compile(r"^wss?://(?!127\.0\.0\.1:18800/)"), lambda ws: ws.close())
        sales = qa.Client(ctx, seller)
        admin = qa.Client(browser.new_context(), dict(email="Administrator",
                          password=(private/"synthetic-admin-password.txt").read_text().strip()))
        zone = admin.get("System Settings", "System Settings")["time_zone"]
        now = datetime.now(ZoneInfo(zone)).replace(tzinfo=None, microsecond=0)
        today = now.date()
        for kind, dt in (("cp", qa.CP), ("lead", qa.LEAD), ("deal", qa.DEAL)):
            record = sales.get(dt, ids[kind])
            assert record["name"] == ids["cp"] if kind == "cp" else record[qa.LINK] == ids["cp"]
        state = {"tag": tag, "keys": {kind: str(uuid4()) for kind in ("cp", "lead", "deal")}}
        file.write_text(json.dumps(state))
        test(1, create)
        if results["DATA-01"]["status"] != "PASS":
            raise SystemExit("Проверьте первый сценарий")
        rows = db()[0]
        state["names"] = {kind: rows[key]["name"] for kind, key in state["keys"].items()}
        file.write_text(json.dumps(state))
        for i, fn in enumerate((edit, assign, reschedule, status, complete), 2):
            test(i, fn)
        for i, (kind, dt) in enumerate((("cp", qa.CP), ("lead", qa.LEAD), ("deal", qa.DEAL)), 7):
            test(i, lambda: related(kind, dt))
        navigation()
        print("Переход из задачи в карточку контрагента, лида и сделки подтверждён", flush=True)
        test(10, filters)
        test(11, calendar)
        test(12, reminders)
        test(13, retries)
        state["snapshot"] = db()
        file.write_text(json.dumps(state))
        browser.close()
