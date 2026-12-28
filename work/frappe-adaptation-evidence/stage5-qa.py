"""Synthetic DATA-14..60. Reuse the authenticated local stage 4 test client.

Run with --state-dir outside the repository after backup / restore rehearsal.
The full run writes synthetic fixtures. Use --verify after restart for read-only checks.
"""
import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import subprocess
from threading import Barrier
from time import monotonic, sleep
from uuid import uuid4

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
stage4 = runpy.run_path(str(HERE / "stage4-qa.py"))
Client, resource = stage4["Client"], stage4["resource"]
API, C, CONVERT = (stage4[k] for k in ("API", "C", "CONVERT"))
CP, LEAD, DEAL, LINK, KEY = (stage4[k] for k in ("CP", "LEAD", "DEAL", "LINK", "KEY"))
PRODUCT, TASK, RECEIPT = "CRM Product", "CRM Task", "Saures Creation Receipt"
IMP, CLI = API + "catalog_import.api.", API + "client_import."
SKU = "custom_saures_vendor_code"
CAT = "custom_saures_category"
PRICE = "custom_saures_price_snapshot"
MASK = "custom_saures_price_mask"
TYPE = "custom_saures_price_type"
BATCH = "custom_saures_batch"
PROJECT = "custom_saures_project"
LABELS = ("Розничная", "1", "2", "3", "4", "5", "D")
RATES = (199.99, 180, 165, 155, 145, 135, 125)
XML = "https://www.saures.ru/files/saures_catalog.xml"
CSV = "https://www.saures.ru/files/saures_catalog.csv"
DENIED = (400, 403, 409, 417)
results = {}


def save(key, value):
    state[key] = value
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2))
    return value


def report(numbers, details, status="PASS"):
    for number in numbers:
        results["DATA-%02d" % number] = {"status": status, "detail": details}
    print(numbers, status, details, flush=True)
    output.write_text(json.dumps(results, indent=2, ensure_ascii=False))


def run(numbers, fn):
    try:
        detail = fn()
        if detail:
            report(numbers, detail)
        elif fn is manual_product:
            report(numbers, "Карточка создана и ставка изменена со 100 до 120 ₽")

    except Exception as exc:
        import traceback
        line = traceback.extract_tb(exc.__traceback__)[-1].lineno
        detail = f"{fn.__name__} {type(exc).__name__} line {line}"
        if isinstance(exc, AssertionError):
            detail += " " + str(exc)[:150]
        for number in numbers:
            key = "DATA-%02d" % number
            if key not in results or results[key]["status"] != "PASS" or len(numbers) == 1:
                report((number,), detail, "FAIL")


def db(code, payload=None):
    """Read-only MariaDB assertions via the owned synthetic site's Frappe connection."""
    script = """
import frappe, json, sys
frappe.init(site="saures-test.localhost", sites_path="sites")
frappe.connect()
frappe.db.rollback()
frappe.db.sql("START TRANSACTION READ ONLY")
try:
    assert frappe.conf.saures_catalog_test_mode == 1
    args = json.loads(sys.stdin.readline())
    def sql(statement, values=()):
        return frappe.db.sql(statement, values, as_dict=True)
    exec(sys.stdin.read())
finally:
    frappe.db.rollback()
    frappe.destroy()
"""
    response = subprocess.check_output(
        ["docker", "exec", "-i", backend, "env/bin/python", "-c", script],
        input=(json.dumps(payload) + "\n" + code).encode())
    return json.loads(response)


def diagnostics():
    info = db("""
assert frappe.db.get_single_value("FCRM Settings", "currency") == "RUB"
assert frappe.defaults.get_global_default("currency") == "RUB"
assert frappe.get_meta("CRM Task").has_field("custom_saures_request_id")
assert frappe.get_meta("CRM Product").has_field("custom_saures_price_mask")
print(json.dumps({dt: frappe.db.count(dt) for dt in ("CRM Product", "Saures Counterparty", "CRM Deal", "CRM Task", "Contact", "Saures Creation Receipt")}))
""")
    return info


def snapshot():
    records = dict(state["records"])
    records[PRODUCT] = [*state["products"], state["manual"], state["xml"], state["json"], state["safe"]]
    if state.get("lead"):
        records[LEAD] = [state["lead"]]
    if state.get("converted"):
        records[DEAL] = [*records[DEAL], state["converted"]]
    return db("""
result = {}
for dt, names in args.items():
    records = []
    for name in names:
        doc = frappe.get_doc(dt, name)
        records.append(doc.as_dict())
    result[dt] = records
print(json.dumps(result, default=str, sort_keys=True))
""", records)


def boot():
    return subprocess.check_output(["docker", "inspect", "-f", "{{.State.StartedAt}}", backend], text=True).strip()


def upload(source, data, approve=False):
    result = dict(source=source, content_base64=base64.b64encode(data).decode())
    if approve:
        result["price_confirmation_sha256"] = sha256(data).hexdigest()
    return result


def excel(rows):
    code = """
import io, json, openpyxl, sys
rows = json.load(sys.stdin)
book = openpyxl.Workbook()
for row in rows:
    book.active.append(row)
out = io.BytesIO()
book.save(out)
sys.stdout.buffer.write(out.getvalue())
"""
    header = [["SAURES", "2026-05-01", "RUB", "НДС включён 22%"],
              ["Артикул", "Наименование", "Категория", "Статус", *LABELS]]
    return subprocess.check_output(["docker", "exec", "-i", backend, "env/bin/python", "-c", code],
                                   input=json.dumps(header + rows).encode())


def product_row(index, prices=RATES, status="LISTED"):
    return [tag + str(index), tag + " товар " + str(index), tag + " группа", status, *prices]


def catalog_apply(payload, preview=None):
    if not preview:
        preview = admin.call(IMP + "preview_import", **payload)
    return admin.call(IMP + "apply_import", **payload, preview_sha256=preview["preview_sha256"])


def denied(client, method, data):
    return client.req(method, data, expected=DENIED)[0]


