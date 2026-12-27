"""Independent local, read-only dashboard audit. No records are created or modified."""
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright

ROOT = Path(os.environ["SAURES_QA_PRIVATE"]).resolve()
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "SAURES-CRM-frappe/infra"))
import local

BASE = "http://127.0.0.1:18800"
API = "/api/method/"
CANDIDATE = "f30940d7d7468d6d647109e26f1fa2fb39c1e24c"
PROJECT = "saures-frappe-1097c5b93e69"
DASHBOARDS = ("crm.api.dashboard.", "saures_crm.dashboard.")
CHECKS = []
FAIL = []
SECRET = re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----|github_pat_[A-Za-z0-9_]{30,}|gh[pousr]_[A-Za-z0-9]{30,}|sk-[A-Za-z0-9_-]{32,}|AKIA[A-Z0-9]{16}")


def record(label, result, detail=""):
    print(label, "PASS" if result else "FAIL", detail, flush=True)
    CHECKS.append(label)
    if not result:
        FAIL.append(label)


def get(context, path, params=None):
    response = context.request.get(BASE + path, params=params or {}, max_redirects=0, timeout=40000)
    try:
        content = response.json()
    except ValueError:
        content = {}
    return response.status, content.get("data", content.get("message"))


def read(context, path, params=None):
    status, result = get(context, path, params)
    if status != 200:
        raise RuntimeError(f"{path} returned {status}")
    if SECRET.search(json.dumps(result, ensure_ascii=False)):
        raise RuntimeError("Unexpected secret signature")
    return result


def denied(context, role):
    for prefix in DASHBOARDS:
        for method, params in (("get_dashboard", {"include_users": "true"}),
                               ("get_chart", {"name": "active_deals", "type": "number_chart"})):
            for version in (API, "/api/v2/method/"):
                status, value = get(context, version + prefix + method, params)
                record(f"{role} {version}{prefix}{method}", status in (401, 403) and not value, status)


def login(context, account):
    response = context.request.post(BASE + API + "login", form={"usr": account["email"], "pwd": account["password"]})
    if response.status != 200 or read(context, API + "frappe.auth.get_logged_user") != account["email"]:
        raise RuntimeError("Authentication failed")


def rows(context, doctype, fields, filters):
    result = read(context, "/api/resource/" + doctype.replace(" ", "%20"),
                  {"filters": json.dumps(filters), "fields": json.dumps(fields), "limit_page_length": "1000"})
    if len(result) >= 1000:
        raise RuntimeError("Incomplete audit sample")
    return result


def metrics(context, name, role):
    filters = {"include_users": "true", "from_date": "2020-01-01", "to_date": "2030-12-31", "user": name}
    report = read(context, API + DASHBOARDS[0] + "get_dashboard", filters)
    native = read(context, API + DASHBOARDS[1] + "get_dashboard", filters)
    record(role + " RPC parity", report == native)
    available = read(context, API + "saures_crm.pipelines.catalog")["pipelines"]
    stages = {(pipe["kind"], stage["name"]): stage["type"] for pipe in available for stage in pipe["stages"]}
    lead = rows(context, "CRM Lead", ["name", "status", "creation", "converted"], {"lead_owner": name})
    deals = rows(context, "CRM Deal", ["name", "status", "closed_date"], {"deal_owner": name})
    tasks = rows(context, "CRM Task", ["name", "status", "due_date"], {"assigned_to": name})
    started, ended = filters["from_date"], filters["to_date"]
    today = report["today"]
    new = [row for row in lead if started <= row["creation"][:10] <= ended]
    active = {"Open", "Ongoing", "On Hold"}
    active_leads = [row for row in lead if not row["converted"] and stages["CRM Lead", row["status"]] in active]
    active_deals = [row for row in deals if stages["CRM Deal", row["status"]] in active]
    closed = [row for row in deals if row.get("closed_date") and started <= row["closed_date"][:10] <= ended]
    due = [row for row in tasks if row.get("due_date") and row["status"] in {"Backlog", "Todo", "In Progress"}]
    overdue = [row for row in due if row["due_date"][:10] < today]
    expected = {"new_leads": len(new), "active_leads": len(active_leads), "active_deals": len(active_deals),
                "won_deals": sum(stages["CRM Deal", row["status"]] == "Won" for row in closed),
                "lost_deals": sum(stages["CRM Deal", row["status"]] == "Lost" for row in closed),
                "today_tasks": sum(row["due_date"][:10] == today for row in due), "overdue_tasks": len(overdue)}
    values = {item["name"]: item["data"]["value"] for item in report["layout"] if item["type"] == "number_chart"}
    record(role + " 10 cards", len(values) == 10)
    for key, count in expected.items():
        record(role + " " + key, values[key] == count, f"REST {count} dashboard {values[key]}")
    for bucket, expected_rows in (("active_names", active_deals), ("overdue_names", overdue)):
        expected_names = {row["name"] for row in expected_rows}
        names = report[bucket]
        record(role + " " + bucket, names is None if len(expected_names) > 100 else set(names or []) == expected_names)
    record(role + " upcoming scope", {row["name"] for row in report["upcoming_tasks"]} <= {row["name"] for row in due})
    # Follow the native list hook with the dashboard's exact open-stage set.
    params = {"doctype": "CRM Deal", "filters": {}, "order_by": "creation desc",
              "default_filters": report["active_filters"],
              "view": {"view_type": "list", "custom_view_name": ""},
              "page_length": 1000, "page_length_count": 1000}
    html = context.request.get(BASE + "/saures").text()
    csrf = re.search('data-csrf="([^"]+)"', html)[1]
    response = context.request.post(BASE + API + "crm.api.doc.get_data", data=params,
                                    headers={"X-Frappe-CSRF-Token": csrf})
    if response.status != 200:
        raise RuntimeError(f"Native list {response.status} {response.json().get('exc_type')}")
    listing = response.json()["message"]
    actual = {row["name"] for row in listing["data"]}
    record(role + " all active pipelines", actual == {row["name"] for row in active_deals}
           and listing["total_count"] == len(active_deals), f"list {len(actual)} expected {len(active_deals)}")
    for prefix in DASHBOARDS:
        chart = read(context, API + prefix + "get_chart", {**filters, "name": "active_deals", "type": "number_chart"})
        record(role + " " + prefix + "get_chart", chart["value"] == len(active_deals))
    if role == "Sales User":
        for label, args in (("invalid dates", {"from_date": "2026-12-31", "to_date": "2026-12-01"}),
                            ("malformed date", {"from_date": "invalid"}),
                            ("unknown pipeline", {"pipeline": "stage2-audit-nonexistent"})):
            for prefix in DASHBOARDS:
                status, value = get(context, API + prefix + "get_dashboard", args)
                record(prefix + label, status in (400, 417) and not value, status)
        alternate = read(context, API + DASHBOARDS[1] + "get_dashboard", {**filters, "user": "Administrator"})
        record("Sales User other-owner scope", alternate == report and report["selected_user"] == name)
        for prefix in DASHBOARDS:
            chart = read(context, API + prefix + "get_chart", {**filters, "user": "Administrator",
                         "name": "active_deals", "type": "number_chart"})
            record("Sales User " + prefix + "other-owner chart", chart["value"] == len(active_deals))
    return report


