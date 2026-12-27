"""Independent browser/API checks for the local synthetic site.

Run after migration using a private directory outside the repository with
qa-users.json (list of role/email/password objects, including Sales User)
and synthetic-admin-password.txt. Keep the same directory for --only 44
after restart. Use --resume for the incomplete first pass with saved IDs.
Requires Playwright and local Chrome. The full run creates synthetic records.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import subprocess
import threading
import traceback
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from uuid import uuid4

from playwright.sync_api import sync_playwright, expect

REPO = Path(__file__).resolve().parents[2]
BASE = "http://127.0.0.1:18800"
LEAD, DEAL, CP, PIPE = "CRM Lead", "CRM Deal", "Saures Counterparty", "Saures Pipeline"
KEY, LABEL, ARCH = "custom_saures_pipeline", "custom_saures_label", "custom_saures_archived"
LINK = "custom_saures_counterparty"
API = "/api/method/saures_crm."
P = API + "pipelines."
F = API + "fields."
C = API + "counterparty.api."
CONVERT = "/api/method/crm.fcrm.doctype.crm_lead.crm_lead.convert_to_deal"
RECEIPT = "Saures Lead Conversion"
DENIED = (400, 403, 409, 417)
TYPES = {"Data": "Узел", "Small Text": "Проверка\nвторая строка", "Int": 17, "Float": 23.75,
         "Date": "2026-12-27", "Select": "А", "MultiSelect": ["А", "Б"], "Check": 1,
         "URL": "https://example.invalid/test"}


def resource(dt, name=None):
    return "/api/resource/" + quote(dt) + ("/" + quote(str(name), safe="") if name else "")


class Client:
    def __init__(self, context=None, user=None):
        self.headers = {"Content-Type": "application/json"}
        if user is None:
            return
        context.request.post(BASE + "/api/method/login", form={"usr": user["email"], "pwd": user["password"]})
        assert context.request.get(BASE + "/api/method/frappe.auth.get_logged_user").json()["message"] == user["email"]
        html = context.request.get(BASE + "/saures").text()
        self.headers["X-Frappe-CSRF-Token"] = re.search('data-csrf="([^"]+)"', html)[1]
        self.headers["Cookie"] = "; ".join(c["name"] + "=" + c["value"] for c in context.cookies(BASE))

    def req(self, path, data=None, method=None, expected=(200,), sync=None):
        payload = json.dumps(data).encode() if data is not None else None
        request = Request(BASE + path, data=payload, headers=self.headers, method=method)
        if sync:
            sync.wait(timeout=10)
        try:
            with urlopen(request, timeout=40) as response:
                status, body = response.status, json.load(response)
        except HTTPError as error:
            status = error.code
            try:
                body = json.load(error)
            except ValueError:
                body = {}
        if status not in expected:
            raise AssertionError(f"{path.split('?')[0]} HTTP {status} {body.get('exc_type', '')}")
        return status, body.get("data", body.get("message"))

    def get(self, dt, name):
        return self.req(resource(dt, name))[1]

    def put(self, dt, name, **values):
        return self.req(resource(dt, name), values, "PUT")[1]

    def rows(self, dt, filters=None, fields=("name",), order_by="name asc", start=0, limit=100):
        query = urlencode(dict(filters=json.dumps(filters or {}), fields=json.dumps(fields), order_by=order_by,
                               limit_start=start, limit_page_length=limit))
        return self.req(resource(dt) + "?" + query)[1]

    def query(self, path, **args):
        return self.req(path + "?" + urlencode(args))[1]

    def call(self, path, **args):
        return self.req(path, args)[1]


def save(key, value):
    ids[key] = value
    STATE.write_text(json.dumps(ids, ensure_ascii=False, indent=2))
    return value


def test(number, fn):
    if selected and number not in selected:
        return
    try:
        detail = fn() or ""
        result = "PASS"
    except Exception as exc:
        result = "FAIL" if isinstance(exc, AssertionError) else "BLOCKED"
        detail = f"{type(exc).__name__} line {traceback.extract_tb(exc.__traceback__)[-1].lineno}"
        if isinstance(exc, AssertionError):
            detail += " " + str(exc)[:180]
    key = f"CFG-{number:02}"
    results[key] = dict(status=result, detail=detail)
    print(key, result, detail, flush=True)
    REPORT.write_text(json.dumps(results, ensure_ascii=False, indent=2))


def check(record, **values):
    for key, expected in values.items():
        assert record.get(key) == expected, f"{key}: {record.get(key)!r} != {expected!r}"


def catalog():
    return admin.req(P + "catalog")[1]["pipelines"]


def pipe(key):
    return next(row for row in catalog() if row["name"] == ids[key])


def stage(key, idx=0):
    return pipe(key)["stages"][idx]["name"]


def new_stage(typ, label, order, color, dt):
    result = {LABEL: label, "type": typ, "position": order, "color": color, ARCH: 0}
    if dt == DEAL:
        result["probability"] = {"Open": 15, "Won": 100, "Lost": 0}[typ]
    return result


def create_pipe(key, dt):
    title = tag + " " + key
    data = dict(kind=dt, title=title, description=tag, position=50, active=1, is_default=0,
                stages=[new_stage(t, label, n, color, dt) for n, (t, label, color) in enumerate([
                    ("Open", "Первичный контакт", "blue"), ("Won", "Закрыто успешно", "green"),
                    ("Lost", "Отказ", "red")], 1)])
    if key in ("L1", "D1"):
        owner_page.goto(BASE + "/saures?tab=pipelines")
        owner_page.get_by_role("button", name="Создать воронку", exact=True).nth(int(dt == DEAL)).click()
        owner_page.locator('.sc-form-grid > label > input[name="title"]').fill(title)
        owner_page.locator('textarea[name="description"]').fill(tag)
        owner_page.locator('input[name="order"]').fill("50")
        with owner_page.expect_response(lambda r: P + "save_pipeline" in r.url) as response:
            owner_page.get_by_role("button", name="Сохранить", exact=True).click()
        assert response.value.ok, f"HTTP {response.value.status} {response.value.json().get('exc_type','')}"
        name = save(key, response.value.json()["message"])
        expect(owner_page.get_by_role("button", name=title, exact=True)).to_be_visible()
    else:
        name = save(key, admin.call(P + "save_pipeline", data=data))
    check(admin.get(PIPE, name), kind=dt, title=title, description=tag, active=1)
    for item in pipe(key)["stages"]:
        check(admin.get(dt + " Status", item["name"]), **{KEY: name, LABEL: item[LABEL]}, type=item["type"])
    return name


def create_pair():
    create_pipe("L2", LEAD)
    create_pipe("D2", DEAL)
    for a, b in (("L1", "L2"), ("D1", "D2")):
        assert pipe(a)["stages"][0][LABEL] == pipe(b)["stages"][0][LABEL]
        assert stage(a) != stage(b)
    return "2+2, одинаковые подписи и разные ID"


def change(key, **values):
    original = pipe(key)
    assert admin.call(P + "save_pipeline", data={**original, **values}) == ids[key]
    stored = admin.get(PIPE, ids[key])
    check(stored, **{k: v for k, v in values.items() if k != "stages"})
    return pipe(key)


def change_stage(key, index, **values):
    data = pipe(key)
    row = data["stages"][index]
    name = row["name"]
    row.update(values)
    change(key, stages=data["stages"])
    check(admin.get(data["kind"] + " Status", name), **values)
    return name


def default():
    original = next(p for p in catalog() if p["kind"] == LEAD and p["is_default"])
    save("original_default", original["name"])
    change("L1", is_default=1)
    assert [p["name"] for p in catalog() if p["kind"] == LEAD and p["is_default"]] == [ids["L1"]]
    change("original_default", is_default=1)
    assert not pipe("L1")["is_default"]
    return "Проверена смена и возврат исходного default"


def add_stage():
    stages = pipe("L1")["stages"]
    stages.append(new_stage("Open", "Переговоры", 10, "gray", LEAD))
    stored = change("L1", stages=stages)["stages"]
    assert len(stored) == 4 and stored[-1][LABEL] == "Переговоры"
    return save("negotiation", stored[-1]["name"])


def reorder():
    assert change_stage("L1", 3, position=0) == ids["negotiation"]
    assert stage("L1") == ids["negotiation"]


def semantic():
    key = change_stage("L1", 0, **{LABEL: "Принято"})
    assert key == ids["negotiation"]
    data = pipe("L1")
    data["stages"][0]["type"] = "Won"
    admin.req(P + "save_pipeline", {"data": data}, expected=DENIED)
    check(admin.get(LEAD + " Status", key), type="Open", **{LABEL: "Принято"})


def archive():
    change_stage("L1", 0, **{ARCH: 1})
    change_stage("L1", 0, **{ARCH: 0})
    change("L2", active=0)
    change("L2", active=1)
    assert stage("L1") == ids["negotiation"]


def create(dt, key, pipeline, values=None):
    label = tag + " " + key
    attrs = {"first_name": label} if dt == LEAD else {"project": label}
    data = dict(counterparty=ids["cp"], pipeline=ids[pipeline], status=stage(pipeline), request_id=str(uuid4()), **attrs)
    if values:
        data["extra_values"] = values
    name = save(key, sales.call(C + ("create_lead" if dt == LEAD else "create_deal"), **data)["name"])
    check(sales.get(dt, name), status=stage(pipeline), **{KEY: ids[pipeline], LINK: ids["cp"]})
    return name


def new_records():
    data = dict(display_name=tag, kind="Физлицо", legal_name="", inn="", kpp="", ogrn="", city="Москва", phone="", email="")
    if "cp" not in ids:
        save("cp", sales.call(C + "create_counterparty", data=data, request_id=str(uuid4()))["name"])
    check(sales.get(CP, ids["cp"]), display_name=tag)
    if "lead" not in ids:
        create(LEAD, "lead", "L1")
    else:
        check(sales.get(LEAD, ids["lead"]), **{LINK: ids["cp"]})
    if "deal" not in ids:
        values = {ids["deal_field"]: tag} if "deal_field" in ids else None
        create(DEAL, "deal", "D2", values)
    if "product" not in ids:
        product = admin.req(resource("CRM Product"), {"product_code": tag, "product_name": tag, "standard_rate": 100})[1]
        save("product", product["name"])
    line = dict(product_code=ids["product"], product_name=tag, qty=2, rate=123.45, discount_percentage=10)
    for dt, key in ((LEAD, "lead"), (DEAL, "deal")):
        if not sales.get(dt, ids[key])["products"]:
            sales.put(dt, ids[key], products=[line])
        check(sales.get(dt, ids[key])["products"][0], net_amount=222.21)
    if "task" in ids:
        return ids["lead"] + " / " + ids["deal"]
    save("task", sales.req(resource("CRM Task"), dict(title=tag, assigned_to=seller["email"], status="Todo",
              priority="Medium", reference_doctype=LEAD, reference_docname=ids["lead"]))[1]["name"])
    return ids["lead"] + " / " + ids["deal"]


def protected(archive_stage):
    data = pipe("L1")
    if archive_stage:
        data["stages"][0][ARCH] = 1
    else:
        data["active"] = 0
    admin.req(P + "save_pipeline", {"data": data}, expected=DENIED)
    assert pipe("L1")["active"] and not pipe("L1")["stages"][0][ARCH]
    check(sales.get(LEAD, ids["lead"]), status=stage("L1"))


def move(dt, key, target, idx=0):
    original = sales.get(dt, ids[key])
    values = dict(doctype=dt, name=ids[key], pipeline=ids[target], status=stage(target, idx),
                  modified=original["modified"])
    if dt == LEAD and target == "L2":
        barrier = threading.Barrier(2)
        def race(_):
            return sales.req(P + "move", values, expected=(200, 409), sync=barrier)[0]
        with ThreadPoolExecutor(2) as workers:
            statuses = list(workers.map(race, range(2)))
        assert sorted(statuses) == [200, 409], str(statuses)
    else:
        sales.call(P + "move", **values)
    new = sales.get(dt, ids[key])
    check(new, status=values["status"], **{KEY: ids[target], LINK: ids["cp"]})
    assert original["products"] == new["products"]
    sales.req(P + "move", values, expected=(409,))
    return new["status"]


def wrong_stage():
    name = ids["lead"]
    before = sales.get(LEAD, name)
    for values in ({"status": stage("L1")}, {KEY: ids["L1"]}, {KEY: ids["L1"], "status": stage("L1")}):
        sales.req(resource(LEAD, name), values, "PUT", DENIED)
    sales.req(P + "move", dict(doctype=LEAD, name=name, pipeline=ids["L2"], status=stage("L1"),
                              modified=before["modified"]), expected=DENIED)
    check(sales.get(LEAD, name), status=before["status"], modified=before["modified"], **{KEY: ids["L2"]})


def conversion():
    change("L2", target_pipeline=ids["D2"], target_status=stage("D2"))
    args = dict(lead=ids["lead"], pipeline=ids["D1"], deal={"status": stage("D1")}, if_converted="Return Existing")
    if "deal_field" in ids:
        args["extra_values"] = {ids["deal_field"]: tag}
    save("conversion", args)
    name = save("converted", sales.call(CONVERT, **args))
    source = sales.get(LEAD, ids["lead"])
    check(source, converted=1, status=stage("L2", 1))
    check(sales.get(DEAL, name), status=stage("D1"), lead=ids["lead"], **{KEY: ids["D1"], LINK: ids["cp"]})
    check(admin.get(RECEIPT, ids["lead"]), deal=name)
    return name


def repeat():
    args = ids["conversion"]
    assert sales.call(CONVERT, **args) == ids["converted"]
    sales.req(CONVERT, {**args, "pipeline": ids["D2"], "deal": {"status": stage("D2")}}, expected=(409,))
    assert admin.rows(DEAL, {"lead": ids["lead"]}) == [{"name": ids["converted"]}]
    assert admin.rows(RECEIPT, {"lead": ids["lead"]}) == [{"name": ids["lead"]}]


def history():
    events = admin.rows("Comment", {"reference_doctype": LEAD, "reference_name": ids["lead"]},
                        ("creation", "owner", "content"))
    moves = [e for e in events if "Перенос" in e["content"]]
    assert len(moves) == 1
    check(moves[0], owner=seller["email"])
    text = moves[0]["content"]
    assert moves[0]["creation"] and all(token in text for token in (ids["L1"], ids["L2"], stage("L1", 1), stage("L2")))
    change_stage("L2", 0, **{LABEL: "Первый контакт"})
    assert any(e["content"] == text for e in admin.rows("Comment", {"reference_name": ids["lead"]}, ("content",)))
    return "Снимок до переименования сохранён"

def board(dt, key, **args):
    return sales.query(P + "board", doctype=dt, pipeline=ids[key], **args)


def switches():
    page.goto(BASE + "/saures?tab=leads")
    selector = page.locator("select").filter(has=page.locator(f'option[value="{ids["L1"]}"]')).first
    expect(selector).to_be_visible()
    for key in ["L2", "L1"]:
        with page.expect_response(lambda r: P + "board" in r.url and ids[key] in r.url) as response:
            selector.select_option(ids[key])
        assert response.value.ok
        rows = response.value.json()["message"]["rows"]
        assert (ids["lead"] in [r["name"] for r in rows]) == (key == "L1")
        if key == "L1":
            expect(page.locator("body")).to_contain_text(tag)
            page.get_by_role("button", name="Канбан", exact=True).click()
            expect(page.locator(".sc-board .sc-panel")).to_have_count(len(pipe("L1")["stages"]))
            expect(page.locator(".sc-board article")).to_contain_text(ids["lead"])
            page.get_by_role("button", name="Список", exact=True).click()
    page.reload()
    expect(selector).to_have_value(ids["L1"])
    return "Изоляция и восстановление выбора после reload"


def statistics():
    rows = sales.query(P + "dashboard", owner=seller["email"], pipeline=ids["D1"])[DEAL]
    expected_count = 2 if "required_deal" in ids else 1
    assert len(rows) == 1
    check(rows[0], count=expected_count, currency="RUB", amount=222.21, status=stage("D1"), **{KEY: ids["D1"]})
    check(sales.query(P + "dashboard", pipeline=ids["L2"])[LEAD][0], count=1, converted=1)
    assert not sales.query(P + "dashboard", pipeline=ids["L2"], end="2000-01-01")[LEAD]
    sales.call(P + "move", doctype=DEAL, name=ids["deal"], pipeline=ids["D2"], status=stage("D2", 1),
               modified=sales.get(DEAL, ids["deal"])["modified"])
    check(sales.query(P + "dashboard", pipeline=ids["D2"])[DEAL][0], amount=222.21, status=stage("D2", 1))
    sales.req(P + "move", dict(doctype=DEAL, name=ids["deal"], pipeline=ids["D1"], status=stage("D1"),
                              modified=sales.get(DEAL, ids["deal"])["modified"]), expected=DENIED)
    check(sales.get(DEAL, ids["deal"]), status=stage("D2", 1))
    return f"1/1 конверсия L2, {expected_count} открытых сделок 222,21 RUB, 1 успешная 222,21 RUB"


def fields(dt=LEAD):
    return admin.query(F + "list_fields", doctype=dt)


def spec(kind, dt=LEAD):
    return next(f for f in fields(dt) if f["fieldname"] == ids[kind])


def add_field(kind, dt=LEAD, key=None):
    key = key or kind
    data = dict(label=tag + " " + key, fieldtype=kind, position=10 + len(fields(dt)), section=tag,
                options=["А", "Б", "В"] if kind in ("Select", "MultiSelect") else [], state="active", required=False)
    if key in ids:
        item = spec(key, dt)
        data.update(label=item["label"])
        if key == "Data" and item["position"] != 10:
            update_field("Data", position=10)
    elif kind == "Data" and dt == LEAD:
        owner_page.goto(BASE + "/saures?tab=fields")
        owner_page.locator('select[name="doctype"]').select_option(LEAD)
        owner_page.get_by_role("button", name="Создать поле", exact=True).click()
        owner_page.locator('input[name="label"]').fill(data["label"])
        owner_page.locator('input[name="section"]').fill(tag)
        with owner_page.expect_response(lambda r: F + "save_field" in r.url) as response:
            owner_page.get_by_role("button", name="Сохранить", exact=True).click()
        assert response.value.ok, f"HTTP {response.value.status} {response.value.json().get('exc_type','')}"
        item = response.value.json()["message"]
        expect(owner_page.locator("tbody")).to_contain_text(item["fieldname"])
    else:
        item = admin.call(F + "save_field", doctype=dt, data=data)
    save(key, item["fieldname"])
    check(spec(key, dt), fieldtype=kind, label=data["label"], section=tag, options=data["options"])
    native = admin.get("Custom Field", dt + "-" + item["fieldname"])
    check(native, fieldname=item["fieldname"], dt=dt)
    if dt == LEAD:
        value = TYPES[kind]
        if kind == "Data":
            create(LEAD, "sample", "L1", {item["fieldname"]: value})
        else:
            sales.put(LEAD, ids["sample"], **{item["fieldname"]: value})
        raw = sales.get(LEAD, ids["sample"])[item["fieldname"]]
        assert (json.loads(raw) if kind == "MultiSelect" else raw) == value
    return item["fieldname"]


def update_field(key, dt=LEAD, **changes):
    data = {**spec(key, dt), **changes}
    admin.call(F + "save_field", doctype=dt, data=data)
    stored = spec(key, dt)
    check(stored, **{k: v for k, v in changes.items() if k != "confirm_missing"})
    assert stored["fieldname"] == ids[key]
    return stored["fieldname"]


def order_fields():
    update_field("Int", position=0)
    update_field("Float", position=1)
    names = [f["fieldname"] for f in fields() if f["section"] == tag]
    assert names[:2] == [ids["Int"], ids["Float"]]
    layouts = admin.rows("CRM Fields Layout", {"dt": LEAD}, ("name", "type"))
    for layout in layouts:
        if layout["type"] not in ("Quick Entry", "Side Panel", "Data Fields"):
            continue
        data = admin.get("CRM Fields Layout", layout["name"])["layout"]
        assert data.index(ids["Int"]) < data.index(ids["Float"])
    return "Порядок и CRM Fields Layout"


def required():
    data = dict(spec("Data"), required=True)
    preview = admin.call(F + "preview_field", doctype=LEAD, data=data)
    assert preview["missing"] >= 1 and preview["used"] == 1
    admin.req(F + "save_field", dict(doctype=LEAD, data=data), expected=(409,))
    update_field("Data", required=True, confirm_missing=True)
    sales.req(resource(LEAD, ids["sample"]), {ids["Data"]: ""}, "PUT", DENIED)
    check(sales.get(LEAD, ids["sample"]), **{ids["Data"]: TYPES["Data"]})
    return f"Без значения {preview['missing']} из {preview['total']}"


def hide(state):
    update_field("Data", state=state, required=False)
    assert ids["Data"] not in [f["fieldname"] for f in sales.query(F + "list_fields", doctype=LEAD)]
    sales.req(resource(LEAD, ids["sample"]), {ids["Data"]: "Изменить"}, "PUT", DENIED)
    check(sales.get(LEAD, ids["sample"]), **{ids["Data"]: TYPES["Data"]})


def restore():
    update_field("Data", state="active")
    assert ids["Data"] in [f["fieldname"] for f in sales.query(F + "list_fields", doctype=LEAD)]
    check(sales.get(LEAD, ids["sample"]), **{ids["Data"]: TYPES["Data"]})
    admin.req(F + "delete_field", dict(doctype=LEAD, fieldname=ids["Data"], modified=spec("Data")["modified"]),
              expected=DENIED)
    check(sales.get(LEAD, ids["sample"]), **{ids["Data"]: TYPES["Data"]})


def change_type():
    changes = dict(spec("Data"), fieldtype="Small Text")
    assert admin.call(F + "preview_field", doctype=LEAD, data=changes)["used"] == 1
    update_field("Data", fieldtype="Small Text")
    check(sales.get(LEAD, ids["sample"]), **{ids["Data"]: TYPES["Data"]})


def loss():
    for key, kind in (("Float", "Int"), ("MultiSelect", "Select")):
        data = dict(spec(key), fieldtype=kind)
        for method in ("preview_field", "save_field"):
            admin.req(F + method, dict(doctype=LEAD, data=data), expected=DENIED)
        assert spec(key)["fieldtype"] == key
    check(sales.get(LEAD, ids["sample"]), **{ids["Float"]: 23.75})


def protected_field():
    for name in ["status", KEY, "lead_owner", LINK]:
        data = dict(spec("Int"), fieldname=name)
        admin.req(F + "save_field", dict(doctype=LEAD, data=data), expected=DENIED)
    before = sales.get(LEAD, ids["sample"])
    check(before, status=stage("L1"), **{KEY: ids["L1"], LINK: ids["cp"]})


def filters():
    for key, value, upper in (("Int", "16", "18"), ("Float", "23", "24"), ("Date", "2026-12-25", "2026-12-31"),
                              ("Select", "А", ""), ("MultiSelect", "Б", ""), ("Check", "1", "")):
        result = board(LEAD, "L1", field=ids[key], value=value, upper=upper)
        assert [row["name"] for row in result["rows"]] == [ids["sample"]], key
    assert [r["name"] for r in board(LEAD, "L1", q="Узел")["rows"]] == [ids["sample"]]
    assert not board(LEAD, "L2", q="Узел")["rows"]
    assert not board(LEAD, "L1", q="Узел", page=2)["rows"]
    assert board(LEAD, "L1", q="Узел", page=2)["totals"][0]["count"] == 1
    sales.req(P + "board?" + urlencode(dict(doctype=LEAD, pipeline=ids["L1"], sort="name desc, owner")), expected=DENIED)


def sorting():
    create(LEAD, "small", "L1", {ids["Int"]: 4, ids["Data"]: "Другой объект"})
    for direction, keys in (("asc", ["small", "sample"]), ("desc", ["sample", "small"])):
        rows = board(LEAD, "L1", sort=ids["Int"], direction=direction)["rows"]
        assert [r["name"] for r in rows] == [ids[k] for k in keys]
    assert not board(LEAD, "L1", sort=ids["Int"], page=2)["rows"]


def required_conversion():
    add_field("Data", DEAL, "deal_field")
    update_field("deal_field", DEAL, required=True, confirm_missing=True)
    change("L1", target_pipeline=ids["D1"], target_status=stage("D1"))
    args = dict(lead=ids["small"], if_converted="Return Existing")
    before = sales.get(LEAD, ids["small"])
    sales.req(CONVERT, args, expected=DENIED)
    check(sales.get(LEAD, ids["small"]), status=before["status"], converted=0, modified=before["modified"])
    assert not admin.rows(DEAL, {"lead": ids["small"]}) and not admin.rows(RECEIPT, {"lead": ids["small"]})
    args["extra_values"] = {ids["deal_field"]: "Заполнено"}
    name = save("required_deal", sales.call(CONVERT, **args))
    check(sales.get(DEAL, name), status=stage("D1"), **{KEY: ids["D1"], ids["deal_field"]: "Заполнено"})
    assert sales.call(CONVERT, **args) == name
    sales.req(CONVERT, {**args, "extra_values": {ids["deal_field"]: "Другое"}}, expected=(409,))
    return name


def guest():
    anonymous = Client()
    for path in (P + "catalog", P + "dashboard", F + "list_fields?doctype=CRM%20Lead"):
        anonymous.req(path, expected=(401, 403))
    before = catalog()[0]
    anonymous.req(P + "save_pipeline", {"data": dict(before, title=tag+" Guest")}, expected=(401, 403))
    assert before == next(p for p in catalog() if p["name"] == before["name"])


def denied():
    before = pipe("L1")
    sales.req(P + "save_pipeline", {"data": dict(before, title=tag + " modified")}, expected=(403,))
    sales.req(F + "save_field", dict(doctype=LEAD, data=dict(spec("Data"), required=True)), expected=(403,))
    sales.req(resource(LEAD + " Status", stage("L1")), {"type": "Lost"}, "PUT", (403,))
    sales.req(resource(PIPE, ids["L1"]), {"title": "Override"}, "PUT", (403,))
    assert before == pipe("L1")
    assert not spec("Data")["required"]


def concurrent():
    before = pipe("L1")
    barrier = threading.Barrier(2)
    def race(n):
        data = dict(before, description=tag + str(n))
        return admin.req(P + "save_pipeline", {"data": data}, expected=(200, 409), sync=barrier)[0]
    with ThreadPoolExecutor(2) as workers:
        outcome = list(workers.map(race, (1, 2)))
    assert sorted(outcome) == [200, 409], str(outcome)
    assert pipe("L1")["description"] == tag + str(outcome.index(200) + 1)
    return "Два запроса с одной версией, один победитель"


def cards():
    for key, dt in (("cp_field", CP), ("contact_field", "Contact")):
        add_field("Data", dt, key)
    cp = sales.call(C + "get_counterparty", name=ids["cp"])["counterparty"]
    data = {k: cp.get(k) or "" for k in ("display_name", "kind", "legal_name", "inn", "kpp", "ogrn", "city",
                                        "phone", "email", "category", "responsible", "website", "legal_address",
                                        "actual_address", "source", "description", "primary_contact")}
    sales.call(C + "update_counterparty", name=ids["cp"], expected_modified=cp["modified"], data=data,
               extra_values={ids["cp_field"]: tag})
    contact = sales.get(CP, ids["cp"])["native_contact"]
    sales.put("Contact", contact, **{ids["contact_field"]: tag})
    check(sales.get("Contact", contact), **{ids["contact_field"]: tag})
    page.goto(BASE + "/saures?counterparty=" + ids["cp"])
    expect(page.locator("#sc-card")).to_contain_text(tag + " cp_field")
    expect(page.locator("#sc-card")).to_contain_text(ids["lead"])
    for path, expected in (("leads/" + ids["sample"], ids["cp"]), ("deals/" + ids["converted"], ids["cp"])):
        page.goto(BASE + "/crm/" + path)
        expect(page.locator("body")).to_contain_text(expected)
    assert not js_errors, str(js_errors)


def dashboard():
    page.goto(BASE + "/crm/")
    expect(page.locator("body")).to_contain_text("SAURES CRM")
    data = sales.req("/api/method/crm.api.dashboard.get_dashboard")[1]
    assert data and any(item.get("data") is not None for item in data)
    page.goto(BASE + "/saures?tab=dashboard")
    expect(page.locator("body")).to_contain_text(tag + " D1")
    expect(page.locator("body")).to_contain_text("222")
    assert not js_errors


def finances():
    for key in ("deal", "converted"):
        row = sales.get(DEAL, ids[key])
        check(row, currency="RUB", total=246.9, net_total=222.21, deal_value=222.21)
        assert len(row["products"]) == 1
        check(row["products"][0], qty=2, rate=123.45, discount_percentage=10, net_amount=222.21)
    return "2 × 123,45 − 10% = 222,21 RUB"


def tasks():
    row = sales.get("CRM Task", ids["task"])
    check(row, title=tag, reference_doctype=LEAD, reference_docname=ids["lead"], status="Todo")
    return row["name"]


def restarted():
    assert results.get("before_restart"), "Выполните основной прогон до перезапуска"
    assert results["before_restart"] != boot_id(), "Контейнер backend ещё не перезапущен"
    row = sales.get(LEAD, ids["sample"])
    for kind, value in TYPES.items():
        raw = row[ids[kind]]
        assert (json.loads(raw) if kind == "MultiSelect" else raw) == value
    check(sales.get(DEAL, ids["required_deal"]), **{KEY: ids["D1"], ids["deal_field"]: "Заполнено"})
    assert stage("L1") == ids["negotiation"]
    finances()
    tasks()
    return "Проверены 9 значений, воронки, конвертация, суммы и задача"


def boot_id():
    return subprocess.check_output(["docker", "inspect", "-f", "{{.State.StartedAt}}", project + "-backend-1"],
                                   text=True).strip()


def migration(repeat):
    if not args.deploy_log:
        raise RuntimeError("Требуется --deploy-log")
    evidence = args.deploy_log.read_text()
    assert "Activated " + project in evidence
    assert "Backup verified" in evidence and "Migration 1" in evidence
    if repeat:
        assert "Migration 2" in evidence and "Stable pipeline mappings" in evidence
    assert evidence.count("Verified data") >= (4 if repeat else 3)
    for dt in (LEAD, DEAL):
        defaults = [p for p in catalog() if p["is_default"] and p["kind"] == dt]
        assert len(defaults) == 1
        stages = {s["name"] for s in defaults[0]["stages"]}
        rows = admin.rows(dt, fields=("name", "status", KEY))
        assert rows and all(r[KEY] == defaults[0]["name"] and r["status"] in stages for r in rows)
    return "Сверены снимки и принадлежность этапов до синтетических тестов"


def recovery():
    if not args.recovery_log:
        raise RuntimeError("Требуется независимое испытание восстановления")
    evidence = args.recovery_log.read_text()
    assert "Original service restored " + project in evidence and "Backup verified" in evidence
    snapshots = [line for line in evidence.splitlines() if line.startswith("Snapshot ")]
    assert len(snapshots) == 2 and snapshots[0] == snapshots[1]
    assert "Traceback" in evidence
    assert admin.req(P + "catalog")[1]["pipelines"]
    return "Есть подтверждение отката после отказа, доступны воронки"


def main():
    for n in (45, 46):
        if not args.resume or results.get(f"CFG-{n:02}", {}).get("status") != "PASS":
            test(n, lambda: migration(n == 46))
        else:
            print(f"CFG-{n:02} PASS (проверка исходной миграции)", flush=True)
    test(47, guest)
    test(1, lambda: create_pipe("L1", LEAD))
    test(2, lambda: create_pipe("D1", DEAL))
    if not selected:
        for key, dt in (("L1", LEAD), ("D1", DEAL)):
            if key not in ids:
                match = next((p for p in catalog() if p["title"] == tag + " " + key), None)
                if match:
                    save(key, match["name"])
    test(3, create_pair)
    test(4, lambda: change("L1", title=tag + " Лиды")["title"])
    test(5, lambda: str(change("L1", position=3)["position"]))
    test(6, default)
    test(7, add_stage)
    test(8, reorder)
    test(9, lambda: change_stage("L1", 0, color="purple"))
    test(10, semantic)
    test(11, archive)
    test(15, new_records)
    test(12, lambda: protected(True))
    test(13, lambda: protected(False))
    test(14, switches)
    test(16, lambda: move(LEAD, "lead", "L1", 1))
    test(17, lambda: move(LEAD, "lead", "L2"))
    test(18, wrong_stage)
    test(19, conversion)
    test(20, repeat)
    test(21, history)
    test(22, statistics)
    for n, kind in enumerate(TYPES, 23):
        test(n, lambda: add_field(kind))
    test(32, lambda: update_field("Data", label=tag + " Новое название 2"))
    test(33, order_fields)
    test(34, required)
    test(35, lambda: hide("hidden"))
    test(36, lambda: hide("archived"))
    test(37, restore)
    test(38, change_type)
    test(39, loss)
    test(40, protected_field)
    test(41, filters)
    test(42, sorting)
    test(43, required_conversion)
    test(48, denied)
    test(49, concurrent)
    test(50, cards)
    test(51, dashboard)
    test(52, finances)
    test(53, tasks)
    test(54, recovery)
    if not selected:
        results["before_restart"] = boot_id()
        REPORT.write_text(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        test(44, restarted)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--state-dir", type=Path, required=True,
                        help="Private directory outside the repository with synthetic login files")
    parser.add_argument("--only", nargs="+", type=int)
    parser.add_argument("--resume", action="store_true")
    parser.add_argument("--deploy-log", type=Path)
    parser.add_argument("--recovery-log", type=Path)
    args = parser.parse_args()
    ROOT = args.state_dir.resolve(strict=True)
    if not ROOT.is_dir() or ROOT == REPO or REPO in ROOT.parents:
        parser.error("Укажите внешний каталог с тестовыми учётными данными")
    STATE = ROOT / "qa-stage4-ids.json"
    REPORT = ROOT / "qa-stage4-results.json"
    selected = args.only or []
    if STATE.exists() and not selected and not args.resume:
        raise SystemExit("Состояние уже есть. Укажите --only с номерами повторных проверок.")
    if args.resume and not STATE.exists():
        raise SystemExit("Нужен сохранённый набор")
    ids = json.loads(STATE.read_text()) if STATE.exists() else {}
    tag = ids.get("tag") or save("tag", "CFG" + uuid4().hex[:8])
    results = json.loads(REPORT.read_text()) if selected and REPORT.exists() else {}
    if args.resume and REPORT.exists():
        previous = REPORT.with_name("qa-stage4-prior-"+uuid4().hex[:6]+".json")
        previous.write_bytes(REPORT.read_bytes())
        prior = json.loads(previous.read_text())
        for key in ("CFG-45", "CFG-46"):
            if key in prior:
                results[key] = prior[key]
    seller = next(u for u in json.loads((ROOT / "qa-users.json").read_text()) if u["role"] == "Sales User")
    owner = dict(email="Administrator", password=(ROOT / "synthetic-admin-password.txt").read_text().strip())
    project = json.loads((REPO / "SAURES-CRM-frappe/infra/.runtime/owner.json").read_text())["project"]
    js_errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        print("ENV", subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=REPO, text=True).strip(),
              browser.version, project, tag, flush=True)
        user_context = browser.new_context(viewport={"width": 1440, "height": 960})
        owner_context = browser.new_context(viewport={"width": 1440, "height": 960})
        sales = Client(user_context, seller)
        admin = Client(owner_context, owner)
        page = user_context.new_page()
        owner_page = owner_context.new_page()
        for current in (page, owner_page):
            current.set_default_timeout(7000)
            current.on("pageerror", lambda e: js_errors.append(type(e).__name__))
        expect.set_options(timeout=7000)
        main()
        browser.close()
    numbers = selected or [n for n in range(1, 55) if n != 44]
    raise SystemExit(int(any(results[f"CFG-{n:02}"]["status"] != "PASS" for n in numbers)))