def manual_product():
    name = admin.req(resource(PRODUCT), dict(product_code=tag + "M", product_name=tag, standard_rate=100))[1]["name"]
    save("manual", name)
    assert admin.get(PRODUCT, name)["standard_rate"] == 100
    admin.put(PRODUCT, name, standard_rate=120)
    assert admin.get(PRODUCT, name)["standard_rate"] == 120


def initial_import():
    rows = [product_row(1), product_row(2, (None, 0, *RATES[2:])), product_row(3, status="DISCONTINUED")]
    payload = upload("xlsx", excel(rows), True)
    before = diagnostics()
    preview = admin.call(IMP + "preview_import", **payload)
    assert diagnostics() == before
    assert preview["counts"] == dict(rows=3, create=3, update=0, unchanged=0, duplicates=0,
                                      conflicts=0, invalid=0, missing_prices=1, inactive=1)
    assert preview["labels"] == list(LABELS)
    assert preview["prices_confirmed"] and preview["sha256"] == payload["price_confirmation_sha256"]
    report((27, 30), "XLSX 3 строки, 7 цен, 1 пропуск, 1 снятый. До применения счётчики БД совпали")
    changed = upload("xlsx", excel([product_row(1, (200, *RATES[1:]))]), True)
    denied(admin, IMP + "apply_import", dict(changed, preview_sha256=preview["preview_sha256"]))
    assert diagnostics() == before
    report((36,), "Замена XLSX после preview отклонена, счётчики БД совпали")
    result = catalog_apply(payload, preview)
    save("initial", result["operation_id"])
    names = save("products", [row["product_code"] for row in result["rows"]])
    assert len(names) == len(set(names)) == 3
    assert diagnostics()[PRODUCT] == before[PRODUCT] + 3
    report((31,), "3 товара созданы с уникальными ключами")
    for i, (name, row) in enumerate(zip(names, rows)):
        doc = admin.get(PRODUCT, name)
        assert doc[SKU] == row[0] and doc[CAT] == row[2] and doc["product_name"] == row[1]
        assert doc["disabled"] == 1 and doc["custom_saures_discontinued"] == int(i == 2)
        assert doc[PRICE] == preview["sha256"] and doc["custom_saures_price_currency"] == "RUB"
        assert doc["custom_saures_price_date"] == "2026-05-01" and doc["custom_saures_vat"] == "НДС включён 22%"
        for n, value in enumerate(row[4:]):
            assert doc[MASK][n] == ("0" if value is None else "1")
            if value is not None:
                assert doc["custom_saures_price_" + str(n)] == value
    report((18, 19, 38), "21 ячейка, 20 подтверждены, включая 0; 1 отсутствует. Сверены категории, статус и реквизиты")
    assert admin.rows(PRODUCT, {SKU: ["like", tag + "1"]}) == [{"name": names[0]}]
    assert {r["name"] for r in admin.rows(PRODUCT, {CAT: tag + " группа", "disabled": 1})} == set(names)
    report((16, 17), "Штатный API списка. Поиск SKU, категория и статус")
    repeated = catalog_apply(payload)
    assert repeated["counts"]["unchanged"] == 3 and not repeated["operation_id"]
    assert diagnostics()[PRODUCT] == before[PRODUCT] + 3
    report((34,), "Повтор без записей и новой операции")
    admin.req(resource(PRODUCT, names[2]), {"disabled": 0}, "PUT", DENIED)
    assert admin.get(PRODUCT, names[2])["disabled"]
    for name in names[:2]:
        assert not admin.put(PRODUCT, name, disabled=0)["disabled"]


def other_formats():
    header = "IE_NAME;IE_PREVIEW_PICTURE;IE_PREVIEW_TEXT;IE_DETAIL_PICTURE;IE_DETAIL_TEXT;IP_PROP239;IP_PROP246;IP_PROP252;CP_WEIGHT;CP_WIDTH;CP_HEIGHT;CP_LENGTH;CV_PRICE_1;CV_CURRENCY_1"
    row = product_row(1)
    raw = (header + "\n" + ";".join([row[1], "", "", "", "", "", row[0], "", "", "", "", "", "999", "RUB"])).encode()
    payload = upload(CSV, raw)
    previous = admin.get(PRODUCT, state["products"][0])
    csv = admin.call(IMP + "preview_import", **payload)
    assert csv["counts"]["unchanged"] == 1 and not csv["prices_confirmed"]
    denied(admin, IMP + "preview_import", upload(CSV, raw, True))
    assert admin.get(PRODUCT, previous["name"])[PRICE] == previous[PRICE]
    report((28,), "CSV сопоставлен по SKU. Цена сайта не подменяет прайс")
    oid = str(int(uuid4().hex[:14], 16))
    xml = f"""<yml_catalog date="2026-05-01T12:00:00+03:00"><shop><name>SAURES</name>
    <company>SAURES</company><url>https://www.saures.ru</url><platform>QA</platform><version>1</version>
    <currencies><currency id="RUR" rate="1"/></currencies><categories><category id="1">QA</category></categories>
    <offers><offer id="{oid}"><name>{tag} XML</name><vendorCode>{tag}X</vendorCode>
    <price>888</price><categoryId>1</categoryId><currencyId>RUR</currencyId></offer></offers>
    </shop></yml_catalog>""".encode()
    result = catalog_apply(upload(XML, xml))
    name = save("xml", result["rows"][0]["product_code"])
    doc = admin.get(PRODUCT, name)
    assert doc[SKU] == tag + "X" and doc["disabled"] and not doc.get(PRICE)
    denied(admin, IMP + "preview_import", upload(XML, xml, True))
    report((29,), "XML создал неактивного кандидата. Установка розничной цены запрещена")
    content = dict(source_mode="synthetic", effective_date="2026-05-01", source_label="QA",
                   proposed_columns=[dict(source_column=label, currency="RUB", vat_mode="included",
                                          vat_rate="22", column_id=None, column_revision=None) for label in LABELS],
                   rows=[dict(sku=tag + "J", name=tag + " JSON", category="QA", source_status="LISTED", prices=RATES)])
    result = catalog_apply(upload("json", json.dumps(content).encode(), True))
    save("json", result["rows"][0]["product_code"])
    assert admin.get(PRODUCT, state["json"])[MASK] == "1111111"