def browser_audit(context):
    page = context.new_page()
    external = []
    intercepted = []
    socket_requests = []
    sockets = []
    probe = '<span data-stage2-audit="markup">Контроль</span>'

    def inspect(route):
        request = route.request
        address = urlsplit(request.url)
        if address.netloc != "127.0.0.1:18800":
            external.append((address.scheme, address.hostname, request.resource_type))
            return route.abort()
        if address.path.startswith("/socket.io/"):
            socket_requests.append(address.netloc)
        if address.path.endswith("crm.api.dashboard.get_dashboard"):
            response = route.fetch(max_redirects=0)
            body = response.json()
            data = body["message"]
            data["upcoming_tasks"] = [{"name": "audit", "title": probe, "due_date": data["today"] + " 12:00:00"}]
            data["interactions"] = [{"reference_name": probe, "communication_date": data["today"] + " 12:00:00",
                                      "communication_medium": "Email"}]
            if data["pipelines"]:
                data["pipelines"][0]["title"] = probe
            for chart in data["layout"]:
                if chart["name"] in ("lead_stages", "deal_stages") and chart["data"]["data"]:
                    chart["data"]["data"][0]["label"] = probe
            intercepted.append(True)
            return route.fulfill(response=response, json=body)
        return route.continue_()

    page.route("**/*", inspect)
    page.on("websocket", lambda socket: sockets.append(urlsplit(socket.url).netloc))
    page.goto(BASE + "/crm/dashboard", wait_until="domcontentloaded")
    page.get_by_text(probe, exact=True).first.wait_for(timeout=30000)
    page.wait_for_timeout(1200)
    record("Vue text interpolation", bool(intercepted) and page.locator("[data-stage2-audit]").count() == 0)
    record("Socket.IO same origin", bool(socket_requests or sockets)
           and all(netloc == "127.0.0.1:18800" for netloc in socket_requests + sockets),
           f"polling {len(socket_requests)} websocket {len(sockets)}")
    for path in ("/crm/leads", "/crm/deals", "/crm/tasks", "/saures", "/desk/crm-product"):
        page.goto(BASE + path, wait_until="domcontentloaded")
        page.wait_for_timeout(900)
    record("Browser egress", not external, f"blocked requests {external}")
    page.close()


def main():
    d = local.Docker()
    lock = local.load_lock(d)
    owner = local.get_owner(d, lock)
    if owner["project"] != PROJECT or lock["app_tag"] != "saures-frappe-extension:c160fc7264b8b0b8":
        raise RuntimeError("Unexpected image")
    services = d.ownership(owner)["container"]
    if len(services) != 6 or not all(x["State"]["Running"] for x in services):
        raise RuntimeError("Expected complete local project")
    print("Audit", CANDIDATE, owner["project"], lock["source_hash"], flush=True)
    accounts = {x["role"]: x for x in json.loads((ROOT / "qa-users.json").read_text())}
    accounts["Administrator"] = {"email": "Administrator", "password": (ROOT / "synthetic-admin-password.txt").read_text().strip()}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel="chrome", headless=True)
        guest = browser.new_context(service_workers="block")
        denied(guest, "Guest")
        guest.close()
        for role in ("SAURES Viewer", "Sales User", "Administrator"):
            context = browser.new_context(service_workers="block", locale="ru-RU")
            login(context, accounts[role])
            if role == "SAURES Viewer":
                denied(context, role)
            else:
                metrics(context, accounts[role]["email"], role)
                if role == "Sales User":
                    browser_audit(context)
            context.close()
        for item in services:
            logs = d.call("logs", "--tail", "100", item["Id"])
            record("Logs " + item["Config"]["Labels"]["com.docker.compose.service"], not SECRET.search(logs))
        print("Checks", len(CHECKS), "failures", len(FAIL), flush=True)
        browser.close()
    sys.exit(bool(FAIL))


if __name__ == "__main__":
    main()