def conflicts():
    row = product_row(1)
    row[1] += " конфликт"
    invalid = product_row(6, (-10, *RATES[1:]))
    payload = upload("xlsx", excel([row, product_row(4), product_row(4), product_row(5), invalid]), True)
    result = catalog_apply(payload)
    assert result["counts"]["duplicates"] == 2 and result["counts"]["conflicts"] == 1
    assert result["counts"]["invalid"] == 1 and result["counts"]["create"] == 1
    assert not admin.rows(PRODUCT, {SKU: tag + "4"}) and not admin.rows(PRODUCT, {SKU: tag + "6"})
    assert admin.get(PRODUCT, state["products"][0])["product_name"] == product_row(1)[1]
    save("safe", result["rows"][0]["product_code"])
    save("free_operation", result["operation_id"])
    verify_conflicts()


def verify_conflicts():
    rows = admin.rows(PRODUCT, {SKU: ["in", [tag + str(n) for n in (4, 5, 6)]]}, ("name", SKU))
    assert len(rows) == 1 and rows[0][SKU] == tag + "5"
    doc = admin.get(PRODUCT, rows[0]["name"])
    assert doc["product_name"] == product_row(5)[1] and doc[MASK] == "1111111"
    assert admin.get(PRODUCT, state["products"][0])["product_name"] == product_row(1)[1]
    report((33, 35), "Два дубля, одно расхождение и одна ошибка пропущены. Корректный товар создан")


def rollback_product():
    operation = state["free_operation"]
    rolled = admin.call(IMP + "rollback_import", operation_id=operation)
    assert rolled["rolled_back"] and admin.get(PRODUCT, state["safe"])["disabled"]
    save("free_rollback", rolled["operation_id"])
    check_rollback_replay()


def check_rollback_replay():
    receipts = admin.rows(RECEIPT, {"target_doctype": PRODUCT, "target_name": state["safe"]}, ("name", BATCH))
    rollback = [r for r in receipts if json.loads(r[BATCH]).get("rollback") == state["free_operation"]]
    assert len(rollback) == 1
    save("free_rollback", rollback[0]["name"])
    replay = admin.call(IMP + "rollback_import", operation_id=state["free_operation"])
    assert not replay["rolled_back"] and state["safe"] in replay["conflicts"]
    assert admin.get(PRODUCT, state["safe"])["disabled"]


def fresh_rollback():
    row = product_row(8)
    result = catalog_apply(upload("xlsx", excel([row]), True))
    save("safe", result["rows"][0]["product_code"])
    save("free_operation", result["operation_id"])
    rollback_product()


def pipeline(dt):
    rows = admin.req(API + "pipelines.catalog")[1]["pipelines"]
    pipe = next(p for p in rows if p["kind"] == dt and p["active"] and p["is_default"])
    stage = next(s for s in pipe["stages"] if s["type"] == "Open" and not s["custom_saures_archived"])
    return {"pipeline": pipe["name"], "status": stage["name"]}


def required_fields():
    specs = admin.call(API + "fields.list_fields", doctype=DEAL)
    mandatory = [s for s in specs if s["required"]]
    assert all(s["fieldtype"] == "Data" for s in mandatory)
    return {s["fieldname"]: tag + " значение" for s in mandatory}


def client(suffix=""):
    ref = tag + suffix
    data = dict(display_name=ref, kind="Организация", legal_name=ref, inn="", kpp="", ogrn="",
                city="Тест", phone="", email=ref + "@example.invalid")
    work = dict(id=ref + "-A", source=ref + "-srcA", project=ref + " проект A", **pipeline(DEAL),
                description="Проверка", tasks=[dict(id=ref + "-taskA", title=ref + " задача A",
                                                    pending=True, assigned_to="Administrator")],
                products=[dict(product_code=state["products"][0], qty=1.25, rate=191.55, discount_percentage=5)])
    second = dict(id=ref + "-B", source=ref + "-srcB", project=ref + " проект B", **pipeline(DEAL),
                  tasks=[dict(id=ref + "-taskB", title=ref + " задача B", pending=True)])
    for deal in (work, second):
        deal["extra_values"] = mandatory
    return dict(id=ref, dealer=False, data=data, contact={"first_name": ref + " Иван"}, deals=[work, second])


def batch(*clients):
    return {"content": json.dumps(dict(mode="synthetic-demo", clients=clients), ensure_ascii=False)}


def client_preview(*clients):
    payload = batch(*clients)
    preview = admin.call(CLI + "preview_import", **payload)
    return dict(payload, preview_sha256=preview["preview_sha256"]), preview


def client_import():
    entry = client()
    initial = diagnostics()
    payload, preview = client_preview(entry)
    assert diagnostics() == initial and preview["rows"][0]["action"] == "create"
    result = admin.call(CLI + "apply_import", **payload)
    assert len(result["created"]) == 1
    created = result["created"][0]
    save("created", created)
    records = {}
    for dt, name, _ in created["records"]:
        records.setdefault(dt, []).append(name)
    save("records", records)
    assert len(records[CP]) == len(records["Contact"]) == len(records["CRM Organization"]) == 1
    assert len(records[DEAL]) == len(records[TASK]) == 2
    cp = admin.get(CP, records[CP][0])
    assert cp["display_name"] == tag and cp["legal_name"] == tag and cp["email"] == entry["data"]["email"]
    report((39,), "Один контрагент. Реквизиты и email сверены")
    contact = admin.get("Contact", records["Contact"][0])
    assert contact["first_name"] == entry["contact"]["first_name"] and contact[LINK] == cp["name"]
    assert admin.get("CRM Organization", cp["native_organization"])[LINK] == cp["name"]
    report((40,), "Один контакт и одна организация связаны с контрагентом")
    for i, row in enumerate(entry["deals"]):
        doc = admin.get(DEAL, records[DEAL][i])
        assert doc[PROJECT] == row["project"] and doc[LINK] == cp["name"] and doc["contact"] == contact["name"]
        assert doc[KEY] == row["pipeline"] and doc["status"] == row["status"] and doc["currency"] == "RUB"
        assert all(doc[key] == value for key, value in mandatory.items())
        task = admin.get(TASK, records[TASK][i])
        assert task["title"] == row["tasks"][0]["title"] and task["reference_doctype"] == DEAL
        assert task["reference_docname"] == doc["name"] and task[LINK] == cp["name"]
        assert not task.get("due_date") and task["status"] == "Todo"
    assert admin.get(DEAL, records[DEAL][0])["net_total"] == 227.47
    report((41, 42, 43), "2 проекта, 2 действия без сроков, 2 корректных этапа, итог 227,47 ₽")
    assert created["source"] == tag and created["projects"] == [[d["id"], d["source"]] for d in entry["deals"]]
    receipts = admin.rows(RECEIPT, {"target_name": cp["name"], "target_doctype": CP}, ("name", BATCH))
    receipt = next(r for r in receipts if r.get(BATCH))
    assert json.loads(receipt[BATCH]) == created
    report((45,), "ID пакета и исходных переписок сверены по журналу")
    before = diagnostics()
    denied(admin, CLI + "apply_import", payload)
    payload, preview = client_preview(entry)
    assert preview["rows"][0]["action"] == "unchanged"
    assert not admin.call(CLI + "apply_import", **payload)["created"]
    assert diagnostics() == before
    report((47,), "Устаревшая квитанция отклонена, новый preview unchanged, повтор без записей")


def validation():
    entry = client("-v")
    for obj, key in ((entry["data"], "display_name"), (entry["deals"][0], "project"),
                     (entry["deals"][0], "pipeline"), (entry["deals"][0]["tasks"][0], "pending")):
        original = obj.pop(key)
        denied(admin, CLI + "preview_import", batch(entry))
        obj[key] = original
    if mandatory:
        wrong = deepcopy(entry)
        wrong["deals"][0].pop("extra_values")
        denied(admin, CLI + "preview_import", batch(wrong))
    wrong = deepcopy(entry)
    wrong["deals"][0]["pipeline"] = pipeline(LEAD)["pipeline"]
    denied(admin, CLI + "preview_import", batch(wrong))
    report((44,), "Пропуски и этап чужой воронки отклонены")
    duplicate = deepcopy(entry)
    duplicate["deals"][1]["id"] = duplicate["deals"][0]["id"]
    denied(admin, CLI + "preview_import", batch(duplicate))
    denied(admin, CLI + "preview_import", batch(entry, entry))
    duplicate = client("-duplicate")
    duplicate["data"]["email"] = client()["data"]["email"]
    payload, preview = client_preview(duplicate)
    assert preview["rows"][0]["action"] == "conflict"
    denied(admin, CLI + "apply_import", payload)
    source_collision = client("-source")
    source_collision["deals"][0]["source"] = client()["deals"][0]["source"]
    denied(admin, CLI + "preview_import", batch(source_collision))
    changed = client()
    changed["deals"][0]["description"] = "Изменено"
    denied(admin, CLI + "preview_import", batch(changed))
    report((46,), "Повтор клиента и проекта, существующий email и изменённый источник отклонены")
    for dealer in (True, None):
        denied(admin, CLI + "preview_import", batch(dict(entry, dealer=dealer)))
    entry["deals"][0]["description"] = "Проект через дилера"
    denied(admin, CLI + "preview_import", batch(entry))
    report((50,), "Дилер, неизвестный тип и проект с дилером отклонены")
    assert not admin.rows(CP, {"display_name": ["in", [tag + "-v", tag + "-duplicate", tag + "-source"]]})


def atomicity():
    first, second = client("-a"), client("-b")
    second["contact"]["email"] = "invalid"
    payload, preview = client_preview(first, second)
    assert [r["action"] for r in preview["rows"]] == ["create", "create"]
    before = diagnostics()
    denied(admin, CLI + "apply_import", payload)
    assert diagnostics() == before
    assert not admin.rows(CP, {"display_name": ["in", [first["id"], second["id"]]]})
    assert not admin.rows(DEAL, {PROJECT: ["like", tag + "-a%"]})
    assert not admin.rows(TASK, {"title": ["like", tag + "-a%"]})
    report((48,), "Ошибка второго контакта после начала применения. Счётчики и отсутствие записей первого клиента подтверждены")


def rollback_snapshot(package):
    return db("""
from hashlib import sha256
rows, receipts, history = {}, {}, {}
for dt, name, _ in args["records"]:
    row = frappe.get_doc(dt, name)
    key = dt + "/" + str(name)
    rows[key] = sha256(json.dumps(row.as_dict(), default=str, sort_keys=True).encode()).hexdigest()
    if dt == "CRM Task":
        assert not row.due_date
    history[key] = [r.name for r in sql(
        "SELECT name FROM tabVersion WHERE ref_doctype=%s AND docname=%s ORDER BY name", (dt, name))]
    receipts[key] = [r.name for r in sql(
        "SELECT name FROM `tabSaures Creation Receipt` WHERE target_doctype=%s AND target_name=%s ORDER BY name",
        (dt, name))]
print(json.dumps(dict(rows=rows, history=history, receipts=receipts)))
""", package)


def rollback_dashboard():
    data = admin.call(API + "dashboard.get_dashboard", include_users=True,
                      pipeline=pipeline(DEAL)["pipeline"], user="Administrator")
    return {card["name"]: card["data"]["value"] for card in data["layout"] if card["type"] == "number_chart"}


def rollback_fixture(suffix):
    entry = client("-" + suffix + uuid4().hex[:8])
    payload, preview = client_preview(entry)
    assert preview["rows"][0]["action"] == "create"
    result = admin.call(CLI + "apply_import", **payload)
    assert len(result["created"]) == 1
    package = result["created"][0]
    assert len(package["records"]) == 7
    return entry, payload, package


def rollback_client():
    method = CLI + "rollback_import"
    if "version" not in state["created"]:
        before = rollback_snapshot(state["created"])
        result = admin.call(method, source_id=tag)
        assert not result["rolled_back"] and any(r["reason"] == "legacy" for r in result["conflicts"])
        assert rollback_snapshot(state["created"]) == before

    for reason in ("changed", "linked"):
        entry, _, package = rollback_fixture(reason)
        rows = package["records"]
        if reason == "changed":
            task = next(name for dt, name, _ in rows if dt == TASK)
            admin.put(TASK, task, title=entry["id"] + " изменена")
        else:
            cp = next(name for dt, name, _ in rows if dt == CP)
            admin.call(C + "add_comment", counterparty=cp, content="DEMO-QA новая связь", request_id=str(uuid4()))
        before = rollback_snapshot(package)
        result = admin.call(method, source_id=entry["id"])
        assert not result["rolled_back"] and any(r["reason"] == reason for r in result["conflicts"]), reason
        assert rollback_snapshot(package) == before, reason
        for dt, name, _ in rows:
            assert admin.rows(dt, {"name": name}), reason

    dashboard_before = rollback_dashboard()
    entry, payload, package = rollback_fixture("undo")
    rows = package["records"]
    cp = next(name for dt, name, _ in rows if dt == CP)
    before = rollback_snapshot(package)
    for subject in (Client(), viewer, seller):
        denied(subject, method, {"source_id": entry["id"]})
    assert rollback_snapshot(package) == before
    assert rollback_dashboard()["active_deals"] == dashboard_before["active_deals"] + 2
    assert len(admin.call(C + "get_counterparty", name=cp)["deals"]) == 2
    barrier = Barrier(2)
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda _: admin.req(method, {"source_id": entry["id"]}, sync=barrier)[1], range(2)))
    assert all(r["rolled_back"] and not r["conflicts"] for r in results)
    assert {r["replayed"] for r in results} == {True, False}
    operation = results[0]["operation_id"]
    assert operation and results[1]["operation_id"] == operation
    after = rollback_snapshot(package)
    assert before["rows"].keys() == after["rows"].keys()
    for dt, name, _ in rows:
        key = dt + "/" + str(name)
        assert set(before["history"][key]) <= set(after["history"][key])
        assert set(before["receipts"][key]) < set(after["receipts"][key])
        if dt != TASK:
            assert before["rows"][key] == after["rows"][key], dt
        assert not admin.rows(dt, {"name": name}), dt
        if dt == TASK:
            assert admin.get(dt, name)["status"] == "Canceled"
            admin.req(resource(dt, name), {"title": "DEMO-QA изменена"}, "PUT", DENIED)
        elif dt == DEAL:
            admin.req(resource(dt, name), {PROJECT: "DEMO-QA изменена"}, "PUT", DENIED)
    assert admin.get(RECEIPT, operation)["target_name"] == cp
    denied(admin, C + "get_counterparty", {"name": cp})
    denied(admin, C + "create_task", {"counterparty": cp, "title": "DEMO-QA", "request_id": str(uuid4())})
    dashboard_after = rollback_dashboard()
    for card in ("active_deals", "active_amount", "today_tasks", "overdue_tasks"):
        assert dashboard_before[card] == dashboard_after[card], card
    count = diagnostics()
    repeat = admin.call(method, source_id=entry["id"])
    assert repeat["replayed"] and repeat["operation_id"] == operation
    new_payload, preview = client_preview(entry)
    assert preview["rows"][0]["action"] == "rolled_back"
    assert not admin.call(CLI + "apply_import", **new_payload)["created"]
    denied(admin, CLI + "apply_import", payload)
    assert diagnostics() == count and rollback_snapshot(package) == after
    save("rollback49", {"source": entry["id"], "operation": operation, "records": rows})
    report((49,), "7 записей сохранены, 2 задачи Canceled. Списки и Dashboard очищены. Гонка, повтор, запрет записи, права, изменения и внешние связи проверены")


def automatic_reminders():
    """Wait for the local service. Never invoke the worker or enqueue a job here."""
    now = datetime.fromisoformat(db("""
from frappe.utils import now_datetime
assert frappe.conf.mute_emails == frappe.conf.pause_scheduler == frappe.conf.disable_scheduler == 1
assert not frappe.db.get_single_value("System Settings", "enable_scheduler")
assert frappe.db.count("Email Account") == frappe.db.count("Email Queue") == 0
print(json.dumps(str(now_datetime())))
"""))
    staff = next(user["email"] for user in accounts if user["role"] == "Sales User")
    names = {}
    for label, offset in (("soon", 15), ("late", -5)):
        task = dict(doctype=TASK, title="DEMO-QA " + uuid4().hex[:8], status="Todo", priority="Medium",
                    assigned_to=staff, due_date=str(now + timedelta(minutes=offset)), all_day=0,
                    custom_saures_request_id=str(uuid4()), custom_saures_reminder_minutes=30)
        names[label] = seller.call("/api/method/frappe.client.insert", doc=task)["name"]

    def notifications():
        return db("""
assert frappe.db.count("Email Queue") == frappe.db.count("Email Account") == 0
rows = sql("SELECT notification_type_doc, to_user, message FROM `tabCRM Notification` "
           "WHERE type='Reminder' AND notification_type_doctype='CRM Task' "
           "AND notification_type_doc IN (%s,%s) ORDER BY name", (args["soon"], args["late"]))
tasks = {}
for key, name in args.items():
    task = frappe.get_doc("CRM Task", name)
    tasks[key] = [str(task.due_date), str(task.reminded_for), str(task.custom_saures_overdue_for)]
print(json.dumps([rows,tasks]))
""", names)

    deadline = monotonic() + 105
    while True:
        notices, tasks = notifications()
        if len(notices) >= 2:
            break
        assert monotonic() < deadline, "Сервис не доставил два уведомления"
        sleep(4)
    assert len(notices) == 2
    for kind, label, marker in (("soon", "Предстоит", 1), ("late", "Просрочена", 2)):
        assert tasks[kind][marker] == tasks[kind][0]
        assert any(str(row["notification_type_doc"]) == str(names[kind]) and row["to_user"] == staff
                   and label in row["message"] for row in notices)
    sleep(40)
    assert notifications() == [notices, tasks]
    save("automatic_reminders", names)
    report((12,), "Автоматически получены 2 внутренних напоминания. Повторный цикл без дублей, Email Account и Email Queue пусты")


def restore_fixture():
    payload = upload("xlsx", excel([product_row(1)]), True)
    result = catalog_apply(payload)
    assert result["counts"]["update"] == 1
    assert admin.get(PRODUCT, state["products"][0])["standard_rate"] == RATES[0]


def update_prices():
    old = admin.get(PRODUCT, state["products"][0])
    payload = upload("xlsx", excel([product_row(1, (250, *RATES[1:]))]), True)
    result = catalog_apply(payload)
    assert result["counts"]["update"] == 1
    save("updated", result["operation_id"])
    doc = admin.get(PRODUCT, old["name"])
    assert doc["standard_rate"] == 250 and doc[PRICE] != old[PRICE]
    assert all(doc["custom_saures_price_" + str(i)] == rate for i, rate in enumerate((250, *RATES[1:])))
    report((32,), "Прайс обновлён, 7 значений повторно сверены")
    receipt = admin.get(RECEIPT, result["operation_id"])
    operation = json.loads(receipt[BATCH])
    assert operation["rows"][0]["before"][PRICE] == old[PRICE] and operation["rows"][0]["after"][PRICE] == doc[PRICE]
    assert Decimal(operation["rows"][0]["before"]["standard_rate"]) == Decimal("199.99")
    assert Decimal(operation["rows"][0]["after"]["standard_rate"]) == 250
    report((20,), "Квитанция, хеши, старая и новая цена сверены")
    convert_price(old[PRICE])


def convert_price(old_price=None):
    if not old_price:
        receipt = admin.get(RECEIPT, state["updated"])
        old_price = json.loads(receipt[BATCH])["rows"][0]["before"][PRICE]
    source = admin.get(LEAD, state["lead"])
    assert source["products"][0]["rate"] == 199.99 and source["products"][0][PRICE] == old_price
    deal = admin.call(CONVERT, lead=source["name"], extra_values=mandatory)
    save("converted", deal)
    target = admin.get(DEAL, deal)
    assert len(source["products"]) == len(target["products"])
    for src, dst in zip(source["products"], target["products"]):
        assert all(src.get(k) == dst.get(k) for k in (TYPE, PRICE, "qty", "rate", "net_amount"))
    assert source["net_total"] == target["net_total"]
    report((26,), "После смены цены конвертация сохранила ранее согласованные тарифы и итог")
    result = admin.call(IMP + "rollback_import", operation_id=state["updated"])
    assert not result["rolled_back"] and state["products"][0] in result["conflicts"]
    assert admin.get(PRODUCT, state["products"][0])["standard_rate"] == 250
    assert state.get("free_rollback")
    report((37,), "Откат свободного товара выполнен; использованный товар защищён")


def product_lines():
    name, zero, inactive = state["products"]
    cp = state["records"][CP][0]
    lead = admin.call(C + "create_lead", counterparty=cp, first_name=tag + " лид",
                      request_id=str(uuid4()), **pipeline(LEAD))["name"]
    save("lead", lead)
    doc = admin.get(PRODUCT, name)
    lines = [dict(product_code=name, product_name=doc["product_name"], qty=1.25, rate=rate,
                  discount_percentage=5, **{TYPE: label, PRICE: doc[PRICE]}) for label, rate in zip(LABELS, RATES)]
    zero_doc = admin.get(PRODUCT, zero)
    lines.append(dict(product_code=zero, product_name=zero_doc["product_name"], qty=1, rate=0,
                      discount_percentage=0, **{TYPE: LABELS[1], PRICE: zero_doc[PRICE]}))
    actual = admin.put(LEAD, lead, products=lines)
    assert len(actual["products"]) == 8
    assert [x[TYPE] for x in actual["products"]] == list(LABELS) + [LABELS[1]]
    assert [x["rate"] for x in actual["products"]] == list(RATES) + [0]
    report((22,), "Выбраны все 7 тарифов и подтверждённый ноль")
    assert actual["products"][0]["discount_amount"] == 12.5
    assert actual["products"][0]["net_amount"] == 237.49
    report((24,), "1,25 × 199,99, скидка 5%, сумма 237,49 ₽")
    expected = sum(Decimal(str(x["net_amount"])) for x in actual["products"])
    assert Decimal(str(actual["net_total"])) == expected == Decimal(str(admin.get(LEAD, lead)["net_total"]))
    report((25,), f"8 строк, итог {expected} ₽")
    manual = admin.get(DEAL, state["records"][DEAL][0])["products"][0]
    assert manual[TYPE] == "Индивидуальная" and manual["rate"] == 191.55 and not manual.get(PRICE)
    report((23,), "Индивидуальная ставка 191,55 ₽")
    for variant in (dict(lines[-1], **{TYPE: LABELS[0]}), dict(lines[0], rate=0), dict(lines[0], **{PRICE: "f"*64}),
                    dict(lines[0], product_code=inactive)):
        admin.req(resource(LEAD, lead), {"products": [variant]}, "PUT", DENIED)
    assert admin.get(LEAD, lead)["net_total"] == actual["net_total"]
    report((21,), "Неактивный товар, пропуск вместо нуля, подмена ставки и хеша отклонены")


def permissions():
    payload = upload("xlsx", excel([product_row(1)]), True)
    entry = batch(client("-denied"))
    for subject in (seller, viewer, Client()):
        for prefix, data in ((IMP, payload), (CLI, entry)):
            denied(subject, prefix + "preview_import", data)
            denied(subject, prefix + "apply_import", dict(data, preview_sha256="f"*64))
        denied(subject, IMP + "rollback_import", {"operation_id": state["initial"]})
        denied(subject, CLI + "rollback_import", {"source_id": tag})
    report((55,), "Guest, Viewer и Sales User. 18 отказов preview, apply, rollback")


def race():
    payload = upload("xlsx", excel([product_row(7)]), True)
    preview = admin.call(IMP + "preview_import", **payload)
    payload["preview_sha256"] = preview["preview_sha256"]
    for prefix, data in ((IMP, payload), (CLI, client_preview(client("-race"))[0])):
        gate = Barrier(2)
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: admin.req(prefix + "apply_import", data,
                                                         expected=(200, *DENIED), sync=gate), range(2)))
        assert sum(r[0] == 200 for r in replies) == 1
        if prefix == CLI:
            assert len(admin.rows(CP, {"display_name": tag + "-race"})) == 1
            cp = admin.rows(CP, {"display_name": tag + "-race"})[0]["name"]
            assert len(admin.rows(DEAL, {LINK: cp})) == len(admin.rows(TASK, {LINK: cp})) == 2
        else:
            assert len(admin.rows(PRODUCT, {SKU: tag + "7"})) == 1
    report((56,), "2 пары одновременных импортов. По одной успешной операции, один товар и один клиент с 2 проектами")


def card():
    cp = state["records"][CP][0]
    data = admin.call(C + "get_counterparty", name=cp)
    assert {r["name"] for r in data["deals"]} == set(state["records"][DEAL]) | {state["converted"]}
    assert {r["name"] for r in data["tasks"]} == set(map(str, state["records"][TASK]))
    assert {r["name"] for r in data["leads"]} == {state["lead"]}
    assert {r["name"] for r in data["contacts"]} == set(state["records"]["Contact"])
    assert admin.get(LEAD, state["lead"])["converted"]
    row = admin.get(DEAL, state["converted"])
    assert row["lead"] == state["lead"] and row[LINK] == cp
    report((57,), "Карточка контрагента, проектные сделки, конвертация и обе задачи сверены")


def dashboard():
    pipe = pipeline(DEAL)["pipeline"]
    data = admin.call(API + "dashboard.get_dashboard", include_users=True, pipeline=pipe, user="Administrator")
    cards = {card["name"]: card["data"]["value"] for card in data["layout"] if card["type"] == "number_chart"}
    deals = admin.rows(DEAL, data["active_filters"], ("name", "net_total"))
    assert len(deals) == cards["active_deals"]
    assert {state["converted"], *state["records"][DEAL]} <= {d["name"] for d in deals}
    assert len(admin.rows(TASK, data["today_filters"])) == cards["today_tasks"]
    assert len(admin.rows(TASK, data["overdue_filters"])) == cards["overdue_tasks"]
    if data["active_names"] is not None:
        assert {d["name"] for d in deals} == set(data["active_names"])
    active = [d for d in deals if d["net_total"]]
    expected = sum(Decimal(str(d["net_total"])) for d in active)
    assert Decimal(cards["active_amount"].replace(" ₽", "").replace("\u00a0", "").replace(",", ".")) == expected
    report((58,), "Dashboard по заданной воронке. Сверены активные сделки, задачи на сегодня и просроченные")


def integration():
    names = state["records"]
    db("""
cp = args["Saures Counterparty"][0]
rates = [199.99, 180, 165, 155, 145, 135, 125]
for index, name in enumerate(args["CRM Product"]):
    product = sql("SELECT * FROM `tabCRM Product` WHERE name=%s", (name,))[0]
    expected = ([250, *rates[1:]], [None, 0, *rates[2:]], rates)[index]
    for n, value in enumerate(expected):
        assert product.custom_saures_price_mask[n] == ("0" if value is None else "1")
        if value is not None:
            assert float(product["custom_saures_price_"+str(n)]) == value
    assert product.custom_saures_discontinued == int(index == 2)
for dt in ("CRM Organization", "Contact", "CRM Deal", "CRM Task"):
    rows = sql("SELECT name, custom_saures_counterparty FROM `tab" + dt + "` WHERE custom_saures_counterparty=%s", (cp,))
    assert len(rows)==len(args[dt]) and {str(r.name) for r in rows}==set(map(str, args[dt]))
deals = sql("SELECT name, contact, status, custom_saures_pipeline, net_total FROM `tabCRM Deal` WHERE custom_saures_counterparty=%s", (cp,))
tasks = sql("SELECT reference_doctype, reference_docname FROM `tabCRM Task` WHERE custom_saures_counterparty=%s", (cp,))
assert all(row.reference_doctype=="CRM Deal" for row in tasks)
assert {row.reference_docname for row in tasks}==set(args["CRM Deal"][:2])
for deal in deals:
    if deal.name in args["CRM Deal"][:2]:
        assert deal.contact==args["Contact"][0]
    else:
        assert deal.contact == frappe.db.get_value("CRM Lead", args["CRM Lead"][0], "custom_saures_contact")
    assert frappe.db.get_value("CRM Deal Status",deal.status,"custom_saures_pipeline")==deal.custom_saures_pipeline
    assert frappe.db.count("CRM Products", {"parent":deal.name}) == (0 if deal.name==args["CRM Deal"][1] else 1 if deal.name==args["CRM Deal"][0] else 8)
print("true")
""", {**names, PRODUCT: state["products"], LEAD: [state["lead"]], DEAL: [*names[DEAL], state["converted"]]})
    report((60,), "MariaDB. Три товара, 21 ячейка, два действия, три сделки, один контакт, одна организация и девять товарных строк")


def isolation():
    local = runpy.run_path(str(ROOT / "SAURES-CRM-frappe/infra/local.py"))
    docker = local["Docker"]()
    lock = local["load_lock"](docker)
    owner = local["get_owner"](docker, lock)
    resources = docker.ownership(owner)
    assert len(resources["network"]) == 2
    assert [c["Config"]["Labels"]["com.docker.compose.service"] for c in resources["container"]
            if c["HostConfig"]["PortBindings"]] == ["frontend"]
    front = next(c for c in resources["container"] if c["Name"].endswith("-frontend-1"))
    ports = [v for port in front["HostConfig"]["PortBindings"].values() for v in port]
    assert ports == [{"HostIp": "127.0.0.1", "HostPort": "18800"}]
    assert resources["volume"]
    report((51,), "Только синтетический сайт, 2 сети, постоянные тома, 127.0.0.1:18800. Рабочий контур отсутствует")


def check_logs(markers, start, end):
    """Require independent, nonempty evidence from all three Docker log streams."""
    if not markers or any(len(value) <= 6 for value in markers):
        raise AssertionError("Неполный набор тестовых маркеров")
    evidence, failures = [], []
    for service in ("backend", "frontend", "websocket"):
        name = backend.removesuffix("-backend-1") + "-" + service + "-1"
        try:
            result = subprocess.run(["docker", "logs", "--timestamps", "--since", start, "--until", end, name],
                                    capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            failures.append(service + ": недоступен")
            continue
        lines = (result.stdout + b"\n" + result.stderr).splitlines()
        entries = [line for line in lines if re.match(rb"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{9}Z ", line)]
        if result.returncode or not entries:
            failures.append(service + ": ошибка чтения или пустой журнал")
            continue
        if any(marker in stream for marker in markers for stream in (result.stdout, result.stderr)):
            failures.append(service + ": обнаружен маркер")
        evidence.append(f"{service} {len(entries)}")
    if failures:
        raise AssertionError("; ".join(failures))
    return ", ".join(evidence)


def confidentiality():
    # Only a synthetic preview. Check authorization before closing the log window.
    payload = {"content": json.dumps({"mode": "synthetic-demo", "clients": [
        {"id": tag, "dealer": False, "data": {"email": tag + "@example.invalid"}}
    ]})}
    for subject in (Client(), viewer, seller):
        status, _ = subject.req(CLI + "preview_import", payload, expected=DENIED)
        if status != 403:
            raise AssertionError("Не подтверждён отказ по правам")
    end = datetime.now(timezone.utc)
    start = (end - timedelta(minutes=45)).isoformat()
    secrets = [a["password"] for a in accounts] + [manager["password"]]
    secrets += [client.headers["X-Frappe-CSRF-Token"] for client in (admin, seller, viewer)]
    secrets += [tag + "@example.invalid"]
    counts = check_logs([value.encode() for value in secrets], start, end.isoformat())
    report((59,), f"{start} — {end.isoformat()}. Строки: {counts}. "
                  "Маркеры паролей, CSRF и email отсутствуют. Три отказа HTTP 403.")


def verify():
    assert boot() != state["before_restart"]
    assert sha256(json.dumps(snapshot(), sort_keys=True).encode()).hexdigest() == state["snapshot"]
    report((54,), "Снимок записей совпал после перезапуска backend")


class RequestContext:
    def __init__(self, pw):
        self.request = pw.request.new_context()

    def cookies(self, url):
        return self.request.storage_state()["cookies"]


def main():
    global path, output, state, tag, backend, admin, seller, viewer, results, mandatory, accounts, manager
    if not __debug__:
        raise SystemExit("QA requires Python assertions")
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-dir", required=True, type=Path)
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--only", nargs="+", type=str)
    parser.add_argument("--backup-log", type=Path)
    parser.add_argument("--recovery-log", type=Path)
    args = parser.parse_args()
    folder = args.state_dir.resolve(strict=True)
    if folder == ROOT or ROOT in folder.parents or not folder.is_dir():
        parser.error("Use a private directory outside the repository")
    path, output = folder / "qa-stage5-ids.json", folder / "qa-stage5-results.json"
    if path.exists() and not args.verify and not args.only:
        parser.error("Use --verify or --only with the existing state")
    state = json.loads(path.read_text()) if path.exists() else {}
    results = json.loads(output.read_text()) if output.exists() else {}
    tag = state.get("tag") or save("tag", "DEMO-QA" + uuid4().hex[:10])
    owner = json.loads((ROOT / "SAURES-CRM-frappe/infra/.runtime/owner.json").read_text())
    backend = owner["project"] + "-backend-1"
    print("BASE", subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(), flush=True)
    if not args.verify and (not args.only or "confidentiality" in args.only):
        report((59,), "Проверка начата, результаты ещё не подтверждены", "PARTIAL")
    print("BEFORE", diagnostics(), flush=True)
    if args.backup_log:
        log = args.backup_log.read_text()
        assert "Backup verified" in log or "Verified original backup" in log
        report((52,), "Проверен журнал DevOps о резервной копии и контрольной сумме")
    if args.recovery_log:
        log = args.recovery_log.read_text()
        assert "Verified" in log and ("Original service restored" in log or
                                     "Migration 1 comparison" in log and "Migration 2 comparison" in log
                                     and "Activated" in log)
        report((53,), "Проверен журнал DevOps о восстановлении и сверке")
    if args.verify:
        run((54,), verify)
        if results["DATA-54"]["status"] != "PASS":
            raise SystemExit(1)
        return
    accounts = json.loads((folder / "qa-users.json").read_text())
    manager = dict(email="Administrator", password=(folder / "synthetic-admin-password.txt").read_text().strip())
    with sync_playwright() as pw:
        admin = Client(RequestContext(pw), manager)
        seller = Client(RequestContext(pw), next(u for u in accounts if u["role"] == "Sales User"))
        viewer = Client(RequestContext(pw), next(u for u in accounts if u["role"] == "SAURES Viewer"))
        if args.only != ["confidentiality"]:
            mandatory = required_fields()
        for fn, numbers in (
                (isolation, (51,)), (manual_product, (14, 15)), (initial_import, (16, 17, 18, 19, 27, 30, 31, 34, 36, 38)),
                (other_formats, (28, 29)), (conflicts, (33, 35)), (verify_conflicts, (33, 35)), (rollback_product, (37,)), (fresh_rollback, (37,)), (check_rollback_replay, (37,)),
                (restore_fixture, (32,)), (client_import, (39, 40, 41, 42, 43, 45, 47)),
                (validation, (44, 46, 50)), (atomicity, (48,)), (product_lines, (21, 22, 23, 24, 25)),
                (update_prices, (20, 26, 32, 37)), (convert_price, (26, 37)), (permissions, (55,)), (race, (56,)), (card, (57,)), (dashboard, (58,)),
                (integration, (60,)), (confidentiality, (59,)), (rollback_client, (49,)), (automatic_reminders, (12,))):
            if args.only and fn.__name__ not in args.only:
                continue
            if not args.only and fn in (convert_price, restore_fixture, fresh_rollback, check_rollback_replay, verify_conflicts, automatic_reminders):
                continue
            run(numbers, fn)
    if state.get("records") and (not args.only or "integration" in args.only):
        save("snapshot", sha256(json.dumps(snapshot(), sort_keys=True).encode()).hexdigest())
        save("before_restart", boot())
    print("AFTER", diagnostics(), flush=True)
    if args.only == ["confidentiality"]:
        if results["DATA-59"]["status"] != "PASS":
            raise SystemExit(1)
        return
    if any(row["status"] == "FAIL" for row in results.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
